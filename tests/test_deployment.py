import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from deployment import login_redirect, path, port, realm_url, url


class Deployment(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_browser_and_callback_defaults_and_overrides(self):
        self.assertEqual(realm_url("KEYCLOAK_PUBLIC_URL"), "http://localhost:8180/realms/healthcare")
        self.assertEqual(login_redirect(), "http://127.0.0.1:8765/")
        os.environ.update(KEYCLOAK_PORT="18180", KEYCLOAK_REALM="clinic", LOGIN_PORT="18765")
        self.assertEqual(realm_url("KEYCLOAK_PUBLIC_URL"), "http://localhost:18180/realms/clinic")
        self.assertEqual(login_redirect(), "http://127.0.0.1:18765/")
        os.environ["KEYCLOAK_PUBLIC_URL"] = "https://login.example/id/"
        self.assertEqual(realm_url("KEYCLOAK_PUBLIC_URL"), "https://login.example/id/realms/clinic")
        os.environ["LOGIN_PORT"] = "18180"
        with self.assertRaisesRegex(ValueError, "LOGIN_PORT"):
            login_redirect()

    @patch.dict(os.environ, {}, clear=True)
    def test_configured_urls_and_paths(self):
        for slash in ("", "/"):
            os.environ["ABAC_URL"] = "https://decisions.example:9443/auth" + slash
            os.environ["DICOMWEB_BASE_PATH"] = "/clinical/images" + slash
            self.assertEqual(url("ABAC_URL"), "https://decisions.example:9443/auth")
            self.assertEqual(path("DICOMWEB_BASE_PATH"), "/clinical/images")
        for read, name, values in (
            (url, "ABAC_URL", ["", "ftp://server", "http://", "https://x:70000", "http://x/../y",
                               "http://user:secret@host", "http://host/?secret", "http://host/#secret"]),
            (port, "ORTHANC_PORT", ["", "0", "xyz", "65536"]),
            (path, "FHIR_BASE_PATH", ["", "/", "/x//y", "/x/..", "fhir", "/health", "/attributes/x"]),
            (realm_url, "KEYCLOAK_INTERNAL_URL", ["http://id/realms/clinic"])
        ):
            for value in values:
                os.environ[name] = value
                with self.assertRaisesRegex(ValueError, name) as failure:
                    read(name)
                self.assertNotIn("secret", str(failure.exception))


class ClinicalRoutes(unittest.TestCase):
    """Also runnable from stdin in the demo client, with its configured addresses."""

    def test_fhir_links_and_bundle(self):
        from client import FHIR, FHIR_PATH, fhir, request, token

        admin = token("admin")
        self.assertEqual(fhir(admin, "/Patient/a")[0], 200)
        self.assertEqual(fhir(token("nancy"), "/Patient/a/$meta")[0], 200)
        self.assertEqual(fhir(admin, "/Patient/_search", "POST", b"_count=1",
                              **{"Content-Type": "application/x-www-form-urlencoded"})[0], 200)
        for route in ("/Patient", "/_history"):
            status, body, _ = fhir(admin, route + "?_count=1")
            self.assertEqual(status, 200)
            page = json.loads(body)
            link = next(item["url"] for item in page["link"] if item["relation"] == "next")
            address = urlsplit(link)
            self.assertEqual(address.netloc, urlsplit(FHIR).netloc)
            self.assertEqual(address.path.rstrip("/"), urlsplit(FHIR).path + FHIR_PATH)
            self.assertEqual(fhir(admin, "?" + address.query)[0], 200)
        for kind in ("batch", "transaction"):
            bundle = {"resourceType": "Bundle", "type": kind, "entry": [
                {"request": {"method": "GET", "url": route}} for route in ("Patient/a", "Patient?_count=1")]}
            status, body, _ = fhir(admin, "", "POST", bundle)
            self.assertEqual(status, 200)
            self.assertEqual([row["resource"]["resourceType"] for row in json.loads(body)["entry"]],
                             ["Patient", "Bundle"])
        if FHIR_PATH != "/fhir":
            self.assertEqual(request(FHIR, "/fhir/Patient/a", admin)[0], 403)

    def test_dicomweb_links_and_private_route(self):
        from client import DICOM, DICOM_PATH, dicomweb, request, token
        from fixtures import ROOT

        alice = token("alice")
        status, body, _ = dicomweb(alice, "/studies?includefield=InstitutionName&includefield=StationName")
        self.assertEqual(status, 200)
        study = json.loads(body)[0]
        self.assertIn("00080080", study)
        self.assertIn("00081010", study)
        self.assertEqual(study["00081190"]["Value"][0],
                         DICOM + DICOM_PATH + "/studies/" + study["0020000D"]["Value"][0])
        self.assertEqual(dicomweb(alice, "/studies/" + ROOT + ".2/metadata")[0], 200)
        self.assertEqual(request(DICOM, "/native/studies", alice)[0], 403)
        if DICOM_PATH != "/dicom-web":
            self.assertEqual(request(DICOM, "/dicom-web/studies", alice)[0], 403)


if __name__ == "__main__":
    unittest.main()
