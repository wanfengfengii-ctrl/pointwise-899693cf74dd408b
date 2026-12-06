"""Eligibility for revisions that enabled Chinese recheck handoffs.

English pages keep the ordinary same-revision selection rule.  The Chinese page
must be the original render named by the handoff instance the Chinese desk
actually adopted; the publication desk independently holds that rendered page
and verifies its provenance before recording the issue.
"""
from dataclasses import dataclass

from publication.station_link import adopt_zh_handoff
from render.handoff import find_delivered_page, lookup_render_receipt
from render.pages import RenderedPage, load_rendered_page


@dataclass(frozen=True)
class RecheckPages:
    zh: RenderedPage
    en: RenderedPage
    zh_handoff_id: int


def select_recheck_pages(db, station_url, request_id, exhibit, revision):
    """Return the ready page pair, or ``None`` while the publication must wait.

    ``StationLinkUnavailable`` propagates so the intake can answer 202 with
    the adoption order still unresolved; retrying the same request number
    reconciles the desk's idempotent adoption claim.
    """
    en = find_delivered_page(db, exhibit, revision, 'en')
    if en is None:
        return None
    adoption = adopt_zh_handoff(station_url, request_id, exhibit, revision)
    if adoption is None:
        return None
    if (adoption.exhibit, adoption.revision) != (exhibit, revision):
        return None
    receipt = lookup_render_receipt(db, adoption.render_id)
    if receipt is None or (receipt.exhibit, receipt.revision, receipt.language) != (
        exhibit, revision, 'zh'
    ):
        return None
    zh = load_rendered_page(db, adoption.render_id)
    if zh is None:
        return None
    source = zh.provenance
    if (source.exhibit, source.revision, source.language, source.render_id) != (
        exhibit, revision, 'zh', adoption.render_id
    ):
        return None
    return RecheckPages(zh=zh, en=en, zh_handoff_id=adoption.handoff_id)
