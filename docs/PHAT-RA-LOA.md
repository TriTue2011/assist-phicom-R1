# Phát tiếng của HA ra loa R1 (`media_player.r1_loa`)

**Không cần thêm DLNA hay AirPlay riêng.** `r1_speaker` tự điều khiển renderer DLNA có sẵn trong firmware của loa (từ 0.6.0;
trước đó phải thêm tay tích hợp `dlna_dmr`).

## Cách hoạt động

1. Khi phát, nếu DLNA của loa đang tắt thì tích hợp bật nó (`Set_DLNA_Open`).
2. Tích hợp tìm địa chỉ mô tả của renderer bằng **nhiều đường, rẻ trước đắt** (0.6.1): địa chỉ đã nhớ lần nối gần nhất → địa chỉ mà `dlna_dmr`
   cũ (nếu từng thêm cho loa này) đã lưu → bộ nhớ SSDP của chính Home Assistant → **SSDP unicast tới loa** (cổng 1900; loa trả về địa
   chỉ mô tả thiết bị, cổng do loa cấp lúc chạy nên không nhớ cứng) → SSDP multicast. Chỉ nhận mô tả thuộc đúng loa này. Không tìm được
   thì báo rõ đã thử đường nào và gợi ý kiểm UDP 1900 giữa Home Assistant và loa (tường lửa, wifi cách ly máy khách, Docker kiểu
   cầu nối).
3. Phát bằng UPnP AV (`SetAVTransportURI` + `Play`), tạm dừng/phát tiếp/dừng/tua cũng qua đó. Thư viện `async_upnp_client` có sẵn
   trong Home Assistant lo phần SOAP.
4. Trạng thái (`playing` / `paused` / `idle`), tên bài, **thời lượng**, vị trí và **lý do idle** hiện ngay trên `media_player.r1_loa`
   và trên thẻ R1. Hỏi lại renderer có chu kỳ chỉ **khi đang phát** (2,9 giây; 1 giây khi đang báo tin) và theo chu kỳ 10 giây
   của tích hợp khi DLNA bật (để thấy cả nhạc do thiết bị khác bật). Idle/tạm dừng thì không hỏi nền.

**Renderer kẹt sau khi Home Assistant khởi động lại mềm** (restart qua giao diện/container: mọi đường tìm đều «không thấy», 1–2 giờ sau mới tự hết
hoặc phải khởi động lại loa). Tích hợp chống bằng ba lớp: lệnh SOAP gửi `Connection: close` (không để kết nối rảnh nằm ở renderer); địa chỉ mô tả
được **lưu qua lần khởi động lại của HA** (`.storage/r1_speaker.dmr.<entry_id>`), nên sau khi HA lên lại nối thẳng được mà không cần SSDP; và
**tự chữa**: lệnh của người dùng (phát, tạm dừng, phát tiếp, dừng, tua) mà không tìm thấy renderer trong khi APK vẫn nối thì tích hợp tắt rồi bật
lại DLNA của loa (renderer dựng lại từ đầu) và chờ tối đa 15 giây cho renderer lên rồi làm tiếp. Mỗi 2 phút tối đa một lần; vòng hỏi trạng thái nền
không tự chữa.

`tts.speak` và `media_player.play_media` đều đi đường này; `media-source://` được giải ra URL, URL tương đối được đổi thành địa chỉ
HA mà loa tới được. Âm lượng chỉnh bằng `number.phicomm_r1_volume` (đường APK có sẵn).

## Vị trí chính xác và tua mịn (0.6.2)

UPnP chỉ báo vị trí bằng số NGUYÊN giây (cắt xuống), nên đọc thẳng thì lệch trung bình nửa giây và dao động ±1 giây. `youtube` dùng vị trí để đồng bộ
nhiều loa, nên số thô làm R1 «đo sai rồi chỉnh theo số sai» và trôi dần. Thực thể nay **ước vị trí chính xác hơn** (giao các ràng buộc theo thời gian,
sai số cỡ 0,1–0,3 giây sau vài lần hỏi), ghi lại khi lệch quá 0,3 giây hoặc 15 giây một lần, và chu kỳ hỏi là 2,9 giây (không phải số nguyên giây, để
pha đổi dần). Tua gửi đích có phần thập phân (`0:00:42.370`); loa từ chối thì tự làm tròn GẦN NHẤT tới giây (thư viện mặc định cắt xuống) và nhớ.

## Dừng và tắt tiếng loa (0.6.4)

