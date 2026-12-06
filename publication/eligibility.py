from dataclasses import dataclass

from render.handoff import find_delivered_page
from render.pages import RenderedPage


@dataclass(frozen=True)
class EligiblePages:
    zh: RenderedPage
    en: RenderedPage


def check_eligibility(db, exhibit, revision):
    zh = find_delivered_page(db, exhibit, revision, 'zh')
    if zh is None:
        return None
    en = find_delivered_page(db, exhibit, revision, 'en')
    if en is None:
        return None
    return EligiblePages(zh, en)
