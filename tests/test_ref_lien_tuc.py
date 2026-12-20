"""Kiểm thử đường tham chiếu (ref) liên tục, listener phát, VOX/khúc lẻ byte,
bộ dò trễ FDAF và căn trục thời gian GhiMauVong.

Chạy được cả dưới ``pytest`` lẫn độc lập bằng Python không có ``homeassistant``:
``/opt/claude-c2a/agy-dieu-phoi/py313/bin/python3 tests/test_ref_lien_tuc.py``
"""

from __future__ import annotations

import asyncio
import inspect
import math
import sys
import time
import types
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _cai_stub_neu_thieu() -> None:
    """Chỉ nạp stub nhẹ khi thiếu gói thật (homeassistant / aiohttp / voluptuous)
    để không ảnh hưởng khi chạy dưới pytest có Home Assistant thật."""
    thieu_ha = False
    try:
        import homeassistant.components.http  # noqa: F401
        import homeassistant.config_entries  # noqa: F401
        import homeassistant.core  # noqa: F401
        import homeassistant.exceptions  # noqa: F401
        import homeassistant.helpers.aiohttp_client  # noqa: F401
        import homeassistant.helpers.event  # noqa: F401
        import homeassistant.util.dt  # noqa: F401
    except ImportError:
        thieu_ha = True

    def _tao_mod(ten: str, is_pkg: bool = False) -> types.ModuleType:
        if ten in sys.modules:
            return sys.modules[ten]
        mod = types.ModuleType(ten)
        if is_pkg:
            mod.__path__ = []
        sys.modules[ten] = mod
        return mod

    if thieu_ha:
        ha = _tao_mod("homeassistant", is_pkg=True)
        comps = _tao_mod("homeassistant.components", is_pkg=True)
        pn = _tao_mod("homeassistant.components.persistent_notification")
        pn.async_create = lambda *a, **kw: None
        pn.async_dismiss = lambda *a, **kw: None
        comps.persistent_notification = pn
        ha.components = comps

        http = _tao_mod("homeassistant.components.http")
        http.HomeAssistantView = type("HomeAssistantView", (), {})
        http.KEY_HASS_USER = "hass_user"

        ce = _tao_mod("homeassistant.config_entries")
        ce.ConfigEntry = type("ConfigEntry", (), {})

        core = _tao_mod("homeassistant.core")
        core.HomeAssistant = type("HomeAssistant", (), {})
        core.callback = lambda fn: fn

        exc = _tao_mod("homeassistant.exceptions")
        exc.HomeAssistantError = type("HomeAssistantError", (Exception,), {})

        helpers = _tao_mod("homeassistant.helpers", is_pkg=True)
        aio_cli = _tao_mod("homeassistant.helpers.aiohttp_client")
        aio_cli.async_get_clientsession = lambda *a, **kw: None
        evt = _tao_mod("homeassistant.helpers.event")
        evt.async_call_later = lambda *a, **kw: (lambda: None)
        helpers.aiohttp_client = aio_cli
        helpers.event = evt

        util = _tao_mod("homeassistant.util", is_pkg=True)
        from datetime import datetime, timezone
        dt_mod = _tao_mod("homeassistant.util.dt")
        dt_mod.utcnow = lambda: datetime.now(timezone.utc)
        util.dt = dt_mod

        # Tránh thực thi custom_components/r1_speaker/__init__.py (nạp cả voluptuous/media_player/...).
        if "custom_components" not in sys.modules:
            cc = _tao_mod("custom_components", is_pkg=True)
            cc.__path__ = [str(_ROOT / "custom_components")]
        if "custom_components.r1_speaker" not in sys.modules:
            pkg = _tao_mod("custom_components.r1_speaker", is_pkg=True)
            pkg.__path__ = [str(_ROOT / "custom_components" / "r1_speaker")]

    try:
        import aiohttp.web  # noqa: F401
    except ImportError:
        aiohttp_mod = _tao_mod("aiohttp", is_pkg=True)
        web_mod = _tao_mod("aiohttp.web")

        class _FakeResponse:
            def __init__(self, *, status: int = 200, text: str = "") -> None:
                self.status = status
                self.text = text

        class _FakeJsonResponse(_FakeResponse):
            def __init__(self, data: Any, *, status: int = 200) -> None:
                super().__init__(status=status, text="")
                self.data = data

        web_mod.Request = type("Request", (), {})
        web_mod.Response = _FakeResponse
        web_mod.json_response = lambda data, status=200: _FakeJsonResponse(data, status=status)
        aiohttp_mod.web = web_mod


