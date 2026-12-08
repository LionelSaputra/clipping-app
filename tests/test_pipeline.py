import jobs
from pipeline import ass_time, clean_clips, crop_path, crop_x_expr, make_ass, parse_json3, pick_track


def test_parse_json3_words_and_lines():
    data = {"events": [
        {"tStartMs": 1000, "dDurationMs": 4000,
         "segs": [{"utf8": "Burhan"}, {"utf8": " besok", "tOffsetMs": 500}, {"utf8": " nikah", "tOffsetMs": 900}]},
        {"tStartMs": 1500, "dDurationMs": 10, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 6000, "dDurationMs": 2000, "segs": [{"utf8": "[tertawa]"}]},
        {"tStartMs": 9000, "dDurationMs": 1000},
    ]}
    lines, words = parse_json3(data)
    assert lines == [(1.0, 5.0, "Burhan besok nikah"), (6.0, 8.0, "[tertawa]")]  # tags stay for the AI
    assert [w[2] for w in words] == ["Burhan", "besok", "nikah"]  # ...but not in subtitles
    assert words[0] == (1.0, 1.5, "Burhan") and words[1][0] == 1.5 and words[2][0] == 1.9
    assert words[2][1] < 5.0  # last word ends after ~its spoken length, not at the end of the caption line


def test_parse_json3_manual_captions_spread_words():
    _, words = parse_json3({"events": [
        {"tStartMs": 0, "dDurationMs": 3000, "segs": [{"utf8": "satu dua tiga"}]},
        {"tStartMs": 4000, "dDurationMs": 2000, "segs": [{"utf8": "empat "}, {"utf8": "lima"}]},
    ]})
    assert [(w[0], w[2]) for w in words] == [(0.0, "satu"), (1.0, "dua"), (2.0, "tiga"), (4.0, "empat"), (5.0, "lima")]


def test_pick_track_prefers_word_timed_auto_captions():
    assert pick_track({"subtitles": {"en": [1]}, "automatic_captions": {"id-orig": [2]}})[0] == "id-orig"
    assert pick_track({"subtitles": {"live_chat": [0], "en": [1]}, "automatic_captions": {"fr": [3]}})[0] == "en"
    assert pick_track({}) == (None, None)


def clip(s, e, score):
    return {"start_seconds": s, "end_seconds": e, "score": score}


def test_clean_clips_clamps_and_drops_overlaps():
    out = clean_clips([clip(100, 160, 50), clip(120, 180, 90), clip(-5, 200, 70), clip(500, 505, 99)], 5, 400)
    assert [(c["start_seconds"], c["end_seconds"]) for c in out] == [(0.0, 90.0), (120, 180)]


def test_parse_ts():
    from pipeline import parse_ts
    assert parse_ts("0:19:16") == 1156 and parse_ts("[0:19:16]") == 1156 and parse_ts("19:16") == 1156
    assert parse_ts("1156.5") == 1156.5 and parse_ts("jam 7") is None


def test_crop_path_stays_in_bounds_and_ignores_jitter():
    W, cw = 1920, 1080
    xs = [None, 300, 310, 295, None, 1800, 1800, 1800, 1800, 1800]
    path = crop_path(xs, 0.5, W, cw)
    assert all(0 <= x <= W - cw and x % 2 == 0 for _, x in path)
    assert path[0] == (0, 0) and path[-1][1] == W - cw and len(path) == 2
    assert crop_path([None, None], 0.5, W, cw) == [(0, 420)]


def test_crop_x_expr():
    assert crop_x_expr([(0, 10)]) == "10"
    assert crop_x_expr([(0, 10), (2.5, 20), (4, 30)]) == "if(lt(t,2.5),10,if(lt(t,4),20,30))"


def test_make_ass_groups_and_highlights():
    words = [(0.0, 0.4, "a"), (0.4, 0.8, "b"), (0.8, 1.2, "c"), (1.2, 1.5, "d"), (3.0, 3.5, "e")]
    ass = make_ass(words)
    events = [l for l in ass.splitlines() if l.startswith("Dialogue")]
    assert len(events) == 5
    assert events[0].startswith("Dialogue: 0,0:00:00.00,0:00:00.40")
    assert events[0].endswith(r"{\c&H00FFFF&}A{\c&HFFFFFF&\fscx100\fscy100} B C")
    assert r"\t(0,80," in events[0] and r"\t(" not in events[1]  # a new line pops in once
    assert events[3].endswith(r"{\c&H00FFFF&}D{\c&HFFFFFF&\fscx100\fscy100}")  # 4th word starts a new line
    assert ass_time(3725.5) == "1:02:05.50"


def test_settings_validation():
    import pytest
    from pipeline import Settings
    with pytest.raises(ValueError):
        Settings(min_sec=90, max_sec=30)
    with pytest.raises(ValueError):
        Settings(sub_color="red}{x")


def test_make_ass_settings_and_title():
    from pipeline import Settings
    st = Settings(sub_color="#00FF88", sub_upper=False, sub_position="top", sub_words=2)
    ass = make_ass([(0.0, 0.5, "halo"), (0.5, 1.0, "{x}")], st, title="Judul {bad}", end=12.0)
    assert ",8,60,60,480,1" in ass  # top alignment + margin
    assert "Dialogue: 1,0:00:00.00,0:00:12.00,Title,,0,0,0,,Judul (bad)" in ass
    assert r"{\c&H88FF00&}halo{\c&HFFFFFF&\fscx100\fscy100} (x)" in ass


def test_upload_to_drive(monkeypatch, tmp_path):
    import pipeline
    calls = []

    def fake_rclone(*args):
        calls.append(args)
        return "https://drive.google.com/open?id=FILE_123-x" if args[0] == "link" else ""

    monkeypatch.setattr(pipeline, "rclone", fake_rclone)
    monkeypatch.setattr(pipeline, "DRIVE_REMOTE", "gdrive:Clipper")
    (tmp_path / "clip_1.mp4").write_bytes(b"x")
    job = {"id": "abcdef123456", "created": "2026-11-28T10:00:00", "title": "Stream: a/b", "channel": "Windah",
           "video_id": "vid"}
    clip = {"title": "Lucu?", "caption": "cap", "hashtags": ["a", "#b"], "file": "clip_1.mp4", "start_seconds": 75.6}
    assert pipeline.upload_to_drive(job, 1, clip, tmp_path) == {
        "drive_url": "https://drive.google.com/open?id=FILE_123-x", "drive_id": "FILE_123-x",
        "drive_path": "gdrive:Clipper/2026-11-28 Stream a b [abcdef]/01 Lucu.mp4"}
    assert calls[0] == ("copyto", str(tmp_path / "clip_1.mp4"), "gdrive:Clipper/2026-11-28 Stream a b [abcdef]/01 Lucu.mp4")
    assert calls[2] == ("link", "gdrive:Clipper/2026-11-28 Stream a b [abcdef]/01 Lucu.mp4")
    assert (tmp_path / "clip_1.txt").read_text(encoding="utf-8") == "Lucu?\n\ncap\n\n#a #b\n\ncr: Windah (https://youtu.be/vid?t=75)"


def test_ass_text_strips_emoji_and_tags():
    from pipeline import ass_text
    assert ass_text("Burhan Nikah, Akun Kita Bubar 😭") == "Burhan Nikah, Akun Kita Bubar"
    assert ass_text(r"Gas ❤️ {\b1}") == "Gas (/b1)"
    assert ass_text("GUE KALAH\nLAGI") == "GUE KALAH LAGI"


