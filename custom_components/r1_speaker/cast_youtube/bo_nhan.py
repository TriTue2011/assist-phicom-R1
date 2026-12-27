"""Bộ nhận Cast của một loa: nghe lệnh từ app YouTube, phát ra loa qua ``R1Player``, báo trạng thái lại cho app.

Giữ nhẹ máy:
* Rảnh thì chỉ có máy chủ DIAL nằm chờ. Kết nối tới YouTube mở khi có người cast, đóng khi thôi dùng (``RANH_*``).
* Không hỏi vòng: báo app khi thực thể của loa đổi trạng thái; tải trước bài kế bằng một bộ hẹn giờ.
* Mọi thứ nhớ lại đều có trần: ``NHO_LUONG`` luồng, 20 bài đã nghe, một tác vụ mở bài, một tác vụ tìm bài tự phát."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store

from .. import settings
from ..nguon_ngoai import DA_DUNG, DANG_MO, DANG_PHAT, TAM_DUNG, TRONG, NguonNgoai, boot_id
from . import giao_thuc as gt
from .dial import MayChuDial, thiet_bi
from .giao_thuc import DienThoai, ManHinh, TrangThai
from .hang_doi import Bai, HangDoi
from .phien import LoiCast, PhienLounge

if TYPE_CHECKING:
    from ..media_player import R1Player

_LOGGER = logging.getLogger(__name__)
YOUTUBE_DOMAIN = "tritue_youtube_player"
YOUTUBE_GET_STREAM = "get_stream"
MA_APP = {TRONG: gt.CHUA_CO, DANG_MO: gt.DANG_TAI, DANG_PHAT: gt.DANG_PHAT, TAM_DUNG: gt.TAM_DUNG, DA_DUNG: gt.DA_DUNG}
#: Không phát gì: hết điện thoại nối thì đóng phiên sau 2 phút, còn điện thoại thì sau 30 phút.
RANH_KHONG_AI = 120.0
RANH_CON_NGUOI = 1800.0
KIEM_RANH = 60.0
NHO_LUONG = 4
#: Coi luồng là hết hạn sớm ngần này giây.
TRU_HAO = 300.0
#: Tải sẵn bài kế khi bài này còn ngần này giây.
TAI_TRUOC = 30.0
#: Bấm Bài kế liên tiếp: chờ ngần này giây rồi mới lấy luồng, để không bắt add-on trích xuất các bài bị lướt qua.
CHO_BAM_TIEP = 0.4
#: Lệch hơn ngần này giây so với điều app đang nghĩ thì báo lại vị trí.
LECH_BAO = 2.0
LOI_LIEN_TIEP = 5


class CastYouTube(NguonNgoai):
    LOAI = "Cast YouTube"
    MA = "cast_youtube"
    nguon = "youtube_cast"
    CHUYEN_BAI = True

    def __init__(self, player: R1Player) -> None:
        super().__init__(player)
        self.hang = HangDoi()
        self._phien: PhienLounge | None = None
        self._khoa = asyncio.Lock()                         # mở / đóng phiên
        self._khoa_luong = asyncio.Lock()                   # một lần lấy luồng mỗi lúc
        self._http: Any = None
        self._kho: Store[dict[str, Any]] = Store(self.hass, 1, f"r1_speaker.cast.{self.entry.entry_id}", private=True)
        self._man_hinh: dict[str, ManHinh] = {}
        self._may: dict[str, DienThoai] = {}
        self._tu_phat = gt.KHONG_HO_TRO
        self._luong: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._cpn = ""
        self._luc_doi = 0.0
        self._loi_lien = 0
        self._da_bao: tuple[TrangThai, int | None, bool, float] | None = None
        self._tim: asyncio.Task | None = None               # tìm bài tự phát
        self._cho_tim = False                               # bài đã hết, đang chờ kết quả tìm
        self._tai: asyncio.Task | None = None               # tải trước bài kế
        self._hen_tai: asyncio.TimerHandle | None = None
        self._hen_ranh: asyncio.TimerHandle | None = None
        self._luc_cuoi = 0.0

    # ── vòng đời ──────────────────────────────────────────────────────────────

    def _cong(self) -> int:
        return settings.cast_youtube_port(self.hass, self.entry)

    def _tao_may_chu(self, ip: str, cong: int) -> MayChuDial:
        may = MayChuDial(thiet_bi(self.ten, self.udn), source=(ip, 0), http_port=cong, boot_id=boot_id())
        may.dat_app(self.mo_app, lambda: self._phien is not None)
        return may

    async def async_bat(self) -> bool:
        for app, d in (await self._kho.async_load() or {}).items():
            self._man_hinh[app] = ManHinh(**d)
        # Phiên HTTP riêng, không nhận cookie: YouTube không được gắn cookie vào phiên chung của Home Assistant.
        self._http = async_create_clientsession(self.hass, auto_cleanup=False, cookie_jar=DummyCookieJar())
        if await super().async_bat():
            return True
        self._http.detach()
        return False

    async def async_tat(self) -> None:
        async with self._khoa:
            await self._dong_phien()
        for t in (self._tim, self._tai):
            if t is not None:
                t.cancel()
        self._bo_hen_tai()
        await super().async_tat()
        if self._http is not None:
            self._http.detach()                             # bộ kết nối là của Home Assistant: chỉ tách ra, không đóng

    def _nen(self, viec: Any, ten: str) -> asyncio.Task:
        return self.entry.async_create_background_task(self.hass, viec, f"{self.player.entity_id} cast {ten}", eager_start=False)

    # ── phiên với YouTube ─────────────────────────────────────────────────────

    async def mo_app(self, than: dict[str, list[str]]) -> None:
        """App bấm Cast (qua DIAL). ValueError: lệnh sai; LoiCast: không mở được."""
        app, ma_ghep = PhienLounge.gt.doc_mo_app(than)
        if not self.hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM):
            raise LoiCast("chưa có TriTue YouTube Player 0.28.14 trở lên để lấy nhạc (https://github.com/TriTue2011/youtube)")
        async with self._khoa:
            # Phiên cũ không còn điện thoại nào nối thì thay luôn: phiên đã hỏng ngầm vẫn trả lời DIAL nhưng app xoay mãi. Nhạc đang phát giữ nguyên.
            if self._phien is not None and (self._phien.app != app or not self._may):
                await self._dong_phien()
            if self._phien is None:
                await self._mo_phien(app)
            try:
                await self._phien.ghep(ma_ghep)
            except LoiCast:                                 # danh tính cũ bị YouTube từ chối: xin danh tính mới, thử đúng một lần
                await self._dong_phien()
                self._man_hinh.pop(app, None)
                await self._mo_phien(app)
                await self._phien.ghep(ma_ghep)
        self._luc_cuoi = time.monotonic()

    async def _mo_phien(self, app: str) -> None:
        mh = self._man_hinh.setdefault(app, ManHinh(str(uuid.uuid4())))
        cu = asdict(mh)
        phien = self._phien = PhienLounge(self._http, self._nen, mh, self.ten, app, self._khi_tin, self._khi_mat)
        try:
            await phien.mo()
        except BaseException:
            self._phien = None
            raise
        if asdict(mh) != cu:
            await self._kho.async_save({a: asdict(m) for a, m in self._man_hinh.items()})
        self._luc_cuoi = time.monotonic()
        self._hen_kiem_ranh()

    @callback
    def _tach_phien(self) -> PhienLounge | None:
        """Bỏ phiên hiện tại NGAY (không chờ gì), trả nó cho bên gọi đóng: việc đóng chạy nền không được đụng phiên mới mở sau đó."""
        phien, self._phien = self._phien, None
        self._may, self._da_bao = {}, None
        if self._hen_ranh is not None:
            self._hen_ranh.cancel()
            self._hen_ranh = None
        return phien

    async def _dong_phien(self) -> None:
        if (phien := self._tach_phien()) is not None:
            await phien.dong()

    @callback
    def _khi_mat(self) -> None:
        if (phien := self._tach_phien()) is not None:
            self._nen(phien.dong(), "đóng")

    def _hen_kiem_ranh(self) -> None:
        if self._hen_ranh is not None:
            self._hen_ranh.cancel()
        self._hen_ranh = self.hass.loop.call_later(KIEM_RANH, self._kiem_ranh)

    @callback
    def _kiem_ranh(self) -> None:
        now = time.monotonic()
        if self.trang_thai in (DANG_PHAT, DANG_MO):
            self._luc_cuoi = now
        if now - self._luc_cuoi >= (RANH_CON_NGUOI if self._may else RANH_KHONG_AI):
            _LOGGER.debug("%s: thôi dùng Cast, đóng phiên", self.player.entity_id)
            self.hang.xoa()
            self._luong.clear()
            self._khi_mat()
            return
        self._hen_kiem_ranh()

    # ── lệnh từ app ───────────────────────────────────────────────────────────

    async def _khi_tin(self, ten: str, nd: Any) -> None:
        lenh = self._LENH.get(ten)
        if lenh is None:
            return
        self._luc_cuoi = time.monotonic()
        try:
            await lenh(self, nd if isinstance(nd, dict) else {})
        except HomeAssistantError as exc:                   # loa từ chối: app thấy trạng thái thật ở lần báo sau
            _LOGGER.debug("Cast: lệnh «%s» không làm được (%s)", ten, exc)
        self.bao()

    async def _l_ket_noi(self, nd: dict[str, Any]) -> None:
        if self._phien is None:
            return
        cu = self._may
        self._may, bam_ngat = self._phien.gt.doc_dien_thoai(nd)
        for m in self._may.keys() - cu.keys():
            _LOGGER.info("Cast YouTube «%s»: %s đã nối", self.ten, self._may[m].ten)
        if not self._may:
            if cu and bam_ngat:                             # người dùng bấm Ngắt. Điện thoại tự rời mạng thì nhạc cứ phát tiếp.
                await self.dung()
                self.hang.xoa()
            return
        if not all(m.tu_phat for m in self._may.values()):
            self._dat_tu_phat(gt.KHONG_HO_TRO)
        elif self._tu_phat == gt.KHONG_HO_TRO:
            self._dat_tu_phat(gt.TU_PHAT)
        self._phien.gui(self._phien.gt.tin_tu_phat(self._tu_phat))
        self._da_bao = None                                 # điện thoại mới: gửi lại toàn bộ

    async def _l_danh_sach(self, nd: dict[str, Any]) -> None:
        cu = self.hang.hien_tai
        self.hang.dat(nd, thay_bai=True)
        moi = self.hang.hien_tai
        if moi is None:
            await self.dung()
        elif cu is None or (moi.video, moi.chi_so) != (cu.video, cu.chi_so) or self.trang_thai in (TRONG, DA_DUNG):
            self._phat_bai(moi, _so(nd.get("currentTime")))
        else:
            self._da_bao = None
            self._tim_tu_phat()

    async def _l_sua_danh_sach(self, nd: dict[str, Any]) -> None:
        cu = self.hang.hien_tai
        self.hang.dat(nd, thay_bai=False)
        if cu is not None and self.hang.hien_tai is None:
            await self.dung()
        self._tim_tu_phat()

    async def _l_ke(self, nd: dict[str, Any]) -> None:
        self._chuyen(1)

    async def _l_truoc(self, nd: dict[str, Any]) -> None:
        self._chuyen(-1)

    async def _l_phat(self, nd: dict[str, Any]) -> None:
        if self.hang.hien_tai is not None:
            await self.phat()

    async def _l_tam_dung(self, nd: dict[str, Any]) -> None:
        await self.tam_dung()

    async def _l_dung(self, nd: dict[str, Any]) -> None:
        await self.dung()

    async def _l_tua(self, nd: dict[str, Any]) -> None:
        await self.tua(_so(nd.get("newTime")))
        self._da_bao = None

    async def _l_dang_phat(self, nd: dict[str, Any]) -> None:
        self._da_bao = None

    async def _l_xem_am_luong(self, nd: dict[str, Any]) -> None:
        self._gui_am_luong()

    async def _l_am_luong(self, nd: dict[str, Any]) -> None:
        muc = min(100, int(_so(nd.get("volume"))))
        if muc != self.am_luong:
            await self.dat_am_luong(muc)
        await self.dat_tat_tieng(str(nd.get("muted")).lower() == "true")

    async def _l_tu_phat(self, nd: dict[str, Any]) -> None:
        self._dat_tu_phat(gt.TU_PHAT if nd.get("autoplayMode") == gt.TU_PHAT else gt.KHONG_TU_PHAT)
        if self._phien is not None:
            self._phien.gui(self._phien.gt.tin_tu_phat(self._tu_phat))

    _LENH = {
        "loungeStatus": _l_ket_noi, "setPlaylist": _l_danh_sach, "updatePlaylist": _l_sua_danh_sach, "next": _l_ke, "previous": _l_truoc,
        "play": _l_phat, "pause": _l_tam_dung, "stopVideo": _l_dung, "seekTo": _l_tua, "getNowPlaying": _l_dang_phat,
        "getVolume": _l_xem_am_luong, "setVolume": _l_am_luong, "setAutoplayMode": _l_tu_phat}

    # ── phát ──────────────────────────────────────────────────────────────────

    def _phat_bai(self, bai: Bai, vi_tri: float = 0.0) -> None:
        self.hang.chuyen(bai)
        self.hang.da_nghe.append(bai.video)
        self._cpn = secrets.token_hex(8)
        self._cho_tim = False
        self.extra, self.dai = {}, None
        self._mo_tu(vi_tri)
        self._tim_tu_phat()
        self.bao()

    def _chuyen(self, buoc: int) -> bool:
        bai = self.hang.ben_canh(buoc)
        if bai is not None:
            self._phat_bai(bai)
        return bai is not None

    async def async_chuyen_bai(self, buoc: int) -> None:
        if not self._chuyen(buoc):
            raise HomeAssistantError("Đã hết danh sách của app YouTube")

    async def lay_luong(self, lai: bool) -> None:
        bai = self.hang.hien_tai
        if bai is None:
            raise HomeAssistantError("App YouTube chưa chọn bài")
        now = time.monotonic()
        vua_doi, self._luc_doi = now - self._luc_doi < 1.0, now
        if vua_doi and not lai:
            await asyncio.sleep(CHO_BAM_TIEP)
        if lai:
            self._luong.pop(bai.video, None)
        kq = await self._lay(bai.video)
        self.uri = kq["stream_url"]
        self.dai = float(kq.get("duration") or 0) or None
        self.extra = {"title": kq.get("title"), "thumb": kq.get("thumbnail"), "metadata": {"artist": kq.get("artist")}}

    async def _lay(self, video: str) -> dict[str, Any]:
        """Luồng của một bài, từ TriTue YouTube Player. Nhớ ``NHO_LUONG`` bài gần nhất."""
        async with self._khoa_luong:
            if (nho := self._luong.get(video)) is not None and nho[0] > time.monotonic():
                self._luong.move_to_end(video)
                return nho[1]
            may = next((e.entry_id for e in self.hass.config_entries.async_entries(YOUTUBE_DOMAIN) if e.state is ConfigEntryState.LOADED), None)
            if may is None or not self.hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM):
                raise HomeAssistantError("TriTue YouTube Player chưa sẵn sàng")
            kq = await self.hass.services.async_call(
                YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM, {"entry_id": may, "source": "youtube", "target": video}, blocking=True, return_response=True)
            if not isinstance(kq, dict) or not kq.get("stream_url"):
                raise HomeAssistantError("TriTue YouTube Player không trả luồng")
            kq = await self._bu_thong_tin(video, kq)
            self._luong[video] = (time.monotonic() + float(kq.get("expires_in") or 3600) - TRU_HAO, kq)
            self._luong.move_to_end(video)
            while len(self._luong) > NHO_LUONG:
                self._luong.popitem(last=False)
            return kq

    async def _bu_thong_tin(self, video: str, kq: dict[str, Any]) -> dict[str, Any]:
        """Add-on trước 0.9.10 chỉ trả luồng, mà app cũng chỉ gửi mã video: thiếu tên hay ảnh thì tự hỏi YouTube."""
        if kq.get("title") and kq.get("thumbnail"):
            return kq
        them = await self._phien.thong_tin_bai(video) if self._phien is not None else {}
        return {"thumbnail": PhienLounge.gt.anh_bia(video), **them, **{k: v for k, v in kq.items() if v}}

    def _luong_het_han(self) -> bool:
        bai = self.hang.hien_tai
        nho = self._luong.get(bai.video) if bai is not None else None
        return nho is None or nho[0] <= time.monotonic()

    async def tam_dung(self) -> None:
        if self._mo is None:
            await super().tam_dung()
            return
        # Bấm Tạm dừng lúc đang mở bài: bỏ việc mở (loa có thể đã nhận bài), nhớ chỗ để bấm Phát thì mở lại.
        self._huy_mo()
        if self.uri and self.player.uri_dang_mang == self.uri:
            await self._goi(self.player.async_media_stop())

    async def tua(self, toi: float) -> None:
        # Đang mở bài, hoặc luồng quá một giờ (danh sách kết hợp dài): tua = mở lại từ vị trí mới.
        if self._mo is not None or (self.giu_loa and self.trang_thai == DANG_PHAT and self._luong_het_han()):
            self._mo_tu(toi)
            return
        await super().tua(toi)

    @callback
    def het_bai(self, loi: bool) -> None:
        bai = self.hang.hien_tai
        if bai is None:
            return
        if loi:
            if self._vi_tri > 1.0 and self._luong_het_han():  # hỏng giữa bài vì luồng hết hạn: lấy luồng mới, nghe tiếp
                self._mo_tu(self._vi_tri)
                return
            self._loi_lien += 1
            if self._loi_lien >= LOI_LIEN_TIEP:
                _LOGGER.error("Cast YouTube «%s»: %d bài liên tiếp không phát được, dừng lại", self.ten, self._loi_lien)
                self._loi_lien = 0
                return
        if not self._chuyen(1) and self._tim is not None and not self._tim.done():
            self._cho_tim = True

    # ── tự động phát khi hết danh sách ────────────────────────────────────────

    def _dat_tu_phat(self, che_do: str) -> None:
        if che_do != self._tu_phat:
            self._tu_phat = che_do
            self.hang.tu_phat = None
            self._tim_tu_phat()

    def _tim_tu_phat(self) -> None:
        """Đang ở bài cuối và app bật «Tự động phát»: hỏi YouTube bài kế. Chỉ hỏi một lần cho mỗi bài cuối."""
        if self._tim is not None:
            self._tim.cancel()
            self._tim = None
        if self._phien is not None and self._tu_phat == gt.TU_PHAT and self.hang.o_cuoi and self.hang.tu_phat is None:
            self._tim = self._nen(self._tim_bai(self._phien, self.hang.hien_tai.video), "tìm bài kế")

    async def _tim_bai(self, phien: PhienLounge, video: str) -> None:
        ma = await phien.bai_tu_phat(video, set(self.hang.da_nghe))
        self.hang.tu_phat = ma
        phien.gui(phien.gt.tin_bai_tu_phat(ma))
        if self._cho_tim and ma:
            self._tim = None                                # đang chạy trong chính tác vụ này: đừng để _phat_bai huỷ nó
            self._chuyen(1)
        self._cho_tim = False
        self.bao()

    # ── báo cho app ───────────────────────────────────────────────────────────

    def _chup(self) -> TrangThai:
        bai = self.hang.hien_tai
        if bai is None:
            return TrangThai()
        return TrangThai(MA_APP[self.trang_thai], bai.video, self.vi_tri, self.thoi_luong or 0.0, self._cpn, self.hang.list_id, bai.chi_so,
                         bai.params, bai.ctt, self.hang.ben_canh(-1) is not None, self.hang.ben_canh(1) is not None)

    @callback
    def bao(self) -> None:
        """Gửi cho app những gì khác lần báo trước. Gọi mỗi khi loa đổi trạng thái nên phải rẻ: không đổi thì không gửi."""
        phien = self._phien
        tt = self._chup()
        if tt.ma == gt.DANG_PHAT:
            self._loi_lien = 0
        now = time.monotonic()
        muc, tat = self.am_luong, bool(self.player.is_volume_muted)
        cu, cu_muc, cu_tat, luc = self._da_bao or (None, None, False, now)
        if cu is not None:
            du_kien = cu.vi_tri + (now - luc if cu.ma == gt.DANG_PHAT else 0.0)
            doi_bai = (tt.video, tt.chi_so, tt.list_id, tt.ma, tt.cpn) != (cu.video, cu.chi_so, cu.list_id, cu.ma, cu.cpn)
            doi_cho = abs(tt.vi_tri - du_kien) > LECH_BAO or abs(tt.dai - cu.dai) >= 1.0
            doi_nut = (tt.co_truoc, tt.co_ke) != (cu.co_truoc, cu.co_ke)
            if not (doi_bai or doi_cho or doi_nut or (muc, tat) != (cu_muc, cu_tat)):
                return
        else:
            doi_bai = doi_cho = doi_nut = True
        self._da_bao = (tt, muc, tat, now)
        if doi_bai or doi_cho:
            self._hen_tai_truoc(tt)
        if phien is None or not self._may:
            return
        if doi_bai:
            phien.gui(phien.gt.tin_dang_phat(tt))
        if doi_bai or doi_cho:
            phien.gui(phien.gt.tin_trang_thai(tt))
        if doi_nut or doi_bai:
            phien.gui(phien.gt.tin_nut(tt))
        if (muc, tat) != (cu_muc, cu_tat):
            self._gui_am_luong()

    def _gui_am_luong(self) -> None:
        if self._phien is not None and (muc := self.am_luong) is not None:
            self._phien.gui(self._phien.gt.tin_am_luong(muc, bool(self.player.is_volume_muted)))

    # ── tải trước bài kế ──────────────────────────────────────────────────────

    def _bo_hen_tai(self) -> None:
        if self._hen_tai is not None:
            self._hen_tai.cancel()
            self._hen_tai = None

    def _hen_tai_truoc(self, tt: TrangThai) -> None:
        self._bo_hen_tai()
        if tt.ma == gt.DANG_PHAT and tt.dai:
            self._hen_tai = self.hass.loop.call_later(max(0.0, tt.dai - tt.vi_tri - TAI_TRUOC), self._tai_truoc)

    @callback
    def _tai_truoc(self) -> None:
        self._hen_tai = None
        if (bai := self.hang.ben_canh(1)) is not None and (self._tai is None or self._tai.done()):
            self._tai = self._nen(self._tai_san(bai.video), "tải trước")

    async def _tai_san(self, video: str) -> None:
        try:
            await self._lay(video)
        except HomeAssistantError as exc:                   # tới lượt bài đó sẽ thử lại và báo lỗi thật
            _LOGGER.debug("Cast: chưa tải trước được bài kế (%s)", exc)


def _so(v: Any) -> float:
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return 0.0
