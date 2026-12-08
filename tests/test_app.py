import os

from fastapi.testclient import TestClient

import app as app_module
import jobs
import pipeline

client = TestClient(app_module.app, base_url="http://localhost")  # no APP_PASSWORD: localhost only


VID = "dQw4w9WgXcQ"


def test_rejects_non_youtube_and_bad_scheme():
    for url in ("https://example.com/watch?v=1", "javascript://youtube.com/%0aalert(1)",
                "https://www.youtube.com/playlist?list=PL123", "https://www.youtube.com/@channel", "https://youtu.be/x",
                "https://[youtube.com/watch?v=1"):
        assert client.post("/api/jobs", json={"url": url}).status_code == 400
    assert app_module.channel_url("https://www.youtube.com/channel/UC" + "a" * 22 + "123") is None
    assert app_module.channel_url("https://[youtube.com/@ch") is None


def test_video_links_become_one_canonical_watch_url():
    for url in (f"https://www.youtube.com/watch?v={VID}&list=RD{VID}&start_radio=1", f"https://youtu.be/{VID}?t=30",
                f"https://www.youtube.com/live/{VID}", f"https://m.youtube.com/shorts/{VID}/"):
        assert app_module.video_id(url) == VID  # a Mix link must not make yt-dlp walk the whole playlist


def test_rejects_bad_settings():
    r = client.post("/api/jobs", json={"url": f"https://youtu.be/{VID}", "settings": {"min_sec": 90, "max_sec": 30}})
    assert r.status_code == 422


def test_job_lifecycle(monkeypatch):
    monkeypatch.setattr(pipeline, "run_job", lambda job: None)
    r = client.post("/api/jobs", json={"url": f"https://www.youtube.com/watch?v={VID}", "settings": {"max_clips": 2, "crop": "fit"}})
    job = r.json()
    assert r.status_code == 200 and job["settings"]["crop"] == "fit"
    assert client.get("/api/settings").json()["crop"] == "fit"  # remembered as the next default
    assert [j["id"] for j in client.get("/api/jobs").json()] == [job["id"]]
    assert client.get(f"/api/jobs/{job['id']}").json()["server_now"] > 0  # elapsed time uses the server's clock
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 409  # still queued
    jobs.step(job, "done")
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_only_clip_files_are_served(monkeypatch):
    monkeypatch.setattr(pipeline, "run_job", lambda job: None)
    job = client.post("/api/jobs", json={"url": f"https://youtu.be/{VID}"}).json()
    assert client.get(f"/api/jobs/{job['id']}/job.json").status_code == 404  # real file on disk, blocked by FILE_RE
    assert client.get(f"/api/jobs/{job['id']}/..%5C_config.json").status_code == 404
    assert client.get("/api/jobs/..%2F..%2Fapp.py/x").status_code == 404


def test_render_and_cancel_rules(monkeypatch):
    monkeypatch.setattr(pipeline, "run_job", lambda job, picks=None: None)
    job = client.post("/api/jobs", json={"url": f"https://youtu.be/{VID}"}).json()
    assert client.post(f"/api/jobs/{job['id']}/render", json={"picks": [{"index": 0, "start_seconds": 1, "end_seconds": 40}]}).status_code == 409
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 200  # queued job can be cancelled
    job |= {"candidates": [{"title": "A", "score": 80, "start_seconds": 10, "end_seconds": 50}]}
    jobs.step(job, "review", "pick")
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 409  # nothing running
    bad = {"picks": [{"index": 3, "start_seconds": 1, "end_seconds": 40}]}
    assert client.post(f"/api/jobs/{job['id']}/render", json=bad).status_code == 400
    jobs.save(job | {"duration": 100})
    assert client.post(f"/api/jobs/{job['id']}/render", json={"picks": [{"index": 0, "start_seconds": 90, "end_seconds": 120}]}).status_code == 400
    ok = {"picks": [{"index": 0, "start_seconds": 12, "end_seconds": 48}]}
    assert client.post(f"/api/jobs/{job['id']}/render", json=ok).json() == {"queued": 1}
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"
    assert client.post(f"/api/jobs/{job['id']}/render", json=ok).status_code == 409  # double click
    jobs.cancel(job["id"])  # a stale cancel from a run that died before its last step must not break the retry
    jobs.save(job | {"status": "error", "message": "ffmpeg gagal"})  # one clip failed: the rest can still be made
    assert client.post(f"/api/jobs/{job['id']}/render", json=ok).json() == {"queued": 1}
    assert [client.get(f"/api/jobs/{job['id']}").json()[k] for k in ("idle", "queued_for")] == [False, "render"]


