import json
from dataclasses import asdict, dataclass

from render.provenance import PageProvenance


@dataclass(frozen=True)
class RenderedPage:
    page_id: str
    text: str
    provenance: PageProvenance

    @classmethod
    def from_dict(cls, value):
        return cls(value['page_id'], value['text'], PageProvenance.from_dict(value['provenance']))


def install_page_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS rendered_pages (
            page_id TEXT PRIMARY KEY,
            body TEXT NOT NULL,
            provenance TEXT NOT NULL
        )
    ''')


def store_rendered_page(db, page):
    db.execute('INSERT INTO rendered_pages(page_id, body, provenance) VALUES (?, ?, ?)', (
        page.page_id, page.text, json.dumps(asdict(page.provenance), ensure_ascii=False)
    ))


def load_rendered_page(db, page_id):
    row = db.execute('SELECT body, provenance FROM rendered_pages WHERE page_id = ?', (page_id,)).fetchone()
    if row is None:
        return None
    return RenderedPage(page_id, row['body'], PageProvenance.from_dict(json.loads(row['provenance'])))
