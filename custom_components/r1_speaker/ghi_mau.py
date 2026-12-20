"""Ghi mẫu âm thanh phiên song công (ref / mic thô / mic sau khử vọng) ra 3 tệp WAV để đo và tinh chỉnh khử vọng.

Mặc định TẮT (tuỳ chọn ``duplex_ghi_mau``). Khi bật, mỗi phiên ghi tối đa ``TOI_DA_GIAY`` (60 s)
vào ba tệp PCM16 mono 16 kHz trong thư mục cấu hình của HA: ``ref.wav``, ``mic_tho.wav``, ``mic_sau.wav``.
Mọi thao tác đĩa chạy trong ``luu_dong_bo()`` qua executor của HA; bộ đệm RAM được xoá ngay sau khi lưu.
"""

from __future__ import annotations

import json
import math
import time
import wave
from pathlib import Path

RATE = 16000
TOI_DA_GIAY = 60.0
TOI_DA_BYTE = int(RATE * 2 * TOI_DA_GIAY)
TOI_DA_MAU_TRE = 4000
#: Tham chiếu tới trễ không quá 0,08 s so với vị trí đã ghi thì nối liền (khớp JITTER_NOI_LIEN ở khu_vong_fdaf.py).
JITTER_NOI_LIEN_BYTE = int(0.08 * RATE) * 2


def _phan_vi(vals: list[float], pct: float) -> float | None:
    """Phân vị nội suy tuyến tính đơn giản (pct trong 0..100); trả None nếu rỗng."""
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return round(float(s[0]), 2)
    pos = (len(s) - 1) * max(0.0, min(100.0, float(pct))) / 100.0
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(float(s[lo]), 2)
    return round(float(s[lo] + (s[hi] - s[lo]) * (pos - lo)), 2)


