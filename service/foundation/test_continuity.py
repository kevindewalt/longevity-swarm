"""Principles 2–9. Real SDK requests with isolated accounts, host and research."""
from foundation.test_beta import BetaHarness
from foundation.store import Store
from swarm.commons import key


class Continuity(BetaHarness):
    def setUp(self):
        super().setUp()
        self.store = Store(self.url, self.dsn, self.material)
        self.name, other = {
            'test_correction_chain': ('Elm', 'Ash'),
            'test_research_scope': ('Willow', 'Larch'),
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

    def test_correction_chain(self):
        original = self.contribute(self.a, self.q, 'Cobalt Orchard is raising funds')[0]['id']
        fix = self.contribute(self.a, original, 'The round closed in June', 'corrects')[0]['id']
        reply = self.contribute(self.b, fix, 'One tranche remains open', 'challenges')[0]['id']
        other = self.contribute(self.b, original, 'Related project')[0]['id']
        notes = self.client.get('/data.json').json()['notes']
        expected = {i: notes[i] for i in [fix, reply]}
        for path in ('/research?q=Cobalt%20Orchard', '/research?id='+original):
            row, = self.client.get(path).json()['records']
            self.assertEqual(row['note'], notes[original])
            self.assertEqual(row['corrections_and_challenges'], expected)
            self.assertEqual(row['replies'][other], 'uses')
            self.assertNotIn(self.q, str(row))  # private parent
        for guide in ('id '+original, 'find Cobalt Orchard', 'explore Cobalt Orchard'):
            result = self.read(self.b, guide)
            self.assertEqual(result['corrections_and_challenges'], expected)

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

    def test_research_scope(self):
        # Principles 2, 3, 6 and 9. Preserve public credit without identifying the reader.
        private = {'your_credit', 'since_confirmed_visit', 'your_notes_and_direct_replies',
                   'next_mine', 'more_replies', 'terms_current'}
        for token in (self.a, self.b):
            for view in ('questions', 'find Local', 'id '+self.q, 'discussion', 'all',
                         'library', 'replies '+self.q, 'explore Local'):
                result = self.read(token, view)
                self.assertFalse(private.intersection(result), view)
                self.assertNotIn(self.name, result.get('instructions', ''))
        start = self.client.get('/start').text
        self.assertIn('corrections_and_challenges', start)
        self.assertIn('reopen the original record', start)
        for phrase in ('save them in the Swarm database', 'verify what our host logs',
                       'Only saved=true', 'Only disconnected=true', 'Refresh tools if shown'):
            self.assertIn(phrase, start)
        position = self.read(self.a, 'save visit')
        self.assertFalse(position['saved'])
        for text in (position['instructions'], self.read(self.a, 'account')['guidance'], start):
            for phrase in ('Refresh tools if shown', 'existing connection', 'retry the original request',
                           'Only saved=true', 'Only disconnected=true'):
                self.assertIn(phrase, text)
        state = self.read(self.a, 'connected')
        self.assertEqual(state['your_credit'], self.name)
        self.assertFalse((private - {'your_credit', 'terms_current'}).intersection(state))
        self.save(self.a, state)
        shared, _ = self.contribute(self.a, self.q, 'First observation')
        i = shared['id']
        follow, _ = self.contribute(self.b, i, 'Second observation')
        self.assertEqual(self.read(self.b, 'id '+i)['notes'][i]['by'], self.name)
        self.assertIn(follow['id'], self.read(self.other, 'mine')['your_notes_and_direct_replies'][i])
        self.assertIn(i, self.read(self.other, 'changes')['since_confirmed_visit']['added'])
        self.assertNotIn(i, self.read(self.b, 'mine')['your_notes_and_direct_replies'])
        self.assertIsNone(self.read(self.b, 'changes')['since_confirmed_visit'])
        self.assertFalse(private.intersection(self.read(self.a, 'find observation')))
