# Báo cáo KTPM bằng LaTeX

Tệp chính: `BAO_CAO_KTPM.tex`, mã hóa UTF-8. Bản PDF nằm tại
`../pdf/BAO_CAO_KTPM.pdf`.

Báo cáo có 6 đề mục lớn đánh số La Mã I–VI: Ý tưởng; Pha 1; Pha 2;
Design Patterns trong kiến trúc hệ thống; Đo đạc và so sánh hiệu năng; Kết luận.
Design Patterns là phần IV độc lập, còn UX/UI được rút gọn thành mục hỗ trợ trong Pha 2.
Các mục con, bảng và hình giữ số Ả Rập.
Mục lục, trích dẫn, số bảng và số hình được LaTeX tạo tự động.
Sơ đồ/biểu đồ dùng TikZ và màu đen, trắng, xám. Bìa có khung kép và logo UET
`assets/uet-logo.png` do người dùng cung cấp; ảnh được giữ nguyên. Khi chuyển hoặc
tải lên Overleaf, giữ thư mục `assets` cạnh tệp `.tex`.

Hình 2.1 và Hình 3.1 được vẽ lại bằng TikZ theo hai mô hình kiến trúc nhóm cung cấp:
Pha 1 thể hiện một tiến trình API/scheduler và các lớp nghiệp vụ/JPA; Pha 2 thể hiện
worker, hai API, outbox và luồng LISTEN/NOTIFY. Hai hình mang tên “Kiến trúc Pha 1”
và “Kiến trúc Pha 2”, bố trí trên trang dọc; toàn bộ nhãn được viết ngang.
Các đề mục lớn nối tiếp khi còn đủ chỗ; bảng dài có thể ngắt theo hàng và lặp tiêu đề.
Có thể chỉnh trực tiếp các thành phần và đường nối trong `.tex`.

Phần IV gồm hai bảng Cloud Design Patterns theo hai ảnh nhóm cung cấp:
phòng thủ/tương tranh/lập lịch và sự kiện/dữ liệu/giám sát. Bảng có ba cột
(tên mẫu; tệp và dòng mã; vai trò và cơ chế), chín nhóm mẫu. Tên Gateway
Offloading và Gateway Routing được ghép chung một hàng. Các mô tả được đối chiếu
mã nguồn hiện tại ngày 07/12/2026; Index Table chỉ liên hệ với tối ưu chỉ mục SQL,
còn Cache-Aside được áp dụng ở phía trình duyệt. Hai bảng có thể ngắt theo hàng
và lặp lại tiêu đề để tránh khoảng trống lớn. Mục 4.3 giải thích cách các mẫu phối hợp
trong ba luồng: đặt giá đồng thời; mở/đóng phiên đến hạn; cập nhật trạng thái tới người xem.

Bìa ghi giảng viên Võ Đình Hiếu, lớp SA-INT3105 và ba thành viên:
Nguyễn Duy Trường (24021650), Lê Tuấn Thành (24021626), Vũ Nam Hải (24021460).
Tiêu đề in đậm là “BÁO CÁO BÀI TẬP LỚN / HỆ THỐNG ĐẤU GIÁ TRỰC TUYẾN”;
đã bỏ phần chủ đề riêng. Có thể sửa thông tin trong các macro ở đầu mã LaTeX.

## Biên dịch

Khuyến nghị dùng XeLaTeX. Trên Overleaf, tải bộ mã nguồn có cả `.tex` và thư mục
`assets`, chọn tệp `.tex` làm Main document và đặt Compiler là **XeLaTeX**,
rồi Recompile. Không chọn pdfLaTeX.

Nếu có XeLaTeX trong máy, chạy từ thư mục này 2–3 lần để cập nhật đủ mục lục và trích dẫn:

```powershell
xelatex -interaction=nonstopmode -halt-on-error -output-directory=../pdf BAO_CAO_KTPM.tex
```

Nếu có Tectonic, một lệnh sẽ tự chạy đủ các lượt cần thiết:

```powershell
tectonic --untrusted --outdir ../pdf BAO_CAO_KTPM.tex
```

Times New Roman được dùng khi máy có font; nếu thiếu, mã tự dùng TeX Gyre Termes.
Font mã nguồn dùng Consolas hoặc tệp Latin Modern Mono. Tectonic có thể cần mạng
ở lần chạy đầu để tải tài nguyên TeX. Nội dung báo cáo được biên dịch tại máy.

## Phạm vi nội dung

Số liệu lấy từ các hồ sơ đã dẫn trong tài liệu, bao gồm Google Docs nhóm ngày
27/11/2026 (đọc đủ mục 1–7 và 7 bảng của tab `t.0`). Không chạy lại benchmark trong
lần biên soạn này. Phần ý tưởng được tổng hợp từ chức năng và source hiện có.
Các kết quả khác ngày/khác môi trường và các đề xuất chưa triển khai được phân biệt
trong báo cáo.

Phần đối chiếu mã nguồn dùng baseline `ce88e58` và Pha 2 `fc48129`.
Repository đã có commit `d597d5d` bổ sung sửa SSE và hồ sơ đo; báo cáo này vẫn giữ
mốc đối chiếu đã ghi, không tự chuyển sang phân tích commit mới sau khi pull.
Riêng hai bảng pattern được cập nhật ngày 07/12/2026 và đã kiểm tra lại file/dòng mã
trên checkout hiện tại; phần số liệu hiệu năng và các mốc đối chiếu khác giữ nguyên.
