# Healthcare ABAC

Use Docker with Linux containers and Docker Compose v2 (tested with v2.31.0-desktop.2). Run these commands from the repository root in PowerShell or Bash. Allow several minutes for the first build and HAPI startup. The two stacks were tested together with 3.75 GiB available to Docker. All data is synthetic.

## Run the demo

```sh
docker compose up -d --build --wait
docker compose run --rm --build demo
```

Alice is a clinician at Hospital A and belongs to Patient A's CareTeam. The demo prints expected and actual HTTP statuses. Patient A and MR study A should return 200. Patient B and MR study B should return 403. A mismatch fails the command.

## Run all tests

```sh
docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests
```

This builds and starts a separate stack with no published ports. It runs TypeScript and Python unit tests, real SAPL policies and HTTP tests, including a same-token CareTeam removal and restoration, storage inspection, rollback and simulated dependency failures. The command ends with `OK` or exits nonzero.

Run one suite at a time per test project. The test project has its own credentials and writable policy copy. HAPI and Orthanc use temporary storage in this project only. Test health checks restart reused clinical containers when necessary. The runner verifies the starting FHIR history and instance counts on every run, including after an interruption.

## Inspect and stop

```sh
docker compose ps
docker compose logs --tail 100
docker compose down
docker compose -p healthcare-abac-tests -f compose.test.yaml down -v
```

Normal shutdown retains demo data and credentials. The last command deletes **only the separate test project's volumes**.

## Try a request

