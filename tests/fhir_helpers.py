import base64
import json
from urllib.parse import urlsplit

from client import fhir
from fixtures import reference


def entry(method, url, resource=None, match=None):
    item = {"request": {"method": method, "url": url}}
    if match:
        item["request"]["ifMatch"] = match
    if resource:
        item["resource"] = resource
    return item


def patch_entry(url, operations, match=None):
    binary = {"resourceType": "Binary", "contentType": "application/json-patch+json",
              "data": base64.b64encode(json.dumps(operations).encode()).decode()}
    return entry("PATCH", url, binary, match)


def bundle(user, entries, kind="transaction", **headers):
    return fhir(user, "", "POST", {"resourceType": "Bundle", "type": kind, "entry": entries}, **headers)


def statuses(entries):
    return [row["response"]["status"].split()[0] for row in entries]


def etag(resource):
    return 'W/"' + resource["meta"]["versionId"] + '"'


def matches(result):
    return [item["resource"]["id"] for item in result.get("entry", []) if item["search"]["mode"] == "match"]


def next_page(result):
    links = [item["url"] for item in result.get("link", []) if item["relation"] == "next"]
    if not links:
        return None
    link, = links
    url = urlsplit(link)
    return url.path.removeprefix("/fhir") + "?" + url.query


def remove_team_member(user):
    def edit(team):
        team["participant"] = [person for person in team["participant"]
                               if person["member"] != reference("Practitioner/" + user)]
    return edit
