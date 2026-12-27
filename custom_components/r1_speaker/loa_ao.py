"""Loa DLNA ẢO của một loa R1: thiết bị trong mạng (tube2upnp nhận cast từ app YouTube, app DLNA trên điện thoại) gửi nhạc vào ĐÂY,
rồi ``R1Player`` phát ra loa thật bằng AirPlay hoặc DLNA theo «Đường phát».

Vì sao (27/12/2026): tube2upnp gửi DLNA thẳng tới loa trong khi Home Assistant gửi AirPlay thì trình phát của loa khởi động lại và cả hai
mất tiếng. Loa chỉ chịu một nguồn, nên CHỈ Home Assistant được nói chuyện với loa; mọi nguồn khác đi qua loa ảo này. Nguồn bấm sau
cùng thắng:

* Cast tới (``Play``): gỡ loa khỏi phiên TriTue YouTube rồi mới phát.
* Home Assistant phát bài khác, có người bấm Dừng ở thẻ, tin báo đang đọc: loa ảo khai ``PAUSED_PLAYBACK`` và nhớ vị trí. KHÔNG khai
  ``STOPPED``: bộ điều khiển coi ``STOPPED`` là hết bài, sang bài kế rồi giành lại loa. Bấm phát lại ở app thì tiếp tục từ chỗ đã dừng.
* Lệnh dừng / tạm dừng / tua của bộ điều khiển chỉ có tác dụng khi loa đang phát bài CỦA NÓ — điện thoại ngắt cast không được dừng nhạc
  mà Home Assistant vừa phát.

Máy chủ UPnP dùng ``async_upnp_client.server`` có sẵn trong Home Assistant. Tệp này không dùng ``from __future__ import annotations``:
thư viện so kiểu thật của từng tham số.
"""

import asyncio
import ipaddress
import logging
import re
import time
import uuid
import xml.etree.ElementTree as ET
from functools import partial
from typing import TYPE_CHECKING, Any

import defusedxml.ElementTree as DET
from aiohttp import ClientError, web
from async_upnp_client.const import DeviceInfo, ServiceInfo
from async_upnp_client.exceptions import UpnpActionError, UpnpError
from async_upnp_client.server import (
    UpnpServer,
    UpnpServerDevice,
    UpnpServerService,
    action_handler,
    callable_action,
    create_event_var,
    create_state_var,
    subscribe_handler,
    to_xml,
    unsubscribe_handler,
)
from homeassistant.components import network
from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event

from . import settings

if TYPE_CHECKING:
    from .media_player import R1Player

_LOGGER = logging.getLogger(__name__)

AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"
CM = "urn:schemas-upnp-org:service:ConnectionManager:1"
NOI_DUNG = ("audio/mp4", "audio/mpeg", "audio/aac", "audio/x-aac", "audio/flac", "audio/x-flac", "audio/ogg", "audio/opus", "audio/webm",
            "audio/wav", "audio/x-wav", "audio/x-m4a", "audio/m4a", "video/mp4", "application/ogg", "application/vnd.apple.mpegurl")
SINK = ",".join(f"http-get:*:{m}:*" for m in NOI_DUNG)
#: Luồng do tube2upnp cấp: ``http://<máy>:<cổng>/stream/<32 ký tự hex>.<đuôi>``.
LUONG_TUBE2UPNP = re.compile(r"/stream/[0-9a-f]{32}\.\w+$")
YOUTUBE_REMOVE = "remove_players"
#: Mở luồng hỏng thì chờ ngần này giây rồi thử lại một lần.
THU_LAI_SAU = 1.0


def giay(chuoi: str | None) -> float | None:
    """``H:MM:SS[.mmm]`` → giây; None nếu không đọc được."""
    try:
        h, m, s = str(chuoi or "").strip().split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError:
        return None


