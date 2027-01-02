"""Test native menu commands against a temporary HTTP server on a random port."""
import json
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAC = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    enabled = True
    scanning = False
    actions = []

    def respond(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assert self.path == "/api/state"
        self.respond(dict(
            user={"uid": 42}, cfg=dict(folders=[], creators=[{"uid": 88}], enabled=self.enabled),
            busy=self.scanning, scanning=self.scanning, path_available=True, due=4102444800,
            transfer=dict(active=True, speed=2097152),
        ))

    def do_POST(self):
        assert self.headers["X-Shicang"] == "1" and self.headers["Origin"] == origin
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.actions.append((self.path, data))
        if self.path == "/api/monitoring":
            Handler.enabled = data["enabled"]
        else:
            assert self.path == "/api/scan"
            Handler.scanning = True
        self.respond({})


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
    origin = "http://127.0.0.1:" + str(server.server_port)
    binary = Path(tmp) / "MenuTest"
    subprocess.run(["swiftc", MAC / "MenuBar.swift", MAC / "tests/main.swift", "-o", binary], check=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        subprocess.run([binary, origin], check=True, timeout=25)
        assert Handler.actions == [
            ("/api/monitoring", {"enabled": False}),
            ("/api/monitoring", {"enabled": True}),
            ("/api/scan", {"history": False}),
        ]
    finally:
        server.shutdown()
