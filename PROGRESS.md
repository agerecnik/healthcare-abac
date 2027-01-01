# MVP progress

## Deployment configuration

[Configuration](README.md#configuration) and [.env.example](.env.example) describe current settings. Earlier sections record the settings and measurements at those milestones.

- Compose supplies the bundled addresses. Changing a listener port updates its default service address and local probe. Only Keycloak is published. Normal and demo share the default service definitions. Test mode explicitly pins identity, service, callback, reader and fault routes.
- [Python settings](setup/deployment.py) cover provisioning, host login, demo clients and Orthanc startup. The public and internal Keycloak server bases each get the configured realm. The expected issuer defaults to the public realm URL. Initial setup uses the same PKCE client, audience and redirect as the clients and verifier. A new realm needs separate storage. Existing Keycloak imports and reader secrets stay intact.
- [ABAC deployment settings](abac-service/src/deployment.ts) validate addresses and identity settings before startup. The callback uses a fresh decision ID under the configured SAPL-reachable base. Private readers default to `/attributes` on the clinical **server**, independent of the FHIR and DICOMweb roots. SAPL files, clinical mappings, JWT checks, failure handling, timeouts, admission limits and caches retain their roles.
- The pinned HAPI starter registers a literal `/fhir/*`. [FhirConfiguration](hapi/src/FhirConfiguration.java) adjusts that existing registration before servlet startup. The filter checks the actual servlet prefix and the raw URI. HAPI still parses operations and generates links. Bundle entries remain relative. The supported metadata operation is instance `$meta`. This change does not enable new operations.
- [Orthanc startup](orthanc/src/start.py) applies the port and DICOMweb link settings to the JSON loaded by Orthanc. Python reads the effective port and both roots through the plugin API. The C hook collects repeated query fields without knowing the public prefix. Only the authorized QIDO handler consumes them. Local calls still use a private random key on the fixed native route.

### Configuration verification

Docker Desktop, Linux containers, Compose v2.31.0-desktop.2, `COMPOSE_PARALLEL_LIMIT=1`. Each deployment used a new project with fresh volumes. Only one stack ran at a time. No benchmark was run.

| Check | Result |
| --- | --- |
| Default normal without `.env` | All services ready, empty user list, both reader accounts enabled, password grant off for the clinical client. A synthetic administrator signed in through the host PKCE helper. History and Patient search returned 200, unauthenticated search 401. |
| [Custom normal example](README.md#configuration) | The same checks passed for realm `clinic`, client `portal`, audience `records` and ports 18180, 18765, 3100, 8181 and 8142. A local HTTP client followed the real Keycloak form. Shell ports overrode a temporary login file. An incorrect callback state returned 400. |
| Default demo without `.env` | Both documented commands succeeded. STOW completed. Alice received 200 for Patient A and MR study A, 403 for both B requests. |
| Custom demo | The same grants and denials held with the custom ports and realm, `/clinical/r4/` and `/clinical/images/`. Private Docker aliases supplied `identity`, `decisions`, `callback`, `policy-engine`, `records`, `record-reader`, `images` and `image-reader`. Explicit URLs had final slashes. The issuer, audience and authorized client matched. Changing just the expected issuer returned 401 on both servers. Restoring it restored the expected outcomes. |
| [Clinical path checks](tests/test_deployment.py) | Both demos passed direct read, instance `$meta`, form search, search and history continuations, Bundle entries, repeated QIDO fields, retrieval links, metadata and private route rejection. The alternate demo also rejected old roots and passed create, Location, version read, history, delete, STOW and WADO via the returned URL. |
| Validation and isolation | Standalone container checks rejected invalid ABAC and HAPI ports, a non-HTTP SAPL endpoint, conflicting FHIR and DICOMweb roots and a missing required clinical client. Host login rejected conflicting ports and malformed settings. [Compose checks](tests/check_modes.py) resolved identical test configurations with and without custom deployment settings. |

**All 139 tests passed** with `docker compose -p hc-routing-71de-tests -f compose.test.yaml run --rm --build tests`. The 12 TypeScript and 127 Python results contained each original test exactly once plus four new tests in each language. Python took 263.267 seconds after checking 22 FHIR versions and five instances. The suite published no ports. Python syntax, documentation links and `git diff --check` passed. Policies, attribute mappings and the dependency lockfile matched the baseline.

### Size and boundaries

Physical lines including blanks and comments, from `fae9473` to the working tree. Counts exclude Markdown and the generated npm lockfile. Tests include `compose.test.yaml`. The demo count includes its Dockerfile.

| Component | Before | After |
| --- | ---: | ---: |
| ABAC TypeScript | 480 | 554 |
| HAPI Java | 1,889 | 1,947 |
| Orthanc Python and C | 488 | 520 |
| Setup, shared Python settings and login | 164 | 240 |
| SAPL policies | 79 | 79 |
| Demo | 320 | 327 |
| Tests and support | 2,833 | 3,059 |
| Other configuration and builds | 408 | 488 |
| **Total** | **6,661** | **7,214** |

The integrations can address a separate ABAC process and advertise independent routes. Verification used the bundled versions on private Docker networks over HTTP. Remote installations, HTTPS transport and proxy rewriting were not exercised. The HAPI servlet registration depends on the pinned starter. Orthanc still needs the Python and native plugins, its local callback and the same-process C hook. Fixed image paths for secrets, mappings and persistent data remain container mount contracts. Neither integration is packaged for drop-in installation.

## Host login utility

The login utility moved from Docker Compose to [tools/login.py](tools/login.py). It runs on the host with Python 3.9 or later and uses only the standard library. Applications and OAuth-compatible clients can sign in directly with Keycloak using the registered redirect URI and S256 PKCE.

To obtain a JWT access token for normal mode with this optional utility, run `$TOKEN = python tools/login.py` in PowerShell or `TOKEN=$(python3 tools/login.py)` in Bash. The login URL goes to stderr and only the token goes to stdout.

The utility connects to `localhost:8180` and listens on `127.0.0.1:8765` for up to three minutes. Set `KEYCLOAK_PORT` and `LOGIN_PORT` in the repository's `.env` file or override them in the environment. Normal setup still uses `LOGIN_PORT` to register the callback on first start. All three deployments work without [tools/](tools/). The [clinical request examples](README.md#make-the-first-fhir-request) still use the private curl service.

**Verification.** All three Compose configurations passed validation and [deployment checks](tests/check_modes.py). With all profiles enabled, removing the login service was the only change to the resolved configurations. Two isolated normal deployments without `tools/` accepted clinical tokens obtained on the host using the default ports and ports 18180 and 18765. A synthetic Patient create returned 201, a read returned 200 and a read without a token returned 401. Invalid callback state returned 400. Environment overrides, PowerShell token capture and the three-minute timeout also passed.

## Separate deployment modes

The [README](README.md) contains the current commands. This milestone supersedes the demo-by-default startup instructions in section 8 of the original [MVP specification](HEALTHCARE_ABAC_MVP.md) and the historical results below.

### Decisions

- Each mode has one Compose entry point. All three extend the common services in [compose.base.yaml](compose.base.yaml). The old override files are gone. Normal and test volumes have mode-specific names under the Compose project. Demo retains the old project-scoped volume keys. An earlier demo can reopen its volumes with its original project name.
- [Setup](setup/initialize.py) prepares storage, the healthcare realm, roles, PKCE client, server keys and confidential reader accounts. Normal mode generates one temporary Keycloak administrator password for the master realm. It creates no application users. Setup checks its completion marker and matching credentials before reuse. Keycloak imports once. The ABAC service takes its issuer port from the same setting as Keycloak. Automation clients and test claims are enabled only by the modes that use them.
- The private curl client reaches HAPI and Orthanc on a separate internal network. Their clinical listeners also serve private attribute routes. Keeping those ports unpublished avoids a gateway or host access to those routes. The only continuous host binding in normal and demo modes is Keycloak on loopback.
- [Demo setup](demo/setup.py) generates the synthetic accounts and fixed-ID FHIR input. Public POST assigns IDs and PUT requires an existing record. The [import listener](demo/ImportResources.java) therefore runs only in demo and test builds, before request admission, using the existing HAPI storage calls. Normal HAPI has no fixture reader or marker requirement.
- Orthanc no longer imports files or accepts unchecked instances during startup. The [archive loader](demo/seed.py) submits authorized STOW requests as the two clinicians and checks each report. Demo startup waits for this job and keeps the original archive marker. The test runner uploads after the temporary stores are ready and verifies the expected instance set. No policy, clinical admission, timeout, lookup cache or automatic retry was added or relaxed.

### Verification

Verification used Docker Desktop with Linux containers, Compose v2.31.0-desktop.2 and one build at a time on the 8 GB laptop. Clean source copies included current tracked and untracked sources, excluded ignored files and kept the existing working tree and index intact. Only disposable synthetic records were used. No load or sustained performance run was made.

**Normal.** Ran `docker compose up -d --build --wait` without `demo/`, `tests/` or service test directories. All readiness checks passed. The healthcare realm had no human users, the clinical client had password grants disabled and both reader service accounts were enabled. The bootstrap password established master access. A permanent master administrator took over and removed the temporary user. The acceptance check used Keycloak's admin API for these operations and for assigning healthcare realm roles.

The login helper completed the actual authorization code exchange with a local HTTP client following Keycloak's form and redirect. The first client simulation needed browser-style handling of secure localhost cookies. An application administrator saw empty system history. The stopped Orthanc index had zero instances. The README Patient POST returned 201, GET returned 200, no token returned 401 and an unassigned user received 403. Native Orthanc access and administrator-only QIDO both returned 403.

After `down` and another build and start with `KEYCLOAK_PORT=18180`, the service key checksum, two acceptance users and sole Patient version matched. The temporary master user stayed deleted. The Organization, Practitioner and PractitionerRole examples each returned 201. The newly affiliated clinician signed in and received 200 with an empty QIDO list. The offline archive count remained zero. Image inspection found the 24 normal HAPI classes, seven ABAC sources and compiled modules, five Orthanc modules and native plugin, and only the initialization script in the setup application directory.

**Demo.** Ran both README commands without the root `tests/` directory. Compose waited for successful STOW completion. On this Compose version `run --build demo` also rebuilt dependencies and restarted services. The original demonstration returned 200 for Patient A and MR study A, 403 for Patient B and MR study B. Initial history matched all 18 version-one resources, and QIDO matched the five expected instance UIDs. The login helper and Bob query worked. Nancy's Organization request changed from 403 to 200 and back to 403 as the example rule was added and removed in the disposable checkout.

After editing a phone number and uploading an MR instance, recreated the demo with `down` and `up -d --wait`. The client returned all four expected statuses again. The same service credentials, 19 precise FHIR history entries including the edited Patient at version 2, six distinct SOP Instance UIDs and all 740 bytes of the extra MR instance survived.

**Tests.** Existing Docker resources used the documented test project name. Validated that configuration and ran `docker compose -p healthcare-abac-modes-tests -f compose.test.yaml run --rm --build tests` to avoid touching those resources. All **131 original tests passed**. The eight TypeScript tests and 123 Python tests matched the original test names exactly once. The test case files and assertions were unchanged. Python took 259.170 seconds after verifying 22 version-one resources and five expected SOP Instance UIDs.

**Isolation.** Docker reported temporary mounts for both test clinical stores and no published test ports. The service key checksums differed across the three projects. Hashing the paths and contents of every file on the seven stopped normal volumes and eight stopped demo volumes before and after the suite showed no changes. Separate temporary filesystem checks verified first setup, repeated setup, recognition of the earlier empty demo marker and failure on mismatched keys or missing setup state. No existing user volumes were opened for migration.

All four Compose files validated. [Deployment checks](tests/check_modes.py) also compared resolved mounts with the same explicit project name. Python parsing, documentation links and `git diff --check` passed. The original SAPL files and npm lockfile matched the baseline.

### Size

Physical lines of the working tree including blanks and comments. The baseline includes the uncommitted repository reorganization already present at the start of this milestone. Tests include their Compose file and service test directories. The build category includes the other Compose files, project settings and shared configuration. Documentation and the generated npm lockfile are excluded.

| Component | Before | After |
| --- | ---: | ---: |
| HAPI, Orthanc and ABAC service sources | 2,885 | 2,857 |
| SAPL policies | 79 | 79 |
| Normal setup and login | 0 | 148 |
| Demo directory | 279 | 320 |
| Tests and support | 2,768 | 2,837 |
| Other configuration and builds | 287 | 412 |
| **Total** | **6,298** | **6,653** |

### Remaining limitations

This is a local HTTP deployment using Keycloak development mode. Docker operators can read the credentials. The normal client uses a temporary loopback redirect. Supporting direct host clients would require separating the clinical and private routes. The fixed-ID loader depends on HAPI startup ordering. The existing [clinical limits](README.md#limits) and the possibility of intermittent 503 responses remain. The original demo specification and earlier results below describe their respective milestones.

## Earlier MVP milestones

Implemented H1–H3, H5 and M1–M8. Verification used the working tree on Docker Desktop with Linux containers and Compose v2.31.0-desktop.2. The demo and test projects have separate credentials and storage.

- Regression tests against the previous images reproduced PATCH disclosure before authorization, ambiguous decisions, mismatched Patient lookups, inactive Practitioner access, lost QIDO fields and incorrect STOW reports.
- `docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests` passed 5 TypeScript and 67 Python tests with the demo running. They include real SAPL policy reloads for Organization and Condition, the same-token membership change, rollback, storage checks, PKCE, dependency failures and concurrent requests. The truncated multipart test uses an in-memory HTTP response.
- The expanded suite exposed acceptance of missing mandatory Observation fields. HAPI's R4 definitions now identify the required fields. An unexpected Observation denial did not recur in the targeted rerun or either full run.
- To simulate an interrupted test, I left a CareTeam inactive and confirmed a nurse was denied. I repeated the suite with `run --rm --no-deps unit` and `run --rm --no-deps tests` in the same test project. Both clinical containers restarted in place with fresh temporary storage. Both runs started with 22 FHIR versions and five DICOM instances. All 72 tests passed again.
- `docker compose -p healthcare-abac-check up -d --build --wait --wait-timeout 300` started the demo with only Keycloak published on 127.0.0.1:8180. The first demo request returned 503 during concurrent builds. A repeat succeeded. The cause of this and the earlier Observation denial is unconfirmed.
- After editing a Patient and uploading an MR instance, I ran `docker compose -p healthcare-abac-check down`, repeated the startup command and ran `docker compose -p healthcare-abac-check run --rm --build demo`. Both FHIR and DICOMweb returned the expected 200 and 403. Separate reads confirmed the edited phone number, version 2 and byte-identical MR data.

## H4 phases 2 and 3 · HAPI FHIR 8.12.0

The isolated phase 1 prototype passed all 26 probes before its retirement in Phase 7. It demonstrated authorization before JSON Patch evaluation, independent response checks, no-op updates without a precommit hook and native reference resolution. Filtering before pagination and rollback on mixed reads needed adapters. The experiment also exposed missing mandatory fields, early version conflicts, create-on-update in Bundles and plain batch GETs reported as VREAD.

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

Removed the root Bundle dispatcher, `Bundles`, `Interactions`, `BundleReads`, manual reference substitution, application JSON Patch execution and the thread-local write tracker. Phase 4 page selection now runs through the same provider bindings for direct and Bundle reads. Remaining compatibility code validates supported entry shapes, pins versions, checks read-only transaction statuses, suppresses diagnostic outcomes, normalizes weak ETags and coordinates mixed transactions. The prototype was kept separate until Phase 7.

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

The MVP HAPI image and separate H4 experiment built successfully. The experiment was compiled only. The retry hook is present only in the isolated test image.

### Remaining limitations

- HAPI must parse the whole request before per-entry batch handling. Invalid Bundle structure can reject the request. Transactions reject repeated writes to one existing target. A pending change conservatively blocks external lookups for the affected type unless the lookup only checks existence and the write is an update. This can reject transactions involving unrelated resources of the same type.
- Searches support basic parameters, one-hop named includes and reverse includes. History supports `_count`. Pages reflect live data and policy changes. Continuations are local to the server and token, expire or can be evicted, and must be followed with GET. Each request scans up to 500 candidates plus a lookahead for overflow. Filtering and current-version checks can exhaust the time or lookup budget before that limit.
- The strict R4 parser is supplemented by required top-level element checks. Full profile validation, XML and FHIRPath Patch remain outside the supported interface. JSON Patch cannot replace the root or resource identity.
- Clinical requests were serialized at this milestone. FHIR and Orthanc reads are independent. Membership changes cannot revoke transfers already underway. The retry test covers repeated preparation before execution. It does not simulate a database failure after a write. See [Phase 6A](#h4-phase-6a) for the experiments and [Phase 6B](#h4-phase-6b) for the implemented limits.

### Implementation size

Physical lines including comments and blanks, counted from the working tree. Application code totals 2,827 lines. Test support includes `compose.test.yaml`, `tests/`, `hapi/test/` and the TypeScript tests. The H4 experiment (1,125 lines) and generated npm lockfile (1,485 lines) are excluded.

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

**Experimental only.** The Phase 6A comparison used the existing isolated test stack, synthetic fixtures and a disposable copy of the HAPI 8.12.0 integration. No application code, policy, timeout, dependency or regression test changed. The main implementation still serialized clinical requests at this milestone.

### Runtime and request budgets

- The running HAPI process reported HikariCP 5.1.0 with 10 maximum connections, 10 minimum idle and a 30 s acquisition timeout against file-backed H2 on test tmpfs. Tomcat 10.1.59 reported 10 core and 200 maximum worker threads, 8,192 connections and an accept backlog of 100. The HAPI JVM saw two processors and a 520 MiB maximum heap. Docker reported eight logical CPUs and 3.75 GiB RAM.
- [FhirRequestFilter](hapi/src/FhirRequestFilter.java) authenticated before its 12-slot, fail-fast clinical semaphore. Its fair mutex had a 15 s timed acquisition and covered response flushing. In the experiment a fair `ReentrantReadWriteLock` shared GET and form POST search. Other clinical requests took the exclusive side, including read-only batches and transactions. The authenticated private attribute endpoint bypassed both gates in both modes.
- [Authorization](hapi/src/Authorization.java) starts the 30 s budget before authentication. Up to 1,500 ABAC calls including authentication are shared across the whole request and its Bundle entries. Lock waiting consumes elapsed time. Each outbound call uses at most 10 s or the remaining budget, with a 2 s connect timeout. The budget is checked at calls and does not forcibly cancel HAPI, database work or socket writes. Each private callback is another HTTP request with its own authentication, worker and database access. ABAC gives a reader call 3 s and a SAPL call 7.5 s. A pool wait can outlive those calls.

### Warm comparison

One application stack ran on the development laptop. Both modes used identical instrumentation, fixture data, proxy, SAPL policies and admission settings in the same JVM. No builds ran during measurement. Each mode and load level had eight warm-up reads, then two 24-request windows in opposite mode order. All 384 timed requests were nurse GETs of `Patient/a` with membership checks. Each generated three private attribute requests and five HAPI-to-ABAC calls including callback authentication. Each response was checked for the expected Patient. Each measurement window included samples of JVM CPU, heap use and the lock queue.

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
- Concurrent GET and form searches returned different authorized Observations and Patient includes to two users. Two reverse-include requests and three forward-include requests simultaneously replayed their respective continuation. Owner results and replay matched, with no total or extra next link. A different token received 403. The cursor cache is separate from the lookup cache. [AuthorizedPages](hapi/src/AuthorizedPages.java) binds up to 500 live continuations for 120 s to the original search and token fingerprint. Each replay uses a fresh lookup scope and its own copy of the seen IDs. Two simultaneous system-history continuations returned the same version and issued distinct, independently usable next links.
- During two continuous nurse read streams, a queued CareTeam PUT acquired the lock before three later readers. Its 247 ms wait included an intentional hold. The streams completed four and five successful reads before denial. After removal the same token received 403, then 200 after restoration. In mixed transactions paused after nested writes, an independent reader saw the original committed membership and clinical reads stayed queued. A failed explicit read returned 403, preserved the original stored version and allowed the waiting nurse read. Successful commit returned the new CareTeam to the in-transaction GET, advanced storage once and denied the waiting read.
- A read-only batch held the exclusive lock with 11 queued reads. A thirteenth clinical request returned 503 and a private callback returned 200. Interrupting a queued thread returned **400** through the existing exception mapping. Closing a client before the decision still led to server-side release. A failed team lookup and a stalled authorization returned 503 after 0.23 s and 10.03 s respectively. After each scenario all 12 slots and ten idle connections returned, with no lock or DB waiters or active callbacks, and another nurse read succeeded. Client disconnect did not establish immediate cancellation.
- [LookupScopes](abac-service/src/lookup-scopes.ts) binds a scope to the server and token fingerprint, with 256 distinct FHIR lookups per scope. The 500-scope limit and fixed 30 s expiration are shared by FHIR pages and DICOM queries. After a quiet interval, 500 distinct scoped decisions through real ABAC and SAPL took 7.25 s at up to eight clients. The next scope and a real HAPI search returned 503 without results. Reuse by the same caller and unscoped authorization succeeded, another caller received 401 for that scope, and direct FHIR read succeeded. At 30.78 s the other caller could create that scope afresh and a HAPI search succeeded. The 500 requests measured creation of scopes directly at ABAC. Only the follow-up FHIR requests traversed HAPI. A sustained average above about 16.7 new scopes/s exceeds the retention capacity, and bursts can fill it sooner.

### Regression verification

**All 117 existing tests passed** in the isolated `healthcare-abac-phase6a` project. Eight TypeScript tests ran separately. After the probes, both clinical containers were recreated on fresh temporary storage. The shared-read flag was present. The runner verified 22 FHIR versions and five DICOM instances, then passed all 109 Python tests in 314.825 s. Afterwards HAPI reported all 12 slots free, ten idle connections, no lock holders or waiters and no active callbacks. The serialized comparison covered the capacity probes and benchmark. The full integration suite ran on the experimental shared model.

### Phase 6A recommendation

Use the fair read/write lock with the same scope through flush, the existing timed acquisition, independent callbacks and exclusive writes and Bundles. Start with **four concurrent clinical admissions** using the existing semaphore, keep Hikari at ten and leave HTTP workers, timeouts, decision budgets and cache limits unchanged. Four readers improved median latency and throughput without sampled pool waits. Eight filled the pool, and the current 12 slots can admit more readers than there are connections. The ten-reader demonstration isolates this application constraint even with spare HTTP workers. Avoid sizing from the fastest short window.

The experiment kept 12 slots to compare like with like. A four-slot gate would reject the fifth simultaneous clinical arrival with 503, including a writer. Lock fairness protects admitted writers only. Verify this overload trade-off before adoption. The probes did not cover prolonged saturation, every mutable HAPI search parameter, large pages, simultaneous DICOM load, multiple server instances or another database. Keep the existing fresh authorization and independent page selection per replay. There is no demonstrated need for per-cursor locking in the tested cases.

## H4 Phase 6B

[FhirRequestFilter](hapi/src/FhirRequestFilter.java) now uses a fair `ReentrantReadWriteLock`. GET and form POST search share the lock. All writes, batches and transactions are exclusive, even when a Bundle contains only reads. The existing HAPI route and media checks still apply. The lock spans the HAPI chain through response flush. [Storage](hapi/src/Storage.java) retains `setBundleBatchPoolSize(1)` so individual batch entries remain serial.

The former 12 clinical slots are split into **four for reads and eight for writes and Bundles**. Two fail-fast semaphores preserve the total bound and let a writer reach the fair queue with four active readers. Waiting requests count against their own group. A full group or a 15 s lock timeout returns 503. The filter handles interruption during lock acquisition as a cancelled request and returns 503. Private attribute callbacks still authenticate separately and bypass both semaphores and the lock.

The change adds eight lines of application code, all in the filter. No change to connection or worker settings, authorization budgets, timeouts, SAPL policies, Orthanc or dependencies was required.

### Regression results

**All 125 tests passed twice** in the isolated `healthcare-abac-phase6b` project using `compose.test.yaml`. Each run started with 22 FHIR versions and five DICOM instances. Eight TypeScript tests passed separately. The Python runs took 281.880 s initially and 288.616 s after the interrupt correction. Both passed all 109 previous test names plus eight new tests. The permanent tests synchronize through the existing [test proxy](tests/faults.py). Both runs used the regular test image without the experimental sampler.

- [Admission and recovery](tests/test_clinical_concurrency.py) held four read decisions across users and versions. An extra read received 503. Of nine conditional CareTeam writes, eight were admitted and one received 503. One write succeeded and seven returned 412. Storage advanced exactly once. Read-only batches and transactions excluded clinical reads. Four concurrent metadata reads succeeded after a failed membership lookup and a disconnected client.
- [Page isolation](tests/test_concurrent_pages.py) exercised overlapping GET and form searches and concurrent reuse of the same search and history links. Includes and reverse includes matched the caller's permissions. A different caller received 403. History skipped a hidden version and returned the expected original resource.
- [Mixed transactions](tests/test_concurrent_transactions.py) paused explicit GET authorization after nested writes. A private lookup saw the old committed membership. After successful commit the explicit GET matched storage and the waiting nurse was denied. A failed explicit read rolled back the update, preserved the exact original resource and allowed the nurse to read with the same token.

### Instrumented checks

The separate probe build observed the MVP's lock and semaphores. The running HAPI process reported four read slots, eight exclusive slots, Hikari maximum and minimum idle of ten, a 30 s connection acquisition timeout, Tomcat core and maximum workers of ten and 200, two JVM processors and a 520 MiB heap. The 30 s authorization budget, 1,500 ABAC calls per request, 256 distinct lookups per scope and 500 scopes for 30 s remain unchanged.

The first build restored the interrupt flag while handling an interrupted lock wait. The HTTP client observed a closed connection with no response. Ending the cancelled request at the servlet boundary without re-interrupting the Tomcat worker let the same probe receive a 503 OperationOutcome. The interrupted batch had released its exclusive slot while the original writer was still waiting.

Four nurse reads parked at storage pre-access held four connections. A CareTeam PUT reached the fair queue and a private team lookup completed. On freeing one read slot, a later nurse read joined the queue behind the PUT. All four original reads succeeded, the PUT acquired the lock before the later read, and the same token then received 403. Restoring membership restored access. Two batch GETs reached pre-access in sequence on the same exclusive request thread. The mixed-transaction probe observed a queued clinical reader, the original committed membership on the private endpoint, and the correct permission after rollback and commit. Each scenario ended with 12 free slots, ten idle connections and no queued threads or active attribute callbacks.

### Phase 6B measurements

The same i7-7700HQ laptop with 8 GB RAM and a 3.75 GiB Docker VM ran one stack at a time. Builds finished before warm-up. The table shows two runs of the corrected filter, each with eight warm-up reads per level, two 24-request windows per level and 480 sustained reads at four clients. Each nurse GET of `Patient/a` used a fresh connection, real SAPL decisions and private callbacks. The original CareTeam participants had been restored after the transaction probes. Rates count successful responses over the entire interval. Latencies cover successful responses only. Each window also recorded timings for all responses, CPU use and connection counts.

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

**Two unexpected 403 responses were untraced.** One occurred in each of the two 480-request sustained runs above, while the nurse was a member and no writer was running. The benchmark correctly failed its all-success assertion in both runs. The logs did not identify the failing decision. The first run counted three callbacks per request overall. The second was two callbacks short of that expectation. These aggregate counts cannot establish the cause. Neither denial was counted as overload or treated as a successful read. The [follow-up investigation](#phase-6b-refusal-investigation) reproduced a failure mechanism consistent with both counts.

The direct lookup probe saw 1,000 identical Practitioner results and 1,000 identical CareTeam results with four clients. With temporary test-proxy diagnostics, two further 480-read windows and a separate 1,440-read check all succeeded. The last window recorded one sampled pool waiter, with no request failures. These follow-ups did not reproduce or resolve the two denials. The initial benchmark before the interrupt correction had also passed all 480 reads. No retry or authorization fallback was added.

The limit applies after authentication and reserves no worker or database connection for any one request. A ninth simultaneous exclusive request can still be rejected. Fairness applies once a request joins the queue. A locked response can delay another request past its deadline. Disconnect cleanup does not imply immediate cancellation. The measurements used synthetic data on one HAPI instance and H2. Large searches, long-running transfers, unusual search parameters, competing DICOM workloads and other databases remain unmeasured.

## Phase 6B refusal investigation

**Reproduced and corrected a failure classification defect.** SAPL returned a normal-looking `DENY` after a required lookup failed or while the callback was still running. ABAC accepted it as a policy denial. The replay produced this behavior in both lock modes. The original requests were untraced, so their individual causes remain uncertain.

In the original Phase 6B measurements, both four-client windows had 479 successes and one refusal. The differences between ABAC calls and attribute requests were both 960 (2,400 − 1,440 and 2,398 − 1,438). Those counters have no per-request correlation. **If** all 479 successes each needed three callbacks and the counters covered exactly those requests, the refusals would have used three callbacks and one respectively. A failed Practitioner match could short-circuit after one. A negative membership result, SAPL denial or failed outgoing verification could follow all three. No original trace distinguishes these explanations.

### Diagnostic coverage

The investigation used disposable builds of HAPI and the ABAC service. The test proxy forwards a random request ID. The trace links clinical and reader authentication, HAPI access and final verification, ABAC lookups, the SAPL decision request and its separate HTTP attribute callback. ABAC restores the correlation ID from the per-decision callback closure and records the SAPL response before mapping it to an application decision. This observes the SAPL boundary and the actual membership predicates. It cannot explain the PDP's internal rule evaluation. Traces contain status codes, stages, timings, counts, flags and fixed labels. They omit credentials, capability URLs, user and resource IDs and payloads.

Direct reads use a new `Lookups` instance for each decision. They supply no page scope, so the 500-scope limit does not apply. HAPI's `Storage.search` uses synchronous bounded JPA searches and disables persisted search result reuse. Authentication, authorization deadlines, default denial, business policies and response verification were unchanged. No failed request was retried.

### Paired sustained comparisons before the correction

One isolated stack on the same laptop ran both lock configurations in the same HAPI JVM. The runner switched modes only between completed groups. The serialized mode used the former fair mutex with 12 admissions. The concurrent mode used the Phase 6B fair lock with four read and eight exclusive slots. A single nurse token per comparison covered both modes and resources. Each comparison warmed up at one, two and four clients, then used four clients with 480 GETs per window. The order was reversed across resources and comparisons. Between comparisons, two cycles of removing and restoring membership each produced the expected denial followed by a successful read with the same token. There were no writes during the timed windows. The runner checked the Practitioner, Patient, Observation, CareTeam and SAPL files against each comparison's starting snapshot after each window.

| Resource | Mode | HTTP 200 per run | Reads/s, runs 1 / 2 | Median ms, runs 1 / 2 | p95 ms, runs 1 / 2 |
| --- | --- | ---: | ---: | ---: | ---: |
| Patient | Serialized | 480 / 480 | 5.62 / 4.59 | 671.1 / 784.2 | 924.7 / 1,462.2 |
| Patient | Concurrent | 480 / 480 | 11.61 / 12.15 | 312.4 / 309.4 | 493.4 / 421.0 |
| Observation | Serialized | 480 / 480 | 5.60 / 5.06 | 666.0 / 681.5 | 940.5 / 1,028.6 |
| Observation | Concurrent | 480 / 480 | 13.13 / 12.94 | 303.6 / 304.7 | 407.6 / 418.6 |

All **3,840 timed reads and 96 warm-up reads** returned the requested resource with HTTP 200. Every successful trace showed one exact Practitioner match, an existing Patient, one CareTeam, positive membership, a SAPL permit and successful final verification. The concurrent windows reached four lock holders. Across 119 Docker snapshots during portions of these comparisons, the six long-lived containers peaked together at 1,733 MiB and 669% CPU (100% per logical CPU). HAPI reached 812 MiB. No container restarted or reported an OOM kill. These samples exclude the host and test client and cannot rule out brief resource pressure. The timings include tracing overhead and are specific to this machine.

### Replaying Phase 6B including the eight-client bursts

On fresh fixtures, each mode ran Patient groups at one, two, four and eight clients (eight warm-ups per level and two passes of 24 per level), immediately followed by 480 four-client reads. The concurrent eight-client groups produced 28 expected admission 503s including warm-up. No other short group failed. The runner failed the sustained comparison as intended.

| Mode before correction | HTTP 200 | HTTP 403 | HTTP 503 | Successes/s | Median ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Concurrent | 477 | 3 | 0 | 12.80 | 245.5 | 493.4 |
| Serialized | 477 | 3 | 0 | 3.11 | 942.4 | 3,487.4 |

Latencies include all responses. There was no fault injection or writer during these windows. Authentication succeeded on all six refused reads. All six reached SAPL and received HTTP 200 with `DENY` after 3.06–3.80 seconds. HAPI enforced ABAC's denial before outgoing verification.

- In concurrent mode two Practitioner lookups and one Patient existence lookup failed in the attribute callback before ABAC completed the decision. In serialized mode one Practitioner lookup failed similarly. The trace showed 3.00–3.74 seconds in the attribute handler and one row reported by each affected provider. The initial probes recorded the failed lookup stage without the exception type.
- In the other two serialized cases ABAC recorded the decision **before** the callback completed. Both callbacks eventually found one exact Practitioner, an existing Patient and positive membership. This is different from a valid negative membership result.
- These failures did not require concurrent clinical reads. Their occurrence after the eight-client bursts does not establish that the bursts caused them. The six services reported no OOM kills or restarts. The source of the individual delays is unresolved.

### Controlled failures and correction

Delaying a real Practitioner or CareTeam response by 3.5 seconds reproduced both the one-callback and three-callback patterns. Delaying each of two successive reads by 1.9 seconds let membership evaluate to true after SAPL had already denied. With real SAPL, all three cases produced 403 for both the nurse reading Patient and the clinician reading Observation. In the two chained cases, ABAC received `DENY` in 3.02–3.03 seconds and recorded positive membership after 3.99–4.10 seconds. This establishes ordering at ABAC, without identifying a specific timer inside SAPL.

The earlier Observation incident predates the native HAPI read path and shared clinical lock. Its policy already used `careTeam` in commit `e8cd656`. Patient uses its ID and Observation uses `subject.reference` to identify the Patient. Both then depend on the same Practitioner, Patient and CareTeam reads. The controlled reproduction makes a shared failure mechanism plausible. There is no trace linking that historical event or the two original 403s to a particular callback.

In [ABAC authorization](abac-service/src/main.ts), each decision now counts started attribute callbacks and subtracts only successful completions. A valid false or empty result counts as answered. A failed or pending callback invalidates the response immediately, returning 503 through the existing evaluation-failure path. The count belongs to a single decision, even within a shared lookup scope. No waiting, retry, extra lookup, policy change or access fallback was added.

[Two new integration tests](tests/test_failures.py) failed in all six subcases before the change. In addition to real delays, the test proxy forced a well-formed denial or permit after a real failed callback. The simulated denial yielded 403 on a direct read and 200 on search. The simulated permit yielded 200 on both. The permit case is a test of failure handling. A real permit after a failed lookup was never observed.

### Verification after the correction

All six controlled delays returned 503 with one unanswered callback and raw SAPL `DENY`. The two chained cases later recorded positive membership. The four single-response delays recorded reader timeout exceptions. Both focused tests passed, including denial and permit after callback failure on direct reads and searches. These injected responses were kept separate from the timed workload.

| Mode after correction | HTTP 200 | HTTP 403 | HTTP 503 | Successes/s | Median ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Concurrent | 478 | 0 | 2 | 12.40 | 267.9 | 495.4 |
| Serialized | 480 | 0 | 0 | 6.04 | 629.5 | 759.3 |

The same Phase 6B replay still **failed its all-success check**. Both sustained 503s followed SAPL denials with one callback outstanding. Both eventually recorded true membership. A separate single-client group in concurrent mode saw one 503 with a CareTeam timeout and the same raw denial. All three requests had three provider calls. Another 28 admission 503s were expected at eight clients. There were no unexpected 403s across the 1,408 requests. These are separate runs with variable latency. The correction distinguishes evaluation failure from policy denial and does not remove the underlying delays.

A Windows memory sample during the corrected replay showed about 469 MiB free out of 7.84 GiB. The six Docker services together peaked at 1,654 MiB across 80 samples, without a reported OOM kill or restart. Host pressure, service scheduling and the test proxy may contribute to latency. The traces do not establish which one caused a specific delay.

The six fixture controls and twelve calibration cases also passed. They distinguished failed authentication, missing, inactive and ambiguous Practitioner resolution, missing Patient and CareTeam data, negative membership, SAPL denial and evaluation failure, HAPI rejection before a decision and final response rejection after a permit. The missing Patient attribute was tested directly through ABAC because HAPI masks a missing read target as 403 before authorization. A clinician's 24 Observation reads before removal and 24 after restoration all succeeded. The intervening read was denied for negative membership using the same token.

The guard can detect only callbacks started at ABAC before a decision is processed. A PDP failure presented as an ordinary denial without such a callback would be indistinguishable from a genuine denial at this boundary. Late completion never reopens a decision. No changes were made to SAPL, the clinical lock or the timeout and capacity settings.

**All 127 regression tests passed** with the ordinary `compose.test.yaml` images, without the diagnostic hooks. The eight TypeScript tests and 119 Python tests include all 125 baseline names and the two new cases. The Python suite started with 22 FHIR versions and five DICOM instances and completed in 253.873 seconds. The isolated project and its volumes, including the diagnostic events, were removed after verification.

## H4 Phase 7 · Final cleanup and verification

The MVP uses HAPI FHIR R4 8.12.0 for request routing, parsing, CRUD, JSON Patch, JPA searches and history, include expansion, versioning, Bundle processing, reference resolution and response serialization. The cleanup kept the native providers. There was no second application CRUD or Bundle executor left to remove.

### What remains in the integration

- [FhirRequestFilter](hapi/src/FhirRequestFilter.java) authenticates requests and separates private readers from clinical admission and locking. It checks the HTTP method, size and unsupported overrides before dispatch. [FhirAuthorization](hapi/src/FhirAuthorization.java) checks the actual HAPI interaction and connects the lifecycle hooks. HAPI's JSON parser is strict. The integration checks for duplicate properties and missing mandatory top-level fields.
- [Authorization](hapi/src/Authorization.java) distinguishes required grants from optional reads. [WriteChecks](hapi/src/WriteChecks.java) belongs to the interceptor. A successful prepatch read check cannot authorize the subsequent change or its returned representation. The precommit comparison, in-transaction readback and final outgoing checks run at different times and guard different values. [Changes](hapi/src/Changes.java) now separates same-length edits and moves from insertions and removals.
- [Storage](hapi/src/Storage.java) shares bounded JPA searches between attribute reads and include expansion. [AuthorizedPages](hapi/src/AuthorizedPages.java) and [PageQuery](hapi/src/PageQuery.java) filter before pagination, independently check includes and historical versions and reauthorize continuations. Raw offsets or native totals could expose hidden rows.
- [FhirProviders](hapi/src/FhirProviders.java) validates supported Bundle entries and coordinates mixed transactions. HAPI runs native transaction GETs after commit. The outer Spring transaction keeps explicit read failures capable of rolling back writes. HAPI 8.12 still needs the ordinary batch GET classification correction, original client version preservation, weak ETag formatting and removal of unsafe diagnostic outcomes.

### Experiments and regression coverage

Removed the 26-probe H4 prototype and the old Phase 6 sampler, lock alternatives and one-off scripts. Phase 7 retained the benchmark data, isolated trace build, delay controls and workload replay scripts. These were subsequently archived outside the repository. No new performance testing was run.

Four permanent cases cover authorized JSON Patch evaluation failures in Bundles, independent read permission for the version returned by PATCH, simultaneous history replays with usable successor links and slot recovery after interrupting a queued Bundle. The test-only HAPI listener interrupts the actual waiting thread. Its storage hook checks that Bundle resources reach pre-access on the exclusive lock holder. The normal HAPI build excludes this and the batch retry hook. The demo and setup client stage excludes the failure proxy and test policies.

### Acceptance evidence

Verification used Docker Compose v2.31.0-desktop.2 and a clean checkout made with an isolated Git index and `git checkout-index`. This included the uncommitted changes and new source files and excluded ignored working files. The main index was untouched. Compose parallelism was limited to one. The first test build exposed a missing classpath entry for the new listener. Adding `/classes` to the test compiler classpath fixed it before both runs.

Ran `docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests` twice in the same project without a volume reset between runs. Both runs passed every one of the original 127 tests and all four additions.

| Run | TypeScript | Python | Python time | Starting fixtures |
| --- | ---: | ---: | ---: | --- |
| Demo stopped | 8/8 | 123/123 | 269.175 s | 22 FHIR versions, 5 instances |
| Demo running with edits | 8/8 | 123/123 | 280.566 s | 22 FHIR versions, 5 instances |

[The runner](tests/run.py) compared the full set of resource types, IDs and version IDs with the expected version 1 fixtures, and the set of SOP Instance UIDs with the generated DICOM files. This checks identity and version, without assuming that generated credentials or timestamps repeat.

- The eight demo and nine test volumes had no names in common. The test project published no ports. Only Keycloak was published in the demo, on `127.0.0.1:8180`. The demo client had no test credential file.
- The three README example requests returned 200. The login helper, status, logs and test cleanup commands worked. Adding and removing the sample Organization policy changed Nancy's access from 403 to 200 and back to 403 without a rebuild.
- Image inspection found no test listeners or traces in HAPI and no diagnostic code in the ABAC service. Orthanc had the five application scripts. The demo client had only the four runtime scripts. Both refusal instrumentation scripts still applied to disposable copies of the sources. The diagnostic workload was not rerun.
- Ran `docker compose up -d --build --wait` and `docker compose run --rm --build demo` before and after `docker compose down`. Both times Alice received 200 for Patient A and MR study A, and 403 for Patient B and MR study B. An edited phone number at Patient version 2 and the exact bytes of an additional MR instance survived both the parallel test project and the demo restart.

### Phase 7 size and conclusion

Physical lines include comments and blanks. The baseline is the working tree after the refusal investigation. Configuration includes Dockerfiles, Compose and project settings. Tests include their settings, scripts, demo client and fixture setup. Documentation includes the specification, README and progress history. The Phase 7 counts predate archival and include the experimental scripts, notes and CSV files.

| Component | Before | After | Change |
| --- | ---: | ---: | ---: |
| Application | 2,846 | 2,885 | +39 |
| SAPL policies | 79 | 79 | 0 |
| Configuration and builds | 274 | 283 | +9 |
| Tests and support | 2,854 | 2,998 | +144 |
| Documentation | 638 | 680 | +42 |
| Experiments | 2,964 | 756 | −2,208 |
| Total excluding generated lockfile | 9,655 | 7,681 | −1,974 |

HAPI grew from 1,873 to 1,912 lines with more explicit control flow. ABAC remained at 475 and Orthanc at 498. The separate npm lockfile stayed at 1,485 lines.

H4 is complete for the MVP on HAPI 8.12.0. Upgrades must recheck the hook ordering, batch interaction types, version handling and transaction boundaries. The [documented limits](README.md#limits) remain, including a single HAPI instance, live pagination, limited validation and independent FHIR and archive transactions. Intermittent dependency latency can still produce 503. The cleanup left policies, admission limits, pool settings, timeouts, caching and failure behavior unchanged.

## Repository layout

The three services keep application sources under `src/`. [ABAC tests](abac-service/test/), [HAPI test hooks](hapi/test/) and the [Orthanc unit test](orthanc/test/) live with their services. [Demo setup](demo/setup.py) provisions the shared fixtures. [Test setup](tests/setup_tests.py) adds the isolated identities, credentials, policies and fault controls.

The pre-move inventory contained 131 distinct tests. The eight TypeScript tests moved out of the application build. The Python runner discovers one Orthanc unit test and 122 integration tests in separate directories and fails if either directory yields no tests.

### Layout verification

An isolated Git index and `git checkout-index` included new files and excluded ignored files. Compose builds ran one at a time. The application sources (2,885 lines), SAPL policies, attribute mappings and dependency lockfile matched the original files. With fixed synthetic credentials and IDs, the old and new setup scripts produced identical files for both projects.

- `docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests` passed **all 131 tests**. The eight ABAC and 123 Python results matched the original names exactly once. The Python run started with 22 FHIR versions and five instances and took 259.219 seconds. Test sources matched after accounting for the three TypeScript import changes.
- The ABAC suite also passed with `run --rm --build unit`. The Orthanc test passed separately with `orthanc/src/` on `PYTHONPATH`.
- A second checkout omitted the root `tests/` directory. Both README demo commands worked. The account link, login helper and three example requests worked too. Only Keycloak published a port. The eight demo and nine test volumes had no names in common.
- The normal ABAC image contained seven application sources and seven compiled scripts. HAPI had 24 application class files. Only the test image added `BatchRetry` and `LockChecks`. Orthanc had five Python modules, the C plugin and its settings. The demo and setup images contained just the four project scripts and their dependency. The demo had no test credentials.
- Before and after `docker compose down`, the README commands returned 200 for Patient A and MR study A and 403 for Patient B and MR study B. The edited phone number at Patient version 2 and all 748 bytes of an additional MR instance survived the restart.
- The resolved Compose settings preserved the original limits, health checks, networks and clinical storage. Documentation links, file references and `git diff --check` passed.
