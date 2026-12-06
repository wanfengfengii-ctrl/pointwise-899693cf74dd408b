from dataclasses import dataclass

from guide.catalog import BusinessError
from guide.segments import require_language
from publication.eligibility import EligiblePages
from render.pages import load_rendered_page


@dataclass(frozen=True)
class Issue:
    issue_id: int
    exhibit: str
    revision: str
    published_at: int
    zh_page_id: str
    en_page_id: str


def install_issue_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS issues (
            issue_id INTEGER PRIMARY KEY,
            exhibit TEXT NOT NULL,
            revision TEXT NOT NULL,
            published_at INTEGER NOT NULL,
            zh_page_id TEXT NOT NULL REFERENCES rendered_pages(page_id),
            en_page_id TEXT NOT NULL REFERENCES rendered_pages(page_id),
            CHECK(zh_page_id <> en_page_id),
            FOREIGN KEY(exhibit, revision) REFERENCES confirmed_editions(exhibit, revision)
        )
    ''')
    db.execute('CREATE INDEX IF NOT EXISTS issues_by_period ON issues(exhibit, published_at, issue_id)')


def record_issue(db, pages: EligiblePages, published_at):
    zh = pages.zh.provenance
    en = pages.en.provenance
    if (zh.exhibit, zh.revision, zh.language, en.language) != (en.exhibit, en.revision, 'zh', 'en'):
        raise ValueError('invalid issue page pair')
    cursor = db.execute('''
        INSERT INTO issues(exhibit, revision, published_at, zh_page_id, en_page_id)
        VALUES (?, ?, ?, ?, ?)
    ''', (zh.exhibit, zh.revision, published_at, pages.zh.page_id, pages.en.page_id))
    return Issue(cursor.lastrowid, zh.exhibit, zh.revision, published_at, pages.zh.page_id, pages.en.page_id)


def load_issue(db, issue_id):
    row = db.execute('SELECT * FROM issues WHERE issue_id = ?', (issue_id,)).fetchone()
    if row is None:
        raise BusinessError('issue_not_found', 404)
    return Issue(**dict(row))


def read_issue_page(db, issue, language):
    page_id = issue.zh_page_id if require_language(language) == 'zh' else issue.en_page_id
    page = load_rendered_page(db, page_id)
    if page is None or (page.provenance.exhibit, page.provenance.revision, page.provenance.language) != (
        issue.exhibit, issue.revision, language
    ):
        raise BusinessError('issue_page_unavailable', 503, issue_id=issue.issue_id)
    return page


def list_formal_issues(db, exhibit, starts_at, ends_at):
    rows = db.execute('''
        SELECT * FROM issues WHERE exhibit = ? AND published_at >= ? AND published_at < ?
        ORDER BY published_at, issue_id
    ''', (exhibit, starts_at, ends_at))
    return tuple(Issue(**dict(row)) for row in rows)