def hms(so_giay: float | None) -> str:
    s = max(0, int(so_giay or 0))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def doc_didl(xml: str) -> tuple[dict[str, Any], float | None]:
    """DIDL-Lite của ``SetAVTransportURI`` → (``extra`` như ``play_media``, thời lượng). Hỏng / thiếu thì rỗng: nhạc vẫn phải phát được."""
    try:
        goc = DET.fromstring(xml)
    except Exception:  # noqa: BLE001 — app gửi gì cũng có thể: không có thông tin bài thì thôi
        return {}, None
    thay: dict[str, str] = {}
    dai = None
    for el in goc.iter():
        ten = el.tag.rpartition("}")[2]
        chu = (el.text or "").strip()
        if ten == "res" and dai is None:
            dai = giay(el.get("duration"))
        if chu:
            thay.setdefault(ten, chu)
    extra: dict[str, Any] = {}
    if tieu_de := thay.get("title"):
        extra["title"] = tieu_de[:300]
    if ca_si := thay.get("artist") or thay.get("creator"):
        extra["metadata"] = {"artist": ca_si[:200]}
    if anh := thay.get("albumArtURI"):
        extra["thumb"] = anh
    return extra, dai or None


def _loi(ma: int, chu: str) -> UpnpActionError:
    return UpnpActionError(error_code=ma, error_desc=chu)


