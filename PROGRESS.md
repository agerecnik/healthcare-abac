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

## H4 phase 4 · Native search and history

HAPI now routes GET and form POST searches, instance, type and system history and continuation requests. `AuthorizedPages` wraps HAPI's search and history method bindings at `SERVER_PROVIDER_METHOD_BOUND`. The native providers interpret the parameters and return candidate resources. History uses named pages so HAPI can build links without exposing offsets. The outgoing response must contain the selected resources and omit the total. The clinical lock still covers selection through response release.

`STORAGE_PRESEARCH_REGISTERED` saves HAPI's typed criteria and bounds the match query. Includes are deferred. A second HAPI query expands references for just the authorized page IDs and each included resource receives a separate read decision. History skips deletions and requires access to the current resource and the specific version. A denial omits a candidate. An evaluation failure aborts the page.

The REST paging provider uses up to 500 in-memory continuations, each valid for 120 seconds. It binds a random page ID to the search ID, the authenticated token's SHA-256 fingerprint, the original query and the IDs or versions already returned. It retains no bearer tokens, resources or access decisions. Every page rechecks scope and reruns the query. A next link requires one further readable match. Tests follow links by relation, accept absolute URLs and check for a self link independently of ordering.

### Phase 4 verification

**All 97 tests passed** in the isolated `healthcare-abac-h4-pages` project using `compose.test.yaml`. The final `run --rm --no-deps unit` and `run --rm --no-deps tests` runs passed five TypeScript and 92 Python tests. These include all 84 prior tests and 13 new cases in `tests/test_pages.py`. Both full runs started with 22 FHIR versions and five DICOM instances. The second run restarted the same clinical containers with fresh temporary storage. The new cases cover independent sessions, query and caller binding, repeated search parameters, chunked form submissions, changed data and permissions, include selection, history scopes and versions, dependency failures, limits and collection GETs in batch and transaction requests.

The first full run passed all 13 new cases and exposed one comparison of entire search Bundles in the self-assignment regression. Repeated searches for Patient and PractitionerRole changed only the generated Bundle `id` and `meta.lastUpdated`. The test excludes those two envelope fields and still compares all entries, resource versions and links before and after each denied direct and Bundle write. The focused rerun passed.

During development, 18 focused HTTP tests passed. Additional isolated probes verified that a working continuation returned 403 after 122 seconds while the original query still worked. With 500 active Observations, a one-match search succeeded. With 501 it returned 503 and no entries. A filter reducing that set to 500 succeeded. Over-limit history also returned 503. With one Patient and 499 reverse includes the request took 30 seconds and returned 503 without entries. With 500 reverse includes it returned 503 in 0.2 seconds. The synthetic probe database was discarded before regression testing.

### Remaining work

- The temporary Bundle path still includes the root POST branch in `FhirInterceptor`, `Bundles`, `Interactions` and its JSON Patch execution, `BundleReads` and the Bundle-only thread-local write tracking. Collection GET entries share the same selection code and use HAPI's DAO parameter translation and Bundle factory. The experimental transaction adapter remains test-only.
- Searches support basic parameters, one-hop named includes and reverse includes. History supports `_count`. Pages reflect live data and policy changes. Continuations are local to the server and token, expire or can be evicted, and must be followed with GET. Each request scans up to 500 candidates plus a lookahead for overflow. Filtering and current-version checks can exhaust the time or lookup budget before that limit.
- The strict R4 parser is supplemented by required top-level element checks. Full profile validation, XML and FHIRPath Patch remain outside the supported interface. JSON Patch cannot replace the root or resource identity.
- Clinical requests remain serialized. FHIR and Orthanc reads are independent. Membership changes cannot revoke transfers already underway.

### Implementation size

Physical lines including comments and blanks, counted from the working tree. HAPI gained 244 lines since phase 3. The 1,822 Java lines include 392 in the temporary `BundleReads`, `Bundles` and `Interactions` classes. Test support includes the isolated Compose file, all of `tests/` and the TypeScript test. The separate H4 experiment (1,121 lines) and generated npm lockfile (1,485 lines) are excluded from the total.

| Component | Lines |
| --- | ---: |
| HAPI Java | 1,822 |
| ABAC TypeScript | 444 |
| Orthanc Python and C | 498 |
| SAPL policies | 79 |
| Build and configuration | 267 |
| Tests, demo and test support | 2,203 |
| Documentation including the specification | 411 |
| Total | 5,724 |
