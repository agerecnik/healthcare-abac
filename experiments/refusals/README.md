# Tracing intermittent direct-read refusals

Run only in the private synthetic test project, one stack and one client process at a time. The Docker build edits source copies in intermediate stages. The test HAPI image can change lock modes between groups, so never expose it or send unrelated traffic during a run. The ordinary images have no trace hooks. The existing test proxy forwards one extra header.

```powershell
$stack = @('compose','-p','healthcare-abac-refusals','-f','compose.base.yaml','-f','tests/overrides.yaml','-f','experiments/refusals/compose.yaml')
docker @stack --profile test build
docker @stack up -d --wait --wait-timeout 405 --no-build hapi abac orthanc
docker @stack run --rm --no-deps tests -c "from run import wait_ready,check_fresh_data; wait_ready();check_fresh_data()"
docker @stack run --rm --no-deps tests /trace/run.py calibrate
docker @stack run --rm --no-deps tests /trace/run.py concurrent 480
docker @stack run --rm --no-deps tests /trace/controls.py Controls.test_prepare_restored_membership
docker @stack run --rm --no-deps tests /trace/run.py serial 480
docker @stack run --rm --no-deps tests /trace/run.py replay
docker @stack run --rm --no-deps tests /trace/run.py delays
docker @stack run --rm --no-deps tests /trace/controls.py
docker @stack --profile test down --volumes --rmi local
```

The Compose wait applies only to JVM startup. All application deadlines are unchanged. Each timed client authenticates once as the synthetic nurse and uses the same token throughout the comparison. The first argument selects which mode runs first for Patient. Observation uses the opposite order. The second argument is the number of requests **per resource and mode** and must be divisible by four. Warm up at one, two and four clients. Compare four closed-loop clients with the former fair mutex and 12 admissions against the fair read/write lock with four read and eight exclusive slots. The runner waits for each group's completion before switching the flag in the disposable volume. It compares current fixture resources and policy files in memory after each window. No failed read is retried.

`replay` matches the Phase 6B client counts, group sizes and order for Patient. In each mode it synchronizes groups of one, two, four and eight clients for eight warm-up reads, then two passes at 24 reads per group, then 480 reads at four clients. Only the concurrent eight-client groups allow HTTP 503 at HAPI admission. All other refusals count as failures. To run it on fresh data, recreate the two clinical containers with `docker @stack up -d --no-deps --force-recreate --wait --wait-timeout 405 --no-build hapi orthanc` first.

The runner prints the correlated events for unexpected responses and fails the run after reporting all groups. Inspect these before teardown. For a live trace, filter the two JSONL files on the same random 16-digit hexadecimal `trace` value. They are in the test volume at `/faults/hapi.jsonl` and `/faults/abac.jsonl`. Teardown removes the volume.

`calibrate` tests known outcomes, including injected dependency failures. Its temporary `missing-response` marker replaces the outgoing resource with null only at the input to the real HAPI verification check for a traced read. The check must reject it even after SAPL permits access. `controls.py` changes the synthetic data to exercise lookup failures. For a missing Patient attribute it goes directly to ABAC because HAPI rejects an absent read target before requesting a decision.

`delays` holds the real Practitioner or CareTeam response for 3.5 seconds, then tries two successive holds of 1.9 seconds each. It runs both Patient and Observation requests and collects late events after each response. This extra collection time only affects the client reading the log. It never extends a request deadline.

## Reading a trace

- `X-Trace` propagates through HAPI, ABAC, the SAPL decision request and private FHIR callbacks. SAPL initiates a separate attribute GET. ABAC captures the trace in the existing per-decision callback closure and restores it in an independent async context. SAPL's raw decision is observed where ABAC receives it, before mapping to permit or deny. Its internal rule execution is not instrumented.
- In `abac.jsonl`, compare the order of the `authorize` and `careTeam` records for the same trace. Each event's `ms` measures its own duration. A callback can finish after the decision. A nonzero `unanswered` indicates that a callback was outstanding or had failed at decision time. A `timeout` flag records a timeout exception. A raw `sapl` value of `DENY` can therefore accompany a final ABAC `decision` of `ERROR` and HTTP 503.
- HAPI emits a clinical summary and a separate summary for each private provider invocation. Check `stage`, HTTP status and `exception` (the original status before normalization). A refusal in `verification` follows a successful read decision. Only successful outgoing verification advances to `verified`.
- ABAC records authentication outcomes, the actual decision, SAPL status, provider counts and the predicates reached by membership evaluation. `practitionerRows` counts search hits and `practitionerMatches` counts exact matches. Check these before `patientReference`, `patientExists`, `teamRows` and `member`. Missing predicates were short-circuited. A passing intermediate predicate means at least one candidate passed that step. Only the actual membership result represents the full rule.
- The diagnostic headers and logs contain no bearer tokens, server keys, capability URLs, subject identifiers, clinical identifiers or resource bodies. Use only disposable test fixtures. The calibration and control cases intentionally produce expected failures. Keep them separate from timed outcomes. The final controls can create extra history, so finish the comparisons first.