class LoaAo:
    """Trạng thái của loa ảo và cầu nối tới ``R1Player``."""

    def __init__(self, player: "R1Player") -> None:
        self.player = player
        self.hass = player.hass
        self.entry = player.coordinator.config_entry
        self.udn = str(uuid.uuid5(uuid.NAMESPACE_URL, f"r1_speaker/{self.entry.entry_id}/loa_ao"))
        self.uri = ""
        self.didl = ""
        self.extra: dict[str, Any] = {}
        self.dai: float | None = None
        self.loi = False
        self._da_phat = False                # bộ điều khiển đã phát URI này và chưa dừng / chưa hết bài
        self._vi_tri = 0.0                   # vị trí biết gần nhất (giữ khi bị nguồn khác thay)
        self._vol: int | None = None         # mức % bộ điều khiển vừa đặt (loa chỉ có 15 nấc)
        self._mo: asyncio.Task | None = None  # đang mở luồng
        self._may_chu: MayChu | None = None
        self._huy: list[Any] = []

    # ── vòng đời ──────────────────────────────────────────────────────────────

    @property
    def ten(self) -> str:
        tb = self.player.device_entry
        if tb is not None and tb.area_id and (khu := ar.async_get(self.hass).async_get_area(tb.area_id)):
            return f"R1 {khu.name}"
        return (tb.name_by_user or tb.name if tb is not None else None) or "Phicomm R1"

    async def async_bat(self) -> None:
        host = settings.speaker_host(self.entry)
        cong = settings.loa_ao_port(self.hass, self.entry)
        ip = await network.async_get_source_ip(self.hass, host)
        may_chu = MayChu(_thiet_bi(self), source=(ip, 0), http_port=cong, boot_id=int(time.time()))
        try:
            await may_chu.async_start()
        except OSError as exc:
            _LOGGER.error("Loa ảo «%s» không mở được ở %s:%s (%s) — đổi «Cổng loa DLNA ảo» trong tuỳ chọn", self.ten, ip, cong, exc)
            await may_chu.async_stop()
            return
        self._may_chu = may_chu
        self._huy.append(async_track_state_change_event(self.hass, [self.player.entity_id], self._doi))
        _LOGGER.info("Loa ảo «%s» ở %s:%s", self.ten, ip, cong)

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
        """Loa đang mang bài của bộ điều khiển (đang phát hoặc tạm dừng)."""
        return self._da_phat and bool(self.uri) and self.player.uri_dang_mang == self.uri

    @property
    def nguon(self) -> str | None:
        """Giá trị thuộc tính ``nguon_ngoai`` của ``media_player``: ``youtube_cast`` | ``dlna`` | None (không phải nguồn ngoài)."""
        if not self.giu_loa:
            return None
        return "youtube_cast" if LUONG_TUBE2UPNP.search(self.uri) else "dlna"

    @property
    def trang_thai(self) -> str:
        if not self.uri:
            return "NO_MEDIA_PRESENT"
        if self._mo is not None:
            return "TRANSITIONING"
        if not self._da_phat:
            return "STOPPED"
        if self.player.uri_dang_mang == self.uri:
            tt = self.player.trang_thai_loa
            if tt == "playing":
                return "PLAYING"
            if tt == "buffering":
                return "TRANSITIONING"
        return "PAUSED_PLAYBACK"             # tạm dừng, bị nguồn khác thay, có người bấm Dừng, tin báo đang đọc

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
    def _doi(self, event: Event[EventStateChangedData]) -> None:
        moi = event.data["new_state"]
        if moi is not None and moi.state == "idle" and self._mo is None and self.giu_loa:
            ly_do = moi.attributes.get("idle_reason")
            if ly_do in ("finished", "error"):       # hết bài / hỏng thật: chỉ lúc này mới là STOPPED
                self._da_phat, self.loi = False, ly_do == "error"
                if ly_do == "finished" and self.dai:
                    self._vi_tri = self.dai
        if self._may_chu is not None:
            self._may_chu.bao_doi()

    # ── lệnh của bộ điều khiển ────────────────────────────────────────────────

    def dat_uri(self, uri: str, didl: str) -> None:
        if uri and not uri.lower().startswith(("http://", "https://")):
            raise _loi(716, "Resource not found")
        self._huy_mo()
        self.uri, self.didl = uri, didl
        self.extra, self.dai = doc_didl(didl) if didl else ({}, None)
        self._da_phat, self.loi, self._vi_tri = False, False, 0.0

    async def phat(self) -> None:
        if not self.uri:
            raise _loi(702, "No contents")
        if self._mo is not None or self.trang_thai == "PLAYING":
            return
        if self.giu_loa and self.player.trang_thai_loa == "paused" and not self.player.dang_giu_nhac:
            await self._goi(self.player.async_media_play())
            return
        bat_dau = self._vi_tri if self._da_phat else 0.0
        self._da_phat, self.loi = True, False
        # Mở luồng mất vài giây (ffmpeg + bắt tay AirPlay): trả lời ngay, khai TRANSITIONING tới khi có tiếng.
        self._mo = self.entry.async_create_background_task(self.hass, self._mo_luong(self.uri, bat_dau), f"{self.player.entity_id} loa ảo phát")

    async def _mo_luong(self, uri: str, bat_dau: float) -> None:
        minh = asyncio.current_task()
        try:
            await self._go_phien_youtube()
            try:
                await self.player.async_phat_tu_loa_ao(uri, self.extra, bat_dau)
            except HomeAssistantError as exc:
                # YouTube thỉnh thoảng từ chối (403) đường dẫn vừa cấp rồi lần sau lại cho: thử lại MỘT lần, trừ khi loa đã nhận bài khác.
                if self.player.uri_dang_mang != uri:
                    raise
                _LOGGER.info("Loa ảo «%s»: mở luồng hỏng (%s), thử lại", self.ten, exc)
                await asyncio.sleep(THU_LAI_SAU)
                await self.player.async_phat_tu_loa_ao(uri, self.extra, bat_dau)
        except HomeAssistantError as exc:
            _LOGGER.error("Loa ảo «%s»: không phát được (%s)", self.ten, exc)
            if self._mo is minh and self.player.uri_dang_mang == uri:
                self._da_phat, self.loi = False, True
        finally:
            if self._mo is minh:
                self._mo = None
                if self._may_chu is not None:
                    self._may_chu.bao_doi()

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
            _LOGGER.warning("Loa ảo «%s»: không gỡ được loa khỏi phiên TriTue YouTube (%s)", self.ten, exc)

    async def tam_dung(self) -> None:
        if self.giu_loa and self.player.trang_thai_loa in ("playing", "buffering"):
            await self._goi(self.player.async_media_pause())

    async def dung(self) -> None:
        dang_mo, giu = self._mo is not None, self.giu_loa
        self._huy_mo()
        self._da_phat = False
        if giu or (dang_mo and self.player.uri_dang_mang == self.uri):
            await self._goi(self.player.async_media_stop())

    async def tua(self, toi: float) -> None:
        if self.giu_loa and self.player.trang_thai_loa in ("playing", "buffering", "paused"):
            await self._goi(self.player.async_media_seek(toi))
        self._vi_tri = toi

    async def _goi(self, viec: Any) -> None:
        try:
            await viec
        except HomeAssistantError as exc:
            _LOGGER.warning("Loa ảo «%s»: %s", self.ten, exc)
            raise _loi(501, "Action Failed") from exc

    def _huy_mo(self) -> None:
        mo, self._mo = self._mo, None
        if mo is not None:
            mo.cancel()

    # ── âm lượng (thang 0–100 của loa ảo ↔ 15 nấc của loa) ─────────────────────

    @property
    def am_luong(self) -> int:
        muc = self.player.volume_level
        if muc is None:
            raise _loi(501, "Action Failed")
        nac = self.player.volume_step
        if self._vol is not None and round(self._vol / 100 / nac) == round(muc / nac):
            return self._vol                 # cùng nấc: trả đúng số app đã đặt, thanh trượt khỏi giật
        return round(muc * 100)

    async def dat_am_luong(self, muc: int) -> None:
        await self._goi(self.player.async_set_volume_level(muc / 100))
        self._vol = muc

    # ── nút Bài kế / Bài trước trên thẻ → app YouTube ──────────────────────────

    async def async_chuyen_bai(self, buoc: int) -> None:
        """DLNA không có đường báo ngược cho bộ điều khiển, nên gọi API của tube2upnp (cùng máy chủ)."""
        goc = settings.cast_proxy(self.entry)
        try:
            async with asyncio.timeout(30):                 # bài kế chưa chuẩn bị sẵn thì tube2upnp phải tải xong mới trả lời
                async with async_get_clientsession(self.hass).post(
                        f"{goc}/api/renderers/{self.udn}/control", json={"action": "next" if buoc > 0 else "previous"},
                        headers={"X-Tube2upnp": "1"}) as tl:            # thiếu tiêu đề này thì nó trả 403 (chống trang web lạ gọi)
                    if tl.status != 200:
                        raise HomeAssistantError(f"tube2upnp từ chối chuyển bài (HTTP {tl.status})")
        except (ClientError, TimeoutError) as exc:
            raise HomeAssistantError(f"Không gọi được tube2upnp ở {goc} để chuyển bài: {type(exc).__name__}") from exc


