"""One bounded worker invocation. Schedule Worker(...).run_next() on the trusted host."""
import base64
import json
from dataclasses import dataclass
from typing import Callable

from deepagents import create_deep_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langsmith import tracing_context
from datetime import UTC, datetime
from hashlib import sha256
from time import time

from cascade_engine import BudgetExhausted, Outcome, SearchScope, advance, reserve_papers, select_next, settle
from contracts.prompt_prefixes import messages, source_element
from contracts.schemas import (CascadeNode, GroundingVerificationResult, IndexedChunk,
                               NanoExtractionResult, ReviewerVerdict, RunIndex, SuperVLTableRow, UltraSynthesisSection)
from .compaction import compact, ledger_matches
from .controller import digest, op


class Unavailable(Exception):
    """Safe public explanation of a failed or uncertain dependency."""


class Deadline(Exception):
    pass


def abstain(reason):
    return UltraSynthesisSection(status="INSUFFICIENT_EVIDENCE", verified_evidence=(),
                                 analytical_synthesis=(), missing=(reason,))


class RoutedChat(BaseChatModel):
    """Deep Agents model boundary. Only schema-validated answers can leave the router."""
    complete: Callable

    @property
    def _llm_type(self):
        return "research-cascade"

    def bind_tools(self, tools, **kwargs):
        # The controller is the sole tool dispatcher. The model emits JSON text only.
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        user = [m.content for m in messages if m.type == "human"]
        output = self.complete(user)
        reply = AIMessage(content=output.model_dump_json())
        return ChatResult(generations=[ChatGeneration(message=reply)])


@dataclass(frozen=True)
class Crop:
    """Trusted host selection from a preserved page, upright normalized coordinates."""
    anchor: str
    figure_id: str
    page_num: int
    bbox: tuple[float, float, float, float]
    png: bytes


class Worker:
    def __init__(self, controller, router, bridge, *, resolve=None, needs_vision=None, crop_for=None, reviewer=None):
        self.host = controller
        self.repo = controller.repository
        self.router = router
        self.bridge = bridge
        self.resolve = resolve or (lambda role: router.models.get(role))
        self.crop_for = crop_for
        self.reviewer = reviewer
        self.needs_vision = needs_vision or (lambda node: False)

    def run_next(self):
        with self.host.connect() as lease:
            lease.autocommit = True
            pending = lease.execute("""SELECT run_id FROM research.runs
                WHERE state IN ('queued','running') ORDER BY created_at""").fetchall()
            for (identifier,) in pending:
                run = str(identifier)
                if lease.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0))",(run,)).fetchone()[0]:
                    if self._work(run):
                        return run
        return None

    def _work(self, run):
        with self.host.sql() as cur:
            cur.execute("SELECT state,question,harness_sha256 FROM runs WHERE run_id=%s FOR UPDATE",(run,))
            state, question, sha = cur.fetchone()
            if state not in ("queued","running"):
                return False
            cur.execute("SELECT record FROM operation_journal WHERE run_id=%s AND operation_id=%s",(run,op(run,"pin")))
            pin = cur.fetchone()[0]
            if digest(pin["strategy"]) != sha:
                raise ValueError("Pinned strategy mismatch")
            if state=="queued":
                pin["deadline"] = time()+600
                cur.execute("UPDATE operation_journal SET record=%s::jsonb WHERE run_id=%s AND operation_id=%s",
                            (json.dumps(pin),run,op(run,"pin")))
                cur.execute("UPDATE runs SET state='running' WHERE run_id=%s",(run,))
                self.host.event(cur,run,"run.state",dict(state="running",reason=pin["mode"]))
        root = CascadeNode(run_id=run,node_id="root",generation=0,kind="problem",
                           question_or_approach=question,conditions="As specified in the question",
                           status="unmined",reason="Queued research question")
        advance(run,None,[root],op(run,"root"),self.repo)
        try:
            while node := select_next(run,self.repo):
                if time() >= pin["deadline"]:
                    raise Deadline()
                if node.status=="expanded":
                    advance(run,node.node_id,[],op(run,node.node_id+"/close"),self.repo)
                else:
                    Task(self,run,node,pin).execute()
        except BudgetExhausted:
            pass  # Planner has atomically published the stop.
        except Deadline:
            with self.host.sql() as cur:
                cur.execute("SELECT state FROM runs WHERE run_id=%s FOR UPDATE",(run,))
                if cur.fetchone()[0]=="running":
                    self.host.event(cur,run,"report.ready",abstain("Attempt deadline expired").model_dump(mode="json"))
                    cur.execute("UPDATE runs SET state='failed' WHERE run_id=%s",(run,))
                    self.host.event(cur,run,"run.state",dict(state="failed",reason="Attempt deadline expired"))
        return True


