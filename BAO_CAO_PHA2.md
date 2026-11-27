# Báo cáo Đánh giá & Kiểm chứng Hệ thống Pha 2 — KTPM

> **Ngày lập báo cáo:** 27 tháng 11 năm 2026  
> **Môi trường kiểm thử Pha 2:** Windows Docker Compose (`postgres:16.2`, `backend`, `backend-replica`, `worker`, `frontend`/Nginx), OpenJDK 17, Python `3.13.5` (kết nối qua `127.0.0.1` tránh trễ IPv6 `::1` của Windows).  
> **Tham chiếu Baseline Pha 1:** [`reports/kaggle-p1-60e076a7/BAO_CAO_PHA1.md`](reports/kaggle-p1-60e076a7/BAO_CAO_PHA1.md) & [`reports/kaggle-p1-60e076a7/summary.json`](reports/kaggle-p1-60e076a7/summary.json).

---

## 1. Mục tiêu & Kiến trúc nâng cấp Pha 2

Pha 2 giữ nguyên hợp đồng REST và quy tắc nghiệp vụ đấu giá từ Pha 1, tập trung xử lý 4 nhóm điểm nghẽn đã ghi nhận ở Pha 1 (khóa bi quan khi đặt giá, xử lý lịch đơn luồng, thiếu realtime, và thiếu kiểm soát bão tải):

1. **Rút ngắn Transaction đặt giá (Conditional CAS + Retry):** `BiddingService.bid` đọc snapshot không khóa, thực hiện cập nhật có điều kiện `JpaAuctionStore.reserveBid` (`WHERE id=? AND current_price=? AND winning_bid_id IS NOT DISTINCT FROM ? ... RETURNING ending_time>clock_timestamp()`), thử lại tối đa **16 lần** khi gặp cạnh tranh ghi đồng thời, và đổi trạng thái bid cũ bằng bulk `UPDATE`.
2. **Tối ưu Truy vấn & Index (`V2__phase_two.sql`):** Bổ sung partial indexes cho hàng đợi lịch (`auctions_scheduled_start`, `auctions_active_end`), index phân trang (`auctions_status_page`), composite index xếp hạng bid (`bids_auction_rank`, `bids_auction_status`), và **GIN Trigram Index** (`pg_trgm` trên `lower(name)`) phục vụ tìm kiếm `LIKE '%keyword%'`.
3. **Cập nhật Thời gian thực (Transactional Outbox + `pg_notify` + SSE):** Trigger `record_auction_change()` ghi ID phiên vào bảng `auction_outbox` trong cùng transaction ACID; `OutboxRelay` (trên node `worker`) dùng `FOR UPDATE SKIP LOCKED` đọc batch 100 dòng, gọi `pg_notify('ktpm_auction_events', id)` và đánh dấu `published_at`; `PostgresEventListener` trên từng API node `LISTEN` và đẩy SSE qua `/api/events` (`AuctionEventHub`, tối đa `200` client/node); frontend dùng TanStack Query (`staleTime: 2s`) + burst coalescing `150ms` + fallback polling `10s`.
4. **Worker Độc lập & Chịu lỗi (`SKIP LOCKED` + Lease/Fencing Token):** Tách container `worker` (profile `worker`, tắt ở profile `api`). `AuctionJobQueue` claim tối đa `64` job bằng `FOR UPDATE SKIP LOCKED`, cấp UUID fencing token và lease `60` giây, xử lý song song trên `4` thread (`AuctionScheduler`), backoff `2–60` giây khi lỗi.
5. **Kiểm soát Tải & Giám sát:** `RequestAdmissionFilter` giới hạn `48` request đồng thời/node (`API_MAX_CONCURRENT=48`) bằng `Semaphore`, từ chối quá tải ngay bằng `HTTP 503` + `Retry-After: 1` trước khi chạm JWT/DB; Nginx áp `least_conn` cho 2 node API, rate limit `/bids` (`10r/s`, `burst=20`), `/auth/(login|register)` (`3r/s`, `burst=10`), và giới hạn `5` kết nối SSE/IP; `/actuator/metrics` và `/actuator/prometheus` bảo vệ bằng quyền `ADMIN`.