# ── Dịch vụ UPnP ─────────────────────────────────────────────────────────────


def _sv(ten: str, loai: str) -> ServiceInfo:
    return ServiceInfo(service_id=f"urn:upnp-org:serviceId:{ten}", service_type=loai, control_url=f"/{ten}/control",
                       event_sub_url=f"/{ten}/event", scpd_url=f"/{ten}/scpd.xml", xml=ET.Element("server_service"))


class _DichVu(UpnpServerService):
    loa: LoaAo

    async def async_send_events(self, subscriber: Any = None) -> None:
        try:
            await super().async_send_events(subscriber)
        except (UpnpError, OSError, TimeoutError) as exc:      # điện thoại đã rời mạng: hết hạn đăng ký thì thư viện tự bỏ
            _LOGGER.debug("Loa ảo: không gửi được sự kiện (%s)", type(exc).__name__)


_ID = {"InstanceID": "A_ARG_TYPE_InstanceID"}


class _AVTransport(_DichVu):
    SERVICE_DEFINITION = _sv("AVTransport", AVT)
    STATE_VARIABLE_DEFINITIONS = {
        "A_ARG_TYPE_InstanceID": create_state_var("ui4"),
        "TransportState": create_state_var("string", allowed=["STOPPED", "PLAYING", "PAUSED_PLAYBACK", "TRANSITIONING", "NO_MEDIA_PRESENT"]),
        "TransportStatus": create_state_var("string", allowed=["OK", "ERROR_OCCURRED"]),
        "TransportPlaySpeed": create_state_var("string", allowed=["1"], default="1"),
        "PlaybackStorageMedium": create_state_var("string", default="NETWORK"),
        "RecordStorageMedium": create_state_var("string", default="NOT_IMPLEMENTED"),
        "RecordMediumWriteStatus": create_state_var("string", default="NOT_IMPLEMENTED"),
        "PossibleRecordQualityModes": create_state_var("string", default="NOT_IMPLEMENTED"),
        "CurrentPlayMode": create_state_var("string", allowed=["NORMAL"], default="NORMAL"),
        "CurrentRecordQualityMode": create_state_var("string", default="NOT_IMPLEMENTED"),
        "NumberOfTracks": create_state_var("ui4"),
        "CurrentTrack": create_state_var("ui4"),
        "CurrentTrackDuration": create_state_var("string"),
        "CurrentMediaDuration": create_state_var("string"),
        "CurrentTrackMetaData": create_state_var("string"),
        "CurrentTrackURI": create_state_var("string"),
        "AVTransportURI": create_state_var("string"),
        "AVTransportURIMetaData": create_state_var("string"),
        "NextAVTransportURI": create_state_var("string"),
        "NextAVTransportURIMetaData": create_state_var("string"),
        "RelativeTimePosition": create_state_var("string"),
        "AbsoluteTimePosition": create_state_var("string"),
        "RelativeCounterPosition": create_state_var("i4"),
        "AbsoluteCounterPosition": create_state_var("i4"),
        "CurrentTransportActions": create_state_var("string"),
        "A_ARG_TYPE_SeekMode": create_state_var("string", allowed=["REL_TIME", "ABS_TIME", "TRACK_NR"]),
        "A_ARG_TYPE_SeekTarget": create_state_var("string"),
        "LastChange": create_event_var("string", default=""),
    }

    @callable_action("SetAVTransportURI", {**_ID, "CurrentURI": "AVTransportURI", "CurrentURIMetaData": "AVTransportURIMetaData"}, {})
    async def dat(self, InstanceID: int, CurrentURI: str, CurrentURIMetaData: str) -> dict:
        self.loa.dat_uri(CurrentURI.strip(), CurrentURIMetaData)
        return {}

    @callable_action("Play", {**_ID, "Speed": "TransportPlaySpeed"}, {})
    async def phat(self, InstanceID: int, Speed: str) -> dict:
        await self.loa.phat()
        return {}

    @callable_action("Pause", _ID, {})
    async def tam_dung(self, InstanceID: int) -> dict:
        await self.loa.tam_dung()
        return {}

    @callable_action("Stop", _ID, {})
    async def dung(self, InstanceID: int) -> dict:
        await self.loa.dung()
        return {}

    @callable_action("Seek", {**_ID, "Unit": "A_ARG_TYPE_SeekMode", "Target": "A_ARG_TYPE_SeekTarget"}, {})
    async def tua(self, InstanceID: int, Unit: str, Target: str) -> dict:
        if Unit == "TRACK_NR":
            return {}
        if (toi := giay(Target)) is None:
            raise _loi(711, "Illegal seek target")
        await self.loa.tua(toi)
        return {}

    @callable_action("GetTransportInfo", _ID, {
        "CurrentTransportState": "TransportState", "CurrentTransportStatus": "TransportStatus", "CurrentSpeed": "TransportPlaySpeed"})
    async def tt(self, InstanceID: int) -> dict:
        return {"CurrentTransportState": self.loa.trang_thai, "CurrentTransportStatus": "ERROR_OCCURRED" if self.loa.loi else "OK",
                "CurrentSpeed": "1"}

    @callable_action("GetPositionInfo", _ID, {
        "Track": "CurrentTrack", "TrackDuration": "CurrentTrackDuration", "TrackMetaData": "CurrentTrackMetaData", "TrackURI": "CurrentTrackURI",
        "RelTime": "RelativeTimePosition", "AbsTime": "AbsoluteTimePosition", "RelCount": "RelativeCounterPosition",
        "AbsCount": "AbsoluteCounterPosition"})
    async def vi_tri(self, InstanceID: int) -> dict:
        vt = hms(self.loa.vi_tri)
        return {"Track": 1 if self.loa.uri else 0, "TrackDuration": hms(self.loa.thoi_luong), "TrackMetaData": self.loa.didl,
                "TrackURI": self.loa.uri, "RelTime": vt, "AbsTime": vt, "RelCount": 2147483647, "AbsCount": 2147483647}

    @callable_action("GetMediaInfo", _ID, {
        "NrTracks": "NumberOfTracks", "MediaDuration": "CurrentMediaDuration", "CurrentURI": "AVTransportURI",
        "CurrentURIMetaData": "AVTransportURIMetaData", "NextURI": "NextAVTransportURI", "NextURIMetaData": "NextAVTransportURIMetaData",
        "PlayMedium": "PlaybackStorageMedium", "RecordMedium": "RecordStorageMedium", "WriteStatus": "RecordMediumWriteStatus"})
    async def bai(self, InstanceID: int) -> dict:
        return {"NrTracks": 1 if self.loa.uri else 0, "MediaDuration": hms(self.loa.thoi_luong), "CurrentURI": self.loa.uri,
                "CurrentURIMetaData": self.loa.didl, "NextURI": "", "NextURIMetaData": "", "PlayMedium": "NETWORK",
                "RecordMedium": "NOT_IMPLEMENTED", "WriteStatus": "NOT_IMPLEMENTED"}

    @callable_action("GetDeviceCapabilities", _ID, {
        "PlayMedia": "PlaybackStorageMedium", "RecMedia": "RecordStorageMedium", "RecQualityModes": "PossibleRecordQualityModes"})
    async def kha_nang(self, InstanceID: int) -> dict:
        return {"PlayMedia": "NETWORK", "RecMedia": "NOT_IMPLEMENTED", "RecQualityModes": "NOT_IMPLEMENTED"}

    @callable_action("GetTransportSettings", _ID, {"PlayMode": "CurrentPlayMode", "RecQualityMode": "CurrentRecordQualityMode"})
    async def che_do(self, InstanceID: int) -> dict:
        return {"PlayMode": "NORMAL", "RecQualityMode": "NOT_IMPLEMENTED"}

    @callable_action("GetCurrentTransportActions", _ID, {"Actions": "CurrentTransportActions"})
    async def lenh(self, InstanceID: int) -> dict:
        return {"Actions": "Play,Pause,Stop,Seek"}


