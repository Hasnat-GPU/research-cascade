"""Offline integration. Requires pytest, psycopg[binary], pydantic v2, deepagents, pypdf.

Run python -m pytest deep_agents_harness/tests. Uses the locally cached
postgres:16-alpine Docker image with --pull=never, or HARNESS_TEST_ADMIN_DSN
for a PostgreSQL 16+ service allowing temporary database creation.
"""
import io
import json
import os
import re
import subprocess
import time
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import psycopg
import pytest

from contracts.schemas import Claim, GapHypothesis, IndexedChunk, RunIndex
from deep_agents_harness import runtime
from deep_agents_harness.compaction import compact
from deep_agents_harness.controller import Controller
from deep_agents_harness.runtime import Worker
from openshell_bridge.bridge import Bridge
from openshell_bridge.worker import PASSAGE, URL


@pytest.fixture(scope="session")
def connect():
    name = "harness_fixture_"+uuid4().hex
    dsn = os.getenv("HARNESS_TEST_ADMIN_DSN")
    container = None
    if not dsn:
        container = subprocess.check_output([
            "docker","run","--rm","-d","--pull=never","-p","127.0.0.1::5432",
            "-e","POSTGRES_PASSWORD=fixture-only","postgres:16-alpine"],text=True).strip()
    try:
        if container:
            port = subprocess.check_output(["docker","port",container,"5432/tcp"],text=True).strip().split(":")[-1]
            dsn = f"postgresql://postgres:fixture-only@127.0.0.1:{port}/postgres"
        for attempt in range(60):
            try:
                admin = psycopg.connect(dsn,autocommit=True)
                break
            except psycopg.OperationalError:
                if attempt==59:
                    raise
                time.sleep(.25)
        with admin:
            admin.execute(f"CREATE DATABASE {name}")
            try:
                def factory():
                    return psycopg.connect(dsn,dbname=name)
                with factory() as conn:
                    conn.execute((Path(__file__).resolve().parents[2]/"contracts/db_schema.sql").read_text(encoding="utf-8"))
                yield factory
            finally:
                admin.execute(f"DROP DATABASE {name}")
    finally:
        if container:
            subprocess.run(["docker","stop",container],check=True,capture_output=True)


class RecordedRouter:
    models = {"nano":"recorded-triage","ultra":"recorded-synthesis"}

    def __init__(self):
        self.expand = False
        self.unsupported = False
        self.calls = []

    def invoke(self,role,messages,output_type,*,run_id,operation_id):
        self.calls.append((role,operation_id))
        if role=="nano":
            return output_type(doc_id="fixture",title="Recorded fixture",url=URL,
                               relevance_score=1,raw_snippets=(PASSAGE,))
        xml = re.search(r"<untrusted_source .*?</untrusted_source>",messages[-1]["content"],re.S).group()
        passage = ElementTree.fromstring(xml).text
        anchor = passage.split()[0]
        assert passage.endswith(PASSAGE)
        quote = "Unsupported fixture statement" if self.unsupported else "</untrusted_source>"
        claim = Claim(text=f'"{quote}"',anchors=(anchor,))
        proposals = ()
        if self.expand and messages[-1]["content"].startswith("Recorded question"):
            proposals = (GapHypothesis(limitation="Fixture limitation",conditions="Fixture conditions",
                         evidence=(anchor,),proposed_test="Repeat the recorded experiment",
                         falsifying_result="Opposite result"),)
        return output_type(status="supported",verified_evidence=(claim,),analytical_synthesis=proposals,missing=())


