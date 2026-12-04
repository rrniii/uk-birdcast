from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from birdcast_uk.object_store_access import access_request
from birdcast_uk.vpts import fetch_json, head_public_object

SOURCE = (
    "https://ncas-radar-o.s3-ext.jc.rl.ac.uk/uk-wsr-visualizer-public/"
    "birdcast-uk/latest/historical.json"
)


def test_manifest_and_head_reads_authenticate_without_rewriting_provenance(monkeypatch, tmp_path):
    observed = []
    payload = json.dumps({"source_url": SOURCE, "data_available": True}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond(True)

        def do_HEAD(self):
            self.respond(False)

        def respond(self, body):
            observed.append((self.command, self.path, dict(self.headers)))
            if self.headers.get("Authorization") != "Bearer test-reader":
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if body:
                self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    key_file = tmp_path / "reader.key"
    key_file.write_text("test-reader\n")
    key_file.chmod(0o600)
    monkeypatch.delenv("AVOCET_ACCESS_KEY", raising=False)
    monkeypatch.setenv("AVOCET_ACCESS_KEY_FILE", str(key_file))
    monkeypatch.setenv("AVOCET_ACCESS_URL", f"http://127.0.0.1:{server.server_port}/access")
    try:
        assert fetch_json(SOURCE)["source_url"] == SOURCE
        assert head_public_object(SOURCE)["size"] == len(payload)
        request = access_request(Request(SOURCE, headers={"Range": "bytes=0-7"}))
        with urlopen(request) as response:
            assert response.status == 200
        assert observed[0][0:2] == (
            "GET",
            "/access/v1/objects/uk-wsr-visualizer-public/birdcast-uk/latest/historical.json",
        )
        assert observed[1][0] == "HEAD"
        assert observed[2][2]["Range"] == "bytes=0-7"
        key_file.unlink()
        with pytest.raises(HTTPError) as error:
            fetch_json(SOURCE)
        assert error.value.code == 401
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_public_profiles_and_other_origins_never_load_a_key(monkeypatch):
    monkeypatch.setenv("AVOCET_ACCESS_KEY", "test-reader")
    for url in (
        SOURCE.replace("birdcast-uk/latest/historical.json", "ukmo-nimrod/vpts/file.csv"),
        SOURCE.replace(
            "birdcast-uk/latest/historical.json", "ukmo-nimrod-pre-dual-pol/catalog/vp/catalog.json"
        ),
        "https://example.org/manifest.json",
    ):
        assert access_request(url) == url
        request = Request(url, method="HEAD")
        assert access_request(request) is request
        assert not request.has_header("Authorization")


def test_gateway_must_use_https_and_cannot_send_write_methods(monkeypatch):
    monkeypatch.setenv("AVOCET_ACCESS_URL", "http://example.org")
    with pytest.raises(ValueError, match="HTTPS"):
        access_request(SOURCE)
    monkeypatch.setenv("AVOCET_ACCESS_URL", "https://example.org")
    with pytest.raises(ValueError, match="GET and HEAD"):
        access_request(Request(SOURCE, method="PUT"))