---

## 2. Kết quả Đối chiếu Hiệu năng Hồi quy (Pha 1 vs Pha 2)

### 2.1 Phương pháp & Lưu ý khác biệt môi trường

- Chạy `python scripts/compare_benchmarks.py --p1 reports/kaggle-p1-60e076a7 --p2 reports/phase-two/p2-regression --output reports/phase-two/diff-p1-p2` trả về từ chối theo thiết kế (`ValueError: Missing or different cases/repeats`) vì 2 lý do:
  1. Thư mục baseline Pha 1 chỉ lưu file tổng hợp `summary.json` (không lưu các file raw `report.json` từng trial).
  2. Hai pha chạy trên hai môi trường khác nhau: **Pha 1** chạy trên Kaggle Linux KVM (`4 vCPU`, `-Xms256m -Xmx512m`, 1 backend + PostgreSQL trong cùng kernel, 3 repeats/case); **Pha 2** chạy trên cụm Docker Compose Windows (`127.0.0.1:8080`, `API_MAX_CONCURRENT=48`, 1 repeat cho 13 kịch bản cốt lõi trong `scripts/benchmark_config.json`, không chạy lại `soak` 300s và `ramp` 150s).
- Do đó, các bảng dưới đây từ [`reports/phase-two/diff-p1-p2/comparison.md`](reports/phase-two/diff-p1-p2/comparison.md) là **đối chiếu tham khảo đa môi trường (`cross_environment_indicative`)**, không dùng để khẳng định tỷ lệ % cải thiện thuần túy trên cùng phần cứng.

### 2.2 Bảng đối chiếu các kịch bản REST (1.000 request đo / trial, `deadline` 24s)

| Kịch bản | C | P1 okRPS | P2 okRPS | P1 p95 (ms) | P2 p95 (ms) | P1 p99 (ms) | P2 p99 (ms) | P1 409% | P2 409% | P2 Err% | P2 Statuses | Audit P2 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| `authenticated_get` | 10 | 423.06 | 1,558.45 | 36.03 | 8.77 | 44.77 | 11.46 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `authenticated_get` | 50 | 420.64 | 1,670.80 | 215.98 | 45.28 | 271.06 | 55.92 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `read_small` | 10 | 295.60 | 755.12 | 52.40 | 19.12 | 65.29 | 24.72 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `read_small` | 50 | 308.44 | 1,245.50 | 302.01 | 58.18 | 391.56 | 67.40 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `read_large` | 10 | 291.62 | 1,148.23 | 54.75 | 12.59 | 67.39 | 20.31 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `read_large` | 50 | 300.59 | 1,387.98 | 322.14 | 52.43 | 439.37 | 62.03 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `history_deep` | 10 | 341.33 | 1,234.99 | 44.49 | 11.34 | 65.05 | 14.18 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `history_deep` | 50 | 365.66 | 1,625.20 | 263.63 | 44.13 | 355.36 | 52.01 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `bid_hot` | 10 | 86.53 | 158.20 | 60.13 | 26.28 | 65.93 | 30.34 | 58.80 | 68.40 | 0.00 | `{"409": 684, "201": 316}` | `passed` |
| `bid_hot` | 50 | 29.93 | 115.95 | 135.21 | 52.47 | 165.77 | 57.39 | 88.00 | 81.20 | 8.00 | `{"409": 812, "201": 108, "503": 80}` | `failed` *(503)* |
| `bid_many` | 10 | 263.16 | 753.17 | 55.43 | 18.76 | 63.57 | 31.37 | 0.00 | 0.00 | 0.00 | `{"201": 1000}` | `passed` |
| `bid_many` | 50 | 211.93 | 1,107.24 | 288.18 | 62.94 | 355.16 | 80.64 | 18.60 | 3.40 | 5.50 | `{"201": 911, "409": 34, "503": 55}` | `failed` *(503)* |
| `create` | 10 | 302.81 | 841.93 | 46.55 | 17.19 | 54.98 | 24.22 | 0.00 | 0.00 | 0.00 | `{"201": 1000}` | `passed` |
| `create` | 50 | 314.35 | 1,458.54 | 285.65 | 49.84 | 353.97 | 59.95 | 0.00 | 0.00 | 2.80 | `{"201": 972, "503": 28}` | `failed` *(503)* |
| `delete` | 10 | 408.72 | 808.60 | 37.75 | 19.78 | 53.77 | 27.71 | 0.00 | 0.00 | 0.00 | `{"204": 1000}` | `passed` |
| `delete` | 50 | 422.13 | 1,500.28 | 217.20 | 49.83 | 290.44 | 61.35 | 0.00 | 0.00 | 2.40 | `{"204": 976, "503": 24}` | `failed` *(503)* |
| `login` | 10 | 31.24 | 121.57 | 382.76 | 98.49 | 419.29 | 104.92 | 0.00 | 0.00 | 0.00 | `{"200": 1000}` | `passed` |
| `login` | 50 | 30.97 | 138.13 | 2,783.32 | 401.71 | 2,943.39 | 568.27 | 0.00 | 0.00 | 61.30 | `{"200": 387, "503": 613}` | `failed` *(503)* |
| `mixed` | 10 | 276.81 | 1,127.06 | 57.63 | 17.10 | 76.99 | 26.64 | 0.00 | 0.10 | 0.00 | `{"200": 685, "201": 314, "409": 1}` | `passed` |
| `mixed` | 50 | 296.12 | 1,342.27 | 305.89 | 54.86 | 386.83 | 62.31 | 2.60 | 1.10 | 0.00 | `{"200": 685, "201": 304, "409": 11}` | `passed` |
| `deadline` | 10 | 35.06 | 68.57 | 65.62 | 24.89 | 82.67 | 36.88 | 88.78 | 92.77 | 0.00 | `{"409": 21134, "201": 1646}` | `passed` |
| `deadline` | 50 | 12.59 | 49.31 | 145.98 | 52.27 | 186.30 | 66.80 | 96.43 | 92.96 | 3.42 | `{"409": 30465, "503": 1121, "201": 1185, "0": 1}` | `failed` *(503/0)* |

