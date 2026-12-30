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

## H4 phase 5 · Native batch and transaction processing

`FhirProviders` binds the R4 transaction method at `SERVER_PROVIDER_METHOD_BOUND`. HAPI parses the Bundle, processes batches and transactions, orders writes, executes JSON Patch, resolves references and builds responses. The clinical lock still covers the complete request. The batch pool size is one so HAPI executes its independent subtransactions on the calling thread. Entry state is separate even when URLs repeat. Batch writes precede reads and responses retain their original positions.

The mixed-transaction exception follows the phase 1 experiment. HAPI 8.12.0 normally commits writes before GETs and represents failed GETs as entry statuses. `transactionNested` rejects GETs. For a transaction with both writes and reads, an outer Spring transaction runs the native write subtransaction and invokes HAPI's read bindings before commit. The coordinator inserts the GET response entries in their original positions. Read-only and write-only transactions and batches use the native system DAO directly.

`FhirAuthorization` replaces `DirectAuthorization` and shares checks across direct requests and Bundle entries. The pre-handled hook corrects HAPI's batch VREAD classification when the ID has no version. The original entry condition is checked after SAPL while HAPI operates on the version pinned under the lock. Updates are checked against the previous version and effective changes. Bundled creates require a POST at prestorage and receive their create decision at deferred precommit, once HAPI has resolved forward references. `STORAGE_TRANSACTION_PROCESSED` verifies the actual stored versions and authorizes requested write representations before commit. This also handles unchanged updates that skip HAPI's precommit hook.

Removed the root Bundle dispatcher, `Bundles`, `Interactions`, `BundleReads`, manual reference substitution, application JSON Patch execution and the thread-local write tracker. Phase 4 page selection now runs through the same provider bindings for direct and Bundle reads. Remaining compatibility code validates supported entry shapes, pins versions, checks read-only transaction statuses, suppresses diagnostic outcomes, normalizes weak ETags and coordinates mixed transactions. The experiment remains test-only.

### Phase 5 verification

**All 111 tests passed** with `docker compose -p healthcare-abac-h4-bundles -f compose.test.yaml run --rm --build tests`. The run started with 22 FHIR versions and five DICOM instances. Five TypeScript and 106 Python tests passed, including every Phase 4 regression and 14 new HTTP tests in `tests/test_native_bundles.py`. The final run verified that mixed searches saw both newly created resources, all three history scopes saw the latest uncommitted version and continuation links worked after commit. Pending CareTeam changes caused dependent explicit reads, searches and history to fail with 503 and leave the stored version unchanged.

All 23 focused HTTP tests passed during development. In a mixed transaction, the search filter, forward and reverse includes, instance history, version read, metadata and ordinary read reflected the correct versions. Failures during search and history rolled back the preceding write. Further probes confirmed resolved references in returned representations. They also exposed a 500 for a missing write URL and a valueless search parameter. HAPI returned bare numeric version numbers in Bundle response ETags. The regression tests now check client errors for those malformed entries and weak ETag reuse. Tests compare the numeric part of native status strings such as `200 OK`.

## Post-Phase 5 maintainability refactoring

`FhirConfiguration` imports the demo resources and registers the clinical hooks before readiness. `FhirRequestFilter` handles admission, authentication, private attribute callbacks and the existing clinical lock. `FhirAuthorization` connects the HAPI pointcuts to `WriteChecks`, which now owns prepatch authorization, effective-change authorization, precommit and stored-resource verification, the commit guard and independent representation authorization. `FhirProviders` still coordinates mixed transactions through the native write subtransaction and read bindings.

`Authorization` keeps the request budget and pending writes. `BundleState` matches entries by identity, coordinates reads in execution order and selects the correct write for each storage hook. Each attempt gets a fresh `Interaction` with its original client condition. Captured search parameters and the selected page belong to that interaction. Page selection passes the lookup scope explicitly, so a failed page cannot leave a scope on the next entry.

ABAC uses a server identity and token fingerprint to bind cached lookups. Each scope expires after 30 seconds. At 500 active scopes the service rejects new ones with 503 while preserving existing lookup budgets. The HTTP client now lives in `http.ts`. Shared FHIR, imaging and fault-injection test helpers no longer depend on individual test suites.

### Verification

The test-only HAPI image injects a simulated tag-storage failure after entry preparation and before execution. This exercises the native batch retry path. Against commit `8fb6c38`, all three PATCH cases returned 200 on retry, including a nurse request without a required condition that changed the stored Patient from version 1 to 2. The original ABAC cache also failed the new raw-token retention and capacity tests.

The first full run passed the retry tests and exposed six failures involving Bundle searches. HAPI calls `SERVER_INCOMING_REQUEST_PRE_HANDLED` inside the native provider invocation. The wrapper had already captured the preceding interaction. Search and history now activate the entry before query authorization, and the pre-handled hook leaves that selection intact.

**All 117 tests passed** on the corrected run of `docker compose -p healthcare-abac-maint -f compose.test.yaml run --rm --build tests`. Both full runs started with 22 FHIR versions and five DICOM instances. The final eight TypeScript and 109 Python tests include all 111 original test names. The new tests confirmed caller and server isolation, cache capacity and expiration, lookup isolation between entries, and native batch retries. Missing and stale nurse conditions returned 403, a stale administrator condition returned 412, and all three rejections left storage unchanged. A matching PUT advanced the stored version exactly once.

The production HAPI image and separate H4 experiment built successfully. The experiment was compiled only. The retry hook is present only in the isolated test image.

### Remaining limitations

- HAPI must parse the whole request before per-entry batch handling. Invalid Bundle structure can reject the request. Transactions reject repeated writes to one existing target. A pending change conservatively blocks external lookups for the affected type unless the lookup only checks existence and the write is an update. This can reject transactions involving unrelated resources of the same type.
- Searches support basic parameters, one-hop named includes and reverse includes. History supports `_count`. Pages reflect live data and policy changes. Continuations are local to the server and token, expire or can be evicted, and must be followed with GET. Each request scans up to 500 candidates plus a lookahead for overflow. Filtering and current-version checks can exhaust the time or lookup budget before that limit.
- The strict R4 parser is supplemented by required top-level element checks. Full profile validation, XML and FHIRPath Patch remain outside the supported interface. JSON Patch cannot replace the root or resource identity.
- Clinical requests remain serialized. FHIR and Orthanc reads are independent. Membership changes cannot revoke transfers already underway. Database capacity for concurrent reads and callbacks, and simultaneous use of the same paging cursor, remain for Phase 6 preparation. The retry test covers repeated preparation before execution. It does not simulate a database failure after a write.

### Implementation size

Physical lines including comments and blanks, counted from the working tree. Production application code totals 2,827 lines. Test support includes `compose.test.yaml`, `tests/`, `hapi/test/` and the TypeScript tests. The H4 experiment (1,125 lines) and generated npm lockfile (1,485 lines) are excluded.

| Component | Lines |
| --- | ---: |
| HAPI Java | 1,865 |
| ABAC TypeScript | 464 |
| Orthanc Python and C | 498 |
| SAPL policies | 79 |
| Build and configuration | 274 |
| Tests, demo and test support | 2,587 |
| Documentation including the specification | 459 |
| Total | 6,226 |
