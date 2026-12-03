# Vận hành crawler DNRRVP

Luồng chính của repository là crawl danh sách doanh nghiệp rủi ro, vi phạm
(DNRRVP). Các luồng menu và tra cứu chứng từ ở phần sau là tùy chọn.
Chạy lệnh từ thư mục gốc repository; xem [README](../README.md) để cài đặt.
Các lệnh cài Python, Git, OCR và kiểm tra PATH có trong [setup.md](setup.md).
Các ví dụ `.venv/bin/python` dành cho macOS/Linux. Trên Windows, dùng
`.venv\Scripts\python.exe` và đặt `$env:PYTHONUTF8 = "1"` trong PowerShell.

## Luồng chính: crawl DNRRVP

Lệnh gọn cho máy mới: `python run.py`. Launcher tự tạo môi trường, cài thư viện
runtime và gọi `run-all --reports-first --repair-incomplete`; khi hoàn tất hoặc
hoàn tất với ngoại lệ đã ghi nhận, supervisor audit rồi xuất Excel/CSV/JSONL.
Xem README để biết cách nhập CAPTCHA và các lệnh cụ thể theo hệ điều hành.

Chạy toàn bộ danh mục đơn vị thuế và tiếp tục tự động từ checkpoint:

```sh
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

Để chạy một lần giới hạn theo mã cơ quan thuế cấp tỉnh:

```sh
.venv/bin/python -m scrapy crawl dnrrvp -a parent=10100 -a rows=50 -a captcha_mode=manual
```

`rows` nhận giá trị từ 15 đến 50. Dữ liệu và checkpoint chính nằm trong
`data/dnrrvp.sqlite3`; xuất CSV/JSONL bằng `export`, kiểm tra tính nhất quán bằng
`audit`. Luồng này là crawler chính của project.

## Luồng tùy chọn: tra cứu menu và chứng từ

## Chạy

### Kiểm kê các mục menu

Chạy `scrapy crawl gdt_portal_menu` để đọc các trang công khai liên kết từ thanh
menu của cổng tra cứu. Kết quả lưu trong `data/portal_menu/`, gồm HTML gốc,
bảng HTML, trường biểu mẫu, các cột bảng kết quả khai báo trong JavaScript và
báo cáo tình trạng từng URL. Cột khai báo chỉ mô tả giao diện. Dữ liệu trả về
sau khi gửi biểu mẫu cần được thu thập theo phạm vi và đầu vào của từng tra cứu.

### Lấy kết quả các mục menu bằng MST đã crawl

`gdt_portal_lookup` đọc MST từ dữ liệu API và các cơ quan thuế từ SQLite hiện có,
lập hàng đợi cho 11 biểu mẫu tìm kiếm. Nó giữ phiên riêng với crawler DNRRVP,
lưu từng trang qua item pipeline, kiểm tra số trang/số dòng, giữ mọi khóa JSON
nguồn, tải trang chi tiết được giao diện liên kết và tiếp tục từ checkpoint.

```sh
.venv/bin/python -m scrapy crawl gdt_portal_lookup \
  -a date_from=01/01/1990 -a date_to=03/12/2026 \
  -a captcha_mode=auto -a captcha_wait=0
