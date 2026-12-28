# Lịch sử thay đổi (Changelog)

## Chưa phát hành

- **Sửa: nhạc đang tạm dừng mà có tin báo (TTS) thì mất tiếng tin rồi tự sang bài kế** (AirPlay và DLNA). Nay đọc xong tin loa vẫn tạm dừng, đúng bài, đúng vị trí; chỉ nút Phát mới chạy tiếp.
  - AirPlay: tin đọc ngay trong phiên đang tạm dừng, không đóng rồi mở phiên khác (loa hay từ chối phiên mới mở ngay sau phiên cũ).
  - DLNA: tin phải thay bài trên renderer, nên loa nhớ bài và vị trí rồi mở lại khi bấm Phát.
- **Tạm dừng lâu / qua đêm**: loa tự khởi động lại hoặc mất kết nối lúc đang tạm dừng thì vẫn là tạm dừng, không tự phát nhạc. Bấm Phát là nghe tiếp từ chỗ cũ; luồng TriTue YouTube hết hạn (1 giờ) được xin lại. Khởi động lại Home Assistant thì mất chỗ dừng.
- AirPlay: loa đóng kết nối lúc bắt tay thì thử lại tối đa 3 lần thay vì báo hỏng ngay.
- **Cast từ app YouTube và YouTube Music (`cast_youtube/`, tuỳ chọn `cast_youtube`, mặc định TẮT)**: bấm nút Cast trong app là nhạc ra loa, có hàng đợi, bài kế / bài trước, tua, âm lượng và tự động phát. Chạy ngay trong Home Assistant, không cần container nào khác. Nhạc lấy qua TriTue YouTube Player 0.28.14 trở lên. Tên bài, ca sĩ và ảnh bìa lấy từ add-on 0.9.10 trở lên; add-on cũ hơn không trả thì loa tự hỏi YouTube (oEmbed).
- Nhạc cast đi qua Home Assistant: giữa Cast và Home Assistant, nguồn bấm sau cùng thắng; tin báo đọc xong thì nhạc cast phát tiếp.
- README: hướng dẫn «Cast từ điện thoại ra loa». Công cụ `tools/thu_cast_youtube.py` kiểm giao thức Cast với máy chủ YouTube thật.
- Thuộc tính `nguon_ngoai` (`youtube_cast`) khi loa đang phát nhạc từ điện thoại; Bài kế / Bài trước điều khiển app YouTube.
- Tuỳ chọn mới: `cast_youtube_port` (0 = tự chọn 8031, 8032…).
- **Sửa: app DLNA phát thẳng vào loa thì Cast YouTube giành lại loa khi bài đó hết**. Nay loa nhận ra bài của app khác: thẻ thôi hiện bài cũ, nhạc cast tạm dừng và nhớ vị trí.
- **Bỏ «Loa DLNA ảo» (`loa_ao`, `loa_ao_port`)**: loa R1 có sẵn DLNA nên app DLNA phát thẳng vào loa. Tuỳ chọn cũ còn lưu thì bị bỏ qua; luật tường lửa cổng 8021, 8022… có thể xoá.
- **Tên bài, ca sĩ và ảnh bìa trên thẻ của loa (`media_player.py`)**: đọc `extra.title`, `extra.metadata.artist`, `extra.thumb` của `play_media`. Trước đây loa chỉ có tên bài, chưa có ảnh.
- **Sửa: chọn bài từ Nguồn phương tiện TriTue YouTube thì tên hiện «Home Assistant»**: lấy tên/ảnh mà nguồn trả kèm (tritue_youtube_player 0.28.12 trở lên), và khai URL luồng đã giải để tích hợp YouTube nhận ra bài của mình (tự chuyển bài, Dừng).
- Nhạc phát lại sau tin báo giữ nguyên tên và ảnh.

## 0.17.7 — Thanh tua khi phát AirPlay, AirPlay phát được thật, tự chữa DLNA kẹt (25/12)

### Thay đổi chính
- **Thanh tua khi phát qua AirPlay (`airplay.py`, `media_player.py`)**:
  - Nhạc phát được 5 giây thì một `ffprobe` riêng mới đo thời lượng bài trong nền, đo xong thanh tua hiện ra. Không đo được (đài trực tiếp) thì không hiện, nhạc không bị ảnh hưởng.
  - Tua ngay trong phiên đang phát, loa không phải nối lại: nhạc cũ phát nốt khoảng 2 giây trong bộ đệm của loa rồi nhảy sang chỗ mới, không có quãng im. Đang tạm dừng thì vẫn tạm dừng; không tải được vị trí mới thì báo lỗi và nhạc giữ nguyên.
  - Phát nhóm (`play_group`): tua một loa là tua cả nhóm.
