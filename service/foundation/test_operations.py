"""Operational checks. Private fixtures only."""
from pathlib import Path
from types import SimpleNamespace
import secrets
import tempfile
import unittest

from foundation import knowledge as kb
from foundation.store import Store
from foundation.seed import PAPER, BOOK
from swarm.commons import key


class Parallel(unittest.TestCase):
    # Principles 3, 4, 5, 6 and 8. Do not bypass a dispute or invalidate unrelated work.
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store("https://example.test", Path(folder.name)/'db', secrets.token_hex(24))
        self.a = dict(member='One', app='claude', client='a')
        self.b = dict(member='Two', app='chatgpt', client='b')
        with self.store.tx() as db:
            from foundation.participation import accept
            for actor in (self.a,self.b):
                actor["terms"] = accept(db,actor["member"],actor["app"],"connect")
            self.base = kb.read(db, self.a)['edition']
            self.other = kb.read(db, self.b)["edition"]
            notes = db.all('note')
            self.p = next(i for i,n in notes.items() if n.get('source') == PAPER)
            self.x, self.y = [i for i,n in notes.items() if n.get('source') == BOOK]

    def args(self, target, relation='uses'):
        return (self.base,'Independent note',[SimpleNamespace(id=target,relation=relation)],target,'Test','None')

    def test_direct(self):
        with self.store.tx() as db:
            left = kb.submit(db,self.a,*self.args(self.p))
            right = kb.submit(db,self.b,self.other,*self.args(self.x)[1:])
            self.assertNotEqual(left['receipt']['edition'],right['receipt']['edition'])
            self.assertEqual(kb.submit(db,self.b,self.other,*self.args(self.x)[1:]),right)
            self.assertEqual(len(db.all('receipt')), 2)

    def test_legacy_question_retry_and_no_draft(self):
        from unittest.mock import patch
        with self.store.tx() as db:
            with patch.object(kb, "compact", lambda _, n: n):
                original = kb.submit_question(db, self.a, self.base, "An older question?", "Not provided")
            again = kb.submit_question(db, self.a, self.base, "An older question?", "Not provided")
            self.assertEqual(again["id"], original["id"])
            self.assertEqual(len(db.all("receipt")), 1)
            kb.read(db, self.a)
            self.assertFalse(hasattr(kb, "request_review"))
            self.assertFalse(db.all("draft"))

    def test_same_source_and_new_parent(self):
        with self.store.tx() as db:
            result = kb.submit(db,self.b,self.other,*self.args(self.y,'corrects')[1:])
            for i in (self.x,self.y,result['id']):
                with self.assertRaisesRegex(ValueError,'new edition'):
                    kb.submit(db,self.a,*self.args(i))

    def test_no_shortcuts(self):
        with self.store.tx() as db:
            self.assertFalse(db.all("visit"))
            visit = db.head()["edition"]
            kb.submit(db,self.b,self.other,*self.args(self.x)[1:])
            for invalid in (dict(self.a,app='chatgpt'),dict(self.a,member='Other')):
                with self.assertRaises(ValueError):
                    kb.submit(db,invalid,*self.args(self.p))
            with self.assertRaises(ValueError):
                kb.save_visit(db,self.a,visit)
            db.put('seen','One/claude',dict(self.a,edition=self.base))
            with self.assertRaises(ValueError):
                kb.submit(db,self.a,*self.args(self.p))


    def test_context_change_without_new_note(self):
        with self.store.tx() as db:
            db.put('context',self.p,{'caution':'New caveat'})
            with self.assertRaises(ValueError):
                kb.submit(db,self.a,*self.args(self.p))
            self.base = kb.read(db,self.a)["edition"]
            kb.submit(db,self.a,*self.args(self.p))

    def test_new_correction_to_prior_reply(self):
        with self.store.tx() as db:
            prior=dict(text="Second source",by="Reader",links={self.p:"uses"},
                       source="https://example.test/second",where="Page 1",ties="None")
            db.put('note',key(prior),prior)
            ed=kb.read(db,self.a)['edition']
            other = kb.read(db,self.b)["edition"]
            kb.submit(db,self.b,other,*self.args(key(prior),'challenges')[1:])
            with self.assertRaises(ValueError):
                kb.submit(db,self.a,ed,*self.args(self.p)[1:])

    def test_daily_rotation(self):
        from foundation import daily, search
        with self.store.tx() as db:
            for i in range(12):
                q = dict(question=f"Research question {i}?")
                db.put("note", key(q), q)
            search.apply_context(db, {key(q): dict(archive=True)})
            first = daily.selection(db, "One", 1)
            self.assertEqual(len(first), 5)
            self.assertEqual(first, daily.selection(db, "One", 1))
            self.assertFalse(first.keys() & daily.selection(db, "One", 2).keys())
            self.assertTrue(all("question" in n for n in first.values()))
            for day in range(10):
                self.assertNotIn(key(q), daily.selection(db, "One", day))
            self.assertFalse(db.all("receipt"))

    def test_registration_pressure(self):
        # Principles 2, 3, 6. Protect a shared grant and a sign-in in progress.
        from foundation.auth import registration_room, retire_unused, RETAIN_CLIENTS, MAX_PENDING
        with self.store.tx() as db:
            persistent = RETAIN_CLIENTS + 1
            for i in range(persistent):
                db.put("client",str(i),{})
            db.put("grant","One/claude",dict(client="0"))
            db.put("ticket","pending",dict(client="1"))
            db.put("code","active",dict(client="2"))
            self.assertTrue(registration_room(db))
            self.assertEqual(len(db.all('client')),persistent)
            retire_unused(db)
            self.assertEqual(set(db.all('client')), set(map(str,range(persistent)))-{'3'})
            # Installed clients never consume pending registration capacity.
            for i in range(450):
                db.put("client", "installed-" + str(i), {})
            self.assertTrue(registration_room(db))
            for i in range(MAX_PENDING):
                db.put("client",str(i+persistent),{},4000000000)
            self.assertFalse(registration_room(db))


