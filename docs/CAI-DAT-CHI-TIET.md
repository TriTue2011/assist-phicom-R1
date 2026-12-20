# Hướng dẫn chi tiết từng cài đặt — loa Phicomm R1

Tài liệu này giải thích **từng** cài đặt: nó làm gì, chỉnh ở đâu, khoảng giá trị, mặc định, và khi nào nên đổi.
Nhãn «CHƯA ĐO» nghĩa là số mặc định là số hợp lý lấy từ chỗ khác, **chưa đo trên mic/loa R1 thật**: nếu thấy lạ thì
chỉnh theo tai nghe, đừng coi nó là số đúng.

Nơi chỉnh, theo thứ tự nên dùng:

| Nơi | Dùng khi |
|---|---|
| Thẻ `r1-card` (tab Đàm thoại / EQ / Chức năng / Cài đặt) | Hằng ngày: bấm, kéo, thử ngay |
| Trang thiết bị Phicomm R1 (các thực thể) | Đưa vào tự động hoá, kịch bản |
| Tuỳ chọn tích hợp (Cài đặt → Thiết bị & dịch vụ → Phicomm R1 Speaker → Cấu hình) | IP loa, địa chỉ HA, ghép lại APK |
| Dịch vụ HA (`r1_speaker.*`) | Tự động hoá |

---

## 1. Thêm loa và tuỳ chọn tích hợp

**Thêm loa:** Thêm tích hợp → *Phicomm R1 Speaker* → nhập hai ô.

| Ô | Ý nghĩa | Mặc định |
|---|---|---|
| Địa chỉ IP của loa | IP của loa trong mạng nhà (nên đặt IP tĩnh/giữ chỗ DHCP) | trống, phải nhập |
| Cổng điều khiển / EQ | Cổng loa nhận lệnh điều khiển và EQ | 8080 |

HA tự sinh khoá và cấp cổng nghe mic riêng cho loa này; không phải nhập. **Thêm loa thứ hai:** thêm tích hợp lần
nữa với IP khác, mỗi loa có khoá, cổng, phiên, đèn và thực thể riêng (tên có hậu tố `_2`, `_3`…).

**Tuỳ chọn** (Cấu hình của tích hợp; HA nạp lại tích hợp khi lưu):

| Ô | Ý nghĩa |
|---|---|
| Địa chỉ IP / cổng | Đổi thì HA kiểm lại bằng một lần hỏi loa; sai thì không lưu |
| Địa chỉ HA mà loa gọi tới (`ha_url`) | Dạng `http://<IP của HA>:8123`. Để trống = tự đoán. Có nhập thì HA kiểm ngay: không được là `127.0.0.1`/`localhost`, và HA phải tự gọi lại được địa chỉ đó |
| Đổi khoá URL bộ đàm | Sinh khoá mới cho các dòng go2rtc; dòng cũ ngừng chạy |
| Ghép lại APK | Sinh khoá nghe mic mới và mở lại cửa ghép; APK trên loa tự xin khoá mới sau vài giây (dùng khi cài lại APK hoặc thay loa) |
| Mã phím chạy hành động | Mã phím (cách nhau dấu phẩy, mặc định `195` = nút giữa) mà HA chạy hành động theo cử chỉ; mã khác chỉ phát sự kiện. Muốn biết mã phím của nút/thanh cảm ứng thì gọi dịch vụ `phim_do` |
| Chế độ «đóng ADB» | Tự đóng ADB mạng của loa khi APK đã nối về HA ổn định 2 phút (không bao giờ đóng khi APK chưa nối, để khỏi tự khoá). Mặc định TẮT. Xem bảng chọn bên dưới |
| Khởi động lại loa theo lịch | Mặc định TẮT (phòng ngừa; firmware AIBox cũ có lịch hằng ngày, bản hiện tại không có). Bật thì loa tự khởi động lại vào **giờ** đã chọn (giờ địa phương của HA, mặc định 04:00) ở các **ngày trong tuần** đã chọn (mặc định mọi ngày, bỏ chọn được từng thứ). Tới giờ mà loa đang có phiên Assist / đàm thoại, báo thức đang kêu hoặc đang phát nhạc thì HOÃN tối đa 45 phút rồi mới khởi động. Lượt của ngày đó chỉ chạy một lần, nhớ cả khi HA khởi động lại; HA bật lại muộn quá 90 phút sau giờ lịch thì bỏ lượt đó; vừa bật lịch hoặc đổi giờ thì chỉ các lượt SAU lúc đổi mới tính, và lịch mới được chạy lượt của nó trong ngày dù lịch cũ đã chạy (đặt 11:52 rồi đặt lại 12:05 cùng ngày: cả hai đều chạy). Lệnh chỉ được tính là xong khi loa **thật sự tắt** (xem «Khởi động lại loa» bên dưới); không thì trạng thái báo lỗi chứ không báo `ok`. Mọi lần khởi động lại đều ghi nhật ký lý do (`lịch` / `loa treo` / `người dùng bấm`) và cách đã có tác dụng (thuộc tính `duong`) |
| Tự khởi động lại khi loa treo | Mặc định TẮT. Khi «Loa phản hồi» báo **treo** (mạng còn thông, ứng dụng trên loa im) liên tục 15 phút và ADB còn nối được thì HA khởi động lại loa qua ADB MỘT lần, rồi nghỉ ít nhất 6 giờ (mốc nhớ qua khởi động lại HA, không bao giờ lặp vòng). Loa **mất mạng** thật thì HA không làm được gì từ xa, chỉ báo |
| Chỉnh thông số nâng cao | Sang bước hai: 29 số âm thanh ở mục 4 (cũng chỉnh được ở thẻ) |

### Chọn: đóng ADB hay giữ ADB

Hai chế độ, **bạn chọn một** (ô «Chế độ đóng ADB» ở tuỳ chọn, hoặc nút «Đóng ADB mạng» để đóng ngay một lần):

| | **1. Đóng ADB** (hoàn toàn qua APK) | **2. Giữ ADB** (mặc định) |
|---|---|---|
| An ninh | Không máy nào trong mạng nối được cổng 5555 (loa có `ro.debuggable=1`, ADB mở có thể là quyền root; botnet kiểu Kimwolf lây qua đường này) | Cổng 5555 mở không xác thực cho cả mạng LAN; phải tự khoá ở router (xem README mục 12) |
| Chạy được | Mic, đàm thoại, Assist, âm lượng, phát nhạc DLNA/AirPlay, Dừng, Tắt tiếng | Tất cả |
| Đèn | Chỉ hiệu ứng có sẵn của firmware (màu cố định, thở, hướng đánh thức) qua APK | Đèn tự do 13 hiệu ứng, thông số riêng, màu RGB tuỳ ý |
| Cần ADB nên **không dùng được** khi đóng | — | Cài/cập nhật APK và ứng dụng, «Chuẩn bị loa», khởi động lại từ HA, thông tin hệ thống (CPU/RAM/WiFi), công tắc Bluetooth (các mục này sẽ chuyển dần sang APK) |
| Mở lại | Rút điện loa rồi cắm lại (cổng 5555 tự mở lúc khởi động; chế độ 1 đóng lại sau 2 phút kể từ khi APK nối lại) | — |
| Rủi ro | Cần APK đã cài và nối về HA TRƯỚC khi đóng (tích hợp tự bảo đảm điều này); cập nhật APK phải mở ADB lại | ADB bị chiếm thì loa mất kiểm soát |

---

## 2. Các thực thể của loa

