import argparse
import json
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from archive.closing import close_exhibit, install_closing_schema
from archive.manifests import install_manifest_schema
from archive.periods import install_period_schema, register_sample_period
from archive.retention import install_retention_schema
from archive.retrieval import retrieve_issue
from guide.catalog import BusinessError, install_catalog_schema, register_exhibit
from guide.drafts import install_draft_schema, load_draft, save_draft
from guide.editions import confirm, install_edition_schema
from guide.initialization import install_sample_once, install_seed_schema
from publication.current import install_current_schema
from publication.intake import publication_status, publish_issue
from publication.issues import install_issue_schema
from publication.receipts import install_receipt_schema
from reading.opening import open_issue
from reading.sessions import install_session_schema
from reading.switching import switch_language
from render.handoff import RenderReceipt, install_handoff_schema, lookup_render_receipt, read_handoff_page
from render.pages import install_page_schema
from render.stations import install_station_schema, render_page


SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'wind-tunnel.json'
MAX_REQUEST_BYTES = 128 * 1024


class ReplyLost(Exception):
    pass


class ClosingInterrupted(Exception):
    pass


@dataclass
class ServiceHooks:
    before_render_commit: Callable[[RenderReceipt], None] | None = None
    after_render_commit: Callable[[RenderReceipt], None] | None = None
    after_first_archive_page: Callable[[int], None] | None = None
    station_url: str | None = None


def _wall_time():
    return int(time.time())


