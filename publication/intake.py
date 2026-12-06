from dataclasses import dataclass

from guide.catalog import BusinessError, require_identifier
from publication.current import set_current_issue
from publication.eligibility import check_eligibility
from publication.issues import Issue, load_issue, record_issue
from publication.receipts import PublicationReceipt, accept_request, load_publication_request, record_first_receipt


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
    receipt = PublicationReceipt(request.request_id, request.receipt_id, issue.issue_id, issue.published_at)
    return PublicationResult('published', request.request_id, request.exhibit, request.revision, issue, receipt)


def publication_status(db, request_id):
    request = load_publication_request(db, request_id)
    if request is None:
        raise BusinessError('publication_request_not_found', 404)
    return _read_result(db, request)


def publish_issue(db, request_id, exhibit, revision, *, clock):
    require_identifier(exhibit, 'exhibit')
    require_identifier(revision, 'revision')
    with db:
        db.execute('BEGIN IMMEDIATE')
        request = accept_request(db, request_id, exhibit, revision, clock())
        if request.issue_id is not None:
            return _read_result(db, request)
        pages = check_eligibility(db, exhibit, revision)
        if pages is None:
            return _read_result(db, request)
        issue = record_issue(db, pages, clock())
        receipt = record_first_receipt(db, request, issue)
        set_current_issue(db, issue)
        return PublicationResult('published', request_id, exhibit, revision, issue, receipt)
