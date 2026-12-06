import json

from exhibit_fixture import EXHIBIT, MuseumCase


class TestPreparation(MuseumCase):
    def test_render_bilingual_edition(self):
        museum = self.museum
        edition = museum.confirm_seed()
        self.assertEqual([part['name'] for part in edition['segments']], ['wind', 'divider', 'air'])
        expected = {
            'zh': ['风洞利用气流观察机翼模型表面的压力变化和', '涡流', '旧翼型', '', '气流通过观察段。'],
            'en': ['Old wing', 'A steady stream reveals pressure changes', 'around the model wing.', '', 'Air passes the test section.'],
        }
        actual = {}
        downstream = {}
        expected_downstream = {'zh': 'Z1', 'en': 'E1'}
        for language, width in [('zh', 20), ('en', 40)]:
            with self.subTest(language=language):
                render_id = expected_downstream[language]
                response = museum.render('R1', language, render_id)
                page = response['page']
                actual[language] = page['text'].split('\n')
                self.assertEqual(actual[language], expected[language])
                self.assertTrue(all(len(line) <= width for line in actual[language]))
                source = page['provenance']
                self.assertEqual((source['exhibit'], source['revision'], source['language']), (EXHIBIT, 'R1', language))
                self.assertEqual((source['station'], source['render_id']), (f'station-{language}', render_id))
                self.assertEqual(source['segments'], [
                    {'name': name, 'revision': 'R1', 'language': language, 'start_line': start, 'end_line': end}
                    for name, start, end in [('wind', 1, 3), ('divider', 4, 4), ('air', 5, 5)]
                ])
                self.assertEqual(museum.get(f'/renders/{render_id}'), response)
        issue = museum.publish('R1', 'P1')['issue']
        for language in ('zh', 'en'):
            opened = museum.open(language)
            self.assertEqual(opened['issue'], issue)
            self.assertEqual(opened['page']['text'].split('\n'), expected[language])
            downstream[language] = opened['page']['provenance']['render_id']
        self.assertEqual(downstream, expected_downstream)
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'V1.width_and_blank',
            'input': edition['segments'],
            'expected': expected,
            'actual': actual,
            'downstream_expected': expected_downstream,
            'downstream_actual': downstream,
            'code_paths': ['guide/editions.py', 'render/layout.py', 'render/provenance.py', 'reading/opening.py'],
            'oracle': '按样例逐行手算，两语第四行显式留空，并核对访客入口取得各实际渲染号。',
        }, ensure_ascii=False))

    def test_long_words_and_explicit_line_breaks(self):
        museum = self.museum
        museum.post('/confirm', exhibit=EXHIBIT, revision='R3', segments=[
            {'name': 'wind', 'zh': '甲  乙\r\n' + '测' * 21 + '\r尾', 'en': '  red\tblue  \r\n' + 'X' * 41 + '\rend'},
            {'name': 'air', 'zh': '气流', 'en': 'Air'},
        ])
        zh = museum.render('R3', 'zh', 'Z3')['page']
        en = museum.render('R3', 'en', 'E3')['page']
        self.assertEqual(zh['text'].split('\n'), ['甲 乙', '测' * 20, '测', '尾', '气流'])
        self.assertEqual(en['text'].split('\n'), ['red blue', 'X' * 40, 'X', 'end', 'Air'])
        self.assertEqual([p['name'] for p in zh['provenance']['segments']], ['wind', 'air'])
        self.assertEqual(en['provenance']['segments'][1]['start_line'], 5)

    def test_reject_missing_translation(self):
        museum = self.museum
        old = museum.confirm_seed()
        before = museum.render('R1', 'en', 'E1')
        museum.post('/drafts', exhibit=EXHIBIT, revision='R2', segments=[
            {'name': 'wind', 'zh': '新翼型', 'en': ' \r\n\t'},
        ])
        rejected = museum.post('/confirm', status=422, exhibit=EXHIBIT, revision='R2')
        self.assertEqual(rejected, {'error': 'missing_required_translation', 'missing': [
            {'segment': 'wind', 'language': 'en'}, {'segment': 'air', 'language': 'zh'},
            {'segment': 'air', 'language': 'en'},
        ]})
        self.assertEqual(museum.render('R2', 'en', 'E2', status=404)['error'], 'revision_not_confirmed')
        self.assertEqual(museum.confirm_seed(), old)
        self.assertEqual(museum.render('R1', 'en', 'E1'), before)
        separate = museum.render('R1', 'en', 'E1b')
        self.assertEqual(separate['page']['text'], before['page']['text'])
        self.assertEqual(separate['page']['provenance']['render_id'], 'E1b')
        self.assertEqual(museum.get(f'/drafts/{EXHIBIT}/R2')['frozen'], False)

    def test_duplicate_segment_and_frozen_draft_are_rejected(self):
        museum = self.museum
        base = museum.get(f'/drafts/{EXHIBIT}/R1')
        repeated = base['segments'] + [base['segments'][0]]
        error = museum.post('/drafts', status=400, exhibit=EXHIBIT, revision='R1', segments=repeated)
        self.assertEqual(error['error'], 'duplicate_segment')
        self.assertEqual(museum.get(f'/drafts/{EXHIBIT}/R1'), base)
        edition = museum.confirm_seed()
        changed = [dict(segment) for segment in base['segments']]
        changed[0]['en'] = 'Different text'
        for path in ('/drafts', '/confirm'):
            error = museum.post(path, status=409, exhibit=EXHIBIT, revision='R1', segments=changed)
            self.assertEqual(error['error'], 'revision_frozen')
        self.assertEqual(museum.confirm_seed(), edition)

    def test_seed_reopen_keeps_user_edits_and_confirmed_revisions(self):
        museum = self.museum
        sample = museum.get(f'/drafts/{EXHIBIT}/R1')
        sample['segments'][0]['en'] = 'Edited by the morning crew'
        edited = museum.post('/drafts', exhibit=EXHIBIT, revision='R1', segments=sample['segments'])
        museum.restart()
        self.assertEqual(museum.get(f'/drafts/{EXHIBIT}/R1'), edited)
        confirmed = museum.confirm_seed()
        next_draft = museum.post('/drafts', exhibit=EXHIBIT, revision='R2', segments=sample['segments'])
        museum.clock.advance_to(1001)
        museum.restart()
        self.assertEqual(museum.confirm_seed(), confirmed)
        self.assertEqual(museum.get(f'/drafts/{EXHIBIT}/R2'), next_draft)
        self.assertTrue(museum.render('R1', 'en', 'E1')['page']['text'].startswith('Edited by the morning crew\n'))
        error = museum.close(status=409)
        self.assertEqual(error, {'error': 'period_not_closed', 'ends_at': 1100})

    def test_register_second_exhibit_and_its_own_period(self):
        museum = self.museum
        museum.post('/exhibits', exhibit='smoke-flow', title='Smoke flow', required_segments=['air'], periods=[
            {'period': 'morning', 'starts_at': 1000, 'ends_at': 1050},
        ])
        museum.post('/confirm', exhibit='smoke-flow', revision='R1', segments=[
            {'name': 'air', 'zh': '观察气流', 'en': 'Follow the smoke'},
        ])
        museum.confirm_seed()
        museum.render('R1', 'zh', 'Z1')
        for language, render_id in [('zh', 'SZ'), ('en', 'SE')]:
            museum.post('/renders', exhibit='smoke-flow', revision='R1', language=language, render_id=render_id)
        response = museum.publish('R1', 'P1', status=202)
        self.assertIsNone(response['receipt'])
        smoke = museum.post('/publications', exhibit='smoke-flow', revision='R1', request_id='SP')['issue']
        museum.clock.advance_to(1050)
        record = museum.post('/close', exhibit='smoke-flow', period='morning')
        self.assertEqual(record['issue_ids'], [smoke['issue_id']])
        original = museum.get(f"/archive/{smoke['issue_id']}")
        self.assertEqual(original['pages']['en']['text'], 'Follow the smoke')
