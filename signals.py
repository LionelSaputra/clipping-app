"""Caption parsing, live-chat peaks, audio loudness peaks, and timeline formatting."""
import json
import re
import subprocess
from statistics import median

import numpy as np

PREF_LANGS = ["id", "en"]
SR_LEVELS = 4000  # Hz; plenty for a loudness curve
LAUGH_RE = re.compile(r"wk|awok|kwk|haha|hehe|hihi|xixi|lol|lmao|ngakak|kocak|😂|🤣|tears_of_joy|rolling_on_the_floor", re.I)
EMOTE_ONLY_RE = re.compile(r"^(\s*:[^:\s]+:)+\s*$")  # ":_gege::_gege:" carries no meaning for the AI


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
        if all("tOffsetMs" not in s for s in segs):  # manual captions: no per-word timing
            toks = "".join(s["utf8"] for s in segs).split()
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




def load_audio(path):
    """16 kHz mono float32 via ffmpeg (faster-whisper's own PyAV decoder breaks with newer `av` releases)."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)




def chat_timeout(duration):
    return 120 + (duration or 3600) / 10  # shortcut: long, busy streams get partial chat; raise if peaks look thin




def parse_chat(lines):
    """yt-dlp live_chat JSON lines -> [(seconds, message)]."""
    out = []
    for line in (lines.splitlines() if isinstance(lines, str) else lines):
        try:
            action = json.loads(line)["replayChatItemAction"]
            sec = int(action["videoOffsetTimeMsec"]) / 1000
        except (ValueError, KeyError, TypeError):
            continue
        if sec < 0:  # pre-stream waiting-room chat cannot match any clip timestamp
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
    n_windows = max(1, int(msgs[-1][0] // window) + 1)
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




def timeline(lines, chat=(), loud=()):
    """Transcript lines with chat and loudness peaks inline at their time (listed separately, the AI misplaced them)."""
    ev = [(s, f"[{fmt_ts(s)}] {t}") for s, _, t in lines]
    ev += [(s, f"[{fmt_ts(s)}] >>> CHAT REACTION ({fmt_ts(s)}-{fmt_ts(s + 30)}): {d}") for s, d in chat]
    ev += [(s, f"[{fmt_ts(s)}] >>> LOUD MOMENT ({fmt_ts(s)}-{fmt_ts(s + 10)}): {d}") for s, d in loud]
    return sorted(ev, key=lambda e: e[0])


