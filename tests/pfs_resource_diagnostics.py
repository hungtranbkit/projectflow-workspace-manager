"""Small CI resource snapshots to locate cumulative test-runner pressure.

The plugin observes only the pytest process, its direct child count, and
readable cgroup counters. It never enumerates process names or touches
processes, files, containers, or networks.
"""
from __future__ import annotations

import os
import resource
from pathlib import Path

_calls = 0
_config = None


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except (OSError, PermissionError):
        return "unavailable"


def _snapshot() -> str:
    pid = os.getpid()
    status = {}
    for line in _read(Path(f"/proc/{pid}/status")).splitlines():
        key, _, value = line.partition(":")
        if key in {"VmRSS", "VmPeak", "Threads"}:
            status[key] = value.strip().replace(" ", "")
    children = _read(Path(f"/proc/{pid}/task/{pid}/children"))
    child_count = len(children.split()) if children != "unavailable" else "unavailable"

    cgroup = Path("/sys/fs/cgroup")
    cgroup_path = ""
    for line in _read(Path("/proc/self/cgroup")).splitlines():
        if line.startswith("0::"):
            cgroup_path = line.split("::", 1)[1].lstrip("/")
            break
    if cgroup_path:
        cgroup = cgroup / cgroup_path
    memory_current = _read(cgroup / "memory.current")
    memory_peak = _read(cgroup / "memory.peak")
    memory_max = _read(cgroup / "memory.max")
    pids_current = _read(cgroup / "pids.current")
    pids_max = _read(cgroup / "pids.max")
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return (
        f"pid={pid} rss={status.get('VmRSS', 'unavailable')} "
        f"vmpeak={status.get('VmPeak', 'unavailable')} "
        f"peak_rss_kb={peak_rss} threads={status.get('Threads', 'unavailable')} "
        f"direct_children={child_count} cgroup_memory={memory_current}/"
        f"{memory_max} cgroup_peak={memory_peak} "
        f"cgroup_pids={pids_current}/{pids_max}"
    )


def _log(config, reason: str) -> None:
    reporter = config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(f"[pfs-test-resource] {reason}: {_snapshot()}")


def pytest_sessionstart(session) -> None:
    global _calls, _config
    _calls = 0
    _config = session.config
    _log(session.config, "start")


def pytest_runtest_logreport(report) -> None:
    global _calls
    if report.when == "call":
        _calls += 1
    if report.failed or (report.when == "call" and _calls % 100 == 0):
        _log(_config, f"calls={_calls} node={report.nodeid} failed={report.failed}")


def pytest_sessionfinish(session, exitstatus) -> None:
    _log(session.config, f"finish calls={_calls} exit={exitstatus}")
