from dataclasses import dataclass

from guide.catalog import BusinessError, require_identifier
from guide.editions import get_confirmed_edition


@dataclass(frozen=True)
class PublicationRequest:
    request_id: str
    exhibit: str
    revision: str
    accepted_at: int
    issue_id: int | None
    receipt_id: str | None
    zh_handoff_id: int | None = None


@dataclass(frozen=True)
class PublicationReceipt:
    request_id: str
    receipt_id: str
    issue_id: int
    published_at: int
    zh_handoff_id: int | None = None


def install_receipt_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS publication_requests (
            request_id TEXT PRIMARY KEY,
            exhibit TEXT NOT NULL,
            revision TEXT NOT NULL,
            accepted_at INTEGER NOT NULL,
            issue_id INTEGER UNIQUE REFERENCES issues(issue_id),
            receipt_id TEXT UNIQUE,
            zh_handoff_id INTEGER,
            CHECK((issue_id IS NULL) = (receipt_id IS NULL)),
            FOREIGN KEY(exhibit, revision) REFERENCES confirmed_editions(exhibit, revision)
        )
    ''')
    columns = {row['name'] for row in db.execute('PRAGMA table_info(publication_requests)')}
    if 'zh_handoff_id' not in columns:
        db.execute('ALTER TABLE publication_requests ADD COLUMN zh_handoff_id INTEGER')


def load_publication_request(db, request_id):
    require_identifier(request_id, 'request_id')
    row = db.execute('SELECT * FROM publication_requests WHERE request_id = ?', (request_id,)).fetchone()
    return PublicationRequest(**dict(row)) if row is not None else None


def accept_request(db, request_id, exhibit, revision, accepted_at):
    existing = load_publication_request(db, request_id)
    if existing is not None:
        if (existing.exhibit, existing.revision) != (exhibit, revision):
            raise BusinessError('publication_request_conflict', 409)
        return existing
    get_confirmed_edition(db, exhibit, revision)
    db.execute('''
        INSERT INTO publication_requests(request_id, exhibit, revision, accepted_at) VALUES (?, ?, ?, ?)
    ''', (request_id, exhibit, revision, accepted_at))
    return PublicationRequest(request_id, exhibit, revision, accepted_at, None, None)


def record_first_receipt(db, request, issue, zh_handoff_id=None):
    receipt = PublicationReceipt(
        request.request_id, f'P-{issue.issue_id}', issue.issue_id, issue.published_at, zh_handoff_id,
    )
    result = db.execute('''
        UPDATE publication_requests SET issue_id = ?, receipt_id = ?, zh_handoff_id = ?
        WHERE request_id = ? AND issue_id IS NULL
    ''', (receipt.issue_id, receipt.receipt_id, zh_handoff_id, request.request_id))
    if result.rowcount != 1:
        raise RuntimeError('publication already has a first receipt')
    return receipt
