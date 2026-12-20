"""Kiểm thử hàng đợi phát theo ms, đo trễ phát, TCP_NODELAY, ghi mẫu trễ phát,
cỡ đệm AudioContext ở thẻ r1-talk-card và quy tắc tài nguyên AST.

Chạy được cả dưới ``pytest`` lẫn độc lập bằng Python không có ``homeassistant``:
``/opt/claude-c2a/agy-dieu-phoi/py313/bin/python tests/test_tre_phat.py``
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import socket
import subprocess
import sys
import tempfile
import types
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _cai_stub_neu_thieu() -> None:
    """Chỉ nạp stub nhẹ khi thiếu gói thật (homeassistant / aiohttp)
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

from custom_components.r1_speaker import const, ghi_mau, mic_server, playback  # noqa: E402
from custom_components.r1_speaker.dam_thoai import R1Talk  # noqa: E402
from custom_components.r1_speaker.ghi_mau import GhiMauVong  # noqa: E402
from custom_components.r1_speaker.hang_doi import HangDoiPhatMs  # noqa: E402
from custom_components.r1_speaker.mic import R1Mic  # noqa: E402
from custom_components.r1_speaker.mic_server import R1MicServer, _khung  # noqa: E402
from custom_components.r1_speaker.playback import R1Playback  # noqa: E402
from custom_components.r1_speaker.settings import DuplexSettings  # noqa: E402
from custom_components.r1_speaker.song_cong import R1Duplex  # noqa: E402

_KHOA_TRE_PHAT = {
    "hien_ms",
    "tb_ms",
    "max_ms",
    "cho_hang_ms",
    "ghi_r1_ms",
    "hang_ms",
    "hang_max_ms",
    "khuc_ms",
    "so_khuc",
    "bo_khuc",
    "bo_byte",
    "luc_den_s",
    "luc_ghi_s",
    "tran_ms",
}

_KHOA_TRE_PHAT_JSON = {
    "tong_khuc",
    "tre_min_ms",
    "tre_p50_ms",
    "tre_p95_ms",
    "tre_max_ms",
    "hang_max_ms",
    "bo_khuc_tong",
    "mau",
}


# ── Tiện ích giả lập nhẹ dùng chung ──────────────────────────────────────────────


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def async_fire(self, event_type: str, data: dict | None = None) -> None:
        self.events.append((event_type, data or {}))


class _FakeConfigEntries:
    def __init__(self) -> None:
        self._entries: dict[str, Any] = {}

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
    """Máy chủ TCP giả cổng 0 để nhận luồng PCM phát xuống loa."""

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
    """APK loa giả cho nhánh ``R1Playback._play_via``, có tuỳ chọn ngủ giả lập loa chậm."""

    def __init__(self, delay_s: float = 0.0) -> None:
        self.receiving = True
        self.delay_s = delay_s
        self.sent: list[bytes] = []
        self._state_cbs: list[Callable[[], None]] = []

    def add_state_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._state_cbs.append(cb)
        return lambda: self._state_cbs.remove(cb) if cb in self._state_cbs else None

    async def send_pcm(self, chunk: bytes) -> None:
        if self.delay_s > 0.0:
            await asyncio.sleep(self.delay_s)
        self.sent.append(chunk)


def _tao_khuc(gia_tri: int, so_mau: int) -> bytes:
    """Tạo một khúc PCM16 mono với mọi mẫu bằng ``gia_tri``."""
    return int(gia_tri).to_bytes(2, "little", signed=True) * so_mau


