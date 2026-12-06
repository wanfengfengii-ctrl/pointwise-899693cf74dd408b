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
        return
    with serve_publication(args.db, host=args.host, port=args.port) as server:
        print(f'Publication on {origin(server)}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
