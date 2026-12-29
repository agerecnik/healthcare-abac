# Healthcare ABAC · MVP specification

Build a new repository from scratch. Implement attribute-based access control (ABAC) for **HAPI FHIR R4 and Orthanc DICOMweb**. A developer with Docker must be able to start both servers, try allowed and denied requests, edit a policy and run the complete test suite.

The most important demonstration is a change in care responsibility. A clinician can retrieve an MR study while listed on the patient's active FHIR CareTeam. Remove that clinician in HAPI. The next request to Orthanc with the **same access token** must be denied. Restore membership and the next request must succeed.

Use synthetic data only. This is a local development system with one FHIR server, one DICOM archive and one trusted identity provider. This document is self-contained. No previous repository, generated code or manual server setup is required.

## 1. What to deliver

- A Docker Compose application with both server integrations, a private authorization service, Keycloak, SAPL and persistent clinical storage.
- Editable example policies, the minimum configuration they need, and repeatable synthetic data for a working demo.
- Automated unit, policy and end-to-end tests, plus a short root `README.md` with commands verified from a clean checkout.
- A short `PROGRESS.md`. After each working step, record what works, the commands actually run, their results and any remaining gaps. Replace stale status instead of keeping a running transcript.

Implement sections 2–9. Section 10 lists compatibility work separately. Do not copy the old architecture file by file. Choose the simplest implementation that passes the behavioral tests. Avoid a gateway, custom policy language, policy editor, generic plugin framework, extra control service or custom database for permissions.

## 2. Keep the code easy to read

Use the terms a developer would use when discussing a FHIR request or a DICOM study. Apply this to source files, directories, functions, variables, JSON keys, policy titles, logs, comments and test names. Standard names such as FHIR, SAPL, JWT, UID, QIDO-RS and CareTeam are useful.

| Prefer | Avoid |
| --- | --- |
| `canReadResource`, `findPatientByIdentifier`, `isCareTeamMember` | `evaluateCandidate`, `resolveEntity`, `checkPredicate` |
| `resourceId` for FHIR and `studyUid`, `seriesUid`, `sopInstanceUid` for DICOM | An extra `idKind` field when the identifier is already clear |
| `currentResource`, `proposedResource`, `changedPaths` | `beforeStateEnvelope`, `candidatePayload`, `deltaEvidence` |
| `patient-identifier.ts`, `care-team.ts`, `observation-search.sapl` | `resolver-utils.ts`, `facts-orchestrator.ts`, `admission.sapl` |
| “Nurses can search Observations” | “Admit nurses to Observation search for individual read checks” |
| “Check each result before adding it to the page.” | “Execute the disclosure phase.” |

Use normal formatting for each language. Expand control flow into readable blocks. Use braces where the language supports them. Avoid dense one-liners, deep nesting, vague helpers and wrappers that only forward arguments. Add short comments where the reason matters, especially around rollback, version checks, paging and identification of a patient. Do not narrate obvious code.

Keep related code together. Start with `abac-service/`, `hapi/`, `orthanc/`, `policies/`, `config/` and `tests/` or an equally simple layout. Keep demo setup and tests out of the request path. Add abstractions only for repeated behavior or a clear integration boundary.

## 3. Architecture and request flow

| Component | Responsibility |
| --- | --- |
| Keycloak | Authenticate users and issue OAuth access tokens. Provide separate identities for internal readers. |
| HAPI FHIR R4 | Use a Java interceptor and native storage hooks. HAPI parses requests, validates resources, runs transactions and serializes responses. |
| Orthanc | Use the native DICOMweb plugin and in-process hooks, preferably Python. Orthanc handles multipart data, storage and DICOMweb responses. |
| ABAC service | Use TypeScript with a small NestJS application. Verify calling servers and tokens, prepare the policy input, obtain requested attributes and call SAPL. |
| SAPL | Run the policy decision point in Docker. Keep access rules in readable `.sapl` files. Use the supported client or API for the pinned version. |

