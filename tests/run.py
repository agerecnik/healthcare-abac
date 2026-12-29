"""Run against the isolated test project, including after an interrupted suite."""
import json
import uuid
import sys
import time
import unittest
from pathlib import Path

from client import dicomweb, fhir, request, token
from fixtures import resources, studies


def wait_ready():
    run = str(uuid.uuid4())
    directory = Path("/faults")
    (directory / "next").write_text(run + "\n")
    (directory / "next").replace(directory / "run")
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        try:
            if (all((directory / server).read_text().strip() == run for server in ("hapi", "orthanc"))
                    and request("abac:3000", "/health")[0] == 200):
                (directory / "run").unlink()
                return
        except OSError:
            pass
        time.sleep(2)
    raise RuntimeError("Servers did not become ready in four minutes")


def check_fresh_data():
    identities = json.loads(Path("/client-data/test.json").read_text())["identities"]
    status, history, _ = fhir(token("admin"), "/_history?_count=100")
    if status != 200 or len(json.loads(history).get("entry", [])) != len(resources(identities)):
        raise RuntimeError("Unexpected FHIR history before the first test")
    count = 0
    for user in ("alice", "bob"):
        status, data, _ = dicomweb(token(user), "/instances")
        if status != 200:
            raise RuntimeError("Could not verify the synthetic archive")
        count += len(json.loads(data))
    if count != len(studies):
        raise RuntimeError("Unexpected DICOM instances before the first test")
    print(f"Fresh fixtures: {len(resources(identities))} FHIR versions and {count} instances.")


if __name__ == "__main__":
    wait_ready()
    check_fresh_data()
    print("ABAC unit suite passed. Running SAPL and clinical HTTP integration tests.")
    modules = [path.stem for path in sorted(Path(".").glob("test_*.py"))]
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
