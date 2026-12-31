import secrets
from email import policy
from email.parser import BytesParser

from client import stow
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
    return stow(user, parts, target(study) if study else "/studies")


def files(response):
    _, data, headers = response
    message = b"Content-Type: " + headers["Content-Type"].encode() + b"\r\n\r\n" + data
    return [part.get_payload(decode=True) for part in BytesParser(policy=policy.default).parsebytes(message).iter_parts()]
