"""
Call Note-Taker
Records your microphone + computer audio (so it hears both you and the other
people on Zoom/Teams/phone-via-PC), transcribes locally with Whisper, and
writes structured notes to a Markdown file when you stop.

Usage:
    python call_notes.py                 # start recording, press Ctrl+C to stop
    python call_notes.py --title "Weekly sync"
    python call_notes.py --file meeting.mp4   # make notes from an existing recording

Always tell participants the call is being recorded.
"""
import argparse
import datetime as dt
import os
import queue
import re
import sys
import threading
import wave

import numpy as np

SAMPLE_RATE = 16000
CHUNK_SECONDS = 30          # transcribe in 30-second chunks while recording
OUTPUT_DIR = os.path.join(os.path.expanduser("~"), "CallNotes")


# ---------------------------------------------------------------- recording
class Recorder:
    """Captures mic and system (loopback) audio and mixes them together."""

    def __init__(self):
        import soundcard as sc
        self.sc = sc
        self.mic = sc.default_microphone()
        try:
            self.loopback = sc.get_microphone(
                id=str(sc.default_speaker().name), include_loopback=True)
        except Exception:
            self.loopback = None
            print("! Could not capture computer audio - recording mic only.")
        self.chunks = queue.Queue()
        self.all_audio = []
        self._stop = threading.Event()

    def _capture(self, device, out):
        frames = SAMPLE_RATE  # 1 second blocks
        with device.recorder(samplerate=SAMPLE_RATE, channels=1) as rec:
            while not self._stop.is_set():
                out.append(rec.record(numframes=frames).flatten())

    def run(self):
        mic_buf, sys_buf = [], []
        threads = [threading.Thread(target=self._capture, args=(self.mic, mic_buf), daemon=True)]
        if self.loopback:
            threads.append(threading.Thread(target=self._capture, args=(self.loopback, sys_buf), daemon=True))
        for t in threads:
            t.start()

        pend_me, pend_others = [], []
        try:
            while not self._stop.is_set():
                self._stop.wait(1)
                n = len(mic_buf) if not self.loopback else min(len(mic_buf), len(sys_buf))
                for _ in range(n):
                    a = mic_buf.pop(0)
                    b = sys_buf.pop(0) if self.loopback else np.zeros_like(a)
                    m = min(len(a), len(b))
                    a, b = a[:m], b[:m]
                    pend_me.append(a)
                    pend_others.append(b)
                    self.all_audio.append(np.clip(a + b, -1, 1))
                if len(pend_me) >= CHUNK_SECONDS:
                    self.chunks.put({"me": np.concatenate(pend_me), "others": np.concatenate(pend_others)})
                    pend_me, pend_others = [], []
        finally:
            if pend_me:
                self.chunks.put({"me": np.concatenate(pend_me), "others": np.concatenate(pend_others)})
            self.chunks.put(None)

    def stop(self):
        self._stop.set()

    def save_wav(self, path):
        if not self.all_audio:
            return
        audio = (np.concatenate(self.all_audio) * 32767).astype(np.int16)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(audio.tobytes())


# ------------------------------------------------------------ transcription
def load_model(size):
    from faster_whisper import WhisperModel
    print(f"Loading Whisper model '{size}' (first run downloads it)...")
    return WhisperModel(size, device="auto", compute_type="int8")


def transcribe(model, audio, offset=0.0):
    segments, _ = model.transcribe(audio, vad_filter=True, language="en")
    out = []
    for s in segments:
        text = s.text.strip()
        if text:
            out.append((offset + s.start, text))
    return out


def speaker_names():
    """Names used in the transcript. Set them in settings.ini under [speakers]."""
    try:
        import send_notes
        cfg = send_notes.load_settings()
        me = cfg.get("speakers", "my_name", fallback="Me").strip() or "Me"
        others = cfg.get("speakers", "others_name", fallback="Others").strip() or "Others"
        return me, others
    except Exception:
        return "Me", "Others"


