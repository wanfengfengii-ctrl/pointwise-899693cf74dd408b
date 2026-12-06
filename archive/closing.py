from dataclasses import dataclass

from archive.manifests import build_manifest, list_archived_issue_ids, write_manifest
from archive.periods import get_closable_period
from archive.retention import ArchivedPages, preserve_issue_pages
from publication.issues import list_formal_issues, read_issue_page


@dataclass(frozen=True)
class ClosingRecord:
    exhibit: str
    period: str
    closed_at: int
    issue_ids: tuple[int, ...]


def install_closing_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS closing_records (
            exhibit TEXT NOT NULL,
            period TEXT NOT NULL,
            closed_at INTEGER NOT NULL,
            PRIMARY KEY(exhibit, period),
            FOREIGN KEY(exhibit, period) REFERENCES exhibit_periods(exhibit, period)
        )
    ''')


def close_exhibit(db, exhibit, period, *, clock, after_first_page=None):
    with db:
        db.execute('BEGIN IMMEDIATE')
        now = clock()
        interval = get_closable_period(db, exhibit, period, now)
        row = db.execute('''
            SELECT closed_at FROM closing_records WHERE exhibit = ? AND period = ?
        ''', (exhibit, period)).fetchone()
        if row is not None:
            return ClosingRecord(exhibit, period, row['closed_at'], list_archived_issue_ids(db, exhibit, period))
        issues = list_formal_issues(db, exhibit, interval.starts_at, interval.ends_at)
        db.execute('INSERT INTO closing_records VALUES (?, ?, ?)', (exhibit, period, now))
        for issue in issues:
            pages = ArchivedPages(read_issue_page(db, issue, 'zh'), read_issue_page(db, issue, 'en'))
            manifest = build_manifest(interval, issue, pages.zh, pages.en)
            write_manifest(db, manifest)
            preserve_issue_pages(db, manifest, pages, after_first_page=after_first_page)
        return ClosingRecord(exhibit, period, now, tuple(issue.issue_id for issue in issues))
