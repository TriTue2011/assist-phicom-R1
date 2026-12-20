"""Đầu NHẬN luồng mic của loa R1 (NV244): HA lắng nghe, APK trên loa là máy khách.

Đảo chiều so với ``mic.py`` (ở đó HA nối TỚI loa): APK NV243 chỉ làm client — loa kết nối
ra HA, không mở cổng nghe trong LAN. Lớp này mở một cổng TCP (``asyncio.start_server``,
0.0.0.0), chỉ nhận đúng IP loa đã cấu hình (``mic_host``) và đúng khoá (options
``mic_listen_key``, không mã cứng, không ghi vào log).

Giao thức (khớp APK NV243 — MỌI khung đều đóng khung thống nhất):

* khung = 4 byte độ dài big-endian + payload;
* khung đầu: payload JSON ``{"type": "hello", "version": 1, "key": "..."}``;
* khung giữa: payload PCM16 LE mono 16 kHz thô → đưa vào ĐÚNG chuỗi listener của
  ``R1Mic`` (``feed_inbound`` → ``add_chunk_listener``), không tạo đường mic thứ hai,
  để ``MicView`` và đàm thoại dùng chung;
* khung cuối: payload JSON ``{"type": "end"}``.

Một luồng nhận tại một thời điểm, và luồng MỚI ĐÃ XÁC THỰC (hello đúng khoá) từ IP loa THAY luồng cũ: loa chỉ có một APK nên hai kết nối cùng
lúc thì cái cũ đã chết nửa chừng (loa khởi động lại / mất WiFi mà HA chưa nhận FIN; đọc khung không có hạn chờ nên nó treo tới khi TCP bỏ). Trước
đây luồng mới bị từ chối trong lúc đó và HA không còn đầu nhận mic thật: phát về loa lỗi «loa chưa nối vào đầu nhận mic» (đo trên máy thật
10/11/2026). Kết nối chưa xác thực (sai khoá/IP lạ) KHÔNG bao giờ đá được luồng đang chạy. Mất kết nối giữa chừng chỉ đóng phiên đó, máy chủ vẫn
nghe tiếp cho lần nối lại. Lỗi ở đây
KHÔNG bao giờ làm sập HA: ``start`` nuốt lỗi bind và chỉ log.
"""

from __future__ import annotations

import asyncio
import time
import contextlib
import hmac
import json
import logging
import socket
from collections.abc import Callable
from typing import Any

from .const import MUSIC_LIGHT_RANGE
from .mic import R1Mic

_LOGGER = logging.getLogger(__name__)

#: Thời gian tối đa chờ một khúc PCM / khung điều khiển xuống APK được ghi xong.
WRITE_TIMEOUT_S = 2.0

#: Chờ khung hello tối đa ngần này giây kể từ lúc nối.
HELLO_TIMEOUT = 10.0
#: Trần một khung: PCM của APK là khúc ngắn; trần này chỉ để chặn khung lỗi/phá đệm.
MAX_FRAME = 1 << 20

#: Trạng thái đầu nhận (sensor + thuộc tính): tắt (không nghe) / nghe (đang chờ loa) /
#: nhan (đang nhận tiếng từ loa).
SERVER_TAT, SERVER_NGHE, SERVER_NHAN = "tat", "nghe", "nhan"


def _khung(payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "big") + payload


def _bat_tcp_nodelay(writer: asyncio.StreamWriter) -> bool:
    """Tắt thuật toán Nagle (bật TCP_NODELAY) để khung PCM nhỏ đi xuống loa ngay."""
    sock = writer.get_extra_info("socket")
    if sock is None:
        return False
    with contextlib.suppress(OSError, AttributeError):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return True
    return False


def _la_khung_json(payload: bytes) -> dict | None:
    """Payload là khung điều khiển JSON (hello/end) thì trả dict, không thì None (PCM)."""
    if not payload.startswith(b"{"):
        return None
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