1. The client sends its bearer token and clinical request directly to HAPI or Orthanc. Each server enforces the decision locally. Clinical payloads stay on the clinical server.
2. The server identifies the actual operation and target. Authenticate before protected lookups or processing an upload. Authentication alone never grants clinical access.
3. The server calls private `POST /v1/authorize` with its own credential, the original bearer token, a unique request ID, the action, the target and only the relevant facts. Bind each credential to one server and its allowed actions. Never accept a client-supplied role, server identity, change list or membership decision.
4. ABAC verifies the access token using a maintained library, trusted signing keys, allowed algorithms, issuer, audience, intended client and lifetime. Derive the SAPL subject from verified claims. Keep service accounts separate from human users.
5. SAPL evaluates `subject`, `action`, `resource` and `environment`. Fetch extra facts only when needed. The server enforces the result before releasing data or committing a change.

Example private request body for a single update. The caller credentials and bearer token travel in headers. The fields below are illustrative. Keep one documented shape across the service, integrations and tests.

```json
{
  "requestId": "27c458e4-8e01-4ca2-9204-ee13e7b7309d",
  "action": "fhir.update",
  "resource": { "resourceType": "Patient", "resourceId": "p1", "versionId": "7" },
  "context": {
    "changedPaths": [
      { "path": "contact[0].telecom[0].value", "operation": "replace" }
    ]
  }
}
```

Example successful reply

```json
{
  "requestId": "27c458e4-8e01-4ca2-9204-ee13e7b7309d",
  "decision": "PERMIT"
}
```

### Decision rules

- Only a complete, valid HTTP 200 response with a matching request ID and explicit `PERMIT` authorizes the checked action. Use a fresh ID for every decision, including individual results and Bundle entries.
- Explicit denials take precedence. No matching policy means deny. Reject unsupported obligations, advice or replacement data. A timeout, malformed reply, wrong ID, failed required lookup or indeterminate decision must never grant access.
- Distinguish an ordinary policy denial from an evaluation failure. An ordinary denial can hide one search result. A failure to evaluate aborts the affected query before any results are returned. Reject an affected write before persistence. Preserve the independent units of work described below.
- Return a generic FHIR `OperationOutcome` or a safe native DICOMweb error. A refused direct read must reveal no protected content or existence details. Use 403 for denied direct clinical reads. Preserve native status and response formats for allowed operations.
- Bound request sizes, lookup counts and wait times. Do not reuse decisions across requests. Keep logs limited to request ID, action, result, safe reason and duration. Exclude tokens, credentials, patient identifiers, UIDs, query values and clinical bodies, including from access logs.

## 4. Make policies replaceable

**The code supplies facts. SAPL decides who can do what.** The rules in section 7 are examples for tests and demonstrations. Do not put role names, example resource lists, organization codes, editable fields or MR restrictions in the authorization service or server plugins.

- Support any R4 resource type HAPI handles for an implemented interaction. Select needed fields by configuration, using familiar R4 JSON paths. Support primitive values, presence, local references, nested fields and repeated values. Keep each Coding's system and code together. Keep stored and incoming values separate.
- A policy can use a verified claim, a local field, a change list or a named lookup. Only allow configured lookups and fields. Never expose a general HTTP proxy or arbitrary FHIR query to clients. Distinguish a missing optional field from an unavailable lookup. A rule requiring a fact needs positive evidence.
- **FHIR lookups** must support resolving a unique resource by identifier, checking a local reference exists, reading selected fields, running a configured search and checking CareTeam membership. Map the verified Keycloak issuer and subject to one current Practitioner through a configured identifier system.
- **Organization affiliation.** Use the configured FHIR search for `PractitionerRole` records linked to that Practitioner. For the demo, require `active = true` and respect the start and end of `period` when present. For each current role, return the local `organization` reference together with its role codes. Keep each organization's codes with that organization. Use request-scoped reuse for repeated lookups during a search.
- **Patient organization.** Read `Patient.managingOrganization` from the Patient version being checked. Match local references to the same Organization by resource type and logical ID. Never match display names, metadata labels or references to a foreign server.
- **CareTeam membership** requires an active CareTeam whose `subject` references the existing Patient and whose `participant.member` references the user's uniquely resolved Practitioner. Both references must belong to the same CareTeam. Respect the team and participant periods when present. Reject ambiguous identities and unsupported references. An organization match alone never establishes membership.
- **DICOM lookups** must verify the requested UID hierarchy in Orthanc, obtain the Patient ID and its issuer, and report modalities for the exact target. Support selected additional scalar DICOM tags by configuration. Check all relevant instances, including across pages. Reject conflicting identities and incomplete required facts.
- **Patient mapping** uses the archive and Issuer of Patient ID to select a FHIR identifier system. Match the DICOM Patient ID to exactly one `Patient.identifier` in that system. An absent issuer needs an explicit mapping. Never assume that DICOM Patient ID equals FHIR logical ID.
- Use narrowly scoped internal readers for these lookups. Keep their credentials and permissions separate from clinical access, test setup and test verification. A reader must never trigger the same clinical policy recursively. Ensure callbacks can finish while the clinical server waits for a decision.

