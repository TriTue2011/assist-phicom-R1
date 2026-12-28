"""Bộ gửi AirPlay 1 (RAOP) RIÊNG của tích hợp: không dùng ``apple_tv``/``pyatv``, không thêm thư viện Python nào.

Chủ máy 29/10/2026: «Tích hợp riêng vào custom, không phụ thuộc bên khác để kiểm soát dễ hơn». Loa R1 báo (mDNS ``_raop._tcp``) ``cn=0,1`` (PCM, ALAC),
``et=0,1`` (không mã hoá hoặc RSA), ``tp=UDP`` — nhưng THẬT RA chỉ nhận **ALAC + AES (khoá bọc RSA)**: bộ nhận của loa là Shairport đời đầu, ``ANNOUNCE`` thiếu
``rsaaeskey`` / ``aesiv`` / ``fmtp`` là trả ``400`` (đo trên hai loa thật 25/12/2026: PCM ``L16`` và ALAC không mã hoá đều 400, ALAC + AES chạy trọn phiên). Ta gửi khung
ALAC kiểu «không nén» (chỉ đóng gói bit, không mất tiếng, không cần bộ nén).

Giao thức (đặc tả không chính thức của RAOP + mã ``libraop`` MIT làm đối chiếu; đã chạy thử với loa giả cục bộ, xem ``tests/fake_raop.py``):

* RTSP/TCP: ``OPTIONS`` → ``ANNOUNCE`` (SDP) → ``SETUP`` (``Transport`` nêu cổng ``control_port``/``timing_port`` của ta; loa trả ``server_port``, ``control_port``,
  ``timing_port``) → ``RECORD`` (``RTP-Info: seq;rtptime``; loa trả ``Audio-Latency`` tính bằng KHUNG) → ``SET_PARAMETER volume`` → ``FLUSH`` (tạm dừng) → ``TEARDOWN``.
* RTP/UDP tới ``server_port``: gói 352 khung (khung ALAC, các khối 16 byte trọn vẹn được mã AES-128-CBC, mỗi gói bắt đầu lại từ IV), kiểu 0x60, gói ĐẦU sau RECORD/FLUSH đặt bit marker (0xE0).
* Kênh điều khiển (UDP): ta gửi gói đồng bộ kiểu 0xD4 mỗi giây (20 byte: dấu thời gian RTP trừ độ trễ, NTP, dấu thời gian RTP hiện tại); loa gửi yêu cầu gửi lại kiểu
  0xD5 (8 byte), ta trả kiểu 0xD6 kèm nguyên gói RTP cũ.
* Kênh timing (UDP): loa hỏi kiểu 0xD2 (32 byte), ta trả kiểu 0xD3 (tham chiếu = giờ gửi của yêu cầu, giờ nhận, giờ gửi).

Gửi theo thời gian thật (mỗi gói đúng khe 8 ms), sớm hơn khe ``DAN_DAU`` giây để chịu trễ của vòng lặp; loa đệm ``Audio-Latency`` (mặc định 2 giây) rồi mới phát. Tạm dừng
= ``FLUSH`` (loa bỏ phần đệm ngay) + giữ lại phần CHƯA KỊP NGHE trong lịch sử để phát lại khi tiếp tục, nên tiếp tục đúng chỗ đã dừng. Hết bài thì chờ loa phát nốt phần đệm rồi mới ``TEARDOWN``
(đóng sớm sẽ cụt ~2 giây cuối).

Nguồn tiếng do bên gọi đưa vào (``tai_pcm``: iterator bất đồng bộ PCM16 LE 44,1 kHz 2 kênh, độ dài khúc tuỳ ý): bộ giải mã (ffmpeg) nằm ngoài tệp này nên test tiêm được."""

from __future__ import annotations

import array
import asyncio
import base64
import contextlib
import logging
import os
import random
import shutil
import struct
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable

from cryptography.hazmat.primitives import hashes            # gói lõi của Home Assistant
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_LOGGER = logging.getLogger(__name__)

SAMPLE_RATE = 44100
BYTE_MAU = 4                                    # 2 kênh × 16 bit
KHUNG_MOI_GOI = 352
BYTE_MOI_GOI = KHUNG_MOI_GOI * BYTE_MAU         # 1408
GOI_S = KHUNG_MOI_GOI / SAMPLE_RATE             # ~7,98 ms
DO_TRE_MAC_DINH = 2 * SAMPLE_RATE               # khung; dùng khi loa không báo Audio-Latency
DO_TRE_TOI_DA = 5 * SAMPLE_RATE                 # loa báo quá lớn thì cắt (tránh lịch sử phình)
DAN_DAU = 0.25                                  # gửi sớm hơn khe thời gian thật ngần này giây
DONG_BO_S = 1.0                                 # chu kỳ gói đồng bộ
GIU_KET_NOI_S = 20.0                            # OPTIONS giữ kết nối RTSP
CHO_RTSP_S = 5.0                                # chờ nối TCP / một phản hồi RTSP
DUONG_MAC_DINH_PORT = 5012                      # cổng RAOP loa R1 báo qua mDNS (đo 28/10/2026)
NTP_LECH = 2208988800                           # giây từ 1900 tới 1970
DEM_GUI_LAI = 512                               # số gói giữ để trả lời yêu cầu gửi lại

TRANG_THAI = ("ket_noi", "phat", "tam_dung", "xong")


class LoiAirPlay(Exception):
    """Không nối/không phát được qua AirPlay (loa từ chối, mất kết nối, bộ giải mã hỏng)."""


class LoiDutRtsp(LoiAirPlay):
    """Loa đóng / reset kết nối RTSP (hay gặp khi mở phiên mới ngay sau khi đóng phiên cũ): mở lại sau giây lát thì được."""


class LoiKhongNoi(LoiAirPlay):
    """Chưa mở được kết nối TCP tới cổng RAOP của loa (loa vừa bật AirPlay có thể cần vài trăm mili giây): đáng thử lại."""


# ── Đóng gói (hàm thuần, test trực tiếp) ─────────────────────────────────────

def ap_he_so(pcm_le: bytes, he_so: float) -> bytes:
    """Nhân PCM16 LE với ``he_so`` (0..1 giảm; >1 tăng, bị cắt ở ±32767). 1.0 trả đúng đối tượng vào: không tốn gì."""
    if he_so == 1.0:
        return pcm_le
    a = array.array("h")
    a.frombytes(pcm_le)
    toi, toi_thieu = 32767, -32768
    return array.array("h", [toi_thieu if v < toi_thieu else toi if v > toi else v for v in (int(x * he_so) for x in a)]).tobytes()


