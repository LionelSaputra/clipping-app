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
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import truststore

truststore.inject_into_ssl()  # use the OS cert store (works behind antivirus HTTPS scanning, e.g. Avast)

import anthropic
import httpx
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


if not os.environ.get("CLIPPER_NO_DOTENV"):
    _load_dotenv()
_ENV0 = dict(os.environ)  # .env + the real environment: what a setting cleared on the Pengaturan page falls back to

import jobs  # noqa: E402 - after .env, so jobs.DIR sees a JOBS_DIR set there
from jobs import Cancelled, check_cancel, save, step  # noqa: E402

import ai_select  # noqa: E402
import framing  # noqa: E402
from ai_select import Clip, ClipList, Review, Verdict, apply_verdicts, fix_words, pick_clips, taste  # noqa: E402
from framing import (  # noqa: E402
    crop_path, crop_x_expr, facecam, ffmpeg, has_audio, is_group_shot, pick_layout, render,
)
from signals import (  # noqa: E402
    SR_LEVELS, audio_peaks, chat_peaks, chat_timeout, fmt_ts, load_audio, parse_chat, parse_json3, pick_track,
)
from subtitles import (  # noqa: E402
    EMPH_COLOR, SNAP_SLACK, apply_fixes, ass_text, ass_time, auto_picks, bgr, clean_clips, dead_air, make_ass,
    parse_ts, refine_bounds, remap, snap_teaser, src_time,
)

SETTINGS_FILE = jobs.DIR / "_settings.json"
CONFIG_FILE = jobs.DIR / "_config.json"  # server settings from the Pengaturan page (holds the API key: jobs/ is gitignored)
# each upload gets a new name: yt-dlp writes its cookie jar back to the file it read, so a run still open on the old
# file must not overwrite a fresh upload
COOKIES_DIR = jobs.DIR / "_cookies"
WATCH_FILE = jobs.DIR / "_watch.json"
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")  # only for videos without YouTube captions
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_CHUNK_SEC = 1200  # 20-min mono 16 kHz 32 kbps MP3 ≈ 4.8 MB, well under Groq's 25 MB limit
RCLONE = os.environ.get("RCLONE", "rclone")  # full path when rclone is not on this process's PATH
PAD_BEFORE, PAD_AFTER = 3.0, 4.0  # extra seconds downloaded around a clip so the cut can snap to a sentence
# shortcut: Whisper loads the whole audio into RAM (~0.23 GB per hour, briefly twice that) and runs ~realtime on 2
# cores, so longer caption-less videos are refused; raise it on a bigger server or transcribe in chunks.
MAX_WHISPER_SEC = 2 * 3600

_one_job_at_a_time = threading.Lock()  # 2-core VPS: never run two jobs in parallel


# ---------- settings ----------

class Settings(BaseModel):
    max_clips: int = Field(default=5, ge=1, le=15)
    min_sec: int = Field(default=20, ge=10, le=170)
    max_sec: int = Field(default=60, ge=20, le=173)  # + sentence snapping (SNAP_SLACK) stays within Shorts' 180 s
    min_score: int = Field(default=60, ge=0, le=100)
    instructions: str = Field(default="", max_length=500)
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
    sub_size: int = Field(default=88, ge=40, le=140)
    sub_color: str = Field(default="#FFFF00", pattern=r"^#[0-9a-fA-F]{6}$")  # strict: it is written into the .ass file
    sub_position: Literal["bottom", "middle", "top"] = "bottom"
    sub_words: int = Field(default=3, ge=1, le=6)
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
    jobs.atomic_write(SETTINGS_FILE, st.model_dump_json(indent=1))


class Config(BaseModel):
    """Server settings shared by the team (Pengaturan page). An empty field falls back to .env."""
    anthropic_api_key: str = Field(default="", max_length=300)
    anthropic_base_url: str = Field(default="", max_length=300, pattern=r"^(https?://\S+)?$")
    claude_model: str = Field(default="", max_length=100, pattern=r"^([\w.:@/-]+)?$")
    groq_api_key: str = Field(default="", max_length=300)
    # passed to rclone as an argument, so it must never start with "-"
    drive_remote: str = Field(default="", max_length=200, pattern=r"^(\w[\w .-]*:[^\r\n]*)?$")
    keep_days: float | None = Field(default=None, ge=0.5, le=60)
    watch_channels: list[str] = Field(default_factory=list, max_length=10)
    watch_minutes: int = Field(default=30, ge=10, le=1440)


