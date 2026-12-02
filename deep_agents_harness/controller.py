"""Trusted WSGI controller. Inject verified identity, private URL signer and optimizer.

Authorization: Bearer <user JWT>, X-Host-Credential: <service credential>.
The authenticate callback must validate both and return the verified owner ID.
"""

import hashlib
import json
from contextlib import contextmanager
from http import HTTPStatus
from urllib.parse import parse_qs
from uuid import UUID, uuid4, uuid5

from cascade_engine import PostgresRepository
from contracts.schemas import RSIMutationPatch


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def op(run, name):
    return str(uuid5(UUID(str(run)), name))


class Error(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Controller:
    def __init__(self, connect, authenticate, sign, strategy, *, optimizer=None, mode="recorded fixture"):
        self.connect = connect
        self.repository = PostgresRepository(connect)
        self.authenticate = authenticate
        self.sign = sign
        self.strategy = strategy
        self.optimizer = optimizer
        self.mode = mode

    @contextmanager
    def sql(self):
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute("SET LOCAL search_path = research, pg_catalog")
            yield cur

    @staticmethod
    def event(cur, run, kind, payload):
        cur.execute("""INSERT INTO events(run_id,seq,event_id,kind,payload)
            SELECT %s,coalesce(max(seq),0)+1,%s,%s,%s::jsonb FROM events WHERE run_id=%s""",
                    (run, uuid4(), kind, json.dumps(payload), run))

    def start(self, owner, body):
        workspace, request = (UUID(body[k]) for k in ("workspace_id", "request_id"))
        question = body["question"]
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 16000:
            raise Error(400, "Invalid question")
        with self.sql() as cur:
            cur.execute("SELECT 1 FROM workspaces WHERE workspace_id=%s AND owner_id=%s FOR UPDATE",
                        (workspace, owner))
            if not cur.fetchone():
                raise Error(404, "Workspace unavailable")
            cur.execute("SELECT run_id,state,question FROM runs WHERE workspace_id=%s AND request_id=%s",
                        (workspace, request))
            prior = cur.fetchone()
            if prior:
                if prior[2] != question:
                    raise Error(409, "Request content changed")
                return dict(run_id=str(prior[0]), state=prior[1])
            cur.execute("SELECT 1 FROM runs WHERE workspace_id=%s AND state IN ('queued','running')", (workspace,))
            if cur.fetchone():
                raise Error(409, "Workspace already has active work")
            run = str(uuid4())
            strategy = self.strategy(workspace) if callable(self.strategy) else self.strategy
            sha = digest(strategy)
            cur.execute("INSERT INTO runs(run_id,workspace_id,request_id,question,harness_sha256,state) VALUES (%s,%s,%s,%s,%s,'queued')",
                        (run, workspace, request, question, sha))
            pin = dict(version=1, strategy=strategy, digest=sha, mode=self.mode)
            cur.execute("INSERT INTO operation_journal VALUES (%s,%s,'completed',%s,%s::jsonb)",
                        (run, op(run,"pin"), sha, json.dumps(pin)))
            self.event(cur, run, "run.state", dict(state="queued", reason=self.mode))
            return dict(run_id=run, state="queued")

    def artifact(self, owner, run, key):
        """For the host's authenticated artifact handler after signature/expiry validation."""
        with self.sql() as cur:
            cur.execute("""SELECT lo_get((j.record->'output'->>'blob_oid')::oid) FROM operation_journal j
                        JOIN runs r USING(run_id) JOIN workspaces w USING(workspace_id)
                        WHERE j.run_id=%s AND owner_id=%s AND j.state='completed'
                        AND j.record->'output'->>'artifact_key'=%s""",(run,owner,key))
            row=cur.fetchone()
            if not row or not row[0]:
                raise Error(404,"Artifact unavailable")
            return bytes(row[0])

    def dispatch(self, method, path, owner, body, query=""):
        parts = path.strip("/").split("/")
        if parts == ["internal","runs"] and method == "POST":
            return self.start(owner, body)
        if len(parts) < 4 or parts[:2] != ["internal","runs"]:
            raise Error(404, "Unknown route")
        run = str(UUID(parts[2]))
        action = parts[3:]
        with self.sql() as cur:
            cur.execute("""SELECT r.state FROM runs r JOIN workspaces w USING(workspace_id)
                        WHERE run_id=%s AND owner_id=%s FOR UPDATE OF w,r""", (run,owner))
            row = cur.fetchone()
            if not row:
                raise Error(404, "Run unavailable")
            state, = row
            if method == "GET" and action == ["events"]:
                after = int(parse_qs(query).get("after", ["0"])[0])
                if after < 0:
                    raise Error(400, "Invalid cursor")
                cur.execute("SELECT seq,event_id,occurred_at,kind,payload FROM events WHERE run_id=%s AND seq>%s ORDER BY seq", (run,after))
                return dict(events=[dict(run_id=run,seq=s,event_id=str(e),occurred_at=t.isoformat(),kind=k,payload=p)
                                    for s,e,t,k,p in cur.fetchall()])
            if method == "GET" and len(action)==3 and action[0]=="evidence":
                cur.execute("""SELECT page_num,evidence,artifact_key FROM chunks JOIN documents USING(run_id,doc_id)
                               WHERE run_id=%s AND doc_id=%s AND chunk_id=%s""", (run,*action[1:]))
                evidence = cur.fetchone()
                if not evidence:
                    raise Error(404,"Passage unavailable")
                page, passage, key = evidence
                return dict(page_num=page,evidence=passage,artifact_url=self.sign(owner,run,key,60))
            if method != "POST" or action not in (["resume"],["review"],["patch"]):
                raise Error(404, "Unknown route")
            name = action[0]
            key = {"resume":"request_id","review":"patch_id","patch":"event_id"}[name]
            command = op(run,name+str(UUID(body[key])))
            fingerprint = digest(json.dumps(body,sort_keys=True))
            cur.execute("SELECT request_sha256,record FROM operation_journal WHERE run_id=%s AND operation_id=%s",(run,command))
            prior = cur.fetchone()
            if prior:
                if prior[0]!=fingerprint:
                    raise Error(409,"Command content changed")
                return prior[1]
            if name=="resume":
                if state not in ("queued","completed"):
                    cur.execute("SELECT 1 FROM runs WHERE workspace_id=(SELECT workspace_id FROM runs WHERE run_id=%s) AND run_id<>%s AND state IN ('queued','running')",(run,run))
                    if cur.fetchone():
                        raise Error(409,"Workspace busy")
                    if state=="running":
                        cur.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",(run,))
                        if not cur.fetchone()[0]:
                            raise Error(409,"Worker still active")
                    cur.execute("UPDATE runs SET state='queued' WHERE run_id=%s",(run,))
                    self.event(cur,run,"run.state",dict(state="queued",reason="explicit resume"))
                    state="queued"
                result=dict(run_id=run,state=state)
            else:
                if self.optimizer is None:
                    raise Error(503,"Optimizer unavailable")
                if name=="patch":
                    cur.execute("SELECT 1 FROM events WHERE run_id=%s AND event_id=%s",(run,body[key]))
                    if not cur.fetchone():
                        raise Error(404,"Event unavailable")
                    patch=self.optimizer.propose(run,body[key])
                    if str(patch.run_id)!=run:
                        raise Error(409,"Patch run mismatch")
                    result=patch.model_dump(mode="json")
                    self.event(cur,run,"patch.proposed",result)
                else:
                    cur.execute("SELECT payload FROM events WHERE run_id=%s AND kind='patch.proposed' AND payload->>'patch_id'=%s",(run,body[key]))
                    found=cur.fetchone()
                    if not found:
                        raise Error(404,"Patch unavailable")
                    patch=RSIMutationPatch.model_validate(found[0])
                    if body["decision"] not in ("approve","reject") or body["base_sha256"]!=patch.base_sha256:
                        raise Error(409,"Invalid patch decision or base")
                    disposition = self.optimizer.review(patch,body["decision"],body["base_sha256"])
                    if disposition.get("status") in ("conflict","ineligible"):
                        raise Error(409, "Patch is stale or ineligible")
                    result={k:body[k] for k in ("patch_id","decision","base_sha256")}
                    self.event(cur,run,"patch.reviewed",result)
            cur.execute("INSERT INTO operation_journal VALUES (%s,%s,'completed',%s,%s::jsonb)",(run,command,fingerprint,json.dumps(result)))
            return result

    def __call__(self, env, start_response):
        try:
            owner=self.authenticate(env.get("HTTP_X_HOST_CREDENTIAL") or env.get("HTTP_X_SERVICE_TOKEN",""),env.get("HTTP_AUTHORIZATION",""))
            if not owner:
                raise Error(401,"Authentication required")
            size=int(env.get("CONTENT_LENGTH") or 0)
            if not 0<=size<=100000:
                raise Error(413,"Request too large")
            body=json.loads(env["wsgi.input"].read(size)) if size else {}
            if not isinstance(body,dict):
                raise Error(400,"Expected object")
            result=self.dispatch(env["REQUEST_METHOD"],env["PATH_INFO"],owner,body,env.get("QUERY_STRING",""))
            status=200
        except Error as exc:
            status,result=exc.status,dict(error=str(exc))
        except (ValueError,TypeError,KeyError,AttributeError):
            status,result=400,dict(error="Invalid request")
        except Exception:
            status,result=503,dict(error="Service unavailable")
        start_response(f"{status} {HTTPStatus(status).phrase}",[("Content-Type","application/json"),("Cache-Control","no-store")])
        return [json.dumps(result).encode()]




