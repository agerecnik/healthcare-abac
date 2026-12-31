from concurrent.futures import ThreadPoolExecutor
import json

from client import fhir, dicomweb
from fhir_helpers import bundle, entry, statuses
from fixtures import dicom
from images import store, target, files, study_number
from support import ClinicalTest, fault


class Failures(ClinicalTest):
    def test_stow_dependency_failure_is_per_part(self):
        number = study_number()
        first = dicom(number, "A", "MR")
        second = dicom(number, "A", "MR", instance=2)
        with fault("store-second"):
            result = self.status(202, store(self.alice, [first, second]))
        report = json.loads(result[1])
        self.assertEqual(len(report["00081199"]["Value"]), 1)
        self.assertEqual(report["00081198"]["Value"][0]["00081197"]["Value"], [0x0110])
        self.assertEqual(files(dicomweb(self.alice, target(number))), [first])

    def test_capacity_for_orthanc_callbacks(self):
        with fault("concurrency"), ThreadPoolExecutor(max_workers=36) as pool:
            statuses = list(pool.map(lambda _: dicomweb(self.alice, target(2))[0], range(36)))
        self.assertEqual(set(statuses), {200, 503})
        self.assertGreaterEqual(statuses.count(200), 12)
        self.status(200, dicomweb(self.alice, target(2)))

    def test_strict_decisions(self):
        for mode in ("duplicate", "sapl-media", "wrong-media", "oversize"):
            with self.subTest(mode=mode), fault(mode):
                self.status(503, fhir(self.visitor, "/Patient/a"))
                self.status(503, dicomweb(self.visitor, target(2)))

    def test_inconsistent_reader_results(self):
        for mode in ("wrong-patient", "duplicate-patient"):
            with self.subTest(mode=mode), fault(mode):
                self.status(503, fhir(self.alice, "/Observation/a"))
                self.status(503, fhir(self.alice, "/Observation"))
                self.status(503, dicomweb(self.alice, target(2)))
        with fault("missing-identity"):
            self.status(503, dicomweb(self.alice, target(2)))
            self.status(503, dicomweb(self.alice, "/studies"))

    def test_late_lookup_failure_rolls_back(self):
        path = "/Patient/a"
        original = self.read(path)
        entries = [entry("PUT", path[1:], {**original, "active": False}), entry("GET", "Observation/a")]
        with fault("late-lookup"):
            self.status(503, bundle(self.alice, entries))
        self.assertEqual(self.read(path), original)

    def test_no_disclosure_or_write(self):
        path = "/Patient/a"
        original = self.read(path)
        edited = {**original, "active": False}
        for mode in ("abac", "sapl", "fhir", "malformed", "wrong-id", "advice", "obligations",
                     "resource", "indeterminate", "timeout"):
            with self.subTest(mode=mode):
                number = study_number()
                with fault(mode), ThreadPoolExecutor(max_workers=4) as pool:
                    read = pool.submit(fhir, self.alice, path)
                    write = pool.submit(fhir, self.alice, path, "PUT", edited)
                    retrieve = pool.submit(dicomweb, self.alice, target(2))
                    upload = pool.submit(store, self.alice, [dicom(number, "A", "MR")])
                    for operation in (read, write, retrieve):
                        result = operation.result()
                        self.status(503, result)
                        self.assertNotIn(b"DICM", result[1])
                    status, data, _ = upload.result()
                    self.assertEqual(status, 503)
                    report = json.loads(data)
                    self.assertNotIn("00081199", report)
                    self.assertEqual(report["00081198"]["Value"][0]["00081197"]["Value"], [0x0110])
                self.assertEqual(self.read(path), original)
                self.status(403, dicomweb(self.inspector, target(number, 1, 1)))

    def test_required_reader(self):
        with fault("dicom"):
            self.status(503, dicomweb(self.alice, target(2)))
        with fault("teams"):
            self.status(200, fhir(self.alice, "/Patient/a"))
            self.status(503, fhir(self.nancy, "/Patient/a"))
            self.status(503, fhir(self.alice, "/Observation"))
            self.status(200, fhir(self.admin, "/Patient/a"))

    def test_failed_attribute_invalidates_decision(self):
        for mode in ("failed-lookup-deny", "failed-lookup-permit"):
            for path in ("/Patient/a", "/Observation"):
                with self.subTest(mode=mode, path=path), fault(mode):
                    result = self.status(503, fhir(self.nancy, path))
                    self.assertNotIn(b'"entry"', result[1])
        self.status(200, fhir(self.nancy, "/Patient/a"))

    def test_reader_timeout_is_an_evaluation_failure(self):
        for mode, caller, path in [("slow-practitioner", self.nancy, "/Patient/a"),
                                   ("slow-chain", self.alice, "/Observation/a")]:
            with self.subTest(mode=mode), fault(mode):
                self.status(503, fhir(caller, path))

    def test_filter_failure_aborts_entire_query(self):
        for send, path in [(fhir, "/Patient"), (dicomweb, "/studies")]:
            with fault("filter"):
                status, data, _ = send(self.bob, path)
                self.assertEqual(status, 503)
                for marker in (b"entry", b"Synthetic", b"0020000D"):
                    self.assertNotIn(marker, data)

    def test_batch_is_independent(self):
        with fault("teams"):
            result = bundle(self.alice, [entry("GET", "Observation/a"), entry("GET", "Patient/a")], "batch")
            self.status(200, result)
            rows = json.loads(result[1])["entry"]
            self.assertEqual(statuses(rows), ["503", "200"])
            self.assertNotIn("resource", rows[0])
