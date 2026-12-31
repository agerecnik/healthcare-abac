import io

from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, MRImageStorage, CTImageStorage

ROOT = "1.2.826.0.1.3680043.10.9876"
studies = {
    "mr-b": (1, "B", "MR"), "mr-a": (2, "A", "MR"), "ct": (3, "A", "CT"),
    "mixed-mr": (4, "A", "MR"), "mixed-ct": (4, "A", "CT", 2)
}


def dicom(study, patient, modality, series=1, instance=1, **overrides):
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    data = FileDataset("", {}, file_meta=meta, preamble=bytes(128))
    data.StudyInstanceUID = f"{ROOT}.{study}"
    data.SeriesInstanceUID = f"{data.StudyInstanceUID}.{series}"
    data.SOPInstanceUID = f"{data.SeriesInstanceUID}.{instance}"
    data.SOPClassUID = MRImageStorage if modality == "MR" else CTImageStorage
    data.Modality = modality
    data.PatientID = "medical-" + patient
    data.PatientName = "Synthetic^" + patient
    data.IssuerOfPatientID = "HOSPITAL-" + patient
    data.StudyDate = f"202401{study % 28 + 1:02d}"
    data.StudyDescription = "Synthetic"
    data.InstitutionName = "Hospital"
    data.StationName = "Scanner"
    data.SeriesNumber = series
    data.InstanceNumber = instance
    data.Rows = data.Columns = 2
    data.PhotometricInterpretation = "MONOCHROME2"
    data.SamplesPerPixel = 1
    data.BitsAllocated = data.BitsStored = 8
    data.HighBit = 7
    data.PixelRepresentation = 0
    data.PixelData = bytes([0, 64, 128, 255])
    for key, value in overrides.items():
        setattr(data, key, value)
    stream = io.BytesIO()
    data.save_as(stream, enforce_file_format=True)
    return stream.getvalue()


def reference(value):
    return {"reference": value}


def observation(patient):
    return {"resourceType": "Observation", "status": "final",
            "code": {"text": "Synthetic result"}, "subject": reference("Patient/" + patient)}


def role(user, hospital, code):
    return {"resourceType": "PractitionerRole", "id": user, "active": True,
            "organization": reference("Organization/hospital-" + hospital),
            "practitioner": reference("Practitioner/" + user),
            "code": [{"coding": [{"system": "urn:healthcare:role", "code": code}]}]}


def resources(identities, extra_practitioners=(), extra_team_a=()):
    rows = []
    for patient in ("a", "b"):
        hospital = "hospital-" + patient
        rows.append({"resourceType": "Organization", "id": hospital, "active": True,
                     "name": "Hospital " + patient.upper()})
        rows.append({"resourceType": "Patient", "id": patient, "active": True,
                     "name": [{"family": "Synthetic " + patient.upper()}],
                     "identifier": [{"system": "urn:healthcare:" + patient, "value": "medical-" + patient.upper()}],
                     "managingOrganization": reference("Organization/" + hospital),
                     "telecom": [{"system": "phone", "value": "555-0100"}]})
        rows.append({**observation(patient), "id": patient})
    for user in ("alice", "bob", "nancy", "dual", "human", *extra_practitioners):
        if user not in identities:
            continue
        rows.append({"resourceType": "Practitioner", "id": user, "identifier": [
            {"system": "urn:healthcare:keycloak:healthcare", "value": identities[user]}]})
        rows.append(role(user, "b" if user == "nancy" else "a", "nurse" if user == "nancy" else "clinician"))
    for patient, users in [("a", ["alice", "nancy", "dual", "human", *extra_team_a]), ("b", ["bob"])]:
        rows.append({"resourceType": "CareTeam", "id": patient, "status": "active",
                     "subject": reference("Patient/" + patient),
                     "participant": [{"member": reference("Practitioner/" + user)} for user in users
                                     if user in identities]})
    return rows
