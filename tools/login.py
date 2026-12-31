"""Get a clinical access token from the host using authorization code flow with S256 PKCE."""
import base64
import hashlib
import json
import os
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

file_ports = {}
env_file = Path(__file__).resolve().parents[1] / ".env"
if env_file.is_file():
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        if separator and name in ("KEYCLOAK_PORT", "LOGIN_PORT"):
            file_ports[name] = value.partition("#")[0].strip().strip("'\"")


def port(name, default):
    value = os.getenv(name, file_ports.get(name)) or default
    if not value.isdecimal() or not 1 <= int(value) <= 65535:
        sys.exit(f"{name} must be a port number between 1 and 65535")
    return int(value)


keycloak_port = port("KEYCLOAK_PORT", "8180")
login_port = port("LOGIN_PORT", "8765")
oidc = f"http://localhost:{keycloak_port}/realms/healthcare/protocol/openid-connect/"
redirect = f"http://127.0.0.1:{login_port}/"
verifier = secrets.token_urlsafe(48)
state = secrets.token_urlsafe(32)
query = urlencode({
    "client_id": "clinical", "redirect_uri": redirect, "response_type": "code", "scope": "openid",
    "state": state, "code_challenge_method": "S256",
    "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
})


class Callback(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass  # The URL contains a single-use login code.

    def do_GET(self):
        url = urlsplit(self.path)
        params = parse_qs(url.query)
        if url.path != "/" or params.get("state") != [state] or len(params.get("code", [])) != 1:
            self.send_error(400)
            return
        self.server.code = params["code"][0]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Return to the terminal. You can close this tab.")


with HTTPServer(("127.0.0.1", login_port), Callback) as server:
    server.code = None
    print(f"Open {oidc}auth?{query}", file=sys.stderr, flush=True)
    deadline = time.monotonic() + 180
    while not server.code and time.monotonic() < deadline:
        server.timeout = max(0, deadline - time.monotonic())
        server.handle_request()
    if not server.code:
        sys.exit("No valid login response within three minutes")
    form = urlencode({
        "grant_type": "authorization_code", "client_id": "clinical", "code": server.code,
        "redirect_uri": redirect, "code_verifier": verifier
    })
    with urlopen(oidc + "token", form.encode(), timeout=10) as response:
        print(json.load(response)["access_token"])
