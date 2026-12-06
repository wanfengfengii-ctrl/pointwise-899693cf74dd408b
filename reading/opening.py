from dataclasses import dataclass

from guide.segments import require_language
from publication.current import get_current_issue
from publication.issues import Issue
from reading.page_view import PageView, read_page_view
from reading.sessions import ReadingSession, create_session


@dataclass(frozen=True)
class OpenedIssue:
    issue: Issue
    session: ReadingSession
    page: PageView


def open_issue(db, exhibit, language, *, clock):
    require_language(language)
    with db:
        db.execute('BEGIN IMMEDIATE')
        issue = get_current_issue(db, exhibit)
        page = read_page_view(db, issue, language)
        session = create_session(db, issue.issue_id, language, clock())
        return OpenedIssue(issue, session, page)
