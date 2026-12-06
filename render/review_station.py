"""Run the Chinese sample desk with its own copy of registered render originals."""
import argparse
import http.client
import json
from contextlib import closing
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from guide.catalog import BusinessError
from publication.http import ExhibitRequestHandler, _connect
from render.sample_store import install_sample_schema, read_sample
from render.zh_handoffs import adopt_for_publication, get_handoff_result, install_handoff_desk_schema, post_handoff


def local_address(url):
    parts = urlsplit(url)
    if (parts.scheme != 'http' or parts.hostname != '127.0.0.1' or not parts.port
            or parts.username is not None or parts.path not in ('', '/')
            or parts.query or parts.fragment):
        raise ValueError('expected http://127.0.0.1:PORT')
    return parts.hostname, parts.port


def fetch_original(source, render_id):
    with closing(http.client.HTTPConnection(*source, timeout=4)) as client:
        try:
            client.request('GET', f'/renders/{render_id}')
            response = client.getresponse()
            if response.status == 404:
                raise BusinessError('render_receipt_not_found', 404)
            if response.status != 200:
                raise BusinessError('render_source_unavailable', 503)
            original = json.loads(response.read())
            receipt = original['receipt']
            page = original['page']
            provenance = page['provenance']
            for field in ('render_id', 'exhibit', 'revision', 'language', 'station'):
                if receipt[field] != provenance[field]:
                    raise ValueError('render receipt disagrees with provenance')
            if receipt['render_id'] != render_id or page['page_id'] != receipt['page_id']:
                raise ValueError('unexpected render identity')
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            raise BusinessError('render_source_unavailable', 503) from None
    if receipt['language'] != 'zh':
        raise BusinessError('sample_not_chinese', 409)
    return original


def register_sample(db, source, render_id):
    original = read_sample(db, render_id)
    if original is not None:
        return original
    supplied = fetch_original(source, render_id)
    with db:
        db.execute('BEGIN IMMEDIATE')
        original = read_sample(db, render_id)
        if original is not None:
            if original != supplied:
                raise BusinessError('sample_conflict', 409)
            return original
        db.execute('INSERT INTO review_samples VALUES (?, ?)', (
            render_id, json.dumps(supplied, ensure_ascii=False),
        ))
    return supplied


class ReviewHandler(ExhibitRequestHandler):
    def _post(self, db):
        if self.path == '/render-samples':
            payload = self._body(('render_id',))
            return 200, register_sample(db, self.server.source, payload['render_id'])
        if self.path == '/handoffs':
            payload = self._body(('request_id', 'render_id', 'action'), ('handoff_id',))
            return post_handoff(db, payload)
        if self.path == '/internal/adopt':
            payload = self._body(('request_id', 'exhibit', 'revision'))
            return adopt_for_publication(db, payload)
        raise BusinessError('route_not_found', 404)

    def _get(self, db):
        if self.path == '/ready':
            return 200, {'station': 'station-zh'}
        parts = self.path.split('/')
        if len(parts) == 3 and parts[1] == 'render-samples':
            result = read_sample(db, parts[2])
            if result is None:
                raise BusinessError('sample_not_found', 404)
            return 200, result
        if len(parts) == 3 and parts[1] == 'handoffs':
            status, result = get_handoff_result(db, parts[2])
            return status, result
        raise BusinessError('route_not_found', 404)


def serve(database, *, source_url, port=8766):
    source = local_address(source_url)
    with closing(_connect(database)) as db:
        install_sample_schema(db)
        install_handoff_desk_schema(db)
    server = ThreadingHTTPServer(('127.0.0.1', port), ReviewHandler)
    server.database = database
    server.source = source
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--source-url', required=True)
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    with serve(args.db, source_url=args.source_url, port=args.port) as server:
        print(f'Chinese sample desk on 127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
