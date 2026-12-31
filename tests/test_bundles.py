import copy
import json
import uuid

from client import fhir, token
from fhir_helpers import bundle, entry, etag, patch_entry, statuses
from fixtures import observation, reference, role
from support import ClinicalTest


class Bundles(ClinicalTest):
    def test_patch_does_not_disclose_unreadable_values(self):
        for path, user in [("/Patient/b", self.nancy), ("/Organization/hospital-a", token("writer"))]:
            before = self.read(path)
            for value in (True, False):
                patch = [{"op": "test", "path": "/active", "value": value}]
                self.status(403, fhir(user, path, "PATCH", patch))
                self.status(403, bundle(user, [patch_entry(path[1:], patch)]))
            self.assertEqual(self.read(path), before)

    def test_authorized_patch_reaches_failing_test_operation(self):
        path = "/Patient/a"
        before = self.read(path)
        self.assertTrue(before["active"])
        patch = [{"op": "test", "path": "/active", "value": False}]
        item = patch_entry(path[1:], patch, etag(before))

        _, body, _ = self.status(400, bundle(self.nancy, [item]))
        self.assertEqual(json.loads(body)["resourceType"], "OperationOutcome")
        self.assertNotIn(b'"active"', body)
        self.assertEqual(self.read(path), before)

        _, body, _ = self.status(200, bundle(self.nancy, [item], "batch"))
        row, = json.loads(body)["entry"]
        self.assertEqual(statuses([row]), ["400"])
        self.assertNotIn("resource", row)
        self.assertNotIn("outcome", row["response"])
        self.assertEqual(self.read(path), before)

    def test_batch_and_transaction(self):
        path = "/Patient/a"
        patient = self.read(path)
        self.addCleanup(self.update, path, patient)
        change = copy.deepcopy(patient)
        change["telecom"][0]["value"] = "555-0150"
        update = entry("PUT", "Patient/a", change, etag(patient))
        denied = entry("GET", "Patient/b")
        self.status(403, bundle(self.nancy, [update, denied]))
        self.assertEqual(self.read(path), patient)
        result = self.status(200, bundle(self.nancy, [update, denied], "batch"))
        self.assertEqual(statuses(json.loads(result[1])["entry"]), ["200", "403"])
        self.assertEqual(self.read(path)["telecom"], change["telecom"])
        self.status(403, bundle(self.nancy, [update], "transaction"))

    def test_response_rollback_and_if_match(self):
        path = "/Organization/hospital-a"
        original = self.read(path)
        self.addCleanup(self.update, path, original)
        updated = {**original, "name": "Changed"}
        write = entry("PUT", path[1:], updated, etag(original))
        self.status(403, bundle(self.admin, [write, entry("GET", "Patient/missing")]))
        self.assertEqual(original, self.read(path))
        response = self.status(200, bundle(self.admin, [write, entry("GET", path[1:])]))
        self.assertEqual(json.loads(response[1])["entry"][1]["resource"]["name"], "Changed")
        stored = self.read(path)
        self.status(412, bundle(self.admin, [write]))
        self.assertEqual(stored, self.read(path))

    def test_json_patch_and_conditional(self):
        row = self.read("/Patient/a")
        self.addCleanup(self.update, "/Patient/a", row)
        patch = [{"op": "replace", "path": "/telecom/0/value", "value": "555-0189"}]
        item = patch_entry("Patient/a", patch, etag(row))
        self.status(200, bundle(self.nancy, [item]))
        self.assertEqual(self.read("/Patient/a")["telecom"][0]["value"], "555-0189")
        conditional = entry("POST", "Observation", observation("a"))
        conditional["request"]["ifNoneExist"] = "status=final"
        self.status(400, bundle(self.admin, [conditional]))
        self.status(400, bundle(self.admin, [entry("POST", "Bundle", {"resourceType": "Bundle", "type": "batch"})]))

    def test_resolved_references(self):
        name = "urn:uuid:" + str(uuid.uuid4())
        patient = {**entry("POST", "Patient", {"resourceType": "Patient", "active": True}), "fullUrl": name}
        result = observation("a")
        result["subject"] = reference(name)
        response = self.status(200, bundle(self.admin, [entry("POST", "Observation", result), patient],
                                           Prefer="return=representation"))
        created = json.loads(response[1])["entry"]
        observation_path, patient_path = ["/" + item["response"]["location"].split("/_history")[0] for item in created]
        self.addCleanup(self.delete, patient_path)
        self.addCleanup(self.delete, observation_path)
        self.assertEqual(self.read(observation_path)["subject"], reference(patient_path[1:]))
        self.assertEqual(created[0]["resource"], self.read(observation_path))
        self.assertEqual(created[1]["resource"], self.read(patient_path))

    def test_no_self_assignment_or_clinical_administration(self):
        def snapshot(url):
            result = self.read("/" + url)
            if result["resourceType"] == "Bundle":
                # HAPI generates a fresh search Bundle. Compare every entry, including resource versions.
                self.assertEqual(result["type"], "searchset")
                del result["id"], result["meta"]["lastUpdated"]
            return result

        for user, name in [(self.alice, "alice"), (self.nancy, "nancy")]:
            practitioner = self.read("/Practitioner/" + name)
            patient = self.read("/Patient/a")
            team = self.read("/CareTeam/b")
            before = self.read("/Observation/a")
            extra = role(name, "b", "clinician")
            extra.pop("id")
            attempts = [
                entry("PUT", "Practitioner/" + name, {**practitioner, "active": False}),
                entry("POST", "PractitionerRole", extra),
                entry("PUT", "CareTeam/b", {**team, "participant": [{"member": reference("Practitioner/" + name)}]}),
                entry("POST", "Patient", {"resourceType": "Patient", "active": True}),
                entry("DELETE", "Patient/a"),
                entry("PUT", "Observation/a", {**before, "status": "cancelled"}),
                entry("DELETE", "Observation/a")
            ]
            for item in attempts:
                url = item["request"]["url"]
                original = snapshot(url)
                self.status(403, fhir(user, "/" + url, item["request"]["method"], item.get("resource")))
                self.assertEqual(snapshot(url), original)
                self.status(403, bundle(user, [item]))
                self.assertEqual(snapshot(url), original)
            self.assertEqual(self.read("/Patient/a"), patient)
            self.assertEqual(self.read("/CareTeam/b"), team)
            self.assertEqual(self.read("/Observation/a"), before)
            self.assertEqual(self.read("/Practitioner/" + name), practitioner)
            self.status(403, fhir(user, "/Patient/b"))
