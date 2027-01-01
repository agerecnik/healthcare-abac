"""Run against the isolated test project, including after an interrupted suite."""
import json
import uuid
import sys
import time
import unittest
from io import BytesIO
from pathlib import Path

from pydicom import dcmread

from client import dicomweb, fhir, request, token
from fixtures import dicom, studies
from seed import seed_archive
from setup_tests import test_resources


def wait_ready():
    run = str(uuid.uuid4())
    directory = Path("/faults")
    (directory / "next").write_text(run + "\n")
    (directory / "next").replace(directory / "run")
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        try:
            if (all((directory / server).read_text().strip() == run for server in ("hapi", "orthanc"))
                    and request("http://abac:3000", "/health")[0] == 200):
                (directory / "run").unlink()
                return
        except OSError:
            pass
        time.sleep(2)
    raise RuntimeError("Servers did not become ready in four minutes")


def check_fresh_data():
    identities = json.loads(Path("/client-data/test.json").read_text())["identities"]
    expected = sorted((row["resourceType"], row["id"], "1") for row in test_resources(identities))
    status, history, _ = fhir(token("admin"), "/_history?_count=100")
    if status != 200:
        raise RuntimeError("Could not verify the synthetic FHIR history")
    rows = [entry["resource"] for entry in json.loads(history).get("entry", [])]
    versions = sorted((row["resourceType"], row["id"], row["meta"]["versionId"]) for row in rows)
    if versions != expected:
        raise RuntimeError("Unexpected FHIR history before the first test")

    seed_archive()
    expected_uids = sorted(dcmread(BytesIO(dicom(*args))).SOPInstanceUID for args in studies.values())
    instance_uids = []
    for user in ("alice", "bob"):
        status, data, _ = dicomweb(token(user), "/instances")
        if status != 200:
            raise RuntimeError("Could not verify the synthetic archive")
        instance_uids.extend(row["00080018"]["Value"][0] for row in json.loads(data))
    if sorted(instance_uids) != expected_uids:
        raise RuntimeError("Unexpected DICOM instances before the first test")
    print(f"Fresh fixtures: {len(versions)} FHIR versions and {len(instance_uids)} instances.")


if __name__ == "__main__":
    wait_ready()
    check_fresh_data()
    print("ABAC unit suite passed. Running Orthanc unit tests and SAPL and clinical integration tests.")
    suite = unittest.TestSuite()
    for directory in ("/orthanc/test", "."):
        tests = unittest.TestLoader().discover(directory, pattern="test_*.py")
        if not tests.countTestCases():
            raise RuntimeError(f"No tests discovered in {directory}")
        suite.addTests(tests)
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
