"""Run after 31 quiet seconds on the isolated stack. Use real ABAC and SAPL decisions."""
import json
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path
from statistics import median

from client import fhir, request, token


def main():
    key = json.loads(Path("/client-data/test.json").read_text())["hapi"]
    headers = {"X-Server": "hapi", "X-Server-Key": key}
    admin, bob = token("admin"), token("bob")

    def authorize(scope, caller=admin):
        body = {"requestId": str(uuid.uuid4()), "action": "fhir.search",
                "resource": {"resourceType": "Patient"}, "scope": scope}
        status, data, _ = request("abac:3000", "/v1/authorize", caller, "POST", body, headers)
        if status == 200:
            assert json.loads(data) == {"requestId": body["requestId"], "decision": "PERMIT"}
        return status

    def timed(scope):
        start = time.monotonic()
        return authorize(scope), (time.monotonic() - start) * 1000

    def search():
        status, data, _ = fhir(admin, "/Patient?_id=a")
        result = json.loads(data)
        if status == 200:
            assert [row["resource"]["id"] for row in result["entry"]] == ["a"]
        else:
            assert result["resourceType"] == "OperationOutcome" and "entry" not in result
        return status

    assert authorize(None) == 200  # Warm up without creating a scope.
    scopes = [str(uuid.uuid4()) for _ in range(500)]
    start = time.monotonic()
    offset = 0
    for workers, count in [(1, 1), (2, 2), (4, 4), (8, 493)]:
        begin = time.monotonic()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            samples = list(pool.map(timed, scopes[offset:offset + count]))
        elapsed = time.monotonic() - begin
        if workers == 2:
            first_three_done = time.monotonic()
        offset += count
        times = sorted(ms for _, ms in samples)
        statuses = dict(Counter(status for status, _ in samples))
        print(f"ABAC scopes workers={workers} statuses={statuses} seconds={elapsed:.3f} "
              f"rps={count / elapsed:.1f} median_ms={median(times):.1f} p95_ms={times[ceil(.95 * count) - 1]:.1f}")
        assert statuses == {200: count}, "Expected a quiet cache and successful decisions"

    elapsed = time.monotonic() - start
    print(f"500 distinct scope decisions in {elapsed:.3f}s ({500 / elapsed:.1f}/s)")
    overflow = authorize(str(uuid.uuid4()))
    if overflow == 200 and time.monotonic() - start >= 30:
        print("Did not reach capacity before expiration. No further load attempted.")
        return
    assert overflow == 503
    live = authorize(scopes[0])
    other = authorize(scopes[0], bob)
    unscoped = authorize(None)
    page = search()
    direct, data, _ = fhir(admin, "/Patient/a")
    print(f"Full cache new={overflow} existing={live} different_user={other} "
          f"unscoped={unscoped} HAPI_search={page} HAPI_read={direct}")
    assert (live, other, unscoped, page, direct) == (200, 401, 200, 503, 200)
    assert json.loads(data)["id"] == "a"

    # Three slots should now expire, enough for both the different caller and a fresh search.
    time.sleep(max(0, first_three_done + 30.25 - time.monotonic()))
    after = authorize(scopes[0], bob)
    page = search()
    print(f"At {time.monotonic() - start:.3f}s different_user={after} HAPI_search={page}")
    assert (after, page) == (200, 200)


if __name__ == "__main__":
    main()
