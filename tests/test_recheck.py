"""End-to-end coverage for the Chinese recheck handoff feature (RECHECK.md)."""
from concurrent.futures import ThreadPoolExecutor

from exhibit_fixture import EXHIBIT, MuseumCase
from recheck_lab import Wire, origin, request as http_request, running
from render.review_station import serve as serve_station


R2_SEGMENTS = [
    {'name': 'wind', 'zh': '新翼型', 'en': 'New wing'},
    {'name': 'air', 'zh': '气流通过观察段。', 'en': 'Air passes the test section.'},
]


def start_desk(museum, name='review.sqlite3', *, source=None):
    db_path = museum.database.with_name(name)
    server = serve_station(db_path, source_url=source or origin(museum.server), port=0)
    return db_path, running(server), server


class TestRecheck(MuseumCase):
    def register_z2(self, desk):
        status, sample = http_request(desk, '/render-samples', {'render_id': 'Z2'})
        self.assertEqual(status, 200)
        self.assertEqual(sample['receipt']['render_id'], 'Z2')
        return sample

    def offer(self, desk, request_id, render_id='Z2', handoff_id=None):
        payload = {'request_id': request_id, 'render_id': render_id, 'action': 'offer'}
        if handoff_id is not None:
            payload['handoff_id'] = handoff_id
        return http_request(desk, '/handoffs', payload)

    def withdraw(self, desk, request_id, handoff_id, render_id='Z2'):
        return http_request(desk, '/handoffs', {
            'request_id': request_id, 'render_id': render_id,
            'action': 'withdraw', 'handoff_id': handoff_id,
        })

    def test_full_script_withdraw_reoffer_restart_and_archive(self):
        museum = self.museum
        issue1, old_zh, old_en = museum.first_issue()
        old_session = museum.open('zh')['session']['session_id']

        confirmed = museum.post('/confirm', status=200, exhibit=EXHIBIT, revision='R2',
                                recheck_zh=True, segments=R2_SEGMENTS)
        self.assertTrue(confirmed['recheck_zh'])
        self.assertEqual([s['name'] for s in confirmed['segments']], ['wind', 'air'])
        # Same-parameter confirmation is re-fetchable.
        self.assertEqual(
            museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=R2_SEGMENTS),
            confirmed,
        )

        z2 = museum.render('R2', 'zh', 'Z2')['page']
        e2_placeholder = None

        desk_db, desk_cm, desk = start_desk(museum)
        with desk_cm as desk:
            self.assertEqual(self.register_z2(desk), museum.get('/renders/Z2'))

            status, o1 = self.offer(desk, 'O1')
            self.assertEqual(status, 200, o1)
            self.assertEqual(o1['status'], 'offered')
            h1 = o1['handoff_id']
            self.assertIsInstance(h1, int)
            self.assertGreater(h1, 0)
            self.assertEqual(o1['render_id'], 'Z2')

            # English page missing: P2 is accepted but stays pending.
            pending = museum.publish('R2', 'P2', status=202)
            self.assertEqual(pending['status'], 'pending')
            self.assertIsNone(pending['issue'])
            self.assertIsNone(pending['receipt'])
            self.assertEqual(museum.get('/publications/P2', status=202), pending)

            # Publication desk is disconnected while the withdrawal happens.
            museum.stop()
            status, w1 = self.withdraw(desk, 'W1', h1)
            self.assertEqual(status, 200, w1)
            self.assertEqual(w1, {
                'request_id': 'W1', 'status': 'withdrawn', 'handoff_id': h1,
                'render_id': 'Z2', 'exhibit': EXHIBIT, 'revision': 'R2',
                'replaces_handoff_id': None,
            })
            # The historical first offer result remains readable and does not
            # restore the instance's eligibility.
            self.assertEqual(http_request(desk, '/handoffs/O1'), (200, o1))
            self.assertEqual(http_request(desk, '/handoffs/W1'), (200, w1))

            museum.start()
            museum.hooks.station_url = origin(desk)
            e2 = museum.render('R2', 'en', 'E2')['page']
            self.assertIsNone(e2_placeholder)

            # H1 is withdrawn and no successor exists yet: still 202.
            still_pending = museum.publish('R2', 'P2', status=202)
            self.assertEqual(still_pending, pending)
            self.assertEqual(museum.get('/publications/P2', status=202), pending)
            # The missing recheck basis must not move the public current issue.
            self.assert_view(museum.open('zh'), issue1, old_zh)

            # Re-offer on the same render original referencing the withdrawn H1.
            status, o2 = self.offer(desk, 'O2', handoff_id=h1)
            self.assertEqual(status, 200, o2)
            self.assertEqual(o2['status'], 'offered')
            h2 = o2['handoff_id']
            self.assertNotEqual(h2, h1)
            self.assertEqual(o2['replaces_handoff_id'], h1)
            self.assertEqual(http_request(desk, '/handoffs/O2'), (200, o2))

            result = museum.publish('R2', 'P2')
            self.assertEqual(result['status'], 'published')
            issue2 = result['issue']
            self.assertEqual(issue2['exhibit'], EXHIBIT)
            self.assertEqual(issue2['revision'], 'R2')
            self.assertEqual(issue2['zh_page_id'], 'Z2')
            self.assertEqual(issue2['en_page_id'], 'E2')
            self.assertEqual(result['receipt']['request_id'], 'P2')
            self.assertEqual(result['receipt']['zh_handoff_id'], h2)
            self.assertEqual(result['receipt']['issue_id'], issue2['issue_id'])

            # Re-query and same-parameter replay return the identical formal result.
            self.assertEqual(museum.get('/publications/P2'), result)
            self.assertEqual(museum.publish('R2', 'P2'), result)

            # The old visitor inside its validity window stays on R1 English.
            prior = museum.switch(old_session, 'en')
            self.assertEqual(prior['issue']['issue_id'], issue1['issue_id'])
            self.assertEqual(prior['page'], {'issue_id': issue1['issue_id'], **old_en})

            # New visitors read the fixed R2 pages.
            opened = museum.open('zh')
            self.assertEqual(opened['issue'], issue2)
            self.assertEqual(opened['page']['page_id'], 'Z2')
            opened_en = museum.open('en')
            self.assertEqual(opened_en['page']['page_id'], 'E2')

        # Restart both ends with their independent databases.
        museum.restart()
        desk_db2, desk_cm2, desk2 = start_desk(museum, name=desk_db.name)
        with desk_cm2 as desk2:
            museum.hooks.station_url = origin(desk2)
            self.assertEqual(http_request(desk2, '/handoffs/O1'), (200, o1))
            self.assertEqual(http_request(desk2, '/handoffs/W1'), (200, w1))
            self.assertEqual(http_request(desk2, '/handoffs/O2'), (200, o2))
            self.assertEqual(museum.get('/publications/P2'), result)
            self.assertEqual(museum.publish('R2', 'P2'), result)
            prior = museum.switch(old_session, 'en')
            self.assertEqual(prior['issue']['issue_id'], issue1['issue_id'])

        # Closing archives exactly the two formal issues with the originals.
        museum.clock.advance_to(1100)
        record = museum.close()
        self.assertEqual(record['issue_ids'], [issue1['issue_id'], issue2['issue_id']])
        archived = museum.get(f"/archive/{issue2['issue_id']}")
        self.assertEqual(archived['pages']['zh'], z2)
        self.assertEqual(archived['pages']['en'], e2)
        self.assertEqual(archived['manifest']['zh_source']['render_id'], 'Z2')
        self.assertEqual(archived['manifest']['en_source']['render_id'], 'E2')

    def test_adoption_committed_but_reply_lost_makes_withdraw_409(self):
        museum = self.museum
        museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=R2_SEGMENTS)
        museum.render('R2', 'zh', 'Z2')
        museum.render('R2', 'en', 'E2')
        _, desk_cm, desk = start_desk(museum)
        with desk_cm as desk:
            self.register_z2(desk)
            status, o1 = self.offer(desk, 'O1')
            self.assertEqual(status, 200, o1)
            h1 = o1['handoff_id']

            with running(Wire(origin(desk))) as wire:
                museum.hooks.station_url = origin(wire)
                dropped = wire.arm('POST', '/internal/adopt', 'response', drop=True)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    job = pool.submit(museum.publish, 'R2', 'P2', status=202)
                    try:
                        dropped.wait()
                        # The desk has already committed the adoption while the
                        # adoption reply is held back on the link.
                        status, rejected = self.withdraw(desk, 'W1', h1)
                        self.assertEqual(status, 409, rejected)
                        self.assertEqual(rejected['error'], 'handoff_already_adopted')
                    finally:
                        dropped.release.set()
                    pending = job.result(timeout=15)
                self.assertEqual(pending['status'], 'pending')
                self.assertIsNone(pending['issue'])

                # The failed withdrawal did not become a re-collectable result.
                self.assertEqual(http_request(desk, '/handoffs/W1'), (404, {
                    'error': 'handoff_request_not_found', 'request_id': 'W1',
                }))

                # Same number/parameters reconcile the idempotent claim and publish.
                result = museum.publish('R2', 'P2')
                self.assertEqual(result['status'], 'published')
                self.assertEqual(result['receipt']['zh_handoff_id'], h1)
                self.assertEqual(result['issue']['zh_page_id'], 'Z2')
                self.assertEqual(result['issue']['en_page_id'], 'E2')
                self.assertEqual(museum.get('/publications/P2'), result)

            # Direct link restored; replayed publication still references H1.
            museum.hooks.station_url = origin(desk)
            self.assertEqual(museum.publish('R2', 'P2'), result)
            status, w1_retry = self.withdraw(desk, 'W1b', h1)
            self.assertEqual(status, 409, w1_retry)

    def test_withdraw_commits_before_held_adoption_request(self):
        museum = self.museum
        museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=R2_SEGMENTS)
        museum.render('R2', 'zh', 'Z2')
        museum.render('R2', 'en', 'E2')
        _, desk_cm, desk = start_desk(museum)
        with desk_cm as desk:
            self.register_z2(desk)
            _, o1 = self.offer(desk, 'O1')
            h1 = o1['handoff_id']

            with running(Wire(origin(desk))) as wire:
                museum.hooks.station_url = origin(wire)
                held = wire.arm('POST', '/internal/adopt', 'request')
                with ThreadPoolExecutor(max_workers=1) as pool:
                    job = pool.submit(museum.publish, 'R2', 'P2', status=202)
                    try:
                        held.wait()
                        status, w1 = self.withdraw(desk, 'W1', h1)
                        self.assertEqual(status, 200, w1)
                        self.assertEqual(w1['status'], 'withdrawn')
                    finally:
                        held.release.set()
                    pending = job.result(timeout=15)
                self.assertEqual(pending['status'], 'pending')

            # The late adoption request could not use H1.
            museum.hooks.station_url = origin(desk)
            self.assertEqual(museum.get('/publications/P2', status=202)['status'], 'pending')
            status, o2 = self.offer(desk, 'O2', handoff_id=h1)
            self.assertEqual(status, 200, o2)
            h2 = o2['handoff_id']
            result = museum.publish('R2', 'P2')
            self.assertEqual(result['receipt']['zh_handoff_id'], h2)
            self.assertNotEqual(result['receipt']['zh_handoff_id'], h1)

    def test_station_disconnect_returns_202_and_query_does_not_advance(self):
        museum = self.museum
        museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=R2_SEGMENTS)
        museum.render('R2', 'zh', 'Z2')
        museum.render('R2', 'en', 'E2')
        _, desk_cm, desk = start_desk(museum)
        with desk_cm as desk:
            self.register_z2(desk)
            _, o1 = self.offer(desk, 'O1')
            h1 = o1['handoff_id']

            museum.hooks.station_url = 'http://127.0.0.1:1'
            pending = museum.publish('R2', 'P2', status=202)
            self.assertEqual(pending['status'], 'pending')
            # Looking up the number must not drive any adoption forward.
            self.assertEqual(museum.get('/publications/P2', status=202), pending)
            self.assertEqual(http_request(desk, '/handoffs/O1')[1]['handoff_id'], h1)

            museum.hooks.station_url = origin(desk)
            result = museum.publish('R2', 'P2')
            self.assertEqual(result['status'], 'published')
            self.assertEqual(result['receipt']['zh_handoff_id'], h1)

    def test_confirm_recheck_enable_rules(self):
        museum = self.museum
        segments = R2_SEGMENTS

        # Non-boolean flag is an invalid field.
        bad = museum.post('/confirm', status=400, exhibit=EXHIBIT, revision='R2',
                          recheck_zh='true', segments=segments)
        self.assertEqual(bad['error'], 'invalid_recheck_flag')

        # A fresh revision enables cleanly.
        enabled = museum.post('/confirm', exhibit=EXHIBIT, revision='R2',
                              recheck_zh=True, segments=segments)
        self.assertIs(enabled['recheck_zh'], True)

        # Disabling after enabling is a parameter conflict.
        conflict = museum.post('/confirm', status=409, exhibit=EXHIBIT, revision='R2',
                                recheck_zh=False, segments=segments)
        self.assertEqual(conflict['error'], 'recheck_mode_conflict')

        # An ordinary confirmed revision can still enable before its first
        # publication application is accepted.
        ordinary = museum.post('/confirm', exhibit=EXHIBIT, revision='R4', segments=segments)
        self.assertFalse(ordinary['recheck_zh'])
        enabled_late = museum.post('/confirm', exhibit=EXHIBIT, revision='R4',
                                   recheck_zh=True, segments=segments)
        self.assertTrue(enabled_late['recheck_zh'])

        # Once a publication request number has been accepted, enabling a
        # previously ordinary revision is rejected with 409.
        museum.post('/confirm', exhibit=EXHIBIT, revision='R3', segments=segments)
        museum.publish('R3', 'P3', status=202)
        rejected = museum.post('/confirm', status=409, exhibit=EXHIBIT, revision='R3',
                               recheck_zh=True, segments=segments)
        self.assertEqual(rejected['error'], 'recheck_enable_after_request')

        # Unknown exhibit remains 404.
        museum.post('/confirm', status=404, exhibit='missing-exhibit', revision='R9',
                    recheck_zh=True, segments=segments)

    def test_handoff_field_validation_and_chain_conflicts(self):
        museum = self.museum
        museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=R2_SEGMENTS)
        museum.render('R2', 'zh', 'Z2')
        museum.render('R2', 'zh', 'Z2b')
        museum.post('/confirm', exhibit=EXHIBIT, revision='R5', segments=[
            {'name': 'wind', 'zh': '其他', 'en': 'Other'},
            {'name': 'air', 'zh': '气流。', 'en': 'Air.'},
        ])
        museum.render('R5', 'zh', 'Z5')
        _, desk_cm, desk = start_desk(museum)
        with desk_cm as desk:
            self.register_z2(desk)
            status, sample_z2b = http_request(desk, '/render-samples', {'render_id': 'Z2b'})
            self.assertEqual(status, 200)
            status, sample_z5 = http_request(desk, '/render-samples', {'render_id': 'Z5'})
            self.assertEqual(status, 200)

            # Invalid fields / references.
            self.assertEqual(http_request(desk, '/handoffs', {
                'request_id': 'OX', 'render_id': 'Z2',
            })[0], 400)  # missing action
            status, error = http_request(desk, '/handoffs', {
                'request_id': 'OX', 'render_id': 'Z2', 'action': 'archive',
            })
            self.assertEqual(status, 400)
            self.assertEqual(error['error'], 'invalid_handoff_action')
            status, error = http_request(desk, '/handoffs', {
                'request_id': 'OX', 'render_id': 'Z2', 'action': 'offer', 'bogus': 1,
            })
            self.assertEqual(status, 400)
            self.assertEqual(error['error'], 'invalid_fields')
            status, error = http_request(desk, '/handoffs', {
                'request_id': 'bad id', 'render_id': 'Z2', 'action': 'offer',
            })
            self.assertEqual(status, 400)
            self.assertEqual(error['error'], 'invalid_identifier')
            status, error = self.offer(desk, 'O_MISSING', render_id='NO_SUCH_ZH')
            self.assertEqual(status, 404)
            self.assertEqual(error['error'], 'render_sample_not_found')

            _, o1 = self.offer(desk, 'O1')
            h1 = o1['handoff_id']

            status, error = self.withdraw(desk, 'W_BAD', 999999)
            self.assertEqual(status, 404)
            self.assertEqual(error['error'], 'handoff_not_found')

            # Withdraw against a mismatched render original.
            status, error = self.withdraw(desk, 'W_WRONG_PAGE', h1, render_id='Z2b')
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'handoff_render_mismatch')

            # Re-offer while H1 is still offered.
            status, error = self.offer(desk, 'O_EARLY', handoff_id=h1)
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'handoff_not_withdrawn')

            status, w1 = self.withdraw(desk, 'W1', h1)
            self.assertEqual(status, 200, w1)

            # Re-offer with a different actual page.
            status, error = self.offer(desk, 'O_SWAP', render_id='Z2b', handoff_id=h1)
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'handoff_render_mismatch')

            # Cross-revision use of another edition's instance.
            status, error = self.offer(desk, 'O_CROSS', render_id='Z5', handoff_id=h1)
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'handoff_cross_revision')

            # Valid re-offer creates H2.
            status, o2 = self.offer(desk, 'O2', handoff_id=h1)
            self.assertEqual(status, 200, o2)
            h2 = o2['handoff_id']

            # Referencing H1 again is a second re-offer.
            status, error = self.offer(desk, 'O2_AGAIN', handoff_id=h1)
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'recheck_reoffer_limit')

            # Withdraw the successor and try a second re-check cycle.
            status, w2 = self.withdraw(desk, 'W2', h2)
            self.assertEqual(status, 200, w2)
            status, error = self.offer(desk, 'O3', handoff_id=h2)
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'recheck_reoffer_limit')

            # Request-number replay is idempotent; changed parameters conflict.
            self.assertEqual(self.offer(desk, 'O1'), (200, o1))
            status, error = http_request(desk, '/handoffs', {
                'request_id': 'O1', 'render_id': 'Z2b', 'action': 'offer',
            })
            self.assertEqual(status, 409)
            self.assertEqual(error['error'], 'handoff_request_conflict')

            # Unknown query reference is 404 and never advances anything.
            status, error = http_request(desk, '/handoffs/DOES-NOT-EXIST')
            self.assertEqual(status, 404)
            self.assertEqual(error['error'], 'handoff_request_not_found')

    def test_ordinary_publication_does_not_contact_recheck_desk(self):
        museum = self.museum
        museum.hooks.station_url = 'http://127.0.0.1:1'
        issue, zh, en = museum.first_issue()
        result = museum.publish('R1', 'P1')
        # P1 already succeeded inside first_issue; replaying returns the same
        # ordinary receipt without any station involvement.
        self.assertEqual(result['issue'], issue)
        self.assertIsNone(result['receipt']['zh_handoff_id'])
        self.assertEqual(museum.open('zh')['page'], {'issue_id': issue['issue_id'], **zh})
        self.assertEqual(museum.open('en')['page'], {'issue_id': issue['issue_id'], **en})

    def test_publication_resume_changed_params_and_unknown_reference(self):
        museum = self.museum
        museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=R2_SEGMENTS)
        museum.render('R2', 'zh', 'Z2')
        museum.render('R2', 'en', 'E2')
        _, desk_cm, desk = start_desk(museum)
        with desk_cm as desk:
            museum.hooks.station_url = origin(desk)
            self.register_z2(desk)
            _, o1 = self.offer(desk, 'O1')
            h1 = o1['handoff_id']
            result = museum.publish('R2', 'P2')
            self.assertEqual(result['receipt']['zh_handoff_id'], h1)

            # Same request number, different revision -> 409.
            conflict = museum.post('/publications', status=409,
                                   exhibit=EXHIBIT, revision='R1', request_id='P2')
            self.assertEqual(conflict['error'], 'publication_request_conflict')

            # Unknown publication number -> 404.
            self.assertEqual(museum.get('/publications/NO-SUCH-P', status=404)['error'],
                             'publication_request_not_found')

            # Invalid field set -> 400.
            bad = museum.post('/publications', status=400,
                              exhibit=EXHIBIT, revision='R2', request_id='P9', extra=1)
            self.assertEqual(bad['error'], 'invalid_fields')

        # The formal result is stable after restart.
        museum.restart()
        self.assertEqual(museum.publish('R2', 'P2'), result)
        self.assertEqual(museum.get('/publications/P2'), result)
