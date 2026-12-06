import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from publication.http import ServiceHooks, serve


EXHIBIT = 'wind-tunnel'


class ManualClock:
    def __init__(self, value=1000):
        self.value = value

    def __call__(self):
        return self.value

    def advance_to(self, value):
        if value < self.value:
            raise ValueError('fixture clock cannot move backward')
        self.value = value


class MuseumFixture:
    def __init__(self):
        self.clock = ManualClock()
        self.hooks = ServiceHooks()
        self.server = None

    def __enter__(self):
        self.directory = tempfile.TemporaryDirectory(prefix='exhibit-guide-')
        self.database = Path(self.directory.name) / 'museum.sqlite3'
        try:
            self.start()
        except BaseException:
            self.directory.cleanup()
            raise
        return self

    def __exit__(self, *exc):
        try:
            self.stop()
        finally:
            self.directory.cleanup()

    def start(self):
        self.server = serve(self.database, port=0, clock=self.clock, hooks=self.hooks)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None

    def restart(self):
        self.stop()
        self.start()

    def request(self, method, path, data=None, *, status=200):
        client = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=15)
        try:
            body = None if data is None else json.dumps(data, ensure_ascii=False).encode('utf-8')
            headers = {} if body is None else {'Content-Type': 'application/json'}
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            payload = json.loads(response.read())
            if response.status != status:
                raise AssertionError(f'{method} {path}: expected HTTP {status}, got {response.status} {payload!r}')
            return payload
        finally:
            client.close()

    def post(self, path, *, status=200, **data):
        return self.request('POST', path, data, status=status)

    def get(self, path, *, status=200):
        return self.request('GET', path, status=status)

    def confirm_seed(self):
        return self.post('/confirm', exhibit=EXHIBIT, revision='R1')

    def confirm_next(self, *, revision='R2', marker='New wing'):
        return self.post('/confirm', exhibit=EXHIBIT, revision=revision, segments=[
            {'name': 'wind', 'zh': '新翼型', 'en': marker},
            {'name': 'air', 'zh': '气流沿观察段通过。', 'en': 'Observe the air.'},
        ])

    def render(self, revision, language, render_id, *, status=200):
        return self.post('/renders', status=status, exhibit=EXHIBIT, revision=revision, language=language, render_id=render_id)

    def publish(self, revision, request_id, *, status=200):
        return self.post('/publications', status=status, exhibit=EXHIBIT, revision=revision, request_id=request_id)

    def first_issue(self):
        self.confirm_seed()
        zh = self.render('R1', 'zh', 'Z1')['page']
        en = self.render('R1', 'en', 'E1')['page']
        issue = self.publish('R1', 'P1')['issue']
        return issue, zh, en

    def open(self, language='zh', *, status=200):
        return self.post('/open', status=status, exhibit=EXHIBIT, language=language)

    def switch(self, session, language, *, status=200):
        return self.post('/switch', status=status, session_id=session, language=language)

    def close(self, period='day-1', *, status=200):
        return self.post('/close', status=status, exhibit=EXHIBIT, period=period)


class MuseumCase(unittest.TestCase):
    def setUp(self):
        self.museum = self.enterContext(MuseumFixture())

    def assert_view(self, result, issue, rendered_page):
        self.assertEqual(result['issue'], issue)
        self.assertEqual(result['session']['issue_id'], issue['issue_id'])
        self.assertEqual(result['page'], {'issue_id': issue['issue_id'], **rendered_page})


def demo():
    with MuseumFixture() as museum:
        original, old_zh, old_en = museum.first_issue()
        session = museum.open()['session']['session_id']
        museum.confirm_next()
        museum.render('R2', 'zh', 'Z2')
        pending = museum.publish('R2', 'P2', status=202)
        previous = museum.open('en')
        if pending['receipt'] is not None or previous['issue'] != original or previous['page']['text'] != old_en['text']:
            raise AssertionError('incomplete issue changed the public edition')
        museum.render('R2', 'en', 'E2')
        successor = museum.publish('R2', 'P2')['issue']
        museum.restart()
        older = museum.switch(session, 'en')
        current = museum.open('en')
        museum.clock.advance_to(1100)
        record = museum.close()
        archived = museum.get(f"/archive/{original['issue_id']}")
        expected = {'revision': 'R1', 'first_line': 'Old wing', 'render_id': 'E1'}
        actual = {
            'revision': older['issue']['revision'],
            'first_line': older['page']['text'].split('\n')[0],
            'render_id': older['page']['provenance']['render_id'],
        }
        downstream_expected = {'current_revision': 'R2', 'archive_en_render': 'E1', 'archive_zh_render': 'Z1'}
        downstream_actual = {
            'current_revision': current['issue']['revision'],
            'archive_en_render': archived['pages']['en']['provenance']['render_id'],
            'archive_zh_render': archived['pages']['zh']['provenance']['render_id'],
        }
        if actual != expected or downstream_actual != downstream_expected:
            raise AssertionError((actual, downstream_actual))
        if older['page'] != {'issue_id': original['issue_id'], **old_en}:
            raise AssertionError('the original English page or source changed')
        if current['issue'] != successor or record['issue_ids'] != [original['issue_id'], successor['issue_id']]:
            raise AssertionError('current edition or closing list is wrong')
        if archived['pages'] != {'zh': old_zh, 'en': old_en}:
            raise AssertionError('archive differs from original delivered pages')
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'V5.first_old_english',
            'input': {'first': ['R1', 'Z1', 'E1'], 'next': ['R2', 'Z2', 'E2'], 'restart_before_switch': True},
            'expected': expected,
            'actual': actual,
            'downstream_expected': downstream_expected,
            'downstream_actual': downstream_actual,
            'code_paths': ['render/handoff.py', 'publication/intake.py', 'reading/switching.py', 'archive/retention.py'],
            'oracle': '旧会话先打开 R1 中文，其原英文首行来自合成稿 Old wing，刊号和两份原件还与第一次 HTTP 实出结果逐项比较。',
        }, ensure_ascii=False))


if __name__ == '__main__':
    demo()
