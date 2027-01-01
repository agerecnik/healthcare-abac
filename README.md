# Healthcare ABAC MVP

This local development project enforces attribute-based access control for HAPI FHIR R4 and Orthanc DICOMweb. A change to a patient's CareTeam in FHIR can change who may retrieve an image on the next request, even with the same access token. Use synthetic data only.

| Mode | Initial content | Persistence | Host access |
| --- | --- | --- | --- |
| Normal (default) | Empty clinical stores, no application users | Keycloak, credentials, FHIR and DICOM | Keycloak and an optional loopback callback during login |
| Demo | Eight users, 18 FHIR resources, five DICOM instances | Same kinds of storage, separate volumes | Keycloak and a Compose demo client |
| Test | Isolated users, 22 FHIR resources, five instances, extra policies and fault controls | Fresh clinical stores per suite | No published ports |

## Architecture

| Component | Responsibility |
| --- | --- |
| Keycloak | Issues user tokens and separate service tokens for private attribute readers. |
| HAPI FHIR R4 | Routes requests, parses resources, runs JPA operations and serializes responses. The request filter and interceptor enforce decisions before disclosure and commit. |
| Orthanc | Stores DICOM instances. Python hooks authorize DICOMweb requests and incoming parts. The native plugin handles DICOMweb and multipart data. A small SDK hook preserves repeated QIDO fields. |
| ABAC service | Checks server credentials and signed token claims, builds the policy input and supplies requested attributes. |
| SAPL | Evaluates the rules in [policies](policies/) for the verified subject, action, resource and environment. |

Clients call HAPI or Orthanc directly. After authentication the server sends each decision to private `POST /v1/authorize` with its credentials, the original token, a fresh request ID, the action, selected resource facts and any change context. SAPL requests further facts through a URL valid for that decision. Only a valid HTTP 200 response with a matching ID and explicit `PERMIT` grants access.

A direct denial returns 403. A denied search candidate is omitted. Failed or unfinished attribute callbacks invalidate the decision and cause 503, aborting an affected query or write. A completed negative membership check is a valid result. Lookups can be shared within one page or DICOM query. Every new request rechecks access.

## Prerequisites

Use Docker with Linux containers and Compose v2 with BuildKit. Verification used Docker Desktop and Compose v2.31.0-desktop.2. Run commands from the repository root in PowerShell or Bash. Give the first build and Java startup several minutes. On an 8 GB laptop, use one mode at a time and put `COMPOSE_PARALLEL_LIMIT=1` in a local `.env` file to build one service at a time.

The optional [login utility](tools/login.py) runs on the host with Python 3.9 or later and uses only the standard library. All three Compose deployments work without Python on the host or the `tools/` directory.

## Start normal mode

```sh
docker compose up -d --build --wait
docker compose ps
```

