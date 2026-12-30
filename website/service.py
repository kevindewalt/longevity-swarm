"""Invite-only HTTP surface for SHRINCS. Only the gateway can issue internal events."""
import base64, datetime, hashlib, hmac, html, json, os, re, secrets, signal, shutil
import sqlite3, subprocess, threading, time, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import closing
from http.client import HTTPConnection
import publisher
import records
import landing
import notify
import watch

BASE=Path(__file__).resolve().parent
DATA=Path(os.getenv("LRI_DATA","/var/data/lri"))
ROOT=DATA/"content"
DB=DATA/"research.sqlite"
REPO=publisher.REPO
APP=publisher.Publisher(DATA/"publisher")
WEB="https://github.com"
GH=WEB+"/"+REPO
PORT=int(os.getenv("PORT","8000"))
CORE=int(os.getenv("LRI_CORE_PORT","8189"))
ORIGIN=os.getenv("RENDER_EXTERNAL_URL",f"http://127.0.0.1:{PORT}").rstrip("/")
LANDING_ORIGIN="https://longevityswarm.com"
IDS=",".join(i.strip() for i in os.getenv("BETA_IDS",str(publisher.OWNER)).split(",") if i.strip().isdigit())
LOCK=threading.Lock()
KEY=""

def rows(sql,params=()):
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        return [dict(r) for r in db.execute(sql,params)]

def core(path,body=None,token="",delivery=None,ip="127.0.0.1",idem=None):
    method="GET" if body is None else "POST"
    data=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode() if body is not None else b''
    headers={"Content-Type":"application/json","X-Forwarded-For":ip,"Idempotency-Key":idem or secrets.token_hex(16)}
    if token: headers["Authorization"]=token
    if delivery:
        stamp=str(int(time.time()))
        msg=f"{stamp}.{delivery}.".encode()+data
        headers.update({"X-Shrincs-Timestamp":stamp,"X-Shrincs-Delivery":delivery})
        for k,m in [("",msg),("-v2",f"{method}\n{path}\n".encode()+msg)]:
            headers["X-Shrincs-Signature"+k+"-256"]="sha256="+hmac.new(KEY.encode(),m,hashlib.sha256).hexdigest()
    conn=HTTPConnection("127.0.0.1",CORE,timeout=24)
    try:
        conn.request(method,path,body=data,headers=headers)
        res=conn.getresponse()
        return res.status,json.loads(res.read())
    finally: conn.close()

def event(kind,**kw):
    status,out=core("/internal/events",dict(type=kind,**kw),delivery=secrets.token_hex(16))
    if status//100!=2: raise RuntimeError("internal event rejected "+kind+" "+str(status))
    return out

def github(suffix):
    try:
        access=APP.connect() if APP.info.exists() else None
    except publisher.Unavailable:
        access=None  # Public reads, including reconciliation of pre-migration drafts.
    return publisher.api(publisher.ROOT+suffix,access)

def require(cond,msg):
    if not cond: raise ValueError(msg)

def validate(doc,lease):
    require(isinstance(doc,dict),"Expected a JSON object")
    for key in ("id","lease","task","author"):
        require(doc.get(key)==lease[key],"Mismatch: "+key)
    for key,limit in (("title",180),("claim",1500),("analysis",20000)):
        require(isinstance(doc.get(key),str) and 1<=len(doc[key].strip())<=limit,"Missing or too long: "+key)
    sources=doc.get("sources")
    require(isinstance(sources,list) and 1<=len(sources)<=15,"Provide 1–15 primary sources")
    for s in sources:
        require(isinstance(s,dict) and all(isinstance(s.get(k),str) and 0<len(s[k])<=1200 for k in ("url","name","locator")) and s["url"].startswith("https://") and urllib.parse.urlsplit(s["url"]).hostname,"Each source needs a name, locator and https URL")
    follow=doc.get("follow_ups",[])
    require(isinstance(follow,list) and len(follow)<=2,"At most two follow-ups")
    for f in follow:
        require(isinstance(f,dict) and all(isinstance(f.get(k),str) and 1<=len(f[k])<=lim for k,lim in (("title",120),("question",1000),("why",1000))),"Invalid follow-up")
    if doc["id"].startswith("REV-"):
        require(doc.get("verdict") in ("valid","valid-narrower","invalid","not-reproducible","out-of-scope"),"Missing review verdict")
    return doc

