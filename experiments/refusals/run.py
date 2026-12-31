"""Correlate synthetic direct reads without logging credentials, IDs or resource content."""
import json
import secrets
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path
from statistics import median
from threading import Barrier

from client import fhir, token
from support import fault

folder = Path("/faults")
events = [folder / "abac.jsonl", folder / "hapi.jsonl"]


def read(caller, path):
    trace = secrets.token_hex(8)
    start = time.monotonic()
    status, data, _ = fhir(caller, path, **{"X-Trace": trace})
    elapsed = (time.monotonic() - start) * 1000
    body = json.loads(data)
    if status == 200:
        assert (body.get("resourceType"), body.get("id")) == tuple(path.strip("/").split("/")), trace
    else:
        assert body["resourceType"] == "OperationOutcome" and b"Synthetic" not in data, trace
    return trace, status, elapsed


def records(offsets, traces, final="hapi"):
    # The HTTP body can arrive just before the servlet's finally block appends its event.
    rows = defaultdict(list)
    finished = set()
    deadline = time.monotonic() + 3
    while True:
        for path in events:
            if not path.exists():
                continue
            with path.open() as stream:
                stream.seek(offsets[path])
                for line in stream:
                    row = json.loads(line)
                    key = row["trace"]
                    if key in traces:
                        rows[key].append(row)
                        if row["kind"] == final:
                            finished.add(key)
                offsets[path] = stream.tell()
        if finished == traces:
            return rows
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Missing {len(traces - finished)} {final} events")
        time.sleep(0.01)


def cause(rows):
    by_kind = {r["kind"]: r for r in rows}
    hapi = by_kind.get("hapi", {"stage": "direct ABAC", "status": None})
    auth = by_kind.get("authorize", {})
    care = by_kind.get("careTeam", {})
    if hapi["stage"] == "authentication" or auth.get("error") == "authentication":
        return "authentication"
    if hapi["stage"] == "verification":
        return "response verification"
    if any(r["kind"] == "authenticate" and r["status"] != 200 for r in rows):
        return "callback authentication"
    if "error" in care:
        return "attribute error: " + care["error"]
    if auth.get("unanswered"):
        return "incomplete attribute"
    if care:
        if not care.get("practitioner"):
            if care.get("inactive"):
                return "inactive practitioner"
            return "missing practitioner" if not care.get("practitionerRows") else "inconsistent practitioner"
        if not care.get("patientReference"):
            return "patient reference"
        if not care.get("patientExists"):
            return "missing patient"
        if not care.get("teamRows"):
            return "missing team"
        if not care.get("member"):
            return "negative membership"
    if auth.get("error") == "sapl":
        return "SAPL evaluation failure"
    if auth.get("decision") == "DENY":
        return "SAPL " + auth["sapl"]
    if auth.get("error"):
        return "ABAC " + auth["error"]
    if hapi["status"] == 200 and hapi["stage"] == "verified":
        return "verified"
    return "HAPI " + hapi["stage"]


def offsets():
    return {path: path.stat().st_size if path.exists() else 0 for path in events}


def calibrate():
    nurse = token("nancy")
    for caller, path, mode, expected, why in [
        (nurse, "/Patient/a", "", 200, "verified"),
        (nurse, "/Observation/a", "", 200, "verified"),
        ("invalid", "/Patient/a", "", 401, "authentication"),
        (nurse, "/Patient/b", "", 403, "negative membership"),
        (token("visitor"), "/Patient/a", "", 403, "SAPL DENY"),
        (nurse, "/Patient/a", "wrong-patient", 503, "attribute error: patientExists"),
        (nurse, "/Patient/a", "teams", 503, "attribute error: teams"),
        (nurse, "/Patient/a", "indeterminate", 503, "SAPL evaluation failure"),
        (nurse, "/Patient/a?unexpected=1", "", 400, "HAPI dispatch"),
        (nurse, "/Patient/notpresent", "", 403, "HAPI dispatch"),
        (nurse, "/Patient/a?_format=json", "", 403, "HAPI dispatch"),
    ]:
        start = offsets()
        with fault(mode):
            key, status, _ = read(caller, path)
        rows = records(start, {key})[key]
        reason = cause(rows)
        print(status, reason, json.dumps(rows))
        assert (status, reason) == (expected, why)
        if why == "HAPI dispatch":
            assert not any(row["kind"] == "authorize" for row in rows)
            hapi, = [row for row in rows if row["kind"] == "hapi"]
            assert hapi["exception"] == (404 if path == "/Patient/notpresent" else expected)
    missing = folder / "missing-response"
    try:
        missing.touch()
        start = offsets()
        key, status, _ = read(nurse, "/Patient/a")
        rows = records(start, {key})[key]
        assert any(r.get("decision") == "PERMIT" for r in rows), rows
        assert status == 403 and cause(rows) == "response verification", rows
        print(status, cause(rows))
    finally:
        missing.unlink(missing_ok=True)


