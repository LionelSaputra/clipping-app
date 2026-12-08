import base64
import contextlib
import json
import mimetypes
import os
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import pipeline  # loads .env first
import jobs

# Windows registry can map .js to text/plain, which breaks script execution under X-Content-Type-Options: nosniff.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

APP_PASSWORD = os.environ.get("APP_PASSWORD")  # set on the VPS, or anyone can spend your API credits
YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
FILE_RE = re.compile(r"clip_\d+\.mp4|thumb_\d+\.jpg")


def _acquire_server_lock(path):
    """Non-blocking OS lock so a second accidental server launch does not run recover() on active jobs."""
    fh = None
    try:
        fh = open(path, "a+b")
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            if path.stat().st_size == 0:
                fh.write(b"0")
                fh.flush()
                fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        if fh is not None:
            fh.close()
        return None


app = FastAPI()
jobs.DIR.mkdir(parents=True, exist_ok=True)
_server_lock = _acquire_server_lock(jobs.DIR / "_server.lock")
if _server_lock:
    jobs.recover()
    pipeline.sweep_old_files()
    threading.Thread(target=pipeline.watch_loop, daemon=True).start()


def _refuse(code):
    return lambda request, e: JSONResponse({"detail": str(e)}, status_code=code)


for _exc, _code in ((jobs.NotFound, 404), (jobs.Busy, 409), (jobs.NotRunning, 409)):
    app.add_exception_handler(_exc, _refuse(_code))


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    # no password: serve this machine only. Any other Host is a forgotten password behind a proxy, or a DNS-rebinding
    # page in the owner's browser trying to use the API (spend credit, read the key's new address).
    local = ("localhost", "127.0.0.1", "::1")
    client_host = request.client.host if request.client else ""
    if not APP_PASSWORD and (request.url.hostname not in local or client_host not in (*local, "testclient")):
        return Response("Isi APP_PASSWORD di .env untuk membuka Clipper dari alamat selain localhost.", status_code=403)
    if APP_PASSWORD:
        try:
            _, pw = base64.b64decode(request.headers.get("authorization", "")[6:]).decode().split(":", 1)
        except Exception:
            pw = ""
        if not secrets.compare_digest(pw.encode(), APP_PASSWORD.encode()):
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Clipper"'})
    return await call_next(request)


@app.middleware("http")
async def fresh_page(request: Request, call_next):
    """The page must revalidate: a browser's heuristic cache would otherwise keep showing an old UI after an update."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if response.headers.get("content-type", "").startswith(("text/html", "text/css", "application/javascript", "text/javascript")):
        response.headers["Cache-Control"] = "no-cache"
    return response


class NewJob(BaseModel):
    url: str
    settings: pipeline.Settings = pipeline.Settings()


class Pick(BaseModel):
    index: int = Field(ge=0)
    start_seconds: float = Field(ge=0)
    end_seconds: float
    # the team's own wording, edited before render (None = keep the AI's)
    title: str | None = Field(None, min_length=1, max_length=150)
    hook_text: str | None = Field(None, min_length=1, max_length=80)
    caption: str | None = Field(None, min_length=1, max_length=2200)


class ClipText(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    post_text: str = Field(min_length=1, max_length=4000)


class ConfigIn(pipeline.Config):
    anthropic_api_key: str | None = Field(default=None, max_length=300)  # type: ignore[assignment]  # None = keep saved, "" = remove
    groq_api_key: str | None = Field(default=None, max_length=300)  # type: ignore[assignment]  # None = keep saved, "" = remove
    version: int | None = None


class RenderRequest(BaseModel):
    picks: list[Pick] = Field(min_length=1, max_length=20)


class Rating(BaseModel):
    rating: int = Field(ge=-1, le=1)  # 1 = 👍, -1 = 👎, 0 = clear


@app.get("/api/settings")
def get_settings():
    return pipeline.load_settings().model_dump() | {"drive": pipeline.drive_state(), "drive_remote": pipeline.DRIVE_REMOTE,
                                                   "keep_days": pipeline.KEEP_DAYS}


def channel_url(url):
    """https://www.youtube.com/@name (or /channel/ID, /c/name, /user/name) for a channel link, else None."""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    m = re.match(r"/(@[\w.-]+|channel/UC[\w-]{22}|c/[\w.-]+|user/[\w.-]+)(?=/|$)", u.path)
    return f"https://www.youtube.com/{m.group(1)}" if m and u.scheme in ("http", "https") and u.hostname in YT_HOSTS - {"youtu.be"} else None


def _config_version():
    try:
        return pipeline.CONFIG_FILE.stat().st_mtime_ns // 1000  # microseconds: fits safely in JS Number (53-bit)
    except OSError:
        return 0


