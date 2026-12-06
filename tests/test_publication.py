from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
from threading import Event

from exhibit_fixture import MuseumCase
from publication.http import ReplyLost


class TestPublication(MuseumCase):
    def test_open_complete_issue(self):
        museum = self.museum
        self.assertEqual(museum.open(status=404), {'error': 'no_current_issue'})
        issue, zh, en = museum.first_issue()
        opened = museum.open('en')
        self.assert_view(opened, issue, en)
        self.assertEqual(opened['session']['language'], 'en')
        self.assertEqual(opened['session']['opened_at'], 1000)
        self.assertEqual(opened['session']['expires_at'], 1030)
        self.assert_view(museum.switch(opened['session']['session_id'], 'zh'), issue, zh)

    def test_publish_after_preissue_slot_reuse(self):
        museum = self.museum
        museum.confirm_seed()
        museum.confirm_next()
        first = museum.render('R1', 'zh', 'Z1')
        new = museum.render('R2', 'zh', 'Z2')
        self.assertEqual(first['receipt']['station'], new['receipt']['station'])
        self.assertEqual(new['receipt']['slot_turn'], first['receipt']['slot_turn'] + 1)
        self.assertNotEqual(first['page']['text'], new['page']['text'])
        en = museum.render('R1', 'en', 'E1')['page']
        self.assertEqual(museum.get('/renders/Z1'), first)
        issue = museum.publish('R1', 'P1')['issue']
        opened = museum.open('zh')
        self.assert_view(opened, issue, first['page'])
        self.assert_view(museum.switch(opened['session']['session_id'], 'en'), issue, en)

    def test_keep_previous_issue_until_complete(self):
        museum = self.museum
        previous, old_zh, old_en = museum.first_issue()
        museum.confirm_next()
        new_zh = museum.render('R2', 'zh', 'Z2')['page']
        pending = museum.publish('R2', 'P2', status=202)
        self.assertEqual(pending, museum.get('/publications/P2', status=202))
        self.assertEqual(pending['status'], 'pending')
        self.assertIsNone(pending['issue'])
        self.assertIsNone(pending['receipt'])
        opened = museum.open()
        self.assert_view(opened, previous, old_zh)
        self.assert_view(museum.switch(opened['session']['session_id'], 'en'), previous, old_en)
        new_en = museum.render('R2', 'en', 'E2')['page']
        self.assert_view(museum.open(), previous, old_zh)
        published = museum.publish('R2', 'P2')
        self.assertEqual(published['receipt']['issue_id'], published['issue']['issue_id'])
        opened_next = museum.open()
        self.assert_view(opened_next, published['issue'], new_zh)
        self.assert_view(museum.switch(opened_next['session']['session_id'], 'en'), published['issue'], new_en)

    def test_resume_after_render_reply_loss(self):
        museum = self.museum
        previous, _, previous_en = museum.first_issue()
        museum.confirm_next()
        museum.render('R2', 'zh', 'Z2')
        pending = museum.publish('R2', 'P2', status=202)

        def lose_e2(receipt):
            if receipt.render_id == 'E2':
                raise ReplyLost()

        museum.hooks.before_render_commit = lose_e2
        with self.assertRaises(RemoteDisconnected):
            museum.render('R2', 'en', 'E2')
        museum.hooks.before_render_commit = None
        museum.restart()
        self.assertEqual(museum.get('/renders/E2', status=404), {'error': 'render_receipt_not_found'})
        self.assertEqual(museum.publish('R2', 'P2', status=202), pending)
        self.assertEqual(museum.publish('R1', 'P2', status=409)['error'], 'publication_request_conflict')
        self.assert_view(museum.open('en'), previous, previous_en)

        museum.hooks.after_render_commit = lose_e2
        with self.assertRaises(RemoteDisconnected):
            museum.render('R2', 'en', 'E2')
        museum.hooks.after_render_commit = None
        museum.restart()
        rendered = museum.get('/renders/E2')
        self.assertEqual(rendered['page']['text'], 'New wing\nObserve the air.')
        self.assertEqual(rendered['receipt']['slot_turn'], 2)
        self.assertEqual(museum.get('/publications/P2', status=202), pending)
        result = museum.publish('R2', 'P2')
        self.assertEqual(result['status'], 'published')
        self.assertEqual(result['receipt']['request_id'], 'P2')
        self.assertEqual(result['receipt']['issue_id'], result['issue']['issue_id'])
        self.assertEqual(result['receipt']['published_at'], result['issue']['published_at'])
        self.assert_view(museum.open('en'), result['issue'], rendered['page'])
        museum.restart()
        self.assertEqual(museum.publish('R2', 'P2'), result)
        self.assertEqual(museum.get('/publications/P2'), result)
        self.assertEqual(museum.publish('R1', 'P2', status=409)['error'], 'publication_request_conflict')
        self.assertEqual(museum.render('R2', 'en', 'E2'), rendered)
        self.assertEqual(museum.render('R1', 'en', 'E2', status=409)['error'], 'render_request_conflict')
        self.assertEqual(museum.publish('R1', 'P1')['issue'], previous)
        self.assert_view(museum.open('en'), result['issue'], rendered['page'])

    def test_late_render_response_and_replay_leave_current_issue_fixed(self):
        museum = self.museum
        museum.confirm_seed()
        museum.confirm_next()
        museum.render('R1', 'zh', 'Z1')
        committed = Event()
        release = Event()

        def delay_e1(receipt):
            if receipt.render_id == 'E1':
                committed.set()
                if not release.wait(10):
                    raise RuntimeError('late response fixture timed out')

        museum.hooks.after_render_commit = delay_e1
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting = executor.submit(museum.render, 'R1', 'en', 'E1')
            try:
                self.assertTrue(committed.wait(5), 'E1 never committed')
                self.assertFalse(waiting.done())
                old_result = museum.publish('R1', 'P1')
                new_zh = museum.render('R2', 'zh', 'Z2')['page']
                new_en = museum.render('R2', 'en', 'E2')['page']
                new_result = museum.publish('R2', 'P2')
                self.assertFalse(waiting.done())
            finally:
                release.set()
            late = waiting.result(timeout=5)
        museum.hooks.after_render_commit = None
        self.assertEqual(late['receipt']['render_id'], 'E1')
        self.assertEqual(museum.render('R1', 'en', 'E1'), late)
        self.assertEqual(museum.publish('R1', 'P1'), old_result)
        self.assertEqual(museum.publish('R2', 'P2'), new_result)
        opened = museum.open()
        self.assert_view(opened, new_result['issue'], new_zh)
        self.assert_view(museum.switch(opened['session']['session_id'], 'en'), new_result['issue'], new_en)