Only Keycloak is published, at [localhost:8180](http://localhost:8180/realms/healthcare/account/). Print the generated local human login with `docker compose run --rm demo demo.py login`. The public `clinical` client uses authorization code with S256 PKCE, issuer `http://localhost:8180/realms/healthcare` and redirect URI `http://localhost:8180/realms/healthcare/account/`. For scripted requests the demo obtains a short-lived access token from the local `automation` client and sends it as a bearer token.

```sh
docker compose run --rm demo demo.py bob fhir "/Patient?_count=1"
docker compose run --rm demo demo.py nancy fhir /Observation/a
docker compose run --rm demo demo.py alice dicom "/studies?limit=1"
```

Use a path relative to `http://hapi:8080/fhir` or `http://orthanc:8042/dicom-web`. Other accounts include `admin` and `visitor`. Bob can read A through Hospital A and B through his CareTeam. Only B's images are available to him.

## Change a policy

Try `docker compose run --rm demo demo.py nancy fhir /Organization/hospital-a` (403). Save the following as `policies/organization.sapl`. The configured fields already include Organization.active.

```sapl
policy "Nurses read active organizations"
permit
    action == "fhir.read";
    resource.resourceType == "Organization";
    "nurse" in subject.roles;
    resource.currentResource.active == true;
```

SAPL watches the mounted directory. Wait a few seconds and repeat the request (200). Remove the file and repeat the request to verify denial (403). Keep the sample policies unmodified when running the acceptance tests. Edit `config/attributes.json` for field paths, named searches, additional tags and archive issuer mappings. Restart HAPI, Orthanc and ABAC after configuration changes.

For a second example, see `tests/condition.sapl`. The test installs this rule temporarily and uses the configured Condition subject and paired clinical status codings. It verifies direct reads, filtered search, membership removal and policy removal. Neither test rule is enabled in the demo.

## How decisions work

HAPI and Orthanc authenticate before clinical processing. Each decision sends `POST /v1/authorize` to ABAC with the original bearer token, `X-Server`, `X-Server-Key` and JSON containing `requestId`, `action`, `resource` and optional `context`. A page can supply a private `scope` for lookup reuse. Transactions identify pending writes. Only HTTP 200 with exactly the same `requestId` and `decision` equal to `PERMIT` grants access. ABAC calls the [SAPL decision API](https://sapl.io/docs/4.1.4/6_1_HTTPApi/) on a private network. SAPL requests attributes on demand through a single-decision URL. Separate Keycloak reader clients access only the configured lookup endpoints. A named lookup can take a `source` path such as `resource.currentResource.subject.reference`. The lookup returns selected fields for a local read or a configured search.

FHIR accepts R4 JSON and JSON Patch. Use `If-Match: W/"version"` for restricted writes. JSON Patch requires read access to the current resource before operations can inspect its values. A write-only client can submit a PUT. A Bundle PATCH uses a Binary containing base64 JSON Patch. XML and FHIRPath Patch are closed. Use relative local references such as `Patient/a`. An explicitly inactive Practitioner cannot establish membership or affiliation. Date-only periods use UTC and include the entire end date.

HAPI handles direct reads, version reads, instance `$meta` and direct writes. A direct PUT must include the same logical `id` in the resource and URL. HAPI returns absolute, versioned `Location` headers on creation. Use the returned ETag for the next update. Write responses default to an empty body. With `Prefer: return=representation`, the server also checks read access to the stored version. A read denial suppresses the body and an evaluation failure rolls back the write. The strict R4 parser and required top-level element checks do not provide full profile validation.

HAPI also handles type searches and instance, type and system history. Use GET or send an `application/x-www-form-urlencoded` POST to `/{type}/_search`. Searches accept basic named parameters, `_id`, `_count` and one-hop named `_include` and `_revinclude`. History accepts `_count`. For example, try `/Patient?_count=1&_revinclude=Observation:subject` with Bob's token.

The server checks permission for the query, then checks each match before filling the page. History requires read access to both the current resource and the returned version. Deleted resources and deletion records are omitted. Only visible matches can contribute includes, and each included resource needs its own read permission. If an authorization dependency fails, the whole page fails.

Follow the Bundle link with `relation` equal to `next` using GET and the same bearer token. Links can be absolute and may also include `self`. There is no total. A next link requires another readable match. Each continuation reruns the original query and rechecks authorization, so data or permission changes can change later pages. The server keeps up to 500 continuations in memory for 120 seconds each, bound to a token fingerprint. Expired, evicted or invalid continuations require a new search. The server also bounds the record of previously returned IDs or versions to 500. If frequent changes push a query past that limit, restart the search.

## FHIR Bundles

POST an R4 JSON Bundle of type `batch` or `transaction` to `/fhir`. Use relative entry URLs such as `Patient/a`, `Patient/a/_history/1`, `Patient/a/$meta` or `Observation?subject=Patient/a&_include=Observation:subject`. Each entry requires its own permission after the Bundle decision. Supply the current weak ETag in `entry.request.ifMatch` for restricted changes. For a PATCH entry use a Binary with `contentType` equal to `application/json-patch+json`. PUT and PATCH require a live target. The server rejects nested Bundles, conditional creates, writes identified by a query and the `X-Transaction-Semantics` override.

HAPI runs batch entries one at a time, with writes before reads, and returns results in input order. Check each `entry.response.status` by its numeric code. A malformed Bundle that cannot be parsed, a missing method or a denied Bundle can fail the entire request. In a valid batch an entry denial or a failed authorization lookup affects that entry alone. If HAPI retries an entry, the server evaluates it again using the original client `ifMatch`, including when the client omitted it.

In a transaction, use unique `urn:uuid:` full URLs for references to new resources. HAPI resolves forward references and orders writes. Multiple writes to the same existing target are rejected. Explicit GET entries see the final changes within the transaction, even if a GET appeared first. A denied explicit read or a failed required lookup rolls back the writes. A successful search or history can still return an empty authorized page. Follow any next link as a separate GET after commit.

With `Prefer: return=representation`, HAPI returns a write representation only if the caller may read the verified stored version. A read denial suppresses that representation. An authorization failure aborts the transaction or the individual batch entry. Response ETags can be used as `ifMatch` values on subsequent updates.

The private attribute reader sees committed data. A lookup that could depend on an uncommitted write fails closed. This check is conservative across the entire resource type. A lookup checking only existence remains safe for updates to existing resources.

## Limits

Search query strings and form bodies are limited to 4,096 characters and 4,096 bytes respectively. FHIR pages default to 20 matches and allow up to 100. Selection is bounded to 500 candidates and a separate 500 candidates for include expansion. Batch and transaction Bundles accept up to 50 entries in a 1 MiB request body. Each clinical request, including all entries in a Bundle, has a 30-second budget. HAPI allows up to 1,500 ABAC calls per request, including authentication. ABAC allows up to 256 distinct FHIR lookups per scope. A large page can exhaust the time or lookup budget before reaching the candidate limit. In that case the server returns 503 without a partial page.

ABAC can reuse attribute lookups within one FHIR page or DICOMweb query. A new page or Bundle entry gets fresh lookups. The cache holds up to 500 scopes across both servers, bound to the calling server and a fingerprint of the bearer token. Each scope expires 30 seconds after creation. At capacity, new scopes receive 503 and existing scopes keep their lookup budgets. The cache stores neither bearer tokens nor access decisions.

DICOMweb uses DICOM JSON and native multipart retrieval. A small Orthanc SDK hook preserves repeated `includefield` values before Python converts query parameters to a dictionary. Query and retrieval buffers are bounded to 64 MiB. Queries can inspect 2,000 instances in total. STOW checks up to 100 parts and 2,000 stored-instance comparisons. Excess parts fail individually. Mixed outcomes return 202. An entirely denied upload returns 403, a conflict returns 409 and evaluation failure returns 503.

### Concurrent clinical requests

HAPI admits up to **four reads** and **eight writes or Bundles** after authentication. These separate limits include requests waiting for the lock. A full group immediately returns 503 to another request in that group. Four active readers still leave room for a writer. Admissions are per server, shared by all callers.

Direct GETs, version reads, instance metadata, searches (including form POST), continuations and history share a fair read/write lock. Writes and all batches and transactions hold it exclusively, including read-only Bundles. A queued writer precedes later readers. The lock covers authorization, storage and response flushing. Waiting for the lock is limited to 15 seconds and consumes part of the authorization budget. A lock timeout returns 503.

Private attribute callbacks authenticate separately and bypass both admission limits and the lock. They still need a Tomcat worker and may need a database connection. Four active reads can hold four of HAPI's ten connections while they wait for authorization. The measured Tomcat maximum was 200 workers. These are shared resources. Admission does not reserve a connection or a worker.

On the development laptop, the two short four-client tests completed 8.23 and 13.33 successful nurse reads/s. At eight clients, 24 of 48 requests in each run received 503. Each of two sustained four-client runs returned one unexpected 403 in 480 requests. Follow-up checks did not reproduce the denial, and its cause is unknown. These measurements are specific to the laptop and synthetic workload. See [Phase 6B results and limits](PROGRESS.md#h4-phase-6b) for latency, resource use and the investigation.

This is a single-server development setup. Orthanc continues to serialize its clinical requests. FHIR and archive reads use independent transactions. Access is checked for each request and cannot revoke a transfer already underway. Token roles remain valid until expiry. A concurrent change can affect the next request.

If startup fails, check `docker compose ps -a` and `docker compose logs --tail 100`. Free port 8180, check that Docker is running Linux containers and allow memory for both JVM stacks. Re-run the first command after fixing startup. If an isolated test run was interrupted, rerun it or use the test-only cleanup command above.
