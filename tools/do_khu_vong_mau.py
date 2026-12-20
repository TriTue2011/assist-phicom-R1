#!/usr/bin/env python3
"""Đo bộ khử vọng ``KhuVongFdaf`` offline trên thư mục mẫu thật (``ref.wav``, ``mic_tho.wav``, tuỳ chọn ``mic_sau.wav``).

Nạp trực tiếp ``custom_components/r1_speaker/khu_vong_fdaf.py`` bằng ``importlib``
để chạy độc lập, không cần cài Home Assistant.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import sys
import types
import wave

import numpy as np

_R1_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "r1_speaker"
_MODULE_PATH = _R1_DIR / "khu_vong_fdaf.py"


def _tai_khu_vong():
    if not _MODULE_PATH.is_file():
        raise FileNotFoundError(f"Không tìm thấy mô-đun khử vọng: {_MODULE_PATH}")
    spec = importlib.util.spec_from_file_location("khu_vong_fdaf_standalone", _MODULE_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Không tạo được spec nạp mô-đun: {_MODULE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_MOD = _tai_khu_vong()
KhuVongFdaf = _MOD.KhuVongFdaf
RATE = int(_MOD.RATE)


def _tai_module_trong_goi(ten_ngan: str):
    """Nạp mô-đun trong gói ``custom_components.r1_speaker`` qua ``importlib`` mà không chạy ``__init__.py``."""
    ten_day_du = f"custom_components.r1_speaker.{ten_ngan}"
    if ten_day_du in sys.modules:
        return sys.modules[ten_day_du]
    root = _R1_DIR.parent.parent
    if "custom_components" not in sys.modules:
        cc = types.ModuleType("custom_components")
        cc.__path__ = [str(root / "custom_components")]
        sys.modules["custom_components"] = cc
    if "custom_components.r1_speaker" not in sys.modules:
        pkg = types.ModuleType("custom_components.r1_speaker")
        pkg.__path__ = [str(_R1_DIR)]
        sys.modules["custom_components.r1_speaker"] = pkg
    mod_path = _R1_DIR / f"{ten_ngan}.py"
    if not mod_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy mô-đun: {mod_path}")
    spec = importlib.util.spec_from_file_location(ten_day_du, mod_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Không tạo được spec nạp mô-đun: {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[ten_day_du] = mod
    spec.loader.exec_module(mod)
    return mod


def _tai_khu_on():
    _tai_module_trong_goi("const")
    ns_mod = _tai_module_trong_goi("noise_suppress")
    co_mod = _tai_module_trong_goi("cong_on")
    return ns_mod, co_mod


KHUNG_MS = 20
KHUNG = int(RATE * KHUNG_MS / 1000)          # 320 mẫu / khung 20 ms
KHUNG_S = KHUNG / RATE                       # 0.02 s
NGUONG_REF = 0.01 * 32768.0                  # 327.68 (khớp mau-that/do_r1_claude.py)
SHIFT_VONG_THUAN = 20                        # dịch 400 ms (20 khung 20 ms)
MIN_CUM_VONG_THUAN = 10                      # cụm >= 0.2 s (10 khung)
TRE_BAN_DAU_MAC_DINH_MS = 420                # khớp song_cong.AEC_TRE_BAN_DAU_MS
TRE_MIN_CONG_MS = 350.0
TRE_MAX_CONG_MS = 500.0
CONG_TRE_PCT = 90.0
CONG_ERLE_DB = 10.0

# Độ trễ chuỗi khử ồn xa: AEC 512 (32 ms) + NS 256 (16 ms) + CongOn 160 (10 ms) = 928 mẫu (58 ms).
LATENCY_AEC_SAMPLES = 512
LATENCY_NS_SAMPLES = 256
LATENCY_CONG_ON_SAMPLES = 160
LATENCY_KHU_ON_SAMPLES = LATENCY_AEC_SAMPLES + LATENCY_NS_SAMPLES + LATENCY_CONG_ON_SAMPLES
NS_STRENGTH_DB = 12.0
NS_VOICE_DB = 4.0
CONG_ON_NGUONG_DB = 12.0
CONG_ON_GIAM_DB = 24.0
CONG_ON_DUOI_MS = 350.0
CONG_GIAM_NEN_DB = 15.0
CONG_LECH_GIONG_DB = 2.0

DOAN_KHONG_AI_NOI = [(32.0, 36.0), (37.5, 40.0), (44.5, 46.0), (49.5, 52.5), (54.0, 55.8)]
DOAN_GIONG_GAN = [(40.5, 41.4), (43.0, 43.9), (47.3, 48.9), (56.3, 57.4)]
DOAN_DAU_CAU = [(40.45, 40.70), (42.85, 43.15), (47.10, 47.40), (56.25, 56.55)]


def doc_wav_mono16k(path: str | Path) -> np.ndarray:
    """Đọc file WAV PCM16 không nén, mono, 16 kHz thành mảng 1-D ``int16``."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy file WAV: {p}")
    try:
        with wave.open(str(p), "rb") as wf:
            comptype = wf.getcomptype()
            sampwidth = wf.getsampwidth()
            nchannels = wf.getnchannels()
            rate = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
    except wave.Error as exc:
        raise ValueError(f"File WAV không hợp lệ ({p}): {exc}") from exc

    if comptype != "NONE":
        raise ValueError(f"Chỉ hỗ trợ WAV PCM không nén ({p}), nhận được: {comptype}")
    if sampwidth != 2:
        raise ValueError(
            f"Chỉ hỗ trợ WAV PCM16 (2 byte/mẫu) ({p}), nhận được: {sampwidth} byte/mẫu"
        )
    if nchannels != 1:
        raise ValueError(f"Chỉ hỗ trợ WAV mono (1 kênh) ({p}), nhận được: {nchannels} kênh")
    if rate != RATE:
        raise ValueError(
            f"Chỉ hỗ trợ tần số lấy mẫu {RATE} Hz (16 kHz) ({p}), nhận được: {rate} Hz"
        )

    return np.ascontiguousarray(np.frombuffer(raw, dtype="<i2"), dtype="<i2")


