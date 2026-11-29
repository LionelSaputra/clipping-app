"""YouTube stream -> vertical clips.

analyze: YouTube captions (+ live-chat reactions) -> Claude picks candidate moments
produce: download only those ranges -> snap cuts to sentences -> AI-tidied subtitles -> crop -> ffmpeg -> Google Drive
"""
import functools
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Literal

import truststore

truststore.inject_into_ssl()  # use the OS cert store (works behind antivirus HTTPS scanning, e.g. Avast)

import anthropic
import cv2
import numpy as np
import yt_dlp
from pydantic import BaseModel, Field, model_validator

BASE = Path(__file__).parent


def _load_dotenv(path=BASE / ".env"):
    """KEY=VALUE lines from .env; real environment variables win."""
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            value = value.strip().strip("\"'")
            if sep and value and not key.strip().startswith("#"):  # "RCLONE=" or RCLONE="" means "use the default"
                os.environ.setdefault(key.strip(), value)


_load_dotenv()
_ENV0 = dict(os.environ)  # .env + the real environment: what a setting cleared on the Pengaturan page falls back to

JOBS_DIR = Path(os.environ.get("JOBS_DIR", BASE / "jobs"))
SETTINGS_FILE = JOBS_DIR / "_settings.json"
CONFIG_FILE = JOBS_DIR / "_config.json"  # server settings from the Pengaturan page (holds the API key: jobs/ is gitignored)
# each upload gets a new name: yt-dlp writes its cookie jar back to the file it read, so a run still open on the old
# file must not overwrite a fresh upload
COOKIES_DIR = JOBS_DIR / "_cookies"
WATCH_FILE = JOBS_DIR / "_watch.json"
COOKIES_FILE = os.environ.get("COOKIES_FILE")  # needed on VPS when YouTube blocks datacenter IPs
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")  # only for videos without YouTube captions
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
DRIVE_REMOTE = os.environ.get("DRIVE_REMOTE", "").rstrip("/")  # rclone path, e.g. "gdrive:Clipper"
RCLONE = os.environ.get("RCLONE", "rclone")  # full path when rclone is not on this process's PATH
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", 3))
PREF_LANGS = ["id", "en"]
OUT_W, OUT_H = 1080, 1920
PAD_BEFORE, PAD_AFTER = 3.0, 4.0  # extra seconds downloaded around a clip so the cut can snap to a sentence
IDLE = {"done", "error", "cancelled", "review"}  # statuses where no thread is working on the job
UPLOAD_WAIT = "Menunggu job sebelumnya selesai, lalu upload ke Google Drive..."  # the UI reads "upload" in it
# shortcut: Whisper loads the whole audio into RAM (~0.23 GB per hour, briefly twice that) and runs ~realtime on 2
# cores, so longer caption-less videos are refused; raise it on a bigger server or transcribe in chunks.
MAX_WHISPER_SEC = 2 * 3600

_one_job_at_a_time = threading.Lock()  # 2-core VPS: never run two jobs in parallel
_cancelled = set()


class Cancelled(Exception):
    pass


def cancel(job_id):
    _cancelled.add(job_id)


# ---------- settings ----------

class Settings(BaseModel):
    max_clips: int = Field(5, ge=1, le=15)
    min_sec: int = Field(20, ge=10, le=170)
    max_sec: int = Field(60, ge=20, le=173)  # + sentence snapping (SNAP_SLACK) stays within Shorts' 180 s
    min_score: int = Field(60, ge=0, le=100)
    instructions: str = Field("", max_length=500)
    language: Literal["auto", "id", "en"] = "auto"
    use_chat: bool = True
    use_audio: bool = True
    ai_editor: bool = True
    review: bool = False
    crop: Literal["auto", "stack", "face", "center", "fit"] = "auto"
    teaser: bool = True  # open on the clip's strongest 1.5-4 s, then play it from the start
    cut_silence: bool = True  # cut quiet pauses without speech
    title_overlay: bool = True
    subtitles: bool = True
    sub_ai_fix: bool = True
    sub_size: int = Field(88, ge=40, le=140)
    sub_color: str = Field("#FFFF00", pattern=r"^#[0-9a-fA-F]{6}$")  # strict: it is written into the .ass file
    sub_position: Literal["bottom", "middle", "top"] = "bottom"
    sub_words: int = Field(3, ge=1, le=6)
    sub_upper: bool = True
    upload_drive: bool = True

    @model_validator(mode="after")
    def _durations(self):
        if self.min_sec >= self.max_sec:
            raise ValueError("Durasi minimum harus lebih kecil dari durasi maksimum")
        return self


