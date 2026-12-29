# MVP progress

Implemented H1–H3, H5 and M1–M8. Verification used the working tree on Docker Desktop with Linux containers and Compose v2.31.0-desktop.2. The demo and test projects have separate credentials and storage.

- Regression tests against the previous images reproduced PATCH disclosure before authorization, ambiguous decisions, mismatched Patient lookups, inactive Practitioner access, lost QIDO fields and incorrect STOW reports.
- `docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests` passed 5 TypeScript and 67 Python tests with the demo running. They include real SAPL policy reloads for Organization and Condition, the same-token membership change, rollback, storage checks, PKCE, dependency failures and concurrent requests. The truncated multipart test uses an in-memory HTTP response.
- The expanded suite exposed acceptance of missing mandatory Observation fields. HAPI's R4 definitions now identify the required fields. An unexpected Observation denial did not recur in the targeted rerun or either full run.
- To simulate an interrupted test, I left a CareTeam inactive and confirmed a nurse was denied. I repeated the suite with `run --rm --no-deps unit` and `run --rm --no-deps tests` in the same test project. Both clinical containers restarted in place with fresh temporary storage. Both runs started with 22 FHIR versions and five DICOM instances. All 72 tests passed again.
- `docker compose -p healthcare-abac-check up -d --build --wait --wait-timeout 300` started the demo with only Keycloak published on 127.0.0.1:8180. The first demo request returned 503 during concurrent builds. A repeat succeeded. The cause of this and the earlier Observation denial is unconfirmed.
- After editing a Patient and uploading an MR instance, I ran `docker compose -p healthcare-abac-check down`, repeated the startup command and ran `docker compose -p healthcare-abac-check run --rm --build demo`. Both FHIR and DICOMweb returned the expected 200 and 403. Separate reads confirmed the edited phone number, version 2 and byte-identical MR data.

Production still uses custom REST routing, Bundle execution and response construction. The parser checks required top-level R4 elements and does not perform full profile validation. XML and FHIRPath Patch remain closed. Cross-server reads are independent. Membership changes cannot revoke transfers already underway.

## H4 phase 1 · HAPI FHIR 8.12.0 experiment

All 26 tests in `experiments/h4/probe.py` passed with `docker compose -p healthcare-abac-h4-review-8852405353 -f compose.base.yaml -f tests/overrides.yaml -f experiments/h4/compose.yaml run --rm --build tests`. This was a separate run from the 72 production regressions above.

- HAPI called the read check before JSON Patch evaluation for direct, transaction and batch requests. A forbidden field change and an injected change after update authorization both rolled back. An unchanged PUT still reached update authorization but skipped the precommit update hook.
- The search binding and paging provider filtered before filling the page, omitted totals, rechecked access after a policy change and aborted on evaluation failure. The experiment supports one outstanding continuation and only tests simple searches.
- The outer Spring transaction around HAPI's nested writes and explicit instance reads rolled back on denied, missing and failed reads. A permitted read saw the new state. In a batch, a successful write survived a denied read. Direct and Bundle write responses had separate read checks before commit. Ordinary denial suppressed the body and evaluation failure rolled back the affected write.
- A forward Observation reference was a URN at prestorage and resolved at precommit, where the first create decision for that resource ran. The tested PUT already had a resolved reference at update authorization. Denial rolled back both entries in each case.

Additional isolated HTTP checks found that stale PATCH and PUT returned 409 before their authorization hooks in all three modes. A nurse PATCH without `If-Match` reached policy and returned 403. Independent reads showed unchanged resources. Plain batch GETs reported `VREAD`. Missing targets returned 404 for direct and batch reads. A direct PUT to an absent Patient was refused, but administrator PUTs in a transaction and a batch created Patients (201, independently read back).

With the same Compose project and files, I ran `up -d --no-deps --force-recreate --wait --wait-timeout 300 hapi` for fresh fixtures, then `run --rm --no-deps tests -m unittest -v test_fhir.FhirWrites.test_version_and_forbidden_changes test_bundles.Bundles.test_response_rollback_and_if_match test_fhir.FhirWrites.test_required_fhir_fields test_fhir.FhirWrites.test_write_only`. Only the write-only test passed. The stale nurse PATCH expected 403 and the stale administrator transaction PUT expected 412. Both returned 409. An Observation without `status` returned 201 and a separate inspector GET confirmed it was stored.

The experiment has yet to establish parity for DELETE, versioned reads, history, metadata, form search, includes, complete Bundle handling and concurrent access without the clinical lock. Production H4 migration has not started.