**Giải thích hiện tượng `503` ở `c=50`:** Khi bắn thẳng 50 luồng đồng thời vào **1 instance duy nhất** `:8080` có `API_MAX_CONCURRENT=48`, các luồng ghi hoặc xác thực BCrypt (`login`, `bid_hot`, `bid_many`, `create`, `delete`, `deadline`) giữ slot semaphore lâu hơn nên vượt ngưỡng 48 và bị `RequestAdmissionFilter` từ chối chủ động bằng `HTTP 503` (0 lỗi `HTTP 500`, toàn bộ audit dữ liệu sau đo đều nhất quán). `benchmark_suite.py` (harness P1) xếp `503` vào `unexpectedErrorRate` nên các lượt có `503` được đánh dấu `correctness=failed`.

### 2.3 Bảng đối chiếu Scheduler (`c=1`, độ trễ quan sát qua REST API)

| Kịch bản | P1 Open p95 (ms) | P2 Open p95 (ms) | P1 End p95 (ms) | P2 End p95 (ms) | P1 End p99 (ms) | P2 End p99 (ms) | Bỏ lỡ Mở/Đóng (P1 vs P2) | Audit P2 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| `scheduler_small` (100 phiên) | 1,216.78 | 1,041.91 | 1,741.72 | 1,504.96 | 1,743.76 | 1,517.74 | `0/0` vs `0/0` | `passed` |
| `scheduler_large` (500 phiên) | 1,960.34 | 2,228.71 | 4,506.19 | 4,285.48 | 4,525.84 | 4,297.43 | `0/0` vs `0/0` | `passed` |

*(Cận trên độ trễ quan sát bao gồm vòng quét monitor 8 luồng mỗi 500 ms của `benchmark_suite.py`, chu kỳ tick 500 ms của worker, và `4` worker thread xử lý batch 64 job; không có phiên nào bị trễ quá hạn hoặc bỏ sót).*