Setup generates credentials, configures storage and writes the initial `healthcare` realm. Keycloak imports it on first start. The ABAC health check includes a real SAPL decision. No `.env`, demo files, test files, client password grant or preloaded clinical records are required. See [configuration](#configuration) before changing addresses or identity settings. Examples below use the defaults.

## Establish Keycloak administration

1. Read the generated password locally with `docker compose exec -T keycloak cat /opt/keycloak/data/h2/bootstrap-password`. Keep it private.
2. Open the [Keycloak admin console](http://localhost:8180/admin/) and sign in as `bootstrap` in **master**.
3. In **master → Users → Create new user**, create your permanent Keycloak administrator. Enter a username, first and last name and email. Set a password under **Credentials**. In **Role mapping → Assign role**, filter by realm roles and assign `admin`.
4. Sign in with the new administrator in a separate browser session, verify access to **healthcare**, then remove the temporary `bootstrap` user from **master**. The initial password file stays in the volume but cannot sign in after that user is removed.

Keycloak's [temporary administrator](https://www.keycloak.org/server/bootstrap-admin-recovery) manages realms, clients and users. A **healthcare** user with the application role `admin` manages FHIR resources. The two accounts have separate permissions.

## Create application users and assign roles

Switch to **healthcare** in the admin console. Under **Users**, create a user with username, first name, last name and email. Set a password in **Credentials**. Leave **Temporary** on for a first-login password change, or turn it off for your own local account. Under **Role mapping → Assign role**, filter by realm roles.

| Healthcare role | Example permissions |
| --- | --- |
| `admin` | Create the first Patient and manage supported FHIR resources. This role alone cannot access DICOMweb. |
| `clinician` | Read Patients by affiliation or CareTeam, update team Patients, read and create team Observations. Imaging also requires a clinician affiliation. |
| `nurse` | Read team Patients, edit their contact and telecom fields with a matching ETag, read and create team Observations. |

Explicitly assign `admin` to your first application administrator. New users receive none of these roles automatically. Sign in again after changing roles.

## Obtain an access token

Applications and OAuth-compatible clients can authenticate directly with Keycloak. The public `clinical` client uses the OAuth 2.0 authorization code flow with S256 PKCE and requires a registered redirect URI.

To obtain a JWT access token for the normal mode examples, run [tools/login.py](tools/login.py) in your shell. Open the printed URL in a browser and sign in as the **healthcare** user within three minutes. Use a private browser window to switch users.

**PowerShell**

```powershell
$TOKEN = python tools/login.py
```

**Bash**

```bash
TOKEN=$(python3 tools/login.py)
```

The utility uses the same flow. It listens temporarily on loopback, checks the returned state and exchanges the code at Keycloak. The URL and messages go to stderr. Only the token goes to stdout, so the shell captures it in `$TOKEN`. Tokens last 15 minutes. Keep tokens out of logs and source control.

## Make the first FHIR request

HAPI and Orthanc serve private readers on the same ports as the clinical APIs. Publishing either port would also expose those routes. The on-demand curl container shares an internal Docker network with just the two clinical servers. It has no service keys or clinical volumes. Use Docker hostnames in these commands, including for links returned by HAPI. A host Postman client cannot connect directly to those private ports.

With the application administrator's token, create a Patient. The following requests work in PowerShell and Bash.

```sh
echo '{"resourceType":"Patient","active":true,"name":[{"family":"Example"}]}' | docker compose run --rm -T curl -sS -i -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/fhir+json" -H "Prefer: return=representation" --data-binary '@-' http://hapi:8080/fhir/Patient
```

Expect **201** and a Patient with a server-assigned `id`. Replace `1000` below with the returned ID. The authenticated request returns **200**. The same request without a token returns **401**.

```sh
docker compose run --rm -T curl -sS -i -H "Authorization: Bearer $TOKEN" http://hapi:8080/fhir/Patient/1000
docker compose run --rm -T curl -sS -i http://hapi:8080/fhir/Patient/1000
```

## Access DICOMweb

```sh
docker compose run --rm -T curl -sS -i -H "Authorization: Bearer $TOKEN" "http://orthanc:8042/dicom-web/studies?limit=1"
```

An administrator-only token gets **403**. For a successful QIDO query, assign `clinician` to a user in **healthcare**. As the FHIR administrator, use the same POST pattern as above with the appropriate type in the URL and these resource bodies in order. Substitute the Keycloak user ID from the user's details page and the two IDs HAPI returns.

```json
{"resourceType":"Organization","active":true,"name":"Example"}
```

```json
{"resourceType":"Practitioner","active":true,"identifier":[{"system":"urn:healthcare:keycloak:healthcare","value":"KEYCLOAK_USER_ID"}]}
```

```json
{"resourceType":"PractitionerRole","active":true,"practitioner":{"reference":"Practitioner/PRACTITIONER_ID"},"organization":{"reference":"Organization/ORGANIZATION_ID"},"code":[{"coding":[{"system":"urn:healthcare:role","code":"clinician"}]}]}
```

Sign in as the clinician and repeat the query. An empty archive returns **200** and `[]`. To store or retrieve images, link the Practitioner to the Patient in an active CareTeam. The DICOM Patient ID and issuer must identify one Patient through the configured identifier mapping. The example policies allow retrieval only when every requested instance is MR.

## Run the demo

Stop normal mode with `docker compose down` first if using the default Keycloak port.

```sh
docker compose -p healthcare-abac-demo -f compose.demo.yaml up -d --build --wait
docker compose -p healthcare-abac-demo -f compose.demo.yaml run --rm --build demo
```

Alice belongs to Patient A's CareTeam. The client expects **200** for Patient A and MR study A, **403** for Patient B and MR study B. It exits nonzero on any mismatch. Compose can rebuild and restart dependencies during the second command. For later requests against the running demo, omit `--build`.

The demo adds synthetic accounts and a separate automation client. Its HAPI build loads fixed IDs before accepting traffic. A one-time job uploads the DICOM instances through authorized STOW requests as Bob and Alice. Startup preserves edits. The demo builds without the root `tests/` directory.

The first command below prints the demo user's credentials for the [account console](http://localhost:8180/realms/healthcare/account/). The second command makes a custom request as Bob. Supply a username, `fhir` or `dicom`, and a path relative to the API root.

```sh
docker compose -p healthcare-abac-demo -f compose.demo.yaml run --rm demo demo.py login
docker compose -p healthcare-abac-demo -f compose.demo.yaml run --rm demo demo.py bob fhir "/Patient?_count=1"
```

Bob can read Patient A through his affiliation and Patient B through his CareTeam. Only B's images are available to him. Nancy is a nurse on A's team. Other accounts include `admin` and `visitor`.

## Run the tests

Stop the demo on a small laptop before starting the suite.

```sh
docker compose -p healthcare-abac-demo -f compose.demo.yaml down
docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests
```

Expect `ABAC unit suite passed` and a final Python `OK` for 139 tests in total, including the original 131. The runner checks the exact starting FHIR history and SOP Instance UIDs. It uses its own Keycloak, writable policy copy, test identities and failure simulator. HAPI and Orthanc use temporary storage. Run one suite at a time. Repeat the command after interruption.

An optional host check, `python tests/check_modes.py`, uses Python 3 and Compose to check storage separation, build targets and published ports without starting services.

## Configuration

The defaults work without a file. To override them, copy [.env.example](.env.example) to `.env` beside `compose.yaml` or set environment variables. The shell takes precedence. Use literal `NAME=value` lines for settings read by [tools/login.py](tools/login.py). The utility uses the repository file and [shared Python settings](setup/deployment.py), without Compose interpolation. Tests pin their own addresses, clients and ports.

For example, put the following in `.env` before the first normal startup and use the same commands as above.

```dotenv
KEYCLOAK_PORT=18180
LOGIN_PORT=18765
KEYCLOAK_REALM=clinic
CLINICAL_CLIENT_ID=portal
CLINICAL_AUDIENCE=records
ABAC_PORT=3100
HAPI_PORT=8181
FHIR_BASE_PATH=/clinical/r4
ORTHANC_PORT=8142
DICOMWEB_BASE_PATH=/clinical/images
```

The browser uses `http://localhost:18180` and the expected issuer is `http://localhost:18180/realms/clinic`. Use `http://hapi:8181/clinical/r4/Patient` and `http://orthanc:8142/clinical/images/studies` in the curl examples. ABAC listens privately on 3100. Both clinical servers and SAPL reach it at `http://abac:3100`.

### Keycloak and login

| Variable | Purpose | Default | Used by | Example override |
| --- | --- | --- | --- | --- |
| `KEYCLOAK_PORT` | Host loopback port, forwarded to container 8080 | `8180` | Compose, setup, login | `18180` |
| `KEYCLOAK_PUBLIC_URL` | Browser-facing server base | `http://localhost:<KEYCLOAK_PORT>` | Keycloak hostname, setup, ABAC, login | `https://login.example.org` |
| `KEYCLOAK_INTERNAL_URL` | Server base for keys and token exchange inside the network | `http://keycloak:8080` | ABAC, demo | `https://identity.example.org/id` |
| `KEYCLOAK_REALM` | Application realm | `healthcare` | Setup, ABAC, login, demo | `clinic` |
| `KEYCLOAK_ISSUER` | Exact JWT issuer, including realm | `<public>/realms/<realm>` | ABAC | `https://login.example.org/realms/clinic` |
| `CLINICAL_CLIENT_ID` | Public S256 PKCE client | `clinical` | Setup, login, ABAC allowlist | `portal` |
| `CLINICAL_AUDIENCE` | Audience mapped into and required on clinical tokens | `healthcare` | Setup, ABAC | `records` |
| `CLINICAL_CLIENTS` | Full allowed `azp` list, comma-separated | PKCE client, plus `automation` in demo | Setup, ABAC | `clinical,desktop` |
| `EXTRA_CLAIMS` | Additional verified claims to pass to SAPL | None | ABAC | `department,site` |
| `LOGIN_PORT` | Temporary host redirect at `http://127.0.0.1:<port>/` | `8765` | Normal setup, login | `18765` |

Use Keycloak server bases **without** `/realms`. The clients append the realm and standard OpenID Connect routes. Changing only `KEYCLOAK_PORT` updates the default public URL, issuer and login URL together. Override the issuer only when the token's actual `iss` differs from the derived URL. A different public hostname must already route to Keycloak. Changing a URL does not provision a proxy, DNS name or external realm.

Choose the realm before first start. This setup rejects a different realm on initialized storage. Use a separate project for a new realm. [Keycloak skips existing realms on import](https://www.keycloak.org/server/importExport). Update an existing realm's client ID, audience mappers and valid redirect URIs in Keycloak when changing those settings. Register the exact loopback redirect for normal mode or `<public>/realms/<realm>/account/` for demo. Keep the PKCE client in any explicit allowlist and include `automation` for demo uploads. Additional clients need their own registration and clinical audience. The two service accounts retain separate client IDs, audiences and secrets. Practitioner identifier systems in [attributes.json](config/attributes.json) remain clinical mappings independent of the realm name.

### Private services

| Variable | Purpose | Default | Used by | Example override |
| --- | --- | --- | --- | --- |
| `ABAC_PORT` | Local HTTP listener and health check | `3000` | ABAC | `3100` |
| `ABAC_URL` | Base for authentication and authorization | `http://abac:<ABAC_PORT>` | HAPI, Orthanc, ABAC | `https://access.example.org/abac` |
| `ABAC_CALLBACK_URL` | Base reachable by SAPL for per-decision attributes | `ABAC_URL` | ABAC | `http://callback:3100` |
| `SAPL_URL` | Full decision endpoint | `http://sapl:8080/api/pdp/decide-once` | ABAC | `https://policy.example.org/api/pdp/decide-once` |
| `HAPI_PORT` | Spring `SERVER_PORT` and health check | `8080` | HAPI | `8181` |
| `HAPI_URL` | Server base before the FHIR route | `http://hapi:<HAPI_PORT>` | ABAC, demo | `http://records:8181` |
| `FHIR_BASE_PATH` | HAPI servlet mapping | `/fhir` | HAPI, demo | `/clinical/r4` |
| `FHIR_READER_URL` | Full private FHIR reader endpoint | `<HAPI_URL>/attributes` | ABAC | `http://record-reader:8181/attributes` |
| `ORTHANC_PORT` | Orthanc HTTP listener, loopback and health check | `8042` | Orthanc | `8142` |
| `ORTHANC_URL` | Origin for DICOMweb links and server access | `http://orthanc:<ORTHANC_PORT>` | Orthanc, ABAC, demo | `http://images:8142` |
| `DICOMWEB_BASE_PATH` | Authorized public DICOMweb route | `/dicom-web` | Orthanc, demo | `/clinical/images` |
| `DICOM_READER_URL` | Full private DICOM reader endpoint | `<ORTHANC_URL>/attributes` | ABAC | `http://image-reader:8142/attributes` |

The host sees only Keycloak. Listener ports are private container ports. Changing one updates the corresponding default Docker address, reader URL and health check. An explicit URL changes the destination, independently of the listener. Keep private routes on trusted networks. SAPL must reach the same ABAC process that created the callback. HAPI constructs links from the request and its servlet mapping. Orthanc uses its configured origin and public root for links. Its native `/native/` route requires an internal key and uses local HTTP.

Use distinct Keycloak and login ports in the range 1–65535. Realm, client and audience names start with a letter or digit and may also contain dots, underscores and hyphens. Use absolute HTTP(S) URLs without credentials, query strings, fragments or dot segments. One final slash is optional. `ORTHANC_URL` takes only an origin. Clinical paths start with `/` and use letters, digits, underscores or hyphens in each segment. Avoid reserved routes such as `/health`, `/attributes` and native Orthanc APIs. Leave optional overrides unset instead of assigning empty values. Configuration errors identify the setting in the affected service's startup logs.

Outbound clients use their standard TLS trust stores for HTTPS. The bundled listeners use HTTP and development Keycloak. There is no certificate provisioning or TLS termination here. Use trusted certificates and arrange routing separately. The host OAuth redirect and private Orthanc loopback stay on HTTP. The tested deployments used HTTP.

## Configure authorization policies

SAPL watches [policies/](policies/). A change in that directory affects both normal and demo modes on the same checkout. Use a disposable demo checkout for this example.

```sh
docker compose -p healthcare-abac-demo -f compose.demo.yaml run --rm demo demo.py nancy fhir /Organization/hospital-a
```

Expect **403**. Copy [tests/organization.sapl](tests/organization.sapl) to `policies/organization.sapl`. The rule grants nurses read access when `resource.currentResource.active == true`. Repeat the request after reload for **200**. Remove the copy and confirm **403** before running the tests. No rebuild is needed.

## Configure resource attributes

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

## Storage, persistence and shutdown

```sh
docker compose logs --tail 100
docker compose down
docker compose -p healthcare-abac-demo -f compose.demo.yaml down
docker compose -p healthcare-abac-tests -f compose.test.yaml down
```

Use the command for your mode. Ordinary `down` preserves named volumes. Start again with the same project name and mode. Normal and demo each keep their own Keycloak database, imported realm, server credentials, FHIR database and Orthanc archive. Each deployment generates independent secrets. Never share credentials or copy individual volumes between projects. Back up or restore all volumes for one project together with services stopped. Adding `-v` to `down` deletes named volumes.

**Keep an earlier demo.** The previous default was a demo. Stop it using its old checkout and project name, without `-v`. The new default uses project `healthcare-abac-normal` and separate volume names. To reopen the old demo, find its original project name from `docker volume ls` (the prefix before `_client-data`). Substitute it for `healthcare-abac-demo` in **both** demo commands and when stopping. The demo retains the previous volume keys and initialization markers. Use the same Keycloak port for that project. No data migration or reset is required.

**Ports.** Normal and demo publish only Keycloak, at `127.0.0.1:8180` by default. Use different [host ports](#configuration) to run both at once. Tests publish nothing.

**Startup issues.** Check free memory, port conflicts and the affected project's logs. The setup job exits after initialization. Missing or inconsistent credentials stop startup. Restore a matching set of volumes if storage is incomplete. A failed demo upload leaves the archive marker unset. After fixing the cause, start the demo again. Existing identical instances are safe to resubmit.

## Repository structure

| Path | Responsibility |
| --- | --- |
| [abac-service/](abac-service/), [hapi/](hapi/), [orthanc/](orthanc/) | Integrations and service tests under `src/` and `test/` |
| [policies/](policies/), [config/](config/) | SAPL rules and example attribute mappings |
| [setup/](setup/) | Realm, OAuth clients, reader accounts, roles, secrets and storage permissions |
| [demo/](demo/) | Synthetic identities and data, fixed-ID importer, STOW job and demo client |
| [tests/](tests/) | Test setup, integration runner, test policies, faults and deployment checks |
| [tools/](tools/) | Optional host utilities, including [tools/login.py](tools/login.py) for normal mode |
| [compose.base.yaml](compose.base.yaml) | Shared service definitions for [normal](compose.yaml), [demo](compose.demo.yaml) and [test](compose.test.yaml) |

## Limits

- This MVP uses local HTTP, Keycloak development mode and file-backed databases. Anyone with Docker control can read volumes and secrets. Keep it on a trusted development machine.
- HAPI accepts strict JSON and checks required top-level fields. Full profile validation, XML and FHIRPath Patch, conditional writes, nested Bundles and repeated writes to one transaction target are unsupported. Native Orthanc downloads, DIMSE, frames, rendering and bulk data are closed.
- HAPI admits four concurrent reads and eight waiting or active writes and Bundles. A fair lock makes writes and Bundles exclusive. Private callbacks bypass both gates but still need workers and database connections. Overload or an unavailable decision returns 503. Intermittent dependency latency remains possible.
- A clinical request has a 30-second budget. HAPI allows 1,500 ABAC calls, 50 Bundle entries, 1 MiB request bodies and 4,096-character queries or 4,096-byte search forms. Pages default to 20 results, up to 100. Selection and include expansion each allow 500 candidates. Up to 500 token-bound continuations last 120 seconds. Restart an expired search.
- ABAC allows 256 distinct lookups per scope and 500 scopes for 30 seconds. Orthanc serializes clinical requests. Query and retrieval buffers are bounded at 64 MiB. QIDO checks up to 500 rows and 2,000 instances. STOW checks up to 100 parts and 2,000 stored-instance comparisons.
- This MVP uses one FHIR server and one archive with independent transactions. A concurrent change can affect the next request. It cannot revoke a transfer already underway. Token roles remain valid until expiry.

See [PROGRESS.md](PROGRESS.md) for HAPI lifecycle details, experimental findings and verification results.
