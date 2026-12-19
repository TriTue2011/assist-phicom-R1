"""Kiểm thử nâng cao cho bộ khử vọng ``KhuVongFdaf`` và bộ ghi mẫu ``GhiMauVong``.

Tự nạp trực tiếp ``khu_vong_fdaf.py`` và ``ghi_mau.py`` bằng ``importlib.util`` nên chạy được
cả dưới ``pytest`` đầy đủ lẫn Python 3.13 độc lập (không cần ``homeassistant`` hay ``voluptuous``).
"""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parent.parent
_COMP = _ROOT / "custom_components" / "r1_speaker"


def _nap_module(ten: str, duong_dan: Path):
    spec = importlib.util.spec_from_file_location(ten, duong_dan)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[ten] = mod
    spec.loader.exec_module(mod)
    return mod


_fdaf_mod = _nap_module("r1_khu_vong_fdaf_standalone", _COMP / "khu_vong_fdaf.py")
_ghi_mau_mod = _nap_module("r1_ghi_mau_standalone", _COMP / "ghi_mau.py")

KhuVongFdaf = _fdaf_mod.KhuVongFdaf
RATE = _fdaf_mod.RATE
N = _fdaf_mod.N
GhiMauVong = _ghi_mau_mod.GhiMauVong
TOI_DA_GIAY = _ghi_mau_mod.TOI_DA_GIAY


# ── Tiện ích tạo tín hiệu tổng hợp giống tiếng nói ──────────────────────────────────────────────

def _giong_gia(n: int, seed: int, amp: float = 3500.0, chu_ky_min: float = 0.12,
               chu_ky_max: float = 0.30, nghi_min: float = 0.02, nghi_max: float = 0.08) -> np.ndarray:
    """Tiếng nói giả: nhiễu lọc băng giọng 300–3400 Hz × đường bao âm tiết."""
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(n).astype(np.float32)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1.0 / RATE)
    X *= ((f > 300.0) & (f < 3400.0)) * (1.0 / np.sqrt(1.0 + (f / 1500.0) ** 2))
    x = np.fft.irfft(X, n).astype(np.float32)
    env = np.zeros(n, dtype=np.float32)
    t = 0
    while t < n:
        seg = int(rng.uniform(chu_ky_min, chu_ky_max) * RATE)
        if t + seg <= n:
            env[t:t + seg] = np.hanning(seg).astype(np.float32)
        else:
            env[t:n] = np.hanning(seg)[:n - t].astype(np.float32)
        t += seg + int(rng.uniform(nghi_min, nghi_max) * RATE)
    y = x * env
    rms = float(np.sqrt(np.mean(y[np.abs(y) > 0] ** 2))) + 1e-9
    return (y / rms * amp).astype(np.float32)


def _ir_phong(seed: int = 4, giay: float = 0.12, muc_vang: float = 0.08) -> np.ndarray:
    """Đáp ứng xung phòng suy giảm mũ −60 dB (RT60), khớp kiểu ``_vang`` trong ``test_nv304_dsp_phim.py``."""
    rng = np.random.default_rng(seed)
    n_ir = int(giay * RATE)
    ir = np.zeros(n_ir, dtype=np.float32)
    ir[0] = 1.0
    if n_ir > 1:
        k = np.arange(1, n_ir, dtype=np.float32)
        ir[1:] = rng.standard_normal(n_ir - 1).astype(np.float32) * np.exp(-6.9 * k / n_ir) * muc_vang
    return ir


def _meo_nhe(x: np.ndarray, he_so_tanh: float = 12000.0, bac2: float = 0.04) -> np.ndarray:
    """Méo phi tuyến nhẹ kiểu loa nhỏ: bão hoà mềm tanh + hài bậc 2 nhỏ."""
    u = np.tanh(x / he_so_tanh).astype(np.float32) * he_so_tanh
    peak = float(np.max(np.abs(u))) + 1e-9
    return (u + bac2 * (u * u) / peak).astype(np.float32)


