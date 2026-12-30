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
- Clinical requests were serialized at this milestone. FHIR and Orthanc reads are independent. Membership changes cannot revoke transfers already underway. The retry test covers repeated preparation before execution. It does not simulate a database failure after a write. See [Phase 6A](#h4-phase-6a) for the experiments and [Phase 6B](#h4-phase-6b) for the implemented limits.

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

## H4 Phase 6A

**Experimental only.** [Reproduction steps and probes](experiments/phase6a/README.md) use the existing isolated test stack, synthetic fixtures and a disposable copy of the HAPI 8.12.0 integration. No production code, policy, timeout, dependency or regression test changed. The main implementation still serialized clinical requests at this milestone.

### Runtime and request budgets

- The running HAPI process reported HikariCP 5.1.0 with 10 maximum connections, 10 minimum idle and a 30 s acquisition timeout against file-backed H2 on test tmpfs. Tomcat 10.1.59 reported 10 core and 200 maximum worker threads, 8,192 connections and an accept backlog of 100. The HAPI JVM saw two processors and a 520 MiB maximum heap. Docker reported eight logical CPUs and 3.75 GiB RAM.
- [FhirRequestFilter](hapi/FhirRequestFilter.java) authenticated before its 12-slot, fail-fast clinical semaphore. Its fair mutex had a 15 s timed acquisition and covered response flushing. In the experiment a fair `ReentrantReadWriteLock` shared GET and form POST search. Other clinical requests took the exclusive side, including read-only batches and transactions. The authenticated private attribute endpoint bypassed both gates in both modes.
- [Authorization](hapi/Authorization.java) starts the 30 s budget before authentication. Up to 1,500 ABAC calls including authentication are shared across the whole request and its Bundle entries. Lock waiting consumes elapsed time. Each outbound call uses at most 10 s or the remaining budget, with a 2 s connect timeout. The budget is checked at calls and does not forcibly cancel HAPI, database work or socket writes. Each private callback is another HTTP request with its own authentication, worker and database access. ABAC gives a reader call 3 s and a SAPL call 7.5 s. A pool wait can outlive those calls.

### Warm comparison

One application stack ran on the development laptop. Both modes used identical instrumentation, fixture data, proxy, SAPL policies and admission settings in the same JVM. No builds ran during measurement. Each mode and load level had eight warm-up reads, then two 24-request windows in opposite mode order. All 384 timed requests were nurse GETs of `Patient/a` with membership checks. Each generated three private attribute requests and five HAPI-to-ABAC calls including callback authentication. Each response was checked for the expected Patient. [Per-window measurements](experiments/phase6a/measurements.csv) include JVM CPU, heap and lock queue samples.

| Lock | Clients | Requests/s | Median ms | p95 ms | Errors / 48 | Peak active DB | Peak DB waiters | Peak busy HTTP workers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mutex | 1 | 3.24 | 215.5 | 798.5 | 0 | 2 | 0 | 3 |
| Shared | 1 | 3.42 | 243.1 | 508.6 | 0 | 3 | 0 | 2 |
| Mutex | 2 | 4.81 | 383.8 | 557.8 | 0 | 2 | 0 | 3 |
| Shared | 2 | 7.84 | 252.0 | 402.4 | 0 | 4 | 0 | 4 |
| Mutex | 4 | 5.31 | 757.6 | 863.5 | 0 | 3 | 0 | 5 |
| Shared | 4 | 9.49 | 312.3 | 873.5 | 0 | 7 | 0 | 8 |
| Mutex | 8 | 4.87 | 1,409.7 | 2,081.8 | 0 | 2 | 0 | 9 |
| Shared | 8 | 16.38 | 377.5 | 771.2 | 0 | 10 | 2 | 16 |

The application sampler ran approximately every 20 ms. Across 23 Docker snapshots during the measurement period, the six long-lived services peaked together at 1,705 MiB and 360% CPU (100% is one logical CPU). Individual sampled peaks in MiB and CPU were HAPI 829 / 211%, SAPL 337 / 172%, ABAC 92 / 87%, Keycloak 398 / 35%, Orthanc 51 / 43% and the test proxy 19 / 36%. There were no OOM kills or unplanned service restarts. These samples exclude the client, Docker overhead and the host. Docker sampling was intermittent. The short runs varied substantially, including 12.53 and 23.66 requests/s in the two eight-reader shared windows. The four-reader p95 did not improve. These results describe this laptop and workload only.

### Functional probes

- At the storage pre-access hook, 1, 2, 4 and 8 shared readers held the corresponding number of database connections at once. Under the mutex only one reached the hook and seven waited at load eight. An independent CareTeam callback completed in each case. At eight shared readers the remaining two connections served the callbacks, with intermittent contention. Peak sampled pool waiters after synchronized release were ten on the first run and zero on the repeat. This count covers the entire pool, including background work. In two controlled boundary checks ten administrator reads held all ten connections. A private callback was active on an eleventh worker with a Hikari waiter and progressed after one read was released. This demonstrated pool starvation risk without forcing dependency timeouts or testing an actual deadlock.
- Concurrent GET and form searches returned different authorized Observations and Patient includes to two users. Two reverse-include requests and three forward-include requests simultaneously replayed their respective continuation. Owner results and replay matched, with no total or extra next link. A different token received 403. The cursor cache is separate from the lookup cache. [AuthorizedPages](hapi/AuthorizedPages.java) binds up to 500 live continuations for 120 s to the original search and token fingerprint. Each replay uses a fresh lookup scope and its own copy of the seen IDs. Two simultaneous system-history continuations returned the same version and issued distinct, independently usable next links.
- During two continuous nurse read streams, a queued CareTeam PUT acquired the lock before three later readers. Its 247 ms wait included an intentional hold. The streams completed four and five successful reads before denial. After removal the same token received 403, then 200 after restoration. In mixed transactions paused after nested writes, an independent reader saw the original committed membership and clinical reads stayed queued. A failed explicit read returned 403, preserved the original stored version and allowed the waiting nurse read. Successful commit returned the new CareTeam to the in-transaction GET, advanced storage once and denied the waiting read.
- A read-only batch held the exclusive lock with 11 queued reads. A thirteenth clinical request returned 503 and a private callback returned 200. Interrupting a queued thread returned **400** through the existing exception mapping. Closing a client before the decision still led to server-side release. A failed team lookup and a stalled authorization returned 503 after 0.23 s and 10.03 s respectively. After each scenario all 12 slots and ten idle connections returned, with no lock or DB waiters or active callbacks, and another nurse read succeeded. Client disconnect did not establish immediate cancellation.
- [LookupScopes](abac-service/src/lookup-scopes.ts) binds a scope to the server and token fingerprint, with 256 distinct FHIR lookups per scope. The 500-scope limit and fixed 30 s expiration are shared by FHIR pages and DICOM queries. After a quiet interval, 500 distinct scoped decisions through real ABAC and SAPL took 7.25 s at up to eight clients. The next scope and a real HAPI search returned 503 without results. Reuse by the same caller and unscoped authorization succeeded, another caller received 401 for that scope, and direct FHIR read succeeded. At 30.78 s the other caller could create that scope afresh and a HAPI search succeeded. The 500 requests measured creation of scopes directly at ABAC. Only the follow-up FHIR requests traversed HAPI. A sustained average above about 16.7 new scopes/s exceeds the retention capacity, and bursts can fill it sooner.

### Regression verification

**All 117 existing tests passed** in the isolated `healthcare-abac-phase6a` project. Eight TypeScript tests ran separately. After the probes, both clinical containers were recreated on fresh temporary storage. The shared-read flag was present. The runner verified 22 FHIR versions and five DICOM instances, then passed all 109 Python tests in 314.825 s. Afterwards HAPI reported all 12 slots free, ten idle connections, no lock holders or waiters and no active callbacks. The serialized comparison covered the capacity probes and benchmark. The full integration suite ran on the experimental shared model.

### Phase 6A recommendation

Use the fair read/write lock with the same scope through flush, the existing timed acquisition, independent callbacks and exclusive writes and Bundles. Start with **four concurrent clinical admissions** using the existing semaphore, keep Hikari at ten and leave HTTP workers, timeouts, decision budgets and cache limits unchanged. Four readers improved median latency and throughput without sampled pool waits. Eight filled the pool, and the current 12 slots can admit more readers than there are connections. The ten-reader demonstration isolates this application constraint even with spare HTTP workers. Avoid sizing from the fastest short window.

The experiment kept 12 slots to compare like with like. A four-slot gate would reject the fifth simultaneous clinical arrival with 503, including a writer. Lock fairness protects admitted writers only. Verify this overload trade-off before adoption. The probes did not cover prolonged saturation, every mutable HAPI search parameter, large pages, simultaneous DICOM load, multiple server instances or another database. Keep the existing fresh authorization and independent page selection per replay. There is no demonstrated need for per-cursor locking in the tested cases.

## H4 Phase 6B

[FhirRequestFilter](hapi/FhirRequestFilter.java) now uses a fair `ReentrantReadWriteLock`. GET and form POST search share the lock. All writes, batches and transactions are exclusive, even when a Bundle contains only reads. The existing HAPI route and media checks still apply. The lock spans the HAPI chain through response flush. [Storage](hapi/Storage.java) retains `setBundleBatchPoolSize(1)` so individual batch entries remain serial.

The former 12 clinical slots are split into **four for reads and eight for writes and Bundles**. Two fail-fast semaphores preserve the total bound and let a writer reach the fair queue with four active readers. Waiting requests count against their own group. A full group or a 15 s lock timeout returns 503. The filter handles interruption during lock acquisition as a cancelled request and returns 503. Private attribute callbacks still authenticate separately and bypass both semaphores and the lock.

The change adds eight net production lines, all in the filter. No change to connection or worker settings, authorization budgets, timeouts, SAPL policies, Orthanc or dependencies was required.

### Regression results

**All 125 tests passed twice** in the isolated `healthcare-abac-phase6b` project using `compose.test.yaml`. Each run started with 22 FHIR versions and five DICOM instances. Eight TypeScript tests passed separately. The Python runs took 281.880 s initially and 288.616 s after the interrupt correction. Both passed all 109 previous test names plus eight new tests. The permanent tests synchronize through the existing [test proxy](tests/faults.py). Both runs used the regular test image without the experimental sampler.

- [Admission and recovery](tests/test_clinical_concurrency.py) held four read decisions across users and versions. An extra read received 503. Of nine conditional CareTeam writes, eight were admitted and one received 503. One write succeeded and seven returned 412. Storage advanced exactly once. Read-only batches and transactions excluded clinical reads. Four concurrent metadata reads succeeded after a failed membership lookup and a disconnected client.
- [Page isolation](tests/test_concurrent_pages.py) exercised overlapping GET and form searches and concurrent reuse of the same search and history links. Includes and reverse includes matched the caller's permissions. A different caller received 403. History skipped a hidden version and returned the expected original resource.
- [Mixed transactions](tests/test_concurrent_transactions.py) paused explicit GET authorization after nested writes. A private lookup saw the old committed membership. After successful commit the explicit GET matched storage and the waiting nurse was denied. A failed explicit read rolled back the update, preserved the exact original resource and allowed the nurse to read with the same token.

### Instrumented checks

The [separate probe build](experiments/phase6a/README.md#phase-6b-final-configuration) observes the production lock and semaphores. The running HAPI process reported four read slots, eight exclusive slots, Hikari maximum and minimum idle of ten, a 30 s connection acquisition timeout, Tomcat core and maximum workers of ten and 200, two JVM processors and a 520 MiB heap. The 30 s authorization budget, 1,500 ABAC calls per request, 256 distinct lookups per scope and 500 scopes for 30 s remain unchanged.

The first build restored the interrupt flag while handling an interrupted lock wait. The HTTP client observed a closed connection with no response. Ending the cancelled request at the servlet boundary without re-interrupting the Tomcat worker let the same probe receive a 503 OperationOutcome. The interrupted batch had released its exclusive slot while the original writer was still waiting.

Four nurse reads parked at storage pre-access held four connections. A CareTeam PUT reached the fair queue and a private team lookup completed. On freeing one read slot, a later nurse read joined the queue behind the PUT. All four original reads succeeded, the PUT acquired the lock before the later read, and the same token then received 403. Restoring membership restored access. Two batch GETs reached pre-access in sequence on the same exclusive request thread. The mixed-transaction probe observed a queued clinical reader, the original committed membership on the private endpoint, and the correct permission after rollback and commit. Each scenario ended with 12 free slots, ten idle connections and no queued threads or active attribute callbacks.

### Phase 6B measurements

The same i7-7700HQ laptop with 8 GB RAM and a 3.75 GiB Docker VM ran one stack at a time. Builds finished before warm-up. The table shows two runs of the corrected filter, each with eight warm-up reads per level, two 24-request windows per level and 480 sustained reads at four clients. Each nurse GET of `Patient/a` used a fresh connection, real SAPL decisions and private callbacks. The original CareTeam participants had been restored after the transaction probes. Rates count successful responses over the entire interval. Latencies cover successful responses only. The [window data](experiments/phase6a/phase6b.csv) also record all-response timings, CPU and connection counts.

| Clients | Run | HTTP 200 | HTTP 403 | HTTP 503 | Successes/s | Median ms | p95 ms | Peak DB / 10 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 48 | 0 | 0 | 4.04 | 217.5 | 515.9 | 2 |
| 1 | 2 | 48 | 0 | 0 | 4.32 | 207.1 | 475.5 | 5 |
| 2 | 1 | 48 | 0 | 0 | 6.39 | 293.1 | 499.1 | 4 |
| 2 | 2 | 48 | 0 | 0 | 8.10 | 232.3 | 383.3 | 4 |
| 4 | 1 | 48 | 0 | 0 | 8.23 | 383.8 | 1,157.9 | 7 |
| 4 | 2 | 48 | 0 | 0 | 13.33 | 268.4 | 408.2 | 6 |
| 8 | 1 | 24 | 0 | 24 | 4.38 | 483.1 | 2,021.2 | 7 |
| 8 | 2 | 24 | 0 | 24 | 12.64 | 295.3 | 381.8 | 7 |
| 4 sustained | 1 | 479 | 1 | 0 | 13.27 | 245.9 | 427.5 | 9 |
| 4 sustained | 2 | 479 | 1 | 0 | 10.94 | 271.5 | 525.0 | 9 |

At eight clients the extra requests received 503 after authentication. Their median latencies were 76.4 and 55.8 ms. The rejection fraction depends on arrival timing. At four clients the Phase 6A mutex measured 5.31 successful reads/s and 758 ms median. Both final short runs improved on those figures. Tail latency varied widely across runs.

The sustained windows lasted 36.1 and 43.8 s with 1,440 and 1,438 attribute callbacks. Up to four callbacks ran together. The 20 ms sampler observed at most four clinical readers, 12 busy workers across all levels and no pool waiters. Across 61 Docker snapshots in these two measurement periods, the six long-lived containers peaked together at 1,764 MiB and 589% CPU (100% per logical CPU). The HAPI container reached 830 MiB. No sampled evidence established memory exhaustion or database starvation. Short waits and host pressure outside Docker remain possible.

### Remaining uncertainties

**Two unexpected 403 responses remain unexplained.** One occurred in each of the two 480-request sustained runs above, while the nurse was a member and no writer was running. The benchmark correctly failed its all-success assertion in both runs. The logs did not identify the failing decision. The first run counted three callbacks per request overall. The second was two callbacks short of that expectation. These aggregate counts cannot establish the cause. Neither denial was counted as overload or treated as a successful read.

The [direct lookup probe](experiments/phase6a/callbacks.py) saw 1,000 identical Practitioner results and 1,000 identical CareTeam results with four clients. With temporary test-proxy diagnostics, two further 480-read windows and a separate 1,440-read check all succeeded. The last window recorded one sampled pool waiter, with no request failures. These follow-ups did not reproduce or resolve the two denials. The initial benchmark before the interrupt correction had also passed all 480 reads. No retry or authorization fallback was added.

The limit applies after authentication and reserves no worker or database connection for any one request. A ninth simultaneous exclusive request can still be rejected. Fairness applies once a request joins the queue. A locked response can delay another request past its deadline. Disconnect cleanup does not imply immediate cancellation. The measurements used synthetic data on one HAPI instance and H2. Large searches, long-running transfers, unusual search parameters, competing DICOM workloads and other databases remain unmeasured.
