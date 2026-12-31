"""Upload synthetic instances through DICOMweb as each patient's clinician."""
import json
from pathlib import Path

from client import stow, token
from fixtures import dicom, studies


def seed_archive():
    for patient, user in (("B", "bob"), ("A", "alice")):
        parts = [dicom(*args) for args in studies.values() if args[1] == patient]
        status, data, _ = stow(token(user), parts)
        if status != 200:
            raise RuntimeError(f"Demo STOW for {user} returned HTTP {status}")
        report = json.loads(data)
        stored = report.get("00081199", {}).get("Value", [])
        if len(stored) != len(parts) or report.get("00081198", {}).get("Value"):
            raise RuntimeError(f"Incomplete demo STOW report for {user}")


if __name__ == "__main__":
    marker = Path("/data/initialized")
    if not marker.exists():
        seed_archive()
        marker.touch()