| Thực thể (tên hiển thị) | Loại | Làm gì | Khoảng / ghi chú |
|---|---|---|---|
| Âm lượng | number | Âm lượng NHẠC của loa, đặt qua APK bằng `AudioManager.setStreamVolume` (chủ máy nghe xác nhận 22/10/2026: 0 mất tiếng, 8 to hơn). Chỉ chỉnh được khi APK đã nối và là bản mới biết báo âm lượng; không thì không khả dụng. Cũng chỉnh được bằng `volume_set` trên `media_player.r1_loa` (thẻ YouTube dùng cái này) và thanh «Âm lượng loa» trong tab Đàm thoại. Không đổi âm lượng của vuốt dải cảm ứng trên đỉnh loa (luồng thông báo/hệ thống, đèn xanh dương theo mức) | 0–15 |
| EQ 60 Hz, 230 Hz, 910 Hz, 3,6 kHz, 14 kHz | number | Năm dải EQ | −1500…+1500 mB (1 dB = 100 mB) |
| Chế độ EQ | select | Chọn 1 trong 10 preset Android: Normal, Classical, Dance, Flat, Folk, Heavy Metal, Hip Hop, Jazz, Pop, Rock. Chọn = ghi năm dải theo bảng của firmware; kéo tay một dải thì ô này hiện «không rõ» | |
| EQ | switch | Bật/tắt toàn bộ EQ | |
| Tăng cường bass / Cường độ bass | switch / number | Bật bass và độ mạnh | 0–1000 |
| Loudness / Độ lợi loudness | switch / number | Bù tiếng ở âm lượng nhỏ | 0–1000 |
| DLNA, AirPlay | switch | Cho loa nhận nhạc qua DLNA / AirPlay | |
| Đóng ADB mạng (tới lần khởi động lại loa) | button | Loa thôi nghe cổng ADB mạng 5555 ngay (dịch vụ `usb:` của adbd, như `adb usb`), rồi HA thử nối lại để xác nhận; còn nghe thì báo lỗi chứ không nói «đã đóng». Có tác dụng tới lần khởi động lại sau: **rút điện loa rồi cắm lại là mở lại**. Xem mục «Chọn: đóng ADB hay giữ ADB» ở mục 1 |
| Lần báo thức kế tiếp | sensor | Lúc kêu kế tiếp của mọi báo thức/nhắc nhở; thuộc tính liệt kê từng cái (`id`, `gio`, `ngay`, `nhan`, `ke_tiep`), cái đang kêu và hẹn giờ tắt nhạc. Báo thức/nhắc nhở/hẹn giờ chạy bằng HA, lưu qua khởi động lại, thay cho báo thức đám mây của hãng. Mỗi lần kêu/tắt/hoãn phát sự kiện `r1_speaker_bao_thuc` |
| Hoãn báo thức (phút) | number | Báo thức đang kêu được hoãn (nút trên thẻ, hành động phím `bao_thuc_hoan`, dịch vụ `bao_thuc_hoan` không nêu `phut`) thì báo lại sau chừng này phút. 1–120, mặc định 9, nhớ qua khởi động lại |
| Tắt báo thức đang kêu | button | Im báo thức hoặc nhắc nhở đang kêu (cùng việc với dịch vụ `bao_thuc_tat` và hành động phím `bao_thuc_dung`) |
| APK trên loa | sensor | Phiên bản APK và khả năng nó báo (`den`, `am_luong`, `bluetooth`, `he_thong`, `phim`); `cu` = APK trước 1.3, `mat_ket_noi` = chưa nối |
| Phím loa | event | Mỗi cử chỉ phát một sự kiện (`don`, `doi`, `ba`, `giu`) kèm mã phím; dùng làm điều kiện kích hoạt trong tự động hoá, kể cả cho mã phím khác 195 |
| Nút giữa - nhấn đơn | button | Nút ảo mô phỏng đúng cử chỉ đơn của phím thật (bắn trigger thiết bị, cập nhật «Phím loa», chạy hành động đang chọn): thử tự động hoá hoặc đặt lên bảng điều khiển. |
| Nút giữa - nhấn đúp | button | Nút ảo mô phỏng đúng cử chỉ đúp của phím thật (bắn trigger thiết bị, cập nhật «Phím loa», chạy hành động đang chọn): thử tự động hoá hoặc đặt lên bảng điều khiển. |
| Nút giữa - nhấn ba lần | button | Nút ảo mô phỏng đúng cử chỉ ba lần của phím thật (bắn trigger thiết bị, cập nhật «Phím loa», chạy hành động đang chọn): thử tự động hoá hoặc đặt lên bảng điều khiển. |
| Nút giữa - nhấn giữ | button | Nút ảo mô phỏng đúng cử chỉ giữ của phím thật (bắn trigger thiết bị, cập nhật «Phím loa», chạy hành động đang chọn): thử tự động hoá hoặc đặt lên bảng điều khiển. |
| Trigger thiết bị của nút giữa | trigger | Mỗi cử chỉ (nhấn đơn / đúp / ba lần / giữ / ngắn nút giữa) là một **trigger thiết bị** chọn bằng giao diện tự động hoá; sự kiện bus `r1_speaker_phim` (`device_id`, `entry_id`, `type`, `phim`) |
| Dừng nhạc | button | Nút Stop ở trang thiết bị (gọi `media_player.media_stop` của loa, tự gửi lại nếu loa bỏ qua). Hộp điều khiển chuẩn của Home Assistant chỉ hiện Stop khi loa không hỗ trợ Tạm dừng nên không đặt cạnh nút Phát/Tạm dừng được; biểu tượng loa cạnh thanh âm lượng là nút **Tắt tiếng loa** | |
| Bluetooth | switch | Bật/tắt Bluetooth của loa. Trạng thái đọc qua ADB (`settings get global bluetooth_on`), lệnh đi qua `send_message` what=64 (chưa kiểm trên loa thật); sau lệnh tích hợp đọc lại để xác nhận. Cùng DLNA và AirPlay hiện ở thẻ R1 (mục «Kết nối loa») để bật/tắt từng kết nối khi dò lỗi; công tắc DLNA khai thuộc tính `renderer` (đã nối bằng đường nào, hoặc đã thử những đường nào mà hỏng) | |
| Tăng mic | number | Khuếch đại tuyến tính tiếng mic (dB) **ở HA**, áp trước khi tiếng vào Assist; chặn cứng ở biên độ tối đa, không lọc ồn. Nhớ giá trị qua các lần khởi động HA. **CHƯA ĐO** | 0–30 dB, mặc định 12 |
| Tắt mic | switch | Bật = mic ngừng (HA đóng luồng, không dò từ đánh thức, không nghe được). Dùng khi muốn riêng tư | |
| Assist (bật/tắt) | switch | Tắt = vệ tinh Assist không nghe/không đáp (luồng mic vẫn chảy) | |
| Đàm thoại | switch | Phiên song công do HA mở/giữ mở (thẻ dùng mic điện thoại, xem mục 6) | |
| Kênh đàm thoại | switch | Mở/đóng kênh đàm thoại loa–loa của loa này (NV292): bật = mở kênh, cả nhóm nghe một tiếng bip; tắt = đóng kênh. Kênh gồm các loa khai cùng tên ở Tuỳ chọn → «Tên kênh đàm thoại» (để trống = không vào kênh nào); kiểu `ptt` (bấm-để-nói qua dịch vụ `noi_kenh` / `dung_kenh`) hoặc `voice` (tự bật khi có tiếng). Nửa công: một người nói một lúc; tiếng đi qua đúng đường bộ đàm (`intercom.py`), không dựng giao thức thứ hai; nhạc ở loa đích tạm dừng rồi trả lại như NV287; loa đích bận thì từ chối kèm câu nêu rõ ai đang giữ (cơ chế nhãn NV291). Kênh mặc định TẮT, mở tối đa 30 phút, tối đa 6 loa, đóng khi còn dưới 2 loa hoặc nguồn mất mic. **Chưa thử trên loa thật** | |
| Mic loa song song | switch | **Bật** = song công (hai bên nói cùng lúc, mặc định); **tắt** = nửa công (HA bỏ tiếng mic khi loa đang phát; sau tiếng điện thoại cuối HA còn giữ quyền nói thêm 0,8 giây, hoặc **độ trễ vòng đã dò được + 0,6 giây** (tối đa 4 giây) khi động cơ `nang_cao` đã dò được độ trễ, vì vọng tới mic loa muộn bằng độ trễ đó). Không liên quan «giữ để nói» hay «bật mic luôn» | |
| Đèn theo nhạc | switch | Bật/tắt đèn theo nhạc của firmware | |
| Độ sáng đèn nhạc / Sắc độ đèn nhạc | number | Chỉnh đèn theo nhạc (firmware) | 0–100 / 1–100 |
| Độ sáng đèn | number | Độ sáng **chung** của đèn viền và đèn đáy, nhân vào mọi chức năng đèn | 0–100 % |
| Trợ lý | select | Chọn pipeline Assist cho loa (nơi chọn từ đánh thức, STT, TTS) | |
| Loa | media_player | Phát nhạc, tạm dừng, âm lượng; nhận `play_media`, TTS, thông báo | |
| Bộ đàm | binary_sensor | Bật khi loa đã nối về HA (kênh phát sẵn sàng) | |
| Từ đánh thức | binary_sensor | Bật thoáng chốc khi có trigger từ đánh thức | |
| Dịch vụ đèn | binary_sensor | Đường ADB tới loa (chạy hiệu ứng đèn, cài ứng dụng, đọc thông tin) có dùng được không; thuộc tính `duong_adb` = `server` hoặc `direct` (mục 5) | tắt = lỗi ADB gần nhất, xem thuộc tính `loi` |
| Chuẩn bị loa (ẩn ứng dụng gốc) | button | Ẩn (`pm hide`, đảo được) bảy ứng dụng gốc của hãng gây nhiễu, hiện lại `ijetty` và `netctl`, khởi chạy `EchoService`; dịch vụ tương ứng `prepare_speaker` (`reboot: true` để khởi động lại luôn). Làm sau khi cài ứng dụng, trước khi khởi động lại loa | cần ADB (mục 5) |
| Khởi động lại loa | button | Thử lần lượt nhiều cách qua cổng 8080 của loa (tin `shell`, chạy dưới uid `system`), rồi ADB (**ADB luôn đứng cuối**, chỉ là dự phòng; chủ máy muốn chủ yếu đi đường APK/cổng 8080): `adb_cuc_bo` (lệnh của app AI box `stop adbd&&start adbd&&adb reboot`, **cần ADB mạng đang mở** vì `adb` chạy ngay trong loa nối adbd qua mạng cục bộ; khi ADB mạng đã đóng nó bị bỏ qua lặng lẽ), `shutdown_activity` (`am start -a android.intent.action.REBOOT`, gọi màn hình khởi động lại của hệ thống, không qua adb), `mo_adb_roi_reboot` (mở lại ADB mạng bằng shell rồi reboot), rồi ADB. Kênh 8080 là «gửi rồi quên» (không có phản hồi) nên một cách chỉ được tính là xong khi cổng 8080 của loa **ngừng nhận kết nối** trong 25 giây (loa tắt sau ~10 giây); không thấy loa tắt thì thử cách kế. Cách đã làm loa tắt được nhớ (qua khởi động lại HA) và thử đầu tiên lần sau; tên nó ghi ở thuộc tính `duong` của cảm biến «Khởi động lại lần cuối». Đã thử trên loa thật 28/10/2026 chỉ `adb_cuc_bo` khi ADB mạng còn mở (loa tắt sau ~10 giây, lên lại sau ~30 giây); **`shutdown_activity` và `mo_adb_roi_reboot` chưa đo trên loa thật**. `reboot` và `setprop sys.powerctl reboot` qua cổng 8080 KHÔNG có hiệu lực | cổng 8080 hoặc ADB (mục 5) |
| Loa phản hồi | binary_sensor | Bật = ứng dụng trên loa còn sống (`get_info` đọc được hoặc APK còn gửi nhịp tim trong 150 giây). Tắt thì thuộc tính `ly_do` nói rõ: `treo` (máy loa còn trả lời TCP nhưng ứng dụng im), `mat_mang` (loa không trả lời ở tầng TCP), `dang_khoi_dong` (HA vừa gửi lệnh khởi động lại, chờ tối đa 5 phút). `lan_cuoi` = lần cuối từng tín hiệu còn sống (`get_info`, `apk_nhip_tim`, `tcp_8080`, `adb_5555`) để lần treo thật sau này có số liệu căn ngưỡng. **Ngưỡng là đề xuất, chưa đo trên một lần treo thật.** Kernel loa đơ hẳn trông giống rút điện (`mat_mang`) | chẩn đoán |
| Lần khởi động lại cuối | sensor | Lúc HA gửi lệnh khởi động lại gần nhất (nhớ qua khởi động lại HA); thuộc tính `ly_do`, `ket_qua`, `ke_tiep` (lượt lịch kế tiếp), `dang_hoan` | chẩn đoán |
| Độ trễ phát loa | sensor | Trễ trung bình (ms) từ lúc khúc PCM song công tới HA tới lúc ghi xong xuống loa; thuộc tính `hien_ms`, `max_ms`, `cho_hang_ms`, `ghi_r1_ms`, `hang_ms`, `bo_khuc`, `tran_ms` (trần hàng đợi 120 ms). Không gồm đệm trong loa (APK 1.5: ≥ 60 ms) | chẩn đoán |
| Đường phát | select | Đường phát nhạc và tin ra loa: chỉ DLNA (mặc định) / DLNA trước, hỏng thì AirPlay / AirPlay trước, hỏng thì DLNA / chỉ AirPlay. Cùng tuỳ chọn `duong_phat` của hộp tuỳ chọn | cấu hình |
| Tin báo đi đường ngược với nhạc | switch | Cùng tuỳ chọn `tts_song_song_airplay`: nhạc AirPlay thì tin báo đi DLNA, nhạc DLNA thì tin báo đi AirPlay; nhạc không dừng, lỗi thì rơi về đường thường (tạm dừng nhạc, phát tin, khôi phục). Mặc định TẮT (chưa đo trên loa thật xem loa có trộn được hai đường) | cấu hình |
| Hạ nhạc nền khi loa nói | switch | Cùng tuỳ chọn `ha_nhac_xuong`: nhạc nhỏ đi trong lúc tin song song phát rồi trả đúng mức cũ. Mặc định TẮT | cấu hình |
| Cổng AirPlay | number | Cùng tuỳ chọn `airplay_port`: cổng AirPlay (RAOP) của loa, 1–65535, mặc định 5012; đổi nếu AirPlay không nối được sau khi loa khởi động lại | cấu hình |
| Số nấc hạ nhạc | number | Cùng tuỳ chọn `ha_nhac_nac`: 1–14 nấc (thang 0–15 của loa), mặc định 5 | cấu hình |
| Khởi động lại theo lịch | switch | Bật/tắt lịch khởi động lại (mục 1), cùng tuỳ chọn `khoi_dong_lai_bat`. Mặc định TẮT | cấu hình |
| Giờ khởi động lại | time | Giờ của lịch (giờ địa phương của HA), tuỳ chọn `khoi_dong_lai_gio`, mặc định 04:00 | cấu hình |
| Khởi động lại thứ hai · Khởi động lại thứ ba · Khởi động lại thứ tư · Khởi động lại thứ năm · Khởi động lại thứ sáu · Khởi động lại thứ bảy · Khởi động lại chủ nhật | switch (7 công tắc) | Từng thứ trong tuần có được khởi động lại không (tuỳ chọn `khoi_dong_lai_ngay`); mặc định cả bảy thứ bật | cấu hình |
| Tự khởi động lại khi loa treo | switch | Tuỳ chọn `khoi_dong_lai_khi_treo` (mục 1). Mặc định TẮT | cấu hình |
| Ứng dụng: *tên ứng dụng* | update | Một thực thể cho mỗi ứng dụng cài lên loa (trình phát, thiết bị, APK mic): phiên bản đã cài, bản đi kèm, nút **Cài đặt** (xem [CAI-UNG-DUNG.md](CAI-UNG-DUNG.md)) | đọc mỗi giờ |
| CPU của loa | sensor | % CPU dùng, kèm số nhân, tần số, tải 1/5/15 phút và tiến trình nặng nhất ([THONG-TIN-HE-THONG.md](THONG-TIN-HE-THONG.md)) | 0–100 %, đọc qua ADB mỗi 60 giây |
| RAM của loa | sensor | % RAM đang dùng (không tính bộ nhớ đệm), kèm tổng, đang dùng, khả dụng, đệm (MB) | 0–100 % |
| Bộ nhớ trong của loa | sensor | % phân vùng `/data` đã dùng, kèm tổng, đã dùng, còn trống (MB) | 0–100 % |
| Sóng WiFi của loa | sensor | Cường độ tín hiệu (dBm), kèm tên WiFi, tốc độ liên kết, tần số | −30 rất tốt … −90 rất yếu |
| Thời gian loa đã chạy | sensor | Từ lần khởi động gần nhất (giờ) | |
| Trạng thái mic | sensor | `tat` / `nghe` / `gui`; ở chế độ HA, «nghe» = luồng chảy liên tục về HA và HA đang dò từ đánh thức | |
| Tóm tắt cài đặt | sensor | Dữ liệu cho thẻ (đừng dùng trong tự động hoá) | |
| Trạng thái thiết bị | sensor | Số đo thiết bị từ loa | |

