"""Black-box phase 1 experiments against the JAR running in the pinned starter."""
import base64
import copy
import json
import time
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from client import fhir, token
from fixtures import observation
from support import temporary_policy
from test_failures import fault
from test_fhir import entry, etag


def binary(patch):
    return {"resourceType": "Binary", "contentType": "application/json-patch+json",
            "data": base64.b64encode(json.dumps(patch).encode()).decode()}


def edit(patient, phone):
    row = copy.deepcopy(patient)
    row["telecom"][0]["value"] = phone
    return row


def ids(page):
    return [item["resource"]["id"] for item in page.get("entry", [])]


def next_link(page):
    links = [item["url"] for item in page.get("link", []) if item["relation"] == "next"]
    if links:
        return "?" + urlsplit(links[0]).query


@contextmanager
def deny(expression):
    # The same rule blocks a sentinel read so reloads never need a fixed sleep.
    def wait(status):
        for _ in range(60):
            code, _, headers = fhir(token("admin"), "/Organization/hospital-b")
            if "X-H4-Trace" in headers:
                Path("/faults", headers["X-H4-Trace"]).unlink(missing_ok=True)
            if code == status:
                return
            time.sleep(0.25)
        raise AssertionError(f"SAPL reload did not yield {status}")

    rule = f'''policy "Phase 1 denial"
        deny
            (action == "fhir.read" && resource.resourceType == "Organization" && resource.resourceId == "hospital-b")
                || ({expression});
    '''
    with temporary_policy("phase1", rule):
        wait(403)
        yield
    wait(200)