```

Có thể chọn `-a sections=dmnhain,tbphtc` hoặc `-a retry_errors=true` để thử lại
các truy vấn lỗi, tối đa ba lượt. Kích thước trang cố định 20 để tiếp tục an toàn.
File `data/portal_menu/lookup_records.jsonl` giữ toàn bộ trường trong `payload`;
`lookup_details.json` giữ bảng và liên kết chi tiết; `lookup_coverage.json` và
`lookup_audit.json` ghi tiến độ và kiểm chứng. `lookups.sqlite3` là checkpoint.
`lookup_detail_rows.jsonl` chứa các dòng tải thêm qua grid trong trang chi tiết,
như `gettbphdtl.html`. Grid không có số đếm/phân trang đáng tin cậy được giữ dữ
liệu và đánh dấu `coverage_unknown`, không tự coi là đã lấy đủ.
Giới hạn truy cập và CAPTCHA vẫn áp dụng; chạy lại cùng lệnh khi đã đến thời
điểm được phép tiếp tục. CAPTCHA OCR không chắc chắn sẽ dừng để giữ phiên.

Để tự chạy tiếp qua các hạn mức:

```sh
.venv/bin/python -m dnrrvp portal-run-all --date-to 03/12/2026
```

Thêm `--detach` để chạy trong phiên nền riêng, ghi log điều phối vào
`data/logs/portal-supervisor.log`. PID được ghi trong
`data/portal_menu/runner.pid`; kiểm tra thêm khóa tiến trình và request mới
thay vì chỉ dựa vào trạng thái `running` còn lưu trên đĩa.

Trạng thái bộ điều phối ở `data/portal_menu/lookup_runner.json`. Nó dừng khi
CAPTCHA cần người xử lý, bị từ chối truy cập hoặc audit không đạt.
Lỗi mạng tạm thời được tự phục hồi từ checkpoint, có backoff và tối đa năm
lượt khởi động lại liên tiếp khi không có tiến triển. Lịch sử lỗi được giữ
trong SQLite; trạng thái phục hồi nằm ở `lookup_restart.json`.
Trang chi tiết và API bảng chi tiết được tải theo lô tối đa bốn request độc lập
chạy song song, dùng chung hạn mức và cookie. Mỗi phản hồi giữ URL/trang riêng;
crawler đợi cả lô kết thúc trước khi đổi biểu mẫu, token hoặc CAPTCHA. Các bước
tìm kiếm POST vẫn tuần tự. Ba file output được xuất cùng checkpoint và cập nhật
thêm sau mỗi 50 phản hồi chi tiết.
Mặc định riêng bộ điều phối menu là 1.800 request/giờ, với khoảng cách tải tối
thiểu 2 giây; có thể đổi bằng `--requests-per-hour`. Đây là hạn mức nội bộ,
không phải hạn mức được website công bố. Thời gian nghỉ do máy chủ yêu cầu vẫn
được giữ. Trong cùng worker, CAPTCHA đã xác thực được dùng lại; phân trang chỉ
lấy token mới và tải trang tiếp, còn kết quả rỗng vẫn phải xác thực lại.

MST không đủ cho bốn biểu mẫu tra cứu chứng từ đơn/lô: chúng còn yêu cầu mẫu số,
ký hiệu, số chứng từ hoặc file chứng từ. Không dò các số hóa đơn chưa biết.
Khoảng ngày và tập MST là phạm vi hữu hạn của lượt thu thập; hoàn thành hàng đợi
không chứng minh đã lấy mọi hóa đơn hay mọi doanh nghiệp trên toàn website.

### Kiểm tra nhóm và trường chứng từ

Khi crawler menu đã dừng và nhả khóa, có thể chạy bốn biểu mẫu chứng từ với
đầu vào lấy từ dải phát hành đã lưu. Hai spider dùng chung khóa và hạn mức;
không chạy đồng thời để tránh đổi trạng thái phiên giữa lúc gửi file và đọc kết quả.

```sh
.venv/bin/python -m scrapy crawl gdt_document_lookup -a per_kind=3 -a excel_format=xls -a captcha_mode=manual
.venv/bin/python -m dnrrvp coverage
```

Spider lưu checkpoint từng truy vấn; chạy lại tiếp tục các truy vấn còn `pending`.
Lỗi mạng giữ nguyên truy vấn đang chờ để thử lại; không tự chuyển thành thành công.
`xls` là định dạng mặc định; có thể chọn `xlsx` để đối chiếu tương thích.
Nếu tải file trả rỗng trong khi truy vấn đơn lẻ có kết quả, trạng thái là
`unconfirmed_empty`; không dùng kết quả đó để kết luận nhóm đã được crawl đủ.
Báo cáo HTML/JSON và từ điển CSV trong `reports/` phân biệt trường khai báo với
trường có dữ liệu thực. Lệnh tạo báo cáo đọc snapshot SQLite, không ảnh hưởng crawler.

Lệnh `scrapy crawl` lưu qua pipeline vào SQLite; để xuất từng bản ghi CSV/JSONL:

```sh
.venv/bin/python -m dnrrvp export
```

Có thể dùng `-O batches.jsonl` để xem các item theo lô mà spider phát ra. File này
có cấu trúc lô trang; các file `data/records*.csv` và `data/records*.jsonl` từ lệnh
`export` có cấu trúc từng bản ghi và kèm mức độ đầy đủ.

Để tiếp tục tự động qua các khoảng nghỉ theo giờ cho đến khi đủ dữ liệu:

```sh
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