---

### Phát từ media browser / `play_media` (sửa 10/11/2026)

Địa chỉ gửi cho loa tải nhạc nay được tạo riêng cho loa: mục của HA (đường dẫn `/media/...`, `/api/tts_proxy/...` hoặc địa chỉ tuyệt đối của chính HA) được **ký** rồi gắn **địa chỉ nội bộ** — ưu tiên tuỳ chọn «Địa chỉ HA mà loa nối tới» (`ha_url`), không thì URL nội bộ của HA — chứ không dùng địa chỉ NGOÀI (https / tên miền / Nabu Casa) mà HA chọn mặc định khi bật SSL hoặc theo địa chỉ trình duyệt của người bấm. Loa R1 không tải được các địa chỉ đó nên chọn mục trong media browser «không phát được» còn tự động hoá (đường dẫn tương đối, HA tự chọn) thì phát. URL ngoài HA (đài, YouTube…) giữ nguyên. Chưa có địa chỉ nội bộ nào thì báo lỗi nói rõ cách đặt, không im lặng.

### Xử lý âm thanh nâng cao, âm lượng media, phím chạy script (NV304)

Thẻ gộp `r1-card` có nút **«↻ Khởi động lại»** luôn hiện cạnh tiêu đề (có xác nhận; gọi nút «Khởi động lại» của loa đang chọn). Nút chờ tới khoảng 1 phút rồi báo «Loa đã tắt» hoặc nêu lỗi từng cách đã thử. Đã kiểm trong Chrome không đầu với hass giả (đúng loa, thành công, lỗi); chưa bấm trên loa thật.

