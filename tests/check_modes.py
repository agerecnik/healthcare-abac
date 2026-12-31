"""Check deployment boundaries with Docker Compose, without starting containers."""
import json
import subprocess
from itertools import combinations
from pathlib import Path


def config(file):
    result = subprocess.check_output([
        "docker", "compose", "-p", "isolation-check", "-f", file,
        "config", "--format", "json"
    ], cwd=Path(__file__).resolve().parents[1])
    return json.loads(result)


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
assert "CLINICAL_CLIENTS" not in normal["services"]["abac"]["environment"]
assert demo["services"]["hapi"]["build"]["target"] == "demo"
assert tests["services"]["hapi"]["build"]["target"] == "test"
print("Deployment checks passed")
