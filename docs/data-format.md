# Định dạng và quan hệ dữ liệu

Workbook Excel chứa các cột được làm phẳng. Trong JSONL, các trường nguồn nằm
trong `payload`; metadata truy vấn nằm ngoài. Mã số thuế giữ nguyên số 0 đầu.

## DNRRVP: `data/dnrrvp.xlsx`

Workbook mẫu hiện có một sheet tên `rename`, gồm 48.913 dòng dữ liệu và 16 cột
nghiệp vụ. Tiêu đề cột viết tiếng Việt có dấu, kèm tên tiếng Anh trong ngoặc.
Các cột theo thứ tự là: Mã cơ quan thuế (Tax authority ID), Đối tượng (Subject),
Địa chỉ đối tượng nộp thuế (Taxpayer address), Tên đối tượng nộp thuế (Taxpayer name),
Mã số thuế (Tax ID), Mã số thuế và tên (Tax ID and name), Ghi chú (Note), Mã cơ quan
thuế (Tax authority code), Ngày dừng sử dụng (Use termination date), Ngày quyết định
(Decision date), Ngày thông báo (Notice date), Thông tin tìm kiếm (Search information),
Số quyết định (Decision number), Tên cơ quan thuế (Tax authority name), Thủ trưởng
(Head of authority), Trạng thái báo cáo (Report status).

Đây là bản trình bày cho Excel; MST được giữ dạng văn bản. Workbook chỉ có các cột
nghiệp vụ được chọn, không có metadata crawl như trang, thứ tự dòng, cách thu thập,
trạng thái đầy đủ API hay đường dẫn bằng chứng. Một số giá trị rỗng trong nguồn vẫn
được để trống. Để xem đầy đủ trường nguồn và metadata về độ đầy đủ, dùng các file
`records_all.csv` hoặc `records_all.jsonl`.

Tạo lại bằng `python -m dnrrvp export`. Lệnh dùng cùng snapshot SQLite cho Excel
và CSV/JSONL, không đọc workbook cũ làm template. Số dòng thay đổi theo dữ liệu đã
lưu; nhãn và thứ tự cột được định nghĩa trong `dnrrvp/excel.py`. Đây là đồng bộ
nội dung và cấu trúc, không sao chép định dạng trang trí thủ công của workbook cũ.

| Cột Excel | Trường nguồn |
| --- | --- |
| A — Mã cơ quan thuế (Tax authority ID) | `cqt_id` |
| B — Đối tượng | `doi_tuong` |
| C — Địa chỉ đối tượng nộp thuế | `dtnt_dchi` |
| D — Tên đối tượng nộp thuế | `dtnt_ten` |
| E — Mã số thuế | `dtnt_tin` |
| F — Mã số thuế và tên | `dtnt_tin_ten` |
| G — Ghi chú | `ghi_chu` |
| H — Mã cơ quan thuế (Tax authority code) | `ma_cqt` |
| I — Ngày dừng sử dụng | `ngay_dung_su_dung` |
| J — Ngày quyết định | `ngay_quyetdinh` |
| K — Ngày thông báo | `ngay_thong_bao` |
| L — Thông tin tìm kiếm | `search` |
| M — Số quyết định | `so_qdinh` |
| N — Tên cơ quan thuế | `ten_cqt` |
| O — Thủ trưởng | `thu_truong` |
| P — Trạng thái báo cáo | `tthai_bcao` |

Các nhãn phản ánh file mẫu. `search` là cờ kỹ thuật do API trả về, được giữ để
khớp mẫu; `doi_tuong` giữ mã nguồn, không tự giải mã. Ngày là chuỗi nguồn,
không tự chuyển sang ngày Excel. Mỗi dòng được giữ nguyên, kể cả dòng trùng;
một dòng không nhất thiết tương ứng một doanh nghiệp duy nhất.

## Bản xuất cấu trúc đầy đủ: `records_all.jsonl`

Mỗi dòng là một đối tượng JSON có `source_*`, `payload`,
`record_completeness`, `missing_api_fields` và thông tin bằng chứng nguồn.
MST nằm ở `payload.dtnt_tin`; tên nằm ở `payload.dtnt_ten`.

`full_api` có đủ khóa nguồn, không có nghĩa mọi giá trị khác `null`.
`report_only` là dòng có trong Excel nhưng chưa lấy đủ trường API.
`missing_api_fields` liệt kê các trường thiếu: JSONL ghi `null`, CSV để ô trống.
Không tự điền dữ liệu dựa vào tên hoặc nguồn khác.

