"""
Sends finished call notes by email and/or Slack.
Settings are read from settings.ini next to the app (created on first run).
"""
import configparser
import json
import os
import smtplib
import sys
import urllib.request
from email.message import EmailMessage

DEFAULT_SETTINGS = """\
; Call Note-Taker - sending settings
; Set enabled = yes for each one you want, then fill in the details.

[email]
enabled = no
; Outlook / Office 365: smtp.office365.com   Gmail: smtp.gmail.com
smtp_server = smtp.office365.com
smtp_port = 587
; The account that sends the email
username = you@example.com
; Gmail: use an App Password (Google Account > Security > App passwords)
password =
; Where to send the notes (separate several with commas)
send_to = you@example.com

[ai]
; provider = ollama  -> FREE, runs on your PC (install Ollama first)
; provider = openai  -> paid, paste a key below
provider = ollama
model = llama3.2
openai_api_key =

[speakers]
; How you and the other people appear in the transcript
my_name = Me
others_name = Others

[slack]
enabled = no
; Slack: create an "Incoming Webhook" app for your channel/DM and paste the URL
webhook_url =
"""


def app_dir():
    if getattr(sys, "frozen", False):          # running as .exe
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


SETTINGS_PATH = os.path.join(app_dir(), "settings.ini")


def load_settings():
    if not os.path.exists(SETTINGS_PATH):
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            f.write(DEFAULT_SETTINGS)
        print(f"Created settings file: {SETTINGS_PATH}")
    cfg = configparser.ConfigParser()
    cfg.read(SETTINGS_PATH, encoding="utf-8")
    missing = [sec for sec in ("ai", "speakers") if not cfg.has_section(sec)]
    if missing:
        extra = {"ai": "\n[ai]\n; Paste your OpenAI API key after the = (starts with sk-)\nopenai_api_key =\nmodel = gpt-4o-mini\n",
                 "speakers": "\n[speakers]\nmy_name = Me\nothers_name = Others\n"}
        with open(SETTINGS_PATH, "a", encoding="utf-8") as f:
            for sec in missing:
                f.write(extra[sec])
        cfg.read(SETTINGS_PATH, encoding="utf-8")
    return cfg


def _summary_part(notes_md):
    """Notes without the long transcript."""
    return notes_md.split("## Full Transcript")[0].strip()


def send_email(cfg, title, notes_md, path):
    e = cfg["email"]
    msg = EmailMessage()
    msg["Subject"] = f"Call notes: {title}"
    msg["From"] = e.get("username")
    msg["To"] = e.get("send_to")
    msg.set_content(_summary_part(notes_md) +
                    "\n\n(Full notes and transcript attached.)")
    with open(path, "rb") as f:
        msg.add_attachment(f.read(), maintype="text", subtype="markdown",
                           filename=os.path.basename(path))
    with smtplib.SMTP(e.get("smtp_server"), e.getint("smtp_port", 587), timeout=30) as s:
        s.starttls()
        s.login(e.get("username"), e.get("password"))
        s.send_message(msg)


def send_slack(cfg, title, notes_md):
    url = cfg["slack"].get("webhook_url", "").strip()
    if not url:
        raise ValueError("webhook_url is empty")
    text = f"*Call notes: {title}*\n\n{_summary_part(notes_md)}"
    if len(text) > 3800:
        text = text[:3800] + "\n…(truncated - full notes saved on your PC)"
    req = urllib.request.Request(
        url, data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()


def send_all(title, path, log=print):
    """Send notes everywhere enabled. Returns list of result messages."""
    cfg = load_settings()
    with open(path, encoding="utf-8") as f:
        notes_md = f.read()
    results = []
    if cfg.getboolean("email", "enabled", fallback=False):
        try:
            send_email(cfg, title, notes_md, path)
            results.append("✓ Emailed")
        except Exception as ex:
            results.append(f"✗ Email failed: {ex}")
    if cfg.getboolean("slack", "enabled", fallback=False):
        try:
            send_slack(cfg, title, notes_md)
            results.append("✓ Sent to Slack")
        except Exception as ex:
            results.append(f"✗ Slack failed: {ex}")
    if not results:
        results.append(f"(Sending is off - edit {SETTINGS_PATH} to turn it on)")
    for r in results:
        log(r)
    return results


if __name__ == "__main__":
    # Test: python send_notes.py path\to\notes.md
    if len(sys.argv) > 1:
        send_all("Test", sys.argv[1])
    else:
        load_settings()
        print(f"Settings file: {SETTINGS_PATH}")
