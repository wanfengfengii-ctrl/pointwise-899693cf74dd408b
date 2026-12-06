from guide.catalog import BusinessError, get_exhibit
from publication.issues import load_issue


def install_current_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS current_issues (
            exhibit TEXT PRIMARY KEY REFERENCES exhibits(exhibit),
            issue_id INTEGER NOT NULL REFERENCES issues(issue_id)
        )
    ''')


def get_current_issue(db, exhibit):
    get_exhibit(db, exhibit)
    row = db.execute('SELECT issue_id FROM current_issues WHERE exhibit = ?', (exhibit,)).fetchone()
    if row is None:
        raise BusinessError('no_current_issue', 404)
    return load_issue(db, row['issue_id'])


def set_current_issue(db, issue):
    db.execute('''
        INSERT INTO current_issues(exhibit, issue_id) VALUES (?, ?)
        ON CONFLICT(exhibit) DO UPDATE SET issue_id = excluded.issue_id
    ''', (issue.exhibit, issue.issue_id))
