"""Deployment settings shared by provisioning, the Python clients and Orthanc."""
import os
import re
from urllib.parse import urlsplit


def port(name, default=""):
    value = os.getenv(name, default)
    if not re.fullmatch(r"[1-9][0-9]{0,4}", value) or int(value) > 65535:
        raise ValueError(f"{name} must be a port number between 1 and 65535")
    return int(value)


def url(name, default=""):
    value = os.getenv(name, default)
    try:
        address = urlsplit(value)
        if (re.fullmatch(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
                         r"(?:/[A-Za-z0-9._~-]+)*/?", value)
                and address.hostname and address.port != 0
                and not {".", ".."}.intersection(address.path.split("/"))):
            return value.removesuffix("/")
    except ValueError:
        pass
    raise ValueError(f"{name} must be an HTTP(S) URL without credentials, query or fragment")


def path(name):
    value = os.getenv(name, "")
    if (not re.fullmatch(r"(/[A-Za-z0-9_-]+)+/?", value)
            or value.split("/")[1] in ("health", "attributes")):
        raise ValueError(f"{name} must be an absolute API path separate from /health and /attributes")
    return value.removesuffix("/")


def identifier(name, default=""):
    value = os.getenv(name, default)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value):
        raise ValueError(f"{name} must be a nonempty identifier starting with a letter or digit")
    return value


def realm_url(name):
    default = ""
    if name == "KEYCLOAK_PUBLIC_URL":
        default = f"http://localhost:{port('KEYCLOAK_PORT', '8180')}"
    base = url(name, default)
    if "realms" in urlsplit(base).path.split("/"):
        raise ValueError(f"{name} must be the Keycloak server base without /realms")
    return base + "/realms/" + identifier("KEYCLOAK_REALM", "healthcare")


def login_redirect():
    listener = port("LOGIN_PORT", "8765")
    if listener == port("KEYCLOAK_PORT", "8180"):
        raise ValueError("LOGIN_PORT must differ from the published KEYCLOAK_PORT")
    return f"http://127.0.0.1:{listener}/"