**Chỉnh ngay ở thẻ «Cài đặt» (tab «Phát & khởi động lại»):** khối «Xử lý âm thanh mic & âm lượng media» (động cơ, khử ồn, khử vọng, âm lượng nhạc) và khối «Phím trên loa» (bốn cử chỉ); không phải vào trang thiết bị. Thẻ đàm thoại hiện số đo khử vọng (động cơ, dB giảm, độ trễ, tin cậy) ngay trên dòng trạng thái khi đang đàm thoại. Chưa kiểm trong trình duyệt thật ở 375 px (môi trường test không có Chrome); mô hình và HTML thẻ đã kiểm bằng Node.

| Thực thể | Loại | Ý nghĩa |
|---|---|---|
| Động cơ xử lý âm thanh mic | select | `noi_bo` (mặc định, hành vi cũ: khử tạp Wiener + khử vọng NLMS; **có numpy thì chạy bản numpy, nhẹ (~1% một core cho luồng mic liên tục); không có numpy thì chạy Python thuần, NẶNG (~13–22% một core, đo trên HA thật)**) hoặc `nang_cao`: khử tạp **Speex** (`pyspeex_noise`, HA đã có sẵn cho Assist) + khử vọng **miền tần số** (`khu_vong_fdaf`, numpy) có tự dò độ trễ loa → mic. Không cần cài thêm gì; thiếu thư viện thì tự dùng bộ có sẵn (thuộc tính `khu_on_co_san`, `khu_vong_co_san`). **Không dùng `pywebrtc-audio` (AEC3) trong HA**: nó đăng ký cùng lớp `AudioProcessor` với `pyspeex_noise` nên nạp cái nọ làm cái kia lỗi. Đo mô phỏng (tiếng giả, trễ 120–400 ms, quãng im, méo loa, nền ồn): FDAF khử ~10 dB, bộ NLMS cũ ~0 dB khi tiếng loa có quãng im; **chưa đo trên loa thật** |
| (chẩn đoán) thuộc tính `khu_vong` của cảm biến trạng thái song công | — | `dong_co` = `fdaf` (bộ nâng cao đang chạy) / `nlms` (bộ cũ) / `null` (khử vọng tắt); với `fdaf` có thêm `erle_db` (mức giảm vọng, dB: từ 6 trở lên là có tác dụng, quanh 0 là không), `tre_ms` (độ trễ loa → mic đang dùng, dò tối đa 3 giây), `tin_cay` (cần ≥ 8 mới tin), `dinh_ms` (độ trễ ở đỉnh dò gần nhất kể cả khi chưa đủ tin cậy), `lan_uoc` (số lần dò chạy tới cùng; 0 = chưa đủ tiếng ở cả loa lẫn mic), `so_ref` / `ref_rms` (số khúc và mức tiếng HA đã gửi xuống loa; `so_ref` = 0 nghĩa là bộ khử vọng chưa nhận tham chiếu nào) và `mic_rms`. Báo «vẫn vọng» thì đọc số này trong lúc đang đàm thoại và gửi kèm |
| Khử ồn mic | switch | Bật khử tạp cho luồng mic (cùng tuỳ chọn «Khử tạp âm» ở mục 4); dùng động cơ đã chọn ở trên |
| Khử vọng trong đàm thoại song công | switch | Trừ tiếng HA đã phát xuống loa khỏi mic trong phiên song công (mặc định bật như trước); dùng động cơ đã chọn |
| Âm lượng tin báo / TTS (0 = không đổi) | number | Âm lượng LOA (thang 0–15) mà tin báo / TTS dùng: đặt trước khi tin phát, **trả mức cũ khi tin xong** (nhạc phát tiếp ở mức cũ). 0 = không đổi âm lượng đang đặt. Mỗi lần gọi có thể ghi đè bằng `extra: {volume: 0.0–1.0}` trong `tts.speak` / `media_player.play_media` (0,4 ≈ mức 6/15). Cần loa đã nối về HA (APK) |
| Âm lượng nhạc (media, AirPlay) | number | 0–100 %: hạ NHẠC bằng phần mềm (nhân PCM của phiên AirPlay phát nhạc), KHÔNG đổi âm lượng loa nên tin báo / TTS vẫn nghe như cũ. Chỉ có tác dụng khi nhạc đi đường AirPlay (DLNA do loa tự tải URL nên không can thiệp được: dùng «Đường phát» = AirPlay). Đổi có hiệu lực ngay, không cần phát lại |
| Phím loa: nhấn đơn / nhấn đúp / nhấn ba lần / nhấn giữ | select (4) | Loa chỉ có MỘT phím nên mỗi cử chỉ chỉ có MỘT select. Cuối danh sách hành động là các mục **«Chạy: tên · entity_id»** lấy từ chính HA: script (`script.turn_on`), tự động hoá (`automation.trigger`, bỏ qua điều kiện), cảnh, nút. Danh sách đóng (khoá cửa, báo động… không có; muốn thì viết một script rồi chọn script). Không chờ script xong. Dùng để gọi nhóm loa R1, chạy tự động hoá, gọi thoại Zalo… qua script. (Bản 0.14.0 có thêm select «Phím …: chạy» riêng, trùng; 0.15.1 gỡ chúng, lựa chọn cũ phải chọn lại) |

## 3. Thẻ Lovelace

