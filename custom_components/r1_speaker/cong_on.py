"""Cổng ồn thích nghi kèm tiền đệm 10 ms và lọc thông cao bậc 1 cho đàm thoại song công.

Thuật toán vận hành theo khung 10 ms (160 mẫu PCM16 mono 16 kHz = 320 byte):

* Theo dõi nền phòng thích nghi bằng phân vị thứ 20 trên cửa sổ trượt 2,5 giây (250 khung); chỉ cập nhật
  lịch sử khi khung có mức năng lượng > -65 dBFS để tránh khung im lặng số / bị AEC ép làm sụp nền.
* Nhận diện tiếng nói theo năng lượng dải thoại 300–3400 Hz và tỷ lệ năng lượng dải thoại trên tổng năng
  lượng AC (cửa sổ Hann); có trễ (hysteresis 4 dB) và chống bật giả 1 khung lẻ (trừ khi vượt mạnh +6 dB).
* Đệm nhìn trước đúng 1 khung (``latency_samples = KHUNG`` = 160 mẫu = 10 ms): khung hiện tại quyết định
  đóng/mở cổng cho khung ngay trước đó để không cắt đầu âm tiết.
* Chuyển hệ số tăng mượt giữa các khung (mở tức thời, đóng thả dần) và lọc thông cao bậc 1 (120 Hz) để
  loại DC / tiếng ù trầm trước khi xuất.
* Nhận ``nen_tham_chieu`` (tín hiệu ngay sau AEC, trước khử ồn) để ước lượng nền ồn ổn định ngay cả khi
  khử ồn đứng trước.

Hỗ trợ cả nhánh numpy (nhanh) lẫn nhánh thuần Python (tích hợp có ``requirements: []``); cả hai nhánh
tính cùng cửa sổ Hann, Parseval tổng AC, DFT dải 300–3400 Hz và phân vị thứ 20 khớp sát nhau.
"""

from __future__ import annotations

import array
import math
from collections import deque

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from .const import (
    DEFAULT_DUPLEX_CONG_ON_DUOI_MS,
    DEFAULT_DUPLEX_CONG_ON_GIAM_DB,
    DEFAULT_DUPLEX_CONG_ON_NGUONG_DB,
    MIC_RATE,
)

#: Kích thước khung mặc định (10 ms ở ``MIC_RATE``).
KHUNG = max(1, round(MIC_RATE / 100))

#: Cửa sổ lịch sử theo dõi nền phòng (250 khung × 10 ms = 2,5 s).
_HIST_LEN = 250
#: Dải tần tiếng người (Hz).
_SPEECH_LO_HZ = 300.0
_SPEECH_HI_HZ = 3400.0
#: Bỏ qua khung quá nhỏ (im lặng số / bị AEC ép) khi ước lượng nền.
_MIN_FLOOR_SAMPLE_DB = -65.0
#: Mức nền khởi tạo (dBFS).
_INIT_FLOOR_DB = -60.0
#: Độ trễ đóng cổng so với ngưỡng mở (dB).
_HYST_DB = 4.0
#: Mức vượt ngưỡng để mở tức thời (không chờ 2 khung liên tiếp).
_FAST_ONSET_DB = 6.0


def _percentile_20(vals) -> float:
    """Phân vị thứ 20 (nội suy tuyến tính khớp ``np.percentile(vals, 20)``)."""
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return _INIT_FLOOR_DB
    pos = 0.2 * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return s[lo] + (pos - lo) * (s[hi] - s[lo])


def _hann_list(n: int) -> list[float]:
    if n <= 1:
        return [1.0] * n
    scale = 2.0 * math.pi / (n - 1)
    return [0.5 - 0.5 * math.cos(scale * i) for i in range(n)]