def load_settings():
    try:
        return Settings.model_validate_json(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()


def save_settings(st):
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(st.model_dump_json(indent=1), encoding="utf-8")


class Config(BaseModel):
    """Server settings shared by the team (Pengaturan page). An empty field falls back to .env."""
    anthropic_api_key: str = Field("", max_length=300)
    anthropic_base_url: str = Field("", max_length=300, pattern=r"^(https?://\S+)?$")
    claude_model: str = Field("", max_length=100, pattern=r"^([\w.:@/-]+)?$")
    # passed to rclone as an argument, so it must never start with "-"
    drive_remote: str = Field("", max_length=200, pattern=r"^(\w[\w .-]*:[^\r\n]*)?$")
    keep_days: float | None = Field(None, ge=0.5, le=60)
    watch_channels: list[str] = Field([], max_length=10)
    watch_minutes: int = Field(30, ge=10, le=1440)


CONFIG_ENV = {"anthropic_api_key": "ANTHROPIC_API_KEY", "anthropic_base_url": "ANTHROPIC_BASE_URL",
              "claude_model": "CLAUDE_MODEL", "drive_remote": "DRIVE_REMOTE", "keep_days": "KEEP_DAYS"}


def load_config():
    try:
        return Config.model_validate_json(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Config()


def save_config(cfg):
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")  # atomic: a reader never sees a half-written file (and drops the key)
    tmp.write_text(cfg.model_dump_json(indent=1), encoding="utf-8")
    with suppress(OSError):
        os.chmod(tmp, 0o600)  # the API key: owner-only on the VPS
    tmp.replace(CONFIG_FILE)
    apply_config(cfg)


def uploaded_cookies():
    """The newest cookies.txt uploaded on the Pengaturan page, or None."""
    return max(COOKIES_DIR.glob("cookies-*.txt"), default=None)


COOKIES_LOCK = threading.Lock()  # an upload writes, then activates its file; pruning must not slip in between


def prune_cookies():
    """Remove cookie files that are no longer the active one. yt-dlp writes its jar back to the file it read when it
    closes, so a cookies.txt deleted during a job reappears; run this after yt-dlp work."""
    with COOKIES_LOCK:
        for f in COOKIES_DIR.glob("cookies-*.txt"):
            if str(f) != COOKIES_FILE:
                with suppress(OSError):  # still open (Windows): the next prune gets it
                    f.unlink()


def apply_config(cfg=None):
    """Make the Pengaturan values live: the Anthropic client reads os.environ, the rest reads these globals."""
    global COOKIES_FILE, CLAUDE_MODEL, DRIVE_REMOTE, KEEP_DAYS
    cfg = cfg or load_config()
    for field, env in CONFIG_ENV.items():
        v = getattr(cfg, field)
        v = str(v) if v not in ("", None) else _ENV0.get(env)
        if v:
            os.environ[env] = v
        else:
            os.environ.pop(env, None)
    COOKIES_FILE = str(uploaded_cookies() or "") or _ENV0.get("COOKIES_FILE")
    CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
    DRIVE_REMOTE = os.environ.get("DRIVE_REMOTE", "").rstrip("/")
    KEEP_DAYS = float(os.environ.get("KEEP_DAYS", 3))


apply_config()


# ---------- job state ----------

def save(job):
    d = JOBS_DIR / job["id"]
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "job.json.tmp"
    tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(20):
        try:
            return tmp.replace(d / "job.json")
        except PermissionError:  # Windows: the API may be reading job.json at this exact moment
            time.sleep(0.05)
    tmp.replace(d / "job.json")


def step(job, status, message=""):
    if status not in IDLE and job["id"] in _cancelled:
        raise Cancelled()
    job["status"], job["message"] = status, message
    save(job)


def recover_interrupted_jobs():
    """Jobs run in threads, so after a restart unfinished ones would look 'running' forever."""
    for p in JOBS_DIR.glob("*/job.json"):
        try:
            job = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if job.get("status") not in IDLE:
            job["error"] = "Server dimulai ulang sebelum job ini selesai. Silakan jalankan lagi."
            step(job, "error", "Terhenti")


def sweep_old_files():
    """Free disk: delete videos older than KEEP_DAYS but keep job.json, transcripts, thumbnails and captions.

    A clip whose Drive upload failed is kept until it is moved ("Pindahkan ke Google Drive"): it has no other copy."""
    cutoff = time.time() - KEEP_DAYS * 86400
    for d in JOBS_DIR.iterdir():
        if not d.is_dir():
            continue
        try:
            failed = {c.get("file") for c in json.loads((d / "job.json").read_text(encoding="utf-8")).get("clips") or []
                      if c.get("drive_error") or c.get("drive_pending")}
        except (OSError, ValueError):
            failed = set()
        with suppress(OSError):  # job deleted mid-sweep
            for f in list(d.iterdir()):
                with suppress(OSError):  # file in use (Windows: being downloaded or scanned): the next sweep gets it
                    if f.name not in failed and f.suffix not in (".json", ".jpg", ".txt") and f.stat().st_mtime < cutoff:
                        f.unlink(missing_ok=True)


# ---------- captions ----------

def ydl_opts(**extra):
    # YouTube needs a JS runtime to solve its download challenge; without one downloads crawl or fail.
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "js_runtimes": {"deno": {}, "node": {}}}
    if COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
    opts.update(extra)
    return opts


def pick_track(info):
    """Return (lang, formats): original-language auto captions first (they carry per-word timing), then manual subs."""
    subs = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    auto = info.get("automatic_captions") or {}
    for pool, keys in ((auto, [k for k in auto if k.endswith("-orig")]), (subs, PREF_LANGS), (auto, PREF_LANGS)):
        for k in keys:
            if k in pool:
                return k, pool[k]
    if subs:
        k = next(iter(subs))
        return k, subs[k]
    return None, None


TAG_RE = re.compile(r"^\[[^\]]*\]$")  # [musik], [tertawa]: sound tags, useful to the AI but not subtitles


def parse_json3(data):
    """YouTube json3 captions -> (lines, words). Auto captions have per-word offsets; manual ones get evenly spread times."""
    lines, words = [], []
    for ev in data.get("events", []):
        segs = [s for s in ev.get("segs") or [] if s.get("utf8", "").strip()]
        if not segs or "tStartMs" not in ev:
            continue
        t0, dur = ev["tStartMs"] / 1000, ev.get("dDurationMs", 0) / 1000
        lines.append((t0, t0 + dur, " ".join("".join(s["utf8"] for s in segs).split())))
        if len(segs) == 1 and "tOffsetMs" not in segs[0]:  # manual captions: one segment per line
            toks = segs[0]["utf8"].split()
            each = dur / max(1, len(toks))
            words += [(t0 + k * each, t0 + (k + 1) * each, w) for k, w in enumerate(toks)]
        else:
            words += [(t0 + s.get("tOffsetMs", 0) / 1000, t0 + dur, s["utf8"].strip()) for s in segs]
    words = [w for w in words if not TAG_RE.match(w[2])]
    out = []  # a word ends when the next starts, or after roughly its own spoken length so pauses stay visible
    for k, (s, e, t) in enumerate(words):
        nxt = words[k + 1][0] if k + 1 < len(words) else e
        out.append((round(s, 3), round(max(s + 0.05, min(e, nxt, s + 0.3 + 0.07 * len(t))), 3), t))
    return lines, out


def fmt_ts(sec):
    sec = int(sec or 0)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"


def get_transcript(job, info, ydl):
    """-> (lines for the AI, timed words for subtitles and cuts, language). YouTube captions first, Whisper as fallback."""
    lang, formats = pick_track(info)
    fmt = next((f for f in formats or [] if f.get("ext") == "json3"), None)
    if fmt:
        lines, words = parse_json3(json.loads(ydl.urlopen(fmt["url"]).read().decode("utf-8")))
        if words:
            return lines, words, lang.split("-")[0]
    if (info.get("duration") or 0) > MAX_WHISPER_SEC:
        raise RuntimeError(f"Video ini tidak punya caption YouTube dan lebih dari {MAX_WHISPER_SEC // 3600} jam. "
                           "Transkripsi seluruh audio di CPU terlalu lama dan bisa menghabiskan RAM server.")
    step(job, "transcribing", "Video tidak punya caption YouTube; mentranskripsi seluruh audio (lambat)...")
    d = JOBS_DIR / job["id"]
    with yt_dlp.YoutubeDL(ydl_opts(format="bestaudio", outtmpl=str(d / "audio.%(ext)s"))) as y:
        y.download([job["url"]])
    audio = next(d.glob("audio.*"))
    segs, _ = whisper(WHISPER_MODEL).transcribe(load_audio(audio), vad_filter=True, word_timestamps=True,
                                                condition_on_previous_text=False)  # stops repetition loops
    lines, words = [], []
    for s in segs:  # the transcription itself runs here (lazy generator), so this is where a cancel can land
        if job["id"] in _cancelled:
            raise Cancelled()
        lines.append((s.start, s.end, s.text.strip()))
        words += [(w.start, w.end, w.word.strip()) for w in s.words or [] if w.word.strip()]
    return lines, words, None  # audio.* stays for audio_levels; run_job's cleanup removes it otherwise


@functools.cache  # loaded once; only WHISPER_MODEL is ever asked for, so one model stays in RAM
def whisper(name):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device="cpu", compute_type="int8")