**Cài tích hợp là tự thêm thẻ**: khi HA khởi động xong, tích hợp tự đăng ký tài nguyên `/r1_speaker/r1-card.js?v=<phiên bản>`
(đổi `?v=` mỗi lần cập nhật để trình duyệt bỏ bản cũ) và gỡ ba tài nguyên thẻ con cũ nếu bạn từng thêm tay. **Chỉ có MỘT thẻ**
`r1-card` (4 tab, tự nạp thẻ đàm thoại/EQ/chức năng/cài đặt), nên bộ chọn thẻ chỉ hiện «R1 (gộp, tab)». Chỉ cần thêm thẻ
`type: custom:r1-card` (nhiều loa: thẻ tự hiện hàng chọn loa theo tên thiết bị cho tab EQ, Chức năng, Cài đặt; hoặc ghim một loa bằng `device_id`; đổi tên loa ở trang thiết bị của HA thì thẻ theo). Tab **Chức năng**: bật/tắt DLNA, AirPlay, Bluetooth, nút «Đóng ADB mạng…», danh sách và đặt báo thức, ô «Hoãn (phút)». Khi đặt báo thức: loại «Đọc lời nhắn» có ô chọn máy TTS; loại «Phát âm thanh» có ô chỉ-đọc, bấm vào thì mở thư viện media của HA (thư mục, tệp nội bộ) để chọn, và ô dán link YouTube hay địa chỉ âm thanh (dán link thì bỏ tệp đã chọn, chọn tệp thì bỏ link). Tab **Đàm thoại** có hàng chọn loa (từ hai loa trở lên): chọn loa nào thì đàm thoại loa đó, chọn nhiều thì đàm thoại nhiều. Một loa: như trước. Từ hai loa: điện thoại mở MỘT WebSocket tới «phòng» (`/api/r1_speaker/hoi_thoai/ws?e=…`), điện thoại nói thì mọi loa đã chọn nghe, và điện thoại nghe tiếng mic của các loa đã chọn (HA trộn). Khu «Nối các loa với nhau» (dịch vụ `start_conference` / `stop_conference`) cho các loa nghe nhau: HA làm trung gian trộn tiếng mic từng loa rồi phát ra các loa khác (mỗi loa nghe các loa còn lại, không nghe lại chính mình). Chế độ mặc định `tron` (ai nói cũng nghe) hợp khi mỗi loa một phòng; ô «Cùng một phòng» (`quyen_noi`) chỉ cho một loa nói mỗi lúc, dùng khi hai loa đặt chung phòng để khỏi vòng hú. Nhạc đang phát bị tạm dừng suốt phòng (nhạc phòng này khỏi lọt qua mic sang phòng khác). **Chưa kiểm trên hai loa thật** (chủ máy có một loa): độ trễ, tiếng vọng giữa các loa và ngưỡng nhận tiếng (−42 dBFS) là giá trị khởi đầu CHƯA ĐO. Bảng điều khiển ở chế độ YAML thì danh sách tài nguyên chỉ-đọc: khi đó tự
thêm `/r1_speaker/r1-card.js` (Mô-đun JavaScript). Tên loa và hàng tab luôn hiện; nội dung từng tab đóng sẵn, bấm tab để mở.
Nếu thẻ báo «Custom element not found»: tải lại cưỡng bức, xoá đệm giao diện, hoặc thêm `?v=<số>` sau địa chỉ tài nguyên.

**Tab Đàm thoại**

| Nút | Làm gì |
|---|---|
| **Giữ để nói** | Giữ = mic điện thoại đi ra loa, thả = nghe lại tiếng loa. Lần giữ đầu trình duyệt hỏi quyền mic và mở kênh. Cần mở HA bằng **https** |
| **Bật mic luôn** | Mic điện thoại mở liên tục; bấm lần nữa để tắt |
| **👂 Nghe tiếng trong nhà** | Chỉ quản trị viên. Phát tiếng mic loa ra điện thoại, **không lọc tiếng người**, không mở phiên, không phát ra loa, không cần mic điện thoại. Có thanh mức tiếng và dòng «ĐANG NGHE». Dừng khi ẩn tab hoặc tắt mic loa |
| Đóng kênh điện thoại | Đóng hẳn kênh mic điện thoại |
| Tắt mic | Giống công tắc «Tắt mic» |
| Tạm dừng / Phát | Điều khiển nhạc của `media_player.r1_loa` |

Mỗi loa chỉ một điện thoại một lúc (người thứ hai bị từ chối).

**Tab EQ:** năm dải, Chế độ EQ, Âm lượng.

**Tab Cài đặt**
- **Âm thanh:** tăng mic và khối **Cài đặt nâng cao** (mục 4). Mục khác mặc định có dấu `*`. Đổi một mục thì HA nạp
  lại tích hợp để áp dụng (mic nối lại sau vài giây).
- **Ánh sáng:** tám chức năng đèn, đèn nhạc, nút «Thử» (mục 5).
- **Kết nối:** IP, cổng, `ha_url`, trạng thái APK, cổng nghe mic (HA tự cấp), nút «Hiện lệnh cài APK» (quản trị viên).

---

## 4. Cài đặt nâng cao (29 mục)

Mọi mục **CHƯA ĐO** trên R1. Giá trị bằng mặc định thì không được lưu: khi sau này đo xong và đổi mặc định, các mục
bạn chưa chỉnh tay tự theo. Chỉnh ở thẻ (Cài đặt → Âm thanh → Cài đặt nâng cao), ở Tuỳ chọn → «Chỉnh thông số nâng cao»,
hoặc bằng dịch vụ `r1_speaker.set_advanced_option` (`key`, `value`).

### 4.1 Cổng thoại của bộ đàm nửa công (go2rtc → loa)

Chỉ dùng khi tiếng đi vào loa qua đường bộ đàm/go2rtc. Cổng thoại quyết định lúc nào HA coi là «đang có người nói» để
mở loa, và lúc nào đóng.

| Khoá | Nhãn trong thẻ | Khoảng | Mặc định | Chỉnh thế nào |
|---|---|---|---|---|
| `talk_threshold_db` | Ngưỡng có tiếng người (dBFS) | −90…−5 | −45 | To hơn (gần −5): khó mở loa, bỏ được tiếng ồn nền nhưng nuốt tiếng nhỏ. Nhỏ hơn: dễ mở, dễ nhận nhầm tiếng ồn |
| `talk_silence_s` | Im bao lâu thì đóng loa (giây) | 0,2…10 | 1,5 | Lớn: loa mở lâu hơn sau câu nói (không bị cụt giữa câu ngập ngừng). Nhỏ: đóng nhanh |
| `talk_preroll_s` | Giữ đầu câu (giây) | 0…2 | 0,3 | Giữ lại một đoạn tiếng ngay trước lúc mở để không mất chữ đầu. Lớn quá thì kéo theo cả tiếng ồn trước câu |
| `talk_tail_s` | Chờ loa tắt trước khi mở mic (giây) | 0…5 | 0,5 | Chống mic nghe lại tiếng loa còn vang. Nghe vọng thì tăng; muốn trả lời nhanh thì giảm |

### 4.2 Khử tạp âm (phía HA, mặc định TẮT)

Lọc tiếng mic trên HA bằng cách giảm các dải chỉ có tạp. Không tách được nhạc hay tiếng người khác.

| Khoá | Nhãn | Khoảng | Mặc định | Chỉnh thế nào |
|---|---|---|---|---|
| `noise_suppress` | Bật khử tạp | bật/tắt | tắt | Bật khi nền có tiếng quạt/máy lạnh đều đều |
| `noise_strength_db` | Giảm tối đa mỗi dải (dB) | 0…40 | 12 | Lớn: sạch hơn nhưng tiếng người dễ bị méo, «rỗng» |
| `noise_voice_db` | Ngưỡng nhận tiếng người (dB trên nền) | 0,5…12 | 4 | Lớn: chỉ coi là tiếng người khi nổi hẳn so với nền (bớt tạp, dễ nuốt tiếng nhỏ) |

### 4.3 Tự chỉnh mức — AGC (phía HA, mặc định TẮT)

Kéo tiếng mic về một mức đều: nhỏ thì tăng, to thì giữ.

