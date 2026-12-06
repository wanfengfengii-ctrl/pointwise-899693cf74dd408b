from dataclasses import asdict, dataclass

from guide.catalog import require_identifier
from render.pages import load_rendered_page


@dataclass(frozen=True)
class RenderReceipt:
    render_id: str
    exhibit: str
    revision: str
    language: str
    station: str
    slot_turn: int
    page_id: str


def install_handoff_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS render_receipts (
            handoff_id INTEGER PRIMARY KEY,
            render_id TEXT NOT NULL UNIQUE,
            exhibit TEXT NOT NULL,
            revision TEXT NOT NULL,
            language TEXT NOT NULL CHECK(language IN ('zh', 'en')),
            station TEXT NOT NULL,
            slot_turn INTEGER NOT NULL CHECK(slot_turn > 0),
            page_id TEXT NOT NULL UNIQUE REFERENCES rendered_pages(page_id),
            FOREIGN KEY(exhibit, revision) REFERENCES confirmed_editions(exhibit, revision)
        )
    ''')
    db.execute('''
        CREATE INDEX IF NOT EXISTS receipts_by_edition
        ON render_receipts(exhibit, revision, language, handoff_id)
    ''')


def record_handoff(db, receipt):
    db.execute('''
        INSERT INTO render_receipts(render_id, exhibit, revision, language, station, slot_turn, page_id)
        VALUES (:render_id, :exhibit, :revision, :language, :station, :slot_turn, :page_id)
    ''', asdict(receipt))


def lookup_render_receipt(db, render_id):
    require_identifier(render_id, 'render_id')
    row = db.execute('''
        SELECT render_id, exhibit, revision, language, station, slot_turn, page_id
        FROM render_receipts WHERE render_id = ?
    ''', (render_id,)).fetchone()
    return RenderReceipt(**dict(row)) if row is not None else None


def read_handoff_page(db, receipt):
    page = load_rendered_page(db, receipt.page_id)
    if page is None:
        return None
    source = page.provenance
    if (source.exhibit, source.revision, source.language, source.station, source.render_id) != (
        receipt.exhibit, receipt.revision, receipt.language, receipt.station, receipt.render_id
    ):
        return None
    return page


def find_delivered_page(db, exhibit, revision, language):
    row = db.execute('''
        SELECT render_id, exhibit, revision, language, station, slot_turn, page_id
        FROM render_receipts WHERE exhibit = ? AND revision = ? AND language = ?
        ORDER BY handoff_id LIMIT 1
    ''', (exhibit, revision, language)).fetchone()
    if row is None:
        return None
    return read_handoff_page(db, RenderReceipt(**dict(row)))
