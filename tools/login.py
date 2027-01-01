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

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "setup"))
from deployment import identifier, login_redirect, realm_url

env_file = root / ".env"
if env_file.is_file():
    settings = {}
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        if separator and name in ("KEYCLOAK_PORT", "KEYCLOAK_PUBLIC_URL", "KEYCLOAK_REALM",
                                  "CLINICAL_CLIENT_ID", "LOGIN_PORT"):
            settings[name] = value.partition(" #")[0].strip().strip("'\"")
    for name, value in settings.items():
        os.environ.setdefault(name, value)

try:
    oidc = realm_url("KEYCLOAK_PUBLIC_URL") + "/protocol/openid-connect/"
    redirect = login_redirect()
    client_id = identifier("CLINICAL_CLIENT_ID", "clinical")
except ValueError as error:
    sys.exit(str(error))
verifier = secrets.token_urlsafe(48)
state = secrets.token_urlsafe(32)
query = urlencode({
    "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": "openid",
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


callback = urlsplit(redirect)
with HTTPServer((callback.hostname, callback.port), Callback) as server:
    server.code = None
    print(f"Open {oidc}auth?{query}", file=sys.stderr, flush=True)
    deadline = time.monotonic() + 180
    while not server.code and time.monotonic() < deadline:
        server.timeout = max(0, deadline - time.monotonic())
        server.handle_request()
    if not server.code:
        sys.exit("No valid login response within three minutes")
    form = urlencode({
        "grant_type": "authorization_code", "client_id": client_id, "code": server.code,
        "redirect_uri": redirect, "code_verifier": verifier
    })
    with urlopen(oidc + "token", form.encode(), timeout=10) as response:
        print(json.load(response)["access_token"])