| Khoá | Nhãn | Khoảng | Mặc định | Chỉnh thế nào |
|---|---|---|---|---|
| `agc_enable` | Bật AGC | bật/tắt | tắt | Bật khi người nói xa/gần không đều |
| `agc_target_db` | Mức đích RMS (dBFS) | −50…−3 | −20 | Mức tiếng muốn đạt. Cao hơn: to hơn, dễ vỡ tiếng |
| `agc_max_gain_db` | Tăng tối đa (dB) | 0…40 | 12 | Trần khuếch đại. Cao: nghe được tiếng rất nhỏ nhưng cũng khuếch đại cả tạp |
| `agc_silence_db` | Dưới mức này coi là im lặng (dBFS) | −90…−20 | −55 | Dưới mức này AGC không tăng (để không thổi phồng tiếng nền khi im) |

### 4.4 Hạn đỉnh (phía HA, mặc định TẮT)

Chặn tiếng quá to làm vỡ tiếng.

| Khoá | Nhãn | Khoảng | Mặc định | Chỉnh thế nào |
|---|---|---|---|---|
| `limiter_enable` | Bật hạn đỉnh | bật/tắt | tắt | Bật khi có tiếng hét/gõ mạnh làm vỡ |
| `limiter_ceiling` | Trần biên độ | 0,1…1,0 | 0,89 (≈ −1 dBFS) | Thấp hơn: tiếng bị ép nhỏ hơn nhưng không vỡ |

### 4.5 Đàm thoại song công

Áp dụng cho phiên đàm thoại do HA mở (mic điện thoại, công tắc «Đàm thoại»).

| Khoá | Nhãn | Khoảng | Mặc định | Chỉnh thế nào |
|---|---|---|---|---|
| `duplex_vad_threshold` | Ngưỡng tiếng người VAD (xác suất 0–1; **0 = không lọc**) | 0…0,95 | **0** | 0: mọi tiếng mic loa đi thẳng lên điện thoại như nút «Nghe» (mặc định từ 24/10/2026: đo thật thấy lọc cứng làm mất ~1 giây sau mỗi 3–4 giây). 0,2–0,5: chỉ tiếng người qua cổng (bớt nhạc/tiếng ồn, dễ cắt giọng nhỏ và gây giật). Muốn bớt tạp âm mà không mất tiếng thì dùng «Khử tạp» (mục 4) thay vì VAD |
| `duplex_preroll_s` | Giữ tiếng trước câu nói (giây) | 0…2 | 0,3 | Giữ đầu câu để không mất chữ đầu |
| `duplex_hangover_s` | Giữ tiếng sau câu nói (giây) | 0…5 | 0,5 | Kéo dài sau câu để không cụt đuôi |
| `duplex_max_s` | Thời gian tối đa của phiên (giây) | 60…86400 | 1800 | Phiên tự đóng khi quá thời gian này (an toàn khi quên tắt) |
| `duplex_duck` | Cắt vọng: bỏ tiếng mic nhỏ khi HA đang phát | bật/tắt | tắt | Bật khi nghe tiếng vọng của chính loa; đổi lại có thể mất tiếng nói nhỏ |
| `duplex_duck_db` | Ngưỡng mức tiếng cắt vọng (dBFS) | −90…−5 | −45 | Khung mic nhỏ hơn ngưỡng này (lúc HA đang phát) sẽ bị bỏ. Cao: cắt mạnh hơn |
| `duplex_vong_tre` | Chặn vọng TRỄ (song công) | bật/tắt | bật | Loa đo thật trễ không cố định (~470, tới ~745 ms) nên bộ khử vọng thích nghi trễ cố định không bám được. Bật: mic nhỏ hơn mức vọng trong cửa sổ trễ sau khi loa vừa phát bị bỏ; mic TO hơn (người nhà nói chen) vẫn qua |
| `duplex_vong_tre_thap_ms` | Cận dưới cửa sổ trễ loa→mic (ms) | 50…2000 | 300 | Vọng về sớm hơn mốc này không xét |
| `duplex_vong_tre_cao_ms` | Cận trên cửa sổ trễ loa→mic (ms) | 100…3000 | 750 | Phải lớn hơn cận dưới |
| `duplex_vong_tre_ty_le` | Tỉ lệ mic/đỉnh loa coi là vọng (×) | 0,5…8 | 1 | Mic nhỏ hơn «tỉ lệ × đỉnh loa» trong cửa sổ trễ bị coi là vọng. Mặc định `1` (từ 0.17.3) để không cắt tiếng người nhà nói chen sau khi FDAF+NLP đã triệt vọng chính; còn vọng khi đầu dây kia nói to thì tăng lên 1,3–1,8 |
| `duplex_ghi_mau` | Ghi mẫu WAV chẩn đoán vọng (song công, tối đa 60 s) | bật/tắt | tắt | Bật khi cần đo lại offline: ghi `ref.wav`, `mic_tho.wav`, `mic_sau.wav` vào `r1_speaker_samples/` (tự dừng ở 60 giây), sau đó chạy `tools/do_khu_vong.py ref.wav mic_tho.wav` |
| `duplex_mic_gain_db` | Mức tăng mic riêng (song công, dB) | 0…30 | 6 | Tách riêng khỏi «Tăng mic» của Assist (+12 dB) để tránh đẩy ồn nền và hạn chế chạm trần limiter trước AEC |
| `duplex_cong_on` | Cổng ồn thích nghi (song công) | bật/tắt | bật | Giảm ồn xa và tiếng ù thấp (lọc thông cao 120 Hz, phân vị thấp, dạng tiếng nói 300–3400 Hz, nhìn trước 10 ms) |
| `duplex_cong_on_nguong_db` | Cổng ồn: ngưỡng vượt nền để mở (dB) | 3…25 | 12 | Cao hơn: chặn ồn xa mạnh hơn nhưng dễ cắt tiếng nhỏ; thấp hơn: dễ mở nhưng dễ lọt ồn |
| `duplex_cong_on_giam_db` | Cổng ồn: mức giảm khi đóng (dB) | 6…40 | 24 | Mức suy giảm khi cổng đóng (không có tiếng nói); cao quá dễ tạo cảm giác ngắt quãng giữa câu |
| `duplex_cong_on_duoi_ms` | Cổng ồn: giữ mở sau câu nói (ms) | 50…1000 | 350 | Thời gian giữ mở (hangover) sau khi hết tiếng nói để không bị cụt đuôi từ |

Lưu ý về độ lợi mic: `mic_gain` (+12 dB) chỉ dùng cho Assist; `duplex_mic_gain_db` (+6 dB) dùng riêng cho cuộc gọi song công để tránh đẩy ồn nền và hạn chế chạm trần limiter trước AEC.

Khử vọng nâng cao (từ 0.17.3) dùng bộ lọc hai đường PBFDAF bám trễ liên tục (tương quan chéo đường bao + GCC-PHAT, theo trễ trôi 450–750 ms) kèm triệt vọng dư Wiener/NLP và comfort noise; có bảo vệ đặt lại khi ERLE âm kéo dài. Từ 0.17.5, bước khử ồn (`noise_suppress`) được đưa vào sau AEC trên đường song công kết hợp cổng ồn thích nghi (`cong_on.py`).
Nhạc phát qua AirPlay/DLNA không đi qua đường tiếng của HA nên không được trừ.

---


## Dịch vụ hành động của nút giữa

Từ 0.17.0 nút giữa không còn hành động gắn sẵn: gán các dịch vụ `r1_speaker.…` dưới đây vào cử chỉ (nhấn đơn, đúp, ba, giữ) bằng tự động hoá hoặc blueprint. Mỗi dịch vụ nhận `entity_id` = thực thể bất kỳ của loa.

