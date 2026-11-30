# Kế hoạch đầy đủ: TikTok Recorder Backend cho Web và Mobile

## 1. Mục tiêu sản phẩm

Chuyển repo CLI hiện tại thành một backend đa người dùng, cung cấp API cho web/mobile với các nhóm chức năng:

- Đăng ký, đăng nhập, refresh token, đăng xuất và khôi phục mật khẩu.
- Quản lý hồ sơ người dùng và phiên đăng nhập.
- Kiểm tra TikTok LIVE, tạo/dừng/theo dõi recording.
- Tạo watch tự động cho username và sinh recording khi phát hiện LIVE.
- Lưu video private, cấp URL tải/xem có thời hạn.
- Hiển thị số credit khả dụng và lịch sử biến động.
- Mua gói credit qua cổng thanh toán và nhận webhook an toàn.
- Giữ credit trước khi recording, chốt chi phí thực tế và hoàn phần dư.
- Quản trị người dùng, giao dịch, recording lỗi và điều chỉnh credit có audit.

## 2. Phạm vi MVP và phần để sau

### MVP

- Email/password authentication, email verification và reset password.
- JWT access token và refresh token rotation.
- Recording thủ công theo `username`, `room_id` hoặc TikTok live URL.
- Watch tự động theo username.
- Một bảng giá recording đơn giản nhưng cấu hình được.
- Credit ledger, reservation, charge, release và refund.
- Một payment provider qua adapter; local dùng fake provider.
- PostgreSQL, Redis, worker, scheduler và S3-compatible storage.
- REST API, OpenAPI và SSE; polling vẫn hoạt động khi SSE mất kết nối.
- Docker Compose cho local và staging.

### Sau MVP

- Social login/OIDC, MFA và đăng nhập bằng passkey.
- Subscription định kỳ, coupon, invoice và nhiều payment provider.
- Follower sync, Telegram integration theo từng user.
- Chỉnh sửa/cắt video nâng cao và livestream relay trực tiếp tới client.
- Multi-region, Kubernetes và tách thành microservice.

## 3. Đánh giá repo hiện tại

- `src/main.py` là CLI adapter và tạo process cho nhiều username.
- `src/core/tiktok_recorder.py` đang trộn resolve TikTok, polling, recording, convert, upload và vòng lặp vô hạn.
- `src/core/tiktok_api.py` gọi TikTok đồng bộ và tải stream trực tiếp.
- `src/main4.py` chạy CLI con bằng subprocess/thread, không phù hợp làm job orchestration cho backend.
- Cookie và Telegram config được đọc từ JSON cục bộ.
- Video được ghi trực tiếp vào output path do caller cung cấp.
- Chưa có API, database, migration, auth, job queue, storage abstraction hoặc automated test.

Trước khi public API cần xử lý:

- Không giữ request HTTP mở đến khi recording kết thúc; create endpoint trả `202 Accepted`.
- Không tạo process/thread dài hạn từ web process; worker queue sở hữu job.
- Không cho client gửi output path, proxy hoặc secret tùy ý.
- Mọi network call cần timeout, retry có backoff và response validation.
- Recording engine cần cancellation token, progress event và cleanup file `.part`.
- Duration phải tính trên toàn phiên, kể cả khi reconnect.
- Không xóa source trước khi artifact cuối đã validate và upload thành công.
- Watch dài hạn và một phiên recording là hai resource khác nhau.

## 4. Quyết định kiến trúc

### 4.1 Modular monolith

Giai đoạn đầu dùng một codebase và một public API, chia thành module độc lập:

- `identity`: đăng ký, đăng nhập, token, session và email verification.
- `users`: hồ sơ, trạng thái, role và account lifecycle.
- `recordings`: recording command, trạng thái, artifact và event.
- `watches`: lịch kiểm tra LIVE và deduplication.
- `pricing`: quy tắc tính giá, version và pricing snapshot.
- `credits`: account, ledger, reservation và balance.
- `billing`: payment order, checkout, webhook và refund.
- `admin`: thao tác vận hành có audit.

Các process triển khai độc lập:

- `api`: FastAPI REST/SSE, auth và validation.
- `worker`: resolve TikTok, record, FFmpeg, upload và settlement credit.
- `scheduler`: claim watch đến hạn và enqueue live-check.
- `outbox-dispatcher`: đẩy event/task từ database sang Redis đáng tin cậy; ban đầu có thể chạy chung worker.