_cai_stub_neu_thieu()

from aiohttp import web  # noqa: E402

from custom_components.r1_speaker import const  # noqa: E402
from custom_components.r1_speaker.dam_thoai import R1Talk  # noqa: E402
from custom_components.r1_speaker.ghi_mau import JITTER_NOI_LIEN_BYTE, GhiMauVong  # noqa: E402
from custom_components.r1_speaker.intercom import level_db  # noqa: E402
from custom_components.r1_speaker.khu_vong_fdaf import RATE, KhuVongFdaf  # noqa: E402
from custom_components.r1_speaker.mic import R1Mic  # noqa: E402
from custom_components.r1_speaker.playback import R1Playback  # noqa: E402
from custom_components.r1_speaker.settings import DuplexSettings  # noqa: E402
from custom_components.r1_speaker.song_cong import (  # noqa: E402
    PHONE_HANG_S,
    PHONE_VOX_DB,
    DuplexView,
    R1Duplex,
)


# ── Tiện ích giả lập nhẹ dùng chung ──────────────────────────────────────────────


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def async_fire(self, event_type: str, data: dict | None = None) -> None:
        self.events.append((event_type, data or {}))


class _FakeConfigEntries:
    def __init__(self) -> None:
        self._entries: dict[str, Any] = {}

    def add(self, entry: Any) -> None:
        self._entries[entry.entry_id] = entry

    def async_get_entry(self, entry_id: str) -> Any:
        return self._entries.get(entry_id)


class _FakeHass:
    def __init__(self) -> None:
        self.bus = _FakeBus()
        self.data: dict[str, Any] = {}
        self.config_entries = _FakeConfigEntries()
        self._tasks: set[asyncio.Task] = set()

    def async_create_background_task(self, coro, name: str | None = None) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def async_create_task(self, coro, name: str | None = None) -> asyncio.Task:
        return self.async_create_background_task(coro, name=name)


class _FakeTcpPlayServer:
    """Máy chủ TCP giả cổng 0, tách dữ liệu nhận theo từng kết nối."""

    def __init__(self) -> None:
        self.port = 0
        self.conns: list[bytearray] = []
        self._server: asyncio.AbstractServer | None = None
        self._handlers: set[asyncio.Task] = set()

    async def _on_conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        buf = bytearray()
        self.conns.append(buf)
        task = asyncio.current_task()
        if task is not None:
            self._handlers.add(task)
        try:
            while data := await reader.read(65536):
                buf.extend(data)
        except ConnectionError:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            if task is not None:
                self._handlers.discard(task)

    @property
    def all_bytes(self) -> bytes:
        return b"".join(bytes(c) for c in self.conns)

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._on_conn, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._handlers:
            await asyncio.gather(*list(self._handlers), return_exceptions=True)


class _FakeApkVia:
    """APK loa giả cho nhánh ``R1Playback._play_via``."""

    def __init__(self) -> None:
        self.receiving = True
        self.sent: list[bytes] = []
        self._state_cbs: list[Callable[[], None]] = []

    def add_state_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._state_cbs.append(cb)
        return lambda: self._state_cbs.remove(cb) if cb in self._state_cbs else None

    async def send_pcm(self, chunk: bytes) -> None:
        self.sent.append(chunk)


class _FakeContent:
    def __init__(self, chunks: list[bytes]) -> None:
        self._it = iter(chunks)

    async def readany(self) -> bytes:
        await asyncio.sleep(0.02)
        return next(self._it, b"")


class _FakeRequest:
    def __init__(self, hass: _FakeHass, chunks: list[bytes], key: str, nhan: str = "test") -> None:
        self.app = {"hass": hass}
        self.query = {"k": key, "nhan": nhan}
        self.content = _FakeContent(chunks)


