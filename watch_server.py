"""Run SweetBot and reload the server when local source files are saved."""

import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep


ROOT = Path(__file__).resolve().parent
POLL_INTERVAL = 0.25
SETTLE_TIME = 0.5


def source_state():
    static = (ROOT / "static").rglob("*")
    paths = [ROOT / ".env", *ROOT.glob("*.py"), *(path for path in static if path.suffix in {".js", ".css", ".html"})]
    state = {}
    for path in paths:
        if path == Path(__file__).resolve():
            continue
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        state[path] = (info.st_ino, info.st_mtime_ns, info.st_size)
    return state


def stop(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def watch(arguments):
    command = [sys.executable, str(ROOT / "server.py"), *arguments]
    if "-h" in arguments or "--help" in arguments:
        return subprocess.call(command, cwd=ROOT)

    active = observed = source_state()
    observed_at = monotonic()
    reloaded = False
    print("SweetBot auto-reload is on. Press Ctrl+C to stop.", flush=True)
    process = subprocess.Popen(command, cwd=ROOT)
    try:
        while True:
            sleep(POLL_INTERVAL)
            current = source_state()
            if current != observed:
                observed, observed_at = current, monotonic()
            if observed != active:
                if monotonic() - observed_at >= SETTLE_TIME:
                    print("SweetBot files changed. Restarting the server…", flush=True)
                    stop(process)
                    active = observed
                    process = subprocess.Popen(command, cwd=ROOT)
                    reloaded = True
            elif process is not None and process.poll() is not None:
                if not reloaded:
                    return process.returncode
                print("SweetBot stopped after the reload. Waiting for the next edit.", flush=True)
                process = None
    except KeyboardInterrupt:
        return 0
    finally:
        stop(process)


def interrupt(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    sys.exit(watch(sys.argv[1:]))
