from dataclasses import dataclass

from guide.catalog import BusinessError, get_exhibit, require_identifier
from guide.drafts import decode_segments, encode_segments, load_draft, save_draft
from guide.segments import BilingualSegment, collect_segments, validate_required_segments


@dataclass(frozen=True)
class ConfirmedEdition:
    exhibit: str
    revision: str
    segments: tuple[BilingualSegment, ...]


def install_edition_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS confirmed_editions (
            exhibit TEXT NOT NULL,
            revision TEXT NOT NULL,
            segments TEXT NOT NULL,
            PRIMARY KEY(exhibit, revision),
            FOREIGN KEY(exhibit, revision) REFERENCES drafts(exhibit, revision)
        )
    ''')


def _get_edition(db, exhibit, revision):
    row = db.execute('''
        SELECT segments FROM confirmed_editions WHERE exhibit = ? AND revision = ?
    ''', (exhibit, revision)).fetchone()
    if row is None:
        return None
    return ConfirmedEdition(exhibit, revision, decode_segments(row['segments']))


def get_confirmed_edition(db, exhibit, revision):
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    edition = _get_edition(db, exhibit, revision)
    if edition is None:
        raise BusinessError('revision_not_confirmed', 404)
    return edition


def confirm(db, exhibit, revision, items=None):
    require_identifier(revision, 'revision')
    with db:
        db.execute('BEGIN IMMEDIATE')
        entry = get_exhibit(db, exhibit)
        existing = _get_edition(db, exhibit, revision)
        if existing is not None:
            if items is not None and collect_segments(items) != existing.segments:
                raise BusinessError('revision_frozen', 409)
            return existing
        if items is None:
            draft = load_draft(db, exhibit, revision)
        else:
            draft = save_draft(db, exhibit, revision, items)
        validate_required_segments(draft.segments, entry.required_segments)
        db.execute('''
            INSERT INTO confirmed_editions(exhibit, revision, segments) VALUES (?, ?, ?)
        ''', (exhibit, revision, encode_segments(draft.segments)))
        db.execute('UPDATE drafts SET frozen = 1 WHERE exhibit = ? AND revision = ?', (exhibit, revision))
        return ConfirmedEdition(exhibit, revision, draft.segments)
