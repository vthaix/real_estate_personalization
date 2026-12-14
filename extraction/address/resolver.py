"""Resolve listing addresses top-down against the gazetteer, with source spans.

Sources are tried in order of reliability: the bds.com.vn breadcrumb, the radanhadat.vn
pre-merger address line, then free text. Ambiguous free text stays empty.
Confidence values are fixed per method (a ranking), not calibrated probabilities.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from real_estate_personalization.extraction.address.gazetteer import District, Gazetteer, Province, accent_key, canonical, load

FIELDS = ('province', 'district', 'ward', 'province_code', 'district_code', 'ward_code',
          'new_province', 'new_ward')  # new_* come from the page here; conversion.py completes them
Span = tuple[int, int]

TAIL = 'Tìm kiếm theo từ khóa:'
TAIL_ITEM = 'Mua bán nhà đất'
PROJECT = re.compile(r'\s+Mua bán\s')
WARD_LABELLED = re.compile(r'(?:phường|xã|thị\s*trấn|p|tt)\b|p\.?\s*\d', re.I)
OLD_WORD = re.compile(r'\s*\(?\s*cũ\b', re.I)
HEADER_FIELD = re.compile(r'(?:Giá|Diện tích|Ngày đăng|Mã tin) :')
OLD_MARK = re.compile(r'\(\s*Cũ\s*\)')
OLD_WINDOW = 400
WARD_LABEL = re.compile(r'\b(?:Phường|Xã|Thị trấn|Đặc khu)\s')
DISTRICT_LABEL = re.compile(r'\b(?:Quận|Huyện|Thị xã|Thành phố)\s')
NEW_WARD = re.compile(r'\b((?:Phường|Xã|Đặc khu)\s[^,]{1,40}),\s*((?:Thành phố|Tỉnh)\s(?:[^\W\d_]+\s?){1,4})')
TOKEN = re.compile(r'\d+|[^\W\d_]+')
LIST_GAP = re.compile(r'(?:\s*[,&/–-]\s*|\s+và\s+|\s*,\s*và\s+)\Z')
GAP = re.compile(r'[\s,.\-–|:(]{0,4}\Z')
NEARBY = {'gần', 'cách', 'giáp', 'sang', 'tới', 'đến', 'qua', 'ra', 'cạnh', 'về', 'kề', 'đi', 'hướng', 'nối',
          'đối', 'xung', 'liền', 'sát'}
DISTRICT_LABELS = {('quận',), ('huyện',), ('q',), ('h',), ('tx',), ('tp',), ('thị', 'xã'), ('thành', 'phố')}
WARD_LABELS = {('phường',), ('xã',), ('p',), ('tt',), ('thị', 'trấn')}
PROVINCE_LABELS = {('tỉnh',), ('tp',), ('thành', 'phố')}


@dataclass
class Resolution:
    method: str
    confidence: float
    province: Province
    district: District | None = None
    ward: tuple[str, str | None] | None = None
    current: tuple[str, str] | None = None
    spans: dict[str, Span] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    methods: dict[str, tuple[str, float]] = field(default_factory=dict)  # fields not taken from `method`

    def values(self) -> dict[str, str]:
        result = {'province': self.province.name, 'province_code': self.province.code}
        if self.district:
            result['district'] = self.district.name
            if self.district.code:
                result['district_code'] = self.district.code
        if self.ward:
            result['ward'] = self.ward[0]
            if self.ward[1]:
                result['ward_code'] = self.ward[1]
        if self.current:
            result['new_province'], result['new_ward'] = self.current
        return result

    def evidence(self, text: str) -> list[dict[str, Any]]:
        values = self.values()
        items = []
        for name, (start, end) in self.spans.items():
            if name in values:
                method, confidence = self.methods.get(name, (self.method, self.confidence))
                items.append({'field': name, 'value': values[name], 'rule_id': f'address_{method}',
                              'text': text[start:end], 'start': start, 'end': end, 'confidence': confidence})
        return items


@dataclass
class Token:
    text: str
    start: int
    end: int


@dataclass
class Mention:
    districts: list[District]
    span: Span
    labelled: bool
    score: int
    first: int
    nearby: bool
    province_span: Span | None = None
    ward: tuple[str, str | None] | None = None
    ward_span: Span | None = None


class AddressResolver:
    def __init__(self, gazetteer: Gazetteer | None = None) -> None:
        self.gazetteer = gazetteer or load()

    def resolve(self, text: str) -> tuple[Resolution | None, list[dict[str, Any]]]:
        for method in (self._breadcrumb, self._old_line):
            result = method(text)
            if result:
                result.warnings += self._title_conflicts(text, result)
                if method == self._breadcrumb:
                    self._prefer_title(text, result)
                return result, result.warnings
        return self._free_text(text)

    def _breadcrumb(self, text: str) -> Resolution | None:
        tail = text.rfind(TAIL)
        if tail < 0:
            return None
        # Each item repeats the label; the first one has no place name.
        items = []
        for match in re.finditer(TAIL_ITEM + r'\s*(.*?)\s*(?=' + TAIL_ITEM + r'|\Z)', text[tail:], re.DOTALL):
            if match[1]:
                items.append((match[1], tail + match.start(1)))
        if not items:
            return None
        ward_text = ''
        if len(items) >= 3:
            ward_text = PROJECT.split(items[2][0])[0].strip()
        province = self.gazetteer.find_province(items[0][0])
        if province is None:
            return None
        result = Resolution('breadcrumb', 0.95, province)
        names = [items[0][0]]
        district_text = items[1][0] if len(items) >= 2 else ''
        if district_text:
            result.district = province.find_district(district_text, ward_text)
            names.append(district_text)
            if result.district is None:
                result.warnings.append(_unmatched('district', district_text))
        # The site repeats the district in place of a missing ward.
        if result.district and ward_text and ward_text != district_text:
            result.ward = result.district.find_ward(ward_text)
            names.append(ward_text)
            if result.ward is None:
                result.warnings.append(_unmatched('ward', ward_text))
        header = text.rfind(' '.join(names), 0, tail)
        position = header
        for index, (name, value) in enumerate(zip(('province', 'district', 'ward'), names)):
            start = position if header >= 0 else items[index][1]
            result.spans[name] = (start, start + len(value))
            position = start + len(value) + 1
        return result

    def _old_line(self, text: str) -> Resolution | None:
        mark = OLD_MARK.search(text)
        if not mark:
            return None
        begin = max(0, mark.start() - OLD_WINDOW)
        cut = text.rfind('Xem gói vay', begin, mark.start())
        if cut >= 0:
            begin = cut + len('Xem gói vay')
        parts = _components(text, begin, mark.start())
        if len(parts) < 2:
            return None
        province = self.gazetteer.find_province(text[slice(*parts[-1])])
        if province is None:
            return None
        result = Resolution('old_line', 0.95, province, spans={'province': parts[-1]})
        for span in _labelled(text, parts[-2], DISTRICT_LABEL):
            wards = [text[slice(*item)] for item in _labelled(text, parts[-3], WARD_LABEL)] if len(parts) >= 3 else ['']
            result.district = province.find_district(text[slice(*span)], wards[-1])
            if result.district:
                result.spans['district'] = span
                break
        if result.district is None:
            result.warnings.append(_unmatched('district', text[slice(*parts[-2])]))
        elif len(parts) >= 3 and WARD_LABEL.search(text, *parts[-3]):
            for span in _labelled(text, parts[-3], WARD_LABEL):
                result.ward = result.district.find_ward(text[slice(*span)])
                if result.ward:
                    result.spans['ward'] = span
                    break
            if result.ward is None:
                result.warnings.append(_unmatched('ward', text[slice(*parts[-3])]))
        limit = result.spans.get('ward', result.spans.get('district', parts[-1]))[0]
        for match in NEW_WARD.finditer(text, begin, mark.start()):
            if match.start() >= limit:
                break
            words = match[2].split()
            for size in range(len(words), 1, -1):
                province_text = ' '.join(words[:size])
                current = self.gazetteer.find_current(province_text, match[1])
                if current and text.startswith(province_text, match.start(2)):
                    result.current = current
                    result.spans['new_ward'] = match.span(1)
                    result.spans['new_province'] = (match.start(2), match.start(2) + len(province_text))
                    break
            if result.current:
                break
        return result

    def _free_text(self, text: str) -> tuple[Resolution | None, list[dict[str, Any]]]:
        mentions = self._mentions(text)
        if not mentions:
            return None, []
        top = max(mention.score for mention in mentions)
        best = [mention for mention in mentions if mention.score == top]
        if len({id(mention.districts[0]) for mention in best}) > 1:
            return None, [{'type': 'ADDRESS_AMBIGUOUS', 'field': 'district',
                           'text': sorted({text[slice(*mention.span)] for mention in best})}]
        mention = best[0]
        district = mention.districts[0]
        strong = mention.province_span is not None or mention.ward is not None
        result = Resolution('free_text', 0.85 if strong else 0.7, district.province, district, mention.ward)
        result.spans['district'] = mention.span
        if mention.province_span:
            result.spans['province'] = mention.province_span
        if mention.ward_span:
            result.spans['ward'] = mention.ward_span
        if result.ward is None:
            wards = {ward: span for ward, span in self._labelled_wards(text, district)}
            if len(wards) == 1:
                result.ward, result.spans['ward'] = next(iter(wards.items()))
        return result, result.warnings

    def _mentions(self, text: str) -> list[Mention]:
        tokens = [Token(canonical(match[0]).casefold(), *match.span()) for match in TOKEN.finditer(text)]
        words = [token.text for token in tokens]
        stated = {id(province) for size in range(1, self.gazetteer.max_province_words + 1)
                  for index in range(len(words) - size + 1)
                  if (province := self.gazetteer.province_words.get(tuple(words[index:index + size])))}
        found: list[Mention] = []
        nearby_end = -1
        index = 0
        while index < len(tokens):
            step = 1
            for size in range(self.gazetteer.max_district_words, 0, -1):
                key = _numeric(words[index:index + size])
                districts = self.gazetteer.districts.get(key) if len(key) == size else None
                if not districts or not _joined(text, tokens, index, index + size, ' '):
                    continue
                mention = self._mention(text, tokens, words, index, index + size, districts, stated)
                if mention is None:
                    continue
                # "gần Quận 5, Quận 7 và Quận 1": the whole list is nearby.
                listed = 0 <= nearby_end <= mention.first and LIST_GAP.match(
                    text[tokens[nearby_end - 1].end:tokens[mention.first].start])
                if mention.nearby or listed:
                    nearby_end = index + size
                else:
                    found.append(mention)
                step = size
                break
            index += step
        return found

    def _mention(self, text: str, tokens: list[Token], words: list[str], start: int, end: int,
                 districts: list[District], stated: set[int]) -> Mention | None:
        label = _label_before(text, tokens, words, start, DISTRICT_LABELS)
        first = start - label
        if end - start == 1 and words[start].isdecimal() and (not label or words[first] not in {'quận', 'q'}):
            return None
        options = []
        for district in districts:
            after = self._province_after(text, tokens, words, end, district.province)
            before = None if after else self._province_before(text, tokens, words, first, district.province)
            ward, ward_first, ward_span = self._ward_before(text, tokens, words, first, district)
            if ward is None:
                ward, ward_span = self._ward_after(text, tokens, words, end, district)
            options.append((district, after or before, ward, ward_first, ward_span))
        options = _narrow(options, lambda option: option[1] is not None)
        options = _narrow(options, lambda option: id(option[0].province) in stated)
        options = _narrow(options, lambda option: option[2] is not None)
        if len(options) != 1:
            return None
        district, province_span, ward, ward_first, ward_span = options[0]
        nearby = any(word in NEARBY for word in words[max(0, ward_first - 3):ward_first])
        score = 3 * (province_span is not None) + 2 * bool(label) + 2 * (ward is not None)
        if score < 2:
            return None
        return Mention([district], (tokens[first].start, tokens[end - 1].end), bool(label), score, ward_first,
                       nearby, province_span, ward, ward_span)

    def _province_after(self, text, tokens, words, index, province) -> Span | None:
        if index >= len(tokens) or not GAP.match(text[tokens[index - 1].end:tokens[index].start]):
            return None
        first = index
        for label in PROVINCE_LABELS:
            if tuple(words[index:index + len(label)]) == label:
                first = index + len(label)
        for begin in {first, index}:
            for size in range(self.gazetteer.max_province_words, 0, -1):
                if (begin + size <= len(tokens) and
                        self.gazetteer.province_words.get(tuple(words[begin:begin + size])) is province):
                    return tokens[index].start, tokens[begin + size - 1].end
        return None

    def _province_before(self, text, tokens, words, index, province) -> Span | None:
        if index < 1 or not GAP.match(text[tokens[index - 1].end:tokens[index].start]):
            return None
        for size in range(self.gazetteer.max_province_words, 0, -1):
            if (index >= size and
                    self.gazetteer.province_words.get(tuple(words[index - size:index])) is province):
                return tokens[index - size].start, tokens[index - 1].end
        return None

    def _ward_before(self, text, tokens, words, index, district):
        """Return (ward, index where the whole address begins, span)."""
        if index >= 1 and GAP.match(text[tokens[index - 1].end:tokens[index].start]):
            for size in range(min(self.gazetteer.max_ward_words, index), 0, -1):
                begin = index - size
                key = ' '.join(_numeric(words[begin:index]))
                if key not in district.wards or not _joined(text, tokens, begin, index, ' '):
                    continue
                label = _label_before(text, tokens, words, begin, WARD_LABELS)
                # An unlabelled number or a ward named like its district is not evidence of a ward.
                if not label and (key.isdecimal() or tuple(key.split()) in self.gazetteer.province_words):
                    continue
                span = (tokens[begin - label].start, tokens[index - 1].end)
                # "P13", "P.13", "TT" are abbreviations, not unit types.
                full = label and words[begin - label] not in {'p', 'tt'}
                return district.find_ward(text[slice(*span)] if full else key), begin - label, span
        return None, index, None

    def _ward_after(self, text, tokens, words, index, district):
        if index >= len(tokens) or not GAP.match(text[tokens[index - 1].end:tokens[index].start]):
            return None, None
        for label in WARD_LABELS:
            if tuple(words[index:index + len(label)]) != label:
                continue
            found = self._ward_at(text, tokens, words, index + len(label), district)
            if found:
                size, name = found
                span = (tokens[index].start, tokens[index + len(label) + size - 1].end)
                return district.find_ward(text[slice(*span)] if len(label[0]) > 2 else name), span
        return None, None

    def _ward_at(self, text, tokens, words, begin, district) -> tuple[int, str] | None:
        for size in range(self.gazetteer.max_ward_words, 0, -1):
            if begin + size <= len(tokens):
                key = ' '.join(_numeric(words[begin:begin + size]))
                if key in district.wards and _joined(text, tokens, begin, begin + size, ' '):
                    return size, key
        return None

    def _labelled_wards(self, text: str, district: District) -> Iterator[tuple[tuple[str, str | None], Span]]:
        tokens = [Token(canonical(match[0]).casefold(), *match.span()) for match in TOKEN.finditer(text)]
        words = [token.text for token in tokens]
        for index in range(len(tokens)):
            for label in WARD_LABELS:
                if label == ('p',) or tuple(words[index:index + len(label)]) != label:
                    continue
                found = self._ward_at(text, tokens, words, index + len(label), district)
                if (not found or not _joined(text, tokens, index, index + len(label) + found[0], ' .')
                        or any(word in NEARBY for word in words[max(0, index - 3):index])):
                    continue
                span = (tokens[index].start, tokens[index + len(label) + found[0] - 1].end)
                ward = district.find_ward(text[slice(*span)])
                if ward:
                    yield ward, span

    @staticmethod
    def _title(text: str, result: Resolution) -> str:
        title = text[:min(start for start, _ in result.spans.values())]
        header = HEADER_FIELD.search(title)
        return title[:header.start()] if header else title

    def _prefer_title(self, text: str, result: Resolution) -> None:
        """Sellers often pick a wrong breadcrumb; a full "Phường 13, Gò Vấp" in the title is more reliable.

        The title must state a labelled ward and its district, once. A ward name that also exists
        since 01/07/2025 may mean the larger new ward, so it never replaces an old ward.
        """
        if not result.spans:
            return
        stated = {}
        for mention in self._mentions(self._title(text, result)):
            if mention.ward and mention.ward_span and WARD_LABELLED.match(text[slice(*mention.ward_span)]):
                stated.setdefault((id(mention.districts[0]), mention.ward[0]), mention)
        if len(stated) != 1:
            return
        mention = next(iter(stated.values()))
        district, ward = mention.districts[0], mention.ward
        same_district = result.district is not None and (
            district is result.district or (district.province is result.province and district.code
                                            and district.code == result.district.code))
        if same_district and result.ward and result.ward[0] == ward[0]:
            return
        if district.province is not result.province and mention.province_span is None:
            return
        ambiguous = self.gazetteer.is_current_ward(district.province, ward[0]) and not OLD_WORD.match(
            text[mention.ward_span[1]:mention.ward_span[1] + 8])
        old_name = result.ward and re.search(re.escape(accent_key(result.ward[0])) + r' cũ\b', accent_key(self._title(text, result)))
        if same_district and (ambiguous or old_name):
            return
        chosen = {'district': mention.span}
        if district.province is not result.province:
            chosen['province'] = mention.province_span
        result.warnings.append({'type': 'ADDRESS_FROM_TITLE', 'field': 'ward', 'text': text[slice(*mention.ward_span)],
                                'breadcrumb': [result.province.name, result.district.name if result.district else None,
                                               result.ward[0] if result.ward else None]})
        result.province, result.district = district.province, district
        result.ward = None if ambiguous else ward
        result.spans.pop('ward', None)
        if not ambiguous:
            chosen['ward'] = mention.ward_span
        result.spans.update(chosen)
        result.methods.update({name: ('title', 0.85) for name in chosen})

    def _title_conflicts(self, text: str, result: Resolution) -> list[dict[str, Any]]:
        """Report labelled units in the title that disagree with the site's own address."""
        if result.district is None or not result.spans:
            return []
        title = self._title(text, result)
        if result.method == 'old_line':
            title = title.rsplit('Phân tích', 1)[0].rsplit('Tỉ suất', 1)[0]
        warnings = []
        for mention in self._mentions(title):
            other = mention.districts[0]
            if (mention.labelled and other.province is result.province and other is not result.district
                    and other.code != result.district.code):
                warnings.append({'type': 'ADDRESS_CONFLICT', 'field': 'district',
                                 'value': result.district.name, 'other': other.name,
                                 'text': title[slice(*mention.span)]})
        if result.ward:
            for ward, span in self._labelled_wards(title, result.district):
                if ward[0] != result.ward[0]:
                    warnings.append({'type': 'ADDRESS_CONFLICT', 'field': 'ward', 'value': result.ward[0],
                                     'other': ward[0], 'text': title[slice(*span)]})
        return list({(item['field'], item['other']): item for item in warnings}.values())


