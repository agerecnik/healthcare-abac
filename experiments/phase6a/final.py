"""Confirm queue ordering and interrupt cleanup on the instrumented Phase 6B build."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from client import FHIR, fhir, get_token, request, token
from consistency import denied, directory, hold, ok, prefix, probe, stamp, team, transaction
from fhir_helpers import bundle, entry, etag, remove_team_member, statuses
from metrics import idle, wait_sample
from support import hold_decisions


def serial_batch():
    # Only the filter's request thread has this probe ID. Hold the first GET at
    # ABAC and require another pre-access hook on that same thread after release.
    items = [entry("GET", "Patient/a"), entry("GET", "Patient/b")]
    with ThreadPoolExecutor(1) as pool:
        with hold_decisions("fhir.read", 1) as arrived:
            response = pool.submit(bundle, admin, items, "batch", **probe("batch"))
            arrived()
            first = stamp("batch", "decision")
            wait_sample(lambda row: row["writers"] == 1 and row["readers"] == 0)
        rows = ok(response.result())["entry"]
    assert statuses(rows) == ["200", "200"]
    assert [row["resource"]["id"] for row in rows] == ["a", "b"]
    assert stamp("batch", "decision") > first
    print("Both batch reads reached pre-access on the exclusive request thread")


def queue_writer():
    original = team()
    changed = dict(original)
    remove_team_member("nancy")(changed)
    with ThreadPoolExecutor(6) as pool:
        with ExitStack() as gates:
            reads = []
            for name in ("early1", "early2", "early3", "early4"):
                gates.enter_context(hold(name, "decision"))
                reads.append(pool.submit(fhir, nurse, "/Patient/a", **probe(name)))
                stamp(name, "decision")
            writer = pool.submit(fhir, admin, "/CareTeam/a", "PUT", changed,
                                 **probe("writer"), **{"If-Match": etag(original)})
            stamp("writer", "waiting")
            row = wait_sample(lambda r: r["readers"] == 4 and r["queue"] == 1 and r["free"] == 7)
            print("Writer queued with four readers", row)
            assert fhir(admin, "/Patient/a")[0] == 503
            teams = ok(request(FHIR, "/attributes", reader, "POST", {"name": "teams", "value": "Patient/a"}))
            assert [r["participant"] for r in teams if r["id"] == "a"] == [original["participant"]]

            interrupted = pool.submit(bundle, admin, [entry("GET", "Patient/a")], "batch", **probe("cancel"))
            stamp("cancel", "waiting")
            (directory / (prefix + "cancel.interrupt")).touch()
            status, body, _ = interrupted.result(timeout=3)
            print("Interrupted batch waiter", status)
            assert status == 503 and json.loads(body)["resourceType"] == "OperationOutcome"
            stamp("cancel", "released")
            wait_sample(lambda r: r["free"] == 7 and r["queue"] == 1)

            # Free just one slot. The next reader must queue behind the already waiting PUT.
            (directory / (prefix + "early1.decision.hold")).unlink()
            ok(reads[0].result())
            stamp("early1", "released")
            late = pool.submit(fhir, nurse, "/Patient/a", **probe("late"))
            stamp("late", "waiting")
        for future in reads:
            ok(future.result())
        ok(writer.result())
        denied(late.result())
    assert stamp("writer", "locked") < stamp("late", "locked")
    assert team()["participant"] == changed["participant"]
    print("All early reads allowed, PUT before late reader, same token denied")


if __name__ == "__main__":
    assert "slots=4 exclusive=8" in (directory / "runtime").read_text()
    admin, nurse = token("admin"), token("nancy")
    secret = json.loads(Path("/client-data/test.json").read_text())["hapi-reader"]
    reader = get_token(grant_type="client_credentials", client_id="hapi-reader", client_secret=secret)
    try:
        serial_batch()
        for scenario in ("queue", "rollback", "commit"):
            original = team()
            try:
                if scenario == "queue":
                    queue_writer()
                else:
                    changed = dict(original)
                    remove_team_member("nancy")(changed)
                    transaction(admin, nurse, reader, original, changed, scenario == "rollback")
            finally:
                if team()["participant"] != original["participant"]:
                    ok(fhir(admin, "/CareTeam/a", "PUT", original))
            ok(fhir(nurse, "/Patient/a"))
            print("Recovered", idle())
    finally:
        for marker in directory.glob(prefix + "*"):
            marker.unlink()
