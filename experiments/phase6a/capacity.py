"""Park clinical callers in STORAGE_PREACCESS_RESOURCES and observe callback capacity."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_hex

from client import FHIR, fhir, get_token, request, token
from metrics import directory, idle, metrics, mode, report, samples, wait_sample


def callback():
    status, data, _ = request(FHIR, "/attributes", reader, "POST", {"name": "teams", "value": "Patient/a"})
    assert status == 200 and "a" in [row["id"] for row in json.loads(data)], status
    return status


def park(shared, count, exhaust=False):
    mode(shared)
    before = idle()
    start = metrics.stat().st_size
    prefix = "cap" + token_hex(3)
    ids = [prefix + str(i) for i in range(count)]
    holds = [directory / (name + ".decision.hold") for name in ids]
    with ThreadPoolExecutor(count + 1) as pool:
        try:
            for path in holds:
                path.touch()
            pending = [pool.submit(fhir, admin if exhaust else nurse, "/Patient/a", **{"X-Probe": name})
                       for name in ids]
            required = count if shared else 1
            gated = [directory / (name + ".decision") for name in ids]
            deadline = time.monotonic() + 5
            while sum(p.exists() for p in gated) < required:
                assert time.monotonic() < deadline, "Missing pre-access arrival"
                time.sleep(0.01)
            held = wait_sample(lambda row: row["queue"] == count - required)
            print("shared" if shared else "serial", count, "held",
                  {k: held[k] for k in ("free", "readers", "writers", "queue", "db", "idle", "busy")})
            assert held["free"] == 12 - count and held["readers"] + held["writers"] == required
            future = pool.submit(callback)
            if exhaust and held["idle"] == 0:
                waiting = wait_sample(lambda row: row["callbacks"] and row["waiting"])
                print("Independent callback blocked", waiting)
                holds[0].unlink()
                assert pending[0].result()[0] == 200
            assert future.result(timeout=3) == 200
        finally:
            for path in holds:
                path.unlink(missing_ok=True)
        for future in pending:
            status, data, _ = future.result()
            assert status == 200 and json.loads(data)["id"] == "a", status
    after = idle()
    counters = report([before, *samples(start), after])
    print("  all 200", counters)
    assert counters["lookups"] > count or exhaust
    for marker in directory.glob(prefix + "*"):
        marker.unlink()
    return held["db"]


if __name__ == "__main__":
    runtime = (directory / "runtime").read_text()
    print(runtime)
    limit = int(runtime.split()[0].split("=")[1])
    nurse, admin = token("nancy"), token("admin")
    secret = json.loads(Path("/client-data/test.json").read_text())["hapi-reader"]
    reader = get_token(grant_type="client_credentials", client_id="hapi-reader", client_secret=secret)
    assert fhir(nurse, "/Patient/a")[0] == callback() == 200
    for n in (1, 2, 4, 8):
        park(False, n)
        usage = park(True, n)
    # Only approach a small pool's boundary when reads actually hold connections.
    # Administrators can finish without a membership lookup, breaking the wait.
    if usage >= 8 and 8 < limit <= 12:
        park(True, limit, exhaust=True)
