"""Apply deployment settings before Orthanc loads its plugins."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from deployment import path, port, url

settings = json.loads(Path("orthanc.json").read_text())
web = settings["DicomWeb"]
settings["HttpPort"] = port("ORTHANC_PORT")
origin = urlsplit(url("ORTHANC_URL"))
if origin.path:
    raise SystemExit("ORTHANC_URL must be an origin without a path. Use DICOMWEB_BASE_PATH for the route.")

root = path("DICOMWEB_BASE_PATH") + "/"
reserved = {"app", "changes", "exports", "instances", "jobs", "modalities", "patients", "peers",
            "plugins", "queries", "series", "statistics", "studies", "system", "tools", "wado"}
if root.startswith(web["Root"]) or root.split("/")[1] in reserved:
    raise SystemExit("DICOMWEB_BASE_PATH conflicts with a private Orthanc route")

web.update(PublicRoot=root, Host=origin.netloc, Ssl=origin.scheme == "https")
os.environ["ABAC_URL"] = url("ABAC_URL")
config = Path("/tmp/orthanc.json")
config.write_text(json.dumps(settings))
os.execl("/usr/local/bin/Orthanc", "Orthanc", "--logfile=/dev/null", str(config))
