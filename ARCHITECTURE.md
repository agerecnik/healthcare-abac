# Healthcare ABAC architecture

[Back to the README](README.md) · Selected sections of [arc42](https://arc42.org/overview)

## 1. Introduction and Goals

Healthcare ABAC uses current clinical information to control access to records and images. Removing a clinician from a patient's care team can prevent both edits to the patient's record in HAPI FHIR and image downloads from Orthanc.

The goals are to keep rules in one place, apply changes in care team membership on the next request and allow access only when a policy explicitly permits it.

## 3. Context and Scope

Clinicians, nurses and administrators sign in through Keycloak. Their application sends the access token directly to the server that holds the data.

| Server | Default path | What clients can do |
| --- | --- | --- |
| HAPI FHIR | `/fhir` | Read and change FHIR R4 resources in JSON, search records, view history and submit Bundles. |
| Orthanc | `/dicom-web` | Search for images, download studies, series, instances or metadata, and upload DICOM instances. |

Each server returns data directly to the client. Image files never pass through the ABAC service.

## 4. Solution Strategy

**Check access inside each server.** HAPI compares proposed edits with stored records. Orthanc filters search results by study before dividing them into pages. It checks each uploaded instance before storing it.

**Share the rules.** Both servers use the same ABAC service and policy engine. The engine reloads rules written in the Streaming Attribute Policy Language (SAPL) when the files change. Neither server needs a rebuild.

## 5. Building Block View

Dashed arrows show requests for additional information.

```mermaid
flowchart TD
    C["Client application"] -->|Sign in| K["Keycloak"]
    C -->|FHIR requests| H["HAPI FHIR"]
    C -->|DICOMweb requests| O["Orthanc"]
    H -->|Check access| A["ABAC service"]
    O -->|Check access| A
    A -.->|Get signing keys and service tokens| K
    A -.->|Look up patients and care teams| H
    A -.->|Read DICOM metadata| O
    A -->|Request a decision| S["SAPL policy engine"]
    S -.->|Ask for more details| A
    S -->|Load rules| P["SAPL policies"]
```

| Component | Responsibility |
| --- | --- |
| Keycloak | Signs users in and issues tokens for users and services. |
| [HAPI FHIR](hapi/src/) and [Orthanc](orthanc/src/) | Java code in HAPI and a Python plugin in Orthanc enforce decisions before returning or changing data. Each server acts as a **Policy Enforcement Point (PEP)**. |
| [ABAC service](abac-service/src/) | This NestJS service checks the user's identity, describes the requested action to SAPL and answers questions about the clinical data. |
| [SAPL policies](policies/) and policy engine | Define and evaluate the conditions for access. The engine is the **Policy Decision Point (PDP)**. |

HAPI and Orthanc each provide an internal `POST /attributes` endpoint. The ABAC service uses a separate token for each server. HAPI can return care team members. Orthanc can return patient IDs and imaging details. Together with the ABAC service, these endpoints act as the **Policy Information Point (PIP)**.

## 6. Runtime View

### Can Alice download Patient A's MR study?

Alice signs in as a clinician and requests a magnetic resonance (MR) study. The diagram groups related lookups to show how the services reach a decision.

```mermaid
sequenceDiagram
    participant C as Client
    participant O as Orthanc
    participant A as ABAC service
    participant S as SAPL
    participant H as HAPI FHIR

    C->>O: Request study with Alice's token
    O->>A: Validate the token
    A-->>O: Token is valid
    O->>A: May Alice download this study?
    A->>O: Get metadata for each instance
    O-->>A: Patient ID, issuer and modality
    A->>S: Evaluate the retrieval policy
    S->>A: Check Alice's role and care team
    A->>H: Find Alice, the patient and the care team
    H-->>A: Roles, organizations and team members
    A-->>S: Alice's roles and team membership
    opt Alice meets the role and team requirements
        S->>A: Get the modality of each instance
        A-->>S: DICOM metadata from Orthanc
    end
    S-->>A: Allow or deny
    A-->>O: Return the decision
    alt Allowed
        O-->>C: 200 OK with the study
    else Denied
        O-->>C: 403 Forbidden
    end
```

The [retrieval policy](policies/dicom-retrieve.sapl) and the ABAC service check four things.

1. **Who is Alice?** Her token must include the `clinician` role. Her user ID must match one FHIR `Practitioner` with a current, active `PractitionerRole` as a clinician at an organization.
2. **Whose study is it?** All instances must share the same `PatientID` and `IssuerOfPatientID`. The issuer tells the service which hospital's numbering system to use. The ID must match exactly one FHIR `Patient` in that system.
3. **Is Alice on the care team?** Her membership in the patient's active `CareTeam` must be current.
4. **Is every instance MR?** A study containing both MR and CT images fails this check. Alice can still request the MR series on its own.

**What if Alice leaves the care team?** Her next download is denied even with the same token. She can still [read Patient A's record](policies/patient-read.sapl) because her `PractitionerRole` links her to the organization named in `Patient.managingOrganization`.

### How HAPI checks FHIR requests

- **Reads** — A user requesting an older version needs permission to view history and read both the requested and current versions.
- **Updates** — A nurse changing a phone number with `PUT` must preserve unrelated fields. Leaving out the patient's name would delete it, so the [nurse policy](policies/nurse-update.sapl) rejects the edit. HAPI checks read permission before applying JSON Patch.
- **Searches** — HAPI fills each page with records the user can read. It checks related records separately and omits the total count. A `next` link requires the same token and repeats the access checks.
- **Bundles** — HAPI checks the Bundle and each entry. Batch entries succeed or fail independently. In a transaction, all changes succeed or fail together. HAPI runs any requested reads before committing the writes so a denied or failed read rolls back the changes.

## 7. Deployment View

The three Docker Compose modes share [service definitions](compose.base.yaml). The [README](README.md) lists the commands.

| Mode | Initial data and storage | Accessible from the host |
| --- | --- | --- |
| [Normal](compose.yaml) | Starts empty. Docker volumes retain records, images, accounts and credentials. | Keycloak at `127.0.0.1:8180` by default |
| [Demo](compose.demo.yaml) | Loads synthetic records and uploads images through DICOMweb. Uses separate persistent volumes. | Keycloak on the same default port |
| [Test](compose.test.yaml) | Uses test accounts, a copy of the policies and fresh clinical data for each run. | No services |

The setup container prepares credentials and the Keycloak realm. HAPI and Orthanc serve `/attributes` on the same ports as their clinical APIs. Both stay inside Docker, where the normal mode curl client can reach them.

## 8. Crosscutting Concepts

### Authentication and access decisions

Normal login uses the authorization code flow with PKCE. The demo uses a separate client and a password grant. The ABAC service checks the token's signature, issuer, audience, lifetime and client. Each server requires a valid `PERMIT` response matching its request ID.

| Situation | What the client sees |
| --- | --- |
| Missing or invalid access token | `401 Unauthorized` |
| No policy allows access | `403 Forbidden` for a direct request. Searches omit records the user cannot read. |
| A required check fails or times out | `503 Service Unavailable` for the affected operation. Searches stop instead of returning partial results. |

For Alice's download, confirmed removal from the team means `403`. If HAPI cannot answer the membership question, the result is `503`.

### Clinical data and updates

The [attribute configuration](config/attributes.json) selects identifiers, FHIR fields and DICOM tags for policies. The ABAC service can reuse lookups within one FHIR page or DICOMweb query.

Once HAPI resolves references, it checks that the saved record matches the approved change. Returning the updated record requires a separate read check. If the policy denies the read, HAPI can save the change without returning the record. If the check cannot finish, HAPI rolls back the write.

## 11. Risks and Technical Debt

| Situation | Practical consequence |
| --- | --- |
| Multiple servers | HAPI allows concurrent reads but runs writes and Bundles exclusively. Orthanc handles one clinical operation at a time. These controls work only within one copy of each server. |
| FHIR changes during an image transfer | HAPI and Orthanc cannot roll back each other's changes. Removing a team member cannot stop a transfer already underway. |
| Slow or unavailable services | Requests can time out with `503`. SAPL must send follow-up questions to the ABAC process handling the original request. |
| Changes between pages | Each page reflects current data and permissions, so results can change during a search. |
| HAPI upgrades | Changes in the order of HAPI's checks can affect access decisions. Verify writes, Bundles, retries and pagination with the integration tests. |
| External deployment | Compose uses HTTP and Keycloak development mode. External HTTPS connections and reverse proxies remain unverified. |
