"""Principles 2–9. Real SDK requests with isolated accounts, host and research."""
from foundation.test_beta import BetaHarness
from foundation.store import Store
from swarm.commons import key


class Continuity(BetaHarness):
    def setUp(self):
        super().setUp()
        self.store = Store(self.url, self.dsn, self.material)
        self.name, other = {
            'test_return_and_retry': ('Alder', 'Oak'),
            'test_older_work_and_challenges': ('Birch', 'Pine'),
            'test_repeated_questions_and_private_scope': ('Palm', 'Juniper'),
        }[self._testMethodName]
        self.a = self.login('chatgpt', self.name)[1]['access_token']
        self.other = self.login('claude')[1]['access_token']
        self.client.cookies.clear()
        self.b = self.login('claude',other)[1]['access_token']
        self.q = key(dict(question='Local case for '+self.name+'?'))
        with self.store.tx() as db:
            db.append_batch([dict(question='Local case for '+self.name+'?')])

    def read(self, token, guide):
        return self.ask(token, 'read_swarm', dict(guide=guide))

    def contribute(self, token, parent, text, relation='uses'):
        args = dict(edition=self.read(token, 'connected')['edition'], text=text,
                    parents=[dict(id=parent,relation=relation)], source_url='https://example.org/paper',
                    where='Table', report_new=True)
        return self.ask(token,'submit_note',args), args

    def test_return_and_retry(self):
        empty = self.read(self.b, 'return')
        self.assertFalse(empty['notes'])
        self.assertIsNone(empty['latest_note_id'])
        note, args = self.contribute(self.a, self.q, 'Earlier work')
        i = note['id']
        self.assertTrue(note['recorded_now'])
        newest, _ = self.contribute(self.a, i, 'Own follow-up')
        self.assertFalse(self.read(self.other,'return')['responses'][i]['replies'])
        self.contribute(self.b, self.q, 'Same citation is not a reply')
        self.assertFalse(self.read(self.a,'return')['responses'][i]['replies'])
        reply, _ = self.contribute(self.b, i, 'A correction', 'corrects')
        j = reply['id']
        self.restart()
        for t in (self.a, self.other):
            saved = self.read(t,'return')
            self.assertIn('Show Swarm research in this chat',saved['operating_guide'])
            self.assertEqual(saved['latest_note_id'],newest['id'])
            self.assertIsNone(saved['responses'][i]['more_replies'])
            self.assertIn('full ID',saved['operating_guide'])
            self.assertEqual(saved['notes'][i]['text'],'Earlier work')
            self.assertEqual(saved['notes'][i]['by'],self.name)
            self.assertEqual(saved['notes'][i]['source'],'https://example.org/paper')
            self.assertEqual(saved['responses'][i]['replies'][j]['text'],'A correction')
            self.assertEqual(set(saved['responses'][i]['replies']), {j})
            self.assertIn(j,saved['recent_challenges'])
            self.assertNotIn('confirm_visit',saved)
        self.assertNotIn(i, self.read(self.b,'return')['notes'])
        again = self.ask(self.other, 'submit_note',args)
        self.assertFalse(again['recorded_now'])
        self.assertEqual(again['receipt'],note['receipt'])
        self.assertNotIn('Today you donated',again['follow_up'])
        self.assertEqual(len(self.ask(self.a,'check_receipt')['receipts']),2)
        self.assertIn(i, self.read(self.b,'id '+self.q)['prior_work'][self.q]['replies'])

    def test_older_work_and_challenges(self):
        q=self.q
        first=dict(text='Original',links={q:'uses'},by=self.name)
        i=key(first)
        old=dict(text='Disputed result',links={i:'challenges'},by='Pine')
        with self.store.tx() as db:
            db.append_batch([first,old])
            db.append_batch(dict(text=f'Newer reply {k}',links={i:'uses'},by='Pine') for k in range(20))
            db.append_batch(dict(text=f'Newer note {k}',links={q:'uses'},by=self.name) for k in range(18))
        page=self.read(self.a,'return')
        self.assertNotIn(i,page['notes'])
        second=self.read(self.a,page['next'])
        self.assertNotIn('latest_note_id',second)
        self.assertIn(i,second['notes'])
        self.assertIn(key(old),second['recent_challenges'])
        preview=second['responses'][i]
        self.assertTrue(preview['more_replies'])
        via=preview['more_replies']
        replies={}
        while via:
            r=self.read(self.a,via)
            replies.update(r['notes'])
            via=r['next']
        self.assertEqual(len(replies),21)
        self.assertIn(key(old),replies)
        self.ask(self.b,'read_swarm',{'guide':'more 1 return Alder'},error=True)

    def test_repeated_questions_and_private_scope(self):
        with self.store.tx() as db:
            db.append_batch(dict(question=f'Test task {n}?') for n in range(40))
        a=self.read(self.a,'connected')
        self.assertEqual(len(a['leads']),4)
        self.assertEqual(set(a['prior_work']),set(a['leads']))
        b=self.read(self.other,'daily public')
        self.assertEqual(list(b['notes'])[:4],a['leads'])
        self.assertEqual(set(b['prior_work']),set(b['notes']))
        old=self.read(self.a,'daily')
        self.read(self.a,'return')
        self.ask(self.a,'submit_note',dict(edition=old['edition'],text='Never share',
                  parents=[dict(id=self.q,relation='uses')],source_url='https://example.org/study',
                  where='Table',report_new=True),error=True)
        self.assertFalse(self.ask(self.a,'check_receipt')['receipts'])
        self.assertNotIn('Never share',self.client.get('/data.json').text)