def ghi_wav(path: str | Path, pcm: np.ndarray, rate: int = RATE) -> None:
    """Ghi mảng 1-D PCM16 thành file WAV mono."""
    if rate <= 0:
        raise ValueError(f"Tần số lấy mẫu không hợp lệ: {rate}")
    arr = np.asarray(pcm).reshape(-1)
    if np.issubdtype(arr.dtype, np.floating):
        arr = np.clip(np.round(arr), -32768, 32767)
    elif arr.dtype != np.dtype("<i2"):
        arr = np.clip(arr, -32768, 32767)
    arr = np.ascontiguousarray(arr, dtype="<i2")

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(rate))
        wf.writeframes(arr.tobytes())


def _khung_rms(pcm: np.ndarray, n_frames: int) -> np.ndarray:
    """Tính RMS từng khung 20 ms (thang PCM16 float64)."""
    x = pcm[: n_frames * KHUNG].astype(np.float64).reshape(n_frames, KHUNG)
    return np.sqrt(np.mean(x * x, axis=1))


def _erle_db(em_sel: np.ndarray, eo_sel: np.ndarray) -> float:
    """Tính ERLE (dB) theo tỷ lệ tổng năng lượng ``em`` / ``eo``."""
    if em_sel.size == 0:
        return 0.0
    tu = float(np.sum(em_sel * em_sel))
    if tu <= 0.0:
        return 0.0
    mau = max(float(np.sum(eo_sel * eo_sel)), 1e-9)
    return 10.0 * math.log10(tu / mau)


def _rms_dbfs(x: np.ndarray) -> float:
    """Tính mức RMS theo dBFS (so với 32768)."""
    if x.size == 0:
        return -120.0
    xf = x.astype(np.float64)
    rms = float(np.sqrt(np.mean(xf * xf)))
    return 20.0 * math.log10(max(rms, 1e-9) / 32768.0)


def _lay_cac_doan(
    arr: np.ndarray,
    doan: list[tuple[float, float]],
    *,
    dich_mau: int = 0,
    gioi_han_goc: int | None = None,
) -> np.ndarray:
    """Cắt và nối các đoạn thời gian (giây), tự cắt/bỏ qua nếu dữ liệu ngắn hơn."""
    n_goc = arr.size - dich_mau if gioi_han_goc is None else min(gioi_han_goc, arr.size - dich_mau)
    if n_goc <= 0:
        return np.zeros(0, dtype=arr.dtype)
    phan: list[np.ndarray] = []
    for t0_s, t1_s in doan:
        s = max(0, int(round(t0_s * RATE)))
        e = min(n_goc, int(round(t1_s * RATE)))
        if e > s:
            phan.append(arr[s + dich_mau : e + dich_mau])
    if not phan:
        return np.zeros(0, dtype=arr.dtype)
    return np.concatenate(phan)