- **AirPlay gửi ALAC có mã hoá (`airplay.py`)**: loa từ chối PCM và ALAC không mã hoá (RTSP 400) nên trước đây phiên AirPlay hỏng ngay ở bước mở và chỉ nghe được nhờ chuyển sang DLNA.
- **Tin báo song song với nhạc AirPlay**: HA trộn tin vào chính luồng nhạc, nhạc không dừng. Bỏ cách phát tin qua DLNA song song vì loa chỉ phát được một nguồn một lúc.
- **Tự chữa renderer DLNA kẹt sau khi Home Assistant khởi động lại (`dmr.py`)**: nhớ địa chỉ renderer, không giữ kết nối rảnh, và tắt/bật lại DLNA của loa khi lệnh của người dùng không thấy renderer. Tin báo không phải chờ bước này.
- **Phiên TriTue YouTube trên loa**: có nút Bài kế/Bài trước; bấm Dừng là dừng cả phiên.
- **Log**: AirPlay hỏng hoặc dừng giữa chừng được ghi ở mức `ERROR` kèm lý do.
- **Phát hành**: GitHub tự tăng số phiên bản và tạo Release mỗi khi `main` có mã tích hợp mới (`auto-release.yml`).

## 0.17.6 — Giảm trễ phát loa song công xuống ≤ 120 ms và thêm đo trễ thực (20/12)

Giảm bộ đệm phát trước khi PCM xuống loa R1 và bổ sung đo trễ chạy thật để xác định rõ phần trễ còn lại nằm phía loa/APK.

### Thay đổi chính
- **Hàng đợi phát song công giới hạn theo ms (`const.py`, `hang_doi.py`, `song_cong.py`)**:
  - Thêm `HangDoiPhatMs` và hằng `DUPLEX_PLAY_QUEUE_MAX_MS = 120` (`3840` byte ở 16 kHz PCM16 mono), `DUPLEX_PLAY_QUEUE_MAX_BYTES = 3840`, `DUPLEX_PLAY_QUEUE_MAX_ITEMS = 64` thay cho `DUPLEX_PLAY_QUEUE_CHUNKS = 16` (từng phình tới 1,0–2,0 s với khúc 64–128 ms).
  - Tràn trần thì bỏ khúc cũ nhất; giữ nguyên một khúc đơn lẻ khi hàng đợi đang rỗng để không cắt cụt dữ liệu POST một cục.
- **Ghi TCP không đệm (`playback.py`, `mic_server.py`)**:
  - Bật `TCP_NODELAY` trên socket phát riêng (`R1Playback.async_play`) và kết nối APK (`R1MicServer._handle`) để bỏ trễ gom gói Nagle.
- **Giảm đệm thu ở trình duyệt (`www/r1-talk-card.js`)**:
  - Hạ `createScriptProcessor(2048, 1, 1)` (128 ms) xuống `createScriptProcessor(512, 1, 1)` (32 ms) ở 16 kHz.
- **Đo trễ phát chạy thật (`song_cong.py`, `ghi_mau.py`, `sensor.py`, `translations/*.json`, `strings.json`)**:
  - Thêm cảm biến chẩn đoán `sensor.r1_tre_phat_ms` và thuộc tính `tre_phat_ms` / `tre_phat` trên `sensor.r1_trang_thai_mic`, kèm log mức `DEBUG` (thời điểm tới HA, thời điểm ghi xong xuống R1, chờ hàng đợi, ghi R1, độ sâu hàng đợi ms, số khúc bỏ).
  - Ghi thêm `tre_phat.json` (tối đa 4000 mẫu, có `min/p50/p95/max`, `hang_max_ms`, `bo_khuc_tong`) khi bật `duplex_ghi_mau`.
- **APK loa `vn.r1.bodam` 1.5 (versionCode 6, cùng chứng thư → cài đè)**:
  - `PhatAm.java`: đệm `AudioTrack` từ `max(minBuf, 3200) * 2` (≥ 200 ms) xuống `max(minBuf, 1920)` (≥ 60 ms).
  - `DieuKhienGhi.java`: bật `setTcpNoDelay(true)` khi nối HA; socket còn tồn > 200 ms PCM thì bỏ khung PCM (khung JSON điều khiển vẫn xử lý) để trễ không cộng dồn thành 1–2 s.
  - Mẫu thật `mau-that-1220/` từng đo đường bao `ref.wav → mic_tho.wav` 820–1040 ms. Cài APK qua «Cài ứng dụng» của tích hợp rồi đo lại bằng `sensor.r1_tre_phat_ms` + `duplex_ghi_mau`.
