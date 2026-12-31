"""Principles 2, 3, 6, 9. Test the owner boundary without touching live accounts."""
import json
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path

from foundation import accounts
from foundation.store import Store
from foundation.test_beta import BetaHarness


class AccountAccess(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.args = ('https://example.test', root / 'primary.db', secrets.token_hex(24))
        self.journal, self.snapshot = root / 'journal.db', root / 'snapshot.db'
        self.owner = dict(member="Elm", app="chatgpt", client="registered")
        with Store(*self.args).tx() as db:
            self.edition = db.head()['edition']
            db.put("client", "registered", dict(client_id="registered"))
            for member in ("Elm", "Ash"):
                db.put("member", member, True)
                db.put("mailbox", member, member.lower()+"@example.test")
                for app in ("chatgpt", "claude", "mcp-sample"):
                    db.put("grant", member+"/"+app, dict(self.owner, member=member, app=app))
                for kind in ("browser", "ticket", "code", "selection", "draft", "visit", "seen"):
                    db.put(kind, member, dict(member=member))
                db.put("ticket", "pending-"+member, dict(client="registered"))
                db.put("challenge", "pending-"+member, dict(member=member))
                db.put("invitation_link", member+"-claim", member)
                db.put("active_link", member, member+"-claim")
            db.put("challenge", "earlier", dict(member=None,destination="elm@example.test"))
            db.put("ticket", "earlier", dict(client="registered"))
        self.host = Store(*self.args, journal=self.journal, maintenance="enable", expected=self.edition)
        shutil.copyfile(self.args[1], self.snapshot)

    def test_owner_only_and_rollback(self):
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with self.host.tx() as db:
                accounts.disconnect(db, self.owner)
                raise RuntimeError("abort")
        with self.host.tx() as db:
            self.assertEqual(len(db.all('grant')), 6)
            self.assertEqual(accounts.disconnect(db, self.owner)["connections_ended"], 3)
        with self.host.tx() as db:
            self.assertEqual(len(db.all('grant')), 3)
            self.assertTrue(all(g['member']=='Ash' for g in db.all("grant").values()))
            for kind in ("browser","code","selection","draft","visit","seen","active_link"):
                self.assertEqual(set(db.all(kind)), {"Ash"})
            self.assertEqual(set(db.all('ticket')), {"pending-Ash","Ash"})
            self.assertEqual(set(db.all('challenge')), {"pending-Ash"})
            self.assertEqual(db.all('invitation_link'), {"Ash-claim":"Ash"})
            self.assertTrue(db.get("client","registered"))
            self.assertEqual(db.get("mailbox","Elm"),"elm@example.test")
            self.assertTrue(db.get("member","Elm"))
            self.assertIsNone(db.get("disabled","Elm"))
        with self.assertRaises(ValueError):
            with self.host.tx() as db:
                accounts.disconnect(db, self.owner)

    def test_restore_does_not_reconnect(self):
        with self.host.tx() as db:
            accounts.disconnect(db, self.owner)
        restored = Store(self.args[0], self.snapshot, self.args[2], journal=self.journal,
                         maintenance="restore", expected=self.edition)
        with restored.tx() as db:
            self.assertTrue(db.get("member","Elm"))
            for kind in ("grant","code","browser","challenge","ticket","selection","invitation_link"):
                self.assertFalse(db.all(kind))




class AccountTools(BetaHarness):
    access_seconds = 3600

    def test_report_and_disconnect_either_app(self):
        for first, second, owner in (("chatgpt", "claude", "Olive"), ("claude", "chatgpt", "Aspen")):
            with self.subTest(first=first):
                self.client.cookies.clear()
                a, ga = self.login(first, owner)
                token = ga["access_token"]
                current = self.ask(token)
                post = self.ask(token, "submit_question", dict(edition=current["edition"],
                                question=f"Which studies used {owner} as a comparator?"))
                self.ask(token, "send_feedback", dict(message="Feedback should stay separate"))
                start = self.ask(token, "disconnect_all_apps")
                self.assertFalse(start["disconnected"])
                self.assertEqual(len(start["apps"]), 1)
                b, gb = self.login(second)
                other = gb["access_token"]
                self.client.cookies.clear()
                outsider = self.login(first, "Other" + owner, existing=a)[1]["access_token"]
                store = Store(self.url, self.dsn, self.material)
                with store.tx() as db:
                    db.put("mailbox",owner,"kevin@example.test")
                    db.put("draft",owner,dict(member=owner,app=first,expires=4000000000,
                                                note=dict(text="Unsent text"), nonce="SecretNonce"))
                    db.put("mailbox","Other"+owner,"other@private.test")
                before = self.client.get("/data.json").content
                report = self.ask(token, "read_swarm", dict(guide="account"))
                self.assertEqual(report["email"], "kev*****@exa*****.test")
                self.assertEqual(report["swarm_name"],owner)
                self.assertIn("your Swarm name so we can follow up", report["limits"])
                self.assertEqual(len(report["pending_reviews"]),1)
                self.assertEqual(report["credited_contributions"],1)
                self.assertEqual(report["sharing_history"]["decisions"][0]["record"],post["id"])
                self.assertEqual(len(report["agreements"]), 2)
                self.assertEqual({x["app"] for x in report["connections"]},{"ChatGPT","Claude"})
                for private in ("kevin@", "example.test", "Unsent text", "SecretNonce",
                                "Feedback should stay separate", "private.test", "Other"+owner,
                                token, other, a, b, start["confirmation"]):
                    self.assertNotIn(private, json.dumps(report))
                unrelated = self.ask(outsider,"read_swarm",dict(guide="account"))
                self.assertEqual(unrelated["swarm_name"],"Other"+owner)
                self.assertEqual(unrelated["credited_contributions"],0)
                self.assertEqual(unrelated["pending_reviews"],[])
                self.assertNotIn(post["id"],json.dumps(unrelated))
                self.ask(token,"read_swarm",dict(guide="account "+owner),error=True)
                answer = dict(confirmation=start["confirmation"])
                for wrong in (outsider, other):
                    self.ask(wrong,"disconnect_all_apps",answer,error=True)
                changed = self.ask(token,"disconnect_all_apps",answer)
                self.assertTrue(changed["connections_changed"])
                self.assertFalse(changed["disconnected"])
                self.assertEqual(len(changed["apps"]),2)
                self.ask(token,"disconnect_all_apps",answer,error=True)
                self.ask(token,"disconnect_all_apps",dict(confirmation="yes"),error=True)
                self.assertEqual(self.ask(other,"read_swarm",dict(guide="account"))["swarm_name"],owner)
                complete = self.ask(token,"disconnect_all_apps",dict(confirmation=changed["confirmation"]))
                self.assertTrue(complete["disconnected"])
                self.assertEqual(complete["connections_ended"],2)
                self.assertNotIn("confirmation",complete)
                for cid, grant in ((a,ga),(b,gb)):
                    self.assertEqual(self.client.post("/mcp",headers={
                        "Authorization":"Bearer "+grant["access_token"]}).status_code,401)
                    self.assertGreaterEqual(self.client.post("/token",data=dict(client_id=cid,
                        grant_type="refresh_token", refresh_token=grant["refresh_token"])).status_code,400)
                self.assertEqual(self.ask(outsider)["your_credit"],"Other"+owner)
                self.assertEqual(self.client.get("/data.json").content,before)
                with store.tx() as db:
                    self.assertEqual(db.get("mailbox",owner),"kevin@example.test")
                    self.assertEqual(db.receipts(owner)[0]["id"],post["id"])
                    self.assertIsNone(db.get("disconnect",owner+"/"+first))

    def test_masking(self):
        for email, masked in (("kevin@example.com","kev*****@exa*****.com"),
                              ("a@b.io","*****@*****.io"), ("ab@ab.xyz","*****@*****.xyz"),
                              ("abc@abc.co.uk","a*****@abc*****.uk"), (None,None)):
            self.assertEqual(accounts.masked_email(email),masked)

    def test_receipt_pages(self):
        token = self.login("claude","Mulberry")[1]["access_token"]
        with Store(self.url,self.dsn,self.material).tx() as db:
            for at in range(1, 26):
                db.put("receipt",f"r{at}",dict(member="Mulberry",app="claude",decision="decline",
                                                at=at,id=f"unpublished-{at}",visible=False))
        page = self.ask(token,"read_swarm",dict(guide="account"))["sharing_history"]
        self.assertEqual(len(page["decisions"]),20)
        self.assertNotIn("unpublished",json.dumps(page))
        last = self.ask(token,"read_swarm",dict(guide=page["next"]))
        self.assertEqual(len(last["decisions"]),5)
        self.assertIsNone(last["next"])