Chỉ tách module thành microservice khi có nhu cầu scale, bảo mật hoặc ownership rõ ràng.

### 4.2 Hạ tầng

- **PostgreSQL**: nguồn sự thật cho user, payment, credit, job và audit.
- **Redis**: Celery broker, cache, rate limit và distributed lock; không phải nguồn sự thật của balance.
- **Celery**: background tasks, retry/backoff và scheduler.
- **S3-compatible storage**: S3 production, MinIO local; bucket private.
- **FFmpeg**: remux/validate media trong worker image.
- **Email adapter**: gửi verify/reset; local dùng inbox giả.
- **Payment adapter**: provider thật ở production và fake provider cho local/test.

Sơ đồ kiến trúc: `docs/backend-architecture.drawio`.

## 5. Ranh giới bảo mật quan trọng

- Password chỉ lưu password hash bằng thuật toán chuyên dụng; không mã hóa để có thể giải mã lại.
- Access token sống ngắn; refresh token rotate mỗi lần dùng và chỉ lưu hash trong database.
- Secret, TikTok cookie, payment key và signing secret nằm trong secret manager/environment.
- Client không được quyết định số credit, giá, trạng thái payment hoặc storage key.
- Chỉ webhook đã xác minh chữ ký mới chuyển payment sang `paid` và cộng credit.
- Webhook phải lưu provider event ID duy nhất để chống xử lý hai lần.
- Tiền dùng integer theo minor unit; credit dùng integer, không dùng `float`.
- Credit ledger là append-only; sửa sai bằng entry bù trừ, không update/xóa lịch sử.
- Recording, artifact, watch và credit đều scope theo `user_id`/tenant.
- Presigned URL có thời hạn ngắn và chỉ tạo sau authorization.
- Output filename/storage key do server sinh; username chỉ là metadata đã sanitize.
- Admin adjustment, refund và impersonation phải có audit log.

## 6. Luồng nghiệp vụ chính

### 6.1 Đăng ký và đăng nhập

1. Client đăng ký email/password.
2. API normalize email, kiểm tra rate limit và tạo user `pending_verification`.
3. API tạo verification token dùng một lần, lưu hash và gửi email.
4. User xác minh; tài khoản chuyển `active`.
5. Login thành công trả access token và refresh token.
6. Refresh token được rotate; token cũ bị revoke để phát hiện reuse.
7. Logout revoke session hiện tại; logout-all revoke mọi session.

Nếu sau này dùng OIDC/social login, thêm `user_identities` mà không thay đổi ownership của recording/payment.

### 6.2 Tạo recording có tính credit

1. Client gọi `POST /v1/recordings` cùng `Idempotency-Key`.
2. API validate đúng một source, quota, duration và quyền user.
3. Pricing service tạo snapshot giá cho request.
4. Trong một database transaction:
   - khóa credit account của user;
   - tính maximum cost;
   - tạo credit reservation;
   - tạo recording `queued`;
   - tạo outbox event `recording.requested`.
5. API commit và trả `202 Accepted`; dispatcher enqueue task.
6. Worker lock theo user + normalized target, resolve LIVE và bắt đầu ghi.
7. Worker cập nhật heartbeat, bytes và progress event theo interval giới hạn.
8. Khi kết thúc, worker validate/remux/upload artifact.
9. Trong transaction settlement: tính actual cost từ pricing snapshot, charge reservation và release phần dư.
10. Recording chuyển `completed`/`stopped`; nếu lỗi trước khi phát sinh usage thì release toàn bộ.

Nếu balance khả dụng không đủ, API trả `402 PAYMENT_REQUIRED` với error code `INSUFFICIENT_CREDITS`.

### 6.3 Watch tự động

1. Scheduler claim watch có `next_check_at <= now()` bằng database locking.
2. Task kiểm tra LIVE và cập nhật lần kiểm tra kế tiếp.
3. Nếu LIVE, tạo recording qua cùng application command như request thủ công.
4. Unique constraint/lock ngăn một target tạo nhiều recording cho cùng room.
5. Nếu thiếu credit, watch chuyển `paused_insufficient_credit` và gửi notification event.

Không dùng một process vô hạn cho mỗi watch.

