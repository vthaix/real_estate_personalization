"""Find the street and house number of a listing.

There is no reference list of streets, so evidence comes from the listing itself: the
site's address line, an address chain ending in the already resolved ward or district,
or a label such as "mặt tiền đường". Streets seen often enough in labelled positions form
a lexicon (data/admin/streets.json), which confirms unlabelled titles ("LÊ ĐỨC THỌ, GÒ VẤP").
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

from real_estate_personalization.extraction.address.conversion import FIELDS as CONVERTED, convert, full_addresses
from real_estate_personalization.extraction.address.gazetteer import DATA, accent_key, bare_key, canonical
from real_estate_personalization.extraction.address.resolver import GAP, LIST_GAP, OLD_MARK, TAIL, AddressResolver, Resolution, Span, apply_address

WORD = re.compile(r'(?:[^\W_][̀-ͯ]*)+')
HEADER_FIELD = re.compile(r'(?:Giá|Diện tích|Ngày đăng|Mã tin) :')
BODY_START = 'Thông tin mô tả'
CATEGORY = re.compile(r'Mua bán (?:nhà|đất|căn|kho|shop|văn|trang|bất|khách|biệt)')
NAME_GAP = re.compile(r'[ \t ]{1,2}\Z')
NUMBER = r'\d{1,4}[A-La-l]?(?:/[A-Za-z]?\d{1,4}[A-La-l]?){0,4}'

# Labels, longest first. A label is a tuple of casefolded words.
FRONT = [('mặt', 'tiền', 'đường'), ('mặt', 'tiền', 'phố'), ('mặt', 'đường'), ('mặt', 'phố'),
         ('mặt', 'tiền'), ('mt', 'đường'), ('mtkd', 'đường'), ('mtkd',), ('mt',)]
ROAD = [('trục', 'đường', 'chính'), ('trục', 'đường'), ('đường', 'phố'), ('đường',), ('phố',)]
ALLEY_LABELS = [('hẻm', 'xe', 'hơi'), ('hẻm', 'ô', 'tô'), ('hẻm', 'oto'), ('hẻm', 'xe', 'tải'), ('hẻm',), ('hẽm',),
         ('ngõ',), ('ngách',), ('kiệt',), ('hxh',), ('hxt',)]
PLACE = [('địa', 'chỉ'), ('tọa', 'lạc', 'tại'), ('tọa', 'lạc', 'trên'), ('tọa', 'lạc', 'ngay'), ('tọa', 'lạc'),
         ('nằm', 'trên'), ('vị', 'trí', 'đắc', 'địa'), ('vị', 'trí')]
# Words between a label and a name. Pairs keep names such as "Kinh Dương Vương" and "Tô Hiến Thành" whole.
QUALIFIERS = {'đs', 'nhựa', 'lớn', 'đôi', 'oto', 'đường', 'phố', 'chính', 'cổ', 'trải'}
QUALIFIER_PAIRS = {('bê', 'tông'), ('kinh', 'doanh'), ('ô', 'tô'), ('xe', 'hơi'), ('xe', 'tải'), ('trục', 'chính')}
NEARBY = {'gần', 'cách', 'giáp', 'sang', 'tới', 'đến', 'qua', 'ra', 'cạnh', 'về', 'kề', 'hướng', 'nối', 'đối', 'xung',
          'sát', 'sau', 'kế', 'lưng', 'các', 'những', 'nhiều', 'bước', 'phút', 'thông', 'vào', 'tư', 'ba', 'giao', 'view', 'nhìn',
          'quanh', 'kết'}
NOT_NEARBY = {('sang', 'trọng'), ('sang', 'nhượng'), ('sang', 'tên'), ('sang', 'xịn'), ('ba', 'gác'), ('ba', 'tầng'), ('kết', 'cấu'),
              ('thông', 'thoáng'), ('thông', 'tin'), ('thông', 'số'), ('ra', 'gấp'), ('về', 'ở'), ('vào', 'ở'), ('vào', 'nhà'),
              ('hướng', 'đông'), ('hướng', 'tây'), ('hướng', 'nam'), ('hướng', 'bắc')}
# A name never starts with or contains these words; they end an all-capitals name.
STOP = set('''rộng ngay gần giá chỉ dt diện tích hẻm hẽm ngõ ngách kiệt p q phường quận xã huyện tp tx tt thành thị tỉnh view sổ lô
góc bán nhà đất căn hộ tầng lầu trệt mặt tiền tô oto xe hơi sát cạnh đối diện sau lưng hướng cách ra vào và
với tại ở có full nội thất siêu đẹp mới tỷ tỉ triệu tr m m2 từ đến dài ngang chợ khu kdc kđt dự án quy hoạch
đường phố shr hxh hxt mt mtkd btct pn wc lh cc chính chủ cần gấp nhỉnh hơn dưới tổng thương lượng cho thuê
kinh doanh vị trí trung tâm tiện ích pháp lý kết cấu phòng ngủ giảm hàng hiếm cực này đã đang sẽ là bao rất
nở hậu vuông vức thoáng thông nối chung cư kcn vsip metro city vinhomes như trước nhưng thuộc gồm chưa đầy
khoảng vài còn lại ngã cũ xây trong nhựa bê tông lớn trục nằm trên liền kề siêu thị ủy ban bệnh viện đại học
cổng thang máy dòng hoàn sở hữu chiết khấu tuyến'''.split()) - {
    'thành', 'chợ', 'hàng', 'cửa', 'tông', 'bê', 'đang', 'trục', 'chính', 'công', 'lớn', 'nhựa', 'đã', 'còn', 'nối',
    'kinh', 'tiên', 'hoàn', 'cực', 'vài', 'mặt', 'hơi', 'tiện', 'lý', 'trung', 'tâm', 'quy', 'hưng', 'liên',
    'lượng', 'thương', 'thị', 'hậu', 'thông', 'như', 'bao', 'hữu', 'sở', 'ích', 'tích', 'trí', 'thất', 'hộ', 'đại', 'học',
    'bán', 'tô', 'kiệt', 'lầu', 'từ'} | {
    'quay', 'tránh', 'mua', 'né'}
# In a capitalised name these words still mark the next component.
HARD_STOP = set('''phường quận xã huyện p q tp tx tt dt giá diện hẻm hẽm ngõ ngách đường phố gần cách khu nhà đất căn
kdc kđt mt hxh hxt hướng vị sổ ngay tầng chỉ với tại rộng view chung liền shophouse full sát'''.split())
BREAKS = {('trung', 'tâm'), ('trường', 'học'), ('công', 'viên'), ('thành', 'phố'), ('khu', 'phố'), ('hồ', 'bơi'),
          ('trường', 'quốc'), ('chợ', 'đêm'), ('an', 'ninh'), ('dân', 'cư'), ('thị', 'trấn'), ('thị', 'xã'),
          ('bê', 'tông'), ('đang', 'cho'), ('đang', 'kinh'), ('kinh', 'doanh'), ('mặt', 'tiền'), ('mặt', 'ngõ'),
          ('tiện', 'ích'), ('pháp', 'lý'), ('liên', 'hệ'), ('hoàn', 'công'), ('quy', 'hoạch'), ('giáp', 'sân'),
          ('nối', 'dài'), ('cực', 'đẹp'), ('chính', 'chủ'), ('xe', 'hơi'), ('liên', 'xã'), ('liên', 'thôn'),
          ('nội', 'bộ'), ('nội', 'khu'), ('ô', 'tô'), ('vỉa', 'hè'), ('huyết', 'mạch'), ('vành', 'đai'), ('cao', 'tốc'),
          ('hiện', 'hữu'), ('thông', 'thoáng'), ('lô', 'góc'), ('công', 'nghiệp'), ('hàng', 'xóm'), ('cửa', 'hàng'),
          ('thương', 'lượng'), ('đầu', 'tư'), ('đỗ', 'xe'), ('đỗ', 'cửa'), ('đỗ', 'cổng'), ('đậu', 'xe'), ('nở', 'hậu'),
          ('sở', 'hữu'), ('đại', 'học'), ('thông', 'tứ'), ('thông', 'ra'), ('thông', 'sang'), ('đỗ', 'trong'),
          ('bán', 'nhà'), ('bán', 'đất'), ('bán', 'căn'), ('bán', 'gấp'), ('bán', 'nhanh'), ('bán', 'lỗ'), ('bán', 'lô'),
          ('bán', 'tòa'), ('bán', 'chdv'), ('bán', 'biệt'), ('bán', 'khách'), ('bán', 'giá')}
NOT_NAME_START = set('ấp thôn bản xóm khu tổ làng buôn đội kđt kdc kcn tdp chung tòa block lô dự căn khối chợ ngã cầu vài cực cụt ngắn nông thẳng thăng siêu kp gác tiềm sắp rạch sông thông thiết bán gara nhánh gỗ kho kết bàn'.split())
NOT_STREET_PREFIX = {'khu', 'nhà', 'thành', 'dãy', 'shophouse', 'tổ', 'con', 'góc', 'sàn', 'kđt', 'kcn', 'đt', 'dân'}
ROUTES = {('quốc', 'lộ'): 'QL', ('tỉnh', 'lộ'): 'TL', ('đường', 'tỉnh'): 'ĐT', ('hương', 'lộ'): 'HL', ('ql',): 'QL',
          ('tl',): 'TL', ('hl',): 'HL', ('đt',): 'ĐT', ('dt',): 'ĐT', ('đh',): 'ĐH', ('dh',): 'ĐH'}
ROUTE_CODE = re.compile(r'(ql|tl|hl|đt|dt|đh|dh)(\d{1,4}[a-ln-z]?)\Z')
MIN_LEXICON = 2
# Streets whose own name ends with a ward name.
KEEP = [['tân', 'kỳ', 'tân', 'quý']]


@dataclass
class Word:
    raw: str
    key: str
    start: int
    end: int


@dataclass
class Found:
    name: str
    key: str
    first: int
    last: int
    score: float
    method: str
    number_span: Span | None = None


def words_of(text: str, begin: int, end: int) -> list[Word]:
    return [Word(match[0], canonical(match[0]).casefold(), *match.span())
            for match in WORD.finditer(text, begin, end)]


def display(raw: list[str]) -> str:
    """Title case for all-capitals or all-lowercase names."""
    text = canonical(' '.join(raw))
    if text.isupper() or text.islower():
        text = ' '.join(word[:1].upper() + word[1:].lower() for word in text.split())
    return text


class StreetResolver:
    def __init__(self, lexicon: dict[str, dict[str, Any]] | None = None) -> None:
        self.lexicon = load_streets() if lexicon is None else lexicon

    def resolve(self, text: str, address: Resolution | None) -> tuple[dict[str, str], list[dict[str, Any]]]:
        if address and address.method == 'old_line':
            found = self._address_line(text, address)
            if found:
                return self._output(text, *found)
        best = self._best(text, address)
        if best is None:
            return {}, []
        words, street = best
        span = (words[street.first].start, words[street.last].end)
        confidence = 0.9 if street.score >= 3 else 0.8 if street.score >= 2 else 0.7
        return self._output(text, street.name, span, street.number_span, street.method, confidence)

    @staticmethod
    def _output(text, name, span, number_span, method, confidence):
        values, evidence = {'street': name}, []
        evidence.append({'field': 'street', 'value': name, 'rule_id': f'street_{method}', 'text': text[slice(*span)],
                         'start': span[0], 'end': span[1], 'confidence': confidence})
        if number_span:
            number = text[slice(*number_span)].upper()
            values['house_number'] = number
            evidence.append({'field': 'house_number', 'value': number, 'rule_id': f'house_number_{method}',
                             'text': text[slice(*number_span)], 'start': number_span[0], 'end': number_span[1],
                             'confidence': confidence})
        return values, evidence

    # ---- radanhadat.vn address line -------------------------------------------------

    def _address_line(self, text: str, address: Resolution):
        """"[project] 86, Đường Tản Đà, Phường 11, Quận 5, ... ( Cũ )"."""
        stop = address.spans.get('ward') or address.spans.get('district')
        if not stop:
            return None
        begin = max(0, stop[0] - 160)
        for marker in ('Xem gói vay', ):
            cut = text.rfind(marker, begin, stop[0])
            begin = cut + len(marker) if cut >= 0 else begin
        new = address.spans.get('new_province')
        if new and new[1] <= stop[0]:
            begin = max(begin, new[1])
        found = self._line_part(text, begin, stop[0])
        if found is None and 'new_ward' in address.spans and address.spans['new_ward'][0] < stop[0]:
            # Some listings name the street only in the new address.
            end = address.spans['new_ward'][0]
            cut = text.rfind('Xem gói vay', max(0, end - 160), end)
            found = self._line_part(text, cut + len('Xem gói vay'), end) if cut >= 0 else None
        return found

    @staticmethod
    def _line_part(text: str, begin: int, end: int):
        region = text[begin:end]
        label = None
        for label in re.finditer(r'\b(?:Đường|Phố)\s+', region, re.I):
            pass
        if label is None:
            return None
        raw = re.match(r'[^,]+', region[label.end():])
        if not raw or not raw[0].strip():
            return None
        name = raw[0].strip()
        span = (begin + label.start(), begin + label.end() + len(raw[0].rstrip()))
        number = re.search(rf'(?:^|[\s,])({NUMBER})\s*,?\s*$', region[:label.start()])
        number_span = None
        if number and not _blocked_number(region[:number.start(1)]):
            number_span = (begin + number.start(1), begin + number.end(1))
        return _street_name(name), span, number_span, 'old_line', 0.95

    # ---- free text -------------------------------------------------------------------

    def segments(self, text: str, address: Resolution | None) -> list[tuple[str, int, int]]:
        tail = text.rfind(TAIL)
        end = tail if tail >= 0 else len(text)
        field = HEADER_FIELD.search(text)
        mark = OLD_MARK.search(text)
        if tail >= 0 and field:
            category = None
            for category in CATEGORY.finditer(text, 0, field.start()):
                pass
            body = text.find(BODY_START, field.start(), end)
            return [('title', 0, category.start() if category else field.start()),
                    ('body', body + len(BODY_START) if body >= 0 else field.start(), end)]
        if mark:
            return [('body', mark.end(), end)]
        return [('title', 0, end)]

    def _best(self, text: str, address: Resolution | None) -> tuple[list[Word], Found] | None:
        scored: list[tuple[list[Word], Found]] = []
        for kind, begin, end in self.segments(text, address):
            words = words_of(text, begin, end)
            scored += [(words, item) for item in self._labelled(text, words, kind, address)]
            if kind == 'title':
                scored += [(words, item) for item in self._unlabelled(text, words, address)]
        if not scored:
            return None
        repeats = Counter(item.key for _, item in scored)
        for _, item in scored:
            item.score += 0.25 * min(2, repeats[item.key] - 1)
        top = max(item.score for _, item in scored)
        best = [pair for pair in scored if pair[1].score == top]
        if top < 1.5 and len({item.key for _, item in scored}) > 1:
            return None
        if top < 1:
            return None
        chosen = best[0]
        if chosen[1].number_span is None:
            chosen[1].number_span = next((item.number_span for _, item in scored
                                          if item.key == chosen[1].key and item.number_span), None)
        return chosen

    def _labelled(self, text: str, words: list[Word], kind: str, address: Resolution | None) -> Iterable[Found]:
        index = 0
        while index < len(words):
            label = self._label(text, words, index)
            if label is None:
                index += 1
                continue
            group, size = label
            begin = index + size
            number_span = None
            # "hẻm 183 Nguyễn Văn Khối", "Địa chỉ: 162/98, Đường Nguyễn Duy Cung"
            begin, number_span = self._skip(text, words, begin, group)
            name = self._name(text, words, begin, address)
            if name is None:
                index += size
                continue
            last, value, key = name
            if group == 'alley' and re.fullmatch(r'[a-zđ]{1,2}\d+[a-z]?', key) and words[begin - 1].key != 'đường':
                index += size  # "hẻm VF3" is a width, not a street
                continue
            # "mặt tiền Sơn Trà", "vị trí Thịnh Quang": a place, unless it is called "đường ...".
            # "ngõ 107 Lĩnh Nam": after an alley number, a street the lexicon knows.
            numbered = group == 'alley' and words[begin - 1].key[0].isdecimal() and key in self._known(address)
            if self._is_area(key, address) and words[begin - 1].key not in {'đường', 'phố'} and not numbered:
                if group in {'place', 'alley'} or self._is_resolved(key, address):
                    index = last + 1
                    continue
            if not self._nearby(text, words, index, group, kind):
                score = {'front': 2, 'place': 2, 'alley': 1, 'road': 0.75}[group] + (1 if kind == 'title' else 0)
                item = self.lexicon.get(address.province.code, {}).get(key) if address else None
                if item and address.district and address.district.name in item['districts']:
                    score += 0.5
                chained = self._chained(text, words, last + 1, address)
                score += 1 if chained else 0
                # "Vị trí: Central Park" needs a road word, a house number or a known street.
                if group == 'place' and not (item or number_span or any(
                        word.key in {'đường', 'phố', 'tiền', 'hẻm', 'hẽm', 'ngõ', 'ngách', 'kiệt'}
                        for word in words[index + size:begin])):
                    score = 0
                # "BẤT ĐỘNG SẢN PHÚ QUÝ. Địa chỉ: ..." is the agent's office.
                window = [word.key for word in words[max(0, index - 8):index]]
                if group == 'place' and kind == 'body' and ('động', 'sản') in zip(window, window[1:]):
                    score = 0
                if score:
                    if number_span is None and group in {'road', 'place'}:
                        number_span = _number_before(text, words, index, words[index].start)
                    yield Found(value, key, begin, last, score, f'{group}_{kind}', number_span)
            index = last + 1

    def _label(self, text: str, words: list[Word], index: int) -> tuple[str, int] | None:
        for group, labels in (('front', FRONT), ('road', ROAD), ('alley', ALLEY_LABELS), ('place', PLACE)):
            for label in labels:
                if tuple(word.key for word in words[index:index + len(label)]) != label:
                    continue
                if label == ('ngõ',) and index and words[index - 1].key == 'cửa':
                    return None
                # "Lý Thường Kiệt" is a name, "kiệt 12" is an alley.
                if label == ('kiệt',) and index and (words[index].raw[0].isupper() and words[index - 1].raw[0].isupper()):
                    return None
                if label == ('phố',) and index and words[index - 1].key in NOT_STREET_PREFIX:
                    return None
                if label == ('mt',) and re.match(r'\s*[:\d]', text[words[index].end:words[index].end + 3]):
                    return None
                return group, len(label)
        return None

    def _skip(self, text: str, words: list[Word], index: int, group: str) -> tuple[int, Span | None]:
        number_span = None
        alley = group == 'alley'
        steps = 0
        while index < len(words) and steps < 5:
            gap = text[words[index - 1].end:words[index].start]
            if not re.fullmatch(r'[\s,:;.\-–]{1,4}', gap):
                break
            word = words[index]
            following = words[index + 1].key if index + 1 < len(words) else ''
            number = re.match(rf'{NUMBER}(?![\w./]|\s*(?:m|m2|m²|x|tỷ|tầng|lầu|pn)\b)', text[word.start:word.start + 30], re.I)
            if number and following != 'tháng' and (alley or (group == 'place' and number_span is None)):
                end = word.start + number.end()
                if not alley:
                    number_span = (word.start, end)
                while index < len(words) and words[index].start < end:
                    index += 1
            elif word.key in {'mặt', 'tiền', 'ngõ', 'hẻm', 'hẽm', 'ngách', 'kiệt'} and group == 'place':
                alley = alley or word.key not in {'mặt', 'tiền'}
                index += 1
            elif alley and _measure(text, word.start + len(re.match(r'\d*', word.raw)[0])) and word.raw[0].isdecimal():
                index += 1
            elif (alley and word.key == 'số' and following[:1].isdigit() and words[index - 1].key != 'đường'
                  and not words[index - 1].key[0].isdecimal()):
                index += 1  # "hẻm số 45/5 đường Lương Thế Vinh"
            elif (word.key, following) in QUALIFIER_PAIRS:
                index += 2
            elif word.key in QUALIFIERS and not (word.key == 'cổ' and group != 'front') and (word.key not in {'chính', 'cổ', 'lớn'} or word.raw.islower()):
                index += 1
            elif (word.key == 'số' and group in {'place', 'front'} and words[index - 1].key != 'đường' and number_span is None
                  and (labelled := re.match(rf'{NUMBER}(?![\w./])', text[words[index + 1].start:][:30] if following else ''))):
                # "Địa chỉ: Số 100 Phố Chùa Láng", "mặt tiền số 56 Đồng Nai"
                number_span = (words[index + 1].start, words[index + 1].start + labelled.end())
                index += 1
                while index < len(words) and words[index].start < number_span[1]:
                    index += 1
            else:
                break
            steps += 1
        return index, number_span

    def _name(self, text: str, words: list[Word], begin: int, address: Resolution | None) -> tuple[int, str, str] | None:
        if begin >= len(words):
            return None
        route = self._route(text, words, begin)
        if route:
            return route
        first = words[begin]
        named_road = words[begin - 1].key in {'đường', 'phố'}  # "đường Chợ Hàng", "phố Cầu Đất"
        if (first.key in NOT_NAME_START and not (named_road and first.key in {'chợ', 'cầu', 'thông', 'sông', 'bàn'})) or re.fullmatch(r'[pq]\d{1,2}|kd', first.key):
            return None
        if first.key == 'số' and begin + 1 < len(words) and re.fullmatch(r'\d{1,3}[a-z]?', words[begin + 1].key):
            if _measure(text, words[begin + 1].end):
                return None
            return begin + 1, f'Số {words[begin + 1].raw.upper()}', f'số {words[begin + 1].key}'
        if first.key.isdecimal() and begin + 2 < len(words) and words[begin + 1].key == 'tháng' and words[begin + 2].key.isdecimal():
            return begin + 2, f'{int(first.key)}/{int(words[begin + 2].key)}', f'{int(first.key)}/{int(words[begin + 2].key)}'
        date = re.match(r'(\d{1,2})/(\d{1,2})(?![\d/.]|\s*(?:m|x)\b)', text[first.start:first.start + 8])
        if date and 1 <= int(date[1]) <= 31 and 1 <= int(date[2]) <= 12:
            return begin + 1, date[0], date[0]
        size = 0
        while begin + size < len(words) and size < 6:
            word = words[begin + size]
            if size and not NAME_GAP.match(text[words[begin + size - 1].end:word.start]):
                break
            following = words[begin + size + 1].key if begin + size + 1 < len(words) else ''
            if (word.key, following) in BREAKS or (word.key == 'từ' and following[:1].isdigit()) or (
                    word.key in (STOP if first.raw.isupper() else HARD_STOP)
                    and (size != 1 or (first.key, word.key) != ('liên', 'phường'))):
                break
            if not word.raw[0].isupper() and not (size and word.raw[0].isdecimal()):
                break
            numbered = re.fullmatch(r'\d{1,2}[a-e]?', word.key)
            if any(char.isdigit() for char in word.key) and (size or word.key.isdecimal()) and (
                    not numbered or size == 0 or _measure(text, word.end)):
                break
            # Do not mix "Lê Lợi" with a following all-capitals phrase, or the reverse.
            if size and len(word.raw) > 1 and not word.raw[0].isdecimal() and word.raw.isupper() != first.raw.isupper():
                break
            size += 1
        keys = [word.key for word in words[begin:begin + size]]
        size = self._trim(keys, address)
        if size == 0:
            return None
        key = ' '.join(keys[:size])
        known = key in self._known(address)
        if size == 1 and not known and not re.fullmatch(r'[a-zđ]{1,2}\d{1,3}[a-z]?', key):
            # "đường Láng, phường Láng": one word needs both a road label and a following unit.
            if not (words[begin - 1].key == 'đường' and first.raw.istitle() and self._chained(text, words, begin + 1, address)):
                return None
        if size == 1 and not known and re.fullmatch(r'[mp]\d+|q\d+', key):
            return None
        if (address and key in address.province.keys) or key == 'đại lộ':
            return None
        last = begin + size - 1
        return last, display([word.raw for word in words[begin:begin + size]]), key

    def _trim(self, keys: list[str], address: Resolution | None) -> int:
        """Prefer the longest known street; otherwise cut a trailing district, ward or province."""
        known = self._known(address)
        if len(keys) <= 4 and self._is_area(' '.join(keys), address):
            return len(keys)
        for size in range(len(keys), 1, -1):
            if ' '.join(keys[:size]) in known:
                # "Mỹ Hòa 3" is not "Mỹ Hòa".
                return size + (size < len(keys) and keys[size][0].isdecimal())
        for kept in KEEP:
            if keys[:len(kept)] == kept:
                return len(kept)
        size = len(keys)
        if address and size > 2:
            for cut in range(2, size):
                if not keys[cut][0].isdecimal() and (self._is_area(' '.join(keys[cut:]), address) or any(
                        self._is_resolved(' '.join(keys[cut:end]), address) for end in range(cut + 2, size))):
                    return cut
        return min(size, 4) if size > 4 else size

    def _route(self, text: str, words: list[Word], begin: int) -> tuple[int, str, str] | None:
        match = ROUTE_CODE.match(words[begin].key)
        if match:
            name = f"{ROUTES[(match[1],)]} {match[2].upper()}"
            return begin, name, name.casefold()
        for size in (2, 1):
            prefix = ROUTES.get(tuple(word.key for word in words[begin:begin + size]))
            if prefix and begin + size < len(words) and re.fullmatch(r'\d{1,4}[a-ln-z]?', words[begin + size].key):
                if re.fullmatch(r'\s*\.?\s*', text[words[begin + size - 1].end:words[begin + size].start]):
                    if prefix == 'ĐT' and _measure(text, words[begin + size].end):
                        return None
                    name = f'{prefix} {words[begin + size].raw.upper()}'
                    return begin + size, name, name.casefold()
        if words[begin].key == 'tỉnh' and begin + 1 < len(words) and re.fullmatch(r'\d{2,4}[a-z]?', words[begin + 1].key):
            return begin + 1, f'ĐT {words[begin + 1].raw.upper()}', f'đt {words[begin + 1].key}'
        return None

    def _nearby(self, text: str, words: list[Word], index: int, group: str, kind: str) -> bool:
        previous: list[str] = []
        position = index - 1
        if kind == 'body' and position >= 0 and words[position].key in {'trên', 'tại'}:
            return any(word.key in {'các', 'những', 'nhiều'} for word in words[max(0, position - 2):position])
        while position >= 0 and len(previous) < (3 if kind == 'title' else 5):
            if re.search(r'[.;!?•|\n]|\s[–-]\s|[–—]', text[words[position].end:words[position + 1].start]):
                break
            if (words[position].key, words[position + 1].key) not in NOT_NEARBY:
                previous.append(words[position].key)
            else:
                previous.append('')
            position -= 1
        if any(word in NEARBY for word in previous) or re.search(r'\d\s*k?m\b', ' '.join(previous[:3] if group != 'alley' else previous[:1])):
            return True
        if kind == 'body':
            window = [word.key for word in words[max(0, index - 12):index]]
            return any(word in {'lh', 'hotline', 'vp', 'zalo'} for word in window) or any(
                pair in {('công', 'ty'), ('văn', 'phòng'), ('liên', 'hệ')} for pair in zip(window, window[1:])
            ) and group != 'front'
        return False

    def _chained(self, text: str, words: list[Word], index: int, address: Resolution | None) -> bool:
        """The name is directly followed by the resolved ward, district or province."""
        if address is None or index >= len(words) or not GAP.match(text[words[index - 1].end:words[index].start]):
            return False
        if words[index].key in {'p', 'q', 'tp', 'phường', 'quận', 'huyện', 'xã', 'tx', 'tt'} or (
                index + 1 < len(words) and (words[index].key, words[index + 1].key) in {
                    ('thành', 'phố'), ('thị', 'xã'), ('thị', 'trấn')}):
            return True
        return any(self._is_resolved(' '.join(word.key for word in words[index:index + size]), address)
                   for size in range(1, 5) if index + size <= len(words))

    @staticmethod
    def _is_resolved(key: str, address: Resolution) -> bool:
        names = set(address.province.keys)
        if address.district:
            names.add(accent_key(address.district.name))
        if address.ward:
            names.add(accent_key(address.ward[0]))
        return key in names and not key.isdecimal()

    @staticmethod
    def _is_area(key: str, address: Resolution | None) -> bool:
        if address is None:
            return False
        province = address.province
        return (key in province.keys or key in province.districts or key in province.shared or
                bool(address.district and key in address.district.wards))

    def _known(self, address: Resolution | None) -> set[str]:
        if address is None:
            return set()
        return self.lexicon.get(address.province.code, {}).keys()

    def _unlabelled(self, text: str, words: list[Word], address: Resolution | None) -> Iterable[Found]:
        """A lexicon street of the same district, written without a label in the title."""
        if address is None or address.district is None:
            return
        streets = self.lexicon.get(address.province.code, {})
        index = 0
        nearby_end = -1
        while index < len(words):
            step = 1
            for size in range(min(5, len(words) - index), 1, -1):
                part = words[index:index + size]
                key = ' '.join(word.key for word in part)
                item = streets.get(key)
                if (item is None or address.district.name not in item['districts'] or self._is_area(key, address)
                        or not part[0].raw[0].isupper()):
                    continue
                if any(not NAME_GAP.match(text[a.end:b.start]) for a, b in zip(part, part[1:])):
                    continue
                step = size
                listed = nearby_end >= 0 and LIST_GAP.match(text[words[nearby_end - 1].end:part[0].start])
                if listed or self._nearby(text, words, index, 'bare', 'title'):
                    nearby_end = index + size
                    break
                number = _number_before(text, words, index, words[index].start)
                score = 1.75 + (1 if self._chained(text, words, index + size, address) else 0) + (0.5 if number else 0)
                yield Found(item['name'], key, index, index + size - 1, score, 'lexicon_title', number)
                break
            index += step


def _measure(text: str, end: int) -> bool:
    return bool(re.match(r'[.,]?\d*\s*(?:m|m2|m²|mét|x|tỷ|triệu|tr|%|pn|wc|tầng|lầu)(?![^\W\d_])', text[end:end + 8], re.I))


def _blocked_number(before: str) -> bool:
    return bool(re.search(r'(?:lô|block|tầng|căn|khu|tòa|toà|ngõ|hẻm|hẽm|ngách|kiệt|tổ|ấp|thôn|quốc lộ|ql|tl|hl|đt|dt|kđt|ct|'
                          r'giá|tháng|quận|phường|đường số|số lô|thửa|cách|gần|chợ|ehome)\s*(?:số\s*)?[:#-]?\s*$', before, re.I))


def _number_before(text: str, words: list[Word], index: int, position: int) -> Span | None:
    """A house number written directly before the street."""
    before = text[max(0, position - 40):position]
    match = re.search(rf'(?:^|[\s:,;.(–-])((?:số\s*nhà|số)\s*[:#]?\s*)?({NUMBER})(\s*,?\s*)(?:đường|phố)?\s*$', before, re.I)
    if not match or _blocked_number(before[:match.start(1) if match[1] else match.start(2)]):
        return None
    # A bare number needs a slash, a label, or the comma of an address ("86, Đường Tản Đà").
    if not (match[1] or '/' in match[2] or ',' in match[3]):
        return None
    if re.fullmatch(r'\d{1,2}/\d{1,2}', match[2]) and not match[1] and ',' not in match[3] and int(match[2].split('/')[1]) <= 12 \
            and int(match[2].split('/')[0]) <= 24 and re.search(r'\d{1,2}/\d{1,2}$', match[2]) and before[:match.start(2)].strip() == '':
        return None
    left = before[:match.start(1) if match[1] else match.start(2)]
    if not match[1]:
        # "Khu A2 - 1, đường ..." and "chợ Bình Nhâm 1, đường ..." are not house numbers.
        if re.search(r'(?:\d[.,]?|\w\s*-)\s*$', left):
            return None
        if '/' not in match[2] and not re.search(r'(?:^|[:;,.(–-]|tại|chỉ|trên|lạc|tiền|nhà|thự|đất)\s*$', left, re.I):
            return None
    offset = position - len(before)
    return offset + match.start(2), offset + match.end(2)


def _street_name(name: str) -> str:
    """Normalised name from an address line: "ĐT 825", "Số 104", "30/4", "Nguyễn Trãi"."""
    key = accent_key(name)
    match = re.fullmatch(r'(quốc lộ|tỉnh lộ|hương lộ|ql|tl|hl|đt|dt|đh|dh)\s*(\d{1,4}[a-z]?)', key)
    if match:
        return f'{ROUTES[tuple(match[1].split())]} {match[2].upper()}'
    return display(name.split())


ALLEY_KINDS = {'hẻm': 'Hẻm', 'hẽm': 'Hẻm', 'hxh': 'Hẻm', 'hxt': 'Hẻm', 'ngõ': 'Ngõ', 'ngách': 'Ngách', 'kiệt': 'Kiệt'}
ALLEY = re.compile(r'\b(hẻm|hẽm|hxh|hxt|ngõ|ngách|kiệt)\s*(?:xe hơi|xe tải|ô tô|oto|nhựa|bê tông)?\s*(?:số\s*)?'
                   r'(\d{1,4}[A-La-l]?(?:[/.][A-Za-z]?\d{1,4}[A-La-l]?){0,4})(?!\w|[.,]\d)(/(?!\d))?', re.I)
# What follows a width ("6m"), a turn count ("1 sẹc", "1/") or a vehicle size ("3 gác", "4 chỗ").
ALLEY_MEASURE = re.compile(r'\s*(?:(?:[-–]|đến)\s*\d+(?:[.,]\d+)?\s*)?(?:m|m2|m²|mét|met|x|×|chỗ|chổ|gác|bánh|sẹc|sẹt|xẹt|xẹc|xuyệt|xuyẹt|xoẹt|trục|tầng|lầu|trệt|tấm|pn|phòng|tỷ|tỉ|tr|'
                           r'triệu|tấn|xe|ô|oto|bước|phút|mặt|thông|căn|km|mấy|ngày|lô)(?![^\W_])', re.I)


def find_alley(resolver: StreetResolver, text: str, address: Resolution | None,
               street: dict[str, Any] | None) -> tuple[str, Span, float] | None:
    """The numbered alley of the property, best supported by the title and by its street."""
    best: tuple[float, int, str, Span] | None = None
    segments = resolver.segments(text, address)
    if street and street['rule_id'] == 'street_old_line':
        segments = [('title', max(0, street['start'] - 60), street['end'])] + segments
    seen: Counter = Counter()
    for kind, begin, end in segments:
        words = words_of(text, begin, end)
        starts = {word.start: index for index, word in enumerate(words)}
        for match in ALLEY.finditer(text, begin, end):
            number, slash = match[2], match[3]
            first = re.match(r'\d+', number)[0]
            if ALLEY_MEASURE.match(text[match.end():match.end() + 12]) or len(first) > 4 or first.startswith('00'):
                continue
            if (slash or '.' in number) and int(first) < 20:
                continue
            index = starts.get(match.start())
            if index is None or (match[1].casefold() == 'kiệt' and index and words[index - 1].raw[0].isupper()
                                 and match[1][0].isupper()):
                continue
            if resolver._nearby(text, words, index, 'alley', kind) or (index and words[index - 1].key in {'như', 'hông', 'cửa', 'đi'}):
                continue
            value = f"{ALLEY_KINDS[match[1].casefold()]} {number.replace('.', '/').upper()}"
            seen[value] += 1
            score = 2.0 if kind == 'title' else 1.0
            if street and 0 <= street['start'] - match.end() <= 12 and not re.search(r'[.;!?]', text[match.end():street['start']]):
                score += 2
            if re.search(r'(?:địa chỉ|vị trí|tọa lạc|toạ lạc|tại|bán nhà|bán đất|nhà|đất)\W{0,3}(?:trong|mặt)?\s*$',
                         text[max(0, match.start() - 20):match.start()], re.I):
                score += 1
            # Keep the source order between equal scores.
            candidate = (score, -match.start(), value, (match.start(), match.end(2)))
            if best is None or candidate[:2] > best[:2]:
                best = candidate
    if best is None:
        return None
    score = best[0] + 0.5 * (seen[best[2]] > 1)
    return best[2], best[3], 0.9 if score >= 3 else 0.8 if score >= 2 else 0.7


def explicit_house_number(text: str) -> tuple[str, Span] | None:
    """"Số nhà 22" that is not somebody else's house."""
    for match in re.finditer(rf'\bsố\s*nhà\s*[:#-]?\s*({NUMBER})(?![\w.])', text, re.I):
        before = {word.key for word in words_of(text, max(0, match.start() - 25), match.start())}
        if not before & NEARBY:
            return match[1].upper(), match.span(1)
    return None


