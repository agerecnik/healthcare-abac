"""Interrupt a waiting thread, lose a client and fail a live membership dependency."""
import http.client
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_hex

from client import FHIR, fhir, get_token, request, token
from fhir_helpers import bundle, entry
from metrics import directory, idle, mode, wait_sample
from support import fault


def marker(name):
    return directory / (prefix + name)


def await_marker(name):
    deadline = time.monotonic() + 5
    while not marker(name).exists():
        assert time.monotonic() < deadline, name
        time.sleep(0.01)


def recover():
    row = idle()
    assert fhir(nurse, "/Patient/a")[0] == 200
    print("Recovered", {k: row[k] for k in ("free", "db", "idle", "waiting", "queue", "callbacks")})


def admission():
    # A read-only batch must still exclude all clinical readers. Queue clients in stages.
    with ThreadPoolExecutor(12) as pool:
        marker("batch.locked.hold").touch()
        try:
            batch = pool.submit(bundle, admin, [entry("GET", "Patient/a")], "batch",
                                **{"X-Probe": prefix + "batch"})
            await_marker("batch.locked")
            queued = []
            for count in (1, 2, 4, 8, 11):
                while len(queued) < count:
                    queued.append(pool.submit(fhir, admin, "/Patient/a",
                                              **{"X-Probe": prefix + "wait" + str(len(queued))}))
                row = wait_sample(lambda row: row["queue"] == count and row["writers"] == 1)
                assert row["free"] == 11 - count
            assert fhir(admin, "/Patient/a")[0] == 503
            status, data, _ = request(FHIR, "/attributes", reader, "POST", {"name": "teams", "value": "Patient/a"})
            assert status == 200 and "a" in [row["id"] for row in json.loads(data)]
            await_marker("wait0.waiting")
            marker("wait0.interrupt").touch()
            status, data, _ = queued[0].result(timeout=2)
            print("13th admission 503, private reader 200, interrupted waiter", status)
            assert status == 400 and json.loads(data)["resourceType"] == "OperationOutcome"
            await_marker("wait0.released")
            wait_sample(lambda row: row["free"] == 1 and row["queue"] == 10)
        finally:
            marker("batch.locked.hold").unlink()
        assert batch.result()[0] == 200
        assert [f.result()[0] for f in queued[1:]] == [200] * 10
    recover()


def disconnect():
    connection = http.client.HTTPConnection(FHIR, timeout=5)
    marker("lost.decision.hold").touch()
    try:
        connection.request("GET", "/fhir/Patient/a", headers={"Authorization": "Bearer " + nurse,
                                                             "X-Probe": prefix + "lost"})
        await_marker("lost.decision")
    finally:
        connection.close()
        marker("lost.decision.hold").unlink()
    await_marker("lost.released")
    print("Client socket closed before decision, server released lock and slot")
    recover()


if __name__ == "__main__":
    prefix = "cleanup" + token_hex(3)
    mode(True)
    admin, nurse = token("admin"), token("nancy")
    secret = json.loads(Path("/client-data/test.json").read_text())["hapi-reader"]
    reader = get_token(grant_type="client_credentials", client_id="hapi-reader", client_secret=secret)
    try:
        admission()
        disconnect()
        for failure in ("teams", "timeout"):
            with fault(failure):
                start = time.monotonic()
                status, data, _ = fhir(nurse, "/Patient/a")
                print(failure, status, "after", round(time.monotonic() - start, 3), "s")
                assert status == 503 and json.loads(data)["resourceType"] == "OperationOutcome"
            recover()
    finally:
        for path in directory.glob(prefix + "*"):
            path.unlink()