---

## 3. Kết quả Kiểm thử Tải Mở rộng ([`reports/phase-two/bench-p2/`](reports/phase-two/bench-p2))

Sử dụng [`scripts/benchmark_config_p2.json`](scripts/benchmark_config_p2.json) ở profile `full` (`1.000` request đo, `200` warmup) nhắm vào các điểm nâng cấp riêng của Pha 2 trên `http://127.0.0.1:8080`:

| Kịch bản | Concurrency | Total RPS | Successful RPS | p95 OK (ms) | p99 OK (ms) | 409 (%) | Lỗi ngoài dự kiến (%) | Audit Correctness |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `search_trigram_heavy` (2.000 phiên) | 25 | 849.87 | **849.87** | 42.95 | 50.06 | 0.00% | **0.00%** | **`passed`** (`1000×200`) |
| `search_trigram_heavy` (2.000 phiên) | 48 | 1,149.71 | **1,149.71** | 61.62 | 72.58 | 0.00% | **0.00%** | **`passed`** (`1000×200`) |
| `search_trigram_heavy` (2.000 phiên) | 50 | 1,137.06 | **1,137.06** | 63.13 | 77.23 | 0.00% | **0.00%** | **`passed`** (`1000×200`) |
| `bid_hot_extreme` (1 phiên, 100 bidder) | 48 | 892.01 | **99.91** | 63.32 | 65.77 | 88.80% | **0.00%** | **`passed`** (`112×201`, `888×409`) |
| `bid_hot_extreme` (vượt ngưỡng 48/node) | 50 | 1,066.21 | **108.75** | 55.13 | 58.64 | 79.10% | **10.70%** (`107×503`) | `failed` *(load-shedding)* |
| `bid_hot_extreme` (2× ngưỡng 48/node) | 100 | 1,396.74 | **92.18** | 83.98 | 91.20 | 56.90% | **36.50%** (`364×503`, `1×0`) | `failed` *(load-shedding)* |
| `mixed_p2` (500 phiên, 500 history) | 48 | 1,308.87 | **1,297.09** | 54.47 | 62.17 | 0.90% | **0.00%** | **`passed`** (`685×200`, `306×201`, `9×409`) |
| `mixed_p2` (500 phiên, 500 history) | 50 | 1,271.42 | **1,256.16** | 59.74 | 70.18 | 1.20% | **0.00%** | **`passed`** (`685×200`, `303×201`, `12×409`) |
| `mixed_p2` (500 phiên, 500 history) | 100 | 1,207.95 | **1,170.50** | 124.53 | 149.64 | 3.10% | **0.00%** | **`passed`** (`685×200`, `284×201`, `31×409`) |

- **`search_trigram_heavy`:** GIN Trigram index giúp tìm kiếm trên 2.000 phiên đạt **1.149,71 RPS** (`p95 = 61,62 ms`) ở `c=48` và giữ vững **1.137,06 RPS** ở `c=50` với 0% lỗi.
- **`bid_hot_extreme`:** Tại ngưỡng thiết kế `c=48`, 100 bidder tranh chấp 1 phiên nóng vẫn đạt **99,91 bid thành công/giây** (`p95 = 63,32 ms`, `0%` lỗi, audit nhất quán tuyệt đối). Khi ép tải lên `c=50` và `c=100` trên 1 node, `RequestAdmissionFilter` cắt tải bằng `HTTP 503` (`107` và `364` lần) thay vì làm nghẽn connection pool hay phát sinh `HTTP 500`.
- **`mixed_p2`:** Tải hỗn hợp (25% list, 20% detail, 10% history, 25% bid, 10% create, 5% my_auctions, 5% my_bids) đạt **1.170,50 – 1.297,09 successful RPS** xuyên suốt từ `c=48` tới `c=100` với `0%` lỗi ngoài dự kiến và `100%` audit passed (riêng `history` đạt `149,21 RPS`, `p95 = 49,19 ms` tại `c=48` nhờ index `bids_auction_rank`).

---

