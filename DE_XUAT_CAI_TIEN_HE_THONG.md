# Báo cáo Đề xuất Cải tiến Hệ thống — KTPM (Pha 2)

> **Ngày rà soát:** 03 tháng 12 năm 2026  
> **Phạm vi:** Rà soát mã nguồn Backend (`Spring Boot`), Frontend (`React`/`Nginx`), Docker (`docker-compose.yml`/`Dockerfile`), kiểm thử (`Maven`/`Testcontainers`) và quy trình đối chiếu benchmark (`Pha 1` vs `Pha 2`).  
> **Mục tiêu:** Tổng hợp các điểm có thể tối ưu và khắc phục để đưa hệ thống từ mức hoàn thiện bài tập lớn/demo lên chuẩn vận hành thực tế (production-grade).

---

## 1. Ma trận Tổng hợp Đề xuất

| STT | Hạng mục cải tiến | Nhóm ưu tiên | Thành phần liên quan | Mức độ tác động |
|---:|---|---|---|---|
| 1 | Tách Rate Limit giữa `GET` và `POST` trên `/api/auctions/{id}/bids` | **Cao** (Ổn định & UX) | `frontend/nginx.conf.template` | Tránh lỗi `429` oan khi đọc lịch sử, giữ failover `GET` |
| 2 | Giới hạn tài nguyên container & HTTP Security Headers | **Cao** (Vận hành & Bảo mật) | `docker-compose.yml`, `Dockerfile`, `nginx.conf.template` | Chống OOM toàn host, tăng an toàn HTTP |
| 3 | Xử lý gọn log `AccessDeniedException` khi client SSE ngắt đột ngột | **Cao** (Quan sát & Log) | `SecurityConfig.java`, `ApiExceptionHandler.java` | Làm sạch log vận hành khi đóng stream |
| 4 | Nâng cấp `testcontainers.version` tương thích Docker Desktop mới | **Cao** (Kiểm thử) | `backend/pom.xml` | Chạy được `scripts/test.ps1` chế độ Docker trên Windows |
| 5 | Giảm truy vấn lặp bảng `users` trong mỗi request đặt giá | **Trung bình** (Hiệu năng) | `JwtAuthenticationFilter.java`, `BiddingService.java` | Giảm 1–2 lượt query DB/bid, tăng RPS |
| 6 | Thay thế `MaintenanceLock` toàn cục & `saveAllAndFlush` N+1 khi Admin xóa user | **Trung bình** (Hiệu năng & Lock) | `MaintenanceLock.java`, `JpaBidStore.java`, `AdminService.java` | Tránh timeout giao dịch và chặn ghi toàn hệ thống |
| 7 | Phân nhóm kênh SSE theo `auctionId` thay vì broadcast toàn cục | **Trung bình** (Mở rộng Realtime) | `AuctionEventHub.java`, `RealtimeController.java` | Giảm độ phức tạp gửi từ $O(\text{events} \times \text{clients})$ |
| 8 | Đồng nhất nguồn đồng hồ DB (`clock_timestamp()`) thay cho `Instant.now()` của JVM | **Trung bình** (Đúng đắn phân tán) | `AuctionLifecycleService.java`, `BiddingService.java` | Tránh sai lệch clock skew giữa các node API/Worker |
| 9 | Nâng cấp lưu JWT sang HttpOnly Cookie & hỗ trợ `Idempotency-Key` | **Thấp / Mở rộng** (Bảo mật & UX) | `frontend/src/lib/api.ts`, `BiddingController.java` | Giảm rủi ro XSS, cho phép client retry an toàn |
| 10 | Bổ sung Anti-sniping, đo cặp P1/P2 cùng kernel Kaggle & CI/CD | **Thấp / Mở rộng** (Nghiệp vụ & DevOps) | Nghiệp vụ đấu giá, `KAGGLE_CPU.md`, CI/CD | Hoàn thiện số liệu thống kê & tự động hóa |

---

## 2. Chi tiết Đề xuất theo Nhóm Ưu tiên

### Nhóm 1 — Ưu tiên Cao (Ổn định, Vận hành & Bảo mật)

