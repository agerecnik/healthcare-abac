# Healthcare ABAC Architecture

This document follows a tailored [arc42 template](https://arc42.org/overview) and retains the [original section numbering](https://docs.arc42.org/).

## 1. Introduction and Goals

Healthcare ABAC provides fine-grained attribute-based access control (ABAC) for clinical records and medical images. The same care team membership can determine who may update a patient record and retrieve a study from the imaging archive.

| Quality goal | Architectural approach |
| --- | --- |
| Consistent decisions | Both clinical servers use the same policy engine and attribute mappings. |
| Current clinical context | The ABAC service resolves relationships from clinical records as needed. |
| Configurability | External files express access rules in the Streaming Attribute Policy Language (SAPL). |
| Data protection | Servers check resources before disclosure. HAPI also verifies changes before commit. |

## 3. Context and Scope

Clinicians, nurses and administrators use client applications that obtain bearer tokens from Keycloak, the OpenID Connect identity provider. Clients send clinical requests directly to one of two servers.

- **HAPI FHIR** stores Fast Healthcare Interoperability Resources (FHIR) Release 4 records. Its `/fhir` interface accepts resources in JavaScript Object Notation (JSON).
- **Orthanc** stores Digital Imaging and Communications in Medicine (DICOM) instances. Its `/dicom-web` interface supports queries, image and metadata retrieval, and multipart uploads.

The authorization system comprises integrations inside both servers, the ABAC service and SAPL. The clinical servers return responses directly to clients.

## 4. Solution Strategy

Enforcement runs inside each server so it can inspect the data about to be returned or stored. HAPI handles resource parsing, persistence and transactions. Orthanc's native DICOMweb plugin handles imaging requests and multipart data. Reusing these capabilities ties enforcement to each server's integration mechanisms.

Keycloak authenticates users. The ABAC service validates tokens, assembles policy input and coordinates clinical lookups. SAPL returns a single decision per evaluation. The servers deny access by default. This separation lets authors change policies independently of server code, but adds synchronous calls to clinical requests.

## 5. Building Block View

```mermaid
flowchart BT
    C[Client application]
    subgraph H[HAPI FHIR]
        F[Authorization integration]
        FR[Private FHIR reader]
    end
    K[Keycloak]
    subgraph O[Orthanc]
        D[Authorization integration]
        DR[Private DICOM reader]
    end
    A[ABAC service]
    S[SAPL policy decision point]
    P[SAPL policies]

    C -->|FHIR| F
    C -->|Sign in| K
    C -->|DICOMweb| D
    F -->|Check access| A
    D -->|Check access| A
    K <-->|Keys and reader tokens| A
    A -.->|Read clinical data| FR
    A -.->|Read instance tags| DR
    A -->|Evaluate| S
    S -.->|Attribute callbacks| A
    S -->|Loads| P
```

| Building block | Responsibility |
| --- | --- |
| Client application | Obtains the user's access token and presents it with each clinical request. |
| Keycloak | Issues signed user tokens with realm roles and separate service tokens for private readers. |
| HAPI FHIR and its integration | A request filter, interceptors and provider hooks form a Policy Enforcement Point (PEP). They guard reads, writes, searches and Bundle entries. |
| Orthanc and its integration | Python hooks form the DICOMweb PEP. They authorize retrievals, filter query results by study before applying offsets and limits, and check each uploaded instance independently. |
| ABAC service and private readers | The service coordinates decisions and shares the Policy Information Point (PIP) role with the readers. The readers extract clinical data. The service resolves identifiers and derives policy attributes. |
| SAPL and policy files | SAPL is the Policy Decision Point (PDP). It evaluates the subject, action, resource and environment against the loaded policies, requesting additional attributes as needed. |

## 6. Runtime View

### Retrieving a magnetic resonance study

The [retrieval policy](policies/dicom-retrieve.sapl) checks a clinician's access to a magnetic resonance (MR) study. Orthanc supplies instance attributes before SAPL evaluates the request. The diagram assumes a current clinician affiliation, groups related FHIR reads and omits repeated service token checks.

```mermaid
sequenceDiagram
    participant C as Client
    participant K as Keycloak
    participant O as Orthanc
    participant A as ABAC service
    participant S as SAPL
    participant H as HAPI FHIR

    C->>K: Sign in, exchange code
    K-->>C: Access token
    C->>O: GET /dicom-web/studies/{study} with token
    O->>A: Authenticate token
    A-->>O: Authenticated
    O->>A: Authorize study retrieval
    A->>O: Read instance tags
    O-->>A: PatientID, issuer, modality
    A->>S: Evaluate dicom.retrieve
    S->>A: Get affiliations
    A->>H: Find Practitioner, then PractitionerRoles
    H-->>A: Practitioner and role records
    A-->>S: Affiliations and codes
    S->>A: Check CareTeam
    A->>H: Find Patient by mapped identifier
    H-->>A: Matching Patient records
    A->>H: Check Patient and read CareTeams
    H-->>A: Teams and participants
    A-->>S: Membership result
    opt Current team member
        S->>A: Get instance attributes
        A-->>S: Collected tags
    end
    S-->>A: Policy decision
    A-->>O: PERMIT or DENY
    alt PERMIT
        O->>O: Retrieve via plugin
        O-->>C: 200 with study data
    else DENY
        O-->>C: 403 without study data
    end
```

The ABAC service matches the token subject to a unique Practitioner using the configured identifier system. The policy requires both a clinician role in the token and a current, active PractitionerRole with an organization and a clinician code.

All selected instances must agree on `PatientID` and `IssuerOfPatientID`. The issuer selects a FHIR identifier system. The identifier must resolve to one Patient. An active CareTeam for that Patient must include the Practitioner, with both team and participant periods in effect. Every requested instance must be MR. A mixed study can therefore be denied even when its MR series is accessible.

In the demo, removing Alice from Patient A's CareTeam blocks her next study retrieval with the same access token. Her organizational affiliation still permits reading Patient A under the [Patient read policy](policies/patient-read.sapl).

### FHIR interactions

- For **resource reads**, HAPI authorizes the requested representation and verifies that the outgoing resource matches it. Reading an older version also requires history permission and access to the current resource.
- For **field-restricted updates**, HAPI reports which paths changed and whether `If-Match` matches the current version. Under the example policy, a nurse replacing a Patient to edit a phone number must preserve unrelated fields. Omitting one counts as a removal. JSON Patch also requires read permission.
- For **search and pagination**, HAPI checks search permission and filters candidates before filling each page. It expands references only for visible matches and authorizes each related resource separately. Results omit the total. Following a short-lived `next` link with the same token reruns the query and access checks, skipping previous matches.
- For **batches and transactions**, HAPI checks the Bundle and each entry. Batch entries run serially with independent outcomes. Transactions are atomic. In a mixed transaction, explicit reads see the final uncommitted writes. A denied or failed explicit read rolls back the transaction.

## 7. Deployment View

Docker Compose shares [service definitions](compose.base.yaml) across three modes. See the [README](README.md) for commands.

| Mode | Initialization and storage | Published services |
| --- | --- | --- |
| [Normal](compose.yaml) (default) | Empty clinical stores on first start. Named volumes retain credentials, Keycloak data, FHIR records and the archive. | Keycloak on `127.0.0.1:8180` by default |
| [Demo](compose.demo.yaml) | Separate persistent volumes. HAPI imports synthetic records before accepting traffic. A seed job uploads images through authorized DICOMweb requests. | Same Keycloak binding |
| [Test](compose.test.yaml) | Separate credentials, users and policy copy. Temporary clinical stores are refreshed for each suite. A fault simulator exercises dependency failures. | None |

The setup job generates service credentials and the initial realm for Keycloak to import. HAPI and Orthanc share a private network with the on-demand curl client in normal mode. Each clinical server hosts its private `/attributes` reader on the same port as its clinical interface. The ABAC service reaches both servers and connects to SAPL on an internal policy network.

## 8. Crosscutting Concepts

### Identity propagation

Normal login uses the authorization code flow with Proof Key for Code Exchange (PKCE). The demo's `automation` client uses the password grant.

Clinical servers send their key, the bearer token and a fresh request identifier to `/v1/authenticate` and `/v1/authorize`. The ABAC service checks the signature, issuer, audience, lifetime and client. It obtains separate reader tokens from Keycloak using client credentials. Each reader calls the ABAC service to authenticate its token.

### Decision handling

A protected operation or disclosure requires an explicit `PERMIT` in a valid response matching the request identifier. Invalid credentials produce `401`. Denial or lack of an applicable grant produces `403` for direct access or excludes a search candidate.

A negative membership answer is valid. A failed or unfinished lookup, malformed decision or evaluation timeout produces `503` for the affected operation. Queries abort, but batch entries and uploaded instances can succeed independently.

### Attribute and policy configuration

Deployment settings supply service addresses and identity parameters. The clinical servers and ABAC service load [attribute mappings](config/attributes.json) at startup. SAPL watches the [policy directory](policies/). Each decision gets a unique callback address valid only during evaluation. The ABAC service can reuse lookups within one FHIR page or DICOMweb query.

### Write integrity and concurrency

HAPI compares current and proposed content, excluding server-managed version and timestamp fields. Before commit it verifies the stored result against the authorized change. Returning the stored representation requires a separate read decision. A policy denial suppresses the body. An evaluation failure rolls back the write.

HAPI allows concurrent reads and takes an exclusive lock for writes and Bundles. Orthanc serializes clinical operations. Private readers bypass these locks and see committed data. The ABAC service rejects lookups that could depend on pending transaction writes to the same resource type.

## 11. Risks and Technical Debt

| Limitation | Implication and current safeguards |
| --- | --- |
| Process-local locking | Concurrency controls assume one HAPI instance and one Orthanc instance. They cannot coordinate replicas. |
| Independent transactions | FHIR changes and DICOM transfers have no shared transaction. A team change affects subsequent requests but cannot revoke a transfer underway. |
| Synchronous dependencies | Slow or unavailable services can block access. Timeouts and bounded requests limit waiting and prevent disclosure on evaluation failure. |
| Live pagination | Changes between pages can affect results. Token-bound links track prior matches without providing snapshot isolation. |
| HAPI integration | Authorization depends on provider bindings and hook order. The Dockerfile pins the HAPI version. Integration tests exercise paging, retries and rollback. |
| Callback routing | Callback state lives in memory. SAPL must reach the ABAC process that created the callback address. |
| External deployment | Compose provides no Transport Layer Security (TLS) termination. Outbound clients use standard certificate trust settings. Tests cover address configuration but do not verify external TLS connections end to end. |
