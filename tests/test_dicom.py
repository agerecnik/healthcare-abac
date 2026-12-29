from concurrent.futures import ThreadPoolExecutor
import json
import secrets
from pathlib import Path

from client import DICOM, request, dicomweb
from fixtures import ROOT, dicom
from images import target, store, files
from support import ClinicalTest, temporary_policy


def study_number():
    return secrets.randbelow(90000000) + 1000


class DicomWeb(ClinicalTest):
    def query(self, path, user=None):
        response = self.status(200, dicomweb(user or self.alice, path))
        self.assertIn("application/dicom+json", response[2]["Content-Type"])
        return json.loads(response[1])

    def test_queries(self):
        for path in ("/studies", "/series", "/instances", target(4) + "/series",
                     target(4) + "/instances", target(4, 1) + "/instances"):
            with self.subTest(path=path):
                match = self.query(path)
                self.assertIn(ROOT + ".4", [row["0020000D"]["Value"][0] for row in match])
                self.assertNotIn(ROOT + ".1", [row["0020000D"]["Value"][0] for row in match])
                self.assertEqual(self.query(path + "?limit=1"), match[:1])
                self.assertEqual(self.query(path + "?limit=1&offset=1"), match[1:2])
                self.status(403, dicomweb(self.nancy, path))
        self.assertEqual(self.query("/studies?PatientID=medical-B"), [])
        self.assertEqual(self.query(target(2) + "/series", self.bob), [])
        self.assertEqual(self.query("/studies?limit=1", self.bob)[0]["00100020"]["Value"], ["medical-B"])
        rows = self.query("/studies?StudyInstanceUID=" + ROOT + ".4&includefield=StudyDescription")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["00081030"]["Value"], ["Synthetic"])
        self.status(403, dicomweb(self.admin, "/studies"))
        with self.change("/PractitionerRole/alice", lambda row: row.update(active=False)):
            self.status(403, dicomweb(self.alice, "/studies"))

    def test_multiple_include_fields(self):
        rows = self.query("/studies?StudyInstanceUID=" + ROOT + ".2&includefield=InstitutionName&includefield=StationName")
        self.assertEqual(rows[0]["00080080"]["Value"], ["Hospital"])
        self.assertEqual(rows[0]["00081010"]["Value"], ["Scanner"])

    def test_denied_first_study(self):
        def add_alice(team):
            team["participant"].append({"member": {"reference": "Practitioner/alice"}})
        with self.change("/CareTeam/b", add_alice):
            unfiltered = self.query("/studies")
        first_patient = unfiltered[0]["00100020"]["Value"]
        user = self.alice if first_patient == ["medical-B"] else self.bob
        visible = [row for row in unfiltered if row["00100020"]["Value"] != first_patient]
        self.assertTrue(visible)
        self.assertEqual(self.query("/studies?limit=1", user), visible[:1])

    def test_configured_instance_tag(self):
        rule = '''policy "Block synthetic descriptions"
                  deny action == "dicom.retrieve";
                  (environment.lookup + "instances").<http.get>.value[?(@.tags.StudyDescription == "Synthetic")] != [];'''
        with temporary_policy("description", rule):
            self.wait_status(403, self.alice, target(2), send=dicomweb)
        self.wait_status(200, self.alice, target(2), send=dicomweb)

    def test_query_scope(self):
        rule = f'''policy "Restrict one series query"
                    deny action == "dicom.query"; resource.level == "instances";
                    resource.studyUid == "{ROOT}.4"; resource.seriesUid == "{ROOT}.4.1";'''
        path = target(4, 1) + "/instances"
        with temporary_policy("query-scope", rule):
            self.wait_status(403, self.alice, path, send=dicomweb)
            self.assertTrue(self.query(target(4, 2) + "/instances"))
        self.wait_status(200, self.alice, path, send=dicomweb)

    def test_retrieve_and_metadata(self):
        for path, status in [
            (target(2), 200), (target(2, 1), 200), (target(2, 1, 1), 200),
            (target(1), 403), (target(3), 403), (target(4), 403),
            (target(4, 1), 200), (target(4, 1, 1), 200),
            (target(4, 2), 403), (target(4, 2, 1), 403),
            (target(2) + "/series/" + ROOT + ".4.1", 403),
            (target(4, 1) + "/instances/" + ROOT + ".2.1.1", 403)
        ]:
            for suffix in ("", "/metadata"):
                with self.subTest(path=path, metadata=bool(suffix)):
                    response = self.status(status, dicomweb(self.alice, path + suffix))
                    if status == 200 and suffix:
                        self.assertEqual(json.loads(response[1])[0]["00080060"]["Value"], ["MR"])
                    elif status == 200:
                        self.assertTrue(files(response))
                    else:
                        self.assertNotIn(b"DICM", response[1])
                        self.assertNotIn(ROOT.encode(), response[1])
        self.check_study(self.bob, 1, 200)

    def test_blocked_routes(self):
        for url in ("/", "/system", "/studies", "/instances/123/file", "/app/explorer.html", "/wado",
                    "/native/studies", "/dicom-web/../instances", "/dicom-web" + target(2, 1, 1) + "/frames/1",
                    "/dicom-web" + target(2) + "/rendered", "/dicom-web" + target(2, 1, 1) + "/bulk/7fe00010"):
            response = request(DICOM, url, self.alice)
            self.assertIn(response[0], (400, 401, 403, 404))
            self.assertNotIn(b"DICM", response[1])
        for header in ("Range", "X-HTTP-Method-Override", "X-Method-Override", "X-HTTP-Method"):
            value = "bytes=0-127" if header == "Range" else "PUT"
            status, data, _ = dicomweb(self.alice, target(2), **{header: value})
            self.assertIn(status, (400, 403))
            self.assertNotIn(b"DICM", data)
        self.status(401, request(DICOM, "/attributes", self.alice, "POST", {"studyUid": ROOT + ".2"}))