def test_refine_bounds_snaps_to_sentences():
    from pipeline import refine_bounds
    words = [(0.2, 0.6, "jadi"), (0.6, 1.0, "gitu."), (2.0, 2.4, "Terus"), (2.4, 2.8, "dia"), (2.8, 3.3, "bilang"),
             (10.0, 10.5, "kocak"), (10.5, 11.0, "banget!"), (11.1, 11.5, "Nah"), (11.5, 12.0, "terus")]
    # AI asked for 2.6-11.6: start mid-sentence, end mid-word -> snap to "Terus" and right before "Nah"
    assert refine_bounds(words, 2.6, 11.6, 14.0) == (1.85, 11.1)
    assert refine_bounds([], 3.0, 40.0, 47.0) == (3.0, 40.0)
    # wordless scream at start and wordless action at end must not be chopped off by distant words
    assert refine_bounds([(15.0, 15.5, "halo.")], 2.0, 30.0, 35.0) == (2.0, 30.0)


def test_chat_peaks_finds_laughing_bursts():
    from pipeline import chat_peaks, parse_chat
    line = '{"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {"message": {"runs": [{"text": "%s"}]}}}}}], "videoOffsetTimeMsec": "%d"}}'
    text = "\n".join([line % ("halo", s * 1000) for s in range(0, 600, 5)] + [line % ("WKWKWK anjir", 300000 + i * 100) for i in range(60)])
    msgs = sorted(parse_chat(text + "\nnot json"))
    assert len(msgs) == 180 and msgs[0] == (0.0, "halo")
    peaks = chat_peaks(msgs, 600)
    assert len(peaks) == 1 and peaks[0][0] == 300 and "WKWKWK anjir" in peaks[0][1]  # only the burst, not the steady "halo"
    assert chat_peaks(msgs[:10], 600) == []  # too little chat
    flat = sorted(parse_chat("\n".join(line % ("halo", s * 1000) for s in range(0, 600, 5))))
    assert chat_peaks(flat, 3600) == []  # partial chat download must not make steady chat look like peaks


def test_is_group_shot():
    from pipeline import is_group_shot
    solo = [[(900, 5000)]] * 10
    group = [[(300, 4000), (1500, 3800)]] * 6 + [[(900, 5000)]] * 4
    assert not is_group_shot(solo, 608) and is_group_shot(group, 608)
    assert not is_group_shot([[(300, 4000), (1500, 300)]] * 10, 608)  # tiny background face does not count


def test_apply_fixes_keeps_timing_and_rejects_bad_counts():
    from pipeline import apply_fixes
    words = [(0, 1, "pasmort"), (1, 2, "semuanya"), (2, 3, "eee")]
    assert apply_fixes(words, ["Password", "semuanya.", ""]) == [(0, 1, "Password"), (1, 2, "semuanya.")]
    assert apply_fixes(words, ["Password semuanya"]) is None


def test_auto_picks_respects_min_score_and_order():
    from pipeline import Settings, auto_picks
    cands = [{"start_seconds": 50, "score": 90}, {"start_seconds": 10, "score": 70}, {"start_seconds": 30, "score": 40}]
    picks = auto_picks(cands, Settings(min_score=60, max_clips=5))
    assert [(p["index"], p["start_seconds"]) for p in picks] == [(1, 10), (0, 50)]
    assert [p["index"] for p in auto_picks(cands, Settings(min_score=60, max_clips=1))] == [0]


def test_move_to_drive_uploads_only_local_clips(tmp_path, monkeypatch):
    import json
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    monkeypatch.setattr(pipeline, "upload_to_drive", lambda job, n, c, d: {"drive_url": f"https://x/{n}", "drive_id": f"id{n}"})
    d = tmp_path / "abcabcabcabc"
    d.mkdir()
    (d / "clip_1.mp4").write_bytes(b"x")
    (d / "clip_3.mp4").write_bytes(b"x")
    job = {"id": "abcabcabcabc", "clips": [{"file": "clip_1.mp4"}, {"file": "clip_2.mp4", "drive_id": "old"},
                                           {"file": "clip_3.mp4", "drive_error": "boom"}]}
    assert pipeline.move_to_drive(job) == 2
    assert not (d / "clip_1.mp4").exists() and not (d / "clip_3.mp4").exists()
    assert job["clips"][2] == {"file": "clip_3.mp4", "drive_url": "https://x/3", "drive_id": "id3"}
    assert json.loads((d / "job.json").read_text(encoding="utf-8"))["clips"][2]["drive_id"] == "id3"  # saved


def test_pick_layout_for_gaming_podcast_and_solo():
    from pipeline import facecam, pick_layout
    W, H, cw = 1920, 1080, 608
    gaming = [[(1725, 150 ** 2, 640)]] * 9 + [[]]  # small face parked bottom-right
    assert facecam(gaming, W, H) == (1725, 640, 150.0) and pick_layout(gaming, W, H, cw) == "stack"
    solo = [[(960, 400 ** 2, 500)]] * 10  # big face in the middle (IRL / just chatting)
    assert facecam(solo, W, H) is None and pick_layout(solo, W, H, cw) == "face"
    assert pick_layout([[]] * 10, W, H, cw) == "fit"  # no face: pure gameplay
    group = [[(300, 90 ** 2, 500), (1500, 85 ** 2, 520)]] * 10
    assert pick_layout(group, W, H, cw) == "fit"
    wandering = [[(x, 150 ** 2, 600)] for x in (200, 900, 1700, 300, 1600, 800, 1750, 250, 1500, 1000)]
    assert facecam(wandering, W, H) is None  # a moving face is not an overlay


def test_facecam_survives_stray_detections():
    from pipeline import facecam, pick_layout
    W, H = 1920, 1080
    cam = [(1720 + (i % 5) * 8, 160 ** 2, 700) for i in range(20)]
    samples = [[c] for c in cam]
    for i in (1, 8, 15):
        samples[i] = samples[i] + [(404, 159 ** 2, 796)]  # NPC detected as a face now and then
    samples[5] = samples[5] + [(930, 612 ** 2, 384)]  # one big false detection
    assert facecam(samples, W, H) is not None and pick_layout(samples, W, H, 608) == "stack"
    tiny_wandering = [[(x, 60 ** 2, 500)] for x in (200, 900, 1700, 300, 1600, 800, 1750, 250, 1500, 1000)]
    assert pick_layout(tiny_wandering, W, H, 608) == "fit"  # small moving faces: show the whole frame


def test_ass_text_masks_emails():
    from pipeline import ass_text
    assert ass_text("EH, CONTOH13@EXAMPLE.COM") == "EH, ***"


def test_audio_peaks_find_the_loud_stretch():
    from pipeline import audio_peaks
    db = [40.0] * 600
    for i in range(300, 312):
        db[i] = 55.0  # 12 s of yelling
    peaks = audio_peaks(db)
    assert len(peaks) == 1 and 295 <= peaks[0][0] <= 305 and "+" in peaks[0][1]
    assert audio_peaks([40.0] * 600) == [] and audio_peaks([40.0] * 60) == []