class Task:
    def __init__(self, worker, run, node, pin):
        self.worker, self.run, self.node, self.pin = worker, run, node, pin
        self.host = worker.host

    def id(self, name):
        return op(self.run,self.node.node_id+"/"+name)

    def checkpoint(self, name, request, invoke, *, persist=None):
        """Reserve before dispatch. Ambiguous calls require reconciliation outside replay."""
        identifier = self.id(name)
        fingerprint = digest(json.dumps(request,sort_keys=True))
        def lock(cur):
            cur.execute("SELECT state FROM runs WHERE run_id=%s FOR UPDATE",(self.run,))
            if cur.fetchone()[0]!="running" or time()>=self.pin["deadline"]:
                raise Deadline()
        with self.host.sql() as cur:
            lock(cur)
            cur.execute("SELECT state,request_sha256,record FROM operation_journal WHERE run_id=%s AND operation_id=%s",(self.run,identifier))
            prior = cur.fetchone()
            if prior:
                if prior[1]!=fingerprint:
                    raise ValueError("Checkpoint request mismatch")
                if prior[0]!="completed":
                    raise Unavailable(prior[2].get("reason","Prior operation has an unknown outcome"))
                return prior[2]["output"]
            cur.execute("INSERT INTO operation_journal VALUES (%s,%s,'reserved',%s,'{}')",(self.run,identifier,fingerprint))
        try:
            result = invoke(identifier)
        except Exception:
            with self.host.sql() as cur:
                lock(cur)
                cur.execute("UPDATE operation_journal SET state='unknown', record=%s::jsonb WHERE run_id=%s AND operation_id=%s",
                            (json.dumps(dict(reason=f"{name.split('/')[0]} call failed; outcome unknown")),self.run,identifier))
            raise Unavailable(f"{name.split('/')[0]} call failed; outcome unknown; this result is incomplete") from None
        with self.host.sql() as cur:
            lock(cur)
            if persist:
                persist(cur,result)
            cur.execute("UPDATE operation_journal SET state='completed',record=%s::jsonb WHERE run_id=%s AND operation_id=%s",
                        (json.dumps(dict(output=result)),self.run,identifier))
        return result

    def bridge(self, tool, args, suffix="", persist=None):
        return self.checkpoint(tool+"/"+suffix,args,
                               lambda identifier:self.worker.bridge.call(self.run,identifier,tool,args),
                               persist=persist)

    def model(self, role, task, schema, suffix):
        route = self.worker.resolve(role)
        if not route:
            raise Unavailable(f"Missing {role} capability")
        chat = messages(role,self.pin["strategy"],task)
        def invoke(identifier):
            def complete(user):
                if len(user) != 2:
                    raise ValueError("Unexpected task messages")
                bounded = messages(role, user[0], user[1])
                return schema.model_validate(self.worker.router.invoke(
                    role,bounded,schema,run_id=self.run,operation_id=identifier))
            with tracing_context(enabled=False):
                agent = create_deep_agent(model=RoutedChat(complete=complete), system_prompt=chat[0]["content"])
                output = agent.invoke({"messages":chat[1:]}, config={"recursion_limit":4})
            return schema.model_validate_json(output["messages"][-1].content).model_dump(mode="json")
        def route_event(cur,result):
            self.host.event(cur,self.run,"route.used",dict(role=role,model_id=route,node_id=self.node.node_id))
        result = self.checkpoint(role+"/"+suffix,chat,invoke,persist=route_event)
        return schema.model_validate(result)

    def collect(self):
        question = self.node.question_or_approach
        hits = self.bridge("search",dict(query=question))["hits"]
        documents, chunks = {}, []
        for i, hit in enumerate(hits[:10]):
            triage = self.model("nano",question+"\n"+source_element("discovery",json.dumps(hit)),
                                NanoExtractionResult,str(i))
            url = hit["url"]
            if str(triage.url)!=url or triage.relevance_score<=0:
                continue
            with self.host.sql() as cur:
                cur.execute("SELECT doc_id FROM documents WHERE run_id=%s AND source_url=%s",(self.run,url))
                known = cur.fetchone()
            reservation = digest(url)
            paper_id = known[0] if known else reservation
            with self.host.sql() as cur:
                cur.execute("SELECT record FROM operation_journal WHERE run_id=%s AND operation_id=%s",(self.run,self.id("reserve/"+reservation)))
                prior=cur.fetchone()
            if not prior:
                reserve_papers(self.run,self.node.node_id,[paper_id],self.id("reserve/"+reservation),self.worker.repo)
            def store_doc(cur,fetched):
                raw=fetched.pop("pdf")
                cur.execute("SELECT lo_from_bytea(0,%s)",(raw,))
                fetched["blob_oid"]=cur.fetchone()[0]
                cur.execute("""INSERT INTO documents VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            (self.run,fetched["doc_id"],url,fetched["sha256"],fetched["artifact_key"]))
                # Resolve the held URL to the immutable paper ID for planner budget accounting.
                cur.execute("""UPDATE operation_journal SET record=jsonb_set(record,'{reserved_doc_ids}',%s::jsonb)
                               WHERE run_id=%s AND operation_id=%s""",
                            (json.dumps([fetched["doc_id"]]),self.run,self.id("reserve/"+reservation)))
            def fetch(identifier):
                bridge = self.worker.bridge
                metadata = bridge.call(self.run,identifier,"fetch",dict(url=url))
                raw = bridge.artifact(self.run,metadata["artifact_key"])
                if len(raw)>20*1024*1024 or sha256(raw).hexdigest()!=metadata["sha256"]:
                    raise ValueError("Invalid source artifact")
                return dict(**metadata, pdf=raw)
            fetched = self.checkpoint("fetch/"+reservation,dict(url=url),fetch,persist=store_doc)
            doc = fetched["doc_id"]
            if doc in documents:
                continue
            def store_chunks(cur,parsed):
                for data in parsed["chunks"]:
                    chunk = IndexedChunk(doc_id=doc,**data)
                    cur.execute("INSERT INTO chunks VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                (self.run,doc,chunk.chunk_id,chunk.page_num,chunk.evidence))
            def parse(identifier):
                bridge = self.worker.bridge
                if doc not in bridge.index(self.run).documents:
                    # A different worker process inherited the journal. Feed the original
                    # bytes back through the bridge in place of another network download.
                    from openshell_bridge.bridge import Bridge
                    def transport(tool,args):
                        if tool=="fetch":
                            with self.host.sql() as cur:
                                cur.execute("SELECT lo_get(%s::oid)",(fetched["blob_oid"],))
                                raw=cur.fetchone()[0]
                            return {"pdf":base64.b64encode(raw).decode("ascii")}
                        if tool=="parse":
                            return bridge.transport(tool,args)
                        raise ValueError("Unexpected replay tool")
                    restored=Bridge(transport=transport)
                    restored.call(self.run,self.id("restore/"+doc),"fetch",{"url":url})
                    return restored.call(self.run,identifier,"parse",{"doc_id":doc})
                return bridge.call(self.run,identifier,"parse",dict(doc_id=doc))
            parsed = self.checkpoint("parse/"+doc,dict(doc_id=doc),parse,persist=store_chunks)
            chunks.extend(IndexedChunk(doc_id=doc,**c) for c in parsed["chunks"])
            documents[doc] = fetched["sha256"]
        # Use the bridge-built index when the current bridge process parsed this run.
        # A recovered process can reconstruct the identical immutable subset from its journal.
        current=self.worker.bridge.index(self.run)
        selected=[current.resolve(f"[{c.doc_id}:{c.chunk_id}]") for c in chunks]
        if all(a==b for a,b in zip(selected,chunks)):
            chunks=selected
        return RunIndex(run_id=self.run,documents=documents,chunks=chunks)

    def read_crop(self,index):
        crop = self.worker.crop_for(self.run,self.node,index) if self.worker.crop_for else None
        chunk = index.resolve(crop.anchor) if crop else None
        if chunk is None or chunk.page_num != crop.page_num:
            raise Unavailable("Missing trusted indexed crop")
        if not crop.png.startswith(b"\x89PNG\r\n\x1a\n") or len(crop.png)>2_000_000:
            raise Unavailable("Invalid crop image")
        coordinates = dict(anchor=crop.anchor,page_num=crop.page_num,bbox=crop.bbox,figure_id=crop.figure_id)
        image = "data:image/png;base64,"+base64.b64encode(crop.png).decode("ascii")
        task=[{"type":"text","text":json.dumps(coordinates)},{"type":"image_url","image_url":{"url":image}}]
        row=self.model("super_vl",task,SuperVLTableRow,"crop")
        if any(getattr(row,key)!=value for key,value in coordinates.items()) or not row.legible:
            raise Unavailable("Unreadable or mismatched indexed cell")
        return row

    def synthesize(self,index,rows):
        anchors = [f"[{d}:{c}]" for d,c in index.chunks]
        if not anchors:
            return abstain("No supporting passages retrieved")
        context = self.node.question_or_approach+"\n"+compact(index,anchors)
        if rows:
            context += "\n" + source_element("indexed_rows", json.dumps(rows))
        for attempt in range(2):
            section = self.model("ultra",context,UltraSynthesisSection,str(attempt))
            passed = []
            for i,claim in enumerate(section.verified_evidence):
                def checked(cur,raw):
                    verdict = GroundingVerificationResult.model_validate(raw)
                    if verdict.claim != claim:
                        raise ValueError("Verification claim mismatch")
                    self.host.event(cur,self.run,"evidence.checked",verdict.model_dump(mode="json"))
                verdict = self.worker.reviewer(self.run,claim,index) if self.worker.reviewer else None
                support = ReviewerVerdict.model_validate(verdict).model_dump(mode="json") if verdict else None
                args=dict(claim=claim.model_dump(mode="json"),rows=rows,support=support)
                if all(self.worker.bridge.index(self.run).resolve(a)==index.resolve(a) for a in claim.anchors):
                    result=self.bridge("verify",args,f"{attempt}/{i}",checked)
                else:
                    # The bridge's volatile index was lost. Run its shared verifier on
                    # the original immutable ledger instead of treating old evidence as missing.
                    from grounding_verifier.verifier import check
                    def verify_saved(_):
                        return check(claim,index,tuple(SuperVLTableRow.model_validate(r) for r in rows),
                                     ReviewerVerdict.model_validate(support) if support else None).model_dump(mode="json")
                    result=self.checkpoint(f"verify/{attempt}/{i}",args,verify_saved,persist=checked)
                if GroundingVerificationResult.model_validate(result).releasable and ledger_matches(claim,index):
                    passed.append(claim)
            proposals = [p for p in section.analytical_synthesis if all(index.resolve(a) for a in p.evidence)]
            if len(passed)==len(section.verified_evidence) and len(proposals)==len(section.analytical_synthesis):
                return section
            context += "\nRepair unsupported claims and citations using the original passages."
        return UltraSynthesisSection(status="INSUFFICIENT_EVIDENCE",verified_evidence=tuple(passed),
                                     analytical_synthesis=tuple(proposals),missing=("Claim support or citations remain unresolved",))

    def execute(self):
        failed = False
        try:
            if self.worker.needs_vision(self.node):
                if not self.worker.resolve("super_vl"):
                    raise Unavailable("Missing vision capability")
            index = self.collect()
            rows = [self.read_crop(index).model_dump(mode="json")] if self.worker.needs_vision(self.node) else []
            section = self.synthesize(index,rows)
        except Unavailable as exc:
            failed = True
            section = abstain(str(exc))
        data = section.model_dump(mode="json")
        self.checkpoint("report",data,lambda _:data,
                        persist=lambda cur,value:self.host.event(cur,self.run,"report.ready",value))
        generation = self.node.generation+1
        if section.status=="supported" and section.analytical_synthesis and generation<=3:
            children = [CascadeNode(run_id=self.run,node_id=digest(p.limitation+p.conditions)[:20],
                        generation=generation,kind="solution" if generation%2 else "problem",
                        question_or_approach=p.proposed_test if generation%2 else p.limitation,
                        conditions=p.conditions,status="unmined",reason="Analytical proposal",
                        anchors=p.evidence) for p in section.analytical_synthesis[:2]]
            advance(self.run,self.node.node_id,children,self.id("expand"),self.worker.repo)
            return
        anchors = tuple(dict.fromkeys(a for c in section.verified_evidence for a in c.anchors))
        scope = SearchScope(terms=(self.node.question_or_approach,),source_set=self.pin["mode"],
                            searched_on=datetime.fromtimestamp(self.pin["deadline"]-600,UTC).date(),
                            coverage="First ten discovery hits, retaining relevant papers",
                            completed=not failed,supporting_passages=len(anchors))
        outcome = Outcome(status="retrieval_failed" if failed else "mature" if anchors else "open_frontier",
                          reason="; ".join(section.missing) or "Verified passage",anchors=anchors,search=scope)
        settle(self.run,self.node.node_id,outcome,self.id("settle"),self.worker.repo)