### 6.4 Thanh toán và cộng credit

1. Client lấy danh sách package từ backend.
2. Client tạo payment order; backend tự lấy giá/package từ database.
3. Payment adapter tạo checkout/session và trả redirect/deep-link phù hợp.
4. Provider gọi webhook; API xác minh chữ ký trên raw body.
5. API insert payment event theo unique provider event ID.
6. Trong cùng transaction, payment chuyển `paid` và ledger nhận entry `purchase` đúng một lần.
7. Redirect thành công chỉ để hiển thị UI; không dùng redirect làm bằng chứng thanh toán.
8. Refund tạo ledger entry bù trừ và lưu liên kết tới payment gốc.

### 6.5 Xem balance

`available = posted_balance - active_reservations`

- `posted_balance`: tổng credit đã post từ ledger hoặc balance materialized được đối soát với ledger.
- `reserved`: phần đang giữ cho các recording chưa settlement.
- `available`: số client được phép tiếp tục sử dụng.

API trả cả ba trường để UI không hiểu nhầm credit đang được giữ là đã mất.

## 7. State machine

### Recording

```text
queued -> resolving -> waiting_live -> recording -> processing -> uploading -> completed
             |              |             |             |             |
             +--------------+-------------+-------------+-------------+-> failed

queued/waiting_live/recording -> stop_requested -> stopped
```

### Credit reservation

```text
active -> settled
   |         |
   +-------> released
   +-------> expired
```

### Payment order

```text
created -> pending -> paid
   |          |        |
   +----------+------> failed / cancelled / expired
                       paid -> partially_refunded / refunded
```

Transition phải được enforce trong domain service và database transaction, không cho route handler update status tùy ý.

## 8. Hợp đồng API `/v1`

### 8.1 Quy ước chung

- JSON dùng UTC ISO-8601; ID dùng UUID/ULID.
- List endpoint dùng cursor pagination.
- Mutating endpoint quan trọng nhận `Idempotency-Key`.
- Mỗi response có `request_id`; lỗi có machine-readable code.
- Bearer access token cho web/mobile; API key chỉ dành cho integration server-to-server.

Error envelope:

```json
{
  "error": {
    "code": "INSUFFICIENT_CREDITS",
    "message": "Available credit is insufficient",
    "request_id": "req_...",
    "retryable": false,
    "details": {"required": 60, "available": 25}
  }
}
```

### 8.2 Auth và user

- `POST /v1/auth/register`
- `POST /v1/auth/verify-email`
- `POST /v1/auth/resend-verification`
- `POST /v1/auth/login`
- `POST /v1/auth/refresh`
- `POST /v1/auth/logout`
- `POST /v1/auth/logout-all`
- `POST /v1/auth/forgot-password`
- `POST /v1/auth/reset-password`
- `GET /v1/me`
- `PATCH /v1/me`
- `GET /v1/me/sessions`
- `DELETE /v1/me/sessions/{session_id}`
- `DELETE /v1/me` — bắt đầu account deletion workflow.

### 8.3 Health và live status

- `GET /health/live`
- `GET /health/ready`
- `GET /v1/live-status?username=...`

### 8.4 Recording và artifact

- `POST /v1/recordings` — tạo job, giữ credit và trả `202`.
- `GET /v1/recordings`
- `GET /v1/recordings/{recording_id}`
- `POST /v1/recordings/{recording_id}/stop`
- `GET /v1/recordings/{recording_id}/events` — SSE.
- `GET /v1/recordings/{recording_id}/artifacts`
- `POST /v1/artifacts/{artifact_id}/download-url`
- `DELETE /v1/recordings/{recording_id}` — soft delete và enqueue cleanup.

Request tạo recording:

```json
{
  "source": {"type": "username", "value": "creator_name"},
  "max_duration_seconds": 3600,
  "quality": "best",
  "container": "mp4"
}
```

Response rút gọn:

```json
{
  "id": "rec_...",
  "status": "queued",
  "estimated_max_cost": 60,
  "credit_reservation_id": "crr_..."
}
```

### 8.5 Watch

- `POST /v1/watches`
- `GET /v1/watches`
- `GET /v1/watches/{watch_id}`
- `PATCH /v1/watches/{watch_id}`
- `DELETE /v1/watches/{watch_id}`
- `POST /v1/watches/{watch_id}/resume`

