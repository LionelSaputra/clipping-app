import os
import tempfile

# Isolate tests from real jobs/settings and local .env; must run before `pipeline` is imported.
os.environ["JOBS_DIR"] = tempfile.mkdtemp(prefix="clipper-test-")
os.environ["APP_PASSWORD"] = ""
os.environ["CLIPPER_NO_DOTENV"] = "1"