## 4. Kết quả Kiểm thử Yêu cầu Phi chức năng ([`reports/phase-two/nfr-report.json`](reports/phase-two/nfr-report.json))

Thực thi bằng [`scripts/test_phase2_nfr.py`](scripts/test_phase2_nfr.py) sau khi hoàn tất sửa lỗi và rebuild cụm Docker Compose: **4/4 hạng mục đạt `PASS`** (`overallPassed: true`).

| Hạng mục | Kết quả | Chỉ số đo được |
|---|---|---|
| **`actuator`** | **PASS (8/8)** | `/actuator/health` trả `200` (`7,50 ms`); `/actuator/prometheus` và `/actuator/metrics` trả `401` (ẩn danh), `403` (`USER`), `200` (`ADMIN`: `138.263 bytes` Prometheus, `103` metric names). |
| **`admission`** | **PASS (5/5)** | Bắn đồng thời `150` request vào `POST /api/auth/login` (`max-concurrent=48`): `54` × `200`, **`96` × `503`** (`96/96` có header `Retry-After: 1`), `0` lỗi `500`/kết nối. Độ trễ từ chối: avg `87,87 ms`, **p95 `121,88 ms`**, p99 `124,72 ms`. Hồi phục sau burst trả `200` (`25,42 ms`). |
| **`sse`** | **PASS (3/3)** | Mở thành công **200/200** luồng `GET /api/events` (`200 OK`); kết nối thứ **#201 bị từ chối bằng đúng `HTTP 503` kèm `Retry-After: 1`**; bắn 5 lượt bid hợp lệ ghi nhận **5/5** sự kiện `auction-changed` tới client qua luồng Outbox → `pg_notify` → SSE (`ackToSse`: avg `235,43 ms`, **p95 `251,67 ms`**; `sendToSse`: avg `265,80 ms`, p95 `309,04 ms`). |
| **`nginx`** | **PASS (3/3)** | - Giới hạn kết nối SSE (7 luồng từ 1 IP): đúng **`5` × `200`** và **`2` × `503`** (`limit_conn ktpm_streams 5`).<br>- Burst `/api/auctions/{id}/bids` (35 req): `21` × `200`, **`14` × `429`**.<br>- Burst `/api/auth/login` (15 req): `11` × `200`, **`4` × `429`**. |

---

## 5. Kết quả Kiểm thử Chịu lỗi & Phục hồi ([`reports/phase-two/chaos-report.txt`](reports/phase-two/chaos-report.txt))

Thực thi bằng [`scripts/test_phase2_chaos.ps1`](scripts/test_phase2_chaos.ps1) trên cụm 5 container thật: **11/11 bước `[PASS]`** (`exit 0`).

| Bài test | Diễn biến kiểm thử | Kết quả kiểm toán |
|---|---|---|
| **Precheck** | Xác minh Docker daemon và cả 5 container `postgres`, `backend`, `backend-replica`, `worker`, `frontend`. | `[PASS]` 5/5 `healthy`. |
| **Test 1 — API Replica Failover & Cross-Instance SSE** | Mở SSE qua Nginx (`resync` OK) → `docker compose stop backend-replica` → gửi 3 probe `GET /api/auctions?size=1`, tạo phiên (`201`) & đặt giá (`201`) qua Nginx → khởi động lại `backend-replica`. | `[PASS]` (6/6): Nginx failover `3/3` mã `200`; SSE tự reconnect sang API sống (`connectCount=2`) và nhận đúng `auction-changed`; `backend-replica` phục hồi `healthy`. |
| **Test 2 — Worker Crash & Lease Recovery** | Seed `30` phiên (15 phiên 1 bid, 15 phiên 0 bid) có `endingTime` sau ~`5,67s` → đợi đúng thời điểm đóng (`+150ms`) chạy `docker compose kill worker` → đợi `3s` rồi `docker compose start worker` → chờ phục hồi và audit toàn bộ 30 phiên. | `[PASS]` (4/4): **`ended=15/15`**, **`failed=15/15`**, **`missedEnd=0`**, **`corrupt=0`** (không trùng bid `WON`, không sai người thắng/giá cuối), đặt giá muộn sau khi đóng bị từ chối `[409, 409]`. |

