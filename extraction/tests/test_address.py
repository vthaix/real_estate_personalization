from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from real_estate_personalization.extraction.address.gazetteer import canonical, load
from real_estate_personalization.extraction.address.resolver import AddressResolver, apply_address
from real_estate_personalization.extraction.address.street import LocationExtractor
from real_estate_personalization.extraction.agents.rule_learning_agent import RuleLearningAgent
from real_estate_personalization.extraction.memory.rule_memory import RuleMemory

PROJECT = Path(__file__).resolve().parents[1]


def bds(title: str, province: str, district: str, ward: str, body: str = 'Nhà đẹp.', project: str = '') -> str:
    return (f'{title} Mua bán nhà riêng {province} {district} {ward}{project} Giá : 3 tỷ Thông tin mô tả {body} '
            f'Lưu tin Tìm kiếm theo từ khóa: Mua bán nhà đất Mua bán nhà đất {province} '
            f'Mua bán nhà đất {district} Mua bán nhà đất {ward}{project}')


class GazetteerTests(unittest.TestCase):
    def test_covers_the_final_three_level_system_and_current_provinces(self):
        gazetteer = load()
        self.assertEqual(len(gazetteer.provinces), 63)
        self.assertEqual(len(gazetteer.current), 34)

    def test_tone_placement_is_unified_without_touching_qu(self):
        self.assertEqual(canonical('Hoà Bình, Thuỷ Nguyên'), 'Hòa Bình, Thủy Nguyên')
        self.assertEqual(canonical('Quý Quỳnh Hoàn Kiếm'), 'Quý Quỳnh Hoàn Kiếm')

    def test_same_district_name_stays_inside_its_province(self):
        gazetteer = load()
        codes = {gazetteer.find_province(name).find_district('Huyện Châu Thành').code
                 for name in ('Tây Ninh', 'Long An', 'Đồng Tháp')}
        self.assertEqual(len(codes), 3)

    def test_merged_and_renamed_units(self):
        hcm = load().find_province('Hồ Chí Minh')
        district = hcm.find_district('Quận 9')
        self.assertEqual((district.name, district.code), ('9', '769'))
        self.assertEqual(district.find_ward('Phước Long B')[0], 'Phước Long B')
        self.assertEqual(load().find_province('Thừa Thiên Huế').name, 'Huế')
        self.assertEqual(load().find_province('Bình Định').find_district('Thành Phố Qui Nhơn').name, 'Quy Nhơn')


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.resolver = AddressResolver()

    def values(self, text):
        result, warnings = self.resolver.resolve(text)
        if result:
            for item in result.evidence(text):
                self.assertEqual(text[item['start']:item['end']], item['text'])
        return (result.values() if result else {}), warnings

    def test_breadcrumb_numbers_are_not_truncated(self):
        values, _ = self.values(bds('Nhà đẹp', 'Hồ Chí Minh', 'Quận 10', 'Phường 14'))
        self.assertEqual((values['province'], values['district'], values['ward']), ('Hồ Chí Minh', '10', '14'))

    def test_breadcrumb_wins_over_neighbouring_district(self):
        values, _ = self.values(bds('Đất Hóc Môn giáp Quận 12', 'Hồ Chí Minh', 'Huyện Hóc Môn', 'Thới Tam Thôn'))
        self.assertEqual((values['district'], values['ward']), ('Hóc Môn', 'Thới Tam Thôn'))

    def test_breadcrumb_ward_drops_project_name(self):
        values, _ = self.values(bds('Lavida', 'Hồ Chí Minh', 'Quận 7', 'Tân Phong',
                                    project=' Mua bán nhà biệt thự liền kề Lavida Plus'))
        self.assertEqual(values['ward'], 'Tân Phong')

    def test_breadcrumb_repeated_district_means_no_ward(self):
        values, warnings = self.values(bds('Đất', 'Hà Nội', 'Huyện Thạch Thất', 'Huyện Thạch Thất'))
        self.assertEqual(values['district'], 'Thạch Thất')
        self.assertNotIn('ward', values)
        self.assertEqual(warnings, [])

    def test_unknown_ward_is_reported_not_guessed(self):
        values, warnings = self.values(bds('Đất', 'Hà Nội', 'Quận Ba Đình', 'Phường Không Có'))
        self.assertNotIn('ward', values)
        self.assertEqual([item['type'] for item in warnings], ['ADDRESS_UNMATCHED'])

    def test_title_conflict_is_flagged(self):
        values, warnings = self.values(bds('Bán nhà Phường 5 đẹp', 'Hồ Chí Minh', 'Quận Bình Thạnh', 'Phường 25'))
        self.assertEqual(values['ward'], '25')
        self.assertEqual([(item['type'], item['other']) for item in warnings], [('ADDRESS_CONFLICT', '5')])

    def test_full_title_address_replaces_breadcrumb(self):
        for title in ('Lô đất hẻm 4m Lê Đức Thọ, phường 13, Gò Vấp', 'Nhà P13, Q. Gò Vấp giá tốt', 'Nhà P.13 Gò Vấp'):
            with self.subTest(title):
                text = bds(title, 'Hồ Chí Minh', 'Quận Phú Nhuận', 'Phường 11')
                values, warnings = self.values(text)
                self.assertEqual((values['district'], values['ward'], values['district_code']), ('Gò Vấp', '13', '764'))
                self.assertEqual(warnings[-1]['breadcrumb'], ['Hồ Chí Minh', 'Phú Nhuận', '11'])
                rules = {item['field']: item['rule_id'] for item in self.resolver.resolve(text)[0].evidence(text)}
                self.assertEqual(rules, {'province': 'address_breadcrumb', 'district': 'address_title', 'ward': 'address_title'})
        values, _ = self.values(bds('Đất ấp Chánh, xã Đức Lập Hạ, huyện Đức Hòa', 'Long An', 'Huyện Đức Hòa', 'An Ninh Đông'))
        self.assertEqual(values['ward'], 'Đức Lập Hạ')

    def test_incomplete_or_ambiguous_title_keeps_breadcrumb(self):
        for title in ('Nhà Gò Vấp giá rẻ', 'Nhà phường 13 đẹp', 'Nhà sát phường 13, Gò Vấp', 'Nhà gần phường 13, Gò Vấp',
                      'Nhà phường 13, Gò Vấp hoặc phường 5, Bình Thạnh'):
            with self.subTest(title):
                values, _ = self.values(bds(title, 'Hồ Chí Minh', 'Quận Phú Nhuận', 'Phường 11'))
                self.assertEqual((values['district'], values['ward']), ('Phú Nhuận', '11'))

    def test_new_ward_with_suffix_and_old_name_in_title(self):
        values, _ = self.values(bds('ĐẤT PHƯỜNG XUÂN TRƯỜNG – ĐÀ LẠT ( Xuân Thọ cũ)', 'Lâm Đồng', 'Thành Phố Đà Lạt', 'Xuân Thọ'))
        self.assertEqual(values['ward'], 'Xuân Thọ')

    def test_new_ward_name_does_not_replace_an_old_ward(self):
        values, _ = self.values(bds('Căn hộ phường Tân Hưng, Quận 7', 'Hồ Chí Minh', 'Quận 7', 'Tân Phong'))
        self.assertEqual(values['ward'], 'Tân Phong')
        values, _ = self.values(bds('Căn hộ phường Tân Hưng, Quận 7', 'Hồ Chí Minh', 'Quận 4', 'Phường 4'))
        self.assertEqual(values['district'], '7')
        self.assertNotIn('ward', values)
        values, _ = self.values(bds('Căn hộ phường Tân Hưng (cũ), Quận 7', 'Hồ Chí Minh', 'Quận 7', 'Tân Phong'))
        self.assertEqual(values['ward'], 'Tân Phong')

    def test_old_line_gives_both_address_systems(self):
        values, _ = self.values(
            'Trang chủ Mua Chung cư Xem gói vay 1002, Phố Tạ Quang Bửu, Phường Bình Đông, '
            'Thành phố Hồ Chí Minh 1002, Phố Tạ Quang Bửu, Phường 6, Quận 8, Thành phố Hồ Chí Minh ( Cũ ) 1 ngày')
        self.assertEqual((values['district'], values['ward']), ('8', '6'))
        self.assertEqual((values['new_province'], values['new_ward']), ('Hồ Chí Minh', 'Bình Đông'))

    def test_old_line_without_comma_between_addresses(self):
        values, _ = self.values('Xem gói vay Phường Ngũ Hành Sơn, Thành phố Đà Nẵng Phường Hoà Quý, '
                                'Quận Ngũ Hành Sơn, Thành phố Đà Nẵng ( Cũ )')
        self.assertEqual((values['ward'], values['new_ward']), ('Hòa Quý', 'Ngũ Hành Sơn'))

    def test_free_text_both_orders(self):
        values, _ = self.values('Bán nhà tại số 22, Đường Nguyễn Trãi, Phường Bến Thành, Quận 1.')
        self.assertEqual((values['province'], values['district'], values['ward']), ('Hồ Chí Minh', '1', 'Bến Thành'))
        values, _ = self.values('Bán nhà Hải Phòng Huyện An Dương Xã Nam Sơn')
        self.assertEqual((values['district'], values['ward']), ('An Dương', 'Nam Sơn'))

    def test_free_text_needs_context_for_shared_names(self):
        self.assertEqual(self.values('Bán đất huyện Châu Thành giá rẻ')[0], {})
        self.assertEqual(self.values('Bán đất huyện Châu Thành, Tây Ninh')[0]['province'], 'Tây Ninh')

    def test_free_text_ignores_nearby_list_and_ambiguity(self):
        self.assertEqual(self.values('Đất đẹp gần Quận 5, Quận 7 và Quận 1')[0], {})
        values, warnings = self.values('Cần bán nhà Quận 5. Cần bán nhà Quận 7.')
        self.assertEqual(values, {})
        self.assertEqual(warnings[0]['type'], 'ADDRESS_AMBIGUOUS')

    def test_apply_replaces_rule_values_and_keeps_other_fields(self):
        text = bds('Đất Hóc Môn giáp Quận 12', 'Hồ Chí Minh', 'Huyện Hóc Môn', 'Xuân Thới Sơn')
        structured, evidence, _, _ = apply_address(
            text, {'price': 1, 'district': '12'},
            [{'field': 'district', 'value': '12', 'rule_id': 'x', 'text': 'Quận 12', 'start': 0, 'end': 7}],
            self.resolver)
        self.assertEqual((structured['price'], structured['district']), (1, 'Hóc Môn'))
        self.assertEqual([item['rule_id'] for item in evidence if item['field'] == 'district'],
                         ['address_breadcrumb'])