def _similar(a, b):
    wa, wb = set(a.lower().split()), set(b.lower().split())
    return bool(wa) and len(wa & wb) / len(wa) > 0.6


def transcribe_chunk(model, chunk, offset=0.0, names=None):
    """Transcribe a {'me','others'} chunk. Returns [(time, speaker, text)]."""
    me, others = names or speaker_names()
    out_o = [(t, others, s) for t, s in transcribe(model, chunk["others"], offset)] \
        if np.abs(chunk["others"]).max() > 0.005 else []
    out_m = []
    for t, s in transcribe(model, chunk["me"], offset):
        # skip lines your mic picked up from the speakers (echo)
        if any(abs(t - t2) < 4 and _similar(s, s2) for t2, _, s2 in out_o):
            continue
        out_m.append((t, me, s))
    return sorted(out_o + out_m)


def merge_lines(lines):
    """Join back-to-back lines from the same speaker."""
    out = []
    for t, who, s in lines:
        if out and out[-1][1] == who and t - out[-1][3] < 8:
            out[-1] = (out[-1][0], who, out[-1][2] + " " + s, t)
        else:
            out.append((t, who, s, t))
    return [(t, who, s) for t, who, s, _ in out]


def fmt_time(sec):
    return str(dt.timedelta(seconds=int(sec)))


# -------------------------------------------------------------------- notes
ACTION_PAT = re.compile(
    r"\b(i'll|i will|we'll|we will|you'll|can you|could you|please|need to|"
    r"needs to|going to|action item|follow up|by (monday|tuesday|wednesday|"
    r"thursday|friday|tomorrow|next week|end of))\b", re.I)
DECISION_PAT = re.compile(
    r"\b(we decided|decided|let's go with|agreed|we'll go with|final(ly)?|"
    r"the plan is|approved)\b", re.I)


def split_sentences(lines):
    for t, who, text in lines:
        for s in re.split(r"(?<=[.!?])\s+", text):
            if len(s.split()) >= 4:
                yield t, who, s.strip()


def _ensure_ollama():
    """Start Ollama in the background if it isn't running. Returns True if reachable."""
    import urllib.request, subprocess, time
    def up():
        try:
            urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2).read()
            return True
        except Exception:
            return False
    if up():
        return True
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags)
        for _ in range(15):
            time.sleep(1)
            if up():
                return True
    except Exception:
        pass
    return False


def _ai_client():
    """Free local AI (Ollama) by default. Uses OpenAI only if a valid key is set."""
    key = os.getenv("OPENAI_API_KEY") or ""
    model_name = "llama3.2"
    provider = ""
    try:
        import send_notes
        cfg = send_notes.load_settings()
        provider = cfg.get("ai", "provider", fallback="").strip().lower()
        key = cfg.get("ai", "openai_api_key", fallback="").strip() or key
        model_name = cfg.get("ai", "model", fallback="").strip() or model_name
    except Exception:
        pass
    try:
        from openai import OpenAI
    except Exception:
        return None, None
    use_openai = provider == "openai" or (provider == "" and key.startswith("sk-"))
    if use_openai and key.startswith("sk-"):
        if not model_name.startswith("gpt-"):
            model_name = "gpt-4o-mini"
        return OpenAI(api_key=key, base_url=os.getenv("OPENAI_BASE_URL") or None), model_name
    if model_name.startswith("gpt-"):
        model_name = "llama3.2"
    if not _ensure_ollama():
        return None, None
    return OpenAI(api_key="ollama", base_url="http://localhost:11434/v1", timeout=180), model_name


def live_suggestions(recent_text, me="Me"):
    """During the call: 3 short questions/statements the user could say next."""
    client, model_name = _ai_client()
    if not client or not recent_text.strip():
        return None
    try:
        r = client.chat.completions.create(
            model=model_name, max_tokens=200,
            messages=[
                {"role": "system", "content":
                 f'You help "{me}" during a live call. From the latest part of the transcript, '
                 "suggest exactly 3 short, useful things they could say next about the topic "
                 "being discussed: a mix of clarifying questions, follow-up questions and helpful "
                 "statements or ideas. One line each, starting with 'Ask:' or 'Say:'. "
                 "No intro, no numbering."},
                {"role": "user", "content": recent_text[-4000:]},
            ])
        return r.choices[0].message.content.strip()
    except Exception:
        return None


