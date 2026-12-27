"""Một phiên «lounge»: chỉ sống từ lúc điện thoại cast tới lúc thôi dùng, nên lúc rảnh không có kết nối nào tới YouTube.

Hai tác vụ nền: ``_nghe`` (một yêu cầu treo, YouTube đẩy lệnh xuống) và ``_gui``. Không có vòng hỏi theo chu kỳ.
Trạng thái chờ gửi gộp theo TÊN tin, chỉ giữ bản mới nhất: kéo thanh âm lượng 50 lần không thành 50 yêu cầu, và bộ nhớ có trần."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from aiohttp import ClientConnectionError, ClientError, ClientResponse, ClientSession, ClientTimeout

from .ban_va import GiaoThuc
from .giao_thuc import BoTach, KetNoi, ManHinh, Tin, YeuCau

_LOGGER = logging.getLogger(__name__)

HAN = ClientTimeout(total=10)
#: Kênh nghe treo mãi là bình thường (YouTube gửi «noop» đều); im hẳn ngần này giây là đường truyền chết.
HAN_NGHE = ClientTimeout(total=None, sock_connect=10, sock_read=300)
#: Nối lại không được trong ngần này giây thì bỏ phiên. Người dùng bấm Cast lại là có phiên mới.
BO_CUOC_SAU = 120.0
CHO_TOI_DA = 30.0
CHO_DAU = 1.0
#: Hỏi tên bài chỉ để hiện lên thẻ: quá ngần này thì thôi, không bắt nhạc chờ.
HAN_THONG_TIN = ClientTimeout(total=3)

LOI_MANG = (ClientError, TimeoutError, OSError)


class LoiCast(Exception):
    """Không nối được với YouTube."""


class PhienLounge:
    gt = GiaoThuc()

    def __init__(self, http: ClientSession, tao_tac_vu: Callable[[Coroutine, str], asyncio.Task], man_hinh: ManHinh, ten: str, app: str,
                 khi_tin: Callable[[str, Any], Awaitable[None]], khi_mat: Callable[[], None]) -> None:
        self.app = app
        self._http, self._tao_tac_vu = http, tao_tac_vu
        self._man_hinh, self._ten = man_hinh, ten
        self._khi_tin, self._khi_mat = khi_tin, khi_mat
        self._kn: KetNoi | None = None
        self._cho: dict[str, dict[str, Any]] = {}
        self._co_tin = asyncio.Event()
        self._tac: list[asyncio.Task] = []
        self._dang_nghe: ClientResponse | None = None
        self._mat_sid = False

    # ── vòng đời ──────────────────────────────────────────────────────────────

    async def mo(self) -> None:
        """Nối tới YouTube. LoiCast nếu không được."""
        try:
            if not self.gt.man_hinh_dung_duoc(self._man_hinh):
                await self._tao_man_hinh()
            try:
                dau = await self._noi()
            except ValueError:                              # mã màn hình đã lưu bị YouTube xoá
                await self._tao_man_hinh()
                dau = await self._noi()
        except (*LOI_MANG, ValueError, KeyError) as exc:
            raise LoiCast(f"{type(exc).__name__}: {exc}") from exc
        self._tac = [self._tao_tac_vu(self._nghe(dau), "nghe"), self._tao_tac_vu(self._gui(), "gửi")]

    async def ghep(self, ma_ghep: str) -> None:
        try:
            await self._goi(self.gt.yc_ghep(self._man_hinh, self._ten, ma_ghep))
        except (*LOI_MANG, ValueError) as exc:
            raise LoiCast(f"{type(exc).__name__}: {exc}") from exc

    async def dong(self) -> None:
        tac, self._tac = self._tac, []
        minh = asyncio.current_task()
        for t in tac:
            if t is not minh:
                t.cancel()
        self._cho.clear()
        if self._kn is not None:
            kn, self._kn = self._kn, None
            with contextlib.suppress(*LOI_MANG, ValueError):
                await self._goi(self.gt.yc_gui(self._man_hinh, self._ten, self.app, kn, [self.gt.tin_dong()]), ClientTimeout(total=3), lan=1)

    # ── gửi ───────────────────────────────────────────────────────────────────

    def gui(self, *tin: Tin) -> None:
        for ten, noi_dung in tin:
            self._cho.pop(ten, None)                        # xếp lại xuống cuối, đúng thứ tự mới
            self._cho[ten] = noi_dung
        self._co_tin.set()

    async def _gui(self) -> None:
        while True:
            await self._co_tin.wait()
            self._co_tin.clear()
            if self._kn is None or self._mat_sid or not self._cho:
                continue
            tin, self._cho = list(self._cho.items()), {}
            try:
                await self._goi(self.gt.yc_gui(self._man_hinh, self._ten, self.app, self._kn, tin))
            except (*LOI_MANG, ValueError) as exc:
                # Nối lại thì bên nhận tin được báo và gửi lại TOÀN BỘ trạng thái, nên tin hỏng này bỏ được.
                _LOGGER.debug("Cast: gửi %s hỏng (%s), nối lại", [t for t, _ in tin], type(exc).__name__)
                self._mat_sid = True
                if self._dang_nghe is not None:
                    self._dang_nghe.close()

    # ── nghe ──────────────────────────────────────────────────────────────────

    async def _nghe(self, dau: list[tuple[str, Any]]) -> None:
        cho, hong_tu = CHO_DAU, None
        for ten, nd in dau:
            await self._giao(ten, nd)
        while True:
            co_tin = False
            try:
                if self._mat_sid:
                    dau = await self._noi()
                    self._mat_sid = False
                    for ten, nd in dau:
                        await self._giao(ten, nd)
                async for ten, nd in self._doc_kenh():
                    co_tin = True
                    await self._giao(ten, nd)
            except ValueError:                              # YouTube không nhận phiên này nữa
                self._mat_sid = True
            except LOI_MANG as exc:
                _LOGGER.debug("Cast: kênh nghe đứt (%s)", type(exc).__name__)
            if co_tin:
                cho, hong_tu = CHO_DAU, None
                if not self._mat_sid:
                    continue                                # YouTube tự đóng kênh vài phút một lần: nghe tiếp ngay
            now = time.monotonic()
            hong_tu = hong_tu if hong_tu is not None else now
            if now - hong_tu > BO_CUOC_SAU:
                _LOGGER.warning("Cast YouTube: mất kết nối quá %.0f giây, đóng phiên (bấm Cast lại để dùng tiếp)", BO_CUOC_SAU)
                self._khi_mat()
                return
            await asyncio.sleep(cho)
            cho = min(cho * 2, CHO_TOI_DA)

    async def _doc_kenh(self):
        kn = self._kn
        if kn is None:
            raise ValueError("chưa nối")
        yc = self.gt.yc_nghe(self._man_hinh, self._ten, self.app, kn)
        tach, giai = BoTach(), codecs.getincrementaldecoder("utf-8")("replace")
        async with self._http.request(yc.method, yc.url, params=yc.params, timeout=HAN_NGHE) as tl:
            if tl.status != 200:
                raise ValueError(f"HTTP {tl.status}")
            self._dang_nghe = tl
            try:
                async for khuc in tl.content.iter_any():
                    for so, ten, nd in tach.them(giai.decode(khuc)):
                        if so > kn.aid:                     # nối lại thì YouTube có thể gửi lại tin cũ
                            kn.aid = so
                            yield ten, nd
            finally:
                self._dang_nghe = None

    async def _giao(self, ten: str, nd: Any) -> None:
        if ten == "noop":
            return
        try:
            await self._khi_tin(ten, nd)
        except Exception:  # noqa: BLE001 — một lệnh hỏng không được làm điếc cả phiên
            _LOGGER.exception("Cast YouTube: lỗi khi xử lý lệnh «%s»", ten)

    # ── nối ───────────────────────────────────────────────────────────────────

    async def _tao_man_hinh(self) -> None:
        self.gt.doc_man_hinh(await self._goi(self.gt.yc_tao_man_hinh()), self._man_hinh)

    async def _noi(self) -> list[tuple[str, Any]]:
        """Thẻ mới + mở kênh. Trả các tin kèm theo (``loungeStatus``…)."""
        kn = KetNoi(self.gt.doc_the(await self._goi(self.gt.yc_the(self._man_hinh))))
        con: list[tuple[str, Any]] = []
        for so, ten, nd in BoTach().them(await self._goi(self.gt.yc_mo(self._man_hinh, self._ten, self.app, kn))):
            kn.aid = max(kn.aid, so)
            if ten == "c":
                kn.sid = str(nd[0])
            elif ten == "S":
                kn.gsession = str(nd)
            else:
                con.append((ten, nd))
        if not kn.sid or not kn.gsession:
            raise ValueError("YouTube trả lời thiếu số phiên")
        self._kn = kn
        return con

    async def _goi(self, yc: YeuCau, han: ClientTimeout = HAN, lan: int = 3) -> str:
        """Gửi một yêu cầu. Chỉ thử lại khi CHƯA nối được máy chủ (yêu cầu chưa đi). HTTP khác 200 → ValueError."""
        for thu in range(lan):
            try:
                async with self._http.request(yc.method, yc.url, params=yc.params, data=yc.data, json=yc.json, headers=yc.headers,
                                              timeout=han) as tl:
                    if tl.status != 200:
                        raise ValueError(f"HTTP {tl.status}")
                    return await tl.text()
            except ClientConnectionError:
                if thu == lan - 1:
                    raise
                await asyncio.sleep(0.5 * (thu + 1))
        raise AssertionError                                # không tới được

    async def thong_tin_bai(self, video: str) -> dict[str, str]:
        """Tên, ca sĩ, ảnh bìa hỏi thẳng YouTube. Không hỏi được (bài riêng tư, mạng chậm) thì rỗng."""
        try:
            return self.gt.doc_thong_tin(await self._goi(self.gt.yc_thong_tin(video), HAN_THONG_TIN, lan=1))
        except (*LOI_MANG, ValueError) as exc:
            _LOGGER.debug("Cast: không lấy được tên bài (%s)", type(exc).__name__)
            return {}

    async def bai_tu_phat(self, video: str, da_nghe: set[str]) -> str | None:
        """Bài YouTube gợi ý sau ``video``; gợi ý đã nghe rồi thì thử theo «danh sách kết hợp» của bài đó."""
        for list_id in ("", f"RD{video}"):
            try:
                ma = self.gt.doc_bai_ke(json.loads(await self._goi(self.gt.yc_bai_ke(video, list_id))))
            except (*LOI_MANG, ValueError) as exc:
                _LOGGER.debug("Cast: không lấy được bài tự phát (%s)", type(exc).__name__)
                continue
            if ma and ma not in da_nghe:
                return ma
        return None