**Proof of flexibility** — Add a test-only rule allowing a nurse to read an active `Organization`, then disable it. With a nurse-only token, demonstrate access to an active Organization, denial for an inactive one and denial after removing the rule. Change only policy and configuration. No application source changes or image rebuilds should be needed to change a rule. A documented policy reload or restart is fine.

## 5. HAPI FHIR requirements

All paths below are relative to `/fhir`. Check the interaction HAPI actually executes, including inside Bundles. A supported route still needs a matching policy.

| Request | Required behavior |
| --- | --- |
| `GET /{type}/{id}` | Check read permission on the actual outgoing resource and version. |
| `POST /{type}` | Check create permission on the parsed resource. Verify that the values used for authorization still match what HAPI will store. |
| `PUT /{type}/{id}` and `PATCH /{type}/{id}` | Update an existing resource only. Apply the same rules to replacement and patch. Support JSON Patch at minimum. |
| `DELETE /{type}/{id}` | Check delete permission on the live resource. Preserve HAPI's integrity checks. |
| `GET /{type}` and form `POST /{type}/_search` | Check permission to search that type, then independently check read permission on every returned resource. |
| `GET /{type}/{id}/_history/{version}` | Check history permission and read access to both the current resource and the requested version. |
| `GET /{type}/{id}/_history`, `GET /{type}/_history` and `GET /_history` | Authorize the requested scope. Check current and historical read permissions for each result. Omit inaccessible versions and deletion records. |
| `GET /{type}/{id}/$meta` | Check permission to read metadata for that instance. Return only the authorized native result. |
| `POST /fhir` with a batch or transaction Bundle | Check the Bundle type, then each entry as if sent directly. A Bundle permit grants no entry permissions. |

### Changes and concurrent requests

Require a current weak ETag such as `If-Match: W/"7"` for field-restricted updates. Honor supplied version conditions on other writes and `entry.request.ifMatch` inside Bundles. A missing required version or a stale version must leave data unchanged.

Compare the stored and proposed **effective resources** after applying the patch. Include added, removed and replaced fields, array changes, extensions, primitive companion fields and client-controlled metadata. Exclude only server-generated changes such as the new version and timestamp. Distinguish changing a value from inserting or reordering its parent. A restricted update must have at least one change and every change must be allowed. Never treat incomplete change details as an empty list.

Recheck the facts about the version and changes that HAPI is about to commit. Roll back if they differ from the authorized change. A write grant gives no read permission. Check any requested response body separately and suppress it if unauthorized. Do not disclose existing values in validation or conflict errors.

### Results and Bundles

- Support basic filters, `_count`, next-page links and one-hop named `_include` and `_revinclude`. Check included resources independently and omit those reached only through denied matches. Apply checks before filling pages and again if the resource changes before release. Omit totals and links that reveal hidden rows. Bind continuations to the original caller and query. Recheck access on each page.
- Batch entries succeed or fail independently. In a transaction, a denied entry, failed required lookup or unauthorized explicit GET rolls back every write. Check resolved references and final stored content. Reject a transaction if a pending change makes the facts used for authorization unreliable. Never silently use stale committed facts.
- Reject unsupported interactions and ambiguous routes, including conditional writes, create-on-update, nested Bundles, unimplemented operations and unsupported query options. Do not allow an unprotected fallback.

## 6. Orthanc DICOMweb requirements

Use `/dicom-web` as the base. In the paths below, `S` is a Study Instance UID, `R` a Series Instance UID and `I` a SOP Instance UID. Verify that each child belongs to its stated parent.

| Operation | Supported paths |
| --- | --- |
| QIDO-RS query, GET | `/studies`, `/series`, `/instances`, `/studies/S/series`, `/studies/S/instances`, `/studies/S/series/R/instances` |
| WADO-RS retrieve, GET | `/studies/S`, `/studies/S/series/R`, `/studies/S/series/R/instances/I` |
| WADO-RS metadata, GET | Each retrieval path followed by `/metadata` |
| STOW-RS store, POST | `/studies` and `/studies/S` |