def llm_notes(transcript_text, me="Me", others="Others"):
    """Optional: use an OpenAI-compatible API for high-quality notes."""
    client, model_name = _ai_client()
    if not client:
        return None
    try:
        resp = client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content":
                 "You write meeting notes in Markdown with these sections: "
                 "## Summary (a short paragraph of what the call was about and its outcome), "
                 "## Who Spoke (each speaker and the main things they said or asked), "
                 "## Key Points, ## Decisions, "
                 "## Action Items (owner + due date if mentioned), ## Open Questions, "
                 "## Questions to Ask Next Time (4-6 smart follow-up questions about the topics discussed, "
                 "including gaps, risks or things nobody covered), "
                 "## Ideas & Talking Points (3-5 useful statements, suggestions or points the note-taker "
                 "could raise to move the topic forward). "
                 f'Lines labelled "{me}" are the note-taker; lines labelled "{others}" are '
                 "the other people on the call. If people's names are said on the call, "
                 "use those names where you can tell who is speaking. For the first six sections "
                 "only use what was said; the last two are your own suggestions."},
                {"role": "user", "content": transcript_text[:100000]},
            ])
        return resp.choices[0].message.content
    except Exception as e:
        print(f"! AI notes failed ({e}) - using built-in notes instead.")
        return None


STOP = set("""a an the and or but if so to of in on at for with from by is are was were be been
it this that these those i you he she we they me my your our their them us do does did not no
yes just like um uh yeah okay ok well really very can could would should will going get got
have has had there here what when where who how which then than also about all some more
know think want need right one two lot thing things gonna kind sort mean see say said""".split())


def suggest_basic(topics, questions, actions):
    """Simple template suggestions when no AI key is set."""
    out = []
    t = topics[:3]
    if t:
        out.append(f"- What's the next step for **{t[0]}**, and who owns it?")
    if len(t) > 1:
        out.append(f"- Is there anything blocking progress on **{t[1]}**?")
    if len(t) > 2:
        out.append(f"- How will we know **{t[2]}** is done or working?")
    for _, _, q in questions[:2]:
        out.append(f"- Follow up: was this answered? \"{q}\"")
    if actions:
        out.append("- Can we confirm the deadlines for the action items above?")
    out.append("- _Add an OpenAI key in settings.ini for smarter questions and talking points._")
    return "\n".join(out)


