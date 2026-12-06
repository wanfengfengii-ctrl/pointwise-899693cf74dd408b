import json
from pathlib import Path

from guide.catalog import register_exhibit
from guide.drafts import save_draft


def install_seed_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS sample_installation (
            name TEXT PRIMARY KEY
        )
    ''')


def load_exhibit_sample(path):
    with Path(path).open(encoding='utf-8') as stream:
        sample = json.load(stream)
    if not isinstance(sample, dict) or sample.keys() != {'exhibit', 'draft', 'periods'}:
        raise ValueError('invalid exhibit sample')
    if not isinstance(sample['periods'], list) or not sample['periods']:
        raise ValueError('sample requires periods')
    return sample


def install_sample_once(db, path, install_periods):
    with db:
        db.execute('BEGIN IMMEDIATE')
        marker = db.execute('SELECT name FROM sample_installation WHERE name = ?', ('wind-tunnel',)).fetchone()
        if marker is not None:
            return False
        sample = load_exhibit_sample(path)
        exhibit = register_exhibit(db, **sample['exhibit'])
        save_draft(db, exhibit.exhibit, **sample['draft'])
        install_periods(db, exhibit.exhibit, sample['periods'])
        db.execute('INSERT INTO sample_installation(name) VALUES (?)', ('wind-tunnel',))
        return True
