import os
import tempfile

# Isolate tests from real jobs/settings; must run before `pipeline` is imported.
os.environ["JOBS_DIR"] = tempfile.mkdtemp(prefix="clipper-test-")
os.environ["APP_PASSWORD"] = ""
