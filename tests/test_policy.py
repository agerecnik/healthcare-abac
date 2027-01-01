import json

from client import request, fhir
from support import ClinicalTest, temporary_policy


class Policies(ClinicalTest):
    def decision(self, roles, action, resource):
        status, body, _ = request("http://sapl:8080", "/api/pdp/decide-once", method="POST", body={
            "subject": {"roles": roles, "claims": {}}, "action": action,
            "resource": resource, "environment": {}
        })
        self.assertEqual(status, 200)
        return json.loads(body)["decision"]

    def test_default_and_role_grants(self):
        target = {"resourceType": "Encounter"}
        self.assertEqual(self.decision([], "fhir.read", target), "DENY")
        self.assertEqual(self.decision(["admin", "nurse"], "fhir.update", target), "PERMIT")
        self.assertEqual(self.decision(["nurse"], "fhir.update", target), "DENY")
        self.assertEqual(self.decision(["clinician"], "fhir.search", {"resourceType": "Observation"}), "PERMIT")
        self.assertEqual(self.decision(["admin"], "dicom.query", {}), "DENY")

    def test_explicit_deny_overrides_grant(self):
        self.status(200, fhir(self.admin, "/Patient/a"))
        rule = 'policy "Test denial" deny action == "fhir.read"; resource.resourceType == "Patient";'
        with temporary_policy("denial", rule):
            self.wait_status(403, self.admin, "/Patient/a")
        self.wait_status(200, self.admin, "/Patient/a")