- **Khử vọng AEC**: giữ nguyên `AEC_TRE_BAN_DAU_MS = 420` vì `ref` được trích sau hàng đợi `_hang`.
- Không thêm thư viện phụ thuộc mới (`requirements: []`).

## 0.17.5 — Khử ồn xa trên đường cuộc gọi song công (19/12)

Giảm ồn xa và tiếng ù nền trên đường cuộc gọi song công mà vẫn giữ nguyên `mic_gain` cho Assist.

### Thay đổi chính
- **Đường xử lý âm thanh song công**:
  - Sửa `R1Mic.set_dsp()` và đưa bước khử ồn (`noise_suppress`) vào **sau AEC** trên đường cuộc gọi song công (thay vì trước AEC).
  - Thêm cổng ồn thích nghi `custom_components/r1_speaker/cong_on.py` (lọc thông cao 120 Hz + ước lượng nền bằng phân vị thấp + nhận dạng tiếng nói băng 300–3400 Hz + nhìn trước 10 ms + giữ mở hangover).
- **Tách riêng độ lợi mic song công**:
  - Thêm 5 tuỳ chọn nâng cao trong nhóm `song_cong`: `duplex_mic_gain_db` (0…30, mặc định `6` dB, tách khỏi Assist `+12` dB để tránh đẩy ồn nền và hạn chế chạm trần limiter trước AEC), `duplex_cong_on` (mặc định bật), `duplex_cong_on_nguong_db` (3…25, mặc định `12` dB), `duplex_cong_on_giam_db` (6…40, mặc định `24` dB), `duplex_cong_on_duoi_ms` (50…1000, mặc định `350` ms).
- **Công cụ đo offline**:
  - Mở rộng `tools/do_khu_vong_mau.py --khu-on` để đo và đánh giá chuỗi khử ồn sau AEC cùng cổng ồn thích nghi trên mẫu WAV thật.
- Không thêm thư viện phụ thuộc mới (`requirements: []`).

## 0.17.4 — Sửa khử vọng và tham chiếu `ref` theo số đo mẫu thật cuộc gọi Zalo (19/12)

Khắc phục triệt để ba lỗi gốc đo được trên mẫu thật cuộc gọi Zalo qua R1 (60 s, 16 kHz mono): trễ ước lượng nhảy `336 → 2966 ms` rồi kẹt `2966 ms`, `ref` thủng 75% (mất hẳn từ giây 31–60), và `ERLE ≈ 0.2 dB`.

### Thay đổi chính
- **Bộ dò độ trễ (`custom_components/r1_speaker/khu_vong_fdaf.py`)**:
  - Chuyển nhánh GCC-PHAT sang băng giọng nói 300–3400 Hz ở 8 kHz (`DEC = 2`) có regularization (`+ 0.05 * mean_mag`), dùng độ nổi PSR (loại vùng ±20 ms quanh đỉnh), bỏ ứng viên dưới 80 ms, và xác thực năng lượng/tương quan đường bao tại đúng độ trễ ứng viên trước khi khoá/nhảy (tránh nhiễu biên nhảy lên 2966 ms khi `ref` có nhiều khoảng lặng).
  - Giữ `H = RATE * 6` tương thích test cũ; tăng `P = 16` khối (256 ms), `PRE_DELAY = 8 * N` (128 ms), `_px_ring` 25 khối, `JITTER_NOI_LIEN = 80 ms`, `JUMP_RADIUS = 240 ms`, lọc EMA chậm (`0.94/0.06`) và yêu cầu 5 lần khớp liên tiếp trước khi đổi độ trễ lớn.
- **Ổn định ERL và triệt cộng hưởng thùng loa R1 (`custom_components/r1_speaker/khu_vong_fdaf.py`)**:
  - Thêm chốt ổn định khi cập nhật `_acc_pd` / `_acc_px` / `_acc_ex`: chỉ học `_h_mag2` và `_h_nl` khi cả `sum(px_aln) > 1e5` và `sum(pd) > 5e5`, chặn các khung lệch trễ ngắn làm sụp `_erl_scalar` (sau warmup yêu cầu `inst_erl >= 0.25 * _erl_scalar`, `alp = 0.03`, `reg_h = 0.02 * mean(_acc_px) + 1e3`).
  - Nâng trần `_h_mag2` lên 500, `_erl_scalar` lên 100, bổ sung mô hình cộng hưởng thùng loa băng rộng `_h_nl` và điều chuẩn PBFDAF tỷ lệ theo `erl_scale`.