class LocationExtractor:
    """Administrative units, then street and house number."""

    def __init__(self, streets: dict[str, dict[str, Any]] | None = None) -> None:
        self.address = AddressResolver()
        self.street = StreetResolver(streets)

    def apply(self, text: str, structured: dict[str, Any], evidence: list[dict[str, Any]]
              ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        structured, evidence, warnings, address = apply_address(text, structured, evidence, self.address)
        structured, evidence = apply_street(text, structured, evidence, address, self.street)
        if address:
            values, items, more = convert(text, address, self.address.gazetteer)
            structured = {**{name: value for name, value in structured.items() if name not in CONVERTED}, **values}
            structured.update(full_addresses(structured, address, text, self.address.gazetteer))
            evidence = sorted(evidence + items, key=lambda item: item['start'])
            warnings = warnings + more
        return structured, evidence, warnings


def apply_street(text: str, structured: dict[str, Any], evidence: list[dict[str, Any]],
                 address: Resolution | None, resolver: StreetResolver) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    values, items = resolver.resolve(text, address)
    if 'house_number' not in values:
        number = explicit_house_number(text)
        street = next((item for item in items if item['field'] == 'street'), None)
        # A number far from the street belongs to another address in the same listing.
        if number and (street is None or 0 <= street['start'] - number[1][1] <= 40):
            values['house_number'] = number[0]
            items.append({'field': 'house_number', 'value': number[0], 'rule_id': 'house_number_explicit',
                          'text': text[slice(*number[1])], 'start': number[1][0], 'end': number[1][1],
                          'confidence': 0.8})
    street = next((item for item in items if item['field'] == 'street'), None)
    alley = find_alley(resolver, text, address, street)
    if alley:
        value, span, confidence = alley
        values['alley'] = value
        items.append({'field': 'alley', 'value': value, 'rule_id': 'alley_number', 'text': text[slice(*span)],
                      'start': span[0], 'end': span[1], 'confidence': confidence})
    return {**structured, **values}, sorted(evidence + items, key=lambda item: item['start'])


# ---- lexicon ---------------------------------------------------------------------

def build_lexicon(records: Iterable[tuple[str, Resolution | None]]) -> dict[str, dict[str, Any]]:
    """Streets seen in labelled positions of at least MIN_LEXICON listings, by province."""
    resolver = StreetResolver({})
    names: dict[tuple[str, str], Counter] = defaultdict(Counter)
    districts: dict[tuple[str, str], Counter] = defaultdict(Counter)
    trusted: set[tuple[str, str]] = set()
    for text, address in records:
        if address is None or address.district is None:
            continue
        seen: dict[str, str] = {}
        if address.method == 'old_line':
            line = resolver._address_line(text, address)
            if line:
                seen[accent_key(line[0])] = line[0]
                trusted.add((address.province.code, accent_key(line[0])))
        for kind, begin, end in resolver.segments(text, address):
            words = words_of(text, begin, end)
            for item in resolver._labelled(text, words, kind, address):
                if item.method.startswith(('front', 'road')) and not any(char.isdigit() for char in item.key):
                    seen.setdefault(item.key, item.name)
        for key, name in seen.items():
            names[(address.province.code, key)][name] += 1
            districts[(address.province.code, key)][address.district.name] += 1
    lexicon: dict[str, dict[str, Any]] = defaultdict(dict)
    for (province, key), counter in sorted(names.items()):
        total = sum(counter.values())
        if total >= MIN_LEXICON or (province, key) in trusted:
            lexicon[province][key] = {'name': counter.most_common(1)[0][0], 'listings': total,
                                      'districts': sorted(districts[(province, key)])}
    return dict(lexicon)


@lru_cache(maxsize=1)
def load_streets() -> dict[str, dict[str, Any]]:
    path = DATA / 'streets.json'
    return json.loads(path.read_text(encoding='utf-8'))['streets'] if path.exists() else {}