class Native(unittest.TestCase):
    def call(self, user, path, method="GET", body=None, *, status=200, **headers):
        code, data, reply = fhir(token(user), path, method, body, Accept="application/fhir+json", **headers)
        self.trace = []
        if "X-H4-Trace" in reply:
            file = Path("/faults", reply["X-H4-Trace"])
            for _ in range(100):
                if file.exists() and file.stat().st_size:
                    self.trace = file.read_text().split()
                    file.unlink()
                    break
                time.sleep(0.01)
        print(code, *self.trace)
        self.assertEqual(status, code, data[:500])
        self.assertTrue(self.trace)
        if status >= 400:
            self.assertNotIn(b"Synthetic", data)
            self.assertNotIn(b"555-", data)
        return json.loads(data) if data else None

    def bundle(self, user, entries, kind="transaction", **kwargs):
        return self.call(user, "", "POST", {"resourceType": "Bundle", "type": kind, "entry": entries}, **kwargs)

    def read(self, path="/Patient/a"):
        return self.call("inspector", path)

    def order(self, *steps):
        for step in steps:
            self.assertEqual(1, self.trace.count(step), self.trace)
        self.assertEqual(list(steps), [step for step in self.trace if step in steps])

    def test_registration(self):
        self.assertEqual("a", self.read()["id"])
        self.assertEqual(["route.READ-", "handle.READ-", "access.READ+", "read.permit+", "show+", "outgoing-"],
                         self.trace)
        self.call("visitor", "/Patient/a", status=403)
        self.assertIn("read.deny+", self.trace)
        self.call("admin", "/Patient/a", "DELETE", status=403)
        self.assertEqual(["route.DELETE-"], self.trace)

    def test_patch_denied_before_test(self):
        path = "/Patient/b"
        before = self.read(path)
        for value in [False, True]:
            patch = [{"op": "test", "path": "/active", "value": value}]
            item = entry("PATCH", path[1:], binary(patch))
            for kind in ["direct", "transaction", "batch"]:
                with self.subTest(value=value, kind=kind):
                    if kind == "direct":
                        self.call("nancy", path, "PATCH", patch, status=403)
                    elif kind == "transaction":
                        self.bundle("nancy", [item], status=403)
                    else:
                        result = self.bundle("nancy", [item], kind)
                        self.assertEqual("403", result["entry"][0]["response"]["status"].split()[0])
                        self.assertNotIn("resource", result["entry"][0])
                    self.order("prepatch+", "read.deny+", "rolledBack")
                    self.assertNotIn("preupdate+", self.trace)
        self.assertEqual(before, self.read(path))

    def test_patch_native_evaluation(self):
        # The same failing test must reach HAPI for a user with read access.
        before = self.read()
        patch = [{"op": "test", "path": "/active", "value": False}]
        item = entry("PATCH", "Patient/a", binary(patch))
        for kind in ["direct", "transaction", "batch"]:
            with self.subTest(kind=kind):
                if kind == "direct":
                    self.call("nancy", "/Patient/a", "PATCH", patch, status=400)
                elif kind == "transaction":
                    self.bundle("nancy", [item], status=400)
                else:
                    result = self.bundle("nancy", [item], kind)
                    self.assertEqual("400", result["entry"][0]["response"]["status"].split()[0])
                self.order("prepatch+", "read.permit+", "rolledBack")
                self.assertNotIn("preupdate+", self.trace)
        self.assertEqual(before, self.read())

    def test_patch_fields(self):
        before = self.read()
        patch = [{"op": "replace", "path": "/active", "value": False}]
        self.call("nancy", "/Patient/a", "PATCH", patch, status=403, **{"If-Match": etag(before)})
        self.order("prepatch+", "read.permit+", "preupdate+", "update.deny+", "rolledBack")
        self.assertEqual(before, self.read())

    def test_patch_permit(self):
        for kind, phone in [("direct", "555-0151"), ("transaction", "555-0152"), ("batch", "555-0153")]:
            with self.subTest(kind=kind):
                before = self.read()
                patch = [{"op": "replace", "path": "/telecom/0/value", "value": phone}]
                if kind == "direct":
                    self.call("nancy", "/Patient/a", "PATCH", patch, **{"If-Match": etag(before)})
                else:
                    result = self.bundle("nancy", [entry("PATCH", "Patient/a", binary(patch), etag(before))], kind)
                    self.assertEqual("200", result["entry"][0]["response"]["status"].split()[0])
                self.order("prepatch+", "read.permit+", "preupdate+", "update.permit+", "verify+",
                           "beforeCommit+", "committed")
                if kind == "direct":
                    self.order("route.PATCH-", "handle.PATCH-", "verify+", "access.PATCH+", "committed", "outgoing-")
                else:
                    self.assertEqual(2 if kind == "batch" else 1, self.trace.count("processing-"))
                    self.assertEqual(2, self.trace.count("access.TRANSACTION+"))
                    self.order("route.TRANSACTION-", "handle.TRANSACTION-", "prepatch+", "verify+", "processed+",
                               "committed", "assembled-", "finalized-", "outgoing-")
                self.assertEqual(phone, self.read()["telecom"][0]["value"])

    def test_mixed_denied(self):
        before = self.read()
        update = entry("PUT", "Patient/a", edit(before, "555-0160"), etag(before))
        self.bundle("nancy", [update, entry("GET", "Patient/b")], status=403)
        self.order("outer+", "update.permit+", "verify+", "processed+", "explicit+", "read.deny+", "rolledBack")
        self.assertEqual(before, self.read())

    def test_mixed_failure(self):
        before = self.read()
        with fault("late-lookup"):
            self.bundle("alice", [entry("PUT", "Patient/a", edit(before, "555-0161")),
                                  entry("GET", "Observation/a")], status=503)
        self.order("outer+", "update.permit+", "processed+", "explicit+", "read.failed+", "rolledBack")
        self.assertEqual(before, self.read())

    def test_mixed_visibility(self):
        before = self.read()
        update = entry("PUT", "Patient/a", edit(before, "555-0162"), etag(before))
        response = self.bundle("admin", [entry("GET", "Patient/a"), update])
        self.order("outer+", "verify+", "processed+", "assembled+", "finalized+", "explicit+", "handle.READ+",
                   "access.READ+", "read.permit+", "beforeCommit+", "committed", "outgoing-")
        self.assertNotIn("resource", response["entry"][1])
        actual = response["entry"][0]["resource"]
        self.assertEqual("555-0162", actual["telecom"][0]["value"])
        self.assertEqual(actual, self.read())

    def test_representation_failure(self):
        for kind in ["direct", "transaction"]:
            with self.subTest(kind=kind):
                before = self.read()
                change = edit(before, "555-0173")
                with fault("late-lookup"):
                    if kind == "direct":
                        self.call("nancy", "/Patient/a", "PUT", change, Prefer="return=representation",
                                  status=503, **{"If-Match": etag(before)})
                    else:
                        self.bundle("nancy", [entry("PUT", "Patient/a", change, etag(before))],
                                    Prefer="return=representation", status=503)
                self.order("update.permit+", "verify+", "representation+", "read.failed+", "rolledBack")
                self.assertEqual(before, self.read())

    def test_representation_denied(self):
        path = "/Organization/hospital-a"
        before = self.read(path)
        change = {**before, "name": "Changed"}
        self.assertIsNone(self.call("writer", path, "PUT", change, Prefer="return=representation"))
        self.order("update.permit+", "verify+", "representation+", "read.deny+", "beforeCommit+", "committed")
        self.assertEqual("Changed", self.read(path)["name"])

    def test_representation_permit(self):
        before = self.read()
        result = self.call("nancy", "/Patient/a", "PUT", edit(before, "555-0174"),
                           Prefer="return=representation", **{"If-Match": etag(before)})
        self.order("update.permit+", "verify+", "access.UPDATE+", "representation+", "read.permit+",
                   "beforeCommit+", "committed", "show-", "outgoing-")
        self.assertEqual(result, self.read())

    def test_search_pages(self):
        patients = ids(self.read("/Patient?_id=a,b"))
        self.assertEqual({"a", "b"}, set(patients))
        first = self.call("admin", "/Patient?_id=a,b&_count=1")
        self.order("route.SEARCH_TYPE-", "search.permit-", "handle.SEARCH_TYPE-", "query-",
                   "access.SEARCH_TYPE+", "show+", "page-", "outgoing-")
        self.assertEqual(2, self.trace.count("read.permit-"))
        self.assertNotIn("total", first)
        self.assertEqual(patients[:1], ids(first))
        self.assertEqual("match", first["entry"][0]["search"]["mode"])
        link = next_link(first)
        self.assertIn("_getpages=", link)
        self.assertIn("_pageId=", link)
        self.call("bob", link, status=403)
        self.assertIn("retrieve-", self.trace)
        self.call("admin", link + "&_offset=1", status=403)
        self.call("admin", link + "&_count=2", status=403)
        second = self.call("admin", link)
        self.order("route.GET_PAGE-", "handle.GET_PAGE-", "retrieve-", "search.permit-",
                   "page-", "read.permit-", "outgoing-")
        self.assertNotIn("total", second)
        self.assertEqual("match", second["entry"][0]["search"]["mode"])
        self.assertEqual(patients[1:], ids(second))
        self.assertIsNone(next_link(second))

    def test_search_failure(self):
        with fault("filter"):
            self.call("admin", "/Patient?_id=a,b&_count=1", status=503)
        self.order("search.permit-", "page-", "read.permit-", "read.failed-")

    @staticmethod
    def forward_reference():
        urn = "urn:uuid:" + str(uuid.uuid4())
        patient = {**entry("POST", "Patient", {"resourceType": "Patient", "active": True}), "fullUrl": urn}
        obs = {**observation("a"), "subject": {"reference": urn}}
        return [entry("POST", "Observation", obs), patient]

    def test_reference_resolution(self):
        result = self.bundle("admin", self.forward_reference(), Prefer="return=representation")
        self.order("creating.urn+", "created.resolved+", "processed+", "beforeCommit+", "committed")
        self.assertEqual(2, self.trace.count("create.permit+"))
        self.assertEqual(2, self.trace.count("read.permit+"))
        rows = [item["resource"] for item in result["entry"]]
        self.assertEqual("Patient/" + rows[1]["id"], rows[0]["subject"]["reference"])
        for row in rows:
            self.assertEqual(row, self.read("/" + row["resourceType"] + "/" + row["id"]))

    def test_reference_denial_rolls_back_both(self):
        before = [self.read("/" + kind) for kind in ("Patient", "Observation")]
        entries = self.forward_reference()
        urn = entries[1]["fullUrl"]
        with deny(f'action == "fhir.create" && resource.resourceType == "Observation" && '
                  f'resource.proposedResource.subject.reference != "{urn}"'):
            self.bundle("admin", entries, status=403)
            self.order("creating.urn+", "created.resolved+", "create.deny+", "rolledBack")
        for kind, original in zip(("Patient", "Observation"), before):
            self.assertEqual(original["entry"], self.read("/" + kind)["entry"])

    def test_search_denied_first(self):
        path = "/Patient?_id=a,b"
        first, second = ids(self.read(path))
        with deny(f'action == "fhir.read" && resource.resourceType == "Patient" && resource.resourceId == "{first}"'):
            page = self.call("admin", path + "&_count=1")
            self.order("query-", "page-", "read.deny-", "read.permit-", "outgoing-")
            self.assertEqual([second], ids(page))
            self.assertIsNone(next_link(page))
            self.assertNotIn("total", page)

    def test_search_revocation(self):
        path = "/Patient?_id=a,b"
        first, second = ids(self.read(path))
        page = self.call("admin", path + "&_count=1")
        self.assertEqual([first], ids(page))
        with deny(f'action == "fhir.read" && resource.resourceType == "Patient" && resource.resourceId == "{second}"'):
            last = self.call("admin", next_link(page))
            self.order("retrieve-", "search.permit-", "page-", "read.deny-")
            self.assertNotIn("entry", last)
            self.assertIsNone(next_link(last))
            self.assertNotIn("total", last)

    def test_bundle_denied_representation(self):
        before = self.read()
        changed = edit(before, "555-0175")
        with deny('action == "fhir.read" && resource.resourceType == "Patient"'):
            result = self.bundle("admin", [entry("PUT", "Patient/a", changed)], Prefer="return=representation")
            self.order("verify+", "processed+", "representation+", "read.deny+", "beforeCommit+", "committed")
            self.assertNotIn("resource", result["entry"][0])
            self.assertNotIn("555-", json.dumps(result))
        self.assertEqual(changed["telecom"], self.read()["telecom"])

    def test_mixed_missing(self):
        before = self.read()
        update = entry("PUT", "Patient/a", edit(before, "555-0164"))
        self.bundle("admin", [update, entry("GET", "Patient/missing")], status=403)
        self.order("outer+", "verify+", "processed+", "explicit+", "rolledBack")
        self.assertEqual(before, self.read())

    def test_batch_is_independent(self):
        before = self.read()
        update = entry("PUT", "Patient/a", edit(before, "555-0165"), etag(before))
        result = self.bundle("nancy", [update, entry("GET", "Patient/b")], "batch")
        self.assertEqual(3, self.trace.count("processing-"))
        self.assertEqual(2, self.trace.count("processed+"))
        self.order("verify+", "committed", "handle.VREAD-", "access.VREAD+", "read.deny+", "finalized-", "outgoing-")
        self.assertEqual(["200", "403"], [e["response"]["status"].split()[0] for e in result["entry"]])
        self.assertNotIn("resource", result["entry"][1])
        self.assertEqual("555-0165", self.read()["telecom"][0]["value"])


    def test_reference_update_denied(self):
        before = self.read("/Observation/a")
        patients = self.read("/Patient")
        entries = self.forward_reference()
        urn = entries[1]["fullUrl"]
        changed = {**before, "subject": {"reference": urn}}
        entries[0] = entry("PUT", "Observation/a", changed, etag(before))
        with deny(f'action == "fhir.update" && resource.resourceType == "Observation" && '
                  f'resource.proposedResource.subject.reference != "{urn}"'):
            self.bundle("admin", entries, status=403)
            self.order("creating.Patient+", "updating.resolved+", "update.deny+", "rolledBack")
        self.assertEqual(before, self.read("/Observation/a"))
        self.assertEqual(patients["entry"], self.read("/Patient")["entry"])

    def test_no_op(self):
        before = self.read()
        self.call("nancy", "/Patient/a", "PUT", before, status=403, **{"If-Match": etag(before)})
        self.order("preupdate+", "update.deny+", "rolledBack")
        actual = self.call("admin", "/Patient/a", "PUT", before, Prefer="return=representation")
        self.order("preupdate+", "update.permit+", "representation+", "read.permit+", "committed")
        self.assertNotIn("verify+", self.trace)
        self.assertEqual(before, actual)
        self.assertEqual(before, self.read())

    def test_post_representation(self):
        created = self.call("admin", "/Observation", "POST", observation("a"), status=201,
                            Prefer="return=representation")
        self.order("creating.resolved+", "created.resolved+", "create.permit+", "access.CREATE+",
                   "representation+", "read.permit+", "beforeCommit+", "committed")
        self.assertEqual(created, self.read("/Observation/" + created["id"]))

    def test_patch_representation(self):
        before = self.read()
        patch = [{"op": "replace", "path": "/telecom/0/value", "value": "555-0156"}]
        actual = self.call("nancy", "/Patient/a", "PATCH", patch, Prefer="return=representation",
                           **{"If-Match": etag(before)})
        self.assertEqual(2, self.trace.count("read.permit+"))
        self.order("prepatch+", "update.permit+", "verify+", "access.PATCH+", "representation+", "committed")
        self.assertEqual("555-0156", actual["telecom"][0]["value"])
        self.assertEqual(actual, self.read())

    def test_storage_mutation(self):
        before = self.read()
        marker = Path("/faults/alter")
        marker.touch()
        try:
            self.call("nancy", "/Patient/a", "PUT", edit(before, "555-0177"), status=409,
                      **{"If-Match": etag(before)})
        finally:
            marker.unlink()
        self.order("update.permit+", "alter+", "verify+", "rolledBack")
        self.assertEqual(before, self.read())

    def test_batch_representation_failure(self):
        before = self.read()
        write = entry("PUT", "Patient/a", edit(before, "555-0178"), etag(before))
        with fault("late-lookup"):
            result = self.bundle("nancy", [write], "batch", Prefer="return=representation")
        self.assertEqual("503", result["entry"][0]["response"]["status"].split()[0])
        self.assertNotIn("resource", result["entry"][0])
        self.order("verify+", "processed+", "representation+", "read.failed+", "rolledBack")
        self.assertEqual(before, self.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
