from dataclasses import dataclass

from guide.catalog import BusinessError, require_identifier


LANGUAGES = ('zh', 'en')


def require_language(language):
    if language not in LANGUAGES:
        raise BusinessError('invalid_language', 400)
    return language


def normalized_lines(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return tuple(' '.join(line.split()) for line in text.split('\n'))


@dataclass(frozen=True)
class BilingualSegment:
    name: str
    zh: str
    en: str

    def text_for(self, language):
        return getattr(self, require_language(language))


def collect_segments(items):
    if not isinstance(items, list):
        raise BusinessError('invalid_segments', 400)
    segments = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or 'name' not in item or item.keys() - {'name', 'zh', 'en'}:
            raise BusinessError('invalid_segment', 400)
        name = require_identifier(item['name'], 'segment')
        if name in seen:
            raise BusinessError('duplicate_segment', 400, segment=name)
        zh, en = item.get('zh', ''), item.get('en', '')
        if not isinstance(zh, str) or not isinstance(en, str):
            raise BusinessError('invalid_segment_text', 400, segment=name)
        segments.append(BilingualSegment(name, zh, en))
        seen.add(name)
    return tuple(segments)


def validate_required_segments(segments, required):
    by_name = {segment.name: segment for segment in segments}
    missing = []
    for name in required:
        segment = by_name.get(name)
        for language in LANGUAGES:
            if segment is None or not any(normalized_lines(segment.text_for(language))):
                missing.append({'segment': name, 'language': language})
    if missing:
        raise BusinessError('missing_required_translation', 422, missing=missing)
