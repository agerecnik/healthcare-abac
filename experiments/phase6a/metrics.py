"""Sample the counters published by the isolated HAPI image."""
import csv
import time
from pathlib import Path

directory = Path("/faults")
metrics = directory / "metrics.csv"


def samples(offset):
    with metrics.open() as stream:
        fields = stream.readline().strip().split(",")
        if offset:
            stream.seek(offset)
        return [{k: int(v) for k, v in row.items()}
                for row in csv.DictReader(stream.read().splitlines(keepends=True)[:-1], fieldnames=fields)]


def wait_sample(condition, timeout=4):
    start = metrics.stat().st_size
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        for last in samples(start):
            if condition(last):
                return last
        time.sleep(0.03)
    raise TimeoutError(last)


def idle():
    return wait_sample(lambda row: row["free"] == 12 and not any(
        row[key] for key in ("db", "waiting", "queue", "callbacks", "readers", "writers")))


def mode(shared):
    idle()
    flag = directory / "rw"
    if shared:
        flag.touch()
    else:
        flag.unlink(missing_ok=True)


def report(rows):
    peaks = {key: max(row[key] for row in rows)
             for key in ("db", "waiting", "busy", "readers", "writers", "queue", "callbacks")}
    counts = {key: rows[-1][key] - rows[0][key] for key in ("lookups", "calls")}
    return dict(**peaks, **counts, heapMiB=max(row["heap"] for row in rows) // 1048576,
                cpuMs=(rows[-1]["cpuNs"] - rows[0]["cpuNs"]) // 1000000)
