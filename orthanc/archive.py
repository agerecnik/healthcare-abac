import json
import re
from pathlib import Path

import orthanc

from authorization import Refused

UID = r"[0-9]+(?:\.[0-9]+)+"
UID_TAGS = {"studyUid": "StudyInstanceUID", "seriesUid": "SeriesInstanceUID",
            "sopInstanceUid": "SOPInstanceUID"}
EXTRA_TAGS = json.loads(Path("/config/attributes.json").read_text())["tags"]


def get(path):
    return json.loads(orthanc.RestApiGet(path))


def find(level, query):
    data = {"Level": level, "Query": query, "Limit": 501}
    rows = json.loads(orthanc.RestApiPost("/tools/find", json.dumps(data)))
    if len(rows) > 500:
        raise Refused(503)
    return rows


def facts(tags):
    result = {key: tags.get(tag) for key, tag in UID_TAGS.items()}
    for uid in result.values():
        if not isinstance(uid, str) or not re.fullmatch(UID, uid) or len(uid) > 64:
            raise Refused()
    result.update(patientId=tags.get("PatientID"), issuer=tags.get("IssuerOfPatientID", ""),
                  modality=tags.get("Modality"), tags={tag: tags[tag] for tag in EXTRA_TAGS if tag in tags})
    if not result["patientId"] or not result["modality"]:
        raise Refused()
    return result


def instances(target):
    if not target.get("studyUid") or set(target) - UID_TAGS.keys():
        raise Refused()
    if any(not re.fullmatch(UID, value) or len(value) > 64 for value in target.values()):
        raise Refused()
    ids = find("Instance", {UID_TAGS[key]: value for key, value in target.items()})
    rows = [facts(get("/instances/" + key + "/simplified-tags")) for key in ids]
    if any(any(row[key] != value for key, value in target.items()) for row in rows):
        raise Refused()
    return rows