def apply_address(text: str, structured: dict[str, Any], evidence: list[dict[str, Any]],
                  resolver: AddressResolver) -> tuple[
                      dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], Resolution | None]:
    """Replace rule-based address values with gazetteer-checked ones."""
    result, warnings = resolver.resolve(text)
    if result is None and not warnings:
        # Nothing resolvable: generic labelled rules remain as an unverified value without codes.
        return structured, evidence, [], None
    structured = {name: value for name, value in structured.items() if name not in FIELDS}
    evidence = [item for item in evidence if item['field'] not in FIELDS]
    if result:
        structured.update(result.values())
        evidence = sorted(evidence + result.evidence(text), key=lambda item: item['start'])
    return structured, evidence, warnings, result


def _unmatched(name: str, value: str) -> dict[str, Any]:
    return {'type': 'ADDRESS_UNMATCHED', 'field': name, 'text': value.strip()}


def _components(text: str, begin: int, end: int) -> list[Span]:
    spans = []
    for match in re.compile(r'[^,]+').finditer(text, begin, end):
        left, right = match.span()
        while left < right and text[left].isspace():
            left += 1
        while right > left and text[right - 1].isspace():
            right -= 1
        if left < right:
            spans.append((left, right))
    return spans


def _labelled(text: str, span: Span, label: re.Pattern[str]) -> Iterator[Span]:
    """The component itself, then each suffix that starts with a unit label."""
    yield span
    for match in label.finditer(text, *span):
        if match.start() > span[0]:
            yield match.start(), span[1]


def _numeric(words: list[str]) -> tuple[str, ...]:
    return tuple(str(int(word)) if word.isdecimal() and len(words) == 1 else word for word in words)


def _joined(text: str, tokens: list[Token], start: int, end: int, allowed: str) -> bool:
    """Words of one name are separated only by the allowed characters."""
    return all(set(text[tokens[i].end:tokens[i + 1].start]) <= set(allowed + '-')
               for i in range(start, end - 1))


def _label_before(text, tokens, words, index, labels) -> int:
    for label in sorted(labels, key=len, reverse=True):
        size = len(label)
        if index >= size and tuple(words[index - size:index]) == label and GAP.match(
                text[tokens[index - 1].end:tokens[index].start]):
            return size
    return 0


def _narrow(options: list, keep) -> list:
    kept = [option for option in options if keep(option)]
    return kept or options
