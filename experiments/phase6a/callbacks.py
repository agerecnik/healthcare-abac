"""Exercise the two native searches underlying nurse authorization without a clinical request."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collections import Counter

from client import FHIR, get_token, request

keys = json.loads(Path("/client-data/test.json").read_text())
reader = get_token(grant_type="client_credentials", client_id="hapi-reader", client_secret=keys["hapi-reader"])


def lookup(_):
    status, data, _ = request(FHIR, "/attributes", reader, "POST", {"name": name, "value": value})
    if status != 200:
        return str(status)
    rows = json.loads(data)
    if not rows:
        return "empty"
    if rows != baseline:
        return "different"
    return "same"


with ThreadPoolExecutor(4) as pool:
    for name, value in [("practitioner", "urn:healthcare:keycloak:healthcare|" + keys["identities"]["nancy"]),
                        ("teams", "Patient/a")]:
        status, data, _ = request(FHIR, "/attributes", reader, "POST", {"name": name, "value": value})
        baseline = json.loads(data)
        assert status == 200 and len(baseline) == 1
        counts = Counter(pool.map(lookup, range(1000)))
        print(name, counts)
        assert counts == {"same": 1000}
