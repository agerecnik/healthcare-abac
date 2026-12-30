import secrets
from email import policy
from email.parser import BytesParser

from client import dicomweb
from fixtures import ROOT


def study_number():
    return secrets.randbelow(90000000) + 1000


def target(study, series=None, instance=None):
    path = "/studies/" + ROOT + "." + str(study)
    if series:
        path += f"/series/{ROOT}.{study}.{series}"
    if instance:
        path += f"/instances/{ROOT}.{study}.{series}.{instance}"
    return path


def store(user, parts, study=None):
    boundary = secrets.token_hex(16)
    delimiter = ("--" + boundary).encode()
    body = b"".join(delimiter + b"\r\nContent-Type: application/dicom\r\n\r\n" + data + b"\r\n" for data in parts)
    headers = {"Content-Type": f'multipart/related; type="application/dicom"; boundary={boundary}',
               "Accept": "application/dicom+json"}
    return dicomweb(user, target(study) if study else "/studies", "POST", body + delimiter + b"--\r\n", **headers)


def files(response):
    _, data, headers = response
    message = b"Content-Type: " + headers["Content-Type"].encode() + b"\r\n\r\n" + data
    return [part.get_payload(decode=True) for part in BytesParser(policy=policy.default).parsebytes(message).iter_parts()]
