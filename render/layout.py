from dataclasses import dataclass

from guide.segments import normalized_lines, require_language


LINE_WIDTHS = {'zh': 20, 'en': 40}


@dataclass(frozen=True)
class LaidOutSegment:
    name: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class LaidOutPage:
    text: str
    segments: tuple[LaidOutSegment, ...]


def _wrap_line(line, width):
    if not line:
        return ['']
    lines = []
    current = ''
    for word in line.split(' '):
        if current and len(current) + 1 + len(word) <= width:
            current += ' ' + word
            continue
        if current:
            lines.append(current)
        while len(word) > width:
            lines.append(word[:width])
            word = word[width:]
        current = word
    if current:
        lines.append(current)
    return lines


def layout_page(segments, language):
    width = LINE_WIDTHS[require_language(language)]
    body = []
    ranges = []
    for segment in segments:
        start = len(body) + 1
        logical_lines = normalized_lines(segment.text_for(language))
        if not any(logical_lines):
            logical_lines = ('',)
        for line in logical_lines:
            body.extend(_wrap_line(line, width))
        ranges.append(LaidOutSegment(segment.name, start, len(body)))
    return LaidOutPage('\n'.join(body), tuple(ranges))