def test_apply_verdicts_keeps_only_approved_clips():
    from pipeline import Verdict, apply_verdicts
    v = lambda i, keep, hook, payoff, s="0:10:00", e="0:10:40", ts="0:10:20", te="0:10:22": Verdict(
        candidate=i, keep=keep, hook=hook, payoff=payoff, context=7, start=s, end=e, teaser_start=ts, teaser_end=te,
        hook_text="H", title="T", caption="C", hashtags=["a"], reason="R")
    out = apply_verdicts([v(0, True, 9, 8), v(1, False, 9, 9), v(5, True, 9, 9), v(2, True, 8, 7, s="jam"),
                          v(1, True, 8, 8, s="0:20:00", e="0:20:30", ts="", te="")], 3)
    assert out[0] == {"start_seconds": 600.0, "end_seconds": 640.0, "score": 82, "teaser_start_seconds": 620.0,
                      "teaser_end_seconds": 622.0, "reason": "R", "hook_text": "H", "title": "T", "caption": "C",
                      "hashtags": ["a"]}  # rejected, unknown candidate and bad time are dropped
    assert len(out) == 2 and out[1]["teaser_start_seconds"] is None  # no teaser asked


def test_make_ass_layout_can_fix_subtitle_position():
    from pipeline import Settings
    ass = make_ass([(0.0, 0.5, "a")], Settings(sub_position="top"), title="T", end=5, title_y=40, sub_pos=(2, 372))
    assert ",2,60,60,372,1" in ass and ",8,80,80,40,1" in ass


def test_apply_fixes_marks_emphasis_and_make_ass_colours_it():
    from pipeline import EMPH_COLOR, apply_fixes, bgr
    words = [(0, 1, "anjir"), (1, 2, "menang"), (2, 3, "eee")]
    fixed = apply_fixes(words, ["Anjir,", "menang!", ""], [1, 2])
    assert fixed == [(0, 1, "Anjir,"), (1, 2, "*menang!")]
    ass = make_ass(fixed)
    assert "{\\c&H" + bgr(EMPH_COLOR) + "&\\fscx115\\fscy115}MENANG!" in ass and "*" not in ass


def test_snap_teaser_uses_word_edges_and_rejects_bad_spots():
    from pipeline import snap_teaser
    words = [(19.6, 20.0, "mati"), (20.0, 20.5, "lu"), (20.5, 21.4, "raja"), (21.4, 23.0, "iblis!"), (23.0, 26.0, "x")]
    assert snap_teaser(words, 20.0, 22.0, 5.0, 40.0) == (19.5, 23.0)
    assert snap_teaser(words, 20.0, 22.0, 17.0, 40.0) is None  # right at the clip start: no point teasing it
    assert snap_teaser([], 30.0, 30.5, 5.0, 40.0) is None  # too short


def test_dead_air_cuts_quiet_wordless_pauses_only():
    import numpy as np
    from pipeline import dead_air
    sr = 1000
    rng = np.random.default_rng(0)
    loud = lambda sec: rng.normal(0, 0.3, int(sec * sr))
    audio = np.concatenate([loud(2), np.zeros(2 * sr), loud(2)]).astype(np.float32)
    words = [(0.1, 1.9, "halo"), (4.1, 5.9, "lagi")]
    assert dead_air(words, audio, sr, 0.0, 6.0) == [(0.0, 2.15), (3.85, 6.0)]
    assert dead_air(words, loud(6).astype(np.float32), sr, 0.0, 6.0) == [(0.0, 6.0)]  # loud game audio: keep
    assert dead_air([(0.1, 5.9, "panjang")], audio, sr, 0.0, 6.0) == [(0.0, 6.0)]  # inside a word: keep


def test_remap_and_src_time_follow_the_edit():
    from pipeline import remap, src_time
    pieces = [(10, 12), (0, 5), (7, 9)]  # teaser, then the clip minus a pause at 5-7
    words = [(0.5, 1.0, "a"), (10.5, 11.0, "b"), (8.0, 8.5, "c"), (6.0, 6.5, "cut")]
    assert remap(words, pieces) == [(0.5, 1.0, "b"), (2.5, 3.0, "a"), (8.0, 8.5, "c")]
    assert src_time(pieces, 2.5) == 0.5 and src_time(pieces, 7.5) == 7.5 and src_time(pieces, 99) == 9


def test_taste_returns_rated_clips_newest_first():
    import json
    import pipeline
    for jid, created, clips in [("a1", "2026-11-01", [{"title": "old", "rating": -1}, {"title": "unrated"}]),
                                ("b2", "2026-11-20", [{"title": "new", "rating": 1}])]:
        (jobs.DIR / jid).mkdir(parents=True, exist_ok=True)
        (jobs.DIR / jid / "job.json").write_text(json.dumps({"created": created, "clips": clips}))
    assert [c["title"] for c in pipeline.taste() if c["title"] in ("new", "old", "unrated")] == ["new", "old"]


def test_render_teaser_and_pause_cuts_with_real_ffmpeg(tmp_path):
    import shutil
    import subprocess
    import pytest
    from pipeline import Settings, render
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    str(tmp_path / "seg_1.mp4")], check=True)
    words = [(0.5, 1.0, "halo"), (6.0, 6.5, "*anjir")]
    out, mode, total = render(tmp_path / "seg_1.mp4", 1, words, tmp_path, Settings(crop="center"), "Hook", 1.0, 11.0,
                              teaser=(5.5, 7.0), keep=[(0.0, 3.0), (5.0, 10.0)])
    assert (mode, total) == ("center", 9.5)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height",
                            "-of", "csv=p=0", str(tmp_path / out)], capture_output=True, text=True, check=True).stdout
    assert "1080,1920" in probe and abs(float(probe.split()[-1]) - 9.5) < 0.3


def test_sweep_keeps_clips_that_failed_to_upload_to_drive(tmp_path, monkeypatch):
    import os
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    d = tmp_path / "abcabcabcabc"
    d.mkdir()
    jobs.save({"id": d.name, "clips": [{"file": "clip_1.mp4", "drive_error": "token expired"}, {"file": "clip_2.mp4"}]})
    for name in ("clip_1.mp4", "clip_2.mp4", "subs_1.ass", "thumb_1.jpg"):
        (d / name).write_bytes(b"x")
        os.utime(d / name, (0, 0))  # 1970: far past KEEP_DAYS
    pipeline.sweep_old_files()
    # the failed upload has no other copy: kept; the clip made without Drive expires as documented
    assert sorted(p.name for p in d.iterdir()) == ["clip_1.mp4", "job.json", "thumb_1.jpg"]
    d2 = tmp_path / "defdefdefdef"
    d2.mkdir()
    jobs.save({"id": d2.name, "status": "queued", "queued_for": "upload", "clips": [{"file": "clip_1.mp4"}]})
    (d2 / "clip_1.mp4").write_bytes(b"x")
    os.utime(d2 / "clip_1.mp4", (0, 0))
    pipeline.sweep_old_files()
    assert (d2 / "clip_1.mp4").exists()  # queued upload must not be swept


def test_refine_bounds_lengthens_a_cut_by_at_most_snap_slack():
    import random
    from pipeline import SNAP_SLACK, refine_bounds
    rng = random.Random(0)
    for _ in range(2000):  # random speech: gaps, punctuation, AI cuts anywhere
        words, t = [], 0.0
        while t < 200:
            d = rng.uniform(0.2, 0.9)
            words.append((round(t, 2), round(t + d, 2), "w" + rng.choice(["", "", "", ".", "?", ","])))
            t += d + rng.choice([0.0, 0.0, 0.1, 0.7, 1.5])
        want_s = rng.uniform(5, 100)
        want_e = want_s + rng.uniform(10, 90)
        s, e = refine_bounds(words, want_s, want_e, 210)
        assert (e - s) - (want_e - want_s) <= SNAP_SLACK + 1e-6
    # sparse punctuation (raw auto-captions): the cut keeps its length instead of collapsing to the one early "?"
    sparse = [(k * 0.5, k * 0.5 + 0.4, "w?" if k == 30 else "w") for k in range(200)]
    s, e = refine_bounds(sparse, 10, 70, 100)
    assert e - s > 55


