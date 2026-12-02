"""Container entrypoint: runs the API and (on single-container hosts such as
Hugging Face Spaces) the background worker alongside it."""
from __future__ import annotations

import os
import signal
import subprocess
import sys


def main() -> int:
    is_space = bool(os.getenv("SPACE_ID"))
    port = os.getenv("PORT") or ("7860" if is_space else "8000")
    run_worker = os.getenv("START_WORKER") == "1" or is_space

    worker = None
    if run_worker:
        worker = subprocess.Popen([sys.executable, "-m", "stockai.worker"])

    api = subprocess.Popen([
        sys.executable, "-m", "uvicorn", "api.main:app",
        "--host", os.getenv("HOST", "0.0.0.0"), "--port", port,  # noqa: S104
        "--proxy-headers", "--forwarded-allow-ips", "*",
    ])

    def _stop(signum, _frame):  # noqa: ANN001
        for proc in (api, worker):
            if proc and proc.poll() is None:
                proc.terminate()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    code = api.wait()
    if worker and worker.poll() is None:
        worker.terminate()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
