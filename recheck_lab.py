"""Run the exhibit service or exercise the two V1 desks over loopback."""
import argparse
import http.client
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from exhibit_fixture import EXHIBIT, MuseumFixture
from publication.http import serve as serve_publication
from render.review_station import local_address, serve as serve_station


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def origin(server):
    return f'http://127.0.0.1:{server.server_port}'


@dataclass
class Gate:
    method: str
    path: str
    stage: str
    drop: bool = False
    reached: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)

    def wait(self):
        if not self.reached.wait(5):
            raise AssertionError(f'no {self.method} {self.path} at {self.stage}')


class Wire(ThreadingHTTPServer):
    """A single-use gate on one request or response traveling through this link."""
    def __init__(self, target_url):
        self.target = local_address(target_url)
        self.lock = threading.Lock()
        self.gate = None
        super().__init__(('127.0.0.1', 0), WireHandler)

    def arm(self, method, path, stage, *, drop=False):
        if stage not in ('request', 'response'):
            raise ValueError('stage must be request or response')
        with self.lock:
            if self.gate is not None:
                raise RuntimeError('previous gate has not matched')
            self.gate = Gate(method, path, stage, drop)
            return self.gate

    def intercept(self, method, path, stage):
        with self.lock:
            gate = self.gate
            if gate is None or (method, path, stage) != (gate.method, gate.path, gate.stage):
                return False
            self.gate = None
        gate.reached.set()
        return not gate.release.wait(8) or gate.drop


class WireHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def relay(self):
        self.close_connection = True
        method, path = self.command, self.path
        length = int(self.headers.get('Content-Length', '0'))
        body = self.rfile.read(length) if length else None
        if self.server.intercept(method, path, 'request'):
            return
        skipped = {'connection', 'content-length', 'host', 'transfer-encoding', 'expect', 'keep-alive'}
        headers = {key: value for key, value in self.headers.items() if key.lower() not in skipped}
        try:
            with closing(http.client.HTTPConnection(*self.server.target, timeout=10)) as peer:
                peer.request(method, path, body=body, headers=headers)
                reply = peer.getresponse()
                status, content, downstream = reply.status, reply.read(), reply.getheaders()
        except (OSError, http.client.HTTPException):
            return
        if self.server.intercept(method, path, 'response'):
            return
        self.send_response(status)
        for key, value in downstream:
            if key.lower() not in skipped | {'server', 'date'}:
                self.send_header(key, value)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = relay
    do_POST = relay
    do_PUT = relay
    do_PATCH = relay
    do_DELETE = relay


def request(server, route, payload=None):
    with closing(http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=15)) as client:
        if payload is None:
            client.request('GET', route)
        else:
            body = json.dumps(payload).encode('utf-8')
            client.request('POST', route, body=body, headers={'Content-Type': 'application/json'})
        response = client.getresponse()
        return response.status, json.loads(response.read())


def check():
    with MuseumFixture() as museum:
        issue, _, original_en = museum.first_issue()
        session = museum.open()['session']['session_id']
        museum.confirm_next()
        desk_db = museum.database.with_name('review.sqlite3')
        with running(Wire(origin(museum.server))) as wire:
            dropped = wire.arm('POST', '/renders', 'response', drop=True)
            with ThreadPoolExecutor(max_workers=1) as client:
                job = client.submit(request, wire, '/renders', {
                    'render_id': 'Z2', 'exhibit': EXHIBIT, 'revision': 'R2', 'language': 'zh',
                })
                try:
                    dropped.wait()
                    original = museum.get('/renders/Z2')
                finally:
                    dropped.release.set()
                try:
                    job.result(timeout=15)
                except http.client.RemoteDisconnected:
                    pass
                else:
                    raise AssertionError('the already committed render reply reached the caller')

            with running(serve_station(desk_db, source_url=origin(wire), port=0)) as desk:
                held = wire.arm('GET', '/renders/Z2', 'request')
                with ThreadPoolExecutor(max_workers=1) as client:
                    job = client.submit(request, desk, '/render-samples', {'render_id': 'Z2'})
                    try:
                        held.wait()
                        if request(desk, '/render-samples/Z2')[0] != 404:
                            raise AssertionError('the unreceived page was already present at the desk')
                    finally:
                        held.release.set()
                    if job.result(timeout=15) != (200, original):
                        raise AssertionError('the desk did not receive the unchanged original')

        museum.stop()
        with running(serve_station(desk_db, source_url=origin(wire), port=0)) as desk:
            if request(desk, '/render-samples/Z2') != (200, original):
                raise AssertionError('desk restart lost the original while publication was stopped')
        museum.start()
        museum.publish('R2', 'P2', status=202)
        museum.render('R2', 'en', 'E2')
        successor = museum.publish('R2', 'P2')['issue']
        prior = museum.switch(session, 'en')
        if successor['zh_page_id'] != 'Z2' or successor['en_page_id'] != 'E2':
            raise AssertionError('ordinary publication depended on the stopped desk')
        if prior['issue'] != issue or prior['page'] != {'issue_id': issue['issue_id'], **original_en}:
            raise AssertionError('the old visitor left the original publication')
        print(json.dumps({'registered_original': original['receipt'], 'ordinary_issue': successor,
                          'old_session_issue': prior['issue']['issue_id']}, ensure_ascii=False))


