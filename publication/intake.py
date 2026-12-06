from dataclasses import dataclass

from guide.catalog import BusinessError, require_identifier
from guide.editions import get_confirmed_edition
from publication.eligibility import EligiblePages, check_eligibility
from publication.recheck import select_recheck_pages
from publication.station_link import StationLinkUnavailable
from publication.current import set_current_issue
from publication.issues import Issue, load_issue, record_issue
from publication.receipts import (
    PublicationReceipt,
    accept_request,
    load_publication_request,
    record_first_receipt,
)


@dataclass(frozen=True)
class PublicationResult:
    status: str
    request_id: str
    exhibit: str
    revision: str
    issue: Issue | None = None
    receipt: PublicationReceipt | None = None


def _read_result(db, request):
    if request.issue_id is None:
        return PublicationResult('pending', request.request_id, request.exhibit, request.revision)
    issue = load_issue(db, request.issue_id)
    receipt = PublicationReceipt(
        request.request_id, request.receipt_id, issue.issue_id, issue.published_at,
        request.zh_handoff_id,
    )
    return PublicationResult('published', request.request_id, request.exhibit, request.revision, issue, receipt)


def publication_status(db, request_id):
    request = load_publication_request(db, request_id)
    if request is None:
        raise BusinessError('publication_request_not_found', 404)
    return _read_result(db, request)


def _resolve_pages(db, request, *, station_url):
    """Return (pages, zh_handoff_id); (None, None) means the request stays pending."""
    edition = get_confirmed_edition(db, request.exhibit, request.revision)
    if not edition.recheck_zh:
        return check_eligibility(db, request.exhibit, request.revision), None
    try:
        selected = select_recheck_pages(
            db, station_url, request.request_id, request.exhibit, request.revision,
        )
    except StationLinkUnavailable:
        # Connectivity or ordering is unresolved: never adopt a handoff on
        # guesswork.  The already-accepted request number stays pending and the
        # next same-parameter call reconciles the desk's idempotent claim.
        return None, None
    if selected is None:
        return None, None
    return EligiblePages(selected.zh, selected.en), selected.zh_handoff_id


def publish_issue(db, request_id, exhibit, revision, *, clock, station_url=None):
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    # Phase 1: accept (or resume) the request number and durably keep the 202
    # pending record before any inter-desk HTTP coordination.
    with db:
        db.execute('BEGIN IMMEDIATE')
        request = accept_request(db, request_id, exhibit, revision, clock())
    if request.issue_id is not None:
        return _read_result(db, request)

    # Phase 2: decide eligibility.  The Chinese adoption claim is an HTTP
    # transaction on the independent desk database, so it runs without holding
    # this service's write lock.
    pages, zh_handoff_id = _resolve_pages(db, request, station_url=station_url)
    if pages is None:
        return _read_result(db, request)

    # Phase 3: fix the one formal issue and the first receipt for this number.
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = load_publication_request(db, request_id)
        if current is None:
            raise BusinessError('publication_request_not_found', 404)
        if current.issue_id is not None:
            return _read_result(db, current)
        issue = record_issue(db, pages, clock())
        receipt = record_first_receipt(db, current, issue, zh_handoff_id)
        set_current_issue(db, issue)
        return PublicationResult('published', request_id, exhibit, revision, issue, receipt)
