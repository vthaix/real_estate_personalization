# Pipeline old_and_new: passed

## crawl_20261124_150635.json (812 tin)

| Trường | Trước | Sau |
|---|---:|---:|
| alley | 2.6% | 2.6% |
| area | 96.3% | 96.3% |
| bathroom | 61.2% | 61.2% |
| bedroom | 67.2% | 67.2% |
| deposit | 0.2% | 0.2% |
| direction | 15.8% | 15.8% |
| district | 100.0% | 100.0% |
| district_code | 100.0% | 100.0% |
| floor_count | 68.7% | 68.7% |
| frontage_width | 29.6% | 29.6% |
| full_address_new | – | 85.5% |
| full_address_old | – | 100.0% |
| house_number | 1.8% | 1.8% |
| house_type | 99.3% | 99.3% |
| legal_status | 54.9% | 54.9% |
| new_address_method | – | 100.0% |
| new_province | 1.0% | 100.0% |
| new_province_code | – | 100.0% |
| new_ward | 1.0% | 85.5% |
| new_ward_candidates | – | 13.7% |
| new_ward_code | – | 85.5% |
| price | 94.8% | 94.8% |
| property_position | 15.0% | 15.0% |
| province | 100.0% | 100.0% |
| province_code | 100.0% | 100.0% |
| road_width | 13.7% | 13.7% |
| street | 35.1% | 35.1% |
| ward | 99.1% | 99.1% |
| ward_code | 99.1% | 99.1% |

Cảnh báo địa chỉ: {'ADDRESS_CONFLICT': 12, 'ADDRESS_FROM_TITLE': 6, 'ADDRESS_UNMATCHED': 2}

Tên chưa có trong danh mục (xem xét thêm vào `data/admin/aliases.json`): Long Bình (1), Trừ Văn Thố (1)

## data_01.json (4604 tin)

| Trường | Trước | Sau |
|---|---:|---:|
| alley | 2.5% | 2.5% |
| area | 93.6% | 93.6% |
| bathroom | 62.3% | 62.3% |
| bedroom | 66.3% | 66.3% |
| deposit | 0.3% | 0.3% |
| direction | 12.4% | 12.4% |
| district | 100.0% | 100.0% |
| district_code | 100.0% | 100.0% |
| floor_count | 59.9% | 59.9% |
| frontage_width | 25.0% | 25.0% |
| full_address_new | – | 81.9% |
| full_address_old | – | 100.0% |
| house_number | 4.2% | 4.2% |
| house_type | 92.7% | 92.7% |
| legal_status | 60.2% | 60.2% |
| new_address_method | – | 100.0% |
| new_province | 12.8% | 100.0% |
| new_province_code | – | 100.0% |
| new_ward | 12.8% | 81.9% |
| new_ward_candidates | – | 15.4% |
| new_ward_code | – | 81.9% |
| price | 92.2% | 92.2% |
| property_position | 14.4% | 14.4% |
| province | 100.0% | 100.0% |
| province_code | 100.0% | 100.0% |
| road_width | 13.1% | 13.1% |
| street | 39.4% | 39.4% |
| ward | 97.3% | 97.3% |
| ward_code | 97.3% | 97.3% |

Cảnh báo địa chỉ: {'ADDRESS_UNMATCHED': 14, 'ADDRESS_CONFLICT': 73, 'ADDRESS_FROM_TITLE': 26}

Tên chưa có trong danh mục (xem xét thêm vào `data/admin/aliases.json`): Trừ Văn Thố (6), Phường Phổ Yên (1), Lai Uyên (1), Hồ Chí Minh (1), Tân Lập (1), Phước Tân (1), Phường Chương Dương Độ (1), Tân Mỹ (1), Tuyên Thạnh (1)

## Độ chính xác trên mẫu có nhãn

Tin có nhãn: 200; người gán: ai-claude 200

| Trường | n | Precision (95%) | Recall (95%) | Sai | Thừa | Sót |
|---|---:|---:|---:|---:|---:|---:|
| province | 200 | 100.0% (100–100) | 100.0% (100–100) | 1 | 0 | 0 |
| district | 198 | 98.1% (96–100) | 98.1% (96–100) | 12 | 0 | 0 |
| ward | 193 | 96.5% (94–99) | 94.2% (90–98) | 14 | 0 | 7 |
| street | 190 | 100.0% (100–100) | 74.8% (65–85) | 0 | 0 | 21 |
| house_number | 199 | 100.0% (100–100) | 80.9% (57–99) | 0 | 0 | 4 |
| alley | 199 | 100.0% (100–100) | 100.0% (100–100) | 0 | 0 | 0 |
