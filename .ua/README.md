# Hai snapshot kiến trúc KTPM

| Snapshot | Commit | Tệp | Nút | Quan hệ |
|---|---|---:|---:|---:|
| Pha 1 | `ce88e58` | 130 | 448 | 1.169 |
| Pha 2 | `fc48129` | 154 | 532 | 1.593 |

Các file trong thư mục này là kết quả phân tích đã lưu, không phải đồ thị tự cập
nhật theo HEAD. Commit `d597d5d` bổ sung sửa SSE và báo cáo đo chưa được quét lại.

- `knowledge-graph.json`, `meta.json`, `validation.json`: dữ liệu Pha 2 đang được viewer đọc.
- `snapshots/phase-1`, `snapshots/phase-2`: các snapshot để đối chiếu.
- `compare/phase-1`: bản mã nguồn baseline riêng để tra cứu nội dung tệp từ KG Pha 1.
- `viewer`: server Node.js và giao diện dashboard đã đóng gói. Hai thư mục `dist`
  ở đây là tài nguyên chạy cần thiết, được giữ trong Git để người clone có thể mở KG.

Từ thư mục gốc, bấm `Mo-KG-Pha-1.cmd` hoặc `Mo-KG-Pha-2.cmd`; cần Node.js trong PATH.
Hướng dẫn: [Khởi động KG](../docs/KHOI_DONG_KG.md).

Dashboard chỉ bind `127.0.0.1`, cấp token khi chạy. URL/token, PID, log, ảnh kiểm tra,
thư mục trung gian và bản rác được giữ ở local, không đưa vào commit.
