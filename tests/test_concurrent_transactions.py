import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from client import FHIR, fhir, get_token, request
from fhir_helpers import bundle, entry, etag, remove_team_member, statuses
from support import ClinicalTest, hold_decisions


class ConcurrentTransactions(ClinicalTest):
    def setUp(self):
        self.patient = self.read("/Patient/a", self.nancy)
        self.original = self.read("/CareTeam/a")
        self.changed = copy.deepcopy(self.original)
        remove_team_member("nancy")(self.changed)
        self.entries = [entry("PUT", "CareTeam/a", self.changed, etag(self.original)),
                        entry("GET", "CareTeam/a")]
        self.addCleanup(self.update, "/CareTeam/a", self.original)

    def read_during_transaction(self):
        secrets = json.loads(Path("/client-data/test.json").read_text())
        reader = get_token(grant_type="client_credentials", client_id="hapi-reader",
                           client_secret=secrets["hapi-reader"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            # With no write representation requested, this is the explicit GET after the nested PUT.
            with hold_decisions("fhir.read", 1, resource_type="CareTeam") as arrived:
                transaction = pool.submit(bundle, self.admin, self.entries)
                arrived()
                patient = pool.submit(fhir, self.nancy, "/Patient/a")
                lookup = request(FHIR, "/attributes", reader, "POST", {"name": "teams", "value": "Patient/a"})
                rows = json.loads(self.status(200, lookup)[1])
                self.assertEqual([row["participant"] for row in rows if row["id"] == "a"],
                                 [self.original["participant"]])
                self.assertTrue(patient.running())
                self.assertTrue(transaction.running())
            return transaction.result(), patient.result()

    def test_waiting_read_uses_committed_membership(self):
        transaction, patient = self.read_during_transaction()
        entries = json.loads(self.status(200, transaction)[1])["entry"]
        self.assertEqual(statuses(entries), ["200", "200"])
        self.status(403, patient)
        stored = self.read("/CareTeam/a")
        self.assertEqual(entries[1]["resource"], stored)
        self.assertEqual(stored["participant"], self.changed["participant"])
        self.assertEqual(int(stored["meta"]["versionId"]), int(self.original["meta"]["versionId"]) + 1)

    def test_waiting_read_uses_original_membership_after_rollback(self):
        self.entries.append(entry("GET", "Patient/missing"))
        transaction, patient = self.read_during_transaction()
        self.status(403, transaction)
        self.assertEqual(json.loads(self.status(200, patient)[1]), self.patient)
        self.assertEqual(self.read("/CareTeam/a"), self.original)