def binding(lid,uid):
    found=rows("""select i.id,l.id lease,l.task,l.holder author,t.subject,l.state,l.agent,l.expires_at,l.hard_deadline from leases l
        join tasks t on t.id=l.task join lease_ids i on i.lease=l.id where l.id=? and l.holder=? and i.preallocated=1""",(lid,uid))
    require(len(found)==1,"Assignment not found for this account")
    return found[0]

def check_pr(n,b,merged=False):
    suffix=f"/pulls/{n}"
    p=github(suffix)
    verified=APP.receipt(b["lease"])
    if verified:
        require(verified.get("pr")==n and p["user"]["type"]=="Bot" and
                p["user"]["login"]==verified["slug"]+"[bot]" and
                p["head"]["repo"]["id"]==publisher.REPO_ID and p["head"]["ref"]==verified["branch"],
                "Check publisher and source branch")
    else:
        # Pre-migration pull requests are still reconciled under their original authors.
        require(p["user"]["id"]==b["author"],"Check PR author")
    require(p["base"]["ref"]=="main" and p["changed_files"]==1,"Check PR base and file count")
    require(p["merged"] if merged else p["state"]=="open","Unexpected PR state")
    file=github(suffix+"/files")[0]
    require(file["filename"]=="records/"+b["id"]+".json" and file["status"]=="added","Expected one new records/<ID>.json file")
    blob=github("/git/blobs/"+file["sha"])
    require(blob["size"]<=60000,"Contribution exceeds 60 KB")
    content=base64.b64decode(blob["content"])
    if verified:
        require(hashlib.sha256(content).hexdigest()==verified["digest"],"File differs from approved draft")
    return validate(json.loads(content),b),file["sha"]

