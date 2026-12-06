from dataclasses import dataclass

from guide.catalog import BusinessError, get_exhibit, require_identifier


@dataclass(frozen=True)
class ExhibitPeriod:
    exhibit: str
    period: str
    starts_at: int
    ends_at: int


def install_period_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS exhibit_periods (
            exhibit TEXT NOT NULL REFERENCES exhibits(exhibit),
            period TEXT NOT NULL,
            starts_at INTEGER NOT NULL,
            ends_at INTEGER NOT NULL CHECK(ends_at > starts_at),
            PRIMARY KEY(exhibit, period)
        )
    ''')


def _load_period(db, exhibit, period):
    row = db.execute('SELECT * FROM exhibit_periods WHERE exhibit = ? AND period = ?', (exhibit, period)).fetchone()
    return ExhibitPeriod(**dict(row)) if row is not None else None


def register_sample_period(db, exhibit, period, starts_at, ends_at):
    get_exhibit(db, exhibit)
    require_identifier(period, 'period')
    if type(starts_at) is not int or type(ends_at) is not int or not (0 <= starts_at < ends_at < 2**63):
        raise BusinessError('invalid_period_range', 400)
    interval = ExhibitPeriod(exhibit, period, starts_at, ends_at)
    existing = _load_period(db, exhibit, period)
    if existing == interval:
        return interval
    if existing is not None:
        raise BusinessError('period_conflict', 409)
    overlap = db.execute('''
        SELECT 1 FROM exhibit_periods WHERE exhibit = ? AND starts_at < ? AND ends_at > ? LIMIT 1
    ''', (exhibit, ends_at, starts_at)).fetchone()
    if overlap is not None:
        raise BusinessError('period_overlap', 409)
    db.execute('INSERT INTO exhibit_periods VALUES (?, ?, ?, ?)', (exhibit, period, starts_at, ends_at))
    return interval


def get_closable_period(db, exhibit, period, now):
    get_exhibit(db, exhibit)
    require_identifier(period, 'period')
    interval = _load_period(db, exhibit, period)
    if interval is None:
        raise BusinessError('period_not_found', 404)
    if now < interval.ends_at:
        raise BusinessError('period_not_closed', 409, ends_at=interval.ends_at)
    return interval