Thẻ R1 (tab Đàm thoại) có nút **Dừng** (`media_player.media_stop`, tự gửi lại nếu renderer bỏ qua) và công tắc **Tắt tiếng loa** (`media_player.volume_mute`).
Tắt tiếng loa là đưa âm lượng nhạc về 0 qua đường APK đã kiểm (như `number.r1_am_luong`), nhớ mức cũ để bật lại đúng mức; khác công tắc «Tắt mic» (đóng
luồng mic). Cần APK nối về HA; chưa nối thì báo lỗi rõ.

## Lý do idle (`idle_reason`)

Khi `idle`, thực thể có thuộc tính `idle_reason`: `finished` (bài tự hết), `stopped` (lệnh dừng của người dùng/tự động hoá),
`interrupted` (bài mới thay bài đang phát), `error` (renderer báo lỗi truyền tải, hoặc loa không trả lời giữa lúc đang phát).
Tích hợp phát nhạc YouTube đọc thuộc tính này để phân biệt Stop với hết bài thay vì đoán bằng thời lượng bài.

## AirPlay song song với DLNA, bù trừ nhau (0.11.0)

Loa R1 có cả renderer DLNA lẫn bộ nhận AirPlay 1 (RAOP). Từ 0.11.0 tích hợp **tự gửi AirPlay** (`airplay.py`, không dùng `apple_tv`/`pyatv`, không thêm thư viện Python)
và cho chọn đường phát ở **Tuỳ chọn → Đường phát nhạc và tin ra loa** (`duong_phat`):

| Giá trị | Cách phát |
|---|---|
| `dlna` (mặc định) | Chỉ DLNA, đúng như trước 0.11.0. AirPlay không được đụng tới. |
| `dlna_truoc` | DLNA; hỏng thì AirPlay. |
| `airplay_truoc` | AirPlay; hỏng thì DLNA. |
| `airplay` | Chỉ AirPlay. |

**Bù trừ** nghĩa là: đường đầu hỏng thì tự thử đường kia, và đường bị bỏ luôn được **dừng trước** (loa không bao giờ phát hai nơi). «Hỏng» chỉ tính theo
tín hiệu chắc chắn, không theo cảm giác chậm:

- DLNA hỏng = lệnh `SetAVTransportURI`/`Play` bị từ chối hoặc không nối được, hoặc renderer báo `ERROR_OCCURRED`. Renderer nạp luồng chậm (còn idle, không báo lỗi) **không** bị coi là hỏng.
- AirPlay hỏng = loa từ chối một bước RTSP, ffmpeg không mở/giải mã được nguồn, hoặc chưa có gói tiếng đầu sau 10 giây.

Cả hai đều hỏng thì báo một lỗi nêu tên cả hai đường. Thuộc tính `duong_phat` (`dlna`/`airplay`) trên `media_player.r1_loa` cho biết đường đang ra tiếng. Khi AirPlay
đang phát, kết quả hỏi DLNA bị bỏ qua tại một cổng duy nhất để không ghi đè trạng thái.

**AirPlay ở đây là ALAC không nén (không mất tiếng) + mã AES**: loa quảng bá cả PCM không mã hoá nhưng thật ra từ chối (`ANNOUNCE` trả RTSP 400). Tiếng được giải mã bằng **ffmpeg của máy chạy HA**
(bản HA OS/Container chuẩn đều có) nên nhận mọi định dạng ffmpeg đọc được, kể cả m4a/opus của YouTube; chỉ nhận địa chỉ `http(s)` (ffmpeg bị khoá giao thức, không đọc được `file:`).
Loa đệm khoảng 2 giây (`Audio-Latency`) nên tiếng ra chậm hơn DLNA chừng đó.

**Khác DLNA:**

