import base64
import hashlib
import html
import json
import re
import secrets
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qs

from client import fhir, get_token, request


class Login(unittest.TestCase):
    def test_browser_client_uses_pkce(self):
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode()).digest()
        redirect = "http://localhost:8180/realms/healthcare/account/"
        query = urlencode({
            "client_id": "clinical", "response_type": "code", "scope": "openid", "redirect_uri": redirect,
            "code_challenge_method": "S256", "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("=")
        })
        status, data, headers = request("http://keycloak:8080", "/realms/healthcare/protocol/openid-connect/auth?" + query)
        self.assertEqual(status, 200)
        action = html.unescape(re.search(r'<form[^>]+action="([^"]+)"', data.decode())[1])
        address = urlsplit(action)
        self.assertEqual(address.netloc, "localhost:8180")
        cookies = SimpleCookie()
        for header in headers.get_all("Set-Cookie"):
            cookies.load(header)
        credentials = json.loads(Path("/client-data/users.json").read_text())
        status, _, headers = request("http://keycloak:8080", address.path + "?" + address.query, method="POST",
            body=urlencode({"username": "human", "password": credentials["human"]}),
            headers={"Cookie": cookies.output(header="", sep=";").strip(),
                     "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 302)
        code = parse_qs(urlsplit(headers["Location"]).query)["code"][0]
        access = get_token(grant_type="authorization_code", client_id="clinical", redirect_uri=redirect,
                           code_verifier=verifier, code=code)
        self.assertEqual(fhir(access, "/Patient/a")[0], 200)
