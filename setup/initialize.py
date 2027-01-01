"""Prepare private storage and the initial Keycloak realm before services start."""
import json
import os
import secrets
from pathlib import Path

from deployment import identifier, login_redirect, realm_url

realm_name = identifier("KEYCLOAK_REALM")
public_realm = realm_url("KEYCLOAK_PUBLIC_URL")
client_id = identifier("CLINICAL_CLIENT_ID")
clinical_audience = identifier("CLINICAL_AUDIENCE")
if realm_name == "master":
    raise ValueError("KEYCLOAK_REALM cannot be the administration realm")
if client_id in ("hapi-reader", "orthanc-reader", "automation", "account", "admin-cli", "realm-management",
                 "account-console", "broker", "security-admin-console"):
    raise ValueError("CLINICAL_CLIENT_ID conflicts with an existing client")
realm_file = Path(f"/import/{realm_name}-realm.json")
ready = Path("/import/ready")


def save(path, data):
    Path(path).write_text(json.dumps(data, indent=2))


def new_secret():
    return secrets.token_urlsafe(32)


def audience(name):
    return {
        "name": name, "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
        "config": {"included.custom.audience": name, "access.token.claim": "true"}
    }


def clinical_client(redirect):
    return {
        "clientId": client_id, "publicClient": True,
        "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
        "redirectUris": [redirect], "attributes": {"pkce.code.challenge.method": "S256"},
        "protocolMappers": [audience(clinical_audience)]
    }


def create_realm(clients, users):
    keys = {}
    for server in ("hapi", "orthanc"):
        keys[server] = new_secret()
        Path(f"/{server}/key").write_text(keys[server])
        reader = server + "-reader"
        keys[reader] = new_secret()
        clients.append({
            "clientId": reader, "secret": keys[reader], "serviceAccountsEnabled": True,
            "standardFlowEnabled": False, "directAccessGrantsEnabled": False,
            "protocolMappers": [audience(reader)]
        })
    save("/abac/keys.json", keys)
    save(realm_file, {
        "realm": realm_name, "enabled": True, "sslRequired": "none",
        "accessTokenLifespan": 900, "registrationAllowed": False,
        "roles": {"realm": [{"name": role} for role in ("admin", "clinician", "nurse")]},
        "users": users, "clients": clients
    })
    return keys


def prepare_volumes(mode):
    if "CLINICAL_CLIENTS" in os.environ:
        allowed = os.environ["CLINICAL_CLIENTS"].split(",")
        if client_id not in allowed or mode != "normal" and "automation" not in allowed:
            raise ValueError("CLINICAL_CLIENTS must include CLINICAL_CLIENT_ID and, in demo and test, automation")
    if not ready.exists():
        for folder in ("/import", "/identity", "/fhir-data", "/abac", "/hapi", "/orthanc"):
            if any(Path(folder).iterdir()):
                raise RuntimeError(f"Missing setup marker with existing data in {folder}")
        os.chown("/identity", 1000, 0)
        os.chown("/fhir-data", 65532, 65532)
        return True

    if ready.read_text() != mode:
        raise RuntimeError("Storage belongs to another deployment mode")
    if not realm_file.is_file():
        raise RuntimeError("KEYCLOAK_REALM does not match the initialized realm. Use a separate project.")
    keys = json.loads(Path("/abac/keys.json").read_text())
    realm = json.loads(realm_file.read_text())
    clients = {client["clientId"]: client for client in realm["clients"]}
    for server in ("hapi", "orthanc"):
        reader = server + "-reader"
        if (not keys[server] or Path(f"/{server}/key").read_text() != keys[server]
                or not keys[reader] or clients[reader]["secret"] != keys[reader]):
            raise RuntimeError("Inconsistent service credentials")
    return False


if __name__ == "__main__":
    redirect = login_redirect()
    if prepare_volumes("normal"):
        create_realm([clinical_client(redirect)], [])
        password = Path("/identity/bootstrap-password")
        password.write_text(new_secret() + "\n")
        password.chmod(0o600)
        os.chown(password, 1000, 0)
        ready.write_text("normal")