def basic_notes(lines, me="Me", others="Others"):
    sents = list(split_sentences(lines))
    actions = [x for x in sents if ACTION_PAT.search(x[2])]
    decisions = [x for x in sents if DECISION_PAT.search(x[2])]
    questions = [x for x in sents if x[2].endswith("?")]

    # who spoke and how much
    words = {}
    for _, who, s in lines:
        words[who] = words.get(who, 0) + len(s.split())
    total = sum(words.values()) or 1

    # main topics = most-used meaningful words
    freq = {}
    for _, _, s in lines:
        for w in re.findall(r"[a-zA-Z][a-zA-Z'-]{3,}", s.lower()):
            if w not in STOP:
                freq[w] = freq.get(w, 0) + 1
    topics = [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:6]]

    duration = fmt_time(lines[-1][0]) if lines else "0:00:00"
    summary = (f"A call of about {duration}"
               + (f" mainly about **{', '.join(topics)}**" if topics else "")
               + f". {len(decisions)} decision(s), {len(actions)} possible action item(s) "
               f"and {len(questions)} question(s) were picked up.")

    who_spoke = []
    for who, n in sorted(words.items(), key=lambda x: -x[1]):
        theirs = [s for _, w, s in sents if w == who]
        top = sorted(theirs, key=len, reverse=True)[:3]
        who_spoke.append(f"- **{who}** - spoke {round(100 * n / total)}% of the time"
                         + "".join(f"\n  - {s}" for s in top))

    key = []
    if sents:
        step = max(1, len(sents) // 6)
        for i in range(0, len(sents), step):
            key.append(max(sents[i:i + step], key=lambda x: len(x[2])))

    def block(items, empty="_None detected._"):
        return "\n".join(f"- [{fmt_time(t)}] **{w}:** {s}" for t, w, s in items) or empty

    return (f"## Summary\n{summary}\n\n"
            f"## Who Spoke\n{chr(10).join(who_spoke) or '_No speech detected._'}\n\n"
            f"## Key Points\n{block(key[:6])}\n\n"
            f"## Decisions\n{block(decisions)}\n\n"
            f"## Action Items\n{block(actions)}\n\n"
            f"## Open Questions\n{block(questions)}\n\n"
            f"## Questions to Ask Next Time\n{suggest_basic(topics, questions, actions)}\n")


def write_notes(title, lines, started):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    stamp = started.strftime("%Y-%m-%d_%H%M")
    safe = re.sub(r"[^\w\- ]", "", title).strip().replace(" ", "_") or "call"
    path = os.path.join(OUTPUT_DIR, f"{stamp}_{safe}.md")

    lines = merge_lines(lines)
    me, others = speaker_names()
    transcript = "\n".join(f"[{fmt_time(t)}] {who}: {s}" for t, who, s in lines)
    notes = llm_notes(transcript, me, others) or basic_notes(lines, me, others)
    duration = fmt_time(lines[-1][0]) if lines else "0:00:00"

    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# {title}\n\n**Date:** {started:%A %d %B %Y, %H:%M}  \n"
                f"**Length:** ~{duration}\n\n{notes}\n\n---\n\n"
                f"## Full Transcript\n\n{transcript or '_No speech detected._'}\n")
    try:
        import send_notes
        send_notes.send_all(title, path)
    except Exception as e:
        print(f"! Sending notes failed: {e}")
    return path


# --------------------------------------------------------------------- main
def run_live(args):
    model = load_model(args.model)
    rec = Recorder()
    lines, offset = [], 0.0
    started = dt.datetime.now()

    def worker():
        nonlocal offset
        while True:
            chunk = rec.chunks.get()
            if chunk is None:
                break
            new = transcribe_chunk(model, chunk, offset)
            offset += len(chunk["me"]) / SAMPLE_RATE
            for t, who, s in new:
                print(f"  [{fmt_time(t)}] {who}: {s}")
            lines.extend(new)

    w = threading.Thread(target=worker)
    w.start()
    print("\n● Recording. Press Ctrl+C to stop and save notes.\n")
    try:
        rec.run()
    except KeyboardInterrupt:
        pass
    finally:
        rec.stop()
    print("\nFinishing transcription...")
    w.join()

    path = write_notes(args.title, lines, started)
    if args.keep_audio:
        rec.save_wav(path.replace(".md", ".wav"))
    print(f"\n✓ Notes saved to: {path}")


def run_file(args):
    model = load_model(args.model)
    print(f"Transcribing {args.file}...")
    segments, _ = model.transcribe(args.file, vad_filter=True)
    lines = [(s.start, "Speaker", s.text.strip()) for s in segments if s.text.strip()]
    path = write_notes(args.title, lines, dt.datetime.now())
    print(f"✓ Notes saved to: {path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Record calls and take notes.")
    p.add_argument("--title", default="Call notes")
    p.add_argument("--model", default="base.en",
                   help="tiny.en, base.en, small.en, medium.en (bigger = more accurate, slower)")
    p.add_argument("--file", help="Make notes from an existing audio/video file")
    p.add_argument("--keep-audio", action="store_true", help="Also save the recording as .wav")
    a = p.parse_args()
    (run_file if a.file else run_live)(a)