def _chay_khu_on(
    ref_arr: np.ndarray,
    mic_arr: np.ndarray,
    aec_out_arr: np.ndarray,
) -> tuple[dict, np.ndarray]:
    """Chạy tiếp ``NoiseSuppressorNp -> CongOnThichNghi`` trên đầu ra AEC và đo chỉ số khử ồn."""
    ns_mod, co_mod = _tai_khu_on()
    n = min(ref_arr.size, mic_arr.size, aec_out_arr.size)
    ref_use = ref_arr[:n]
    mic_use = mic_arr[:n]
    aec_use = aec_out_arr[:n]

    ns = ns_mod.NoiseSuppressorNp(
        ns_mod.NoiseSettings(enabled=True, strength_db=NS_STRENGTH_DB, voice_db=NS_VOICE_DB)
    )
    cong_on = co_mod.CongOnThichNghi(
        nguong_db=CONG_ON_NGUONG_DB,
        giam_db=CONG_ON_GIAM_DB,
        duoi_ms=CONG_ON_DUOI_MS,
    )

    out_chunks: list[np.ndarray] = []
    for i in range(0, n, KHUNG):
        sau_aec_b = aec_use[i : i + KHUNG].tobytes()
        sau_ns_b = ns.process(sau_aec_b)
        sau_co_b = cong_on.xu_ly(sau_ns_b, nen_tham_chieu=sau_aec_b)
        out_chunks.append(np.frombuffer(sau_co_b, dtype="<i2"))

    sau_arr = np.ascontiguousarray(np.concatenate(out_chunks), dtype="<i2")[:n]

    # Căn độ trễ 512 + 256 + 160 = 928 mẫu (58 ms) khi so các đoạn với mic_tho.
    do_tre = LATENCY_KHU_ON_SAMPLES
    n_can = max(0, n - do_tre)
    n_frames_can = n_can // KHUNG
    if n_frames_can > 0:
        tho_can = mic_use[: n_frames_can * KHUNG]
        sau_can = sau_arr[do_tre : do_tre + n_frames_can * KHUNG]
        er_can = _khung_rms(ref_use[: n_frames_can * KHUNG], n_frames_can)
        em_can = _khung_rms(tho_can, n_frames_can)
        eo_can = _khung_rms(sau_can, n_frames_can)

        db_tho = 20.0 * np.log10(np.maximum(em_can, 1e-9) / 32768.0)
        db_sau = 20.0 * np.log10(np.maximum(eo_can, 1e-9) / 32768.0)
        p10_tho_db = float(np.percentile(db_tho, 10))
        p50_tho_db = float(np.percentile(db_tho, 50))
        p10_sau_db = float(np.percentile(db_sau, 10))
        p50_sau_db = float(np.percentile(db_sau, 50))

        er_shift = np.zeros_like(er_can)
        if n_frames_can > SHIFT_VONG_THUAN:
            er_shift[SHIFT_VONG_THUAN:] = er_can[:-SHIFT_VONG_THUAN]
        msk_vong_thuan = (er_shift > NGUONG_REF) & (er_can <= NGUONG_REF)
        erle_vong_thuan_db = _erle_db(em_can[msk_vong_thuan], eo_can[msk_vong_thuan])
    else:
        p10_tho_db = p50_tho_db = p10_sau_db = p50_sau_db = -120.0
        erle_vong_thuan_db = 0.0

    nen_tho_seg = _lay_cac_doan(mic_use, DOAN_KHONG_AI_NOI, dich_mau=0, gioi_han_goc=n_can)
    nen_sau_seg = _lay_cac_doan(sau_arr, DOAN_KHONG_AI_NOI, dich_mau=do_tre, gioi_han_goc=n_can)
    giong_tho_seg = _lay_cac_doan(mic_use, DOAN_GIONG_GAN, dich_mau=0, gioi_han_goc=n_can)
    giong_sau_seg = _lay_cac_doan(sau_arr, DOAN_GIONG_GAN, dich_mau=do_tre, gioi_han_goc=n_can)
    dau_tho_seg = _lay_cac_doan(mic_use, DOAN_DAU_CAU, dich_mau=0, gioi_han_goc=n_can)
    dau_sau_seg = _lay_cac_doan(sau_arr, DOAN_DAU_CAU, dich_mau=do_tre, gioi_han_goc=n_can)

    nen_tho_db = _rms_dbfs(nen_tho_seg)
    nen_sau_db = _rms_dbfs(nen_sau_seg)
    giam_nen_db = nen_tho_db - nen_sau_db

    giong_tho_db = _rms_dbfs(giong_tho_seg)
    giong_sau_db = _rms_dbfs(giong_sau_seg)
    lech_giong_db = giong_sau_db - giong_tho_db

    dau_cau_tho_db = _rms_dbfs(dau_tho_seg)
    dau_cau_sau_db = _rms_dbfs(dau_sau_seg)
    lech_dau_cau_db = dau_cau_sau_db - dau_cau_tho_db

    mo_ta = cong_on.mo_ta()
    ty_le_mo = float(mo_ta.get("ty_le_mo", 0.0))

    dat_cong_khu_on = bool(
        giam_nen_db >= CONG_GIAM_NEN_DB and abs(lech_giong_db) <= CONG_LECH_GIONG_DB
    )

    kq_ko = {
        "p10_tho_db": round(p10_tho_db, 2),
        "p50_tho_db": round(p50_tho_db, 2),
        "p10_sau_db": round(p10_sau_db, 2),
        "p50_sau_db": round(p50_sau_db, 2),
        "nen_tho_db": round(nen_tho_db, 2),
        "nen_sau_db": round(nen_sau_db, 2),
        "giam_nen_db": round(giam_nen_db, 2),
        "giong_tho_db": round(giong_tho_db, 2),
        "giong_sau_db": round(giong_sau_db, 2),
        "lech_giong_db": round(lech_giong_db, 2),
        "dau_cau_tho_db": round(dau_cau_tho_db, 2),
        "dau_cau_sau_db": round(dau_cau_sau_db, 2),
        "lech_dau_cau_db": round(lech_dau_cau_db, 2),
        "erle_vong_thuan_db": round(erle_vong_thuan_db, 2),
        "ty_le_mo": round(ty_le_mo, 4),
        "dat_cong_khu_on": dat_cong_khu_on,
    }
    return kq_ko, sau_arr


