from dataclasses import dataclass

from archive.manifests import ArchivedIssueManifest, load_manifest
from archive.retention import ArchivedPages, load_preserved_pages
from guide.catalog import BusinessError


@dataclass(frozen=True)
class ArchivedIssue:
    manifest: ArchivedIssueManifest
    pages: ArchivedPages


def retrieve_issue(db, issue_id):
    manifest = load_manifest(db, issue_id)
    if manifest is None:
        raise BusinessError('archive_not_found', 404)
    return ArchivedIssue(manifest, load_preserved_pages(db, manifest))
