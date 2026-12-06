import json
import re
from dataclasses import dataclass


class BusinessError(Exception):
    def __init__(self, code, status, **details):
        super().__init__(code)
        self.code = code
        self.status = status
        self.details = details


def require_identifier(value, field):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value):
        raise BusinessError('invalid_identifier', 400, field=field)
    return value


@dataclass(frozen=True)
class Exhibit:
    exhibit: str
    title: str
    required_segments: tuple[str, ...]


def install_catalog_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS exhibits (
            exhibit TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            required_segments TEXT NOT NULL
        )
    ''')


def get_exhibit(db, exhibit):
    require_identifier(exhibit, 'exhibit')
    row = db.execute('SELECT * FROM exhibits WHERE exhibit = ?', (exhibit,)).fetchone()
    if row is None:
        raise BusinessError('exhibit_not_found', 404)
    return Exhibit(row['exhibit'], row['title'], tuple(json.loads(row['required_segments'])))


def register_exhibit(db, exhibit, title, required_segments):
    require_identifier(exhibit, 'exhibit')
    if not isinstance(title, str) or not title.strip():
        raise BusinessError('invalid_title', 400)
    if not isinstance(required_segments, list) or not required_segments:
        raise BusinessError('invalid_required_segments', 400)
    required = tuple(require_identifier(name, 'required_segments') for name in required_segments)
    if len(set(required)) != len(required):
        raise BusinessError('duplicate_required_segment', 400)
    entry = Exhibit(exhibit, title.strip(), required)
    db.execute('''
        INSERT INTO exhibits(exhibit, title, required_segments) VALUES (?, ?, ?)
        ON CONFLICT(exhibit) DO NOTHING
    ''', (entry.exhibit, entry.title, json.dumps(entry.required_segments)))
    if get_exhibit(db, exhibit) != entry:
        raise BusinessError('exhibit_conflict', 409)
    return entry