async def _cho(fn: Callable[[], bool], timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    han = loop.time() + timeout
    while loop.time() < han:
        if fn():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("hết giờ chờ điều kiện")


def _tao_duplex(hass: _FakeHass, pb: R1Playback):
    mic = R1Mic("127.0.0.1", 8765)
    mic._connected = True
    talk = R1Talk(hass, mic, None)
    st = DuplexSettings(vad_threshold=0.0, aec=True, engine="nang_cao", vong_tre=False)
    return R1Duplex(hass, talk, mic, pb, st)


# ── Test 1: HangDoiPhatMs giữ trần <= 120 ms / 3840 B với nhiều cỡ khúc ─────────


async def test_hang_doi_khong_vuot_120ms_khi_gui_don_nhieu_co_khuc():
    assert const.DUPLEX_PLAY_QUEUE_MAX_MS == 120
    assert const.DUPLEX_PLAY_QUEUE_MAX_BYTES == 3840
    assert const.DUPLEX_PLAY_QUEUE_MAX_ITEMS == 64

    cac_co = [
        (10, 320),
        (20, 640),
        (32, 1024),
        (64, 2048),
        (100, 3200),
    ]
    for khuc_ms, so_byte in cac_co:
        q = HangDoiPhatMs(max_ms=120.0, byte_moi_giay=32000, max_khuc=64)
        assert q.max_bytes == 3840
        so_giu = 3840 // so_byte
        tong = so_giu + 15
        ds_khuc = [_tao_khuc(1000 + i, so_byte // 2) for i in range(tong)]
        assert all(len(k) == so_byte for k in ds_khuc)

        for i, k in enumerate(ds_khuc):
            kq = q.day(k, t_vao=100.0 + i * 0.001)
            assert isinstance(kq, tuple) and len(kq) == 2
            assert isinstance(kq[0], bool) and isinstance(kq[1], float)

        assert q.do_sau_ms <= 120.0, f"khuc_ms={khuc_ms}: do_sau_ms={q.do_sau_ms}"
        assert q.do_sau_byte <= 3840, f"khuc_ms={khuc_ms}: do_sau_byte={q.do_sau_byte}"
        assert q.da_bo_khuc == tong - so_giu, f"khuc_ms={khuc_ms}: da_bo_khuc={q.da_bo_khuc}"
        assert q.da_bo_byte == (tong - so_giu) * so_byte
        assert q.qsize() == so_giu
        assert not q.empty()

        q.day_ket_thuc()
        da_lay: list[tuple[bytes, float]] = []
        while (muc := await q.lay()) is not None:
            da_lay.append(muc)

        assert [pcm for pcm, _ in da_lay] == ds_khuc[-so_giu:]
        assert [t for _, t in da_lay] == [100.0 + i * 0.001 for i in range(tong - so_giu, tong)]
        assert q.empty()
        assert q.qsize() == 0
        assert q.do_sau_byte == 0

    # Đầy max_khuc vẫn phải cho day_ket_thuc() đi qua
    q_day_muc = HangDoiPhatMs(max_ms=120.0, byte_moi_giay=32000, max_khuc=4)
    khuc_nho = [_tao_khuc(200 + i, 5) for i in range(6)]
    for k in khuc_nho:
        q_day_muc.day(k, t_vao=5.0)
    assert q_day_muc.qsize() == 4
    assert q_day_muc.da_bo_khuc == 2
    q_day_muc.day_ket_thuc()
    lay_nho: list[bytes] = []
    while (muc := await q_day_muc.lay()) is not None:
        lay_nho.append(muc[0])
    assert lay_nho == khuc_nho[-3:]  # đầy 4/4 chỗ: bỏ 1 khúc cũ nhất để nhường chỗ cho dấu kết thúc None

    # Một khúc đơn lẻ lớn hơn 3840 B khi hàng rỗng vẫn KHÔNG bị cắt cụt hay bỏ mất
    q_lon = HangDoiPhatMs(max_ms=120.0, byte_moi_giay=32000, max_khuc=64)
    khuc_lon = _tao_khuc(777, 2500)  # 5000 B > 3840 B
    assert len(khuc_lon) == 5000
    q_lon.day(khuc_lon, t_vao=12.5)
    assert q_lon.qsize() == 1
    assert q_lon.do_sau_byte == 5000
    assert q_lon.da_bo_khuc == 0
    q_lon.day_ket_thuc()
    muc_lon = await q_lon.lay()
    assert muc_lon is not None and muc_lon[0] == khuc_lon and muc_lon[1] == 12.5
    assert await q_lon.lay() is None

    # Tương thích put_nowait với bytes, (bytes, float) và None
    q_compat = HangDoiPhatMs(max_ms=120.0, byte_moi_giay=32000, max_khuc=64)
    k1 = _tao_khuc(1, 160)
    k2 = _tao_khuc(2, 160)
    q_compat.put_nowait(k1)
    q_compat.put_nowait((k2, 42.0))
    q_compat.put_nowait(None)
    m1 = await q_compat.lay()
    m2 = await q_compat.lay()
    assert m1 is not None and m1[0] == k1
    assert m2 is not None and m2 == (k2, 42.0)
    assert await q_compat.lay() is None


# ── Test 2: Nguồn gửi đều không cụt tiếng, đủ thông số đo trễ phát ──────────────


async def test_khong_cut_tieng_khi_nguon_deu():
    srv = _FakeTcpPlayServer()
    await srv.start()
    try:
        cac_kich_ban = [
            ("tcp_20ms", lambda: R1Playback("127.0.0.1", srv.port), 0.020, 320, 10),
            ("tcp_32ms", lambda: R1Playback("127.0.0.1", srv.port), 0.032, 512, 8),
            ("via_20ms", lambda: R1Playback("", 0, via=_FakeApkVia(0.0)), 0.020, 320, 10),
            ("via_32ms", lambda: R1Playback("", 0, via=_FakeApkVia(0.0)), 0.032, 512, 8),
        ]
        for ten, tao_pb, chu_ky_s, so_mau, so_khuc in cac_kich_ban:
            hass = _FakeHass()
            pb = tao_pb()
            duplex = _tao_duplex(hass, pb)
            goc_tcp = len(srv.all_bytes)
            try:
                await duplex.async_start(f"deu-{ten}")
                ds_khuc = [_tao_khuc(300 + i, so_mau) for i in range(so_khuc)]
                for i, k in enumerate(ds_khuc):
                    duplex.feed_playback(k, vox=False)
                    if i < so_khuc - 1:
                        await asyncio.sleep(chu_ky_s)

                mong_doi = b"".join(ds_khuc)
                if pb._via is not None:
                    await _cho(
                        lambda: len(b"".join(pb._via.sent)) == len(mong_doi)
                        and duplex.tre_phat_chi_tiet()["so_khuc"] == so_khuc
                    )
                    assert b"".join(pb._via.sent) == mong_doi, f"{ten}: sai byte qua _play_via"
                else:
                    await _cho(
                        lambda: len(srv.all_bytes) - goc_tcp == len(mong_doi)
                        and duplex.tre_phat_chi_tiet()["so_khuc"] == so_khuc
                    )
                    assert srv.all_bytes[goc_tcp:] == mong_doi, f"{ten}: sai byte qua TCP"

                ct = duplex.tre_phat_chi_tiet()
                assert set(ct.keys()) == _KHOA_TRE_PHAT, f"{ten}: thiếu/thừa khoá: {set(ct.keys())}"
                assert ct["bo_khuc"] == 0, f"{ten}: bị bỏ khúc {ct['bo_khuc']}"
                assert ct["bo_byte"] == 0
                assert ct["so_khuc"] == so_khuc
                assert duplex.tre_phat_ms is not None and duplex.tre_phat_ms >= 0.0

                attrs = duplex.as_attributes()
                assert "tre_phat_ms" in attrs and "tre_phat" in attrs
                assert attrs["tre_phat_ms"] == duplex.tre_phat_ms
                assert set(attrs["tre_phat"].keys()) == _KHOA_TRE_PHAT
                assert attrs["tre_phat"]["bo_khuc"] == 0
            finally:
                duplex.end("xong")
                await duplex.async_settle()
    finally:
        await srv.stop()


# ── Test 3: Gửi dồn với loa chậm không vượt 120 ms và không lọt khúc bỏ vào ref ─


async def test_duplex_gui_don_voi_loa_cham_khong_vuot_120ms_va_khong_lot_ref():
    hass = _FakeHass()
    apk = _FakeApkVia(delay_s=0.04)
    pb = R1Playback("", 0, via=apk)
    duplex = _tao_duplex(hass, pb)
    ref_nhan: list[bytes] = []
    unsub = pb.add_pcm_listener(ref_nhan.append)
    try:
        await duplex.async_start("loa-cham")
        tong = 30
        tong_khuc = [_tao_khuc(1000 + i, 320) for i in range(tong)]  # 30 × 20 ms = 600 ms
        for k in tong_khuc:
            duplex.feed_playback(k, vox=False)

        await _cho(
            lambda: (
                duplex.tre_phat_chi_tiet()["so_khuc"] + duplex.tre_phat_chi_tiet()["bo_khuc"] == tong
                and len(apk.sent) == duplex.tre_phat_chi_tiet()["so_khuc"]
            ),
            timeout=5.0,
        )

        ct = duplex.tre_phat_chi_tiet()
        assert ct["hang_max_ms"] <= 120.0, f"hang_max_ms vượt 120 ms: {ct['hang_max_ms']}"
        assert ct["bo_khuc"] > 0
        assert len(apk.sent) + ct["bo_khuc"] == tong
        assert ref_nhan == apk.sent

        vi_tri = [tong_khuc.index(k) for k in apk.sent]
        assert vi_tri == sorted(vi_tri) and len(set(vi_tri)) == len(vi_tri)

        tap_giu = set(apk.sent)
        bi_bo = [k for k in tong_khuc if k not in tap_giu]
        assert len(bi_bo) == ct["bo_khuc"]
        for k_bo in bi_bo:
            assert k_bo not in ref_nhan
            assert k_bo not in apk.sent
    finally:
        unsub()
        duplex.end("xong")
        await duplex.async_settle()


# ── Test 4: Bật TCP_NODELAY trên R1Playback và R1MicServer ───────────────────────


async def test_bat_tcp_nodelay_tren_playback_va_mic_server():
    srv = _FakeTcpPlayServer()
    await srv.start()
    try:
        # (a) Helper trực tiếp trên kết nối loopback thật
        _r1, w1 = await asyncio.open_connection("127.0.0.1", srv.port)
        try:
            playback._bat_tcp_nodelay(w1)
            sock1 = w1.get_extra_info("socket")
            assert sock1 is not None
            assert sock1.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0
        finally:
            w1.close()
            await w1.wait_closed()

        _r2, w2 = await asyncio.open_connection("127.0.0.1", srv.port)
        try:
            mic_server._bat_tcp_nodelay(w2)
            sock2 = w2.get_extra_info("socket")
            assert sock2 is not None
            assert sock2.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0
        finally:
            w2.close()
            await w2.wait_closed()

        # (b) R1Playback.async_play bật TCP_NODELAY trên socket thật
        goc_open = asyncio.open_connection
        nodelay_trong_play: list[int] = []
        writer_bat: list[asyncio.StreamWriter] = []

        async def _boc_open(*args, **kwargs):
            reader, writer = await goc_open(*args, **kwargs)
            writer_bat.append(writer)
            return reader, writer

        async def _nguon_kiem() -> AsyncIterator[bytes]:
            yield _tao_khuc(10, 160)
            assert writer_bat
            sock = writer_bat[0].get_extra_info("socket")
            assert sock is not None
            nodelay_trong_play.append(sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY))
            yield _tao_khuc(20, 160)

        pb = R1Playback("127.0.0.1", srv.port)
        asyncio.open_connection = _boc_open
        try:
            await pb.async_play(_nguon_kiem())
        finally:
            asyncio.open_connection = goc_open

        assert nodelay_trong_play and nodelay_trong_play[0] != 0
    finally:
        await srv.stop()

    # (c) R1MicServer bật TCP_NODELAY sau khi nhận hello đúng khoá
    mic = R1Mic("127.0.0.1", 0)
    khoa_gia = "khoa_gia_nodelay_test"
    mic_srv = R1MicServer(mic, port=0, key=khoa_gia, speaker_ip="127.0.0.1")
    await mic_srv.start()
    try:
        assert mic_srv.listening and mic_srv.port > 0
        _cr, cw = await asyncio.open_connection("127.0.0.1", mic_srv.port)
        try:
            hello = json.dumps({"type": "hello", "version": 1, "key": khoa_gia}).encode("utf-8")
            cw.write(_khung(hello))
            await cw.drain()
            await _cho(lambda: mic_srv.receiving and mic_srv._writer is not None)
            srv_sock = mic_srv._writer.get_extra_info("socket")
            assert srv_sock is not None
            assert srv_sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 0
        finally:
            cw.close()
            await cw.wait_closed()
    finally:
        await mic_srv.async_close()


# ── Test 5: GhiMauVong lưu tre_phat.json, trần TOI_DA_MAU_TRE và xoá RAM ─────────


def test_ghi_mau_luu_tre_phat_json_va_xoa_ram():
    assert ghi_mau.TOI_DA_MAU_TRE == 4000

    with tempfile.TemporaryDirectory() as tmp:
        goc = Path(tmp)

        # (a) Lưu cùng mic WAV + kiểm tra mo_ta(), cấu trúc tre_phat.json và xoá RAM
        thu_muc_a = goc / "phien_day_du"
        now = [0.0]
        gm_a = GhiMauVong(thu_muc_a, toi_da_giay=5.0, clock=lambda: now[0])
        pcm_mic = _tao_khuc(100, 160)
        gm_a.ghi_mic(pcm_mic, pcm_mic)

        ds_tre = [10.0, 20.0, 30.0, 40.0, 50.0]
        for i, tre in enumerate(ds_tre):
            gm_a.ghi_tre_phat(
                t_den_s=1.0 + i * 0.02,
                t_gui_s=1.0 + i * 0.02 + tre / 1000.0,
                cho_hang_ms=tre * 0.6,
                ghi_r1_ms=tre * 0.4,
                tre_phat_ms=tre,
                hang_ms=float(i * 10),
                so_byte=640,
                bo_khuc=1 if i == 4 else 0,
            )

        assert gm_a.mo_ta()["so_mau_tre_phat"] == len(ds_tre)
        duong_dan_a = gm_a.luu_dong_bo()
        assert duong_dan_a == str(thu_muc_a)
        assert gm_a.da_luu is True
        assert len(gm_a._tre_phat) == 0
        assert gm_a.mo_ta()["so_mau_tre_phat"] == len(ds_tre)  # giữ số mẫu đã lưu giống trường giay

        tep_a = thu_muc_a / "tre_phat.json"
        assert tep_a.is_file()
        data_a = json.loads(tep_a.read_text(encoding="utf-8"))
        assert _KHOA_TRE_PHAT_JSON.issubset(data_a.keys())
        assert data_a["tong_khuc"] == 5
        assert data_a["tre_min_ms"] == 10.0
        assert data_a["tre_p50_ms"] == 30.0
        assert data_a["tre_max_ms"] == 50.0
        assert data_a["tre_p95_ms"] >= 40.0
        assert data_a["hang_max_ms"] == 40.0
        assert data_a["bo_khuc_tong"] == 1
        assert isinstance(data_a["mau"], list) and len(data_a["mau"]) == 5

        # (b) Kiểm trần TOI_DA_MAU_TRE (= 4000)
        thu_muc_b = goc / "phien_tran"
        gm_b = GhiMauVong(thu_muc_b, toi_da_giay=5.0, clock=lambda: 0.0)
        tong_ghi = ghi_mau.TOI_DA_MAU_TRE + 150
        for i in range(tong_ghi):
            gm_b.ghi_tre_phat(
                t_den_s=float(i) * 0.01,
                t_gui_s=float(i) * 0.01 + 0.005,
                cho_hang_ms=3.0,
                ghi_r1_ms=2.0,
                tre_phat_ms=5.0,
                hang_ms=20.0,
                so_byte=320,
                bo_khuc=0,
            )
        assert len(gm_b._tre_phat) == ghi_mau.TOI_DA_MAU_TRE
        assert gm_b.mo_ta()["so_mau_tre_phat"] == ghi_mau.TOI_DA_MAU_TRE
        kq_b = gm_b.luu_dong_bo()
        assert kq_b == str(thu_muc_b)
        assert len(gm_b._tre_phat) == 0
        data_b = json.loads((thu_muc_b / "tre_phat.json").read_text(encoding="utf-8"))
        assert len(data_b["mau"]) == ghi_mau.TOI_DA_MAU_TRE
        assert data_b["tong_khuc"] >= ghi_mau.TOI_DA_MAU_TRE

        # (c) Chỉ có mẫu trễ phát, KHÔNG có mic WAV vẫn lưu được tre_phat.json
        thu_muc_c = goc / "chi_tre_phat"
        gm_c = GhiMauVong(thu_muc_c, toi_da_giay=5.0, clock=lambda: 0.0)
        for i in range(3):
            gm_c.ghi_tre_phat(
                t_den_s=2.0 + i * 0.02,
                t_gui_s=2.01 + i * 0.02,
                cho_hang_ms=6.0,
                ghi_r1_ms=4.0,
                tre_phat_ms=10.0 + i,
                hang_ms=15.0,
                so_byte=640,
                bo_khuc=0,
            )
        kq_c = gm_c.luu_dong_bo()
        assert kq_c == str(thu_muc_c)
        assert len(gm_c._tre_phat) == 0
        tep_c = thu_muc_c / "tre_phat.json"
        assert tep_c.is_file()
        data_c = json.loads(tep_c.read_text(encoding="utf-8"))
        assert _KHOA_TRE_PHAT_JSON.issubset(data_c.keys())
        assert data_c["tong_khuc"] == 3
        assert len(data_c["mau"]) == 3


# ── Test 6: r1-talk-card.js dùng createScriptProcessor(512, 1, 1) và hợp cú pháp ─


def test_r1_talk_card_script_processor_512_va_cu_phap():
    js_path = _ROOT / "custom_components" / "r1_speaker" / "www" / "r1-talk-card.js"
    js = js_path.read_text(encoding="utf-8")
    assert "createScriptProcessor(512, 1, 1)" in js
    assert "createScriptProcessor(2048, 1, 1)" not in js

    proc = subprocess.run(
        ["node", "-c", str(js_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node -c lỗi ({proc.returncode}): {proc.stderr}"


# ── Test 7: Kiểm tra AST quy tắc tài nguyên các tệp mã nguồn vừa sửa ────────────


def test_quy_tac_tai_nguyen_ast_cac_tep_sua():
    thu_muc = _ROOT / "custom_components" / "r1_speaker"
    cac_tep = [
        "hang_doi.py",
        "song_cong.py",
        "playback.py",
        "mic_server.py",
        "ghi_mau.py",
        "sensor.py",
    ]
    loi: list[str] = []

    for ten in cac_tep:
        duong_dan = thu_muc / ten
        cay = ast.parse(duong_dan.read_text(encoding="utf-8"), filename=ten)

        alias_queue: set[str] = set()
        alias_sleep: set[str] = set()
        alias_subproc: set[str] = set()
        alias_thread: set[str] = set()

        for node in ast.walk(cay):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                for al in node.names:
                    ten_dung = al.asname or al.name
                    if mod == "asyncio" and al.name == "Queue":
                        alias_queue.add(ten_dung)
                    elif mod == "time" and al.name == "sleep":
                        alias_sleep.add(ten_dung)
                    elif mod == "subprocess" and al.name in {"run", "call", "check_call", "check_output"}:
                        alias_subproc.add(ten_dung)
                    elif mod == "threading" and al.name == "Thread":
                        alias_thread.add(ten_dung)
                    elif mod == "concurrent.futures" and al.name == "ThreadPoolExecutor":
                        alias_thread.add(ten_dung)

        for node in ast.walk(cay):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            dong = getattr(node, "lineno", 0)

            # asyncio.Queue(...) phải có maxsize (từ khoá hoặc tham số vị trí)
            la_queue = (
                (isinstance(fn, ast.Attribute) and fn.attr == "Queue" and isinstance(fn.value, ast.Name) and fn.value.id == "asyncio")
                or (isinstance(fn, ast.Name) and fn.id in alias_queue)
            )
            if la_queue:
                co_maxsize = bool(node.args) or any(kw.arg == "maxsize" for kw in node.keywords)
                if not co_maxsize:
                    loi.append(f"{ten}:{dong}: asyncio.Queue() thiếu maxsize")

            # Không gọi time.sleep
            if (
                (isinstance(fn, ast.Attribute) and fn.attr == "sleep" and isinstance(fn.value, ast.Name) and fn.value.id == "time")
                or (isinstance(fn, ast.Name) and fn.id in alias_sleep)
            ):
                loi.append(f"{ten}:{dong}: cấm gọi time.sleep")

            # Không gọi subprocess.run / call / check_*
            if (
                (isinstance(fn, ast.Attribute) and fn.attr in {"run", "call", "check_call", "check_output"} and isinstance(fn.value, ast.Name) and fn.value.id == "subprocess")
                or (isinstance(fn, ast.Name) and fn.id in alias_subproc)
            ):
                loi.append(f"{ten}:{dong}: cấm gọi subprocess.{getattr(fn, 'attr', getattr(fn, 'id', '?'))}")

            # Không gọi threading.Thread / ThreadPoolExecutor
            if (
                (isinstance(fn, ast.Attribute) and fn.attr == "Thread" and isinstance(fn.value, ast.Name) and fn.value.id == "threading")
                or (isinstance(fn, ast.Attribute) and fn.attr == "ThreadPoolExecutor")
                or (isinstance(fn, ast.Name) and fn.id in alias_thread)
            ):
                loi.append(f"{ten}:{dong}: cấm tạo thread/ThreadPoolExecutor")

    assert not loi, "Vi phạm quy tắc tài nguyên:\n" + "\n".join(loi)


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
