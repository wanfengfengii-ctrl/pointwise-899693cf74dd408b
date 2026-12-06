import json
from dataclasses import asdict, dataclass

from render.provenance import PageProvenance


@dataclass(frozen=True)
class ArchivedIssueManifest:
    issue_id: int
    exhibit: str
    period: str
    revision: str
    published_at: int
    zh_source: PageProvenance
    en_source: PageProvenance


def install_manifest_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS archive_manifests (
            issue_id INTEGER PRIMARY KEY REFERENCES issues(issue_id),
            exhibit TEXT NOT NULL,
            period TEXT NOT NULL,
            revision TEXT NOT NULL,
            published_at INTEGER NOT NULL,
            zh_source TEXT NOT NULL,
            en_source TEXT NOT NULL,
            FOREIGN KEY(exhibit, period) REFERENCES closing_records(exhibit, period)
        )
    ''')
    db.execute('''
        CREATE INDEX IF NOT EXISTS manifests_by_period
        ON archive_manifests(exhibit, period, published_at, issue_id)
    ''')


def build_manifest(period, issue, zh, en):
    if period.exhibit != issue.exhibit or not period.starts_at <= issue.published_at < period.ends_at:
        raise ValueError('issue is outside archive period')
    return ArchivedIssueManifest(
        issue.issue_id, issue.exhibit, period.period, issue.revision, issue.published_at,
        zh.provenance, en.provenance,
    )


def write_manifest(db, manifest):
    db.execute('''
        INSERT INTO archive_manifests(issue_id, exhibit, period, revision, published_at, zh_source, en_source)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        manifest.issue_id, manifest.exhibit, manifest.period, manifest.revision, manifest.published_at,
        json.dumps(asdict(manifest.zh_source), ensure_ascii=False),
        json.dumps(asdict(manifest.en_source), ensure_ascii=False),
    ))


def load_manifest(db, issue_id):
    row = db.execute('SELECT * FROM archive_manifests WHERE issue_id = ?', (issue_id,)).fetchone()
    if row is None:
        return None
    fields = dict(row)
    for name in ('zh_source', 'en_source'):
        fields[name] = PageProvenance.from_dict(json.loads(fields[name]))
    return ArchivedIssueManifest(**fields)


def list_archived_issue_ids(db, exhibit, period):
    rows = db.execute('''
        SELECT issue_id FROM archive_manifests WHERE exhibit = ? AND period = ? ORDER BY published_at, issue_id
    ''', (exhibit, period))
    return tuple(row['issue_id'] for row in rows)
