"""Test-only HTTP double. In normal mode all four destinations are real servers."""
import http.client
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

routes = {
    "/v1/authenticate": ("abac:3000", "/v1/authenticate"),
    "/v1/authorize": ("abac:3000", "/v1/authorize"),
    "/sapl": ("sapl:8080", "/api/pdp/decide-once"),
    "/fhir": ("hapi:8080", "/attributes"),
    "/dicom": ("orthanc:8042", "/attributes")
}


def hold_decision(mode, operation):
    _, directory, action, resource_type, count = mode.split()
    if operation["action"] != action or (
            resource_type != "*" and operation["resource"].get("resourceType") != resource_type):
        return
    # Each matching request claims one marker. The runner releases all by removing the directory.
    gate = Path(directory)
    for i in range(int(count)):
        try:
            (gate / str(i)).touch(exist_ok=False)
        except FileExistsError:
            continue
        deadline = time.monotonic() + 8
        while gate.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("Test did not release decision")
            time.sleep(0.01)
        return


class Double(BaseHTTPRequestHandler):
    # Keep persistent connections framed like the real HTTP servers. HTTP/1.0
    # closes could otherwise race the next decision on the Java client.
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send(self, status, data, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        try:
            self.respond()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            print("Test dependency request failed", flush=True)
            self.send(503, b"{}")

    def respond(self):
        destination, endpoint = routes[self.path]
        body = self.rfile.read(int(self.headers["Content-Length"]))
        operation = json.loads(body)
        try:
            mode = Path("/faults/mode").read_text()
        except FileNotFoundError:
            mode = ""
        if self.path == "/v1/authorize":
            if mode.startswith("hold "):
                hold_decision(mode, operation)
            if mode == "concurrency" and not Path("/faults/first").exists():
                Path("/faults/first").touch()
                time.sleep(1)
            if mode == "store-second" and operation["action"] == "dicom.store":
                marker = Path("/faults/first")
                if marker.exists():
                    return self.send(503, b"{}")
                marker.touch()
            permit = json.dumps({"decision": "PERMIT", "requestId": operation["requestId"]}).encode()
            if mode == "wrong-media":
                return self.send(200, permit, "application/jsonp")
            if mode == "oversize":
                return self.send(200, permit + b" " * 2048)
            if mode == "timeout":
                time.sleep(12)
                return self.send(503, b"{}")
            if mode == "wrong-id":
                return self.send(200, b'{"decision":"PERMIT","requestId":"other"}')
            if mode == "malformed":
                return self.send(200, b'{"decision":"PERMIT"')
            if mode == "advice":
                return self.send(200, json.dumps({"decision": "PERMIT", "requestId": operation["requestId"],
                                                  "advice": ["unsupported"]}).encode())
            if mode == "abac":
                return self.send(503, b"{}")
            if mode == "filter" and operation.get("scope") and operation["action"] in ("fhir.read", "dicom.study"):
                marker = Path("/faults/first")
                if marker.exists():
                    return self.send(503, b"{}")
                marker.touch()
        if self.path == "/" + mode or (mode in ("teams", "failed-lookup-deny", "failed-lookup-permit")
                                       and operation.get("name") == "teams"):
            return self.send(503, b"{}")
        if self.path == "/sapl":
            if mode == "duplicate":
                return self.send(200, b'{"decision":"DENY","decision":"PERMIT"}')
            if mode == "sapl-media":
                return self.send(200, b'{"decision":"PERMIT"}', "application/jsonp")
        if self.path == "/fhir" and operation.get("name") == "patientExists":
            if mode == "late-lookup" and Path("/faults/first").exists():
                return self.send(503, b"{}")
            if mode == "late-lookup":
                Path("/faults/first").touch()
            if mode == "wrong-patient":
                return self.send(200, b'[{"resourceType":"Patient","id":"other"}]')
            if mode == "duplicate-patient":
                return self.send(200, b'[{"resourceType":"Patient","id":"a"},{"resourceType":"Patient","id":"a"}]')
        if self.path == "/dicom" and mode == "missing-identity":
            return self.send(200, json.dumps([dict(operation, modality="MR", seriesUid="1.2", sopInstanceUid="1.3")]).encode())
        if self.path == "/sapl" and mode in ("obligations", "resource", "indeterminate"):
            reply = {"decision": "INDETERMINATE"} if mode == "indeterminate" else {"decision": "PERMIT", mode: [{}]}
            return self.send(200, json.dumps(reply).encode())
        headers = {key: self.headers[key] for key in ("Content-Type", "Authorization", "X-Server", "X-Server-Key", "X-Trace")
                   if key in self.headers}
        connection = http.client.HTTPConnection(destination, timeout=16)
        try:
            connection.request("POST", endpoint, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            if self.path == "/fhir" and mode == "slow-" + operation["name"]:
                time.sleep(3.5)  # Hold the real result past the ABAC reader deadline.
            if self.path == "/fhir" and mode == "slow-chain" and operation["name"] in ("practitioner", "patientExists"):
                time.sleep(1.9)  # Both reads can succeed after the PDP has already replied.
            if (self.path == "/sapl" and mode in ("failed-lookup-deny", "failed-lookup-permit")
                    and operation["action"] == "fhir.read"):
                # The PDP has already invoked the failing attribute callback.
                return self.send(200, json.dumps({"decision": mode.split("-")[-1].upper()}).encode())
            if self.path == "/dicom" and response.status == 200 and json.loads(data) == []:
                # Let the inspector distinguish a confirmed empty lookup from a denied read.
                Path("/faults/empty").touch()
            self.send(response.status, data)
        finally:
            connection.close()


ThreadingHTTPServer.request_queue_size = 64
ThreadingHTTPServer(("0.0.0.0", 3000), Double).serve_forever()