`run-all` theo dõi tiến trình đang chạy nếu có, không mở crawler thứ hai dùng chung
phiên. Khi hết hạn mức giờ, nó đợi đúng thời điểm đã ghi rồi tiếp tục bằng cookie
và token đã lưu. Nó dừng khi cần CAPTCHA nhập tay, khi bị từ chối truy cập hoặc có
lỗi dữ liệu cần xử lý; không xoay IP hay bỏ qua thời gian nghỉ. Kết thúc chỉ khi
`complete=true` và audit đạt; sau đó tự xuất file. Trạng thái ở `reports/supervisor.json`.
Đây là một tiến trình chạy liên tục, không cài cron hay tạo lịch chạy trong ứng dụng khác.

Để phục hồi nhanh các đơn vị API trả thiếu/null qua nút xuất Excel của chính nguồn:

```sh
.venv/bin/python -m dnrrvp run-all --reports-first --rows 50 --captcha-mode auto
```

Lượt này ưu tiên một GET `/searchdnrrvp-report.html` cho mỗi đơn vị chưa hoàn tất,
lưu ZIP/XLS gốc cùng checksum và sáu trường dữ liệu (cột thứ bảy là STT).
Mỗi báo cáo đã lưu được bỏ qua khi khởi động lại; lỗi mạng vẫn do supervisor phục hồi.
Kết thúc lượt báo cáo sẽ audit, xuất file rồi tự chuyển về các truy vấn API còn thiếu.
Lỗi định dạng báo cáo được ghi riêng để không làm mất checkpoint API.

Excel có thể chứa dòng mà API bỏ sót: thực tế đã thấy một đơn vị có 141 dòng Excel,
trong khi API lưu được 135 dòng rồi trả `null`. Đây là dữ liệu bổ sung, không có
đầy đủ 27 trường API và không tự làm đơn vị API trở thành `complete`.
`data/records_report.csv` và `data/records_report.jsonl` chứa dòng Excel;
`matched_api_row` đối chiếu theo sáu trường hiển thị, không ghép theo người đại diện
và không được coi là định danh doanh nghiệp duy nhất. SQLite lưu liên tục trong
`report_results`/`report_items`, còn file xuất là snapshot.

Ở lượt API, một đơn vị đã từng lỗi không lặp thêm hai lần truy vấn/xác thực ngay
cho cùng lỗi `null` hoặc phân trang: nó giữ dữ liệu và hẹn lượt sau theo giới hạn
thử lại. Điều này giảm request lặp, vẫn giữ nguyên kiểm tra đầy đủ.

### Phục hồi đủ trường API và đối chiếu báo cáo

```sh
.venv/bin/python -m dnrrvp run-all --reports-first --repair-incomplete --captcha-mode auto
```

Một số đơn vị có số đếm API gấp đôi số dòng Excel, nhưng tập dữ liệu API đã khớp
báo cáo. Trạng thái `reconciled` chỉ được ghi khi **đa tập** sáu trường hiển thị
khớp hoàn toàn (kể cả số lần xuất hiện), mọi dòng API có đủ 27 khóa nguồn, và có
bằng chứng checksum báo cáo cùng toàn bộ payload API. Số đếm gốc và checkpoint
không bị sửa để ép khớp. Audit kiểm tra lại cả phản hồi gốc và bằng chứng này.
Nếu nhiều dòng API có cùng sáu giá trị hiển thị nhưng **MST khác nhau**, Excel
không đủ cột để phân biệt: vẫn giữ từng MST. Chỉ chấp nhận phần dư này khi mọi
dòng báo cáo đã được bao phủ và từng phần dư trùng các giá trị báo cáo nhưng
có MST riêng biệt; ghi rõ `additional_distinct_taxpayers` trong sự kiện đối chiếu.
Không chấp nhận phần thiếu hoặc gộp các công ty chỉ vì trùng tên.

