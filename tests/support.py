import copy
import json
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from client import token, fhir, dicomweb
from fixtures import ROOT


class ClinicalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for name in ("admin", "alice", "bob", "nancy", "inspector", "visitor"):
            setattr(cls, name, token(name))

    def status(self, expected, response):
        self.assertEqual(expected, response[0])
        if expected >= 400:
            self.assertNotIn(b"Synthetic", response[1])
        return response

    def read(self, path, user=None):
        response = self.status(200, fhir(user or self.inspector, path))
        return json.loads(response[1])

    def update(self, path, row, user=None, method="PUT", **headers):
        if method == "PUT" and "id" not in row:
            row = {**row, "id": path.rsplit("/", 1)[1]}
        return self.status(200, fhir(user or self.admin, path, method, row, **headers))

    def create(self, data, user=None):
        response = self.status(201, fhir(user or self.admin, "/" + data["resourceType"], "POST", data))
        location = urlsplit(response[2]["Location"]).path
        self.assertRegex(location, rf"^/fhir/{data['resourceType']}/[A-Za-z0-9.-]+/_history/[0-9]+$")
        path = location.removeprefix("/fhir").split("/_history")[0]
        self.addCleanup(self.delete, path)
        return path

    def delete(self, path):
        self.status(204, fhir(self.admin, path, "DELETE"))

    @contextmanager
    def change(self, path, edit):
        original = self.read(path)
        row = copy.deepcopy(original)
        edit(row)
        self.update(path, row)
        try:
            yield
        finally:
            self.update(path, original)

    def check_study(self, user, study, status):
        self.status(status, dicomweb(user, f"/studies/{ROOT}.{study}"))

    def wait_status(self, expected, user, path, send=fhir):
        for _ in range(60):
            if send(user, path)[0] == expected:
                return
            time.sleep(0.25)
        self.fail(f"Policy did not yield HTTP {expected}")


@contextmanager
def fault(mode):
    control = Path("/faults/mode")
    Path("/faults/first").unlink(missing_ok=True)
    control.write_text(mode)
    try:
        yield
    finally:
        control.unlink(missing_ok=True)


@contextmanager
def hold_decisions(action, count, resource_type="*"):
    """Wait for independent clinical requests to reach the real authorization call."""
    with TemporaryDirectory(dir="/faults") as directory, fault(f"hold {directory} {action} {resource_type} {count}"):
        def arrived():
            deadline = time.monotonic() + 6
            while len(list(Path(directory).iterdir())) < count:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Expected {count} simultaneous {action} decisions")
                time.sleep(0.01)

        yield arrived


@contextmanager
def temporary_policy(name, text):
    rule = Path("/policies", name + ".sapl")
    rule.write_text(text)
    try:
        yield
    finally:
        rule.unlink(missing_ok=True)
