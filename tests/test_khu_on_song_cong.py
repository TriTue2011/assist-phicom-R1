"""Kiểm thử tách đường mic thô cho song công, làm mới DSP ngay lập tức,
``CongOnThichNghi``, thứ tự chuỗi ``gain → AEC → NS → CongOn → GhiMauVong``
và đo lại trên mẫu thật ``mau-that/``.

Chạy được cả dưới ``pytest`` lẫn độc lập bằng Python không có ``homeassistant``:
``/opt/claude-c2a/agy-dieu-phoi/py313/bin/python tests/test_khu_on_song_cong.py``
"""

from __future__ import annotations

import asyncio
import inspect
import math
import sys
import tempfile
import types
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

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

from custom_components.r1_speaker import cong_on as cong_on_mod  # noqa: E402
from custom_components.r1_speaker.cong_on import CongOnThichNghi  # noqa: E402
from custom_components.r1_speaker.const import MIC_CHUNK, MIC_RATE  # noqa: E402
from custom_components.r1_speaker.dam_thoai import R1Talk  # noqa: E402
from custom_components.r1_speaker.khu_vong_fdaf import KhuVongFdaf  # noqa: E402
from custom_components.r1_speaker.mic import R1Mic  # noqa: E402
from custom_components.r1_speaker.noise_suppress import (  # noqa: E402
    NoiseSettings,
    NoiseSuppressor,
    NoiseSuppressorNp,
)
from custom_components.r1_speaker.playback import R1Playback  # noqa: E402
from custom_components.r1_speaker.settings import DuplexSettings  # noqa: E402
from custom_components.r1_speaker.song_cong import R1Duplex  # noqa: E402
from custom_components.r1_speaker.xu_ly_nang_cao import SpeexMic  # noqa: E402


# ── Tiện ích chung ───────────────────────────────────────────────────────────────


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
    def __init__(self, tmp_dir: str | None = None) -> None:
        self.bus = _FakeBus()
        self.data: dict[str, Any] = {}
        self.config_entries = _FakeConfigEntries()
        base = tmp_dir or "/tmp/r1_khu_on_unused"
        self.config = SimpleNamespace(path=lambda *parts: str(Path(base).joinpath(*parts)))
        self._tasks: set[asyncio.Task] = set()

    def async_create_background_task(self, coro, name: str | None = None) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def async_create_task(self, coro, name: str | None = None) -> asyncio.Task:
        return self.async_create_background_task(coro, name=name)

    async def async_add_executor_job(self, target, *args):
        return target(*args)


def _to_pcm(x: np.ndarray) -> bytes:
    return np.clip(np.rint(x), -32768, 32767).astype("<i2").tobytes()


def _from_pcm(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 2).astype(np.float64)


def _rms(x: np.ndarray) -> float:
    if x.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(x * x)))


def _rms_db(x: np.ndarray) -> float:
    return 20.0 * math.log10(max(_rms(x), 1e-9) / 32768.0)


def _sin_wave(freq: float, n_samples: int, amp: float, phase_offset: int = 0) -> np.ndarray:
    n = np.arange(phase_offset, phase_offset + n_samples, dtype=np.float64)
    return amp * np.sin(2.0 * math.pi * freq * n / MIC_RATE)


def _doc_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        assert wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == MIC_RATE
        raw = wf.readframes(wf.getnframes())
    return np.ascontiguousarray(np.frombuffer(raw, dtype="<i2"), dtype="<i2")


def _skip(ly_do: str) -> None:
    if __name__ != "__main__":
        try:
            import pytest
        except ImportError:
            pass
        else:
            pytest.skip(ly_do)
    print(f"SKIP {ly_do}")


# ── Nhóm 1: set_dsp làm mới _inbound_chain ngay lập tức ─────────────────────────