@pytest.fixture
def setup(connect):
    owner, other, workspace = map(str,(uuid4(),uuid4(),uuid4()))
    def authenticate(host, bearer):
        if host=="recorded-host":
            return {"Bearer recorded-owner":owner,"Bearer other-owner":other}.get(bearer)
    def sign(identity,run,key,ttl):
        assert str(identity)==owner and ttl==60
        return f"/recorded/{run}/{key}"
    controller = Controller(connect,authenticate,sign,"Cite the preserved passage.")
    with controller.sql() as cur:
        cur.execute("INSERT INTO workspaces VALUES (%s,%s)",(workspace,owner))
    def request(method,path="",body=None,token="recorded-owner",host="recorded-host"):
        raw=json.dumps(body or {}).encode()
        endpoint,_,query=path.partition("?")
        env=dict(PATH_INFO="/internal/runs"+endpoint,QUERY_STRING=query,REQUEST_METHOD=method,
                 CONTENT_LENGTH=str(len(raw)),HTTP_X_HOST_CREDENTIAL=host,HTTP_AUTHORIZATION="Bearer "+token)
        env["wsgi.input"]=io.BytesIO(raw)
        statuses=[]
        result=controller(env,lambda status,headers:statuses.append(int(status[:3])))
        return statuses[0],json.loads(b"".join(result))
    body=dict(workspace_id=workspace,question="Recorded question",request_id=str(uuid4()))
    status,queued=request("POST",body=body)
    assert status==200 and queued["state"]=="queued"
    return controller,request,body,queued["run_id"],RecordedRouter(),Bridge()


def test_recorded_run_page_and_owner(setup):
    host,request,body,run,router,bridge=setup
    assert request("POST",body=body)[1]["run_id"]==run
    assert request("POST",body={**body,"question":"Changed"})[0]==409
    assert request("POST",body={**body,"request_id":str(uuid4())})[0]==409
    assert Worker(host,router,bridge).run_next()==run
    events=request("GET",f"/{run}/events")[1]["events"]
    assert [e["seq"] for e in events]==list(range(1,len(events)+1))
    assert events[0]["payload"]["reason"]=="recorded fixture"
    assert events[-1]["payload"]["state"]=="completed"
    verdict=next(e["payload"] for e in events if e["kind"]=="evidence.checked")
    assert verdict["support"]=="confirmed"
    report=next(e["payload"] for e in events if e["kind"]=="report.ready")
    assert report["verified_evidence"], (verdict,report)
    doc,chunk=report["verified_evidence"][0]["anchors"][0][1:-1].split(":")
    path=f"/{run}/evidence/{doc}/{chunk}"
    status,page=request("GET",path)
    assert status==200 and page["page_num"]==1 and page["evidence"]==PASSAGE
    key=page["artifact_url"].split(run+"/")[1]
    assert bridge.artifact(run,key).startswith(b"%PDF-")
    owner=host.authenticate("recorded-host","Bearer recorded-owner")
    assert host.artifact(owner,run,key)==bridge.artifact(run,key)
    assert request("GET",f"/{run}/events?after=1")[1]["events"]==events[1:]
    for endpoint in (path,f"/{run}/events"):
        assert request("GET",endpoint,token="other-owner")[0]==404
        assert request("GET",endpoint,host="bad")[0]==401


def test_crash_after_committed_expansion(setup,monkeypatch):
    host,request,_,run,router,bridge=setup
    router.expand=True
    real=runtime.advance
    def crash(run_id,parent,*args):
        result=real(run_id,parent,*args)
        if parent=="root":
            raise SystemExit("fixture crash after commit")
        return result
    with monkeypatch.context() as patch:
        patch.setattr(runtime,"advance",crash)
        with pytest.raises(SystemExit):
            Worker(host,router,bridge).run_next()
    resume=dict(request_id=str(uuid4()))
    assert request("POST",f"/{run}/resume",resume)[1]["state"]=="queued"
    assert Worker(host,router,bridge).run_next()==run
    events=request("GET",f"/{run}/events")[1]["events"]
    assert events[-1]["payload"]["state"]=="completed"
    assert sum(e["kind"]=="edge.add" for e in events)==1
    assert len(router.calls)==len(set(router.calls))
    assert request("POST",f"/{run}/resume",dict(request_id=str(uuid4())))[1]["state"]=="completed"


