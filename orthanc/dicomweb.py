import ctypes
import http.client
import json
import re
import secrets
import uuid
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import orthanc

from archive import UID, instances
from authorization import Refused, authenticate, permitted
from responses import read_body
import store

native_key = secrets.token_urlsafe(32)
query_fields = ctypes.CDLL("/plugin/query.so").includeFields
query_fields.restype = ctypes.c_char_p
# Leave workers available for /attributes and the private DICOMweb callback.
clinical_slots = threading.BoundedSemaphore(12)
ready = False
retrieve = re.compile(rf"/studies/({UID})(?:/series/({UID})(?:/instances/({UID}))?)?(/metadata)?")
query = re.compile(rf"/(?:studies|series|instances|studies/({UID})/(?:series|instances|series/({UID})/instances))")
stow = re.compile(rf"/studies(?:/({UID}))?")


def initialize(change, level, resource):
    global ready
    if change == orthanc.ChangeType.ORTHANC_STARTED:
        marker = Path("/data/initialized")
        if not marker.exists():
            for image in Path("/private").glob("*.dcm"):
                orthanc.RestApiPost("/instances", image.read_bytes())
            marker.touch()
        store.initializing = False
        ready = True


def incoming(uri, **request):
    headers = request["headers"]
    if any(key in headers for key in ("range", "x-http-method-override", "x-method-override", "x-http-method")):
        return False
    if uri.startswith("/native/"):
        if headers.get("x-native-key") != native_key:
            return False
        if store.upload is not None:
            store.upload.worker = threading.get_ident()
        return True
    return uri in ("/health", "/attributes") or uri.startswith("/dicom-web/")


def native(path, accept, deadline, method="GET", body=None, content_type=None):
    # Only the installed DICOMweb plugin parses multipart data. Its callbacks
    # use a private loopback route that never accepts client credentials.
    headers = {"Host": "orthanc:8042", "Accept": accept, "X-Native-Key": native_key}
    if content_type:
        headers["Content-Type"] = content_type
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Refused(503)
    connection = http.client.HTTPConnection("127.0.0.1", 8042, timeout=remaining)
    try:
        connection.request(method, "/native" + path, body=body, headers=headers)
        response = connection.getresponse()
        data = read_body(response)
        if time.monotonic() >= deadline or response.status == 206:
            raise Refused(503)
        if response.status != 200 and method != "POST":
            raise Refused(response.status)
        return response.status, data, response.headers["Content-Type"]
    finally:
        connection.close()


def search(token, path, parameters, match, deadline):
    scope = str(uuid.uuid4())
    study_uid, series_uid = match.groups()
    target = {"level": path.rsplit("/", 1)[1]}
    if study_uid:
        target["studyUid"] = study_uid
    if series_uid:
        target["seriesUid"] = series_uid
    if not permitted(token, "query", target, deadline, scope):
        raise Refused()
    filters = dict(parameters)
    if "includefield" in filters:
        fields = query_fields()
        if not fields:
            raise Refused(503)
        filters["includefield"] = fields.decode()
    offset = filters.pop("offset", "0")
    limit = filters.pop("limit", "500")
    if not offset.isdecimal() or not limit.isdecimal() or not 1 <= int(limit) <= 500:
        raise Refused(400)
    # Fetch native pages in order. Never apply the caller's offset to hidden rows.
    allowed = []
    decisions = {}
    position = 0
    remaining_bytes = 64 * 1024 * 1024
    while True:
        params = urlencode({**filters, "offset": position, "limit": 25})
        if len(params) > 8192:
            raise Refused(400)
        _, data, _ = native(path + "?" + params, "application/dicom+json", deadline)
        remaining_bytes -= len(data)
        if remaining_bytes < 0:
            raise Refused(503)
        rows = json.loads(data)
        if not isinstance(rows, list) or position + len(rows) > 500:
            raise Refused(503)
        for row in rows:
            if time.monotonic() >= deadline:
                raise Refused(503)
            study = row["0020000D"]["Value"][0]
            if study not in decisions:
                decisions[study] = permitted(token, "study", {"studyUid": study}, deadline, scope)
            if decisions[study]:
                allowed.append(row)
        position += len(rows)
        if len(rows) < 25:
            break
    return json.dumps(allowed[int(offset):int(offset) + int(limit)]).encode()


def clinical(output, path, token, request, deadline):
    method = request["method"]
    headers = request["headers"]
    accept = headers.get("accept", "*/*")
    if method == "GET" and (match := query.fullmatch(path)):
        result = search(token, path, request["get"], match, deadline)
        output.AnswerBuffer(result, "application/dicom+json")
        return
    if request.get("get"):
        raise Refused()
    if method == "POST" and (match := stow.fullmatch(path)):
        content = headers.get("content-type", "")
        if not content.lower().startswith("multipart/related;"):
            raise Refused(415)
        with store.storing(token, match.group(1), deadline) as upload:
            status, data, mime = native(path, "application/dicom+json", deadline, method, request["body"], content)
            if upload.results or status in (200, 202):
                status, data = upload.report(status, data)
        if status != 200:
            if mime:
                output.SetHttpHeader("Content-Type", mime)
            output.SendHttpStatus(status, data)
            return
    elif method == "GET" and (match := retrieve.fullmatch(path)):
        study, series, instance, metadata = match.groups()
        target = {"studyUid": study}
        if series:
            target["seriesUid"] = series
        if instance:
            target["sopInstanceUid"] = instance
        if not permitted(token, "metadata" if metadata else "retrieve", target, deadline):
            raise Refused()
        _, data, mime = native(path, accept, deadline)
    else:
        raise Refused()
    output.AnswerBuffer(data, mime)


def handle(output, uri, **request):
    try:
        if not ready:
            raise Refused(503)
        if uri == "/health":
            output.AnswerBuffer(b"{}", "application/json")
            return
        token = request["headers"].get("authorization")
        if uri == "/attributes":
            authenticate(token, True)
            if request["method"] != "POST":
                raise Refused()
            if len(request["body"]) > 4096:
                raise Refused(413)
            result = instances(json.loads(request["body"]))
            output.AnswerBuffer(json.dumps(result).encode(), "application/json")
            return
        if not clinical_slots.acquire(blocking=False):
            raise Refused(503)
        try:
            deadline = time.monotonic() + 30
            authenticate(token)
            if not store.lock.acquire(timeout=15):
                raise Refused(503)
            try:
                clinical(output, uri.removeprefix("/dicom-web"), token, request, deadline)
            finally:
                store.lock.release()
        finally:
            clinical_slots.release()
    except Refused as error:
        output.SendHttpStatusCode(error.status)
    except Exception:
        output.SendHttpStatusCode(503)


orthanc.RegisterOnChangeCallback(initialize)
orthanc.RegisterReceivedInstanceCallback(store.received)
orthanc.RegisterIncomingHttpRequestFilter(incoming)
orthanc.RegisterRestCallback("/health", handle)
orthanc.RegisterRestCallback("/attributes", handle)
orthanc.RegisterRestCallback("/dicom-web/(.*)", handle)
