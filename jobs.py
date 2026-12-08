"""Job lifecycle: the only code that reads or writes jobs/<id>/job.json.

A job is idle (done, error, cancelled, review) or has a run queued or working on it. Only idle jobs can be edited,
queued or deleted; only non-idle ones can be cancelled. One lock covers every check-then-write, so two teammates
clicking at once (or the API and a run's thread) never overwrite each other."""
import contextlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

DIR = Path(os.environ.get("JOBS_DIR", Path(__file__).parent / "jobs"))  # read after pipeline loaded .env
IDLE = {"done", "error", "cancelled", "review"}
WAIT = {"analyze": "Menunggu job sebelumnya selesai...", "render": "Menunggu job sebelumnya selesai...",
        "upload": "Menunggu job sebelumnya selesai, lalu upload ke Google Drive..."}

_lock = threading.RLock()  # re-entrant: edit()/queue_run() save while holding it
_cancelled = set()
_dead = set()  # runs whose thread crashed before saving an idle status (e.g. disk full)


class NotFound(Exception):
    pass


class Busy(Exception):
    pass


class NotRunning(Exception):
    pass


class Cancelled(Exception):
    pass


def folder(job_id):
    if not re.fullmatch(r"[0-9a-f]{12}", job_id) or not (DIR / job_id).is_dir():
        raise NotFound("Job tidak ditemukan")
    return DIR / job_id


def load(job_id):
    try:
        return json.loads((folder(job_id) / "job.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotFound("Job tidak ditemukan") from None


def all():
    """Every readable job; a half-written or corrupt job.json is skipped."""
    for p in DIR.glob("*/job.json"):
        try:
            yield json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue


def atomic_write(path, text, mode=None):
    """Write text via a sibling .tmp file and replace, retrying brief Windows file-lock collisions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    if mode is not None:
        with contextlib.suppress(OSError):
            os.chmod(tmp, mode)
    for _ in range(20):
        try:
            return tmp.replace(path)
        except PermissionError:  # Windows: a concurrent reader may hold the file open briefly
            time.sleep(0.05)
    return tmp.replace(path)


def save(job):
    with _lock:
        atomic_write(DIR / job["id"] / "job.json", json.dumps(job, ensure_ascii=False, indent=1))


def check_cancel(job_id):
    if job_id in _cancelled:
        raise Cancelled()


def step(job, status, message=""):
    """A run's progress. Moving on to a working status is where a cancel lands; reaching an idle one ends the run."""
    with _lock:
        if status not in IDLE:
            check_cancel(job["id"])
        else:
            _cancelled.discard(job["id"])
        if status != "queued":
            job.pop("queued_for", None)
        job["status"], job["message"] = status, message
        save(job)


def _busy(job):
    return job.get("status") not in IDLE and job["id"] not in _dead


def _start(job, queued_for, run):
    job["queued_for"], job["error"] = queued_for, None  # a retry must not show the last failure while it waits
    step(job, "queued", WAIT[queued_for])  # saved before the thread starts: a double click sees it queued
    _dead.discard(job["id"])  # only after save succeeds: a full-disk failure must keep it deletable
    snapshot = dict(job)  # the run's thread changes job from now on; callers get a copy that stays put

    def _run():
        try:
            run(job)
        except BaseException:
            _dead.add(job["id"])
            raise

    threading.Thread(target=_run, daemon=True).start()
    return snapshot


def create(url, settings, run, **extra):
    """A new job, queued for analysis; run(job) is called on its own thread."""
    job = {"id": uuid.uuid4().hex[:12], "url": url, "created": datetime.now().isoformat(timespec="seconds"),
           "settings": settings, "title": None, "status": "queued", "message": "", "clips": [], "error": None, **extra}
    with _lock:
        return _start(job, "analyze", run)


def queue_run(job_id, queued_for, run, prepare=None):
    """Queue another run ("render" or "upload") on an idle job. prepare(job) may check or change the job under the
    same lock, and raise to refuse; run(job) is then called on its own thread."""
    with _lock:
        job = load(job_id)
        if _busy(job):
            raise Busy("Job ini masih berjalan")
        if prepare:
            prepare(job)
        _cancelled.discard(job_id)  # a cancel that arrived as the last run ended must not hit this one
        return _start(job, queued_for, run)


def edit(job_id, change):
    """Apply change(job) to an idle job and save it; returns what change returned."""
    with _lock:
        job = load(job_id)
        if _busy(job):  # the running thread would overwrite job.json
            raise Busy("Tunggu job selesai dulu")
        out = change(job)
        save(job)
        return out


def cancel(job_id):
    with _lock:
        if not _busy(load(job_id)):
            raise NotRunning("Job ini tidak sedang berjalan")
        _cancelled.add(job_id)


def delete(job_id):
    with _lock:
        d = folder(job_id)
        if _busy(load(job_id)):
            raise Busy("Job ini masih berjalan. Batalkan dulu.")
        try:
            shutil.rmtree(d)
        except OSError:  # Windows: a clip still open in a preview or download
            raise Busy("Ada file clip yang sedang dibuka (preview atau download). Tutup dulu, lalu hapus lagi.") from None


def recover():
    """Runs live in threads, so after a restart an unfinished job would look running forever."""
    for job in list(all()):
        if job.get("status") not in IDLE:
            job["error"] = "Server dimulai ulang sebelum job ini selesai. Silakan jalankan lagi."
            try:
                step(job, "error", "Terhenti")
            except OSError:  # disk full: mark dead so the user can still delete the job to free space
                _dead.add(job["id"])
