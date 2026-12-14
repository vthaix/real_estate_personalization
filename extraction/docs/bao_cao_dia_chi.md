# Bóc tách địa chỉ theo danh mục hành chính

Dữ liệu: `data/batches/data_01.json`, 4.604 tin (bds.com.vn 3.992, radanhadat.vn 612).

## Phương pháp

1. **Danh mục offline** (`data/admin/gazetteer.json`, dựng bằng `address/build_gazetteer.py`):
   - 3 cấp: provinces.open-api.vn v1, 63 tỉnh, 696 huyện, 10.051 xã (mốc trước 01/07/2025).
   - Lịch sử: 6 commit ghim cố định của `daohoangson/dvhcvn` (10/2019 đến 12/2024), để giữ các đơn vị đã sáp nhập như Quận 2, Quận 9, Kỳ Sơn. Hợp nhất được 754 huyện và 12.676 xã theo cặp (mã, tên).
   - 2 cấp: provinces.open-api.vn v2, 34 tỉnh, 3.321 xã.
   - `data/admin/aliases.json`: tên khác của cùng một đơn vị (ví dụ `Kinh Dương` → `Dương Kinh`).
2. **Khớp từ trên xuống** tỉnh → huyện → xã (`address/resolver.py`), theo thứ tự nguồn:
   - `address_breadcrumb`: breadcrumb cuối tin bds.com.vn.
   - `address_title`: thay breadcrumb khi tiêu đề ghi đủ phường/xã (có nhãn) và quận/huyện khớp danh mục, đúng một địa chỉ, không phải mốc lân cận. Tên phường trùng phường lập ngày 01/07/2025 không được dùng để thay phường cũ. Breadcrumb bị thay ghi ở cảnh báo `ADDRESS_FROM_TITLE`. Chỉ áp dụng cho bds.com.vn.
   - `address_old_line`: dòng địa chỉ `( Cũ )` của radanhadat.vn; địa chỉ mới nằm ngay trước đó.
   - `address_free_text`: cụm địa chỉ trong text, khi không có hai nguồn trên. Nhiều ứng viên ngang nhau thì để trống.
3. **Ghi evidence** có `start`/`end` trên text gốc. Bất thường ghi vào `validation.warnings`:
   `ADDRESS_CONFLICT` (tiêu đề khác địa chỉ của trang), `ADDRESS_UNMATCHED` (tên không có trong danh mục), `ADDRESS_AMBIGUOUS`.

Các trường địa chỉ có `learnable: false` trong `schemas/fields.json`, nên LLM không học luật cho chúng nữa. Đã bỏ 71 luật `district` và 78 luật `ward` học theo từng tên riêng (còn trong lịch sử git).

## Quy ước giá trị

- Tên không kèm loại đơn vị: `district = "7"`, `ward = "Hòa Quý"`; dấu thanh viết kiểu `Hòa`, `Thủy`.
- `province`, `district`, `ward` theo hệ 3 cấp; giữ tên quen dùng như Quận 2, Quận 9.
- `district_code` là mã ở mốc 3 cấp cuối cùng. Đơn vị đã sáp nhập mang mã đơn vị kế thừa: Quận 9 → `769` (TP Thủ Đức).
- `ward_code` là mã của xã/phường đúng như tên trong tin.
- `new_*` là địa chỉ 2 cấp; xem [dia_chi_cu_va_moi.md](dia_chi_cu_va_moi.md).
- Huyện và thành phố/thị xã cùng tên trong một tỉnh (Cao Lãnh, Hồng Ngự, Kỳ Anh, Cai Lậy, Duyên Hải, Long Mỹ) phân biệt bằng `district_code`.

## Kết quả

Số tin có giá trị:

| Trường | Trước | Sau |
|---|---:|---:|
| province | 0 | 4.604 (100%) |
| district | 3.520 (76,5%) | 4.603 (>99,9%) |
| ward | 1.992 (43,3%) | 4.474 (97,2%) |
| new_ward | 0 | 589 |

Giá trị cũ so với giá trị mới:

| Trường | Giống | Khác | Trước đây thiếu |
|---|---:|---:|---:|
| district | 3.244 | 276 | 1.083 |
| ward | 1.527 | 454 | 2.493 |

Ở bước này, mười bốn trường còn lại (giá, diện tích, đường, số nhà, ...) không đổi ở bất kỳ tin nào. Có 89 tin mang cảnh báo: 76 xung đột, 14 không khớp.

Nhánh `address_free_text` được thử riêng trên 3.788 tin bds.com.vn bằng cách che breadcrumb rồi so với breadcrumb. Nó trả kết quả cho 1.726 tin (45,6%):

| Mức `confidence` | Đúng quận/huyện |
|---|---:|
| 0,85 (có tỉnh hoặc phường đi kèm) | 1.235/1.274 (96,9%) |
| 0,70 (chỉ có nhãn quận/huyện) | 399/452 (88,3%) |

Phường/xã của nhánh này đúng 890/1.051 (84,7%).

## Giới hạn

- Các số trên là **độ phủ và mức khớp với breadcrumb**, chưa phải độ chính xác thật: breadcrumb do người đăng chọn và có thể sai. Kết quả đo trên nhãn nằm ở [bao_cao_duong_so_nha.md](bao_cao_duong_so_nha.md). Mẫu này lấy dư tin có cảnh báo (40/200, trong khi toàn bộ dữ liệu chỉ có 89/4.604), nên phải tính trọng số theo nhóm.
- Danh sách từ "lân cận" và các quy tắc `free_text` được chỉnh khi nhìn vào chính dữ liệu này, nên kết quả ở bảng cuối có thể lạc quan. Cần đo lại trên đợt cào mới.
- `confidence` là mức cố định theo phương pháp, chưa hiệu chỉnh xác suất.
- Danh mục lịch sử bắt đầu từ 10/2019. Thay đổi trước đó (Bến Cát tách Bàu Bàng năm 2013, ...) chưa có, khiến vài phường không khớp.
- Quy đổi sang địa chỉ 2 cấp: xem [dia_chi_cu_va_moi.md](dia_chi_cu_va_moi.md).
- Dịch vụ của Cục Thống kê (danhmuchanhchinh.nso.gov.vn) đã được thử và loại: các mốc quá khứ thiếu 7 tỉnh và gán đơn vị hiện tại vào đơn vị cha cũ.
- `daohoangson/dvhcvn` dùng giấy phép GPL-3.0. Cần ghi nguồn, và kiểm tra giấy phép nếu phát hành lại danh mục.

## Chạy lại

```bash
cd extraction
python3 -m address.build_gazetteer --cache /duong/dan/cache   # chỉ khi cập nhật danh mục
python3 main.py extract --input data/batches/data_01.json
```
