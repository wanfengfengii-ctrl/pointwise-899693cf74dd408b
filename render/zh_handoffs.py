"""Chinese recheck handoff instances kept in the sample desk's own database.

A recheck chain for one confirmed revision is strictly:

* ``offer`` (first submission) creates instance H1;
* ``withdraw`` on an offered instance marks it withdrawn;
* one ``offer`` referencing that withdrawn instance (same render original)
  creates the successor H2.

The publication desk claims the current offered instance through
``adopt_for_publication``; once claimed the instance is ``adopted`` and a
withdraw must fail with 409.  All state transitions are local SQLite
transactions on this desk; the publication desk never touches this database.
"""
import json
import time
from dataclasses import asdict, dataclass

from guide.catalog import BusinessError, require_identifier
from render.sample_store import read_sample


ACTION_OFFER = 'offer'
ACTION_WITHDRAW = 'withdraw'

STATE_OFFERED = 'offered'
STATE_WITHDRAWN = 'withdrawn'
STATE_ADOPTED = 'adopted'


@dataclass(frozen=True)
class HandoffOutcome:
    request_id: str
    status: str
    handoff_id: int
    render_id: str
    exhibit: str
    revision: str
    replaces_handoff_id: int | None = None


def install_handoff_desk_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS handoff_instances (
            handoff_id INTEGER PRIMARY KEY AUTOINCREMENT,
            offer_request_id TEXT NOT NULL,
            render_id TEXT NOT NULL,
            exhibit TEXT NOT NULL,
            revision TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('offered', 'withdrawn', 'adopted')),
            replaces_handoff_id INTEGER REFERENCES handoff_instances(handoff_id),
            created_at INTEGER NOT NULL,
            resolved_at INTEGER,
            resolved_by TEXT,
            replaced_by INTEGER REFERENCES handoff_instances(handoff_id)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS handoff_requests (
            request_id TEXT PRIMARY KEY,
            action TEXT NOT NULL CHECK(action IN ('offer', 'withdraw')),
            render_id TEXT NOT NULL,
            ref_handoff_id INTEGER,
            status_code INTEGER NOT NULL,
            result TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
    ''')
    db.execute('CREATE INDEX IF NOT EXISTS handoff_instances_edition ON handoff_instances(exhibit, revision, handoff_id)')


def _now():
    return int(time.time())


def _load_request(db, request_id):
    row = db.execute('SELECT * FROM handoff_requests WHERE request_id = ?', (request_id,)).fetchone()
    return dict(row) if row is not None else None


def _load_instance(db, handoff_id):
    row = db.execute('SELECT * FROM handoff_instances WHERE handoff_id = ?', (handoff_id,)).fetchone()
    return dict(row) if row is not None else None


def _sample_identity(db, render_id):
    """Return (exhibit, revision) of the registered Chinese sample original."""
    original = read_sample(db, render_id)
    if original is None:
        raise BusinessError('render_sample_not_found', 404, render_id=render_id)
    receipt = original.get('receipt') or {}
    if receipt.get('language') != 'zh':
        raise BusinessError('sample_not_chinese', 409, render_id=render_id)
    exhibit, revision = receipt.get('exhibit'), receipt.get('revision')
    if not isinstance(exhibit, str) or not isinstance(revision, str):
        raise BusinessError('sample_identity_invalid', 409, render_id=render_id)
    return exhibit, revision


def _store_request(db, outcome, status_code=200, *, action, render_id, ref_handoff_id):
    db.execute('''
        INSERT INTO handoff_requests(
            request_id, action, render_id, ref_handoff_id, status_code, result, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (
        outcome.request_id, action, render_id, ref_handoff_id, status_code,
        json.dumps(asdict(outcome), ensure_ascii=False), _now(),
    ))


def _replay_request(db, stored, action, render_id, ref_handoff_id):
    if (stored['action'], stored['render_id'], stored['ref_handoff_id']) != (
        action, render_id, ref_handoff_id,
    ):
        raise BusinessError('handoff_request_conflict', 409, request_id=stored['request_id'])
    return stored['status_code'], json.loads(stored['result'])


def post_handoff(db, payload):
    request_id = payload['request_id']
    render_id = payload['render_id']
    action = payload['action']
    ref = payload.get('handoff_id')
    require_identifier(request_id, 'request_id')
    require_identifier(render_id, 'render_id')
    if action not in (ACTION_OFFER, ACTION_WITHDRAW):
        raise BusinessError('invalid_handoff_action', 400, action=action)
    if ref is not None and (type(ref) is not int or ref <= 0):
        raise BusinessError('invalid_handoff_id', 400, field='handoff_id')
    if action == ACTION_WITHDRAW and ref is None:
        raise BusinessError('missing_handoff_id', 400, field='handoff_id')

    with db:
        db.execute('BEGIN IMMEDIATE')
        stored = _load_request(db, request_id)
        if stored is not None:
            return _replay_request(db, stored, action, render_id, ref)

        if action == ACTION_WITHDRAW:
            outcome = _withdraw(db, request_id, render_id, ref)
        else:
            outcome = _offer(db, request_id, render_id, ref)
        _store_request(
            db, outcome, action=action, render_id=render_id, ref_handoff_id=ref,
        )
        return 200, asdict(outcome)


def _withdraw(db, request_id, render_id, handoff_id):
    instance = _load_instance(db, handoff_id)
    if instance is None:
        raise BusinessError('handoff_not_found', 404, handoff_id=handoff_id)
    if instance['render_id'] != render_id:
        raise BusinessError('handoff_render_mismatch', 409, handoff_id=handoff_id)
    if instance['state'] == STATE_ADOPTED:
        raise BusinessError('handoff_already_adopted', 409, handoff_id=handoff_id)
    if instance['state'] == STATE_WITHDRAWN:
        raise BusinessError('handoff_already_withdrawn', 409, handoff_id=handoff_id)
    db.execute('''
        UPDATE handoff_instances SET state = ?, resolved_at = ?, resolved_by = ?
        WHERE handoff_id = ? AND state = ?
    ''', (STATE_WITHDRAWN, _now(), request_id, handoff_id, STATE_OFFERED))
    return HandoffOutcome(
        request_id=request_id, status=STATE_WITHDRAWN, handoff_id=handoff_id,
        render_id=instance['render_id'], exhibit=instance['exhibit'], revision=instance['revision'],
    )


def _offer(db, request_id, render_id, ref_handoff_id):
    exhibit, revision = _sample_identity(db, render_id)
    if ref_handoff_id is None:
        root = db.execute('''
            SELECT handoff_id FROM handoff_instances
            WHERE exhibit = ? AND revision = ? ORDER BY handoff_id LIMIT 1
        ''', (exhibit, revision)).fetchone()
        if root is not None:
            raise BusinessError('handoff_chain_exists', 409, exhibit=exhibit, revision=revision)
        cursor = db.execute('''
            INSERT INTO handoff_instances(
                offer_request_id, render_id, exhibit, revision, state, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
        ''', (request_id, render_id, exhibit, revision, STATE_OFFERED, _now()))
        handoff_id = cursor.lastrowid
        return HandoffOutcome(request_id, STATE_OFFERED, handoff_id, render_id, exhibit, revision)

    reference = _load_instance(db, ref_handoff_id)
    if reference is None:
        raise BusinessError('handoff_not_found', 404, handoff_id=ref_handoff_id)
    if reference['state'] != STATE_WITHDRAWN:
        raise BusinessError('handoff_not_withdrawn', 409, handoff_id=ref_handoff_id, state=reference['state'])
    if reference['replaced_by'] is not None:
        raise BusinessError('recheck_reoffer_limit', 409, handoff_id=ref_handoff_id)
    if (reference['exhibit'], reference['revision']) != (exhibit, revision):
        raise BusinessError('handoff_cross_revision', 409,
                            reference={'exhibit': reference['exhibit'], 'revision': reference['revision']},
                            sample={'exhibit': exhibit, 'revision': revision})
    if reference['render_id'] != render_id:
        raise BusinessError('handoff_render_mismatch', 409,
                            expected=reference['render_id'], received=render_id)
    reoffers = db.execute('''
        SELECT COUNT(*) AS n FROM handoff_instances
        WHERE exhibit = ? AND revision = ? AND replaces_handoff_id IS NOT NULL
    ''', (exhibit, revision)).fetchone()['n']
    if reoffers:
        raise BusinessError('recheck_reoffer_limit', 409, exhibit=exhibit, revision=revision)

    cursor = db.execute('''
        INSERT INTO handoff_instances(
            offer_request_id, render_id, exhibit, revision, state,
            replaces_handoff_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (request_id, render_id, exhibit, revision, STATE_OFFERED, ref_handoff_id, _now()))
    new_id = cursor.lastrowid
    db.execute('''
        UPDATE handoff_instances SET replaced_by = ? WHERE handoff_id = ?
    ''', (new_id, ref_handoff_id))
    return HandoffOutcome(
        request_id=request_id, status=STATE_OFFERED, handoff_id=new_id,
        render_id=render_id, exhibit=exhibit, revision=revision,
        replaces_handoff_id=ref_handoff_id,
    )


def get_handoff_result(db, request_id):
    require_identifier(request_id, 'request_id')
    stored = _load_request(db, request_id)
    if stored is None:
        raise BusinessError('handoff_request_not_found', 404, request_id=request_id)
    return stored['status_code'], json.loads(stored['result'])


def adopt_for_publication(db, payload):
    """Atomic adoption claim used by the publication service over HTTP."""
    request_id = payload.get('request_id')
    exhibit = payload.get('exhibit')
    revision = payload.get('revision')
    require_identifier(request_id, 'request_id')
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    with db:
        db.execute('BEGIN IMMEDIATE')
        claimed = db.execute('''
            SELECT * FROM handoff_instances WHERE resolved_by = ? AND state = ?
            ORDER BY handoff_id DESC LIMIT 1
        ''', (request_id, STATE_ADOPTED)).fetchone()
        if claimed is not None:
            return 200, {
                'handoff_id': claimed['handoff_id'],
                'render_id': claimed['render_id'],
                'exhibit': claimed['exhibit'],
                'revision': claimed['revision'],
                'state': STATE_ADOPTED,
                'replayed': True,
            }
        candidate = db.execute('''
            SELECT * FROM handoff_instances
            WHERE exhibit = ? AND revision = ? AND state = ?
            ORDER BY handoff_id DESC LIMIT 1
        ''', (exhibit, revision, STATE_OFFERED)).fetchone()
        if candidate is None:
            return 200, {'handoff_id': None, 'state': STATE_WITHDRAWN}
        updated = db.execute('''
            UPDATE handoff_instances
            SET state = ?, resolved_at = ?, resolved_by = ?
            WHERE handoff_id = ? AND state = ?
        ''', (STATE_ADOPTED, _now(), request_id, candidate['handoff_id'], STATE_OFFERED))
        if updated.rowcount != 1:
            raise BusinessError('handoff_adoption_conflict', 409)
        return 200, {
            'handoff_id': candidate['handoff_id'],
            'render_id': candidate['render_id'],
            'exhibit': candidate['exhibit'],
            'revision': candidate['revision'],
            'state': STATE_ADOPTED,
        }