class CongOnThichNghi:
    """Cổng ồn thích nghi theo khung 10 ms cho luồng mic đàm thoại song công."""

    def __init__(
        self,
        nguong_db: float = DEFAULT_DUPLEX_CONG_ON_NGUONG_DB,
        giam_db: float = DEFAULT_DUPLEX_CONG_ON_GIAM_DB,
        duoi_ms: float = DEFAULT_DUPLEX_CONG_ON_DUOI_MS,
        *,
        ty_le_giong: float = 0.30,
        hpf_hz: float = 120.0,
        rate: int = MIC_RATE,
    ) -> None:
        self.nguong_db = float(nguong_db)
        self.giam_db = max(0.0, float(giam_db))
        self.duoi_ms = max(0.0, float(duoi_ms))
        self.ty_le_giong = float(ty_le_giong)
        self.hpf_hz = float(hpf_hz)
        self.rate = max(1, int(rate))

        self._khung = max(1, round(self.rate / 100))
        self._byte_khung = self._khung * 2
        self.latency_samples = self._khung

        self._g_san = 10.0 ** (-self.giam_db / 20.0)
        self._hang_frames = max(1, round(self.duoi_ms / 10.0))

        # Hệ số lọc thông cao bậc 1.
        if self.hpf_hz > 0.0:
            rc = 1.0 / (2.0 * math.pi * self.hpf_hz)
            self._hp_a = rc / (rc + 1.0 / self.rate)
        else:
            self._hp_a = 0.0

        # Tiền tính cửa sổ Hann và bảng DFT cho dải 300–3400 Hz (nhánh thuần Python).
        n = self._khung
        win = _hann_list(n)
        self._win_py = win
        self._win_pow = sum(w * w for w in win)
        self._inv_n = 1.0 / n
        self._norm_sp_scale = 2.0 / (n * self._win_pow) if self._win_pow > 0.0 else 0.0
        self._n_even = (n % 2) == 0

        sp_bins = [
            k for k in range(1, n // 2 + 1)
            if _SPEECH_LO_HZ <= (k * self.rate / n) <= _SPEECH_HI_HZ
        ]
        self._sp_bins = sp_bins
        two_pi_over_n = 2.0 * math.pi / n
        self._cos_tbl = [[math.cos(two_pi_over_n * k * i) for i in range(n)] for k in sp_bins]
        self._sin_tbl = [[math.sin(two_pi_over_n * k * i) for i in range(n)] for k in sp_bins]

        if np is not None:
            self._win_np = np.asarray(win, dtype=np.float64)
            freqs = np.fft.rfftfreq(n, d=1.0 / self.rate)
            self._m_sp = (freqs >= _SPEECH_LO_HZ) & (freqs <= _SPEECH_HI_HZ)
            self._ramp_t = np.linspace(0.0, 1.0, n, endpoint=True) if n > 1 else np.array([1.0])
        else:
            self._win_np = None
            self._m_sp = None
            self._ramp_t = None

        self.reset()

    @property
    def nen_db(self) -> float:
        """Ước lượng mức nền phòng hiện tại (dBFS)."""
        return float(max(self._floor_full, self._floor_sp))

    def reset(self) -> None:
        """Đưa trạng thái bộ lọc và bộ đệm về ban đầu."""
        self._du = b""
        self._du_ref = b""
        self._out_buf = bytearray()
        if np is not None:
            self._prev_frame = np.zeros(self._khung, dtype=np.float64)
        else:
            self._prev_frame = [0.0] * self._khung
        self._hist_full: deque[float] = deque(maxlen=_HIST_LEN)
        self._hist_sp: deque[float] = deque(maxlen=_HIST_LEN)
        self._floor_full = _INIT_FLOOR_DB
        self._floor_sp = _INIT_FLOOR_DB
        self._hang = 0
        self._onset = 0
        self._gain = self._g_san
        self._khung_mo = 0
        self._tong_khung = 0
        self._hp_x1 = 0.0
        self._hp_y1 = 0.0

    def _tinh_pho_khung(self, f_norm) -> tuple[float, float]:
        """Trả ``(ac_tot, sp_e)`` cho khung đã chuẩn hoá ``[-1, 1]``."""
        if np is not None and self._win_np is not None:
            x_w = f_norm * self._win_np
            spec = np.fft.rfft(x_w)
            mag2 = spec.real * spec.real + spec.imag * spec.imag
            ac_tot = float(np.sum(mag2[1:])) + 1e-18
            sp_e = float(np.sum(mag2[self._m_sp]))
            return ac_tot, sp_e
        x_w = [v * w for v, w in zip(f_norm, self._win_py)]
        sum_xw = sum(x_w)
        sum_xw2 = sum(v * v for v in x_w)
        if self._n_even:
            x_nyq = sum(v if (i & 1) == 0 else -v for i, v in enumerate(x_w))
            nyq2 = x_nyq * x_nyq
        else:
            nyq2 = 0.0
        ac_raw = 0.5 * (self._khung * sum_xw2 - sum_xw * sum_xw + nyq2)
        ac_tot = (ac_raw if ac_raw > 0.0 else 0.0) + 1e-18
        sp_e = 0.0
        for cos_row, sin_row in zip(self._cos_tbl, self._sin_tbl):
            re = 0.0
            im = 0.0
            for v, c, s in zip(x_w, cos_row, sin_row):
                re += v * c
                im -= v * s
            sp_e += re * re + im * im
        return ac_tot, sp_e

    def _cap_nhat_trang_thai(self, full_db: float, sp_db: float, sp_rat: float) -> bool:
        """Cập nhật nền, hysteresis, onset/hangover và trả trạng thái mở/đóng mới."""
        if full_db > _MIN_FLOOR_SAMPLE_DB:
            self._hist_full.append(full_db)
            self._hist_sp.append(sp_db)
        if len(self._hist_full) >= 10:
            if np is not None:
                pf = float(np.percentile(self._hist_full, 20))
                ps = float(np.percentile(self._hist_sp, 20))
            else:
                pf = _percentile_20(self._hist_full)
                ps = _percentile_20(self._hist_sp)
            if self._tong_khung < 20:
                self._floor_full = pf
                self._floor_sp = ps
            else:
                af = 0.15 if pf > self._floor_full else 0.04
                self._floor_full = (1.0 - af) * self._floor_full + af * pf
                self._floor_sp = (1.0 - af) * self._floor_sp + af * ps

        ref_floor = max(self._floor_full, self._floor_sp)
        open_thresh = ref_floor + self.nguong_db
        hold_thresh = ref_floor + max(2.0, self.nguong_db - _HYST_DB)
        thresh = hold_thresh if self._hang > 0 else open_thresh
        is_sp = (sp_db >= thresh) and (sp_rat >= self.ty_le_giong)

        if is_sp:
            if self._hang > 0 or sp_db >= open_thresh + _FAST_ONSET_DB:
                self._onset = 2
            else:
                self._onset += 1
            if self._onset >= 2:
                self._hang = self._hang_frames
        else:
            self._onset = 0
            if self._hang > 0:
                self._hang -= 1

        return self._hang > 0

    def _xu_ly_khung_np(self, raw: bytes, f_raw: bytes) -> bytes:
        seg = np.frombuffer(raw, dtype="<i2", count=self._khung).astype(np.float64)
        seg_norm = seg / 32768.0
        if f_raw is raw:
            f_norm = seg_norm
        else:
            f_seg = np.frombuffer(f_raw, dtype="<i2", count=self._khung).astype(np.float64)
            f_norm = f_seg / 32768.0

        full_rms = math.sqrt(float(np.mean(f_norm * f_norm)) + 1e-24)
        full_db = 20.0 * math.log10(full_rms + 1e-12)
        ac_tot, sp_e = self._tinh_pho_khung(seg_norm)
        sp_rat = sp_e / ac_tot
        sp_rms = math.sqrt(max(sp_e * self._norm_sp_scale, 1e-24))
        sp_db = 20.0 * math.log10(sp_rms + 1e-12)

        gate_open = self._cap_nhat_trang_thai(full_db, sp_db, sp_rat)
        target_g = 1.0 if gate_open else self._g_san
        g_next = target_g if target_g > self._gain else (0.80 * self._gain + 0.20 * target_g)
        ramp = self._gain + (g_next - self._gain) * self._ramp_t
        self._gain = g_next

        prev = self._prev_frame
        if self._hp_a > 0.0:
            a = self._hp_a
            x1 = self._hp_x1
            y1 = self._hp_y1
            out = np.empty(self._khung, dtype=np.float64)
            for i in range(self._khung):
                x0 = float(prev[i])
                y1 = a * (y1 + x0 - x1)
                x1 = x0
                out[i] = y1
            self._hp_x1 = x1
            self._hp_y1 = y1
        else:
            out = prev

        self._prev_frame = seg
        self._tong_khung += 1
        if gate_open:
            self._khung_mo += 1
        return np.clip(np.rint(out * ramp), -32768, 32767).astype("<i2").tobytes()

    def _xu_ly_khung_py(self, raw: bytes, f_raw: bytes) -> bytes:
        arr = array.array("h")
        arr.frombytes(raw)
        seg = [float(v) for v in arr]
        seg_norm = [v / 32768.0 for v in seg]
        if f_raw is raw:
            f_norm = seg_norm
        else:
            f_arr = array.array("h")
            f_arr.frombytes(f_raw)
            f_norm = [float(v) / 32768.0 for v in f_arr]

        full_rms = math.sqrt(sum(v * v for v in f_norm) * self._inv_n + 1e-24)
        full_db = 20.0 * math.log10(full_rms + 1e-12)
        ac_tot, sp_e = self._tinh_pho_khung(seg_norm)
        sp_rat = sp_e / ac_tot
        sp_rms = math.sqrt(max(sp_e * self._norm_sp_scale, 1e-24))
        sp_db = 20.0 * math.log10(sp_rms + 1e-12)

        gate_open = self._cap_nhat_trang_thai(full_db, sp_db, sp_rat)
        target_g = 1.0 if gate_open else self._g_san
        g_start = self._gain
        g_next = target_g if target_g > g_start else (0.80 * g_start + 0.20 * target_g)
        self._gain = g_next
        n = self._khung
        dg = (g_next - g_start) / (n - 1) if n > 1 else 0.0

        prev = self._prev_frame
        a = self._hp_a
        x1 = self._hp_x1
        y1 = self._hp_y1
        out_arr = array.array("h", [0] * n)
        if a > 0.0:
            for i in range(n):
                x0 = prev[i]
                y1 = a * (y1 + x0 - x1)
                x1 = x0
                g = (g_start + dg * i) if n > 1 else g_next
                s = round(y1 * g)
                out_arr[i] = -32768 if s < -32768 else (32767 if s > 32767 else s)
            self._hp_x1 = x1
            self._hp_y1 = y1
        else:
            for i in range(n):
                g = (g_start + dg * i) if n > 1 else g_next
                s = round(prev[i] * g)
                out_arr[i] = -32768 if s < -32768 else (32767 if s > 32767 else s)

        self._prev_frame = seg
        self._tong_khung += 1
        if gate_open:
            self._khung_mo += 1
        return out_arr.tobytes()

    def xu_ly(self, pcm: bytes, nen_tham_chieu: bytes | None = None) -> bytes:
        """Xử lý khúc PCM16 mono; độ dài đầu ra luôn bằng ``len(pcm) // 2 * 2``."""
        n_bytes = len(pcm) // 2 * 2
        if n_bytes == 0:
            return b""
        buf = self._du + pcm[:n_bytes]
        byte_khung = self._byte_khung
        n_frames = len(buf) // byte_khung
        consumed = n_frames * byte_khung
        self._du = buf[consumed:]

        rbuf: bytes | None
        if nen_tham_chieu is None:
            self._du_ref = b""
            rbuf = None
        else:
            rn = len(nen_tham_chieu) // 2 * 2
            rbuf = self._du_ref + nen_tham_chieu[:rn]

        xu_ly_khung = self._xu_ly_khung_np if (np is not None and self._win_np is not None) else self._xu_ly_khung_py
        for i in range(n_frames):
            pos = i * byte_khung
            end = pos + byte_khung
            raw = buf[pos:end]
            f_raw = rbuf[pos:end] if (rbuf is not None and end <= len(rbuf)) else raw
            self._out_buf.extend(xu_ly_khung(raw, f_raw))

        if rbuf is not None:
            ref_consumed = min(consumed, len(rbuf) // byte_khung * byte_khung)
            du_ref = rbuf[ref_consumed:]
            self._du_ref = du_ref[-byte_khung:] if len(du_ref) > byte_khung else du_ref

        out = bytes(self._out_buf[:n_bytes])
        del self._out_buf[:n_bytes]
        if len(out) < n_bytes:
            out = bytes(n_bytes - len(out)) + out
        return out

    def process(self, pcm: bytes) -> bytes:
        """Giao diện tương thích chuỗi DSP (``xu_ly(pcm)``)."""
        return self.xu_ly(pcm)

    def mo_ta(self) -> dict:
        """Số liệu chẩn đoán hiện tại cho thuộc tính cảm biến."""
        return {
            "bat": True,
            "nen_db": round(self.nen_db, 1),
            "dang_mo": bool(self._hang > 0),
            "ty_le_mo": round(self._khung_mo / max(1, self._tong_khung), 3),
            "khung_mo": self._khung_mo,
            "tong_khung": self._tong_khung,
        }
