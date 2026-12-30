"""Provision synthetic data and separate, project-local credentials before startup."""
import json
import os
import secrets
import shutil
import uuid
from pathlib import Path

from fixtures import resources, studies, dicom

testing = os.getenv("TESTING") == "true"
roles = ["admin", "clinician", "nurse"]
accounts = {
    "admin": ["admin"], "alice": ["clinician"], "bob": ["clinician"],
    "nancy": ["nurse"], "visitor": [], "combined": ["admin", "nurse"],
    "dual": ["clinician", "nurse"], "human": ["clinician"]
}
if testing:
    accounts.update({"inspector": [], "writer": [], "expired": [], "conflict": ["clinician"],
                     "clinical-admin": ["admin", "clinician"]})


def save(path, data):
    Path(path).write_text(json.dumps(data, indent=2))


def new_secret():
    return secrets.token_urlsafe(32)


def create_realm():
    credentials = {user: new_secret() for user in accounts}
    identities = {user: str(uuid.uuid4()) for user in accounts}
    clients = []
    users = []
    abac = {}
    for server in ("hapi", "orthanc"):
        abac[server] = new_secret()
        Path(f"/{server}/key").write_text(abac[server])
        reader = server + "-reader"
        abac[reader] = new_secret()
        clients.append({
            "clientId": reader, "secret": abac[reader], "serviceAccountsEnabled": True,
            "standardFlowEnabled": False, "directAccessGrantsEnabled": False,
            "protocolMappers": [{
                "name": "reader", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
                "config": {"included.custom.audience": reader, "access.token.claim": "true"}
            }]
        })
    for name in ("clinical", "automation", "other", "short-lived"):
        if not testing and name in ("other", "short-lived"):
            continue
        human = name == "clinical"
        client = {
            "clientId": name, "publicClient": True,
            "standardFlowEnabled": human, "directAccessGrantsEnabled": not human,
            "redirectUris": ["http://localhost:8180/realms/healthcare/account/"] if human else [],
            "attributes": {"pkce.code.challenge.method": "S256"} if human else {},
            "protocolMappers": []
        }
        if name == "short-lived":
            client["attributes"]["access.token.lifespan"] = "2"
        if name != "other":
            client["protocolMappers"].append({
                "name": "healthcare", "protocol": "openid-connect",
                "protocolMapper": "oidc-audience-mapper",
                "config": {"included.custom.audience": "healthcare", "access.token.claim": "true"}
            })
        for claim in ("organization", "testIdentity") if testing else ():
            client["protocolMappers"].append({
                "name": claim, "protocol": "openid-connect", "protocolMapper": "oidc-usermodel-attribute-mapper",
                "config": {"user.attribute": claim, "claim.name": claim, "jsonType.label": "String",
                           "access.token.claim": "true"}
            })
        clients.append(client)
    for name, assigned in accounts.items():
        attributes = {}
        if name in ("inspector", "writer"):
            attributes["testIdentity"] = [name]
        if name == "conflict":
            attributes["organization"] = ["Organization/hospital-b"]
        users.append({
            "id": identities[name], "username": name, "enabled": True,
            "email": name + "@example.invalid", "emailVerified": True,
            "firstName": name.capitalize(), "lastName": "Example",
            "attributes": attributes, "realmRoles": assigned,
            "credentials": [{"type": "password", "value": credentials[name], "temporary": False}]
        })
    save("/import/healthcare-realm.json", {
        "realm": "healthcare", "enabled": True, "sslRequired": "none",
        "accessTokenLifespan": 900, "registrationAllowed": False,
        "roles": {"realm": [{"name": role} for role in roles]},
        "users": users, "clients": clients
    })
    save("/abac/keys.json", abac)
    save("/client-data/users.json", credentials)
    save("/hapi/resources.json", resources(identities))
    for name, args in studies.items():
        Path("/orthanc", name + ".dcm").write_bytes(dicom(*args))
    if testing:
        save("/client-data/test.json", {**abac, "identities": identities})


for folder in ("hapi", "orthanc", "abac", "client-data", "import"):
    os.makedirs("/" + folder, exist_ok=True)
if testing:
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

os.chown("/identity", 1000, 0)
os.chown("/fhir-data", 65532, 65532)
if not Path("/import/ready").exists():
    create_realm()
    Path("/import/ready").touch()
