from exhibit_fixture import MuseumCase
from publication.http import ClosingInterrupted


class TestArchive(MuseumCase):
    def assert_archive(self, archive, issue, zh, en, period):
        self.assertEqual(archive['pages'], {'zh': zh, 'en': en})
        self.assertEqual(archive['manifest'], {
            'issue_id': issue['issue_id'], 'exhibit': issue['exhibit'], 'period': period,
            'revision': issue['revision'], 'published_at': issue['published_at'],
            'zh_source': zh['provenance'], 'en_source': en['provenance'],
        })

    def test_retrieve_published_issues_only(self):
        museum = self.museum
        original, old_zh, old_en = museum.first_issue()
        archive_path = f"/archive/{original['issue_id']}"
        self.assertEqual(museum.get(archive_path, status=404), {'error': 'archive_not_found'})
        museum.confirm_next()
        museum.render('R2', 'zh', 'Z2')
        pending = museum.publish('R2', 'P2', status=202)
        self.assertEqual(museum.close(status=409), {'error': 'period_not_closed', 'ends_at': 1100})
        museum.clock.advance_to(1100)
        self.assertEqual(museum.close('no-day', status=404), {'error': 'period_not_found'})
        self.assertEqual(museum.get(archive_path, status=404), {'error': 'archive_not_found'})
        record = museum.close()
        self.assertEqual(record['issue_ids'], [original['issue_id']])
        museum.restart()
        self.assertEqual(museum.close(), record)
        self.assertEqual(museum.get('/publications/P2', status=202), pending)
        self.assertIsNone(pending['issue'])
        self.assertEqual(museum.get('/archive/999', status=404), {'error': 'archive_not_found'})
        self.assert_archive(museum.get(archive_path), original, old_zh, old_en, 'day-1')

    def test_period_uses_formal_publication_time(self):
        museum = self.museum
        first, old_zh, old_en = museum.first_issue()
        museum.clock.advance_to(1099)
        second = museum.publish('R1', 'P1b')['issue']
        museum.confirm_next()
        zh = museum.render('R2', 'zh', 'Z2')['page']
        museum.publish('R2', 'P2', status=202)
        museum.clock.advance_to(1100)
        en = museum.render('R2', 'en', 'E2')['page']
        next_issue = museum.publish('R2', 'P2')['issue']
        self.assertEqual(next_issue['published_at'], 1100)
        first_record = museum.close()
        self.assertEqual(first_record['issue_ids'], [first['issue_id'], second['issue_id']])
        for issue in (first, second):
            self.assert_archive(museum.get(f"/archive/{issue['issue_id']}"), issue, old_zh, old_en, 'day-1')
        path = f"/archive/{next_issue['issue_id']}"
        self.assertEqual(museum.get(path, status=404), {'error': 'archive_not_found'})
        museum.clock.advance_to(1200)
        self.assertEqual(museum.close('day-2')['issue_ids'], [next_issue['issue_id']])
        self.assertEqual(museum.close(), first_record)
        self.assert_archive(museum.get(path), next_issue, zh, en, 'day-2')

    def test_atomic_close_rolls_back_list_and_pages(self):
        museum = self.museum
        first, old_zh, old_en = museum.first_issue()
        museum.confirm_next()
        new_zh = museum.render('R2', 'zh', 'Z2')['page']
        new_en = museum.render('R2', 'en', 'E2')['page']
        second = museum.publish('R2', 'P2')['issue']
        museum.clock.advance_to(1100)
        touched = []

        def interrupt_second_copy(issue_id):
            touched.append(issue_id)
            if issue_id == second['issue_id']:
                raise ClosingInterrupted()

        museum.hooks.after_first_archive_page = interrupt_second_copy
        self.assertEqual(museum.close(status=503), {'error': 'closing_interrupted'})
        self.assertEqual(touched, [first['issue_id'], second['issue_id']])
        museum.hooks.after_first_archive_page = None
        museum.restart()
        for issue in (first, second):
            self.assertEqual(museum.get(f"/archive/{issue['issue_id']}", status=404), {'error': 'archive_not_found'})
        museum.clock.advance_to(1101)
        record = museum.close()
        self.assertEqual(record['closed_at'], 1101)
        self.assertEqual(record['issue_ids'], [first['issue_id'], second['issue_id']])
        museum.restart()
        self.assertEqual(museum.close(), record)
        self.assert_archive(museum.get(f"/archive/{first['issue_id']}"), first, old_zh, old_en, 'day-1')
        self.assert_archive(museum.get(f"/archive/{second['issue_id']}"), second, new_zh, new_en, 'day-1')
