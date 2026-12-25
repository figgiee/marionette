"""An idle server must stay small: MCP clients start one per open session."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

# Committed (private) memory of the current process, in MB.
PRIVATE_MB = """
import ctypes
from ctypes import wintypes

class Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage", "PrivateUsage",
        )
    ]

kernel32 = ctypes.WinDLL("kernel32")
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
counters = Counters(cb=ctypes.sizeof(Counters))
assert kernel32.K32GetProcessMemoryInfo(
    kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
)
print(counters.PrivateUsage // 2**20)
"""


def run(code: str, **env: str) -> str:
    base = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
    base["PYTHONPATH"] = str(SRC)
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**base, **env},
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return done.stdout.strip()


SHOW = "import os, marionette_mcp; print(os.environ['OPENBLAS_NUM_THREADS'])"


def test_numpy_gets_one_thread_by_default():
    assert run(SHOW) == "1"


def test_a_value_the_user_set_is_kept():
    assert run(SHOW, OPENBLAS_NUM_THREADS="8") == "8"


@pytest.mark.skipif(sys.platform != "win32", reason="reads Windows memory counters")
@pytest.mark.skipif((os.cpu_count() or 1) < 16, reason="too few threads to show the cost")
@pytest.mark.parametrize("package", ["marionette_mcp", "poppet_mcp"])
def test_an_idle_server_stays_small(package):
    assert int(run(f"import {package}.server, numpy\n" + PRIVATE_MB)) < 200
