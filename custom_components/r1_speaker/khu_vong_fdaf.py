"""Khử vọng miền tần số hai đường (Two-path PBFDAF) chuẩn điện thoại — dùng numpy (HA đã có).

Vì sao tự viết: ``pywebrtc-audio`` (AEC3) KHÔNG dùng được trong tiến trình HA vì cùng ``pyspeex_noise`` của Assist đăng ký lớp ``AudioProcessor``
(nạp cái nọ thì cái kia lỗi «already registered»). Bộ này cùng giao diện ``day_ref`` / ``xu_ly`` với ``khu_vong.KhuVong`` nên cắm thay được.

Thuật toán:
* Bộ dò độ trễ lai liên tục (Envelope NCC bước 8 ms với chuẩn hoá trượt + nội suy parabol, kết hợp GCC-PHAT 4 kHz bỏ 2 bin biên chống nhiễu giả):
  tuyệt đối KHÔNG trộn ``tre_env`` và ``tre_gcc`` trong cùng một hồi quy độ dốc ``_tre_hist``, và không để đỉnh GCC yếu đè đỉnh Envelope mạnh hoặc
  xoá bộ lọc tuyến tính đang hội tụ khi có nói chen (double-talk).
* Bộ lọc thích nghi chia khối hai đường (Two-path PBFDAF, P = 12 khối × 256 mẫu = 192 ms phủ vang phòng):
  bộ lọc bóng ``_Ws`` luôn cập nhật khi loa hoạt động; bộ lọc chính ``W`` CHỈ trừ khi đã khoá tuyến tính (``_lin_locked``) nhằm tránh gai pha ngẫu nhiên
  làm méo NLP hoặc khuếch đại vọng. Chốt chống phân kỳ luôn bật từ khối 0 (theo dõi ``_div_streak`` và tỉ lệ năng lượng ``_sem / _sd``) kèm sàn cứng
  theo từng khối (không bao giờ trả tệ hơn mic thô).
* Triệt vọng dư Wiener NLP + phát ồn nền thoải mái (CNG): chồng 50% cửa sổ √Hann (512 mẫu), bộ đệm vòng 7 khối ``_px_ring``, đáp ứng công suất
  ``_h_mag2`` có trọng số năng lượng CHỈ cập nhật trên khung chắc chắn chỉ có vọng (không sụp trong khoảng nghỉ âm tiết), sàn phi tuyến băng rộng,
  và CNG giới hạn nhẹ để không tạo cảm giác cắt tiếng chết.

Đầu ra luôn dài bằng đầu vào (khúc đầu thiếu một khối thì chèn câm; trễ cố định 2 khối = 32 ms). Chưa có tiếng loa → trả nguyên mic.
"""

from __future__ import annotations

import math
import time

import numpy as np

RATE = 16000
N = 256                  # mẫu mỗi khối (16 ms)
P = 12                   # số khối của bộ lọc → 192 ms phủ vang phòng
H = RATE * 6             # trục thời gian giữ lại (mẫu)
TRE_TOI_DA = RATE * 3    # độ trễ loa → mic tối đa dò được (3 s)
PRE_DELAY = 3 * N        # dịch sớm tham chiếu trước đỉnh trễ (48 ms) để bộ lọc tuyến tính phủ cả phần tiền vang
DEC = 4                  # hạ tần số dò GCC-PHAT về 4 kHz
ENV_HOP = 128            # bước đường bao Envelope NCC (8 ms)
VB_LO = 8                # dải tần giọng nói cho kiểm tra vượt ngưỡng phổ (~250 Hz)
VB_HI = 112              # (~3500 Hz)
NGUONG_LOA = 20.0 ** 2   # công suất trung bình khối loa dưới mức này coi là im lặng
JITTER_NOI_LIEN = RATE * 3 // 10