def snapshot():
    policies = {p.name: p.read_bytes() for p in Path("/policies").glob("*.sapl")}
    assert policies
    data = []
    for path in ("/Practitioner/nancy", "/Patient/a", "/Observation/a", "/CareTeam/a"):
        status, body, _ = fhir(token("admin"), path)
        assert status == 200
        data.append(json.loads(body))
    return policies, data


def delays():
    for user, path in [("nancy", "/Patient/a"), ("alice", "/Observation/a")]:
        for name in ("practitioner", "teams", "chain"):
            start = offsets()
            with fault("slow-" + name):
                key, status, _ = read(token(user), path)
            time.sleep(2)  # Collect any attribute that completed after the HTTP response.
            rows = records(start, {key})[key]
            print(status, path.split("/")[1], cause(rows), json.dumps(rows))


def window(pool, caller, model, resource, count, clients, gate=None):
    flag = folder / "serialized"
    if model == "serial":
        flag.touch()
    else:
        flag.unlink(missing_ok=True)
    start = offsets()
    path = "/" + resource + "/a"

    def send(_):
        if gate:
            gate.wait()
        return [read(caller, path) for i in range(count // clients)]

    begin = time.monotonic()
    results = [r for group in pool.map(send, range(clients)) for r in group]
    duration = time.monotonic() - begin
    traces = records(start, {r[0] for r in results})
    assert len(traces) == count
    times = sorted(r[2] for r in results)
    statuses = Counter()
    holders = 0
    failures = 0
    for key, status, _ in results:
        rows = traces[key]
        hapi, = [r for r in rows if r["kind"] == "hapi"]
        holders = max(holders, hapi.get("holders", 0))
        reason = cause(rows)
        statuses[status] += 1
        if clients > 4 and model == "concurrent" and status == 503 and reason == "HAPI admission":
            continue
        if status != 200:
            failures += 1
            print("unexpected", model, resource, status, reason, json.dumps(rows))
        else:
            assert reason == "verified" and status == hapi["status"], rows
            assert any(r.get("sapl") == "PERMIT" and r.get("nurse") for r in rows), rows
            assert any(r.get("member") for r in rows), rows
            assert sorted(r["name"] for r in rows if r["kind"] == "provider") == ["patientExists", "practitioner", "teams"], rows
            assert sum(r["kind"] == "authenticate" and r["status"] == 200 for r in rows) == 4, rows
    print(model, resource, clients, "clients", dict(statuses), "holders", holders,
          f"seconds={duration:.3f} success/s={statuses[200] / duration:.2f} median={median(times):.1f} p95={times[ceil(.95 * count) - 1]:.1f}")
    return failures


def replay(caller):
    # Match the original Phase 6B benchmark order and sizes, including the
    # eight-client bursts immediately before each sustained four-client window.
    before = snapshot()
    failures = 0
    with ThreadPoolExecutor(8) as pool:
        for mode in ("concurrent", "serial"):
            for count in (8, 24, 24):
                for clients in (1, 2, 4, 8):
                    failures += window(pool, caller, mode, "Patient", count, clients, Barrier(clients, timeout=5))
            failures += window(pool, caller, mode, "Patient", 480, 4, Barrier(4, timeout=5))
            assert before == snapshot(), "Fixture or policy change"
    return failures


def compare(caller, first, count):
    assert first in ("serial", "concurrent") and count > 0 and count % 4 == 0
    modes = [first, "concurrent" if first == "serial" else "serial"]
    before = snapshot()
    failures = 0
    with ThreadPoolExecutor(4) as pool:
        for n in (1, 2, 4):
            for mode in modes:
                failures += window(pool, caller, mode, "Patient", 8, n)
        for resource in ("Patient", "Observation"):
            for mode in modes:
                failures += window(pool, caller, mode, resource, count, 4)
                assert before == snapshot(), "Fixture or policy change"
            modes.reverse()
    return failures


if __name__ == "__main__":
    if sys.argv[1] == "calibrate":
        calibrate()
    elif sys.argv[1] == "delays":
        delays()
    else:
        caller = token("nancy")
        try:
            failures = replay(caller) if sys.argv[1] == "replay" else compare(caller, sys.argv[1], int(sys.argv[2]))
        finally:
            (folder / "serialized").unlink(missing_ok=True)
        print("unexpected responses", failures)
        sys.exit(int(failures != 0))
