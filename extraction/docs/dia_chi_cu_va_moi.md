# Địa chỉ cũ và mới

Mỗi tin có hai địa chỉ: hệ **3 cấp** trước 01/07/2025 và hệ **2 cấp** sau đó. Mã nguồn: `address/conversion.py`.

| Trường | Nội dung |
|---|---|
| `province`, `district`, `ward` và `*_code` | Địa chỉ cũ |
| `new_province`, `new_ward`, `new_province_code`, `new_ward_code` | Địa chỉ mới |
| `full_address_old`, `full_address_new` | Chuỗi đầy đủ để hiển thị |
| `new_address_method` | Địa chỉ mới lấy từ đâu |
| `new_ward_candidates` | Các phường mới có thể, khi phường cũ bị chia |

`street`, `house_number`, `alley` dùng chung cho cả hai.

## Cách xác định địa chỉ mới

| `new_address_method` | Cách | Số tin (5416) |
|---|---|---:|
| `converted` | Phường cũ nhập trọn vào một phường mới | 3663 |
| `converted_history` | Như trên, qua một lần sáp nhập trước 2025 | 161 |
| `site` | Trang ghi sẵn (radanhadat.vn) | 597 |
| `text` | Phường cũ bị chia; tin nêu rõ một phường mới | 43 |
| `ambiguous` | Phường cũ bị chia, tin không nói phần nào: **để trống** `new_ward`, liệt kê ứng viên | 820 |
| `province_only` | Không biết phường cũ: chỉ có tỉnh mới | 132 |

Địa chỉ mới suy ra (`converted`, `converted_history`) không có `evidence` vì không nằm trong text gốc; `site` và `text` thì có.

## Nguồn và kiểm chứng

`data/admin/conversion.json`, dựng bằng `address/build_conversion.py`:

- Nguồn chính: provinces.open-api.vn v2 (`/w/{code}/to-legacies/`), khớp theo mã.
- Đối chiếu và lịch sử trước 2025: `tranngocminhhieu/vietnamadminunits` (MIT), ghim commit.

| Kiểm tra | Kết quả |
|---|---|
| Hai nguồn cho cùng kết quả | 99,63% trong 10.025 phường/xã có ở cả hai; nơi khác nhau thì lấy hợp, coi là mơ hồ |
| So với địa chỉ mới radanhadat.vn tự ghi, phường cũ có một đích | 467/467 khớp |
| Như trên, phường cũ bị chia: địa chỉ trang ghi nằm trong danh sách ứng viên | 124/124 |

10.051 phường/xã cũ: 9.561 có một đích, 473 bị chia, 17 chưa có đích (Sơn La, Bắc Giang, Thanh Hóa, Hà Tĩnh, Huế, Quảng Nam, Lâm Đồng). Trong 1.118 tên đã sáp nhập trước 2025, nối được 1.077.

## Giới hạn

- Phép so với trang chỉ gồm tin radanhadat.vn, chủ yếu TP.HCM, Hà Nội và Đà Nẵng; hai nguồn quy đổi có thể không hoàn toàn độc lập.
- Địa chỉ mới đúng khi phường cũ đúng: breadcrumb sai thì cả hai địa chỉ cùng sai.
- Phường sáp nhập trước 2025 mà bị chia thì nguồn chọn phần đông dân nhất.
- Nhóm `text` đã đọc trước khi sửa lỗi tên dài hơn ("Thanh Xuân Trung"); chưa đo riêng độ chính xác.
- Chưa làm chiều ngược lại: tin chỉ ghi địa chỉ mới (không có breadcrumb cũ) chưa được suy ra địa chỉ cũ, vì một phường mới gồm nhiều phường cũ.

## Cập nhật danh mục

```bash
python3 -m address.build_gazetteer  --cache /duong/dan/cache
python3 -m address.build_conversion --cache /duong/dan/cache   # sau build_gazetteer
```