def _vang_co_dinh(far: np.ndarray, tre_ms: float, he_so: float = 0.9, meo: bool = False,
                  seed_ir: int = 4) -> np.ndarray:
    src = _meo_nhe(far) if meo else far
    e = np.convolve(src, _ir_phong(seed_ir))[:len(far)].astype(np.float32) * he_so
    d = int(round(tre_ms * RATE / 1000.0))
    if d <= 0:
        return e
    if d >= len(far):
        return np.zeros_like(far)
    return np.concatenate([np.zeros(d, dtype=np.float32), e[:len(far) - d]])


def _vang_nhay(far: np.ndarray, tre1_ms: float, tre2_ms: float, tai_giay: float,
               he_so: float = 0.9, seed_ir: int = 4) -> np.ndarray:
    e1 = _vang_co_dinh(far, tre1_ms, he_so=he_so, seed_ir=seed_ir)
    e2 = _vang_co_dinh(far, tre2_ms, he_so=he_so, seed_ir=seed_ir)
    k = int(tai_giay * RATE)
    out = np.empty_like(far)
    out[:k] = e1[:k]
    out[k:] = e2[k:]
    return out


def _vang_troi(far: np.ndarray, tre_dau_ms: float, tre_cuoi_ms: float, he_so: float = 0.9,
               meo: bool = True, seed_ir: int = 4) -> np.ndarray:
    """Vọng qua IR phòng + méo nhẹ với độ trễ trôi tuyến tính từ ``tre_dau_ms`` đến ``tre_cuoi_ms``."""
    src = _meo_nhe(far) if meo else far
    e = np.convolve(src, _ir_phong(seed_ir))[:len(far)].astype(np.float32) * he_so
    n = len(far)
    idx = np.arange(n, dtype=np.float64)
    tre_mau = (tre_dau_ms + (tre_cuoi_ms - tre_dau_ms) * (idx / max(1, n - 1))) * (RATE / 1000.0)
    pos = idx - tre_mau
    ok = (pos >= 0.0) & (pos < n - 1)
    lo = np.floor(pos[ok]).astype(np.int64)
    frac = (pos[ok] - lo).astype(np.float32)
    out = np.zeros(n, dtype=np.float32)
    out[ok] = e[lo] * (1.0 - frac) + e[lo + 1] * frac
    return out


def _chay_dong_bo(mic: np.ndarray, far: np.ndarray, tre_ban_dau_ms: int = 0,
                  chunk: int = 320, theo_doi_erle: bool = False):
    t = [0.0]
    aec = KhuVongFdaf(clock=lambda: t[0], tre_ban_dau_ms=tre_ban_dau_ms)
    out = np.zeros(len(mic), dtype=np.float32)
    min_erle = float("inf")
    for i in range(0, len(mic) - chunk + 1, chunk):
        t[0] = i / RATE
        aec.day_ref(np.round(np.clip(far[i:i + chunk], -32768, 32767)).astype("<i2").tobytes())
        pcm_in = np.round(np.clip(mic[i:i + chunk], -32768, 32767)).astype("<i2").tobytes()
        pcm_out = aec.xu_ly(pcm_in)
        out[i:i + chunk] = np.frombuffer(pcm_out, dtype="<i2").astype(np.float32)
        if theo_doi_erle and aec.erle_db < min_erle:
            min_erle = aec.erle_db
    if theo_doi_erle:
        return out, aec, min_erle
    return out, aec


def _erle_db(mic: np.ndarray, out: np.ndarray, giay_dau: float, giay_cuoi: float) -> float:
    a, b = int(giay_dau * RATE), int(giay_cuoi * RATE)
    pm = float(np.mean(mic[a:b] ** 2)) + 1e-9
    po = float(np.mean(out[a:b] ** 2)) + 1e-9
    return 10.0 * math.log10(pm / po)


