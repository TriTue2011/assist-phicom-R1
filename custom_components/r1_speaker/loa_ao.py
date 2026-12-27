"""Loa DLNA ẢO của một loa R1: app DLNA trên điện thoại gửi nhạc vào ĐÂY, rồi ``R1Player`` phát ra loa thật bằng AirPlay hoặc DLNA theo
«Đường phát». Luật giành / nhường loa nằm ở ``nguon_ngoai.py``.

Bị nguồn khác thay thì khai ``PAUSED_PLAYBACK``, KHÔNG khai ``STOPPED``: bộ điều khiển coi ``STOPPED`` là hết bài, sang bài kế rồi giành lại loa.

Máy chủ UPnP dùng ``async_upnp_client.server`` có sẵn trong Home Assistant. Tệp này không dùng ``from __future__ import annotations``:
thư viện so kiểu thật của từng tham số.
"""

import logging
import xml.etree.ElementTree as ET
from functools import partial
from typing import TYPE_CHECKING, Any

import defusedxml.ElementTree as DET
from aiohttp import web
from async_upnp_client.const import DeviceInfo, ServiceInfo
from async_upnp_client.exceptions import UpnpActionError, UpnpError
from async_upnp_client.server import (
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
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from . import settings
from .may_chu import MayChu, chi_mang_nha
from .nguon_ngoai import DA_DUNG, DANG_MO, DANG_PHAT, TAM_DUNG, TRONG, NguonNgoai, boot_id

if TYPE_CHECKING:
    from .media_player import R1Player

_LOGGER = logging.getLogger(__name__)

AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"
CM = "urn:schemas-upnp-org:service:ConnectionManager:1"
NOI_DUNG = ("audio/mp4", "audio/mpeg", "audio/aac", "audio/x-aac", "audio/flac", "audio/x-flac", "audio/ogg", "audio/opus", "audio/webm",
            "audio/wav", "audio/x-wav", "audio/x-m4a", "audio/m4a", "video/mp4", "application/ogg", "application/vnd.apple.mpegurl")
UPNP_TT = {TRONG: "NO_MEDIA_PRESENT", DANG_MO: "TRANSITIONING", DANG_PHAT: "PLAYING", TAM_DUNG: "PAUSED_PLAYBACK", DA_DUNG: "STOPPED"}
SINK = ",".join(f"http-get:*:{m}:*" for m in NOI_DUNG)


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


class LoaAo(NguonNgoai):
    """Trạng thái của loa ảo và cầu nối tới ``R1Player``."""

    LOAI = "Loa DLNA ảo"
    MA = "loa_ao"
    nguon = "dlna"

    def __init__(self, player: "R1Player") -> None:
        super().__init__(player)
        self.didl = ""

    def _cong(self) -> int:
        return settings.loa_ao_port(self.hass, self.entry)

    def _tao_may_chu(self, ip: str, cong: int) -> MayChu:
        return MayChuDlna(_thiet_bi(self), source=(ip, 0), http_port=cong, boot_id=boot_id())

    @callback
    def bao(self) -> None:
        if self._may_chu is not None:
            self._may_chu.bao_doi()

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
        await super().phat()

    async def _goi(self, viec: Any) -> None:
        try:
            await super()._goi(viec)
        except HomeAssistantError as exc:
            raise _loi(501, "Action Failed") from exc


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
        return {"CurrentTransportState": UPNP_TT[self.loa.trang_thai], "CurrentTransportStatus": "ERROR_OCCURRED" if self.loa.loi else "OK",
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
        if (muc := self.loa.am_luong) is None:
            raise _loi(501, "Action Failed")
        return {"CurrentVolume": muc}

    @callable_action("SetVolume", {**_KENH, "DesiredVolume": "Volume"}, {})
    async def dat_muc(self, InstanceID: int, Channel: str, DesiredVolume: int) -> dict:
        await self.loa.dat_am_luong(DesiredVolume)
        return {}

    @callable_action("GetMute", _KENH, {"CurrentMute": "Mute"})
    async def tat_tieng(self, InstanceID: int, Channel: str) -> dict:
        return {"CurrentMute": bool(self.loa.player.is_volume_muted)}

    @callable_action("SetMute", {**_KENH, "DesiredMute": "Mute"}, {})
    async def dat_tat_tieng(self, InstanceID: int, Channel: str, DesiredMute: bool) -> dict:
        await self.loa.dat_tat_tieng(DesiredMute)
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


class MayChuDlna(MayChu):
    def _dung_app(self) -> web.Application:
        app = web.Application(middlewares=[chi_mang_nha])
        app.router.add_get(self._device.device_url, partial(to_xml, self._device))
        for sv in self._device.all_services:
            app.router.add_get(sv.SERVICE_DEFINITION.scpd_url, partial(to_xml, sv))
            app.router.add_post(sv.SERVICE_DEFINITION.control_url, partial(action_handler, sv))
            app.router.add_route("SUBSCRIBE", sv.SERVICE_DEFINITION.event_sub_url, partial(subscribe_handler, sv))
            app.router.add_route("UNSUBSCRIBE", sv.SERVICE_DEFINITION.event_sub_url, partial(unsubscribe_handler, sv))
        return app

    @callback
    def bao_doi(self) -> None:
        """Báo app DLNA đã đăng ký (``LastChange``)."""
        if self._device is None:
            return
        for sv in self._device.all_services:
            if not isinstance(sv, _AVTransport) or not sv._subscribers:
                continue
            goc = ET.Element("Event", xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/")
            phan = ET.SubElement(goc, "InstanceID", val="0")
            loa = sv.loa
            for ten, gia_tri in (("TransportState", UPNP_TT[loa.trang_thai]), ("AVTransportURI", loa.uri), ("CurrentTrackURI", loa.uri),
                                 ("CurrentTrackDuration", hms(loa.thoi_luong)), ("CurrentTrackMetaData", loa.didl)):
                ET.SubElement(phan, ten, val=gia_tri)
            sv.state_variable("LastChange").value = ET.tostring(goc, encoding="unicode")