def _tim_cum_lien_tiep(mask: np.ndarray, min_len: int) -> list[tuple[int, int]]:
    """Tìm các đoạn liên tiếp ``True`` có độ dài ``>= min_len`` theo cặp ``[start, end)``."""
    if mask.size == 0:
        return []
    padded = np.concatenate(([False], mask.astype(bool), [False]))
    diffs = np.diff(padded.astype(np.int8))
    starts = np.where(diffs == 1)[0]
    ends = np.where(diffs == -1)[0]
    return [(int(s), int(e)) for s, e in zip(starts, ends) if (e - s) >= min_len]


def _chay_mot_luot(
    ref_arr: np.ndarray,
    mic_arr: np.ndarray,
    tre_ban_dau_ms: int,
    es_all: np.ndarray | None = None,
) -> tuple[dict, np.ndarray]:
    """Chạy một lượt ``KhuVongFdaf`` với ``tre_ban_dau_ms`` và tính toàn bộ chỉ số."""
    n = min(ref_arr.size, mic_arr.size)
    if es_all is not None:
        n = min(n, es_all.size)
    if n < KHUNG:
        raise ValueError(f"Dữ liệu âm thanh quá ngắn ({n} mẫu < 1 khung {KHUNG} mẫu)")

    ref_use = ref_arr[:n]
    mic_use = mic_arr[:n]
    n_frames = n // KHUNG

    clock_val = [0.0]
    aec = KhuVongFdaf(clock=lambda: clock_val[0], tre_ban_dau_ms=tre_ban_dau_ms)

    out_chunks: list[np.ndarray] = []
    tre_ms_list: list[float] = []

    for i in range(0, n, KHUNG):
        clock_val[0] = i / RATE
        r_chunk = ref_use[i : i + KHUNG]
        m_chunk = mic_use[i : i + KHUNG]
        aec.day_ref(r_chunk.tobytes())
        out_bytes = aec.xu_ly(m_chunk.tobytes())
        out_chunks.append(np.frombuffer(out_bytes, dtype="<i2"))
        if len(tre_ms_list) < n_frames:
            tre_ms_list.append(aec.delay * 1000.0 / RATE)

    out_arr = np.ascontiguousarray(np.concatenate(out_chunks), dtype="<i2")[:n]
    tre_ms = np.asarray(tre_ms_list, dtype=np.float64)

    er = _khung_rms(ref_use, n_frames)
    em = _khung_rms(mic_use, n_frames)
    eo = _khung_rms(out_arr, n_frames)
    es = _khung_rms(es_all, n_frames) if es_all is not None else None

    msk_ref = er > NGUONG_REF
    so_khung_ref = int(np.sum(msk_ref))

    if so_khung_ref > 0:
        tre_ref = tre_ms[msk_ref]
        tre_trong_350_500_pct = float(
            np.mean((tre_ref >= TRE_MIN_CONG_MS) & (tre_ref <= TRE_MAX_CONG_MS)) * 100.0
        )
        tre_ms_min = float(np.min(tre_ref))
        tre_ms_med = float(np.median(tre_ref))
        tre_ms_max = float(np.max(tre_ref))
    else:
        tre_trong_350_500_pct = 0.0
        tre_ms_min = 0.0
        tre_ms_med = 0.0
        tre_ms_max = 0.0
    tre_ms_cuoi = float(aec.delay * 1000.0 / RATE)

    er_shift = np.zeros_like(er)
    if n_frames > SHIFT_VONG_THUAN:
        er_shift[SHIFT_VONG_THUAN:] = er[:-SHIFT_VONG_THUAN]
    msk_vong_thuan = (er_shift > NGUONG_REF) & (er <= NGUONG_REF)
    so_khung_vong_thuan = int(np.sum(msk_vong_thuan))

    erle_vong_thuan_db = _erle_db(em[msk_vong_thuan], eo[msk_vong_thuan])
    erle_ref_active_db = _erle_db(em[msk_ref], eo[msk_ref])

    # Xác định vùng ref hoạt động (tới cuối vùng ref > 0 hoặc last ref active + 1 s)
    nz_gt0 = np.where(er > 0.0)[0]
    nz_act = np.where(msk_ref)[0]
    tong_s = n_frames * KHUNG_S
    if nz_gt0.size > 0 or nz_act.size > 0:
        end_gt0 = int(nz_gt0[-1]) + 1 if nz_gt0.size > 0 else 0
        end_act_1s = (int(nz_act[-1]) + 1 + int(round(1.0 / KHUNG_S))) if nz_act.size > 0 else 0
        end_vung_ref = min(n_frames, max(end_gt0, end_act_1s))
        t_ref_gt0_end = end_gt0 * KHUNG_S
    else:
        end_vung_ref = min(n_frames, int(round(31.0 / KHUNG_S)))
        t_ref_gt0_end = 0.0

    erle_0_31s_db = _erle_db(em[:end_vung_ref], eo[:end_vung_ref])

    # Đoạn cuối không có ref (từ giây cuối có ref + 4 s đến hết; trên mau-that là ~35..60 s)
    if nz_gt0.size > 0:
        start_gg = min(n_frames, int(nz_gt0[-1]) + 1 + int(round(4.0 / KHUNG_S)))
    else:
        start_gg = n_frames
    if start_gg < n_frames:
        em_gg = em[start_gg:]
        eo_gg = eo[start_gg:]
        sum_em_gg = float(np.sum(em_gg * em_gg))
        giu_giong_gan_ratio = (
            float(np.sum(eo_gg * eo_gg)) / sum_em_gg if sum_em_gg > 0.0 else 0.0
        )
    else:
        giu_giong_gan_ratio = 0.0

    # Bảng ERLE từng đoạn vọng thuần liên tiếp >= 0.2 s (dự phòng >= 1 khung nếu không có cụm đủ dài)
    cum_list = _tim_cum_lien_tiep(msk_vong_thuan, MIN_CUM_VONG_THUAN)
    if not cum_list:
        cum_list = _tim_cum_lien_tiep(msk_vong_thuan, 1)

    doan_vong_thuan: list[dict] = []
    for s_idx, e_idx in cum_list:
        em_seg = em[s_idx:e_idx]
        eo_seg = eo[s_idx:e_idx]
        muc: dict = {
            "t0_s": round(s_idx * KHUNG_S, 2),
            "t1_s": round(e_idx * KHUNG_S, 2),
            "so_khung": int(e_idx - s_idx),
            "tre_med_ms": round(float(np.median(tre_ms[s_idx:e_idx])), 1),
            "mic_rms": round(float(np.sqrt(np.mean(em_seg * em_seg))), 1),
            "out_rms": round(float(np.sqrt(np.mean(eo_seg * eo_seg))), 1),
            "erle_db": round(_erle_db(em_seg, eo_seg), 2),
        }
        if es is not None:
            muc["old_erle_db"] = round(_erle_db(em_seg, es[s_idx:e_idx]), 2)
        doan_vong_thuan.append(muc)

    dat_cong_tre = tre_trong_350_500_pct >= CONG_TRE_PCT
    dat_cong_erle = erle_vong_thuan_db >= CONG_ERLE_DB
    dat_cong = dat_cong_tre and dat_cong_erle

    kq: dict = {
        "tre_ban_dau_ms": int(tre_ban_dau_ms),
        "giay_tong": round(n / RATE, 2),
        "so_khung": n_frames,
        "so_khung_ref": so_khung_ref,
        "so_khung_vong_thuan": so_khung_vong_thuan,
        "nguong_ref": round(NGUONG_REF, 2),
        "tre_trong_350_500_pct": round(tre_trong_350_500_pct, 2),
        "tre_ms_min": round(tre_ms_min, 1),
        "tre_ms_med": round(tre_ms_med, 1),
        "tre_ms_max": round(tre_ms_max, 1),
        "tre_ms_cuoi": round(tre_ms_cuoi, 1),
        "erle_vong_thuan_db": round(erle_vong_thuan_db, 2),
        "erle_ref_active_db": round(erle_ref_active_db, 2),
        "erle_0_31s_db": round(erle_0_31s_db, 2),
        "vung_ref_s": [0.0, round(end_vung_ref * KHUNG_S, 2)],
        "vung_giong_gan_s": [round(start_gg * KHUNG_S, 2), round(tong_s, 2)],
        "giu_giong_gan_ratio": round(giu_giong_gan_ratio, 4),
        "dat_lai": int(aec.dat_lai),
        "erle_fdaf_db": round(float(aec.erle_db), 2),
        "res_db": round(float(aec.res_db), 2),
        "ty_le_triet": round(float(aec.ty_le_triet), 3),
        "vong_du_db": round(float(aec.vong_du_db), 2),
        "lan_uoc": int(aec.lan_uoc),
        "tin_cay": round(float(aec.tin_cay), 2),
        "dat_cong_tre": bool(dat_cong_tre),
        "dat_cong_erle": bool(dat_cong_erle),
        "dat_cong": bool(dat_cong),
        "t_ref_gt0_end_s": round(t_ref_gt0_end, 2),
        "doan_vong_thuan": doan_vong_thuan,
    }

    if es is not None:
        kq["old_0173_erle_vong_thuan_db"] = round(_erle_db(em[msk_vong_thuan], es[msk_vong_thuan]), 2)
        kq["old_0173_erle_ref_active_db"] = round(_erle_db(em[msk_ref], es[msk_ref]), 2)
        kq["old_0173_erle_0_31s_db"] = round(_erle_db(em[:end_vung_ref], es[:end_vung_ref]), 2)

    return kq, out_arr


