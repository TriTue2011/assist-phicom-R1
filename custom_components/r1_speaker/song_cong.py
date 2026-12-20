"""Đàm thoại SONG CÔNG kích hoạt từ HA (NV246): mic mở liên tục + loa phát đồng thời,
mic về phía điện thoại chỉ còn TIẾNG NGƯỜI (lọc bằng VAD).

Khác bộ đàm nửa công (``intercom.py``): bên kia đang phát xuống loa thì mic KHÔNG bị giữ —
hai bên nói/nghe cùng lúc. Chấp nhận vọng nhẹ theo yêu cầu của chủ máy (loa R1 không có mạch
khử tiếng vọng); chỉ có cắt vọng TUỲ CHỌN (mặc định TẮT): HA đang phát mà khung mic nhỏ hơn
ngưỡng cấu hình thì bỏ.

* **Mở phiên từ HA**: dịch vụ ``r1_speaker.start_duplex`` / ``stop_duplex`` hoặc POST vào
  ``DuplexView`` (điện thoại). Phiên chiếm chỗ qua ``R1Talk.claim("song_cong")`` — Assist
  (giữ nguyên, không đụng) và bộ đàm đang bận thì phiên song công bị từ chối rõ, và ngược lại.
* **Mic liên tục**: phiên đăng ký ``R1Mic.add_chunk_listener`` suốt phiên (tiếng về từ đường
  client ``mic.py`` hoặc đầu nhận NV244 — cùng một chuỗi listener). KHÔNG có ngưỡng im lặng
  tự đóng: phiên chỉ đóng khi HA kết thúc, mất kết nối mic/kênh phát, hoặc quá
  ``duplex_max_s`` (mặc định 30 phút, CHƯA ĐO).
* **Lọc tiếng người**: ``VadGate`` chạy microVAD (``pymicro_vad.MicroVad`` — đúng bộ VAD
  Assist của HA dùng trong ``assist_pipeline.audio_enhancer``) theo khung 10 ms; chỉ khung
  được đánh là tiếng người mới chuyển cho phía điện thoại (``add_audio_listener``;
  ``MicView`` tự chuyển sang luồng đã lọc khi phiên đang mở), kèm đệm trước/sau để không
  cắt đầu/cuối câu. Tiếng nền/sự kiện không có giọng không qua.
* **HA → loa**: ``feed_playback`` bơm PCM16 16 kHz mono vào ``R1Playback`` LIÊN TỤC (không
  cổng thoại, không chờ hết khúc).
* **Trạng thái**: thuộc tính ``song_cong*`` trên ``sensor.r1_trang_thai_mic`` (phiên mở /
  đang nghe / đang phát / số khung vào-chuyển-bỏ) + sự kiện ``r1_speaker_duplex``; thẻ đàm
  thoại sẵn có đọc chính các thuộc tính này nên đèn đàm thoại hiện khi phiên mở.

Mất kết nối giữa chừng (mic đứt sau khi đã nối, kênh phát lỗi): phiên đóng sạch, mở lại
được, không treo, không sập HA.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from . import const
from .hang_doi import HangDoiPhatMs
from .cong_vao import tu_choi_401, xac_thuc
from .dam_thoai import NHAN_KHONG_RO, R1SessionBusy, R1Talk, lam_sach_nhan
from .cong_on import CongOnThichNghi
from .intercom import level_db
from .mic import R1Mic, amplify
from .noise_suppress import build as build_noise
from .playback import R1PlayError, R1Playback
from . import xu_ly_nang_cao
from .ghi_mau import GhiMauVong
from .khu_vong_fdaf import KhuVongFdaf
from .vong_tre import ChanVongTre
from .khu_vong import KhuVong

#: Khử vọng cho đàm thoại song công (mặc định BẬT). Trễ loa→mic CHƯA ĐO trên R1.
AEC_BAT = True
AEC_DO_TRE_MS = 300
#: Gợi ý độ trễ ban đầu (ms) đo thật trên loa R1 (380–450 ms) cho KhuVongFdaf; bộ dò trễ vẫn tự do nhảy tới 0–3000 ms nếu khác thực tế.
AEC_TRE_BAN_DAU_MS = 420
from .settings import DuplexSettings

_LOGGER = logging.getLogger(__name__)

#: microVAD xử lý từng 10 ms: 160 mẫu PCM16 mono 16 kHz = 320 byte/khung.
VAD_FRAME = 320
#: Sau khi HA ngừng bơm tiếng xuống loa ngần này giây thì hết coi là «đang phát» cho khâu
#: cắt vọng (tiếng loa còn vang một lúc sau khúc cuối).
DUCK_GRACE_S = 0.5
#: «Quyền nói» của điện thoại (VOX): khúc từ điện thoại có mức tiếng ≥ ngưỡng này là ĐANG NÓI; im quá
#: ``PHONE_HANG_S`` thì quyền nói trả về loa. Mức mặc định CHƯA ĐO trên mic điện thoại thật.
PHONE_VOX_DB = -42.0
PHONE_HANG_S = 0.8
#: Tiếng điện thoại tới MIC LOA muộn bằng độ trễ vòng (HA → APK → loa → mic → HA), hàng trăm mili giây tới vài giây. Giữ quyền nói ngắn hơn độ trễ
#: đó thì đuôi vọng lọt qua ngay cả khi đang nửa công. Khi bộ khử vọng FDAF đã dò được độ trễ: giữ = độ trễ + ``HANG_DU_S``, tối đa ``HANG_TOI_DA_S``.
HANG_DU_S = 0.6
HANG_TOI_DA_S = 4.0


def _vad_that():
    """microVAD thật của HA (nạp lười: chỉ cần khi mở cổng lọc)."""
    from pymicro_vad import MicroVad

    return MicroVad()


class VadGate:
    """Cổng lọc tiếng người bằng VAD cho luồng mic. Thuần luồng byte + một đối tượng VAD
    (tiêm được để test); VAD chạy theo khung 10 ms như Assist.

    ``feed`` nhận khúc PCM16 mono 16 kHz bất kỳ độ dài, trả danh sách khung 10 ms được
    chuyển tiếp: khung tiếng người (xác suất >= ``vad_threshold``), kèm tối đa
    ``preroll_s`` giây khung ngay trước nó và ``hangover_s`` giây khung ngay sau nó.
    Khung còn lại bị bỏ tại đây."""

    def __init__(self, settings: DuplexSettings, vad=None) -> None:
        self.s = settings
        #: Ngưỡng 0 = không lọc: chuyển mọi khung, KHÔNG nạp và không gọi VAD (đỡ CPU trong vòng lặp sự kiện của HA).
        self._loc = settings.vad_threshold > 0
        self._vad = (vad if vad is not None else _vad_that()) if self._loc else None
        self._du = b""                       # phần dư chưa đủ một khung 10 ms
        self._dem: deque[bytes] = deque()    # đệm trước: các khung chưa phải tiếng người
        self._dem_toi_da = max(0, round(settings.preroll_s * 100))
        self._duoi_toi_da = max(0, round(settings.hangover_s * 100))
        self._duoi = 0                       # số khung đệm sau còn lại
        self.seen = 0                        # tổng khung 10 ms đã xét
        self.passed = 0                      # tổng khung 10 ms đã chuyển

    def reset(self) -> None:
        self._du, self._dem, self._duoi = b"", deque(), 0
        self.seen = self.passed = 0
        reset = getattr(self._vad, "reset", None)
        if reset is not None and self._vad is not None:
            reset()

    def _la_tieng_nguoi(self, khung: bytes) -> bool:
        fn = getattr(self._vad, "process_10ms", None) or self._vad.Process10ms
        return float(fn(khung)) >= self.s.vad_threshold

    def feed(self, pcm: bytes) -> list[bytes]:
        ra: list[bytes] = []
        buf = self._du + pcm
        n = len(buf) // VAD_FRAME * VAD_FRAME
        self._du = buf[n:]
        for i in range(0, n, VAD_FRAME):
            khung = buf[i:i + VAD_FRAME]
            self.seen += 1
            if not self._loc:
                self.passed += 1
                ra.append(khung)
            elif self._la_tieng_nguoi(khung):
                self.passed += len(self._dem) + 1
                ra.extend(self._dem)
                self._dem.clear()
                ra.append(khung)
                self._duoi = self._duoi_toi_da
            elif self._duoi > 0:
                ra.append(khung)
                self.passed += 1
                self._duoi -= 1
            else:
                self._dem.append(khung)
                while len(self._dem) > self._dem_toi_da:
                    self._dem.popleft()
        return ra


class R1Duplex:
    """Một phiên song công của một loa. Vòng đời: ``async_start()`` → ``end(ly_do)``;
    ``async_close()`` khi tắt tích hợp."""

    def __init__(self, hass: HomeAssistant, talk: R1Talk, mic: R1Mic, playback: R1Playback,
                 settings: DuplexSettings, vad_factory: Callable | None = None) -> None:
        self.hass, self.talk, self.mic, self.playback = hass, talk, mic, playback
        self.settings = settings
        self._vad_factory = vad_factory      # None = microVAD thật; test tiêm VAD giả
        self.active = False
        self.downlink_busy = False           # đang có một POST DuplexView bơm xuống loa
        self.downlink_nhan: str | None = None   # NV291: ai đang giữ kênh phát (nhãn do bên mở khai); None = không khai
        self.started_at: float | None = None
        self.last_end: str | None = None
        self.play_seconds = 0.0
        self.duck_dropped = 0                # số khung bị cắt vọng (chỉ khi tuỳ chọn bật)
        self._diag_luc = 0.0                 # lần cuối báo thực thể làm mới số đo khử vọng (mỗi giây một lần khi phiên mở)
        self._gate: VadGate | None = None
        self._release: Callable[[], None] | None = None
        self._unsub_mic: Callable[[], None] | None = None
        self._unsub_link: Callable[[], None] | None = None
        self._unsub_play: Callable[[], None] | None = None
        self._watchdog: asyncio.Task | None = None
        self._hang: HangDoiPhatMs | None = None
        self._play_task: asyncio.Task | None = None
        self._last_play = 0.0                # lần cuối có tiếng bơm xuống loa (monotonic)
        self._dat_lai_tre_phat()
        self.ptt = False                     # điện thoại đang GIỮ nút nói (báo qua WebSocket): luôn có quyền nói
        self._phone_noi_den = 0.0            # điện thoại có tiếng (VOX) tới thời điểm này
        self._huong_da_bao = "loa"
        self._aec = None                     # khử vọng (tạo khi mở phiên)
        self._ns = None                      # khử ồn sau AEC (tạo khi mở phiên)
        self._cong_on: CongOnThichNghi | None = None
        self._dung_raw: bool = False
        self._vt = None                      # chặn vọng trễ (tạo khi mở phiên, xem vong_tre.py)
        self._gm: GhiMauVong | None = None   # ghi mẫu âm thanh chẩn đoán khử vọng (tuỳ chọn, mặc định tắt)
        self._gm_cuoi: dict | None = None    # kết quả lần ghi mẫu gần nhất (giữ sau khi phiên đóng)
        self.half_duplex = False             # bật = luân phiên (bỏ mic khi loa phát); tắt = song công
        self.luon = False                    # «Bật mic luôn»: giữ phiên mở, không cần giữ nút
        self._last_forward = 0.0
        self._mic_seen = False               # phiên đã thấy mic nối thật chưa (để biết «đứt»)
        self._audio: list[Callable[[bytes], None]] = []
        self._on_change: list[Callable[[], None]] = []
        self.phong = None                    # phòng đàm thoại nhiều loa đang dùng phiên này (hoi_thoai.Phong), None = không

    def dat_phong(self, phong) -> None:
        """Phòng đàm thoại nhiều loa (``hoi_thoai``) nhận/trả phiên này: báo trạng thái lên cảm biến mic."""
        self.phong = phong
        self._notify()

    # ── Người nghe ────────────────────────────────────────────────────────────

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._on_change.append(cb)
        return lambda: self._on_change.remove(cb)

    # ── Quyền nói: loa hay điện thoại ─────────────────────────────

    @property
    def phone_floor(self) -> bool:
        """Điện thoại đang giữ quyền nói: đang giữ nút, hoặc vừa có tiếng (VOX) trong ``PHONE_HANG_S`` giây."""
        return self.ptt or time.monotonic() < self._phone_noi_den

    @property
    def huong(self) -> str:
        """``song_song`` (hai bên cùng nghe), ``dien_thoai`` (nửa công: điện thoại đang nói, mic loa tạm bỏ) hoặc
        ``loa`` (nửa công, mặc định: im lặng thì quyền nói về loa)."""
        if not self.half_duplex:
            return "song_song"
        return "dien_thoai" if self.phone_floor else "loa"

    def phone_noi(self, dang_giu: bool) -> None:
        """Điện thoại báo giữ/thả nút nói (không dựa vào mức tiếng)."""
        if dang_giu == self.ptt:
            return
        self.ptt = dang_giu
        if not dang_giu:
            self._phone_noi_den = time.monotonic() + self._hang_s()   # thả nút: giữ quyền thêm một nhịp cho khỏi cụt đuôi
        self._cap_nhat_huong()

    def _hang_s(self) -> float:
        """Thời gian giữ quyền nói của điện thoại sau tiếng cuối (xem ``HANG_DU_S``)."""
        a = self._aec
        if isinstance(a, KhuVongFdaf) and a.delay > 0:
            return min(HANG_TOI_DA_S, max(PHONE_HANG_S, a.delay / 16000 + HANG_DU_S))
        return PHONE_HANG_S

    def _cap_nhat_huong(self) -> None:
        h = self.huong
        if h != self._huong_da_bao:
            self._huong_da_bao = h
            self._notify()

    @callback
    def _notify(self) -> None:
        for cb in list(self._on_change):
            try:
                cb()
            except Exception:  # noqa: BLE001 — thực thể hỏng không được phá phiên
                _LOGGER.exception("R1 duplex: listener failed")

    def add_audio_listener(self, cb: Callable[[bytes], None]) -> Callable[[], None]:
        """Đăng ký nhận khung mic ĐÃ QUA VAD (khung 10 ms, PCM16 16 kHz)."""
        self._audio.append(cb)
        return lambda: self._audio.remove(cb)

    # ── Trạng thái ────────────────────────────────────────────────────────────

    @property
    def dang_nghe(self) -> bool:
        """Phiên mở và luồng mic đang nối (tiếng đang về HA)."""
        return self.active and self.mic.connected

    @property
    def dang_phat(self) -> bool:
        """Phiên mở và bơm phát xuống loa đang chạy."""
        return self.active and self._play_task is not None

    def _dat_lai_tre_phat(self) -> None:
        self._tre_phat_hien_ms: float | None = None
        self._tre_phat_tb_ms: float | None = None
        self._tre_phat_max_ms: float = 0.0
        self._tre_cho_hang_ms: float = 0.0
        self._tre_ghi_r1_ms: float = 0.0
        self._tre_hang_ms: float = 0.0
        self._tre_hang_max_ms: float = 0.0
        self._tre_khuc_ms: float = 0.0
        self._tre_so_khuc: int = 0
        self._tre_bo_khuc: int = 0
        self._tre_bo_byte: int = 0
        self._tre_luc_den_s: float | None = None
        self._tre_luc_ghi_s: float | None = None
        self._tre_notify_luc: float = 0.0

    @property
    def tre_phat_ms(self) -> float | None:
        return round(self._tre_phat_tb_ms, 1) if self._tre_phat_tb_ms is not None else None

    def tre_phat_chi_tiet(self) -> dict:
        return {
            "hien_ms": round(self._tre_phat_hien_ms, 1) if self._tre_phat_hien_ms is not None else None,
            "tb_ms": round(self._tre_phat_tb_ms, 1) if self._tre_phat_tb_ms is not None else None,
            "max_ms": round(self._tre_phat_max_ms, 1) if self._tre_so_khuc else None,
            "cho_hang_ms": round(self._tre_cho_hang_ms, 1) if self._tre_so_khuc else None,
            "ghi_r1_ms": round(self._tre_ghi_r1_ms, 1) if self._tre_so_khuc else None,
            "hang_ms": round(self._tre_hang_ms, 1),
            "hang_max_ms": round(self._tre_hang_max_ms, 1),
            "khuc_ms": round(self._tre_khuc_ms, 1) if self._tre_so_khuc else None,
            "so_khuc": self._tre_so_khuc,
            "bo_khuc": self._tre_bo_khuc,
            "bo_byte": self._tre_bo_byte,
            "luc_den_s": round(self._tre_luc_den_s, 3) if self._tre_luc_den_s is not None else None,
            "luc_ghi_s": round(self._tre_luc_ghi_s, 3) if self._tre_luc_ghi_s is not None else None,
            "tran_ms": const.DUPLEX_PLAY_QUEUE_MAX_MS,
        }

    def as_attributes(self) -> dict:
        g = self._gate
        vao = g.seen if g else 0
        chuyen = g.passed if g else 0
        return {
            "song_cong": self.active,
            "song_cong_dang_nghe": self.dang_nghe,
            "song_cong_dang_phat": self.dang_phat,
            "song_cong_khung_vao": vao,
            "song_cong_khung_chuyen": chuyen,
            "song_cong_khung_bo": max(0, vao - chuyen) + self.duck_dropped,
            "song_cong_ket_thuc_gan_nhat": self.last_end,
            "tre_phat_ms": self.tre_phat_ms,
            "tre_phat": self.tre_phat_chi_tiet(),
            "khu_vong": self._do_khu_vong(),
            "khu_on_song_cong": self._ns is not None,
            "cong_on": self._cong_on.mo_ta() if self._cong_on is not None else None,
            "vong_tre": self._vt.mo_ta() if self._vt is not None else None,
            "ghi_mau": self._gm.mo_ta() if self._gm is not None else self._gm_cuoi,
            "hoi_thoai": self.phong.mo_ta() if self.phong is not None else None,
        }

    # ── Mở / đóng phiên ───────────────────────────────────────────────────────

    def _do_khu_vong(self) -> dict:
        """Chẩn đoán khử vọng: bộ nào đang chạy và (bộ FDAF) mức giảm vọng ``erle_db`` (dB, trung bình trượt; ≥ 6 là có tác dụng, ~0 là không),
        độ trễ loa → mic dò được và độ tin cậy. Báo lỗi vọng thì đính kèm số này: không có nó thì chỉ đoán."""
        a = self._aec
        if a is None:
            return {"dong_co": None}
        if isinstance(a, KhuVongFdaf):
            return {"dong_co": "fdaf", "erle_db": round(float(a.erle_db), 1), "tre_ms": round(a.delay * 1000 / 16000),
                    "tin_cay": round(float(a.tin_cay), 1), "dinh_ms": a.dinh_ms, "lan_uoc": a.lan_uoc, "so_ref": a.so_ref,
                    "ref_rms": round(a.ref_rms), "mic_rms": round(a.mic_rms),
                    "ty_le_triet": round(float(a.ty_le_triet), 3),
                    "vong_du_db": round(float(a.vong_du_db), 1),
                    "res_db": round(float(a.res_db), 1),
                    "dat_lai": int(a.dat_lai)}
        return {"dong_co": "nlms"}

    def chu_hien_tai(self) -> str:
        """Ai đang giữ kênh phát / phiên song công: nhãn bên giữ kênh, không thì nhãn của phiên, không thì «không xác định»."""
        s = self.talk.session
        return self.downlink_nhan or (self.talk.nhan_cua(s) if s is not None else NHAN_KHONG_RO)

    def tu_choi_kenh(self, nhan: str | None) -> str:
        """Câu lỗi (và ghi sự kiện / thuộc tính) cho bên xin kênh phát khi kênh đang có bên khác giữ."""
        tuoi = time.monotonic() - self.started_at if self.active else 0.0
        return self.talk.ghi_tu_choi("song_cong", nhan, "song_cong", self.chu_hien_tai(), tuoi)

    async def async_start(self, nhan: str | None = None) -> None:
        """Mở phiên song công: mic mở liên tục, KHÔNG ngưỡng im lặng tự đóng. ``nhan``: ai mở (NV291)."""
        if self.active:
            raise HomeAssistantError("Phiên đàm thoại song công đang mở.")
        if not self.mic.configured:
            raise HomeAssistantError(
                "Chưa cấu hình mic của loa (mic_host trong tuỳ chọn): chưa mở được phiên "
                "song công.")
        if self.mic.muted:
            raise HomeAssistantError("Mic đang tắt (switch.r1_tat_mic): bật mic rồi thử lại.")
        if not self.playback.configured:
            raise HomeAssistantError(
                "Chưa có kênh phát về loa (APK loa chưa nối về HA, hoặc chưa cấu hình play_port): "
                "chưa mở được phiên song công.")
        # Chiếm chỗ phiên NGAY (đồng bộ): Assist/bộ đàm đang bận → R1SessionBusy.
        self._release = self.talk.claim("song_cong", nhan)
        try:
            vad = self._vad_factory() if self._vad_factory is not None else None
            self._gate = VadGate(self.settings, vad)
            self._aec = self._tao_khu_vong()
            self._ns = self._tao_khu_on()
            self._cong_on = self._tao_cong_on()
            self._vt = self._tao_vong_tre()
            self._gm = self._tao_ghi_mau()
        except BaseException:
            self._aec = None
            self._ns = None
            self._cong_on = None
            self._release()
            self._release = None
            raise
        self.active = True
        self.started_at = time.monotonic()
        self.play_seconds = 0.0
        self.duck_dropped = 0
        self._last_play = 0.0
        self._dat_lai_tre_phat()
        self.ptt = False
        self._phone_noi_den = 0.0
        self._huong_da_bao = self.huong
        self._mic_seen = self.mic.connected
        if hasattr(self.mic, "add_raw_chunk_listener"):
            self._dung_raw = True
            self._unsub_mic = self.mic.add_raw_chunk_listener(self._on_mic_chunk)
        else:
            self._dung_raw = False
            self._unsub_mic = self.mic.add_chunk_listener(self._on_mic_chunk)
        self._unsub_link = self.mic.add_link_listener(self._on_link)
        if hasattr(self.playback, "add_pcm_listener"):
            self._unsub_play = self.playback.add_pcm_listener(self._ghi_nhan_ref)
        self._watchdog = self.hass.async_create_background_task(
            self._canh_gio(), "r1_speaker duplex watchdog")
        self.hass.bus.async_fire(const.EVENT_DUPLEX, {"su_kien": "mo"})
        self._notify()
        _LOGGER.debug("song công: phiên mở (hạn %.0f giây)", self.settings.max_s)

    async def _canh_gio(self) -> None:
        """Chỉ có MỘT hạn: quá thời gian tối đa thì đóng. Không đóng theo im lặng."""
        try:
            await asyncio.sleep(self.settings.max_s)
        except asyncio.CancelledError:
            raise
        if self.active:
            _LOGGER.warning("song công: quá %.0f giây — đóng phiên", self.settings.max_s)
            self.end("het_gio")

    @callback
    def end(self, reason: str) -> None:
        """Đóng phiên sạch (gọi lại không sao). Bơm phát được báo kết thúc; nhạc/phiên của
        ``R1Talk`` được nhả qua chính hàm claim đã giữ."""
        if not self.active:
            return
        self.active = False
        self.luon = False                    # phiên đóng thì «giữ mở» cũng hết
        self.ptt = False
        self._aec = None
        self._ns = None
        self._cong_on = None
        self._dung_raw = False
        self._vt = None
        if self._gm is not None:
            gm = self._gm
            self._gm = None
            self._gm_cuoi = gm.mo_ta()
            if not gm.da_luu:
                self._luu_ghi_mau(gm)
        self.last_end = reason
        if self._watchdog is not None:
            self._watchdog.cancel()
            self._watchdog = None
        if self._unsub_mic is not None:
            self._unsub_mic()
            self._unsub_mic = None
        if self._unsub_link is not None:
            self._unsub_link()
            self._unsub_link = None
        if self._unsub_play is not None:
            self._unsub_play()
            self._unsub_play = None
        if self._hang is not None:
            self._hang.day_ket_thuc()      # bơm phát kết thúc → async_play đóng kênh
            self._hang = None
        if self._release is not None:
            self._release()
            self._release = None
        if self._gate is not None:
            self._gate.reset()
        self.hass.bus.async_fire(const.EVENT_DUPLEX, {"su_kien": "dong", "ly_do": reason})
        self._notify()

    async def async_settle(self) -> None:
        """Chờ bơm phát kết thúc hẳn (test, tắt tích hợp)."""
        if self._play_task is not None:
            await asyncio.gather(self._play_task, return_exceptions=True)

    async def async_close(self) -> None:
        self.end("tat_tich_hop")
        await self.async_settle()

    # ── Mic → điện thoại (qua VAD) ────────────────────────────────────────────

    def _on_link(self) -> None:
        """Luồng mic đứt SAU KHI đã nối trong phiên → đóng phiên sạch, mở lại được."""
        if not self.active:
            return
        if self.mic.muted:
            # Tắt mic giữa phiên: trước đây nhờ HA ngắt kết nối loa nên phiên đóng; nay kết nối được GIỮ (còn mang âm lượng, đèn) nên phải đóng
            # phiên rõ ràng, tiếng không còn tới điện thoại.
            _LOGGER.info("song công: mic bị tắt — đóng phiên")
            self.end("mic_tat")
            return
        if self.mic.connected:
            self._mic_seen = True
            self._notify()
        elif self._mic_seen:
            _LOGGER.warning("song công: luồng mic mất kết nối — đóng phiên")
            self.end("mat_ket_noi")

    def _duck_applies(self, chunk: bytes) -> bool:
        """Cắt vọng (tuỳ chọn, mặc định tắt): HA đang phát xuống loa và khúc mic nhỏ hơn
        ngưỡng → bỏ cả khúc (không cho qua VAD)."""
        if not self.settings.duck:
            return False
        if time.monotonic() - self._last_play >= DUCK_GRACE_S:
            return False
        return level_db(chunk) < self.settings.duck_db

    def _on_mic_chunk(self, chunk: bytes) -> None:
        if not self.active or self._gate is None:
            return
        self._cap_nhat_huong()
        if self._dung_raw and self.settings.mic_gain_db > 0:
            chunk = amplify(chunk, self.settings.mic_gain_db)
        tho = chunk
        if self._aec is not None:
            # LUÔN cho bộ khử vọng thấy MỌI khúc mic, kể cả khúc sắp bị bỏ ở nửa công: nó đếm thời gian theo số mẫu mic nên bỏ khúc là lệch trục
            # thời gian với tiếng tham chiếu (đặt theo đồng hồ) và không dò được độ trễ vòng khi đang nửa công.
            chunk = self._aec.xu_ly(chunk)   # trừ tiếng HA đã phát xuống loa khỏi mic
            bay_gio = time.monotonic()
            if bay_gio - self._diag_luc >= 1.0:   # số đo khử vọng đổi liên tục: không làm mới thì thẻ chỉ thấy số lúc mở phiên
                self._diag_luc = bay_gio
                self._notify()
        sau_aec = chunk
        if self._ns is not None:
            try:
                chunk = self._ns.process(chunk)
            except Exception:  # noqa: BLE001 — khử ồn hỏng thì tắt khử ồn, không đứt luồng
                _LOGGER.exception("R1 duplex: noise suppression failed — disabling")
                self._ns = None
        if self._cong_on is not None:
            try:
                chunk = self._cong_on.xu_ly(chunk, nen_tham_chieu=sau_aec)
            except Exception:  # noqa: BLE001 — cổng ồn hỏng thì tắt cổng ồn, không đứt luồng
                _LOGGER.exception("R1 duplex: adaptive noise gate failed — disabling")
                self._cong_on = None
        if self._gm is not None and self._gm.dang_ghi and self._gm.ghi_mic(tho, chunk):
            self._luu_ghi_mau(self._gm)
        if self.half_duplex and self.phone_floor:
            self.duck_dropped += len(chunk) // VAD_FRAME   # nửa công: điện thoại đang nói thì không gửi mic loa
            return
        if self._duck_applies(chunk):
            self.duck_dropped += len(chunk) // VAD_FRAME
            return
        if self._vt is not None and self._vt.chan(chunk):
            self.duck_dropped += len(chunk) // VAD_FRAME      # vọng trễ còn sót sau bộ khử: bỏ (tính chung vào số khung bỏ)
            return
        for khung in self._gate.feed(chunk):
            self._last_forward = time.monotonic()
            for cb in list(self._audio):
                try:
                    cb(khung)
                except Exception:  # noqa: BLE001 — bên nghe hỏng không được phá phiên
                    _LOGGER.exception("R1 duplex: audio listener failed")

    # ── HA / điện thoại → loa ─────────────────────────────────────────────────

    def set_settings(self, settings: DuplexSettings) -> None:
        """Áp cài đặt mới tại chỗ. Phiên đang mở giữ bộ khử vọng đã dựng; phiên mở SAU dùng cài đặt mới."""
        self.settings = settings

    def _tao_vong_tre(self) -> ChanVongTre | None:
        """Bộ chặn vọng TRỄ của phiên (tuỳ chọn ``duplex_vong_tre``, mặc định bật); cửa sổ/tỉ lệ theo cài đặt. Cửa sổ sai (cao ≤ thấp) = tắt."""
        st = self.settings
        if not st.vong_tre:
            return None
        vt = ChanVongTre(st.vong_tre_thap_ms / 1000.0, st.vong_tre_cao_ms / 1000.0, st.vong_tre_ty_le)
        return vt if vt.bat else None

    def _tao_ghi_mau(self) -> GhiMauVong | None:
        if not getattr(self.settings, "ghi_mau", False):
            return None
        try:
            thu_muc = self.hass.config.path("r1_speaker_samples", f"mau_{time.strftime('%Y%m%d_%H%M%S')}")
        except Exception as err:  # noqa: BLE001 — không tạo được đường dẫn mẫu thì vẫn mở phiên đàm thoại
            _LOGGER.warning("song công: không tạo được thư mục ghi mẫu (%s)", err)
            return None
        return GhiMauVong(thu_muc, toi_da_giay=const.GHI_MAU_TOI_DA_S)

    def _luu_ghi_mau(self, gm: GhiMauVong) -> None:
        gm.dang_ghi = False
        if gm.da_luu or gm.dang_luu:
            return
        gm.dang_luu = True
        self.hass.async_create_background_task(self._chay_luu_ghi_mau(gm), "r1_speaker luu mau vong")

    async def _chay_luu_ghi_mau(self, gm: GhiMauVong) -> None:
        try:
            duong_dan = await self.hass.async_add_executor_job(gm.luu_dong_bo)
            if duong_dan:
                _LOGGER.info("song công: đã lưu mẫu khử vọng (%.1f s) tại %s", gm.giay, duong_dan)
        except Exception as err:  # noqa: BLE001 — lỗi lưu mẫu không được phá phiên hay HA
            _LOGGER.warning("song công: lỗi lưu mẫu khử vọng (%s)", err)
        finally:
            if self._gm is None or self._gm is gm:
                self._gm_cuoi = gm.mo_ta()
            self._notify()

    def _tao_khu_on(self):
        """Khử ồn sau AEC trên đường song công: theo công tắc ``noise_suppress`` của ``self.mic.noise``."""
        noise = getattr(self.mic, "noise", None)
        if not (noise and noise.enabled):
            return None
        if (self.settings.engine == "nang_cao" or noise.engine == "nang_cao") and xu_ly_nang_cao.co_san_khu_on():
            return xu_ly_nang_cao.SpeexMic(noise.strength_db)
        return build_noise(noise)

    def _tao_cong_on(self) -> CongOnThichNghi | None:
        st = self.settings
        if not st.cong_on:
            return None
        return CongOnThichNghi(
            nguong_db=st.cong_on_nguong_db,
            giam_db=st.cong_on_giam_db,
            duoi_ms=st.cong_on_duoi_ms,
        )

    def _tao_khu_vong(self):
        """Bộ khử vọng của phiên: tắt (tuỳ chọn ``duplex_aec``), miền tần số FDAF (``nang_cao``, cần numpy) hoặc NLMS có sẵn."""
        if not (AEC_BAT and self.settings.aec):
            return None
        if self.settings.engine == "nang_cao" and xu_ly_nang_cao.co_san_khu_vong():
            return KhuVongFdaf(tre_ban_dau_ms=AEC_TRE_BAN_DAU_MS)
        return KhuVong(do_tre_mau=int(AEC_DO_TRE_MS * 16))

    def _ghi_nhan_ref(self, pcm: bytes) -> None:
        """Cấp tham chiếu đúng thời điểm khúc PCM thực sự gửi xuống loa."""
        if not self.active or not pcm:
            return
        self._last_play = time.monotonic()
        if self._aec is not None:
            self._aec.day_ref(pcm)           # tham chiếu cho khử vọng
        if self._gm is not None and self._gm.dang_ghi:
            self._gm.ghi_ref(pcm)            # mẫu tham chiếu cho chẩn đoán khử vọng
        if self._vt is not None:
            self._vt.note_far(pcm)           # lịch sử mức loa cho bộ chặn vọng trễ

    def feed_playback(self, pcm: bytes, *, vox: bool = True) -> None:
        """Bơm một khúc PCM16 16 kHz mono xuống loa. Phát LIÊN TỤC: khúc vào hàng là bơm
        phát ghi ngay, không chờ, không cổng thoại, không giữ mic.

        ``vox=False``: tiếng KHÔNG phải của điện thoại (phòng đàm thoại nhiều loa đã trộn và lọc riêng từng nguồn): bỏ cổng VOX và không đụng tới
        «quyền nói» của điện thoại; khử vọng (tham chiếu tiếng đã phát) vẫn áp dụng."""
        if not self.active:
            raise HomeAssistantError("Chưa mở phiên song công.")
        # VOX: «bật mic luôn» trên điện thoại gửi tiếng LIÊN TỤC, kể cả im lặng. Chỉ khúc có tiếng (hoặc đang giữ nút)
        # mới xuống loa và mới giữ quyền nói; im lặng thì bỏ (không xì xào ra loa, không chặn mic loa).
        bay_gio = time.monotonic()
        if not vox:
            pass
        elif self.ptt or level_db(pcm) >= PHONE_VOX_DB:
            self._phone_noi_den = bay_gio + self._hang_s()
            self._cap_nhat_huong()
        elif bay_gio >= self._phone_noi_den:
            return
        if self._hang is None or self._play_task is None or self._play_task.done():
            self._hang = HangDoiPhatMs(
                max_ms=const.DUPLEX_PLAY_QUEUE_MAX_MS,
                byte_moi_giay=const.PLAY_RATE * 2,
                max_khuc=const.DUPLEX_PLAY_QUEUE_MAX_ITEMS,
            )
            self._play_task = self.hass.async_create_background_task(
                self._phat(), "r1_speaker duplex play")
        bay_gio = time.monotonic()
        self._last_play = bay_gio
        bo_truoc_khuc = self._hang.da_bo_khuc
        bo_truoc_byte = self._hang.da_bo_byte
        da_bo, hang_ms = self._hang.day(pcm, bay_gio)
        self._tre_bo_khuc += self._hang.da_bo_khuc - bo_truoc_khuc
        self._tre_bo_byte += self._hang.da_bo_byte - bo_truoc_byte
        self._tre_hang_ms = hang_ms
        if hang_ms > self._tre_hang_max_ms:
            self._tre_hang_max_ms = hang_ms
        if da_bo and _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "song công: hàng đợi phát tràn (>%d ms) — bỏ khúc cũ nhất (hàng=%.1f ms, tổng bỏ=%d)",
                const.DUPLEX_PLAY_QUEUE_MAX_MS,
                hang_ms,
                self._tre_bo_khuc,
            )

    def _ghi_nhan_tre_phat(
        self,
        t_vao: float,
        t_bat_dau_ghi: float,
        t_ghi_xong: float,
        so_byte: int,
        hang_con_ms: float,
        bo_khuc: int,
        bo_byte: int,
    ) -> None:
        t0 = self.started_at if self.started_at is not None else t_vao
        t_den_s = max(0.0, t_vao - t0)
        t_gui_s = max(0.0, t_ghi_xong - t0)
        cho_hang_ms = max(0.0, (t_bat_dau_ghi - t_vao) * 1000.0)
        ghi_r1_ms = max(0.0, (t_ghi_xong - t_bat_dau_ghi) * 1000.0)
        tong_ms = max(0.0, (t_ghi_xong - t_vao) * 1000.0)
        khuc_ms = so_byte * 1000.0 / (const.PLAY_RATE * 2)
        self._tre_phat_hien_ms = tong_ms
        self._tre_phat_tb_ms = (
            tong_ms if self._tre_phat_tb_ms is None else (0.8 * self._tre_phat_tb_ms + 0.2 * tong_ms)
        )
        if tong_ms > self._tre_phat_max_ms:
            self._tre_phat_max_ms = tong_ms
        self._tre_cho_hang_ms = cho_hang_ms
        self._tre_ghi_r1_ms = ghi_r1_ms
        self._tre_hang_ms = hang_con_ms
        self._tre_khuc_ms = khuc_ms
        self._tre_so_khuc += 1
        self._tre_bo_khuc = max(self._tre_bo_khuc, bo_khuc)
        self._tre_bo_byte = max(self._tre_bo_byte, bo_byte)
        self._tre_luc_den_s = t_den_s
        self._tre_luc_ghi_s = t_gui_s
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "song công trễ phát: đến=+%.3fs gửi=+%.3fs chờ=%.1fms ghi=%.1fms "
                "tổng=%.1fms hàng=%.1fms khúc=%dB bỏ=%d",
                t_den_s,
                t_gui_s,
                cho_hang_ms,
                ghi_r1_ms,
                tong_ms,
                hang_con_ms,
                so_byte,
                self._tre_bo_khuc,
            )
        if self._gm is not None and self._gm.dang_ghi and hasattr(self._gm, "ghi_tre_phat"):
            self._gm.ghi_tre_phat(
                t_den_s=t_den_s,
                t_gui_s=t_gui_s,
                cho_hang_ms=cho_hang_ms,
                ghi_r1_ms=ghi_r1_ms,
                tre_phat_ms=tong_ms,
                hang_ms=hang_con_ms,
                so_byte=so_byte,
                bo_khuc=self._tre_bo_khuc,
            )
        if t_ghi_xong - self._tre_notify_luc >= 1.0 or self._tre_so_khuc == 1:
            self._tre_notify_luc = t_ghi_xong
            self._notify()

    async def _nguon(self, hang: HangDoiPhatMs) -> AsyncIterator[bytes]:
        while (muc := await hang.lay()) is not None:
            khuc, t_vao = muc
            t_bat_dau_ghi = time.monotonic()
            hang_con_ms = hang.do_sau_ms
            self._last_play = t_bat_dau_ghi
            if self._unsub_play is None:
                self._ghi_nhan_ref(khuc)
            yield khuc
            t_ghi_xong = time.monotonic()
            self._ghi_nhan_tre_phat(
                t_vao, t_bat_dau_ghi, t_ghi_xong, len(khuc),
                hang_con_ms, self._tre_bo_khuc, self._tre_bo_byte,
            )

    async def _phat(self) -> None:
        hang = self._hang
        if hang is None:
            return
        try:
            self.play_seconds += await self.playback.async_play(self._nguon(hang))
        except R1PlayError as exc:
            _LOGGER.warning("song công: kênh phát về loa lỗi (%s) — đóng phiên", exc)
            self.end("mat_ket_noi_phat")
        except Exception:  # noqa: BLE001 — một lượt phát hỏng không được sập HA
            _LOGGER.exception("song công: lỗi không ngờ ở kênh phát")
            self.end("loi_phat")
        finally:
            if self._hang is hang:
                self._hang = None
            if self._play_task is asyncio.current_task():
                self._play_task = None
            self._notify()


class DuplexView(HomeAssistantView):
    """Điện thoại/HA POST PCM16 16 kHz thô vào đây trong phiên song công (khoá riêng từng
    loa trong URL, như ``IntercomView``). Chưa mở phiên thì POST tự mở; POST đóng thì
    phiên đóng. Khúc vào được phát xuống loa NGAY, đồng thời mic vẫn chảy ngược lên."""

    url = "/api/r1_speaker/duplex/{entry_id}"
    name = "api:r1_speaker:duplex"
    requires_auth = False

    async def post(self, request: web.Request, entry_id: str) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        found = xac_thuc(hass, entry_id, request.query.get("k", ""))
        if found is None:
            return tu_choi_401()
        _entry, coordinator = found
        duplex: R1Duplex = coordinator.duplex
        if duplex.downlink_busy:
            return web.Response(status=409, text=duplex.tu_choi_kenh(lam_sach_nhan(request.query.get("nhan"))))
        try:
            if not duplex.active:
                await duplex.async_start(lam_sach_nhan(request.query.get("nhan")))
        except (R1SessionBusy, HomeAssistantError) as exc:
            return web.Response(status=409, text=str(exc))
        duplex.downlink_busy = True
        duplex.downlink_nhan = lam_sach_nhan(request.query.get("nhan"))
        ly_do = "nguoi_dung_ket_thuc"
        _LOGGER.debug("duplex %s: open", _entry.title)
        try:
            du = b""
            while khuc := await request.content.readany():
                du += khuc
                chan = len(du) // 2 * 2
                if chan:
                    duplex.feed_playback(du[:chan], vox=False)
                    du = du[chan:]
        except ConnectionResetError:
            ly_do = "mat_ket_noi"
        finally:
            duplex.downlink_busy = False
            duplex.downlink_nhan = None
            duplex.end(ly_do)
            await duplex.async_settle()
            _LOGGER.debug("duplex %s: closed, %.1f s played", _entry.title,
                          duplex.play_seconds)
        return web.json_response({"seconds": round(duplex.play_seconds, 1)})