def test_long_video_without_captions_is_refused(monkeypatch):
    import pytest
    import pipeline
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="lebih dari 2 jam"):
        pipeline.get_transcript({"id": "abcabcabcabc"}, {"duration": 3 * 3600}, ydl=None)


def _fake_ai(monkeypatch, editor_keeps):
    import pipeline
    from pipeline import Clip, ClipList, Review, Verdict
    prompts = []

    def ask(prompt, schema, effort="high"):
        prompts.append(prompt)
        if schema is ClipList:
            c = lambda s, e, n: Clip(start=s, end=e, score=80 - n, reason=f"R{n}", hook_text="H", title=f"T{n}",
                                     caption="C", hashtags=["a"])
            return ClipList(clips=[c("0:01:00", "0:01:40", 0), c("0:03:00", "0:03:30", 1)])
        return Review(verdicts=[Verdict(candidate=1, keep=editor_keeps, hook=9, payoff=8, context=7, start="0:03:02",
                                        end="0:03:30", teaser_start="0:03:20", teaser_end="0:03:22", hook_text="EH",
                                        title="ET", caption="EC", hashtags=["b"], reason="ER")])
    monkeypatch.setattr(pipeline.ai_select, "ask", ask)
    monkeypatch.setattr(pipeline.ai_select, "taste", lambda: [{"rating": 1, "title": "Bagus", "reason": "lucu"}])
    return prompts


LINES = [(s, s + 5, f"kalimat {s}") for s in range(0, 300, 5)]
INFO = {"title": "Stream", "channel": "Ch", "duration": 300}


def test_pick_clips_formats_both_prompts_and_applies_the_editor(monkeypatch):
    import pipeline
    from pipeline import Settings
    prompts = _fake_ai(monkeypatch, editor_keeps=True)
    st = Settings(min_sec=20, max_sec=60, instructions="lucu saja")
    clips, proposed, rejected = pipeline.pick_clips(LINES, INFO, st, 3, chat=[(55, "50 msgs")], loud=[(180, "+9 dB")])
    assert (proposed, rejected) == (2, False) and len(prompts) == 2
    assert clips == [{"start_seconds": 182.0, "end_seconds": 210.0, "score": 82, "teaser_start_seconds": 200.0,
                      "teaser_end_seconds": 202.0, "reason": "ER", "hook_text": "EH", "title": "ET", "caption": "EC",
                      "hashtags": ["b"]}]
    first, editor = prompts
    assert ">>> CHAT REACTION" in first and ">>> LOUD MOMENT" in first and "lucu saja" in first and "👍 Bagus" in first
    assert "### Candidate 1: 0:03:00-0:03:30" in editor and "hook_text" in editor
    assert all("{" not in p for p in prompts)  # every placeholder was filled


def test_pick_clips_keeps_first_pass_when_editor_rejects_all(monkeypatch):
    import pipeline
    from pipeline import Settings
    prompts = _fake_ai(monkeypatch, editor_keeps=False)
    clips, proposed, rejected = pipeline.pick_clips(LINES, INFO, Settings(min_sec=20, max_sec=60), 3)
    assert rejected and proposed == 2 and [c["title"] for c in clips] == ["T0", "T1"]
    prompts.clear()
    clips, _, rejected = pipeline.pick_clips(LINES, INFO, Settings(min_sec=20, max_sec=60, ai_editor=False), 3)
    assert not rejected and len(clips) == 2 and len(prompts) == 1  # no editor pass


def test_run_job_stops_for_review_when_editor_rejects_all(tmp_path, monkeypatch):
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)

    def analyze(job, st):
        job["candidates"], job["proposed"], job["editor_rejected"] = [{"score": 80}], 1, True

    def produce(*a):
        raise AssertionError("must not render")
    monkeypatch.setattr(pipeline, "analyze", analyze)
    monkeypatch.setattr(pipeline, "produce", produce)
    job = {"id": "abcabcabcabc", "url": "https://youtu.be/x", "settings": {}}
    pipeline.run_job(job)
    assert job["status"] == "review" and "Editor AI menilai semua 1 momen" in job["message"]


PRODUCE_WORDS = [(98.0, 98.5, "tadi."), (100.0, 100.5, "Halo"), (100.5, 101.2, "semua,"), (101.2, 102.0, "lihat"),
                 (102.0, 103.0, "ini."), (104.0, 105.0, "Terus"), (105.0, 106.5, "aku"), (110.0, 111.0, "lari"),
                 (111.0, 112.0, "jauh."), (118.0, 118.6, "anjir"), (118.6, 119.5, "menang!"),
                 (122.0, 123.0, "akhirnya"), (123.0, 124.6, "selesai."), (126.0, 127.0, "lagi")]


def _produce(tmp_path, monkeypatch, st, words=PRODUCE_WORDS):
    """Run produce on one pick (100-125 s, teaser 118-120 s) with a synthetic download that is silent at 107-109 s."""
    import json
    import shutil
    import subprocess
    import pytest
    import pipeline
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    job = {"id": "abcdefabcdef", "url": "https://youtu.be/x", "video_id": "x", "channel": "Ch", "duration": 600,
           "created": "2026-11-28T10:00:00"}
    d = tmp_path / job["id"]
    d.mkdir()
    (d / "transcript.json").write_text(json.dumps({"lang": "id", "lines": [], "words": words}), encoding="utf-8")
    asked = []

    def download_range(url, start, end, out_stem):  # the stream from start to end; silent at 107-109 s
        asked.append((start, end))
        out = out_stem.parent / (out_stem.name + ".mp4")
        n = end - start
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size=640x360:rate=30:duration={n}",
                        "-f", "lavfi", "-i", f"sine=frequency=440:duration={n}",
                        "-af", f"volume=enable='between(t,{107 - start},{109 - start})':volume=0",
                        "-shortest", "-c:v", "libx264", "-c:a", "aac", str(out)], check=True)
        return out
    monkeypatch.setattr(pipeline, "download_range", download_range)
    pick = {"index": 0, "start_seconds": 100, "end_seconds": 125, "teaser_start_seconds": 118, "teaser_end_seconds": 120,
            "score": 80, "reason": "R", "title": "T", "caption": "C", "hashtags": ["a"], "hook_text": "H"}
    pipeline.produce(job, st, [pick])
    assert asked == [(97.0, 129.0)]
    return job, d


def test_produce_cuts_teaser_and_pauses_on_the_source_timeline(tmp_path, monkeypatch):
    import json
    import subprocess
    import pytest
    from pipeline import Settings
    st = Settings(crop="center", sub_ai_fix=False, upload_drive=False, min_sec=20, max_sec=60)
    job, d = _produce(tmp_path, monkeypatch, st)
    assert (job["render"]["done"], job["render"]["total"]) == (1, 1)  # what the UI's time estimate reads
    c = job["clips"][0]
    assert (c["start_seconds"], c["end_seconds"]) == (99.85, 125.0)  # snapped to "Halo" ... "selesai."
    assert c["teaser"] and 1.5 <= c["pauses_cut"] <= 2.0
    assert c["duration"] == pytest.approx(25.15 - c["pauses_cut"] + 1.85, abs=0.05)  # clip - pause + teaser
    assert "youtu.be/x?t=99" in c["post_text"] and not list(d.glob("seg_*"))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(d / c["file"])], capture_output=True, text=True, check=True).stdout
    assert abs(float(probe) - c["duration"]) < 0.3
    assert json.loads((d / "job.json").read_text(encoding="utf-8"))["clips"][0]["file"] == "clip_1.mp4"