Đơn vị thực sự thiếu được thử các cửa sổ tối đa 50 dòng, chọn cửa sổ dự kiến
bao phủ nhiều dòng Excel còn thiếu nhất mỗi request, ưu tiên cửa sổ đầy đủ.
Mỗi cửa sổ được ghi riêng vào `recovery_queries`;
bản ghi JSON mới giữ đủ trường ở `recovery_items`, không ghi đè các trang cũ.
Riêng phục hồi phần cuối bị lỗi, ưu tiên kích thước chia hết số dòng báo cáo,
có thể giảm xuống 1–14 dòng (đã kiểm chứng truy vấn 1 dòng lấy được dòng cuối bị
bỏ sót). Đây là đọc nhỏ, không tăng mức tối đa 50 hoặc đổi kích thước trang gốc.
Khởi động lại bỏ qua cửa sổ đã xử lý, lấy token mới trước POST và vẫn giữ hạn mức.
Mỗi đơn vị được khởi tạo bằng truy vấn trang 1 trước khi nhảy đến cửa sổ thiếu,
và đổi trang để làm mới cache khi thay kích thước ở cùng trang. Sau khi sửa luồng
cache, có thể dùng `retry-cache-windows` lúc worker/supervisor dừng để mở một lượt
thử lại các cửa sổ lỗi/rỗng chưa thu được dòng mới. Phản hồi cũ chuyển vào lịch sử
có checksum, không xoá bằng chứng hoặc đặt lại checkpoint gốc.
Kiểm tra mã `ma_cqt` của từng dòng, không chỉ các bộ lọc được phản hồi lặp lại;
dòng cache sai đơn vị được cách ly, không tính vào dữ liệu hoặc bằng chứng đủ.
Khoảng trả lỗi HTML được chia nhỏ dần; một đơn vị được chuyển về cuối hàng đợi
sau 20 request để không giữ các đơn vị khác. Cửa sổ đã thử được lưu bền vững,
không phát lại vô hạn khi khởi động lại.
`records.csv`/`records.jsonl` xuất cả bản ghi API gốc và API phục hồi, có
`source_rows`, `source_method` để nhận biết nguồn. Không coi dòng Excel ít trường
là bản ghi API. `coverage.json` phân biệt `primary_records`, `recovered_records`.

`complete=true` yêu cầu cả 782 đơn vị ở trạng thái `complete` hoặc `reconciled`
và audit đạt. Nếu các cửa sổ hữu hạn vẫn không đối chiếu đủ, tiến trình dừng với
danh sách thiếu; không tự suy luận hoặc điền dữ liệu chưa có từ nguồn.

Với những dòng cuối vẫn lỗi khi phân trang, có thể cung cấp gợi ý MST để truy vấn
hẹp qua đúng trường `mstNhaIn` của giao diện:

```sh
.venv/bin/python -m dnrrvp run-all --tax-hints data/recovery_tax_hints.json --captcha-mode auto --captcha-wait 0
```

File gợi ý gồm `task_id`, `tax_id`, `source`. Gợi ý từ nguồn ngoài chỉ dùng để tìm
kiếm; không chép địa chỉ, tên, trạng thái hay trường dữ liệu khác vào output.
Chỉ JSON đầy đủ từ API gốc, đúng đơn vị, đúng MST và đối chiếu báo cáo mới được
tính vào phục hồi. Cửa sổ có bộ lọc MST được lưu riêng với `tax_hint`, không trùng
khóa hay làm thay đổi cửa sổ tìm kiếm không lọc. CSV ghi `source_method=tax_filter`.

Trong workspace hiện tại có thể sử dụng môi trường Python đã cài của dự án bên cạnh:

```sh
.venv/bin/python -m dnrrvp crawl --rows 50 --captcha-mode auto
```