class _RenderingControl(_DichVu):
    SERVICE_DEFINITION = _sv("RenderingControl", RC)
    STATE_VARIABLE_DEFINITIONS = {
        "A_ARG_TYPE_InstanceID": create_state_var("ui4"),
        "A_ARG_TYPE_Channel": create_state_var("string", allowed=["Master"]),
        "A_ARG_TYPE_PresetName": create_state_var("string", allowed=["FactoryDefaults"]),
        "PresetNameList": create_state_var("string", default="FactoryDefaults"),
        "Volume": create_state_var("ui2", allowed_range={"min": "0", "max": "100", "step": "1"}),
        "Mute": create_state_var("boolean"),
        "LastChange": create_event_var("string", default=""),
    }
    _KENH = {**_ID, "Channel": "A_ARG_TYPE_Channel"}

    @callable_action("GetVolume", _KENH, {"CurrentVolume": "Volume"})
    async def muc(self, InstanceID: int, Channel: str) -> dict:
        return {"CurrentVolume": self.loa.am_luong}

    @callable_action("SetVolume", {**_KENH, "DesiredVolume": "Volume"}, {})
    async def dat_muc(self, InstanceID: int, Channel: str, DesiredVolume: int) -> dict:
        await self.loa.dat_am_luong(DesiredVolume)
        return {}

    @callable_action("GetMute", _KENH, {"CurrentMute": "Mute"})
    async def tat_tieng(self, InstanceID: int, Channel: str) -> dict:
        return {"CurrentMute": bool(self.loa.player.is_volume_muted)}

    @callable_action("SetMute", {**_KENH, "DesiredMute": "Mute"}, {})
    async def dat_tat_tieng(self, InstanceID: int, Channel: str, DesiredMute: bool) -> dict:
        # App gửi SetMute=0 sau MỌI lần đổi âm lượng; kéo về 0 rồi «bỏ tắt tiếng» không được bật lại mức cũ.
        if DesiredMute != bool(self.loa.player.is_volume_muted) and (DesiredMute or self.loa._vol != 0):
            await self.loa._goi(self.loa.player.async_mute_volume(DesiredMute))
        return {}

    @callable_action("ListPresets", _ID, {"CurrentPresetNameList": "PresetNameList"})
    async def ds_mau(self, InstanceID: int) -> dict:
        return {"CurrentPresetNameList": "FactoryDefaults"}

    @callable_action("SelectPreset", {**_ID, "PresetName": "A_ARG_TYPE_PresetName"}, {})
    async def mau(self, InstanceID: int, PresetName: str) -> dict:
        return {}


