"""HTTP link from the publication desk to the independent Chinese recheck desk.

The two desks keep separate SQLite databases and exchange only HTTP messages.
A failed or ambiguous coordination call is reported as ``StationLinkUnavailable``
so the publication request stays at 202 pending instead of adopting blindly.
"""
import http.client
import json
import os
from contextlib import closing
from dataclasses import dataclass
from urllib.parse import urlsplit


DEFAULT_STATION_URL = 'http://127.0.0.1:8766'
ADOPT_PATH = '/internal/adopt'
LINK_TIMEOUT_SECONDS = 10


class StationLinkUnavailable(Exception):
    """The station could not give a definitive adoption answer."""


@dataclass(frozen=True)
class AdoptedHandoff:
    handoff_id: int
    render_id: str
    exhibit: str
    revision: str


def resolve_station_url(station_url):
    return station_url or os.environ.get('RECHECK_STATION_URL') or DEFAULT_STATION_URL


def _connection(station_url):
    parts = urlsplit(resolve_station_url(station_url))
    if parts.scheme != 'http' or not parts.hostname or parts.username is not None \
            or parts.query or parts.fragment or parts.path not in ('', '/'):
        raise StationLinkUnavailable(f'invalid station url: {station_url!r}')
    return http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=LINK_TIMEOUT_SECONDS)


def _post_json(station_url, path, payload):
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    try:
        connection = _connection(station_url)
        with closing(connection):
            connection.request('POST', path, body=body, headers={
                'Content-Type': 'application/json',
                'Content-Length': str(len(body)),
            })
            response = connection.getresponse()
            raw = response.read()
            status = response.status
    except (OSError, http.client.HTTPException) as error:
        raise StationLinkUnavailable(str(error)) from None
    if status != 200:
        raise StationLinkUnavailable(f'station replied {status}')
    try:
        value = json.loads(raw.decode('utf-8'))
    except (UnicodeError, ValueError):
        raise StationLinkUnavailable('station reply was not JSON') from None
    if not isinstance(value, dict):
        raise StationLinkUnavailable('station reply was not an object')
    return value


def adopt_zh_handoff(station_url, publication_request_id, exhibit, revision):
    """Claim the current valid Chinese handoff instance for this edition.

    Returns ``None`` when the desk definitively has no offered instance
    (first offer missing or the only instance was withdrawn and not re-offered).
    Raises ``StationLinkUnavailable`` when ordering/connectivity is unknown.
    """
    reply = _post_json(station_url, ADOPT_PATH, {
        'request_id': publication_request_id,
        'exhibit': exhibit,
        'revision': revision,
    })
    handoff_id = reply.get('handoff_id')
    if handoff_id is None:
        return None
    if type(handoff_id) is not int or handoff_id <= 0:
        raise StationLinkUnavailable('station returned an invalid handoff_id')
    render_id = reply.get('render_id')
    if not isinstance(render_id, str) or not render_id:
        raise StationLinkUnavailable('station returned an invalid render_id')
    return AdoptedHandoff(
        handoff_id=handoff_id,
        render_id=render_id,
        exhibit=reply.get('exhibit', exhibit),
        revision=reply.get('revision', revision),
    )
