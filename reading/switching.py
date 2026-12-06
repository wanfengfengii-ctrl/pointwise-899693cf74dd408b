from guide.catalog import BusinessError
from guide.segments import require_language
from publication.issues import load_issue
from reading.expiry import session_is_expired
from reading.opening import OpenedIssue
from reading.page_view import read_page_view
from reading.sessions import load_session, record_read_language


def switch_language(db, session_id, language, *, clock):
    require_language(language)
    with db:
        db.execute('BEGIN IMMEDIATE')
        session = load_session(db, session_id)
        if session_is_expired(session.expires_at, clock()):
            raise BusinessError('session_expired', 410, expires_at=session.expires_at)
        issue = load_issue(db, session.issue_id)
        page = read_page_view(db, issue, language)
        session = record_read_language(db, session, language)
        return OpenedIssue(issue, session, page)
