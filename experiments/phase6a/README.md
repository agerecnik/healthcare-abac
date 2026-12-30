# Phase 6 concurrency probes

Run from the repository root with only one disposable Compose project active. Use the synthetic test setup. The instrumented image accepts test headers and has synchronization gates. Never publish its ports or use it for clinical data. Finish each command successfully before the next. After an interruption tear down the project and start again.

## Phase 6B final configuration

The normal regression suite uses `compose.test.yaml` without these probes. For separate measurements the `6b` build observes the filter's four read slots, eight exclusive slots and fair lock. It cannot change the lock mode. The measurements use the same test services, timeouts and synthetic data as the regression suite.

```powershell
$stack = @('compose','-p','healthcare-abac-phase6b','-f','compose.base.yaml','-f','tests/overrides.yaml','-f','experiments/phase6a/compose.yaml')
docker @stack --profile test build tests setup faults abac orthanc
docker @stack build --build-arg PHASE=6b hapi
docker @stack up -d --wait --wait-timeout 380 --no-build hapi abac orthanc
docker @stack run --rm --no-deps tests -c "from run import wait_ready,check_fresh_data; wait_ready();check_fresh_data()"
docker @stack run --rm --no-deps tests /phase6a/bench.py
docker @stack run --rm --no-deps tests /phase6a/final.py
docker @stack run --rm --no-deps tests /phase6a/callbacks.py
docker @stack --profile test down --volumes --rmi local
```

`bench.py` detects the final configuration at startup. It runs the same warm-up and two measured windows at 1, 2, 4 and 8 clients, then 480 requests at four clients. At eight clients it reports admitted and rejected responses separately. The successful request rate divides completed 200 responses by the wall time of the entire group. `final.py` checks two batch reads on the same request thread, holds four reads at pre-access, confirms a queued writer, interrupts a second waiter, frees one slot and verifies a later reader queues behind the writer. It also checks mixed transaction rollback and commit while the private reader is active.

The [Phase 6B observations](phase6b.csv) include the initial run before the interruption correction, two runs after that correction and two diagnostic repeats. The corrected runs followed membership changes and restoration in `final.py`. The two diagnostic repeats temporarily logged unexpected lookup counts and non-permit decisions in the test proxy. The CSV completion rate and latencies cover every response including 503. See [the report](../../PROGRESS.md#phase-6b-measurements) for successful requests only. A 403 in a timed nurse read fails the benchmark. Preserve the output when investigating. The independent `callbacks.py` check compares 1,000 private lookups of each type with a reference response.

## Phase 6A comparison

The original measurements preceded the production lock change. The default `6a` build now recreates the old 12-slot admission gate and selectable mutex or shared lock in the disposable source copies. It also reproduces the former 400 response for an interrupted lock wait. Do not mix the two builds in one set of measurements.

```powershell
$stack = @('compose','-p','healthcare-abac-phase6a','-f','compose.base.yaml','-f','tests/overrides.yaml','-f','experiments/phase6a/compose.yaml')
docker @stack --profile test build
docker @stack run --rm --no-deps unit
docker @stack up -d --wait --wait-timeout 370 --no-build hapi abac orthanc
docker @stack run --rm --no-deps tests -c "from run import wait_ready,check_fresh_data; wait_ready();check_fresh_data()"
docker @stack run --rm --no-deps tests /phase6a/capacity.py
docker @stack run --rm --no-deps tests /phase6a/bench.py
docker @stack run --rm --no-deps tests /phase6a/pages.py
docker @stack run --rm --no-deps tests /phase6a/consistency.py
docker @stack run --rm --no-deps tests /phase6a/cleanup.py
Start-Sleep -Seconds 31
docker @stack run --rm --no-deps tests /phase6a/cache.py
docker @stack --profile test down --volumes --rmi local
```

The Compose waits are for starting the Java services. All application deadlines remain unchanged. Teardown removes the project's volumes, including marker files and samples. Run the current [regression suite](../../README.md) separately. Its admission tests require the Phase 6B limits.

In another terminal use `docker stats` during measurements. Include HAPI, Keycloak, ABAC, SAPL, the fault proxy and Orthanc. One fully busy logical CPU is 100%. CPU and memory figures from Docker and the JVM have different scopes. Sampled peaks can miss short spikes.

The [recorded windows](measurements.csv) include the 16 measured groups. The start time is Unix time in milliseconds. HAPI CPU is the change in process CPU time between surrounding samples, including background tasks. The ABAC counter includes authentication of internal callbacks. The callback count includes only authenticated requests that reach attribute retrieval. The [Phase 6A results](../../PROGRESS.md#h4-phase-6a) pool request latencies across the two windows per cell. Averaging the two window percentiles will give a different result.

## Approach

- The Docker build runs `instrument.py` on copies of the test image's Java sources. It fails on unmatched edit sites. With no `/faults/rw` flag the original fair mutex protects all clinical traffic. With the flag present GET and form search use the shared side of a fair read/write lock. Other clinical requests take the exclusive side. The HTTP filter still authenticates first, admits at most 12 clinical requests and holds the lock through response flush. Internal attribute POSTs bypass both gates.
- `Phase6.java` reads the live Hikari and Tomcat objects after Spring startup. It writes runtime settings and counters to the disposable volume. The sampler runs approximately every 20 ms. Only requests with a probe ID can be held, for up to eight seconds. A waiting marker requires the initiating thread to be queued on the Java lock. The transaction gate sits after nested writes and before the first explicit read, inside the outer transaction.
- `capacity.py` holds reads before the read decision, performs an independent private CareTeam search, then releases the callers. `bench.py` uses ungated closed-loop nurse reads with fresh HTTP connections. Each concurrency level gets eight warm-up requests per mode. Two measured passes reverse mode order, with 24 requests per window. Throughput divides completed requests by combined client wall time. Latencies cover sending the request through reading and checking the body. The p95 is the nearest rank across both windows.
- `pages.py` synchronizes readers before dispatch and after fetching candidates. `consistency.py` uses a waiting writer, later readers and an independent private callback while a mixed transaction is open. `cleanup.py` interrupts a queued thread, closes a client socket and uses the existing fault proxy. `cache.py` fills the live ABAC cache with scoped decisions after a quiet interval and checks FHIR behavior at capacity and after expiry.