- Thời lượng (`media_duration`) được đo NGẦM bằng một `ffprobe` riêng sau khi nhạc đã phát 5 giây, đo xong thanh tua mới hiện. Không đo được (đài trực tiếp, không có ffprobe) thì để trống, nhạc không bị ảnh hưởng.
- Tua = giải mã sẵn từ vị trí mới (ffmpeg `-ss`) rồi **đổi nguồn ngay trong phiên**, loa không phải nối lại. Nhạc cũ còn phát nốt ~2 giây trong bộ đệm của loa rồi nhảy thẳng sang chỗ mới, không có quãng im. Loa chưa ra tiếng nào thì gửi `FLUSH` để khỏi nghe một mẩu ở vị trí cũ. Đang tạm dừng thì vẫn tạm dừng. Giải mã hỏng thì báo lỗi và nhạc giữ nguyên.
- Phát nhóm (`play_group`): tua một loa là tua cả nhóm (tua riêng một loa sẽ lệch nhóm).
- Tạm dừng = `FLUSH`; phát tiếp phát lại phần đã gửi mà chưa kịp nghe nên tiếp đúng chỗ đã dừng.
- Báo tin (TTS) khi đang nghe nhạc (không bật `tts_song_song_airplay`): nhạc tạm dừng, tin phát, rồi nhạc được đặt lại và tua về vị trí cũ (`giu_nhac`) — tức nhạc **bắt đầu lại** từ vị trí cũ, có một quãng ngắt, như đường DLNA.
- Cổng RAOP lúc đo (28/10/2026) là `5012`; nếu đổi sau khi loa khởi động lại thì sửa `airplay_port` trong Tuỳ chọn. Công tắc AirPlay của loa được bật tự động khi cần.

**Không làm** (nói thẳng để khỏi hiểu nhầm): đây là AirPlay từng loa một, **không có đồng bộ nhiều loa** kiểu Music Assistant/`cliairplay`; hai loa AirPlay chạy cùng lúc sẽ
lệch nhau vài trăm mili giây hoặc hơn. Nghe đồng bộ nhiều loa vẫn là việc chưa làm.

## Tin báo không làm nhạc nhảy bài + hạ nhạc nền khi loa nói (NV287)

### Vì sao nhạc nhảy bài sau TTS (đo trên mã, không đoán)

Tin báo đi qua `media_player.play_media` với `announce`: `MusicKeeper` tạm dừng nhạc, tin **thay URI của renderer DLNA**, xong tin thì
khôi phục bằng cách đặt lại URI nhạc cũ + tua về vị trí đã chụp. Nhảy bài xảy ra ở hai chỗ nối nhau:

1. Khi tin kết thúc, renderer về idle. Mã cũ xóa `idle_reason` mỗi lần hỏi lại thấy renderer đang phát, nên lúc tin hết nó lại thành
   `finished` («hết bài»). Bộ điều khiển danh sách phát của chủ máy (`tritue_youtube_player`, ngoài repo này — trong repo chỉ có nút bấm
   `media_next_track` ở `phim.py`) đọc `idle_reason`: `finished` → sang bài kế. Đã chạy lại bằng chính mã của nó (`advance.py` + `ly_do_idle.py`
   0.28.6) với chuỗi trạng thái nhạc → tạm dừng → tin phát → idle: `finished` cho **sang bài kế**.
2. Lúc khôi phục, nếu bộ điều khiển đã kịp bật bài kế thì renderer đang `playing` bài khác, và `MusicKeeper._restore` thấy «đã có gì đó phát»
   thì không đụng tới nữa — nhạc ở lại bài kế, đúng triệu chứng.

**Vì sao không khai `interrupted`:** cùng bộ điều khiển coi `interrupted` là «bị bài khác đè» và **gỡ loa khỏi phiên** (chạy lại: gỡ loa, không
sang bài kế), tức nhạc phát lại được nhưng hết bài thì dừng hẳn. Nên trong lúc loa đang giữ nhạc, idle được khai là **`dang_giu`**: với bộ
điều khiển chưa biết giá trị này nó rơi về đường đoán bằng thời lượng bài với vị trí đã đóng băng lúc tạm dừng (không nhảy bài, không gỡ loa — chỉ
sai với bài không biết thời lượng); bản vá `NV287-VA-PLAYER.diff` cho bộ điều khiển hiểu hẳn `dang_giu` = «bỏ qua, chờ loa khôi phục».

### Cách sửa (mặc định: chỉ phần C; A + B mặc định TẮT)

