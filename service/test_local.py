"""Walk the fresh checkout through local email, OAuth and MCP. No cloud account."""
from pathlib import Path
import queue
import time
from unittest.mock import patch

from foundation.test_beta import BetaHarness
from foundation.baseline import START
from local import demo


class LocalInstall(BetaHarness):
    mail = queue.Queue()

    @classmethod
    def start(cls, port):
        def boot(origin, *args, **kwargs):
            return demo(origin, Path(cls.tmp.name), lambda *msg: cls.mail.put(msg))
        with patch('foundation.test_beta.build', boot):
            super().start(port)

    def test_local_round_trip(self):
        self.assertEqual(self.client.get("/version").json()["component"], "service")
        for _ in range(100):
            if self.client.get("/integrity").json()["ok"]:
                break
            time.sleep(.1)
        else:
            self.fail("Initial reconciliation did not complete")
        self.assertEqual(len(self.client.get("/data.json").json()["notes"]), START["records"])
        for app in ("chatgpt", "claude"):
            self.client.cookies.clear()
            email = app + "@example.test"

            def sign_in(link):
                self.post(link, {"step": "send", "email": email})
                to, label, code = self.mail.get(timeout=5)
                self.assertEqual(to, email)
                self.post(link, {"step": "verify", "code": code})

            token = self.login(app, admission=sign_in)[1]["access_token"]
            found = self.ask(token, "read_swarm", {"guide": "find aging"})
            self.assertTrue(found["notes"])
            question = "What could explain differences between aging measures in this " + app + " example?"
            self.ask(token, "submit_question", {"edition":found["edition"], "question":question}, error=True)
            connected = self.ask(token)
            post = self.ask(token, "submit_question", {"edition":connected["edition"], "question":question})
            self.assertTrue(post["receipt"]["visible"])
            self.assertTrue(self.ask(token, "check_receipt")["receipts"])
            self.assertTrue(self.ask(token, "send_feedback", {"message":"local-private-check"})["received"])
            public = self.client.get("/data.json")
            self.assertIn(question, public.text)
            for private in (email, "local-private-check"):
                self.assertNotIn(private, public.text)