OCR cục bộ cần chương trình Tesseract có ngôn ngữ `eng`. Mã mặc định được kỳ vọng
dài 6 ký tự theo CAPTCHA đã xác thực thực tế, có thể đổi bằng `--captcha-length`.
Nếu OCR không đọc được chắc chắn, crawler chờ nhập tay tối đa 900 giây. Mở
`reports/captcha-pending.json`, xem ảnh ở trường `image` và ghi mã vào file
`answer_file`. Đừng tải CAPTCHA khác trong lúc nhập vì ảnh mới sẽ thay mã của phiên.
`--captcha-mode manual` bỏ qua OCR; `--captcha-wait` điều chỉnh thời gian chờ.

## Quy trình

1. GET `/dnrrvp.html`: lấy `struts.token.name`, token tương ứng và cookie.
2. GET `/listdmcqt.html?cap=c`: danh mục cơ quan thuế cấp tỉnh.
3. GET `/listdmcqt.html?cap=cc&byma=true&cqt=...`: đơn vị của từng tỉnh. Nguồn
   hiện trả cả chính cơ quan cấp tỉnh trong danh mục này, nên crawler giữ cả đơn vị đó.
4. GET `/Captcha.jpg`, POST `/validcode.html`: lấy và kiểm tra mã trong cùng cookie jar.
5. POST `/searchdnrrvpcqt.html`: gửi bộ lọc đơn vị, `page`, `rows`, CAPTCHA và token.
6. Lưu nguyên JSON từng dòng cùng trang, bộ lọc, HTML/JSON phản hồi và checksum.
7. GET `/getnewtoken.html` theo đúng JavaScript của trang. Đợi token mới rồi mới
   thực hiện POST kế tiếp; không gửi nhiều POST song song với cùng token.

Mặc định ưu tiên 50 dòng/trang cho truy vấn chưa có trang nào được lưu. Chỉ nhận
`--rows` trong khoảng **15–50**, không cho phép 100. Truy vấn dở dang giữ nguyên
kích thước đã ghi trong database, kể cả khi lần chạy mới dùng `--rows 50`.
Việc tăng 15 lên 50 giảm số trang và lượt xin token ở các đơn vị nhiều dữ liệu;
không tăng số request đồng thời. Giới hạn hiện tại là 1.200 request/giờ.

Đã lấy danh mục thực tế 64 tỉnh/thành và 782 đơn vị. Đây là số truy vấn dự kiến,
không phải số doanh nghiệp đã thu được. `reports/coverage.json` là tiến độ hiện tại.

## Tiếp tục và giới hạn

Cookie và token lưu ở `data/session.json` với quyền file `0600`; không chia sẻ hoặc
commit thư mục `data/`. Khi khởi động lại, crawler khôi phục cookie rồi xin token
mới trước khi tìm kiếm, vì POST trước đó có thể đã tiêu thụ token dù mất phản hồi.
Phiên hết hạn được xác thực lại; các trang đã commit không bị xoá hay lấy lại từ đầu.

Mỗi lần chỉ một request, delay cơ sở 1 giây, AutoThrottle và nghỉ 30 giây sau 100
request. Giới hạn mặc định 1.200 request/giờ được lưu qua lần chạy. Đây là ngân
sách nội bộ, chưa phải hạn mức được website công bố; tốc độ thực tế còn phụ thuộc
độ trễ và lỗi nguồn. Có thể đặt mức thấp hơn bằng `--requests-per-hour 600`. HTTP 403,
`Request Rejected`, `Retry-After` dài hoặc lỗi liên tiếp khiến crawler dừng và ghi
thời gian nghỉ. Chạy lại sau thời điểm được chỉ ra, không khởi động lại để xoá hạn mức.
`--max-requests` giới hạn đợt chạy; 0 là không giới hạn tổng đợt, vẫn giữ hạn mức giờ.

```sh
# Kiểm chứng phạm vi nhỏ; các truy vấn còn lại giữ trạng thái chưa hoàn tất.
.venv/bin/python -m dnrrvp crawl --parent 10100 --max-pages 3 --rows 15
.venv/bin/python -m dnrrvp report
.venv/bin/python -m dnrrvp audit
.venv/bin/python -m dnrrvp export
```