class _ConnectionManager(_DichVu):
    SERVICE_DEFINITION = _sv("ConnectionManager", CM)
    STATE_VARIABLE_DEFINITIONS = {
        "SourceProtocolInfo": create_event_var("string", default=""),
        "SinkProtocolInfo": create_event_var("string", default=SINK),
        "CurrentConnectionIDs": create_event_var("string", default="0"),
        "A_ARG_TYPE_ConnectionStatus": create_state_var("string", allowed=["OK", "Unknown"]),
        "A_ARG_TYPE_ConnectionManager": create_state_var("string"),
        "A_ARG_TYPE_Direction": create_state_var("string", allowed=["Input", "Output"]),
        "A_ARG_TYPE_ProtocolInfo": create_state_var("string"),
        "A_ARG_TYPE_ConnectionID": create_state_var("i4"),
        "A_ARG_TYPE_AVTransportID": create_state_var("i4"),
        "A_ARG_TYPE_RcsID": create_state_var("i4"),
    }

    @callable_action("GetProtocolInfo", {}, {"Source": "SourceProtocolInfo", "Sink": "SinkProtocolInfo"})
    async def kieu(self) -> dict:
        return {"Source": "", "Sink": SINK}

    @callable_action("GetCurrentConnectionIDs", {}, {"ConnectionIDs": "CurrentConnectionIDs"})
    async def ds(self) -> dict:
        return {"ConnectionIDs": "0"}

    @callable_action("GetCurrentConnectionInfo", {"ConnectionID": "A_ARG_TYPE_ConnectionID"}, {
        "RcsID": "A_ARG_TYPE_RcsID", "AVTransportID": "A_ARG_TYPE_AVTransportID", "ProtocolInfo": "A_ARG_TYPE_ProtocolInfo",
        "PeerConnectionManager": "A_ARG_TYPE_ConnectionManager", "PeerConnectionID": "A_ARG_TYPE_ConnectionID",
        "Direction": "A_ARG_TYPE_Direction", "Status": "A_ARG_TYPE_ConnectionStatus"})
    async def mot(self, ConnectionID: int) -> dict:
        return {"RcsID": 0, "AVTransportID": 0, "ProtocolInfo": "", "PeerConnectionManager": "", "PeerConnectionID": -1,
                "Direction": "Input", "Status": "OK"}