CONFIG_ENV = {"anthropic_api_key": "ANTHROPIC_API_KEY", "anthropic_base_url": "ANTHROPIC_BASE_URL",
              "claude_model": "CLAUDE_MODEL", "groq_api_key": "GROQ_API_KEY",
              "drive_remote": "DRIVE_REMOTE", "keep_days": "KEEP_DAYS"}


def load_config():
    try:
        return Config.model_validate_json(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Config()


def save_config(cfg):
    jobs.atomic_write(CONFIG_FILE, cfg.model_dump_json(indent=1), mode=0o600)  # API key: owner-only on VPS
    prune_cookies()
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
    """Make the Pengaturan values live: the Anthropic/Groq clients read os.environ, the rest reads these globals."""
    global COOKIES_FILE, DRIVE_REMOTE, KEEP_DAYS
    cfg = cfg or load_config()
    for field, env in CONFIG_ENV.items():
        v = getattr(cfg, field)
        v = str(v) if v not in ("", None) else _ENV0.get(env)
        if v:
            os.environ[env] = v
        else:
            os.environ.pop(env, None)
    COOKIES_FILE = str(uploaded_cookies() or "") or _ENV0.get("COOKIES_FILE")
    DRIVE_REMOTE = os.environ.get("DRIVE_REMOTE", "").rstrip("/")
    KEEP_DAYS = float(os.environ.get("KEEP_DAYS", 3))


apply_config()


# ---------- disk ----------

def sweep_old_files():
    """Free disk: delete videos older than KEEP_DAYS but keep job.json, transcripts, thumbnails and captions.

    A clip whose Drive upload failed is kept until it is moved ("Pindahkan ke Google Drive"): it has no other copy."""
    cutoff = time.time() - KEEP_DAYS * 86400
    for d in jobs.DIR.iterdir():
        if not d.is_dir():
            continue
        try:
            j = jobs.load(d.name)
            if j.get("status") and j.get("status") not in jobs.IDLE:
                continue
            failed = {c.get("file") for c in j.get("clips") or []
                      if c.get("drive_error") or c.get("drive_pending")}
        except (jobs.NotFound, OSError, ValueError):  # _cookies, or a corrupt job.json: nothing to protect
            failed = set()
        with suppress(OSError):  # job deleted mid-sweep
            for f in list(d.iterdir()):
                with suppress(OSError):  # file in use (Windows: being downloaded or scanned): the next sweep gets it
                    if f.name not in failed and f.suffix not in (".json", ".jpg", ".txt") and f.stat().st_mtime < cutoff:
                        f.unlink(missing_ok=True)


# ---------- captions ----------

def ydl_opts(**extra) -> Any:
    # YouTube needs a JS runtime to solve its download challenge; without one downloads crawl or fail.
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "js_runtimes": {"deno": {}, "node": {}}}
    if COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
    opts.update(extra)
    return opts