### 8.6 Credit, pricing và billing

- `GET /v1/credits/balance`
- `GET /v1/credits/transactions`
- `GET /v1/credits/reservations`
- `GET /v1/pricing`
- `GET /v1/billing/packages`
- `POST /v1/billing/payment-orders`
- `GET /v1/billing/payment-orders`
- `GET /v1/billing/payment-orders/{payment_order_id}`
- `POST /v1/billing/payment-orders/{payment_order_id}/checkout`
- `POST /v1/webhooks/payments/{provider}` — không dùng user JWT; xác minh provider signature.

### 8.7 Admin tối thiểu

- `GET /v1/admin/users`
- `GET /v1/admin/recordings`
- `GET /v1/admin/payment-orders`
- `POST /v1/admin/credits/adjustments`
- `POST /v1/admin/recordings/{recording_id}/retry`

Admin API yêu cầu role/scopes riêng và ghi `audit_logs`.

## 9. Mô hình dữ liệu

### Identity và user

- `users`: `id`, normalized email, status, role, verified timestamp, timestamps.
- `password_credentials`: `user_id`, password hash, changed timestamp.
- `auth_sessions`: refresh token hash, family ID, device metadata, expiry, revoked/reuse timestamps.
- `one_time_tokens`: loại verify/reset, token hash, expiry, consumed timestamp.
- `api_keys`: owner, key hash, prefix, scopes, last used, revoked timestamp.

### Recording

- `watches`: owner, source, interval, status, next check, max duration và pricing policy.
- `recordings`: owner, optional watch, source, resolved user/room, state, stop request, progress, pricing snapshot, error và timestamps.
- `artifacts`: recording, kind, storage key, content type, bytes, checksum, media duration và deletion timestamp.
- `recording_events`: recording, sequence, type, JSON payload, timestamp.

### Pricing, credit và payment

- `pricing_rules`: code, version, unit, rate, minimum, effective range và status.
- `credit_accounts`: user, currency/unit, posted balance cache, version và timestamps.
- `credit_ledger_entries`: account, signed amount, type, immutable reference, idempotency key, metadata và timestamp.
- `credit_reservations`: account, recording, reserved amount, settled amount, status, expiry và version.
- `credit_packages`: code, display name, credit amount, money amount minor-unit, currency và status.
- `payment_orders`: user, package snapshot, provider, money amount, status, provider reference và timestamps.
- `payment_events`: provider event ID, payment order, event type, raw payload reference/hash, processing status và timestamp.
- `refunds`: payment order, provider refund reference, amount, status và ledger reference.

### Reliability và audit

- `idempotency_keys`: owner, scope, request hash, response reference và expiry.
- `outbox_events`: aggregate, event type, payload, available/published timestamps và attempts.
- `audit_logs`: actor, action, target, redacted changes, IP/request ID và timestamp.

### Database invariants bắt buộc

- Unique normalized email.
- Unique active recording theo owner + room/session key.
- Unique provider event ID và provider payment reference.
- Unique ledger idempotency key/reference.
- Reservation không được settle/release vượt reserved amount.
- Balance không được âm trừ khi có policy được phê duyệt rõ ràng.
- Foreign key và tenant ownership phải được kiểm tra ở repository/service.

## 10. Cấu trúc code đích

```text
app/
  api/
    routes/
      auth.py
      users.py
      recordings.py
      watches.py
      artifacts.py
      credits.py
      billing.py
      webhooks.py
      admin.py
      health.py
    dependencies.py
    errors.py
  application/
    identity/
    recordings/
    watches/
    pricing/
    credits/
    billing/
  domain/
    identity/
    recordings/
    credits/
    billing/
    common/
  infrastructure/
    db/{models,repositories,migrations}.py
    queue/{celery_app,tasks,outbox}.py
    storage/{base,s3,local}.py
    tiktok/{client,resolver,stream_reader}.py
    payments/{base,fake,provider}.py
    email/{base,console,provider}.py
    media/ffmpeg.py
    security/{passwords,tokens}.py
  workers/
    recording.py
    watch_scheduler.py
    payment_reconciliation.py
    retention.py
  config.py
  main.py
tests/
  unit/
  integration/
  contract/
  e2e/
```