def test_produce_keeps_the_payoff_and_drops_a_teaser_that_would_break_the_max(tmp_path, monkeypatch):
    from pipeline import SNAP_SLACK, Settings
    # steady speech from 97.7 s; one sentence end ("selesai.") 3 s after the AI's end at 125 s
    words = [(round(97.7 + k * 0.5, 2), round(98.2 + k * 0.5, 2), "selesai." if k == 59 else "kata") for k in range(62)]
    for name, max_sec, teaser in (("a", 20, False), ("b", 40, True)):
        (tmp_path / name).mkdir()
        st = Settings(crop="center", sub_ai_fix=False, upload_drive=False, cut_silence=False, min_sec=10, max_sec=max_sec)
        c = _produce(tmp_path / name, monkeypatch, st, words)[0]["clips"][0]
        # the end is never pulled back before the payoff; the teaser plays only if the total stays in budget
        assert (c["start_seconds"], c["end_seconds"]) == (97.55, 127.7) and c["teaser"] is teaser
        assert c["duration"] <= max(max_sec, 25) + SNAP_SLACK


def test_failed_drive_retry_keeps_the_failure_flag(tmp_path, monkeypatch):
    import json
    import subprocess
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)

    def broken_upload(job, n, c, d):
        raise subprocess.CalledProcessError(1, ["rclone"], stderr="token expired")
    monkeypatch.setattr(pipeline, "upload_to_drive", broken_upload)
    d = tmp_path / "abcabcabcabc"
    d.mkdir()
    (d / "clip_1.mp4").write_bytes(b"x")
    job = {"id": d.name, "clips": [{"file": "clip_1.mp4", "drive_error": "old"}]}
    pipeline.run_job(job, upload_only=True)
    saved = json.loads((d / "job.json").read_text(encoding="utf-8"))
    assert saved["status"] == "error" and saved["clips"][0].get("drive_error")  # still protected from the sweep
    assert (d / "clip_1.mp4").exists()


def test_cancel_at_the_upload_step_keeps_the_rendered_clip(tmp_path, monkeypatch):
    import json
    import pytest
    import pipeline
    from pipeline import Settings
    real_render = pipeline.render

    def render_then_cancel(*a, **kw):  # the user clicks Batalkan while ffmpeg runs
        out = real_render(*a, **kw)
        jobs.cancel("abcdefabcdef")
        return out
    monkeypatch.setattr(pipeline, "render", render_then_cancel)
    monkeypatch.setattr(pipeline, "drive_state", lambda: "ready")
    st = Settings(crop="center", sub_ai_fix=False, upload_drive=True, cut_silence=False, min_sec=20, max_sec=60)
    with pytest.raises(jobs.Cancelled):
        _produce(tmp_path, monkeypatch, st)
    d = tmp_path / "abcdefabcdef"
    job = json.loads((d / "job.json").read_text(encoding="utf-8"))
    jobs.step(dict(job), "cancelled")  # what run_job does next: ends the cancel request
    clips = job["clips"]
    assert [c["file"] for c in clips] == ["clip_1.mp4"] and (d / "clip_1.mp4").exists()  # still listed, still movable


def test_sweep_survives_a_file_in_use(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    d = tmp_path / "abcabcabcabc"
    d.mkdir()
    for name in ("clip_1.mp4", "clip_2.mp4"):
        (d / name).write_bytes(b"x")
        os.utime(d / name, (0, 0))
    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name == "clip_1.mp4":
            raise PermissionError(32, "in use")  # Windows: a teammate is downloading it
        real_unlink(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", unlink)
    pipeline.sweep_old_files()  # must not raise: it runs at the start of every job
    assert sorted(p.name for p in d.iterdir()) == ["clip_1.mp4"]


def test_empty_dotenv_values_mean_default(tmp_path, monkeypatch):
    import os
    import pipeline
    monkeypatch.delenv("RCLONE", raising=False)
    monkeypatch.delenv("CLIPPER_TEST_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    (tmp_path / ".env").write_text("RCLONE=\nANTHROPIC_BASE_URL=\"\"\nCLIPPER_TEST_KEY='x'\n", encoding="utf-8")
    pipeline._load_dotenv(tmp_path / ".env")
    assert "RCLONE" not in os.environ and "ANTHROPIC_BASE_URL" not in os.environ
    assert os.environ.pop("CLIPPER_TEST_KEY") == "x"


def test_upload_keeps_the_drive_copy_when_link_sharing_is_blocked(monkeypatch, tmp_path):
    import subprocess
    import pipeline

    def fake_rclone(*args):
        if args[0] == "link":
            raise subprocess.CalledProcessError(1, ["rclone"], stderr="403 sharing disabled")
        return ""
    monkeypatch.setattr(pipeline, "rclone", fake_rclone)
    monkeypatch.setattr(pipeline, "DRIVE_REMOTE", "gdrive:Clipper")
    (tmp_path / "clip_1.mp4").write_bytes(b"x")
    job = {"id": "abcdef123456", "created": "2026-11-28T10:00:00", "title": "S"}
    out = pipeline.upload_to_drive(job, 1, {"title": "T", "caption": "c", "hashtags": [], "file": "clip_1.mp4",
                                            "start_seconds": 0}, tmp_path)
    assert out["drive_url"] is None and out["drive_id"] is None and out["drive_path"].endswith("/01 T.mp4")


def test_cancel_stops_the_chat_wait(tmp_path, monkeypatch):
    import pytest
    import jobs
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)

    class Running:  # a chat download that would run for an hour
        def poll(self): return None
    job = {"id": "abcabcabcabc"}
    jobs.step(job, "analyzing")
    jobs.cancel(job["id"])
    with pytest.raises(jobs.Cancelled):
        pipeline.chat_finish(Running(), None, 3600, job["id"])
    jobs.step(job, "cancelled")


def test_friendly_errors_name_the_fix():
    import anthropic
    import httpx
    import pipeline
    from yt_dlp.utils import DownloadError
    bot = DownloadError("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies-from-browser")
    assert "cookies.txt" in pipeline.friendly_error(bot) and "Pengaturan" in pipeline.friendly_error(bot)
    assert "umur" in pipeline.friendly_error(DownloadError("Sign in to confirm your age. This video may be inappropriate for some users"))
    resp = httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    assert "API key" in pipeline.friendly_error(anthropic.AuthenticationError("bad key", response=resp, body=None))
    assert pipeline.friendly_error(ValueError("something else")) is None


def test_watch_waits_for_captions_and_skips_old_streams(tmp_path, monkeypatch):
    import pipeline
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(pipeline, "WATCH_FILE", tmp_path / "watch.json")
    monkeypatch.setattr(pipeline, "load_config", lambda: pipeline.Config(watch_channels=["https://www.youtube.com/@ch"]))
    monkeypatch.setattr(pipeline, "load_settings", lambda: pipeline.Settings(review=False))
    streams, started = ["old1", "old2"], []
    monkeypatch.setattr(pipeline, "finished_streams", lambda ch: list(streams))
    monkeypatch.setattr(pipeline, "start_job", lambda url, st, **kw: started.append((url, st.review, kw)))
    pipeline.watch_once(now=1000)  # first look: only records what exists
    streams.insert(0, "new1")
    pipeline.watch_once(now=2000)  # just ended: captions may not exist yet
    assert started == []
    pipeline.watch_once(now=2000 + pipeline.WATCH_DELAY)
    assert started == [("https://www.youtube.com/watch?v=new1", True, {"source": "watch"})]
    pipeline.watch_once(now=9e9)
    assert len(started) == 1  # never twice


def test_watch_forgets_a_removed_channel(tmp_path, monkeypatch):
    import pipeline
    monkeypatch.setattr(pipeline, "WATCH_FILE", tmp_path / "watch.json")
    chans, streams, started = ["https://www.youtube.com/@ch"], ["a"], []
    monkeypatch.setattr(pipeline, "load_config", lambda: pipeline.Config(watch_channels=list(chans)))
    monkeypatch.setattr(pipeline, "finished_streams", lambda ch: list(streams))
    monkeypatch.setattr(pipeline, "start_job", lambda url, st, **kw: started.append(url))
    pipeline.watch_once(now=1)
    chans.clear()
    pipeline.watch_once(now=2)
    chans.append("https://www.youtube.com/@ch")
    streams.insert(0, "made-while-removed")
    pipeline.watch_once(now=3)  # re-added: a fresh first look, so the week's streams are not clipped
    pipeline.watch_once(now=9e9)
    assert started == []


def test_claude_rate_limit_is_not_called_a_youtube_block():
    import anthropic
    import httpx
    import pipeline
    resp = httpx.Response(429, request=httpx.Request("POST", "https://x/v1/messages"))
    msg = pipeline.friendly_error(anthropic.RateLimitError("Too Many Requests", response=resp, body=None))
    assert "rate limit" in msg and "YouTube" not in msg


def test_ffmpeg_bytes_error_still_marks_the_job_failed(tmp_path, monkeypatch):
    import json
    import subprocess
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)

    def broken(job, st):  # load_audio's ffmpeg runs without text=True, so stderr is bytes
        raise subprocess.CalledProcessError(1, ["ffmpeg"], stderr=b"seg_1.mp4: Permission denied")
    monkeypatch.setattr(pipeline, "analyze", broken)
    job = {"id": "abcabcabcabc", "url": "https://youtu.be/x", "settings": {}}
    pipeline.run_job(job)
    saved = json.loads((tmp_path / job["id"] / "job.json").read_text(encoding="utf-8"))
    assert saved["status"] == "error" and "Permission denied" in saved["error"]  # not stuck "running"


