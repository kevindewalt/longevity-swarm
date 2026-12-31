"""Principles 2, 4, 5, 6, 7, 8, 9. Test with actual protocol sessions on disposable data."""

import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from foundation import metrics as m
from foundation import participation_stats as ps
from foundation.store import Store
from foundation.test_beta import BetaHarness
from swarm.commons import key


class ClientMetrics(BetaHarness):
    def test_both_apps_and_anonymous(self):
        for app in ("chatgpt", "claude"):
            token = self.login(app, "StatsGuest" if app == "chatgpt" else None)[1][
                "access_token"
            ]
            data = self.ask(token, "read_swarm", {"guide": "stats"})
            self.assertEqual(data["current"]["records_total"], 7195)
            self.assertEqual(data["current"]["public_donations"], 0)
            self.assertIn(
                "stats", self.ask(token, "read_swarm", {"guide": "about"})["about"]
            )
            self.assertIn("accounts", data)
            self.assertNotIn("StatsGuest", str(data))
            self.assertNotIn("invited_unique", str(data))
            self.assertNotIn("account_audit", data)
            self.assertNotIn("participation_category", self.ask(token, "read_swarm", {"guide": "account"})["account_history"])
            topic = self.ask(token, "read_swarm", {"guide": "stats topic rapamycin"})
            self.assertEqual(topic["topic"]["records"], 122)
        private = self.op("metrics", None, {"metric": "history"})
        self.assertTrue(private["job"]["opening_saved"])
        self.assertIn("first_100", private)
        self.assertEqual(private["opening_checkpoint"]["records_total"], 7195)
        self.ask(token, "read_swarm", {"guide": "stats scope=operator"}, error=True)
        r = self.client.get("/stats.json")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("accounts", r.json())
        self.assertNotIn("StatsGuest", r.text)
        self.assertEqual(r.json()["current"], data["current"])
        self.assertEqual(self.client.get("/stats.json?scope=operator").status_code, 400)
        self.assertEqual(
            self.client.get("/stats.json?topic=rapamycin").json()["topic"]["records"],
            122,
        )
        self.assertEqual(
            self.client.get("/stats.json?from=2020-01-01&to=2020-01-10").json()[
                "period"
            ]["status"],
            "unavailable",
        )