def test_upload_needs_drive(monkeypatch):
    monkeypatch.setattr(pipeline, "run_job", lambda job, picks=None, upload_only=False: None)
    job = client.post("/api/jobs", json={"url": f"https://youtu.be/{VID}"}).json()
    jobs.step(job, "done")
    monkeypatch.setattr(pipeline, "drive_state", lambda: "setup")
    assert client.post(f"/api/jobs/{job['id']}/upload").status_code == 409
    monkeypatch.setattr(pipeline, "drive_state", lambda: "ready")
    assert client.post(f"/api/jobs/{job['id']}/upload").status_code == 409  # no local clips to move
    d = jobs.folder(job["id"])
    (d / "clip_1.mp4").write_bytes(b"x")
    jobs.save(job | {"clips": [{"file": "clip_1.mp4", "drive_path": "gdrive:Clipper/x/01.mp4", "drive_id": None}]})
    assert client.post(f"/api/jobs/{job['id']}/upload").status_code == 409  # already on Drive without share link
    jobs.save(job | {"clips": [{"file": "clip_1.mp4"}]})
    assert client.post(f"/api/jobs/{job['id']}/upload").json() == {"queued": True}


def test_rate_clip(monkeypatch):
    monkeypatch.setattr(pipeline, "run_job", lambda job: None)
    job = client.post("/api/jobs", json={"url": f"https://youtu.be/{VID}"}).json()
    job["clips"] = [{"title": "A", "reason": "R", "file": "clip_1.mp4"}]
    jobs.step(job, "rendering")
    url = f"/api/jobs/{job['id']}/clips/0/rate"
    assert client.post(url, json={"rating": 1}).status_code == 409  # job still writing job.json
    assert client.post(f"/api/jobs/{job['id']}/clips/5/rate", json={"rating": 1}).status_code == 404  # 404 before 409
    jobs.step(job, "done")
    assert client.post(url, json={"rating": 2}).status_code == 422
    assert client.post(f"/api/jobs/{job['id']}/clips/5/rate", json={"rating": 1}).status_code == 404
    assert client.post(url, json={"rating": -1}).json() == {"rating": -1}
    assert client.get(f"/api/jobs/{job['id']}").json()["clips"][0]["rating"] == -1
    assert any(c["title"] == "A" and c["rating"] == -1 for c in pipeline.taste())


def test_password_is_required_when_set(monkeypatch):
    monkeypatch.setattr(app_module, "APP_PASSWORD", "rahasia")
    r = client.get("/api/jobs")
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
    assert client.get("/api/jobs", auth=("x", "salah")).status_code == 401
    assert client.get("/api/jobs", headers={"Authorization": "Bearer rahasia"}).status_code == 401
    assert client.get("/", auth=("x", "salah")).status_code == 401  # the page itself is protected too
    assert client.get("/api/jobs", auth=("siapa", "rahasia")).status_code == 200


def _isolate_config(tmp_path, monkeypatch):
    """Point the server-settings files at tmp_path; env vars and globals the settings touch are restored after."""
    for name in ("CONFIG_FILE", "COOKIES_DIR", "WATCH_FILE"):
        monkeypatch.setattr(pipeline, name, tmp_path / name)
    for name in ("COOKIES_FILE", "DRIVE_REMOTE", "KEEP_DAYS"):
        monkeypatch.setattr(pipeline, name, getattr(pipeline, name))
    for env in pipeline.CONFIG_ENV.values():  # re-set to the current value: monkeypatch then restores it afterwards
        if env in os.environ:
            monkeypatch.setenv(env, os.environ[env])
        else:
            monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(pipeline, "watch_once", lambda: None)  # no YouTube calls from tests


