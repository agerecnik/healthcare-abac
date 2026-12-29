import base64
import json
from pathlib import Path

from client import FHIR, DICOM, fhir, request, token, get_token
from fixtures import ROOT, role, reference
from support import ClinicalTest, temporary_policy


def remove(user):
    def edit(team):
        team["participant"] = [person for person in team["participant"]
                               if person["member"] != reference("Practitioner/" + user)]
    return edit


class Attributes(ClinicalTest):
    def test_same_token_membership(self):
        def check(expected, phone):
            self.status(200, fhir(self.alice, "/Patient/a"))
            self.status(expected, fhir(self.alice, "/Observation/a"))
            self.check_study(self.alice, 2, expected)
            before = self.read("/Patient/a")
            change = [{"op": "replace", "path": "/telecom/0/value", "value": phone}]
            self.status(expected, fhir(self.alice, "/Patient/a", "PATCH", change))
            after = self.read("/Patient/a")
            if expected == 200:
                self.assertEqual(after["telecom"][0]["value"], phone)
            else:
                self.assertEqual(after, before)

        patient = self.read("/Patient/a")
        self.addCleanup(self.update, "/Patient/a", patient)
        check(200, "555-0123")
        with self.change("/CareTeam/a", remove("alice")):
            check(403, "555-0124")
        check(200, "555-0125")
        self.status(200, fhir(self.nancy, "/Patient/a"))
        with self.change("/CareTeam/a", remove("nancy")):
            self.status(403, fhir(self.nancy, "/Patient/a"))
        self.status(200, fhir(self.nancy, "/Patient/a"))

    def test_periods(self):
        past = {"end": "2010-01-01"}
        future = {"start": "2099-01-01"}
        for period in (past, future):
            with self.change("/CareTeam/a", lambda row: row["participant"][0].update(period=period)):
                self.status(403, fhir(self.alice, "/Observation/a"))
            with self.change("/CareTeam/a", lambda row: row.update(period=period)):
                self.status(403, fhir(self.nancy, "/Patient/a"))
            with self.change("/PractitionerRole/bob", lambda row: row.update(period=period)):
                self.status(403, fhir(self.bob, "/Patient/a"))
                self.status(200, fhir(self.bob, "/Patient/b"))

    def test_identifier_matches(self):
        path = "/Patient/a"
        with self.change(path, lambda row: row["identifier"][0].update(value="other")):
            self.check_study(self.alice, 2, 403)
        with self.change(path, lambda row: row["identifier"][0].update(system="urn:healthcare:b")):
            self.check_study(self.alice, 2, 403)
        patient = self.read(path)
        other = {"resourceType": "Patient", "identifier": patient["identifier"]}
        self.create(other)
        self.check_study(self.alice, 2, 403)

    def test_issuer_disambiguates_same_patient_id(self):
        with self.change("/Patient/b", lambda row: row["identifier"][0].update(value="medical-A")):
            self.check_study(self.alice, 2, 200)
            self.check_study(self.bob, 2, 403)

    def test_ambiguous_practitioner(self):
        person = self.read("/Practitioner/alice")
        self.create({"resourceType": "Practitioner", "identifier": person["identifier"]})
        self.status(403, fhir(self.alice, "/Patient/a"))
        self.check_study(self.alice, 2, 403)

    def test_current_practitioner(self):
        for edit in (lambda row: row.update(active=False), lambda row: row.pop("identifier")):
            with self.change("/Practitioner/alice", edit):
                self.status(403, fhir(self.alice, "/Patient/a"))
                self.status(403, fhir(self.alice, "/Observation/a"))
                self.check_study(self.alice, 2, 403)
            self.check_study(self.alice, 2, 200)

    def test_inactive_team_and_missing_member_reference(self):
        edits = [lambda team: team.update(status="inactive"),
                 lambda team: team.update(subject={"display": "Patient A"}),
                 lambda team: team["participant"][0].update(member={"identifier": {"value": "alice"}}),
                 lambda team: team["participant"][0].update(member={"display": "alice"})]
        for edit in edits:
            with self.change("/CareTeam/a", edit):
                self.status(403, fhir(self.alice, "/Observation/a"))
                self.check_study(self.alice, 2, 403)

    def test_affiliations_and_claims(self):
        claims = json.loads(base64.urlsafe_b64decode(self.alice.split(".")[1] + "==="))
        self.assertNotIn("organization", claims)
        conflict = token("conflict")
        claims = json.loads(base64.urlsafe_b64decode(conflict.split(".")[1] + "==="))
        self.assertEqual("Organization/hospital-b", claims["organization"])
        self.status(200, fhir(conflict, "/Patient/a"))
        self.status(403, fhir(conflict, "/Patient/b"))
        self.status(200, fhir(self.bob, "/Patient/a"))
        self.check_study(self.bob, 2, 403)
        self.check_study(self.bob, 1, 200)
        with self.change("/PractitionerRole/bob", lambda row: row.update(active=False)):
            self.status(403, fhir(self.bob, "/Patient/a"))
            self.status(200, fhir(self.bob, "/Patient/b"))
            self.check_study(self.bob, 1, 403)
        self.status(200, fhir(self.bob, "/Patient/a"))
        self.check_study(self.bob, 1, 200)
        with self.change("/Patient/a", lambda row: row.pop("managingOrganization")):
            self.status(200, fhir(self.alice, "/Patient/a"))
            self.status(403, fhir(self.bob, "/Patient/a"))

    def test_overlapping_roles(self):
        other = role("alice", "b", "nurse")
        other.pop("id")
        self.create(other)
        self.status(403, fhir(self.alice, "/Patient/b"))
        other["code"][0]["coding"][0]["code"] = "clinician"
        self.create(other)
        self.status(200, fhir(self.alice, "/Patient/b"))
        self.status(403, fhir(self.alice, "/Observation/b"))
        self.check_study(self.alice, 1, 403)
        self.status(200, fhir(token("combined"), "/Patient/b"))
        self.status(200, fhir(token("dual"), "/Patient/a"))
        self.check_study(self.admin, 2, 403)

    def test_policy_change(self):
        path = "/Organization/hospital-a"
        self.status(403, fhir(self.nancy, path))
        with temporary_policy("organization", Path("organization.sapl").read_text()):
            self.wait_status(200, self.nancy, path)
            with self.change(path, lambda row: row.update(active=False)):
                self.status(403, fhir(self.nancy, path))
        self.wait_status(403, self.nancy, path)

    def test_condition_policy_and_selected_codings(self):
        def condition(patient, code):
            coding = {"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": code}
            return {"resourceType": "Condition", "subject": reference("Patient/" + patient),
                    "clinicalStatus": {"coding": [coding, {"system": "urn:other", "code": "active"}]}}

        active = self.create(condition("a", "active"))
        inactive = self.create(condition("a", "inactive"))
        other = self.create(condition("b", "active"))
        self.status(403, fhir(self.nancy, active))
        with temporary_policy("condition", Path("condition.sapl").read_text()):
            self.wait_status(200, self.nancy, active)
            self.status(403, fhir(self.nancy, inactive))
            self.status(403, fhir(self.nancy, other))
            rows = self.read("/Condition", self.nancy)["entry"]
            self.assertEqual([row["resource"]["id"] for row in rows], [active.split("/")[-1]])
            with self.change("/CareTeam/a", remove("nancy")):
                self.status(403, fhir(self.nancy, active))
                self.assertNotIn("entry", self.read("/Condition", self.nancy))
        self.wait_status(403, self.nancy, active)
        self.status(403, fhir(self.nancy, "/Condition"))

    def test_readers(self):
        secrets = json.loads(Path("/client-data/test.json").read_text())
        for client, server in (("hapi-reader", FHIR), ("orthanc-reader", DICOM)):
            reader = get_token(grant_type="client_credentials", client_id=client, client_secret=secrets[client])
            self.status(401, fhir(reader, "/Patient/a"))
            self.status(401, fhir(reader, "/Patient/a", "DELETE"))
            self.status(401, request(DICOM, "/dicom-web/studies/" + ROOT + ".2", reader))
            self.status(401, request(DICOM, "/dicom-web/studies", reader, "POST"))
            self.status(403, request(server, "/attributes", reader, "POST", {"name": "unrestricted"}))
            self.status(401, request(server, "/attributes", self.admin, "POST", {}))