def _in_bao_cao(kq: dict, out_path: str | None) -> None:
    print(f"Thư mục mẫu: {kq['thu_muc_mau']}")
    print(
        f"Thời lượng: {kq['giay_tong']:.2f} s ({kq['so_khung']} khung 20 ms)"
        f" | tre_ban_dau_ms = {kq['tre_ban_dau_ms']} ms"
        f" | ngưỡng ref = {kq['nguong_ref']:.2f}"
    )
    print(
        f"Khung ref có tiếng: {kq['so_khung_ref']}"
        f" | Khung vọng thuần (dịch 400 ms, ref im): {kq['so_khung_vong_thuan']}"
    )
    print()

    print("Độ trễ trên khung ref có tiếng:")
    print(
        f"  Trong [350, 500] ms: {kq['tre_trong_350_500_pct']:.2f}%"
        f" | min {kq['tre_ms_min']:.1f} ms"
        f" | med {kq['tre_ms_med']:.1f} ms"
        f" | max {kq['tre_ms_max']:.1f} ms"
        f" | cuối {kq['tre_ms_cuoi']:.1f} ms"
    )

    print("ERLE & chỉ số chính:")
    print(f"  ERLE vọng thuần:       {kq['erle_vong_thuan_db']:6.2f} dB")
    print(f"  ERLE ref có tiếng:     {kq['erle_ref_active_db']:6.2f} dB")
    print(
        f"  ERLE [{kq['vung_ref_s'][0]:.1f}..{kq['vung_ref_s'][1]:.2f}] s:   "
        f"{kq['erle_0_31s_db']:6.2f} dB"
    )
    print(
        f"  Giữ giọng gần [{kq['vung_giong_gan_s'][0]:.2f}..{kq['vung_giong_gan_s'][1]:.1f}] s: "
        f"{kq['giu_giong_gan_ratio']:.4f} (năng lượng out/mic_tho)"
    )

    if "old_0173_erle_vong_thuan_db" in kq:
        print("Đối chiếu mic_sau.wav (0.17.3 cũ):")
        print(
            f"  old_0173 ERLE vọng thuần: {kq['old_0173_erle_vong_thuan_db']:6.2f} dB"
            f" | ref có tiếng: {kq['old_0173_erle_ref_active_db']:6.2f} dB"
            f" | [{kq['vung_ref_s'][0]:.1f}..{kq['vung_ref_s'][1]:.2f}] s: "
            f"{kq['old_0173_erle_0_31s_db']:6.2f} dB"
        )

    print("Nội bộ KhuVongFdaf:")
    print(
        f"  dat_lai: {kq['dat_lai']}"
        f" | erle_fdaf_db: {kq['erle_fdaf_db']:.2f} dB"
        f" | res_db: {kq['res_db']:.2f} dB"
        f" | ty_le_triet: {kq['ty_le_triet'] * 100:.1f}%"
        f" | vong_du_db: {kq['vong_du_db']:.2f} dBFS"
        f" | lan_uoc: {kq['lan_uoc']}"
        f" | tin_cay: {kq['tin_cay']:.2f}"
    )

    doan = kq["doan_vong_thuan"]
    if doan:
        co_old = "old_erle_db" in doan[0]
        print()
        print("Các đoạn vọng thuần điển hình:")
        if co_old:
            print("  Đoạn (s)         | tre_med | mic_rms | out_rms |  erle_db | old_erle_db")
            print("  -----------------+---------+---------+---------+----------+------------")
        else:
            print("  Đoạn (s)         | tre_med | mic_rms | out_rms |  erle_db")
            print("  -----------------+---------+---------+---------+---------")
        for d in doan:
            nhan = f"[{d['t0_s']:5.2f}..{d['t1_s']:5.2f}]s"
            if co_old:
                print(
                    f"  {nhan:<16} | {d['tre_med_ms']:7.1f} | {d['mic_rms']:7.1f} |"
                    f" {d['out_rms']:7.1f} | {d['erle_db']:8.2f} | {d['old_erle_db']:11.2f}"
                )
            else:
                print(
                    f"  {nhan:<16} | {d['tre_med_ms']:7.1f} | {d['mic_rms']:7.1f} |"
                    f" {d['out_rms']:7.1f} | {d['erle_db']:8.2f}"
                )

    cs = kq.get("cold_start")
    if cs is not None:
        print()
        print("Đối chiếu cold-start (tre_ban_dau_ms = 0):")
        print(
            f"  tre [350..500] ms: {cs['tre_trong_350_500_pct']:.2f}%"
            f" (med {cs['tre_ms_med']:.1f} ms, cuối {cs['tre_ms_cuoi']:.1f} ms)"
            f" | ERLE vọng thuần: {cs['erle_vong_thuan_db']:.2f} dB"
            f" | ref có tiếng: {cs['erle_ref_active_db']:.2f} dB"
            f" | dat_lai: {cs['dat_lai']}"
            f" | lan_uoc: {cs['lan_uoc']}"
            f" | cổng: {'ĐẠT' if cs['dat_cong'] else 'KHÔNG ĐẠT'}"
        )

    print()
    tt_tre = "ĐẠT" if kq["dat_cong_tre"] else "KHÔNG ĐẠT"
    tt_erle = "ĐẠT" if kq["dat_cong_erle"] else "KHÔNG ĐẠT"
    tt_tong = "ĐẠT" if kq["dat_cong"] else "KHÔNG ĐẠT"
    print(f"CỔNG: {tt_tong}")
    print(
        f"  - Trễ trong [350, 500] ms >= {CONG_TRE_PCT:.1f}%: "
        f"{kq['tre_trong_350_500_pct']:.2f}% -> {tt_tre}"
    )
    print(
        f"  - ERLE vọng thuần >= {CONG_ERLE_DB:.1f} dB: "
        f"{kq['erle_vong_thuan_db']:.2f} dB -> {tt_erle}"
    )

    ko = kq.get("khu_on")
    if ko is not None:
        print()
        print("Khử ồn xa (AEC -> NS -> CongOn):")
        print(
            f"  p10 / p50 thô:         {ko['p10_tho_db']:6.2f} / {ko['p50_tho_db']:6.2f} dBFS"
            f" | sau: {ko['p10_sau_db']:6.2f} / {ko['p50_sau_db']:6.2f} dBFS"
        )
        print(
            f"  Nền không ai nói:      {ko['nen_tho_db']:6.2f} -> {ko['nen_sau_db']:6.2f} dBFS"
            f" | giảm: {ko['giam_nen_db']:6.2f} dB"
        )
        print(
            f"  Giọng gần:             {ko['giong_tho_db']:6.2f} -> {ko['giong_sau_db']:6.2f} dBFS"
            f" | lệch: {ko['lech_giong_db']:+6.2f} dB"
        )
        print(
            f"  Đầu câu:               {ko['dau_cau_tho_db']:6.2f} -> {ko['dau_cau_sau_db']:6.2f} dBFS"
            f" | lệch: {ko['lech_dau_cau_db']:+6.2f} dB"
        )
        print(
            f"  ERLE vọng thuần (sau): {ko['erle_vong_thuan_db']:6.2f} dB"
            f" | tỷ lệ mở cổng: {ko['ty_le_mo'] * 100:.1f}%"
        )
        tt_ko = "ĐẠT" if ko["dat_cong_khu_on"] else "KHÔNG ĐẠT"
        print(f"CỔNG KHỬ ỒN: {tt_ko}")
        print(
            f"  - Giảm nền >= {CONG_GIAM_NEN_DB:.1f} dB: {ko['giam_nen_db']:.2f} dB"
            f" -> {'ĐẠT' if ko['giam_nen_db'] >= CONG_GIAM_NEN_DB else 'KHÔNG ĐẠT'}"
        )
        print(
            f"  - |Lệch giọng gần| <= {CONG_LECH_GIONG_DB:.1f} dB: {ko['lech_giong_db']:+.2f} dB"
            f" -> {'ĐẠT' if abs(ko['lech_giong_db']) <= CONG_LECH_GIONG_DB else 'KHÔNG ĐẠT'}"
        )

    if out_path:
        print(f"Đã ghi đầu ra: {out_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Đo bộ khử vọng KhuVongFdaf offline trên thư mục mẫu thật "
            "(ref.wav, mic_tho.wav, tuỳ chọn mic_sau.wav)."
        )
    )
    parser.add_argument(
        "thu_muc_mau",
        nargs="?",
        default="mau-that",
        help="Thư mục chứa ref.wav, mic_tho.wav (và mic_sau.wav nếu có; mặc định: mau-that)",
    )
    parser.add_argument(
        "--tre-ban-dau-ms",
        type=int,
        default=TRE_BAN_DAU_MAC_DINH_MS,
        help=f"Độ trễ ban đầu truyền vào KhuVongFdaf (ms, mặc định: {TRE_BAN_DAU_MAC_DINH_MS})",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Đường dẫn ghi file WAV sau khử vọng (PCM16, 16 kHz, mono)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="In kết quả dạng JSON",
    )
    parser.add_argument(
        "--kiem-cong",
        action="store_true",
        help="Trả exit code 0 nếu đạt cổng, 1 nếu không đạt",
    )
    parser.add_argument(
        "--so-sanh-cold-start",
        action="store_true",
        help="Luôn kèm đối chiếu tre_ban_dau_ms=0 (mặc định bật khi tre_ban_dau_ms > 0)",
    )
    parser.add_argument(
        "--khu-on",
        action="store_true",
        help="Chạy thêm chuỗi AEC -> NoiseSuppressorNp -> CongOnThichNghi và kiểm cổng khử ồn",
    )
    args = parser.parse_args(argv)

    thu_muc = Path(args.thu_muc_mau)
    try:
        ref_arr = doc_wav_mono16k(thu_muc / "ref.wav")
        mic_arr = doc_wav_mono16k(thu_muc / "mic_tho.wav")
        mic_sau_path = thu_muc / "mic_sau.wav"
        mic_sau_arr = doc_wav_mono16k(mic_sau_path) if mic_sau_path.is_file() else None

        kq, out_arr = _chay_mot_luot(
            ref_arr,
            mic_arr,
            tre_ban_dau_ms=args.tre_ban_dau_ms,
            es_all=mic_sau_arr,
        )
        kq["thu_muc_mau"] = str(thu_muc)

        if args.out is not None:
            ghi_wav(args.out, out_arr, rate=RATE)

        if args.khu_on:
            kq_khu_on, _ = _chay_khu_on(ref_arr, mic_arr, out_arr)
            kq["khu_on"] = kq_khu_on

        if args.tre_ban_dau_ms != 0:
            cs, _ = _chay_mot_luot(
                ref_arr,
                mic_arr,
                tre_ban_dau_ms=0,
                es_all=mic_sau_arr,
            )
            kq["cold_start"] = {
                "tre_ban_dau_ms": cs["tre_ban_dau_ms"],
                "tre_trong_350_500_pct": cs["tre_trong_350_500_pct"],
                "tre_ms_min": cs["tre_ms_min"],
                "tre_ms_med": cs["tre_ms_med"],
                "tre_ms_max": cs["tre_ms_max"],
                "tre_ms_cuoi": cs["tre_ms_cuoi"],
                "erle_vong_thuan_db": cs["erle_vong_thuan_db"],
                "erle_ref_active_db": cs["erle_ref_active_db"],
                "erle_0_31s_db": cs["erle_0_31s_db"],
                "giu_giong_gan_ratio": cs["giu_giong_gan_ratio"],
                "dat_lai": cs["dat_lai"],
                "lan_uoc": cs["lan_uoc"],
                "tin_cay": cs["tin_cay"],
                "dat_cong_tre": cs["dat_cong_tre"],
                "dat_cong_erle": cs["dat_cong_erle"],
                "dat_cong": cs["dat_cong"],
            }
        elif args.so_sanh_cold_start:
            kq["cold_start"] = None
    except (OSError, ValueError, ImportError, wave.Error) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(kq, ensure_ascii=False, indent=2))
    else:
        _in_bao_cao(kq, args.out)

    if args.kiem_cong:
        if not kq["dat_cong"]:
            return 1
        if args.khu_on and not kq["khu_on"]["dat_cong_khu_on"]:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
