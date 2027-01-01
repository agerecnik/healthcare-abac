# Healthcare ABAC

Healthcare ABAC provides attribute-based access control (ABAC) for applications that use HAPI FHIR for clinical records and Orthanc for medical images. It supports Fast Healthcare Interoperability Resources (FHIR) Release 4 and DICOMweb, the web services for Digital Imaging and Communications in Medicine (DICOM).

[Architecture](ARCHITECTURE.md)

To decide whether a clinician may retrieve an image, Healthcare ABAC can match a DICOM study to a FHIR Patient and check the clinician's current CareTeam membership. Access can also depend on organizational affiliation, resource content and proposed changes.

You configure these rules outside the application using the [Streaming Attribute Policy Language (SAPL)](https://sapl.io/docs/latest/2_0_TheSAPLPolicyLanguage/).

## Features

- Keycloak authentication for FHIR and DICOMweb clients.
- Configurable SAPL policies based on roles and clinical relationships.
- Resource-level access checks and field-level restrictions on FHIR updates.
- Filtering of search results and authorization of individual FHIR Bundle entries.
- Authorization of DICOMweb queries, retrievals and uploads.

## Example access policies

The bundled SAPL policies are configurable examples.

| Request | When the example policies permit it |
| --- | --- |
| [Clinician reads a Patient](policies/patient-read.sapl) | They have a current clinician affiliation with the patient's managing organization or belong to the patient's active CareTeam. |
| [Clinician updates a Patient](policies/clinician-update.sapl) | They belong to the patient's active CareTeam. |
| [Nurse updates a Patient](policies/nurse-update.sapl) | They belong to the patient's active CareTeam, supply the current entity tag in `If-Match` and change only `contact`, `telecom` or both. |
| [Clinician or nurse reads or creates an Observation](policies/observation.sapl) | They belong to the active CareTeam of the patient referenced by the Observation. |
| [Clinician retrieves magnetic resonance (MR) images](policies/dicom-retrieve.sapl) | They have a current clinician affiliation, belong to the patient's active CareTeam and request only MR instances. |

## Prerequisites

Use Docker with Linux containers, BuildKit and Docker Compose v2 or later with support for [additional build contexts](https://docs.docker.com/reference/compose-file/build/#additional_contexts) and `up --wait`. The first build downloads images and dependencies. Run commands from the repository root.

Local Python is optional. The [login utility](tools/login.py) below needs Python 3.9 or later and a browser. The demo and tests run entirely in containers.

## Quick start

**Normal mode is the default.** The demo provides synthetic users, records and images without manual configuration.

```sh
docker compose -f compose.demo.yaml up -d --build --wait
docker compose -f compose.demo.yaml run --rm --build demo
```

The client signs in as Alice, a member of Patient A's CareTeam. Reading Patient A and retrieving MR study A both return `200 OK`. Requests for Patient B and study B return `403 Forbidden`. The client prints each result and exits with a nonzero status on any mismatch.

Stop the demo before starting normal mode. Both use port `8180` by default. Each keeps its own data in Docker volumes after shutdown.

```sh
docker compose -f compose.demo.yaml down
```

## Running without demo data

On first startup, normal mode has empty clinical stores and no application users.

```sh
docker compose up -d --build --wait
```

<details>
<summary>Set up Keycloak and create your first application user</summary>

Read the temporary administrator password locally and keep it private.

```sh
docker compose exec -T keycloak cat /opt/keycloak/data/h2/bootstrap-password
```

1. Sign in to the [Keycloak admin console](http://localhost:8180/admin/) as `bootstrap` in the `master` realm.
2. Under **Users → Create new user**, enter a username, first and last name, and email. Save and set a password under **Credentials**. Under **Role mapping → Assign role**, filter by realm roles and assign `admin`.
3. Verify that this permanent administrator can manage the `healthcare` realm in a separate browser session. Then remove the [temporary administrator](https://www.keycloak.org/server/bootstrap-admin-recovery) from `master`.
4. Switch to `healthcare`. Repeat step 2 for a separate application user. In this realm, `admin` grants FHIR access only.

</details>

Run the command for your shell. Open the printed address and sign in as the **application user** within three minutes. The utility listens temporarily on `127.0.0.1:8765`. Your shell captures the access token in `$TOKEN`.

**PowerShell**

```powershell
$TOKEN = python tools/login.py
```

**Bash**

```bash
TOKEN=$(python3 tools/login.py)
```

Only Keycloak is published to the host, on `127.0.0.1:8180`. HAPI, Orthanc, the ABAC service and SAPL stay inside Docker. Search for patients from either shell using the bundled curl client.

```sh
docker compose run --rm -T curl -sS -i -H "Authorization: Bearer $TOKEN" http://hapi:8080/fhir/Patient
```

Expect `200 OK` and a FHIR search Bundle with no matches on fresh storage. Stop normal mode with `docker compose down`.

## Configuration

- [`.env.example`](.env.example) lists deployment settings. To change the Keycloak port, set `KEYCLOAK_PORT=18180` in a root `.env` file before first startup. The console moves to `http://localhost:18180/admin/`.
- [`config/attributes.json`](config/attributes.json) maps clinical identifiers, fields and DICOM tags to policy attributes. Restart HAPI, Orthanc and the ABAC service after edits.
- [`policies/`](policies/) contains the SAPL rules. SAPL reloads changes automatically. Normal and demo modes share this directory.

## Running the tests

```sh
docker compose -f compose.test.yaml run --rm --build tests
```

The isolated test project uses temporary clinical storage, separate identities and a copy of the policies. It checks authentication, policy decisions, FHIR and DICOMweb operations, concurrency and failure handling. Look for `ABAC unit suite passed`, a final `OK` and exit status zero.

Stop the test environment after the run.

```sh
docker compose -f compose.test.yaml down
```

## Limitations

The bundled deployment is for local development and evaluation with synthetic data. It uses unencrypted connections and Keycloak in development mode. FHIR updates require an existing resource identifier. The Orthanc integration does not support individual frame retrieval.
