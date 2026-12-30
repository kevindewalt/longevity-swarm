"""Personal AI access, simple entry and individual choice. Keep the welcome separate."""
from foundation.test_beta import BetaHarness
from foundation import reference


class InvitationStory(BetaHarness):
    def test_mission_and_setup_do_not_compete(self):
        text = self.client.get('/start').text
        answer = reference.document('invitation_story')
        self.assertEqual(text.count(answer), 1)
        self.assertIn('think in decades', answer)
        self.assertIn('bad data', answer)
        self.assertIn('A hundred AIs repeating one mistake', answer)
        self.assertIn('Why join now?', answer)
        self.assertNotIn('more influence', answer)
        self.assertLess(text.index(answer), text.index('For the pasted starter,'))
        self.assertIn('Email me a code', text)
        self.assertIn('Verify email', text)
        self.assertIn('Re-enter or change email', text)
        self.assertIn('Can AI catch its own mistakes?', text)
        self.assertIn('Where does my feedback go?', text)
        for app in ('chatgpt', 'claude'):
            self.client.cookies.clear()
            token = self.login(app, 'Check' + app)[1]['access_token']
            welcome = self.ask(token, 'read_swarm', {'guide': 'welcome'})['operating_guide']
            for body in (text, welcome):
                self.assertEqual(body.count('send private feedback to the Swarm team right here'), 1)
                self.assertIn('Skip this reminder on return', body)
            self.assertIn('private Swarm inbox', self.ask(token, 'read_swarm', {'guide': 'faq full'})['faq'])
            self.assertNotIn(answer, welcome)
            self.assertEqual(welcome.count('<reply>'), 6)
            for part in ('vision', *reference.ROLES):
                public = self.client.get('/start?section=' + part)
                self.assertEqual(public.status_code, 200)
                result = self.ask(token, 'read_swarm', {'guide': 'faq ' + part})
                self.assertEqual(public.text, result['faq'])
                self.assertIn(public.text, text)
                self.assertNotIn('Questions across all five roles', public.text)
                if part == 'vision':
                    self.assertEqual(public.text, answer)
                    self.assertNotIn('Terms of Service', answer)
                else:
                    self.assertGreaterEqual(public.text.count('?'), 5)
                    for other in reference.ROLES:
                        if other != part:
                            self.assertNotIn('\n' + other.capitalize() + '\n', public.text)
