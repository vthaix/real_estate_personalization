# Bóc tách tên đường, số nhà và hẻm/ngõ

Dữ liệu: `data/batches/data_01.json`, 4.604 tin. Không dùng OSM hay danh mục đường bên ngoài.

## Phương pháp

Mã nguồn: `address/street.py`, chạy sau khi đã biết tỉnh, huyện, xã. Các nguồn, theo thứ tự tin cậy:

1. `street_old_line`: dòng địa chỉ của radanhadat.vn; nếu dòng `( Cũ )` không có đường thì lấy ở địa chỉ mới.
2. `street_front_*`, `street_place_*`, `street_road_*`, `street_alley_*`: tên sau nhãn ("mặt tiền", "địa chỉ", "đường/phố", "hẻm/ngõ"), ở tiêu đề (`_title`) hoặc mô tả (`_body`). Điểm cao hơn khi theo sau là phường/quận, khi lặp lại, và khi có trong danh mục.
3. `street_lexicon_title`: tên không có nhãn trong tiêu đề ("LÊ ĐỨC THỌ, GÒ VẤP"), chỉ nhận khi danh mục tự học có đường đó **trong cùng quận/huyện**.

Danh mục tự học `data/admin/streets.json` (240 đường, 23 tỉnh) gồm tên xuất hiện sau nhãn ở ít nhất 2 tin, hoặc trong dòng địa chỉ của trang.

Loại bỏ: đường được nhắc như mốc lân cận (gần, cách, sát, ra, nối, sau...), tên khu vực ("mặt tiền Sơn Trà"), bề rộng ("đường 10.5m"), tổ dân phố, thông tin liên hệ của môi giới.

## Quy ước giá trị

- `street`: tên không kèm chữ "đường/phố", viết hoa đầu từ. Tên đường có số: `Số 12`. Đường ngày tháng: `26/3`. Quốc lộ, tỉnh lộ: `QL 1A`, `TL 10`, `ĐT 743C`, `HL 2`.
- Nhà trong hẻm/ngõ lấy tên đường của hẻm: "hẻm 183 Nguyễn Văn Khối" → `street = Nguyễn Văn Khối`.
- `house_number`: chỉ số nhà thật (`105/76/18`, `79B`). Số hẻm/ngõ đứng riêng **không** phải số nhà mà nằm ở `alley`.
- `alley`: hẻm/ngõ có số của bất động sản, kèm loại: `Hẻm 183`, `Ngõ 36`, `Hẻm 86/30`. `hẽm`, `HXH`, `HXT` quy về `Hẻm`; dấu chấm thay gạch chéo được chuẩn hóa (`26.3H` → `26/3H`). Không lấy bề rộng ("hẻm 6m"), số xẹt ("hẻm 1 sẹc", "hẻm 1/"), loại xe ("hẻm 3 gác"). Chỉ lưu một hẻm mỗi tin; ngách lồng trong ngõ chưa tách riêng.

## Kết quả

| Trường | Trước | Sau | Giữ nguyên | Đổi | Mới có | Bỏ |
|---|---:|---:|---:|---:|---:|---:|
| street | 455 | 1.789 | 375 | 39 | 1.375 | 41 |
| house_number | 110 | 194 | – | – | – | – |
| alley | 0 | 116 | – | – | 116 | – |

Theo trang: street có ở 1.383/3.992 tin bds.com.vn và 406/612 tin radanhadat.vn. Các trường khác không đổi ở tin nào. Trong mẫu giá trị bị bỏ đã đọc, phần lớn là mốc lân cận ("chỉ 400m ra Quốc lộ 20" trước đây thành số nhà 20).

### Độ chính xác

| Phép đo | Kết quả |
|---|---|
| Mẫu 1: 70 cặp (đường, quận) khác nhau, bds.com.vn | 62/70 đúng (88,6%) |
| Mẫu 2: 60 cặp khác nhau, lấy sau vòng sửa kế tiếp | 53/60 đúng (88,3%) |
| Độ phủ: 60 tin gán nhãn trước khi viết luật, 21 tin có đường rõ ràng | tìm đúng 16/21 (76%) |
| Cùng 60 tin: tin không có đường nhưng bị gán | 4/35 trước khi sửa; một ca thứ năm hóa ra nhãn sai |
| Số nhà bds.com.vn: 65 giá trị khác nhau | khoảng 61 đúng (94%) |
| Hẻm/ngõ: đọc hết 106 giá trị khác nhau | 105/106 trước lần sửa cuối |
| Che dòng địa chỉ radanhadat.vn rồi dò từ mô tả | trả lời 128/336, đúng 112 (87,5%) |

