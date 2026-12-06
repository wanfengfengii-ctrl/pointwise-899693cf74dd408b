import json
from dataclasses import asdict, dataclass

from guide.catalog import BusinessError, get_exhibit, require_identifier
from guide.segments import BilingualSegment, collect_segments


@dataclass(frozen=True)
class Draft:
    exhibit: str
    revision: str
    segments: tuple[BilingualSegment, ...]
    frozen: bool


def install_draft_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS drafts (
            exhibit TEXT NOT NULL REFERENCES exhibits(exhibit),
            revision TEXT NOT NULL,
            segments TEXT NOT NULL,
            frozen INTEGER NOT NULL DEFAULT 0 CHECK(frozen IN (0, 1)),
            PRIMARY KEY(exhibit, revision)
        )
    ''')


def encode_segments(segments):
    return json.dumps([asdict(segment) for segment in segments], ensure_ascii=False)


def decode_segments(value):
    return tuple(BilingualSegment(**segment) for segment in json.loads(value))


def save_draft(db, exhibit, revision, items):
    get_exhibit(db, exhibit)
    require_identifier(revision, 'revision')
    segments = collect_segments(items)
    changed = db.execute('''
        INSERT INTO drafts(exhibit, revision, segments) VALUES (?, ?, ?)
        ON CONFLICT(exhibit, revision) DO UPDATE SET segments = excluded.segments
        WHERE drafts.frozen = 0
    ''', (exhibit, revision, encode_segments(segments)))
    if changed.rowcount != 1:
        raise BusinessError('revision_frozen', 409)
    return Draft(exhibit, revision, segments, False)


def load_draft(db, exhibit, revision):
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    row = db.execute('''
        SELECT segments, frozen FROM drafts WHERE exhibit = ? AND revision = ?
    ''', (exhibit, revision)).fetchone()
    if row is None:
        raise BusinessError('draft_not_found', 404)
    return Draft(exhibit, revision, decode_segments(row['segments']), bool(row['frozen']))
