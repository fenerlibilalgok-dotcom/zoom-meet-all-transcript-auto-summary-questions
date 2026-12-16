"""
Call Note-Taker - window version.
Run:  python call_notes_gui.py
Needs call_notes.py in the same folder.
"""
import datetime as dt
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, filedialog, messagebox

import call_notes as cn


class App:
    def __init__(self, root):
        self.root = root
        root.title("Call Note-Taker")
        root.geometry("640x480")
        self.model = None
        self.rec = None
        self.lines = []
        self.last_path = None

        top = ttk.Frame(root, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Title:").pack(side="left")
        self.title_var = tk.StringVar(value="Call notes")
        ttk.Entry(top, textvariable=self.title_var, width=28).pack(side="left", padx=5)
        ttk.Label(top, text="Accuracy:").pack(side="left", padx=(10, 0))
        self.model_var = tk.StringVar(value="base.en")
        ttk.Combobox(top, textvariable=self.model_var, width=10, state="readonly",
                     values=["tiny.en", "base.en", "small.en", "medium.en"]).pack(side="left", padx=5)

        btns = ttk.Frame(root, padding=(10, 0))
        btns.pack(fill="x")
        self.start_btn = ttk.Button(btns, text="● Start", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="■ Stop & Save", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=5)
        self.file_btn = ttk.Button(btns, text="From file…", command=self.from_file)
        self.file_btn.pack(side="left", padx=5)
        self.open_btn = ttk.Button(btns, text="Open notes", command=self.open_notes, state="disabled")
        self.open_btn.pack(side="left", padx=5)
        self.auto_zoom = tk.BooleanVar(value=True)
        ttk.Checkbutton(btns, text="Auto-start with Zoom", variable=self.auto_zoom).pack(side="right", padx=5)
        self.keep_audio = tk.BooleanVar()
        ttk.Checkbutton(btns, text="Keep audio", variable=self.keep_audio).pack(side="right")

        self.status = tk.StringVar(value="Ready. Tell everyone the call is being recorded.")
        ttk.Label(root, textvariable=self.status, padding=10, foreground="#444").pack(fill="x")

        self.text = scrolledtext.ScrolledText(root, wrap="word", height=14)
        self.text.pack(fill="both", expand=True, padx=10, pady=(0, 5))
        ttk.Label(root, text="💡 Ideas: questions to ask / things to say (updates every minute, needs AI key)",
                  padding=(10, 0)).pack(fill="x")
        self.ideas = tk.Text(root, wrap="word", height=5, background="#fff8e1")
        self.ideas.pack(fill="x", padx=10, pady=(0, 10))
        self.zoom_was = False
        self.auto_started = False
        self.root.after(3000, self.watch_zoom)

    # ---- helpers (thread-safe UI updates)
    def ui(self, fn, *a):
        self.root.after(0, fn, *a)

    def set_status(self, s):
        self.ui(self.status.set, s)

    def add_line(self, s):
        def f():
            self.text.insert("end", s + "\n")
            self.text.see("end")
        self.ui(f)

    def set_busy(self, recording):
        def f():
            self.start_btn["state"] = "disabled" if recording else "normal"
            self.file_btn["state"] = "disabled" if recording else "normal"
            self.stop_btn["state"] = "normal" if recording == "rec" else "disabled"
        self.ui(f)

    def get_model(self):
        name = self.model_var.get()
        if not self.model or self.model_name != name:
            self.set_status(f"Loading speech model '{name}' (first time downloads it)…")
            self.model = cn.load_model(name)
            self.model_name = name

    # ---- Zoom desktop meeting detection (Windows: CptHost.exe runs during a meeting)
    def zoom_in_meeting(self):
        try:
            if sys.platform.startswith("win"):
                out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CptHost.exe", "/NH"],
                                     capture_output=True, text=True,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                return "CptHost.exe" in out
            if sys.platform == "darwin":
                out = subprocess.run(["pgrep", "-f", "CptHost"], capture_output=True, text=True).stdout
                return bool(out.strip())
        except Exception:
            pass
        return False

    def watch_zoom(self):
        now = self.zoom_in_meeting()
        if self.auto_zoom.get():
            idle = str(self.start_btn["state"]) == "normal"
            recording = str(self.stop_btn["state"]) == "normal"
            if now and not self.zoom_was and idle:
                self.title_var.set("Zoom call " + dt.datetime.now().strftime("%H:%M"))
                self.auto_started = True
                self.start()
            elif not now and self.zoom_was and recording and self.auto_started:
                self.auto_started = False
                self.stop()
        self.zoom_was = now
        self.root.after(3000, self.watch_zoom)

    # ---- live recording
    def start(self):
        self.text.delete("1.0", "end")
        self.ideas.delete("1.0", "end")
        self.chunk_count = 0
        self.lines = []
        self.set_busy("loading")
        threading.Thread(target=self._start_bg, daemon=True).start()

    def _start_bg(self):
        try:
            self.get_model()
            self.rec = cn.Recorder()
        except Exception as e:
            self.set_status(f"Error: {e}")
            self.set_busy(False)
            return
        self.started = dt.datetime.now()
        self.names = cn.speaker_names()
        self.worker = threading.Thread(target=self._transcribe_loop, daemon=True)
        self.worker.start()
        self.set_busy("rec")
        self.set_status("● Recording… press Stop & Save when the call ends.")
        self.rec.run()  # blocks until stop()

    def _transcribe_loop(self):
        offset = 0.0
        while True:
            chunk = self.rec.chunks.get()
            if chunk is None:
                break
            new = cn.transcribe_chunk(self.model, chunk, offset, self.names)
            offset += len(chunk["me"]) / cn.SAMPLE_RATE
            for t, who, s in new:
                self.add_line(f"[{cn.fmt_time(t)}] {who}: {s}")
            self.lines.extend(new)
            self.chunk_count = getattr(self, "chunk_count", 0) + 1
            if self.chunk_count % 2 == 0 and self.lines:
                recent = "\n".join(f"{w}: {s}" for _, w, s in self.lines[-40:])
                threading.Thread(target=self._ideas_bg, args=(recent,), daemon=True).start()

    def _ideas_bg(self, recent):
        tips = cn.live_suggestions(recent, self.names[0])
        if tips:
            def f():
                self.ideas.delete("1.0", "end")
                self.ideas.insert("end", tips)
            self.ui(f)

    def stop(self):
        self.set_busy("saving")
        self.set_status("Finishing transcription and writing notes…")
        self.rec.stop()
        threading.Thread(target=self._finish_bg, daemon=True).start()

    def _finish_bg(self):
        self.worker.join()
        path = cn.write_notes(self.title_var.get(), self.lines, self.started)
        if self.keep_audio.get():
            self.rec.save_wav(path.replace(".md", ".wav"))
        self._done(path)

    # ---- existing file
    def from_file(self):
        f = filedialog.askopenfilename(
            filetypes=[("Audio/Video", "*.mp3 *.mp4 *.m4a *.wav *.mov *.webm"), ("All", "*.*")])
        if not f:
            return
        self.text.delete("1.0", "end")
        self.set_busy("loading")
        threading.Thread(target=self._file_bg, args=(f,), daemon=True).start()

    def _file_bg(self, f):
        try:
            self.get_model()
            self.set_status("Transcribing file…")
            segs, _ = self.model.transcribe(f, vad_filter=True)
            lines = []
            for s in segs:
                if s.text.strip():
                    lines.append((s.start, "Speaker", s.text.strip()))
                    self.add_line(f"[{cn.fmt_time(s.start)}] Speaker: {s.text.strip()}")
            self._done(cn.write_notes(self.title_var.get(), lines, dt.datetime.now()))
        except Exception as e:
            self.set_status(f"Error: {e}")
            self.set_busy(False)

    # ---- finish
    def _done(self, path):
        self.last_path = path
        try:
            with open(path, encoding="utf-8") as f:
                summary = f.read().split("## Full Transcript")[0].rstrip().rstrip("-").rstrip()
            def show():
                self.text.delete("1.0", "end")
                self.text.insert("end", summary + "\n\n(Full transcript is in the notes file.)")
                self.text.see("1.0")
            self.ui(show)
        except Exception:
            pass
        self.set_status(f"✓ Notes saved: {path}")
        self.set_busy(False)
        self.ui(lambda: self.open_btn.configure(state="normal"))

    def open_notes(self):
        p = self.last_path
        if not p:
            return
        if sys.platform.startswith("win"):
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.call(["open", p])
        else:
            subprocess.call(["xdg-open", p])


if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)

    def on_close():
        if app.rec and app.stop_btn["state"] == "normal":
            if not messagebox.askyesno("Recording", "Still recording. Quit without saving?"):
                return
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()