class Store(ClinicalTest):
    def test_part_limit(self):
        number = study_number()
        parts = [dicom(number, "A", "MR", instance=i) for i in range(1, 102)]
        result = self.status(503, store(self.visitor, parts))
        failures = json.loads(result[1])["00081198"]["Value"]
        self.assertEqual(len(failures), 101)
        self.assertEqual(failures[0]["00081197"]["Value"], [0x0124])
        self.assertEqual(failures[-1]["00081197"]["Value"], [0x0110])
        self.assertIsNone(self.archived(number, 1, 101))

    def test_archived_patient_id_in_two_issuer_systems(self):
        number = study_number()
        with self.change("/Patient/b", lambda row: row["identifier"][0].update(value="medical-A")):
            part = dicom(number, "B", "MR", PatientID="medical-A")
            self.status(200, store(self.bob, [part]))
            self.check_study(self.alice, number, 403)
            self.check_study(self.bob, number, 200)
            self.check_study(self.alice, 2, 200)
            self.check_study(self.bob, 2, 403)
            self.assertEqual(self.archived(number), part)

    def archived(self, number, series=1, instance=1):
        empty = Path("/faults/empty")
        empty.unlink(missing_ok=True)
        result = dicomweb(self.inspector, target(number, series, instance))
        if result[0] == 403:
            self.assertTrue(empty.exists(), "Inspector denied without an empty archive lookup")
            return None
        self.status(200, result)
        return files(result)[0]

    def test_mixed_stow(self):
        number = study_number()
        good = dicom(number, "A", "CT")
        bad = dicom(number + 1, "B", "MR")
        response = self.status(202, store(self.alice, [good, bad]))
        report = json.loads(response[1])
        self.assertEqual(report["00081199"]["Value"][0]["00081155"]["Value"], [f"{ROOT}.{number}.1.1"])
        self.assertEqual(report["00081198"]["Value"][0]["00081155"]["Value"], [f"{ROOT}.{number + 1}.1.1"])
        self.assertEqual(report["00081198"]["Value"][0]["00081197"]["Value"], [0x0124])
        self.assertEqual(self.archived(number), good)
        self.assertIsNone(self.archived(number + 1))

    def test_duplicate_and_conflict(self):
        number = study_number()
        data = dicom(number, "A", "MR")
        for _ in range(2):
            report = self.status(200, store(self.alice, [data], number))
            self.assertIn("00081199", json.loads(report[1]))
        different = dicom(number, "A", "MR", PatientName="Changed")
        denied = store(self.alice, [different], number)
        self.status(409, denied)
        self.assertNotEqual(json.loads(denied[1])["00081198"]["Value"][0]["00081197"]["Value"], [0x0124])
        self.assertEqual(self.archived(number), data)
        self.assertEqual(files(dicomweb(self.alice, target(number))), [data])

    def test_concurrent_conflict(self):
        number = study_number()
        images = [dicom(number, "A", "MR", PatientName=name) for name in ("First", "Second")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda data: store(self.alice, [data]), images))
        successes = [data for data, response in zip(images, outcomes) if "00081199" in json.loads(response[1])]
        self.assertEqual(len(successes), 1)
        self.assertEqual(self.archived(number), successes[0])

    def test_issuer_and_hierarchy(self):
        number = study_number()
        for issuer in ("", "UNKNOWN", "HOSPITAL-B"):
            store(self.alice, [dicom(number, "A", "MR", IssuerOfPatientID=issuer)])
            self.assertIsNone(self.archived(number))
        store(self.alice, [dicom(number, "A", "MR")], number + 1)
        self.assertIsNone(self.archived(number))
        original = dicom(number, "A", "MR")
        self.status(200, store(self.alice, [original]))
        for data, user in [
            (dicom(number, "B", "MR", instance=2), self.bob),
            (dicom(number, "A", "CT", instance=2), self.alice),
            (dicom(number, "A", "MR", instance=2, StudyInstanceUID=f"{ROOT}.{number + 1}"), self.alice),
            (dicom(number, "A", "MR", series=2, SOPInstanceUID=f"{ROOT}.{number}.1.1"), self.alice)
        ]:
            result = store(user, [data])
            self.assertIn("00081198", json.loads(result[1]))
        self.assertIsNone(self.archived(number, 1, 2))
        self.assertEqual(files(dicomweb(self.inspector, target(number, 1, 1))), [original])

    def test_pages_and_mixed_modalities(self):
        number = study_number()
        parts = [dicom(number, "A", "MR", instance=i) for i in range(1, 26)]
        parts.append(dicom(number, "A", "CT", series=2))
        result = self.status(200, store(self.alice, parts))
        self.assertEqual(len(json.loads(result[1])["00081199"]["Value"]), 26)
        response = self.status(200, dicomweb(self.alice, target(number) + "/instances?offset=25&limit=1"))
        self.assertEqual(len(json.loads(response[1])), 1)
        self.status(403, dicomweb(self.alice, target(number)))
        self.status(403, dicomweb(self.alice, target(number) + "/metadata"))
        self.status(200, dicomweb(self.alice, target(number, 1)))
