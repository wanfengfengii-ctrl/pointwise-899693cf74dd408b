"""Persistent copy of registered Chinese render originals at the sample desk."""
import json

from guide.catalog import require_identifier


SAMPLE_TABLE = 'review_samples'


def install_sample_schema(db):
    db.execute(f'CREATE TABLE IF NOT EXISTS {SAMPLE_TABLE} (render_id TEXT PRIMARY KEY, original TEXT NOT NULL)')


def read_sample(db, render_id):
    require_identifier(render_id, 'render_id')
    row = db.execute(f'SELECT original FROM {SAMPLE_TABLE} WHERE render_id = ?', (render_id,)).fetchone()
    return json.loads(row['original']) if row is not None else None
