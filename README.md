# Healthcare ABAC

Healthcare ABAC provides attribute-based access control for HAPI FHIR and Orthanc DICOMweb. You can define who can read or change clinical records and who can find, download or upload medical images.

For example, a clinician at Hospital A can read a patient record managed by that hospital. To download the patient's magnetic resonance (MR) study, the clinician also needs to be on the patient's care team.

[Architecture](ARCHITECTURE.md) · [Example permissions](#example-permissions) · [Run the tests](#run-the-tests)

> **Use synthetic data only.** This setup is for local development. It uses unencrypted HTTP and runs Keycloak in development mode.

## Try the demo

You need Docker with Linux containers, BuildKit and Docker Compose v2 or later with support for [additional build contexts](https://docs.docker.com/reference/compose-file/build/#additional_contexts) and `up --wait`. Run the commands from the repository root. The demo and tests run entirely in Docker.

```sh
docker compose -f compose.demo.yaml up -d --build --wait
docker compose -f compose.demo.yaml run --rm --build demo
```

The demo creates synthetic users, records and images. It signs in as Alice, a clinician at Hospital A and a member of Patient A's care team. Patient B has a different hospital and care team.

| Request | Patient A | Patient B |
| --- | --- | --- |
| Read the patient record | `200 OK` | `403 Forbidden` |
| Download the MR study | `200 OK` | `403 Forbidden` |

Stop the demo before starting normal mode. Both use port `8180` by default. Each keeps its own data after shutdown.

```sh
docker compose -f compose.demo.yaml down
```

## Example permissions

You can change the [SAPL policies](policies/) without editing the application code. Only active care team memberships count.

| Role | What the example policies allow |
| --- | --- |
| [Administrator](policies/administrator.sapl) (`admin`) | Read, create, update and delete FHIR resources. This role alone grants no DICOMweb access. |
| Clinician | [Read a Patient](policies/patient-read.sapl) if the clinician works for the patient's managing organization **or** belongs to the patient's care team. [Update the Patient](policies/clinician-update.sapl) only as a team member. |
| Nurse | [Read a Patient](policies/nurse-patient.sapl) as a member of the patient's care team. [Edit only `contact` and `telecom`](policies/nurse-update.sapl). Send the `ETag` from the last read in the `If-Match` header. The version must still be current. |
| Clinician or nurse | [Read and create Observations](policies/observation.sapl) as a member of the patient's care team. |

To [find or upload images](policies/dicom-study.sapl), a clinician must have an active clinician role at an organization and belong to the patient's care team. For [downloads and metadata](policies/dicom-retrieve.sapl), every requested instance must also be MR.

## Run without demo data

Normal mode is the default. On first startup, it contains no patient records, images or application users.

```sh
docker compose up -d --build --wait
```

<details>
<summary>First startup — create a Keycloak administrator and a separate application user</summary>

Read the temporary administrator password locally and keep it private.

```sh
docker compose exec -T keycloak cat /opt/keycloak/data/h2/bootstrap-password
```

1. Sign in to the [Keycloak admin console](http://localhost:8180/admin/) as `bootstrap` in the `master` realm.
2. Under **Users → Create new user**, enter a username, first and last name, and email. Save the user and set a password under **Credentials**. Under **Role mapping → Assign role**, filter by realm roles and assign `admin`.
3. In a separate browser session, verify that this permanent administrator can manage the `healthcare` realm. Then remove the [temporary administrator](https://www.keycloak.org/server/bootstrap-admin-recovery) from `master`.
4. As the permanent administrator, switch to `healthcare`. Repeat step 2 for a separate application user. Here, `admin` grants access to FHIR records.

</details>

### Make your first FHIR request

The optional [login tool](tools/login.py) requires Python 3.9 or later and a browser. Run the command for your shell.

**PowerShell**

```powershell
$TOKEN = python tools/login.py
```

**Bash**

```bash
TOKEN=$(python3 tools/login.py)
```

Open the printed URL and sign in as the **application user** within three minutes. The tool listens briefly on `127.0.0.1:8765`. Your shell saves the access token in `$TOKEN`.

Only Keycloak is accessible from your computer. Search for patients using the curl client inside Docker.

```sh
docker compose run --rm -T curl -sS -i -H "Authorization: Bearer $TOKEN" http://hapi:8080/fhir/Patient
```

Expect `200 OK` and a FHIR Bundle with no matches on first startup. Stop normal mode with `docker compose down`.

## Run the tests

```sh
docker compose -f compose.test.yaml run --rm --build tests
```

Tests use dedicated users, a copy of the policies and fresh clinical data. They cover permissions, FHIR and DICOMweb requests, concurrent access and service failures.

Look for `ABAC unit suite passed`, a final `OK` and exit code `0`. Then stop the remaining test services.

```sh
docker compose -f compose.test.yaml down
```

## Configuration

- [`.env.example`](.env.example) lists optional settings. No `.env` file is required. On a small laptop, set `COMPOSE_PARALLEL_LIMIT=1` in `.env` to run Compose operations one at a time.
- [`policies/`](policies/) contains the access rules. Normal and demo modes share these files. SAPL reloads edits automatically.
- [`config/attributes.json`](config/attributes.json) defines which FHIR fields, identifiers and DICOM tags the policies can use. Restart HAPI, Orthanc and the ABAC service after editing it.

## Limitations

- **Creating FHIR records** — Use `POST /fhir/Patient` to create a patient. HAPI assigns the ID. `PUT` and `PATCH` only change existing records.
- **Downloading images** — You can download a study, a series or a complete DICOM instance. Orthanc supports individual frames, but Healthcare ABAC currently requires you to download the whole instance.
- **Running multiple servers** — Use one HAPI server and one Orthanc server. Multiple copies cannot coordinate access to the same data.
