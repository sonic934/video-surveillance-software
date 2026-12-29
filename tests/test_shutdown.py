import subprocess
import sys
import time

from nvr.sysinfo import apply_process_priority
from nvr.winjob import stop_child


def test_stop_child_kills_stuck_process():
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    started = time.time()
    stop_child(proc, wait_s=0.4)
    assert proc.poll() is not None
    assert time.time() - started < 2.0


def test_priority_helper_is_safe_off_windows():
    apply_process_priority(False)
    apply_process_priority(True)
