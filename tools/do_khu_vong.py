#!/usr/bin/env python3
"""Đo hiệu năng bộ khử vọng ``KhuVongFdaf`` từ cặp file WAV (tham chiếu loa + mic).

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
import wave

import numpy as np

_MODULE_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "r1_speaker"
    / "khu_vong_fdaf.py"
)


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


def doc_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """Đọc file WAV PCM16 không nén thành mảng 1-D ``int16`` (lấy kênh 0 nếu đa kênh)."""
    p = Path(path)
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
    if nchannels < 1:
        raise ValueError(f"Số kênh không hợp lệ ({p}): {nchannels}")
    if rate <= 0:
        raise ValueError(f"Tần số lấy mẫu không hợp lệ ({p}): {rate}")

    data = np.frombuffer(raw, dtype="<i2")
    if nchannels > 1:
        so_mau = (data.size // nchannels) * nchannels
        data = data[:so_mau].reshape(-1, nchannels)[:, 0]
    return np.ascontiguousarray(data, dtype="<i2"), rate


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


def do_mang(
    ref: np.ndarray,
    mic: np.ndarray,
    rate: int = RATE,
    khung_ms: int = 20,
    bo_dau_s: float = 3.0,
) -> tuple[dict, np.ndarray]:
    """Chạy ``KhuVongFdaf`` trên hai mảng PCM16 ``ref``/``mic`` và trả ``(chỉ_số, out_int16)``."""
    if rate != RATE:
        raise ValueError(
            f"Chỉ hỗ trợ tần số lấy mẫu {RATE} Hz (16 kHz), nhận được: {rate} Hz"
        )
    if khung_ms <= 0:
        raise ValueError(f"khung_ms phải > 0, nhận được: {khung_ms}")
    if bo_dau_s < 0:
        raise ValueError(f"bo_dau_s phải >= 0, nhận được: {bo_dau_s}")

    ref_arr = np.ascontiguousarray(np.asarray(ref).reshape(-1), dtype="<i2")
    mic_arr = np.ascontiguousarray(np.asarray(mic).reshape(-1), dtype="<i2")
    n = min(ref_arr.size, mic_arr.size)
    if n == 0:
        raise ValueError("Dữ liệu âm thanh rỗng (độ dài sau khi căn chỉnh bằng 0)")
    ref_arr = ref_arr[:n]
    mic_arr = mic_arr[:n]

    khung = max(1, int(rate * khung_ms / 1000))
    bo_dau = int(round(bo_dau_s * rate))
    if bo_dau >= n:
        bo_dau = 0

    clock_val = [0.0]
    aec = KhuVongFdaf(clock=lambda: clock_val[0])

    out_chunks: list[np.ndarray] = []
    tre_sau: list[int] = []
    tre_tat_ca: list[int] = []

    for i in range(0, n, khung):
        clock_val[0] = i / rate
        r_chunk = ref_arr[i : i + khung]
        m_chunk = mic_arr[i : i + khung]
        aec.day_ref(r_chunk.tobytes())
        out_bytes = aec.xu_ly(m_chunk.tobytes())
        out_chunks.append(np.frombuffer(out_bytes, dtype="<i2"))
        if aec.delay > 0:
            tre_ms = int(round(aec.delay * 1000 / rate))
            tre_tat_ca.append(tre_ms)
            if i >= bo_dau:
                tre_sau.append(tre_ms)

    out_arr = np.ascontiguousarray(np.concatenate(out_chunks), dtype="<i2")

    mic_f = mic_arr[bo_dau:].astype(np.float64)
    out_f = out_arr[bo_dau:].astype(np.float64)
    sum_mic_all = float(np.sum(mic_f * mic_f))
    sum_out_all = float(np.sum(out_f * out_f))
    if sum_mic_all > 0.0:
        erle_toan_bo_db = 10.0 * math.log10(sum_mic_all / max(sum_out_all, 1e-12))
    else:
        erle_toan_bo_db = 0.0

    sum_mic_act = 0.0
    sum_out_act = 0.0
    for s in range(bo_dau, n, khung):
        e = min(n, s + khung)
        m_seg = mic_arr[s:e].astype(np.float64)
        if float(np.mean(m_seg * m_seg)) > 400.0:
            o_seg = out_arr[s:e].astype(np.float64)
            sum_mic_act += float(np.sum(m_seg * m_seg))
            sum_out_act += float(np.sum(o_seg * o_seg))

    if sum_mic_act > 0.0:
        erle_db = 10.0 * math.log10(sum_mic_act / max(sum_out_act, 1e-12))
        phan_tram_vong = 100.0 * sum_out_act / max(sum_mic_act, 1e-12)
        phan_tram_vong = max(0.0, min(999.99, phan_tram_vong))
    else:
        erle_db = 0.0
        phan_tram_vong = 0.0

    tre_hist = tre_sau if tre_sau else tre_tat_ca
    if tre_hist:
        tre_ms_cuoi = int(round(aec.delay * 1000 / rate)) if aec.delay > 0 else int(tre_hist[-1])
        tre_ms_min = int(min(tre_hist))
        tre_ms_max = int(max(tre_hist))
    else:
        tre_ms_cuoi = 0
        tre_ms_min = 0
        tre_ms_max = 0

    ket_qua = {
        "erle_db": round(erle_db, 2),
        "erle_toan_bo_db": round(erle_toan_bo_db, 2),
        "phan_tram_vong_con_lai": round(phan_tram_vong, 2),
        "tre_ms_cuoi": tre_ms_cuoi,
        "tre_ms_min": tre_ms_min,
        "tre_ms_max": tre_ms_max,
        "erle_fdaf_db": round(float(aec.erle_db), 2),
        "vong_du_db": round(float(aec.vong_du_db), 2),
        "ty_le_triet": round(float(aec.ty_le_triet), 3),
        "res_db": round(float(aec.res_db), 2),
        "dat_lai": int(aec.dat_lai),
        "tin_cay": round(float(aec.tin_cay), 2),
        "lan_uoc": int(aec.lan_uoc),
        "giay_tong": round(n / rate, 2),
        "bo_dau_s": float(bo_dau_s),
    }
    return ket_qua, out_arr


def do_wav(
    ref_path: str | Path,
    mic_path: str | Path,
    out_path: str | Path | None = None,
    khung_ms: int = 20,
    bo_dau_s: float = 3.0,
) -> dict:
    """Đọc cặp file WAV ``ref``/``mic``, đo hiệu năng khử vọng và tuỳ chọn ghi ``out_path``."""
    ref_pcm, ref_rate = doc_wav(ref_path)
    mic_pcm, mic_rate = doc_wav(mic_path)
    if ref_rate != mic_rate:
        raise ValueError(
            f"Tần số lấy mẫu hai file không khớp: ref={ref_rate} Hz, mic={mic_rate} Hz"
        )
    ket_qua, out_pcm = do_mang(
        ref_pcm,
        mic_pcm,
        rate=ref_rate,
        khung_ms=khung_ms,
        bo_dau_s=bo_dau_s,
    )
    if out_path is not None:
        ghi_wav(out_path, out_pcm, rate=ref_rate)
    return ket_qua


def _in_tom_tat(kq: dict, out_path: str | None) -> None:
    print(f"Thời lượng: {kq['giay_tong']:.2f} s (bỏ đầu {kq['bo_dau_s']:.1f} s)")
    print(
        f"ERLE (khung hoạt động): {kq['erle_db']:.2f} dB"
        f" | Toàn bộ sau bỏ đầu: {kq['erle_toan_bo_db']:.2f} dB"
        f" | FDAF nội bộ: {kq['erle_fdaf_db']:.2f} dB"
    )
    print(
        f"Độ trễ loa → mic: {kq['tre_ms_cuoi']} ms"
        f" (min {kq['tre_ms_min']} ms – max {kq['tre_ms_max']} ms)"
    )
    print(f"Năng lượng vọng còn lại: {kq['phan_tram_vong_con_lai']:.2f}%")
    print(f"Mức vọng dư (dBFS): {kq['vong_du_db']:.2f} dBFS")
    print(
        f"Tỉ lệ khung bị triệt (NLP): {kq['ty_le_triet'] * 100:.1f}%"
        f" (giảm trung bình {kq['res_db']:.2f} dB)"
    )
    print(
        f"Số lần đặt lại: {kq['dat_lai']}"
        f" | Tin cậy: {kq['tin_cay']:.2f}"
        f" | Số lần ước lượng trễ: {kq['lan_uoc']}"
    )
    if out_path:
        print(f"Đã ghi đầu ra: {out_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Đo hiệu năng khử vọng KhuVongFdaf từ cặp WAV tham chiếu (ref) và mic."
    )
    parser.add_argument("ref", help="File WAV tham chiếu tiếng loa (PCM16, 16 kHz)")
    parser.add_argument("mic", help="File WAV thu từ mic (PCM16, 16 kHz)")
    parser.add_argument("--out", default=None, help="Đường dẫn ghi file WAV sau khử vọng")
    parser.add_argument("--json", action="store_true", help="In kết quả dạng JSON")
    parser.add_argument(
        "--khung-ms",
        type=int,
        default=20,
        help="Kích thước mỗi khung đẩy vào bộ khử vọng (ms, mặc định: 20)",
    )
    parser.add_argument(
        "--bo-dau-s",
        type=float,
        default=3.0,
        help="Số giây đầu bỏ qua khi tính ERLE (giây, mặc định: 3.0)",
    )
    args = parser.parse_args(argv)

    try:
        kq = do_wav(
            args.ref,
            args.mic,
            out_path=args.out,
            khung_ms=args.khung_ms,
            bo_dau_s=args.bo_dau_s,
        )
    except (OSError, ValueError, ImportError, wave.Error) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(kq, ensure_ascii=False, indent=2))
    else:
        _in_tom_tat(kq, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
