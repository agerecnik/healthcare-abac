import copy
import time

from client import fhir
from fhir_helpers import bundle, entry, etag
from support import ClinicalTest, temporary_policy


class FhirIntegrity(ClinicalTest):
    def test_combined_contact_changes_are_structural(self):
        path = "/Patient/a"
        original = self.read(path)
        self.addCleanup(self.update, path, original)
        def contacts(names):
            return [{"name": {"family": name}} for name in names]
        self.update(path, {**original, "contact": contacts("ABC")})
        before = self.read(path)
        rule = """policy "Protect contact structure"
                  deny "nurse" in subject.roles;
                  action == "fhir.read" || (action == "fhir.update" &&
                      environment.changedPaths[?(@.path == "contact" && @.operation == "replace")] != []);"""
        with temporary_policy("structure", rule):
            self.wait_status(403, self.nancy, path)
            for names in ("BAD", "AXBD", "BD"):
                self.status(403, fhir(self.nancy, path, "PUT", {**before, "contact": contacts(names)},
                                      **{"If-Match": etag(before)}))
                self.assertEqual(self.read(path), before)
            self.update(path, {**before, "contact": contacts("BAC")}, self.nancy, **{"If-Match": etag(before)})
            self.assertEqual(self.read(path)["contact"], contacts("BAC"))
        self.wait_status(200, self.nancy, path)

    def test_pending_team_change_cannot_authorize_read(self):
        path = "/CareTeam/a"
        original = self.read(path)
        edited = {**original, "status": "inactive"}
        rule = """policy "Test team editor"
                  permit action == "fhir.update"; resource.resourceType == "CareTeam";
                  "clinician" in subject.roles;"""
        with temporary_policy("team-edit", rule):
            entries = [entry("PUT", path[1:], edited), entry("GET", "Observation/a")]
            for _ in range(25):
                result = bundle(self.alice, entries)
                if result[0] != 403:
                    break
                time.sleep(0.25)
            self.status(503, result)
            self.assertEqual(self.read(path), original)
            for query in ("Observation?_id=a", "Observation/a/_history"):
                with self.subTest(query=query):
                    self.status(503, bundle(self.alice, [entries[0], entry("GET", query)]))
                    self.assertEqual(self.read(path), original)

    def test_labels_do_not_grant_permissions(self):
        path = self.create({
            "resourceType": "Patient",
            "meta": {"security": [{"system": "urn:organization", "code": "hospital-a"}]},
            "managingOrganization": {"reference": "Organization/hospital-b"}
        })
        self.status(403, fhir(self.alice, path))
        row = self.read(path)
        row["managingOrganization"]["reference"] = "Organization/hospital-a"
        self.update(path, row)
        self.status(200, fhir(self.alice, path))

    def test_unauthorized_transaction_write_rolls_back(self):
        path = "/Patient/a"
        original = self.read(path)
        edited = copy.deepcopy(original)
        edited["telecom"][0]["value"] = "555-0173"
        entries = [entry("PUT", path[1:], edited), entry("DELETE", "Observation/a")]
        before = self.read("/Observation/a")
        self.status(403, bundle(self.alice, entries))
        self.assertEqual(self.read(path), original)
        self.assertEqual(self.read("/Observation/a"), before)

    def test_referential_integrity(self):
        before = self.read("/Organization/hospital-a")
        self.assertIn(fhir(self.admin, "/Organization/hospital-a", "DELETE")[0], (400, 409))
        self.assertEqual(before, self.read("/Organization/hospital-a"))