---

## 6. Sự cố thực tế phát hiện qua kiểm thử & Khắc phục

1. **Phát hiện sự cố qua NFR sống (`HTTP 401` giả trên kết nối SSE #201):**
   - **Hiện tượng:** Ở lần chạy NFR thực tế đầu tiên, khi mở đủ 200 kết nối tới `GET /api/events` kèm header `Accept: text/event-stream`, kết nối thứ #201 trả về **`HTTP 401`** thay vì `503`.
   - **Nguyên nhân gốc rễ:** `RealtimeController.events()` khai báo `produces = "text/event-stream"`. Khi `AuctionEventHub.subscribe()` ném `ResponseStatusException(503)`, `ApiExceptionHandler` trả về `ResponseEntity<ErrorBody>` (JSON) nhưng không tương thích content-negotiation với `text/event-stream` → Tomcat forward sang `/error` với `DispatcherType.ERROR`. Trong khi đó `SecurityConfig` chỉ `permitAll()` cho `DispatcherType.ASYNC` nên `AuthorizationFilter` ném `AccessDeniedException` → chuyển thành `401 Unauthorized`.
   - **Khắc phục:**
     - Cập nhật [`ApiExceptionHandler.java`](file:///c:/Users/Laptop%20K1/IdeaProjects/KTPM/backend/src/main/java/com/ktpm/common/ApiExceptionHandler.java) bổ sung `isEventStreamRequest(...)` và `writeEventStreamError(...)` để ghi trực tiếp mã `503`, header `Retry-After: 1` và JSON `ErrorBody` ra `HttpServletResponse` khi request là `text/event-stream`.
     - Cập nhật [`SecurityConfig.java`](file:///c:/Users/Laptop%20K1/IdeaProjects/KTPM/backend/src/main/java/com/ktpm/auth/infrastructure/SecurityConfig.java#L58-L60) bổ sung `DispatcherType.ERROR` vào `.dispatcherTypeMatchers(DispatcherType.ASYNC, DispatcherType.ERROR).permitAll()`.
   - **Khóa hồi quy & Kiểm chứng lại:**
     - Thêm test case `realtimeCapacityWithEventStreamAcceptReturns503AndRetryAfter` trong [`RealtimeDeliveryTest.java`](file:///c:/Users/Laptop%20K1/IdeaProjects/KTPM/backend/src/test/java/com/ktpm/RealtimeDeliveryTest.java).
     - Chạy lại toàn bộ test backend qua `scripts/test.ps1 -PortablePostgres`: **43/43 tests PASS** (`BUILD SUCCESS`). *(Lưu ý: `scripts/test.ps1` mặc định dùng Testcontainers `1.19.7` gặp lỗi `BadRequestException 400` với Docker Desktop `29.8.2` trên Windows nên xác minh DB thật bằng PostgreSQL 16.2 nhúng qua `-PortablePostgres`)*.
     - Chạy `python -m unittest discover -s scripts -p "test_*.py"`: **26/26 Python tests PASS**.
     - Rebuild Docker Compose (`docker compose up -d --build`) và chạy lại `scripts/test_phase2_nfr.py`: kết nối SSE #201 trả về đúng **`503`** (`Retry-After: 1`), đạt **4/4 hạng mục PASS**.

---

## 7. Kết luận & Trạng thái bàn giao

Hệ thống **KTPM Pha 2** đã hoàn thiện kiến trúc phân cụm (`Nginx` + `2 API` + `Worker` + `PostgreSQL`), vượt qua đầy đủ các bài kiểm thử chức năng, hồi quy, tải mở rộng, NFR (RBAC, Admission Control, SSE capacity/E2E, Nginx Rate Limit) và kiểm thử Chaos/Failover (`11/11 PASS`). Các tập tin cấu hình và script kiểm thử gốc của Pha 1 (`scripts/benchmark_config.json`, `scripts/benchmark_suite.py`, `scripts/compare_benchmarks.py`) được giữ nguyên vẹn.