def test_sweep_keeps_a_clip_whose_upload_never_finished(tmp_path, monkeypatch):
    import os
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    d = tmp_path / "abcabcabcabc"
    d.mkdir()
    jobs.save({"id": d.name, "clips": [{"file": "clip_1.mp4", "drive_pending": True}]})  # cancelled mid-upload
    (d / "clip_1.mp4").write_bytes(b"x")
    os.utime(d / "clip_1.mp4", (0, 0))
    pipeline.sweep_old_files()
    assert (d / "clip_1.mp4").exists()


def test_a_deleted_cookie_file_that_yt_dlp_rewrote_is_pruned(tmp_path, monkeypatch):
    import pipeline
    monkeypatch.setattr(pipeline, "COOKIES_DIR", tmp_path)
    monkeypatch.setattr(pipeline, "COOKIES_FILE", None)  # the team deleted the upload
    (tmp_path / "cookies-1.txt").write_text("jar written back by yt-dlp on close")
    pipeline.prune_cookies()
    assert not list(tmp_path.iterdir())


def test_download_range_removes_stale_segment_first(tmp_path, monkeypatch):
    import yt_dlp
    import pipeline
    stale = tmp_path / "seg_1.mp4"
    stale.write_bytes(b"stale")
    seen_exists = []

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def download(self, urls):
            seen_exists.append(stale.exists())
            stale.write_bytes(b"fresh")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    out = pipeline.download_range("https://youtu.be/x", 0, 10, tmp_path / "seg_1")
    assert seen_exists == [False] and out.read_bytes() == b"fresh"


def test_portrait_video_never_uses_stack_layout():
    from pipeline import pick_layout
    portrait_cam = [[(150, 80 ** 2, 180)]] * 10
    assert pick_layout(portrait_cam, 720, 1280, 720) != "stack"


def test_watch_prunes_stale_pending_streams(tmp_path, monkeypatch):
    import json
    import pipeline
    wf = tmp_path / "watch.json"
    monkeypatch.setattr(pipeline, "WATCH_FILE", wf)
    monkeypatch.setattr(pipeline, "load_config", lambda: pipeline.Config(watch_channels=["https://www.youtube.com/@ch"]))
    streams = ["old1"]
    monkeypatch.setattr(pipeline, "finished_streams", lambda ch: list(streams))
    pipeline.watch_once(now=1000)
    streams.insert(0, "gone_later")
    pipeline.watch_once(now=2000)
    assert "gone_later" in json.loads(wf.read_text())["pending"]["https://www.youtube.com/@ch"]
    streams.remove("gone_later")
    pipeline.watch_once(now=3000)
    assert json.loads(wf.read_text())["pending"]["https://www.youtube.com/@ch"] == {}


def test_audio_levels_measures_db_and_respects_cancel(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import pytest
    import pipeline
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    wav = tmp_path / "audio.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(wav)], check=True)
    db = pipeline.audio_levels("https://youtu.be/x", tmp_path)
    assert len(db) == 3 and not wav.exists()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(wav)], check=True)
    job = {"id": "abcabcabcabc"}
    jobs.step(job, "audio")
    jobs.cancel(job["id"])
    with pytest.raises(jobs.Cancelled):
        pipeline.audio_levels("https://youtu.be/x", tmp_path, job["id"])
    jobs.step(job, "cancelled")


def test_render_all_crop_modes_and_silent_video(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import pytest
    import pipeline
    from pipeline import Settings, render
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    seg = tmp_path / "seg.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    str(seg)], check=True)
    monkeypatch.setattr(pipeline.framing, "scan_faces", lambda *a: ([[(100, 10000, 100)]] * 8, 0.5, 640, 360))
    monkeypatch.setattr(pipeline.framing, "facecam", lambda *a: (100, 100, 80))
    for i, crop in enumerate(("fit", "face", "stack"), 1):
        out, mode, _ = render(seg, i, [], tmp_path, Settings(crop=crop, title_overlay=False, subtitles=False), "T", 0.0, 3.0)
        assert mode == crop and (tmp_path / out).exists()
    silent = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=3",
                    "-c:v", "libx264", str(silent)], check=True)
    out, _, _ = render(silent, 4, [], tmp_path, Settings(crop="fit", title_overlay=False, subtitles=False), "T", 0.0, 2.5)
    assert (tmp_path / out).exists()


def test_run_job_cancels_while_waiting_for_lock(tmp_path, monkeypatch):
    import json
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    (tmp_path / "abcabcabcabc").mkdir()
    job = {"id": "abcabcabcabc", "url": "https://youtu.be/x", "settings": {}}
    jobs.step(job, "queued")
    jobs.cancel(job["id"])
    assert pipeline._one_job_at_a_time.acquire(timeout=1)
    try:
        pipeline.run_job(job)
    finally:
        pipeline._one_job_at_a_time.release()
    assert json.loads((tmp_path / job["id"] / "job.json").read_text())["status"] == "cancelled"