def goi_am_thanh(seq: int, ts: int, ssrc: int, pcm_le: bytes, dau: bool, he_so: float = 1.0) -> bytes:
    """Gói RTP: 12 byte tiêu đề + PCM big-endian. ``dau``: gói đầu sau RECORD/FLUSH (bit marker). ``he_so``: âm lượng MEDIA phần mềm
    (độc lập với âm lượng loa và với tin báo — xem ``settings.am_luong_media``)."""
    a = array.array("h")
    a.frombytes(ap_he_so(pcm_le, he_so))
    if sys.byteorder == "little":
        a.byteswap()
    return struct.pack(">BBHII", 0x80, 0x60 | (0x80 if dau else 0), seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc & 0xFFFFFFFF) + a.tobytes()


def khung_alac(pcm_be: bytes) -> bytes:
    """Khung ALAC «không nén» cho đúng một gói 352 khung 16 bit 2 kênh: tiêu đề 23 bit (2 kênh, cỡ mặc định, cờ không nén), mẫu big-endian, dấu kết 111."""
    so_bit = 23 + len(pcm_be) * 8 + 3
    dem = -so_bit % 8
    v = (((1 << 20) | 1) << (len(pcm_be) * 8 + 3)) | (int.from_bytes(pcm_be, "big") << 3) | 0b111
    return (v << dem).to_bytes((so_bit + dem) // 8, "big")


#: Khoá công khai AirPort Express: có trong mọi bộ gửi RAOP nguồn mở, khớp với khoá riêng mà Shairport công bố (không phải bí mật).
_AIRPORT_N = ("59dE8qLieItsH1WgjrcFRKj6eUWqi+bGLOX1HL3U3GhC/j0Qg90u3sG/1CUtwC5vOYvfDmFI6oSFXi5ELabWJmT2dKHzBJKa3k9ok+8t9ucRqMd6DZHJ2YCCLlDR"
              "KSKv6kDqnw4UwPdpOMXziC/AMj3Z/lUVX1G7WSHCAWKf1zNS1eLvqr+boEjXuBOitnZ/bDzPHrTOZz0Dew0uowxf/+sG+NCK3eQJVxqcaJ/vEHKIVd2M+5qL71yJ"
              "Q+87X6oV3eaYvt3zWZYD6z5vYTcrtij2VZ9Zmni/UAaHqn9JdsBWLUEpVviYnhimNVvYFZeCXg/IdTQ+x4IRdiXNv5hEew==")
KHOA_CONG_KHAI = rsa.RSAPublicNumbers(65537, int.from_bytes(base64.b64decode(_AIRPORT_N), "big")).public_key()


class MaHoa:
    """Khoá AES của một phiên. Thuật toán (OAEP-SHA1, CBC lặp IV mỗi gói) do giao thức RAOP quy định, chỉ để loa chịu nhận, không nhằm giữ bí mật."""

    def __init__(self) -> None:
        self._khoa, self._iv = os.urandom(16), os.urandom(16)

    def sdp(self) -> str:
        boc = KHOA_CONG_KHAI.encrypt(self._khoa, padding.OAEP(padding.MGF1(hashes.SHA1()), hashes.SHA1(), None))  # nosec B303
        return "".join(f"a={ten}:{base64.b64encode(x).decode().rstrip('=')}\r\n" for ten, x in (("rsaaeskey", boc), ("aesiv", self._iv)))

    def goi(self, rtp: bytes) -> bytes:
        """Gói RTP mang PCM big-endian → gói RTP mang khung ALAC đã mã. Phần lẻ cuối (< 16 byte) để nguyên, đúng như loa giải."""
        than = khung_alac(rtp[12:])
        chan = len(than) & ~15
        ma = Cipher(algorithms.AES(self._khoa), modes.CBC(self._iv)).encryptor()
        return rtp[:12] + ma.update(than[:chan]) + than[chan:]


def ntp_tu(thoi_gian_unix: float) -> tuple[int, int]:
    giay = int(thoi_gian_unix)
    return (giay + NTP_LECH) & 0xFFFFFFFF, int((thoi_gian_unix - giay) * (1 << 32)) & 0xFFFFFFFF


def goi_dong_bo(ts_hien_tai: int, do_tre: int, thoi_gian_unix: float, dau: bool) -> bytes:
    """Gói đồng bộ 20 byte: [0x80|0x10 nếu đầu][0xD4][seq=7][ts-trễ][NTP giây][NTP phân số][ts]."""
    giay, frac = ntp_tu(thoi_gian_unix)
    return struct.pack(">BBHIIII", 0x80 | (0x10 if dau else 0), 0xD4, 7, (ts_hien_tai - do_tre) & 0xFFFFFFFF, giay, frac, ts_hien_tai & 0xFFFFFFFF)


def tra_loi_timing(yeu_cau: bytes, thoi_gian_unix: float) -> bytes | None:
    """Loa hỏi kiểu 0xD2 (32 byte); trả kiểu 0xD3: tham chiếu = giờ gửi của yêu cầu, rồi giờ nhận, giờ gửi (cùng một giá trị)."""
    if len(yeu_cau) < 32 or (yeu_cau[1] & 0x7F) != 0x52:
        return None
    giay, frac = ntp_tu(thoi_gian_unix)
    now = struct.pack(">II", giay, frac)
    return struct.pack(">BBH4x", 0x80, 0xD3, 7) + yeu_cau[24:32] + now + now


def doc_yeu_cau_gui_lai(goi: bytes) -> tuple[int, int] | None:
    """Yêu cầu gửi lại kiểu 0xD5: [4 byte tiêu đề][seq đầu: 2][số gói: 2]."""
    if len(goi) < 8 or (goi[1] & 0x7F) != 0x55:
        return None
    return struct.unpack(">HH", goi[4:8])


def goi_gui_lai(goi_rtp: bytes) -> bytes:
    return struct.pack(">BBH", 0x80, 0xD6, 1) + goi_rtp


def tu_am_luong(muc: float) -> float:
    """0..1 → dB: 0 là tắt tiếng (-144), còn lại -30..0 (đúng thang RAOP)."""
    muc = min(max(float(muc), 0.0), 1.0)
    return -144.0 if muc <= 0 else round(-30.0 + 30.0 * muc, 6)


def tron_tin(nhac_le: bytes, tin_le: bytes, he_so_nhac: float) -> bytes:
    """Cộng tin báo vào nhạc (PCM16 LE cùng độ dài); nhạc nhân ``he_so_nhac`` trước, tổng bị cắt ở biên 16 bit (không tràn thành tiếng nổ)."""
    a, b = array.array("h"), array.array("h")
    a.frombytes(nhac_le)
    b.frombytes(tin_le)
    return array.array("h", [-32768 if v < -32768 else 32767 if v > 32767 else v
                             for v in (int(x * he_so_nhac) + y for x, y in zip(a, b))]).tobytes()


class TinChen:
    """Tin báo TRỘN vào nhạc của một ``PhienAirPlay`` đang phát (``PhienAirPlay.chen``).

    Vì sao trộn ở đây: ứng dụng phát của loa (``com.phicomm.speaker.player`` 0.2.5, ``EasyPlayer.PlayingToPlaying``) chỉ cho MỘT nguồn phát; nguồn
    mới (DLNA hay AirPlay) làm nguồn cũ bị ``stop()``, tắt luôn bộ nhận của nó và không tự phát lại. Hai đường không bao giờ cùng ra tiếng được."""

    SAN_BYTE = SAMPLE_RATE * BYTE_MAU // 4       # đủ 0,25 giây (hoặc hết tin) mới bắt đầu trộn: khỏi hụt tiếng ở đầu tin
    DEM_BYTE = SAMPLE_RATE * BYTE_MAU * 5        # giải mã trước tối đa 5 giây

    def __init__(self, tai_pcm: Callable[[], AsyncIterator[bytes]], he_so_nhac: float = 1.0) -> None:
        self.he_so_nhac = he_so_nhac             # âm lượng NHẠC trong lúc tin nói (1.0 = giữ nguyên)
        self.san = asyncio.Event()               # sẵn sàng trộn, hoặc đã hỏng (xem ``loi``)
        self.xong = asyncio.Event()              # đã trộn hết, hỏng, hoặc bị huỷ
        self.loi: Exception | None = None
        self.bi_huy = False
        self._buf = bytearray()
        self._het = False
        self._cho_trong = asyncio.Event()
        self._tac = asyncio.get_running_loop().create_task(self._doc(tai_pcm), name="r1 airplay tin")

    async def _doc(self, tai_pcm: Callable[[], AsyncIterator[bytes]]) -> None:
        nguon = tai_pcm()
        co_tieng = False
        try:
            async for chunk in nguon:
                co_tieng = co_tieng or bool(chunk)
                self._buf += chunk
                if len(self._buf) >= self.SAN_BYTE:
                    self.san.set()
                while len(self._buf) >= self.DEM_BYTE:
                    self._cho_trong.clear()
                    await self._cho_trong.wait()
        except Exception as exc:  # noqa: BLE001 — tin hỏng không được phá nhạc: đã có tiếng thì nói nốt phần có, chưa thì báo bên gọi
            if co_tieng:
                _LOGGER.warning("airplay: tin báo đứt giữa chừng (%s)", exc)
            else:
                self.loi = exc
        finally:
            aclose = getattr(nguon, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()
        if not co_tieng:
            self.loi = self.loi or LoiAirPlay("tin báo không có tiếng nào")
            self.xong.set()
        self._het = True
        self.san.set()

    def lay(self, n: int) -> bytes:
        """``n`` byte kế tiếp, thiếu thì bù im lặng (bộ giải mã chậm: nhạc vẫn chạy đều). Lấy hết thì đặt ``xong``."""
        ra = bytes(self._buf[:n])
        del self._buf[:n]
        self._cho_trong.set()
        if self._het and not self._buf:
            self.xong.set()
        return ra + b"\x00" * (n - len(ra))

    def huy(self) -> None:
        if not self.xong.is_set():
            self.bi_huy = True
        self._tac.cancel()
        self.san.set()
        self.xong.set()


# ── RTSP tối giản ────────────────────────────────────────────────────────────

class _Rtsp:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._r, self._w = reader, writer
        self._cseq = 0
        self._khoa = asyncio.Lock()
        self.phien: str | None = None

    async def yeu_cau(self, phuong_thuc: str, url: str, dau: dict[str, str] | None = None, than: bytes = b"") -> tuple[int, dict[str, str], bytes]:
        async with self._khoa:
            self._cseq += 1
            d = {"CSeq": str(self._cseq), "User-Agent": "AirPlay/1.0 r1_speaker", "Client-Instance": "52314E4F5253", "DACP-ID": "52314E4F5253",
                 "Active-Remote": "1986535575", **(dau or {})}
            if self.phien and "Session" not in d:
                d["Session"] = self.phien
            if than:
                d["Content-Length"] = str(len(than))
            msg = f"{phuong_thuc} {url} RTSP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k, v in d.items()) + "\r\n"
            self._w.write(msg.encode("ascii") + than)
            await asyncio.wait_for(self._w.drain(), CHO_RTSP_S)
            dong_dau = await asyncio.wait_for(self._r.readline(), CHO_RTSP_S)
            if not dong_dau:
                raise LoiDutRtsp("loa đóng kết nối RTSP")
            try:
                ma = int(dong_dau.split()[1])
            except (IndexError, ValueError) as exc:
                raise LoiAirPlay(f"phản hồi RTSP lạ: {dong_dau[:40]!r}") from exc
            dau_tl: dict[str, str] = {}
            while True:
                dong = await asyncio.wait_for(self._r.readline(), CHO_RTSP_S)
                if dong in (b"\r\n", b"\n", b""):
                    break
                k, _, v = dong.decode("latin-1").partition(":")
                dau_tl[k.strip().lower()] = v.strip()
            do_dai = int(dau_tl.get("content-length", "0") or 0)
            than_tl = await asyncio.wait_for(self._r.readexactly(do_dai), CHO_RTSP_S) if 0 < do_dai <= 65536 else b""
            return ma, dau_tl, than_tl

    def dong(self) -> None:
        with contextlib.suppress(Exception):
            self._w.close()


class _Giao(asyncio.DatagramProtocol):
    def __init__(self, khi_nhan: Callable[[bytes, tuple], None] | None = None) -> None:
        self.khi_nhan, self.tp = khi_nhan, None

    def connection_made(self, transport) -> None:
        self.tp = transport

    def datagram_received(self, data: bytes, addr) -> None:
        if self.khi_nhan is not None:
            self.khi_nhan(data, addr)


class NguonSan:
    """Nguồn PCM đã giải mã được khúc ĐẦU: đổi nguồn (tua) chỉ xảy ra khi tiếng mới đã sẵn, nguồn hỏng thì nhạc cũ không bị đụng tới."""

    def __init__(self, gen: AsyncIterator[bytes], dau: bytes) -> None:
        self._gen, self._dau = gen, dau

    @classmethod
    async def mo(cls, tai_pcm: Callable[[], AsyncIterator[bytes]], toi_da: float) -> NguonSan:
        gen = tai_pcm()
        try:
            async with asyncio.timeout(toi_da):
                async for dau in gen:
                    if dau:
                        return cls(gen, dau)
            raise LoiAirPlay("nguồn không có tiếng nào ở vị trí này")
        except BaseException as exc:
            with contextlib.suppress(Exception):
                await gen.aclose()
            if isinstance(exc, TimeoutError):
                raise LoiAirPlay(f"nguồn chưa có tiếng sau {toi_da:.0f} giây") from exc
            raise

    def __aiter__(self) -> NguonSan:
        return self

    async def __anext__(self) -> bytes:
        dau, self._dau = self._dau, b""
        return dau or await anext(self._gen)

    async def aclose(self) -> None:
        await self._gen.aclose()


# ── Phiên phát ───────────────────────────────────────────────────────────────

class PhienAirPlay:
    """Một lượt phát tới một loa. ``chay()`` chạy trọn: mở → phát → chờ phát nốt phần đệm → TEARDOWN; huỷ tác vụ là dừng (vẫn TEARDOWN).

    ``da_bat_dau`` được đặt khi gói âm thanh đầu tiên đã gửi đi (sau bắt tay RTSP và khi bộ giải mã đã ra byte đầu); ném ``LoiAirPlay`` trước lúc đó là «không bắt đầu được»."""

    def __init__(self, host: str, port: int, tai_pcm: Callable[[], AsyncIterator[bytes]], *, tren_doi: Callable[[str], None] | None = None,
                 he_so: Callable[[], float] | None = None,
                 cho_dong_bo: Callable[[], Awaitable[None]] | None = None) -> None:
        self.host, self.port = host, int(port)
        self._cho_dong_bo = cho_dong_bo  # phát NHÓM: chờ mọi loa bắt tay xong rồi cùng bắt đầu gửi (xem ``NguonChung``)
        self._he_so = he_so            # đọc MỖI gói: đổi âm lượng media có hiệu lực ngay, không cần mở lại phiên
        self._tai_pcm, self._tren_doi = tai_pcm, tren_doi
        self.trang_thai = "ket_noi"
        self.da_bat_dau = asyncio.Event()
        self.do_tre_khung = DO_TRE_MAC_DINH
        self._seq0 = random.getrandbits(16)  # nosec B311 — số thứ tự/định danh RTP theo đặc tả, không phải bí mật
        self._ts0 = random.getrandbits(32)  # nosec B311 — số thứ tự/định danh RTP theo đặc tả, không phải bí mật
        self._ssrc = random.getrandbits(32)  # nosec B311 — số thứ tự/định danh RTP theo đặc tả, không phải bí mật
        self._n = 0                              # chỉ số gói vận chuyển đã gửi
        self._neo_t = 0.0                        # mốc (đồng hồ đơn điệu) khớp với gói số ``_neo_n``
        self._neo_n = 0
        self._dau = True                         # gói kế tiếp là gói đầu (marker + đồng bộ đầu)
        self._lich_su: deque[tuple[float, bytes]] = deque()   # (giờ gửi, PCM) các gói gửi trong khoảng độ trễ
        self._dem: dict[int, bytes] = {}         # seq → gói RTP, để gửi lại
        self._chay_duoc = asyncio.Event()
        self._chay_duoc.set()
        self._ev_tam_dung = asyncio.Event()      # đặt khi đang tạm dừng: đánh thức các vòng chờ
        self._lai: deque[bytes] = deque()        # PCM cần phát lại sau khi tiếp tục
        self._vt_goc = 0.0                       # giây đã nghe tính tới lần tạm dừng gần nhất
        self._nghe_t0 = 0.0                      # mốc đồng hồ đơn điệu mà tiếng đầu BẮT ĐẦU được nghe
        self._am_luong: float | None = None
        self._ma = MaHoa()
        self._rtsp: _Rtsp | None = None
        self._url = ""
        self._ctrl: _Giao | None = None
        self._timing: _Giao | None = None
        self._data: _Giao | None = None
        self._dich_ctrl: tuple[str, int] | None = None
        self._dich_data: tuple[str, int] | None = None
        self._nen: list[asyncio.Task] = []
        self._so_goi_gui = 0
        self._so_gui_lai = 0
        self._tin: TinChen | None = None         # tin báo đang trộn vào nhạc
        self._tac_nguon: asyncio.Task | None = None   # đang gửi nguồn hiện tại
        self._ke: NguonSan | None = None         # nguồn sẽ thay nguồn hiện tại (tua)
        self._noi: object | None = None          # lượt đọc tin đang chạy trong lúc nhạc tạm dừng (xem ``_noi_khi_dung``)
        self._tac_noi: set[asyncio.Task] = set()
        self._danh_thuc = asyncio.Event()        # tạm dừng / có tin chen: đánh thức ``_cho_phat_not``

    # ── trạng thái ───────────────────────────────────────────────

    def _dat(self, tt: str) -> None:
        if tt != self.trang_thai:
            self.trang_thai = tt
            if self._tren_doi is not None:
                try:
                    self._tren_doi(tt)
                except Exception as exc:  # noqa: BLE001 — bên nghe hỏng không được phá luồng phát
                    _LOGGER.warning("airplay: bên nghe trạng thái lỗi (%s)", type(exc).__name__)

    @property
    def vi_tri(self) -> float:
        """Giây ĐÃ NGHE (không tính phần còn nằm trong bộ đệm của loa)."""
        if self.trang_thai == "phat":
            return self._vt_goc + max(0.0, time.monotonic() - self._nghe_t0)
        return self._vt_goc

    @property
    def thong_ke(self) -> dict[str, int]:
        return {"goi_da_gui": self._so_goi_gui, "goi_gui_lai": self._so_gui_lai}

    # ── chạy ─────────────────────────────────────────────────────

    async def chay(self) -> str:
        phat = None
        try:
            await self._mo()
            phat = asyncio.get_running_loop().create_task(self._phat(), name="r1 airplay phat")
            xong, _ = await asyncio.wait({phat, *self._nen}, return_when=asyncio.FIRST_COMPLETED)
            for t in xong:
                t.result()                          # tác vụ nền hoặc luồng phát hỏng → ném LoiAirPlay lên bên gọi
            return "finished"
        finally:
            if phat is not None and not phat.done():
                phat.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await phat
            await asyncio.shield(self._dong())

    async def _mo(self) -> None:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), CHO_RTSP_S)
        except (OSError, TimeoutError) as exc:
            raise LoiKhongNoi(f"không nối được AirPlay {self.host}:{self.port}: {exc!r}") from exc
        self._rtsp = _Rtsp(reader, writer)
        local = writer.get_extra_info("sockname")[0]
        sid = random.getrandbits(32)  # nosec B311 — số thứ tự/định danh RTP theo đặc tả, không phải bí mật
        self._url = f"rtsp://{local}/{sid}"
        try:
            ma, _, _ = await self._rtsp.yeu_cau("OPTIONS", "*")
            self._kiem(ma, "OPTIONS")
            sdp = (f"v=0\r\no=iTunes {sid} 0 IN IP4 {local}\r\ns=iTunes\r\nc=IN IP4 {self.host}\r\nt=0 0\r\n"
                   "m=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
                   f"a=fmtp:96 {KHUNG_MOI_GOI} 0 16 40 10 14 2 255 0 0 {SAMPLE_RATE}\r\n{self._ma.sdp()}").encode("ascii")
            ma, _, _ = await self._rtsp.yeu_cau("ANNOUNCE", self._url, {"Content-Type": "application/sdp"}, sdp)
            self._kiem(ma, "ANNOUNCE")
            loop = asyncio.get_running_loop()
            # Ba cổng UDP chỉ nghe trên địa chỉ cục bộ đang nói chuyện với loa (không mở ra mọi giao diện mạng).
            self._ctrl = _Giao(self._khi_nhan_ctrl)
            await loop.create_datagram_endpoint(lambda: self._ctrl, local_addr=(local, 0))
            self._timing = _Giao(self._khi_nhan_timing)
            await loop.create_datagram_endpoint(lambda: self._timing, local_addr=(local, 0))
            self._data = _Giao()
            await loop.create_datagram_endpoint(lambda: self._data, local_addr=(local, 0))
            cp, tp = self._ctrl.tp.get_extra_info("sockname")[1], self._timing.tp.get_extra_info("sockname")[1]
            ma, dau, _ = await self._rtsp.yeu_cau(
                "SETUP", self._url, {"Transport": f"RTP/AVP/UDP;unicast;interleaved=0-1;mode=record;control_port={cp};timing_port={tp}"})
            self._kiem(ma, "SETUP")
            cong = dict(p.split("=", 1) for p in dau.get("transport", "").split(";") if "=" in p)
            try:
                self._dich_data = (self.host, int(cong["server_port"]))
                self._dich_ctrl = (self.host, int(cong["control_port"]))
            except (KeyError, ValueError) as exc:
                raise LoiAirPlay(f"SETUP không trả cổng: {dau.get('transport')!r}") from exc
            self._rtsp.phien = dau.get("session") or "1"
            ma, dau, _ = await self._rtsp.yeu_cau("RECORD", self._url, {"Range": "npt=0-", "RTP-Info": f"seq={self._seq0};rtptime={self._ts0}"})
            self._kiem(ma, "RECORD")
            with contextlib.suppress(ValueError):
                self.do_tre_khung = min(max(int(dau.get("audio-latency", "")), 0), DO_TRE_TOI_DA) or DO_TRE_MAC_DINH
            if self._am_luong is not None:
                await self._gui_am_luong()
        except (ConnectionError, asyncio.IncompleteReadError) as exc:
            raise LoiDutRtsp(f"lỗi bắt tay AirPlay: {exc!r}") from exc
        except (OSError, TimeoutError) as exc:
            raise LoiAirPlay(f"lỗi bắt tay AirPlay: {exc!r}") from exc
        self._nen = [asyncio.get_running_loop().create_task(self._vong_dong_bo(), name="r1 airplay sync"),
                     asyncio.get_running_loop().create_task(self._vong_giu_ket_noi(), name="r1 airplay keepalive")]

    @staticmethod
    def _kiem(ma: int, buoc: str) -> None:
        if ma != 200:
            raise LoiAirPlay(f"loa từ chối {buoc}: RTSP {ma}")

    # ── gửi âm thanh ─────────────────────────────────────────────

    def _do_tre_s(self) -> float:
        return self.do_tre_khung / SAMPLE_RATE

    def _neo(self, t: float) -> None:
        self._neo_t, self._neo_n = t, self._n
        self._dau = True
        self._nghe_t0 = t + self._do_tre_s()

    async def _phat(self) -> None:
        loop = asyncio.get_running_loop()
        if self._cho_dong_bo is not None:
            await self._cho_dong_bo()           # neo thời gian SAU điểm hẹn chung, không trước: các loa cùng một mốc
        self._neo(loop.time())
        nguon = self._tai_pcm()
        try:
            while True:
                self._tac_nguon = tac = loop.create_task(self._phat_nguon(nguon), name="r1 airplay nguon")
                try:
                    await asyncio.wait({tac})
                finally:
                    if not tac.done():
                        tac.cancel()
                        await asyncio.wait({tac})
                if self._ke is None:
                    tac.result()
                    return
                if not tac.cancelled():
                    tac.exception()                 # nguồn cũ hỏng đúng lúc bị thay: không còn ý nghĩa
                nguon, self._ke = self._ke, None
        finally:
            if self._ke is not None:
                with contextlib.suppress(Exception):
                    await self._ke.aclose()

    async def _phat_nguon(self, nguon: AsyncIterator[bytes]) -> None:
        """Gửi trọn một nguồn rồi chờ loa phát nốt phần đệm. Bị huỷ (đổi nguồn / dừng) thì đóng nguồn."""
        buf = bytearray()
        try:
            try:
                async for chunk in nguon:
                    buf += chunk
                    while len(buf) >= BYTE_MOI_GOI:
                        goi = bytes(buf[:BYTE_MOI_GOI])
                        del buf[:BYTE_MOI_GOI]
                        await self._gui_goi(goi)
            except LoiAirPlay:
                raise
            except Exception as exc:  # noqa: BLE001 — nguồn/bộ giải mã hỏng: báo thành lỗi AirPlay, kèm kiểu lỗi
                raise LoiAirPlay(f"nguồn tiếng lỗi: {type(exc).__name__}: {exc}") from exc
            if buf:
                await self._gui_goi(bytes(buf) + b"\x00" * (BYTE_MOI_GOI - len(buf)))
            if not self.da_bat_dau.is_set():
                raise LoiAirPlay("nguồn không có tiếng nào")
            while True:
                while self._tin is not None:    # hết bài mà tin còn dở (hoặc tới lúc loa đang phát nốt phần đệm): nói nốt trên nền im lặng
                    await self._gui_goi(b"\x00" * BYTE_MOI_GOI)
                await self._cho_phat_not()
                if self._tin is None:
                    break
        finally:
            aclose = getattr(nguon, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()

    async def _cho_phat_not(self) -> None:
        """Hết nguồn: chờ loa phát nốt phần đã đệm (tính theo gói cuối), xử lý tạm dừng/tiếp tục trong lúc chờ. Có tin chen vào thì trả ngay."""
        while True:
            await self._chay_duoc.wait()
            self._danh_thuc.clear()
            if self._tin is not None:
                return
            if self._lai:
                await self._xa_lai()
            het = self._neo_t + (self._n - self._neo_n) * GOI_S + self._do_tre_s() + 0.1
            cho = het - asyncio.get_running_loop().time()
            if cho <= 0:
                return
            try:
                await asyncio.wait_for(self._danh_thuc.wait(), cho)
            except TimeoutError:
                return

    async def _gui_goi(self, pcm: bytes) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await self._chay_duoc.wait()
            if self._lai:
                await self._xa_lai()
            ke_hoach = self._neo_t + (self._n - self._neo_n) * GOI_S - DAN_DAU
            cho = ke_hoach - loop.time()
            if cho > 0:
                try:
                    await asyncio.wait_for(self._ev_tam_dung.wait(), cho)
                except TimeoutError:
                    pass
            if self._chay_duoc.is_set():
                break
        self._phat_mot(pcm)

    def _phat_mot(self, pcm: bytes, *, tu_lai: bool = False, nho: bool = True) -> None:
        dau = self._dau
        if dau:
            self._gui_dong_bo(True)
        seq, ts = (self._seq0 + self._n) & 0xFFFF, (self._ts0 + self._n * KHUNG_MOI_GOI) & 0xFFFFFFFF
        he_so = self._he_so() if self._he_so else 1.0
        tin = self._tin
        if tin is None:
            goi = goi_am_thanh(seq, ts, self._ssrc, pcm, dau, he_so)
        else:                                    # âm lượng media và mức hạ nhạc chỉ áp cho NHẠC, không áp cho tin
            goi = goi_am_thanh(seq, ts, self._ssrc, tron_tin(pcm, tin.lay(len(pcm)), he_so * tin.he_so_nhac), dau)
            if tin.xong.is_set():
                self._tin = None
        goi = self._ma.goi(goi)
        self._dau = False
        self._data.tp.sendto(goi, self._dich_data)
        self._dem[seq] = goi
        if len(self._dem) > DEM_GUI_LAI:
            self._dem.pop(next(iter(self._dem)))
        now = time.monotonic()
        if nho:                                  # im lặng lót dưới tin lúc tạm dừng không phải nhạc: không phát lại nó
            self._lich_su.append((now, pcm))
        gioi_han = self._do_tre_s() + DAN_DAU + 0.5
        while self._lich_su and now - self._lich_su[0][0] > gioi_han:
            self._lich_su.popleft()
        self._n += 1
        self._so_goi_gui += 1
        if not tu_lai and not self.da_bat_dau.is_set():
            self.da_bat_dau.set()
            self._dat("phat")

    async def _xa_lai(self) -> None:
        """Sau khi tiếp tục: phát lại phần chưa kịp nghe, đúng nhịp thời gian thật như gói thường."""
        loop = asyncio.get_running_loop()
        while self._lai:
            ke_hoach = self._neo_t + (self._n - self._neo_n) * GOI_S - DAN_DAU
            cho = ke_hoach - loop.time()
            if cho > 0:
                await asyncio.sleep(cho)
            if not self._chay_duoc.is_set():
                return
            self._phat_mot(self._lai.popleft(), tu_lai=True)

    # ── đồng bộ / giữ kết nối / kênh UDP ────────────────────────

    def _ts_luc(self, t: float) -> int:
        """Dấu thời gian RTP ứng với đồng hồ đơn điệu ``t`` (theo mốc neo hiện tại)."""
        goi = self._neo_n + (t - self._neo_t) / GOI_S
        return int(self._ts0 + goi * KHUNG_MOI_GOI) & 0xFFFFFFFF

    def _gui_dong_bo(self, dau: bool) -> None:
        if self._ctrl is None or self._dich_ctrl is None:
            return
        t = asyncio.get_running_loop().time()
        self._ctrl.tp.sendto(goi_dong_bo(self._ts_luc(t), self.do_tre_khung, time.time(), dau), self._dich_ctrl)

    async def _vong_dong_bo(self) -> None:
        while True:
            await asyncio.sleep(DONG_BO_S)
            if (self._chay_duoc.is_set() or self._noi is not None) and self.da_bat_dau.is_set() and not self._dau:
                self._gui_dong_bo(False)

    async def _vong_giu_ket_noi(self) -> None:
        while True:
            await asyncio.sleep(GIU_KET_NOI_S)
            try:
                ma, _, _ = await self._rtsp.yeu_cau("OPTIONS", "*")
                self._kiem(ma, "OPTIONS (giữ kết nối)")
            except (LoiAirPlay, OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
                raise LoiAirPlay(f"mất kết nối AirPlay: {exc!r}") from exc

    def _khi_nhan_ctrl(self, data: bytes, addr) -> None:
        yc = doc_yeu_cau_gui_lai(data)
        if yc is None:
            return
        dau, so = yc
        for i in range(min(so, 32)):
            goi = self._dem.get((dau + i) & 0xFFFF)
            if goi is not None and self._ctrl is not None:
                self._ctrl.tp.sendto(goi_gui_lai(goi), addr)
                self._so_gui_lai += 1

    def _khi_nhan_timing(self, data: bytes, addr) -> None:
        tl = tra_loi_timing(data, time.time())
        if tl is not None and self._timing is not None:
            self._timing.tp.sendto(tl, addr)

    # ── điều khiển ───────────────────────────────────────────────

    def chen(self, tin: TinChen) -> None:
        """Trộn ``tin`` vào nhạc từ gói kế tiếp; tin đang nói (nếu có) bị thay. Nhạc đang TẠM DỪNG thì chỉ tin ra tiếng, nhạc vẫn dừng."""
        self.bo_chen()
        self._tin = tin
        self._danh_thuc.set()
        if self.trang_thai == "tam_dung" and self._noi is None:
            self._noi = luot = object()
            tac = asyncio.get_running_loop().create_task(self._noi_khi_dung(luot), name="r1 airplay noi khi dung")
            self._tac_noi.add(tac)
            tac.add_done_callback(self._tac_noi.discard)

    async def _noi_khi_dung(self, luot: object) -> None:
        """Đọc tin ngay trong phiên đang tạm dừng: gửi im lặng có trộn tin, theo đúng nhịp gói thường. Nguồn nhạc bị ``_chay_duoc`` giữ lại nên vị trí
        và phần nhạc chưa kịp nghe không đổi. Không mở phiên khác cho tin: loa hay từ chối phiên mới ngay sau khi đóng phiên cũ, và phiên cũ
        mất là mất chỗ đang dừng. Bấm Phát giữa chừng thì ``tiep`` nhận luôn nhịp gửi đang có và lượt này thôi."""
        loop, im = asyncio.get_running_loop(), b"\x00" * BYTE_MOI_GOI
        self._neo(loop.time())
        lot = con = int(self.do_tre_nghe / GOI_S) + 1       # im lặng lót cuối: đủ để loa đọc hết phần tin còn trong bộ đệm
        while self._tin is not None or con > 0:
            await asyncio.sleep(max(0.0, self._neo_t + (self._n - self._neo_n) * GOI_S - DAN_DAU - loop.time()))
            if self._noi is not luot:
                return
            con = lot if self._tin is not None else con - 1
            self._phat_mot(im, nho=False)
        self._noi = None
        try:
            await self._gui_flush()                         # trả loa về đúng tình trạng tạm dừng
        except (LoiAirPlay, OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            _LOGGER.debug("airplay: FLUSH sau tin lỗi: %r", exc)

    def bo_chen(self) -> None:
        tin, self._tin = self._tin, None
        if tin is not None:
            tin.huy()

    @property
    def do_tre_nghe(self) -> float:
        """Từ lúc gửi một gói tới lúc loa phát nó ra (giây)."""
        return self._do_tre_s() + DAN_DAU

    async def doi_nguon(self, moi: NguonSan) -> None:
        """Thay nguồn đang gửi bằng ``moi`` (tua) mà KHÔNG mở lại phiên; ``vi_tri`` tính lại từ 0 ở đầu nguồn mới.

        Đang nghe nhạc: nguồn mới nối ngay sau gói cuối đã gửi, cùng nhịp và số thứ tự: loa phát nốt ~2 giây trong bộ đệm rồi nhảy sang chỗ mới,
        không có quãng im. (``FLUSH`` không nhanh hơn: loa vẫn phải đệm lại chừng đó, chỉ thay nhạc bằng im lặng.) Loa chưa ra tiếng nào (vừa phát,
        vừa tiếp tục) thì ``FLUSH`` để khỏi nghe một mẩu ở vị trí cũ. Đang tạm dừng thì vẫn tạm dừng, phát tiếp là từ chỗ mới.

        Phần đổi nguồn chạy hết trước ``await`` đầu tiên: nhiều loa trong nhóm đổi trong cùng một vòng lặp thì cùng mốc."""
        if self._tac_nguon is None or self._tac_nguon.done() or self.trang_thai not in ("phat", "tam_dung"):
            await moi.aclose()
            raise LoiAirPlay("phiên AirPlay không còn phát")
        thay, self._ke = self._ke, moi
        self._tac_nguon.cancel()
        self._lai.clear()
        self._lich_su.clear()                    # tạm dừng ngay sau khi tua: phát tiếp từ chỗ mới, không phát lại nhạc ở chỗ cũ
        self._vt_goc = 0.0
        t = asyncio.get_running_loop().time()
        xa = self.trang_thai == "phat" and t < self._neo_t + self._do_tre_s()
        if xa:
            self._chay_duoc.clear()              # nguồn mới chờ tới khi FLUSH xong
            self._neo(t)
        else:
            self._nghe_t0 = self._neo_t + (self._n - self._neo_n) * GOI_S + self._do_tre_s()
        try:
            if xa:
                await self._gui_flush()
        finally:
            if xa and self.trang_thai == "phat":
                self._chay_duoc.set()
            if thay is not None:
                with contextlib.suppress(Exception):
                    await thay.aclose()

    async def _gui_flush(self) -> None:
        seq, ts = (self._seq0 + self._n) & 0xFFFF, (self._ts0 + self._n * KHUNG_MOI_GOI) & 0xFFFFFFFF
        ma, _, _ = await self._rtsp.yeu_cau("FLUSH", self._url, {"RTP-Info": f"seq={seq};rtptime={ts}"})
        self._kiem(ma, "FLUSH")

    async def tam_dung(self) -> None:
        if self.trang_thai != "phat":
            return
        self.bo_chen()                           # nhạc im (người dùng tạm dừng / phiên đàm thoại mở mic) thì tin trộn trong nó cũng im
        now = time.monotonic()
        do_tre = self._do_tre_s()
        self._lai = deque(p for t, p in self._lich_su if now - t < do_tre + DAN_DAU)   # đã gửi nhưng CHƯA kịp nghe (gói gửi sớm DAN_DAU giây)
        self._vt_goc = self.vi_tri
        self._chay_duoc.clear()
        self._ev_tam_dung.set()
        self._danh_thuc.set()
        self._dat("tam_dung")
        self._lich_su.clear()
        await self._gui_flush()

    async def tiep(self) -> None:
        if self.trang_thai != "tam_dung":
            return
        if self._noi is not None:                # đang đọc tin: giữ nguyên nhịp gửi, nhạc nối ngay sau gói cuối và phần tin còn lại trộn vào nhạc
            self._noi = None
            self._nghe_t0 = self._neo_t + (self._n - self._neo_n) * GOI_S + self._do_tre_s()
        else:
            self._neo(asyncio.get_running_loop().time())
        self._ev_tam_dung.clear()
        self._dat("phat")
        self._chay_duoc.set()

    async def dat_am_luong(self, muc: float) -> None:
        """``muc`` 0..1. Chưa mở xong thì nhớ và gửi sau RECORD."""
        self._am_luong = min(max(float(muc), 0.0), 1.0)
        if self._rtsp is not None and self._rtsp.phien:
            await self._gui_am_luong()

    async def _gui_am_luong(self) -> None:
        body = f"volume: {tu_am_luong(self._am_luong):f}\r\n".encode("ascii")
        ma, _, _ = await self._rtsp.yeu_cau("SET_PARAMETER", self._url, {"Content-Type": "text/parameters"}, body)
        self._kiem(ma, "SET_PARAMETER volume")

    async def _dong(self) -> None:
        self.bo_chen()
        self._noi = None
        nen = [*self._nen, *self._tac_noi]
        for t in nen:
            t.cancel()
        for t in nen:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._nen = []
        if self._rtsp is not None and self._rtsp.phien:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._rtsp.yeu_cau("TEARDOWN", self._url), 2.0)
        if self._rtsp is not None:
            self._rtsp.dong()
        for g in (self._ctrl, self._timing, self._data):
            if g is not None and g.tp is not None:
                g.tp.close()
        self._dat("xong")


# ── Nguồn tiếng: ffmpeg giải mã mọi định dạng (mp3, m4a, opus, flac, wav…) ra PCM 16 bit 44,1 kHz 2 kênh ────────────────────────────────

#: Chỉ cho ffmpeg đi qua http(s): chặn ``file:``, ``concat:``, ``subfile:``… nếu địa chỉ phát bị làm giả.
GIAO_THUC_CHO_PHEP = "http,https,tcp,tls,crypto"
DOC_FFMPEG = BYTE_MOI_GOI * 16


def lenh_ffmpeg(ffmpeg: str, url: str, bat_dau: float = 0.0) -> list[str]:
    cmd = [ffmpeg, "-nostdin", "-loglevel", "error", "-protocol_whitelist", GIAO_THUC_CHO_PHEP]
    if bat_dau > 0:
        cmd += ["-ss", f"{bat_dau:.3f}"]
    return cmd + ["-i", url, "-vn", "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "2", "-ar", str(SAMPLE_RATE), "-"]


async def do_thoi_luong(url: str, ffprobe: str | None = None, toi_da: float = 20.0) -> float | None:
    """Thời lượng bài (giây) do một tiến trình ``ffprobe`` RIÊNG đọc: không dính gì tới tiến trình đang giải mã để phát. ``None`` khi không biết
    (đài trực tiếp, máy không có ffprobe, nguồn lỗi, quá giờ)."""
    fp = ffprobe or shutil.which("ffprobe")
    if not fp or not url.lower().startswith(("http://", "https://")):
        return None
    try:
        tt = await asyncio.create_subprocess_exec(
            fp, "-loglevel", "error", "-protocol_whitelist", GIAO_THUC_CHO_PHEP, "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", url,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return None
    try:
        async with asyncio.timeout(toi_da):
            ra, _ = await tt.communicate()
        giay = float(ra)                                    # «N/A» / rỗng → ValueError
        return giay if 0 < giay < float("inf") else None
    except (TimeoutError, ValueError):
        return None
    finally:
        if tt.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                tt.kill()
            await tt.wait()


def tao_nguon(url: str, bat_dau: float = 0.0, ffmpeg: str | None = None) -> Callable[[], AsyncIterator[bytes]]:
    """Hàm dựng nguồn cho ``PhienAirPlay``: mỗi lần gọi mở một tiến trình ffmpeg đọc ``url`` (bắt đầu từ ``bat_dau`` giây)."""

    async def doc() -> AsyncIterator[bytes]:
        ff = ffmpeg or shutil.which("ffmpeg")
        if not ff:
            raise LoiAirPlay("máy chạy HA không có ffmpeg để giải mã tiếng cho AirPlay")
        if not url.lower().startswith(("http://", "https://")):
            raise LoiAirPlay("AirPlay chỉ nhận địa chỉ http(s)")
        try:
            tien_trinh = await asyncio.create_subprocess_exec(
                *lenh_ffmpeg(ff, url, bat_dau), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except OSError as exc:
            raise LoiAirPlay(f"không chạy được ffmpeg: {exc!r}") from exc
        try:
            while chunk := await tien_trinh.stdout.read(DOC_FFMPEG):
                yield chunk
            ma = await tien_trinh.wait()
            if ma != 0:
                raise LoiAirPlay(f"ffmpeg thoát mã {ma} (không mở/giải mã được nguồn)")
        finally:
            if tien_trinh.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    tien_trinh.kill()
                await tien_trinh.wait()

    return doc


# ── Phát NHÓM: một ffmpeg, nhiều loa, cùng một mốc bắt đầu ────────────────────────────────────

#: Chờ loa chậm bắt tay tối đa ngần này giây rồi các loa còn lại cứ bắt đầu (một loa lỗi không giữ cả nhóm).
CHO_DONG_BO_S = 15.0
HANG_DOI_NHOM = 16
#: Một loa không lấy tiếng trong ngần này giây thì bị bỏ khỏi nhóm (không để nó chặn các loa khác).
CHO_LOA_CHAM_S = 10.0


class NguonChung:
    """Giải mã MỘT lần, chia cho nhiều phiên ``PhienAirPlay``. Đồng bộ nhóm dựa vào hai điều: (1) mọi loa nhận CÙNG khúc PCM từ cùng một bộ
    giải mã (nhiều ffmpeg riêng thì mỗi cái khởi động lệch nhau hàng trăm mili giây), (2) điểm hẹn ``san_sang``: mọi loa bắt tay RTSP xong rồi mới
    cùng neo thời gian và gửi gói đầu. Loa đệm như nhau (``Audio-Latency``) nên cùng mốc gửi là cùng mốc nghe. Còn lệch: độ giật của WiFi
    từng loa (vài chục mili giây trong trường hợp xấu) — không có hiệu chỉnh theo từng loa."""

    def __init__(self, url: str, khoa: list[str], nguon: Callable[[], AsyncIterator[bytes]] | None = None, *,
                 tu_giay: float = 0.0) -> None:
        self._nguon = nguon or tao_nguon(url, tu_giay)
        self._q: dict[str, asyncio.Queue] = {k: asyncio.Queue(HANG_DOI_NHOM) for k in khoa}
        self._cho: set[str] = set(khoa)          # loa còn trong nhóm
        self._san: set[str] = set()              # loa đã bắt tay xong
        self._mo = asyncio.Event()
        self._tac: asyncio.Task | None = None

    def bat_dau(self) -> None:
        """Chạy bộ giải mã NGAY (khởi động ffmpeg trùng với thời gian bắt tay RTSP; khúc đầu đã sẵn khi điểm hẹn mở)."""
        self._tac = asyncio.get_running_loop().create_task(self._bom(), name="r1 airplay nhom")

    async def _day(self, khoa: str, x: object) -> None:
        q = self._q.get(khoa)
        if q is None:
            return
        try:
            await asyncio.wait_for(q.put(x), CHO_LOA_CHAM_S)
        except TimeoutError:
            _LOGGER.warning("airplay nhóm: %s không lấy tiếng trong %.0f giây, bỏ khỏi nhóm", khoa, CHO_LOA_CHAM_S)
            self.bo(khoa)

    async def _bom(self) -> None:
        ket: object = None
        gen = self._nguon()
        try:
            async for chunk in gen:
                if not self._q:
                    return
                await asyncio.gather(*(self._day(k, chunk) for k in list(self._q)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — nguồn hỏng: mọi loa còn lại nhận lỗi này thay vì chờ mãi
            ket = exc if isinstance(exc, LoiAirPlay) else LoiAirPlay(f"nguồn tiếng lỗi: {type(exc).__name__}: {exc}")
        finally:
            aclose = getattr(gen, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()
        await asyncio.gather(*(self._day(k, ket) for k in list(self._q)))

    def nguon(self, khoa: str) -> Callable[[], AsyncIterator[bytes]]:
        async def doc() -> AsyncIterator[bytes]:
            q = self._q.get(khoa)
            if q is None:
                raise LoiAirPlay("loa đã bị bỏ khỏi nhóm")
            try:
                while (x := await q.get()) is not None:
                    if isinstance(x, Exception):
                        raise x
                    yield x
            finally:
                self.bo(khoa)
        return doc

    async def san_sang(self, khoa: str) -> None:
        """Điểm hẹn: gọi sau khi loa ``khoa`` bắt tay xong; trả khi MỌI loa còn trong nhóm đã sẵn sàng (hoặc hết ``CHO_DONG_BO_S``)."""
        self._san.add(khoa)
        self._kiem()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._mo.wait(), CHO_DONG_BO_S)

    def bo(self, khoa: str) -> None:
        """Loa ``khoa`` rời nhóm (lỗi / xong / bị huỷ): các loa khác không chờ nó nữa. Gọi nhiều lần cũng được."""
        self._cho.discard(khoa)
        self._san.discard(khoa)
        self._q.pop(khoa, None)
        self._kiem()
        if not self._q and self._tac is not None and not self._tac.done() and self._tac is not asyncio.current_task():
            self._tac.cancel()

    def _kiem(self) -> None:
        if self._cho <= self._san:
            self._mo.set()