def _thiet_bi(loa: LoaAo) -> type[UpnpServerDevice]:
    """Lớp thiết bị riêng cho mỗi loa: thư viện dựng thiết bị từ LỚP nên thông tin loa phải nằm ở thuộc tính lớp."""
    return type("LoaAoDevice", (UpnpServerDevice,), {
        "DEVICE_DEFINITION": DeviceInfo(
            device_type="urn:schemas-upnp-org:device:MediaRenderer:1", friendly_name=loa.ten, manufacturer="Phicomm",
            manufacturer_url=None, model_description="Loa R1 qua Home Assistant", model_name="R1 (Home Assistant)", model_number="1",
            model_url=None, serial_number=None, udn=f"uuid:{loa.udn}", upc=None, presentation_url=None, url="/device.xml", icons=[],
            xml=ET.Element("server_device")),
        "EMBEDDED_DEVICES": [],
        "SERVICES": [type(c.__name__, (c,), {"loa": loa}) for c in (_AVTransport, _RenderingControl, _ConnectionManager)],
    })


@web.middleware
async def _chi_mang_nha(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        dia_chi = ipaddress.ip_address(request.remote or "")
    except ValueError:
        dia_chi = None
    if dia_chi is None or not (dia_chi.is_private or dia_chi.is_loopback):
        return web.Response(status=403)
    return await handler(request)


class MayChu(UpnpServer):
    """``UpnpServer`` với bộ lọc mạng nhà và dọn hết khi tắt (bản gốc để sót ``AppRunner`` và một ổ cắm SSDP)."""

    _runner: web.AppRunner | None = None

    async def _async_start_http_server(self) -> None:
        app = web.Application(middlewares=[_chi_mang_nha])
        app.router.add_get(self._device.device_url, partial(to_xml, self._device))
        for sv in self._device.all_services:
            app.router.add_get(sv.SERVICE_DEFINITION.scpd_url, partial(to_xml, sv))
            app.router.add_post(sv.SERVICE_DEFINITION.control_url, partial(action_handler, sv))
            app.router.add_route("SUBSCRIBE", sv.SERVICE_DEFINITION.event_sub_url, partial(subscribe_handler, sv))
            app.router.add_route("UNSUBSCRIBE", sv.SERVICE_DEFINITION.event_sub_url, partial(unsubscribe_handler, sv))
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.source[0], self.http_port, reuse_address=True)
        await self._site.start()

    async def async_stop(self) -> None:
        tra_loi = self._search_responder
        if tra_loi is not None and tra_loi._transport is not None:
            await self._async_stop_ssdp()
            if tra_loi._response_transport is not None:
                tra_loi._response_transport.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    @callback
    def bao_doi(self) -> None:
        """Báo app DLNA đã đăng ký (``LastChange``). tube2upnp tự hỏi 2 giây một lần nên không cần."""
        if self._device is None:
            return
        for sv in self._device.all_services:
            if not isinstance(sv, _AVTransport) or not sv._subscribers:
                continue
            goc = ET.Element("Event", xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/")
            phan = ET.SubElement(goc, "InstanceID", val="0")
            loa = sv.loa
            for ten, gia_tri in (("TransportState", loa.trang_thai), ("AVTransportURI", loa.uri), ("CurrentTrackURI", loa.uri),
                                 ("CurrentTrackDuration", hms(loa.thoi_luong)), ("CurrentTrackMetaData", loa.didl)):
                ET.SubElement(phan, ten, val=gia_tri)
            sv.state_variable("LastChange").value = ET.tostring(goc, encoding="unicode")
