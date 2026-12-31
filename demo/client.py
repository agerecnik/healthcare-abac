import http.client
import json
import secrets
from functools import cache
from pathlib import Path
from urllib.parse import urlencode

FHIR = "hapi:8080"
DICOM = "orthanc:8042"
TOKEN_PATH = "/realms/healthcare/protocol/openid-connect/token"


def request(server, path, token=None, method="GET", body=None, headers=None):
    connection = http.client.HTTPConnection(server, timeout=40)
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/fhir+json" if server == FHIR else "application/json")
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read(), response.headers
    finally:
        connection.close()


@cache
def token(user, client="automation"):
    passwords = json.loads(Path("/client-data/users.json").read_text())
    return get_token(grant_type="password", client_id=client, username=user, password=passwords[user])


def get_token(**params):
    status, data, _ = request("keycloak:8080", TOKEN_PATH, method="POST", body=urlencode(params),
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        raise RuntimeError(f"Keycloak returned HTTP {status}")
    return json.loads(data)["access_token"]


def fhir(user_token, path, method="GET", body=None, **headers):
    if method == "PATCH":
        headers["Content-Type"] = "application/json-patch+json"
    return request(FHIR, "/fhir" + path, user_token, method, body, headers)


def dicomweb(user_token, path, method="GET", body=None, **headers):
    return request(DICOM, "/dicom-web" + path, user_token, method, body, headers)


def stow(user_token, parts, path="/studies"):
    boundary = secrets.token_hex(16)
    delimiter = ("--" + boundary).encode()
    body = b"".join(delimiter + b"\r\nContent-Type: application/dicom\r\n\r\n" + data + b"\r\n" for data in parts)
    headers = {"Content-Type": f'multipart/related; type="application/dicom"; boundary={boundary}',
               "Accept": "application/dicom+json"}
    return dicomweb(user_token, path, "POST", body + delimiter + b"--\r\n", **headers)
