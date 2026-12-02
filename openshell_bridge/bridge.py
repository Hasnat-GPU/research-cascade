"""Host-side broker. Bridge() uses recorded data. Live callers inject a launcher
for one policy-confined worker per request, with no inherited host credentials.
The host owns authentication, reservations and the durable operation journal.
"""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Lock, Thread

from contracts.schemas import Claim, GroundingVerificationResult, IndexedChunk, ReviewerVerdict, RunIndex, SuperVLTableRow
from .worker import MAX_FRAME, MAX_PDF, destination

POLICY = Path(__file__).resolve().parents[1] / "contracts" / "openshell_policy.yaml"


class BridgeError(ValueError):
    """Bounded public tool failure."""


class Transport:
    def __init__(self, launcher=None):
        self.launcher = launcher

    def __call__(self, tool, args):
        command = (self.launcher(POLICY) if self.launcher else
                   [sys.executable, "-IB", str(Path(__file__).with_name("worker.py").resolve()), "recorded"])
        request = json.dumps({"tool": tool, "args": args}).encode()
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryFile() as inp:
            inp.write(request)
            inp.seek(0)
            with subprocess.Popen(command, cwd=cwd, env={}, stdin=inp, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                output = bytearray()
                def receive():
                    output.extend(proc.stdout.read(MAX_FRAME + 1))
                    if len(output) > MAX_FRAME:
                        proc.kill()
                reader = Thread(target=receive, daemon=True)
                reader.start()
                try:
                    proc.wait(timeout=35)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    raise BridgeError("worker deadline exceeded") from None
                reader.join(timeout=1)
                if reader.is_alive() or proc.returncode or len(output) > MAX_FRAME:
                    raise BridgeError("worker failed or exceeded its limit")
        return json.loads(output)


class Bridge:
    def __init__(self, transport=None, verifier=None):
        self.transport = transport or Transport()
        self.verifier = verifier
        self._artifacts = {}
        self._chunks = {}
        self._completed = {}
        self._lock = Lock()

    def index(self, run_id):
        run = str(run_id)
        with self._lock:
            return self._index(run)

    def _index(self, run):
        return RunIndex(run_id=run, documents={doc: doc for r, doc in self._artifacts if r == run},
                        chunks=[c for (r, _), chunks in self._chunks.items() if r == run for c in chunks])

    def artifact(self, run_id, key):
        with self._lock:
            doc = key.removeprefix("papers/").removesuffix(".pdf")
            if key != f"papers/{doc}.pdf" or (str(run_id), doc) not in self._artifacts:
                raise BridgeError("unknown artifact")
            return self._artifacts[str(run_id), doc]

    def call(self, run_id, operation_id, tool, args):
        run, op = str(run_id), str(operation_id)
        try:
            wire = json.dumps([tool, args], sort_keys=True, allow_nan=False)
            if not run or not op or len(wire) > 256000:
                raise BridgeError("request limit")
            fingerprint = hashlib.sha256(wire.encode()).digest()
            with self._lock:
                prior = self._completed.get((run, op))
                if prior:
                    if prior[0] != fingerprint:
                        raise BridgeError("operation conflict")
                    return json.loads(prior[1])
                result = self._dispatch(run, tool, args)
                self._completed[run, op] = fingerprint, json.dumps(result)
                return result
        except BridgeError:
            raise
        except Exception:
            raise BridgeError("invalid input or worker failure") from None

    def _dispatch(self, run, tool, args):
        fields = {"search": {"query"}, "fetch": {"url"}, "parse": {"doc_id"},
                  "verify": {"claim", "rows", "support"}, "python": {"source"}}
        if tool not in fields or set(args) != fields[tool]:
            raise BridgeError("unexpected tool arguments")
        if tool == "verify":
            check = self.verifier
            if check is None:
                from grounding_verifier.verifier import check
            result = check(Claim.model_validate(args["claim"]), self._index(run),
                           tuple(SuperVLTableRow.model_validate(r) for r in args["rows"]),
                           ReviewerVerdict.model_validate(args["support"]) if args["support"] is not None else None)
            return GroundingVerificationResult.model_validate(result).model_dump(mode="json")
        value, = args.values()
        if not isinstance(value, str) or not value.strip() or len(value) > (16000 if tool == "python" else 2048):
            raise BridgeError("invalid tool input")
        if tool == "fetch":
            destination("GET", value)
            encoded = self.transport(tool, args)["pdf"]
            if len(encoded) > 4 * ((MAX_PDF + 2) // 3):
                raise BridgeError("PDF size limit")
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) > MAX_PDF or not raw.startswith(b"%PDF-"):
                raise BridgeError("invalid PDF")
            doc = hashlib.sha256(raw).hexdigest()
            self._artifacts[run, doc] = raw
            return {"doc_id": doc, "sha256": doc, "artifact_key": f"papers/{doc}.pdf"}
        if tool == "parse":
            raw = self._artifacts[run, value]
            result = self.transport(tool, {"pdf": base64.b64encode(raw).decode()})
            chunks = tuple(IndexedChunk(doc_id=value, **c) for c in result["chunks"])
            if (len({c.chunk_id for c in chunks}) != len(chunks) or
                sum(len(c.evidence) for c in chunks) > 250000 or
                any(not 1 <= c.page_num <= 100 for c in chunks)):
                raise BridgeError("invalid passages")
            self._chunks[run, value] = chunks
            return {"chunks": [c.model_dump(mode="json", exclude={"doc_id", "version"}) for c in chunks]}
        return self.transport(tool, args)


_default = Bridge()
call = _default.call


def recorded_demo():
    """Run a local integration from the repo root: python -m openshell_bridge.bridge"""
    bridge = Bridge()
    run = "offline-demo"
    hit, = bridge.call(run, "search", "search", {"query": "recorded example"})["hits"]
    paper = bridge.call(run, "fetch", "fetch", {"url": hit["url"]})
    chunk, = bridge.call(run, "parse", "parse", {"doc_id": paper["doc_id"]})["chunks"]
    anchor = f"[{paper['doc_id']}:{chunk['chunk_id']}]"
    result = bridge.call(run, "verify", "verify", {
        "claim": {"text": '"' + chunk["evidence"] + '"', "anchors": [anchor]},
        "rows": [], "support": None})
    return {"mode": "recorded offline fixture", "paper": paper, "passage": chunk, "verification": result}


if __name__ == "__main__":
    print(json.dumps(recorded_demo(), indent=2))