def _audio_duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.strip()
        return float(out) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def transcribe_groq(audio_path, job_id=None):
    """Transcribe audio via Groq Whisper API in 20-min MP3 chunks (~4.8 MB each) -> (lines, words)."""
    audio_path = Path(audio_path)
    d = audio_path.parent
    for old in d.glob("chunk_*.mp3"):
        with suppress(OSError):
            old.unlink(missing_ok=True)
    lines, words, offset = [], [], 0.0
    headers = {"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"}
    form = {"model": GROQ_WHISPER_MODEL, "response_format": "verbose_json",
            "timestamp_granularities[]": ["word", "segment"]}
    try:
        if job_id:
            check_cancel(job_id)
        ffmpeg("-i", audio_path.name, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
               "-f", "segment", "-segment_time", str(GROQ_CHUNK_SEC), "-reset_timestamps", "1",
               "chunk_%03d.mp3", cwd=d)
        with httpx.Client(timeout=300) as client:
            for chunk in sorted(d.glob("chunk_*.mp3")):
                r = None
                for attempt in range(7):  # retry Groq 429 up to 6 times so long streams don't lose earlier chunks
                    if job_id:
                        check_cancel(job_id)
                    with chunk.open("rb") as fh:
                        r = client.post(GROQ_URL, headers=headers, data=form,
                                        files={"file": (chunk.name, fh, "audio/mpeg")})
                    if r.status_code != 429 or attempt == 6:
                        break
                    try:
                        wait = max(1.0, float(r.headers.get("retry-after") or 10))
                    except ValueError:
                        wait = 10.0
                    if wait > 120:  # hourly/daily quota exhausted: fail fast instead of blocking the server for hours
                        break
                    rem = wait
                    while rem > 0:
                        if job_id:
                            check_cancel(job_id)
                        step_s = min(1.0, rem)
                        time.sleep(step_s)
                        rem -= step_s
                assert r is not None
                r.raise_for_status()
                data = r.json()
                chunk_lines = []
                for s in data.get("segments") or []:
                    txt = (s.get("text") or "").strip()
                    if txt:
                        chunk_lines.append((round(offset + float(s["start"]), 3),
                                            round(offset + float(s["end"]), 3), txt))
                lines += chunk_lines
                raw_words = [w for w in data.get("words") or [] if (w.get("word") or "").strip()]
                if raw_words:
                    words += [(round(offset + float(w["start"]), 3),
                               round(offset + float(w["end"]), 3), w["word"].strip()) for w in raw_words]
                else:
                    for s0, s1, txt in chunk_lines:
                        toks = txt.split()
                        each = (s1 - s0) / max(1, len(toks))
                        words += [(round(s0 + k * each, 3), round(s0 + (k + 1) * each, 3), w)
                                  for k, w in enumerate(toks)]
                dur = data.get("duration") or _audio_duration(chunk) or float(GROQ_CHUNK_SEC)
                offset += float(dur)
    finally:
        for chunk in d.glob("chunk_*.mp3"):
            with suppress(OSError):
                chunk.unlink(missing_ok=True)
    return lines, words


def get_transcript(job, info, ydl):
    """-> (lines for the AI, timed words for subtitles and cuts, language). YouTube captions first, Whisper as fallback."""
    lang, formats = pick_track(info)
    fmt = next((f for f in formats or [] if f.get("ext") == "json3"), None)
    if fmt:
        lines, words = parse_json3(json.loads(ydl.urlopen(fmt["url"]).read().decode("utf-8")))
        if words:
            return lines, words, (lang or "").split("-")[0]
    use_groq = bool(os.environ.get("GROQ_API_KEY"))
    if not use_groq and (info.get("duration") or 0) > MAX_WHISPER_SEC:
        raise RuntimeError(f"Video ini tidak punya caption YouTube dan lebih dari {MAX_WHISPER_SEC // 3600} jam. "
                           "Transkripsi seluruh audio di CPU terlalu lama dan bisa menghabiskan RAM server.")
    msg = ("Video tidak punya caption YouTube; mentranskripsi audio via Groq Whisper (cepat)..." if use_groq
           else "Video tidak punya caption YouTube; mentranskripsi seluruh audio (lambat)...")
    step(job, "transcribing", msg)
    d = jobs.DIR / job["id"]
    hooks = [lambda _: check_cancel(job["id"])]
    with yt_dlp.YoutubeDL(ydl_opts(format="bestaudio", outtmpl=str(d / "audio.%(ext)s"), progress_hooks=hooks)) as y:
        y.download([job["url"]])
    audio = next(d.glob("audio.*"))
    if use_groq:
        lines, words = transcribe_groq(audio, job["id"])
        return lines, words, None
    segs, _ = whisper(WHISPER_MODEL).transcribe(load_audio(audio), vad_filter=True, word_timestamps=True,
                                                condition_on_previous_text=False)  # stops repetition loops
    lines, words = [], []
    for s in segs:  # the transcription itself runs here (lazy generator), so this is where a cancel can land
        check_cancel(job["id"])
        lines.append((s.start, s.end, s.text.strip()))
        words += [(w.start, w.end, w.word.strip()) for w in s.words or [] if w.word.strip()]
    return lines, words, None  # audio.* stays for audio_levels; run_job's cleanup removes it otherwise