| Dịch vụ | Việc làm |
|---|---|
| `bat_tat_mic` | Bật/tắt mic (Tắt mic) |
| `bat_tat_bluetooth` | Bật/tắt Bluetooth |
| `bat_tat_dam_thoai` | Bật/tắt đàm thoại (bộ đàm) |
| `bat_tat_assist` | Bật/tắt Assist (từ đánh thức) |
| `bat_tat_den_nhac` | Bật/tắt đèn theo nhạc |
| `bao_thuc_hoac_dam_thoai` | Tắt báo thức đang kêu; không có thì bật/tắt đàm thoại |
| `phat_tam_dung` | Phát / tạm dừng nhạc |
| `dung_nhac` | Dừng nhạc |
| `bai_ke` | Bài kế tiếp |
| `bai_truoc` | Bài trước |
| `tang_am_luong` | Tăng âm lượng |
| `giam_am_luong` | Giảm âm lượng |
| `tat_tieng_loa` | Tắt/bật tiếng loa |
| `hen_gio_tat_nhac_30` | Hẹn giờ tắt nhạc 30 phút (nhỏ dần) |

---

## 5. Đèn

Chi tiết kiến trúc, ADB, script, an toàn và gỡ rối: [DEN-LED.md](DEN-LED.md). Phần này là **bảng cài đặt**.

**Cách chạy:** hiệu ứng chạy trên loa (`r1den.sh`) qua ADB; custom nối adb-server nếu có, không thì nối thẳng loa
(tuỳ chọn `adb_server`, `adb_mode` = `auto` / `server` / `direct` ở Cấu hình tích hợp). `binary_sensor.r1_dich_vu_den` cho biết
ADB dùng được không và đi đường nào.

**Mỗi chức năng** có **bật/tắt** và **hai vùng** (đáy, viền), mỗi vùng một hiệu ứng (hoặc tắt) kèm bộ thông số riêng của
hiệu ứng đó (số thông số khác nhau từng hiệu ứng). Khi nhiều chức năng cùng đúng, chức năng đứng trước thắng:

`Tắt mic` > `Lỗi` > `Phản hồi` > `Nghĩ` > `Nghe` > `Đàm thoại` > `Phát nhạc` > `Chờ`

**Mặc định** (đề xuất, chủ máy chỉnh được; chỉ phần khác mặc định mới được lưu):

