import json

from client import FHIR, fhir, request, token
from fhir_helpers import etag
from fixtures import observation
from support import ClinicalTest, fault, temporary_policy


class DirectFhir(ClinicalTest):
    def test_native_responses_and_versions(self):
        path = self.create(observation("a"))
        first = self.read(path)
        patch = [{"op": "replace", "path": "/status", "value": "corrected"}]
        _, body, headers = self.update(path, patch, method="PATCH", Prefer="return=representation",
                                       **{"If-Match": etag(first)})
        current = self.read(path)
        self.assertEqual(current["status"], "corrected")
        self.assertEqual(json.loads(body), current)
        self.assertEqual(headers["ETag"], etag(current))
        self.assertNotEqual(etag(first), etag(current))
        version = path + "/_history/" + first["meta"]["versionId"]
        self.assertEqual(first, self.read(version, self.admin))
        self.status(403, fhir(self.inspector, version))
        self.status(403, fhir(self.inspector, path + "/$meta"))
        meta = self.read(path + "/$meta", self.admin)
        self.assertEqual(meta["resourceType"], "Parameters")
        self.assertIn("valueMeta", meta["parameter"][0])

    def test_history_and_metadata_are_independent(self):
        path = "/Patient/a"
        version = path + "/_history/" + self.read(path)["meta"]["versionId"]
        rule = '''policy "Deny patient history and metadata"
                  deny action in ["fhir.history", "fhir.meta"]; resource.resourceType == "Patient";'''
        with temporary_policy("direct", rule):
            self.wait_status(403, self.nancy, version)
            self.status(200, fhir(self.nancy, path))
            self.status(403, fhir(self.nancy, path + "/$meta"))
        self.wait_status(200, self.nancy, version)

    def test_no_existence_or_version_disclosure(self):
        before = self.read("/Patient/b")
        patch = [{"op": "test", "path": "/active", "value": False}]
        for path in ("/Patient/b", "/Patient/missing"):
            for suffix in ("", "/$meta", "/_history/1"):
                _, data, headers = self.status(403, fhir(self.nancy, path + suffix))
                self.assertEqual(json.loads(data)["resourceType"], "OperationOutcome")
                self.assertNotIn(path.encode(), data)
                self.assertNotIn("ETag", headers)
                self.assertNotIn("Location", headers)
            self.status(403, fhir(self.nancy, path, "PATCH", patch, **{"If-Match": 'W/"0"'}))
        self.assertEqual(before, self.read("/Patient/b"))

    def test_stale_writes_and_no_op(self):
        path = "/Patient/a"
        current = self.read(path)
        patch = [{"op": "replace", "path": "/telecom/0/value", "value": "555-0127"}]
        for method, data in [("PUT", {**current, "active": False}), ("PATCH", patch)]:
            for user, status in [(self.admin, 412), (self.nancy, 403)]:
                self.status(status, fhir(user, path, method, data, **{"If-Match": 'W/"0"'}))
                self.assertEqual(self.read(path), current)
        result = self.update(path, current, Prefer="return=representation")
        self.assertEqual(json.loads(result[1]), current)
        self.assertEqual(self.read(path), current)

    def test_patch_requires_read_before_copy_or_move(self):
        path = "/Organization/hospital-a"
        before = self.read(path)
        for op in ("copy", "move"):
            for source in ("/name", "/absent"):
                patch = [{"op": op, "from": source, "path": "/alias"}]
                self.status(403, fhir(token("writer"), path, "PATCH", patch))
                self.assertEqual(before, self.read(path))

    def test_patch_representation_requires_read_of_new_version(self):
        path = "/Patient/a"
        before = self.read(path)
        self.addCleanup(self.update, path, before)
        version = before["meta"]["versionId"]
        patch = [{"op": "replace", "path": "/telecom/0/value", "value": "555-0177"}]
        # A metadata denial signals that the policy is active before the write.
        rule = f'''policy "Nurses can read only the original Patient version"
                   deny resource.resourceType == "Patient";
                   "nurse" in subject.roles;
                   action == "fhir.meta" || (action == "fhir.read" && resource.versionId != "{version}");'''
        with temporary_policy("direct", rule):
            self.wait_status(403, self.nancy, path + "/$meta")
            self.assertEqual(self.read(path, self.nancy), before)
            _, body, headers = self.update(path, patch, self.nancy, "PATCH", Prefer="return=representation",
                                           **{"If-Match": etag(before)})
            self.assertEqual(body, b"")
            stored = self.read(path)
            self.assertEqual(stored["telecom"][0]["value"], patch[0]["value"])
            self.assertEqual(int(stored["meta"]["versionId"]), int(version) + 1)
            self.assertEqual(headers["ETag"], etag(stored))
            self.status(403, fhir(self.nancy, path))
        self.wait_status(200, self.nancy, path)

    def test_reject_create_on_update_and_deleted_targets(self):
        path = "/Patient/not-created"
        body = {"resourceType": "Patient", "id": "not-created", "active": True}
        self.status(403, fhir(self.admin, path, "PUT", body))
        self.status(403, fhir(self.inspector, path))
        self.status(403, fhir(self.admin, path, "DELETE"))
        created = self.status(201, fhir(self.admin, "/Observation", "POST", observation("a"),
                                        Prefer="return=representation"))
        row = json.loads(created[1])
        path = "/Observation/" + row["id"]
        self.assertEqual(self.read(path), row)
        self.delete(path)
        self.status(403, fhir(self.admin, path, "PUT", row))
        self.status(403, fhir(self.admin, path + "/_history/1"))
        self.status(403, fhir(self.inspector, path))

    def test_invalid_changes_are_not_stored(self):
        path = "/Observation/a"
        original = self.read(path)
        invalid = original.copy()
        invalid.pop("code")
        for method, body in [("PUT", invalid), ("PUT", {**original, "unknownField": True}),
                             ("PUT", {**original, "id": "other"}),
                             ("PATCH", [{"op": "remove", "path": "/status"}])]:
            self.assertIn(fhir(self.admin, path, method, body)[0], (400, 422))
            self.assertEqual(original, self.read(path))

    def test_ambiguous_requests_are_closed(self):
        path = "/Patient/a"
        original = self.read(path)
        change = {**original, "active": False}
        for header, value in [("Content-Location", "Patient/b"), ("If-None-Match", "*"),
                              ("X-Rewrite-History", "true"), ("X-HTTP-Method-Override", "DELETE")]:
            self.assertIn(fhir(self.admin, path, "PUT", change, **{header: value})[0], (400, 403))
        for url in (path + "?_summary=true", path + "/$meta?mode=full", path + "/$meta-add"):
            self.assertIn(fhir(self.admin, url)[0], (400, 403))
        self.status(406, fhir(self.admin, path, Accept="application/fhir+xml"))
        for data in (b'{"resourceType":"Patient","id":"a","active":true,"active":false}',
                     b'{"resourceType":"Patient","id":"a"} {}'):
            self.status(400, request(FHIR, "/fhir" + path, self.admin, "PUT", data,
                                     {"Content-Type": "application/fhir+json"}))
        self.assertEqual(original, self.read(path))

    def test_patch_cannot_change_target_identity(self):
        path = "/Patient/a"
        original = self.read(path)
        patch = [{"op": "replace", "path": "/id", "value": "different"},
                 {"op": "replace", "path": "/active", "value": False}]
        self.status(400, fhir(self.admin, path, "PATCH", patch))
        self.assertEqual(original, self.read(path))

    def test_storage_verification_rolls_back_retained_tags(self):
        # HAPI retains tags omitted from a replacement. That differs from the authorized proposal.
        path = self.create({"resourceType": "Patient", "active": True,
                            "meta": {"tag": [{"system": "urn:test", "code": "demo"}]}})
        original = self.read(path)
        self.assertEqual(original["meta"]["tag"][0]["code"], "demo")
        replacement = {"resourceType": "Patient", "id": original["id"], "active": False}
        self.status(409, fhir(self.admin, path, "PUT", replacement))
        self.assertEqual(original, self.read(path))

    def test_json_patch_native_array_and_validation(self):
        path = self.create({"resourceType": "Patient", "active": True})
        patch = [{"op": "add", "path": "/telecom/0", "value": {"system": "phone", "value": "555-0173"}}]
        self.update(path, patch, method="PATCH")
        before = self.read(path)
        self.assertEqual(before["telecom"], [patch[0]["value"]])
        self.status(400, fhir(self.admin, path, "PATCH", [{"op": "test", "path": "/active", "value": False}]))
        self.assertEqual(before, self.read(path))

    def test_representation_lookup_failure_rolls_back(self):
        path = "/Patient/a"
        original = self.read(path)
        change = {**original, "telecom": [{"system": "phone", "value": "555-0173"}]}
        with fault("late-lookup"):
            self.status(503, fhir(self.nancy, path, "PUT", change, Prefer="return=representation",
                                  **{"If-Match": etag(original)}))
        self.assertEqual(self.read(path), original)
