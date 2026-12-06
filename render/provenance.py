from dataclasses import dataclass


@dataclass(frozen=True)
class SegmentProvenance:
    name: str
    revision: str
    language: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class PageProvenance:
    exhibit: str
    revision: str
    language: str
    station: str
    render_id: str
    segments: tuple[SegmentProvenance, ...]

    @classmethod
    def from_dict(cls, value):
        fields = dict(value)
        fields['segments'] = tuple(SegmentProvenance(**entry) for entry in value['segments'])
        return cls(**fields)


def build_page_provenance(edition, language, station, render_id, layout):
    segments = tuple(
        SegmentProvenance(part.name, edition.revision, language, part.start_line, part.end_line)
        for part in layout.segments
    )
    return PageProvenance(edition.exhibit, edition.revision, language, station, render_id, segments)