- **Query.** Authorize starting the query. Check every matching study before applying `offset` and `limit`. For the example policies, series and instance results inherit their study's query decision. Preserve the native filters, ordering and selected fields. An empty authorized result is valid.
- **Retrieve and read metadata.** Authorize the exact target before sending data. A study-level request covers every instance in that study. A series-level request covers only that series. Do not return a partial study when the client requested the whole study.
- **Store.** Authenticate before multipart processing. For each part, extract Patient ID, issuer, modality and all three UIDs from the actual incoming instance. Authorize those bytes before storage, even for a brand-new study. Reject mismatched URL UIDs, conflicting patients, inconsistent series modalities and conflicting UID relationships. Coordinate concurrent stores. Never overwrite an existing instance with different bytes.
- Preserve the native STOW report and independent outcomes. A permitted instance can remain stored when another part is denied. A denied part must never reach storage. Verify this against the archive.
- Close alternative client paths, including native Orthanc REST downloads, direct internal reader endpoints, Explorer, DIMSE, WADO-URI, frames, rendered images and bulk data. Reject unsupported range requests and method overrides. Verify the pinned plugin actually invokes the required checks for retrieval, query and storage.

## 7. Example SAPL policies to ship

Use only three user roles — administrator (`admin`), clinician (`clinician`) and nurse (`nurse`). Internal services use separate credentials. Keep SAPL policy titles short and use plain English.

Keycloak provides the user's identity and application roles. The example policies obtain organization affiliations from FHIR. They require no organization claim and ignore one if present. A FHIR `PractitionerRole` by itself never grants the Keycloak `clinician` role.

A clinician has a **matching organization** when a current `PractitionerRole` for their Practitioner references the same Organization as `Patient.managingOrganization`. For people working in different roles at different hospitals, count only affiliations where the person works as a clinician. Configure the example clinician coding in SAPL and seed it in `PractitionerRole.code`. Any qualifying affiliation can match.

For CareTeam checks, use the active membership definition in section 4. Check the existing Patient's logical ID for Patient updates and the Patient referenced by `Observation.subject` for Observations.

| Example | Permission |
| --- | --- |
| Administrator manages FHIR resources | Read, create, update and delete any supported FHIR resource, including Patients, Observations, CareTeams and Practitioners. No CareTeam membership is required. |
| Clinicians read Patients | Allow a read if the clinician has a matching organization **OR** belongs to an active CareTeam for the Patient. Either condition is sufficient. |
| Nurses read Patients | Read a Patient only through active CareTeam membership. The nurse's organization does not affect this permission. |
| Clinicians update Patients | Update any field HAPI allows the client to change on a Patient in their care. |
| Nurses update Patients | Update only `Patient.contact` and `Patient.telecom`, including their descendants, for a Patient in their care. Reject the entire update if it changes any other field. |
| Clinicians and nurses read Observations | Read an Observation only if its subject is a Patient in their care. |
| Clinicians and nurses create Observations | Check the submitted `Observation.subject` before storing the Observation. Require a reference to an existing local Patient in their care. Apply normal FHIR validation without additional status or coding restrictions. |
| Users submit Bundles | Nurses, clinicians and administrators can submit batches and transactions. Each entry still needs permission. |
| Clinician uses DICOMweb | Require a resolved Practitioner and a current clinician affiliation in FHIR. Check active CareTeam membership for each mapped Patient. Allow QIDO results and STOW for any modality. Allow WADO retrieval and metadata only when every instance in the requested target is MR. |

### How the permissions work together

- Read access includes direct reads, type searches, instance and type history, version reads and `$meta`. Apply the read rule to every result and every version as described in section 5. Only administrators can request system history.
- Only administrators can create or delete Patients, update or delete Observations, or change CareTeam, Practitioner, PractitionerRole and Organization records. Enforce these rules on Bundle entries too.
- A user with multiple roles receives the permissions of each role, subject to explicit denials. An administrator retains full FHIR access when also assigned another role.
- A missing `managingOrganization` or an empty set of current affiliations makes the organization condition false. A confirmed CareTeam membership still permits the clinician to read the Patient. Stop once either condition succeeds. If a required lookup fails, apply the error rules in section 3.
- An organization match alone never grants Patient updates or Observation access. A clinician on the CareTeam of a Patient from another organization can read and update the Patient and read or create Observations for that Patient.
- DICOMweb requires the clinician role even for an administrator. The clinician's current organization may differ from the Patient's. The broader Patient read permission never grants access to images.
- Deny everything else by default. Keep these grants in the example policies.