class NewAddressTests(unittest.TestCase):
    def setUp(self):
        self.extractor = LocationExtractor()

    def apply(self, text):
        structured, evidence, warnings = self.extractor.apply(text, {}, [])
        for item in evidence:
            self.assertEqual((text[item['start']:item['end']], structured[item['field']]), (item['text'], item['value']))
        return structured, warnings

    def test_undivided_ward_is_converted(self):
        values, _ = self.apply(bds('Nhà đẹp', 'Hồ Chí Minh', 'Quận 7', 'Tân Phong'))
        self.assertEqual((values['ward'], values['new_ward'], values['new_province'], values['new_address_method']),
                         ('Tân Phong', 'Tân Hưng', 'Hồ Chí Minh', 'converted'))
        self.assertEqual(values['full_address_old'], 'Phường Tân Phong, Quận 7, Thành phố Hồ Chí Minh')
        self.assertEqual(values['full_address_new'], 'Phường Tân Hưng, Thành phố Hồ Chí Minh')

    def test_merged_province_and_ward_merged_before_2025(self):
        values, _ = self.apply(bds('Đất', 'Long An', 'Huyện Đức Hòa', 'Đức Hòa Đông'))
        self.assertEqual(values['new_province'], 'Tây Ninh')
        values, _ = self.apply(bds('Nhà', 'Hồ Chí Minh', 'Quận 5', 'Phường 10'))
        self.assertEqual((values['ward'], values['new_ward'], values['new_address_method']), ('10', 'Chợ Lớn', 'converted_history'))
        values, _ = self.apply(bds('Nhà', 'Hồ Chí Minh', 'Quận 2', 'An Khánh'))
        self.assertEqual((values['district'], values['new_ward']), ('2', 'An Khánh'))

    def test_divided_ward_is_not_guessed(self):
        values, _ = self.apply(bds('Nhà đẹp', 'Hồ Chí Minh', 'Quận 4', 'Phường 4'))
        self.assertNotIn('new_ward', values)
        self.assertNotIn('full_address_new', values)
        self.assertEqual((values['new_address_method'], values['new_ward_candidates']), ('ambiguous', 'Khánh Hội | Vĩnh Hội'))

    def test_divided_ward_is_settled_by_the_text(self):
        values, _ = self.apply(bds('Nhà P. Khánh Hội', 'Hồ Chí Minh', 'Quận 4', 'Phường 4'))
        self.assertEqual((values['new_ward'], values['new_address_method']), ('Khánh Hội', 'text'))
        for title in ('Nhà gần phường Khánh Hội', 'Nhà phường Khánh Hội hoặc phường Vĩnh Hội'):
            values, _ = self.apply(bds(title, 'Hồ Chí Minh', 'Quận 4', 'Phường 4'))
            self.assertEqual(values['new_address_method'], 'ambiguous', title)

    def test_longer_old_ward_name_is_not_a_new_ward(self):
        values, _ = self.apply(bds('Nhà phường Thanh Xuân Trung', 'Hà Nội', 'Quận Thanh Xuân', 'Phường Thanh Xuân Trung'))
        self.assertEqual(values['new_address_method'], 'ambiguous')
        values, _ = self.apply(bds('Nhà phường Thanh Xuân', 'Hà Nội', 'Quận Thanh Xuân', 'Phường Thanh Xuân Trung'))
        self.assertEqual(values['new_ward'], 'Thanh Xuân')

    def test_unknown_ward_gives_only_the_new_province(self):
        values, _ = self.apply(bds('Đất', 'Bình Dương', 'Huyện Dầu Tiếng', 'Huyện Dầu Tiếng'))
        self.assertEqual((values['new_province'], values['new_address_method']), ('Hồ Chí Minh', 'province_only'))
        self.assertNotIn('new_ward', values)

    def test_site_address_is_kept_and_checked(self):
        line = ('Xem gói vay 86, Đường Tản Đà, {}, Thành phố Hồ Chí Minh 86, Đường Tản Đà, Phường 11, Quận 5, '
                'Thành phố Hồ Chí Minh ( Cũ )')
        values, warnings = self.apply(line.format('Phường Chợ Lớn'))
        self.assertEqual((values['new_ward'], values['new_address_method'], warnings), ('Chợ Lớn', 'site', []))
        self.assertEqual(values['full_address_new'], '86 Tản Đà, Phường Chợ Lớn, Thành phố Hồ Chí Minh')
        _, warnings = self.apply(line.format('Phường Bình Đông'))
        self.assertEqual([item['type'] for item in warnings], ['NEW_ADDRESS_CONFLICT'])

    def test_districts_with_the_same_name_stay_separate(self):
        city, _ = self.apply(bds('Nhà', 'Đồng Tháp', 'Thành phố Cao Lãnh', 'Phường 1'))
        rural, _ = self.apply(bds('Nhà', 'Đồng Tháp', 'Huyện Cao Lãnh', 'Xã Mỹ Hiệp'))
        self.assertEqual((city['district_code'], rural['district_code']), ('866', '873'))
        moved, _ = self.apply(bds('Nhà', 'Hà Tĩnh', 'Huyện Kỳ Anh', 'Phường Kỳ Phương'))
        self.assertEqual((moved['ward'], moved['district_code']), ('Kỳ Phương', '449'))


class LearnableTests(unittest.TestCase):
    def test_address_fields_are_never_learned(self):
        fields = json.loads((PROJECT / 'schemas/fields.json').read_text(encoding='utf-8'))['fields']
        with tempfile.TemporaryDirectory() as directory:
            agent = RuleLearningAgent(RuleMemory(directory, fields), fields)
            self.assertIsNone(agent.validate_decision(
                {'text': 'Quận Hoàng Mai'}, {'decision': 'ACCEPT', 'field': 'district', 'keyword': 'Quận',
                                             'value': 'Hoàng Mai', 'normalizer': 'text'}))


if __name__ == '__main__':
    unittest.main()