@functools.cache  # loaded once; only WHISPER_MODEL is ever asked for, so one model stays in RAM
def whisper(name):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device="cpu", compute_type="int8")




# ---------- live chat (audience reactions) ----------

CHAT_CMD = "import sys, truststore; truststore.inject_into_ssl(); import yt_dlp; sys.exit(yt_dlp.main(sys.argv[1:]))"
def chat_start(url, job_dir):
    """Start downloading the live-chat replay in a subprocess (yt-dlp's chat download has no time limit of its own)."""
    args = [sys.executable, "-c", CHAT_CMD, "--skip-download", "--write-subs", "--sub-langs", "live_chat",
            "--js-runtimes", "deno", "--js-runtimes", "node", "-q", "--no-warnings", "-o", str(job_dir / "chat")]
    if COOKIES_FILE:
        args += ["--cookies", COOKIES_FILE]
    return subprocess.Popen(args + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def chat_finish(proc, job_dir, timeout, job_id=None):
    """Wait for chat_start's download -> [(seconds, text)]. On timeout keep whatever part was downloaded."""
    deadline = time.time() + timeout
    while proc.poll() is None and time.time() < deadline:
        check_cancel(job_id)  # analyze's finally kills the download
        time.sleep(1)
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    msgs = []
    for f in job_dir.glob("chat.live_chat.json*"):
        with f.open(encoding="utf-8", errors="ignore") as fh:
            msgs += parse_chat(fh)
        f.unlink()
    return sorted(msgs)




# ---------- loudness (screams, laughter, loud game action) ----------


def audio_levels(url, job_dir, job_id=None):
    """Loudness in dB for every second of the stream, from its audio track only (~60 MB per hour of stream)."""
    if not (audio := next(job_dir.glob("audio.*"), None)):  # Whisper's fallback may have downloaded it already
        hooks = [lambda _: check_cancel(job_id)] if job_id else []
        with yt_dlp.YoutubeDL(ydl_opts(format="bestaudio[ext=m4a]/bestaudio",
                                       outtmpl=str(job_dir / "audio.%(ext)s"), progress_hooks=hooks)) as y:
            y.download([url])
        audio = next(job_dir.glob("audio.*"))
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", str(audio), "-f", "s16le", "-ac", "1",
                          "-ar", str(SR_LEVELS), "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    db = []
    try:
        assert p.stdout is not None
        while chunk := p.stdout.read(60 * SR_LEVELS * 2):  # a minute at a time: a 6-hour stream stays small in RAM
            if job_id:
                check_cancel(job_id)
            x = np.frombuffer(chunk[: len(chunk) // (2 * SR_LEVELS) * 2 * SR_LEVELS], np.int16).astype(np.float32)
            db += (10 * np.log10((x.reshape(-1, SR_LEVELS) ** 2).mean(axis=1) + 1e-9)).round(1).tolist()
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
    audio.unlink()
    return db




# ---------- framing ----------

def download_range(url, start, end, out_stem):
    for p in out_stem.parent.glob(out_stem.name + ".*"):  # a hard crash can leave a stale seg_* that yt-dlp would skip
        p.unlink(missing_ok=True)
    opts = ydl_opts(
        format="bv*+ba/b",
        # HLS first: small segments, so ffmpeg fetches only the clip. Plain https streams are throttled to
        # ~playback speed and ffmpeg must read everything before the start time. H.264 decodes cheaply on 2 cores.
        format_sort=["proto:m3u8", "res:1080", "vcodec:h264", "acodec:aac"],
        outtmpl=str(out_stem) + ".%(ext)s",
        download_ranges=yt_dlp.utils.download_range_func(None, [(start, end)]),  # type: ignore[attr-defined]
        force_keyframes_at_cuts=True,
        external_downloader_args={"ffmpeg_o": ["-preset", "ultrafast", "-crf", "18"]},
        merge_output_format="mp4",
    )
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    return next(p for p in out_stem.parent.glob(out_stem.name + ".*") if p.suffix in (".mp4", ".mkv", ".webm"))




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
    n = int(re.findall(r"\d+", clip["file"])[0])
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
    with suppress(OSError, subprocess.SubprocessError):  # the video is already on Drive; a failed .txt can be retried on edit
        rclone("copyto", str(caption_txt(job, idx, clip, job_dir)), base + ".txt")
    try:
        url = rclone("link", base + ".mp4")
    except subprocess.SubprocessError:  # e.g. a Workspace Drive that blocks link sharing: the copy is still there
        url = ""
    m = re.search(r"(?:id=|/d/)([\w-]+)", url)
    return {"drive_url": url or None, "drive_id": m.group(1) if m else None, "drive_path": base + ".mp4"}


# ---------- job phases ----------

def analyze(job, st):
    job_dir = jobs.DIR / job["id"]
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
            db = audio_levels(job["url"], job_dir, job["id"])
        if chat_proc:
            step(job, "chat", "Mengunduh live chat untuk melihat momen yang paling ramai...")
            msgs = chat_finish(chat_proc, job_dir, chat_timeout(job["duration"]), job["id"])
    finally:
        if chat_proc and chat_proc.poll() is None:  # failed or cancelled midway: don't leave the download running
            chat_proc.kill()
            chat_proc.wait()
    step(job, "picking", f"AI sedang memilih momen dari {len(lines)} baris caption"
         + (f" dan {len(msgs)} pesan chat" if msgs else "") + (", lalu editor AI menyaringnya..." if st.ai_editor else "..."))
    n = min(20, st.max_clips * 2 if st.review else st.max_clips + 3)
    job["candidates"], job["proposed"], job["editor_rejected"] = pick_clips(
        lines, info, st, n, chat_peaks(msgs, job["duration"]), audio_peaks(db), msgs[-1][0] if msgs else None,
        job_id=job["id"])
    save(job)


def produce(job, st, picks):
    """Render each pick: picks are candidate dicts with 'index' and (possibly user-edited) start/end seconds."""
    job_dir = jobs.DIR / job["id"]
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
        seg_audio = has_audio(seg)
        keep = dead_air(words, load_audio(seg), 16000, cut_s, cut_e) if st.cut_silence and seg_audio else None
        teaser = None
        if st.teaser and c.get("teaser_start_seconds") is not None:
            t = snap_teaser(words, c["teaser_start_seconds"] - seg_s, c["teaser_end_seconds"] - seg_s, cut_s, cut_e)
            body = sum(b - a for a, b in keep) if keep else cut_e - cut_s
            if t and body + t[1] - t[0] <= budget:  # the payoff matters more than the teaser: skip it if it won't fit
                teaser = (round(t[0] - cut_s, 2), round(t[1] - cut_s, 2))
        step(job, "rendering", f"{tag}: crop + render video")
        file, crop, length = render(seg, i, clip_words if st.subtitles else [], job_dir, st,
                                    c.get("hook_text") or c["title"], cut_s, cut_e, teaser, keep, audio=seg_audio)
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
                raw_err = getattr(err, "stderr", None) or str(err)
                meta["drive_error"] = (raw_err.decode(errors="replace") if isinstance(raw_err, bytes) else raw_err)[-500:]
            else:
                with suppress(OSError):  # small VPS disk: the Drive copy is the keeper now (in use: the sweep gets it)
                    (job_dir / file).unlink()
            meta.pop("drive_pending", None)
        job["render"]["done"] = k
        save(job)


def pending_drive_clips(job, job_dir):
    return [c for c in job.get("clips") or []
            if not c.get("drive_path") and not c.get("drive_id") and (job_dir / c["file"]).is_file()]


def move_to_drive(job):
    """Upload clips that only exist on this server (e.g. made before Drive was connected), then delete them here."""
    job_dir = jobs.DIR / job["id"]
    todo = pending_drive_clips(job, job_dir)
    for k, c in enumerate(todo, 1):
        step(job, "uploading", f"Upload {k}/{len(todo)} ke Google Drive")
        n = int(re.findall(r"\d+", c["file"])[0])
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
    if isinstance(e, httpx.HTTPStatusError):
        if e.response.status_code == 401:
            return "API key Groq salah. Atur di menu Pengaturan."
        if e.response.status_code == 429:
            return "Batas gratis Groq Whisper tercapai. Tunggu beberapa saat atau gunakan tier berbayar."
    cookies = "Upload cookies.txt dari browser yang sudah login YouTube di menu Pengaturan, lalu jalankan lagi."
    if not isinstance(e, (anthropic.APIError, httpx.HTTPStatusError)) and ("not a bot" in t or "http error 429" in t or "too many requests" in t):
        return "YouTube memblokir server ini dan meminta login. " + (
            "cookies.txt yang dipakai mungkin sudah kedaluwarsa. " + cookies.replace("Upload", "Upload ulang")
            if COOKIES_FILE else cookies)
    if "confirm your age" in t or "inappropriate for some users" in t:
        return "Video ini dibatasi umur. " + cookies
    if "members-only" in t or "join this channel" in t:
        return "Video ini khusus member channel. Upload cookies.txt dari akun yang menjadi member, lalu jalankan lagi."
    if "private video" in t:
        return "Video ini privat, jadi tidak bisa diambil."
    if isinstance(e, anthropic.AuthenticationError) or "api_key client option" in t or "could not resolve authentication method" in t:
        return "API key Claude salah atau belum diisi. Atur di menu Pengaturan."
    if isinstance(e, anthropic.NotFoundError):
        return "Model Claude atau alamat API tidak ditemukan. Cek di menu Pengaturan."
    return None


def start_job(url, st, **extra):
    """Queue a new job (from the form or the channel watcher) and start its thread."""
    return jobs.create(url, st.model_dump(), run_job, **extra)


def run_job(job, picks=None, upload_only=False):
    """Background thread. upload_only: move existing clips to Drive. Otherwise without picks: analyze, then render
    the best candidates (or stop for review); with picks: render those."""
    job_dir = jobs.DIR / job["id"]
    job["error"] = None  # a re-run of a failed job must not show the old failure once it succeeds
    try:
        while not _one_job_at_a_time.acquire(timeout=1):
            check_cancel(job["id"])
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
                check_cancel(job["id"])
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
        prune_cookies()
        for f in [*job_dir.glob("seg_*"), *job_dir.glob("audio.*"), *job_dir.glob("chunk_*.mp3"), *job_dir.glob("chat.*")]:  # partial downloads
            with suppress(OSError):
                f.unlink(missing_ok=True)


# ---------- channel watch (Pengaturan > Pantau channel) ----------

# shortcut: YouTube makes a long stream's auto-captions hours after it ends, so a finished stream waits this long
# before its job starts (without captions it would need Whisper, which refuses streams over 2 h); tune if it misses.
WATCH_DELAY = 3 * 3600
GROQ_WATCH_DELAY = 10 * 60  # with Groq Whisper we don't have to wait hours for YouTube's auto-captions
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
        delay = GROQ_WATCH_DELAY if os.environ.get("GROQ_API_KEY") else WATCH_DELAY
        existing = {j.get("video_id") or (m.group(1) if (m := re.search(r"[?&]v=([\w-]{11})", j.get("url") or "")) else None)
                    for j in jobs.all() if j.get("status") not in ("error", "cancelled")}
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
            for old_vid in list(pending):
                if old_vid not in ids:
                    del pending[old_vid]
            for vid in ids:
                if vid in seen[ch]:
                    continue
                if vid in existing:
                    seen[ch].insert(0, vid)
                    pending.pop(vid, None)
                    continue
                if now - pending.setdefault(vid, now) >= delay:
                    start_job(f"https://www.youtube.com/watch?v={vid}",
                              load_settings().model_copy(update={"review": True}), source="watch")
                    seen[ch].insert(0, vid)
                    del pending[vid]
            seen[ch] = seen[ch][:50]
        state.update(last_check=datetime.now().isoformat(timespec="seconds"), errors=errors)
        jobs.atomic_write(WATCH_FILE, json.dumps(state, indent=1))
    prune_cookies()


def watch_loop():
    """Background thread started by app.py."""
    while True:
        time.sleep(60)  # first check a minute after start-up, then every watch_minutes
        if load_config().watch_channels:
            with suppress(Exception):  # never let the watcher thread die
                watch_once()
        time.sleep(max(0, load_config().watch_minutes * 60 - 60))
