"""Clip timing cleanup, sentence snapping, pause cutting, and ASS subtitle rendering."""
import re
from types import SimpleNamespace

import numpy as np

OUT_W, OUT_H = 1080, 1920
_DEFAULT_SUB = SimpleNamespace(sub_size=88, sub_color="#FFFF00", sub_position="bottom", sub_words=3, sub_upper=True)


def parse_ts(s):
    """'1:02:03' / '2:03' / '123.5' -> seconds, or None if unreadable."""
    try:
        return float(sum(float(p) * 60 ** i for i, p in enumerate(reversed(str(s).strip(" []").split(":")))))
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

    starts = [(k, w) for k, w in enumerate(words) if want_s - 3 <= w[0] <= want_s + 2 and starts_sentence(k)]
    first = (min(starts, key=lambda kw: abs(kw[1][0] - want_s)) if starts
             else next(((k, w) for k, w in enumerate(words) if want_s - 0.6 <= w[0] <= want_s + 2), None))
    if first:
        fk, fw = first
        prev_end = words[fk - 1][1] if fk > 0 else 0.0
        start = max(0.0, min(fw[0], prev_end), fw[0] - pre)
    else:
        start = max(0.0, want_s)

    ends = [(k, w) for k, w in enumerate(words) if w[1] > start + 5 and want_e - 4 <= w[1] <= want_e + 3
            and (SENT_END.search(w[2]) or (k + 1 < len(words) and words[k + 1][0] - w[1] > 0.6))]
    if ends:
        last = min(ends, key=lambda kw: abs(kw[1][1] - want_e))
    else:
        inside = [(k, w) for k, w in enumerate(words) if max(start, want_e - 4) < w[1] <= want_e + 1]
        last = inside[-1] if inside else None
    if last:
        lk, lw = last
        next_start = words[lk + 1][0] if lk + 1 < len(words) else seg_len
        end = min(seg_len, max(lw[1], next_start), lw[1] + post)
    else:
        end = min(seg_len, want_e)
    if end - start < 5:
        return want_s, want_e  # degenerate; keep the AI's cut
    return round(start, 2), round(end, 2)


def snap_teaser(words, ts, te, cut_s, cut_e):
    """The AI's whole-second teaser -> (start, end) on word edges, 1.2-4 s, inside the clip and not at its very start."""
    ts, te = max(ts, cut_s), min(te, cut_e)
    inside = [(k, w) for k, w in enumerate(words) if w[0] >= ts - 0.7 and w[1] <= te + 1.0]
    if inside:
        fk, fw = inside[0]
        prev_end = words[fk - 1][1] if fk > 0 else cut_s
        a = max(cut_s, min(fw[0], prev_end), fw[0] - 0.1)
        ends = [min(cut_e, max(w[1], words[k + 1][0] if k + 1 < len(words) else cut_e), w[1] + 0.25)
                for k, w in inside if w[1] <= a + 4]
        ends = [e for e in ends if e <= a + 4]
        b = min(ends[-1] if ends else min(te, a + 4), cut_e)
    else:
        a, b = ts, min(te, ts + 4, cut_e)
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
        out += [(round(off + max(0.0, s - a), 2), round(off + min(e, b) - a, 2), t)
                for s, e, t in words if a <= s < b or (a - 0.05 <= s < a and e > a + 0.02)]
        off += b - a
    return out


def src_time(pieces, t):
    """Output time -> clip-relative source time."""
    for a, b in pieces:
        if t < b - a:
            return a + t
        t -= b - a
    return pieces[-1][1]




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
    t = EMOJI_RE.sub("", t)  # burned-in fonts have no colour emoji; they render as broken boxes
    return " ".join(t.split()).replace("\\", "/").replace("{", "(").replace("}", ")")  # newlines/braces break ASS lines/tags


def bgr(hex_color):
    """'#RRGGBB' -> ASS colour order 'BBGGRR'."""
    return (hex_color[5:7] + hex_color[3:5] + hex_color[1:3]).upper()


SUB_POS = {"bottom": (2, 520), "middle": (5, 0), "top": (8, 480)}  # (ASS alignment, MarginV) clear of TikTok's UI
EMPH_COLOR = "#3CFF5A"  # punch words; differs from the default yellow current-word highlight


def make_ass(words, st=None, title=None, end=0.0, max_gap=0.6, title_y=200, sub_pos=None, cut=None):
    """Karaoke-style subs (current word highlighted) plus an optional title box at the top."""
    st = st or _DEFAULT_SUB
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
        if cur and (len(cur) == st.sub_words or w[0] - cur[-1][1] > max_gap
                    or (cut is not None and cur[-1][0] < cut - 1e-6 <= w[0])):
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