def check_recheck():
    """Drive the RECHECK.md live replay through both HTTP ends.

    Phase 1 follows the documented R1->R2 withdraw/re-offer script with a real
    publication stop in between; phase 2 arranges an adopted instance whose
    reply is held back and proves the late withdraw gets 409 while the original
    publication number resumes to the same formal receipt.  Every business
    result is checked over loopback HTTP; an assertion failure exits nonzero.
    """
    segments = [
        {'name': 'wind', 'zh': '新翼型', 'en': 'New wing'},
        {'name': 'air', 'zh': '气流通过观察段。', 'en': 'Air passes the test section.'},
    ]

    # ---- Phase 1: withdraw first, re-offer with the same render number ----
    with MuseumFixture() as museum:
        issue1, old_zh, old_en = museum.first_issue()
        old_session = museum.open('zh')['session']['session_id']
        confirmed = museum.post('/confirm', exhibit=EXHIBIT, revision='R2',
                                recheck_zh=True, segments=segments)
        if confirmed.get('recheck_zh') is not True:
            raise AssertionError('R2 confirm did not enable recheck_zh')
        z2 = museum.render('R2', 'zh', 'Z2')['page']
        desk_db = museum.database.with_name('review-recheck.sqlite3')

        desk_server = serve_station(desk_db, source_url=origin(museum.server), port=0)
        with running(desk_server) as desk:
            sample_status, sample = request(desk, '/render-samples', {'render_id': 'Z2'})
            if sample_status != 200 or sample != museum.get('/renders/Z2'):
                raise AssertionError('desk did not register the unchanged Z2 original')

            status, o1 = request(desk, '/handoffs', {
                'request_id': 'O1', 'render_id': 'Z2', 'action': 'offer',
            })
            if status != 200 or o1.get('status') != 'offered':
                raise AssertionError(f'first offer failed: {status} {o1!r}')
            h1 = o1['handoff_id']

            pending = museum.publish('R2', 'P2', status=202)
            if pending['status'] != 'pending' or pending['issue'] is not None or pending['receipt'] is not None:
                raise AssertionError('P2 must stay pending before English is ready')

            # Disconnect the publication desk, then withdraw H1 at the Chinese desk.
            museum.stop()
            status, w1 = request(desk, '/handoffs', {
                'request_id': 'W1', 'render_id': 'Z2', 'action': 'withdraw', 'handoff_id': h1,
            })
            if status != 200 or w1.get('status') != 'withdrawn' or w1.get('handoff_id') != h1:
                raise AssertionError(f'withdraw H1 failed: {status} {w1!r}')
            if request(desk, '/handoffs/O1') != (200, o1):
                raise AssertionError('the historical first offer result changed')

            museum.start()
            museum.hooks.station_url = origin(desk)
            e2 = museum.render('R2', 'en', 'E2')['page']

            still_pending = museum.publish('R2', 'P2', status=202)
            if still_pending == pending and still_pending['status'] != 'pending':
                raise AssertionError('P2 advanced without a valid Chinese instance')
            if museum.get('/publications/P2', status=202) != pending:
                raise AssertionError('GET /publications/P2 must not advance the request')

            status, o2 = request(desk, '/handoffs', {
                'request_id': 'O2', 'render_id': 'Z2', 'action': 'offer', 'handoff_id': h1,
            })
            if status != 200 or o2.get('status') != 'offered':
                raise AssertionError(f're-offer failed: {status} {o2!r}')
            h2 = o2['handoff_id']
            if h2 == h1 or o2.get('replaces_handoff_id') != h1:
                raise AssertionError('re-offer must yield a new instance replacing H1')

            result = museum.publish('R2', 'P2')
            if result['status'] != 'published':
                raise AssertionError(f'P2 did not publish after re-offer: {result!r}')
            issue2 = result['issue']
            receipt = result['receipt']
            if (issue2['zh_page_id'], issue2['en_page_id']) != ('Z2', 'E2'):
                raise AssertionError('formal issue must keep the two original render page ids')
            if receipt.get('zh_handoff_id') != h2:
                raise AssertionError(f'first receipt must adopt H2 ({h2}), got {receipt}')
            if museum.get('/publications/P2') != result or museum.publish('R2', 'P2') != result:
                raise AssertionError('P2 replay must return the same formal result')

            prior = museum.switch(old_session, 'en')
            if prior['issue']['issue_id'] != issue1['issue_id']:
                raise AssertionError('old visitor moved off the R1 publication')
            if prior['page'] != {'issue_id': issue1['issue_id'], **old_en}:
                raise AssertionError('old session English page changed')

        # Restart both ends from their independent databases and re-collect.
        museum.restart()
        desk_server = serve_station(desk_db, source_url=origin(museum.server), port=0)
        with running(desk_server) as desk2:
            museum.hooks.station_url = origin(desk2)
            for request_id, original in (('O1', o1), ('W1', w1), ('O2', o2)):
                status, stored = request(desk2, f'/handoffs/{request_id}')
                if status != 200 or stored != original:
                    raise AssertionError(f'handed result {request_id} did not survive restart: {status} {stored!r}')
            if museum.get('/publications/P2') != result or museum.publish('R2', 'P2') != result:
                raise AssertionError('P2 formal result did not survive restart')
            prior = museum.switch(old_session, 'en')
            if prior['issue']['issue_id'] != issue1['issue_id']:
                raise AssertionError('old session lost its R1 binding after restart')

        museum.clock.advance_to(1100)
        record = museum.close()
        if record['issue_ids'] != [issue1['issue_id'], issue2['issue_id']]:
            raise AssertionError(f'closing list wrong: {record["issue_ids"]}')
        archived = museum.get(f"/archive/{issue2['issue_id']}")
        if archived['pages'] != {'zh': z2, 'en': e2}:
            raise AssertionError('archive does not preserve the adopted original pages')
        phase1 = {
            'case_id': 'V6.recheck_withdraw_reoffer',
            'h1': h1, 'h2': h2, 'issue_ids': record['issue_ids'],
            'zh_page': issue2['zh_page_id'], 'en_page': issue2['en_page_id'],
            'adopted_handoff': receipt['zh_handoff_id'],
        }
        print('RECHECK_SCENARIO ' + json.dumps(phase1, ensure_ascii=False))

    # ---- Phase 2: adoption committed, reply lost; late withdraw is 409 ----
    with MuseumFixture() as museum:
        museum.post('/confirm', exhibit=EXHIBIT, revision='R2', recheck_zh=True, segments=segments)
        museum.render('R2', 'zh', 'Z2')
        museum.render('R2', 'en', 'E2')
        desk_db = museum.database.with_name('review-race.sqlite3')
        desk_server = serve_station(desk_db, source_url=origin(museum.server), port=0)
        with running(desk_server) as desk:
            if request(desk, '/render-samples', {'render_id': 'Z2'})[0] != 200:
                raise AssertionError('race phase sample registration failed')
            status, o1 = request(desk, '/handoffs', {
                'request_id': 'O1', 'render_id': 'Z2', 'action': 'offer',
            })
            if status != 200:
                raise AssertionError(f'race phase offer failed: {o1!r}')
            h1 = o1['handoff_id']

            with running(Wire(origin(desk))) as wire:
                museum.hooks.station_url = origin(wire)
                dropped = wire.arm('POST', '/internal/adopt', 'response', drop=True)
                with ThreadPoolExecutor(max_workers=1) as client:
                    job = client.submit(museum.publish, 'R2', 'P2', status=202)
                    try:
                        dropped.wait()
                        status, rejected = request(desk, '/handoffs', {
                            'request_id': 'W1', 'render_id': 'Z2',
                            'action': 'withdraw', 'handoff_id': h1,
                        })
                        if status != 409 or rejected.get('error') != 'handoff_already_adopted':
                            raise AssertionError(f'adopted instance withdraw must be 409: {status} {rejected!r}')
                    finally:
                        dropped.release.set()
                    lost = job.result(timeout=15)
                if lost['status'] != 'pending':
                    raise AssertionError(f'lost adoption reply must leave P2 pending: {lost!r}')

            museum.hooks.station_url = origin(desk)
            result = museum.publish('R2', 'P2')
            if result['status'] != 'published' or result['receipt']['zh_handoff_id'] != h1:
                raise AssertionError(f'replayed P2 must adopt the committed H1: {result!r}')
            if museum.get('/publications/P2') != result:
                raise AssertionError('GET P2 after race differs from the replay result')
            status, again = request(desk, '/handoffs', {
                'request_id': 'W1b', 'render_id': 'Z2', 'action': 'withdraw', 'handoff_id': h1,
            })
            if status != 409:
                raise AssertionError(f'second withdraw of adopted H1 must be 409: {status} {again!r}')
            print('RECHECK_SCENARIO ' + json.dumps({
                'case_id': 'V7.adopt_first_withdraw_409',
                'adopted_handoff': h1,
                'issue_id': result['issue']['issue_id'],
                'withdraw_status': status,
            }, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('check')
    start = commands.add_parser('serve')
    start.add_argument('--host', choices=['127.0.0.1'], required=True)
    start.add_argument('--port', type=int, required=True)
    start.add_argument('--db', default='exhibit.sqlite3')
    args = parser.parse_args()
    if args.command == 'check':
        check()
        check_recheck()
        return
    with serve_publication(args.db, host=args.host, port=args.port) as server:
        print(f'Publication on {origin(server)}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