| Chức năng | Khi nào | Bật | Đèn đáy | Đèn viền |
|---|---|---|---|---|
| `cho` | Nghỉ, chờ từ đánh thức | không | `co_dinh` (mau=#0000ff, do_sang=20) | tắt |
| `nghe` | Loa đang nghe | có | `co_dinh` (mau=#0000ff, do_sang=60) | `sang` (do_sang=60) |
| `nghi` | Assist đang xử lý | có | `tho` (mau=#0000ff, do_sang=60, toc_do=100, do_sau=0) | tắt |
| `phan_hoi` | Loa đang trả lời | có | `co_dinh` (mau=#00ff00, do_sang=60) | `sang` (do_sang=60) |
| `dam_thoai` | Có phiên đàm thoại (giữa hai lượt) | có | `tho` (mau=#00ff00, do_sang=50, toc_do=100, do_sau=0) | `sang` (do_sang=50) |
| `phat_nhac` | Đang phát nhạc | không | `cau_vong` (do_sang=40, toc_do=100, bao_hoa=100, chieu=xuoi) | tắt |
| `loi` | Phiên bị lỗi (giữ vài giây) | có | `nhap_nhay` (mau=#ff0000, do_sang=80, toc_do=100, ty_le_bat=50) | `sang` (do_sang=80) |
| `tat_mic` | Mic đang tắt | có | `co_dinh` (mau=#ff0000, do_sang=25) | `sang` (do_sang=25) |

**Thông số từng hiệu ứng.** Tốc độ là phần trăm so với nhịp gốc (100 = như mô tả); độ sáng nhân thêm với độ sáng chung
(`number.r1_do_sang_den`). Đèn viền chỉ trắng nên **không có thông số màu**.

##### Đèn đáy (15 đèn RGB)

#### `co_dinh` — Sáng cố định (tĩnh: đặt rồi thôi, không giữ phiên ADB)

Một màu sáng liên tục.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `mau` | Màu | màu `#rrggbb`, mặc định `#00ff00` |
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |

#### `tho` — Thở

Sáng dần rồi tối dần, chu kỳ 2 giây ở tốc độ 100%.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `mau` | Màu | màu `#rrggbb`, mặc định `#0000ff` |
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `do_sau` | Độ sâu (mức tối thấp nhất) | 0–80 %, mặc định 0 |

#### `nhap_nhay` — Nhấp nháy

Bật rồi tắt, chu kỳ 1 giây ở tốc độ 100%.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `mau` | Màu | màu `#rrggbb`, mặc định `#00ff00` |
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `ty_le_bat` | Tỷ lệ thời gian bật | 10–90 %, mặc định 50 |

#### `nhip_tim` — Nhịp tim

Hai nhịp mạnh, yếu rồi nghỉ.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `mau` | Màu | màu `#rrggbb`, mặc định `#ff0000` |
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `nghi_ms` | Nghỉ giữa các nhịp | 200–2000 ms, mặc định 660 |

#### `chop` — Chớp

Vài chớp rất ngắn rồi nghỉ.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `mau` | Màu | màu `#rrggbb`, mặc định `#ffffff` |
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `so_chop` | Số chớp mỗi lượt | 1–6, mặc định 3 |
| `nghi_ms` | Nghỉ giữa các lượt | 300–3000 ms, mặc định 800 |

#### `phao_hoa` — Pháo hoa nhỏ

Chùm màu ngẫu nhiên bừng lên rồi tắt dần.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `bang_mau` | Bảng màu | `nhieu_mau` (Nhiều màu), `am` (Tông ấm), `lanh` (Tông lạnh); mặc định `nhieu_mau` |
| `nghi_ms` | Nghỉ giữa các chùm | 100–2000 ms, mặc định 450 |

#### `cau_vong` — Cầu vồng 12 sắc

Cả vòng đáy đổi 12 sắc độ, mỗi sắc 0,4 giây ở tốc độ 100%.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `bao_hoa` | Độ bão hoà màu | 30–100 %, mặc định 100 |
| `chieu` | Chiều | `xuoi` (Xuôi), `nguoc` (Ngược); mặc định `xuoi` |

#### `cau_vong_fw` — Cầu vồng 6 màu

Đổi lần lượt đỏ, cam, xanh lá, xanh dương, tím, lục lam.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `chieu` | Chiều | `xuoi` (Xuôi), `nguoc` (Ngược); mặc định `xuoi` |

#### `cau_vong_xoay` — Cầu vồng xoay

Cả vòng: mỗi đèn một màu, xoay vòng. Dải ngắn: vài dải cầu vồng chạy quanh đáy, đèn còn lại tối.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `chieu` | Chiều | `xuoi` (Xuôi), `nguoc` (Ngược); mặc định `xuoi` |
| `bao_hoa` | Độ bão hoà màu | 30–100 %, mặc định 100 |
| `kieu_dai` | Kiểu dải | `ca_vong` (Cả vòng 15 màu), `dai_ngan` (Dải ngắn chạy quanh); mặc định `ca_vong` |
| `so_dai` | Số dải: số vòng cầu vồng lặp lại (cả vòng) hoặc số dải ngắn chạy cùng lúc | 1–5, mặc định 1 |
| `do_rong` | Độ rộng mỗi dải (chỉ khi `kieu_dai` = `dai_ngan`) | 3–8 đèn, mặc định 5 |

#### `sao_choi` — Sao chổi

Đầu sáng nhất, đuôi tối dần chạy quanh đáy.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `chieu` | Chiều | `xuoi` (Xuôi), `nguoc` (Ngược); mặc định `xuoi` |
| `dai_duoi` | Độ dài đuôi | 2–8 đèn, mặc định 5 |
| `so_choi` | Số sao chổi chạy cùng lúc, cách đều nhau quanh đáy | 1–4, mặc định 1 |
| `kieu_mau` | Kiểu màu | `nhieu_mau` (Nhiều màu (đỏ đến tím)), `don_sac` (Đơn sắc); mặc định `nhieu_mau` |
| `mau` | Màu *(chỉ khi `kieu_mau` = `don_sac`)* | màu `#rrggbb`, mặc định `#00ffff` |

##### Đèn viền (24 đèn, chỉ trắng)

#### `sang` — Sáng liên tục (tĩnh: đặt rồi thôi, không giữ phiên ADB)

Viền trắng sáng liên tục.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |

#### `chay_duoi` — Chạy đuổi

Điểm sáng có đuôi mờ chạy quanh 24 đèn viền.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `chieu` | Chiều | `xuoi` (Xuôi), `nguoc` (Ngược); mặc định `xuoi` |
| `dai_duoi` | Độ dài đuôi | 1–10 đèn, mặc định 4 |

#### `tho` — Thở

Cả viền sáng dần rồi tối dần.

| Thông số | Ý nghĩa | Giá trị |
|---|---|---|
| `do_sang` | Độ sáng | 0–100 %, mặc định 100 |
| `toc_do` | Tốc độ | 25–400 %, mặc định 100 |
| `do_sau` | Độ sâu (mức tối thấp nhất) | 0–80 %, mặc định 0 |

**Thử đèn** là mục riêng trên thẻ (tab Ánh sáng): chọn vùng, hiệu ứng, thông số rồi bấm Thử; chạy tạm vài giây rồi tự trả
đèn về trạng thái thật, không lưu gì (dịch vụ `preview_light`, `stop_preview_light`). Trong từng cài đặt chức năng không có
nút Thử.

---

## 6. Mic điện thoại, nghe tiếng, từ đánh thức

- **Từ đánh thức do HA dò**, không phải loa. Tiếng mic loa chảy **liên tục** về HA (đo thực tế khoảng 32 KB/s = 16 kHz,
  16 bit) và pipeline Assist dò từ khoá trong luồng đó. Chọn từ khoá ở Cài đặt HA → Trợ lý giọng nói → pipeline, và chọn
  pipeline cho loa ở ô «Trợ lý». Tắt mic hoặc tắt «Assist» thì HA ngừng dò. Từ đánh thức chạy ngay trên loa **chưa có**.
- **Nhạc và đàm thoại có lẫn vào mic.** Mic và loa chung một hộp. Nhạc không đi qua đường tiếng của HA nên không được
  khử; wakeup lúc đang nghe nhạc to **chưa kiểm chứng**. Muốn đàm thoại không vọng thì tắt «Mic loa song song» (nửa công).
- **Mic điện thoại cần https** (trình duyệt chặn mic ở `http://IP`). Nút «Nghe tiếng trong nhà» thì không cần mic điện
  thoại nên chạy được cả qua http.
- **Khoá nghe mic tự động.** APK bị từ chối thì tự xin khoá qua `POST /api/r1_speaker/ghep` (HA chỉ trao đúng một lần, cho
  đúng IP loa); cửa đóng khi APK xác thực và **tự mở lại khi loa gửi khoá sai**. Trong lúc cửa mở, app nào trên loa cũng xin
  được khoá (đánh đổi có chủ ý). Cài APK lần đầu:
  `adb shell /system/bin/am start -n vn.r1.bodam/.ManHinhChinh --es host <IP-HA> --ei port 18765 --ez bat true`
  (cổng HTTP của HA mặc định 8123). Loa đã cấu hình rồi thì lệnh đổi cấu hình bị bỏ qua: chạy trước
  `adb shell /system/bin/pm clear vn.r1.bodam`.

---

## 7. Dịch vụ HA (`r1_speaker.*`)

| Dịch vụ | Làm gì |
|---|---|
| `set_advanced_option` | Đổi một cài đặt nâng cao: `entity_id` (thực thể của loa), `key` (khoá ở mục 4), `value` (số hoặc true/false). Giá trị ngoài khoảng bị từ chối; nạp lại tích hợp để áp dụng |
| `set_light_function` | Đổi cấu hình đèn của một chức năng: `function`, `enabled`, và mỗi vùng `day` / `vien` là `{effect, params}` |
| `preview_light` | **Thử** một hiệu ứng ở một vùng: `zone`, `effect`, `params`, `seconds` (không lưu) |
| `install_apps` | Cài ứng dụng lên loa qua ADB (cả loa mới tinh): `apps`, `force`, `configure`; trả kết quả từng ứng dụng ([CAI-UNG-DUNG.md](CAI-UNG-DUNG.md)) |
| `stop_preview_light` | Dừng thử, trả đèn về trạng thái thật |
| `play_group` | Phát cùng một nhạc/tin ra nhiều loa R1 **chỉ qua AirPlay**, đồng bộ: `entity_id` (danh sách loa), `media_content_id` (http(s) hoặc `media-source://`), `title`. Một ffmpeg giải mã cho cả nhóm, mọi loa bắt tay xong mới cùng gửi gói đầu. Một loa hỏng thì các loa khác vẫn phát và dịch vụ báo lỗi nêu tên loa hỏng. Độ lệch giữa các loa **chưa đo trên loa thật** (còn phụ thuộc độ giật WiFi từng loa); không hiệu chỉnh riêng từng loa. Không phát cùng nội dung qua cả DLNA và AirPlay trên một loa (lệch pha, nghe tệ hơn) |
| `start_duplex` / `stop_duplex` | Mở/đóng phiên đàm thoại song công của loa |
| `start_conference` / `stop_conference` | Nối 2–6 loa với nhau (`entity_ids`, `che_do`: `tron` mặc định hoặc `quyen_noi`, `giua_cac_loa`) / đóng phòng chứa loa này. Một loa đang bận (Assist, bộ đàm, phiên song công) thì cả phòng không mở và các loa đã mở được đóng lại. Phòng mở/đóng phát sự kiện `r1_speaker_hoi_thoai`; thuộc tính `hoi_thoai` trên `sensor.r1_trang_thai_mic` cho biết loa nào đang trong phòng |
| `get_intercom_source` | Trả hai dòng nguồn cho `go2rtc.yaml`: nói vào loa (`talk`) và nghe mic (`listen`) |
| `get_wake_endpoint` | Trả địa chỉ để loa/thiết bị khác POST trigger từ đánh thức về HA |
| `bao_thuc_dat` | Thêm/sửa **báo thức**: `gio` (HH:MM), `ngay` (mon…sun; rỗng = một lần), `nhan`, `loai` (`tts` đọc lời hoặc `media` phát địa chỉ âm thanh, kể cả `media-source://…` chọn từ thư viện media của HA, hoặc **link YouTube**: phát qua tích hợp YouTube Player (`tritue_youtube_player.play_on_players`, cần đã cài), phát MỘT lần rồi chờ tới hết giờ thay vì phát lại mỗi `lap_s` giây; tắt báo thức thì dừng cả bài đang phát), `tts` (thực thể máy TTS đọc lời nhắn qua `tts.speak` lên loa này; bỏ trống = đọc qua Assist của loa), `noi_dung`, `lap_s`, `toi_da_s`, `am_luong`, `bat`, `id` (có thì sửa) |
| `nhac_nho` | **Nhắc nhở** một lần: `noi_dung` + `sau_phut` hoặc `luc`; kêu xong tự xoá |
| `bao_thuc_xoa` / `bao_thuc_bat_tat` | Xoá / bật-tắt một báo thức theo `id` (lấy ở thuộc tính của «Lần báo thức kế tiếp») |
| `bao_thuc_tat` / `bao_thuc_hoan` | Tắt báo thức đang kêu / hoãn báo lại sau `phut` (không nêu thì dùng «Hoãn báo thức (phút)», mặc định 9) |
| `hen_gio_tat_nhac` / `huy_hen_gio_tat_nhac` | Sau `phut` phút nhỏ dần âm lượng (`lam_mo_giay`, qua APK) rồi dừng nhạc và trả âm lượng cũ / huỷ hẹn giờ |
| `phim_do` | **Dò phím**: `giay` giây báo MỌI phím (không nuốt) để biết mã phím; mỗi phím phát sự kiện `r1_speaker_phim_do` |

Lệnh WebSocket `r1_speaker/apk_lenh` (chỉ quản trị viên) trả lệnh cài APK có kèm khoá; khoá không nằm trong trạng thái
thực thể.