def test_mic_set_dsp_lam_moi_chuoi_inbound_ngay():
    mic = R1Mic("127.0.0.1", 8765)
    nhan: list[bytes] = []
    mic.add_chunk_listener(nhan.append)
    mic.note_inbound(True)

    rng = np.random.default_rng(42)
    mau_khung = MIC_CHUNK // 2  # 1024 mẫu = 64 ms
    khung_truoc = [_to_pcm(rng.normal(0.0, 250.0, size=mau_khung)) for _ in range(15)]
    for k in khung_truoc:
        mic.feed_inbound(k)

    # Khi noise_suppress tắt, listener nhận nguyên văn.
    assert nhan == khung_truoc
    rms_truoc = _rms(np.concatenate([_from_pcm(k) for k in nhan[-10:]]))

    # Bật DSP mà KHÔNG gọi note_inbound(False).
    mic.set_dsp(NoiseSettings(enabled=True, strength_db=18.0, voice_db=4.0))
    assert mic._inbound_chain is None

    nhan_sau_idx = len(nhan)
    khung_sau = [_to_pcm(rng.normal(0.0, 250.0, size=mau_khung)) for _ in range(20)]
    for k in khung_sau:
        mic.feed_inbound(k)

    nhan_sau = nhan[nhan_sau_idx:]
    assert len(nhan_sau) == len(khung_sau)
    rms_sau = _rms(np.concatenate([_from_pcm(k) for k in nhan_sau[-10:]]))
    assert rms_sau < rms_truoc * 0.5, f"Kỳ vọng giảm mạnh: trước={rms_truoc:.1f}, sau={rms_sau:.1f}"
    mic.note_inbound(False)


# ── Nhóm 2: raw chunk listener tách khỏi chuỗi Assist ────────────────────────────


def test_mic_raw_chunk_listener_tach_khoi_assist():
    mic = R1Mic("127.0.0.1", 8765)
    mic.set_gain(12.0)
    mic.set_dsp(NoiseSettings(enabled=True, strength_db=12.0))

    raw_nhan: list[bytes] = []
    assist_nhan: list[bytes] = []
    unsub_raw = mic.add_raw_chunk_listener(raw_nhan.append)
    unsub_assist = mic.add_chunk_listener(assist_nhan.append)

    mic.note_inbound(True)
    mau_khung = MIC_CHUNK // 2  # 1024 mẫu
    rng = np.random.default_rng(7)

    # Cho NS học nền yên tĩnh trước (~0.5 s) để sin 1 kHz biên độ 2000 đi qua không bị coi là nền.
    khung_nen = [_to_pcm(rng.normal(0.0, 40.0, size=mau_khung)) for _ in range(8)]
    for k in khung_nen:
        mic.feed_inbound(k)

    khung_sin = [
        _to_pcm(_sin_wave(1000.0, mau_khung, 2000.0, phase_offset=i * mau_khung))
        for i in range(6)
    ]
    for k in khung_sin:
        mic.feed_inbound(k)

    # Raw listener nhận ĐÚNG bytes thô (biên độ 2000).
    assert raw_nhan == khung_nen + khung_sin
    raw_sin_peak = float(np.max(np.abs(_from_pcm(b"".join(raw_nhan[-4:])))))
    assert 1950.0 <= raw_sin_peak <= 2050.0

    # Chunk listener (Assist) nhận đã khuếch đại +12 dB (~3.98x).
    assist_sin_rms = _rms(_from_pcm(b"".join(assist_nhan[-4:])))
    raw_sin_rms = _rms(_from_pcm(b"".join(raw_nhan[-4:])))
    ty_le = assist_sin_rms / raw_sin_rms
    assert 3.4 <= ty_le <= 4.4, f"Tỷ lệ Assist/raw={ty_le:.2f} (kỳ vọng ~3.98 ứng với +12 dB)"

    # Gỡ listener hoạt động sạch.
    so_raw_cu = len(raw_nhan)
    so_assist_cu = len(assist_nhan)
    unsub_raw()
    unsub_assist()
    mic.feed_inbound(khung_sin[0])
    assert len(raw_nhan) == so_raw_cu
    assert len(assist_nhan) == so_assist_cu
    mic.note_inbound(False)


# ── Nhóm 3: CongOnThichNghi tổng hợp + độ dài lạ + fallback thuần Python ─────────