def _ti_le_nang_luong_va_corr(ref_sig: np.ndarray, out: np.ndarray, giay_dau: float,
                              giay_cuoi: float, max_lag: int = 1024) -> tuple[float, float]:
    """Căn trễ cố định của bộ lọc rồi tính (out_energy / ref_energy, correlation)."""
    a, b = int(giay_dau * RATE), int(giay_cuoi * RATE)
    r = ref_sig[a:b]
    norm_r = float(np.linalg.norm(r)) + 1e-9
    best_lag = 0
    best_corr = -1.0
    for lag in range(0, min(max_lag, len(out) - b), 16):
        o = out[a + lag:b + lag]
        c = float(np.dot(r, o)) / (norm_r * (float(np.linalg.norm(o)) + 1e-9))
        if c > best_corr:
            best_corr = c
            best_lag = lag
    o_best = out[a + best_lag:b + best_lag]
    e_ratio = float(np.mean(o_best ** 2)) / (float(np.mean(r ** 2)) + 1e-9)
    return e_ratio, best_corr


def _ghi_wav_i16(duong_dan: Path, sig: np.ndarray) -> None:
    with wave.open(str(duong_dan), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(np.round(np.clip(sig, -32768, 32767)).astype("<i2").tobytes())


# ── 9 kịch bản kiểm thử ─────────────────────────────────────────────────────────────────────────

def test_khong_bao_gio_erle_am_khi_sai_tre_hoac_nhay_tre():
    """Sai trễ ban đầu (1500 → 500 ms) và nhảy trễ đột ngột (400 → 900 ms lúc 8 s):
    ERLE không bao giờ âm (< -0.5 dB), công suất ra không vượt 1.15× mic và hồi phục ≥ 25 dB."""
    # Trường hợp A: sai trễ ban đầu 1500 ms trong khi vọng thật ở 500 ms
    n_a = 18 * RATE
    far_a = _giong_gia(n_a, seed=101)
    noise_a = np.random.default_rng(102).standard_normal(n_a).astype(np.float32) * 8.0
    mic_a = _vang_co_dinh(far_a, tre_ms=500, he_so=0.9) + noise_a
    out_a, aec_a, min_erle_a = _chay_dong_bo(mic_a, far_a, tre_ban_dau_ms=1500, theo_doi_erle=True)
    assert min_erle_a >= -0.5, f"sai tre ban dau: min_erle={min_erle_a:.2f} dB"
    # Cửa sổ 0.5 s trượt (căn trễ cố định 2*N = 512 mẫu của bộ khử vọng): không bao giờ khuếch đại quá 1.05× năng lượng mic
    win = RATE // 2
    max_ratio_a = 0.0
    for i in range(int(0.5 * RATE), n_a - win - 2 * N, win // 2):
        pm = float(np.mean(mic_a[i:i + win] ** 2))
        if pm > 400.0:
            max_ratio_a = max(max_ratio_a, float(np.mean(out_a[i + 2 * N:i + 2 * N + win] ** 2)) / pm)
    assert max_ratio_a <= 1.05, f"sai tre ban dau: max_ratio={max_ratio_a:.3f}"
    erle_a = _erle_db(mic_a, out_a, 12.0, 17.5)
    assert erle_a >= 25.0, f"sai tre ban dau khong hoi phuc: erle={erle_a:.2f} dB, delay={aec_a.delay*1000/RATE:.1f} ms"

    # Trường hợp B: nhảy trễ đột ngột 400 → 900 ms tại 8 s
    n_b = 20 * RATE
    far_b = _giong_gia(n_b, seed=103)
    noise_b = np.random.default_rng(104).standard_normal(n_b).astype(np.float32) * 8.0
    mic_b = _vang_nhay(far_b, tre1_ms=400, tre2_ms=900, tai_giay=8.0, he_so=0.9) + noise_b
    out_b, aec_b, min_erle_b = _chay_dong_bo(mic_b, far_b, tre_ban_dau_ms=0, theo_doi_erle=True)
    assert min_erle_b >= -0.5, f"nhay tre: min_erle={min_erle_b:.2f} dB"
    max_ratio_b = 0.0
    for i in range(int(7.0 * RATE), int(12.0 * RATE), win // 2):
        pm = float(np.mean(mic_b[i:i + win] ** 2))
        if pm > 400.0:
            max_ratio_b = max(max_ratio_b, float(np.mean(out_b[i + 2 * N:i + 2 * N + win] ** 2)) / pm)
    assert max_ratio_b <= 1.05, f"nhay tre qua do: max_ratio={max_ratio_b:.3f}"
    erle_b = _erle_db(mic_b, out_b, 14.5, 19.5)
    assert erle_b >= 25.0, f"nhay tre khong hoi phuc: erle={erle_b:.2f} dB, delay={aec_b.delay*1000/RATE:.1f} ms"


def test_khong_phat_tan_khi_ref_im_lang_hoac_mic_khong_tuong_quan():
    """ref=0 trả nguyên mic; loa kêu nhưng mic không tương quan vẫn giữ ≥ 85% năng lượng, corr ≥ 0.95."""
    n = 10 * RATE
    near = _giong_gia(n, seed=201, amp=3000.0)

    # A) ref hoàn toàn im lặng
    zero_far = np.zeros(n, dtype=np.float32)
    out_z, aec_z = _chay_dong_bo(near, zero_far)
    e_z, c_z = _ti_le_nang_luong_va_corr(near, out_z, 2.0, 9.5)
    assert aec_z.ref_rms == 0.0
    assert e_z >= 0.99 and c_z >= 0.99, f"ref=0: energy={e_z:.4f}, corr={c_z:.4f}"

    # B) loa đang phát nhưng mic chỉ có tiếng người không tương quan
    far = _giong_gia(n, seed=202, amp=3500.0)
    out_u, aec_u, min_erle_u = _chay_dong_bo(near, far, theo_doi_erle=True)
    e_u, c_u = _ti_le_nang_luong_va_corr(near, out_u, 2.0, 9.5)
    assert e_u >= 0.85, f"uncorrelated energy={e_u:.4f}"
    assert c_u >= 0.95, f"uncorrelated corr={c_u:.4f}"
    assert min_erle_u >= -0.5, f"uncorrelated min_erle={min_erle_u:.2f} dB"


def test_khong_sup_bo_loc_o_thung_am_tiet():
    """Hồi quy lỗi cũ ``W *= 0.5`` ở thung âm tiết: giữ ERLE ≥ 25 dB sau 150+ khối."""
    n = 18 * RATE
    far = _giong_gia(n, seed=301, amp=3500.0, chu_ky_min=0.14, chu_ky_max=0.22,
                     nghi_min=0.10, nghi_max=0.22)
    noise = np.random.default_rng(302).standard_normal(n).astype(np.float32) * 8.0
    mic = _vang_co_dinh(far, tre_ms=470, he_so=0.95) + noise
    out, aec = _chay_dong_bo(mic, far)
    # 150 khối = 150 * 256 / 16000 = 2.4 s; kiểm tra sau khi hội tụ qua nhiều thung âm tiết
    erle = _erle_db(mic, out, 8.0, 17.5)
    assert erle >= 25.0, f"erle={erle:.2f} dB, dat_lai={aec.dat_lai}"
    assert aec.dat_lai == 0, f"bo loc bi dat lai {aec.dat_lai} lan"
    assert aec.erle_db >= 25.0, f"chan doan erle_db={aec.erle_db:.2f} dB"


def test_vong_tre_troi_450_750ms_meo_nhe_dat_erle_25db():
    """Vọng trễ trôi 450 → 750 ms + IR phòng + méo phi tuyến nhẹ: ERLE ≥ 25 dB, vọng dư < 0.35%."""
    n = 30 * RATE
    far = _giong_gia(n, seed=401, amp=3500.0)
    noise = np.random.default_rng(402).standard_normal(n).astype(np.float32) * 6.0
    mic = _vang_troi(far, tre_dau_ms=450, tre_cuoi_ms=750, he_so=0.9, meo=True, seed_ir=4) + noise
    out, aec = _chay_dong_bo(mic, far)
    a, b = int(16.0 * RATE), int(29.0 * RATE)
    pm = float(np.mean(mic[a:b] ** 2)) + 1e-9
    po = float(np.mean(out[a:b] ** 2)) + 1e-9
    erle = 10.0 * math.log10(pm / po)
    res_ratio = po / pm
    delay_ms = aec.delay * 1000.0 / RATE
    assert erle >= 25.0, f"drift erle={erle:.2f} dB, delay_ms={delay_ms:.1f}"
    assert res_ratio < 0.0035, f"drift res_ratio={res_ratio:.5f}"
    assert delay_ms >= 680.0, f"delay chua bam toi 740 ms: {delay_ms:.1f} ms"


def test_noi_chen_khi_tre_troi_450_750ms_giu_90_phan_tram_nang_luong():
    """Nói chen khi độ trễ đang trôi 450 → 750 ms + méo nhẹ: giữ ≥ 90% năng lượng người nhà."""
    n = 30 * RATE
    far = _giong_gia(n, seed=501, amp=3500.0)
    near = np.zeros(n, dtype=np.float32)
    near[18 * RATE:27 * RATE] = _giong_gia(9 * RATE, seed=502, amp=3000.0)
    noise = np.random.default_rng(503).standard_normal(n).astype(np.float32) * 6.0
    mic = _vang_troi(far, tre_dau_ms=450, tre_cuoi_ms=750, he_so=0.9, meo=True, seed_ir=4) + near + noise
    out, _ = _chay_dong_bo(mic, far)
    e_ratio, corr = _ti_le_nang_luong_va_corr(near, out, 19.0, 26.5)
    assert e_ratio >= 0.90, f"drift double-talk energy={e_ratio:.4f}, corr={corr:.4f}"


def test_co_dinh_500ms_meo_nhe_va_noi_chen():
    """Trễ cố định 500 ms + IR phòng + méo nhẹ: echo-only ERLE ≥ 25 dB, nói chen giữ ≥ 90% và corr ≥ 0.85."""
    n = 24 * RATE
    far = _giong_gia(n, seed=601, amp=3500.0)
    near = np.zeros(n, dtype=np.float32)
    near[14 * RATE:22 * RATE] = _giong_gia(8 * RATE, seed=602, amp=3000.0)
    noise = np.random.default_rng(603).standard_normal(n).astype(np.float32) * 6.0
    mic = _vang_co_dinh(far, tre_ms=500, he_so=0.9, meo=True, seed_ir=4) + near + noise
    out, _ = _chay_dong_bo(mic, far)
    erle_echo = _erle_db(mic, out, 7.0, 13.5)
    e_ratio, corr = _ti_le_nang_luong_va_corr(near, out, 15.0, 21.5)
    assert erle_echo >= 25.0, f"fixed 500ms erle={erle_echo:.2f} dB"
    assert e_ratio >= 0.90, f"fixed 500ms double-talk energy={e_ratio:.4f}"
    assert corr >= 0.85, f"fixed 500ms double-talk corr={corr:.4f}"


def test_comfort_noise_khong_cat_cut_im_lang_tuyet_doi():
    """Có nền ồn phòng ~25 RMS: đầu ra sau triệt vọng vẫn còn CNG dịu (1 < RMS < 40) và ERLE ≥ 25 dB."""
    n = 18 * RATE
    far = _giong_gia(n, seed=701, amp=4000.0)
    far[:int(1.5 * RATE)] = 0.0  # khoảng nền yên để bộ ước lượng ồn nền đo đúng mức ~25 RMS
    noise = np.random.default_rng(702).standard_normal(n).astype(np.float32) * 25.0
    mic = _vang_co_dinh(far, tre_ms=450, he_so=1.0, seed_ir=4) + noise
    out, _ = _chay_dong_bo(mic, far)
    erle = _erle_db(mic, out, 9.0, 17.5)
    out_rms = float(np.sqrt(np.mean(out[9 * RATE:int(17.5 * RATE)] ** 2)))
    assert erle >= 25.0, f"cng erle={erle:.2f} dB"
    assert 1.0 < out_rms < 40.0, f"cng rms={out_rms:.2f}"


def test_chan_doan_day_du_erle_tre_ty_le_triet_vong_du():
    """Kiểm tra đủ trường chẩn đoán khi hội tụ sạch."""
    n = 18 * RATE
    far = _giong_gia(n, seed=801, amp=3500.0)
    noise = np.random.default_rng(802).standard_normal(n).astype(np.float32) * 6.0
    mic = _vang_co_dinh(far, tre_ms=500, he_so=0.9, seed_ir=4) + noise
    _, aec = _chay_dong_bo(mic, far)
    assert aec.erle_db >= 25.0, f"erle_db={aec.erle_db:.2f}"
    assert abs(aec.delay * 1000.0 / RATE - 500.0) <= 30.0, f"delay_ms={aec.delay * 1000.0 / RATE:.1f}"
    assert 0.3 < aec.ty_le_triet <= 1.0, f"ty_le_triet={aec.ty_le_triet:.3f}"
    assert aec.vong_du_db < -40.0, f"vong_du_db={aec.vong_du_db:.2f}"
    assert aec.res_db > 5.0, f"res_db={aec.res_db:.2f}"
    assert aec.dat_lai == 0, f"dat_lai={aec.dat_lai}"


def test_ghi_mau_wav_gioi_han_60s_va_do_offline():
    """GhiMauVong ghi 3 WAV 16 kHz mono, trần 60 s, xoá RAM sau khi lưu, idempotent;
    và tools/do_khu_vong.py đo offline đúng cả qua import lẫn CLI --json."""
    with tempfile.TemporaryDirectory() as tmp:
        tm = Path(tmp) / "mau"
        t = [0.0]
        gm = GhiMauVong(tm, toi_da_giay=TOI_DA_GIAY, clock=lambda: t[0])
        khuc_1s = np.full(RATE, 1000, dtype="<i2").tobytes()
        khuc_sau_1s = np.full(RATE, 200, dtype="<i2").tobytes()
        hit_cap = False
        for i in range(65):
            t[0] = float(i)
            gm.ghi_ref(khuc_1s)
            if gm.ghi_mic(khuc_1s, khuc_sau_1s):
                hit_cap = True
        assert hit_cap is True
        assert gm.dang_ghi is False
        assert gm.giay == TOI_DA_GIAY

        p1 = gm.luu_dong_bo()
        assert p1 == str(tm)
        assert gm.da_luu is True
        # Đã giải phóng RAM nhưng giữ nguyên thời lượng đã ghi
        assert len(gm._ref) == 0 and len(gm._mic_tho) == 0 and len(gm._mic_sau) == 0
        assert gm.giay == TOI_DA_GIAY
        # Idempotent
        assert gm.luu_dong_bo() == p1

        for ten in ("ref.wav", "mic_tho.wav", "mic_sau.wav"):
            wav_path = tm / ten
            assert wav_path.exists()
            with wave.open(str(wav_path), "rb") as wf:
                assert wf.getnchannels() == 1
                assert wf.getsampwidth() == 2
                assert wf.getframerate() == RATE
                assert wf.getnframes() == int(TOI_DA_GIAY * RATE)

        # Kiểm thử tools/do_khu_vong.py cả qua import lẫn CLI --json
        tool_path = _ROOT / "tools" / "do_khu_vong.py"
        do_mod = _nap_module("r1_do_khu_vong_standalone", tool_path)
        n = 16 * RATE
        far = _giong_gia(n, seed=901, amp=3500.0)
        mic = _vang_co_dinh(far, tre_ms=500, he_so=0.9, seed_ir=4) + (
            np.random.default_rng(902).standard_normal(n).astype(np.float32) * 6.0
        )
        ref_wav = Path(tmp) / "ref_do.wav"
        mic_wav = Path(tmp) / "mic_do.wav"
        _ghi_wav_i16(ref_wav, far)
        _ghi_wav_i16(mic_wav, mic)

        kq = do_mod.do_wav(ref_wav, mic_wav)
        assert isinstance(kq, dict)
        assert kq["erle_db"] >= 25.0, kq

        proc = subprocess.run(
            [sys.executable, str(tool_path), str(ref_wav), str(mic_wav), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        for key in ("erle_db", "tre_ms_cuoi", "tre_ms_min", "tre_ms_max", "ty_le_triet", "vong_du_db", "res_db", "dat_lai"):
            assert key in data, f"thieu khoa {key} trong JSON: {data}"
        assert data["erle_db"] >= 25.0, data


if __name__ == "__main__":
    cac_ham = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    loi = 0
    for fn in cac_ham:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as exc:
            loi += 1
            print(f"FAIL {fn.__name__}: {exc}")
    sys.exit(1 if loi else 0)
