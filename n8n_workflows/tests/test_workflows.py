"""Offline n8n integration. Cache n8nio/n8n:2.20.1 once with docker pull.

Installations bind 'Cascade webhook access' and 'Cascade controller access' to
X-Webhook-Key and X-Host-Credential Header Auth credentials respectively. The caller also sends Authorization: Bearer
<owner token>. The controller must verify it and enforce ownership, persistence
and patch eligibility. Resolve controller:8000 inside a trusted private network.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from contracts.schemas import RSIMutationPatch

WORKFLOWS = ROOT / "n8n_workflows" / "workflows"
IMAGE = "n8nio/n8n:2.20.1"
RUN, PATCH, EVENT, WORKSPACE, REQUEST = [str(uuid4()) for _ in range(5)]
CANDIDATE = RSIMutationPatch(
    run_id=RUN, patch_id=PATCH, target="task_strategy", base_sha256="a"*64,
    replacement="Read both pages.", diagnosis="Second page omitted.", failing_case="pagination",
).model_dump(mode="json")

# Synthetic in-memory controller. The first start commits then withholds its
# response, exercising the real HTTP Request node's timeout and second attempt.
SERVER = """
const http = require('node:http');
const fs = require('node:fs');
const patch = JSON.parse(fs.readFileSync('/fixtures/patch.json'));
let starts = new Map(), promoted = false;
http.createServer(async (req, res) => {
  let chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = JSON.parse(Buffer.concat(chunks));
  const reply = (code, data) => {
    res.writeHead(code, {'Content-Type':'application/json'});
    res.end(JSON.stringify(data));
  };
  fs.appendFileSync('/tmp/calls', JSON.stringify([req.url,body])+'\\n');
  if (req.headers['x-host-credential'] !== 'fixture-host' ||
      req.headers.authorization !== 'Bearer fixture-owner') return reply(403,{error:'denied'});
  if (req.url === '/internal/runs') {
    const old = starts.get(body.request_id);
    if (old && old !== JSON.stringify(body)) return reply(409,{error:'conflict'});
    if (!old) {
      starts.set(body.request_id,JSON.stringify(body));
      return;
    }
    return reply(200,{run_id:patch.run_id,state:'queued'});
  }
  const base = '/internal/runs/'+patch.run_id+'/';
  if (req.url === base+'resume') return reply(200,{state:'running'});
  if (req.url === base+'patch') return reply(200,patch);
  if (req.url === base+'review') {
    if (body.patch_id !== patch.patch_id) return reply(404,{error:'missing'});
    if (body.base_sha256 !== patch.base_sha256) return reply(409,{error:'stale'});
    promoted = body.decision === 'approve';
    return reply(200,{decision:body.decision,promoted});
  }
  reply(404,{error:'route'});
}).listen(8000,'127.0.0.1');
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=180).strip()


@pytest.fixture(scope="module")
def instance(tmp_path_factory):
    directory = tmp_path_factory.mktemp("cascade-n8n")
    shutil.copytree(WORKFLOWS, directory / "workflows")
    (directory / "patch.json").write_text(json.dumps(CANDIDATE))
    (directory / "server.js").write_text(SERVER)
    credentials = [
        dict(id=id_, name=name, type="httpHeaderAuth", data=dict(name=header, value=value))
        for id_, name, header, value in [
            ("cascadeInbound", "Cascade webhook access", "X-Webhook-Key", "fixture-inbound"),
            ("cascadeHost", "Cascade controller access", "X-Host-Credential", "fixture-host"),
        ]
    ]
    (directory / "credentials.json").write_text(json.dumps(credentials))
    name = "cascade-n8n-" + uuid4().hex
    script = """set -eu
node /fixtures/server.js &
n8n import:credentials --input=/fixtures/credentials.json
n8n import:workflow --separate --input=/fixtures/workflows
for file in /fixtures/workflows/*.json; do
  slug=$(basename "$file" .json)
  n8n publish:workflow --id="$slug"
done
exec n8n start
"""
    docker("run", "-d", "--pull=never", "--name", name, "--add-host", "controller:127.0.0.1",
           "-e", "N8N_DIAGNOSTICS_ENABLED=false", "-e", "N8N_VERSION_NOTIFICATIONS_ENABLED=false",
           "-p", "127.0.0.1::5678", "-v", f"{directory}:/fixtures:ro",
           "--entrypoint", "sh", IMAGE, "-c", script)
    try:
        base = "http://" + docker("port", name, "5678/tcp")
        for _ in range(150):
            try:
                with urlopen(base + "/healthz/readiness", timeout=1):
                    break
            except (URLError, OSError):
                if docker("inspect", "-f", "{{.State.Running}}", name) != "true":
                    pytest.fail(docker("logs", name))
                time.sleep(1)
        else:
            pytest.fail(docker("logs", name))
        yield base, name
    finally:
        docker("rm", "-fv", name)