| Phương án | Làm gì | Trạng thái |
|---|---|---|
| C — sửa «hết bài» giả (luôn bật) | Trong lúc có lượt giữ nhạc đang mở, renderer về idle được khai `idle_reason=dang_giu` (Stop của người dùng vẫn là `stopped`), kể cả đường DLNA lẫn đường AirPlay (trước đây AirPlay hết phiên là `finished` dù đó chỉ là tin). Hết giữ nhạc, nhạc phát lại thì `idle_reason` biến mất như cũ. | Đã làm, có test với renderer giả; hành vi của bộ điều khiển đã kiểm bằng mã thật của nó. |
| A — trộn tin vào nhạc AirPlay (`tts_song_song_airplay`, mặc định tắt) | Nhạc đang ở AirPlay thì HA cộng PCM của tin vào chính luồng nhạc đang gửi (`airplay.TinChen`): không mở phiên thứ hai, không FLUSH, trạng thái thực thể không đổi. Tin nghe trễ khoảng 2 giây (bộ đệm AirPlay của loa). Tin không giải mã được thì về đường thường. Nhạc ở DLNA thì luôn đi đường thường (tạm dừng, phát tin, phát lại). `extra.volume` và «Âm lượng tin báo» đổi âm lượng cả loa nên không áp cho tin trộn. | Đã làm, có test với RAOP giả. |
| B — hạ nhạc nền (`ha_nhac_xuong`, mặc định tắt, `ha_nhac_nac` mặc định 5 nấc) | Chỉ có tác dụng khi A trộn tin: phần nhạc nhân hệ số −3 dB mỗi nấc trong lúc tin nói, tin giữ nguyên độ to. Không đụng âm lượng loa. | Đã làm, có test. |

**Vì sao không cho nhạc và tin đi hai đường (DLNA + AirPlay) cùng lúc:** cách này từng được làm (NV287/NV303) và **hỏng trên loa thật** (25/12/2026: tin
vừa phát là nhạc tắt, tin xong nhạc không phát lại). Ứng dụng phát của loa (`com.phicomm.speaker.player` 0.2.5, lớp `EasyPlayer`, hàm `PlayingToPlaying`)
chỉ giữ một nguồn: nguồn mới làm nguồn cũ bị `stop()`, tắt luôn bộ nhận AirPlay hoặc renderer DLNA của nó.

### Ví dụ: báo thức buổi sáng 30 phút (tự động hoá, không thêm mã tích hợp)

`bao_thuc.py` hiện có **không** làm được đúng kịch bản này: báo thức kiểu `tts` của nó lặp lại **một lời nhắn cố định** mỗi `lap_s` giây cho tới
khi bị tắt/hết `toi_da_s`, còn `hen_gio_tat_nhac` thì nhỏ dần rồi **dừng** nhạc — không có «nhạc 30 phút, mỗi 10 phút đọc thời gian còn lại rồi
nhạc phát tiếp». Kịch bản này làm bằng tự động hoá HA (nhạc phát tiếp được là nhờ NV287; ở chế độ mặc định thì mỗi tin tạm dừng + khôi phục,
ở chế độ trộn tin với nhạc AirPlay thì nhạc không dừng):

```yaml
alias: Báo thức buổi sáng 30 phút
triggers:
  - trigger: time
    at: "07:00:00"
actions:
  - action: media_player.play_media
    target:
      entity_id: media_player.r1_loa
    data:
      media_content_id: "https://nhac.example/playlist-sang.mp3"
      media_content_type: music
  - delay: "00:10:00"
  - action: tts.speak
    target:
      entity_id: tts.MAY_TTS_CUA_BAN  # đổi thành thực thể TTS thật của người dùng
    data:
      media_player_entity_id: media_player.r1_loa
      message: "Còn 20 phút nữa là hết giờ báo thức, nhạc vẫn đang phát."
  - delay: "00:10:00"
  - action: tts.speak
    target:
      entity_id: tts.MAY_TTS_CUA_BAN
    data:
      media_player_entity_id: media_player.r1_loa
      message: "Còn 10 phút nữa là hết giờ báo thức."
  - delay: "00:10:00"
  - action: media_player.media_stop
    target:
      entity_id: media_player.r1_loa
```

**Chưa thử trên loa**: mọi kịch bản trên chỉ chạy với renderer DLNA giả + RAOP giả; nghiệm thu trên loa thật là việc của chủ máy.

**Đã kiểm:** mã gửi chạy với loa RAOP giả viết độc lập theo đặc tả (bắt tay, đóng gói RTP big-endian, đồng bộ, timing, gửi lại gói, tạm dừng, âm lượng, huỷ) và với renderer DLNA giả
(các kịch bản bù trừ hai chiều, chậm không bị coi là hỏng, đổi đường giữa chừng, báo tin, tua). **Chưa kiểm trên loa thật**: chưa nghe được tiếng, chưa đo độ trễ, chưa thử xem
loa có chấp nhận đúng gói đồng bộ/timing này không, chưa thử ffmpeg thật (máy dựng không có ffmpeg).

## Lỗi