Mã thoát: 0 hoàn tất đợt; 2 lỗi cần kiểm tra; 3 tạm dừng theo ngân sách, CAPTCHA
hoặc thời gian nghỉ. Không dùng mã 0 để suy luận đã lấy hết: trường `complete` trong
báo cáo chỉ đúng khi đủ danh mục và tất cả đơn vị đã lấy đủ trang/bản ghi công bố.

### Timeout và lỗi mạng

Timeout, `DownloadFailedError`, lỗi DNS, kết nối bị ngắt/từ chối và phản hồi tải
thiếu được phân loại bằng kiểu lỗi và toàn bộ chuỗi nguyên nhân (kể cả
`Twisted Failure` nằm trong `ResponseFailed`), không chỉ tên lớp bên ngoài.
Các lỗi mạng có thể phục hồi được phân loại `network_retry`, không làm supervisor dừng ngay ở chế độ
`operator_required`. Supervisor lưu số lần lỗi và thời điểm thử lại vào
`data/restart-state.json`, chờ tăng dần rồi khởi động worker bằng cookie đã lưu.
Worker luôn lấy token mới trước khi tìm kiếm lại, vì POST bị timeout vẫn có thể đã
tiêu thụ token. Không phát lại POST với token cũ.

Sau tối đa 5 lượt phục hồi liên tiếp không có tiến triển, supervisor dừng để kiểm
tra. Một đợt có thêm dữ liệu sẽ đặt lại số lần lỗi. HTTP 403/401 và lỗi code vẫn
dừng; chứng chỉ TLS không hợp lệ và lệnh hủy cũng không bị tự thử lại.
HTTP 408/429/500/502/503/504/522/524 chuyển sang nghỉ rồi phục hồi token;
chế độ phục hồi không xoay IP hoặc bỏ qua `Retry-After`.

Để mở một lượt thử lại có giới hạn cho các đơn vị `retry`/`blocked`, khi worker
đang dừng:

```sh
.venv/bin/python -m dnrrvp retry-failed
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

Lệnh này ghi lịch sử lượt thử lại, đặt lại số lần thử của đơn vị lỗi nhưng giữ
checkpoint, dữ liệu, đơn vị đã hoàn tất và thời điểm nghỉ còn hiệu lực. Truy vấn
bị ngắt do lỗi mạng được tiếp tục trước; sau đó xen kẽ ba đơn vị mới với một đơn
vị đến hạn thử lại, tránh bỏ quên một trong hai nhóm.

### Số bản ghi công bố không khớp dữ liệu trả về

Đã ghi nhận phản hồi nguồn có `records=14` nhưng `list` chỉ có 7 dòng. Crawler giữ
các dòng JSON hợp lệ này cùng HTML/JSON gốc, gắn lỗi `reported_count_mismatch`,
và giữ checkpoint tại chính trang đó. Không tăng trang để bỏ qua phần có thể thiếu,
không đánh dấu truy vấn hoàn tất và không ghi đè dữ liệu cũ bằng một phản hồi ít dòng hơn.
Các đơn vị mới được ưu tiên trước các đơn vị đã lỗi nhiều lần.

Khi `records=0` và `list=null`, chỉ xem là ứng viên kết quả rỗng nếu phản hồi lặp lại
đúng bộ lọc tỉnh/đơn vị và không chứa lỗi. Crawler làm mới token, xác thực CAPTCHA
rồi truy vấn lần hai. Chỉ sau hai phản hồi phù hợp mới ghi nhận hoàn tất 0 bản ghi;
phản hồi đầu và bằng chứng xác thực được lưu kèm SHA-256 để audit kiểm tra lại.
`null` khi tổng số bản ghi dương vẫn là dữ liệu thiếu, không được đổi thành 0.

### Khi một đơn vị trả `list: null`

Crawler không coi `null` là danh sách rỗng và không tăng checkpoint. Nó kiểm tra
lại token/CAPTCHA, thử lại cùng trang tối đa hai lần. Nếu vẫn lỗi, đơn vị được
đặt trạng thái `retry`, giữ nguyên dữ liệu đã lưu và hẹn thử lại sau 15 phút;
lần lỗi tiếp theo đợi 30 phút. Các đơn vị khác tiếp tục được thu thập trong cùng phiên.
Sau ba đợt không có tiến triển, đơn vị được cách ly ở trạng thái `blocked`.

Trang lỗi HTTP 200 có thông báo riêng của nguồn “Có lỗi xảy ra… liên hệ admin”
cũng được lưu bằng chứng và hẹn thử lại từng đơn vị theo cơ chế này, kể cả khi
nguồn khai báo sai encoding. HTML lạ khác vẫn dừng để kiểm tra.

Nếu `page`, `records`, `total` không khớp kích thước trang đã lưu
(`pagination_mismatch`), crawler làm mới token và kiểm tra CAPTCHA rồi thử lại
tối đa hai lần. Nếu vẫn sai, chỉ đơn vị đó được hẹn thử lại theo giới hạn trên;
các đơn vị khác tiếp tục. Không sửa tổng số bản ghi theo phỏng đoán, không đổi
kích thước trang dở dang và không tăng checkpoint khi phản hồi chưa hợp lệ.

`run-all` chờ đến hạn khi chỉ còn các đơn vị cần thử lại. Nếu cuối cùng vẫn có đơn
vị bị cách ly, báo cáo giữ `complete=false` và yêu cầu kiểm tra; không thông báo đã
lấy toàn bộ. Xem `unfinished_units`, `next_unit_retry_at` trong `coverage.json`.
Kết quả kiểm tra các dòng còn thiếu nằm trong `reports/full-json-recovery.json`.

## File dữ liệu

- `data/dnrrvp.xlsx`: file Excel chính, một sheet `rename`, 16 cột theo mẫu.
  `python -m dnrrvp export` tạo lại từ cùng snapshot với CSV/JSONL và ghi SHA-256
  trong manifest. Lệnh không cần workbook cũ và sẽ thay thế bản Excel hiện hành.
- `data/dnrrvp.sqlite3`: danh mục đầy đủ thuộc tính, truy vấn, checkpoint và bản ghi.
- `data/records.csv`, `data/records.jsonl`: mọi trường JSON của các dòng đã lấy,
  kèm cơ quan thuế tỉnh, đơn vị, số trang và vị trí dòng. Giữ MST dạng chuỗi.
- `data/records_all.csv`, `data/records_all.jsonl`: bản API cùng các dòng chỉ có
  trong Excel, không cộng trùng các dòng đã khớp. `record_completeness=report_only`
  và `missing_api_fields` cho biết những trường chưa lấy được từ API. Các trường
  đó có giá trị `null` trong JSONL và ô trống trong CSV.
- `data/records_missing_api.csv`, `data/records_missing_api.jsonl`: riêng các dòng
  chưa lấy đủ API, kèm phản hồi báo cáo và lỗi API gần nhất để kiểm tra/thử lại.
- `data/catalog.jsonl`: danh mục và đầy đủ thuộc tính nguồn trả về.
- `data/raw/`: phản hồi gốc; có thể chứa token nên chỉ lưu cục bộ với quyền hạn chế.
- `data/export-manifest.json`: thế hệ file xuất và SHA-256.
- `reports/coverage.json`, `reports/audit.json`, `reports/crawl-stats.json`: độ phủ,
  kiểm tra toàn vẹn và lý do dừng.

Không khử trùng chỉ bằng MST: một doanh nghiệp có thể có nhiều quyết định hoặc
trạng thái. Các trường JSON được giữ nguyên; giá trị chứa HTML cũng được bảo toàn.
Phạm vi là bảng tra cứu của trang được chỉ định, không phải toàn bộ website hóa đơn.

## Kiểm thử

```sh
.venv/bin/python -m pytest -q
```

Có kiểm thử máy chủ giả lập dùng cookie bắt buộc và token một lần: dừng ngay sau
POST, khởi động lại, giữ cookie, đổi token và tiếp tục đúng trang. Các test khác
kiểm tra giới hạn rows, trang sai, thiếu dòng, tổng số bản ghi thay đổi, checksum
và số bản ghi cuối truy vấn. Dữ liệu giả không được tính vào kết quả crawl thực tế.