def _tao_khuc(gia_tri: int, so_mau: int = 160) -> bytes:
    """Tạo một khúc PCM16 mono với mọi mẫu bằng ``gia_tri``."""
    return int(gia_tri).to_bytes(2, "little", signed=True) * so_mau


async def _nguon_tu_list(chunks: list[bytes]) -> AsyncIterator[bytes]:
    for c in chunks:
        yield c
        await asyncio.sleep(0)


async def _cho(fn: Callable[[], bool], timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    han = loop.time() + timeout
    while loop.time() < han:
        if fn():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("hết giờ chờ điều kiện")


def _tao_duplex(hass: _FakeHass, port: int, settings: DuplexSettings | None = None):
    mic = R1Mic("127.0.0.1", 8765)
    mic._connected = True
    talk = R1Talk(hass, mic, None)
    playback = R1Playback("127.0.0.1", port)
    st = settings or DuplexSettings(vad_threshold=0.0, aec=True, engine="nang_cao", vong_tre=False)
    duplex = R1Duplex(hass, talk, mic, playback, st)
    return duplex, playback, mic, talk


# ── Test 1: R1Playback.add_pcm_listener ──────────────────────────────────────────


async def test_playback_listener_nhan_dung_moi_mau_gui_xuong_loa():
    srv = _FakeTcpPlayServer()
    await srv.start()
    try:
        # (a) Đường TCP riêng: 2 luồng phát liên tiếp + huỷ listener 2 lần + luồng thứ 3
        pb = R1Playback("127.0.0.1", srv.port)
        nhan_1: list[bytes] = []
        unsub = pb.add_pcm_listener(nhan_1.append)

        luong_1 = [_tao_khuc(100 + i, 160) for i in range(4)]
        luong_2 = [_tao_khuc(200 + i, 160) for i in range(5)]
        luong_3 = [_tao_khuc(300 + i, 160) for i in range(3)]

        await pb.async_play(_nguon_tu_list(luong_1))
        await pb.async_play(_nguon_tu_list(luong_2))
        assert nhan_1 == luong_1 + luong_2

        unsub()
        unsub()  # gọi lại lần 2 không lỗi
        await pb.async_play(_nguon_tu_list(luong_3))
        assert nhan_1 == luong_1 + luong_2
        await _cho(lambda: len(srv.all_bytes) == len(b"".join(luong_1 + luong_2 + luong_3)))
        assert srv.all_bytes == b"".join(luong_1 + luong_2 + luong_3)

        # (b) Đường _play_via qua APK giả
        apk = _FakeApkVia()
        pb_via = R1Playback("", 0, via=apk)
        nhan_via: list[bytes] = []
        pb_via.add_pcm_listener(nhan_via.append)
        luong_via = [_tao_khuc(400 + i, 120) for i in range(6)]
        await pb_via.async_play(_nguon_tu_list(luong_via))
        assert apk.sent == luong_via
        assert nhan_via == luong_via

        # (c) Listener thứ nhất ném ngoại lệ không làm đứt luồng phát hay cản listener thứ hai
        def _loi(_chunk: bytes) -> None:
            raise RuntimeError("listener lỗi giả lập")

        pb_loi = R1Playback("127.0.0.1", srv.port)
        nhan_tot_tcp: list[bytes] = []
        pb_loi.add_pcm_listener(_loi)
        pb_loi.add_pcm_listener(nhan_tot_tcp.append)
        truoc_len = len(srv.all_bytes)
        luong_4 = [_tao_khuc(500 + i, 160) for i in range(4)]
        await pb_loi.async_play(_nguon_tu_list(luong_4))
        assert nhan_tot_tcp == luong_4
        await _cho(lambda: len(srv.all_bytes) == truoc_len + len(b"".join(luong_4)))
        assert srv.all_bytes[truoc_len:] == b"".join(luong_4)

        apk_loi = _FakeApkVia()
        pb_via_loi = R1Playback("", 0, via=apk_loi)
        nhan_tot_via: list[bytes] = []
        pb_via_loi.add_pcm_listener(_loi)
        pb_via_loi.add_pcm_listener(nhan_tot_via.append)
        luong_5 = [_tao_khuc(600 + i, 160) for i in range(4)]
        await pb_via_loi.async_play(_nguon_tu_list(luong_5))
        assert apk_loi.sent == luong_5
        assert nhan_tot_via == luong_5
    finally:
        await srv.stop()


# ── Test 2: Ref liên tục khi đứt luồng phát đợt 1 giữa chừng và mở lại ──────────


async def test_ref_lien_tuc_khi_dut_luong_phat_giua_chung_va_mo_lai():
    srv = _FakeTcpPlayServer()
    await srv.start()
    hass = _FakeHass()
    duplex, playback, _mic, _talk = _tao_duplex(hass, srv.port)
    try:
        ref_listener: list[bytes] = []
        playback.add_pcm_listener(ref_listener.append)

        await duplex.async_start("kiem-thu")
        assert duplex.active is True

        ref_aec: list[bytes] = []
        aec_goc = duplex._aec
        assert aec_goc is not None
        day_ref_goc = aec_goc.day_ref

        def _boc_day_ref(pcm: bytes) -> None:
            ref_aec.append(pcm)
            day_ref_goc(pcm)

        aec_goc.day_ref = _boc_day_ref

        gm = GhiMauVong(Path("/tmp/r1_unused_ref_test"), toi_da_giay=10.0, clock=lambda: 0.0)
        duplex._gm = gm

        dot_1 = [_tao_khuc(1000 + i, 160) for i in range(5)]
        dot_2 = [_tao_khuc(2000 + i, 160) for i in range(5)]
        bytes_1 = b"".join(dot_1)
        bytes_2 = b"".join(dot_2)

        for khuc in dot_1:
            duplex.feed_playback(khuc, vox=False)
        await _cho(lambda: len(srv.all_bytes) == len(bytes_1) and len(ref_aec) == len(dot_1))

        # Kết thúc task _phat() đợt 1 bằng None trong khi duplex.active vẫn True.
        assert duplex._hang is not None
        duplex._hang.put_nowait(None)
        await duplex.async_settle()

        assert duplex.active is True
        assert duplex._hang is None
        assert duplex._play_task is None

        # Bơm đợt 2: _phat() phải tự khởi động lại và đẩy đủ vào loa + ref.
        for khuc in dot_2:
            duplex.feed_playback(khuc, vox=False)
        assert duplex._play_task is not None
        await _cho(lambda: len(srv.all_bytes) == len(bytes_1 + bytes_2) and len(ref_aec) == len(dot_1 + dot_2))

        assert len(srv.conns) == 2
        assert bytes(srv.conns[0]) == bytes_1
        assert bytes(srv.conns[1]) == bytes_2
        assert b"".join(ref_listener) == bytes_1 + bytes_2
        assert b"".join(ref_aec) == bytes_1 + bytes_2
        assert bytes(gm._ref) == bytes_1 + bytes_2
    finally:
        if duplex._gm is not None:
            duplex._gm.dang_ghi = False
            duplex._gm.da_luu = True
        duplex.end("xong")
        await duplex.async_settle()
        await srv.stop()


# ── Test 3: Đoạn nhỏ dưới VOX, khúc lẻ byte (DuplexView) và tràn hàng đợi ────────


async def test_ref_khong_thung_khi_duong_duplex_view_co_doan_nho_duoi_vox_va_khuc_le_byte():
    srv = _FakeTcpPlayServer()
    await srv.start()
    hass = _FakeHass()
    duplex, playback, _mic, _talk = _tao_duplex(hass, srv.port)
    try:
        # (a) Tiếng nhỏ -55 dBFS (biên độ ~58, dưới PHONE_VOX_DB = -42 dBFS) sau khi im quá PHONE_HANG_S
        ref_a: list[bytes] = []
        unsub_a = playback.add_pcm_listener(ref_a.append)
        await duplex.async_start("vox-test")

        khuc_nho = _tao_khuc(58, 160)
        muc_db = level_db(khuc_nho)
        assert -56.0 < muc_db < -54.0 and muc_db < PHONE_VOX_DB
        duplex._phone_noi_den = time.monotonic() - PHONE_HANG_S - 1.0

        # Kiểm chứng sanity: mặc định vox=True sẽ cắt tiếng nhỏ
        duplex.feed_playback(khuc_nho, vox=True)
        await asyncio.sleep(0.05)
        assert ref_a == [] and srv.all_bytes == b""

        # vox=False (như DuplexView.post()): không bị cắt, ref và loa nhận đủ mọi mẫu
        ds_nho = [_tao_khuc(58 if i % 2 == 0 else -58, 160) for i in range(6)]
        for k in ds_nho:
            duplex.feed_playback(k, vox=False)
        mong_doi_a = b"".join(ds_nho)
        await _cho(lambda: len(srv.all_bytes) == len(mong_doi_a) and len(b"".join(ref_a)) == len(mong_doi_a))
        assert srv.all_bytes == mong_doi_a
        assert b"".join(ref_a) == mong_doi_a

        unsub_a()
        duplex.end("xong_a")
        await duplex.async_settle()

        # (b) Ghép byte lẻ trực tiếp qua DuplexView.post()
        goc_len = len(srv.all_bytes)
        entry_id = "entry_ref_test"
        key = "khoa_gia_test"
        entry = SimpleNamespace(
            entry_id=entry_id,
            title="Loa R1 giả",
            domain=const.DOMAIN,
            data={const.CONF_INTERCOM_KEY: key},
            runtime_data=SimpleNamespace(duplex=duplex),
        )
        hass.config_entries.add(entry)

        # Tạo 500 mẫu (1000 byte) có giá trị phân biệt rồi cắt thành các mảnh độ dài lẻ
        do_dai_manh = [11, 319, 321, 9, 1, 319, 20]
        assert sum(do_dai_manh) == 1000
        mau_goc = np.arange(-250, 250, dtype="<i2").tobytes()
        assert len(mau_goc) == 1000
        manh_le: list[bytes] = []
        pos = 0
        for d in do_dai_manh:
            manh_le.append(mau_goc[pos:pos + d])
            pos += d

        ref_b: list[bytes] = []
        unsub_b = playback.add_pcm_listener(ref_b.append)
        req = _FakeRequest(hass, manh_le, key=key, nhan="dien-thoai")
        resp = await DuplexView().post(req, entry_id)
        assert resp.status == 200
        await _cho(lambda: len(srv.all_bytes) - goc_len == len(mau_goc))
        assert srv.all_bytes[goc_len:] == mau_goc
        assert b"".join(ref_b) == mau_goc
        unsub_b()

        # (c) Tràn hàng đợi theo ms (DUPLEX_PLAY_QUEUE_MAX_MS == 120, DUPLEX_PLAY_QUEUE_MAX_BYTES == 3840):
        # với 40 khúc 10 ms (160 mẫu = 320 B/khúc), giữ đúng 12 khúc cuối (120 ms), bỏ 28 khúc cũ không lọt vào ref hay loa.
        assert const.DUPLEX_PLAY_QUEUE_MAX_MS == 120
        assert const.DUPLEX_PLAY_QUEUE_MAX_BYTES == 3840
        so_giu = const.DUPLEX_PLAY_QUEUE_MAX_BYTES // 320
        assert so_giu == 12
        goc_len_c = len(srv.all_bytes)
        ref_c: list[bytes] = []
        unsub_c = playback.add_pcm_listener(ref_c.append)
        await duplex.async_start("tran-hang-doi")

        tong_khuc = [_tao_khuc(1000 + i, 160) for i in range(40)]
        # Bơm liên tiếp đồng bộ trước khi _phat() chạy để kích hoạt bỏ khúc cũ nhất
        for k in tong_khuc:
            duplex.feed_playback(k, vox=False)

        giu_lai = tong_khuc[-so_giu:]
        bi_bo = tong_khuc[:-so_giu]
        assert len(bi_bo) == 28
        bytes_giu = b"".join(giu_lai)
        await _cho(lambda: len(ref_c) == so_giu and len(srv.all_bytes) - goc_len_c == len(bytes_giu))

        assert ref_c == giu_lai
        assert srv.all_bytes[goc_len_c:] == bytes_giu
        for k_bo in bi_bo:
            assert k_bo not in ref_c
        unsub_c()
    finally:
        if duplex._gm is not None:
            duplex._gm.dang_ghi = False
            duplex._gm.da_luu = True
        duplex.end("xong")
        await duplex.async_settle()
        await srv.stop()


# ── Test 4: Bộ dò trễ FDAF không nhảy 2966 ms khi ref có khoảng lặng & im dài ────


def _tao_tieng_noi_gia(rng: np.random.Generator, so_mau: int, rms_dich: float) -> np.ndarray:
    """Tạo tín hiệu giống tiếng nói (nhiễu lọc băng 300–3400 Hz điều biến âm tiết)."""
    t = np.arange(so_mau, dtype=np.float64) / RATE
    tho = rng.standard_normal(so_mau)
    # Lọc thông dải bằng FFT để tránh cần scipy
    spec = np.fft.rfft(tho)
    freqs = np.fft.rfftfreq(so_mau, 1.0 / RATE)
    mask = (freqs >= 300.0) & (freqs <= 3400.0)
    spec[~mask] = 0.0
    x = np.fft.irfft(spec, n=so_mau)
    # Điều biến biên độ dạng âm tiết (3.5 Hz + 7.2 Hz) để Envelope NCC và GCC-PHAT giống tiếng nói thật
    env = np.clip(0.55 + 0.45 * np.sin(2 * math.pi * 3.5 * t) * np.sin(2 * math.pi * 1.3 * t + 0.4), 0.1, 1.0)
    x = x * env
    rms_hien = float(np.sqrt(np.mean(x * x))) + 1e-9
    return x * (rms_dich / rms_hien)


def test_bo_do_tre_khong_nhay_2966ms_khi_ref_co_nhieu_khoang_lang_va_im_dai():
    rng = np.random.default_rng(20261219)
    tre_mau = int(0.420 * RATE)  # 420 ms = 6720 mẫu
    tong_s = 55                  # 30 s tiếng nói ngắt quãng + 25 s ref = 0
    tong_mau = tong_s * RATE
    dau_30s = 30 * RATE

    ref = np.zeros(tong_mau, dtype=np.float64)
    # Xen kẽ đoạn có tiếng (1.0–2.5 s) và nhiều khoảng ref = 0 (0.5–1.5 s) trong 30 s đầu
    cac_doan = [
        (0.0, 2.5),
        (3.1, 5.4),   # nghỉ 0.6 s
        (6.4, 8.8),   # nghỉ 1.0 s
        (10.3, 12.6), # nghỉ 1.5 s
        (13.2, 15.8), # nghỉ 0.6 s
        (16.7, 19.2), # nghỉ 0.9 s
        (20.4, 22.8), # nghỉ 1.2 s
        (23.5, 26.2), # nghỉ 0.7 s
        (27.0, 29.8), # nghỉ 0.8 s
    ]
    for t_bat, t_ket in cac_doan:
        a, b = int(t_bat * RATE), int(t_ket * RATE)
        ref[a:b] = _tao_tieng_noi_gia(rng, b - a, rms_dich=3500.0)

    # Vọng trễ 420 ms (hệ số 0.55) + ồn nền RMS 200
    mic = rng.normal(0.0, 200.0, size=tong_mau)
    mic[tre_mau:] += 0.55 * ref[:-tre_mau]
    # 25 s cuối: ref = 0 hoàn toàn, mic có thêm giọng gần (~2000 RMS)
    mic[dau_30s:] += _tao_tieng_noi_gia(rng, tong_mau - dau_30s, rms_dich=2000.0)

    ref_i16 = np.clip(np.round(ref), -32768, 32767).astype("<i2")
    mic_i16 = np.clip(np.round(mic), -32768, 32767).astype("<i2")

    now = [0.0]
    aec = KhuVongFdaf(clock=lambda: now[0], tre_ban_dau_ms=420)

    buoc = 320  # 20 ms
    tat_ca_tre: list[float] = []
    tre_khi_co_tieng: list[float] = []

    for i in range(0, tong_mau, buoc):
        r_khuc = ref_i16[i:i + buoc]
        m_khuc = mic_i16[i:i + buoc]
        aec.day_ref(r_khuc.tobytes())
        aec.xu_ly(m_khuc.tobytes())
        tre_ms = aec.delay * 1000.0 / RATE
        tat_ca_tre.append(tre_ms)
        if i < dau_30s and float(np.sqrt(np.mean(r_khuc.astype(np.float64) ** 2))) > 50.0:
            tre_khi_co_tieng.append(tre_ms)
        now[0] += 0.02

    assert tat_ca_tre
    assert tre_khi_co_tieng
    assert max(tat_ca_tre) <= 600.0, f"Độ trễ nhảy cao bất thường: max={max(tat_ca_tre):.1f} ms"
    assert min(tat_ca_tre) >= 300.0, f"Độ trễ tụt thấp bất thường: min={min(tat_ca_tre):.1f} ms"
    on_dinh = sum(1 for d in tre_khi_co_tieng if 350.0 <= d <= 500.0)
    ty_le = on_dinh / len(tre_khi_co_tieng)
    assert ty_le >= 0.95, f"Chỉ {ty_le * 100:.1f}% khung có tiếng nằm trong [350, 500] ms"


# ── Test 5: GhiMauVong căn ref theo trục mic và không nuốt nghỉ 200 ms ───────────


def test_ghi_mau_ref_can_theo_truc_mic_va_khong_nuot_nghi_200ms():
    assert JITTER_NOI_LIEN_BYTE == int(0.08 * 16000) * 2
    mot_100ms = int(0.1 * 16000)
    mot_200ms = int(0.2 * 16000)
    mot_400ms = int(0.4 * 16000)
    mot_500ms = int(0.5 * 16000)

    # (a) Chưa có mic: nghỉ 200 ms (> 80 ms) phải được chèn 0, tổng độ dài đúng 400 ms
    now = [0.0]
    gm = GhiMauVong(Path("/tmp/r1_unused_gm_a"), toi_da_giay=10.0, clock=lambda: now[0])
    khuc_1 = _tao_khuc(1111, mot_100ms)
    khuc_2 = _tao_khuc(2222, mot_100ms)
    gm.ghi_ref(khuc_1)
    now[0] = 0.3
    gm.ghi_ref(khuc_2)

    assert len(gm._ref) == mot_400ms * 2
    assert bytes(gm._ref[:mot_100ms * 2]) == khuc_1
    assert bytes(gm._ref[mot_100ms * 2:(mot_100ms + mot_200ms) * 2]) == bytes(mot_200ms * 2)
    assert bytes(gm._ref[(mot_100ms + mot_200ms) * 2:]) == khuc_2

    # (b) mic_tho đã ghi 500 ms: ghi_ref phải bám theo len(self._mic_tho) dù đồng hồ lệch (chậm hoặc nhanh)
    mic_500ms = _tao_khuc(333, mot_500ms)
    khuc_ref = _tao_khuc(4444, mot_100ms)

    for t_lech in (0.05, 2.0):
        t = [0.0]
        gm_b = GhiMauVong(Path("/tmp/r1_unused_gm_b"), toi_da_giay=10.0, clock=lambda: t[0])
        gm_b.ghi_mic(mic_500ms, mic_500ms)
        t[0] = t_lech
        gm_b.ghi_ref(khuc_ref)

        assert len(gm_b._mic_tho) == mot_500ms * 2
        assert len(gm_b._ref) == (mot_500ms + mot_100ms) * 2, f"t={t_lech}: len(ref)={len(gm_b._ref)}"
        assert bytes(gm_b._ref[:mot_500ms * 2]) == bytes(mot_500ms * 2)
        assert bytes(gm_b._ref[mot_500ms * 2:]) == khuc_ref


# ── Chạy độc lập không cần pytest ────────────────────────────────────────────────


def _chay_tat_ca() -> int:
    cac_test = [
        (ten, obj)
        for ten, obj in globals().items()
        if ten.startswith("test_") and callable(obj)
    ]
    loi = 0
    for ten, fn in cac_test:
        try:
            if inspect.iscoroutinefunction(fn):
                asyncio.run(fn())
            else:
                fn()
            print(f"PASS {ten}")
        except Exception as exc:  # noqa: BLE001
            loi += 1
            print(f"FAIL {ten}: {type(exc).__name__}: {exc}")
    print(f"\nTổng kết: {len(cac_test) - loi}/{len(cac_test)} đạt")
    return 1 if loi else 0


if __name__ == "__main__":
    raise SystemExit(_chay_tat_ca())
