import pytest

import jobs


@pytest.fixture(autouse=True)
def tmp_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "DIR", tmp_path)


def new_job():
    runs = []
    job = jobs.create("https://www.youtube.com/watch?v=dQw4w9WgXcQ", {}, runs.append)
    return job, runs


def test_create_queues_an_analysis_run():
    job, runs = new_job()
    assert job is not runs[0]  # the caller's copy is not the dict the run's thread changes
    saved = jobs.load(job["id"])
    assert saved["status"] == "queued" and saved["queued_for"] == "analyze"
    assert [r["id"] for r in runs] == [job["id"]]


def test_running_job_refuses_edit_queue_and_delete():
    job, _ = new_job()
    jobs.step(job, "rendering")
    with pytest.raises(jobs.Busy):
        jobs.edit(job["id"], lambda j: None)
    with pytest.raises(jobs.Busy):
        jobs.queue_run(job["id"], "render", lambda j: None)
    with pytest.raises(jobs.Busy):
        jobs.delete(job["id"])
    assert "queued_for" not in jobs.load(job["id"])  # a working run is no longer waiting


def test_idle_job_refuses_cancel():
    job, _ = new_job()
    jobs.step(job, "done")
    with pytest.raises(jobs.NotRunning):
        jobs.cancel(job["id"])


def test_cancel_lands_at_the_next_step_and_ends_with_the_run():
    job, _ = new_job()
    jobs.cancel(job["id"])
    with pytest.raises(jobs.Cancelled):
        jobs.step(job, "downloading")
    jobs.step(job, "cancelled", "Dibatalkan")  # final statuses still save
    jobs.step(job, "downloading")  # the request does not outlive its run


def test_queue_run_clears_a_stale_cancel_and_refused_prepare_keeps_the_job():
    job, _ = new_job()
    jobs.cancel(job["id"])
    job["status"] = "error"  # the run died without reaching its own idle step
    jobs.save(job)

    def refuse(j):
        j["status"] = "changed"
        raise ValueError("bad picks")
    with pytest.raises(ValueError):
        jobs.queue_run(job["id"], "render", lambda j: None, prepare=refuse)
    assert jobs.load(job["id"])["status"] == "error"
    started = []
    job["error"] = "ffmpeg gagal"
    jobs.save(job)
    jobs.queue_run(job["id"], "upload", started.append)
    assert started[0]["queued_for"] == "upload"
    assert jobs.load(job["id"])["error"] is None  # the waiting retry no longer shows the old failure
    jobs.step(started[0], "uploading")  # no Cancelled from the old request


def test_recover_marks_interrupted_jobs_and_skips_corrupt_files(tmp_path):
    job, _ = new_job()
    jobs.step(job, "rendering")
    (tmp_path / "abcabcabcabc").mkdir()
    (tmp_path / "abcabcabcabc" / "job.json").write_text("{half", encoding="utf-8")
    jobs.recover()
    saved = jobs.load(job["id"])
    assert saved["status"] == "error" and "dimulai ulang" in saved["error"]
    assert [j["id"] for j in jobs.all()] == [job["id"]]


def test_load_refuses_ids_outside_the_jobs_folder():
    for bad in ("../app", "ABCDEFABCDEF", "abcabcabcabc"):
        with pytest.raises(jobs.NotFound):
            jobs.load(bad)


def test_crashed_thread_and_full_disk_recover(tmp_path, monkeypatch):
    import threading
    done = threading.Event()

    def crash(j):
        try:
            raise OSError("No space left on device")
        finally:
            done.set()

    job = jobs.create("https://youtu.be/x", {}, crash)
    assert done.wait(2)
    threading.Event().wait(0.02)
    jobs.delete(job["id"])  # dead thread must not block deletion
    job2, _ = new_job()
    jobs.step(job2, "rendering")
    monkeypatch.setattr(jobs, "save", lambda j: (_ for _ in ()).throw(OSError("disk full")))
    jobs.recover()  # must not raise at startup, and must mark job2 dead so it can be deleted to free disk
    assert job2["id"] in jobs._dead
    jobs.delete(job2["id"])
