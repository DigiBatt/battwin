"""What a document or a record from someone else may make battwin read or contact."""

import hashlib
import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from battwin import _web, new_envelope, validate_dict
from battwin._sources import file_inside
from battwin.battinfo import open_url
from battwin.envelope import ModelBinding
from battwin.genome import load_dataset
from battwin.sim import _payload

ECM = Path(__file__).parents[1] / "examples" / "p45b" / "molicel-p45b-2rc.ecm-ps.json"


@pytest.fixture
def server():
    """A server on this machine: ``/to?<address>`` redirects there, anything else is JSON."""
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            target = self.path.partition("/to?")[2]
            body = b"{}"
            self.send_response(302 if target else 200)
            if target:
                self.send_header("Location", target)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def names(monkeypatch):
    """Name lookups without a network: ``public.test`` counts as public, though it is here."""
    lookup = socket.getaddrinfo
    known = {"public.test": "93.184.216.34", "inside.test": "127.0.0.1"}

    def getaddrinfo(host, *args, **kwargs):
        return lookup(known.get(host, host), *args, **kwargs)

    connect = socket.create_connection

    def create_connection(address, *args, **kwargs):
        host = "127.0.0.1" if address[0] == "93.184.216.34" else address[0]
        return connect((host, address[1]), *args, **kwargs)

    monkeypatch.setattr(_web.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(_web.socket, "create_connection", create_connection)


# -- the web ------------------------------------------------------------------


def test_a_caller_may_name_a_local_address(server):
    host, _ = server
    assert open_url(f"http://{host}/a") == b"{}"
    assert open_url(f"http://{host}/to?http://{host}/b") == b"{}"


def test_a_public_address_is_reached(server, names):
    port = server[0].rpartition(":")[2]
    assert open_url(f"http://public.test:{port}/a") == b"{}"


@pytest.mark.parametrize("target", ["127.0.0.1", "inside.test", "[::ffff:127.0.0.1]"])
def test_a_redirect_from_a_public_address_does_not_lead_inside(server, names, target):
    host, seen = server
    port = host.rpartition(":")[2]
    with pytest.raises(ValueError, match="private network"):
        open_url(f"http://public.test:{port}/to?http://{target}:{port}/secret")
    assert "/secret" not in seen


@pytest.mark.parametrize("scheme", ["ftp", "file"])
def test_a_redirect_leads_to_a_web_address_only(server, scheme):
    host, _ = server
    with pytest.raises((ValueError, OSError)):
        open_url(f"http://{host}/to?{scheme}://{host}/x", retries=0)


def test_a_file_of_a_public_record_is_not_fetched_from_inside(server, names):
    host, seen = server
    record = {"distributions": [{"access_url": f"https://{host}/x.bdf.csv"}]}
    with pytest.raises(ValueError, match="private network"):
        load_dataset("https://public.test/dataset", fetch=lambda iri: record)
    assert seen == []


@pytest.mark.parametrize("host", ["10.0.0.1", "169.254.169.254", "localhost", "[::1]"])
@pytest.mark.parametrize("scheme", ["http", "https"])
def test_a_proxy_is_not_asked_for_a_private_address(monkeypatch, names, host, scheme):
    monkeypatch.delenv("no_proxy")
    monkeypatch.setenv(f"{scheme}_proxy", "http://127.0.0.1:9")
    with pytest.raises(ValueError, match="private network"):
        open_url(f"{scheme}://{host}/x", origin="https://public.test/record")


# -- files ----------------------------------------------------------------------


def _binding(source: str) -> ModelBinding:
    return ModelBinding(kind="custom", name="m", source=source)


def test_a_model_file_beside_the_twin_is_read(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "m.json").write_bytes(ECM.read_bytes())
    for source in ("sub/m.json", "sub/../sub/m.json", str(tmp_path / "sub" / "m.json")):
        assert _payload(_binding(source), tmp_path, ()) == (
            json.loads(ECM.read_text("utf-8")),
            hashlib.sha256(ECM.read_bytes()).hexdigest(),
            None,
        )


@pytest.mark.parametrize("source", ["../m.json", "a/../../m.json", "{outside}", "//host/share/m"])
def test_a_model_file_elsewhere_is_refused(tmp_path, source):
    base = tmp_path / "base"
    base.mkdir()
    (tmp_path / "m.json").write_bytes(ECM.read_bytes())
    with pytest.raises(ValueError, match="outside"):
        _payload(_binding(source.format(outside=tmp_path / "m.json")), base, ())


@pytest.mark.skipif(sys.platform == "win32", reason="links need a privilege on Windows")
def test_a_link_out_of_the_folder_is_refused(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (tmp_path / "m.json").write_text("{}")
    os.symlink(tmp_path / "m.json", base / "m.json")
    with pytest.raises(ValueError, match="outside"):
        file_inside(base, "m.json")


def test_a_model_on_the_web_needs_its_host_named(monkeypatch, tmp_path):
    asked: list[str] = []
    document = json.loads(ECM.read_text("utf-8"))
    monkeypatch.setattr(
        "battwin.genome._load_parameter_set",
        lambda iri: asked.append(iri) or (document, "0" * 64, None),
    )
    binding = _binding("https://Example.org/m")
    for hosts in ((), ["example.com"], "xexample.org"):
        with pytest.raises(ValueError, match=r"allow_hosts=\['example.org'\]"):
            _payload(binding, tmp_path, hosts)
    assert asked == []
    assert _payload(binding, tmp_path, ["example.org"])[0] == document
    assert _payload(binding, tmp_path, "example.org")[0] == document


# -- JSON-LD ----------------------------------------------------------------------


def _hostile_contexts(address: str):
    document = new_envelope(label="x").to_jsonld()
    own = dict(document["@context"])
    yield {**document, "@context": address}
    yield {**document, "@context": [own, address]}
    yield {**document, "@context": {**own, "@import": address}}
    yield {**document, "@context": {**own, "label": {"@id": "x:l", "@context": address}}}
    yield {**document, "identity": {**document["identity"], "@context": address}}
    yield {
        **document,
        "@context": {**own, "extensions": "x:extensions"},
        "extensions": {"x:y": {"@context": address}},
    }


def test_no_context_is_fetched(server):
    pytest.importorskip("pyshacl")
    host, seen = server
    for document in _hostile_contexts(f"http://{host}/context.jsonld"):
        problems = validate_dict(document, shacl=True)
        assert any("is not loaded" in problem for problem in problems)
    assert seen == []


def test_an_inline_parameter_set_may_name_a_context(server):
    pytest.importorskip("pyshacl")
    host, seen = server
    inline = {"@context": f"http://{host}/bpx.jsonld", "Header": {}}
    twin = new_envelope(label="x").next_version(
        models=[ModelBinding(kind="bpx", name="m", inline=inline)]
    )
    for document in (twin.to_dict(), twin.to_jsonld()):
        assert validate_dict(document, shacl=True) == []
    assert seen == []
