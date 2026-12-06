from dataclasses import dataclass, replace
from uuid import uuid4

from guide.catalog import BusinessError, require_identifier
from reading.expiry import calculate_expiry


@dataclass(frozen=True)
class ReadingSession:
    session_id: str
    issue_id: int
    opened_at: int
    expires_at: int
    language: str


def install_session_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS reading_sessions (
            session_id TEXT PRIMARY KEY,
            issue_id INTEGER NOT NULL REFERENCES issues(issue_id),
            opened_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL CHECK(expires_at > opened_at),
            language TEXT NOT NULL CHECK(language IN ('zh', 'en'))
        )
    ''')


def create_session(db, issue_id, language, now):
    session = ReadingSession(uuid4().hex, issue_id, now, calculate_expiry(now), language)
    db.execute('''
        INSERT INTO reading_sessions(session_id, issue_id, opened_at, expires_at, language)
        VALUES (?, ?, ?, ?, ?)
    ''', (session.session_id, session.issue_id, session.opened_at, session.expires_at, session.language))
    return session


def load_session(db, session_id):
    require_identifier(session_id, 'session_id')
    row = db.execute('SELECT * FROM reading_sessions WHERE session_id = ?', (session_id,)).fetchone()
    if row is None:
        raise BusinessError('session_not_found', 404)
    return ReadingSession(**dict(row))


def record_read_language(db, session, language):
    db.execute('UPDATE reading_sessions SET language = ? WHERE session_id = ?', (language, session.session_id))
    return replace(session, language=language)
