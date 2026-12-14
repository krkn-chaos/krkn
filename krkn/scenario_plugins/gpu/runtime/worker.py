# Copyright 2026 The Krkn Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Externally coordinated GPU fault worker."""

import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import common, devices
from .limit_worker import run_limit_worker
from .load_worker import run_load_worker
from .parameters import LIMIT_FAULTS
from .worker_support import _emit, _worker_timings


def run_worker(environ=None, *, driver=None, smi=None, pods_loader=devices.pod_resource_devices,
               emit=None, sleep=time.sleep, clock=time.monotonic, start_file=common.START_FILE):
    """Apply the selected GPU fault and report setup, pressure, and cleanup."""
    emit = (lambda line: print(line, flush=True)) if emit is None else emit
    environ = os.environ if environ is None else environ
    if environ.get("GPU_FAULT_TYPE") in LIMIT_FAULTS:
        return run_limit_worker(environ, smi, pods_loader, emit, sleep, clock, start_file)
    return run_load_worker(environ, driver, smi, pods_loader, emit, sleep, clock, start_file)


def main():
    """Install signal cancellation and a bounded process lifetime."""
    emit = lambda line: print(line, flush=True)
    try:
        setup, duration, recovery = _worker_timings(os.environ)
    except ValueError as exc:
        _emit(emit, {"phase": "error", "message": str(exc), "cleanup": {}, "cleanup_errors": []})
        return 1
    timer = threading.Timer(
        setup + duration + recovery + common.LIFETIME_MARGIN_SECONDS,
        os._exit,
        args=(1,),
    )
    timer.daemon = True
    timer.start()

    def cancel(signum, _frame):
        if os.environ.get("GPU_FAULT_TYPE") in LIMIT_FAULTS:
            Path(common.STOP_FILE).touch()
            return
        raise common.WorkerCancelled(f"worker received signal {signum}")

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, cancel)
    try:
        run_worker()
        return 0
    except common.WorkerError:
        return 1
    finally:
        timer.cancel()


if __name__ == "__main__":
    sys.exit(main())
