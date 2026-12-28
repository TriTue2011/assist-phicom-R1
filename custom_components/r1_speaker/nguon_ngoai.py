"""Luật giành / nhường loa của nguồn phát từ điện thoại; Cast YouTube (``cast_youtube``) kế thừa lớp này.

Loa chỉ chịu một nguồn, nên nhạc cast đi qua Home Assistant. Nguồn bấm sau cùng thắng:

* Điện thoại bấm phát: gỡ loa khỏi phiên TriTue YouTube rồi mới phát.
* Home Assistant phát bài khác, có người bấm Dừng ở thẻ, tin báo đang đọc: nguồn này thành TẠM DỪNG và nhớ vị trí, không phải «hết bài» (hết bài
  thì app sang bài kế rồi giành lại loa). Bấm phát lại ở app thì tiếp tục từ chỗ đã dừng.
* App khác phát thẳng vào loa bằng DLNA: ``R1Player`` nhận ra (``_mat_loa``), nguồn này cũng thành TẠM DỪNG như trên.
* Lệnh dừng / tạm dừng / tua của điện thoại chỉ có tác dụng khi loa đang phát bài CỦA NÓ.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.components import network
from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.event import async_track_state_change_event

from . import settings
from .may_chu import MayChu

if TYPE_CHECKING:
    from .media_player import R1Player

_LOGGER = logging.getLogger(__name__)
YOUTUBE_REMOVE = "remove_players"
#: Mở luồng hỏng thì chờ ngần này giây rồi thử lại một lần.
THU_LAI_SAU = 1.0

TRONG, DANG_MO, DANG_PHAT, TAM_DUNG, DA_DUNG = "trong", "dang_mo", "dang_phat", "tam_dung", "da_dung"


class NguonNgoai:
    #: Giá trị thuộc tính ``nguon_ngoai`` của ``media_player``; cũng là phần cuối của mã thiết bị.
    LOAI = ""
    MA = ""

    def __init__(self, player: R1Player) -> None:
        self.player = player
        self.hass = player.hass
        self.entry = player.coordinator.config_entry
        self.udn = str(uuid.uuid5(uuid.NAMESPACE_URL, f"r1_speaker/{self.entry.entry_id}/{self.MA}"))
        self.uri = ""
        self.extra: dict[str, Any] = {}
        self.dai: float | None = None
        self.loi = False
        self._da_phat = False                # điện thoại đã phát bài này và chưa dừng / chưa hết bài
        self._vi_tri = 0.0                   # vị trí biết gần nhất (giữ khi bị nguồn khác thay)
        self._vol: int | None = None         # mức % điện thoại vừa đặt (loa chỉ có 15 nấc)
        self._mo: asyncio.Task | None = None  # đang mở luồng
        self._may_chu: MayChu | None = None
        self._huy: list[Callable[[], None]] = []

    # ── vòng đời ──────────────────────────────────────────────────────────────

    @property
    def ten(self) -> str:
        tb = self.player.device_entry
        if tb is not None and tb.area_id and (khu := ar.async_get(self.hass).async_get_area(tb.area_id)):
            return f"R1 {khu.name}"
        return (tb.name_by_user or tb.name if tb is not None else None) or "Phicomm R1"

    def _cong(self) -> int:
        raise NotImplementedError

    def _tao_may_chu(self, ip: str, cong: int) -> MayChu:
        raise NotImplementedError

    async def async_bat(self) -> bool:
        cong = self._cong()
        ip = await network.async_get_source_ip(self.hass, settings.speaker_host(self.entry))
        may_chu = self._tao_may_chu(ip, cong)
        try:
            await may_chu.async_start()
        except OSError as exc:
            _LOGGER.error("%s «%s» không mở được ở %s:%s (%s) — đổi cổng trong tuỳ chọn của loa", self.LOAI, self.ten, ip, cong, exc)
            await may_chu.async_stop()
            return False
        self._may_chu = may_chu
        self._huy.append(async_track_state_change_event(self.hass, [self.player.entity_id], self._doi))
        _LOGGER.info("%s «%s» ở %s:%s", self.LOAI, self.ten, ip, cong)
        return True

    async def async_tat(self) -> None:
        for huy in self._huy:
            huy()
        self._huy.clear()
        self._huy_mo()
        if self._may_chu is not None:
            may_chu, self._may_chu = self._may_chu, None
            await may_chu.async_stop()

    # ── trạng thái ────────────────────────────────────────────────────────────

    @property
    def giu_loa(self) -> bool:
        """Loa đang mang bài của điện thoại (đang phát hoặc tạm dừng)."""
        return self._da_phat and bool(self.uri) and self.player.uri_dang_mang == self.uri

    @property
    def trang_thai(self) -> str:
        if self._mo is not None:
            return DANG_MO
        if not self.uri and not self._da_phat:
            return TRONG
        if not self._da_phat:
            return DA_DUNG
        if self.giu_loa:
            tt = self.player.trang_thai_loa
            if tt == "playing":
                return DANG_PHAT
            if tt == "buffering":
                return DANG_MO
        return TAM_DUNG                      # tạm dừng, bị nguồn khác thay, có người bấm Dừng, tin báo đang đọc

    @property
    def vi_tri(self) -> float:
        if self._mo is None and self.giu_loa and (vt := self.player.vi_tri_nghe) is not None:
            self._vi_tri = min(vt, self.dai) if self.dai else vt
        return self._vi_tri

    @property
    def thoi_luong(self) -> float | None:
        return self.dai or (self.player.media_duration if self.giu_loa else None)

    @callback
    def sap_doi(self) -> None:
        """``R1Player`` sắp dừng / phát thứ khác: chốt vị trí của bài đang giữ."""
        _ = self.vi_tri

    @callback
    def bao(self) -> None:
        """Trạng thái vừa đổi: báo cho điện thoại."""

    @callback
    def het_bai(self, loi: bool) -> None:
        """Bài vừa hết hoặc hỏng (``loi``). Nguồn có hàng đợi thì sang bài kế."""

    @callback
    def _doi(self, event: Event[EventStateChangedData]) -> None:
        moi = event.data["new_state"]
        if moi is not None and moi.state == "idle" and self._mo is None and self.giu_loa:
            ly_do = moi.attributes.get("idle_reason")
            if ly_do in ("finished", "error"):       # hết bài / hỏng thật: chỉ lúc này mới là «đã dừng»
                self._da_phat, self.loi = False, ly_do == "error"
                if ly_do == "finished" and self.dai:
                    self._vi_tri = self.dai
                self.het_bai(self.loi)
        self.bao()

    # ── lệnh của điện thoại ───────────────────────────────────────────────────

    async def lay_luong(self, lai: bool) -> None:
        """Có ``self.uri`` trước khi phát. ``lai``: địa chỉ cũ vừa hỏng, lấy cái mới."""

    async def phat(self) -> None:
        if self._mo is not None or self.trang_thai == DANG_PHAT:
            return
        if self.giu_loa and self.player.trang_thai_loa == "paused" and not self.player.dang_giu_nhac:
            await self._goi(self.player.async_media_play())
            return
        self._mo_tu(self._vi_tri if self._da_phat else 0.0)

    def _mo_tu(self, bat_dau: float) -> None:
        """Mở luồng mất vài giây: chạy nền, khai «đang mở» tới khi có tiếng."""
        self._huy_mo()
        self._da_phat, self.loi, self._vi_tri = True, False, bat_dau
        # eager_start=False: tác vụ hỏng ngay ở bước đầu sẽ chạy xong TRƯỚC khi gán ``_mo`` và để lại trạng thái «đang mở» mãi.
        self._mo = self.entry.async_create_background_task(
            self.hass, self._mo_luong(bat_dau), f"{self.player.entity_id} {self.MA} phát", eager_start=False)

    async def _mo_luong(self, bat_dau: float) -> None:
        minh = asyncio.current_task()
        hong = False
        try:
            await self.lay_luong(False)
            await self._go_phien_youtube()
            uri = self.uri
            try:
                await self.player.async_phat_tu_dien_thoai(uri, self.extra, bat_dau)
            except HomeAssistantError as exc:
                # YouTube thỉnh thoảng từ chối (403) đường dẫn vừa cấp rồi lần sau lại cho: thử lại MỘT lần, trừ khi loa đã nhận bài khác.
                if self.player.uri_dang_mang != uri:
                    raise
                _LOGGER.info("%s «%s»: mở luồng hỏng (%s), thử lại", self.LOAI, self.ten, exc)
                await asyncio.sleep(THU_LAI_SAU)
                await self.lay_luong(True)
                uri = self.uri
                await self.player.async_phat_tu_dien_thoai(uri, self.extra, bat_dau)
        except HomeAssistantError as exc:
            _LOGGER.error("%s «%s»: không phát được (%s)", self.LOAI, self.ten, exc)
            hong = self._mo is minh and (not self.uri or self.player.uri_dang_mang == self.uri)
        finally:
            if self._mo is minh:
                self._mo = None
        if hong:
            self._da_phat, self.loi = False, True
            self.het_bai(True)
        self.bao()

    async def _go_phien_youtube(self) -> None:
        """Loa đang ở phiên TriTue YouTube thì gỡ RIÊNG loa này: phiên còn giữ loa sẽ tưởng luồng hỏng và phát đè lại."""
        from .media_player import YOUTUBE_DOMAIN, phien_youtube  # noqa: PLC0415 — vòng import

        yt = phien_youtube(self.hass, self.player.entity_id)
        if yt is None or not self.hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_REMOVE):
            return
        try:
            await self.hass.services.async_call(YOUTUBE_DOMAIN, YOUTUBE_REMOVE, {
                "entry_id": yt[0], "entity_id": [self.player.entity_id]}, blocking=True)
        except HomeAssistantError as exc:
            _LOGGER.warning("%s «%s»: không gỡ được loa khỏi phiên TriTue YouTube (%s)", self.LOAI, self.ten, exc)

    async def tam_dung(self) -> None:
        if self.giu_loa and self.player.trang_thai_loa in ("playing", "buffering"):
            await self._goi(self.player.async_media_pause())

    async def dung(self) -> None:
        dang_mo, giu = self._mo is not None, self.giu_loa
        self._huy_mo()
        self._da_phat = False
        self.player.bo_bai_treo(self)
        if giu or (dang_mo and self.uri and self.player.uri_dang_mang == self.uri):
            await self._goi(self.player.async_media_stop())

    async def tua(self, toi: float) -> None:
        if self.giu_loa and self.player.trang_thai_loa in ("playing", "buffering", "paused"):
            await self._goi(self.player.async_media_seek(toi))
        self._vi_tri = toi

    async def _goi(self, viec: Any) -> None:
        try:
            await viec
        except HomeAssistantError as exc:
            _LOGGER.warning("%s «%s»: %s", self.LOAI, self.ten, exc)
            raise

    def _huy_mo(self) -> None:
        mo, self._mo = self._mo, None
        if mo is not None and mo is not asyncio.current_task():
            mo.cancel()

    async def async_chuyen_bai(self, buoc: int) -> None:
        """Nút Bài kế / Bài trước trên thẻ."""
        raise HomeAssistantError("Nguồn đang phát không chuyển bài được")

    #: Có nút Bài kế / Bài trước trên thẻ không.
    CHUYEN_BAI = False

    # ── âm lượng (thang 0–100 của điện thoại ↔ 15 nấc của loa) ─────────────────

    @property
    def am_luong(self) -> int | None:
        muc = self.player.volume_level
        if muc is None:
            return None
        nac = self.player.volume_step
        if self._vol is not None and round(self._vol / 100 / nac) == round(muc / nac):
            return self._vol                 # cùng nấc: trả đúng số app đã đặt, thanh trượt khỏi giật
        return round(muc * 100)

    async def dat_am_luong(self, muc: int) -> None:
        await self._goi(self.player.async_set_volume_level(muc / 100))
        self._vol = muc

    async def dat_tat_tieng(self, tat: bool) -> None:
        # App gửi «bỏ tắt tiếng» sau MỌI lần đổi âm lượng; kéo về 0 rồi «bỏ tắt tiếng» không được bật lại mức cũ.
        if tat != bool(self.player.is_volume_muted) and (tat or self._vol != 0):
            await self._goi(self.player.async_mute_volume(tat))


def boot_id() -> int:
    return int(time.time())