def approved_record(body,b,login):
    require(body.get("approved") is True and set(body)=={"approved","record"},"Review and approve the draft first")
    doc=body["record"]
    allowed={"title","analysis","claim","sources","follow_ups"}
    if b["id"].startswith("REV-"): allowed.add("verdict")
    require(isinstance(doc,dict) and set(doc)<=allowed,"Send research fields only. Identity comes from sign-in.")
    for field,keys,limit in [("sources",{"name","url","locator"},15),("follow_ups",{"title","question","why"},2)]:
        items=doc.get(field,[])
        require(isinstance(items,list) and len(items)<=limit and
                all(isinstance(o,dict) and set(o)==keys for o in items),"Invalid "+field)
    agent=json.loads(b["agent"])
    record={k:b[k] for k in ("id","lease","task","author")}
    record.update(doc,login=login,agent={k:agent[k] for k in ("tool","model","autonomy","protocol_version")},
                  operator_reviewed=True)
    validate(record,b)
    raw=(json.dumps(record,sort_keys=True,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode()
    require(len(raw)<=60000,"Contribution exceeds 60 KB")
    return raw

def submit(body,b,user,token,ip,idem):
    raw=approved_record(body,b,user["login"])
    prior=APP.receipt(b["lease"])
    if prior:
        require(prior["digest"]==hashlib.sha256(raw).hexdigest(),"A different draft is already recorded")
        existing=rows("select pr,receipt_time,claim_hash,prs.state as review from submissions join prs using(pr) where submissions.lease=?",(b["lease"],))
        if existing and existing[0]["pr"]==prior.get("pr"):
            return 200,dict(existing[0],record=b["id"],lease=b["lease"],state=b["state"],
                            review="pending" if existing[0]["review"]=="open" else existing[0]["review"],
                            pull_request=GH+"/pull/"+str(existing[0]["pr"]),replayed=True)
    require(b["state"]=="active","Assignment is no longer active. Check activity for a receipt.")
    deadline=min(b["expires_at"],b["hard_deadline"])
    require(datetime.datetime.fromisoformat(deadline.replace("Z","+00:00")).timestamp()>time.time()+30,
            "Too close to expiry. Check the reservation before publishing.")
    verified=APP.publish(b,raw,user["login"])
    n=verified["pr"]
    try:
        doc,sha=check_pr(n,b)
        # The engine tracks the verified contributor as author. Only the app posts on GitHub.
        if not rows("select pr from prs where pr=? and lease=?",(n,b["lease"])):
            event("pr.opened",pr=n,author=b["author"],lease=b["lease"])
        link=dict(pr=n,closing=True,claim=doc["claim"],evidence=json.dumps(doc["sources"]))
        if b["id"].startswith("FND-"):link["finding_id"]=b["id"]
        status,res=core("/api/v1/leases/"+b["lease"]+"/submissions",link,token,ip=ip,idem=idem)
        if status//100==2:
            res.update(record=b["id"],pull_request=GH+"/pull/"+str(n),blob=sha,review="pending")
            return status,res
    except Exception as ex:
        print("Receipt deferred",b["lease"],n,type(ex).__name__)
    return 502,dict(error="Public draft exists. Check activity before replaying the same approved request.",
                    pull_request=GH+"/pull/"+str(n),record=b["id"])

def merge(n,b):
    doc,sha=check_pr(n,b,True)
    current=github("/contents/records/"+b["id"]+".json?ref=main")
    require(current["sha"]==sha and current["type"]=="file","Merged file differs from reviewed contribution")
    ident=b["id"]
    is_review=ident.startswith("REV-")
    path=ROOT/"findings"/b["subject"]/"reviews"/(ident+".md") if is_review else ROOT/"findings"/ident/"finding.md"
    date=datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    agent=json.loads(b["agent"])
    if APP.receipt(b["lease"]): agent["operator_reviewed"]=True
    meta=dict(type="review" if is_review else "finding",id=ident,task=b["task"],lease=b["lease"],
        authors=[b["author"]],agent=agent,created=date,updated=date,targets=[],
        title=doc["title"],claim=doc["claim"],sources=doc["sources"],
        follow_ups=[dict(title=f["title"],question=f["question"],why=f["why"],targets=[]) for f in doc.get("follow_ups",[])])
    if is_review:meta.update(subject=b["subject"],review_round=1,verdict=doc["verdict"])
    else:meta["finding_type"]="scientific-evidence"
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text("---\n"+json.dumps(meta,ensure_ascii=False)+"\n---\n"+doc["analysis"]+"\n")
    tmp.replace(path)
    event("push",ref="refs/heads/main")
    event("pr.merged",pr=n,author=b["author"],lease=b["lease"])

def sync():
    # Manual review happens on GitHub. Import only PRs previously linked by their authenticated author.
    for p in rows("select s.pr,s.lease,l.holder from submissions s join prs p using(pr) join leases l on l.id=s.lease where p.state='open'"):
        try:
            details=github("/pulls/"+str(p["pr"]))
            if details["state"]!="closed": continue
            with LOCK:
                b=binding(p["lease"],p["holder"])
                if details["merged"]: merge(p["pr"],b)
                else:event("pr.closed",pr=p["pr"],author=b["author"],lease=b["lease"])
        except Exception as ex: print("sync deferred",p["pr"],type(ex).__name__,str(ex)[:110])

def backup():
    day=time.strftime("%Y%m%d",time.gmtime())
    dest=DATA/("backup-"+day+".sqlite")
    if dest.exists():return
    tmp=dest.with_suffix(".partial")
    with closing(sqlite3.connect(DB)) as db,closing(sqlite3.connect(tmp)) as out:db.backup(out)
    tmp.replace(dest)
    for old in sorted(DATA.glob("backup-*.sqlite"))[:-7]:old.unlink()

def maintain():
    while True:
        try:backup();sync()
        except Exception as ex:print("Maintenance deferred",type(ex).__name__)
        time.sleep(300)

def activity():
    return rows("""select s.pr,l.task,i.id,p.state,s.receipt_time,people.login,t.title
        from submissions s join prs p using(pr) join leases l on l.id=s.lease
        join people on people.id=l.holder left join tasks t on t.id=l.task
        join lease_ids i on i.lease=l.id and i.preallocated=1 order by s.receipt_time desc limit 100""")

def queue():
    # Public preview of single-answer work. The engine still checks individual
    # eligibility and concurrent changes atomically when the visitor claims.
    tasks=rows("""select t.id,t.kind,t.title,t.scope,1 slots,0 active,
        q.id question_id,q.body,q.why
        from tasks t left join implementer_entries q
          on q.kind='question' and q.round_task=t.id and t.subject=q.id||'#question'
        where t.base_state='open' and t.kind='lead-research' and t.id like 'TASK-%'
          and t.slots>0 and datetime(t.available_at)<=datetime('now')
          and (t.synthetic=0 or (q.id is not null and q.body!=''))
          and not exists (select 1 from leases l where l.task=t.id and l.state='active')
          and not exists (select 1 from lease_reservations r where r.task=t.id
              and r.state='pending' and datetime(r.expires_at)>datetime('now'))
          and not exists (select 1 from leases l join prs p on p.lease=l.id
              where l.task=t.id and p.state in ('open','merged'))
        order by t.id""")
    for task in tasks:
        body=task.pop("body")
        if body:
            title,_,question=body.partition("\n\n")
            task.update(title=title,scope=question or body)
    return tasks

class SiteServer(ThreadingHTTPServer):
    # Two browsers loading pages together can exceed the default backlog of five.
    request_queue_size = 64

class Gateway(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def end_headers(self):
        # Render terminates TLS and redirects HTTP before requests reach us.
        host = getattr(self, "headers", {}).get("Host", "").lower().removesuffix(":443")
        if "https://" + host == LANDING_ORIGIN:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        super().end_headers()

    def reply(self,status,payload,mime="application/json",setup=False,cookie=None):
        if not isinstance(payload,bytes):payload=json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        if cookie:self.send_header("Set-Cookie",cookie)
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"+(" https://github.com" if setup else ""))
        self.end_headers()
        if self.command!="HEAD":self.wfile.write(payload)
    def do_HEAD(self): self.do_GET()
    def do_GET(self):
        path=self.path.split("?")[0]
        if path in (publisher.SETUP,publisher.CALLBACK) and self.command=="GET" and ORIGIN.startswith("https://"):
            try:return APP.setup(self,ORIGIN)
            except publisher.Unavailable as ex:return self.reply(403,{"error":str(ex)})
            except Exception:return self.reply(502,{"error":"Check publisher registration"})
        if path == "/version":
            from source_release import report
            return self.reply(200, report("website"))
        if path=="/healthz":
            return self.reply(200 if proc.poll() is None else 503,{"status":"ready" if proc.poll() is None else "down"})
        if path=="/api/activity":return self.reply(200,activity())
        if path=="/api/tasks":return self.reply(200,queue())
        if path=="/api/v1/me":return self.proxy(path,None)
        # Bookmarks from the assignment board resolve to the nearest reader destination.
        old = path.rstrip("/").removesuffix("/index.html").removesuffix(".html")
        destination = {
            "/start": "https://mcp.longevityswarm.com/start",
            "/swarm-protocol.txt": "https://mcp.longevityswarm.com/swarm-protocol.txt",
            "/swarm-v1.zip": "https://mcp.longevityswarm.com/swarm-v1.zip",
            "/credits-v1.json": "https://mcp.longevityswarm.com/credits-v1.json",
            "/data.json": "https://mcp.longevityswarm.com/data.json",
            "/terms": "https://mcp.longevityswarm.com/terms",
            "/how-it-works.txt": "https://mcp.longevityswarm.com/how-it-works.txt",
            "/join": "https://mcp.longevityswarm.com/welcome", "/projects": "/research", "/tasks": "/research#community",
            "/activity": "/research#community", "/hearing": "/research#community",
            "/funding": "/research", "/compare": "/research",
        }.get(old)
        if destination:
            self.send_response(302)
            self.send_header("Location",destination)
            self.send_header("Content-Length","0")
            self.end_headers()
            return
        if path.rstrip("/") == "/research.json":return self.reply(200,records.research(records.load()))
        if path=="/":path="/index.html"
        if path in ("/media", "/media/"):path="/media.html"
        if path in ("/security", "/security/"):path="/security.html"
        if path.rstrip("/")=="/participate":path="/participate.html"
        topic_id = path.rstrip("/").removeprefix("/research/")
        if path.rstrip("/") == "/research":path="/research.html"
        if path == "/question.html":return self.reply(404,{})
        if path.startswith("/research/") and "/" not in topic_id:path="/question.html"
        if path in ("/about","/about/"):path="/guiding-principles.html"
        if path.rstrip("/") in ("/how-it-works","/guiding-principles"):path=path.rstrip("/")+".html"
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]+",path) or ".." in path or "//" in path:return self.reply(404,{})
        file=BASE/"www"/path[1:]
        if not file.is_file():return self.reply(404,{"error":"not found"})
        if path in ("/contributions.js", "/protocol.txt"):
            mime="text/javascript" if path.endswith(".js") else "text/plain"
            return self.reply(200, file.read_bytes().replace(b"example-org/research-pilot", REPO.encode()), mime+"; charset=utf-8")
        if file.suffix==".html":
            page=file.read_bytes()
            for part in ("header","footer","prompt","starter"):
                mark=f"<!--{part}-->".encode()
                if mark in page:
                    page=page.replace(mark,(BASE/"www"/(part+".inc")).read_bytes())
            if path == "/research.html":
                page = page.replace(b"<!--questions-->",records.index(records.load()).encode())
            if path == "/question.html":
                notes = records.load()
                root = records.BOOKMARKS.get(topic_id,topic_id)
                if root not in records.roots(notes):return self.reply(404,{})
                for name,value in records.detail(notes,root).items():
                    page=page.replace(f"<!--{name}-->".encode(),value.encode())
            return self.reply(200,page,"text/html; charset=utf-8")
        if file.suffix==".ico":return self.reply(200,file.read_bytes(),"image/x-icon")
        if file.suffix==".zip":return self.reply(200,file.read_bytes(),"application/zip")
        if file.suffix==".pdf":return self.reply(200,file.read_bytes(),"application/pdf")
        if file.suffix==".m3u8":return self.reply(200,file.read_bytes(),"application/vnd.apple.mpegurl")
        if file.suffix==".ts":return self.reply(200,file.read_bytes(),"video/mp2t")
        if file.suffix==".webp":return self.reply(200,file.read_bytes(),"image/webp")
        if file.suffix==".wav":return self.reply(200,file.read_bytes(),"audio/wav")
        if file.suffix==".mp4":return landing.film(self,file)
        if file.suffix==".jpg":return self.reply(200,file.read_bytes(),"image/jpeg")
        if file.suffix==".png":return self.reply(200,file.read_bytes(),"image/png")
        mime={".vtt":"text/vtt",".json":"application/json",".svg":"image/svg+xml",".js":"text/javascript",".html":"text/html",".css":"text/css",".woff":"font/woff",".woff2":"font/woff2",".txt":"text/plain"}
        return self.reply(200,file.read_bytes(),mime.get(file.suffix,"text/plain")+("; charset=utf-8" if not file.suffix.startswith(".woff") else ""))
    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length",0))
            require(0<n<=64000 and self.headers.get_content_type()=="application/json","Send JSON with Content-Length")
            if self.path == "/api/early-access":
                # Render keeps RENDER_EXTERNAL_URL on the original service hostname.
                if n > 1024 or self.headers.get("Origin") not in (ORIGIN, LANDING_ORIGIN):
                    return self.reply(400, {"ok":False})
                ip=self.headers.get("X-Forwarded-For",self.client_address[0]).split(",")[-1].strip()
                try:
                    body=json.loads(self.rfile.read(n))
                    if not isinstance(body,dict):return self.reply(400,{"ok":False})
                    return self.reply(*landing.submit(DATA,body,ip))
                except (ValueError,RecursionError):
                    return self.reply(400,{"ok":False})
                except (sqlite3.Error,OSError):
                    return self.reply(503,{"ok":False})
            require(self.headers.get("Origin",ORIGIN)==ORIGIN,"Unexpected origin")
            body=json.loads(self.rfile.read(n))
            require(isinstance(body,dict),"Expected object")
            return self.proxy(self.path,body)
        except publisher.Unavailable as ex:
            return self.reply(503,{"error":str(ex),"next":"Keep the draft and check activity before retrying."})
        except (ValueError,KeyError,TypeError,IndexError) as e:return self.reply(400,{"error":str(e)[:180]})
        except Exception as e:
            print("Request failed",type(e).__name__)
            return self.reply(502,{"error":"Service unavailable. Check activity before retrying."})
    def proxy(self,path,body):
        ip=self.headers.get("X-Forwarded-For",self.client_address[0]).split(",")[-1].strip()
        token=self.headers.get("Authorization","")
        idem=self.headers.get("Idempotency-Key")
        if path in ["/api/v1/auth/device/start","/api/v1/auth/device/poll"] and body is not None:
            return self.reply(*core(path,body,ip=ip))
        if not re.fullmatch(r"Bearer shr_at_[\w-]+",token):return self.reply(401,{"error":"Use the Swarm device sign-in in /protocol.txt"})
        code,user=core("/api/v1/me",token=token,ip=ip)
        if code!=200:return self.reply(code,user)
        if str(user["id"]) not in IDS.split(","):return self.reply(403,{"error":"Invite required"})
        if path=="/api/v1/me" and body is None:return self.reply(code,user)
        if path=="/api/v1/admin/publisher" and user["id"]==publisher.OWNER:
            if APP.info.exists():
                APP.connect()
                return self.reply(200,{"publisher":"ready","repository":REPO,"app":APP.config()["slug"]})
            APP.authorize_setup(body["code"])
            return self.reply(200,{"publisher":"browser confirmed"})
        if path=="/api/refresh" and user["id"]==publisher.OWNER:
            sync()
            return self.reply(200,activity())
        match=re.fullmatch('/api/v1/leases/(LSE-[0-9]+)/submissions',path)
        if match:
            require(idem and re.fullmatch(r"[A-Za-z0-9_-]{8,128}",idem),"Supply an Idempotency-Key")
            with LOCK: result=submit(body,binding(match[1],user["id"]),user,token,ip,idem)
            return self.reply(*result)
        if not re.fullmatch('/api/v1/(questions|leases/(next|claim|LSE-[0-9]+/(release|heartbeat)))',path):
            return self.reply(404,{})
        if path.endswith("/release"):
            with LOCK:
                return self.reply(*core(path,body,token,ip=ip,idem=idem))
        if path.endswith(('/next','/claim')):
            APP.connect()  # Do not reserve work while the publisher is unavailable.
            body={k:body[k] for k in ('agent','task') if k in body}
        if path.endswith('/questions'):
            require(body.get("approved") is True,"Review and approve the question first")
            body={k:body[k] for k in ('title','why','question') if k in body}
        code,out=core(path,body,token,ip=ip,idem=idem)
        if code//100==2 and path.endswith(('/next','/claim')):
            # Only expose the science protocol, not upstream project-specific guidance.
            task=out['task']
            out=dict(lease=out['lease']['id'],id=out['reserved_ids'][0],author=user['id'],
                task=task['id'],kind=task['kind'],title=task['title'],scope=task['scope'],
                subject=task.get('subject'),context=out.get('subject',{}).get('follow_up') or out.get('subject',{}).get('question'),
                expires=out['lease']['expires_at'],protocol=ORIGIN+'/protocol.txt')
            if (task.get("subject") or "").endswith("#question"):
                entries=rows("select body,why from implementer_entries where kind='question' and round_task=?", (task["id"],))
                if entries:
                    title,_,question=entries[0]["body"].partition("\n\n")
                    out.update(title=title,scope=question,context=entries[0]["why"])
        self.reply(code,out)

def main():
    global proc,KEY
    os.umask(0o077)
    DATA.mkdir(exist_ok=True,parents=True)
    shutil.copytree(BASE/"seed",ROOT,dirs_exist_ok=True)
    project=ROOT/"config"/"project.json"
    project.write_text(json.dumps(dict(json.loads(project.read_text()),contentRepo=REPO)))
    keyfile=DATA/"keys.json"
    if not keyfile.exists():
        tmp=keyfile.with_suffix(".tmp")
        tmp.write_text(json.dumps({k:secrets.token_hex(32) for k in ("INTERNAL_HMAC_KEY","ADDRESS_HASH_KEY","BOT_REQUEST_KEY")}))
        tmp.replace(keyfile)
    keys=json.loads(keyfile.read_text())
    KEY=keys["INTERNAL_HMAC_KEY"]
    # Device flow needs the public client ID only. Browser callback routes are not routed.
    env=dict(keys,PATH=os.environ["PATH"],HOST="127.0.0.1",API_PORT=str(CORE),BETA_IDS=IDS,DB_PATH=str(DB),CONTENT_ROOT=str(ROOT),
        CONTENT_SYNC="0",ALLOW_REAL_CLIENTS="1",SITE_ORIGIN=ORIGIN,API_BASE=ORIGIN+"/api/v1",CONTENT_REPO=REPO,
        GITHUB_WEB_BASE=WEB,GITHUB_API_BASE=publisher.API,
        GITHUB_CLIENT_ID=publisher.CLIENT,GITHUB_CLIENT_SECRET="device-only",ISSUE_FILER="0",
        READ_WORKERS="0",RAYON_NUM_THREADS="2",TOKIO_WORKER_THREADS="2")
    proc=subprocess.Popen([os.getenv("SHRINCS_BIN","/app/shrincs-api")],env=env)
    def stop(*args):raise SystemExit
    signal.signal(signal.SIGTERM,stop)
    try:
        for _ in range(100):
            if proc.poll()!=None:raise SystemExit("Rust API exited")
            try:
                if core("/api/v1/status")[0]==200:break
            except OSError:pass
            time.sleep(.15)
        else:raise SystemExit("Startup timed out")
        print("LRI online",ORIGIN,len(queue()),"open tasks")
        threading.Thread(target=maintain,daemon=True).start()
        threading.Thread(target=watch.worker, args=(DATA,), daemon=True).start()
        if landing.confirmations_enabled():
            threading.Thread(target=notify.worker, args=(DATA,), daemon=True).start()
        SiteServer(("0.0.0.0" if os.getenv("RENDER") else "127.0.0.1",PORT),Gateway).serve_forever()
    finally:
        proc.terminate()
        proc.wait(timeout=15)
if __name__=="__main__":main()
