"""One-request worker. Live mode must run inside the approved OpenShell image."""
import base64
import argparse
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
from urllib.parse import urljoin

MAX_PDF = 20 * 1024 * 1024
MAX_FRAME = 29 * 1024 * 1024
URL = "https://arxiv.org/pdf/2401.00001"
PASSAGE = "FICTIONAL DEMO DATA. Retrieval improved accuracy on short documents. Source marker: </untrusted_source>."


def destination(method, url):
    endpoints = {"POST": ("api.tavily.com", r"/search"),
                 "GET": ("arxiv.org", r"/pdf/(?:[A-Za-z-]+/)?[0-9]+(?:\.[0-9]+)?(?:v[0-9]+)?(?:\.pdf)?")}
    host, pattern = endpoints[method]
    if not re.fullmatch("https://" + re.escape(host) + pattern, url, re.ASCII):
        raise ValueError("destination denied")
    return host


def download(method, url, query=None):
    """curl follows no redirects itself. Pin every connection to checked DNS."""
    limit = MAX_PDF if method == "GET" else 128 * 1024
    for _ in range(4):
        host = destination(method, url)
        ips = [ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
            raise ValueError("address denied")
        ip = str(ips[0]) if ips[0].version == 4 else f"[{ips[0]}]"
        with tempfile.TemporaryDirectory(dir="/tmp/workspace") as tmp:
            body = Path(tmp, "response")
            command = ["/usr/bin/curl", "-q", "--silent", "--globoff", "--noproxy", "*",
                       "--proto", "=https", "--max-time", "8", "--max-filesize", str(limit),
                       "--resolve", f"{host}:443:{ip}", "--request", method,
                       "--output", str(body), "--write-out", "%{http_code}\n%{redirect_url}"]
            if query is not None:
                command += ["--json", json.dumps({"query": query, "max_results": 10})]
            result = subprocess.run(command + ["--", url], env={}, capture_output=True, timeout=9)
            if result.returncode or len(result.stdout) > 4096:
                raise ValueError("bounded transfer failed")
            status, _, redirect = result.stdout.decode().partition("\n")
            if status in {"301", "302", "303", "307", "308"}:
                url = urljoin(url, redirect)
                continue
            if status != "200" or body.stat().st_size > limit:
                raise ValueError("transfer rejected")
            return body.read_bytes()
    raise ValueError("redirect limit")


def recorded_pdf():
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer = PdfWriter()
    page = writer.add_blank_page(720, 200)
    font = DictionaryObject({NameObject(k): NameObject(v) for k, v in
                             [("/Type", "/Font"), ("/Subtype", "/Type1"), ("/BaseFont", "/Helvetica")]})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(
        {NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 10 Tf 10 100 Td ({PASSAGE}) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def python_job(source, binary="/usr/bin/bwrap", spool_dir=None):
    # Fresh mount and network namespaces. No repository or outer workspace mount.
    command = [binary, "--unshare-all", "--die-with-parent", "--new-session",
               "--clearenv", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr"]
    for path in ("/lib", "/lib64"):
        if os.path.exists(path):
            command += ["--ro-bind", path, path]
    command += ["--size", "1048576", "--tmpfs", "/tmp", "--chdir", "/tmp", "--", "/usr/bin/prlimit", "--nproc=1:1", "--", "/usr/bin/python3", "-IS", "-"]
    import resource
    def limits():
        for key, value in [(resource.RLIMIT_AS, 128 << 20), (resource.RLIMIT_CPU, 2),
                           (resource.RLIMIT_FSIZE, 16384), (resource.RLIMIT_CORE, 0)]:
            resource.setrlimit(key, (value, value))
    with tempfile.TemporaryFile(dir=spool_dir) as output:
        p = subprocess.run(command, input=source.encode(), env={}, stdout=output,
                           stderr=subprocess.DEVNULL, timeout=3, preexec_fn=limits)
        size = output.tell()
        if p.returncode and size < 16384:
            raise ValueError("python failed")
        output.seek(0)
        return {"stdout": output.read(8192).decode(errors="replace"), "truncated": size > 8192}


def dispatch(tool, args, recorded):
    if tool == "search":
        if recorded:
            return {"hits": [{"title": "Recorded fixture", "url": URL, "snippet": PASSAGE}]}
        data = json.loads(download("POST", "https://api.tavily.com/search", args["query"]))
        return {"hits": [{"title": r["title"][:512], "url": r["url"][:2048],
                          "snippet": r["content"][:2048]} for r in data["results"][:10]]}
    if tool == "fetch":
        destination("GET", args["url"])
        if recorded and args["url"] != URL:
            raise ValueError("unknown fixture")
        raw = recorded_pdf() if recorded else download("GET", args["url"])
        if len(raw) > MAX_PDF or not raw.startswith(b"%PDF-"):
            raise ValueError("invalid PDF")
        return {"pdf": base64.b64encode(raw).decode()}
    if tool == "parse":
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(base64.b64decode(args["pdf"], validate=True)))
        if pdf.is_encrypted or len(pdf.pages) > 100:
            raise ValueError("PDF limit")
        chunks = []
        total = 0
        for n, page in enumerate(pdf.pages, 1):
            text = page.extract_text()
            total += len(text)
            if total > 250000:
                raise ValueError("text limit")
            for offset in range(0, len(text), 4000):
                chunks.append({"chunk_id": f"p{n}-{offset}", "page_num": n, "evidence": text[offset:offset+4000]})
        return {"chunks": chunks}
    if tool == "python":
        return python_job(args["source"], spool_dir=None if recorded else "/tmp/workspace")
    raise ValueError("tool unavailable")


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("mode", choices=("recorded", "live"))
        mode = parser.parse_args().mode
        if sys.platform == "linux":
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
            resource.setrlimit(resource.RLIMIT_CPU, (25, 25))
            resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_PDF, MAX_PDF))
        frame = sys.stdin.buffer.read(MAX_FRAME + 1)
        if len(frame) > MAX_FRAME:
            raise ValueError("input size limit")
        request = json.loads(frame)
        value = dispatch(request["tool"], request["args"], mode == "recorded")
        print(json.dumps(value))
    except Exception:
        sys.exit(1)



