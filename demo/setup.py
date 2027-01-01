"""Extend the application realm with synthetic users and fixed FHIR identifiers."""
import uuid
from pathlib import Path

from fixtures import resources
from initialize import (audience, clinical_audience, clinical_client, create_realm, new_secret,
                        prepare_volumes, public_realm, ready, save)

demo_accounts = {
    "admin": ["admin"], "alice": ["clinician"], "bob": ["clinician"],
    "nancy": ["nurse"], "visitor": [], "combined": ["admin", "nurse"],
    "dual": ["clinician", "nurse"], "human": ["clinician"]
}


def automation_client(name):
    return {
        "clientId": name, "publicClient": True,
        "standardFlowEnabled": False, "directAccessGrantsEnabled": True,
        "attributes": {}, "protocolMappers": [audience(clinical_audience)]
    }


def demo_clients():
    redirect = public_realm + "/account/"
    return [clinical_client(redirect), automation_client("automation")]


def create_fixtures(accounts, clients, attributes, build_resources):
    credentials = {user: new_secret() for user in accounts}
    identities = {user: str(uuid.uuid4()) for user in accounts}
    users = []
    for name, assigned in accounts.items():
        users.append({
            "id": identities[name], "username": name, "enabled": True,
            "email": name + "@example.invalid", "emailVerified": True,
            "firstName": name.capitalize(), "lastName": "Example",
            "attributes": attributes.get(name, {}), "realmRoles": assigned,
            "credentials": [{"type": "password", "value": credentials[name], "temporary": False}]
        })
    keys = create_realm(clients, users)
    save("/client-data/users.json", credentials)
    save("/hapi/resources.json", build_resources(identities))
    return keys, identities


if __name__ == "__main__":
    # Earlier demo projects used an empty marker.
    if ready.exists():
        if not Path("/client-data/users.json").exists() or Path("/client-data/test.json").exists():
            raise RuntimeError("Expected an existing demo project")
        if not ready.read_text():
            ready.write_text("demo")
    if prepare_volumes("demo"):
        create_fixtures(demo_accounts, demo_clients(), {}, resources)
        ready.write_text("demo")