class Recovery(unittest.TestCase):
    # Principles 3, 4, 5, 6, 8. Fail closed on an uncertain commit. No old grant reuse.
    def setUp(self):
        import shutil
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.log = self.folder/'side.db'
        self.args = ('https://example.test',self.folder/'primary.db',secrets.token_hex(24))
        with Store(*self.args).tx() as db:
            self.ed = db.head()['edition']
            self.target = next(iter(db.all('note')))
            db.put('member','Allowed',True)
            db.put('grant','Allowed/claude',{'client':'old'})
            db.put('browser','old',{'member':'Allowed'})
        self.host = Store(*self.args,journal=self.log,maintenance='enable',expected=self.ed)
        self.copy = self.folder/'copy.db'
        shutil.copyfile(self.args[1],self.copy)

    def restore(self):
        return Store(self.args[0], self.copy, self.args[2], journal=self.log,
                     maintenance='restore', expected=self.ed)

    def test_independent_checkpoint_and_retirement(self):
        import shutil
        from foundation import recovery, retirement
        old = self.folder / "old.db"
        shutil.copyfile(self.log, old)
        with self.host.tx() as db:
            before = recovery.checkpoint(db)
            db.put("disabled", "Retired", True)
            db.put("disabled", "Keep", "coded-email")
            db.put("disabled", "Author", True)
            db.put("disabled", "Nested", True)
            db.put("challenge", "pending", {"app":{"state":["Nested"]}})
            db.put("prior/seen", "stale", {})
            db.put("marker", "Allowed", {"edition": self.ed})
            db.put("invitation", "Allowed", {"test":True})
            db.put("feedback", "private", {"message":"after backup"})
            db.put("receipt", "earlier", {"member":"Author", "visible":False})
        with self.host.tx() as db:
            recent = recovery.checkpoint(db, before)
            preview = retirement.review(db, None)
            self.assertEqual(preview["counts"]["prior/seen"], 1)
            original = retirement.rows(db)
            self.assertTrue(db.all("prior/seen"))
        with self.assertRaisesRegex(Exception, "independent checkpoint"):
            recovery.verify_checkpoint(old, recent)
        with self.host.tx() as db:
            retirement.review(db, dict(checkpoint=recent, digest=preview["digest"]))
            self.assertEqual(db.get("grant", "Allowed/claude"), {"client":"old"})
            self.assertFalse(db.all("prior/seen"))
            self.assertEqual(retirement.rows(db, True), original)
            self.assertEqual(retirement.review(db, None), dict(state="complete", archived=1, remaining=0))
            self.assertEqual(db.get("marker", "Allowed")["edition"], self.ed)
        recovery.verify_checkpoint(self.log, recent)
        with self.restore().tx() as db:
            self.assertEqual(db.all("disabled"), {"Retired":True, "Author":True, "Keep":"coded-email", "Nested":True})
            self.assertEqual(db.get("invitation", "Allowed"), {"owner_only":True})
            self.assertEqual(db.get("feedback", "private")["message"], "after backup")
            self.assertEqual(retirement.review(db, None)["state"], "complete")

    def test_frozen_archive_removal_and_replay(self):
        # Principles 3, 4, 5, 6, 8. No extra records, even after a restore.
        import json
        import shutil
        import sqlite3
        from unittest.mock import patch
        from foundation import baseline, recovery, retirement

        def prior(kind, ident, value):
            data = db.store.box.encrypt(json.dumps([kind, ident, value]).encode())
            db.run("INSERT INTO private_beta(kind,id,data) VALUES(?,?,?)",
                   ("prior/" + kind, ident, data))

        note = {"by": "Author"}
        target = key(note)
        with self.host.tx() as db:
            for n in range(4):
                prior("seen", str(n), {})
            prior("marker", "Author", {})
            db.put("owner_letter", "old", {})
            db.put("marker", "Allowed", {"edition": self.ed})
            db.put("invitation", "Allowed", {"test": True})
            prior("note", target, note)
            prior("public", target, note)
            for n in range(11):
                prior("receipt", str(n), dict(member="Author", visible=n == 0,
                      decision="share" if n == 0 else "decline", **({"id": target} if n == 0 else {})))
        shutil.copyfile(self.args[1], self.copy)
        with self.host.tx() as db:
            old = recovery.checkpoint(db)
            preview = retirement.review(db, None)
            retirement.review(db, dict(checkpoint=old, digest=preview["digest"]))
        middle = self.folder / "middle.db"
        shutil.copyfile(self.args[1], middle)
        with self.host.tx() as db:
            check = recovery.checkpoint(db, old)
            report = retirement.inventory(db)
            self.assertEqual(report["original_digest"], preview["digest"])
            self.assertEqual(report["archived"], retirement.EXPECTED)
            with patch.dict(baseline.BASE["previous"], {target:"new"}):
                self.assertEqual(retirement.prior_receipts(db)["outcomes"], {"public_at_reset":1, "declined":10})
        request = dict(digest=report["digest"], checkpoint=check)
        for bad in (dict(request, digest="wrong"), dict(request, checkpoint=old)):
            with self.assertRaisesRegex(Exception, "Review archive|independent checkpoint"):
                with self.host.tx() as db:
                    retirement.erase(db, bad)
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with self.host.tx() as db:
                with patch.object(db, "put", side_effect=RuntimeError("interrupted")):
                    retirement.erase(db, request)
        with self.host.tx() as db:
            self.assertEqual(retirement.inventory(db), report)
            after = retirement.erase(db, request)
            self.assertEqual(after["receipts"], report["receipts"])
            self.assertTrue(after["erased"])
            self.assertEqual(db.get("marker", "Allowed"), {"edition":self.ed})
            self.assertEqual(db.get("grant", "Allowed/claude"), {"client":"old"})
        with self.assertRaisesRegex(Exception, "Review archive"):
            with self.host.tx() as db:
                retirement.erase(db, request)
        for backup in (self.copy, middle, self.args[1]):
            restored, side = self.folder / "restore.db", self.folder / "redo.db"
            shutil.copyfile(backup, restored)
            shutil.copyfile(self.log, side)
            if backup == self.copy:
                with sqlite3.connect(restored) as conn:
                    conn.execute("DELETE FROM private_beta WHERE kind='prior/seen'")
            with Store(self.args[0], restored, self.args[2], journal=side,
                       maintenance="restore", expected=self.ed).tx() as db:
                self.assertEqual(retirement.inventory(db), after)
                self.assertFalse(retirement.rows(db, True))
                self.assertFalse(retirement.rows(db))
                self.assertEqual(db.get("invitation", "Allowed"), {"owner_only":True})

    def test_archive_failure_rolls_back(self):
        from foundation import retirement
        from unittest.mock import patch
        with self.host.tx() as db:
            db.put("owner_letter", "old", {"status":"done"})
            original = retirement.rows(db)
        with patch.object(retirement, "restore_archive", return_value=None):
            with self.assertRaisesRegex(Exception, "Original rows changed"):
                with self.host.tx() as db:
                    retirement.archive(db)
        with self.host.tx() as db:
            self.assertEqual(retirement.rows(db), original)
            retirement.archive(db)
        with self.host.tx() as db:
            retirement.restore_archive(db)
            self.assertEqual(retirement.rows(db), original)

    def test_public_release_recovery(self):
        # Principle 9. Restore the publication and terms evidence together, never access.
        from foundation import participation
        with self.host.tx() as db:
            actor = dict(member="Allowed",app="claude",client="old")
            actor["terms"] = participation.accept(db,"Allowed","claude","connect")
            post = kb.read(db,actor)["edition"]
            r = kb.submit(db,actor,post,"Public finding",[SimpleNamespace(id=self.target,relation="uses")],
                          "", "Figure 1", "None", "https://example.org/paper")
        with self.restore().tx() as db:
            self.assertFalse(db.all("grant"))
            self.assertTrue(participation.current(db,actor))
            self.assertEqual(db.all("public"), {r["id"]:r["note"]})
            self.assertEqual(db.receipts("Allowed")[0]["terms_event"],actor["terms"])

    def test_original_question_recovery(self):
        # Principles 7 and 9. Original questions and their public credit survive restore.
        from foundation import participation
        with self.host.tx() as db:
            actor = dict(member="Allowed", app="claude", client="old")
            kb.read(db, actor)
            with self.assertRaises(ValueError):
                kb.submit_question(db, actor, self.ed, "How are survey dates chosen?", "None")
            actor["terms"] = participation.accept(db, "Allowed", "claude", "connect")
            post = kb.read(db, actor)["edition"]
            result = kb.submit_question(db, actor, post, "How are survey dates chosen?", "None")
        with self.restore().tx() as db:
            self.assertEqual(db.all("public"), {result["id"]: result["note"]})
            self.assertEqual(db.get("note", result["id"]), result["note"])
            self.assertEqual(db.receipts("Allowed")[0]["id"], result["id"])
            self.assertFalse(db.all("grant"))

    def test_only_access_changed(self):
        with self.host.tx() as db:
            db.drop('grant','Allowed/claude')
        with self.assertRaises(ValueError):
            Store(self.args[0], self.copy, self.args[2], journal=self.log)
        with self.restore().tx() as db:
            self.assertFalse(db.all('grant') or db.all('browser'))
            self.assertEqual(db.all('member'),{'Allowed':True})
        with self.assertRaises(ValueError):
            with self.host.tx(): pass

    def test_wrong_log_and_missing_config(self):
        with self.assertRaises(ValueError):
            Store(*self.args)
        with self.assertRaises(ValueError):
            Store(*self.args,journal=self.folder/'missing')
        with self.assertRaises(ValueError):
            Store(*self.args,journal=self.log,maintenance='enable',expected=self.ed)
        with self.assertRaises(ValueError):
            Store(*self.args,journal=self.log,maintenance='restore',expected='bad')
        self.log.rename(self.folder/'absent')
        with self.assertRaises(ValueError):
            with self.host.tx() as db: db.put('member','new',True)

    def test_context_and_credit(self):
        from foundation.search import apply_context
        with self.host.tx() as db:
            apply_context(db,{self.target:dict(findings=True)})
            db.put('context',self.target,dict(findings=True,ties='Updated'))
            db.put('mailbox','Allowed','fixture@example.test')
        self.assertNotIn(b'fixture@example.test',self.log.read_bytes())
        with self.restore().tx() as db:
            self.assertEqual(db.get('mailbox','Allowed'),'fixture@example.test')
            self.assertEqual(db.get('context',self.target)['ties'],'Updated')
            self.assertTrue(db.get('meta','curated'))

    def test_missing_middle_and_truncated_tail(self):
        import sqlite3
        from contextlib import closing
        for who in ['A','B']:
            with self.host.tx() as db: db.put('member',who,True)
        with closing(sqlite3.connect(self.log)) as c, c:
            c.execute("DELETE FROM ledger WHERE n=2")
        with self.assertRaises(ValueError): self.restore()
        with closing(sqlite3.connect(self.log)) as c, c:
            c.execute("DELETE FROM ledger WHERE n=3")
        with self.assertRaises(ValueError): self.restore()

    def test_ambiguous_commit(self):
        from unittest.mock import patch
        with self.assertRaises(OSError), patch('foundation.recovery.confirm',side_effect=OSError):
            with self.host.tx() as db:
                db.put('disabled','One',True)
        with self.assertRaises(ValueError): self.restore()
        with self.assertRaises(ValueError): Store(*self.args,journal=self.log)
        original = Store(*self.args, journal=self.log, maintenance='settle-original', expected=self.ed)
        with original.tx() as db:
            self.assertTrue(db.get('disabled','One'))
        with self.restore().tx() as db:
            self.assertTrue(db.get('disabled','One'))

    def test_failed_primary_commit(self):
        from unittest.mock import patch
        from foundation import recovery
        stage = recovery.stage
        def interrupt(db):
            stage(db)
            raise OSError("synthetic commit interruption")
        with self.assertRaises(OSError), patch('foundation.recovery.stage',interrupt):
            with self.host.tx() as db:
                db.put('member','Uncommitted',True)
        with self.assertRaises(ValueError): self.restore()
        Store(*self.args,journal=self.log,maintenance='settle-original',expected=self.ed)
        with self.restore().tx() as db:
            self.assertNotIn('Uncommitted',db.all('member'))