**Mixed study example** — A clinician on the patient's team can find a study with MR and CT in QIDO. Whole-study retrieval and metadata are denied. Retrieving the MR series or its individual MR instance succeeds. Retrieving the CT series fails.

## 8. Docker and the README

Use Docker Compose with Linux containers. Build the plugins, application and tests in Docker. Pin compatible images and dependencies. Include health checks and wait for readiness with a timeout. Persist Keycloak, HAPI and Orthanc data in named volumes. Provision the local realm, clients, policies, identifier mappings and synthetic data automatically. Repeated startup must preserve edits and avoid duplicate records.

Publish only Keycloak on `127.0.0.1:8180` by default. Keep clinical servers, ABAC, SAPL and databases on private networks. Supply a small demo client in Compose so a developer can try both servers without exposing them. Configure an issuer that works for the host and containers. Support human login with authorization code and PKCE. Use separate automated test identities. Generate local credentials during setup, keep them out of source control and avoid any permanent setup bypass.

Start the root README with the prerequisites and the two command blocks below. These are **commands for the new implementation to support**. Verify them on a clean checkout before publishing the README. Keep them usable in PowerShell and Bash with Docker alone. Avoid a manual Keycloak console setup or a host language toolchain.

### Run the demo

```sh
docker compose up -d --build --wait
docker compose run --rm --build demo
```

The first command starts the complete stack. The second runs example requests and prints expected and actual outcomes for an allowed and denied FHIR read and an allowed and denied DICOMweb retrieval. Exit nonzero on a mismatch. Keep the demo and test runners out of normal startup using Compose profiles.

### Run all tests

```sh
docker compose -p healthcare-abac-tests -f compose.test.yaml run --rm --build tests
```

Make this command start its own dependencies, wait for readiness, prepare isolated synthetic data, run every required suite, print a summary and return a nonzero exit code on failure. Ensure it picks up changed application code. Share Compose definitions where practical. The test project must publish no ports and share no persistent state or credentials with the demo. Test setup must work again after an interrupted run.

### Inspect and stop

```sh
docker compose ps
docker compose logs --tail 100
docker compose down
docker compose -p healthcare-abac-tests -f compose.test.yaml down -v
```

Explain that the last command deletes **only the separate test project's volumes**. Keep demo data on normal shutdown. In the rest of the README, include the tested Compose version, where to log in, how to try a custom request with a token from inside the network, one policy edit and how to apply it, expected output and common startup problems. Keep the quick start short.

## 9. Acceptance tests and implementation order

Use unit tests for local logic, real SAPL policy tests for grants and denials, and HTTP integration tests with actual Keycloak tokens, HAPI, Orthanc, ABAC and SAPL. Test doubles are useful for injecting failures. They cannot establish that the real plugins work.

Seed `Organization/hospital-a` and `Organization/hospital-b`. Set `Patient.managingOrganization` to the first for Patient A and the second for Patient B. Give the Patients distinct identifiers. Seed Practitioners and active PractitionerRoles for two clinicians at Hospital A and a nurse at Hospital B. Assign the first clinician and the nurse to Patient A's CareTeam and the second clinician to Patient B's CareTeam. Include an administrator, a user with none of the three roles, combined-role test accounts, Observations for both patients and synthetic MR, CT and mixed studies. Use more than one result page.

Build in the following order. Run each step's tests before moving on. **Complete all five steps** for the MVP.

| Step | Evidence required |
| --- | --- |
| 1. Connect both servers | Start from a clean checkout with Docker. Obtain a real token. Show one allowed and one denied Patient read and MR retrieval. Reject missing, expired and wrong-audience tokens, an unknown caller, a mismatched server identity and an unmatched policy. |
| 2. Verify attributes and policies | Remove and restore the first clinician's membership for Patient A with the same token. Verify that updates, Observation access and imaging access change immediately while the Patient remains readable. Separately revoke and restore the nurse's membership and verify that Patient reads follow membership. Test expired participation, an unknown issuer, zero or two identifier matches, the same Patient ID under two issuers, overlapping roles and the configurable Organization rule. Prove internal readers cannot perform unrestricted clinical reads or writes. |
| 3. Verify FHIR | Test all supported interactions and the role checks below. Inspect stored state. Test stale writes, permission changes between pages, hidden includes, historical subject changes, suppression of unauthorized write response bodies, batch independence and full transaction rollback. |
| 4. Verify DICOMweb | Test every path family. Check allowed results appear on the first page even when denied studies sort first. Verify the mixed study example, a mixed-patient STOW with exactly one stored part, duplicates, concurrent conflicting uploads, invalid UID parents and blocked native routes. Inspect actual stored instances and original bytes. |
| 5. Verify failures and usability | Test unavailable ABAC, SAPL and required readers, timeouts, malformed and mismatched decisions on both servers, and failure during result filtering. Confirm no protected bytes or unauthorized writes. Restart the demo and check persistence. Run the README commands from scratch, then run tests again while the demo is running. |

