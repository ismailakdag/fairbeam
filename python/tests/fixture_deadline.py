"""One bounded native acquisition per CLI invocation, including setup and suspend."""
import math
import os
import subprocess
import sys
import time

from fairbeam.procutil import popen_group, release_group, terminate_group

CASE_SECONDS = 1800
CUDA_STEP = "OPENEMS_CUDA_FUSED_STEP"


def launch(module, *, split_cuda=False, case_seconds=None):
    deadline = CASE_SECONDS if case_seconds is None else float(case_seconds)
    if not math.isfinite(deadline) or not 0 < deadline <= CASE_SECONDS:
        raise ValueError(f"Acquisition deadline must be positive and at most {CASE_SECONDS} seconds")
    # Import main without re-entering the CLI wrapper. Keep the caller's cwd
    # so relative output paths resolve exactly as they did in the parent.
    env = os.environ.copy()
    if split_cuda and sys.platform == "win32":
        # #476. Request separate half-steps before loading native libraries.
        # An explicit fused reproduction must still be possible.
        env.setdefault(CUDA_STEP, "0")
    command = [sys.executable, "-B", "-c",
               "import importlib, sys; importlib.import_module(sys.argv.pop(1)).main()",
               module, *sys.argv[1:]]
    start, wall = time.monotonic(), time.time()

    def remaining():
        return deadline - max(time.monotonic() - start, time.time() - wall)

    proc = popen_group(command, env=env)
    try:
        while (left := remaining()) > 0:
            try:
                code = proc.wait(timeout=min(1., left))
            except subprocess.TimeoutExpired:
                continue
            if code:
                raise SystemExit(code)
            if remaining() >= 0:
                return
            break
        label = "30-minute" if deadline == CASE_SECONDS else f"{deadline:g}-second"
        raise TimeoutError(f"{label} acquisition deadline including suspend")
    finally:
        try:
            if proc.poll() is None:
                terminate_group(proc.pid, grace=0, job=proc.win_job)
                proc.wait(timeout=15)
        finally:
            release_group(proc)
