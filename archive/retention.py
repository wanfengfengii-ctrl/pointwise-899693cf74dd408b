import json
from dataclasses import asdict, dataclass

from guide.catalog import BusinessError
from render.pages import RenderedPage


@dataclass(frozen=True)
class ArchivedPages:
    zh: RenderedPage
    en: RenderedPage


def install_retention_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS archive_pages (
            issue_id INTEGER NOT NULL REFERENCES archive_manifests(issue_id),
            language TEXT NOT NULL CHECK(language IN ('zh', 'en')),
            page TEXT NOT NULL,
            PRIMARY KEY(issue_id, language)
        )
    ''')


def _insert_page(db, issue_id, language, page):
    db.execute('INSERT INTO archive_pages(issue_id, language, page) VALUES (?, ?, ?)', (
        issue_id, language, json.dumps(asdict(page), ensure_ascii=False)
    ))


def preserve_issue_pages(db, manifest, pages, *, after_first_page=None):
    if pages.zh.provenance != manifest.zh_source or pages.en.provenance != manifest.en_source:
        raise ValueError('archive pages disagree with manifest')
    _insert_page(db, manifest.issue_id, 'zh', pages.zh)
    if after_first_page is not None:
        after_first_page(manifest.issue_id)
    _insert_page(db, manifest.issue_id, 'en', pages.en)


def load_preserved_pages(db, manifest):
    rows = db.execute('SELECT language, page FROM archive_pages WHERE issue_id = ?', (manifest.issue_id,))
    pages = {row['language']: RenderedPage.from_dict(json.loads(row['page'])) for row in rows}
    if pages.keys() != {'zh', 'en'} or (
        pages['zh'].provenance != manifest.zh_source or pages['en'].provenance != manifest.en_source
    ):
        raise BusinessError('archive_incomplete', 503, issue_id=manifest.issue_id)
    return ArchivedPages(pages['zh'], pages['en'])