Giữ CLI làm adapter tương thích trong quá trình chuyển đổi. CLI và API cùng gọi application services; API tuyệt đối không gọi CLI bằng subprocess.

## 11. Kế hoạch triển khai theo phase

Mỗi phase nên là một nhóm pull request nhỏ, có migration tiến/lùi, test và tài liệu chạy. Không trộn refactor recorder, auth và payment trong một PR lớn.

### Phase 0 — Baseline, packaging và safety net

**Mục tiêu:** làm repo có thể phát triển an toàn trước khi đổi kiến trúc.

**Đầu việc:**

- Thêm `pyproject.toml`, dependency lock và cấu hình lint/type-check/test.
- Chuyển runtime config sang typed environment settings và `.env.example`.
- Bỏ cơ chế tự cài package khi application đang chạy.
- Chuẩn hóa logging JSON/redaction và domain error code.
- Thêm timeout cho HTTP call và fixture response TikTok đã làm sạch.
- Viết characterization tests cho resolve user/room/live URL, file naming và convert.
- Thêm CI cho lint, unit test, dependency/security scan.

**Migration:** chưa có database.

**Hoàn thành khi:** cài đặt tái lập được, test hiện trạng chạy ổn và không có secret trong repo/log.

### Phase 1 — Tách recording engine khỏi CLI

**Mục tiêu:** biến recorder thành thư viện gọi được từ CLI, test và worker.

**Đầu việc:**

- Tách resolver, stream reader, recorder engine, media processor và storage interface.
- Dùng typed `RecordingCommand`, `RecordingResult`, progress event và cancellation token.
- Ghi vào `.part`, flush/finalize atomic, checksum và cleanup có kiểm soát.
- Sửa duration toàn phiên, timeout/reconnect và stop cooperative.
- Không phụ thuộc logger toàn cục hoặc `KeyboardInterrupt` trong domain engine.
- Giữ `src/main.py` làm adapter tạm và bỏ orchestration bằng subprocess khỏi đường chạy mới.

**Test:** stream server giả, reconnect, stop, file nhỏ, FFmpeg failure và disk write failure.

**Hoàn thành khi:** engine có thể start/stop từ test mà không để file hỏng và CLI cũ vẫn chạy qua adapter.

### Phase 2 — Khung API, database và local infrastructure

**Mục tiêu:** dựng nền backend nhưng chưa public recording thật.

**Đầu việc:**

- Tạo FastAPI app factory, `/health/live`, `/health/ready` và error middleware.
- Thiết lập PostgreSQL, SQLAlchemy repository, Alembic migration và transaction boundary.
- Thiết lập Redis/Celery, MinIO và Docker Compose.
- Thêm request ID, structured log, CORS allowlist và config theo environment.
- Tạo base tables: `users`, `idempotency_keys`, `outbox_events`, `audit_logs`.
- Thêm OpenAPI snapshot/contract tests.

**Hoàn thành khi:** `api`, `worker`, `scheduler`, PostgreSQL, Redis và MinIO khởi động bằng một compose command; readiness phản ánh đúng dependency status.

### Phase 3 — Đăng ký, đăng nhập và user lifecycle

**Mục tiêu:** web/mobile có identity an toàn và ownership rõ ràng.

**Đầu việc:**

- Migration cho credentials, sessions và one-time tokens.
- Register, verify email, login, refresh rotation, logout/logout-all.
- Forgot/reset password; đổi password revoke session cũ theo policy.
- `GET/PATCH /me`, session list/revoke và account deletion request.
- Role/scopes tối thiểu `user`, `support`, `admin`.
- Rate limit login/register/reset và chống account enumeration.
- Email console adapter cho local; provider adapter cho staging/production.

**Test:** token expiry, refresh reuse, revoke, email normalization, brute-force/rate-limit và authorization chéo user.

**Hoàn thành khi:** user A không thể đọc/sửa resource của user B; token bị revoke không dùng lại được.

### Phase 4 — Recording API, worker và artifact storage

**Mục tiêu:** một user đã đăng nhập tạo và theo dõi recording end-to-end.

**Đầu việc:**

