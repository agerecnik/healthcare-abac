# MVP progress

Implemented H1–H3, H5 and M1–M8. Verification used the working tree on Docker Desktop with Linux containers and Compose v2.31.0-desktop.2. The demo and test projects have separate credentials and storage.

- Regression tests against the previous images reproduced PATCH disclosure before authorization, ambiguous decisions, mismatched Patient lookups, inactive Practitioner access, lost QIDO fields and incorrect STOW reports.
- `docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests` passed 5 TypeScript and 67 Python tests with the demo running. They include real SAPL policy reloads for Organization and Condition, the same-token membership change, rollback, storage checks, PKCE, dependency failures and concurrent requests. The truncated multipart test uses an in-memory HTTP response.
- The expanded suite exposed acceptance of missing mandatory Observation fields. HAPI's R4 definitions now identify the required fields. An unexpected Observation denial did not recur in the targeted rerun or either full run.
- To simulate an interrupted test, I left a CareTeam inactive and confirmed a nurse was denied. I repeated the suite with `run --rm --no-deps unit` and `run --rm --no-deps tests` in the same test project. Both clinical containers restarted in place with fresh temporary storage. Both runs started with 22 FHIR versions and five DICOM instances. All 72 tests passed again.
- `docker compose -p healthcare-abac-check up -d --build --wait --wait-timeout 300` started the demo with only Keycloak published on 127.0.0.1:8180. The first demo request returned 503 during concurrent builds. A repeat succeeded. The cause of this and the earlier Observation denial is unconfirmed.
- After editing a Patient and uploading an MR instance, I ran `docker compose -p healthcare-abac-check down`, repeated the startup command and ran `docker compose -p healthcare-abac-check run --rm --build demo`. Both FHIR and DICOMweb returned the expected 200 and 403. Separate reads confirmed the edited phone number, version 2 and byte-identical MR data.

## H4 phases 2 and 3 · HAPI FHIR 8.12.0

The isolated phase 1 experiment passed all 26 tests in `experiments/h4/probe.py`. It demonstrated authorization before JSON Patch evaluation, independent response checks, no-op updates without a precommit hook and native reference resolution. Filtering before pagination and rollback on mixed reads needed adapters. The experiment also exposed missing mandatory fields, early version conflicts, create-on-update in Bundles and plain batch GETs reported as VREAD.

Direct requests now reach HAPI's servlet and native R4 providers. The interceptor authorizes reads, version reads, instance `$meta`, create, replacement, JSON Patch and delete. Version reads check history permission and both versions. Writes use the same policy facts and effective changes as Bundle entries. Precommit checks and an in-transaction read verify creates and updates. Delete checks the live resource before HAPI's integrity checks. A returned representation requires its own read decision. Denial suppresses the body and evaluation failure rolls back the write.

The clinical lock remains in place. HAPI checks a supplied version before the prepatch hook. For PUT and PATCH the interceptor pins HAPI to the current version under the lock and independently enforces the client's original condition against that snapshot. Policy denial returns 403 and an authorized stale write returns 412. Missing and deleted targets return generic 403 outcomes. HAPI 8.12 omits the PATCH ETag, so the interceptor supplies it from the verified stored version.

Direct PUT fixtures now include the matching logical ID. Creation tests check the type, logical ID and version in the path of a native Location URL, including absolute URLs. No authorization or persistence assertions were relaxed.

### Verification

`docker compose -p healthcare-abac-h4-direct -f compose.test.yaml run --rm --build tests` passed **84 tests** with fresh fixtures (22 FHIR versions and five DICOM instances). The five TypeScript and 79 Python tests include the original 72 regressions and 12 new direct FHIR tests. The new cases cover independent history and metadata decisions, stale and missing targets, JSON Patch, malformed requests, no-ops, rollback when HAPI retains an omitted tag, and failure during response authorization. The retained-tag test confirmed a 409 and unchanged stored content and version.

In the same project, `run --rm --no-deps tests -c "from run import wait_ready, check_fresh_data; wait_ready(); check_fresh_data()"` restarted both clinical containers and verified the original 22 FHIR versions and five DICOM instances again.

### Remaining work

- Phase 4 will replace the search and history-list branch of `FhirInterceptor.legacy`. Phase 5 will replace the root Bundle branch, `Bundles`, the remaining `Interactions` dispatcher and its JSON Patch execution, and the Bundle-only thread-local write tracking. The experimental paging and transaction adapters are not installed.
- The strict R4 parser is supplemented by required top-level element checks. Full profile validation, XML and FHIRPath Patch remain outside the supported interface. JSON Patch cannot replace the root or resource identity.
- Clinical requests remain serialized. FHIR and Orthanc reads are independent. Membership changes cannot revoke transfers already underway.

### Implementation size

Physical lines including comments and blanks, counted from the working tree. Test support includes the isolated Compose file, all of `tests/` and the TypeScript test. The separate H4 experiment (1,121 lines) and generated npm lockfile (1,485 lines) are excluded from the total.

| Component | Lines |
| --- | ---: |
| HAPI Java | 1,578 |
| ABAC TypeScript | 444 |
| Orthanc Python and C | 498 |
| SAPL policies | 79 |
| Build and configuration | 266 |
| Tests, demo and test support | 1,988 |
| Documentation including the specification | 388 |
| Total | 5,241 |
