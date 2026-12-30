"""Verify writer ordering, same-token membership changes and mixed transaction isolation."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from secrets import token_hex
from threading import Barrier

from client import FHIR, fhir, get_token, request, token
from fhir_helpers import bundle, entry, etag, remove_team_member, statuses
from metrics import mode

directory = Path("/faults")
prefix = "team" + token_hex(3)


def probe(name):
    return {"X-Probe": prefix + name}


def stamp(name, stage):
    path = directory / f"{prefix}{name}.{stage}"
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if path.exists() and (value := path.read_text().strip()):
            return int(value)
        time.sleep(0.01)
    raise TimeoutError(path.name)


@contextmanager
def hold(name, stage):
    path = directory / f"{prefix}{name}.{stage}.hold"
    path.touch()
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def ok(response):
    status, data, _ = response
    assert status == 200, status
    return json.loads(data) if data else None


def denied(response):
    status, data, _ = response
    assert status == 403 and json.loads(data)["resourceType"] == "OperationOutcome", status


def team():
    return ok(fhir(token("inspector"), "/CareTeam/a"))


def writer_progress(admin, nurse, changed):
    ready = Barrier(3, timeout=5)

    def read_until_revoked():
        ok(fhir(nurse, "/Patient/a"))
        ready.wait()
        count = 1
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            response = fhir(nurse, "/Patient/a")
            if response[0] == 403:
                denied(response)
                return count
            ok(response)
            count += 1
        raise TimeoutError("Membership update did not become visible")

    with ThreadPoolExecutor(max_workers=7) as pool:
        streams = [pool.submit(read_until_revoked) for _ in range(2)]
        ready.wait()
        time.sleep(1)  # Keep both streams running before queuing the writer.
        with hold("early", "locked"):
            early = pool.submit(fhir, nurse, "/Patient/a", **probe("early"))
            stamp("early", "locked")
            write = pool.submit(fhir, admin, "/CareTeam/a", "PUT", changed,
                                **probe("write"), **{"If-Match": etag(changed)})
            stamp("write", "waiting")
            late = {name: pool.submit(fhir, nurse, "/Patient/a", **probe(name))
                    for name in ("later1", "later2", "later3")}
            for name in late:
                stamp(name, "waiting")
        ok(early.result())
        ok(write.result())
        acquired = stamp("write", "locked")
        for name, result in late.items():
            denied(result.result())
            assert stamp(name, "locked") > acquired
        counts = [stream.result() for stream in streams]
    assert team()["participant"] == changed["participant"]
    wait_ms = (acquired - stamp("write", "queued")) / 1e6
    print(f"Writer waited {wait_ms:.1f} ms including gate, ahead of {len(late)} later readers. "
          f"Streams allowed {counts} reads before denial.")


def transaction(admin, nurse, reader, original, changed, rollback):
    name = "rollback" if rollback else "success"
    entries = [entry("PUT", "CareTeam/a", changed, etag(original)), entry("GET", "CareTeam/a")]
    if rollback:
        entries.append(entry("GET", "Patient/missing"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        with hold(name, "commit"):
            write = pool.submit(bundle, admin, entries, **probe(name))
            stamp(name, "commit")
            read = pool.submit(fhir, nurse, "/Patient/a", **probe(name + "read"))
            stamp(name + "read", "waiting")
            # The private reader must still see the committed participants while the write is open.
            rows = ok(request(FHIR, "/attributes", reader, "POST", {"name": "teams", "value": "Patient/a"}))
            assert [row["participant"] for row in rows if row["id"] == "a"] == [original["participant"]]
            assert not read.done() and not write.done()
        result = write.result()
        patient = read.result()
    stored = team()
    if rollback:
        denied(result)
        ok(patient)
        assert stored == original
    else:
        response = ok(result)["entry"]
        denied(patient)
        assert statuses(response) == ["200", "200"]
        assert response[1]["resource"] == stored and stored["participant"] == changed["participant"]
        assert int(stored["meta"]["versionId"]) == int(original["meta"]["versionId"]) + 1
    print(f"{name} returned {result[0]}, private reader saw old membership, queued read returned {patient[0]}.")


if __name__ == "__main__":
    mode(True)
    admin, nurse = token("admin"), token("nancy")
    keys = json.loads(Path("/client-data/test.json").read_text())
    reader = get_token(grant_type="client_credentials", client_id="hapi-reader", client_secret=keys["hapi-reader"])
    try:
        for scenario in ("writer", "rollback", "success"):
            original = team()
            changed = dict(original)
            remove_team_member("nancy")(changed)
            assert changed != original
            try:
                if scenario == "writer":
                    writer_progress(admin, nurse, changed)
                else:
                    transaction(admin, nurse, reader, original, changed, scenario == "rollback")
            finally:
                if team()["participant"] != original["participant"]:
                    ok(fhir(admin, "/CareTeam/a", "PUT", original))
            ok(fhir(nurse, "/Patient/a"))
    finally:
        for marker in directory.glob(prefix + "*"):
            marker.unlink()
