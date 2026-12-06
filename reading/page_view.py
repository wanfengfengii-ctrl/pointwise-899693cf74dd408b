from dataclasses import dataclass

from publication.issues import read_issue_page
from render.provenance import PageProvenance


@dataclass(frozen=True)
class PageView:
    issue_id: int
    page_id: str
    text: str
    provenance: PageProvenance


def read_page_view(db, issue, language):
    page = read_issue_page(db, issue, language)
    return PageView(issue.issue_id, page.page_id, page.text, page.provenance)
