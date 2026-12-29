import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlencode, urlsplit

from client import fhir
from fixtures import observation
from support import ClinicalTest, temporary_policy
from test_failures import fault
from test_fhir import bundle, entry, matches, next_page


class FhirPages(ClinicalTest):
    def assert_page(self, page, kind, more):
        self.assertEqual(page["type"], kind)
        self.assertNotIn("total", page)
        relations = sorted(link["relation"] for link in page.get("link", []))
        self.assertEqual(relations, ["next", "self"] if more else ["self"])
        return next_page(page)

    def test_independent_sessions_and_query_binding(self):
        paths = ["/Patient?_count=1", "/Observation?_count=1", "/Patient?_count=1"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = list(pool.map(lambda path: self.read(path, self.admin), paths))
            links = [self.assert_page(page, "searchset", True) for page in first]
            self.assertEqual(len(set(links)), 3)
            second = list(pool.map(lambda link: self.read(link, self.admin), links))
        for path, start, end in zip(paths, first, second):
            self.assert_page(end, "searchset", False)
            self.assertEqual(sorted(matches(start) + matches(end)), ["a", "b"])
            self.assertEqual(end["entry"][0]["resource"]["resourceType"], path[1:].split("?")[0])
        params = [parse_qs(urlsplit(link).query) for link in links]
        for field in ("_getpages", "_pageId"):
            mixed = {**params[0], field: params[1][field]}
            self.status(403, fhir(self.admin, "?" + urlencode(mixed, doseq=True)))
        for suffix in ("&_id=a", "&_include=Patient:organization", "&_pageId=extra", "&_getpagesoffset=1"):
            self.status(403, fhir(self.admin, links[0] + suffix))
        self.status(403, fhir(self.admin, links[0].replace("searchset", "history")))
        self.status(403, fhir(self.bob, links[0]))
        self.assertEqual(matches(self.read(links[0], self.admin)), matches(second[0]))

    def test_form_query_and_includes_on_continuation(self):
        extra = self.create(observation("a")).split("/")[-1]
        form = urlencode({"subject": "Patient/a", "_include": "Observation:subject", "_count": 1})
        _, body, _ = self.status(200, fhir(self.admin, "/Observation/_search", "POST", form,
                                           **{"Content-Type": "application/x-www-form-urlencoded"}))
        first = json.loads(body)
        link = self.assert_page(first, "searchset", True)
        second = self.read(link, self.admin)
        self.assert_page(second, "searchset", False)
        self.assertCountEqual(matches(first) + matches(second), ["a", extra])
        for page in (first, second):
            self.assertEqual([item["search"]["mode"] for item in page["entry"]], ["match", "include"])
            patient = page["entry"][1]["resource"]
            self.assertEqual((patient["resourceType"], patient["id"]), ("Patient", "a"))
        together = self.read("/Observation?subject=Patient/a&_include=Observation:subject", self.admin)
        self.assertCountEqual(matches(together), ["a", extra])
        self.assertEqual([item["search"]["mode"] for item in together["entry"]], ["match", "match", "include"])

    def test_native_search_parameters_and_chunked_form(self):
        self.assertCountEqual(matches(self.read("/Patient?_id=a,b", self.admin)), ["a", "b"])
        self.assertEqual(matches(self.read("/Patient?active=true&active=false", self.admin)), [])
        identifier = "identifier=urn:healthcare:b%7Cmedical-B"
        self.assertEqual(matches(self.read("/Patient?" + identifier, self.bob)), ["b"])
        for expected, data in [(200, identifier), (413, "family=" + "a" * 4090)]:
            chunks = iter([data[:12].encode(), data[12:].encode()])
            _, body, _ = self.status(expected, fhir(self.bob, "/Patient/_search", "POST", chunks,
                                                    **{"Content-Type": "application/x-www-form-urlencoded"}))
            if expected == 200:
                self.assertEqual(matches(json.loads(body)), ["b"])

    def test_authorize_reverse_includes_per_page(self):
        first = self.read("/Patient?_revinclude=Observation:subject&_count=1", self.bob)
        second = self.read(self.assert_page(first, "searchset", True), self.bob)
        self.assert_page(second, "searchset", False)
        self.assertCountEqual(matches(first) + matches(second), ["a", "b"])
        for page in (first, second):
            included = [item["resource"] for item in page["entry"] if item["search"]["mode"] == "include"]
            expected = [("Observation", "b")] if matches(page) == ["b"] else []
            self.assertEqual([(row["resourceType"], row["id"]) for row in included], expected)

    def test_only_visible_matches_drive_includes_and_next(self):
        page = self.read("/Observation?_include=Observation:subject&_count=1", self.bob)
        self.assert_page(page, "searchset", False)
        self.assertEqual(matches(page), ["b"])
        # Bob can read both patients, but only Observation/b may contribute an include.
        self.assertEqual([item["resource"]["id"] for item in page["entry"]], ["b", "b"])
        page = self.read("/Patient?_include=Patient:organization&_count=1", self.nancy)
        self.assert_page(page, "searchset", False)
        self.assertEqual([item["resource"]["id"] for item in page["entry"]], ["a"])

    def test_continuation_rechecks_search_permission(self):
        link = next_page(self.read("/Patient?_count=1", self.bob))
        rule = '''policy "Temporarily suspend search"
                  deny action == "fhir.search"; resource.resourceType == "Patient";'''
        with temporary_policy("pages", rule):
            self.wait_status(403, self.bob, "/Patient")
            self.status(403, fhir(self.bob, link))
            self.status(200, fhir(self.bob, "/Patient/a"))
        self.wait_status(200, self.bob, link)

    def test_continuation_rechecks_included_resource(self):
        self.create(observation("a"))
        page = self.read("/Observation?subject=Patient/a&_include=Observation:subject&_count=1", self.nancy)
        link = self.assert_page(page, "searchset", True)
        self.assertEqual([item["search"]["mode"] for item in page["entry"]], ["match", "include"])
        rule = '''policy "Temporarily deny reading Patients"
                  deny action == "fhir.read"; resource.resourceType == "Patient";'''
        with temporary_policy("pages", rule):
            self.wait_status(403, self.nancy, "/Patient/a")
            second = self.read(link, self.nancy)
            self.assert_page(second, "searchset", False)
            self.assertEqual([item["search"]["mode"] for item in second["entry"]], ["match"])
            self.assertNotEqual(matches(page), matches(second))
        self.wait_status(200, self.nancy, "/Patient/a")
        restored = self.read(link, self.nancy)
        self.assertEqual([item["search"]["mode"] for item in restored["entry"]], ["match", "include"])

    def test_continuation_reruns_filters_after_edit(self):
        first = self.read("/Patient?active=true&_count=1", self.admin)
        link = self.assert_page(first, "searchset", True)
        other, = {"a", "b"} - set(matches(first))
        with self.change("/Patient/" + other, lambda row: row.update(active=False)):
            page = self.read(link, self.admin)
            self.assert_page(page, "searchset", False)
            self.assertNotIn("entry", page)
        self.assertEqual(matches(self.read(link, self.admin)), [other])

    def test_history_pages_and_skipped_versions(self):
        path = self.create(observation("a"))
        self.update(path, observation("b"))
        self.update(path, observation("a"))
        first = self.read(path + "/_history?_count=1", self.nancy)
        second = self.read(self.assert_page(first, "history", True), self.nancy)
        self.assert_page(second, "history", False)
        versions = []
        for page in (first, second):
            item, = page["entry"]
            versions.append(item["resource"]["meta"]["versionId"])
            self.assertIn("method", item["request"])
            self.assertIn("status", item["response"])
        self.assertEqual(versions, ["3", "1"])
        denied = self.read(path + "/_history?_count=1", self.bob)
        self.assert_page(denied, "history", False)
        self.assertNotIn("entry", denied)

    def test_system_and_type_history_continuations(self):
        for path, user in [("/_history", self.admin), ("/Patient/_history", self.bob)]:
            first = self.read(path + "?_count=1", user)
            link = self.assert_page(first, "history", True)
            self.status(403, fhir(self.nancy, link))
            second = self.read(link, user)
            self.assertNotIn("total", second)
            self.assertEqual(second["type"], "history")
            versions = []
            for page in (first, second):
                item, = page["entry"]
                row = item["resource"]
                versions.append((row["resourceType"], row["id"], row["meta"]["versionId"]))
            self.assertNotEqual(*versions)

    def test_dependency_failure_during_selection(self):
        link = next_page(self.read("/Patient?_count=1", self.bob))
        for mode, user, path in [("filter", self.bob, "/Patient?_count=1"),
                                 ("filter", self.nancy, "/Observation?_id=a&_include=Observation:subject"),
                                 ("filter", self.nancy, "/Patient/a/_history?_count=1"),
                                 ("sapl", self.bob, link)]:
            with self.subTest(path=path), fault(mode):
                _, data, _ = self.status(503, fhir(user, path))
                self.assertEqual(json.loads(data)["resourceType"], "OperationOutcome")
                self.assertNotIn(b'"entry"', data)
        self.assertEqual(len(matches(self.read(link, self.bob))), 1)

    def test_limits_and_unsupported_queries(self):
        for query in ("_count=0", "_count=101", "_count=1&_count=2", "_total=accurate", "_offset=1",
                      "_include=Observation:subject", "_include=Patient:name", "_revinclude=*",
                      "_include:iterate=Patient:organization", "family=", "family=" + "a" * 4090):
            with self.subTest(query=query[:50]):
                self.assertIn(fhir(self.admin, "/Patient?" + query)[0], (400, 403))
        self.status(400, fhir(self.admin, "/Patient/_history?_id=a"))
        self.status(413, fhir(self.admin, "/Patient/_search", "POST", "family=" + "a" * 4090,
                              **{"Content-Type": "application/x-www-form-urlencoded"}))
        self.status(415, fhir(self.admin, "/Patient/_search", "POST", {}))

    def test_collection_gets_in_bundles(self):
        entries = [entry("GET", "Patient?_count=1"), entry("GET", "Observation?_include=Observation:subject"),
                   entry("GET", "Patient/b/_history")]
        for kind in ("batch", "transaction"):
            _, data, _ = self.status(200, bundle(self.bob, entries, kind))
            first, included, history = [item["resource"] for item in json.loads(data)["entry"]]
            second = self.read(self.assert_page(first, "searchset", True), self.bob)
            self.assertCountEqual(matches(first) + matches(second), ["a", "b"])
            self.assertEqual([item["resource"]["id"] for item in included["entry"]], ["b", "b"])
            self.assertTrue(history["entry"])
            self.assertTrue(all(item["resource"]["id"] == "b" for item in history["entry"]))
