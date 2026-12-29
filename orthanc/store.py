from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import threading
import time

import orthanc

from archive import UID_TAGS, facts, find, get
from authorization import Refused, permitted

NOT_AUTHORIZED = 0x0124
PROCESSING_FAILURE = 0x0110
CONFLICT = 0xC000


@dataclass
class Upload:
    token: str
    study: str | None
    deadline: float
    remaining_checks: int = 2000
    worker: int | None = None
    results: list = field(default_factory=list)

    def report(self, status, data):
        # The plugin lists discarded parts as successful. Keep the native
        # report, moving those SOPs to its Failed SOP Sequence in part order.
        report = json.loads(data)
        successful = report.get("00081199", {}).get("Value", [])
        retained = []
        reasons = set()
        if len(successful) != len(self.results):
            raise Refused(503)
        for item, (expected, reason) in zip(successful, self.results):
            uid = item["00081155"]["Value"][0]
            if expected != uid:
                raise Refused(503)
            if reason is None:
                retained.append(item)
            else:
                reasons.add(reason)
                item.pop("00081190", None)
                item["00081197"] = {"vr": "US", "Value": [reason]}
                report.setdefault("00081198", {"vr": "SQ", "Value": []})["Value"].append(item)
        if retained:
            report["00081199"]["Value"] = retained
        else:
            report.pop("00081199", None)
            report.pop("00081190", None)
        if retained and report.get("00081198", {}).get("Value"):
            status = 202
        elif not retained and PROCESSING_FAILURE in reasons:
            status = 503
        elif not retained and reasons == {NOT_AUTHORIZED}:
            status = 403
        elif not retained and status in (200, 202):
            status = 409
        return status, json.dumps(report).encode()


lock = threading.Lock()
upload = None
initializing = True


@contextmanager
def storing(token, study, deadline):
    global upload
    upload = Upload(token, study, deadline)
    try:
        yield upload
    finally:
        upload = None


def consistent(current, incoming, data):
    # Check each UID independently. Looking up just the full path would miss
    # a series or SOP Instance UID already used under another parent.
    for key, tag in UID_TAGS.items():
        for instance_id in find("Instance", {tag: incoming[key]}):
            current.remaining_checks -= 1
            if current.remaining_checks < 0 or time.monotonic() >= current.deadline:
                raise Refused(503)
            path = "/instances/" + instance_id
            stored = facts(get(path + "/simplified-tags"))
            for field in ("patientId", "issuer", "studyUid"):
                if stored[field] != incoming[field]:
                    return False
            if key != "studyUid" and stored["modality"] != incoming["modality"]:
                return False
            if key == "sopInstanceUid" and orthanc.RestApiGet(path + "/file") != data:
                return False
    return True


def received(data, origin):
    keep = (orthanc.ReceivedInstanceAction.KEEP_AS_IS, None)
    discard = (orthanc.ReceivedInstanceAction.DISCARD, None)
    if initializing:
        return keep
    current = upload
    if not current or current.worker != threading.get_ident():
        return discard
    reason = PROCESSING_FAILURE
    uid = None
    try:
        instance = orthanc.CreateDicomInstance(data)
        tags = json.loads(instance.GetInstanceSimplifiedJson())
        uid = tags["SOPInstanceUID"]
        if len(current.results) >= 100 or time.monotonic() >= current.deadline:
            return discard
        incoming = facts(tags)
        if current.study and current.study != incoming["studyUid"]:
            reason = CONFLICT
            return discard
        target = {key: incoming[key] for key in UID_TAGS}
        target["instance"] = incoming
        if not permitted(current.token, "store", target, current.deadline):
            reason = NOT_AUTHORIZED
        elif not consistent(current, incoming, data):
            reason = CONFLICT
        elif current is upload and time.monotonic() < current.deadline:
            reason = None
            return keep
    except Exception:
        return discard
    finally:
        current.results.append((uid, reason))
    return discard