### FHIR permission checks

- Verify administrator read, create, update and delete on a resource type outside the examples, such as `Encounter`, without any CareTeam membership. An administrator without the clinician role cannot use DICOMweb.
- Verify all four combinations for clinician Patient reads. The first clinician can read A through both conditions and cannot read B. The second can read A through organization alone and B through CareTeam alone. Check direct reads, filtered search results, history, metadata and Bundle entries.
- Run the demo without an organization claim. Confirm that a conflicting token claim or metadata label cannot grant or remove access. With the same token, deactivate the second clinician's Hospital A role. Access to A must end on the next request while B remains readable through CareTeam membership. Restore the role and verify access to A returns.
- Test an expired role, a future role, multiple current affiliations and a non-clinician role at another hospital. A missing `managingOrganization` must still allow a team member to read the Patient. A clinician outside the team needs a matching current affiliation.
- Verify that organization alone never grants DICOMweb access. The second clinician can retrieve an MR study for B through the existing imaging rule while affiliated with Hospital A. Deactivating the only clinician affiliation must block imaging even though B remains readable through the CareTeam.
- The nurse can read Patient A across organizations and cannot read Patient B despite sharing its organization. Verify that a nurse's search returns only Patient A.
- The first clinician and the nurse can read and create Observations for Patient A only. The second clinician can read and create Observations for Patient B only. Filter Observation searches accordingly. Reject an Observation with a missing or unresolved subject.
- Deny the second clinician's update to Patient A despite read access. Allow that clinician to update Patient B's phone number and receive the updated Patient when requested. Verify the stored change independently.
- Allow the first clinician to update Patient A's name and phone number together. Allow the nurse to add or remove a contact and change a phone number. Deny the nurse's combined name and phone edit without storing either change. Repeat with PUT and PATCH. Deny updates to Patient B by both users.
- Deny Patient creation and deletion and Observation updates and deletion for both clinical roles. Deny attempts by the first clinician or nurse to change a Practitioner, create their own affiliation or join Patient B's CareTeam, directly and through a Bundle. Verify that neither gains access to Patient B.
- Test a successful transaction and a rollback. For each denied write, inspect the target independently with a restricted test identity. Use an isolated test policy to permit a write without read access and verify both the committed change and the absence of a clinical response body.

## 10. Compatibility and limits

Keep the following work separate from the core MVP. Leave each unsupported route or format closed until its integration tests pass.

- **Additional PATCH formats.** The previous implementation also covered XML Patch and FHIRPath Patch. Apply the same effective-change checks to each format before enabling it, including in Bundles.

Document remaining limitations honestly, especially concurrent archive changes during retrieval, independent reads across servers, and token claims that remain valid until expiry. Do not promise immediate revocation of a transfer already in progress. Production hardening, additional clinical servers, benchmarks and a management UI are outside this MVP.

### Implementation references

Use the documentation for the versions you pin. Verify hook behavior with the running containers.

- [FHIR R4 PractitionerRole](https://hl7.org/fhir/R4/practitionerrole-definitions.html) and [Patient.managingOrganization](https://hl7.org/fhir/R4/patient-definitions.html#Patient.managingOrganization)
- [HAPI FHIR authorization interceptor](https://hapifhir.io/hapi-fhir/docs/security/authorization_interceptor.html) and [Orthanc DICOMweb plugin](https://orthanc.uclouvain.be/book/plugins/dicomweb.html)
- [JWT best current practices, RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html) and [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)
- [Docker Compose up](https://docs.docker.com/reference/cli/docker/compose/up/) and [Docker Compose run](https://docs.docker.com/reference/cli/docker/compose/run/)
