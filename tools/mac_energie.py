"""Energie, CPU-Zeit und Weckrufe eigener Prozesse am Mac messen - ohne Administratorrechte.

macOS führt je Prozess einen CPU-Energiezähler (proc_pid_rusage, RUSAGE_INFO_V6: ri_energy_nj). Grafikchip,
Neural Engine und der Anteil im WindowServer stecken nicht darin.

    .venv/bin/python tools/mac_energie.py PID [PID ...] [--sekunden 60] [--verlauf]
"""
from __future__ import annotations

import argparse
import ctypes
import time

_FIELDS = [
    "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins", "wired_size", "resident_size",
    "phys_footprint", "proc_start_abstime", "proc_exit_abstime", "child_user_time", "child_system_time",
    "child_pkg_idle_wkups", "child_interrupt_wkups", "child_pageins", "child_elapsed_abstime", "diskio_bytesread",
    "diskio_byteswritten", "cpu_time_qos_default", "cpu_time_qos_maintenance", "cpu_time_qos_background",
    "cpu_time_qos_utility", "cpu_time_qos_legacy", "cpu_time_qos_user_initiated", "cpu_time_qos_user_interactive",
    "billed_system_time", "serviced_system_time", "logical_writes", "lifetime_max_phys_footprint", "instructions",
    "cycles", "billed_energy", "serviced_energy", "interval_max_phys_footprint", "runnable_time", "flags",
    "user_ptime", "system_ptime", "pinstructions", "pcycles", "energy_nj", "penergy_nj", "secure_time_in_system",
    "secure_ptime_in_system", "neural_footprint", "lifetime_max_neural_footprint", "interval_max_neural_footprint",
]


class _RUsage(ctypes.Structure):
    _fields_ = ([("uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in _FIELDS]
                + [("reserved", ctypes.c_uint64 * 9)])


class _Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


_libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
_libc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
_tb = _Timebase()
_libc.mach_timebase_info(ctypes.byref(_tb))


def read(pid: int) -> dict | None:
    r = _RUsage()
    if _libc.proc_pid_rusage(pid, 6, ctypes.byref(r)) != 0:
        return None
    return {"cpu_s": (r.user_time + r.system_time) * _tb.numer / _tb.denom / 1e9,
            "energy_j": r.energy_nj / 1e9, "wakeups": r.pkg_idle_wkups + r.interrupt_wkups}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("pids", type=int, nargs="+")
    p.add_argument("--sekunden", type=int, default=60)
    p.add_argument("--verlauf", action="store_true", help="Weckrufe je Sekunde mit ausgeben")
    a = p.parse_args()
    first = {pid: read(pid) for pid in a.pids}
    trace = {pid: [] for pid in a.pids}
    prev = dict(first)
    for _ in range(a.sekunden):
        time.sleep(1)
        for pid in a.pids:
            cur = read(pid)
            if cur and prev[pid]:
                trace[pid].append(round(cur["wakeups"] - prev[pid]["wakeups"]))
            prev[pid] = cur
    for pid in a.pids:
        if not first[pid] or not prev[pid]:
            print(f"{pid}: nicht lesbar (beendet oder fremder Prozess)")
            continue
        n = max(1, len(trace[pid]))
        d = {k: prev[pid][k] - first[pid][k] for k in first[pid]}
        print(f"{pid}: {d['wakeups'] / n:6.1f} Weckrufe/s  {d['cpu_s'] / n * 1000:6.1f} ms CPU/s  "
              f"{d['energy_j'] / n * 1000:6.1f} mW  ({n} s)")
        if a.verlauf:
            print("   Verlauf:", " ".join(map(str, trace[pid])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
