from dataclasses import dataclass

from guide.catalog import BusinessError, get_exhibit, require_identifier
from guide.drafts import decode_segments, encode_segments, load_draft, save_draft
from guide.segments import BilingualSegment, collect_segments, validate_required_segments


@dataclass(frozen=True)
class ConfirmedEdition:
    exhibit: str
    revision: str
    segments: tuple[BilingualSegment, ...]
    recheck_zh: bool = False


def install_edition_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS confirmed_editions (
            exhibit TEXT NOT NULL,
            revision TEXT NOT NULL,
            segments TEXT NOT NULL,
            recheck_zh INTEGER NOT NULL DEFAULT 0 CHECK(recheck_zh IN (0, 1)),
            PRIMARY KEY(exhibit, revision),
            FOREIGN KEY(exhibit, revision) REFERENCES drafts(exhibit, revision)
        )
    ''')
    columns = {row['name'] for row in db.execute('PRAGMA table_info(confirmed_editions)')}
    if 'recheck_zh' not in columns:
        db.execute('ALTER TABLE confirmed_editions ADD COLUMN recheck_zh INTEGER NOT NULL DEFAULT 0')


def _get_edition(db, exhibit, revision):
    row = db.execute('''
        SELECT segments, recheck_zh FROM confirmed_editions
        WHERE exhibit = ? AND revision = ?
    ''', (exhibit, revision)).fetchone()
    if row is None:
        return None
    return ConfirmedEdition(exhibit, revision, decode_segments(row['segments']), bool(row['recheck_zh']))


def get_confirmed_edition(db, exhibit, revision):
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    edition = _get_edition(db, exhibit, revision)
    if edition is None:
        raise BusinessError('revision_not_confirmed', 404)
    return edition


def _publication_request_accepted(db, exhibit, revision):
    marker = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'publication_requests'"
    ).fetchone()
    if marker is None:
        return False
    row = db.execute('''
        SELECT 1 FROM publication_requests
        WHERE exhibit = ? AND revision = ? LIMIT 1
    ''', (exhibit, revision)).fetchone()
    return row is not None


def confirm(db, exhibit, revision, items=None, recheck_zh=False):
    require_identifier(revision, 'revision')
    if not isinstance(recheck_zh, bool):
        raise BusinessError('invalid_recheck_flag', 400, field='recheck_zh')
    with db:
        db.execute('BEGIN IMMEDIATE')
        entry = get_exhibit(db, exhibit)
        existing = _get_edition(db, exhibit, revision)
        if existing is not None:
            if items is not None and collect_segments(items) != existing.segments:
                raise BusinessError('revision_frozen', 409)
            if recheck_zh and not existing.recheck_zh:
                if _publication_request_accepted(db, exhibit, revision):
                    raise BusinessError('recheck_enable_after_request', 409,
                                        exhibit=exhibit, revision=revision)
                db.execute('''
                    UPDATE confirmed_editions SET recheck_zh = 1
                    WHERE exhibit = ? AND revision = ? AND recheck_zh = 0
                ''', (exhibit, revision))
                return ConfirmedEdition(exhibit, revision, existing.segments, True)
            if not recheck_zh and existing.recheck_zh:
                raise BusinessError('recheck_mode_conflict', 409,
                                    exhibit=exhibit, revision=revision)
            return existing
        if items is None:
            draft = load_draft(db, exhibit, revision)
        else:
            draft = save_draft(db, exhibit, revision, items)
        validate_required_segments(draft.segments, entry.required_segments)
        db.execute('''
            INSERT INTO confirmed_editions(exhibit, revision, segments, recheck_zh)
            VALUES (?, ?, ?, ?)
        ''', (exhibit, revision, encode_segments(draft.segments), 1 if recheck_zh else 0))
        db.execute('UPDATE drafts SET frozen = 1 WHERE exhibit = ? AND revision = ?', (exhibit, revision))
        return ConfirmedEdition(exhibit, revision, draft.segments, recheck_zh)
