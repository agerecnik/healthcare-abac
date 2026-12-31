# Healthcare ABAC MVP

Use Docker with Linux containers and Compose v2 (tested with v2.31.0-desktop.2). Run the commands from the repository root in PowerShell or Bash. All data is synthetic. Allow several minutes for the first build and HAPI startup.

## Run the demo

```sh
docker compose up -d --build --wait
docker compose run --rm --build demo
```

Alice belongs to Patient A's CareTeam. The client should report 200 for Patient A and MR study A, and 403 for Patient B and MR study B. It exits nonzero on any mismatch.

## Run all tests

```sh
docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests
```

The test project publishes no ports. It has separate credentials, a writable copy of the policies and temporary clinical stores. Each run verifies the starting resources and instances. Look for the unit test summary and a final `OK`. Run one suite at a time.

## Inspect and stop

```sh
docker compose ps
docker compose logs --tail 100
docker compose down
docker compose -p healthcare-abac-tests -f compose.test.yaml down -v
```

Normal shutdown preserves demo data and credentials. The last command removes **only the separate test project's volumes**. If startup fails, check that port 8180 is free and Docker has enough memory. On a small laptop, stop the demo before running tests. After an interrupted test run, repeat the test command.

## Try a request

Only Keycloak is published, on `127.0.0.1:8180`. Use `docker compose run --rm demo demo.py login` to print the generated local human login for the [account console](http://localhost:8180/realms/healthcare/account/). The `clinical` client uses authorization code with S256 PKCE, issuer `http://localhost:8180/realms/healthcare` and the account console URL as its redirect URI.

The demo client obtains a bearer token from the `automation` client and sends a GET inside the private network. Supply a user, service and path relative to `/fhir` or `/dicom-web`.

```sh
docker compose run --rm demo demo.py bob fhir "/Patient?_count=1"
docker compose run --rm demo demo.py nancy fhir /Observation/a
docker compose run --rm demo demo.py alice dicom "/studies?limit=1"
```

Bob can read Patient A through his affiliation and Patient B through his CareTeam. Only B's images are available to him. Nancy is a nurse on A's team. Other accounts include `admin` and `visitor`.

## How authorization works

| Component | Responsibility |
| --- | --- |
| Keycloak | Issues user tokens and separate service tokens for private attribute readers. |
| HAPI FHIR R4 | Routes requests, parses resources, runs JPA operations and serializes responses. The request filter and interceptor enforce decisions before disclosure and commit. |
| Orthanc | Stores DICOM instances. Python hooks authorize DICOMweb requests and incoming parts. The native plugin handles DICOMweb and multipart data. A small SDK hook preserves repeated QIDO fields. |
| ABAC service | Checks server credentials and signed token claims, builds the policy input and supplies requested attributes. |
| SAPL | Evaluates the rules in [policies](policies/) for the verified subject, action, resource and environment. |

Clients call HAPI or Orthanc directly. After authentication the server sends each decision to private `POST /v1/authorize` with its credentials, the original token, a fresh request ID, the action, selected resource facts and any change context. SAPL requests further facts through a URL valid for that decision. Only a valid HTTP 200 response with a matching ID and explicit `PERMIT` grants access.

A direct denial returns 403. A denied search candidate is omitted. Failed or unfinished attribute callbacks invalidate the decision and cause 503, aborting an affected query or write. A completed negative membership check is a valid result. Lookups can be shared within one page or DICOM query. Every new request rechecks access.

## Change a policy

Run `docker compose run --rm demo demo.py nancy fhir /Organization/hospital-a` and expect 403. Copy [tests/organization.sapl](tests/organization.sapl) to `policies/organization.sapl`. The rule grants nurses read access when `resource.currentResource.active == true`. SAPL watches the directory. After reload, repeat the request and expect 200. Remove the copy and confirm 403 before running the tests. No image rebuild is needed.

## Configure another FHIR resource

Use [config/attributes.json](config/attributes.json) and the [Condition test policy](tests/condition.sapl) as a worked example.

1. In `fields`, list the R4 JSON paths needed by the rule. Condition selects `subject.reference`, `clinicalStatus.coding.system` and `clinicalStatus.coding.code`. Repeated codings retain their system and code together.
2. For team checks, set `careTeamPatient.Condition` to `subject.reference`. The resolver checks a local Patient reference, a unique current Practitioner and membership on the same active CareTeam. Patient itself uses `resourceId`.
3. If needed, add a named `lookups` entry with its resource type, selected fields, optional search parameter and a trusted `source` such as `resource.currentResource.subject.reference`. Restart HAPI, Orthanc and ABAC after configuration edits.
4. Grant the relevant actions in SAPL. Search permission and permission to read each result are separate. The Condition rule permits nurses to search and read active Conditions on their team. It runs only in the isolated test. Other HAPI-supported R4 types use the same configuration and hooks.

## Supported requests

**FHIR** uses R4 JSON under `/fhir`.

| Interaction | Behavior |
| --- | --- |
| Read, version read and instance `$meta` | Read checks the requested representation. Version reads also require history permission and access to the current resource. |
| POST create, PUT replace, JSON Patch and DELETE | PUT and PATCH require an existing target. Direct PUT needs the matching ID. Use the current weak ETag in `If-Match` for field-restricted updates. PATCH requires read permission before evaluation. |
| Type search and history | GET `/{type}` or form POST to `/{type}/_search`. GET instance, type or system history. Use basic named filters, `_id`, `_count` and one-hop named `_include` or `_revinclude` on searches. History accepts `_count`. |
| Batch and transaction | POST a Bundle to `/fhir` with relative entry URLs. Use `request.ifMatch` and a Binary with base64 JSON Patch for PATCH. Use unique `urn:uuid:` full URLs for references to new resources. |

Write checks compare effective changes and the stored version. Writes default to an empty body. `Prefer: return=representation` requires a separate read decision on the stored version. A denial suppresses the body. An evaluation failure rolls back the write.

Follow the `next` link with GET and the same bearer token. Each page reruns the query and filters before filling the page. Only visible matches contribute includes. Each included resource needs permission. History checks current and historical access and omits deleted resources. There is no total.

Each Bundle entry needs authorization. HAPI executes batch entries serially, writes before reads, with independent outcomes in input order. Malformed Bundles can fail as a whole. In mixed transactions the coordinator runs explicit reads against the final uncommitted changes. A denied or failed explicit read rolls back all writes. Lookups that could depend on an uncommitted change fail conservatively by resource type.

**DICOMweb** uses `/dicom-web`. QIDO-RS filters studies, series and instances before applying offset and limit. WADO-RS retrieves a study, series or instance and supports `/metadata`. The sample rules require every requested instance to be MR. STOW-RS accepts multipart uploads at `/studies` or a specific study, with independent part decisions. Patient ID and issuer map to a unique FHIR Patient identifier through `archives.orthanc`. Configure extra scalar DICOM tags in `tags`.

## Limits

- HAPI accepts strict JSON and checks required top-level fields. Full profile validation, XML and FHIRPath Patch, conditional writes, nested Bundles and repeated writes to one transaction target are unsupported. Native Orthanc downloads, DIMSE, frames, rendering and bulk data are closed.
- HAPI admits four concurrent reads and eight waiting or active writes and Bundles. A fair lock makes writes and Bundles exclusive. Private callbacks bypass both gates but still need workers and database connections. Overload or an unavailable decision returns 503. Intermittent dependency latency remains possible.
- A clinical request has a 30-second budget. HAPI allows 1,500 ABAC calls, 50 Bundle entries, 1 MiB request bodies and 4,096-character queries or 4,096-byte search forms. Pages default to 20 results, up to 100. Selection and include expansion each allow 500 candidates. Up to 500 token-bound continuations last 120 seconds. Restart an expired search.
- ABAC allows 256 distinct lookups per scope and 500 scopes for 30 seconds. Orthanc serializes clinical requests. Query and retrieval buffers are bounded at 64 MiB. QIDO checks up to 500 rows and 2,000 instances. STOW checks up to 100 parts and 2,000 stored-instance comparisons.
- This MVP uses one FHIR server and one archive with independent transactions. A concurrent change can affect the next request. It cannot revoke a transfer already underway. Token roles remain valid until expiry.

See [PROGRESS.md](PROGRESS.md) for HAPI lifecycle details, experimental findings and verification results.
