"""Claude prompts and schemas for clip selection, editor review, and subtitle cleanup."""
import os

import anthropic
from pydantic import BaseModel

import jobs
from signals import fmt_ts, timeline
from subtitles import apply_fixes, clean_clips, parse_ts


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




def ask(prompt, schema, effort="high"):
    # Opus 5.5 always thinks and max_tokens caps thinking + answer together; streaming lets the cap be high
    # (the SDK refuses large max_tokens on non-streaming calls).
    with anthropic.Anthropic().beta.messages.stream(
        model=os.environ.get("CLAUDE_MODEL", "claude-opus-5-5"),
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # retry on another model if a safety classifier refuses
        max_tokens=64000,
        output_config={"effort": effort},  # type: ignore[arg-type]
        messages=[{"role": "user", "content": prompt}],
        output_format=schema,
    ) as stream:
        resp = stream.get_final_message()
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise RuntimeError(f"AI tidak mengembalikan jawaban (stop_reason={resp.stop_reason})")
    return resp.parsed_output


def pick_clips(lines, info, st, n, chat=(), loud=(), chat_until=None, job_id=None):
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
    if job_id:
        jobs.check_cancel(job_id)
    windows = "\n".join(
        f"### Candidate {i}: {fmt_ts(c['start_seconds'])}-{fmt_ts(c['end_seconds'])} (first pass: {c['reason']})\n"
        + "\n".join(t for s, t in events if c["start_seconds"] - 20 <= s <= c["end_seconds"] + 20)
        for i, c in enumerate(cands))
    try:
        review = ask(EDITOR_PROMPT.format(**meta, windows=windows), Review)
    except (anthropic.APIError, RuntimeError, ValueError):  # keep the paid first-pass candidates if editor fails
        return cands, len(cands), False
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
    for job in jobs.all():
        rated += [(job.get("created") or "", c) for c in job.get("clips") or [] if c.get("rating")]
    return [c for _, c in sorted(rated, key=lambda r: r[0], reverse=True)[:limit]]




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