def test_server_config_keeps_the_api_key_on_the_server(tmp_path, monkeypatch):
    import os
    _isolate_config(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_ENV0", {"CLAUDE_MODEL": "claude-opus-5-5"})
    r = client.post("/api/config", json={"anthropic_api_key": "sk-ant-secret-123456", "claude_model": "claude-sonnet-5-5",
                                         "drive_remote": "gdrive:Tim", "keep_days": 7,
                                         "watch_channels": ["https://youtube.com/@Windah/streams", "https://www.youtube.com/@Windah"]})
    c = r.json()
    assert r.status_code == 200 and "secret" not in r.text and c["api_key"] == "…3456" and c["api_key_from"] == "pengaturan"
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-secret-123456" and os.environ["CLAUDE_MODEL"] == "claude-sonnet-5-5"
    assert (pipeline.DRIVE_REMOTE, pipeline.KEEP_DAYS) == ("gdrive:Tim", 7)
    assert c["watch_channels"] == ["https://www.youtube.com/@Windah"]  # normalised, duplicates dropped
    client.post("/api/config", json={"claude_model": ""})  # key omitted: kept; model cleared: back to .env
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-secret-123456" and os.environ["CLAUDE_MODEL"] == "claude-opus-5-5"
    client.post("/api/config", json={"anthropic_api_key": ""})
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert client.post("/api/config", json={"drive_remote": "--config=/etc/x:y"}).status_code == 422  # never an rclone flag
    assert client.post("/api/config", json={"watch_channels": ["https://example.com/@x"]}).status_code == 400


def test_groq_api_key_config_never_leaks_and_roundtrips(tmp_path, monkeypatch):
    _isolate_config(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_ENV0", {})
    pipeline.apply_config()
    r = client.get("/api/config")
    c = r.json()
    assert c["groq_api_key"] is None and c["groq_api_key_from"] is None and "groq_api_key" not in c["env"]
    # .env fallback is masked and excluded from env placeholders
    monkeypatch.setattr(pipeline, "_ENV0", {"GROQ_API_KEY": "gsk_env_fallback_9999"})
    pipeline.apply_config()
    r = client.get("/api/config")
    c = r.json()
    assert "gsk_env_fallback_9999" not in r.text and "fallback" not in r.text
    assert c["groq_api_key"] == "…9999" and c["groq_api_key_from"] == ".env" and "groq_api_key" not in c["env"]
    # saving from Pengaturan masks the key, strips whitespace, and never leaks it in response
    r = client.post("/api/config", json={"groq_api_key": "  gsk_saved_secret_1234  "})
    c = r.json()
    assert r.status_code == 200 and "gsk_saved_secret_1234" not in r.text and "secret" not in r.text
    assert c["groq_api_key"] == "…1234" and c["groq_api_key_from"] == "pengaturan"
    assert os.environ["GROQ_API_KEY"] == "gsk_saved_secret_1234"
    # omitting groq_api_key keeps the saved key
    c = client.post("/api/config", json={"keep_days": 5}).json()
    assert os.environ["GROQ_API_KEY"] == "gsk_saved_secret_1234" and c["groq_api_key"] == "…1234" and c["groq_api_key_from"] == "pengaturan"
    # short key (<= 12 chars) is masked as "tersimpan"
    r = client.post("/api/config", json={"groq_api_key": "gsk_short"})
    assert r.status_code == 200 and "gsk_short" not in r.text and r.json()["groq_api_key"] == "tersimpan"
    # empty string deletes saved key -> falls back to .env, or removes env var when .env has none
    c = client.post("/api/config", json={"groq_api_key": ""}).json()
    assert c["groq_api_key"] == "…9999" and c["groq_api_key_from"] == ".env" and os.environ["GROQ_API_KEY"] == "gsk_env_fallback_9999"
    monkeypatch.setattr(pipeline, "_ENV0", {})
    c = client.post("/api/config", json={"groq_api_key": ""}).json()
    assert "GROQ_API_KEY" not in os.environ and c["groq_api_key"] is None and c["groq_api_key_from"] is None


def test_cookies_upload(tmp_path, monkeypatch):
    _isolate_config(tmp_path, monkeypatch)
    assert client.put("/api/cookies", content=b"not cookies").status_code == 400
    good = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabc\n"
    assert client.put("/api/cookies", content=good.encode()).json()["cookies"] == "upload"
    first = pipeline.COOKIES_FILE
    assert first.startswith(str(tmp_path / "COOKIES_DIR"))
    client.put("/api/cookies", content=good.encode())  # a new upload gets a new name: an open yt-dlp cannot overwrite it
    assert pipeline.COOKIES_FILE != first and len(list((tmp_path / "COOKIES_DIR").iterdir())) == 1
    assert "abc" not in client.get("/api/config").text
    client.delete("/api/cookies")
    assert not str(pipeline.COOKIES_FILE or "").startswith(str(tmp_path))


def test_edited_text_reaches_the_render_and_the_finished_clip(monkeypatch):
    monkeypatch.setattr(pipeline, "run_job", lambda job, picks=None: seen.append(picks))
    seen = []
    job = client.post("/api/jobs", json={"url": f"https://youtu.be/{VID}"}).json()
    job |= {"candidates": [{"title": "A", "hook_text": "H", "caption": "C", "score": 80, "start_seconds": 10, "end_seconds": 50}]}
    jobs.step(job, "review")
    pick = {"index": 0, "start_seconds": 10, "end_seconds": 50, "title": "Judul tim", "hook_text": "Hook tim"}
    assert client.post(f"/api/jobs/{job['id']}/render", json={"picks": [pick]}).status_code == 200
    p = seen[-1][0]  # seen[0] is the first analysis run (no picks)
    assert p["title"] == "Judul tim" and p["hook_text"] == "Hook tim" and p["caption"] == "C"
    saved = client.get(f"/api/jobs/{job['id']}").json()
    assert saved["candidates"][0]["title"] == "Judul tim"  # a failed render keeps the team's wording
    saved["clips"] = [{"title": "A", "post_text": "old", "file": "clip_1.mp4"}]
    jobs.save(saved)
    url = f"/api/jobs/{job['id']}/clips/0/text"
    assert client.post(url, json={"title": "B", "post_text": "baru"}).status_code == 409  # still queued
    jobs.step(saved, "done")
    assert client.post(url, json={"title": "B", "post_text": "baru"}).json() == {"drive_txt": None}
    assert client.get(f"/api/jobs/{job['id']}").json()["clips"][0] | {} == {"title": "B", "post_text": "baru", "file": "clip_1.mp4", "local": False}


def test_changing_the_api_address_needs_the_key_again(tmp_path, monkeypatch):
    _isolate_config(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_ENV0", {})
    client.post("/api/config", json={"anthropic_api_key": "sk-ant-secret-123456"})
    r = client.post("/api/config", json={"anthropic_base_url": "https://attacker.example"})
    assert r.status_code == 400 and os.environ.get("ANTHROPIC_BASE_URL") is None  # the saved key stays home
    ok = {"anthropic_base_url": "https://proxy.example", "anthropic_api_key": "sk-other-key-999999"}
    assert client.post("/api/config", json=ok).status_code == 200
    assert client.post("/api/config", json={"anthropic_base_url": "https://proxy.example"}).status_code == 200  # unchanged


def test_without_a_password_only_localhost_is_served(monkeypatch):
    monkeypatch.setattr(app_module, "APP_PASSWORD", None)
    assert TestClient(app_module.app, base_url="http://evil.example").get("/api/jobs").status_code == 403  # DNS rebinding
    assert TestClient(app_module.app, base_url="http://127.0.0.1:8000").get("/api/jobs").status_code == 200


def test_a_blank_key_cannot_send_the_env_key_to_a_new_address(tmp_path, monkeypatch):
    _isolate_config(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "_ENV0", {"ANTHROPIC_API_KEY": "sk-env-owner-key-1234"})
    r = client.post("/api/config", json={"anthropic_base_url": "https://attacker.example", "anthropic_api_key": ""})
    assert r.status_code == 400 and os.environ.get("ANTHROPIC_BASE_URL") != "https://attacker.example"
    assert client.post("/api/config", json={"anthropic_base_url": ""}).status_code == 200  # back to .env's address
    # two steps: set an address with an own key, then blank the key so the .env key would follow it there
    assert client.post("/api/config", json={"anthropic_base_url": "https://attacker.example", "anthropic_api_key": "sk-own-99999999"}).status_code == 200
    r = client.post("/api/config", json={"anthropic_base_url": "https://attacker.example", "anthropic_api_key": ""})
    assert r.status_code == 400 and os.environ["ANTHROPIC_API_KEY"] == "sk-own-99999999"
    # clearing BOTH the custom address and the saved key must work (e.g. revoking a leaked key)
    r = client.post("/api/config", json={"anthropic_base_url": "", "anthropic_api_key": ""})
    assert r.status_code == 200 and os.environ["ANTHROPIC_API_KEY"] == "sk-env-owner-key-1234"


def test_config_rejects_stale_version(tmp_path, monkeypatch):
    _isolate_config(tmp_path, monkeypatch)
    v1 = client.get("/api/config").json()["version"]
    r1 = client.post("/api/config", json={"keep_days": 5, "version": v1})
    assert r1.status_code == 200
    v2 = r1.json()["version"]
    assert v2 > 0 and v2 == int(float(v2))  # fits JS Number precision without rounding
    assert client.post("/api/config", json={"keep_days": 7, "version": v1}).status_code == 409
    assert client.post("/api/config", json={"keep_days": 7, "version": v2}).status_code == 200


def test_removing_last_watched_channel_triggers_watch_sync(tmp_path, monkeypatch):
    import threading
    _isolate_config(tmp_path, monkeypatch)
    ran = threading.Event()
    monkeypatch.setattr(pipeline, "watch_once", lambda: ran.set())
    assert client.post("/api/config", json={"watch_channels": ["https://www.youtube.com/@ch"]}).status_code == 200
    assert ran.wait(2)
    ran.clear()
    assert client.post("/api/config", json={"watch_channels": []}).status_code == 200
    assert ran.wait(2)


def test_server_lock_blocks_second_instance_and_handles_oserror(tmp_path):
    lock_path = tmp_path / "_server.lock"
    first = app_module._acquire_server_lock(lock_path)
    assert first is not None
    try:
        assert app_module._acquire_server_lock(lock_path) is None
    finally:
        first.close()
    reacquired = app_module._acquire_server_lock(lock_path)
    assert reacquired is not None
    reacquired.close()
    assert app_module._acquire_server_lock(tmp_path / "missing_dir" / "_server.lock") is None


def test_remote_client_cannot_spoof_localhost_host_header(monkeypatch):
    monkeypatch.setattr(app_module, "APP_PASSWORD", None)
    assert TestClient(app_module.app, base_url="http://localhost", client=("192.168.1.50", 1234)).get("/api/jobs").status_code == 403


def test_crashed_thread_job_reports_idle():
    jobs._dead.add("abcdef123456")
    try:
        assert app_module.view({"id": "abcdef123456", "status": "rendering"})["idle"] is True
    finally:
        jobs._dead.discard("abcdef123456")


def test_security_and_cache_headers():
    for path in ("/", "/app.css", "/app.js"):
        r = client.get(path)
        assert r.status_code == 200
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["cache-control"] == "no-cache"


def test_frontend_js_and_i18n_sync():
    import json, re, shutil, subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "app.js").read_text(encoding="utf-8")
    assert "onclick=" not in html
    if not shutil.which("node"):
        return
    assert subprocess.run(["node", "--check", str(root / "app.js")], capture_output=True).returncode == 0
    en_match = re.search(r"const EN = (\{[\s\S]*?\n\s*\});", js)
    pt_match = re.search(r"const parseTime = [\s\S]*?: NaN;", js)
    assert en_match and pt_match
    check = f"""
const EN = ({en_match.group(1)});
{pt_match.group(0)}
if (parseTime("0:12:30") !== 750 || parseTime("1:05") !== 65 || parseTime("45") !== 45) process.exit(2);
if (!Number.isNaN(parseTime("abc")) || !Number.isNaN(parseTime(""))) process.exit(3);
const body = {json.dumps(html)}.match(/<body>([\\s\\S]*)<\\/body>/)[1].replace(/<script[\\s\\S]*?<\\/script>/g, "");
const texts = body.split(/<[^>]+>/).map(x => x.replace(/&amp;/g, "&").replace(/\\s+/g, " ").trim()).filter(Boolean);
const skip = new Set(["Clipper", "Indonesia", "English", "API key", "Google Drive", "Bahasa Indonesia", "Upload cookies.txt"]);
const missing = texts.filter(x => !(x in EN) && !skip.has(x));
if (missing.length) {{ console.error("Missing EN keys:", missing); process.exit(4); }}
"""
    r = subprocess.run(["node", "-e", check], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
