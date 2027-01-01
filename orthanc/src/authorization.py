import http.client
import json
import os
import time
import uuid

from pathlib import Path
from urllib.parse import urlsplit

KEY = Path("/private/key").read_text()
ABAC = urlsplit(os.environ["ABAC_URL"])
Connection = http.client.HTTPSConnection if ABAC.scheme == "https" else http.client.HTTPConnection


class Refused(Exception):
    def __init__(self, status=403):
        self.status = status


def call(endpoint, token, body, deadline=None):
    if not token or not token.startswith("Bearer "):
        raise Refused(401)
    request_id = str(uuid.uuid4())
    body["requestId"] = request_id
    remaining = 10 if deadline is None else min(10, deadline - time.monotonic())
    if remaining <= 0:
        raise Refused(503)
    connection = Connection(ABAC.netloc, timeout=remaining)
    try:
        connection.request("POST", ABAC.path + "/v1/" + endpoint, json.dumps(body), {
            "Content-Type": "application/json", "Authorization": token,
            "X-Server": "orthanc", "X-Server-Key": KEY
        })
        response = connection.getresponse()
        if response.status == 401:
            raise Refused(401)
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise Refused(503)
        expected = response.length
        data = response.read(1025)
        if len(data) > 1024 or (expected is not None and len(data) != expected):
            raise Refused(503)
        pairs = json.loads(data, object_pairs_hook=list)
        result = dict(pairs)
        if not data.lstrip().startswith(b"{") or len(pairs) != 2 or result.get("requestId") != request_id:
            raise Refused(503)
        return result
    finally:
        connection.close()


def authenticate(token, reader=False):
    if call("authenticate", token, {"reader": reader}).get("authenticated") is not True:
        raise Refused(401)


def permitted(token, action, resource, deadline, scope=None):
    result = call("authorize", token, {"action": "dicom." + action, "resource": resource, "scope": scope}, deadline)
    if result.get("decision") not in ("PERMIT", "DENY"):
        raise Refused(503)
    return result["decision"] == "PERMIT"
