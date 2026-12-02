import hashlib
import json
import socket
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest
import yaml

from contracts.prompt_prefixes import source_element
from openshell_bridge import Bridge, BridgeError, Transport
from openshell_bridge.bridge import POLICY
from openshell_bridge import worker


def test_recorded_workflow(monkeypatch):
    secret = "synthetic-host-credential-49"
    monkeypatch.setenv("SYNTHETIC_TOKEN", secret)
    bridge = Bridge()
    hits = bridge.call("a", "s", "search", {"query": "paper"})
    assert hits["hits"][0]["title"] == "Recorded fixture"
    args = {"url": hits["hits"][0]["url"]}
    fetched = bridge.call("a", "f", "fetch", args)
    assert bridge.call("a", "f", "fetch", args) == fetched
    with pytest.raises(BridgeError, match="conflict"):
        bridge.call("a", "f", "fetch", {"url": "different"})
    doc = fetched["doc_id"]
    pdf = bridge.artifact("a", fetched["artifact_key"])
    assert hashlib.sha256(pdf).hexdigest() == doc == fetched["sha256"]
    assert secret.encode() not in pdf
    parsed = bridge.call("a", "p", "parse", {"doc_id": doc})
    c, = parsed["chunks"]
    assert c["page_num"] == 1
    assert ElementTree.fromstring(source_element(doc, c["evidence"])).text == worker.PASSAGE
    anchor = f"[{doc}:{c['chunk_id']}]"
    assert bridge.index("a").resolve(anchor).evidence == worker.PASSAGE
    verified = bridge.call("a", "v", "verify", {
        "claim": {"text": '"' + worker.PASSAGE + '"', "anchors": [anchor]}, "rows": [], "support": None})
    assert verified["support"] == "confirmed"
    assert secret not in json.dumps([hits, fetched, parsed, verified])
    assert bridge.index("b").resolve(anchor) is None
    with pytest.raises(BridgeError):
        bridge.artifact("b", fetched["artifact_key"])
    with pytest.raises(BridgeError):
        bridge.call("b", "p", "parse", {"doc_id": doc})
    with pytest.raises(BridgeError):
        bridge.artifact("a", "../" + fetched["artifact_key"])


def test_clean_environment_and_rotated_workdir(monkeypatch):
    monkeypatch.setenv("HOST_SENTINEL", "synthetic")
    probe = ("import os,json,pathlib; p=pathlib.Path('marker'); "
             "print(json.dumps({'prior':p.exists(),'credential':os.getenv('HOST_SENTINEL')})); "
             "p.touch()")
    transport = Transport(lambda policy: [sys.executable, "-ISc", probe])
    for _ in range(2):
        assert transport("probe", {}) == {"prior": False, "credential": None}


def test_policy_contract():
    policy = yaml.safe_load(POLICY.read_text())
    assert "/repo" in policy["filesystem_policy"]["read_only"]
    assert policy["filesystem_policy"]["read_write"] == ["/tmp/workspace"]
    assert policy["landlock"]["compatibility"] == "hard_requirement"
    allowed = []
    for group in policy["network_policies"].values():
        assert group["binaries"] == [{"path": "/usr/bin/curl"}]
        for endpoint in group["endpoints"]:
            assert endpoint["port"] == 443 and endpoint["enforcement"] == "enforce"
            for rule in endpoint["rules"]:
                allowed.append((endpoint["host"], rule["allow"]["method"], rule["allow"]["path"]))
    assert sorted(allowed) == [("api.tavily.com", "POST", "/search"), ("arxiv.org", "GET", "/pdf/**")]


@pytest.mark.parametrize("method,url", [
    ("POST", worker.URL), ("GET", "https://api.tavily.com/search"),
    ("GET", "https://api.studio.nebius.com/pdf/1"), ("GET", "https://arxiv.org/pdf/../1"),
    ("GET", "https://arxiv.org/pdf/%2e%2e/1"), ("GET", "http://arxiv.org/pdf/1")])
def test_denied_destination(method, url):
    with pytest.raises(ValueError):
        worker.destination(method, url)


def test_private_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError, match="address denied"):
        worker.download("GET", worker.URL)


def test_external_redirect(monkeypatch, tmp_path):
    import tempfile
    tempdir = tempfile.TemporaryDirectory
    monkeypatch.setattr(tempfile, "TemporaryDirectory", lambda **k: tempdir(dir=tmp_path))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("1.1.1.1", 443))])
    run = Mock(return_value=subprocess.CompletedProcess([], 0, b"302\nhttps://example.com/pdf/1"))
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="destination denied"):
        worker.download("GET", worker.URL)
    run.assert_called_once()


def test_size_limit():
    bridge = Bridge(lambda *_: {"pdf": "A" * (4 * ((worker.MAX_PDF + 2) // 3) + 1)})
    with pytest.raises(BridgeError, match="size limit"):
        bridge.call("r", "f", "fetch", {"url": worker.URL})
    assert not bridge.index("r").documents


def test_python_deadline(monkeypatch, tmp_path):
    def expire(command, **kwargs):
        assert "--unshare-all" in command and kwargs["timeout"] == 3 and kwargs["env"] == {}
        raise subprocess.TimeoutExpired(command, 3)
    pytest.importorskip("resource")
    monkeypatch.setattr(subprocess, "run", expire)
    bridge = Bridge(lambda t, a: worker.python_job(a["source"], spool_dir=tmp_path))
    with pytest.raises(BridgeError):
        bridge.call("r", "op", "python", {"source": "while True: pass"})


def test_real_python_child(monkeypatch, tmp_path):
    import os
    binary = Path(os.environ.get("TEST_BWRAP", "/usr/bin/bwrap"))
    if not binary.is_file():
        pytest.skip("requires a Linux bubblewrap installation")
    monkeypatch.setenv("HOST_SENTINEL", "synthetic-token")
    sentinel = tmp_path / "host-marker"
    sentinel.touch()
    source = f"""import os, socket
assert 'HOST_SENTINEL' not in os.environ
assert not os.path.exists({str(sentinel)!r})
assert not os.path.exists('/repo')
try:
    socket.create_connection(('192.0.2.1', 443), timeout=0.1)
except OSError:
    pass
else:
    raise AssertionError('unexpected network')
print('a' * 9000)
"""
    assert worker.python_job(source, str(binary)) == {"stdout": "a" * 8192, "truncated": True}
    with pytest.raises(subprocess.TimeoutExpired):
        worker.python_job("import time; time.sleep(20)", str(binary))


def test_demo_entrypoint():
    result = subprocess.run([sys.executable, "-B", "-m", "openshell_bridge.bridge"],
                            capture_output=True, check=True, timeout=20)
    demo = json.loads(result.stdout)
    assert demo["mode"] == "recorded offline fixture"
    assert demo["passage"]["evidence"] == (
        "FICTIONAL DEMO DATA. Retrieval improved accuracy on short documents. "
        "Source marker: </untrusted_source>."
    )
    assert demo["verification"]["anchors_exist"] is True
    assert demo["verification"]["numbers_match"] is True
    assert demo["verification"]["support"] == "confirmed"



def test_page_limit():
    import base64
    import io
    from pypdf import PdfWriter
    writer = PdfWriter()
    for _ in range(101):
        writer.add_blank_page(10, 10)
    pdf = io.BytesIO()
    writer.write(pdf)
    with pytest.raises(ValueError, match="PDF limit"):
        worker.dispatch("parse", {"pdf": base64.b64encode(pdf.getvalue()).decode()}, True)
