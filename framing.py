"""Face/facecam detection, 9:16 crop layout, and ffmpeg clip rendering."""
import subprocess
from statistics import median

import cv2

from subtitles import OUT_H, OUT_W, make_ass, remap, src_time


def video_size(path):
    cap = cv2.VideoCapture(str(path))
    size = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    return size


def scan_faces(path, start=0.0, end=1e9, sample_fps=2):
    """Faces per sampled frame between start and end as [(centre_x, area, centre_y), ...].

    Returns (samples, interval_s, W, H)."""
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")  # type: ignore[attr-defined]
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
    best = max(counts, key=lambda c: counts[c])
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
            out.append((round(i * interval, 2), even(cur)))
    return out or [(0, even((W - crop_w) / 2))]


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
    if W > H and facecam(samples, W, H):
        return "stack"
    if is_group_shot(samples, crop_w):
        return "fit"
    main = [max(s, key=lambda f: f[1]) for s in samples if s]
    if len(main) < 0.3 * max(1, len(samples)) or median(f[1] for f in main) ** 0.5 < 0.12 * W:
        return "fit"  # pure gameplay or tiny faces: show the whole frame rather than zoom into a corner
    return "face"


def even(v):
    return int(v) // 2 * 2


def has_audio(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(r.stdout.strip())


def render(seg, idx, words, job_dir, st, title, cut_s, cut_e, teaser=None, keep=None, audio=None):
    """Cut [cut_s, cut_e] of the segment to a 1080x1920 clip. Returns (file name, crop mode used, duration).

    words: clip-relative. teaser: clip-relative (a, b) played first as a cold open. keep: clip-relative pieces left after
    cutting pauses (None = all of it)."""
    keep = keep or [(0.0, round(cut_e - cut_s, 2))]
    pieces = ([teaser] if teaser else []) + keep
    total = round(sum(b - a for a, b in pieces), 2)
    mode, W, H = st.crop, *video_size(seg)
    crop_w = min(W, even(round(H * 9 / 16)))
    xs, interval, cam = [], 1, None
    if mode in ("auto", "face", "stack"):
        samples, interval, W, H = scan_faces(seg, cut_s, cut_e)
        mode = pick_layout(samples, W, H, crop_w) if mode == "auto" else mode
        cam = facecam(samples, W, H) if mode == "stack" and W > H else None
        mode = "fit" if mode == "stack" and not cam else mode  # asked for gaming layout but no facecam found
        xs = [max(f, key=lambda p: p[1])[0] if f else None for f in samples]
    ass_layout = {"title_y": 200}
    bg = f"scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,scale={OUT_W}:{OUT_H}[bg];"
    if mode == "stack" and cam:  # facecam big on top, the whole game frame below it, blurred copy behind
        cx, cy, size = cam
        aspect = OUT_W / CAM_H
        bw = min(W, max(size * 4.4, W * 0.2), H * aspect)
        bh = bw / aspect
        bx, by = min(max(cx - bw / 2, 0), W - bw), min(max(cy - bh * 0.45, 0), H - bh)
        gh = even(OUT_W * H / W)
        chain = (f"split=3[a][b][c];[a]{bg}"
                 f"[b]crop={even(bw)}:{even(bh)}:{even(bx)}:{even(by)},scale={OUT_W}:{CAM_H}[cam];"
                 f"[c]scale={OUT_W}:{gh}[game];"
                 f"[bg][cam]overlay=0:{CAM_TOP}[top];[top][game]overlay=0:{CAM_TOP + CAM_H}")
        # title in the band above the facecam; subtitles just under the game, never over the face or the action
        ass_layout = {"title_y": 40, "sub_pos": (2, max(120, OUT_H - (CAM_TOP + CAM_H + gh) - 150))}
    elif mode == "fit":  # whole frame centred on a blurred, zoomed copy (group shots, gameplay without facecam)
        chain = (f"split[a][b];[a]{bg}"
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
    audio = has_audio(seg) if audio is None else audio
    inputs, pre, v, a = ["-ss", str(cut_s), "-to", str(cut_e), "-i", seg.name], [], "[0:v]", "[0:a]"
    if len(keep) > 1:
        sel = "+".join(f"between(t,{x0},{x1})" for x0, x1 in keep)
        pre.append(f"[0:v]select='{sel}',setpts=N/FRAME_RATE/TB[mv]")
        v = "[mv]"
        if audio:
            pre.append(f"[0:a]aselect='{sel}',asetpts=N/SR/TB[ma]")
            a = "[ma]"
    if teaser:  # its own input: buffering frames from later in the same input would cost GBs of RAM
        ta, tb = teaser
        inputs += ["-ss", str(cut_s + ta), "-to", str(cut_s + tb), "-i", seg.name]
        if audio:
            pre += [f"[1:a]afade=t=out:st={max(0, tb - ta - 0.08):.2f}:d=0.08[ta]",
                    f"[1:v][ta]{v}{a}concat=n=2:v=1:a=1[cv][ca]"]
            a = "[ca]"
        else:
            pre.append(f"[1:v]{v}concat=n=2:v=1:a=0[cv]")
        v = "[cv]"
        chain += f",drawbox=x=0:y=0:w=iw:h=ih:color=white@0.6:t=fill:enable='between(t,{tb - ta:.2f},{tb - ta + 0.1:.2f})'"
    show_title = title if st.title_overlay else None
    if words or show_title:
        cut = round(teaser[1] - teaser[0], 2) if teaser else None
        (job_dir / f"subs_{idx}.ass").write_text(
            make_ass(remap(words, pieces), st, show_title, total, cut=cut, **ass_layout), encoding="utf-8")
        chain += f",subtitles=subs_{idx}.ass"  # relative path: avoids Windows drive-letter escaping in filters
    filters = pre + [f"{v}{chain}[v]"] + ([f"{a}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]"] if audio else [])
    maps = ["-map", "[v]", "-map", "[aout]", "-c:a", "aac", "-b:a", "128k"] if audio else ["-map", "[v]"]
    out = f"clip_{idx}.mp4"
    ffmpeg(*inputs, "-filter_complex", ";".join(filters), *maps, "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "23", "-movflags", "+faststart", out, cwd=job_dir)
    ffmpeg("-ss", "1", "-i", out, "-frames:v", "1", "-vf", "scale=360:-2", f"thumb_{idx}.jpg", cwd=job_dir)
    return out, mode, total


