import http.client
import json
import secrets
from functools import cache
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from deployment import path, realm_url, url

FHIR = url("HAPI_URL")
DICOM = url("ORTHANC_URL")
FHIR_PATH = path("FHIR_BASE_PATH")
DICOM_PATH = path("DICOMWEB_BASE_PATH")
KEYCLOAK = realm_url("KEYCLOAK_INTERNAL_URL")


def request(server, path, token=None, method="GET", body=None, headers=None):
    address = urlsplit(server)
    client = http.client.HTTPSConnection if address.scheme == "https" else http.client.HTTPConnection
    connection = client(address.netloc, timeout=40)
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/fhir+json" if server == FHIR else "application/json")
    try:
        connection.request(method, address.path + path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read(), response.headers
    finally:
        connection.close()


@cache
def token(user, client="automation"):
    passwords = json.loads(Path("/client-data/users.json").read_text())
    return get_token(grant_type="password", client_id=client, username=user, password=passwords[user])


def get_token(**params):
    status, data, _ = request(KEYCLOAK, "/protocol/openid-connect/token", method="POST", body=urlencode(params),
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        raise RuntimeError(f"Keycloak returned HTTP {status}")
    return json.loads(data)["access_token"]


def fhir(user_token, path, method="GET", body=None, **headers):
    if method == "PATCH":
        headers["Content-Type"] = "application/json-patch+json"
    return request(FHIR, FHIR_PATH + path, user_token, method, body, headers)


def dicomweb(user_token, path, method="GET", body=None, **headers):
    return request(DICOM, DICOM_PATH + path, user_token, method, body, headers)


def stow(user_token, parts, path="/studies"):
    boundary = secrets.token_hex(16)
    delimiter = ("--" + boundary).encode()
    body = b"".join(delimiter + b"\r\nContent-Type: application/dicom\r\n\r\n" + data + b"\r\n" for data in parts)
    headers = {"Content-Type": f'multipart/related; type="application/dicom"; boundary={boundary}',
               "Accept": "application/dicom+json"}
    return dicomweb(user_token, path, "POST", body + delimiter + b"--\r\n", **headers)