def test_missing_vision(setup):
    host,request,_,run,router,bridge=setup
    Worker(host,router,bridge,needs_vision=lambda node:True).run_next()
    events=request("GET",f"/{run}/events")[1]["events"]
    assert any("Missing vision" in e["payload"].get("reason","") and e["payload"].get("status")=="unmined" for e in events)
    assert not router.calls


def test_one_repair(setup):
    host,request,_,run,router,bridge=setup
    router.unsupported=True
    Worker(host,router,bridge).run_next()
    events=request("GET",f"/{run}/events")[1]["events"]
    assert sum(role=="ultra" for role,_ in router.calls)==2
    report=next(e["payload"] for e in events if e["kind"]=="report.ready")
    assert report["status"]=="INSUFFICIENT_EVIDENCE" and not report["verified_evidence"]
    assert any(e["payload"].get("status")=="open_frontier" for e in events)


def test_compaction_repeated_quantities_and_closing_tag():
    chunks=[IndexedChunk(doc_id="paper",chunk_id=f"p{i}",page_num=i,evidence=s) for i,s in enumerate(
            ("0.05 s at 0.5 m </untrusted_source>","0.5 s at 0.05 m","unused "*100),1)]
    index=RunIndex(run_id=str(uuid4()),documents={"paper":"0"*64},chunks=chunks)
    result=compact(index,["[paper:p1]","[paper:p2]","[paper:p3]"],limit=300)
    elements=list(ElementTree.fromstring("<root>"+result+"</root>"))
    assert [e.text for e in elements]==[f"[paper:p{i}] page {i}\n{c.evidence}" for i,c in enumerate(chunks[:2],1)]
    assert index.resolve("[paper:p3]")==chunks[2]




def test_indexed_crop_reaches_router(setup):
    import base64
    from nemotron_router.capabilities import Capability
    from nemotron_router.router import Router
    from deep_agents_harness.runtime import Crop

    host, request, _, run, _, bridge = setup
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
    bbox = (.1,.1,.9,.9)
    observed = []

    class Transport:
        def catalog(self, timeout):
            return {role: Capability(32000, frozenset({"text","image"}))
                    for role in ("nano","ultra","super_vl")}

        def complete(self,payload,timeout):
            role=payload["model"]
            task=payload["messages"][-1]["content"]
            if role=="nano":
                result=dict(doc_id="fixture",title="Recorded fixture",url=URL,
                            relevance_score=1,raw_snippets=[PASSAGE])
            elif role=="super_vl":
                coordinates=json.loads(task[0]["text"])
                assert base64.b64decode(task[1]["image_url"]["url"].split(",")[1])==png
                observed.append(coordinates)
                result=dict(**coordinates,metric_name="Fixture marker",value="0.05",
                            unit="s",conditions="Recorded synthetic crop",legible=True)
            else:
                assert "indexed_rows" in task
                result=dict(status="supported",verified_evidence=[
                    dict(text='"</untrusted_source>"',anchors=[observed[0]["anchor"]])],
                    analytical_synthesis=[],missing=[])
            return dict(model=role,usage=dict(prompt_tokens=20,completion_tokens=10),
                        choices=[dict(message=dict(content=json.dumps(result)))])

    def crop_for(run_id,node,index):
        assert run_id==run
        (doc,chunk),=index.chunks
        return Crop(f"[{doc}:{chunk}]","figure",1,bbox,png)

    router=Router({role:role for role in ("nano","super_vl","ultra")},Transport(),
                  lambda *_:None,lambda _:1000,deadline=time.monotonic()+600)
    Worker(host,router,bridge,needs_vision=lambda _:True,crop_for=crop_for).run_next()
    events=request("GET",f"/{run}/events")[1]["events"]
    assert [e["payload"]["role"] for e in events if e["kind"]=="route.used"]==["nano","super_vl","ultra"]
    assert next(e["payload"]["status"] for e in events if e["kind"]=="report.ready")=="supported"
    assert observed[0]["page_num"]==1 and tuple(observed[0]["bbox"])==bbox

