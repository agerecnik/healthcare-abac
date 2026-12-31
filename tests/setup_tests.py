"""Extend the demo fixtures and prepare the isolated test volumes."""
import os
import shutil
from pathlib import Path

from fixtures import resources
from initialize import prepare_volumes, ready, save
from setup import automation_client, create_fixtures, demo_accounts, demo_clients


def test_resources(identities):
    return resources(identities, extra_practitioners=("conflict", "clinical-admin"),
                     extra_team_a=("clinical-admin",))


def create_test_realm():
    accounts = {
        **demo_accounts, "inspector": [], "writer": [], "expired": [],
        "conflict": ["clinician"], "clinical-admin": ["admin", "clinician"]
    }
    attributes = {
        "inspector": {"testIdentity": ["inspector"]},
        "writer": {"testIdentity": ["writer"]},
        "conflict": {"organization": ["Organization/hospital-b"]}
    }
    other = automation_client("other")
    other["protocolMappers"].clear()
    short_lived = automation_client("short-lived")
    short_lived["attributes"]["access.token.lifespan"] = "2"
    clients = [*demo_clients(), other, short_lived]
    for client in clients:
        for claim in ("organization", "testIdentity"):
            client["protocolMappers"].append({
                "name": claim, "protocol": "openid-connect", "protocolMapper": "oidc-usermodel-attribute-mapper",
                "config": {"user.attribute": claim, "claim.name": claim, "jsonType.label": "String",
                           "access.token.claim": "true"}
            })
    abac, identities = create_fixtures(accounts, clients, attributes, test_resources)
    save("/client-data/test.json", {**abac, "identities": identities})


if __name__ == "__main__":
    first_run = prepare_volumes("test")
    # The HAPI image has no shell. Only test health checks use this copy.
    shutil.copy("busybox", "/hapi/busybox")
    os.chown("/faults", 65532, 65532)
    Path("/faults/mode").unlink(missing_ok=True)
    Path("/faults/batch-retry").unlink(missing_ok=True)
    Path("/faults/run").unlink(missing_ok=True)
    for old in Path("/policies").glob("*.sapl"):
        old.unlink()
    for source in [*Path("/samples").glob("*.sapl"), *Path("policies").glob("*.sapl")]:
        shutil.copyfile(source, Path("/policies", source.name))
    if first_run:
        create_test_realm()
        ready.write_text("test")