def _connect(database):
    db = sqlite3.connect(database, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


def _install_sample_periods(db, exhibit, periods, *, clock):
    base = clock()
    for period in periods:
        register_sample_period(db, exhibit, period['period'], base + period['start_offset'], base + period['end_offset'])


def initialize_service(database, *, clock=_wall_time, sample_path=SAMPLE_PATH):
    with closing(_connect(database)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            for install in (
                install_catalog_schema, install_draft_schema, install_edition_schema, install_seed_schema,
                install_page_schema, install_station_schema, install_handoff_schema,
                install_issue_schema, install_current_schema, install_receipt_schema, install_session_schema,
                install_period_schema, install_closing_schema, install_manifest_schema, install_retention_schema,
            ):
                install(db)
        return install_sample_once(db, sample_path, partial(_install_sample_periods, clock=clock))


class _ExhibitServer(ThreadingHTTPServer):
    def __init__(self, address, database, clock, hooks):
        self.database = database
        self.clock = clock
        self.hooks = hooks
        super().__init__(address, ExhibitRequestHandler)


class ExhibitRequestHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self._dispatch(self._post)

    def do_GET(self):
        self._dispatch(self._get)

    def log_message(self, format, *args):
        return

    def _dispatch(self, handler):
        self.close_connection = True
        try:
            with closing(_connect(self.server.database)) as db:
                status, payload = handler(db)
        except ReplyLost:
            return
        except ClosingInterrupted:
            status, payload = 503, {'error': 'closing_interrupted'}
        except BusinessError as error:
            status, payload = error.status, {'error': error.code, **error.details}
        except sqlite3.OperationalError as error:
            self.log_error('database operation failed: %s', error)
            status, payload = 503, {'error': 'database_unavailable'}
        except sqlite3.DatabaseError as error:
            self.log_error('database integrity failure: %s', error)
            status, payload = 500, {'error': 'database_error'}
        except Exception as error:  # noqa: BLE001 - keep the JSON error contract
            self.log_error('unhandled service failure: %s', error)
            status, payload = 500, {'error': 'internal_error'}
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self, required, optional=()):
        length_header = self.headers.get('Content-Length', '')
        if not re.fullmatch(r'[0-9]{1,9}', length_header):
            raise BusinessError('invalid_content_length', 400)
        length = int(length_header)
        if not 0 < length <= MAX_REQUEST_BYTES:
            raise BusinessError('invalid_body_size', 413)
        try:
            raw = self.rfile.read(length)
            value = json.loads(raw.decode('utf-8'))
        except (UnicodeError, ValueError, RecursionError):
            raise BusinessError('invalid_json', 400) from None
        if not isinstance(value, dict):
            raise BusinessError('invalid_json_object', 400)
        missing = set(required) - value.keys()
        extra = value.keys() - set(required) - set(optional)
        if missing or extra:
            raise BusinessError('invalid_fields', 400, missing=sorted(missing), extra=sorted(extra))
        return value

    def _register(self, db):
        payload = self._body(('exhibit', 'title', 'required_segments'), ('periods',))
        periods = payload.pop('periods', [])
        if not isinstance(periods, list):
            raise BusinessError('invalid_periods', 400)
        with db:
            db.execute('BEGIN IMMEDIATE')
            exhibit = register_exhibit(db, **payload)
            registered = []
            for period in periods:
                if not isinstance(period, dict) or period.keys() != {'period', 'starts_at', 'ends_at'}:
                    raise BusinessError('invalid_period', 400)
                registered.append(asdict(register_sample_period(db, exhibit.exhibit, **period)))
            return 200, {'exhibit': asdict(exhibit), 'periods': registered}

    @staticmethod
    def _render_result(db, receipt):
        page = read_handoff_page(db, receipt)
        if page is None:
            raise BusinessError('render_page_unavailable', 503)
        return 200, {'receipt': asdict(receipt), 'page': asdict(page)}

    def _post(self, db):
        clock = self.server.clock
        hooks = self.server.hooks
        if self.path == '/exhibits':
            return self._register(db)
        if self.path == '/drafts':
            payload = self._body(('exhibit', 'revision', 'segments'))
            with db:
                db.execute('BEGIN IMMEDIATE')
                return 200, asdict(save_draft(db, payload['exhibit'], payload['revision'], payload['segments']))
        if self.path == '/confirm':
            payload = self._body(('exhibit', 'revision'), ('segments', 'recheck_zh'))
            if 'segments' in payload and not isinstance(payload['segments'], list):
                raise BusinessError('invalid_segments', 400)
            recheck_zh = payload.get('recheck_zh', False)
            if not isinstance(recheck_zh, bool):
                raise BusinessError('invalid_recheck_flag', 400, field='recheck_zh')
            return 200, asdict(confirm(
                db, payload['exhibit'], payload['revision'], payload.get('segments'), recheck_zh,
            ))
        if self.path == '/renders':
            payload = self._body(('exhibit', 'revision', 'language', 'render_id'))
            receipt = render_page(db, **payload, before_commit=hooks.before_render_commit)
            if hooks.after_render_commit is not None:
                hooks.after_render_commit(receipt)
            return self._render_result(db, receipt)
        if self.path == '/publications':
            payload = self._body(('exhibit', 'revision', 'request_id'))
            result = publish_issue(
                db, **payload, clock=clock, station_url=hooks.station_url,
            )
            return (202 if result.status == 'pending' else 200), asdict(result)
        if self.path == '/open':
            payload = self._body(('exhibit', 'language'))
            return 200, asdict(open_issue(db, **payload, clock=clock))
        if self.path == '/switch':
            payload = self._body(('session_id', 'language'))
            return 200, asdict(switch_language(db, **payload, clock=clock))
        if self.path == '/close':
            payload = self._body(('exhibit', 'period'))
            return 200, asdict(close_exhibit(db, **payload, clock=clock, after_first_page=hooks.after_first_archive_page))
        raise BusinessError('route_not_found', 404)

    def _get(self, db):
        parts = self.path.split('/')
        if len(parts) == 4 and parts[1] == 'drafts':
            return 200, asdict(load_draft(db, parts[2], parts[3]))
        if len(parts) == 3 and parts[1] == 'renders':
            receipt = lookup_render_receipt(db, parts[2])
            if receipt is None:
                raise BusinessError('render_receipt_not_found', 404)
            return self._render_result(db, receipt)
        if len(parts) == 3 and parts[1] == 'publications':
            result = publication_status(db, parts[2])
            return (202 if result.status == 'pending' else 200), asdict(result)
        if len(parts) == 3 and parts[1] == 'archive':
            if not re.fullmatch(r'[1-9][0-9]{0,18}', parts[2]) or int(parts[2]) >= 2**63:
                raise BusinessError('invalid_issue_id', 400)
            return 200, asdict(retrieve_issue(db, int(parts[2])))
        raise BusinessError('route_not_found', 404)


def serve(database, *, host='127.0.0.1', port=8765, clock=_wall_time, hooks=None):
    initialize_service(database, clock=clock)
    return _ExhibitServer((host, port), database, clock, hooks if hooks is not None else ServiceHooks())


def main():
    parser = argparse.ArgumentParser(description='Local bilingual exhibit guide service')
    parser.add_argument('--db', default='exhibit.sqlite3')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--now', type=int, help='fixed clock second for local request examples')
    args = parser.parse_args()
    clock = _wall_time
    if args.now is not None:
        if not 0 <= args.now < 2**63 - 200:
            parser.error('--now is outside the supported clock range')
        clock = lambda: args.now
    with serve(args.db, port=args.port, clock=clock) as server:
        print(f'Listening at http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