### Đo lại trên nhãn và trên dữ liệu mới

200 tin của `data_01` do AI (`ai-claude`) đọc và gán nhãn khi không nhìn kết quả máy, tính trọng số theo tầng:

| Trường | Precision (95%) | Recall (95%) |
|---|---:|---:|
| province | 100,0% | 100,0% |
| district | 98,0% (96–100) | 98,0% (96–100) |
| ward | 96,2% (93–99) | 93,9% (89–97) |
| street | 100,0% | 74,8% (65–85) |
| house_number | 100,0% | 80,9% (57–99) |
| alley | 100,0% | 100,0% |

812 tin mới từ MongoDB, chưa từng dùng để chỉnh luật: quận/huyện có ở 100%, phường/xã 99,1%, đường 35–36%. Đọc 75 cặp (đường, quận) **chưa xuất hiện ở đợt cũ**: 63 đúng, 11 sai, 1 không chắc, khoảng **84–85%**, trước khi sửa các lỗi vừa thấy.

Precision 100% của street, house_number và alley trong bảng **không nên trích dẫn**: chỉ dựa trên 72 giá trị đường, 11 số nhà, 3 hẻm, và nhãn được gán từ bản rút gọn (tiêu đề cùng các câu nhắc địa danh) bởi chính bên viết luật. Với đường, dùng 84–88% (mỗi đường tính một lần). Khoảng tin cậy bootstrap suy biến thành 100–100 khi mẫu không có ca sai nào; nó không có nghĩa là chắc chắn.

Lỗi quận/huyện và phường/xã còn lại hầu hết do **breadcrumb người đăng chọn sai** (tiêu đề "Phường 13, Gò Vấp" nhưng breadcrumb ghi Phú Nhuận). Trong mẫu có 27 tin sai quận hoặc phường, 22 tin có cảnh báo, nhưng mẫu cố ý lấy dư tin cảnh báo. Tính trọng số thì ước khoảng 49 tin sai có cảnh báo và khoảng 163 tin sai **không** có cảnh báo trong 4.604 tin (suy từ 5 ca, sai số lớn). Từ 24/11/2026 tiêu đề ghi đủ phường và quận được ưu tiên hơn breadcrumb (32 tin đổi, đọc cả 32 đều khớp tiêu đề); trên nhãn, phường sai giảm từ 20 xuống 14 ca và quận từ 13 xuống 12. Các số ở bảng trên đo trước thay đổi này. Quy tắc được viết sau khi đã xem các ca sai trong chính mẫu, nên mức giảm có thể lạc quan.

Cách đọc các số này:

- **Người đánh giá là trợ lý AI**, đọc đoạn text quanh giá trị, không phải nhãn của nhóm nghiên cứu. Cần người kiểm tra lại nhãn trong `data/labeled/address_sample_200.csv` trước khi đưa vào bài.
- Hai mẫu precision và phép đo độ phủ được tính **trước** khi sửa các lỗi thấy trong chính mẫu đó; chưa đo lại sau lần sửa cuối.
- Mẫu 60 tin gán nhãn từ 620 ký tự đầu nên bỏ sót một đường nằm sâu hơn (Nguyễn Đình Hoàn).
- Mẫu 1 và 2 mỗi đường chỉ tính một lần. Tỷ lệ theo số tin có thể khác vì tin đăng lặp.
- Danh mục tự học dựng từ chính đợt dữ liệu này (khi đo đã loại 60 tin nhãn), nên cần đo lại trên đợt cào mới.

## Giới hạn

- Nhiều tin bds.com.vn không ghi tên đường, nên độ phủ 35% không có nghĩa 65% bị sót: trong mẫu 60 tin, chỉ 21 tin có đường rõ ràng.
- Chưa bắt được tên không nhãn và chưa có trong danh mục ("BÙI QUANG LÀ - GÒ VẤP"); danh mục lớn dần theo dữ liệu cào.
- Lỗi còn lại chủ yếu: tên khu vực hoặc khẩu hiệu đứng sau "mặt tiền", và địa chỉ môi giới/quảng cáo trong mô tả.
- Lỗi chính tả của người đăng được giữ nguyên ("Lương Đình Của").
- Số đo hẻm/ngõ lấy trên chính các giá trị đã dùng để chỉnh luật, nên lạc quan; độ phủ hẻm chưa đo. Hẻm chỉ có ở bds.com.vn.
- `confidence` là mức cố định theo cách bóc, chưa hiệu chỉnh xác suất.

## Chạy lại

```bash
cd extraction
python3 -m address.build_streets --input data/batches/data_01.json
python3 main.py extract --input data/batches/data_01.json
```