def load_audio(path):
    """16 kHz mono float32 via ffmpeg (faster-whisper's own PyAV decoder breaks with newer `av` releases)."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


# ---------- live chat (audience reactions) ----------

CHAT_CMD = "import sys, truststore; truststore.inject_into_ssl(); import yt_dlp; sys.exit(yt_dlp.main(sys.argv[1:]))"
LAUGH_RE = re.compile(r"wk|awok|kwk|haha|hehe|hihi|xixi|lol|lmao|ngakak|kocak|😂|🤣|tears_of_joy|rolling_on_the_floor", re.I)
EMOTE_ONLY_RE = re.compile(r"^(\s*:[^:\s]+:)+\s*$")  # ":_gege::_gege:" carries no meaning for the AI


def chat_timeout(duration):
    return 120 + (duration or 3600) / 10  # shortcut: long, busy streams get partial chat; raise if peaks look thin


def chat_start(url, job_dir):
    """Start downloading the live-chat replay in a subprocess (yt-dlp's chat download has no time limit of its own)."""
    args = [sys.executable, "-c", CHAT_CMD, "--skip-download", "--write-subs", "--sub-langs", "live_chat",
            "--js-runtimes", "node", "-q", "--no-warnings", "-o", str(job_dir / "chat")]
    if COOKIES_FILE:
        args += ["--cookies", COOKIES_FILE]
    return subprocess.Popen(args + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def chat_finish(proc, job_dir, timeout, job_id=None):
    """Wait for chat_start's download -> [(seconds, text)]. On timeout keep whatever part was downloaded."""
    deadline = time.time() + timeout
    while proc.poll() is None and time.time() < deadline:
        if job_id in _cancelled:
            raise Cancelled()  # analyze's finally kills the download
        time.sleep(1)
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    msgs = []
    for f in job_dir.glob("chat.live_chat.json*"):
        msgs += parse_chat(f.read_text(encoding="utf-8", errors="ignore"))
        f.unlink()
    return sorted(msgs)


def parse_chat(text):
    """yt-dlp live_chat JSON lines -> [(seconds, message)]."""
    out = []
    for line in text.splitlines():
        try:
            action = json.loads(line)["replayChatItemAction"]
            sec = int(action["videoOffsetTimeMsec"]) / 1000
        except (ValueError, KeyError, TypeError):
            continue
        for a in action.get("actions", []):
            item = a.get("addChatItemAction", {}).get("item", {})
            r = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
            if r:
                runs = r.get("message", {}).get("runs", [])
                msg = "".join(x.get("text") or ((x.get("emoji") or {}).get("shortcuts") or [""])[0] for x in runs)
                out.append((sec, msg.strip()))
    return out


def chat_peaks(msgs, duration, window=30, top=15):
    """Chat windows with far more messages and laughter than average: [(window_start_s, description)], strongest first."""
    if len(msgs) < 50:
        return []  # too little chat to mean anything
    buckets = {}
    for sec, msg in msgs:
        buckets.setdefault(int(sec // window), []).append(msg)
    n_windows = max(1, int((duration or msgs[-1][0]) // window) + 1)
    laughs = {b: sum(1 for t in texts if LAUGH_RE.search(t)) for b, texts in buckets.items()}
    avg_msgs, avg_laughs = len(msgs) / n_windows, max(1.0, sum(laughs.values()) / n_windows)
    hype = {b: len(texts) / avg_msgs + laughs[b] / avg_laughs for b, texts in buckets.items()}
    rows = []
    for b in sorted(hype, key=lambda b: -hype[b])[:top]:
        if hype[b] < 2.5:  # 2.0 = an average window
            break
        texts = buckets[b]
        words = list(dict.fromkeys(t[:40] for t in texts if len(t) >= 3 and not EMOTE_ONLY_RE.match(t)))
        rows.append((b * window, f"{len(texts)} msgs ({len(texts) / avg_msgs:.1f}x avg), {laughs[b]} laughing "
                                 f"({laughs[b] / avg_laughs:.1f}x avg), e.g. " + " | ".join(words[:: max(1, len(words) // 6)][:6])))
    return rows


# ---------- loudness (screams, laughter, loud game action) ----------

SR_LEVELS = 4000  # Hz; plenty for a loudness curve


def audio_levels(url, job_dir):
    """Loudness in dB for every second of the stream, from its audio track only (~60 MB per hour of stream)."""
    if not (audio := next(job_dir.glob("audio.*"), None)):  # Whisper's fallback may have downloaded it already
        with yt_dlp.YoutubeDL(ydl_opts(format="bestaudio[ext=m4a]/bestaudio", outtmpl=str(job_dir / "audio.%(ext)s"))) as y:
            y.download([url])
        audio = next(job_dir.glob("audio.*"))
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", str(audio), "-f", "s16le", "-ac", "1",
                          "-ar", str(SR_LEVELS), "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    db = []
    while chunk := p.stdout.read(60 * SR_LEVELS * 2):  # a minute at a time: a 6-hour stream stays small in RAM
        x = np.frombuffer(chunk[: len(chunk) // (2 * SR_LEVELS) * 2 * SR_LEVELS], np.int16).astype(np.float32)
        db += (10 * np.log10((x.reshape(-1, SR_LEVELS) ** 2).mean(axis=1) + 1e-9)).round(1).tolist()
    p.wait()
    audio.unlink()
    return db


def audio_peaks(db, top=15, window=10, min_gap=30):
    """The loudest 10-second stretches vs the stream's typical level: [(start_s, description)] in time order."""
    if len(db) < 120:
        return []
    base = median(db)
    stretches = sorted(((sum(db[i:i + window]) / window, i) for i in range(0, len(db) - window, window // 2)),
                       reverse=True)
    peaks = []
    for level, i in stretches:
        if level - base < 6:  # +6 dB = clearly louder than normal talking
            break
        if all(abs(i - j) >= min_gap for j, _ in peaks):
            peaks.append((i, f"audio {level - base:+.0f} dB above this stream's typical level "
                             "(yelling, laughing or loud game action)"))
            if len(peaks) == top:
                break
    return sorted(peaks)


# ---------- clip selection (Claude) ----------

class Clip(BaseModel):
    start: str  # "h:mm:ss" copied from the transcript: the model converting to seconds itself sometimes went wrong
    end: str
    score: int
    reason: str
    hook_text: str
    title: str
    caption: str
    hashtags: list[str]


class ClipList(BaseModel):
    clips: list[Clip]


LANGS = {"auto": "the transcript's language", "id": "Indonesian (Bahasa Indonesia)", "en": "English"}

PROMPT = """You are a top short-form video editor who turns livestreams into viral TikTok / YouTube Shorts / Reels clips.
Livestream: "{title}" by {channel}, {duration} long.
Description: {description}

Find up to {n} candidate moments that could go viral as standalone clips. A stricter editor reviews them afterwards.

A moment is worth clipping only if:
- the first 2-3 seconds grab a scrolling stranger by themselves (a shout, a shocking line, a question, an obvious
  "something is about to happen");
- someone who never watched the stream understands it on its own: it has a setup and a payoff;
- something actually happens: a funny exchange or punchline, a surprising or controversial statement, a strong emotional
  reaction, a gripping short story, drama, or an epic/fail moment. In gaming streams: jumpscares, rage, clutch plays,
  funny fails or bugs, unexpected events, epic wins, and the streamer's loud reactions to them;
- ideally the audience reacted: [tertawa]/[laughter]/[berteriak] tags, '>>> CHAT REACTION' and '>>> LOUD MOMENT'
  markers are strong signals.

Never pick: greetings, intros/outros, waiting or technical problems, reading donations or superchats (unless the reaction is
the joke), sponsor reads, plain small talk, explaining game mechanics, inside jokes that need earlier context, or quiet
gameplay without commentary.

Rules:
- start and end are timestamps in the same h:mm:ss format as the transcript lines (e.g. 0:19:16).
- Each clip is {min_sec}-{max_sec} seconds. Start right at the hook (no slow lead-in) and end right after the payoff; an
  ending line that loops back to the opening is a bonus. Strong openings: the reaction itself (a scream, a burst of
  laughter, a shocked line), a bold or controversial line, a question or "look at this", a visible stake ("one hit left").
- Mix moment types (funny, epic, fail, scary, story, hot take) instead of returning many of the same kind.
- Clips must not overlap. Quality over quantity: return fewer than {n} if there are not that many good moments.
- score honestly: 90-100 likely to go viral, 75-89 strong, 60-74 decent, below 60 weak (never include clips below 50).
- reason: one sentence on why it works.
{copy}
{signals}{extra}
Transcript (YouTube auto-captions; expect some recognition errors):
{transcript}"""

EDITOR_PROMPT = """You are the final editor of a TikTok channel that posts clips from "{title}" by {channel}. You protect the
channel: a clip only gets posted if a stranger scrolling past stops AND watches to the end.

Each candidate below comes with the transcript around it (live-chat and loudness markers included when available).
Judge every candidate as a viewer who has never seen this stream:
- hook (1-10): do the first 2-3 seconds grab attention on their own? A slow, quiet or confusing start scores 3 at most.
- payoff (1-10): is there a clear punchline, reaction, twist or climax before the end?
- context (1-10): does a stranger understand what is going on without having watched the stream?
- keep it only if hook >= 7, payoff >= 6 and context >= 6. Rejecting most or all is fine.
- For kept clips: move start to the hook (starting in the middle of the situation is fine if that hooks better) and end
  right after the payoff or reaction; {min_sec}-{max_sec} seconds; start and end as h:mm:ss like the transcript.
- teaser_start / teaser_end (h:mm:ss): the 1.5-3 seconds inside the clip that hit hardest (the scream, the kill, the
  shocked reaction), at least 5 s after start. They play first as a cold open, then the clip runs from its start, and
  they count toward the {max_sec}-second maximum (so a clip with a teaser should leave room for it). Leave
  both "" if the clip already opens on its strongest moment, or if seeing it first would spoil the surprise of a joke.
- reason: one sentence on why a viewer would watch to the end.
{copy}
- Return a verdict for every candidate number.
{extra}
{windows}"""

# Shared by both passes; distilled from short-form marketing guides (hooks, captions, hashtags, engagement bait).
COPY_RULES = """- hook_text: the text on screen for the whole clip, 3-7 words. It must work with the sound off and promise exactly
  what the clip delivers: concrete names, numbers or stakes beat vague hype; never "you won't believe" or "wait for it".
- title: YouTube Shorts title, max ~70 characters, main keyword (streamer, game, topic) early, not a copy of hook_text.
- caption: TikTok/Reels caption, max ~150 characters. Its first line must make people open it and must not repeat
  hook_text. End with ONE question that invites viewers to comment their opinion. No engagement bait ("comment YES",
  "tag a friend", "follow for part 2", "like if...").
- hashtags: 3-5 specific tags without '#' (the streamer, the game or show, the topic or moment type). Never filler such
  as fyp, foryou, foryoupage, viral, trending.
- Write reason, hook_text, title, caption and hashtags in {lang}."""


class Verdict(BaseModel):
    candidate: int
    keep: bool
    hook: int
    payoff: int
    context: int
    start: str
    end: str
    teaser_start: str
    teaser_end: str
    hook_text: str
    title: str
    caption: str
    hashtags: list[str]
    reason: str


class Review(BaseModel):
    verdicts: list[Verdict]


def timeline(lines, chat=(), loud=()):
    """Transcript lines with chat and loudness peaks inline at their time (listed separately, the AI misplaced them)."""
    ev = [(s, f"[{fmt_ts(s)}] {t}") for s, _, t in lines]
    ev += [(s, f"[{fmt_ts(s)}] >>> CHAT REACTION ({fmt_ts(s)}-{fmt_ts(s + 30)}): {d}") for s, d in chat]
    ev += [(s, f"[{fmt_ts(s)}] >>> LOUD MOMENT ({fmt_ts(s)}-{fmt_ts(s + 10)}): {d}") for s, d in loud]
    return sorted(ev, key=lambda e: e[0])


def ask(prompt, schema, effort="high"):
    # Opus 5.5 always thinks and max_tokens caps thinking + answer together; streaming lets the cap be high
    # (the SDK refuses large max_tokens on non-streaming calls).
    with anthropic.Anthropic().beta.messages.stream(
        model=CLAUDE_MODEL,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # retry on another model if a safety classifier refuses
        max_tokens=64000,
        output_config={"effort": effort},
        messages=[{"role": "user", "content": prompt}],
        output_format=schema,
    ) as stream:
        resp = stream.get_final_message()
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise RuntimeError(f"AI tidak mengembalikan jawaban (stop_reason={resp.stop_reason})")
    return resp.parsed_output


def pick_clips(lines, info, st, n, chat=(), loud=(), chat_until=None):
    """First pass over the whole stream, then the strict editor pass on each candidate (unless disabled).

    Returns (clips, number proposed, rejected): <= n clips, or every first-pass candidate when the editor rejected all,
    so the user can still pick by hand instead of rerunning the whole analysis."""
    n_first, n = (min(20, max(8, 2 * n)), n) if st.ai_editor else (n, n)  # the editor rejects many: propose more
    events = timeline(lines, chat, loud)
    signals = ""
    if chat:
        until = (f" Chat data only covers up to {fmt_ts(chat_until)}."
                 if chat_until and chat_until < (info.get("duration") or 0) * 0.95 else "")
        signals += ("\n'>>> CHAT REACTION' lines are 30-second windows where the live chat reacted far above average. Chat "
                    "reacts 5-20 s AFTER the moment, so the moment is in the lines just BEFORE the marker. Strongest first: "
                    f"{', '.join(fmt_ts(s) for s, _ in chat)}.{until}\n")
    if loud:
        signals += ("\n'>>> LOUD MOMENT' lines are 10-second stretches much louder than this stream usually is: the streamer "
                    "yelling or laughing, or loud game action. The moment is right there, not later.\n")
    extra = ""
    if st.instructions.strip():
        extra = f"\nExtra instructions from the user (follow them unless they break the rules above):\n{st.instructions.strip()}\n"
    rated = taste()
    if rated:
        extra += ("\nThe channel owner rated clips made earlier (👍 = more like this, 👎 = avoid this kind). Learn their taste:\n"
                  + "\n".join(f"{'👍' if c['rating'] > 0 else '👎'} {c['title']}: {c['reason']}" for c in rated) + "\n")
    meta = dict(title=info.get("title"), channel=info.get("channel") or info.get("uploader") or "unknown",
                min_sec=st.min_sec, max_sec=st.max_sec, extra=extra, copy=COPY_RULES.format(lang=LANGS[st.language]))
    first = ask(PROMPT.format(**meta, duration=fmt_ts(info.get("duration") or lines[-1][1]),
                              description=" ".join((info.get("description") or "-")[:600].split()), n=n_first,
                              signals=signals, transcript="\n".join(t for _, t in events)), ClipList)
    cands = clean_clips(to_seconds(first.clips), n_first, info.get("duration"), st.min_sec, st.max_sec)
    if not cands:
        raise RuntimeError("AI tidak menemukan momen yang cocok. Coba ubah durasi atau instruksi, lalu jalankan ulang.")
    if not st.ai_editor:
        return cands, len(cands), False
    windows = "\n".join(
        f"### Candidate {i}: {fmt_ts(c['start_seconds'])}-{fmt_ts(c['end_seconds'])} (first pass: {c['reason']})\n"
        + "\n".join(t for s, t in events if c["start_seconds"] - 20 <= s <= c["end_seconds"] + 20)
        for i, c in enumerate(cands))
    review = ask(EDITOR_PROMPT.format(**meta, windows=windows), Review)
    kept = clean_clips(apply_verdicts(review.verdicts, len(cands)), n, info.get("duration"), st.min_sec, st.max_sec)
    if not kept:
        return cands, len(cands), True
    return kept, len(cands), False


def to_seconds(clips):
    out = [c.model_dump(exclude={"start", "end"}) | {"start_seconds": parse_ts(c.start), "end_seconds": parse_ts(c.end)}
           for c in clips]
    return [c for c in out if c["start_seconds"] is not None and c["end_seconds"] is not None]


def apply_verdicts(verdicts, n_candidates):
    """Kept verdicts -> clip dicts with the editor's cut, teaser, texts and a 0-100 score (hook 40%, payoff 40%, context 20%)."""
    out = []
    for v in verdicts:
        s, e = parse_ts(v.start), parse_ts(v.end)
        ts, te = parse_ts(v.teaser_start), parse_ts(v.teaser_end)
        if v.keep and 0 <= v.candidate < n_candidates and s is not None and e is not None:
            teaser = ts is not None and te is not None and s < ts < te <= e
            out.append({"start_seconds": s, "end_seconds": e,
                        "score": max(0, min(100, 4 * v.hook + 4 * v.payoff + 2 * v.context)),
                        "teaser_start_seconds": ts if teaser else None, "teaser_end_seconds": te if teaser else None,
                        "reason": v.reason, "hook_text": v.hook_text, "title": v.title, "caption": v.caption,
                        "hashtags": v.hashtags})
    return out


def taste(limit=12):
    """Clips the user rated 👍/👎 in the app, newest first, so the AI learns what this channel owner wants."""
    rated = []
    for f in JOBS_DIR.glob("*/job.json"):
        try:
            job = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rated += [(job.get("created") or "", c) for c in job.get("clips") or [] if c.get("rating")]
    return [c for _, c in sorted(rated, key=lambda r: r[0], reverse=True)[:limit]]


def parse_ts(s):
    """'1:02:03' / '2:03' / '123.5' -> seconds, or None if unreadable."""
    try:
        return float(sum(float(p) * 60 ** i for i, p in enumerate(reversed(str(s).strip().split(":")))))
    except ValueError:
        return None


def clean_clips(clips, n, duration, min_sec=30, max_sec=90):
    """Clamp clip dicts to the video, cap the length, drop too-short/overlapping ones, keep the top n by score."""
    out = []
    for c in sorted(clips, key=lambda c: -c["score"]):
        s = max(0.0, c["start_seconds"])
        e = min(duration or c["end_seconds"], c["end_seconds"], s + max_sec)
        if e - s < max(10, min_sec / 2) or any(s < o["end_seconds"] and e > o["start_seconds"] for o in out):
            continue
        out.append(c | {"start_seconds": s, "end_seconds": e})
        if len(out) == n:
            break
    return sorted(out, key=lambda c: c["start_seconds"])


def auto_picks(candidates, st):
    """Best candidates that clear the minimum score, in video order, tagged with their candidate index."""
    good = [c | {"index": i} for i, c in enumerate(candidates) if c["score"] >= st.min_score]
    return sorted(sorted(good, key=lambda c: -c["score"])[:st.max_clips], key=lambda c: c["start_seconds"])


# ---------- clean cuts ----------

SENT_END = re.compile(r"[.!?…]$")


SNAP_SLACK = 3 + 0.15 + 3 + 0.4  # most refine_bounds can lengthen a cut: start 3 s + pre earlier, end 3 s + post later


def refine_bounds(words, want_s, want_e, seg_len, pre=0.15, post=0.4):
    """Snap a cut to sentence/word edges near the AI's choice: never start or end mid-word.

    words: [(start, end, text)] relative to the downloaded segment. Returns (start, end) in the same timeline.
    """
    if not words:
        return want_s, want_e

    def starts_sentence(k):
        gap = words[k][0] - (words[k - 1][1] if k else 0.0)
        return gap > 0.6 or (k > 0 and bool(SENT_END.search(words[k - 1][2])))

    starts = [w for k, w in enumerate(words) if want_s - 3 <= w[0] <= want_s + 2 and starts_sentence(k)]
    first = (min(starts, key=lambda w: abs(w[0] - want_s)) if starts
             else next((w for w in words if w[0] >= want_s - 0.6), None))
    start = max(0.0, (first[0] if first else want_s) - pre)

    ends = [w for k, w in enumerate(words) if w[1] > start + 5 and want_e - 4 <= w[1] <= want_e + 3
            and (SENT_END.search(w[2]) or (k + 1 < len(words) and words[k + 1][0] - w[1] > 0.6))]
    if ends:
        last = min(ends, key=lambda w: abs(w[1] - want_e))
    else:
        inside = [w for w in words if start < w[1] <= want_e + 1]
        last = inside[-1] if inside else None
    end = min(seg_len, (last[1] if last else want_e) + post)
    if end - start < 5:
        return want_s, want_e  # degenerate; keep the AI's cut
    return round(start, 2), round(end, 2)


def snap_teaser(words, ts, te, cut_s, cut_e):
    """The AI's whole-second teaser -> (start, end) on word edges, 1.2-4 s, inside the clip and not at its very start."""
    ts, te = max(ts, cut_s), min(te, cut_e)
    inside = [w for w in words if w[0] >= ts - 0.7 and w[1] <= te + 1.0]
    a = inside[0][0] - 0.1 if inside else ts
    ends = [w[1] + 0.25 for w in inside if w[1] + 0.25 <= a + 4]
    b = min(ends[-1] if ends else min(te, a + 4), cut_e)
    return (round(a, 2), round(b, 2)) if b - a >= 1.2 and a >= cut_s + 4 else None


def dead_air(words, audio, sr, cut_s, cut_e, min_gap=0.8, keep_gap=0.3, hop=0.05):
    """Pieces of [cut_s, cut_e] to keep after cutting pauses: quiet (10 dB under the clip's median) and wordless for at
    least min_gap s. Each cut pause keeps keep_gap s so speech doesn't feel rushed. Loud game audio is never cut.

    words and cuts are in segment time (audio starts at segment 0); pieces are relative to cut_s."""
    step_n = int(hop * sr)
    a = audio[int(cut_s * sr): int(cut_e * sr)]
    n = len(a) // step_n
    total = round(cut_e - cut_s, 2)
    if n < 2:
        return [(0.0, total)]
    db = 10 * np.log10((a[: n * step_n].reshape(n, step_n).astype(np.float64) ** 2).mean(axis=1) + 1e-10)
    quiet = db < np.median(db) - 10
    for s, e, _ in words:  # caption word times are estimates: never cut inside one
        quiet[max(0, int((s - cut_s) / hop)): max(0, int(np.ceil((e - cut_s) / hop)))] = False
    keep, pos, i = [], 0.0, 0
    while i < n:
        j = i
        while j < n and quiet[j]:
            j += 1
        if (j - i) * hop >= min_gap:
            keep.append((pos, i * hop + keep_gap / 2))
            pos = j * hop - keep_gap / 2
        i = j + 1
    keep.append((pos, total))
    return [(round(x, 2), round(y, 2)) for x, y in keep if y - x > 0.05]


def remap(words, pieces):
    """Clip-relative words -> the output timeline, where pieces [(a, b)] play back to back (a teaser repeats its words)."""
    out, off = [], 0.0
    for a, b in pieces:
        out += [(round(off + s - a, 2), round(off + min(e, b) - a, 2), t) for s, e, t in words if a <= s < b]
        off += b - a
    return out


def src_time(pieces, t):
    """Output time -> clip-relative source time."""
    for a, b in pieces:
        if t < b - a:
            return a + t
        t -= b - a
    return pieces[-1][1]


# ---------- subtitles ----------

class FixedWords(BaseModel):
    words: list[str]
    emphasis: list[int]


FIX_PROMPT = """Below are auto-generated subtitles (numbered words) for a short clip from the livestream "{title}" by {channel}.
Fix misheard words, names and spelling, and add natural punctuation and capitalisation, so the subtitles read correctly.
- Return exactly {n} items in order; item i is the corrected text for word i.
- Keep the spoken language and casual style (slang like wkwk, anjir, gue, lo stays). Do not translate, summarise or reorder.
- If a word is noise, return "" for it. If an obviously missing word is needed, add it to the neighbouring item.
- emphasis: the numbers of the few words that carry the punch (the punchline, a number, a name, a shout, a strong
  emotion). They get a highlight colour. About one per sentence and never more than one in six words.

{numbered}"""


def fix_words(words, title, channel):
    """Let Claude correct the caption text while every word keeps its timing. None if it changed the word count."""
    numbered = "\n".join(f"{i}: {t}" for i, (_, _, t) in enumerate(words))
    out = ask(FIX_PROMPT.format(title=title, channel=channel or "unknown", n=len(words), numbered=numbered),
              FixedWords, effort="low")
    return apply_fixes(words, out.words, out.emphasis)


def apply_fixes(words, fixed, emphasis=()):
    """Corrected texts onto the original timings; emphasised words get a leading '*' that make_ass turns into colour."""
    if not fixed or len(fixed) != len(words):
        return None
    emph = set(emphasis)
    return [(s, e, ("*" if i in emph else "") + t.strip()) for i, ((s, e, _), t) in enumerate(zip(words, fixed)) if t.strip()]


def ass_time(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


EMOJI_RE = re.compile(r"[\U00010000-\U0010FFFF☀-➿️‍]")


EMAIL_RE = re.compile(r"\S+@\S+\.\w+")


def ass_text(t):
    t = EMAIL_RE.sub("***", t)  # streamers read out viewers' emails; keep them out of public clips
    t = EMOJI_RE.sub("", t).strip()  # burned-in fonts have no colour emoji; they render as broken boxes
    return t.replace("\\", "/").replace("{", "(").replace("}", ")")  # braces/backslash would start ASS override tags


def bgr(hex_color):
    """'#RRGGBB' -> ASS colour order 'BBGGRR'."""
    return (hex_color[5:7] + hex_color[3:5] + hex_color[1:3]).upper()


SUB_POS = {"bottom": (2, 520), "middle": (5, 0), "top": (8, 480)}  # (ASS alignment, MarginV) clear of TikTok's UI
EMPH_COLOR = "#3CFF5A"  # punch words; differs from the default yellow current-word highlight


def make_ass(words, st=None, title=None, end=0.0, max_gap=0.6, title_y=200, sub_pos=None):
    """Karaoke-style subs (current word highlighted) plus an optional title box at the top."""
    st = st or Settings()
    align, margin_v = sub_pos or SUB_POS[st.sub_position]  # a layout may fix where subtitles must go
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{st.sub_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{max(3, st.sub_size // 14)},2,{align},60,60,{margin_v},1
Style: Title,Arial,64,&H00FFFFFF,&H00FFFFFF,&H40000000,&H00000000,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,{title_y},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [f"Dialogue: 1,{ass_time(0)},{ass_time(end)},Title,,0,0,0,,{ass_text(title)}"] if title else []
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) == st.sub_words or w[0] - cur[-1][1] > max_gap):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    def styled(t, current):
        emph = t.startswith("*") and len(t) > 1  # punch word marked by fix_words
        t = t[1:] if emph else t
        tags = (f"\\c&H{bgr(st.sub_color)}&" if current else f"\\c&H{bgr(EMPH_COLOR)}&" if emph else "") + \
               ("\\fscx115\\fscy115" if emph else "")
        return "{" + tags + "}" + t + "{\\c&HFFFFFF&\\fscx100\\fscy100}" if tags else t

    pop = "{\\fscx85\\fscy85\\t(0,80,\\fscx100\\fscy100)}"  # each new line pops in
    for g in groups:
        texts = [ass_text(t.upper() if st.sub_upper else t) for _, _, t in g]
        for i, (s, e, _) in enumerate(g):
            stop = g[i + 1][0] if i + 1 < len(g) else e
            text = (pop if i == 0 else "") + " ".join(styled(t, j == i) for j, t in enumerate(texts))
            events.append(f"Dialogue: 0,{ass_time(s)},{ass_time(max(stop, s + 0.05))},Default,,0,0,0,,{text}")
    return header + "\n".join(events) + "\n"


# ---------- framing ----------

def download_range(url, start, end, out_stem):
    opts = ydl_opts(
        format="bv*+ba/b",
        # HLS first: small segments, so ffmpeg fetches only the clip. Plain https streams are throttled to
        # ~playback speed and ffmpeg must read everything before the start time. H.264 decodes cheaply on 2 cores.
        format_sort=["proto:m3u8", "res:1080", "vcodec:h264", "acodec:aac"],
        outtmpl=str(out_stem) + ".%(ext)s",
        download_ranges=yt_dlp.utils.download_range_func(None, [(start, end)]),
        force_keyframes_at_cuts=True,
        merge_output_format="mp4",
    )
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    return next(p for p in out_stem.parent.glob(out_stem.name + ".*") if p.suffix in (".mp4", ".mkv", ".webm"))


def video_size(path):
    cap = cv2.VideoCapture(str(path))
    size = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    return size


def scan_faces(path, start=0.0, end=1e9, sample_fps=2):
    """Faces per sampled frame between start and end as [(centre_x, area, centre_y), ...].

    Returns (samples, interval_s, W, H)."""
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    every, first = max(1, round(fps / sample_fps)), int(start * fps)
    scale = 640 / W if W > 640 else 1.0
    samples, i = [], 0
    while cap.grab():
        if i / fps > end:
            break
        if i >= first and (i - first) % every == 0:
            ok, frame = cap.retrieve()
            if not ok:
                break
            gray = cv2.cvtColor(cv2.resize(frame, None, fx=scale, fy=scale), cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, 1.1, 5, minSize=(30, 30))
            samples.append([((x + w / 2) / scale, w * h / scale ** 2, (y + h / 2) / scale) for x, y, w, h in faces])
        i += 1
    cap.release()
    return samples, every / fps, W, H


def is_group_shot(samples, crop_w, share=0.4):
    """Several people spread wider than a 9:16 crop in many frames: cropping to one face would cut the others out."""
    if not samples:
        return False
    wide = 0
    for faces in samples:
        big = [f[0] for f in faces if f[1] >= 0.25 * max(g[1] for g in faces)] if faces else []
        wide += len(big) >= 2 and max(big) - min(big) > crop_w * 0.9
    return wide / len(samples) >= share


def facecam(samples, W, H):
    """A small face sitting alone in the same off-centre spot in most frames = streamer facecam over gameplay.

    Uses the spot where faces show up most often, so stray detections in the game (NPCs, posters) don't matter.
    Returns (cx, cy, size) or None."""
    n = len(samples)
    cell = lambda f: (int(f[0] * 8 / W), int(f[2] * 6 / H))
    counts = {}
    for s in samples:
        for c in {cell(f) for f in s}:
            counts[c] = counts.get(c, 0) + 1
    if not counts:
        return None
    best = max(counts, key=counts.get)
    cam = [max(near, key=lambda f: f[1]) for near in
           ([f for f in s if max(abs(cell(f)[0] - best[0]), abs(cell(f)[1] - best[1])) <= 1] for s in samples) if near]
    if len(cam) < 0.4 * n:
        return None
    xs = sorted(f[0] for f in cam)
    cx, cy, size = median(xs), median(f[2] for f in cam), median(f[1] for f in cam) ** 0.5
    steady = xs[max(0, int(len(xs) * 0.9) - 1)] - xs[int(len(xs) * 0.1)] < 0.08 * W  # an overlay does not move
    # Podcasts show 3+ faces at once; a game adds at most a stray detection (an NPC, a phone held in hand).
    crowded = sum(sum(1 for f in s if f[1] >= 0.36 * size ** 2) >= 3 for s in samples) / n
    corner = (cx < 0.25 * W or cx > 0.75 * W) and (cy < 0.35 * H or cy > 0.55 * H)  # people in a room sit mid-height
    return (cx, cy, size) if size < 0.12 * W and steady and corner and crowded < 0.5 else None


def crop_path(xs, interval, W, crop_w, dead_zone=0.12, window=5):
    """Smoothed face x -> list of (time, crop_left). Only moves when the face drifts past the dead zone."""
    first = next((x for x in xs if x is not None), W / 2)
    filled, last = [], first
    for x in xs:
        last = x if x is not None else last
        filled.append(last)
    out, cur = [], None
    for i in range(len(filled)):
        # median (not mean): ignores one-off false detections and makes face switches a clean cut
        left = min(max(median(filled[max(0, i - window // 2): i + window // 2 + 1]) - crop_w / 2, 0), W - crop_w)
        if cur is None or abs(left - cur) > dead_zone * W:
            cur = left
            out.append((round(i * interval, 2), int(cur) // 2 * 2))
    return out or [(0, int((W - crop_w) / 2) // 2 * 2)]


def crop_x_expr(path):
    expr = str(path[-1][1])
    for (_, x), (t_next, _) in zip(reversed(path[:-1]), reversed(path[1:])):
        expr = f"if(lt(t,{t_next}),{x},{expr})"
    return expr


def ffmpeg(*args, cwd):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], cwd=cwd, check=True, capture_output=True, text=True)


# Gaming layout (1080x1920): title band 0-230, facecam panel 230-790, the FULL game frame below (1080x608 for 16:9),
# subtitles under the game, bottom ~370 px left clear for TikTok's own caption overlay.
CAM_TOP, CAM_H = 230, 560


def pick_layout(samples, W, H, crop_w):
    """'auto' crop: gaming facecam -> stack; group, no face or only small faces -> fit; one big face -> follow it."""
    if facecam(samples, W, H):
        return "stack"
    if is_group_shot(samples, crop_w):
        return "fit"
    main = [max(s, key=lambda f: f[1]) for s in samples if s]
    if len(main) < 0.3 * max(1, len(samples)) or median(f[1] for f in main) ** 0.5 < 0.12 * W:
        return "fit"  # pure gameplay or tiny faces: show the whole frame rather than zoom into a corner
    return "face"


def even(v):
    return int(v) // 2 * 2


def render(seg, idx, words, job_dir, st, title, cut_s, cut_e, teaser=None, keep=None):
    """Cut [cut_s, cut_e] of the segment to a 1080x1920 clip. Returns (file name, crop mode used, duration).

    words: clip-relative. teaser: clip-relative (a, b) played first as a cold open. keep: clip-relative pieces left after
    cutting pauses (None = all of it)."""
    keep = keep or [(0.0, round(cut_e - cut_s, 2))]
    pieces = ([teaser] if teaser else []) + keep
    total = round(sum(b - a for a, b in pieces), 2)
    mode, W, H = st.crop, *video_size(seg)
    crop_w = min(W, round(H * 9 / 16) // 2 * 2)
    xs, interval, cam = [], 1, None
    if mode in ("auto", "face", "stack"):
        samples, interval, W, H = scan_faces(seg, cut_s, cut_e)
        mode = pick_layout(samples, W, H, crop_w) if mode == "auto" else mode
        cam = facecam(samples, W, H) if mode == "stack" else None
        mode = "fit" if mode == "stack" and not cam else mode  # asked for gaming layout but no facecam found
        xs = [max(f, key=lambda p: p[1])[0] if f else None for f in samples]
    ass_layout = {"title_y": 200}
    if mode == "stack":  # facecam big on top, the whole game frame below it, blurred copy behind
        cx, cy, size = cam
        aspect = OUT_W / CAM_H
        bw = min(W, max(size * 4.4, W * 0.2), H * aspect)
        bh = bw / aspect
        bx, by = min(max(cx - bw / 2, 0), W - bw), min(max(cy - bh * 0.45, 0), H - bh)
        gh = even(OUT_W * H / W)
        chain = (f"split=3[a][b][c];[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,"
                 f"scale={OUT_W}:{OUT_H}[bg];"
                 f"[b]crop={even(bw)}:{even(bh)}:{even(bx)}:{even(by)},scale={OUT_W}:{CAM_H}[cam];"
                 f"[c]scale={OUT_W}:{gh}[game];"
                 f"[bg][cam]overlay=0:{CAM_TOP}[top];[top][game]overlay=0:{CAM_TOP + CAM_H}")
        # title in the band above the facecam; subtitles just under the game, never over the face or the action
        ass_layout = {"title_y": 40, "sub_pos": (2, max(120, OUT_H - (CAM_TOP + CAM_H + gh) - 150))}
    elif mode == "fit":  # whole frame centred on a blurred, zoomed copy (group shots, gameplay without facecam)
        chain = (f"split[a][b];[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,"
                 f"scale={OUT_W}:{OUT_H}[bg];"
                 f"[b]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
    else:
        if len(pieces) > 1 and xs:  # the crop follows the face on the edited timeline
            xs = [xs[min(len(xs) - 1, round(src_time(pieces, k * interval) / interval))]
                  for k in range(int(total / interval) + 1)]
        x = crop_x_expr(crop_path(xs, interval, W, crop_w))
        chain = (f"crop=w={crop_w}:h={H}:x='{x}':y=0,"
                 f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
                 f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2")
    # Edit first (pause cuts, teaser in front), then lay out: one layout chain, and crop times follow the edit.
    inputs, pre, v, a = ["-ss", str(cut_s), "-to", str(cut_e), "-i", seg.name], [], "[0:v]", "[0:a]"
    if len(keep) > 1:
        sel = "+".join(f"between(t,{x0},{x1})" for x0, x1 in keep)
        pre += [f"[0:v]select='{sel}',setpts=N/FRAME_RATE/TB[mv]", f"[0:a]aselect='{sel}',asetpts=N/SR/TB[ma]"]
        v, a = "[mv]", "[ma]"
    if teaser:  # its own input: buffering frames from later in the same input would cost GBs of RAM
        ta, tb = teaser
        inputs += ["-ss", str(cut_s + ta), "-to", str(cut_s + tb), "-i", seg.name]
        pre += [f"[1:a]afade=t=out:st={max(0, tb - ta - 0.08):.2f}:d=0.08[ta]",
                f"[1:v][ta]{v}{a}concat=n=2:v=1:a=1[cv][ca]"]
        v, a = "[cv]", "[ca]"
        chain += f",drawbox=x=0:y=0:w=iw:h=ih:color=white@0.6:t=fill:enable='between(t,{tb - ta:.2f},{tb - ta + 0.1:.2f})'"
    show_title = title if st.title_overlay else None
    if words or show_title:
        (job_dir / f"subs_{idx}.ass").write_text(make_ass(remap(words, pieces), st, show_title, total, **ass_layout),
                                                 encoding="utf-8")
        chain += f",subtitles=subs_{idx}.ass"  # relative path: avoids Windows drive-letter escaping in filters
    graph = ";".join(pre + [f"{v}{chain}[v]", f"{a}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]"])
    out = f"clip_{idx}.mp4"
    ffmpeg(*inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[aout]", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "23", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out, cwd=job_dir)
    ffmpeg("-ss", "1", "-i", out, "-frames:v", "1", "-vf", "scale=360:-2", f"thumb_{idx}.jpg", cwd=job_dir)
    return out, mode, total


# ---------- Google Drive (rclone) ----------

def rclone(*args):
    return subprocess.run([RCLONE, *args], check=True, capture_output=True, text=True, timeout=3600).stdout.strip()


def drive_state():
    """'off' (DRIVE_REMOTE not set), 'setup' (rclone or its remote missing) or 'ready'."""
    if not DRIVE_REMOTE:
        return "off"
    try:
        remotes = rclone("listremotes").split()
    except (OSError, subprocess.SubprocessError):
        return "setup"
    return "ready" if DRIVE_REMOTE.split(":")[0] + ":" in remotes else "setup"


def post_text(job, clip):
    """What to paste when uploading: caption, hashtags, then credit to the streamer with a link to the moment."""
    tags = " ".join("#" + h.lstrip("#").replace(" ", "") for h in clip["hashtags"])
    src = (f"https://youtu.be/{job['video_id']}?t={int(clip['start_seconds'])}" if job.get("video_id")
           else job.get("url") or "")
    return f"{clip['caption']}\n\n{tags}\n\ncr: {job.get('channel') or 'YouTube'} ({src})"


def safe_name(s, n=60):
    return re.sub(r'[\\/:*?"<>|\s]+', " ", s or "").strip()[:n].strip() or "clip"


def caption_txt(job, idx, clip, job_dir):
    txt = job_dir / f"clip_{idx}.txt"
    txt.write_text(f"{clip['title']}\n\n{clip.get('post_text') or post_text(job, clip)}", encoding="utf-8")
    return txt


def update_drive_txt(job, clip, job_dir):
    """After the team edits a clip's title/caption, rewrite the .txt beside it on Drive. -> True if it worked."""
    n = int(re.search(r"\d+", clip["file"]).group())
    try:
        rclone("copyto", str(caption_txt(job, n, clip, job_dir)), clip["drive_path"][:-4] + ".txt")
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def upload_to_drive(job, idx, clip, job_dir):
    """Copy the clip + a caption .txt to Drive; return a share link (anyone with the link can view)."""
    if not DRIVE_REMOTE:  # turned off in Pengaturan mid-job: an empty remote would make rclone copy to a local folder
        raise OSError("Google Drive dimatikan di Pengaturan saat job berjalan; clip tetap di server")
    folder = f"{DRIVE_REMOTE}/{job.get('created', '')[:10]} {safe_name(job.get('title'))} [{job['id'][:6]}]"
    base = f"{folder}/{idx:02d} {safe_name(clip['title'])}"
    rclone("copyto", str(job_dir / clip["file"]), base + ".mp4")
    rclone("copyto", str(caption_txt(job, idx, clip, job_dir)), base + ".txt")
    try:
        url = rclone("link", base + ".mp4")
    except subprocess.SubprocessError:  # e.g. a Workspace Drive that blocks link sharing: the copy is still there
        url = ""
    m = re.search(r"(?:id=|/d/)([\w-]+)", url)
    return {"drive_url": url or None, "drive_id": m.group(1) if m else None, "drive_path": base + ".mp4"}


# ---------- job phases ----------

def analyze(job, st):
    job_dir = JOBS_DIR / job["id"]
    step(job, "captions", "Membaca info video dan caption...")
    with yt_dlp.YoutubeDL(ydl_opts(skip_download=True)) as ydl:
        info = ydl.extract_info(job["url"], download=False)
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            raise RuntimeError("Stream ini masih live atau belum mulai. Hanya stream yang sudah selesai yang didukung.")
        job.update(title=info.get("title"), channel=info.get("channel") or info.get("uploader"),
                   video_id=info.get("id"), duration=info.get("duration"))
        lines, words, lang = get_transcript(job, info, ydl)
    if not lines:
        raise RuntimeError("Tidak ada suara/ucapan di video ini.")
    (job_dir / "transcript.json").write_text(json.dumps({"lang": lang, "lines": lines, "words": words}, ensure_ascii=False),
                                             encoding="utf-8")
    msgs, db = [], []
    chat_proc = chat_start(job["url"], job_dir) if st.use_chat and "live_chat" in (info.get("subtitles") or {}) else None
    try:
        if st.use_audio:  # runs while the chat downloads in the background
            step(job, "audio", "Menganalisis audio untuk mencari teriakan dan momen heboh...")
            db = audio_levels(job["url"], job_dir)
        if chat_proc:
            step(job, "chat", "Mengunduh live chat untuk melihat momen yang paling ramai...")
            msgs = chat_finish(chat_proc, job_dir, chat_timeout(job["duration"]), job["id"])
    finally:
        if chat_proc and chat_proc.poll() is None:  # failed or cancelled midway: don't leave the download running
            chat_proc.kill()
    step(job, "picking", f"AI sedang memilih momen dari {len(lines)} baris caption"
         + (f" dan {len(msgs)} pesan chat" if msgs else "") + (", lalu editor AI menyaringnya..." if st.ai_editor else "..."))
    n = min(20, st.max_clips * 2 if st.review else st.max_clips + 3)
    job["candidates"], job["proposed"], job["editor_rejected"] = pick_clips(
        lines, info, st, n, chat_peaks(msgs, job["duration"]), audio_peaks(db), msgs[-1][0] if msgs else None)
    save(job)


def produce(job, st, picks):
    """Render each pick: picks are candidate dicts with 'index' and (possibly user-edited) start/end seconds."""
    job_dir = JOBS_DIR / job["id"]
    all_words = json.loads((job_dir / "transcript.json").read_text(encoding="utf-8"))["words"]
    use_drive = st.upload_drive and drive_state() == "ready"
    job.setdefault("clips", [])
    job["render"] = {"total": len(picks), "done": 0, "since": time.time()}  # the UI estimates the rest from this
    for k, c in enumerate(picks, 1):
        i, tag = len(job["clips"]) + 1, f"Clip {k}/{len(picks)}"
        s, e = c["start_seconds"], c["end_seconds"]
        seg_s, seg_e = max(0.0, s - PAD_BEFORE), min(job.get("duration") or e + PAD_AFTER, e + PAD_AFTER)
        step(job, "downloading", f"{tag}: mengunduh {fmt_ts(s)}-{fmt_ts(e)}")
        seg = download_range(job["url"], seg_s, seg_e, job_dir / f"seg_{i}")
        words = [(ws - seg_s, we - seg_s, t) for ws, we, t in all_words if ws >= seg_s and we <= seg_e]
        if st.subtitles and st.sub_ai_fix and words:
            step(job, "subtitle", f"{tag}: AI merapikan subtitle")
            try:
                words = fix_words(words, job.get("title"), job.get("channel")) or words
            except (anthropic.APIError, RuntimeError, ValueError):  # API failure, no answer, or broken JSON
                pass  # keep YouTube's captions as they are
        # Snapping to sentences may add up to SNAP_SLACK; never cut into the payoff to save those seconds. A longer
        # range typed in by the user is respected. Max 173 + 6.55 stays under YouTube Shorts' 180 s.
        budget = max(st.max_sec, e - s) + SNAP_SLACK
        cut_s, cut_e = refine_bounds(words, s - seg_s, e - seg_s, seg_e - seg_s)
        clip_words = [(ws - cut_s, we - cut_s, t) for ws, we, t in words if cut_s - 0.05 <= ws < cut_e]
        keep = dead_air(words, load_audio(seg), 16000, cut_s, cut_e) if st.cut_silence else None
        teaser = None
        if st.teaser and c.get("teaser_start_seconds") is not None:
            t = snap_teaser(words, c["teaser_start_seconds"] - seg_s, c["teaser_end_seconds"] - seg_s, cut_s, cut_e)
            body = sum(b - a for a, b in keep) if keep else cut_e - cut_s
            if t and body + t[1] - t[0] <= budget:  # the payoff matters more than the teaser: skip it if it won't fit
                teaser = (round(t[0] - cut_s, 2), round(t[1] - cut_s, 2))
        step(job, "rendering", f"{tag}: crop + render video")
        file, crop, length = render(seg, i, clip_words if st.subtitles else [], job_dir, st,
                                    c.get("hook_text") or c["title"], cut_s, cut_e, teaser, keep)
        seg.unlink()
        meta = {key: c[key] for key in ("score", "reason", "title", "caption", "hashtags")} | {
            "hook_text": c.get("hook_text") or c["title"], "candidate": c.get("index"),
            "start_seconds": round(seg_s + cut_s, 2), "end_seconds": round(seg_s + cut_e, 2), "duration": length,
            "teaser": bool(teaser), "pauses_cut": round(cut_e - cut_s - sum(b - a for a, b in keep), 1) if keep else 0.0,
            "file": file, "thumb": f"thumb_{i}.jpg", "crop": crop}
        meta["post_text"] = post_text(job, meta)
        if use_drive:
            meta["drive_pending"] = True  # a cancel or restart mid-upload must not let the sweep delete the only copy
        job["clips"].append(meta)
        save(job)  # before the upload step: a cancel there must not orphan the rendered file
        if use_drive:
            step(job, "uploading", f"{tag}: upload ke Google Drive")
            try:
                meta |= upload_to_drive(job, i, meta, job_dir)
            except (OSError, subprocess.SubprocessError) as err:  # keep the local file so nothing is lost
                meta["drive_error"] = (getattr(err, "stderr", None) or str(err))[-500:]
            else:
                with suppress(OSError):  # small VPS disk: the Drive copy is the keeper now (in use: the sweep gets it)
                    (job_dir / file).unlink()
            meta.pop("drive_pending", None)
        job["render"]["done"] = k
        save(job)


def move_to_drive(job):
    """Upload clips that only exist on this server (e.g. made before Drive was connected), then delete them here."""
    job_dir = JOBS_DIR / job["id"]
    todo = [c for c in job.get("clips") or [] if not c.get("drive_id") and (job_dir / c["file"]).is_file()]
    for k, c in enumerate(todo, 1):
        step(job, "uploading", f"Upload {k}/{len(todo)} ke Google Drive")
        n = int(re.search(r"\d+", c["file"]).group())
        c.update(upload_to_drive(job, n, c, job_dir))
        c.pop("drive_error", None)  # only after success: the sweep keeps clips flagged with it
        c.pop("drive_pending", None)
        with suppress(OSError):  # in use (Windows): unflagged now, so the sweep removes it later
            (job_dir / c["file"]).unlink()
        save(job)
    return len(todo)


def friendly_error(e):
    """The next step for failures the team can fix themselves (shown as the status), else None."""
    t = str(e).lower()
    if isinstance(e, anthropic.RateLimitError):  # before the YouTube checks: its text also says "too many requests"
        return "API Claude sedang membatasi permintaan (rate limit). Tunggu beberapa menit, lalu jalankan lagi."
    cookies = "Upload cookies.txt dari browser yang sudah login YouTube di menu Pengaturan, lalu jalankan lagi."
    if not isinstance(e, anthropic.APIError) and ("not a bot" in t or "http error 429" in t or "too many requests" in t):
        return "YouTube memblokir server ini dan meminta login. " + (
            "cookies.txt yang dipakai mungkin sudah kedaluwarsa. " + cookies.replace("Upload", "Upload ulang")
            if COOKIES_FILE else cookies)
    if "confirm your age" in t or "inappropriate for some users" in t:
        return "Video ini dibatasi umur. " + cookies
    if "members-only" in t or "join this channel" in t:
        return "Video ini khusus member channel. Upload cookies.txt dari akun yang menjadi member, lalu jalankan lagi."
    if "private video" in t:
        return "Video ini privat, jadi tidak bisa diambil."
    if isinstance(e, anthropic.AuthenticationError) or "api_key client option" in t:
        return "API key Claude salah atau belum diisi. Atur di menu Pengaturan."
    if isinstance(e, anthropic.NotFoundError):
        return "Model Claude atau alamat API tidak ditemukan. Cek di menu Pengaturan."
    return None


def start_job(url, st, **extra):
    """Queue a new job (from the form or the channel watcher) and start its thread."""
    job = {"id": uuid.uuid4().hex[:12], "url": url, "created": datetime.now().isoformat(timespec="seconds"),
           "settings": st.model_dump(), "title": None, "status": "queued", "message": "", "clips": [], "error": None,
           **extra}
    save(job)
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return job


def run_job(job, picks=None, upload_only=False):
    """Background thread. upload_only: move existing clips to Drive. Otherwise without picks: analyze, then render
    the best candidates (or stop for review); with picks: render those."""
    job_dir = JOBS_DIR / job["id"]
    job["error"] = None  # a re-run of a failed job must not show the old failure once it succeeds
    try:
        step(job, "queued", UPLOAD_WAIT if upload_only else "Menunggu job sebelumnya selesai...")
        while not _one_job_at_a_time.acquire(timeout=1):
            if job["id"] in _cancelled:
                raise Cancelled()
        job["run_started"] = time.time()  # epoch seconds: the UI shows elapsed time against the server's clock
        job.pop("render", None)
        try:
            if upload_only:
                step(job, "done", f"{move_to_drive(job)} clip dipindahkan ke Google Drive")
                return
            sweep_old_files()
            st = Settings(**(job.get("settings") or {}))
            if picks is None:
                analyze(job, st)
                if job["editor_rejected"]:
                    step(job, "review", f"Editor AI menilai semua {len(job['candidates'])} momen kurang menarik untuk "
                                        "TikTok. Kalau ada yang menurutmu layak, centang lalu klik Render.")
                    return
                if st.review:
                    step(job, "review", "Pilih clip yang mau dibuat, lalu klik Render.")
                    return
                picks = auto_picks(job["candidates"], st)
                if not picks:
                    step(job, "done", f"Tidak ada momen dengan skor ≥ {st.min_score}. Turunkan skor minimum, "
                                      "atau pilih sendiri dari daftar kandidat di bawah.")
                    return
            produce(job, st, picks)
        finally:
            _one_job_at_a_time.release()
        step(job, "done", f"{len(job['clips'])} clip siap")
    except Cancelled:
        step(job, "cancelled", "Dibatalkan")
    except subprocess.CalledProcessError as e:
        err = e.stderr or str(e)
        job["error"] = (err.decode(errors="replace") if isinstance(err, bytes) else err)[-1500:]  # load_audio: bytes
        step(job, "error", f"{Path(e.cmd[0]).stem} gagal")  # "ffmpeg gagal" / "rclone gagal"
    except Exception as e:  # surface any failure to the UI instead of a silent dead job
        job["error"] = f"{type(e).__name__}: {e}"
        step(job, "error", friendly_error(e) or "Gagal")
    finally:
        _cancelled.discard(job["id"])
        prune_cookies()
        for f in [*job_dir.glob("seg_*"), *job_dir.glob("audio.*"), *job_dir.glob("chat.*")]:  # partial downloads
            f.unlink(missing_ok=True)


# ---------- channel watch (Pengaturan > Pantau channel) ----------

# shortcut: YouTube makes a long stream's auto-captions hours after it ends, so a finished stream waits this long
# before its job starts (without captions it would need Whisper, which refuses streams over 2 h); tune if it misses.
WATCH_DELAY = 3 * 3600
_watching = threading.Lock()


def finished_streams(channel):
    """IDs of the channel's newest streams that have ended (newest first)."""
    with yt_dlp.YoutubeDL(ydl_opts(extract_flat=True, playlistend=8)) as y:
        info = y.extract_info(channel + "/streams", download=False)
    return [e["id"] for e in info.get("entries") or []
            if e.get("id") and e.get("duration") and e.get("live_status") not in ("is_live", "is_upcoming")]


def watch_once(now=None):
    """Check every watched channel once. A channel's first check only records what exists, so old streams are
    never clipped; a new finished stream is queued WATCH_DELAY after it is first seen, and stops for review."""
    with _watching:  # a check started by a new channel waits for a running one (which loaded the old channel list)
        now = now or time.time()
        try:
            state = json.loads(WATCH_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        seen, errors = state.setdefault("seen", {}), {}
        channels = load_config().watch_channels
        state["pending"] = {ch: p for ch, p in (state.get("pending") or {}).items() if ch in channels}
        for ch in list(seen):  # a removed channel forgets its streams: re-adding it gets a fresh first look
            if ch not in channels:
                del seen[ch]
        for ch in channels:
            pending = state["pending"].setdefault(ch, {})
            try:
                ids = finished_streams(ch)
            except Exception as e:  # one broken channel must not stop the others
                errors[ch] = friendly_error(e) or f"{type(e).__name__}: {e}"[:300]
                continue
            if ch not in seen:
                seen[ch] = ids
                continue
            for vid in ids:
                if vid in seen[ch]:
                    continue
                if now - pending.setdefault(vid, now) >= WATCH_DELAY:
                    start_job(f"https://www.youtube.com/watch?v={vid}",
                              load_settings().model_copy(update={"review": True}), source="watch")
                    seen[ch].insert(0, vid)
                    del pending[vid]
            seen[ch] = seen[ch][:50]
        state.update(last_check=datetime.now().isoformat(timespec="seconds"), errors=errors)
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        WATCH_FILE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    prune_cookies()


def watch_loop():
    """Background thread started by app.py."""
    while True:
        time.sleep(60)  # first check a minute after start-up, then every watch_minutes
        if load_config().watch_channels:
            with suppress(Exception):  # never let the watcher thread die
                watch_once()
        time.sleep(max(0, load_config().watch_minutes * 60 - 60))