`media_player.r1_loa` báo lỗi rõ (không im lặng) nếu loa không trả lời SSDP (DLNA tắt hoặc loa mất mạng), nếu renderer chưa lên sau
15 giây kể từ khi bật DLNA, hoặc nếu một lệnh bị renderer từ chối.

## Đã đo trên loa thật (28/10/2026)

Loa trả lời SSDP unicast, công bố `MediaRenderer:1` (Platinum UPnP 1.0.4, cổng 1590 lúc đo); đọc `GetTransportInfo` được, hỗ trợ
`Seek`. **Chưa nghe thử phát âm thanh thật** từ mã mới: kiểm bằng `media_player.play_media` rồi xem `idle_reason` khi bài hết.
Chưa đo: định dạng âm thanh nào loa nhận (MP3/WAV/AAC từ TTS và YouTube), có tua được thật, hành vi khi hai nguồn cùng phát.

## Cast từ điện thoại ra loa

```
App YouTube / YouTube Music ─ Cast ─→ cast_youtube/ → nguon_ngoai.py → R1Player → AirPlay hoặc DLNA («Đường phát») → loa R1
App DLNA ──────────────────── DLNA ─→ loa R1 (DLNA có sẵn của loa, không qua Home Assistant)
```

Cách bật, cổng và tường lửa: [README](../README.md#cast-từ-điện-thoại-ra-loa).

**Giành và nhường loa** (`nguon_ngoai.py`): nguồn bấm sau cùng thắng. Home Assistant phát bài khác thì app chuyển sang tạm dừng; bấm phát lại ở app thì nhạc cast quay lại chỗ cũ. Tin báo đọc xong thì nhạc cast phát tiếp. Điện thoại bấm Ngắt thì nhạc cast dừng; điện thoại tự rời mạng thì nhạc phát tiếp. App DLNA phát thẳng vào loa thì nhạc cast cũng tạm dừng: Home Assistant thấy renderer đổi sang địa chỉ khác, hoặc phiên AirPlay đứt trong lúc renderer đang phát. AirPlay thẳng từ iPhone tới loa thì Home Assistant không nhận ra được.

**Luồng nhạc** lấy từ action `tritue_youtube_player.get_stream`. Tích hợp này không chạy yt-dlp.

**Tài nguyên:**

- Rảnh: mỗi loa chỉ có một máy chủ HTTP nhỏ nằm chờ, không có kết nối nào tới YouTube.
- Khi có người cast: hai tác vụ nền cho một loa. Phiên đóng sau 2 phút không phát mà không còn điện thoại nào nối, hoặc 30 phút không phát dù điện thoại còn nối.
- Không hỏi vòng: chỉ báo app khi trạng thái loa đổi, các lần đổi dồn dập được gộp lại. Mất mạng thì chờ lâu dần, quá 2 phút thì đóng phiên.
- Nhớ tối đa 4 luồng và 20 bài đã nghe; 5 bài hỏng liên tiếp thì dừng.

### Khi YouTube đổi giao thức Cast

Giao thức này không được YouTube công bố và thỉnh thoảng đổi. Mọi chỗ khác với giao thức gốc nằm trong **một tệp**: `cast_youtube/ban_va.py`, mỗi bản vá một lớp, ghi triệu chứng và ngày thấy.

1. Chạy `python tools/thu_cast_youtube.py` (chỉ cần `aiohttp`). Công cụ đóng cả vai loa lẫn vai điện thoại với máy chủ YouTube thật và in ĐẠT / HỎNG từng bước.
2. Bước nào hỏng thì sửa lớp tương ứng, hoặc thêm lớp `Va…` ghi đè đúng hàm đó của `GiaoThucGoc` rồi thêm vào danh sách cha của `GiaoThuc`.
3. Chạy lại công cụ, rồi `pytest tests/test_cast_youtube.py`.

| Bản vá đang có | Thiếu nó thì |
|---|---|
| `VaBiMatManHinh` | YouTube từ chối ghép loa (HTTP 403); YouTube Music đứng ở 0:00 |
| `VaMusicKhaiNhamApp` | YouTube Music vào nhầm phiên của app YouTube |
| `VaBaiTuPhatDoiCho` | Hết danh sách thì im, không tự phát tiếp |

Phần giao thức gốc viết lại bằng Python theo thư viện [yt-cast-receiver](https://github.com/patrickkfkan/yt-cast-receiver) (MIT). Các chỗ YouTube đổi được biết nhờ dự án [tube2upnp](https://github.com/deaksa/tube2upnp).