class Calendar(unittest.TestCase):
    # Principles 1, 3–9. All public donations count regardless of how an invitation was delivered.
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(
            "https://example.test", Path(folder.name) / "base", secrets.token_hex(24)
        )
        self.t = m.midnight("2027-01-01")
        with self.store.tx() as db:
            db.put("member", "Legacy", True)
            db.put("grant", "Legacy/chatgpt", {"member": "Legacy"})
        m.close(self.store, self.t - 100)
        with self.store.tx() as db:
            for name in ("One", "Two", "Trial"):
                db.put("mailbox", name, name + "@example.invalid")
                db.put(
                    "invitation",
                    name,
                    {
                        "at": self.t - 90,
                        "accepted_at": self.t - 80,
                        "state": "accepted",
                        "test": name == "Trial",
                    },
                )
                ps.observe(db, name, self.t - 70, "connected")
                ps.observe(db, name, self.t - 60, "connected")
        self.q = self.add("One", self.t - 1)
        self.add("One", self.t, self.q)
        self.add("Trial", self.t + 1, self.q)
        self.add("Legacy", self.t + 2, self.q)
        self.add("Two", self.t + 3, self.q)
        self.add("Two", self.t + 4, self.q)
        self.add("Two", self.t + 86400, self.q)
        self.add("Two", self.t + 86403)

    def add(self, person, t, parent=None):
        note = {"by": person, "links": {}}
        if parent:
            note.update(
                text=f"rapamycin {t}",
                source="https://example.org/x",
                where="here",
                links={parent: "uses"},
            )
        else:
            note["question"] = "How is rapamycin measured?"
        ident = key(note)
        with self.store.tx() as db:
            db.put("public", ident, note)
            db.put(
                "receipt",
                ident,
                {
                    "id": ident,
                    "member": person,
                    "at": t,
                    "visible": True,
                    "license": "CC-BY-4.0",
                },
            )
        return ident

    def test_first_week_excludes_partial_opening_day(self):
        week_end = self.t + 7 * m.DAY
        m.close(self.store, week_end - 1)
        with self.store.tx() as db:
            early = m.answer(db, {"window": "7d"}, at=week_end - 1)
            self.assertEqual(early["period"]["status"], "unavailable")
            self.assertEqual(
                early["period"]["earliest_possible_close"], m.iso(week_end)
            )
            self.assertEqual(early["first_full_utc_day"], "2027-01-01")
            self.assertEqual(
                early["earliest_close_for_full_window"]["7d"], "2027-01-08T00:00:00Z"
            )
        m.close(self.store, week_end)
        with self.store.tx() as db:
            ready = m.answer(db, {"window": "7d"}, at=week_end)
            self.assertEqual(ready["period"]["status"], "complete")
            self.assertEqual(ready["period"]["start"], m.iso(self.t))
            self.assertEqual(ready["period"]["end_exclusive"], m.iso(week_end))

    def test_boundary_interruption_and_revisions(self):
        original = m.save

        def crash(*args):
            original(*args)
            raise ValueError("interrupt")

        with patch.object(m, "save", crash), self.assertRaises(ValueError):
            m.close(self.store, self.t)
        with self.store.tx() as db:
            self.assertEqual(len(db.all("metric_day")), 1)
        at = self.t + 2 * m.DAY
        self.assertEqual(m.close(self.store, at), 3)
        self.assertEqual(m.close(self.store, at), 0)
        m.close(self.store, at, reconcile=True)
        with self.store.tx() as db:
            self.assertFalse(db.all("metric_revision"))
            history = m.answer(db, {"metric": "history"}, "connected", at)
            self.assertEqual(
                [r["donations_added"] for r in history["series"]], [1, 5, 2]
            )
            self.assertTrue(history["series"][0]["partial"])
            self.assertEqual(history["current"]["public_donations"], 8)
            self.assertEqual(history["accounts"]["unique_contributing_accounts"], 4)
            self.assertEqual(history["period"]["distinct_public_donors"], 4)
            self.assertEqual(
                [r["distinct_public_donors"] for r in history["series"]], [1, 4, 1]
            )
            self.assertEqual(history["accounts"]["eligible_donations"], 8)
            self.assertEqual(history["accounts"]["enabled_connected_accounts"], 4)
            self.assertEqual(history["impact"]["within_30d"]["pending"], 2)
            self.assertIsNone(history["impact"]["within_30d"]["rate_pct"])
            self.assertEqual(history["impact"]["with_peer_sourced_reply"], 1)
            self.assertNotIn("first_100", str(history))
            private = m.answer(
                db, {"metric": "history", "interval": "month"}, "operator", at
            )
            self.assertEqual(private["first_100"]["invited_unique"], 2)
            self.assertEqual(
                private["series"][-1]["accounts"]["unique_contributing_accounts"], 4
            )
            self.assertEqual(private["series"][-1]["donations_added"], 7)
            self.assertEqual(private["series"][-1]["distinct_public_donors"], 4)
            public = m.answer(
                db,
                {
                    "metric": "history",
                    "window": "1d",
                    "topic": "rapamycin",
                    "type": "questions",
                    "origin": "donations",
                },
                at=at,
            )
            self.assertEqual(public["series"][0]["selected_added"], 1)
            self.assertEqual(public["selection"]["closing"], 2)
            self.assertEqual(public["period"]["daily_average_added"], 2)
            self.assertEqual(
                public["comparison"]["change_in_additions"]["growth_pct"], -60
            )

            # Check restricted data keys at every depth, including daily rows.
            # The definition of a public donor mentions accounts in plain English.
            def check_public(value):
                if isinstance(value, dict):
                    self.assertFalse(
                        {"accounts", "first_100", "impact", "census", "who"}
                        & value.keys()
                    )
                    for child in value.values():
                        check_public(child)
                elif isinstance(value, list):
                    for child in value:
                        check_public(child)

            check_public(public)
            for name in ("Legacy", "Trial", "One", "Two", "@example.invalid"):
                self.assertNotIn(name, str(public).replace("One study", "A study"))
            self.assertEqual(
                m.answer(db, {"as_of": "2026-12-31"}, at=at)["period"]["totals"][
                    "public_donations"
                ],
                1,
            )
            self.assertEqual(
                m.answer(db, {"window": "7d"}, at=at)["period"]["status"],
                "unavailable",
            )
            ps.observe(db, "Two", at - 1, "disabled")
        self.add("Legacy", self.t + 6)
        m.close(self.store, at, reconcile=True)
        with self.store.tx() as db:
            self.assertEqual(db.get("metric_day", m.VERSION + "/2027-01-01")["revision"], 2)
            self.assertEqual(
                m.answer(db, {"as_of": "2027-01-01", "revision": "1"}, at=at)["public"][
                    "current"
                ]["public_donations"],
                6,
            )
            self.assertEqual(
                m.answer(db, {"as_of": "2027-01-01"}, at=at)["period"]["totals"][
                    "public_donations"
                ],
                7,
            )
            self.assertEqual(
                m.answer(db, {}, "connected", at)["accounts"][
                    "enabled_connected_accounts"
                ],
                3,
            )
            late = m.answer(db, {}, "connected", at + 31 * m.DAY)
            # Legacy added the third question during reconciliation. Only One got a reply.
            self.assertEqual(late["impact"]["within_30d"]["rate_pct"], 33.3333)
            self.assertEqual(late["impact"]["within_30d"]["eligible"], 3)

    def test_replay_labels_and_earlier_receipts(self):
        at = self.t + m.DAY * 2
        with self.store.tx() as db:
            for name in ("One", "Two", "Trial"):
                db.put("member", name, True)
            for name, label in (("Legacy", "legacy"), ("Trial", "test"), ("One", "participant"), ("Two", "unknown")):
                ident = ps.account(db, name)
                db.put("census", ident, dict(db.get("census", ident), category=label))
            db.drop("metrics_meta", "account_labels_removed")
            db.drop("metrics_meta", "through/2")
            db.put("metrics_meta", "through/1", at)
            db.put("metric_day", "1/2027-01-01", {"prior": True})
        self.assertEqual(m.close(self.store, at), 3)
        self.assertEqual(m.close(self.store, at), 0)
        with self.store.tx() as db:
            self.assertTrue(db.get("metric_day", "1/2027-01-01")["prior"])
            self.assertTrue(all("category" not in row for row in db.all("census").values()))
            self.assertNotIn("connected_at", db.get("census", ps.account(db, "Legacy")))
            data = m.answer(db, {"metric": "history"}, "operator", at)
            self.assertEqual(data["account_audit"]["remaining_labels"], 0)
            self.assertEqual(data["account_audit"]["unmatched_contributors"], 0)
            self.assertEqual(data["accounts"]["newly_connected"], 3)
            self.assertEqual(data["accounts"]["with_current_app"], 1)
            self.assertEqual(data["first_100"]["connected_before_tracking"], 1)
            for day in data["series"]:
                self.assertEqual(day["accounts"]["eligible_donations"], day["donations_added"])
                self.assertEqual(day["accounts"]["unique_contributing_accounts"], day["distinct_public_donors"])
            self.assertNotIn("excluded_tests", str(data))

    def test_data_and_time(self):
        a = m.starting()
        self.assertEqual(a["current"]["identified_journal_articles"], 3689)
        self.assertEqual(a["links"]["links_total"], 4717)
        self.assertEqual(a["links"]["reference_to_reference"], 3905)
        self.assertEqual(a["links"]["questions_with_sourced_reply"], 2)
        self.assertEqual(a["current"]["records_archived"], 100)
        self.assertEqual(a["sources"]["distinct_reference_urls"], 6718)
        self.assertEqual(a["current"]["distinct_source_urls"], 6721)
        with self.store.tx() as db:
            self.assertEqual(
                m.answer(db, m.parse("stats literal calorie restriction"), at=self.t)[
                    "topic"
                ]["records"],
                83,
            )
            self.assertEqual(
                m.answer(db, m.parse("stats literal caloric restriction"), at=self.t)[
                    "topic"
                ]["records"],
                90,
            )
            self.assertGreater(
                m.answer(db, m.parse("stats topic caloric restriction"), at=self.t)[
                    "topic"
                ]["records"],
                90,
            )
            self.assertEqual(
                m.answer(db, {"metric": "history"}, at=self.t)["series"], []
            )
            self.assertEqual(
                m.answer(db, {"metric": "history"}, at=self.t)["opening_checkpoint"][
                    "public_donations"
                ],
                0,
            )
            self.assertEqual(
                m.answer(db, {"metric": "history"}, at=self.t)["current"][
                    "public_donations"
                ],
                2,
            )
            with self.assertRaises(ValueError):
                m.answer(db, {"scope": "operator"}, at=self.t)