def post(instance, path, body, webhook=True, owner="fixture-owner"):
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + owner}
    if webhook:
        headers["X-Webhook-Key"] = "fixture-inbound"
    request = Request(instance[0]+"/webhook/"+path, json.dumps(body).encode(), headers)
    try:
        response = urlopen(request, timeout=20)
    except HTTPError as exc:
        response = exc
    with response:
        payload = response.read().decode()
        if response.headers.get_content_type() == "application/json" and payload:
            payload = json.loads(payload)
        return response.status, payload


def calls(instance):
    raw = docker("exec", instance[1], "sh", "-c", "if test -f /tmp/calls; then cat /tmp/calls; fi")
    return [json.loads(line) for line in raw.splitlines()]


def test_start_retry_and_validation(instance):
    body = dict(request_id=REQUEST, workspace_id=WORKSPACE, question="How many pages?")
    previous = calls(instance)
    assert post(instance, "start_run", body, webhook=False)[0] in (401, 403)
    assert post(instance, "start_run", dict(body, question=" "))[0] == 400
    assert post(instance, "start_run", dict(body, request_id=[REQUEST]))[0] == 400
    assert calls(instance) == previous
    expected = (200, {"run_id": RUN, "state": "queued"})
    assert post(instance, "start_run", body) == expected
    assert calls(instance)[len(previous):] == [["/internal/runs", body]] * 2
    assert post(instance, "start_run", body) == expected
    count = len(calls(instance))
    assert post(instance, "start_run", dict(body, question="Changed"))[0] == 409
    assert len(calls(instance)) == count + 1


def test_resume_propose_review(instance):
    assert post(instance, "resume_run", dict(run_id=RUN, request_id=REQUEST)) == (200, {"state":"running"})
    assert calls(instance)[-1] == [f"/internal/runs/{RUN}/resume", {"request_id":REQUEST}]
    assert post(instance, "propose_patch", dict(run_id=RUN, event_id=EVENT)) == (200, CANDIDATE)
    assert calls(instance)[-1] == [f"/internal/runs/{RUN}/patch", {"event_id":EVENT}]
    review = dict(run_id=RUN, patch_id=PATCH, base_sha256=CANDIDATE["base_sha256"], decision="reject")
    count = len(calls(instance))
    assert post(instance, "review_patch", dict(review, decision="yes"))[0] == 400
    assert len(calls(instance)) == count
    assert post(instance, "review_patch", review, owner="fixture-other")[0] == 403
    assert post(instance, "review_patch", dict(review, patch_id=str(uuid4())))[0] == 404
    assert post(instance, "review_patch", dict(review, base_sha256="b"*64))[0] == 409
    assert post(instance, "review_patch", review) == (200, {"decision":"reject","promoted":False})


def test_credential_references():
    paths = sorted(WORKFLOWS.glob("*.json"))
    assert len(paths) == 4
    for path in paths:
        raw = path.read_text()
        workflow = json.loads(raw)
        assert "fixture-" not in raw and "pinData" not in workflow
        for node in workflow["nodes"]:
            for ref in node.get("credentials", {}).values():
                assert set(ref) == {"id", "name"}
            if node["type"].endswith(".httpRequest"):
                assert node["parameters"]["headerParameters"]["parameters"] == [
                    {"name":"Authorization","value":"={{ $json.headers.authorization }}"}
                ]
