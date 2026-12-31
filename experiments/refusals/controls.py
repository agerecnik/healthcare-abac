"""Induce known missing and ambiguous lookups after measurements on disposable data."""
import json
import secrets
import unittest
import uuid
from pathlib import Path

from client import request
from fhir_helpers import remove_team_member
from run import cause, offsets, read, records
from support import ClinicalTest


class Controls(ClinicalTest):
    def test_clinician_observation(self):
        # The original same-token acceptance test used a clinician for Observation.
        def check(count, expected, reason):
            start = offsets()
            results = [read(self.alice, "/Observation/a") for _ in range(count)]
            traces = records(start, {key for key, _, _ in results})
            for key, status, _ in results:
                rows = traces[key]
                self.assertEqual((status, cause(rows)), (expected, reason), rows)

        check(24, 200, "verified")
        with self.change("/CareTeam/a", remove_team_member("alice")):
            check(1, 403, "negative membership")
        check(24, 200, "verified")

    def test_prepare_restored_membership(self):
        # Phase 6B's two failing windows followed membership removal and restoration.
        original = self.read("/CareTeam/a")
        for _ in range(2):
            with self.change("/CareTeam/a", remove_team_member("nancy")):
                self.refusal("/Patient/a", "negative membership")
            self.assertEqual(self.read("/CareTeam/a")["participant"], original["participant"])
            self.read("/Patient/a", self.nancy)

    def refusal(self, path, expected):
        start = offsets()
        trace, status, _ = read(self.nancy, path)
        rows = records(start, {trace})[trace]
        print(status, cause(rows))
        self.assertEqual((status, cause(rows)), (403, expected))

    def test_missing_and_inactive_practitioner(self):
        for edit, reason in [(lambda row: row.pop("identifier"), "missing practitioner"),
                             (lambda row: row.update(active=False), "inactive practitioner")]:
            with self.change("/Practitioner/nancy", edit):
                for path in ("/Patient/a", "/Observation/a"):
                    self.refusal(path, reason)

    def test_ambiguous_practitioner(self):
        row = self.read("/Practitioner/nancy")
        self.create({"resourceType": "Practitioner", "identifier": row["identifier"]})
        self.refusal("/Observation/a", "inconsistent practitioner")

    def test_missing_team(self):
        with self.change("/CareTeam/a", lambda row: row.update(subject={"display": "No reference"})):
            self.refusal("/Patient/a", "missing team")

    def test_missing_patient_attribute(self):
        # A missing direct read fails in HAPI before authorization. Ask ABAC
        # about a synthetic, absent target to exercise the patientExists callback.
        start = offsets()
        trace = secrets.token_hex(8)
        key = json.loads(Path("/client-data/test.json").read_text())["hapi"]
        status, data, _ = request("abac:3000", "/v1/authorize", self.nancy, "POST", {
            "requestId": str(uuid.uuid4()), "action": "fhir.read",
            "resource": {"resourceType": "Patient", "resourceId": "missing"}
        }, {"X-Server": "hapi", "X-Server-Key": key, "X-Trace": trace})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["decision"], "DENY")
        rows = records(start, {trace}, final="authorize")[trace]
        self.assertEqual(cause(rows), "missing patient")


if __name__ == "__main__":
    unittest.main(verbosity=2)