def _tao_tin_hieu_cong_on() -> np.ndarray:
    """2 s nền (ù 70 Hz amp 500 + trắng amp 80) + 1 s giọng + 0.15 s nghỉ + 0.5 s giọng + 2 s nền."""
    rng = np.random.default_rng(1234)

    def _nen(giay: float) -> np.ndarray:
        n = int(round(giay * MIC_RATE))
        return _sin_wave(70.0, n, 500.0) + rng.normal(0.0, 80.0, size=n)

    def _giong(giay: float) -> np.ndarray:
        n = int(round(giay * MIC_RATE))
        return (
            _sin_wave(500.0, n, 1700.0)
            + _sin_wave(1000.0, n, 1200.0)
            + _sin_wave(1800.0, n, 600.0)
        )

    return np.concatenate([_nen(2.0), _giong(1.0), _nen(0.15), _giong(0.5), _nen(2.0)])


def _chay_cong_on(pcm_bytes: bytes, buoc_mau: int = 320) -> tuple[np.ndarray, dict]:
    co = CongOnThichNghi(nguong_db=12.0, giam_db=24.0, duoi_ms=350.0)
    buoc_byte = buoc_mau * 2
    out = [co.xu_ly(pcm_bytes[i : i + buoc_byte]) for i in range(0, len(pcm_bytes), buoc_byte)]
    return _from_pcm(b"".join(out)), co.mo_ta()


