import copy
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from client import FHIR, fhir, request, token
from fixtures import observation, reference
from support import ClinicalTest
from test_attributes import remove


def entry(method, url, resource=None, match=None):
    item = {"request": {"method": method, "url": url}}
    if match:
        item["request"]["ifMatch"] = match
    if resource:
        item["resource"] = resource
    return item


def bundle(user, entries, kind="transaction", **headers):
    return fhir(user, "", "POST", {"resourceType": "Bundle", "type": kind, "entry": entries}, **headers)


def statuses(entries):
    return [row["response"]["status"].split()[0] for row in entries]


def etag(resource):
    return 'W/"' + resource["meta"]["versionId"] + '"'


def matches(result):
    return [item["resource"]["id"] for item in result.get("entry", []) if item["search"]["mode"] == "match"]


def next_page(result):
    links = [item["url"] for item in result.get("link", []) if item["relation"] == "next"]
    if not links:
        return None
    link, = links
    url = urlsplit(link)
    return url.path.removeprefix("/fhir") + "?" + url.query


class FhirReads(ClinicalTest):
    def test_history_continuation_rechecks_membership(self):
        path = self.create(observation("a"))
        self.update(path, {**observation("a"), "status": "corrected"})
        first = self.read(path + "/_history?_count=1", self.nancy)
        link = next_page(first)
        self.assertIsNotNone(link)
        self.status(403, fhir(self.alice, link))
        with self.change("/CareTeam/a", remove("nancy")):
            page = self.read(link, self.nancy)
            self.assertNotIn("entry", page)
            self.assertIsNone(next_page(page))
        self.assertEqual(len(self.read(link, self.nancy)["entry"]), 1)

    def test_patient_permissions(self):
        for user, patients in [(self.alice, "a"), (self.bob, "ab"), (self.nancy, "a")]:
            with self.subTest(patients=patients):
                results = self.read("/Patient", user)
                self.assertEqual(sorted(matches(results)), list(patients))
                self.assertNotIn("total", results)
                filtered = self.read("/Patient?_id=b", user)
                self.assertEqual(matches(filtered), ["b"] if "b" in patients else [])
                history = self.read("/Patient/_history", user)
                self.assertTrue(history.get("entry"))
                for item in history.get("entry", []):
                    self.assertIn(item["resource"]["id"], patients)
                for patient in "ab":
                    path = "/Patient/" + patient
                    expected = 200 if patient in patients else 403
                    current = self.read(path)
                    for suffix in ("", "/$meta", "/_history/" + current["meta"]["versionId"]):
                        self.status(expected, fhir(user, path + suffix))
                    history = self.read(path + "/_history", user)
                    self.assertEqual(bool(history.get("entry")), expected == 200)
                    self.status(expected, bundle(user, [entry("GET", path[1:])]))
                self.status(403, fhir(user, "/_history"))
        self.assertEqual(self.read("/_history?_count=1", self.admin)["type"], "history")
        self.assertEqual(self.read("/Patient/a/$meta", self.alice)["resourceType"], "Parameters")

    def test_form_search_and_includes(self):
        status, data, _ = fhir(self.nancy, "/Observation/_search", "POST",
                               "subject=Patient%2Fa&_include=Observation%3Asubject",
                               **{"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 200)
        items = json.loads(data)["entry"]
        self.assertEqual([item["search"]["mode"] for item in items], ["match", "include"])
        self.assertEqual(items[1]["resource"]["resourceType"], "Patient")
        result = self.read("/Patient?_revinclude=Observation:subject", self.bob)
        self.assertEqual([row["resource"]["id"] for row in result["entry"] if row["search"]["mode"] == "include"], ["b"])
        result = self.read("/Patient?_include=Patient:organization", self.nancy)
        self.assertEqual(len(result["entry"]), 1)
        result = self.read("/Observation?_include=Observation:subject", self.bob)
        self.assertEqual([row["resource"]["id"] for row in result["entry"]], ["b", "b"])

    def test_paging(self):
        first = self.read("/Patient?_count=1", self.bob)
        self.assertNotIn("total", first)
        path = next_page(first)
        self.assertIsNotNone(path)
        self.status(403, fhir(self.alice, path))
        self.status(403, fhir(self.bob, path + "&_count=2"))
        second = self.read(path, self.bob)
        self.assertEqual(sorted(matches(first) + matches(second)), ["a", "b"])
        self.assertNotIn("total", second)
        self.assertIsNone(next_page(second))
        self.assertIsNone(next_page(self.read("/Patient?_count=1", self.nancy)))
        if matches(second) == ["a"]:
            revoke = self.change("/PractitionerRole/bob", lambda row: row.update(active=False))
        else:
            revoke = self.change("/CareTeam/b", remove("bob"))
        with revoke:
            self.assertEqual(matches(self.read(path, self.bob)), [])

    def test_historical_subject(self):
        path = self.create(observation("a"))
        previous = self.read(path)["meta"]["versionId"]
        self.update(path, observation("b"))
        self.status(403, fhir(self.alice, path + "/_history/" + previous))
        self.status(403, fhir(self.bob, path + "/_history/" + previous))
        self.assertNotIn("entry", self.read(path + "/_history", self.alice))
        self.assertEqual(len(self.read(path + "/_history", self.bob)["entry"]), 1)

    def test_invalid_requests(self):
        for url in ("/metadata", "/Patient/a/$everything", "/Patient/a/extra", "/Patient?_summary=count",
                    "/Patient?_include=*", "/Patient?invalidfilter=x", "/Patient?_count=-1", "/_search"):
            self.assertIn(fhir(self.admin, url)[0], (400, 403))
        for url, method in [("/Patient?name=abc", "PUT"), ("/Patient/missing", "PUT"), ("/Patient", "DELETE")]:
            self.assertIn(fhir(self.admin, url, method, {"resourceType": "Patient"})[0], (400, 403))
        before = self.read("/Patient/a")
        for mime in ("application/xml-patch+xml", "application/fhir+json", "application/fhir+xml"):
            self.status(415, request(FHIR, "/fhir/Patient/a", self.admin, "PATCH", b"[]", {"Content-Type": mime}))
        self.assertEqual(before, self.read("/Patient/a"))


class FhirWrites(ClinicalTest):
    def test_combined_roles(self):
        path = "/Patient/a"
        row = self.read(path)
        self.addCleanup(self.update, path, row)
        for user in ("dual", "combined", "clinical-admin"):
            updated = {**row, "name": [{"family": user}]}
            self.update(path, updated, token(user))
            self.assertEqual(self.read(path)["name"], updated["name"])
        self.status(200, fhir(token("clinical-admin"), "/Patient/b"))
        self.check_study(token("clinical-admin"), 2, 200)
        self.check_study(token("clinical-admin"), 1, 403)

    def test_clinician_patch_and_nurse_contact_replacement(self):
        path = "/Patient/a"
        before = self.read(path)
        self.addCleanup(self.update, path, before)
        patch = [{"op": "replace", "path": "/name/0/family", "value": "Changed"},
                 {"op": "replace", "path": "/telecom/0/value", "value": "555-0173"}]
        self.update(path, patch, self.alice, "PATCH")
        row = self.read(path)
        self.assertEqual(row["name"][0]["family"], "Changed")
        self.assertEqual(row["telecom"][0]["value"], "555-0173")
        contact = [{"name": {"family": "Family"}}]
        self.update(path, {**row, "contact": contact}, self.nancy, **{"If-Match": etag(row)})
        with_contact = self.read(path)
        self.assertEqual(with_contact["contact"], contact)
        self.update(path, row, self.nancy, **{"If-Match": etag(with_contact)})
        self.assertNotIn("contact", self.read(path))
        other = self.read("/Patient/b")
        for user in (self.alice, self.nancy):
            change = {**other, "telecom": [{"system": "phone", "value": "555-0141"}]}
            self.status(403, fhir(user, "/Patient/b", "PUT", change, **{"If-Match": etag(other)}))
            self.assertEqual(self.read("/Patient/b"), other)
            self.status(403, fhir(user, "/Patient/b", "PATCH", patch, **{"If-Match": etag(other)}))
            self.assertEqual(self.read("/Patient/b"), other)

    def test_administrator(self):
        item = {"resourceType": "Encounter", "status": "planned",
                "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"}}
        response = self.status(201, fhir(self.admin, "/Encounter", "POST", item, Prefer="return=representation"))
        path = "/Encounter/" + json.loads(response[1])["id"]
        self.assertEqual("planned", self.read(path, self.admin)["status"])
        item["status"] = "finished"
        self.update(path, item)
        self.assertEqual(self.read(path)["status"], "finished")
        self.delete(path)
        self.status(403, fhir(self.inspector, path))
        self.assertNotIn("entry", self.read(path + "/_history", self.admin))

    def test_required_fhir_fields(self):
        stored = matches(self.read("/Observation", self.inspector))
        for field in ("status", "code"):
            invalid = observation("a")
            invalid.pop(field)
            self.assertIn(fhir(self.alice, "/Observation", "POST", invalid)[0], (400, 422))
            self.assertCountEqual(matches(self.read("/Observation", self.inspector)), stored)
        allowed = {**observation("a"), "status": "preliminary", "code": {"text": "Other code"}}
        self.assertEqual(self.read(self.create(allowed, self.alice))["status"], "preliminary")

    def test_observations(self):
        for user, allowed, denied in [(self.alice, "a", "b"), (self.bob, "b", "a"), (self.nancy, "a", "b")]:
            self.status(200, fhir(user, "/Observation/" + allowed))
            self.status(403, fhir(user, "/Observation/" + denied))
            before = self.read("/Observation", user)
            self.assertTrue(all(item["resource"]["subject"] == reference("Patient/" + allowed)
                                for item in before["entry"]))
            path = self.create(observation(allowed), user)
            self.assertEqual(self.read(path)["subject"], reference("Patient/" + allowed))
            stored = matches(self.read("/Observation", self.inspector))
            for invalid in [observation(denied), observation("missing"), observation(allowed)]:
                if invalid == observation(allowed):
                    invalid.pop("subject")
                self.status(403, fhir(user, "/Observation", "POST", invalid))
                self.assertCountEqual(matches(self.read("/Observation", self.inspector)), stored)
            foreign = observation(allowed)
            foreign["subject"] = reference("https://elsewhere.invalid/Patient/" + allowed)
            self.status(403, fhir(user, "/Observation", "POST", foreign))
            self.assertCountEqual(matches(self.read("/Observation", self.inspector)), stored)

    def test_clinician_and_nurse_edits(self):
        for patient, clinician in (("a", self.alice), ("b", self.bob)):
            path = "/Patient/" + patient
            original = self.read(path)
            self.addCleanup(self.update, path, original)
            updated = copy.deepcopy(original)
            updated["telecom"][0]["value"] = "555-0155"
            updated["name"][0]["family"] = "Synthetic Žagar"
            other = self.bob if patient == "a" else self.alice
            self.status(403, fhir(other, path, "PUT", updated))
            self.assertEqual(self.read(path), original)
            response = self.update(path, updated, clinician, Prefer="return=representation")
            self.assertEqual(json.loads(response[1])["telecom"], updated["telecom"])
            self.assertEqual(self.read(path)["name"], updated["name"])
        path = "/Patient/a"
        for method in ("PUT", "PATCH"):
            row = self.read(path)
            phone = {"op": "replace", "path": "/telecom/0/value", "value": "555-0177" if method == "PUT" else "555-0199"}
            name = {"op": "replace", "path": "/name/0/family", "value": "Forbidden"}
            combined = copy.deepcopy(row)
            combined["telecom"][0]["value"] = phone["value"]
            combined["name"][0]["family"] = name["value"]
            data = combined if method == "PUT" else [phone, name]
            self.status(403, fhir(self.nancy, path, method, data, **{"If-Match": etag(row)}))
            self.assertEqual(self.read(path), row)
            self.status(403, fhir(self.nancy, "/Patient/b", "PATCH", [phone], **{"If-Match": etag(self.read("/Patient/b"))}))
            combined["name"] = row["name"]
            data = combined if method == "PUT" else [phone]
            self.update(path, data, self.nancy, method, **{"If-Match": etag(row)})
            self.assertEqual(self.read(path)["telecom"][0]["value"], phone["value"])
        for patch in ({"op": "add", "path": "/contact", "value": [{"name": {"family": "Example"}}]},
                      {"op": "remove", "path": "/contact"}):
            self.update(path, [patch], self.nancy, "PATCH", **{"If-Match": etag(self.read(path))})

    def test_version_and_forbidden_changes(self):
        path = "/Patient/a"
        row = self.read(path)
        self.addCleanup(self.update, path, row)
        change = [{"op": "replace", "path": "/telecom/0/value", "value": "555-0144"}]
        for headers in [{}, {"If-Match": 'W/"0"'}]:
            self.status(403, fhir(self.nancy, path, "PATCH", change, **headers))
        headers = {"If-Match": etag(row)}
        self.status(403, fhir(self.nancy, path, "PUT", row, **headers))
        extension = [{"url": "urn:test", "valueString": "restricted"}]
        for key, value in [("extension", extension), ("_active", {"extension": extension}),
                           ("meta/tag", [{"code": "restricted"}]), ("telecomExtra", "forbidden")]:
            patch = [*change, {"op": "add", "path": "/" + key, "value": value}]
            self.assertIn(fhir(self.nancy, path, "PATCH", patch, **headers)[0], (400, 403))
            self.assertEqual(self.read(path), row)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda value: fhir(self.nancy, path, "PATCH",
                [{**change[0], "value": value}], **headers)[0], ["555-0145", "555-0146"]))
        self.assertEqual(sorted(outcomes), [200, 403])
        stored = self.read(path)
        self.status(412, fhir(self.admin, path, "PUT", row, **headers))
        self.status(412, fhir(self.admin, path, "DELETE", **headers))
        self.assertEqual(self.read(path), stored)

    def test_write_only(self):
        path = "/Organization/hospital-a"
        writer = token("writer")
        row = self.read(path)
        self.addCleanup(self.update, path, row)
        self.status(403, fhir(writer, path))
        result = self.update(path, {**row, "name": "Changed"}, writer, Prefer="return=representation")
        self.assertEqual(result[1], b"")
        self.assertEqual(self.read(path)["name"], "Changed")