- **Chuỗi cấp tham chiếu `ref` liên tục và giảm bộ đệm phát loa (`const.py`, `playback.py`, `song_cong.py`, `ghi_mau.py`)**:
  - Thêm `playback.add_pcm_listener(cb)` phát mẫu ngay trước khi ghi xuống loa (`writer.write` / `send_pcm`); `song_cong.py` bỏ ghi `ref` trước hàng đợi để `ref` phản ánh đúng mẫu thực sự gửi xuống loa (có fallback khi `playback` không hỗ trợ listener).
  - Trong `DuplexView.post()`, thêm đệm byte lẻ và gọi `feed_playback(..., vox=False)` để không bị `PHONE_VOX_DB = -42 dBFS` cắt luồng HTTP/Zalo downlink.
  - Tự dựng lại hàng đợi `_hang` và tác vụ `_play_task` khi luồng bị đứt/dừng, và xoá `self._hang` trong `finally` của `_phat()`.
  - Thêm `DUPLEX_PLAY_QUEUE_CHUNKS = 16` (~320 ms thay vì `PLAY_QUEUE_CHUNKS = 200`) để giảm độ trễ phát loa phía R1; giữ nguyên `PLAY_QUEUE_CHUNKS = 200`.
  - Thêm `AEC_TRE_BAN_DAU_MS = 420` khởi tạo `KhuVongFdaf(tre_ban_dau_ms=420)`.
  - Trong `ghi_mau.py`, giảm `JITTER_NOI_LIEN_BYTE` từ `0.3 s` xuống `0.08 s` và căn `ghi_ref()` theo `len(self._mic_tho)` khi đã có mẫu mic.
- **Công cụ đo mẫu thật & kiểm thử hồi quy**:
  - Thêm `tools/do_khu_vong_mau.py` đo offline trên `mau-that/` với hai cổng kiểm tra (trễ 350–500 ms ≥ 90%, ERLE vọng thuần ≥ 10 dB), đối chiếu `mic_sau.wav` cũ và cold-start `0 ms`.
  - Thêm `tests/test_ref_lien_tuc.py` kiểm thử `ref` liên tục khi đứt luồng/chuyển đoạn và chống nhảy độ trễ.
- Không thêm thư viện phụ thuộc mới (`requirements: []`).

## 0.17.3 — Sửa khử vọng FDAF âm ERLE và bổ sung công cụ đo offline
- Thêm bảo vệ chống phân kỳ từ khối 0, bộ dò trễ lai Envelope NCC + GCC-PHAT bám trôi 450–750 ms, lọc hậu kỳ Wiener NLP và comfort noise (CNG).
- Bổ sung chẩn đoán `ty_le_triet`, `vong_du_db`, `dat_lai` trong `sensor.r1_trang_thai_mic` (thuộc tính `khu_vong`) và trên thẻ đàm thoại.
- Thêm tuỳ chọn ghi mẫu WAV tối đa 60 s `duplex_ghi_mau` (tắt mặc định) và công cụ đo offline `tools/do_khu_vong.py`; hạ mặc định `duplex_vong_tre_ty_le = 1.0`.

## 0.17.2 — Luồng mic HTTP liên tục theo thời gian thực
- `MicView` bù khoảng lặng (`TrucThoiGian`) khi nguồn mic im lặng hoặc phiên song công bỏ khúc 64 ms để bên nhận (Zalo/Telegram) luôn nhận luồng đều.

## 0.17.1 — APK 1.4: sửa nút giữa không báo về HA khi đóng ADB
- Bổ sung cờ `FLAG_REQUEST_FILTER_KEY_EVENTS` cho dịch vụ trợ năng của APK `vn.r1.bodam` (1.4), thêm chẩn đoán `phim` trong `sensor.r1_apk`.

## 0.17.0 — Nút giữa chỉ phát trigger và sự kiện
- Gỡ bốn ô chọn «Phím loa» gắn sẵn; hành động khi bấm nút giữa do tự động hoá của người dùng quyết định.

## 0.16.0 — Nút giữa dùng được trong tự động hoá bằng giao diện
- Mỗi cử chỉ là một trigger thiết bị; thêm 4 nút ảo `button.r1_nut_giua_*` và mẫu tự động hoá nghe/gọi Zalo Call.
