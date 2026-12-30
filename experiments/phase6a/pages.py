"""Replay the same FHIR continuation while other callers query the same fixtures."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_hex
from urllib.parse import urlencode

from client import fhir, token
from fhir_helpers import matches, next_page
from metrics import mode


def read(user, path, form=None, probe=None):
    headers = {"X-Probe": probe} if probe else {}
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    status, data, _ = fhir(user, path, "POST" if form else "GET", form, **headers)
    assert status == 200, (probe, status)
    return json.loads(data)


def overlap(label, requests, wrong_caller=None):
    prefix = "page" + token_hex(4)
    probes = [prefix + str(i) for i in range(len(requests))]
    directory = Path("/faults")

    def await_stage(stage):
        deadline = time.monotonic() + 7
        markers = [directory / f"{probe}.{stage}" for probe in probes]
        while not all(path.exists() and path.stat().st_size for path in markers):
            for future in pending:
                if future.done():
                    future.result()
            if time.monotonic() >= deadline:
                raise TimeoutError((label, stage, [path.name for path in markers if not path.exists()]))
            time.sleep(0.01)
        return [int(path.read_text()) for path in markers]

    # Release the readers together, then rendezvous again after rerunning the query.
    try:
        with ThreadPoolExecutor(len(probes)) as pool:
            for stage in ("locked", "selected"):
                for probe in probes:
                    (directory / f"{probe}.{stage}.hold").touch()
            pending = [pool.submit(read, *request, probe=probe) for request, probe in zip(requests, probes)]
            try:
                locked = await_stage("locked")
                for probe in probes:
                    (directory / f"{probe}.locked.hold").unlink()
                selected = await_stage("selected")
                if wrong_caller:
                    status, body, _ = fhir(*wrong_caller)
                    assert status == 403 and json.loads(body)["resourceType"] == "OperationOutcome", status
            finally:
                for path in directory.glob(prefix + "*.hold"):
                    path.unlink()
            pages = [future.result() for future in pending]
            released = await_stage("released")
    finally:
        for path in directory.glob(prefix + "*"):
            path.unlink()
    assert max(locked) <= min(selected) and max(selected) < min(released)
    print(label, "concurrent readers", len(probes), "gated overlap ms", round((min(released) - max(locked)) / 1e6, 1))
    return pages


def check_page(page, expected, more=False):
    assert page["type"] == "searchset" and "total" not in page
    assert bool(next_page(page)) == more
    rows = [(item["search"]["mode"], item["resource"]) for item in page["entry"]]
    assert rows == expected


if __name__ == "__main__":
    mode(True)
    admin, bob, nancy = map(token, ("admin", "bob", "nancy"))
    patients = {i: read(admin, "/Patient/" + i) for i in "ab"}
    observations = {i: read(admin, "/Observation/" + i) for i in "ab"}

    def forward(i):
        return [("match", observations[i]), ("include", patients[i])]

    def reverse(i):
        # Bob can see both patients but only Observation/b.
        return [("match", patients[i])] + ([("include", observations[i])] if i == "b" else [])

    query = urlencode({"status": "final", "_include": "Observation:subject"})
    pages = overlap("mixed callers", [(nancy, "/Observation?" + query), (bob, "/Observation/_search", query)])
    check_page(pages[0], forward("a"))
    check_page(pages[1], forward("b"))

    for name, owner, path, expected, readers in [
        ("reverse includes", bob, "/Patient?active=true&_revinclude=Observation:subject&_count=1", reverse, 2),
        ("forward includes", admin, "/Observation?" + query + "&_count=1", forward, 3),
    ]:
        first = read(owner, path)
        initial, = matches(first)
        remaining, = set("ab") - {initial}
        check_page(first, expected(initial), more=True)
        link = next_page(first)
        for page in overlap(name, [(owner, link)] * readers, (nancy, link)):
            check_page(page, expected(remaining))
        check_page(read(owner, link), expected(remaining))
        print(name, "same-link replies matched, wrong caller 403, replay OK")

    # A nonterminal history page must issue independent, usable successors.
    history = read(admin, "/_history?_count=3")
    link = next_page(read(admin, "/_history?_count=1"))
    assert link and len(history["entry"]) == 3
    children = []
    for page in overlap("history", [(admin, link)] * 2, (nancy, link)):
        assert page["type"] == "history" and "total" not in page
        assert [e["resource"] for e in page["entry"]] == [history["entry"][1]["resource"]]
        child = next_page(page)
        assert child and child not in children
        children.append(child)
        assert read(admin, child)["entry"][0]["resource"] == history["entry"][2]["resource"]
    print("history successors independently usable")