- Migration cho `recordings`, `artifacts`, `recording_events`.
- Recording CRUD, stop, list/filter/cursor pagination và SSE.
- Transactional outbox cho create job; worker lease/heartbeat và retry policy.
- Per-user/per-target lock và idempotent recording creation.
- Local temp workspace riêng cho mỗi job; upload MinIO/S3 và presigned URL.
- Retention cleanup, orphan `.part` cleanup và recovery sau worker crash.
- Giai đoạn này dùng free quota/hard limit tạm, chưa charge credit.

**Test:** API restart, worker kill, duplicate request, duplicate delivery, network disconnect, upload failure và unauthorized artifact.

**Hoàn thành khi:** API restart không làm mất state; job duplicate không tạo hai recorder; video private chỉ tải được qua URL có thời hạn.

### Phase 5 — Watch tự động và realtime event

**Mục tiêu:** thay thế automatic mode/process vô hạn bằng scheduler bền vững.

**Đầu việc:**

- Migration và API cho `watches`.
- Claim watch bằng database lock, tính `next_check_at` và jitter.
- Dedupe theo room/session, per-target concurrency và backoff khi TikTok lỗi.
- Pause/resume/delete, trạng thái `paused_error` và `paused_quota`.
- SSE resume bằng `Last-Event-ID`; polling fallback.
- Chuyển follower mode thành backlog/integration riêng, không nhét vào watch MVP.

**Test:** hai scheduler chạy đồng thời, tick lặp, offline dài, LIVE đổi room, Redis outage và recovery.

**Hoàn thành khi:** nhiều scheduler không sinh job trùng và watch tiếp tục đúng sau restart.

### Phase 6 — Pricing và credit ledger

**Mục tiêu:** có balance chính xác trước khi tích hợp tiền thật.

**Đầu việc:**

- Migration cho pricing rules, credit accounts, ledger entries và reservations.
- Endpoint balance, ledger history, reservations và pricing.
- Pricing snapshot khi tạo recording; không dùng giá hiện tại để sửa job cũ.
- Reserve maximum cost trong cùng transaction tạo recording.
- Worker settlement actual usage, release phần dư và release toàn bộ khi chưa phát sinh usage.
- Watch tự pause khi thiếu credit và resume sau khi được nạp.
- Admin adjustment bằng compensating entry và bắt buộc reason/audit.
- Reconciliation task so sánh cached balance với tổng ledger.

**Test:** concurrent create, double settlement, worker retry, stop sớm, failure trước/sau recording và balance invariant.

**Hoàn thành khi:** không thể tiêu vượt available balance; retry bao nhiêu lần cũng chỉ charge một lần.

### Phase 7 — Thanh toán và webhook

**Mục tiêu:** user mua credit an toàn qua payment provider.

**Đầu việc:**

- Migration cho packages, payment orders, events và refunds.
- Fake payment adapter cho local/test và provider adapter cho production.
- Package list, create order, checkout và order status endpoints.
- Xác minh webhook signature trên raw body, timestamp/tolerance và IP policy nếu provider hỗ trợ.
- Unique provider event, idempotent state transition và ledger credit trong cùng transaction.
- Webhook inbox/retry, dead-letter review và reconciliation với provider.
- Refund/partial refund tạo ledger bù trừ; định nghĩa xử lý khi user đã tiêu credit.
- Không log secret, card data hoặc raw payload nhạy cảm.

**Test:** webhook duplicate/out-of-order, forged signature, checkout retry, paid-after-expired, refund và provider timeout.

**Hoàn thành khi:** redirect phía client không thể tự cộng credit; cùng một provider event không bao giờ cộng hai lần.

### Phase 8 — Admin, notifications và vận hành

**Mục tiêu:** hệ thống có thể hỗ trợ người dùng và xử lý sự cố.

**Đầu việc:**

- Admin search user/recording/payment, retry job và credit adjustment.
- Audit log, webhook failure dashboard và payment reconciliation report.
- Notification abstraction cho verify email, payment, low credit và recording completion.
- Metrics: queue depth, active jobs, bytes, failures, settlement latency và webhook lag.
- Alert cho stalled recording, disk pressure, outbox backlog và balance mismatch.
- Runbook cho TikTok response change, provider outage, Redis/DB/storage failure.

**Hoàn thành khi:** support có thể điều tra một request bằng request ID/recording ID/payment ID mà không truy cập secret.

### Phase 9 — Production hardening và release

**Mục tiêu:** đủ điều kiện public beta.

