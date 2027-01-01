import json
import time
import unittest
import uuid
from pathlib import Path

from client import request, token, fhir, dicomweb
from fixtures import ROOT


class Connection(unittest.TestCase):
    def test_allowed_and_denied(self):
        alice = token("alice")
        for path, send, expected in [
            ("/Patient/a", fhir, 200), ("/Patient/b", fhir, 403),
            ("/studies/" + ROOT + ".2", dicomweb, 200),
            ("/studies/" + ROOT + ".1", dicomweb, 403)
        ]:
            with self.subTest(path=path):
                status, body, _ = send(alice, path)
                self.assertEqual(status, expected)
                if expected == 403:
                    self.assertNotIn(b"Synthetic", body)
                elif send == dicomweb:
                    self.assertIn(b"DICM", body)

    def test_invalid_tokens(self):
        expired = token("expired", "short-lived")
        time.sleep(3)
        for value in (None, expired, token("alice", "other"), "invalid"):
            self.assertEqual(fhir(value, "/Patient/a")[0], 401)
            self.assertEqual(dicomweb(value, "/studies/" + ROOT + ".2")[0], 401)
        self.assertEqual(fhir(token("visitor"), "/Patient/a")[0], 403)

    def test_caller_binding(self):
        keys = json.loads(Path("/client-data/test.json").read_text())
        for server, key, action in [("unknown", "bad", "fhir.read"), ("orthanc", keys["hapi"], "dicom.query"),
                                    ("hapi", keys["hapi"], "dicom.query")]:
            status, _, _ = request("http://abac:3000", "/v1/authorize", token("admin"), "POST", {
                "requestId": str(uuid.uuid4()), "action": action, "resource": {"resourceType": "Patient"}
            }, {"X-Server": server, "X-Server-Key": key})
            self.assertIn(status, (400, 401))
