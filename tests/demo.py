import sys
import json
from pathlib import Path

from client import token, fhir, dicomweb
from fixtures import ROOT


def demo():
    clinician = token("alice")
    cases = [
        ("Patient A", fhir, "/Patient/a", 200),
        ("Patient B", fhir, "/Patient/b", 403),
        ("MR study A", dicomweb, "/studies/" + ROOT + ".2", 200),
        ("MR study B", dicomweb, "/studies/" + ROOT + ".1", 403)
    ]
    failed = False
    for label, send, path, expected in cases:
        status, data, _ = send(clinician, path)
        print(f"{label:16} expected {expected}, got {status}")
        failed |= status != expected or (status == 200 and not data)
    return int(failed)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.exit(demo())
    if sys.argv[1:] == ["login"]:
        print("human", json.loads(Path("/client-data/users.json").read_text())["human"])
    else:
        user, service, path = sys.argv[1:]
        send = {"fhir": fhir, "dicom": dicomweb}[service]
        status, data, headers = send(token(user), path)
        print(status, headers["Content-Type"])
        if "json" in headers.get("Content-Type", ""):
            print(json.dumps(json.loads(data), indent=2))
        else:
            print(len(data), "bytes")
