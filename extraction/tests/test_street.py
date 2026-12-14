from __future__ import annotations

import unittest

from real_estate_personalization.extraction.address.resolver import AddressResolver
from real_estate_personalization.extraction.address.street import LocationExtractor, StreetResolver, build_lexicon


def bds(title: str, province: str, district: str, ward: str, body: str = 'Nhà đẹp.') -> str:
    return (f'{title} Mua bán nhà riêng {province} {district} {ward} Giá : 3 tỷ Thông tin mô tả {body} '
            f'Lưu tin Tìm kiếm theo từ khóa: Mua bán nhà đất Mua bán nhà đất {province} '
            f'Mua bán nhà đất {district} Mua bán nhà đất {ward}')


def hcm(title: str, body: str = 'Nhà đẹp.', district: str = 'Quận Tân Bình', ward: str = 'Phường 14') -> str:
    return bds(title, 'Hồ Chí Minh', district, ward, body)


class StreetTests(unittest.TestCase):
    def setUp(self):
        self.extractor = LocationExtractor()

    def values(self, text):
        structured, evidence, _ = self.extractor.apply(text, {}, [])
        for item in evidence:
            self.assertEqual(text[item['start']:item['end']], item['text'])
            self.assertEqual(structured[item['field']], item['value'])
        return structured.get('street'), structured.get('house_number')

    def test_old_line(self):
        line = 'Xem gói vay 86, Đường Tản Đà, Phường Chợ Lớn, Thành phố Hồ Chí Minh {} Phường 11, Quận 5, Thành phố Hồ Chí Minh ( Cũ )'
        self.assertEqual(self.values(line.format('86, Đường Tản Đà,')), ('Tản Đà', '86'))
        self.assertEqual(self.values(line.format('341/13A, Đường Khuông Việt,')), ('Khuông Việt', '341/13A'))
        self.assertEqual(self.values(line.format('Đường ĐT 825,')), ('ĐT 825', None))
        self.assertEqual(self.values(line.format('968, Đường 3/2,')), ('3/2', '968'))
        self.assertEqual(self.values(line.format('357, đường Trung Văn,')), ('Trung Văn', '357'))
        self.assertEqual(self.values(line.format('')), ('Tản Đà', '86'))

    def test_labels_and_capitals(self):
        self.assertEqual(self.values(hcm('MẶT TIỀN LŨY BÁN BÍCH TÂN BÌNH – 800m2'))[0], 'Lũy Bán Bích')
        self.assertEqual(self.values(hcm('Nhà MT đường Nguyễn Thế Truyện, gần ủy ban'))[0], 'Nguyễn Thế Truyện')
        self.assertEqual(self.values(hcm('Bán nhà đường số 12, 4x16m'))[0], 'Số 12')
        self.assertEqual(self.values(hcm('Đất mặt tiền đường DT743C'))[0], 'ĐT 743C')

    def test_names_containing_common_words_are_not_cut(self):
        for name in ('Lê Thánh Tông', 'Trần Văn Đang', 'Nguyễn Thị Thập', 'Nguyễn Hữu Thọ', 'Tân Kỳ Tân Quý',
                     'Tô Hiến Thành', 'Kinh Dương Vương', 'Phan Huy Ích', 'Tôn Thất Tùng', 'Lý Thường Kiệt', 'Phạm Hữu Lầu', 'Liên Phường', 'Võ Nguyên Giáp'):
            with self.subTest(name):
                self.assertEqual(self.values(hcm(f'BÁN NHÀ MẶT TIỀN {name.upper()} – GIÁ TỐT'))[0], name)

    def test_following_words_are_cut(self):
        self.assertEqual(self.values(hcm('Bán Nhà Mặt Tiền Đỗ Năng Tế Sát Aeon Mall'))[0], 'Đỗ Năng Tế')
        self.assertEqual(self.values(hcm('Nhà Phố mặt tiền đường Thiên Phước Tân Bình Giáp Quận 10'))[0], 'Thiên Phước')
        self.assertIsNone(self.values(hcm('Đất đẹp', 'BẤT ĐỘNG SẢN PHÚ QUÝ ĐÀ LẠT Địa chỉ: 426 Xô Viết Nghệ Tĩnh, Phường 14'))[0])

    def test_date_streets(self):
        self.assertEqual(self.values(hcm('Nhà đẹp', 'Vị trí: Hẻm xe hơi đường 26 Tháng 3, phường 14'))[0], '26/3')

    def test_single_word_and_elegant_context(self):
        text = bds('Nhà đẹp', 'Hà Nội', 'Quận Đống Đa', 'Phường Láng Thượng', 'Nhà tại đường Láng, phường Láng Thượng')
        self.assertEqual(self.values(text)[0], 'Láng')
        self.assertEqual(self.values(hcm('Nhà sang trọng phố Thái Hà, 44m2'))[0], 'Thái Hà')

    def test_alley_number_is_not_a_house_number(self):
        self.assertEqual(self.values(hcm('Bán nhà hẻm 183 Nguyễn Văn Khối tặng nội thất')), ('Nguyễn Văn Khối', None))
        self.assertEqual(self.values(hcm('Nhà đẹp', 'Vị trí: Hẻm 3m đường Nguyễn Văn Quỳ, Quận 7')),
                         ('Nguyễn Văn Quỳ', None))

    def test_alley(self):
        def alley(text):
            structured, evidence, _ = self.extractor.apply(text, {}, [])
            for item in evidence:
                self.assertEqual(text[item['start']:item['end']], item['text'])
            return structured.get('alley'), structured.get('street'), structured.get('house_number')
        self.assertEqual(alley(hcm('Bán nhà hẻm 183 Nguyễn Văn Khối')), ('Hẻm 183', 'Nguyễn Văn Khối', None))
        self.assertEqual(alley(hcm('BÁN NHÀ HẺM 86/30 LÂM VĂN BỀN')), ('Hẻm 86/30', 'Lâm Văn Bền', None))
        self.assertEqual(alley(hcm('Nhà đẹp', 'Địa chỉ: Số 05, ngõ 36, đường Lê Sỹ Bàng, phường 14')),
                         ('Ngõ 36', 'Lê Sỹ Bàng', '05'))
        self.assertEqual(alley(hcm('Nhà đẹp', 'Địa chỉ tọa lạc tại Ngõ 29, số 62 Võng Thị, Phường 14')),
                         ('Ngõ 29', 'Võng Thị', '62'))
        self.assertEqual(alley(hcm('MẶT TIỀN HẺM SỐ 45/5 ĐƯỜNG LƯƠNG THẾ VINH')), ('Hẻm 45/5', 'Lương Thế Vinh', None))
        self.assertEqual(alley(hcm('Nhà hẻm 26.3H Đỗ Xuân Hợp'))[0], 'Hẻm 26/3H')

    def test_alley_width_turns_and_names_are_not_numbers(self):
        for title in ('Nhà hẻm 6m thông', 'Hẻm 3.5m khu an ninh', 'HẺM Ô TÔ 5.5M', 'Hẻm nhựa 6–7m ô tô tránh', 'hẻm 1 sẹc',
                      'hẻm 1/ đường Tây Sơn', 'hẻm 3 gác', 'hẻm xe hơi 4 chỗ', 'Hẻm ô tô 7 Chổ', 'HXT 4 TẦNG MỚI',
                      'Liên hệ em Kiệt: 0366032479', 'tuyến đường lớn như hẻm 120 Thích Quảng Đức', 'cách hẻm 18 30m', 'Bán nhà hẻm 1 trệt 1 lầu'):
            with self.subTest(title):
                structured, _, _ = self.extractor.apply(hcm(title), {}, [])
                self.assertNotIn('alley', structured)

    def test_house_number_needs_an_address(self):
        self.assertEqual(self.values(hcm('Nhà đẹp', 'Địa chỉ: 105/76/18 Lê Lợi, Phường 14')), ('Lê Lợi', '105/76/18'))
        self.assertEqual(self.values(hcm('Bán nhà 434/32/67 đường Phạm Văn Chiêu')), ('Phạm Văn Chiêu', '434/32/67'))
        self.assertEqual(self.values(hcm('Nhà đẹp', 'Lô số 3 Khu A2 - 1, đường Lê Đức Thọ, P. 14')), ('Lê Đức Thọ', None))

    def test_nearby_and_generic_roads_are_ignored(self):
        for title in ('Nhà cách đường Nguyễn Thị Định 200m', 'Nhà sát mặt tiền Trương Công Định',
                      'Nhà mặt tiền đường rộng 29m', 'HXH QUAY ĐẦU – NHÀ ĐẸP', 'Đất đường 10.5m view công viên',
                      'Tổ dân phố Hạnh Phúc', 'Cửa ngõ Bạch Mai', 'MẶT TIỀN - THIẾT KẾ HIỆN ĐẠI', 'NHÀ 2 MẶT TIỀN KD 1 TRỆT 4 LẦU', 'Nền thổ cư kế phố Ô Dựa',
                      'Đất Mặt Đường Kết Nối Quốc Lộ 24-14', 'HẺM 8M – GARA 2 Ô TÔ', 'CHỈ 50 CĂN 2 MẶT TIỀN – ĐẠI LỘ 50M',
                      'Giảm mạnh nhà mặt tiền TL 10m 76m2', 'HẺM Ô TÔ BÀN CỜ - CÁCH MẶT TIỀN 25M', 'Ô TÔ ĐƯỜNG NHÁNH GIỮA KHU BÃI VƯỢT'):
            with self.subTest(title):
                self.assertIsNone(self.values(hcm(title))[0])

    def test_district_is_not_a_street(self):
        self.assertIsNone(self.values(bds('VILLA 2 MẶT TIỀN SƠN TRÀ', 'Đà Nẵng', 'Quận Sơn Trà', 'Phường Thọ Quang'))[0])

    def test_lexicon_confirms_unlabelled_title_in_the_same_district(self):
        resolver = AddressResolver()
        labelled = [hcm(f'Bán nhà đường Lê Văn Sỹ, lô {n}') for n in range(2)]
        lexicon = build_lexicon((text, resolver.resolve(text)[0]) for text in labelled)
        self.assertEqual(lexicon['79']['lê văn sỹ']['districts'], ['Tân Bình'])
        street = StreetResolver(lexicon)
        text = hcm('NHÀ MỚI - LÊ VĂN SỸ, TÂN BÌNH')
        self.assertEqual(street.resolve(text, resolver.resolve(text)[0])[0]['street'], 'Lê Văn Sỹ')
        other = hcm('NHÀ MỚI - LÊ VĂN SỸ', district='Quận 7', ward='Phường Tân Phong')
        self.assertEqual(street.resolve(other, resolver.resolve(other)[0])[0], {})
        self.assertEqual(StreetResolver({}).resolve(text, resolver.resolve(text)[0])[0], {})


if __name__ == '__main__':
    unittest.main()
