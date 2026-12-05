# Chạy TikTok LIVE Recorder trên 5 Kaggle Notebooks (233 tài khoản)

## 1. Cấu trúc đã tạo
- `kaggle/shards/shard_1.txt` → `shard_5.txt`: **233 tài khoản** có video ≥ 5 MB trong tháng 10–11/2026 (đã loại trừ 17 acc đang record trên VPS), chia cân bằng theo tổng GB (~45–47 acc và ~477.5 GB lịch sử mỗi shard).
- `kaggle/kaggle_runner.py`: Script điều phối tối ưu riêng cho Kaggle Save Version:
  - **Không bỏ qua live:** Quét 45–47 acc chỉ mất ~25–35 giây/vòng (3 luồng + jitter né WAF), chỉ mở luồng ghi cho acc đang LIVE; tự cắt segment mỗi **45 phút hoặc 1.2 GB** và nối tiếp ngay nếu acc vẫn đang live.
  - **Không bao giờ vượt 20 GB:** Ghi tạm và remux FFmpeg hoàn toàn trong `/tmp/tiktok_rec`.
    - Có cấu hình `rclone`: chạy `rclone move` đẩy thẳng lên Google Drive rồi xóa file tạm ngay.
    - Chưa cấu hình `rclone` (fallback): lưu vào `/kaggle/working/videos/<username>/` và khóa trần an toàn ở **17.5 GB** (tự dừng sạch khi chạm trần để Save Version không bị lỗi vượt 20 GB).
  - **Không bị Kaggle cắt ngang 12 tiếng:** Tự dừng nhận live mới ở mốc **11.3 giờ**, xả sạch các segment đang ghi, upload/lưu nốt hàng đợi rồi thoát êm với exit code `0`.
- `kaggle/kaggle_shard_1.ipynb` → `kaggle_shard_5.ipynb`: 5 notebook sẵn sàng upload lên Kaggle (đã nhúng sẵn danh sách tài khoản tương ứng của từng shard).

## 2. Cách triển khai trên Kaggle
1. **Push thư mục `kaggle/` lên GitHub** (nhớ **không** push `colab/cookies.json`) để Cell 2 clone được `kaggle/kaggle_runner.py`.
2. Trên Kaggle, tạo 5 notebook mới và upload lần lượt `kaggle_shard_1.ipynb` → `kaggle_shard_5.ipynb`.
3. Ở mỗi notebook, bật **Internet = On** (Settings) và thêm **Add-ons → Secrets**:
   - `TIKTOK_COOKIES`: dán nội dung `cookies.json` của bạn.
   - `RCLONE_CONF` *(tùy chọn nhưng rất nên dùng)*: mã hóa base64 file `rclone.conf` trên máy bạn bằng lệnh:
     ```bash
     base64 -i ~/.config/rclone/rclone.conf | tr -d '\n'
     ```
     rồi dán vào Secret `RCLONE_CONF`, sau đó điền `RCLONE_REMOTE = "gdrive:TikTok_Kaggle"` (đổi `gdrive` theo tên remote trong `rclone.conf` của bạn) ở Cell 1.
4. Bấm **Save Version → Save & Run All (Commit)**.

> **Gợi ý:** Nên test trước **1 notebook (`kaggle_shard_1.ipynb`)** trong 1–2 tiếng (`MAX_RUNTIME_HOURS = 1.5`) để kiểm tra thực tế kết nối TikTok + Google Drive từ IP Kaggle trước khi bật cả 5 notebook.