def test_transcribe_groq_chunks_offsets_fallback_and_cleanup(tmp_path, monkeypatch):
    import httpx
    import pipeline
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_secret_123456")
    audio = tmp_path / "audio.m4a"
    audio.write_bytes(b"fake")
    (tmp_path / "chunk_999.mp3").write_bytes(b"stale")
    ff_calls, posts = [], []

    def fake_ffmpeg(*args, cwd):
        ff_calls.append((args, cwd))
        assert not list(cwd.glob("chunk_*.mp3"))  # stale chunks removed first
        (cwd / "chunk_000.mp3").write_bytes(b"mp3-0")
        (cwd / "chunk_001.mp3").write_bytes(b"mp3-1")

    responses = [
        {"duration": 1200.5, "segments": [{"start": 1.0, "end": 3.0, "text": " halo dunia "}],
         "words": [{"start": 1.0, "end": 1.8, "word": "halo"}, {"start": 2.0, "end": 3.0, "word": "dunia"}]},
        {"segments": [{"start": 0.5, "end": 2.5, "text": "dua kata"}]},  # no words & no duration: falls back
    ]

    class FakeClient:
        def __init__(self, timeout): self.timeout = timeout
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, url, headers, data, files):
            posts.append((url, headers, data, files["file"][0]))
            payload = responses[len(posts) - 1]
            return httpx.Response(200, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(pipeline, "ffmpeg", fake_ffmpeg)
    monkeypatch.setattr(pipeline, "_audio_duration", lambda p: 600.0)
    monkeypatch.setattr(httpx, "Client", FakeClient)
    lines, words = pipeline.transcribe_groq(audio)
    assert ff_calls[0][0][:2] == ("-i", "audio.m4a") and ff_calls[0][1] == tmp_path
    assert [p[3] for p in posts] == ["chunk_000.mp3", "chunk_001.mp3"]
    assert posts[0][0] == pipeline.GROQ_URL and posts[0][1] == {"Authorization": "Bearer gsk_test_secret_123456"}
    assert posts[0][2]["model"] == pipeline.GROQ_WHISPER_MODEL and posts[0][2]["response_format"] == "verbose_json"
    assert posts[0][2]["timestamp_granularities[]"] == ["word", "segment"]
    assert lines == [(1.0, 3.0, "halo dunia"), (1201.0, 1203.0, "dua kata")]
    assert words == [(1.0, 1.8, "halo"), (2.0, 3.0, "dunia"), (1201.0, 1202.0, "dua"), (1202.0, 1203.0, "kata")]
    assert not list(tmp_path.glob("chunk_*.mp3"))


def test_transcribe_groq_cleans_up_on_error_and_respects_cancel(tmp_path, monkeypatch):
    import httpx
    import pytest
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_secret_123456")
    job_dir = tmp_path / "abcabcabcabc"
    job_dir.mkdir()
    audio = job_dir / "audio.m4a"
    audio.write_bytes(b"fake")

    def fake_ffmpeg(*args, cwd):
        (cwd / "chunk_000.mp3").write_bytes(b"0")
        (cwd / "chunk_001.mp3").write_bytes(b"1")

    monkeypatch.setattr(pipeline, "ffmpeg", fake_ffmpeg)

    # HTTP 429 error still cleans up temporary chunks
    slept = []
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: slept.append(s))

    class ErrClient:
        def __init__(self, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, url, **kw):
            return httpx.Response(429, headers={"retry-after": "2"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "Client", ErrClient)
    with pytest.raises(httpx.HTTPStatusError):
        pipeline.transcribe_groq(audio)
    assert sum(slept) == 12.0  # 6 retries x 2s
    assert not list(job_dir.glob("chunk_*.mp3"))

    # Cancel after first chunk stops before second chunk and cleans up
    posted = []
    job = {"id": "abcabcabcabc"}
    jobs.step(job, "transcribing")

    class CancelClient:
        def __init__(self, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, url, files, **kw):
            posted.append(files["file"][0])
            jobs.cancel(job["id"])
            return httpx.Response(200, json={"duration": 10.0, "segments": [], "words": []},
                                  request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "Client", CancelClient)
    with pytest.raises(jobs.Cancelled):
        pipeline.transcribe_groq(audio, job["id"])
    jobs.step(job, "cancelled")
    assert posted == ["chunk_000.mp3"] and not list(job_dir.glob("chunk_*.mp3"))


def test_get_transcript_uses_groq_even_for_long_videos(tmp_path, monkeypatch):
    import yt_dlp
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_secret_123456")
    d = tmp_path / "abcabcabcabc"
    d.mkdir()
    called = []

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def download(self, urls): (d / "audio.m4a").write_bytes(b"fake")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(pipeline, "transcribe_groq", lambda a, jid=None: (called.append((a, jid)) or [(0.0, 1.0, "hi")], [(0.0, 1.0, "hi")]))
    job = {"id": "abcabcabcabc", "url": "https://youtu.be/x"}
    lines, words, lang = pipeline.get_transcript(job, {"duration": 4 * 3600}, ydl=None)
    assert lines == [(0.0, 1.0, "hi")] and words == [(0.0, 1.0, "hi")] and lang is None
    assert called == [(d / "audio.m4a", "abcabcabcabc")] and "Groq" in job["message"]


def test_friendly_errors_for_groq_status_codes():
    import httpx
    import pipeline
    req = httpx.Request("POST", pipeline.GROQ_URL)
    e401 = httpx.HTTPStatusError("401 Unauthorized", request=req, response=httpx.Response(401, request=req))
    e429 = httpx.HTTPStatusError("429 Too Many Requests", request=req, response=httpx.Response(429, request=req))
    e500 = httpx.HTTPStatusError("500 Too Many Requests", request=req, response=httpx.Response(500, request=req))
    assert "Groq" in pipeline.friendly_error(e401) and "Pengaturan" in pipeline.friendly_error(e401)
    assert "Groq" in pipeline.friendly_error(e429) and "YouTube" not in pipeline.friendly_error(e429)
    assert pipeline.friendly_error(e500) is None


def test_watch_uses_shorter_delay_with_groq_key(tmp_path, monkeypatch):
    import pipeline
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_secret_123456")
    monkeypatch.setattr(pipeline, "WATCH_FILE", tmp_path / "watch.json")
    monkeypatch.setattr(pipeline, "load_config", lambda: pipeline.Config(watch_channels=["https://www.youtube.com/@ch"]))
    monkeypatch.setattr(pipeline, "load_settings", lambda: pipeline.Settings(review=False))
    streams, started = ["old1"], []
    monkeypatch.setattr(pipeline, "finished_streams", lambda ch: list(streams))
    monkeypatch.setattr(pipeline, "start_job", lambda url, st, **kw: started.append(url))
    pipeline.watch_once(now=1000)
    streams.insert(0, "new1")
    pipeline.watch_once(now=2000)
    assert started == []
    pipeline.watch_once(now=2000 + pipeline.GROQ_WATCH_DELAY - 1)
    assert started == []
    pipeline.watch_once(now=2000 + pipeline.GROQ_WATCH_DELAY)
    assert started == ["https://www.youtube.com/watch?v=new1"]


def test_transcribe_groq_retries_429_and_keeps_completed_chunks(tmp_path, monkeypatch):
    import httpx
    import pipeline
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_secret_123456")
    job_dir = tmp_path / "abcabcabcabc"
    job_dir.mkdir()
    audio = job_dir / "audio.m4a"
    audio.write_bytes(b"fake")
    monkeypatch.setattr(pipeline, "ffmpeg", lambda *a, cwd: [(cwd / f"chunk_00{i}.mp3").write_bytes(b"x") for i in (0, 1)])
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)
    calls = []

    class FlakyClient:
        def __init__(self, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, url, files, **kw):
            name = files["file"][0]
            calls.append(name)
            if name == "chunk_001.mp3" and calls.count("chunk_001.mp3") == 1:
                return httpx.Response(429, headers={"retry-after": "1"}, request=httpx.Request("POST", url))
            return httpx.Response(200, json={"duration": 10.0, "segments": [{"start": 0, "end": 1, "text": name}],
                                             "words": [{"start": 0, "end": 1, "word": name}]},
                                  request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "Client", FlakyClient)
    lines, _ = pipeline.transcribe_groq(audio)
    assert [t for _, _, t in lines] == ["chunk_000.mp3", "chunk_001.mp3"]
    assert calls == ["chunk_000.mp3", "chunk_001.mp3", "chunk_001.mp3"]

    # Long hourly/daily retry-after (> 120s) fails fast instead of blocking the server for hours
    import pytest
    slept = []
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: slept.append(s))

    class QuotaClient:
        def __init__(self, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def post(self, url, **kw):
            return httpx.Response(429, headers={"retry-after": "3600"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "Client", QuotaClient)
    with pytest.raises(httpx.HTTPStatusError):
        pipeline.transcribe_groq(audio)
    assert slept == []


def test_make_ass_splits_subtitle_group_at_teaser_cut():
    words = [(1.5, 2.0, "BELAKANG!"), (2.0, 2.4, "kata0"), (2.4, 2.8, "kata1")]
    ass = make_ass(words, cut=2.0)
    events = [l for l in ass.splitlines() if l.startswith("Dialogue")]
    assert "BELAKANG!" in events[0] and "KATA0" not in events[0]
    assert "BELAKANG!" not in events[1] and "KATA0" in events[1] and "KATA1" in events[1]


def test_editor_failure_falls_back_to_first_pass_and_cancel_stops_before_editor(tmp_path, monkeypatch):
    import pytest
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    from pipeline import Clip, ClipList, Settings, pick_clips
    calls = []

    def flaky_ask(prompt, schema, effort="high"):
        calls.append(schema.__name__)
        if schema is ClipList:
            return ClipList(clips=[Clip(start="0:01:00", end="0:01:40", score=85, reason="R", hook_text="H", title="T",
                                        caption="C", hashtags=["a"])])
        raise RuntimeError("editor 529 overloaded")

    monkeypatch.setattr(pipeline.ai_select, "ask", flaky_ask)
    monkeypatch.setattr(pipeline.ai_select, "taste", lambda: [])
    kept, proposed, rejected = pick_clips(LINES, INFO, Settings(ai_editor=True), 3)
    assert len(kept) == 1 and proposed == 1 and rejected is False and calls == ["ClipList", "Review"]

    # Cancel before editor stops the second paid Claude call
    job = {"id": "deadbeef1234"}
    jobs.step(job, "picking")
    calls.clear()

    def cancel_during_first(prompt, schema, effort="high"):
        calls.append(schema.__name__)
        jobs.cancel(job["id"])
        return ClipList(clips=[Clip(start="0:01:00", end="0:01:40", score=85, reason="R", hook_text="H", title="T",
                                    caption="C", hashtags=["a"])])

    monkeypatch.setattr(pipeline.ai_select, "ask", cancel_during_first)
    try:
        with pytest.raises(jobs.Cancelled):
            pick_clips(LINES, INFO, Settings(ai_editor=True), 3, job_id=job["id"])
    finally:
        jobs._cancelled.discard(job["id"])
    assert calls == ["ClipList"]


def test_drive_timeout_bytes_stderr_and_missing_anthropic_key_friendly_error(tmp_path, monkeypatch):
    import subprocess
    import pipeline
    assert "API key Claude" in pipeline.friendly_error(RuntimeError("Could not resolve authentication method"))
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    monkeypatch.setattr(pipeline, "drive_state", lambda: "ready")
    monkeypatch.setattr(pipeline, "upload_to_drive",
                        lambda *a: (_ for _ in ()).throw(subprocess.TimeoutExpired("rclone", 3600, stderr=b"timed out")))
    job, d = _produce(tmp_path, monkeypatch, pipeline.Settings(upload_drive=True, subtitles=False, teaser=False, cut_silence=False))
    assert job["clips"][0]["drive_error"] == "timed out" and (d / job["clips"][0]["file"]).is_file()


def test_watch_skips_video_already_clipped_manually(tmp_path, monkeypatch):
    import pipeline
    monkeypatch.setattr(jobs, "DIR", tmp_path)
    monkeypatch.setattr(pipeline, "WATCH_FILE", tmp_path / "watch.json")
    monkeypatch.setattr(pipeline, "load_config", lambda: pipeline.Config(watch_channels=["https://www.youtube.com/@ch"]))
    monkeypatch.setattr(pipeline, "load_settings", lambda: pipeline.Settings(review=False))
    manual = {"id": "111111111111", "url": "https://www.youtube.com/watch?v=manual12345", "video_id": "manual12345", "status": "done"}
    jobs.save(manual)
    streams, started = ["old1"], []
    monkeypatch.setattr(pipeline, "finished_streams", lambda ch: list(streams))
    monkeypatch.setattr(pipeline, "start_job", lambda url, st, **kw: started.append(url))
    pipeline.watch_once(now=1000)
    streams.insert(0, "manual12345")
    pipeline.watch_once(now=2000)
    pipeline.watch_once(now=2000 + pipeline.WATCH_DELAY + 10)
    assert started == []


def test_remap_keeps_rounded_first_word_and_parse_chat_skips_prestream():
    import json
    from pipeline import parse_chat, refine_bounds, remap, snap_teaser

    # 3-decimal start (10.126) rounds up to 10.13 in refine_bounds: first word must survive remap
    words = [(9.0, 9.8, "awal"), (9.8, 10.126, "sebelum."), (10.126, 10.5, "HALO"), (10.5, 20.0, "isi")]
    cut_s, cut_e = refine_bounds(words, 10.1, 19.5, 25.0)
    clip_words = [(ws - cut_s, we - cut_s, t) for ws, we, t in words if cut_s - 0.05 <= ws < cut_e]
    out = remap(clip_words, [(0.0, round(cut_e - cut_s, 2))])
    assert cut_s == 10.13 and out[0] == (0.0, 0.37, "HALO")
    # Rounding down (10.124 -> 10.12) must not pull in the previous word's 4 ms tail
    assert [t for _, _, t in remap([(-0.04, 0.004, "ya"), (0.004, 0.4, "HALO")], [(0.0, 1.0)])] == ["HALO"]
    # Same for teaser start
    twords = [(0.0, 14.0, "a"), (14.0, 15.126, "prev"), (15.126, 16.0, "TEASER1"), (16.0, 17.0, "TEASER2")]
    t = snap_teaser(twords, 15.1, 16.8, 0.0, 25.0)
    assert t == (15.13, 17.25) and remap(twords, [t])[0] == (0.0, 0.87, "TEASER1")

    # Pre-stream waiting-room chat has negative videoOffsetTimeMsec and must be dropped
    def _msg(ms, text):
        return json.dumps({"replayChatItemAction": {"videoOffsetTimeMsec": str(ms),
                           "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
                               "message": {"runs": [{"text": text}]}}}}}]}})
    assert parse_chat("\n".join([_msg(-120000, "hadir"), _msg(5000, "mulai")])) == [(5.0, "mulai")]