class KhuVongFdaf:
    def __init__(self, clock=time.monotonic, tre_ban_dau_ms: int = 0) -> None:
        self._clock = clock
        self._t0: float | None = None
        self.W = np.zeros((P, N + 1), dtype=np.complex64)
        self._Ws = np.zeros((P, N + 1), dtype=np.complex64)
        self._Xhist = np.zeros((P, N + 1), dtype=np.complex64)
        self._pow = np.full(N + 1, 1.0, dtype=np.float32)
        self._far = np.zeros(H, dtype=np.float32)        # trục thời gian: far[i % H] = mẫu loa tại chỉ số i
        self._near = np.zeros(H, dtype=np.float32)
        self._far_end = 0                                # chỉ số sau mẫu loa cuối đã đặt
        self._n = 0                                      # chỉ số mẫu mic kế tiếp (trục thời gian chung)
        self._co_ref = False
        self._du = np.zeros(0, dtype=np.float32)         # mic chưa đủ một khối
        self._ra = np.zeros(0, dtype=np.float32)         # đã xử lý, chưa trả
        self._tre_chen = True

        self.delay = int(tre_ban_dau_ms * RATE / 1000)
        self._delay_f = float(self.delay)
        self._delay_env_f = float(self.delay)
        self._delay_rate = 0.0
        self._delay_locked = tre_ban_dau_ms > 0
        self._tre_hist: list[tuple[float, float]] = []
        self._ke = 0
        self._ung_vien: float | None = None
        self._jump_cand: float | None = None
        self.tin_cay = 0.0
        self.dinh_ms = 0
        self.lan_uoc = 0
        self.so_ref = 0
        self.ref_rms = 0.0
        self.mic_rms = 0.0
        self._r_env = 0.0
        self._x_prev = np.zeros(N, dtype=np.float32)

        self._sd = 0.0
        self._sem = 0.0
        self._ses = 0.0
        self._div_streak = 0
        self.dat_lai = 0                                 # số lần chốt an toàn đặt lại bộ lọc vì phân kỳ
        self._erle_num = 0.0
        self._erle_den = 0.0
        self.erle_db = 0.0                               # trung bình trượt (dB) mức giảm tổng sau NLP
        self.res_db = 0.0                                # mức giảm trung bình của bộ triệt vọng dư (NLP)
        self._prev_dn = 0.0                              # năng lượng mic thô của khối trước (khớp trễ OLA 1 khối của _res)
        self._prev_far_active = False
        self._khung_hoa = 0
        self._khung_triet = 0
        self._vong_du_e = 0.0

        self._win = np.sqrt(np.hanning(2 * N + 1)[:-1]).astype(np.float32)
        self._res_e = np.zeros(N, dtype=np.float32)
        self._res_y = np.zeros(N, dtype=np.float32)
        self._res_d = np.zeros(N, dtype=np.float32)
        self._res_xl = np.zeros(N, dtype=np.float32)
        self._res_xa = np.zeros(N, dtype=np.float32)
        self._res_tail = np.zeros(N, dtype=np.float32)
        self._res_pe = np.zeros(N + 1, dtype=np.float32)
        self._res_py = np.zeros(N + 1, dtype=np.float32)
        self._res_py_rev = np.zeros(N + 1, dtype=np.float32)
        self._res_pd = np.zeros(N + 1, dtype=np.float32)
        self._res_px = np.zeros(N + 1, dtype=np.float32)
        self._px_ring = np.zeros((7, N + 1), dtype=np.float32)
        self._px_pos = 0
        self._acc_pd = np.zeros(N + 1, dtype=np.float32)
        self._acc_px = np.zeros(N + 1, dtype=np.float32)
        self._h_mag2 = np.full(N + 1, 1.0, dtype=np.float32)
        self._erl_scalar = 1.0
        self._h_init = False
        self._c_res = 0.8
        self._c_rev = 0.04
        self._lin_locked = False
        self._dt_d = np.zeros(16, dtype=np.float32)
        self._dt_x = np.zeros(16, dtype=np.float32)
        self._dt_idx = 0
        self._dt_hold = 0
        self._noise_psd = np.full(N + 1, 200.0, dtype=np.float32)
        self._rng = np.random.default_rng(12345)

    @property
    def ty_le_triet(self) -> float:
        """Tỉ lệ khung loa hoạt động mà NLP thực sự triệt (gain trung bình < 0.7)."""
        return self._khung_triet / self._khung_hoa if self._khung_hoa > 0 else 0.0

    @property
    def vong_du_db(self) -> float:
        """Mức vọng dư làm mượt sau NLP tính theo dBFS ([-96, 0])."""
        if self._khung_hoa > 0 and self._vong_du_e > 0.0:
            return max(-96.0, min(0.0, 20.0 * math.log10(math.sqrt(self._vong_du_e) / 32768.0)))
        return -96.0

    # -- tham chiếu (tiếng đã gửi xuống loa) ---------------------------------------------------------
    def _t(self) -> float:
        now = self._clock()
        if self._t0 is None:
            self._t0 = now
        return now - self._t0

    def day_ref(self, pcm: bytes) -> None:
        """Bơm khúc PCM16 mono 16 kHz mà HA vừa gửi xuống loa; đặt vào trục thời gian theo lúc tới (nối tiếp khúc trước nếu dồn cục)."""
        x = np.frombuffer(pcm[:len(pcm) - (len(pcm) % 2)], dtype="<i2").astype(np.float32)
        if x.size == 0:
            return
        self.so_ref += 1
        self.ref_rms = float(np.sqrt(np.mean(x * x)))
        gio_toi = int(self._t() * RATE)
        if self._far_end > 0 and gio_toi - self._far_end <= JITTER_NOI_LIEN:
            pos = self._far_end
        else:
            pos = max(self._far_end, gio_toi)
        pos = max(pos, self._n - H // 2)
        idx = (pos + np.arange(x.size)) % H
        if pos > self._far_end:
            gap = min(pos - self._far_end, H)
            self._far[(self._far_end + np.arange(gap)) % H] = 0.0
        self._far[idx] = x
        self._far_end = pos + x.size
        self._co_ref = True

    def _far_block(self, start: int, n: int) -> np.ndarray:
        """Mẫu loa tại các chỉ số [start, start+n) (câm ngoài phạm vi đã ghi / quá cũ)."""
        idx = np.arange(start, start + n)
        ok = (idx >= max(0, self._far_end - H)) & (idx < self._far_end)
        out = np.zeros(n, dtype=np.float32)
        out[ok] = self._far[idx[ok] % H]
        return out

    def _far_interp(self, start_f: float, n: int, step: float) -> np.ndarray:
        """Lấy mẫu loa nội suy tuyến tính phục vụ bám trễ trôi liên tục."""
        pos = start_f + np.arange(n, dtype=np.float64) * step
        lo = np.floor(pos).astype(np.int64)
        frac = (pos - lo).astype(np.float32)
        min_i = max(0, self._far_end - H)
        ok0 = (lo >= min_i) & (lo < self._far_end)
        ok1 = (lo + 1 >= min_i) & (lo + 1 < self._far_end)
        v0 = np.zeros(n, dtype=np.float32)
        v1 = np.zeros(n, dtype=np.float32)
        v0[ok0] = self._far[lo[ok0] % H]
        v1[ok1] = self._far[(lo[ok1] + 1) % H]
        return v0 * (1.0 - frac) + v1 * frac

    # -- xử lý ---------------------------------------------------------------------------------------
    def xu_ly(self, pcm: bytes) -> bytes:
        if not self._co_ref:
            return pcm
        n_vao = len(pcm) - (len(pcm) % 2)
        d = np.frombuffer(pcm[:n_vao], dtype="<i2").astype(np.float32)
        if d.size:
            self.mic_rms = float(np.sqrt(np.mean(d * d)))
        buf = np.concatenate([self._du, d])
        k = buf.size // N * N
        parts = [self._khoi(buf[i:i + N]) for i in range(0, k, N)]
        if parts:
            self._ra = np.concatenate([self._ra, *parts])
        self._du = buf[k:]
        if self._tre_chen:
            self._ra = np.concatenate([np.zeros(N, dtype=np.float32), self._ra])
            self._tre_chen = False
        out, self._ra = self._ra[:d.size], self._ra[d.size:]
        if out.size < d.size:
            out = np.concatenate([out, np.zeros(d.size - out.size, dtype=np.float32)])
        res = np.clip(np.round(out), -32768, 32767).astype("<i2").tobytes()
        return res + pcm[n_vao:]

    def _khoi(self, d: np.ndarray) -> np.ndarray:
        s = self._n
        self._near[(s + np.arange(N)) % H] = d
        self._n += N
        self._uoc_luong_tre()

        self._delay_env_f = max(0.0, min(float(TRE_TOI_DA), self._delay_env_f + self._delay_rate * N))
        self.delay = int(round(self._delay_f if self._delay_rate == 0.0 else self._delay_env_f))
        d_eff_f = max(0.0, self._delay_f - PRE_DELAY) if self._delay_locked else 0.0
        d_env_lead = max(0.0, self._delay_env_f - PRE_DELAY) if self._delay_locked else 0.0
        step = 1.0 - self._delay_rate

        x_cur = self._far_block(s - int(round(d_eff_f)), N)
        x_lead = self._far_interp(s - d_env_lead, N, step)
        x_aln = self._far_interp(s - self._delay_env_f, N, step)

        X = np.fft.rfft(np.concatenate([self._x_prev, x_cur])).astype(np.complex64)
        self._x_prev = x_cur
        self._Xhist[1:] = self._Xhist[:-1]
        self._Xhist[0] = X

        pw_bins = np.sum(np.abs(self._Xhist) ** 2, axis=0)
        self._pow = (0.85 * self._pow + 0.15 * pw_bins).astype(np.float32)
        pnorm = np.maximum(self._pow, pw_bins)

        e_loa_win = float(np.mean(pw_bins)) / (P * 2 * N)
        e_loa_aln = float(np.mean(x_aln * x_aln))
        far_active = (e_loa_win >= NGUONG_LOA) or (e_loa_aln >= NGUONG_LOA)
        dn = float(np.mean(d * d)) + 1e-6

        if not far_active:
            D_fft = np.fft.rfft(np.concatenate([self._res_d, d]) * self._win)
            pd_inst = (np.abs(D_fft) ** 2).astype(np.float32)
            alpha_n = np.where(pd_inst < self._noise_psd, 0.85, 0.995).astype(np.float32)
            self._noise_psd = alpha_n * self._noise_psd + (1.0 - alpha_n) * pd_inst
            out = self._res(d, np.zeros(N, dtype=np.float32), d, x_lead, x_aln, False)
            out_e = float(np.mean(out * out)) + 1e-6
            if self._prev_far_active and self._prev_dn > 400.0:
                self._erle_num = 0.96 * self._erle_num + 0.04 * self._prev_dn
                self._erle_den = 0.96 * self._erle_den + 0.04 * out_e
                self.erle_db = 10.0 * math.log10((self._erle_num + 1e-6) / (self._erle_den + 1e-6))
                self._vong_du_e = 0.96 * self._vong_du_e + 0.04 * out_e
            self._prev_dn = dn
            self._prev_far_active = False
            return out

        # Bộ lọc bóng luôn chạy để thăm dò hội tụ.
        Ys = np.sum(self._Ws * self._Xhist, axis=0)
        ys = np.fft.irfft(Ys, 2 * N)[N:].astype(np.float32)
        es = d - ys

        # Bộ lọc chính chỉ trừ khi đã khoá tuyến tính.
        if self._lin_locked:
            Ym = np.sum(self.W * self._Xhist, axis=0)
            ym = np.fft.irfft(Ym, 2 * N)[N:].astype(np.float32)
            em = d - ym
        else:
            ym = np.zeros(N, dtype=np.float32)
            em = d

        eem = float(np.mean(em * em)) + 1e-6
        ees = float(np.mean(es * es)) + 1e-6
        self._sd = 0.85 * self._sd + 0.15 * dn
        self._sem = 0.85 * self._sem + 0.15 * eem
        self._ses = 0.85 * self._ses + 0.15 * ees

        Es = np.fft.rfft(np.concatenate([np.zeros(N, dtype=np.float32), es])).astype(np.complex64)
        reg = 0.02 * float(np.mean(pnorm)) + 0.12 * (np.abs(Es) ** 2) + 1e4
        g = (0.85 * Es / (pnorm + reg)).astype(np.complex64)
        W_upd = self._Ws + np.conj(self._Xhist) * g[None, :]
        w_time = np.fft.irfft(W_upd, 2 * N, axis=1)
        w_time[:, N:] = 0.0
        self._Ws = np.fft.rfft(w_time, axis=1).astype(np.complex64)

        if not self._lin_locked:
            if self._ses < 0.55 * self._sd and self._sd > 400.0 and self._delay_rate == 0.0:
                self.W[:] = self._Ws
                self._sem = self._ses
                self._lin_locked = True
                self._c_res = min(0.45, max(0.02, self._ses / (self._sd + 1e-6)))
                ym, em, eem = ys, es, ees
            elif self._ses > 1.35 * self._sd:
                self._Ws[:] = 0
                self._ses = self._sd
        else:
            if self._ses < 0.94 * self._sem and self._ses < 0.96 * self._sd and dn > 400.0:
                self.W[:] = self._Ws
                self._sem = self._ses
                ym, em, eem = ys, es, ees
            elif self._ses > 1.35 * self._sem and self._ses > 1.35 * self._sd:
                self._Ws[:] = self.W
                self._ses = self._sem

            # Chốt chống phân kỳ luôn hoạt động từ khối 0.
            if eem > 1.05 * dn and dn > 400.0:
                self._div_streak += 1
            else:
                self._div_streak = max(0, self._div_streak - 1)

            if self._div_streak >= 8 or (self._sem > 1.15 * self._sd and self._sd > 400.0):
                self.W[:] = 0
                self._sem = self._sd
                self._lin_locked = False
                self._c_res = 0.8
                if self._ses > 1.1 * self._sd:
                    self._Ws[:] = 0
                    self._ses = self._sd
                self._div_streak = 0
                self.dat_lai += 1
                em, ym, eem = d, np.zeros(N, dtype=np.float32), dn
            elif eem > dn:
                em, ym, eem = d, np.zeros(N, dtype=np.float32), dn

        out = self._res(em, ym, d, x_lead, x_aln, True)
        out_e = float(np.mean(out * out)) + 1e-6
        if self._prev_far_active and self._prev_dn > 400.0:
            self._erle_num = 0.96 * self._erle_num + 0.04 * self._prev_dn
            self._erle_den = 0.96 * self._erle_den + 0.04 * out_e
            self.erle_db = 10.0 * math.log10((self._erle_num + 1e-6) / (self._erle_den + 1e-6))
            self._vong_du_e = 0.96 * self._vong_du_e + 0.04 * out_e
        self._prev_dn = dn
        self._prev_far_active = True
        return out

    def _res(
        self,
        e: np.ndarray,
        y: np.ndarray,
        d: np.ndarray,
        x_lead: np.ndarray,
        x_aln: np.ndarray,
        far_active: bool,
    ) -> np.ndarray:
        """Triệt vọng dư Wiener theo từng tần số + phát ồn nền CNG, chồng 50% cửa sổ √Hann."""
        w = self._win
        E = np.fft.rfft(np.concatenate([self._res_e, e]) * w)
        Y = np.fft.rfft(np.concatenate([self._res_y, y]) * w)
        D = np.fft.rfft(np.concatenate([self._res_d, d]) * w)
        Xl = np.fft.rfft(np.concatenate([self._res_xl, x_lead]) * w)
        Xa = np.fft.rfft(np.concatenate([self._res_xa, x_aln]) * w)
        self._res_e, self._res_y, self._res_d = e.copy(), y.copy(), d.copy()
        self._res_xl, self._res_xa = x_lead.copy(), x_aln.copy()

        pe = (np.abs(E) ** 2).astype(np.float32)
        py = (np.abs(Y) ** 2).astype(np.float32)
        pd = (np.abs(D) ** 2).astype(np.float32)
        px_lead = (np.abs(Xl) ** 2).astype(np.float32)
        px_aln = (np.abs(Xa) ** 2).astype(np.float32)

        self._px_ring[self._px_pos % 7] = px_lead
        self._px_pos += 1
        px_win = np.max(self._px_ring, axis=0)

        ae = np.where(pe > self._res_pe, 0.08, 0.72).astype(np.float32)
        ay = np.where(py > self._res_py, 0.08, 0.72).astype(np.float32)
        ad = np.where(pd > self._res_pd, 0.08, 0.72).astype(np.float32)
        ax = np.where(px_win > self._res_px, 0.08, 0.78).astype(np.float32)
        self._res_pe = ae * self._res_pe + (1.0 - ae) * pe
        self._res_py = ay * self._res_py + (1.0 - ay) * py
        self._res_pd = ad * self._res_pd + (1.0 - ad) * pd
        self._res_px = ax * self._res_px + (1.0 - ax) * px_win

        if not far_active:
            self._res_py_rev *= 0.86
            o = np.fft.irfft(E, 2 * N).astype(np.float32) * w
            out = o[:N] + self._res_tail
            self._res_tail = o[N:]
            return out

        self._res_py_rev = np.maximum(py, 0.86 * self._res_py_rev).astype(np.float32)
        self._khung_hoa += 1
        sum_pd = float(np.sum(self._res_pd)) + 1e-6
        sum_pe = float(np.sum(self._res_pe)) + 1e-6
        sum_py = float(np.sum(self._res_py)) + 1e-6
        sum_px = float(np.sum(self._res_px)) + 1e-6
        sum_py_rev = float(np.sum(self._res_py_rev)) + 1e-6

        k_dt = self._dt_idx % self._dt_d.size
        self._dt_d[k_dt] = math.log1p(math.sqrt(float(np.mean(d * d))))
        self._dt_x[k_dt] = math.log1p(math.sqrt(float(np.mean(x_aln * x_aln))))
        self._dt_idx += 1

        r_short = 0.0
        if self._dt_idx >= 10:
            dd = self._dt_d - float(np.mean(self._dt_d))
            xx = self._dt_x - float(np.mean(self._dt_x))
            r_short = float(np.dot(dd, xx)) / (math.sqrt(float(np.dot(dd, dd) * np.dot(xx, xx))) + 1e-6)

        lin_echo_only = self._lin_locked and (sum_py > 0.35 * sum_pd) and (sum_pe < 0.38 * sum_pd)
        if lin_echo_only:
            inst_c = sum_pe / (sum_py + 1e-6)
            self._c_res = 0.90 * self._c_res + 0.10 * min(0.45, max(0.008, inst_c))
            inst_rev = sum_pe / (sum_py_rev + 1e-6)
            self._c_rev = 0.92 * self._c_rev + 0.08 * min(0.25, max(0.005, inst_rev))

        echo_only_cue = self._delay_locked and (lin_echo_only or (self._r_env >= 0.80 and r_short >= 0.78))
        if echo_only_cue and float(np.sum(px_aln)) > 1e5:
            self._acc_pd = 0.94 * self._acc_pd + 0.06 * pd
            self._acc_px = 0.94 * self._acc_px + 0.06 * px_aln
            tot_px = float(np.sum(self._acc_px))
            if tot_px > 1e5:
                self._erl_scalar = min(25.0, max(0.05, float(np.sum(self._acc_pd)) / tot_px))
                reg_h = 0.05 * float(np.mean(self._acc_px)) + 1e3
                self._h_mag2 = np.clip(self._acc_pd / (self._acc_px + reg_h), 0.02, 25.0).astype(np.float32)
                self._h_init = True

        s_env = self._h_mag2 * self._res_px
        broad_nl_floor = 0.015 * (float(np.mean(self._res_py)) if self._lin_locked else float(np.mean(s_env)))

        if self._lin_locked and sum_py > 1e4:
            # Bao gồm đuôi vang phòng muộn (quá độ dài P*N của bộ lọc tuyến tính) để không bật DT giả khi hết âm tiết,
            # nhưng chỉ nới hệ số đuôi khi tương quan đường bao còn cao (tránh giữ s_rev lớn khi người nhà nói chen).
            rev_mul = 3.5 if (self._r_env >= 0.76 and r_short >= 0.68) else 1.8
            s_rev = rev_mul * self._c_rev * self._res_py_rev
            s_res = np.maximum(np.maximum(1.15 * self._c_res * self._res_py, s_rev), broad_nl_floor)
            sum_s_res = float(np.sum(s_res)) + 1e-6
            inst_pe = float(np.sum(pe)) + 1e-6
            is_dt = (sum_pe > 1.45 * sum_s_res) or (inst_pe > 2.2 * sum_s_res)
        elif self._delay_locked and self._h_init:
            s_res = np.maximum(s_env, broad_nl_floor * 3.0)
            sum_s_env = max(float(np.sum(s_env)), self._erl_scalar * sum_px) + 1e-6
            excess = sum_pe / sum_s_env
            vb_pe = self._res_pe[VB_LO:VB_HI]
            vb_se = s_res[VB_LO:VB_HI]
            spec_exc = float(np.sum(np.maximum(0.0, vb_pe - 1.45 * vb_se))) / (float(np.sum(vb_pe)) + 1e-6)
            is_dt = (self._r_env < 0.80) or (r_short < 0.70) or (excess > 0.85) or (spec_exc > 0.04)
        else:
            s_res = 0.15 * self._res_py
            is_dt = True

        if is_dt:
            self._dt_hold = 12
        elif self._dt_hold > 0:
            self._dt_hold -= 1

        if self._dt_hold > 0:
            if self._lin_locked:
                beta, g_min = 0.12, 0.96
            else:
                beta, g_min = 0.01, 0.99
        else:
            beta, g_min = 3.5, 10.0 ** (-38.0 / 20.0)

        g = 1.0 - beta * s_res / (self._res_pe + 1e-3)
        g = np.clip(g, g_min, 1.0).astype(np.float32)
        g = np.convolve(np.pad(g, 1, mode="edge"), np.ones(3, dtype=np.float32) / 3.0, mode="valid")

        if float(np.mean(g)) < 0.7:
            self._khung_triet += 1

        cng_cap = (12.0 ** 2) * (2 * N) * 0.25
        cng_psd = np.minimum(self._noise_psd, cng_cap)
        phase = np.exp(1j * self._rng.uniform(0, 2 * np.pi, N + 1)).astype(np.complex64)
        cng = np.sqrt(np.maximum(0.0, 1.0 - g * g) * cng_psd).astype(np.float32) * phase
        cng[0] = 0.0
        cng[-1] = 0.0

        o = np.fft.irfft(E * g + cng, 2 * N).astype(np.float32) * w
        out = o[:N] + self._res_tail
        self._res_tail = o[N:]
        self.res_db = 0.98 * self.res_db + 0.02 * float(-10 * math.log10(float(np.mean(g * g)) + 1e-9))
        return out

    # -- ước lượng độ trễ lai loa → mic (Envelope NCC + GCC-PHAT) -------------------------------------
    @staticmethod
    def _ha(v: np.ndarray) -> np.ndarray:
        """Hạ tần số ×``DEC`` bằng trung bình (4 kHz) cho GCC-PHAT."""
        return v[:v.size // DEC * DEC].reshape(-1, DEC).mean(axis=1)

    def _uoc_luong_tre(self) -> None:
        win = int(1.0 * RATE) if self._delay_locked else int(1.2 * RATE)
        if self._n < self._ke or self._n < win:
            return
        self._ke = self._n + RATE // 5
        a = self._n - win
        d = self._near[(a + np.arange(win)) % H]
        x = self._far_block(a - TRE_TOI_DA, win + TRE_TOI_DA)
        if float(np.mean(x * x)) < NGUONG_LOA or float(np.mean(d * d)) < 1.0:
            return
        self.lan_uoc += 1

        # 1) Dạng sóng GCC-PHAT ở 4 kHz (loại 2 bin biên chống nhiễu giả)
        d_h, x_h = self._ha(d), self._ha(x)
        td = TRE_TOI_DA // DEC
        m = 1 << int(math.ceil(math.log2(x_h.size + d_h.size)))
        Xf, Df = np.fft.rfft(x_h, m), np.fft.rfft(d_h, m)
        cross = np.conj(Df) * Xf
        r = np.fft.irfft(cross / (np.abs(cross) + 1e-9), m)
        seg = r[:td + 1]
        seg_in = seg[2:-2] if seg.size > 6 else seg
        k_gcc = int(np.argmax(seg_in)) + (2 if seg.size > 6 else 0)
        tc_gcc = float(seg[k_gcc] / (np.median(np.abs(seg)) + 1e-9))
        tre_gcc = float((td - k_gcc) * DEC)

        # 2) Đường bao năng lượng NCC ở bước 8 ms (log1p(rms)) + nội suy parabol
        ed = np.log1p(np.sqrt(np.mean(d[:d.size // ENV_HOP * ENV_HOP].reshape(-1, ENV_HOP) ** 2, axis=1)))
        ex = np.log1p(np.sqrt(np.mean(x[:x.size // ENV_HOP * ENV_HOP].reshape(-1, ENV_HOP) ** 2, axis=1)))
        ed0 = ed - np.mean(ed)
        td_e = TRE_TOI_DA // ENV_HOP
        me = 1 << int(math.ceil(math.log2(ex.size + ed0.size)))
        ex_c = ex - np.mean(ex)
        corr_e = np.fft.irfft(np.conj(np.fft.rfft(ed0, me)) * np.fft.rfft(ex_c, me), me)[:td_e + 1]
        csum = np.concatenate([[0.0], np.cumsum(ex_c * ex_c)])
        L_e = ed0.size
        ex_en = csum[L_e:L_e + td_e + 1] - csum[:td_e + 1]
        ed_en = float(np.sum(ed0 * ed0))
        ncc = corr_e / (np.sqrt(np.maximum(ex_en * ed_en, 1e-9)))
        k_env = int(np.argmax(ncc))
        r_env = float(ncc[k_env])
        med_env = float(np.median(np.abs(ncc)))
        if 0 < k_env < td_e:
            y0, y1, y2 = float(ncc[k_env - 1]), float(ncc[k_env]), float(ncc[k_env + 1])
            denom = y0 - 2.0 * y1 + y2
            delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom)) if abs(denom) > 1e-9 else 0.0
        else:
            delta = 0.0
        tre_env = float((td_e - (k_env + delta)) * ENV_HOP)
        self._r_env = r_env

        env_ok = (r_env >= 0.55) and ((r_env - med_env) >= 0.25)
        # Đỉnh GCC-PHAT rất rõ (tc >= 20) không bị đánh lừa bởi đường bao tuần hoàn nên ưu tiên trực tiếp.
        gcc_strong = (tc_gcc >= 20.0) or ((tc_gcc >= 12.0) and (not env_ok or abs(tre_gcc - tre_env) <= 1024))
        gcc_fallback = (not env_ok) and (tc_gcc >= (14.0 if self._delay_locked else 8.0))

        if not env_ok and not gcc_fallback:
            self.tin_cay = max(tc_gcc, r_env * 10.0)
            self.dinh_ms = round((tre_gcc if tc_gcc >= 6.0 else tre_env) * 1000 / RATE)
            return

        t_center = float(self._n - win * 0.5)
        if gcc_strong or gcc_fallback:
            tre_w = tre_gcc
            tre_e = tre_env if env_ok else tre_gcc
            tc = max(tc_gcc, r_env * 25.0 if env_ok else 0.0)
            self.tin_cay = tc
            self.dinh_ms = round(tre_w * 1000 / RATE)
            if not self._delay_locked:
                if tc >= 12.0 or (self._ung_vien is not None and abs(self._ung_vien - tre_w) <= RATE // 20):
                    self._delay_f = tre_w
                    self._delay_env_f = tre_e
                    self.delay = int(round(tre_w))
                    self._delay_rate = 0.0
                    self.W[:] = 0
                    self._Ws[:] = 0
                    self._Xhist[:] = 0
                    self._lin_locked = False
                    self._c_res = 0.8
                    self._delay_locked = True
                    self._tre_hist = [(t_center, tre_e)]
                    self._ung_vien = None
                else:
                    self._ung_vien = tre_w
            else:
                self._delay_rate = 0.0
                if env_ok:
                    self._delay_env_f = tre_e
                # Tránh nhảy độ trễ giả khi bộ lọc đang khoá tốt mà mic chỉ còn đuôi vang nhỏ sau khi loa nghỉ.
                d_active = float(np.mean(d * d)) >= max(400.0, 0.08 * self._sd)
                if (not self._lin_locked or (self._sem > 0.90 * self._sd and d_active)) and abs(tre_w - self._delay_f) > RATE // 50:
                    if self._jump_cand is not None and abs(self._jump_cand - tre_w) <= RATE // 40:
                        self._delay_f = tre_w
                        self.delay = int(round(tre_w))
                        self.W[:] = 0
                        self._Ws[:] = 0
                        self._Xhist[:] = 0
                        self._lin_locked = False
                        self._c_res = 0.8
                        self._jump_cand = None
                    else:
                        self._jump_cand = tre_w
                else:
                    self._jump_cand = None
                    self.delay = int(round(self._delay_f))
            return

        # Nhánh bám trễ trôi liên tục CHỈ dùng tre_env (không bao giờ trộn tre_gcc vào _tre_hist).
        tre_track = tre_env
        tc = r_env * 25.0
        self.tin_cay = tc
        self.dinh_ms = round(tre_track * 1000 / RATE)
        if not self._delay_locked:
            if tc >= 12.0 or (self._ung_vien is not None and abs(self._ung_vien - tre_track) <= RATE // 20):
                self._delay_f = tre_track
                self._delay_env_f = tre_track
                self.delay = int(round(tre_track))
                self.W[:] = 0
                self._Ws[:] = 0
                self._Xhist[:] = 0
                self._lin_locked = False
                self._c_res = 0.8
                self._delay_locked = True
                self._tre_hist = [(t_center, tre_track)]
                self._ung_vien = None
            else:
                self._ung_vien = tre_track
        else:
            pred_center = self._delay_env_f - self._delay_rate * (win * 0.5)
            err = tre_track - pred_center
            if abs(err) > RATE // 10:
                if self._jump_cand is not None and abs(self._jump_cand - tre_track) <= RATE // 20:
                    self._delay_f = tre_track
                    self._delay_env_f = tre_track
                    self.delay = int(round(tre_track))
                    self._delay_rate = 0.0
                    self.W[:] = 0
                    self._Ws[:] = 0
                    self._Xhist[:] = 0
                    self._lin_locked = False
                    self._c_res = 0.8
                    self._tre_hist = [(t_center, tre_track)]
                    self._jump_cand = None
                else:
                    self._jump_cand = tre_track
            else:
                self._jump_cand = None
                self._tre_hist.append((t_center, tre_track))
                if len(self._tre_hist) > 10:
                    del self._tre_hist[0]
                if len(self._tre_hist) >= 4:
                    ts = np.array([p[0] for p in self._tre_hist], dtype=np.float64)
                    ds = np.array([p[1] for p in self._tre_hist], dtype=np.float64)
                    t_m, d_m = float(np.mean(ts)), float(np.mean(ds))
                    var_t = float(np.sum((ts - t_m) ** 2))
                    if var_t > 1e6:
                        slope = float(np.sum((ts - t_m) * (ds - d_m)) / var_t)
                        if abs(slope) < 0.04:
                            if abs(slope) < 0.002:
                                slope = 0.0
                            alpha_r = 0.25 if len(self._tre_hist) <= 6 else 0.55
                            self._delay_rate = alpha_r * self._delay_rate + (1.0 - alpha_r) * slope
                        proj_now = d_m + self._delay_rate * (self._n - t_m)
                        self._delay_env_f = max(0.0, min(float(TRE_TOI_DA), proj_now))
                        self.delay = int(round(self._delay_env_f))
                        if abs(proj_now - self._delay_f) > 512:
                            self._delay_f = self._delay_env_f
                else:
                    self._delay_env_f = tre_track
                    self.delay = int(round(tre_track))
