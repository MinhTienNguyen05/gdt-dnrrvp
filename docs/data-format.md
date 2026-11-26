# Định dạng và quan hệ dữ liệu

Tên và giá trị các trường nguồn nằm trong `payload`; metadata truy vấn nằm ở
ngoài. Giữ MST và ID nguyên dạng chuỗi, kể cả số 0 đầu và mã chi nhánh.

## DNRRVP: `records_all.jsonl`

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