def _ghi_wav(duong_dan: Path, buf: bytearray, dai: int) -> None:
    if len(buf) < dai:
        buf.extend(bytes(dai - len(buf)))
    with wave.open(str(duong_dan), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(memoryview(buf)[:dai])


class GhiMauVong:
    """Bộ đệm RAM có trần (mặc định 60 s/kênh) ghi ba luồng ``ref``, ``mic_tho``, ``mic_sau``."""

    def __init__(self, thu_muc: str | Path, toi_da_giay: float = TOI_DA_GIAY,
                 clock=time.monotonic) -> None:
        self._thu_muc = Path(thu_muc)
        self._clock = clock
        self._ref = bytearray()
        self._mic_tho = bytearray()
        self._mic_sau = bytearray()
        self._tre_phat: list[dict] = []
        self._max_tre_phat = TOI_DA_MAU_TRE
        self._so_mau_tre_phat = 0
        max_b = int(RATE * 2 * max(0.0, float(toi_da_giay)))
        self._max_bytes = max_b - (max_b % 2)
        self._t0: float | None = None
        self._so_byte_da_ghi = 0
        self.dang_ghi = True
        self.dang_luu = False
        self.da_luu = False
        self.duong_dan: str | None = None

    @property
    def giay(self) -> float:
        """Thời lượng mic đã ghi (giây), giữ nguyên sau khi đã xoá bộ đệm RAM."""
        return self._so_byte_da_ghi / (RATE * 2)

    def ghi_ref(self, pcm: bytes) -> bool:
        """Ghi khúc tiếng phát xuống loa, căn theo đồng hồ vào cùng trục thời gian với mic.

        Trả ``True`` khi kênh ``ref`` đã chạm trần ``_max_bytes``.
        """
        if not self.dang_ghi or not pcm:
            return False
        n = len(pcm) - (len(pcm) % 2)
        if n == 0:
            return False
        now = self._clock()
        if self._t0 is None:
            self._t0 = now
        if self._mic_tho:
            gio_toi_byte = len(self._mic_tho)
        else:
            gio_toi_byte = int(max(0.0, now - self._t0) * RATE) * 2
        if gio_toi_byte - len(self._ref) > JITTER_NOI_LIEN_BYTE:
            dich = min(gio_toi_byte, self._max_bytes)
            if dich > len(self._ref):
                self._ref.extend(bytes(dich - len(self._ref)))
        con_lai = self._max_bytes - len(self._ref)
        if con_lai > 0:
            self._ref.extend(pcm[:min(n, con_lai)])
        return len(self._ref) >= self._max_bytes

    def ghi_mic(self, tho: bytes, sau: bytes) -> bool:
        """Ghi một khúc mic trước và sau khử vọng.

        Trả ``True`` khi ``mic_tho`` chạm trần (đồng thời tắt ``dang_ghi`` để caller lưu mẫu).
        """
        if not self.dang_ghi:
            return False
        if self._t0 is None:
            self._t0 = self._clock()
        n_tho = len(tho) - (len(tho) % 2)
        con_tho = self._max_bytes - len(self._mic_tho)
        if n_tho > 0 and con_tho > 0:
            self._mic_tho.extend(tho[:min(n_tho, con_tho)])
        n_sau = len(sau) - (len(sau) % 2)
        con_sau = self._max_bytes - len(self._mic_sau)
        if n_sau > 0 and con_sau > 0:
            self._mic_sau.extend(sau[:min(n_sau, con_sau)])
        self._so_byte_da_ghi = max(self._so_byte_da_ghi, len(self._mic_tho))
        if len(self._mic_tho) >= self._max_bytes:
            self.dang_ghi = False
            return True
        return False

    def ghi_tre_phat(
        self,
        *,
        t_den_s: float,
        t_gui_s: float,
        cho_hang_ms: float,
        ghi_r1_ms: float,
        tre_phat_ms: float,
        hang_ms: float,
        so_byte: int,
        bo_khuc: int,
    ) -> None:
        """Ghi một mốc đo trễ phát xuống loa (tới trần ``_max_tre_phat`` dòng)."""
        if not self.dang_ghi or len(self._tre_phat) >= self._max_tre_phat:
            return
        self._tre_phat.append({
            "t_den_s": round(float(t_den_s), 3),
            "t_gui_s": round(float(t_gui_s), 3),
            "cho_hang_ms": round(float(cho_hang_ms), 2),
            "ghi_r1_ms": round(float(ghi_r1_ms), 2),
            "tre_phat_ms": round(float(tre_phat_ms), 2),
            "hang_ms": round(float(hang_ms), 2),
            "so_byte": int(so_byte),
            "bo_khuc": int(bo_khuc),
        })
        self._so_mau_tre_phat = len(self._tre_phat)

    def luu_dong_bo(self) -> str | None:
        """Lưu đồng bộ 3 tệp WAV cùng độ dài và ``tre_phat.json`` (gọi qua ``hass.async_add_executor_job``), idempotent."""
        self.dang_ghi = False
        if self.da_luu:
            return self.duong_dan
        if not self._mic_tho and not self._mic_sau and not self._tre_phat:
            self._xoa_dem()
            return None
        dai = min(self._max_bytes, max(len(self._mic_tho), len(self._mic_sau)))
        dai -= dai % 2
        if dai <= 0 and not self._tre_phat:
            self._xoa_dem()
            return None
        try:
            self._thu_muc.mkdir(parents=True, exist_ok=True)
            if dai > 0:
                _ghi_wav(self._thu_muc / "ref.wav", self._ref, dai)
                _ghi_wav(self._thu_muc / "mic_tho.wav", self._mic_tho, dai)
                _ghi_wav(self._thu_muc / "mic_sau.wav", self._mic_sau, dai)
            vals = sorted(m["tre_phat_ms"] for m in self._tre_phat)
            hang_max = max((m["hang_ms"] for m in self._tre_phat), default=0.0)
            bo_khuc_tong = max((m["bo_khuc"] for m in self._tre_phat), default=0)
            tong_hop = {
                "tong_khuc": len(self._tre_phat),
                "tre_min_ms": round(vals[0], 2) if vals else None,
                "tre_p50_ms": _phan_vi(vals, 50.0),
                "tre_p95_ms": _phan_vi(vals, 95.0),
                "tre_max_ms": round(vals[-1], 2) if vals else None,
                "hang_max_ms": round(hang_max, 2),
                "bo_khuc_tong": int(bo_khuc_tong),
                "mau": self._tre_phat,
            }
            (self._thu_muc / "tre_phat.json").write_text(
                json.dumps(tong_hop, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            self._xoa_dem()
            raise
        finally:
            self.dang_luu = False
        if dai > 0:
            self._so_byte_da_ghi = max(self._so_byte_da_ghi, dai)
        self._xoa_dem()
        self.da_luu = True
        self.duong_dan = str(self._thu_muc)
        return self.duong_dan

    def _xoa_dem(self) -> None:
        self._ref.clear()
        self._mic_tho.clear()
        self._mic_sau.clear()
        self._tre_phat.clear()

    def mo_ta(self) -> dict:
        """Thông tin tóm tắt cho thuộc tính cảm biến ``sensor.r1_trang_thai_mic``."""
        return {
            "dang_ghi": self.dang_ghi,
            "giay": round(self.giay, 1),
            "da_luu": self.da_luu,
            "thu_muc": self.duong_dan,
            "so_mau_tre_phat": self._so_mau_tre_phat,
        }