**Đầu việc:**

- Rate limit, quota, WAF/reverse proxy TLS, security headers và CORS production.
- Secret manager, key rotation, encrypted backup và restore drill.
- Storage lifecycle, retention, account deletion và data export policy.
- Load/soak test recording dài, concurrent users và payment webhook burst.
- Chaos/failure test cho worker kill, disk full, DB failover và Redis unavailable.
- Dependency/container scanning, least privilege IAM và network policy.
- Điều khoản sử dụng, consent, quyền nội dung, privacy và retention theo khu vực triển khai.
- Staging canary trước public beta và rollback checklist.

**Hoàn thành khi:** backup/restore đã diễn tập, alert/runbook hoạt động, không còn lỗi severity cao và staging soak test đạt SLO đã đặt.

## 12. Thứ tự migration database

1. Core: users, idempotency, outbox, audit.
2. Identity: credentials, sessions, one-time tokens, API keys.
3. Recording: recordings, artifacts, events.
4. Watch: watches và unique constraints chống duplicate.
5. Pricing/credit: rules, accounts, ledger, reservations.
6. Billing: packages, payment orders, payment events, refunds.
7. Index/partition/retention tối ưu sau khi có traffic profile.

Không gộp migration destructive với deploy code phụ thuộc vào schema mới. Áp dụng expand/migrate/contract khi thay đổi production schema.

## 13. Chiến lược test tổng thể

- **Unit:** domain state machine, price calculation, ledger invariant, auth/token và TikTok parsing bằng fixture.
- **Integration:** PostgreSQL/Redis/MinIO/FFmpeg thật qua container; fake stream, payment và email server.
- **Contract:** OpenAPI snapshot, validation, error code, pagination, idempotency và webhook contract.
- **Security:** ownership/IDOR, token reuse, brute force, forged webhook, secret/log redaction và presigned URL expiry.
- **Failure:** disconnect, timeout, worker kill, disk full, upload fail, payment out-of-order và outbox retry.
- **E2E staging:** register -> verify -> purchase -> record -> charge -> download -> delete.

Không gọi TikTok thật trong unit test hoặc phần lớn integration test để tránh flaky/rate-limit. Chỉ có smoke test staging được kiểm soát.

## 14. Docker Compose local

Các service dự kiến:

```text
api
worker
scheduler
outbox-dispatcher
postgres
redis
minio
mail-debug
```

Local payment dùng fake adapter có endpoint test riêng chỉ bật trong environment `local/test`. Endpoint này không được tồn tại trong production build/config.

## 15. Checklist cho web/mobile

- Lưu access token trong bộ nhớ an toàn phù hợp nền tảng; không log token.
- Refresh token theo cơ chế backend chọn, hỗ trợ revoke và rotation.
- Gửi `Idempotency-Key` khi tạo payment order hoặc recording.
- Dùng `GET /credits/balance` cho `posted`, `reserved`, `available`.
- Không tự tính giá cuối cùng ở client; chỉ hiển thị estimate từ backend.
- Payment success screen phải poll order status; không tự coi redirect là `paid`.
- SSE reconnect với `Last-Event-ID`; fallback polling exponential backoff.
- Không cache presigned URL quá expiry.

## 16. Các quyết định cần khóa trước Phase 6-7

- Credit tính theo phút recording, dung lượng lưu trữ hay kết hợp cả hai.
- Cách làm tròn usage và minimum charge.
- Credit có hết hạn không và thứ tự tiêu credit khi có nhiều loại.
- Chính sách thiếu credit giữa lúc recording đang chạy.
- Refund khi credit đã được tiêu.
- Payment provider và currency theo thị trường triển khai.
- Thuế, hóa đơn và yêu cầu pháp lý tại quốc gia vận hành.

Các quyết định này phải nằm trong pricing/billing policy và test fixture, không hard-code rải rác trong route hoặc worker.

## 17. Bước triển khai ngay tiếp theo

Bắt đầu bằng **Phase 0**, sau đó **Phase 1**. Chưa nên dựng payment hoặc bọc CLI trực tiếp bằng endpoint. Khi recorder engine có cancellation/progress ổn định và Phase 2 cung cấp transaction/outbox, lần lượt triển khai auth, recording, watch, credit rồi payment theo đúng dependency chain ở trên.
