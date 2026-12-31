import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from client import fhir
from fhir_helpers import matches, next_page
from fixtures import observation
from support import ClinicalTest, hold_decisions


class ConcurrentPages(ClinicalTest):
    def replay(self, first, owner, other, *, more=False):
        link = next_page(first)
        self.assertIsNotNone(link)
        with ThreadPoolExecutor(2) as pool:
            # Both queries have run when selection asks to read its first candidate.
            with hold_decisions("fhir.read", 2) as arrived:
                pending = [pool.submit(self.read, link, owner) for _ in range(2)]
                arrived()
                _, body, _ = self.status(403, fhir(other, link))
                self.assertEqual(json.loads(body)["resourceType"], "OperationOutcome")
            pages = [future.result() for future in pending]
        pages.append(self.read(link, owner))
        for page in pages:
            self.assertEqual(page["type"], first["type"])
            self.assertNotIn("total", page)
            if more:
                self.assertIsNotNone(next_page(page))
            else:
                self.assertIsNone(next_page(page))
        return pages

    def assert_search(self, page, expected):
        self.assertEqual(page["type"], "searchset")
        self.assertNotIn("total", page)
        rows = [(item["search"]["mode"], item["resource"]) for item in page["entry"]]
        self.assertEqual(rows, expected)

    def test_get_and_form_search_isolate_callers_and_includes(self):
        query = urlencode({"status": "final", "_include": "Observation:subject"})
        with ThreadPoolExecutor(2) as pool:
            with hold_decisions("fhir.read", 2) as arrived:
                get = pool.submit(self.read, "/Observation?" + query, self.nancy)
                post = pool.submit(fhir, self.bob, "/Observation/_search", "POST", query,
                                   **{"Content-Type": "application/x-www-form-urlencoded"})
                arrived()
            _, body, _ = self.status(200, post.result())
            for page, patient in [(get.result(), "a"), (json.loads(body), "b")]:
                self.assertIsNone(next_page(page))
                self.assert_search(page, [("match", self.read("/Observation/" + patient, self.admin)),
                                          ("include", self.read("/Patient/" + patient, self.admin))])

    def test_same_search_link_preserves_includes_and_reverse_includes(self):
        patients = {i: self.read("/Patient/" + i, self.admin) for i in "ab"}
        observations = {i: self.read("/Observation/" + i, self.admin) for i in "ab"}
        forward = {i: [("match", observations[i]), ("include", patients[i])] for i in "ab"}
        reverse = {"a": [("match", patients["a"])],
                   "b": [("match", patients["b"]), ("include", observations["b"])]}
        for owner, path, expected in [
            (self.admin, "/Observation?status=final&_include=Observation:subject", forward),
            (self.bob, "/Patient?active=true&_revinclude=Observation:subject", reverse),
        ]:
            with self.subTest(path=path):
                first = self.read(path + "&_count=1", owner)
                initial, = matches(first)
                remaining, = set(expected) - {initial}
                self.assert_search(first, expected[initial])
                for page in self.replay(first, owner, self.nancy):
                    self.assert_search(page, expected[remaining])

    def test_same_history_link_skips_hidden_version(self):
        path = self.create(observation("a"))
        original = self.read(path, self.nancy)
        self.update(path, observation("b"))
        self.update(path, observation("a"))
        first = self.read(path + "/_history?_count=1", self.nancy)
        self.assertEqual(first["type"], "history")
        self.assertEqual([row["resource"]["meta"]["versionId"] for row in first["entry"]], ["3"])
        for page in self.replay(first, self.nancy, self.bob):
            self.assertEqual([row["resource"] for row in page["entry"]], [original])

    def test_replayed_history_pages_have_independent_next_links(self):
        history = self.read("/_history?_count=3", self.admin)
        expected = [entry["resource"] for entry in history["entry"]]
        self.assertEqual(len(expected), 3)
        first = self.read("/_history?_count=1", self.admin)
        self.assertEqual(first["type"], "history")
        self.assertEqual([row["resource"] for row in first["entry"]], expected[:1])
        links = set()
        for page in self.replay(first, self.admin, self.nancy, more=True):
            self.assertEqual([row["resource"] for row in page["entry"]], [expected[1]])
            link = next_page(page)
            self.assertNotIn(link, links)
            links.add(link)
            third = self.read(link, self.admin)
            self.assertEqual(third["type"], "history")
            self.assertNotIn("total", third)
            self.assertEqual([row["resource"] for row in third["entry"]], [expected[2]])
