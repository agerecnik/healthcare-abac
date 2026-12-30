import json
import uuid
from pathlib import Path

from client import fhir
from fhir_helpers import bundle, entry, etag, matches, next_page, patch_entry, statuses
from fixtures import observation, reference
from support import ClinicalTest, fault, temporary_policy


class NativeBundles(ClinicalTest):
    def execute(self, user, entries, kind="transaction", **headers):
        _, data, _ = self.status(200, bundle(user, entries, kind, **headers))
        result = json.loads(data)
        self.assertEqual(result["type"], kind + "-response")
        self.assertEqual(len(result["entry"]), len(entries))
        return result["entry"]

    def retry_batch_entry(self, user, item):
        marker = Path("/faults/batch-retry")
        marker.touch()
        try:
            row, = self.execute(user, [item], "batch")
            self.assertFalse(marker.exists(), "HAPI did not reach the simulated storage failure")
            return row
        finally:
            marker.unlink(missing_ok=True)

    def test_batch_retry_preserves_original_condition(self):
        path = "/Patient/a"
        cases = [(self.nancy, None, "403"), (self.nancy, 'W/"0"', "403"), (self.admin, 'W/"0"', "412")]
        for index, (user, match, status) in enumerate(cases):
            with self.subTest(match=match, status=status):
                original = self.read(path)
                edit = [{"op": "replace", "path": "/telecom/0/value", "value": f"555-019{index}"}]
                result = self.retry_batch_entry(user, patch_entry(path[1:], edit, match))
                self.assertEqual((statuses([result]), self.read(path)), ([status], original))
                self.assertNotIn("resource", result)

    def test_batch_retry_applies_matching_write_once(self):
        path = "/Patient/a"
        before = self.read(path)
        self.addCleanup(self.update, path, before)
        changed = {**before, "active": False}
        result = self.retry_batch_entry(self.admin, entry("PUT", path[1:], changed, etag(before)))
        self.assertEqual(statuses([result]), ["200"])
        stored = self.read(path)
        self.assertFalse(stored["active"])
        self.assertEqual(int(stored["meta"]["versionId"]), int(before["meta"]["versionId"]) + 1)
        self.assertEqual(result["response"]["etag"], etag(stored))

    def test_page_lookups_are_isolated_between_batch_entries(self):
        self.create(observation("a"))
        search = entry("GET", "Observation?subject=Patient/a")
        # Two matches share one patientExists lookup. Each later entry must look up the patient again.
        with fault("late-lookup"):
            rows = self.execute(self.nancy, [search, search, entry("GET", "Observation/a")], "batch")
        self.assertEqual(statuses(rows), ["200", "503", "503"])
        self.assertEqual(len(matches(rows[0]["resource"])), 2)
        for row in rows[1:]:
            self.assertNotIn("resource", row)

    def test_batch_reads_are_independent(self):
        path = "/Patient/a"
        resource = self.read(path)
        vread = entry("GET", "Patient/a/_history/" + resource["meta"]["versionId"])
        read = entry("GET", "Patient/a")
        meta = entry("GET", "Patient/a/$meta")
        rule = '''policy "Deny patient history and metadata"
                  deny action in ["fhir.history", "fhir.meta"]; resource.resourceType == "Patient";'''
        with temporary_policy("entries", rule):
            self.wait_status(403, self.nancy, path + "/$meta")
            rows = self.execute(self.nancy, [read, vread, meta, read, entry("GET", "Patient/b")], "batch")
            self.assertEqual(statuses(rows), ["200", "403", "403", "200", "403"])
            for index in (0, 3):
                self.assertEqual(rows[index]["resource"], resource)
            for index in (1, 2, 4):
                self.assertNotIn("resource", rows[index])
            self.status(403, bundle(self.nancy, [read, vread]))
        self.wait_status(200, self.nancy, path + "/$meta")
        for kind in ("batch", "transaction"):
            rows = self.execute(self.nancy, [read, meta, vread], kind)
            self.assertEqual(rows[1]["resource"]["resourceType"], "Parameters")
            self.assertEqual(rows[2]["resource"], resource)

    def test_mixed_reads_see_uncommitted_version(self):
        path = self.create(observation("a"))
        before = self.read(path)
        url = path[1:]
        resource = {**before, "status": "corrected", "subject": reference("Patient/b")}
        query = "Observation?_id=" + before["id"] + "&subject=Patient/b&_include=Observation:subject"
        items = [entry("GET", url), entry("PUT", url, resource, etag(before)), entry("GET", query),
                 entry("GET", url + "/_history"), entry("GET", url + "/_history/1"),
                 entry("GET", url + "/$meta"), entry("GET", "Patient?_id=b&_revinclude=Observation:subject"),
                 entry("GET", "Observation/_history?_count=1"), entry("GET", "_history?_count=1")]
        rows = self.execute(self.admin, items)
        self.assertEqual(statuses(rows), ["200"] * len(items))
        stored = self.read(path)
        self.assertEqual(stored["subject"], reference("Patient/b"))
        self.assertEqual(rows[0]["resource"], stored)
        self.assertNotIn("resource", rows[1])
        search = rows[2]["resource"]
        self.assertEqual(matches(search), [before["id"]])
        self.assertEqual(search["entry"][0]["resource"], stored)
        self.assertEqual(search["entry"][1]["resource"], self.read("/Patient/b"))
        self.assertEqual([i["resource"] for i in rows[3]["resource"]["entry"]], [stored, before])
        self.assertEqual(rows[4]["resource"], before)
        self.assertEqual(rows[5]["resource"], self.read(path + "/$meta", self.admin))
        self.assertIn(stored, [i["resource"] for i in rows[6]["resource"]["entry"]])
        for history in rows[7:]:
            self.assertEqual(history["resource"]["entry"][0]["resource"], stored)

    def test_mixed_search_sees_new_resources_of_same_type(self):
        creates = [entry("POST", "Observation", {**observation("a"), "status": status})
                   for status in ("registered", "amended")]
        search = entry("GET", "Observation?status=registered,amended")
        rows = self.execute(self.admin, [creates[0], search, creates[1]], Prefer="return=representation")
        self.assertEqual(statuses(rows), ["201", "200", "201"])
        first, second = [rows[i]["resource"] for i in (0, 2)]
        for resource in (first, second):
            path = "/Observation/" + resource["id"]
            self.addCleanup(self.delete, path)
            self.assertEqual(self.read(path), resource)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual((first["status"], second["status"]), ("registered", "amended"))
        self.assertCountEqual(matches(rows[1]["resource"]), [first["id"], second["id"]])

    def test_mixed_collection_failures_roll_back(self):
        before = self.read("/Patient/a")
        write = entry("PUT", "Patient/a", {**before, "active": False}, etag(before))
        for url in ("Patient?_count=1", "Patient/a/_history"):
            with self.subTest(url=url), fault("filter"):
                self.status(503, bundle(self.admin, [write, entry("GET", url)]))
            self.assertEqual(self.read("/Patient/a"), before)
        self.status(403, bundle(self.alice, [write, entry("GET", "_history")]))
        self.assertEqual(self.read("/Patient/a"), before)

    def test_mixed_search_and_history_paging(self):
        before = self.read("/Patient/a")
        self.addCleanup(self.update, "/Patient/a", before)
        write = entry("PUT", "Patient/a", {**before, "active": False})
        rows = self.execute(self.admin, [write, entry("GET", "Patient?_count=1"),
                                         entry("GET", "Patient/a/_history?_count=1")])
        search, history = [row["resource"] for row in rows[1:]]
        self.assertCountEqual(matches(search) + matches(self.read(next_page(search), self.admin)), ["a", "b"])
        self.assertEqual(history["entry"][0]["resource"], self.read("/Patient/a"))
        self.assertEqual(self.read(next_page(history), self.admin)["entry"][0]["resource"], before)

    def test_no_create_on_update_and_no_conditional_fallback(self):
        missing = "Patient/missing"
        change = patch_entry(missing, [{"op": "add", "path": "/active", "value": True}])
        requests = [entry("PUT", missing, {"resourceType": "Patient", "id": "missing"}), change]
        for item in requests:
            self.status(403, bundle(self.admin, [item]))
        requests += [entry("GET", "Patient/a/$everything"), entry("DELETE", "Patient?active=true"),
                     entry("PUT", "Patient/a", {"resourceType": "Patient", "id": "b"}),
                     entry("GET", "Patient/a")]
        before = self.read("/Patient/a")
        rows = self.execute(self.admin, requests, "batch")
        self.assertEqual(statuses(rows)[:2], ["403", "403"])
        for row in rows[:-1]:
            self.assertIn(row["response"]["status"].split()[0], ("400", "403"))
            self.assertNotIn("resource", row)
        self.assertEqual(rows[-1]["resource"], before)
        self.assertEqual(self.read("/Patient/a"), before)
        self.assertEqual(matches(self.read("/Patient?_id=missing", self.admin)), [])

    def test_batch_versions_and_effective_patch_changes(self):
        path = "/Patient/a"
        before = self.read(path)
        self.addCleanup(self.update, path, before)
        phone = [{"op": "replace", "path": "/telecom/0/value", "value": "555-0173"}]
        edit = patch_entry(path[1:], phone, etag(before))
        stale = patch_entry(path[1:], phone, 'W/"0"')
        self.status(403, bundle(self.nancy, [stale]))
        self.status(412, bundle(self.admin, [stale]))
        self.assertEqual(self.read(path), before)
        forbidden = patch_entry(path[1:], phone + [{"op": "remove", "path": "/active"}], etag(before))
        rows = self.execute(self.nancy, [forbidden, edit, edit, entry("GET", path[1:])], "batch")
        self.assertEqual(statuses(rows), ["403", "200", "403", "200"])
        stored = self.read(path)
        self.assertEqual(rows[3]["resource"], stored)
        self.assertEqual(stored["telecom"][0]["value"], "555-0173")
        self.assertTrue(stored["active"])
        self.assertEqual(int(stored["meta"]["versionId"]), int(before["meta"]["versionId"]) + 1)

    def test_malformed_entries_and_unsupported_queries(self):
        missing = {"request": {"method": "POST"}, "resource": {"resourceType": "Patient"}}
        invalid = [missing, entry("GET", "Patient?foo"), entry("GET", "Patient?_summary=count"),
                   entry("GET", "Patient/a/_history?_id=a"), entry("GET", "Patient/a/$meta?foo=1")]
        for item in invalid:
            with self.subTest(item=item):
                self.status(400, bundle(self.admin, [item]))
        read = entry("GET", "Patient/a")
        rows = self.execute(self.admin, [*invalid, read], "batch")
        self.assertEqual(statuses(rows), ["400"] * len(invalid) + ["200"])
        self.assertEqual(rows[-1]["resource"], self.read("/Patient/a"))
        self.status(400, bundle(self.admin, [read] * 51))
        self.status(400, bundle(self.admin, [read], "batch", **{"X-Transaction-Semantics": "retryCount=1"}))

    def test_storage_verification_and_noop(self):
        path = self.create({"resourceType": "Patient", "active": True,
                            "meta": {"tag": [{"system": "urn:test", "code": "demo"}]}})
        before = self.read(path)
        replacement = {"resourceType": "Patient", "id": before["id"], "active": False}
        item = entry("PUT", path[1:], replacement)
        self.status(409, bundle(self.admin, [item]))
        rows = self.execute(self.admin, [item, entry("PUT", path[1:], before)], "batch",
                            Prefer="return=representation")
        self.assertEqual(statuses(rows), ["409", "200"])
        self.assertEqual(rows[1]["resource"], before)
        self.assertEqual(self.read(path), before)

    def test_native_create_patch_and_delete(self):
        created, = self.execute(self.admin, [entry("POST", "Observation", observation("a"))],
                                Prefer="return=representation")
        self.assertEqual(statuses([created]), ["201"])
        path = "/Observation/" + created["resource"]["id"]
        before = self.read(path)
        self.assertEqual(created["resource"], before)
        self.assertEqual(created["response"]["etag"], etag(before))
        change = patch_entry(path[1:], [{"op": "replace", "path": "/status", "value": "corrected"}],
                             created["response"]["etag"])
        row, = self.execute(self.admin, [change], "batch", Prefer="return=representation")
        after = self.read(path)
        self.assertEqual(row["resource"], after)
        self.assertEqual(row["response"]["etag"], etag(after))
        self.assertEqual(after["status"], "corrected")
        self.status(412, bundle(self.admin, [entry("DELETE", path[1:], match=etag(before))]))
        self.assertEqual(self.read(path), after)
        delete = entry("DELETE", path[1:], match=etag(after))
        self.status(403, bundle(self.admin, [delete, entry("GET", path[1:])]))
        self.assertEqual(self.read(path), after)
        rows = self.execute(self.admin, [delete, entry("GET", path[1:])], "batch", Prefer="return=representation")
        self.assertEqual(statuses(rows), ["204", "403"])
        self.assertTrue(all("resource" not in item for item in rows))
        self.status(403, fhir(self.admin, path))
        self.status(403, bundle(self.admin, [entry("PUT", path[1:], before)]))
        self.assertNotIn("entry", self.read(path + "/_history", self.admin))

    def test_batch_validation_and_authorization_fail_independently(self):
        invalid = observation("a")
        del invalid["code"]
        forbidden = patch_entry("Patient/b", [{"op": "test", "path": "/active", "value": False}])
        rows = self.execute(self.nancy, [entry("POST", "Observation", invalid), forbidden,
                                        entry("GET", "Patient/a")], "batch")
        self.assertEqual(statuses(rows), ["422", "403", "200"])
        self.assertEqual(rows[2]["resource"], self.read("/Patient/a"))
        self.assertEqual(matches(self.read("/Observation?subject=Patient/a", self.admin)), ["a"])

    def test_representation_failure_rolls_back_only_affected_writes(self):
        before = self.read("/Patient/a")
        edit = entry("PUT", "Patient/a", {**before, "telecom": [{"system": "phone", "value": "555-0178"}]},
                     etag(before))
        with fault("late-lookup"):
            self.status(503, bundle(self.nancy, [edit], Prefer="return=representation"))
        self.assertEqual(self.read("/Patient/a"), before)
        with fault("late-lookup"):
            rows = self.execute(self.nancy, [edit, entry("GET", "Patient?_id=missing")], "batch",
                                Prefer="return=representation")
            self.assertEqual(statuses(rows), ["503", "200"])
            self.assertNotIn("resource", rows[0])
            self.assertNotIn("entry", rows[1]["resource"])
        self.assertEqual(self.read("/Patient/a"), before)

    def test_representations_have_separate_permissions(self):
        before = self.read("/Patient/a")
        other = self.read("/Patient/b")
        self.addCleanup(self.update, "/Patient/a", before)
        self.addCleanup(self.update, "/Patient/b", other)
        items = [entry("PUT", "Patient/a", {**before, "active": False}),
                 entry("PUT", "Patient/b", {**other, "active": False})]
        rule = '''policy "Hide one patient" deny action == "fhir.read";
                  resource.resourceType == "Patient"; resource.resourceId == "a";'''
        with temporary_policy("entries", rule):
            self.wait_status(403, self.admin, "/Patient/a")
            rows = self.execute(self.admin, items, Prefer="return=representation")
            self.assertEqual(statuses(rows), ["200", "200"])
            self.assertNotIn("resource", rows[0])
        self.wait_status(200, self.admin, "/Patient/a")
        self.assertFalse(self.read("/Patient/a")["active"])
        self.assertEqual(rows[1]["resource"], self.read("/Patient/b"))

    def test_resolved_reference_denial_rolls_back_create_and_update(self):
        urn = "urn:uuid:" + str(uuid.uuid4())
        patient = {**entry("POST", "Patient", {"resourceType": "Patient", "active": True}), "fullUrl": urn}
        before = self.read("/Observation/a")
        patients = self.read("/Patient")["entry"]
        observations = self.read("/Observation")["entry"]
        rule = f'''policy "Deny the resolved target" deny resource.resourceType == "Observation";
                   action == "fhir.meta" || (action in ["fhir.create", "fhir.update"] &&
                   resource.proposedResource.subject.reference != "{urn}");'''
        with temporary_policy("entries", rule):
            self.wait_status(403, self.admin, "/Observation/a/$meta")
            for method, url, resource in [("POST", "Observation", observation("a")), ("PUT", "Observation/a", before)]:
                change = entry(method, url, {**resource, "subject": reference(urn)})
                self.status(403, bundle(self.admin, [change, patient]))
                self.assertEqual(self.read("/Observation/a"), before)
                self.assertEqual(self.read("/Patient")["entry"], patients)
                self.assertEqual(self.read("/Observation")["entry"], observations)
        self.wait_status(200, self.admin, "/Observation/a/$meta")