@app.get("/api/config")
def get_config():
    """Server settings for the Pengaturan page. The API key itself never leaves the server."""
    cfg = pipeline.load_config()
    key, gkey = os.environ.get("ANTHROPIC_API_KEY", ""), os.environ.get("GROQ_API_KEY", "")
    try:
        watch = json.loads(pipeline.WATCH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        watch = {}
    return cfg.model_dump(exclude={"anthropic_api_key", "groq_api_key"}) | {
        "version": _config_version(),
        "api_key": ("…" + key[-4:] if len(key) > 12 else "tersimpan") if key else None,
        "api_key_from": "pengaturan" if cfg.anthropic_api_key else ".env" if key else None,
        "groq_api_key": ("…" + gkey[-4:] if len(gkey) > 12 else "tersimpan") if gkey else None,
        "groq_api_key_from": "pengaturan" if cfg.groq_api_key else ".env" if gkey else None,
        # what an empty field falls back to, shown as the placeholder
        "env": {f: pipeline._ENV0.get(e, "") for f, e in pipeline.CONFIG_ENV.items()
                if f not in ("anthropic_api_key", "groq_api_key")},
        "cookies": "upload" if pipeline.uploaded_cookies() else ".env" if pipeline.COOKIES_FILE else None,
        "watch_last": watch.get("last_check"), "watch_errors": watch.get("errors") or {},
        "watch_pending": sum(len(p) for p in (watch.get("pending") or {}).values() if isinstance(p, dict))}


_config_lock = threading.Lock()  # two teammates saving at once must not lose each other's API key


@app.post("/api/config")
def set_config(body: ConfigIn):
    chans = []
    for c in body.watch_channels:
        if not c.strip():
            continue
        u = channel_url(c)
        if not u:
            raise HTTPException(400, f"Bukan link channel YouTube: {c}. Contoh: https://www.youtube.com/@namachannel")
        if u not in chans:
            chans.append(u)
    with _config_lock:
        if body.version is not None and body.version != _config_version():
            raise HTTPException(409, "Pengaturan baru saja diubah teman tim lain. Muat ulang halaman ini dulu sebelum menyimpan.")
        old = pipeline.load_config()
        base = lambda v: v or pipeline._ENV0.get("ANTHROPIC_BASE_URL", "")
        # The key goes wherever the base URL points, so the shared password alone must never be enough to send a key
        # to a new server: changing the address needs the key typed again, and the owner's .env key (used whenever
        # no key is saved here) only ever goes to the .env address.
        typed = (body.anthropic_api_key or "").strip()
        key = old.anthropic_api_key if body.anthropic_api_key is None else typed
        gkey = old.groq_api_key if body.groq_api_key is None else body.groq_api_key.strip()
        new_base = base(body.anthropic_base_url)
        if key and not typed and new_base != base(old.anthropic_base_url):
            raise HTTPException(400, "Isi ulang API key saat mengganti alamat API.")
        if not key and new_base != base(""):
            raise HTTPException(400, "Alamat API khusus butuh API key sendiri. Isi API key, atau kosongkan alamat API dulu.")
        pipeline.save_config(pipeline.Config(**body.model_dump(exclude={"anthropic_api_key", "groq_api_key", "watch_channels", "version"}),
                                             anthropic_api_key=key, groq_api_key=gkey, watch_channels=chans))
    if set(chans) ^ set(old.watch_channels):  # added or removed channels: sync watch state right away
        threading.Thread(target=pipeline.watch_once, daemon=True).start()
    return get_config()


@app.put("/api/cookies")
async def upload_cookies(request: Request):
    """cookies.txt (Netscape format) exported from a browser logged in to YouTube, for when YouTube blocks the server."""
    data = await request.body()
    if len(data) > 1_000_000:
        raise HTTPException(413, "File terlalu besar untuk cookies.txt")
    text = data.decode("utf-8", "ignore")
    if not any(line.count("\t") >= 6 and "youtube.com" in line for line in text.splitlines()):
        raise HTTPException(400, "Ini bukan cookies.txt (format Netscape) yang berisi cookie youtube.com")
    with pipeline.COOKIES_LOCK:  # prune_cookies (job/watcher threads) must not see the new file before it is active
        old = list(pipeline.COOKIES_DIR.glob("cookies-*.txt"))
        pipeline.COOKIES_DIR.mkdir(parents=True, exist_ok=True)
        new = pipeline.COOKIES_DIR / f"cookies-{time.time_ns()}.txt"
        new.write_text(text, encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(new, 0o600)  # a logged-in YouTube session
        pipeline.apply_config()
        _remove(old)
    return get_config()


def _remove(files):
    for f in files:
        with contextlib.suppress(OSError):  # still open in a running yt-dlp (Windows): left for the next upload
            f.unlink(missing_ok=True)


@app.delete("/api/cookies")
def delete_cookies():
    with pipeline.COOKIES_LOCK:
        _remove(pipeline.COOKIES_DIR.glob("cookies-*.txt"))
        pipeline.apply_config()
    return get_config()


def video_id(url):
    """The 11-character ID of a single YouTube video, or None (playlists, channels, other sites)."""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or u.hostname not in YT_HOSTS:
        return None
    if u.hostname == "youtu.be":
        vid = u.path.strip("/")
    elif u.path == "/watch":
        vid = parse_qs(u.query).get("v", [""])[0]
    else:
        vid = (m := re.fullmatch(r"/(?:live|shorts|embed)/([^/]+)/?", u.path)) and m.group(1)
    return vid if vid and re.fullmatch(r"[\w-]{11}", vid) else None


@app.post("/api/jobs")
def create_job(body: NewJob):
    if not (vid := video_id(body.url)):  # a Mix/playlist link would make yt-dlp walk every video in it
        raise HTTPException(400, "Hanya link satu video YouTube yang didukung (bukan playlist atau channel)")
    pipeline.save_settings(body.settings)  # the form opens with the last-used settings next time
    return pipeline.start_job(f"https://www.youtube.com/watch?v={vid}", body.settings)


def view(job):
    return {"idle": not jobs._busy(job), "queued_for": job.get("queued_for")}


@app.get("/api/jobs")
def list_jobs():
    out = []
    for j in jobs.all():
        clips = j.get("clips") or []
        out.append({"id": j["id"], "url": j.get("url"), "title": j.get("title"), "created": j.get("created") or "",
                    "status": j.get("status"), "message": j.get("message"), "clips": len(clips), "source": j.get("source"),
                    "thumb": next((c["thumb"] for c in clips if c.get("thumb")), None)} | view(j))
    return sorted(out, key=lambda j: j["created"], reverse=True)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job, d = jobs.load(job_id), jobs.folder(job_id)
    for c in job.get("clips") or []:
        c["local"] = (d / c["file"]).is_file()
    return job | view(job) | {"server_now": time.time()}  # elapsed time is measured on the server's clock


@app.post("/api/jobs/{job_id}/render")
def render_picks(job_id: str, body: RenderRequest):
    """Render the candidates the user ticked (after review, or extra ones after a finished job)."""
    picks = []

    def prepare(job):
        cands = job.get("candidates") or []
        if not cands:  # failed/cancelled renders can be retried too
            raise HTTPException(409, "Job ini tidak sedang menunggu pilihan clip")
        for p in body.picks:
            if p.index >= len(cands) or not 5 <= p.end_seconds - p.start_seconds <= 300:
                raise HTTPException(400, "Pilihan clip tidak valid (durasi harus 5-300 detik)")
            if job.get("duration") and p.end_seconds > job["duration"]:
                raise HTTPException(400, "Waktu selesai melebihi durasi video")
            cands[p.index].update(p.model_dump(include={"title", "hook_text", "caption"}, exclude_none=True))  # kept for a retry
            picks.append(cands[p.index] | {"index": p.index, "start_seconds": p.start_seconds, "end_seconds": p.end_seconds})
    jobs.queue_run(job_id, "render", lambda job: pipeline.run_job(job, picks), prepare)
    return {"queued": len(picks)}


def _clip(job, n):
    clips = job.get("clips") or []
    if not 0 <= n < len(clips):
        raise HTTPException(404, "Clip tidak ditemukan")
    return clips[n]


@app.post("/api/jobs/{job_id}/clips/{n}/rate")
def rate_clip(job_id: str, n: int, body: Rating):
    """👍/👎 on a clip; the AI reads these ratings when picking moments for the next jobs."""
    _clip(jobs.load(job_id), n)  # an unknown clip is 404 even while the job runs (clips are never removed)
    jobs.edit(job_id, lambda job: _clip(job, n).update(rating=body.rating))
    return {"rating": body.rating}


@app.post("/api/jobs/{job_id}/clips/{n}/text")
def edit_clip_text(job_id: str, n: int, body: ClipText):
    """Fix the title or post caption of a finished clip (the hook is burned into the video, so it stays)."""
    _clip(jobs.load(job_id), n)  # 404 before 409, as for ratings

    def change(job):
        _clip(job, n).update(body.model_dump())
        return job, _clip(job, n)
    job, clip = jobs.edit(job_id, change)
    # the caption .txt beside the clip on Drive (slow, so outside the lock); clips uploaded before drive_path existed
    # can't be found there
    return {"drive_txt": pipeline.update_drive_txt(job, clip, jobs.folder(job_id)) if clip.get("drive_path") else None}


@app.post("/api/jobs/{job_id}/upload")
def upload_job(job_id: str):
    """Move a job's clips that are still on this server to Google Drive."""
    d = jobs.folder(job_id)
    if pipeline.drive_state() != "ready":
        raise HTTPException(409, "Google Drive belum terhubung")

    def prepare(job):
        if not pipeline.pending_drive_clips(job, d):
            raise HTTPException(409, "Tidak ada clip di server yang perlu dipindahkan")
    jobs.queue_run(job_id, "upload", lambda job: pipeline.run_job(job, upload_only=True), prepare)
    return {"queued": True}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    jobs.cancel(job_id)
    return {"cancelling": job_id}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    jobs.delete(job_id)
    return {"deleted": job_id}


@app.get("/api/jobs/{job_id}/{name}")
def get_file(job_id: str, name: str):
    if not FILE_RE.fullmatch(name):
        raise HTTPException(404)
    path = jobs.folder(job_id) / name
    if not path.is_file():
        raise HTTPException(404)
    if name.endswith(".jpg"):
        return FileResponse(path, media_type="image/jpeg")
    return FileResponse(path, media_type="video/mp4", filename=name)


app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static"), html=True))
