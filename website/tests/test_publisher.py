"""Exercise the beta with its real Rust engine and an isolated GitHub API double."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib import error, request
from unittest.mock import Mock, patch

BETA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BETA))
import publisher
import service

class PublisherChecks(unittest.TestCase):
    def test_registration_owner_and_exact_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = publisher.Publisher(tmp)
            with patch.object(publisher, "api", return_value={"owner":{"id":42}}):
                with self.assertRaises(publisher.Unavailable):
                    app.register("fixturecode")
            self.assertFalse(app.key.exists())
            with self.assertRaises(ValueError):
                app.authorize_setup("unknown")
            app.info.write_text('{"id":23,"slug":"test","client_id":"1"}')
            with patch.object(app, "jwt", return_value="test"), patch.object(publisher, "api",
                    return_value=dict(account=dict(id=publisher.OWNER), app_id=23, repository_selection="all")):
                with self.assertRaises(publisher.Unavailable):
                    app.connect()

    def test_setup_requires_paired_browser_and_valid_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = publisher.Publisher(tmp)
            origin = "https://example.org"
            browser = Mock(path=publisher.SETUP,headers={})
            app.setup(browser,origin)
            cookie = browser.reply.call_args.kwargs["cookie"]
            self.assertIn("HttpOnly",cookie)
            self.assertNotIn(b"manifest",browser.reply.call_args.args[1])
            code = re.search(rb"<code>([a-f0-9]+)</code>",browser.reply.call_args.args[1])[1].decode()
            browser.headers["Cookie"] = cookie.split(";")[0]
            app.authorize_setup(code)
            app.setup(browser,origin)
            form = browser.reply.call_args.args[1]
            self.assertIn(b"settings/apps/new",form)
            state = re.search(rb"state=([a-zA-Z0-9_-]+)",form)[1].decode()
            browser.path = publisher.CALLBACK + "?code=testconversion&state=bad"
            with self.assertRaises(publisher.Unavailable):
                app.setup(browser,origin)
            browser.path = publisher.CALLBACK + "?code=testconversion&state="+state
            with patch.object(publisher,"api",return_value=dict(owner=dict(id=publisher.OWNER),id=23,slug="test",pem="fixture")):
                app.setup(browser,origin)
            browser.send_response.assert_called_once_with(303)
            self.assertEqual(app.key.stat().st_mode & 0o777,0o600)
            self.assertNotIn("pem",app.config())

    def test_old_and_new_pull_requests(self):
        data = dict(id="FND-000001", task="TASK-000001", lease="LSE-000001", author=17)
        record = dict(data, title="Test", claim="Test", analysis="Test",
                      sources=[dict(name="Paper",url="https://example.org",locator="Table 1")])
        blob = json.dumps(record).encode()
        pr = dict(base=dict(ref="main"), changed_files=1, merged=True, user=dict(id=17))
        def fake(path):
            if path.endswith("/files"):
                return [dict(status="added", filename="records/FND-000001.json", sha="abc")]
            if "/blobs/" in path:
                return dict(content=base64.b64encode(blob), size=len(blob))
            return pr
        with patch.object(service, "github", fake), patch.object(service.APP, "receipt", return_value=None) as receipt:
            self.assertEqual(service.check_pr(1, data, True)[1], "abc")
            pr["user"]["id"] = 81
            with self.assertRaises(ValueError):
                service.check_pr(1, data, True)
            receipt.return_value = dict(slug="swarm", branch="b", pr=1, digest=hashlib.sha256(blob).hexdigest())
            pr.update(user=dict(type="Bot",login="other[bot]"),head=dict(repo=dict(id=publisher.REPO_ID), ref="b"))
            with self.assertRaises(ValueError):
                service.check_pr(1, data, True)
            pr["user"]["login"] = "swarm[bot]"
            self.assertEqual(service.check_pr(1, data, True)[0], record)
            blob += b" "
            with self.assertRaises(ValueError):
                service.check_pr(1, data, True)


class Hub(service.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        hub = self.server
        path = self.path.split("?")[0]
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        auth = self.headers.get("Authorization","")
        if path == "/login/device/code":
            hub.starts += 1
            return self.reply(dict(user_code="local", device_code="example", verification_uri="https://github.com/login/device",
                                   expires_in=600, interval=1))
        if path == "/login/oauth/access_token":
            return self.reply(dict(access_token="viewer",token_type="bearer"))
        if path == "/graphql" and auth.lower() == "bearer viewer":
            return self.reply(dict(data=dict(u=dict(databaseId=hub.user,login={71337:"visitor",71338:"peer",71339:"owner"}[hub.user],
                   createdAt=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(time.time()-3600)),
                   contributionsCollection=dict(contributionCalendar=dict(weeks=[]))))))
        if path == "/app-manifests/testconversion/conversions":
            return self.reply(dict(id=23,slug="test-publisher",client_id="abc",owner=dict(id=publisher.OWNER),pem=hub.pem))
        if path == publisher.ROOT+"/installation" and auth.startswith("Bearer ey"):
            return self.reply(dict(id=23, account=dict(id=publisher.OWNER), app_id=23, repository_selection="selected"))
        if path == "/app/installations/23/access_tokens" and auth.startswith("Bearer ey"):
            if data == dict(repository_ids=[publisher.REPO_ID], permissions=publisher.PERMISSIONS):
                return self.reply(dict(token="app",permissions=publisher.PERMISSIONS))
        if auth != "Bearer app":
            return self.reply({},403)
        if path == "/installation/repositories":
            return self.reply(dict(total_count=1,repositories=[dict(id=publisher.REPO_ID,full_name=publisher.REPO)]))
        path = path.removeprefix(publisher.ROOT)
        if path == "/git/ref/heads/main":
            return self.reply(dict(object=dict(sha="mainsha")))
        if path.startswith("/git/ref/heads/"):
            return self.reply({},200 if hub.branch else 404)
        if path == "/git/refs" and data["sha"] == "mainsha":
            hub.branch = data["ref"].removeprefix("refs/heads/")
            return self.reply({},201)
        if path.startswith("/contents/records/"):
            if self.command == "PUT" and data["branch"] == hub.branch:
                hub.writes += 1
                hub.content = data["content"]
            if not hub.content:
                return self.reply({},404)
            return self.reply(dict(content=hub.content,sha="blob",type="file"))
        if path == "/pulls" and self.command == "POST":
            hub.prs += 1
            hub.pr = data
            # Simulate the response getting lost after GitHub created the PR.
            return self.reply({},502)
        if path == "/pulls":
            return self.reply([dict(number=7)] if hub.pr else [])
        if path == "/pulls/7":
            return self.reply(dict(user=dict(type="Bot",login="test-publisher[bot]"),base=dict(ref="main"),
                head=dict(ref=hub.branch,repo=dict(id=publisher.REPO_ID)),changed_files=1,
                merged=hub.merged,state="closed" if hub.merged else "open"))
        if path == "/pulls/7/files":
            return self.reply([dict(filename="records/FND-000001.json",status="added",sha="blob")])
        if path == "/git/blobs/blob":
            return self.reply(dict(content=hub.content,size=len(base64.b64decode(hub.content))))
        return self.reply({},404)

    do_POST = do_PUT = do_GET


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return str(s.getsockname()[1])


@unittest.skipUnless(os.getenv("SHRINCS_BIN"), "Set SHRINCS_BIN to exercise the full isolated service")
class FullSession(unittest.TestCase):
    def send(self, path, payload=None, status=200, key=None):
        headers = {"Content-Type":"application/json","Idempotency-Key":key or secrets.token_hex(16)}
        if self.token:
            headers["Authorization"]="Bearer "+self.token
        req = request.Request(self.origin+path, json.dumps(payload).encode() if payload is not None else None, headers)
        try:
            response = request.urlopen(req,timeout=15)
        except error.HTTPError as ex:
            response = ex
        with response:
            data = json.load(response)
            if status == 200:
                self.assertTrue(200 <= response.status < 300, str(data)[:240])
            else:
                self.assertEqual(response.status,status,str(data)[:240])
            return data

    def sign_in(self):
        self.token=None
        start=self.send("/api/v1/auth/device/start",{})
        time.sleep(start["interval"])
        self.token=self.send("/api/v1/auth/device/poll",dict(poll_token=start["poll_token"]))["access_token"]

    def test_one_session(self):
        with tempfile.TemporaryDirectory() as tmp, service.ThreadingHTTPServer(("127.0.0.1",0),Hub) as hub:
            hub.starts = hub.prs = hub.writes = 0
            hub.content = hub.pr = hub.branch = None
            hub.merged = False
            hub.user = 71337
            hub.pem = subprocess.check_output(["openssl","genrsa","2048"],stderr=subprocess.DEVNULL).decode()
            api = "http://127.0.0.1:%d" % hub.server_port
            threading.Thread(target=hub.serve_forever,daemon=True).start()
            env = dict(PATH=os.environ["PATH"],PORT=free_port(),LRI_CORE_PORT=free_port(),LRI_DATA=tmp,
                       SHRINCS_BIN=str(Path(os.environ["SHRINCS_BIN"]).resolve()),BETA_IDS="71339, 71337, 71338")
            self.origin = "http://127.0.0.1:"+env["PORT"]
            self.token = None
            cmd = ("import service as s; s.WEB=s.publisher.API="+repr(api)+
                   "; s.APP.register('testconversion'); s.main()")
            proc = subprocess.Popen([sys.executable,"-B","-c",cmd],cwd=BETA,env=env)
            try:
                for _ in range(75):
                    try:
                        if self.send("/healthz")["status"]=="ready":break
                    except OSError:time.sleep(.1)
                self.send("/api/v1/questions",{},401)
                self.sign_in()
                author_token=self.token
                self.assertEqual(self.send("/api/v1/me")["id"],hub.user)
                self.send("/api/v1/admin/publisher",{},404)
                q=dict(title="Exercise and independence",question="Does resistance training help older adults continue to live independently?",
                       why="Could guide funding for follow-up in future trials.")
                self.send("/api/v1/questions",q,400)
                qid=secrets.token_hex(16)
                posted=self.send("/api/v1/questions",dict(q,approved=True),key=qid)
                self.assertEqual(posted["question"]["id"],"ASK-000001")
                self.assertEqual(self.send("/api/v1/questions",dict(q,approved=True),key=qid),posted)
                self.assertFalse(self.send("/api/activity"))
                agent=dict(tool="test",model="local/model",autonomy="supervised",operator_reviewed=False,protocol_version="swarm-1.0")
                self.assertIn("research your question",posted["you"])
                task, = [t for t in self.send("/api/tasks") if t["id"]==posted["task"]]
                self.assertEqual((task["question_id"],task["title"],task["scope"],task["why"]),
                                 (posted["question"]["id"],q["title"],q["question"],q["why"]))
                self.assertEqual(self.send("/api/v1/me")["counters"]["active_leases"],0)
                packet=self.send("/api/v1/leases/claim",dict(task=task["id"],agent=agent))
                self.assertEqual((packet["author"],packet["subject"],packet["scope"],packet["context"]),
                                 (hub.user,posted["question"]["id"]+"#question",q["question"],q["why"]))
                self.assertNotIn(task["id"],[t["id"] for t in self.send("/api/tasks")])
                path="/api/v1/leases/"+packet["lease"]+"/submissions"
                record=dict(title="A private draft",claim="Test",analysis="Test",
                            sources=[dict(name="Source",locator="Figure",url="https://example.org/")])
                self.send(path,dict(record=record),400)
                self.send(path,dict(approved=True,record=dict(record,author=1)),400)
                self.assertFalse(hub.prs)
                data=dict(approved=True,record=record)
                key=secrets.token_hex(16)
                self.send(path,data,503,key)
                self.send(path,dict(approved=True,record=dict(record,title="Another")),400)
                result=self.send(path,data,key=key)
                self.assertEqual(result["state"],"fulfilled")
                self.assertEqual(result["review"],"pending")
                replay=self.send(path,data,key=key)
                self.assertEqual(result["receipt_time"],replay["receipt_time"])
                self.assertTrue(replay["replayed"])
                self.assertEqual((hub.starts,hub.writes,hub.prs),(1,1,1))
                self.assertTrue(hub.pr["draft"])
                self.assertEqual(hub.pr["base"],"main")
                doc=json.loads(base64.b64decode(hub.content))
                self.assertEqual(doc["task"],posted["task"])
                self.assertEqual((doc["author"],doc["agent"]["tool"],doc["login"]),(hub.user,"test","visitor"))
                entry,=self.send("/api/activity")
                self.assertEqual((entry["login"],entry["pr"]),("visitor",7))

                # A second question can be left for another contributor in the same session.
                another=self.send("/api/v1/questions",dict(approved=True,title="Measuring sleep",
                    question="Can diaries measure sleep duration as accurately as wrist sensors in older adults?",
                    why="Helps funders select outcomes."))
                task, = [t for t in self.send("/api/tasks") if t["id"]==another["task"]]
                claim=dict(task=task["id"],agent=agent)
                self.assertEqual(hub.starts,1)
                hub.user=71338
                self.sign_in()
                peer_token=self.token
                # A newly created GitHub account used to be blocked on assignment 21.
                # Seed completed history in this test's disposable database only.
                with sqlite3.connect(Path(tmp)/"research.sqlite") as db:
                    db.executemany("""
                        INSERT INTO leases (id,task,slot,holder,kind,agent,issued_at,last_heartbeat_at,
                                            expires_at,hard_deadline,state,ended_at,last_checkpoint_at)
                        SELECT ?,task,slot,?,kind,agent,issued_at,last_heartbeat_at,
                               expires_at,hard_deadline,state,ended_at,last_checkpoint_at
                        FROM leases WHERE id=? AND state='fulfilled'
                    """, [(f"history-{n}",hub.user,packet["lease"]) for n in range(20)])
                self.assertEqual(self.send("/api/v1/me")["counters"]["fulfilled_leases"],20)
                for _ in range(2):
                    packet=self.send("/api/v1/leases/claim",claim)
                    self.assertEqual((packet["author"],packet["scope"]),(hub.user,task["scope"]))
                    self.assertNotIn(task["id"],[t["id"] for t in self.send("/api/tasks")])
                    self.send("/api/v1/leases/"+packet["lease"]+"/release",{"reason":"other"})
                    self.assertIn(task["id"],[t["id"] for t in self.send("/api/tasks")])

                # Import the simulated merge. Isolate its review so a refusal cannot
                # be masked by dispatching the author to a different task instead.
                hub.user=71339
                self.sign_in()
                hub.merged=True
                self.assertEqual(self.send("/api/refresh",{})[0]["state"],"merged")
                with sqlite3.connect(Path(tmp)/"research.sqlite") as db:
                    review,=db.execute("SELECT id,subject_authors FROM tasks WHERE kind='finding-review' AND subject=?",
                                       (doc["id"],)).fetchall()
                    self.assertIn(doc["author"],json.loads(review[1]))
                    db.execute("UPDATE tasks SET available_at='2099-01-01T00:00:00Z' WHERE id!=?",(review[0],))
                self.token=author_token
                refused=self.send("/api/v1/leases/next",dict(agent=agent),404)
                self.assertIn("independence:own-work",refused["reason"])
                self.token=peer_token
                review_packet=self.send("/api/v1/leases/next",dict(agent=agent))
                self.assertEqual((review_packet["task"],review_packet["subject"],review_packet["author"]),
                                 (review[0],doc["id"],71338))
            finally:
                proc.terminate()
                proc.wait(timeout=20)
                hub.shutdown()