#: Máy chủ đang giữ cổng, theo số cổng. Mục cấu hình bị xoá lúc đang «chưa nạp» thì HA không gọi dỡ tải, máy chủ cũ
#: (khoá cũ) vẫn giữ cổng và chặn mục thêm lại («address in use»): máy chủ mới đòi cổng thì máy chủ cũ phải nhả.
_DANG_GIU: dict[int, "R1MicServer"] = {}


class R1MicServer:
    """Máy chủ TCP nhận luồng mic từ APK loa. Vòng đời: ``start()`` khi setup tích hợp,
    ``async_close()`` khi unload."""

    def __init__(self, mic: R1Mic, port: int, key: str, speaker_ip: str) -> None:
        self._mic = mic
        self.port = int(port)
        self._key = key or ""
        self._speaker_ip = (speaker_ip or "").strip()
        self._server: asyncio.Server | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._on_state: list[Callable[[], None]] = []
        #: Âm lượng NHẠC của loa (APK báo): ``(mức, tối đa)``; None = chưa biết / loa chưa nối / APK cũ không báo.
        self.am_luong: tuple[int, int] | None = None
        #: APK báo lấy được dịch vụ đèn của firmware (msgcenter): None = chưa biết / loa chưa nối.
        self.den_san_sang: bool | None = None
        #: APK báo phiên bản và các khả năng (``apk``): rỗng = chưa biết / loa chưa nối / APK cũ không báo.
        self.apk_ver: str | None = None
        self.apk_kha_nang: frozenset[str] = frozenset()
        #: Bluetooth của loa do APK báo (``bluetooth_trang_thai``); None = chưa biết.
        self.bluetooth: bool | None = None
        #: Thông tin hệ thống APK báo định kỳ (văn bản chia khối «---tên», cùng định dạng ``he_thong.phan_tich`` đọc) và lúc nhận.
        self.he_thong_txt: str | None = None
        self.he_thong_luc: float | None = None
        #: Chẩn đoán đường phím do APK ≥ 1.4 báo: dịch vụ trợ năng đã nối chưa, bao nhiêu phím tới dịch vụ, bao nhiêu đã báo HA, bao nhiêu mất.
        self.phim_cd: dict | None = None
        #: Phiên bản các gói ứng dụng trên loa do APK ≥ 1.4 báo (PackageManager, KHÔNG cần ADB): {tên gói: versionName}. Thực thể «Cập nhật» dùng khi ADB đóng.
        self.ung_dung: dict[str, str] = {}
        self._nghe_phim_tho: list[Callable[[int, bool], None]] = []    # (mã phím, nhấn=True / nhả=False) qua dịch vụ trợ năng
        #: Gọi (dạng tác vụ) ngay sau khi APK xác thực xong: gửi cấu hình phím cho APK.
        self.khi_ket_noi: Callable[[], Any] | None = None
        #: Gọi mỗi khi APK xác thực thành công (hello đúng khoá): dùng để đóng «cửa ghép khoá».
        self.khi_xac_thuc: Callable[[], None] | None = None
        #: Gọi khi loa (đúng IP) gửi hello nhưng SAI khoá: APK đã mất khoá, cần được ghép lại.
        self.khi_sai_khoa: Callable[[], None] | None = None

    @property
    def khoa(self) -> str:
        return self._key

    def dat_khoa(self, key: str) -> None:
        """Đổi khoá đang kiểm hello NGAY, không đóng cổng: phiên đang nối giữ nguyên, kết nối sau phải chào khoá mới."""
        self._key = key or ""

    # ── Trạng thái ────────────────────────────────────────────────────────────

    @property
    def listening(self) -> bool:
        return self._server is not None

    @property
    def receiving(self) -> bool:
        """Đang có một phiên loa đã chào đúng khoá và đang gửi tiếng."""
        return self._writer is not None

    @property
    def state(self) -> str:
        if self._writer is not None:
            return SERVER_NHAN
        return SERVER_NGHE if self._server is not None else SERVER_TAT

    # ── Vòng đời ──────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Mở cổng nghe. Thiếu khoá / thiếu IP loa / bind lỗi → KHÔNG nghe, chỉ log
        (không ném ra ngoài: HA vẫn phải lên)."""
        if self._server is not None:
            return
        if not self._key:
            _LOGGER.warning("R1 mic server: chưa đặt khoá (mic_listen_key) — không mở cổng nghe")
            return
        if not self._speaker_ip:
            _LOGGER.warning("R1 mic server: chưa có IP loa (mic_host) — không mở cổng nghe")
            return
        if self.port < 0:
            _LOGGER.warning("R1 mic server: cổng nghe %s không hợp lệ — không mở", self.port)
            return
        cu = _DANG_GIU.get(self.port)
        if cu is not None and cu is not self:
            _LOGGER.warning("R1 mic server: cổng %s còn do máy chủ của mục cũ giữ — đóng nó trước", self.port)
            await cu.async_close()
        try:
            self._server = await asyncio.start_server(self._handle, "0.0.0.0", self.port)
            self.port = self._server.sockets[0].getsockname()[1]
            _DANG_GIU[self.port] = self
        except OSError as exc:
            _LOGGER.error("R1 mic server: mở cổng %s thất bại: %s", self.port, exc)
            self._server = None
            return
        self._mic.set_inbound_closer(self._ngat_phien)
        self._mic.note_listening(True)
        _LOGGER.info("R1 mic server: đang nghe cổng %s, chỉ nhận từ %s",
                     self.port, self._speaker_ip)

    def _ngat_phien(self) -> None:
        """Tắt mic: đóng ngay kết nối loa đang nhận (vòng đọc thấy EOF và dọn trạng thái)."""
        if self._writer is not None:
            self._writer.close()

    def add_state_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        """Báo mỗi khi loa nối vào / đứt khỏi đầu nhận (thực thể phụ thuộc kết nối cập nhật theo)."""
        self._on_state.append(cb)
        return lambda: self._on_state.remove(cb)

    def add_phim_tho_listener(self, cb: Callable[[int, bool], None]) -> Callable[[], None]:
        self._nghe_phim_tho.append(cb)
        return lambda: self._nghe_phim_tho.remove(cb)

    @staticmethod
    def _goi(nguoi_nghe: list, *args) -> None:
        for cb in list(nguoi_nghe):
            try:
                cb(*args)
            except Exception:  # noqa: BLE001 — người nghe hỏng không được giết vòng đọc
                _LOGGER.exception("R1 mic server: listener failed")

    def _xu_ly_khung_apk(self, loai: str, ctrl: dict) -> bool:
        """Khung APK báo lên (phiên bản, hệ thống, Bluetooth, phím). Kiểm kiểu từng trường: khung hỏng bị bỏ, không làm
        đứt kết nối. True = đã xử lý (kể cả khi bị bỏ vì sai dạng)."""
        if loai == "apk":
            ver, kn = ctrl.get("ver"), ctrl.get("kha_nang")
            if isinstance(ver, str) and len(ver) <= 20 and isinstance(kn, list) and len(kn) <= 32 \
                    and all(isinstance(x, str) and len(x) <= 32 for x in kn):
                moi = frozenset(kn)
                if (ver, moi) != (self.apk_ver, self.apk_kha_nang):
                    self.apk_ver, self.apk_kha_nang = ver, moi
                    self._notify_state()
            return True
        if loai == "he_thong":
            txt = ctrl.get("txt")
            if isinstance(txt, str) and len(txt) <= 8192:
                self.he_thong_txt, self.he_thong_luc = txt, time.monotonic()
                self._notify_state()
            return True
        if loai == "bluetooth_trang_thai":
            if isinstance(ctrl.get("bat"), bool) and ctrl["bat"] != self.bluetooth:
                self.bluetooth = ctrl["bat"]
                self._notify_state()
            return True
        if loai == "ung_dung":
            goi = ctrl.get("goi")
            if isinstance(goi, dict) and len(goi) <= 8 and all(isinstance(k, str) and 0 < len(k) <= 80 and isinstance(v, str) and 0 < len(v) <= 40
                                                              for k, v in goi.items()):
                if goi != self.ung_dung:
                    self.ung_dung = dict(goi)
                    self._notify_state()
            return True
        if loai == "phim_cd":
            noi, nhan, bao, mat = ctrl.get("noi"), ctrl.get("nhan"), ctrl.get("bao"), ctrl.get("mat")
            if (isinstance(noi, bool) and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 10**9 for x in (nhan, bao, mat))):
                moi = {"dich_vu_noi": noi, "nhan": nhan, "bao_ha": bao, "mat": mat}
                if moi != self.phim_cd:
                    self.phim_cd = moi
                    self._notify_state()
            return True
        if loai == "phim":
            ma, xuong = ctrl.get("ma"), ctrl.get("xuong")
            if isinstance(ma, int) and not isinstance(ma, bool) and 1 <= ma <= 999 and isinstance(xuong, bool):
                self._goi(self._nghe_phim_tho, ma, xuong)
            return True
        return False

    def _notify_state(self) -> None:
        for cb in list(self._on_state):
            try:
                cb()
            except Exception:  # noqa: BLE001 — người nghe hỏng không được giết vòng đọc
                _LOGGER.exception("R1 mic server: state listener failed")

    async def _gui_khung(self, payload: bytes) -> None:
        writer = self._writer
        if writer is None:
            raise ConnectionError("loa chưa nối vào đầu nhận mic")
        writer.write(_khung(payload))
        await asyncio.wait_for(writer.drain(), WRITE_TIMEOUT_S)

    async def send_pcm(self, pcm: bytes) -> None:
        """Gửi một khúc PCM16 16 kHz mono xuống APK loa (cùng kết nối đang nhận mic)."""
        await self._gui_khung(pcm)

    async def gui_am_luong(self, muc: int) -> None:
        """Đặt âm lượng NHẠC của loa (0–``VOL_MAX``) qua APK (``AudioManager.setStreamVolume``). Hợp đồng khung với
        ``LenhDieuKhien.java``. APK trả lại ``am_luong_trang_thai`` với mức thật."""
        from .const import VOL_MAX, VOL_MIN
        if isinstance(muc, bool) or not isinstance(muc, int) or not VOL_MIN <= muc <= VOL_MAX:
            raise ValueError(f"âm lượng ngoài {VOL_MIN}–{VOL_MAX}: {muc!r}")
        await self._gui_khung(json.dumps({"type": "am_luong", "muc": muc}, separators=(",", ":")).encode())

    async def gui_hieu_ung(self, ma: int) -> None:
        """Hiệu ứng đèn CÓ SẴN của firmware (ID trong ``den_firmware.ID_HOP_LE``). Hợp đồng khung với ``LenhDieuKhien.java``."""
        from .den_firmware import ID_HOP_LE
        if isinstance(ma, bool) or not isinstance(ma, int) or ma not in ID_HOP_LE:
            raise ValueError(f"hiệu ứng đèn ngoài danh sách cho phép: {ma!r}")
        await self._gui_khung(json.dumps({"type": "den_hieu_ung", "id": ma}, separators=(",", ":")).encode())

    async def hoi_den(self) -> None:
        """Hỏi APK có lấy được dịch vụ đèn của firmware không; APK trả ``den_trang_thai``."""
        await self._gui_khung(b'{"type":"den_hoi"}')

    async def _chay_khi_ket_noi(self) -> None:
        try:
            kq = self.khi_ket_noi()
            if asyncio.iscoroutine(kq):
                await kq
        except Exception as exc:  # noqa: BLE001 — hỏng ở bước phụ không được làm đứt kết nối
            _LOGGER.warning("R1 mic server: lỗi sau khi nối: %s", type(exc).__name__)

    async def gui_bluetooth(self, bat: bool) -> None:
        """Bật/tắt Bluetooth của loa qua API Android chuẩn trong APK (``BluetoothAdapter.enable/disable``); APK báo lại trạng thái thật."""
        if not isinstance(bat, bool):
            raise ValueError(f"bat phải là bool: {bat!r}")
        await self._gui_khung(json.dumps({"type": "bluetooth", "bat": bat}, separators=(",", ":")).encode())

    async def gui_phim_cau_hinh(self, ma: list[int], do_tat_ca: bool = False) -> None:
        """Báo APK các mã phím do HA xử lý (APK không xử lý tại chỗ mà báo ``phim``) và bật/tắt chế độ dò (báo mọi phím, không nuốt)."""
        if (not isinstance(ma, (list, tuple)) or len(ma) > 16 or not isinstance(do_tat_ca, bool)
                or any(isinstance(m, bool) or not isinstance(m, int) or not 1 <= m <= 999 for m in ma)):
            raise ValueError(f"cấu hình phím không hợp lệ: {ma!r}, {do_tat_ca!r}")
        await self._gui_khung(json.dumps({"type": "phim_cau_hinh", "ma": list(ma), "do": do_tat_ca}, separators=(",", ":")).encode())

    async def hoi_he_thong(self) -> None:
        """Bảo APK báo thông tin hệ thống ngay (ngoài chu kỳ 60 giây)."""
        await self._gui_khung(b'{"type":"he_thong_hoi"}')

    async def hoi_am_luong(self) -> None:
        """Hỏi APK mức âm lượng hiện tại; APK trả ``am_luong_trang_thai``."""
        await self._gui_khung(b'{"type":"am_hoi"}')

    async def set_music_light(self, ma: int, gia_tri: int) -> None:
        """Đặt đèn theo nhạc của firmware qua APK loa (mã/giá trị xem ``const.MUSIC_LIGHT_*``).
        APK chỉ nhận đúng định dạng khung này và kiểm khoảng giá trị lần nữa."""
        khoang = MUSIC_LIGHT_RANGE.get(ma)
        if khoang is None or isinstance(gia_tri, bool) or not khoang[0] <= gia_tri <= khoang[1]:
            raise ValueError(f"đèn nhạc: mã {ma} / giá trị {gia_tri} ngoài khoảng cho phép")
        # Thứ tự khoá và dạng tách gọn là hợp đồng với LenhDieuKhien.java (đọc bằng mẫu chặt).
        await self._gui_khung(json.dumps(
            {"type": "den_nhac", "ma": ma, "gia_tri": gia_tri}, separators=(",", ":")).encode())

    async def async_close(self) -> None:
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
        if self._server is not None:
            server, self._server = self._server, None
            if _DANG_GIU.get(self.port) is self:
                del _DANG_GIU[self.port]
            server.close()
            # Python ≥ 3.12: wait_closed chờ MỌI kết nối kết thúc; kết nối treo không được giữ cổng mãi.
            if hasattr(server, "close_clients"):
                server.close_clients()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(server.wait_closed(), 3)
        self._mic.set_inbound_closer(None)
        self._mic.note_listening(False)
        self._mic.note_inbound(False)
        self._notify_state()

    # ── Một kết nối ───────────────────────────────────────────────────────────

    async def _handle(self, reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        ip = peer[0] if peer else ""
        try:
            if ip != self._speaker_ip:
                _LOGGER.warning("R1 mic server: từ chối kết nối từ IP lạ %s (chỉ nhận %s)",
                                ip, self._speaker_ip)
                return
            hello = await asyncio.wait_for(self._read_frame(reader), HELLO_TIMEOUT)
            data = _la_khung_json(hello) if hello is not None else None
            if (data is None or data.get("type") != "hello" or data.get("version") != 1
                    or not hmac.compare_digest(str(data.get("key") or ""), self._key)):
                # KHÔNG log khoá (kể cả khoá sai bên kia gửi).
                _LOGGER.warning("R1 mic server: khung hello sai (khoá/phiên bản) từ %s — đóng",
                                ip)
                if (data is not None and data.get("type") == "hello" and data.get("version") == 1
                        and self.khi_sai_khoa is not None):
                    self.khi_sai_khoa()
                return
            _bat_tcp_nodelay(writer)
            cu, self._writer = self._writer, writer
            if cu is not None:
                _LOGGER.warning("R1 mic server: loa %s nối lại khi còn luồng cũ — thay luồng cũ (nó đã chết nửa chừng)", ip)
                cu.close()                          # luồng cũ kết thúc ở vòng đọc của nó; không đụng trạng thái của luồng mới (xem finally)
            self.am_luong = None
            self.den_san_sang = None
            self.apk_ver, self.apk_kha_nang = None, frozenset()
            self.bluetooth = None
            self.he_thong_txt = self.he_thong_luc = None
            if self.khi_xac_thuc is not None:
                self.khi_xac_thuc()
            if self.khi_ket_noi is not None:
                try:
                    asyncio.get_running_loop().create_task(self._chay_khi_ket_noi())
                except RuntimeError:
                    pass
            self._mic.note_inbound(True)
            self._notify_state()
            _LOGGER.debug("R1 mic server: loa %s đã nối, bắt đầu nhận tiếng", ip)
            try:
                du = b""                            # byte lẻ cuối khung, dồn sang khung sau
                while True:
                    payload = await self._read_frame(reader)
                    if payload is None:
                        break                       # mất kết nối giữa chừng
                    ctrl = _la_khung_json(payload)
                    if ctrl is not None:            # khung điều khiển: KHÔNG bao giờ coi là tiếng
                        loai = ctrl.get("type")
                        if loai == "end":
                            break                   # loa báo kết thúc phiên
                        if self._xu_ly_khung_apk(loai, ctrl):
                            continue
                        if loai == "den_trang_thai":
                            # Chỉ coi là sẵn sàng khi APK báo ĐÈN FIRMWARE (APK cũ không báo che_do thì gửi lệnh vào hư không).
                            moi = ctrl.get("san_sang") is True and ctrl.get("che_do") == "firmware"
                            if moi != self.den_san_sang:
                                self.den_san_sang = moi
                                self._notify_state()
                            continue
                        if loai == "am_luong_trang_thai":
                            muc, toi_da = ctrl.get("muc"), ctrl.get("toi_da")
                            if (isinstance(muc, int) and isinstance(toi_da, int) and not isinstance(muc, bool)
                                    and not isinstance(toi_da, bool) and 0 < toi_da <= 100 and 0 <= muc <= toi_da):
                                if (muc, toi_da) != self.am_luong:
                                    self.am_luong = (muc, toi_da)
                                    self._notify_state()
                            continue
                        continue                    # khung điều khiển khác: bỏ qua
                    # PCM16 phải đủ cặp byte: khung rỗng bỏ qua, byte lẻ chuyển sang khung sau
                    # để mẫu không bị lệch một byte về sau.
                    payload = du + payload
                    chan = len(payload) // 2 * 2
                    du = payload[chan:]
                    if chan:
                        self._mic.feed_inbound(payload[:chan])
            finally:
                if self._writer is writer:              # luồng cũ bị thay thì KHÔNG xoá trạng thái của luồng mới
                    self._writer = None
                    self.am_luong = None
                    self.den_san_sang = None
                    self.apk_ver, self.apk_kha_nang = None, frozenset()
                    self.bluetooth = None
                    self.he_thong_txt = self.he_thong_luc = None
                    self._mic.note_inbound(False)
                    self._notify_state()
                _LOGGER.debug("R1 mic server: phiên từ %s đã đóng", ip)
        except (TimeoutError, asyncio.IncompleteReadError):
            _LOGGER.debug("R1 mic server: kết nối từ %s đứt/chậm khung", ip)
        except (ConnectionError, OSError) as exc:
            _LOGGER.debug("R1 mic server: lỗi kết nối từ %s: %s", ip, exc)
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()

    @staticmethod
    async def _read_frame(reader: asyncio.StreamReader) -> bytes | None:
        """Đọc một khung 4-byte BE + payload; EOF/giữa khung → None."""
        try:
            header = await reader.readexactly(4)
            size = int.from_bytes(header, "big")
            if size > MAX_FRAME:
                _LOGGER.warning("R1 mic server: khung quá lớn (%s byte) — đóng", size)
                return None
            return await reader.readexactly(size)
        except asyncio.IncompleteReadError:
            return None