## Menu: `lookup_records.jsonl`

| Trường | Ý nghĩa |
| --- | --- |
| `section` | Biểu mẫu nguồn, ví dụ `dmnhain`, `tbphtc`, `hgtsdtc` |
| `query` | Bộ lọc đã gửi: MST, cơ quan thuế, khoảng ngày |
| `source_page`, `source_ordinal` | Vị trí trong kết quả nguồn |
| `payload` | Toàn bộ trường của bản ghi nguồn |

Tùy biểu mẫu, MST ở `payload.dtnt_tin` hoặc `payload.tin`. `query.tin` là đầu vào
tra cứu; ở biểu mẫu cơ quan thuế, nó có thể là MST cơ quan thuế, không được mặc
định là MST doanh nghiệp trong mọi loại dữ liệu.

## Trang chi tiết: `lookup_details.json`

Một mảng JSON; mỗi phần tử có `url`, `status`, `raw_path`, `sha256`, `data`,
`error`. Lọc `status == "saved"` khi sử dụng nội dung đã lưu thành công.

`data.tables` giữ các ô bảng, thuộc tính và liên kết. `data.text` có thể còn
JavaScript; nên ưu tiên dữ liệu có cấu trúc để phân tích. `raw_path` là đường
dẫn bằng chứng cục bộ, không phải URL trên website.

## Dòng chi tiết: `lookup_detail_rows.jsonl`

Mỗi dòng có `source_detail_url`, `source_api_url`, `source_page`,
`source_ordinal`, `payload`. Các trường nguồn thường gặp:

- `ach_ma`/`ach_mau`, `ach_ten`: mẫu và loại ấn chỉ.
- `kyhieu`: ký hiệu hóa đơn/biên lai.
- `tu_so`, `den_so`, `soluong`: dải số và số lượng.
- `ngay_sdung`, `nin_tin`, `nin_ten`: ngày sử dụng, MST và tên nhà in nếu có.

Một dòng thường mô tả một dải số, không phải giao dịch có người mua, mặt hàng
và số tiền. Ghép `source_detail_url` với `lookup_details.json.url`; ghép về kết
quả tra cứu bằng ID thông báo và các tham số phiên bản trong URL.
Một doanh nghiệp có nhiều thông báo, mỗi thông báo có nhiều dòng chi tiết.

## Mức độ đầy đủ

`document_lookups.jsonl` chứa truy vấn `invoice`, `receipt`, `invoice_batch`,
`receipt_batch`. Mỗi dòng giữ `query`, `provenance`, `status`, `result` và `error`.
Kết quả đơn lẻ giữ toàn bộ nhãn/giá trị/liên kết trong `result.fields`.
Đầu vào lấy từ MST đơn vị phát hành và dải số đã công bố; không dùng MST nhà in.
Việc chọn số đầu dải không chứng minh đã có giao dịch sử dụng chứng từ đó.

`saved` là kết quả đã kiểm tra có dữ liệu; `empty_result` là kết quả đơn lẻ rỗng
đã kiểm tra lại. `unconfirmed_empty` ở tra cứu Excel nghĩa là đã gửi file nhưng
chưa xác minh máy chủ đọc được đầu vào; không được tính là đã có dữ liệu nhóm đó.
Các phản hồi HTML/JSON và file Excel được giữ trong `document_raw/`, kèm SHA-256
trong bảng SQLite `document_artifacts`.

Chạy `python -m dnrrvp coverage` để xuất báo cáo nhóm dữ liệu/trường hiện tại.
`field_dictionary.csv` phân biệt trường khai báo ở giao diện, số lần quan sát
trong dữ liệu thực và số giá trị khác null; không tự điền các trường còn thiếu.

`lookup_coverage.json` phân biệt hoàn tất, còn chờ và lỗi. Bảng không công bố số
đếm/phân trang có trạng thái `coverage_unknown`: phản hồi đã được lưu nhưng chưa
đủ bằng chứng kết luận đã lấy đầy đủ bảng.

`lookup_audit.json.passed == true` xác nhận dữ liệu đã lưu khớp bằng chứng nguồn.
Nó không thay thế độ phủ và không chứng minh toàn bộ website đã được crawl.
