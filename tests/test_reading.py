from exhibit_fixture import MuseumCase


class TestReading(MuseumCase):
    def test_switch_after_slot_reuse(self):
        museum = self.museum
        original, old_zh, old_en = museum.first_issue()
        opened = museum.open()
        self.assert_view(opened, original, old_zh)
        old_session = opened['session']
        museum.confirm_next()
        z2 = museum.render('R2', 'zh', 'Z2')
        e2 = museum.render('R2', 'en', 'E2')
        successor = museum.publish('R2', 'P2')['issue']
        z2b = museum.render('R2', 'zh', 'Z2b')
        e2b = museum.render('R2', 'en', 'E2b')
        self.assertEqual(z2b['receipt']['slot_turn'], z2['receipt']['slot_turn'] + 1)
        self.assertEqual(e2b['receipt']['slot_turn'], e2['receipt']['slot_turn'] + 1)
        museum.clock.advance_to(1005)
        museum.restart()
        switched = museum.switch(old_session['session_id'], 'en')
        self.assert_view(switched, original, old_en)
        self.assertEqual(switched['page']['text'].split('\n')[0], 'Old wing')
        self.assertEqual(switched['page']['provenance']['render_id'], 'E1')
        self.assertEqual(switched['session'], {**old_session, 'language': 'en'})
        fresh = museum.open('en')
        self.assert_view(fresh, successor, e2['page'])
        self.assert_view(museum.switch(fresh['session']['session_id'], 'zh'), successor, z2['page'])
        self.assertNotEqual(fresh['session']['session_id'], old_session['session_id'])

    def test_expired_session(self):
        museum = self.museum
        original, _, old_en = museum.first_issue()
        session = museum.open()['session']
        self.assertEqual(session['expires_at'], 1030)
        museum.confirm_next()
        next_zh = museum.render('R2', 'zh', 'Z2')['page']
        museum.render('R2', 'en', 'E2')
        successor = museum.publish('R2', 'P2')['issue']
        museum.clock.advance_to(1029)
        reading = museum.switch(session['session_id'], 'en')
        self.assert_view(reading, original, old_en)
        self.assertEqual(reading['session']['expires_at'], 1030)
        museum.clock.advance_to(1030)
        museum.restart()
        rejection = museum.switch(session['session_id'], 'zh', status=410)
        self.assertEqual(rejection, {'error': 'session_expired', 'expires_at': 1030})
        fresh = museum.open()
        self.assert_view(fresh, successor, next_zh)
        self.assertEqual(fresh['session']['expires_at'], 1060)
        self.assertNotEqual(fresh['session']['session_id'], session['session_id'])
        self.assertEqual(museum.switch('unknown', 'en', status=404), {'error': 'session_not_found'})
