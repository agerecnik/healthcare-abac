"""Check deployment boundaries with Docker Compose, without starting containers."""
import json
import os
import subprocess
from itertools import combinations
from pathlib import Path
from tempfile import NamedTemporaryFile


def config(file, **settings):
    env = {key: value for key, value in os.environ.items() if key not in custom}
    with NamedTemporaryFile("w", suffix=".env", delete=False) as source:
        for key, value in settings.items():
            source.write(f"{key}={value}\n")
    try:
        result = subprocess.check_output([
            "docker", "compose", "--env-file", source.name, "--profile", "test",
            "-p", "isolation-check", "-f", file,
            "config", "--format", "json"
        ], cwd=Path(__file__).resolve().parents[1], env=env)
    finally:
        Path(source.name).unlink()
    return json.loads(result)


custom = dict(
    KEYCLOAK_PORT="18180", LOGIN_PORT="18765", KEYCLOAK_REALM="clinic",
    KEYCLOAK_PUBLIC_URL="https://login.example/id", KEYCLOAK_INTERNAL_URL="http://identity:8080",
    KEYCLOAK_ISSUER="https://login.example/id/realms/clinic", CLINICAL_CLIENT_ID="portal",
    CLINICAL_AUDIENCE="records", CLINICAL_CLIENTS="portal,automation", EXTRA_CLAIMS="department",
    ABAC_PORT="3100", ABAC_URL="https://auth.example", ABAC_CALLBACK_URL="http://callback:3100",
    HAPI_PORT="8181", HAPI_URL="http://records:8181", FHIR_BASE_PATH="/clinical/r4",
    ORTHANC_PORT="8142", ORTHANC_URL="http://images:8142", DICOMWEB_BASE_PATH="/imaging",
    SAPL_URL="https://policy.example/check", FHIR_READER_URL="https://records.example/facts",
    DICOM_READER_URL="https://images.example/facts")

normal = config("compose.yaml")
demo = config("compose.demo.yaml")
tests = config("compose.test.yaml")

# Even reusing a project name must not select another mode's data.
for left, right in combinations((normal, demo, tests), 2):
    volumes = {entry["name"] for entry in left["volumes"].values()}
    assert volumes.isdisjoint(entry["name"] for entry in right["volumes"].values())

for project in (normal, demo, tests):
    services = project["services"]
    published = {name for name, service in services.items() if service.get("ports")}
    assert published == (set() if project is tests else {"keycloak"})
    if published:
        port, = services["keycloak"]["ports"]
        assert port["host_ip"] == "127.0.0.1" and port["target"] == 8080
    for server in ("hapi", "orthanc"):
        store, = [mount for mount in services[server]["volumes"] if mount["target"] == "/data"]
        assert store["type"] == ("tmpfs" if project is tests else "volume")

assert set(normal["services"]) == {"setup", "keycloak", "sapl", "abac", "hapi", "orthanc"}
assert Path(normal["services"]["setup"]["build"]["context"]).name == "setup"
assert "target" not in normal["services"]["hapi"]["build"]
assert normal["services"]["abac"]["environment"]["CLINICAL_CLIENTS"] == "clinical"
assert demo["services"]["hapi"]["build"]["target"] == "demo"
assert tests["services"]["hapi"]["build"]["target"] == "test"
assert "tests" in tests["services"]

assert tests == config("compose.test.yaml", **custom)
ports = config("compose.yaml", KEYCLOAK_PORT="18180", LOGIN_PORT="18765", ABAC_PORT="3100",
               HAPI_PORT="8181", ORTHANC_PORT="8142", CLINICAL_CLIENT_ID="portal")["services"]
abac = ports["abac"]["environment"]
assert ports["keycloak"]["ports"][0]["published"] == "18180"
assert ports["setup"]["environment"]["LOGIN_PORT"] == "18765"
assert ports["keycloak"]["environment"]["KC_HOSTNAME"] == abac["KEYCLOAK_PUBLIC_URL"] == "http://localhost:18180"
assert abac["CLINICAL_CLIENTS"] == "portal"
assert abac["HAPI_URL"] == "http://hapi:8181" and abac["ORTHANC_URL"] == "http://orthanc:8142"
for server in ("hapi", "orthanc"):
    assert ports[server]["environment"]["ABAC_URL"] == abac["ABAC_URL"] == "http://abac:3100"

services = config("compose.demo.yaml", **custom)["services"]
for service in ("abac", "setup", "demo", "seed", "hapi", "orthanc"):
    for key, value in services[service]["environment"].items():
        if key in custom:
            assert value == custom[key], (service, key)
assert services["hapi"]["environment"]["SERVER_PORT"] == custom["HAPI_PORT"]
assert services["keycloak"]["environment"]["KC_HOSTNAME"] == custom["KEYCLOAK_PUBLIC_URL"]
assert set(custom) - {"LOGIN_PORT", "HAPI_PORT"} <= {
    key for service in services.values() for key in service.get("environment", {})}
print("Deployment checks passed")