#### 1. Tách Rate Limit giữa `GET` và `POST` trên `/api/auctions/{id}/bids`
- **Vị trí:** [`frontend/nginx.conf.template`](../frontend/nginx.conf.template#L25-L33)
- **Hiện trạng:** Khối `location ~ ^/api/auctions/[0-9]+/bids$` áp dụng chung `limit_req zone=ktpm_bids burst=20 nodelay` (`10r/s`) và `proxy_next_upstream off` cho **cả phương thức `POST` (đặt giá) lẫn `GET` (xem lịch sử bid)**.
- **Rủi ro:**
  - Khi nhiều người dùng truy cập qua cùng IP (NAT/Wi-Fi) hoặc khi SSE kích hoạt invalidate đồng loạt làm nhiều tab gọi `GET .../bids`, lượng request đọc sẽ tiêu thụ hết quota của thao tác đặt giá `POST` và gây lỗi `HTTP 429`.
  - Chặn `proxy_next_upstream off` đối với `GET` làm mất khả năng tự động failover sang node API thứ 2 nếu một node gặp sự cố tạm thời.
- **Giải pháp đề xuất:** Phân tách xử lý theo `$request_method` (dùng `map $request_method` trong Nginx) để chỉ áp đặt `limit_req zone=ktpm_bids` và `proxy_next_upstream off` cho request `POST`, còn `GET` dùng route `/api/` thông thường với `proxy_next_upstream error timeout http_502 http_503`.

#### 2. Bổ sung giới hạn tài nguyên Docker & HTTP Security Headers
- **Vị trí:** [`docker-compose.yml`](../docker-compose.yml), [`Dockerfile`](../Dockerfile), [`frontend/nginx.conf.template`](../frontend/nginx.conf.template)
- **Hiện trạng:**
  - `docker-compose.yml` chưa khai báo giới hạn CPU/RAM (`cpus`, `mem_limit` hoặc `deploy.resources.limits`) cho 5 container (`postgres`, `backend`, `backend-replica`, `worker`, `frontend`).
  - `Dockerfile` thực thi `ENTRYPOINT ["java","-jar","app.jar"]` mà chưa cấu hình `-XX:MaxRAMPercentage`.
  - Nginx chưa bổ sung các HTTP Security Headers và chưa cấu hình TLS/HTTPS cho môi trường public.
- **Rủi ro:** Khi một tiến trình gặp bão tải hoặc tăng sử dụng bộ nhớ đột biến, container có thể chiếm hết RAM của máy chủ host (OOM killer).
- **Giải pháp đề xuất:**
  - Đặt giới hạn RAM/CPU tường minh cho từng dịch vụ trong `docker-compose.yml` và thêm `-XX:MaxRAMPercentage=75.0` vào `Dockerfile`.
  - Bổ sung trên Nginx các header bảo mật chuẩn (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Content-Security-Policy`) và cấu hình reverse proxy TLS khi đưa lên domain thật.

#### 3. Xử lý gọn log `AccessDeniedException` khi client SSE ngắt kết nối đột ngột
- **Vị trí:** [`backend/src/main/java/com/ktpm/auth/infrastructure/SecurityConfig.java`](../backend/src/main/java/com/ktpm/auth/infrastructure/SecurityConfig.java#L58-L60), [`backend/src/main/java/com/ktpm/common/ApiExceptionHandler.java`](../backend/src/main/java/com/ktpm/common/ApiExceptionHandler.java)
- **Hiện trạng:** Lỗi kết nối SSE thứ #201 trả về `401` đã được khắc phục hoàn toàn về đúng `503` + `Retry-After: 1`. Tuy nhiên, trong log thực tế của `backend-1` khi đóng hàng loạt 200 stream SSE, Tomcat vẫn ghi nhận stack trace `AccessDeniedException` từ `ApplicationDispatcher.include` tới `/error` (`AsyncContextImpl.setErrorState`).
- **Rủi ro:** Gây nhiễu log vận hành (`ERROR`), khiến việc theo dõi cảnh báo thật trở nên khó khăn hơn.
- **Giải pháp đề xuất:** Bắt riêng các ngoại lệ ngắt kết nối phía client (`AsyncRequestNotUsableException`, `ClientAbortException`) ở mức `DEBUG`/`WARN` nhẹ và rà soát `DispatcherType.INCLUDE` cho luồng xử lý lỗi async của Tomcat.

#### 4. Nâng cấp Testcontainers tương thích Docker Desktop mới
- **Vị trí:** [`backend/pom.xml`](../backend/pom.xml#L16)
- **Hiện trạng:** `<testcontainers.version>1.19.7</testcontainers.version>` gặp lỗi `BadRequestException (Status 400)` trên `NpipeSocketClientProviderStrategy` khi chạy với Docker Desktop `29.8.2` trên Windows (buộc phải dùng cờ `-PortablePostgres` trong `scripts/test.ps1`).
- **Rủi ro:** Lập trình viên mới chạy `scripts/test.ps1` mặc định (không cờ) trên máy có Docker Desktop mới sẽ gặp lỗi `ExceptionInInitializerError` tại `DatabaseTest`.
- **Giải pháp đề xuất:** Nâng cấp `testcontainers.version` lên phiên bản mới hơn (`1.20.4+` hoặc `1.21.x`) để hỗ trợ API version của Docker Engine hiện đại.

---

### Nhóm 2 — Ưu tiên Trung bình (Tối ưu Hiệu năng & Mở rộng)

#### 5. Giảm truy vấn lặp bảng `users` trong mỗi request đặt giá
- **Vị trí:** [`JwtAuthenticationFilter.java`](../backend/src/main/java/com/ktpm/auth/infrastructure/JwtAuthenticationFilter.java#L37-L39), [`BiddingService.java`](../backend/src/main/java/com/ktpm/bidding/application/BiddingService.java#L39)
- **Hiện trạng:**
  1. `JwtAuthenticationFilter` truy vấn `users.findById(...)` trên **mọi request** có JWT để đối chiếu `tokenVersion`.
  2. Ngay sau đó, `BiddingService.place()` tiếp tục gọi `users.requireExists(user)` trong transaction đặt giá (và có thể lặp lại nếu CAS retry).
- **Rủi ro:** Phát sinh tối thiểu 2 lượt query DB kiểm tra cùng 1 user cho mỗi thao tác đặt giá, tiêu tốn connection pool và IOPS của PostgreSQL khi tải cao.
- **Giải pháp đề xuất:**
  - Loại bỏ bước `users.requireExists(user)` dư thừa khi `JwtAuthenticationFilter` đã xác thực user tồn tại ngay trước đó (hoặc bắt FK violation nếu user vừa bị xóa).
  - Bổ sung bộ nhớ đệm ngắn hạn (`Caffeine` TTL 2–5 giây) cho thông tin `(userId -> role, tokenVersion)` kết hợp `pg_notify` để vô hiệu hóa cache ngay khi `logout` hoặc Admin xóa tài khoản.

#### 6. Loại bỏ khóa toàn cục `MaintenanceLock` và vòng lặp `saveAllAndFlush` khi Admin xóa user
- **Vị trí:** [`MaintenanceLock.java`](../backend/src/main/java/com/ktpm/auction/infrastructure/MaintenanceLock.java), [`JpaBidStore.java`](../backend/src/main/java/com/ktpm/bidding/infrastructure/JpaBidStore.java#L27-L29), [`AdminService.java`](../backend/src/main/java/com/ktpm/admin/application/AdminService.java)
- **Hiện trạng:**
  - `MaintenanceLock.exclusive()` sử dụng một khóa advisory lock toàn cục duy nhất (`pg_advisory_xact_lock(7312026)`), buộc toàn bộ thao tác đặt giá, tạo phiên và scheduler trên toàn hệ thống phải đứng chờ khi Admin xóa tài khoản/phiên.
  - `JpaBidStore.saveAllAndFlush(List<Bid> bids)` chạy vòng lặp tuần tự `for (Bid b : bids) saveAndFlush(b)` (`N` câu lệnh `UPDATE` riêng lẻ).
- **Rủi ro:** Nếu Admin xóa tài khoản từng đặt giá ở các phiên có hàng nghìn lượt bid, thời gian giữ khóa toàn cục có thể vượt ngưỡng `statement_timeout = 5s` hoặc `transaction-timeout = 8s`, làm gián đoạn toàn sàn đấu giá.
- **Giải pháp đề xuất:**
  - Thay thế vòng lặp `saveAllAndFlush` bằng 1 câu lệnh bulk `UPDATE` (tương tự cơ chế `closeAuction` đã tối ưu ở Pha 2).
  - Thu hẹp phạm vi khóa theo từng `auction_id` thay vì dùng một khóa toàn cục duy nhất cho toàn bộ bảng `auctions`.

#### 7. Phân nhóm kênh SSE theo `auctionId` thay vì broadcast toàn cục
- **Vị trí:** [`AuctionEventHub.java`](../backend/src/main/java/com/ktpm/realtime/infrastructure/AuctionEventHub.java#L71-L73), [`RealtimeController.java`](../backend/src/main/java/com/ktpm/realtime/api/RealtimeController.java)
- **Hiện trạng:** `AuctionEventHub.broadcast()` lặp qua toàn bộ tập `clients` (`for (var emitter : clients)`) để gửi mọi sự kiện `auction-changed` tới tất cả người dùng đang kết nối, bất kể họ đang xem trang nào.
- **Rủi ro:** Khi hệ thống có hàng trăm phiên hoạt động song song, số lượng tác vụ gửi vào `ThreadPoolExecutor(4, 4, ArrayBlockingQueue(1024))` tăng theo $O(\text{events} \times \text{clients})$, dễ làm đầy hàng đợi và kích hoạt ngắt nhầm `ktpm.sse.slow-clients`.
- **Giải pháp đề xuất:** Cho phép client đăng ký theo danh sách phiên đang xem (ví dụ `/api/events?auctionId=...` hoặc đăng ký topic) để hub chỉ đẩy sự kiện tới đúng các `SseEmitter` quan tâm.

#### 8. Đồng nhất nguồn đồng hồ PostgreSQL thay vì trộn `Instant.now()` của JVM
- **Vị trí:** [`AuctionLifecycleService.java`](../backend/src/main/java/com/ktpm/auction/application/AuctionLifecycleService.java#L32), [`BiddingService.java`](../backend/src/main/java/com/ktpm/bidding/application/BiddingService.java#L44)
- **Hiện trạng:** `AuctionJobQueue.claim()` và `JpaAuctionStore.reserveBid()` dùng `clock_timestamp()` / `CURRENT_TIMESTAMP` của PostgreSQL, nhưng `AuctionLifecycleService.advance()` và `AuctionRules.canBid()` trong `BiddingService` lại đọc `Instant.now()` của máy chủ Java.
- **Rủi ro:** Khi triển khai đa máy chủ (API 1, API 2, Worker chạy trên các VM khác nhau) bị lệch đồng hồ hệ thống (clock skew) dù chỉ vài trăm mili-giây, worker có thể đã claim job từ DB nhưng JVM kiểm tra `Instant.now()` lại thấy chưa đến hạn và bỏ qua, hoặc chênh lệch thời điểm chặn bid sát giờ đóng.
- **Giải pháp đề xuất:** Lấy thời gian chuẩn từ PostgreSQL (ví dụ `SELECT clock_timestamp()` hoặc xử lý điều kiện thời gian trực tiếp trong câu lệnh SQL) làm nguồn chân lý duy nhất.

---

### Nhóm 3 — Ưu tiên Thấp / Mở rộng Tương lai (Trải nghiệm, Bảo mật & DevOps)

#### 9. Nâng cấp cơ chế lưu JWT và hỗ trợ `Idempotency-Key` cho đặt giá
- **Vị trí:** [`frontend/src/lib/api.ts`](../frontend/src/lib/api.ts#L2-L8), [`BiddingController.java`](../backend/src/main/java/com/ktpm/bidding/api/BiddingController.java)
- **Hiện trạng:**
  - Frontend lưu `accessToken` trong `sessionStorage` (`ktpm-token`); điều này giúp tách token theo từng tab khi demo nhiều tài khoản cùng lúc, nhưng về mặt bảo mật production thì `sessionStorage` vẫn có thể bị đọc nếu phát sinh lỗ hổng XSS và mất phiên đăng nhập khi đóng tab.
  - Khi gặp lỗi mạng hoặc `503` lúc đang `POST /api/auctions/{id}/bids`, client không được tự gửi lại yêu cầu (vì chưa rõ kết quả commit) mà phải refetch kiểm tra lịch sử trước.
- **Giải pháp đề xuất:**
  - Với môi trường production, chuyển sang dùng **HttpOnly + Secure + SameSite Cookie** (kèm Refresh Token ngắn hạn).
  - Bổ sung `Idempotency-Key` (UUID theo từng lần bấm nút đặt giá của client) để server nhận diện và trả về kết quả cũ nếu client cần retry an toàn khi rớt mạng giữa chừng.

#### 10. Bổ sung tính năng Anti-sniping, đo cặp P1/P2 cùng kernel & CI/CD
- **Anti-sniping (Soft-close):** Tự động gia hạn thời gian kết thúc phiên thêm 30–60 giây nếu có lượt đặt giá hợp lệ xuất hiện trong những giây cuối cùng, tránh tình trạng "bắn tỉa" ở mili-giây chót.
- **Đo chuẩn cặp P1 vs P2 trên cùng phiên Kaggle CPU:** Hiện tại [`BAO_CAO_PHA2.md`](../BAO_CAO_PHA2.md) đã có số liệu hồi quy và mở rộng đầy đủ trên Windows Docker Compose, nhưng việc đối chiếu với P1 Kaggle (`summary.json`) mới dừng ở mức tham khảo đa môi trường. Cần xuất gói source P2 bằng `scripts/export-kaggle.ps1` và chạy xen kẽ cùng baseline P1 trong cùng một phiên Kaggle Notebook qua `scripts/compare_benchmarks.py` để xác lập `%` cải thiện chuẩn xác về mặt thống kê.
- **Tự động hóa CI/CD & Dashboards:** Thiết lập GitHub Actions tự động chạy `scripts/test.ps1 -PortablePostgres`, Spotless check, Frontend Vitest/Build và `python -m unittest discover -s scripts -p "test_*.py"` trên mỗi Pull Request; kết hợp cấu hình Prometheus + Grafana thu thập các metric `ktpm.*` đã dựng sẵn.
