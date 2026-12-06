from dataclasses import dataclass

from guide.catalog import BusinessError, require_identifier
from guide.editions import get_confirmed_edition
from guide.segments import require_language
from render.handoff import RenderReceipt, lookup_render_receipt, record_handoff
from render.layout import layout_page
from render.pages import RenderedPage, store_rendered_page
from render.provenance import build_page_provenance


@dataclass(frozen=True)
class StationSlot:
    station: str
    turn: int
    page_id: str


def install_station_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS station_slots (
            station TEXT PRIMARY KEY,
            turn INTEGER NOT NULL CHECK(turn > 0),
            page_id TEXT NOT NULL REFERENCES rendered_pages(page_id)
        )
    ''')


def _rotate_slot(db, station, page_id):
    db.execute('''
        INSERT INTO station_slots(station, turn, page_id) VALUES (?, 1, ?)
        ON CONFLICT(station) DO UPDATE SET turn = station_slots.turn + 1, page_id = excluded.page_id
    ''', (station, page_id))
    row = db.execute('SELECT turn FROM station_slots WHERE station = ?', (station,)).fetchone()
    return StationSlot(station, row['turn'], page_id)


def render_page(db, render_id, exhibit, revision, language, *, before_commit=None):
    require_identifier(render_id, 'render_id')
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    require_language(language)
    with db:
        db.execute('BEGIN IMMEDIATE')
        existing = lookup_render_receipt(db, render_id)
        if existing is not None:
            if (exhibit, revision, language) != (existing.exhibit, existing.revision, existing.language):
                raise BusinessError('render_request_conflict', 409)
            return existing
        edition = get_confirmed_edition(db, exhibit, revision)
        layout = layout_page(edition.segments, language)
        station = f'station-{language}'
        source = build_page_provenance(edition, language, station, render_id, layout)
        page = RenderedPage(render_id, layout.text, source)
        store_rendered_page(db, page)
        slot = _rotate_slot(db, station, page.page_id)
        receipt = RenderReceipt(render_id, exhibit, revision, language, slot.station, slot.turn, slot.page_id)
        record_handoff(db, receipt)
        if before_commit is not None:
            before_commit(receipt)
        return receipt
