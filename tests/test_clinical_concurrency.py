import copy
import http.client
import json
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.parse import urlsplit

from client import FHIR, fhir
from fhir_helpers import bundle, entry, etag, remove_team_member, statuses
from support import ClinicalTest, fault, hold_decisions


class ClinicalConcurrency(ClinicalTest):
    def assert_overflow(self, requests):
        # The last admission fails while all other requests are still blocked.
        done, pending = wait(requests, timeout=5, return_when=FIRST_COMPLETED)
        self.assertEqual(len(done), 1)
        _, data, _ = self.status(503, done.pop().result())
        self.assertEqual(json.loads(data)["resourceType"], "OperationOutcome")
        return pending

    def test_four_reads_leave_capacity_for_writers(self):
        patient = self.read("/Patient/a")
        team = self.read("/CareTeam/a")
        changed = copy.deepcopy(team)
        remove_team_member("nancy")(changed)
        self.addCleanup(self.update, "/CareTeam/a", team)
        with ThreadPoolExecutor(13) as pool:
            with hold_decisions("fhir.read", 4) as arrived:
                reads = [pool.submit(fhir, user, path) for user, path in [
                    (self.nancy, "/Patient/a"), (self.nancy, "/Patient/b"),
                    (self.bob, "/Patient/b"), (self.admin, "/Patient/a/_history/" + patient["meta"]["versionId"])]]
                arrived()
                self.status(503, fhir(self.admin, "/Patient/a"))
                writes = self.assert_overflow([
                    pool.submit(fhir, self.admin, "/CareTeam/a", "PUT", changed, **{"If-Match": etag(team)})
                    for _ in range(9)])
            for future, expected in zip(reads, ["a", None, "b", "a"]):
                _, data, _ = self.status(200 if expected else 403, future.result())
                if expected:
                    self.assertEqual(json.loads(data)["id"], expected)
            self.assertCountEqual([future.result()[0] for future in writes], [200] + [412] * 7)
        stored = self.read("/CareTeam/a")
        self.assertEqual(stored["participant"], changed["participant"])
        self.assertEqual(int(stored["meta"]["versionId"]), int(team["meta"]["versionId"]) + 1)
        self.status(403, fhir(self.nancy, "/Patient/a"))

    def test_read_only_bundles_exclude_reads(self):
        items = [entry("GET", "Patient/a"), entry("GET", "Patient/b")]
        for kind in ("batch", "transaction"):
            with self.subTest(kind=kind), ThreadPoolExecutor(6) as pool:
                with hold_decisions("fhir.bundle", 1) as arrived:
                    result = pool.submit(bundle, self.admin, items, kind)
                    arrived()
                    reads = self.assert_overflow([pool.submit(fhir, self.nancy, "/Patient/a") for _ in range(5)])
                rows = json.loads(self.status(200, result.result())[1])["entry"]
                self.assertEqual(statuses(rows), ["200", "200"])
                for read in reads:
                    self.status(200, read.result())

    def test_interrupted_bundle_releases_its_slot(self):
        items = [entry("GET", "Patient/a"), entry("GET", "Patient/b")]
        with ThreadPoolExecutor(10) as pool:
            with hold_decisions("fhir.read", 1) as arrived:
                reader = pool.submit(self.read, "/Patient/a", self.nancy)
                arrived()
                interrupted = pool.submit(bundle, self.admin, items, "batch", **{"X-Interrupt-Wait": "true"})
                _, data, _ = self.status(503, interrupted.result(timeout=6))
                self.assertEqual(json.loads(data)["resourceType"], "OperationOutcome")
                batches = self.assert_overflow([pool.submit(bundle, self.admin, items, "batch") for _ in range(9)])
            self.assertEqual(reader.result()["id"], "a")
            for batch in batches:
                _, data, _ = self.status(200, batch.result())
                self.assertEqual(statuses(json.loads(data)["entry"]), ["200", "200"])

    def test_read_capacity_recovers_after_failure_and_disconnect(self):
        with fault("teams"):
            self.status(503, fhir(self.nancy, "/Patient/a"))
        connection = http.client.HTTPConnection(urlsplit(FHIR).netloc, timeout=5)
        with hold_decisions("fhir.read", 1) as arrived:
            try:
                connection.request("GET", "/fhir/Patient/a", headers={"Authorization": "Bearer " + self.nancy})
                arrived()
            finally:
                connection.close()
        # A completed exclusive request confirms the disconnected reader has left the lock.
        self.status(200, bundle(self.admin, [entry("GET", "Patient/a")], "batch"))
        with ThreadPoolExecutor(4) as pool:
            with hold_decisions("fhir.meta", 4) as arrived:
                reads = [pool.submit(self.read, "/Patient/a/$meta", self.nancy) for _ in range(4)]
                arrived()
            for read in reads:
                self.assertEqual(read.result()["resourceType"], "Parameters")