def test_cong_on_thich_nghi_tong_hop_va_fallback_python():
    x = _tao_tin_hieu_cong_on()
    pcm = _to_pcm(x)
    y_np, mo_ta = _chay_cong_on(pcm, buoc_mau=320)
    assert y_np.size == len(pcm) // 2

    lag = CongOnThichNghi().latency_samples
    assert lag == 160

    def _doan(arr: np.ndarray, t0: float, t1: float, dich: int = 0) -> np.ndarray:
        return arr[int(round(t0 * MIC_RATE)) + dich : int(round(t1 * MIC_RATE)) + dich]

    # 1) Ồn nền sau khi hội tụ giảm >= 18 dB.
    nen_vao_1 = _rms_db(_doan(x, 1.0, 1.9, 0))
    nen_ra_1 = _rms_db(_doan(y_np, 1.0, 1.9, lag))
    nen_vao_2 = _rms_db(_doan(x, 4.5, 5.5, 0))
    nen_ra_2 = _rms_db(_doan(y_np, 4.5, 5.5, lag))
    assert nen_vao_1 - nen_ra_1 >= 18.0, f"Nền 1 giảm chỉ {nen_vao_1 - nen_ra_1:.2f} dB"
    assert nen_vao_2 - nen_ra_2 >= 18.0, f"Nền 2 giảm chỉ {nen_vao_2 - nen_ra_2:.2f} dB"

    # 2) Giọng nói giữ mức (lệch <= 1.5 dB, căn trễ 160 mẫu).
    giong_vao = _rms_db(_doan(x, 2.1, 2.9, 0))
    giong_ra = _rms_db(_doan(y_np, 2.1, 2.9, lag))
    assert abs(giong_ra - giong_vao) <= 1.5, f"Lệch giọng {giong_ra - giong_vao:+.2f} dB"

    # 3) 50 ms đầu câu không bị cắt cụt.
    dau_vao = _rms(_doan(x, 2.00, 2.05, 0))
    dau_ra = _rms(_doan(y_np, 2.00, 2.05, lag))
    assert dau_ra >= 0.70 * dau_vao, f"Đầu câu bị cắt: {dau_ra / dau_vao:.2%}"
    assert abs(_rms_db(_doan(y_np, 2.00, 2.05, lag)) - _rms_db(_doan(x, 2.00, 2.05, 0))) <= 3.0

    # 4) Khoảng nghỉ 0.15 s (< 350 ms hangover) vẫn giữ cổng mở (cao hơn hẳn nền đóng cổng).
    nghi_ra = _rms(_doan(y_np, 3.02, 3.13, lag))
    nen_dong = _rms(_doan(y_np, 4.5, 5.5, lag))
    assert nghi_ra > nen_dong * 3.0, (
        f"Hangover không giữ mở ở nghỉ 0.15 s: nghi={nghi_ra:.1f}, nen_dong={nen_dong:.1f}"
    )

    for k in ("bat", "nen_db", "dang_mo", "ty_le_mo", "khung_mo", "tong_khung"):
        assert k in mo_ta
    assert mo_ta["bat"] is True and 0.0 < mo_ta["ty_le_mo"] < 1.0

    # 5) Độ dài đầu ra luôn bằng len(pcm) // 2 * 2 với mọi kích thước khúc.
    co_len = CongOnThichNghi()
    for sz in (2048, 320, 321, 1, 3, 0):
        khuc = b"" if sz == 0 else pcm[:sz]
        ra = co_len.xu_ly(khuc)
        assert len(ra) == (len(khuc) // 2) * 2, f"Sai độ dài với sz={sz}: {len(ra)}"
    assert co_len.process(b"") == b""
    co_len.reset()

    # 6) Nhánh thuần Python (np = None) cho kết quả sát nhánh numpy và không lỗi.
    orig_np = cong_on_mod.np
    try:
        cong_on_mod.np = None
        y_py, _ = _chay_cong_on(pcm, buoc_mau=320)
    finally:
        cong_on_mod.np = orig_np

    assert y_py.size == y_np.size
    for t0, t1 in ((1.0, 1.9), (2.1, 2.9), (4.5, 5.5)):
        d_np = _rms_db(_doan(y_np, t0, t1, lag))
        d_py = _rms_db(_doan(y_py, t0, t1, lag))
        assert abs(d_py - d_np) <= 1.0, f"Lệch numpy vs python ở [{t0}..{t1}]: {d_py - d_np:+.2f} dB"


# ── Nhóm 4: Thứ tự gain -> AEC -> NS -> CongOn -> GhiMauVong trong R1Duplex ─────


async def test_song_cong_thu_tu_gain_aec_ns_cong_on_va_ghi_mau():
    # (a) Kiểm thuộc tính + GhiMauVong nhận mic_sau đã qua AEC + NS + CongOn.
    with tempfile.TemporaryDirectory() as tmp_dir:
        hass = _FakeHass(tmp_dir)
        mic = R1Mic("127.0.0.1", 8765)
        mic._connected = True
        mic.set_gain(12.0)
        mic.set_dsp(NoiseSettings(enabled=True, strength_db=12.0, voice_db=4.0))
        talk = R1Talk(hass, mic, None)
        playback = R1Playback("127.0.0.1", 9)
        st = DuplexSettings(
            vad_threshold=0.0,
            aec=True,
            engine="nang_cao",
            vong_tre=False,
            mic_gain_db=6.0,
            cong_on=True,
            ghi_mau=True,
        )
        d = R1Duplex(hass, talk, mic, playback, st)
        nhan: list[bytes] = []
        d.add_audio_listener(nhan.append)

        # Theo dõi thứ tự gọi giữa AEC, NS và CongOn mà không phụ thuộc tên thuộc tính nội bộ.
        su_kien: list[tuple[str, bytes, bytes]] = []
        aec_goc = KhuVongFdaf.xu_ly
        ns_np_goc = NoiseSuppressorNp.process
        ns_py_goc = NoiseSuppressor.process
        speex_goc = SpeexMic.process
        co_goc = CongOnThichNghi.xu_ly

        def _boc_aec(self, pcm: bytes) -> bytes:
            out = aec_goc(self, pcm)
            su_kien.append(("aec", pcm, out))
            return out

        def _tao_boc_ns(goc):
            def _boc(self, pcm: bytes) -> bytes:
                out = goc(self, pcm)
                if self is d._ns:
                    su_kien.append(("ns", pcm, out))
                return out

            return _boc

        def _boc_co(self, pcm: bytes, nen_tham_chieu: bytes | None = None) -> bytes:
            out = co_goc(self, pcm, nen_tham_chieu=nen_tham_chieu)
            su_kien.append(("cong_on", pcm, out))
            return out

        try:
            KhuVongFdaf.xu_ly = _boc_aec
            NoiseSuppressorNp.process = _tao_boc_ns(ns_np_goc)
            NoiseSuppressor.process = _tao_boc_ns(ns_py_goc)
            SpeexMic.process = _tao_boc_ns(speex_goc)
            CongOnThichNghi.xu_ly = _boc_co

            await d.async_start("thu-thu-tu")
            attrs = d.as_attributes()
            assert attrs["khu_on_song_cong"] is True
            assert isinstance(attrs["cong_on"], dict) and attrs["cong_on"]["bat"] is True

            rng = np.random.default_rng(99)
            mau = 320  # 20 ms
            khung_1 = _to_pcm(rng.normal(0.0, 200.0, size=mau))
            khung_2 = _to_pcm(_sin_wave(1000.0, mau, 2500.0))
            mic.feed_inbound(khung_1)
            mic.feed_inbound(khung_2)

            # Kiểm thứ tự từng khung: aec -> ns -> cong_on, và NS không chạy trước AEC.
            ten_chuoi = [e[0] for e in su_kien]
            assert ten_chuoi == ["aec", "ns", "cong_on", "aec", "ns", "cong_on"], ten_chuoi
            for i in (0, 3):
                assert su_kien[i + 1][1] == su_kien[i][2], "NS phải nhận đầu ra của AEC"
                assert su_kien[i + 2][1] == su_kien[i + 1][2], "CongOn phải nhận đầu ra của NS"

            # Kiểm GhiMauVong ghi mic_sau đã qua đủ AEC + NS + CongOn.
            assert d._gm is not None
            dau_ra_cuoi = su_kien[2][2] + su_kien[5][2]
            assert len(d._gm._mic_sau) == len(dau_ra_cuoi)
            assert bytes(d._gm._mic_sau) == dau_ra_cuoi
            assert bytes(d._gm._mic_sau) != bytes(d._gm._mic_tho)
            assert b"".join(nhan) == dau_ra_cuoi
        finally:
            KhuVongFdaf.xu_ly = aec_goc
            NoiseSuppressorNp.process = ns_np_goc
            NoiseSuppressor.process = ns_py_goc
            SpeexMic.process = speex_goc
            CongOnThichNghi.xu_ly = co_goc
            if d._gm is not None:
                d._gm.dang_ghi = False
                d._gm.da_luu = True
            d.end("xong")
            await d.async_settle()

    # (b) Duplex dùng mic_gain_db=6.0 (~2x), KHÔNG dùng gain 12.0 (~4x) của Assist.
    hass_b = _FakeHass()
    mic_b = R1Mic("127.0.0.1", 8765)
    mic_b._connected = True
    mic_b.set_gain(12.0)
    mic_b.set_dsp(NoiseSettings(enabled=False))
    d_b = R1Duplex(
        hass_b,
        R1Talk(hass_b, mic_b, None),
        mic_b,
        R1Playback("127.0.0.1", 9),
        DuplexSettings(
            vad_threshold=0.0,
            aec=False,
            vong_tre=False,
            mic_gain_db=6.0,
            cong_on=False,
        ),
    )
    nhan_b: list[bytes] = []
    d_b.add_audio_listener(nhan_b.append)
    await d_b.async_start("thu-gain-6db")
    try:
        khuc_sin = _to_pcm(_sin_wave(1000.0, 1024, 2000.0))
        mic_b.feed_inbound(khuc_sin)
        rms_vao = _rms(_from_pcm(khuc_sin))
        rms_ra = _rms(_from_pcm(b"".join(nhan_b)))
        ty_le = rms_ra / rms_vao
        assert 1.85 <= ty_le <= 2.15, f"Duplex phải dùng +6 dB (~2.0x), nhận được {ty_le:.2f}x"
    finally:
        d_b.end("xong")
        await d_b.async_settle()


# ── Nhóm 5: Kiểm chứng trên mẫu thật mau-that/ và so sánh giảm 6 dB ─────────────


def test_mau_that_khu_on_va_so_sanh_gain():
    mau_dir = _ROOT / "mau-that"
    ref_path = mau_dir / "ref.wav"
    mic_path = mau_dir / "mic_tho.wav"
    if not ref_path.is_file() or not mic_path.is_file():
        _skip("thiếu mau-that/ref.wav hoặc mau-that/mic_tho.wav")
        return

    ref_arr = _doc_wav(ref_path)
    mic_arr = _doc_wav(mic_path)
    n = min(ref_arr.size, mic_arr.size)
    ref_arr = ref_arr[:n]
    mic_arr = mic_arr[:n]

    khung = 320  # 20 ms
    clock_val = [0.0]
    aec = KhuVongFdaf(clock=lambda: clock_val[0], tre_ban_dau_ms=420)
    ns = NoiseSuppressorNp(NoiseSettings(enabled=True, strength_db=12.0, voice_db=4.0))
    cong_on = CongOnThichNghi(nguong_db=12.0, giam_db=24.0, duoi_ms=350.0)

    out_chunks: list[np.ndarray] = []
    for i in range(0, n, khung):
        clock_val[0] = i / MIC_RATE
        aec.day_ref(ref_arr[i : i + khung].tobytes())
        sau_aec_b = aec.xu_ly(mic_arr[i : i + khung].tobytes())
        sau_ns_b = ns.process(sau_aec_b)
        sau_co_b = cong_on.xu_ly(sau_ns_b, nen_tham_chieu=sau_aec_b)
        out_chunks.append(np.frombuffer(sau_co_b, dtype="<i2"))

    sau_arr = np.concatenate(out_chunks)[:n].astype(np.float64)
    mic_f = mic_arr.astype(np.float64)
    ref_f = ref_arr.astype(np.float64)

    lag = 512 + 256 + 160  # 928 mẫu = 58 ms
    n_can = n - lag

    def _gop(arr: np.ndarray, segs: list[tuple[float, float]], dich: int = 0) -> np.ndarray:
        phan = []
        for t0, t1 in segs:
            s = max(0, int(round(t0 * MIC_RATE)))
            e = min(n_can, int(round(t1 * MIC_RATE)))
            if e > s:
                phan.append(arr[s + dich : e + dich])
        return np.concatenate(phan) if phan else np.zeros(0, dtype=np.float64)

    doan_im = [(32.0, 36.0), (37.5, 40.0), (44.5, 46.0), (49.5, 52.5), (54.0, 55.8)]
    doan_giong = [(40.5, 41.4), (43.0, 43.9), (47.3, 48.9), (56.3, 57.4)]

    nen_tho_db = _rms_db(_gop(mic_f, doan_im, 0))
    nen_sau_db = _rms_db(_gop(sau_arr, doan_im, lag))
    giam_nen_db = nen_tho_db - nen_sau_db
    assert giam_nen_db >= 15.0, f"Giảm nền chỉ đạt {giam_nen_db:.2f} dB (< 15.0 dB)"

    giong_tho_db = _rms_db(_gop(mic_f, doan_giong, 0))
    giong_sau_db = _rms_db(_gop(sau_arr, doan_giong, lag))
    lech_giong_db = giong_sau_db - giong_tho_db
    assert abs(lech_giong_db) <= 1.5, f"Lệch giọng gần quá lớn: {lech_giong_db:+.2f} dB"

    # ERLE vọng thuần (dịch 400 ms, ref im) căn trễ chuỗi 928 mẫu.
    n_frames = n_can // khung
    er = np.sqrt(np.mean(ref_f[: n_frames * khung].reshape(n_frames, khung) ** 2, axis=1))
    em = np.sqrt(np.mean(mic_f[: n_frames * khung].reshape(n_frames, khung) ** 2, axis=1))
    eo = np.sqrt(np.mean(sau_arr[lag : lag + n_frames * khung].reshape(n_frames, khung) ** 2, axis=1))
    er_shift = np.zeros_like(er)
    er_shift[20:] = er[:-20]
    msk_vt = (er_shift > 0.01 * 32768.0) & (er <= 0.01 * 32768.0)
    tu = float(np.sum(em[msk_vt] ** 2))
    mau = max(float(np.sum(eo[msk_vt] ** 2)), 1e-9)
    erle_vt_db = 10.0 * math.log10(tu / mau)
    assert erle_vt_db >= 10.0, f"ERLE vọng thuần chỉ {erle_vt_db:.2f} dB (< 10.0 dB)"

    # So sánh mô phỏng giảm 6 dB (+6 dB thay vì +12 dB): peak và ồn nền giảm đúng 6 dB, dưới trần limiter 29162.
    he_so_giam_6db = 10.0 ** (-6.0 / 20.0)
    mic_giam_6db = mic_f * he_so_giam_6db
    peak_goc = float(np.max(np.abs(mic_f)))
    peak_giam = float(np.max(np.abs(mic_giam_6db)))
    nen_giam_db = _rms_db(_gop(mic_giam_6db, doan_im, 0))
    assert peak_giam < 29162.0, f"Peak sau khi giảm 6 dB vẫn chạm trần limiter: {peak_giam:.1f}"
    assert abs(20.0 * math.log10(peak_giam / peak_goc) - (-6.0)) < 0.2
    assert abs((nen_giam_db - nen_tho_db) - (-6.0)) < 0.2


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
