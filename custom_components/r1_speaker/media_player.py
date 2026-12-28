"""``media_player.r1_loa``: phát tiếng của HA ra loa R1 qua DLNA có sẵn của firmware, TỰ ĐIỀU KHIỂN (không cần ``dlna_dmr``).

Chủ máy 28/10/2026: «trên R1 custom không cần thêm DLNA hay AirPlay riêng». Lớp ``dmr.R1Dmr`` tự tìm renderer (SSDP unicast tới loa)
và nói UPnP AV bằng ``async_upnp_client`` sẵn có của Home Assistant; thực thể này tự giữ trạng thái, tiến độ, thời lượng và lý do idle.

Hợp đồng ``play_media`` (``tts.speak`` cũng đi đường này):
 - DLNA của loa đang tắt → gửi ``Set_DLNA_Open``, rồi chờ renderer lên tối đa ``DLNA_READY_TIMEOUT`` giây; hết giờ → ``HomeAssistantError``.
 - ``media-source://`` được giải ra URL, URL tương đối được đổi thành địa chỉ HA tới được từ loa.
 - Báo tin (TTS / ``announce``): tạm dừng nhạc, phát tin, rồi nền theo dõi tin xong và khôi phục nhạc (``giu_nhac``).
Trạng thái chỉ được hỏi lại có chu kỳ KHI ĐANG PHÁT (2,9 giây; 1 giây khi đang báo tin) và sau mỗi lệnh; idle/tạm dừng thì không hỏi nền.
``idle_reason`` (``finished`` / ``stopped`` / ``interrupted`` / ``error`` / ``dang_giu``) khai khi idle để tích hợp phát nhạc phân biệt Stop với hết bài.
Âm lượng dùng đường APK có sẵn (``number``).

Đường phát thứ hai, AirPlay (chủ máy 29/10/2026: «song song bù trừ nhau», «tích hợp riêng, không phụ thuộc bên khác»): tuỳ chọn ``duong_phat``
chọn ``dlna`` (mặc định, như trước) / ``dlna_truoc`` / ``airplay_truoc`` / ``airplay``. Hai đường BÙ TRỪ nhau: đường đầu hỏng thì thử đường kia, và
đường bị bỏ luôn được DỪNG trước để loa không bao giờ phát hai nơi. «Hỏng» chỉ tính theo tín hiệu chắc chắn: DLNA = lệnh SOAP bị từ chối hoặc
renderer báo ``ERROR_OCCURRED``; AirPlay = chưa có gói tiếng đầu sau ``AIRPLAY_BAT_DAU_TOI_DA`` giây hoặc bộ gửi báo lỗi. Một luồng chỉ chậm KHÔNG
bị coi là hỏng. Khi AirPlay đang phát, mọi kết quả hỏi DLNA bị bỏ qua tại MỘT cổng (``_doc``) nên không ghi đè trạng thái. AirPlay do ``airplay.py``
gửi thẳng (RAOP/PCM), giải mã bằng ffmpeg của máy chạy HA; thời lượng đo NGẦM sau khi nhạc đã phát (chưa biết / đài trực tiếp: trống); tua = đổi nguồn ngay trong phiên.
"""

from __future__ import annotations

import asyncio
import base64
import contextvars
import functools
import json
import logging
import re
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime
from html import unescape
from typing import Any, NamedTuple
from urllib.parse import unquote

from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.components import media_source
from homeassistant.components.media_player.browse_media import async_process_play_media_url
from homeassistant.helpers.network import NoURLAvailableError, get_url, is_hass_url
import yarl
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import voluptuous as vol
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import const
from .const import AIRPLAY_BAT_DAU_TOI_DA, DLNA_READY_TIMEOUT, DOMAIN
from .cast_youtube import CastYouTube
from .giu_nhac import CHO_DOC_LAI_S, DUNG_SAI_TUA_S, SO_LAN_TUA
from .nguon_ngoai import NguonNgoai
from .settings import cast_youtube as cast_youtube_bat, am_luong_media, am_luong_tin, airplay_port, ha_url, duong_phat, tts_song_song_airplay, ha_nhac_xuong, ha_nhac_nac
from .dmr import CHO_TRUOC_KHI_CHUA, R1Dmr, R1DmrError, TrangThaiDmr, UocViTri
from .coordinator import R1ConfigEntry, R1Coordinator
from .client import R1Error
from .airplay import LoiAirPlay, LoiDutRtsp, LoiKhongNoi, NguonChung, NguonSan, PhienAirPlay, TinChen, do_thoi_luong, tao_nguon
from .entity import R1Entity
from .music import CONTROL_COMMANDS, PLAYLIST_COMMANDS, SEARCH_SOURCES, R1Music

_LOGGER = logging.getLogger(__name__)

#: Tên thực thể theo mẫu camera (``media_player.<camera>_loa``). Tên thiết bị "Phicomm R1"
#: sẽ cho ``media_player.phicomm_r1_loa``, nên đặt sẵn tên gợi ý khi đăng ký lần đầu.
SUGGESTED_OBJECT_ID = "r1_loa"
#: Hỏi lại trạng thái renderer khi đang phát nhạc / khi đang báo tin (giây).
# KHÔNG đặt chu kỳ là số nguyên giây: RelTime báo nguyên giây, hỏi đúng bội số nguyên thì luôn ở cùng một pha và ``UocViTri`` không co lại
# được (sai kẹt ~0,3 giây); chu kỳ lẻ làm pha đổi dần nên ước chính xác dần.
CHAM_NHAC = 2.9
CHAM_TIN = 1.0
#: Loa im giữa bài (còn hơn ``CON_LAI_NGHI`` giây) hoặc đứt AirPlay: chờ ngần này giây rồi đọc lại, xem có phải app khác vừa phát thẳng vào loa.
CHO_APP_KHAC = 1.0
CON_LAI_NGHI = 10.0
#: AirPlay đứt / hết bài: hỏi renderer DLNA tối đa ngần này giây.
HOI_DLNA_TOI_DA = 4.0
#: Phát qua AirPlay ổn định ngần này giây rồi mới đo thời lượng bài (nền), để việc đo không chen vào lúc loa đang khởi động luồng.
DO_DAI_SAU_S = 5.0
#: Tin trộn vào nhạc AirPlay: mỗi nấc ``ha_nhac_nac`` hạ nhạc ngần này dB (5 nấc mặc định = 15 dB). Hạ bằng hệ số PCM của riêng nhạc, không đụng
#: âm lượng loa (âm lượng loa sẽ làm nhỏ luôn cả tin vì tin và nhạc chung một luồng).
DB_MOI_NAC = 3.0
#: Stop: chờ renderer về idle tối đa ngần này giây mỗi lần; còn phát thì gửi lại (thêm tối đa ngần này lần).
STOP_CHO_XAC_NHAN = 1.5
STOP_GUI_LAI = 2
#: ``idle_reason`` khi renderer về idle trong lúc loa đang GIỮ nhạc cho tin báo / phiên đàm thoại (NV287). Xem ``_ap_dung``.
IDLE_DANG_GIU = "dang_giu"
#: Hỏi trạng thái renderer hỏng ngần này lần LIÊN TIẾP mới coi là loa mất/lỗi (một lần trễ thoáng qua của loa yếu không được báo «đã dừng»).
LOI_DOC_TOI_DA = 3
#: Renderer DLNA tạm dừng quá ngần này giây thì bấm Phát là mở lại luồng từ chỗ cũ: kết nối tải nhạc của loa có thể đã đứt từ lâu.
DUNG_LAU_S = 600.0
#: Loa đóng kết nối AirPlay lúc bắt tay: thử lại thêm ngần này lần, cách nhau ``CHO_BAT_TAY_LAI_S`` giây.
THU_LAI_BAT_TAY = 3
CHO_BAT_TAY_LAI_S = 0.5
#: Luồng có ký của TriTue YouTube (phần giữa là JSON ``{exp, source, target}`` mã base64) và các nguồn mà ``get_stream`` nhận.
TOKEN_LUONG = re.compile(r"/api/stream/([A-Za-z0-9_-]+)\.")
NGUON_XIN_LAI = ("youtube", "zing", "facebook")
#: Luồng còn hạn ít hơn ngần này giây thì xin luồng mới trước khi mở lại.
HAN_CON_LAI_S = 60.0
#: False: AI box đã gỡ → cổng nhạc 8082 không còn → không đăng ký dịch vụ nhạc.
MUSIC_SERVICES = False


#: Khoá trong ``hass.data[DOMAIN]``: các ``R1Player`` đang có mặt, theo entity_id.
HOA_LOA = "media_players"
SERVICE_PLAY_GROUP = "play_group"
#: Tích hợp TriTue YouTube (HACS): khi nó đang phát trên loa này, Bài kế / Bài trước = ``tritue_youtube_player.skip`` và Dừng =
#: ``tritue_youtube_player.stop_session`` cho phiên chứa loa.
YOUTUBE_DOMAIN = "tritue_youtube_player"
YOUTUBE_SKIP = "skip"
YOUTUBE_STOP = "stop_session"
YOUTUBE_GET_STREAM = "get_stream"
#: Đang trong lệnh ``stop_session`` do chính loa gọi: lệnh Stop nó gửi ngược về loa chỉ dừng renderer (không gọi lại → vòng lặp).
_DANG_DUNG_PHIEN: contextvars.ContextVar[bool] = contextvars.ContextVar("r1_dang_dung_phien_youtube", default=False)


def _tu_youtube() -> bool:
    """Lệnh đang chạy do chính TriTue YouTube gửi tới loa (nó đang dừng phiên / gỡ loa): chỉ dừng loa, không dừng phiên lần nữa.
    Lệnh dịch vụ ``blocking`` chạy chung chồng gọi với bên gọi nên dò khung của mô-đun ``tritue_youtube_player`` trên chồng."""
    f = sys._getframe(1)
    while f is not None:
        if YOUTUBE_DOMAIN in f.f_globals.get("__name__", "").split("."):
            return True
        f = f.f_back
    return False


@callback
def phien_youtube(hass: HomeAssistant, entity_id: str) -> tuple[str, str] | None:
    """``(entry_id, session_id)`` của phiên TriTue YouTube đang phát ra ``entity_id``, hoặc None. Đọc thuộc tính ``sessions`` /
    ``config_entry_id`` mà thực thể YouTube khai (như script mẫu của chủ máy), không import gì của tích hợp kia."""
    if not hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_SKIP):
        return None
    for st in hass.states.async_all("media_player"):
        entry_id = st.attributes.get("config_entry_id")
        phien = st.attributes.get("sessions")
        if not entry_id or not isinstance(phien, list):
            continue
        entry = hass.config_entries.async_get_entry(str(entry_id))
        if entry is None or entry.domain != YOUTUBE_DOMAIN:
            continue
        for s in phien:
            if isinstance(s, dict) and s.get("session_id") and entity_id in (s.get("output_entity_ids") or []):
                return str(entry_id), str(s["session_id"])
    return None


async def async_dung_phien_youtube(hass: HomeAssistant, yt: tuple[str, str]) -> None:
    """``stop_session`` cho phiên ``yt`` — MỘT lần dù nhiều loa của cùng phiên nhận Stop cùng lúc (action ``media_player.media_stop``
    nhắm nhiều loa: HA chạy song song ``async_media_stop`` từng loa; lệnh thứ hai cho phiên đã hết sẽ báo ``session_not_found``)."""
    dang = hass.data.setdefault(DOMAIN, {}).setdefault("dung_phien_youtube", {})
    tac = dang.get(yt)
    if tac is None:
        async def _dung() -> None:
            _DANG_DUNG_PHIEN.set(True)                # chỉ trong tác vụ này (bản sao ngữ cảnh): Stop phiên gửi về loa → chỉ dừng renderer
            try:
                await hass.services.async_call(YOUTUBE_DOMAIN, YOUTUBE_STOP, {"entry_id": yt[0], "session_id": yt[1]}, blocking=True)
            finally:
                dang.pop(yt, None)
        tac = dang[yt] = hass.async_create_task(_dung(), f"r1 dừng phiên youtube {yt[1]}")
    await asyncio.shield(tac)


def _dang_ky_phat_nhom(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_PLAY_GROUP):
        return

    async def _phat_nhom(call: ServiceCall) -> None:
        loa = hass.data.get(DOMAIN, {}).get(HOA_LOA, {})
        ids = list(dict.fromkeys(call.data["entity_id"]))
        thieu = [e for e in ids if e not in loa]
        if thieu:
            raise ServiceValidationError(f"Không phải loa R1 đang chạy: {', '.join(thieu)}")
        mid = call.data["media_content_id"]
        await loa[ids[0]].async_phat_nhom([loa[e] for e in ids], mid, call.data.get("title"))

    hass.services.async_register(DOMAIN, SERVICE_PLAY_GROUP, _phat_nhom, schema=vol.Schema({
        vol.Required("entity_id"): cv.entity_ids,
        vol.Required("media_content_id"): cv.string,
        vol.Optional("title"): cv.string,
    }))


async def async_setup_entry(hass: HomeAssistant, entry: R1ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    _dang_ky_phat_nhom(hass)
    coordinator = entry.runtime_data
    unique_id = f"{entry.entry_id}_speaker"
    registry = er.async_get(hass)
    if registry.async_get_entity_id("media_player", DOMAIN, unique_id) is None:
        registry.async_get_or_create("media_player", DOMAIN, unique_id,
                                     config_entry=entry,
                                     suggested_object_id=SUGGESTED_OBJECT_ID)
    async_add_entities([R1Player(coordinator)])
    # Dịch vụ nhạc (cổng 8082 của AI box) KHÔNG đăng ký: AI box đã gỡ khỏi loa nên cổng không
    # còn. Mã giữ nguyên (music.py + các phương thức async_music_*) để dùng lại nếu cổng quay
    # lại; bật bằng MUSIC_SERVICES = True.
    if MUSIC_SERVICES:
        _register_music_services(entity_platform.async_get_current_platform())


def _register_music_services(platform) -> None:
    platform.async_register_entity_service(
        "music_play", cv.make_entity_service_schema({
            vol.Required("source"): vol.In(["youtube", "zing"]),
            vol.Optional("video_id"): cv.string, vol.Optional("song_id"): cv.string,
            vol.Optional("song_name"): cv.string, vol.Optional("artist_name"): cv.string,
        }), "async_music_play")
    platform.async_register_entity_service(
        "music_search", cv.make_entity_service_schema({
            vol.Required("source"): vol.In(list(SEARCH_SOURCES)),
            vol.Required("query"): cv.string}),
        "async_music_search", supports_response=SupportsResponse.ONLY)
    platform.async_register_entity_service(
        "music_control", cv.make_entity_service_schema({
            vol.Required("command"): vol.In(list(CONTROL_COMMANDS)
                                            + ["seek"]),
            vol.Optional("position_ms"): vol.All(int, vol.Range(min=0))}),
        "async_music_control")
    platform.async_register_entity_service(
        "music_playlist", cv.make_entity_service_schema({
            vol.Required("command"): vol.In(list(PLAYLIST_COMMANDS)),
            vol.Optional("params"): dict}),
        "async_music_playlist", supports_response=SupportsResponse.OPTIONAL)


_STATES = {"playing": MediaPlayerState.PLAYING, "paused": MediaPlayerState.PAUSED,
           "buffering": MediaPlayerState.BUFFERING, "idle": MediaPlayerState.IDLE}


def is_announcement(media_id: str, kwargs: dict[str, Any]) -> bool:
    """Phát để BÁO TIN (TTS / thông báo), không phải nhạc: ``tts.speak`` và trả lời của Assist
    đều gọi ``play_media`` với ``announce`` hoặc nguồn ``media-source://tts``."""
    return bool(kwargs.get("announce")) or str(media_id).startswith("media-source://tts")


class ThongTinBai(NamedTuple):
    """Tên, ca sĩ, ảnh bìa của thứ đang phát (để hiện trên thẻ của loa)."""

    tieu_de: str | None = None
    ca_si: str | None = None
    anh: str | None = None

    @property
    def ten(self) -> str:
        return self.tieu_de or "Home Assistant"


def doc_bai(extra: Any) -> ThongTinBai:
    """Đọc ``extra`` của ``play_media`` (``title``, ``thumb``, ``metadata`` kiểu Google Cast). Thiếu hay sai kiểu thì trường đó là None."""
    extra = extra if isinstance(extra, dict) else {}
    meta = extra.get("metadata") if isinstance(extra.get("metadata"), dict) else {}
    anh = extra.get("thumb")
    if not anh and isinstance(ds := meta.get("images"), list) and ds and isinstance(ds[0], dict):
        anh = ds[0].get("url")
    anh = str(anh or "")
    return ThongTinBai(str(extra.get("title") or meta.get("title") or "") or None, str(meta.get("artist") or "") or None,
                       anh if anh.startswith(("http://", "https://")) else None)


@dataclass
class BaiTreo:
    """Bài người dùng đang TẠM DỪNG mà loa không còn mang (tin báo đã thay nó, phiên AirPlay chết, loa khởi động lại): đủ để mở lại đúng chỗ."""

    uri: str
    vi_tri: float
    dai: float | None
    bai: ThongTinBai
    luc: datetime                            # lúc chốt vị trí (để khai ``media_position_updated_at``)
    nguon: NguonNgoai | None = None          # bài của điện thoại (Cast)


def doc_token_luong(uri: str) -> tuple[float, str, str] | None:
    """``(hạn, source, target)`` của luồng TriTue YouTube; không phải luồng đó thì None."""
    if (m := TOKEN_LUONG.search(uri)) is None:
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(m[1] + "=" * (-len(m[1]) % 4)))
        return float(d["exp"]), str(d["source"]), str(d["target"])
    except (ValueError, TypeError, KeyError):
        return None


def cung_dia_chi(a: str, b: str) -> bool:
    """Renderer có thể trả địa chỉ còn mã hoá XML hoặc phần trăm khác cách ta gửi."""
    return unquote(unescape(a)) == unquote(unescape(b))


class R1Player(R1Entity, MediaPlayerEntity):
    """Loa R1: tự điều khiển renderer DLNA của loa (``dmr.R1Dmr``), giữ trạng thái/tiến độ/thời lượng/lý do idle. Báo tin (TTS)
    tạm dừng nhạc rồi phát lại sau (``giu_nhac``)."""

    _attr_translation_key = "speaker"
    _attr_supported_features = (MediaPlayerEntityFeature.PLAY_MEDIA
                                | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
                                | MediaPlayerEntityFeature.PAUSE
                                | MediaPlayerEntityFeature.PLAY
                                | MediaPlayerEntityFeature.STOP
                                | MediaPlayerEntityFeature.SEEK
                                | MediaPlayerEntityFeature.VOLUME_SET
                                | MediaPlayerEntityFeature.VOLUME_MUTE
                                | MediaPlayerEntityFeature.VOLUME_STEP
                                # Trang «Phương tiện» của HA chỉ liệt kê loa có BROWSE_MEDIA (hộp «Media sources»); thiếu nó thì không chọn được loa
                                # từ giao diện để phát VOV, thư viện nội bộ, TTS thử (chủ máy 28/10/2026), dù gọi bằng action vẫn phát được.
                                | MediaPlayerEntityFeature.BROWSE_MEDIA)

    def __init__(self, coordinator: R1Coordinator) -> None:
        super().__init__(coordinator, "speaker")
        self._tt = TrangThaiDmr(state="idle")
        self._tt_utc = None                  # lúc đọc trạng thái (để ngoại suy vị trí)
        self._uri: str | None = None         # media_id gốc đã phát (để giu_nhac đặt lại đúng bài)
        self._url_loa: str | None = None     # địa chỉ đã gửi cho renderer DLNA ở lệnh phát gần nhất
        self._loa_da_nhan = False            # renderer đã báo đúng địa chỉ đó: từ đây địa chỉ khác là của app khác
        self._bai = ThongTinBai()            # tên / ca sĩ / ảnh của thứ đang phát
        self._nho_bai: tuple[str, ThongTinBai] | None = None  # (media_id, thông tin) của NHẠC gần nhất: phát lại sau tin báo không kèm ``extra``
        self._ly_do: str | None = None       # idle_reason
        self._nhanh = False                  # đang báo tin: hỏi lại trạng thái dày hơn
        self._cham: asyncio.Task | None = None
        self._dang_dong_bo = False           # một lượt đọc theo chu kỳ coordinator đang chạy
        self._loi_doc = 0                    # số lần hỏi trạng thái hỏng LIÊN TIẾP
        self._muc_truoc_tat: int | None = None   # mức âm lượng trước khi tắt tiếng (để bật lại đúng mức)
        self._uoc = UocViTri()               # vị trí chính xác hơn 1 giây từ RelTime nguyên giây
        self._ghi_luc = 0.0                  # lúc (đồng hồ đơn điệu) ghi trạng thái gần nhất
        self._duong: str | None = None       # "dlna" | "airplay" | None: đường đang giữ trạng thái phát (cổng ở ``_doc``)
        self._ap: PhienAirPlay | None = None  # phiên AirPlay hiện tại (chưa chắc đã bắt đầu phát)
        self._ap_tac: asyncio.Task | None = None
        self._ap_goc = 0.0                   # giây của bài mà phiên AirPlay hiện tại bắt đầu (sau khi tua)
        self._ap_url: str | None = None      # địa chỉ đã giải ra, để tua = giải mã lại từ vị trí đó
        self._ap_dai: float | None = None    # thời lượng bài (giây) đang phát qua AirPlay; None = chưa biết / đài trực tiếp
        self._ap_do: asyncio.Task | None = None  # đang đo thời lượng trong nền
        self._ap_nhom: NguonChung | None = None  # nhóm đang phát cùng (để tua cả nhóm)
        self._ap_tua = 0                     # số thứ tự lệnh tua: lệnh mới hơn thay lệnh còn đang giải mã
        self._nguon_ngoai: list[NguonNgoai] = []  # Cast YouTube (tuỳ chọn ``cast_youtube``)
        self._treo: BaiTreo | None = None    # bài đang tạm dừng mà loa không còn mang; loa im thì thực thể vẫn khai «paused» với bài này
        self._la_tin = False                 # thứ phát gần nhất là tin báo, không phải nhạc
        self._dang_mo_lai = False            # đang mở lại ``_treo`` (bấm Phát liên tiếp thì chỉ mở một lần)
        self._dung_luc = 0.0                 # lúc (đồng hồ đơn điệu) renderer DLNA chuyển sang tạm dừng
        self._luot_phat = 0                  # số thứ tự lệnh phát: lệnh cũ không được thử đường dự phòng đè lệnh mới
        self._yt: tuple[str, str] | None = None  # (entry_id, session_id) phiên TriTue YouTube đang phát ra loa này: có thì hiện Bài kế/Bài trước

    @property
    def _dmr(self) -> R1Dmr:
        return self.coordinator.dmr

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Âm lượng là của APK (mức nhạc): đổi ở loa/ở số → cập nhật thanh trượt của thẻ YouTube.
        self.async_on_remove(self.coordinator.mic_server.add_state_listener(self.async_write_ha_state))
        # Bên giữ nhạc cần trạng thái MỚI trước khi chụp (nhạc có thể do thiết bị khác bật, ta không hỏi nền lúc idle).
        self.coordinator.lam_moi_loa = functools.partial(self.async_lam_moi, chi_khi_da_noi=True)
        self.async_on_remove(self._huy_cham)
        self.async_on_remove(self._huy_airplay)
        loa = self.hass.data.setdefault(DOMAIN, {}).setdefault(HOA_LOA, {})        # để dịch vụ ``play_group`` tìm thực thể theo entity_id
        loa[self.entity_id] = self
        self.async_on_remove(lambda: loa.pop(self.entity_id, None))
        # Phiên YouTube bắt đầu/kết thúc/đổi loa → bật/tắt nút Bài kế/Bài trước ngay (không chờ lượt hỏi renderer).
        self.async_on_remove(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._cap_nhat_youtube, event_filter=self._loc_youtube))
        self._yt = phien_youtube(self.hass, self.entity_id)
        if cast_youtube_bat(self.coordinator.config_entry):
            nguon = CastYouTube(self)
            self._nguon_ngoai.append(nguon)
            await nguon.async_bat()

    async def async_will_remove_from_hass(self) -> None:
        nguon, self._nguon_ngoai = self._nguon_ngoai, []
        for n in nguon:
            await n.async_tat()
        await super().async_will_remove_from_hass()

    # ── dùng bởi nguồn từ điện thoại (``nguon_ngoai.py``) ───────────────────────

    @property
    def _nguon_giu_loa(self) -> NguonNgoai | None:
        """Điện thoại nào đang phát ra loa này (Cast YouTube), không có thì None."""
        return next((n for n in self._nguon_ngoai if n.giu_loa), None)

    @property
    def uri_dang_mang(self) -> str | None:
        """URI của lệnh phát gần nhất (nhạc hoặc tin báo)."""
        return self._uri

    @property
    def trang_thai_loa(self) -> str:
        return self._tt.state

    @property
    def dang_giu_nhac(self) -> bool:
        return self._dang_giu_nhac()

    @property
    def vi_tri_nghe(self) -> float | None:
        """Giây đang nghe tại LÚC HỎI. AirPlay chỉ ghi vị trí khi đổi trạng thái nên phải đọc thẳng từ phiên."""
        if self._treo_im is not None:
            return self._treo.vi_tri
        if self._duong == "airplay":
            return self._ap_goc + self._ap.vi_tri if self._ap is not None else None
        if self._tt.state == "idle" or self._tt.position is None:
            return None
        troi = (dt_util.utcnow() - self._tt_utc).total_seconds() if self._tt.state == "playing" and self._tt_utc else 0.0
        return self._tt.position + max(0.0, troi)

    # ── bài đang tạm dừng ─────────────────────────────────────────────────────

    @property
    def _treo_im(self) -> BaiTreo | None:
        """Bài đang tạm dừng cần khai thay cho «idle»: chỉ khi loa đang im (tin báo đang đọc thì khai đúng tin)."""
        return self._treo if self._tt.state == "idle" else None

    @callback
    def _ghi_treo(self) -> bool:
        """Nhạc đang tạm dừng sắp (hoặc vừa) mất khỏi loa mà không do người dùng: chốt bài và vị trí. True = đang có bài được giữ.
        ``giu_nhac`` đang tạm giữ nhạc thì chính nó sẽ phát lại, không chốt ở đây."""
        if self._treo is not None:
            return True
        if self._tt.state != "paused" or self._la_tin or not self._uri or self._dang_giu_nhac():
            return False
        self._treo = BaiTreo(self._uri, self.vi_tri_nghe or 0.0, self._tt.duration, self._bai, dt_util.utcnow(), self._nguon_giu_loa)
        return True

    @callback
    def bo_bai_treo(self, nguon: NguonNgoai) -> None:
        """Điện thoại bấm Dừng bài của nó: không còn gì để phát tiếp."""
        if self._treo is not None and self._treo.nguon is nguon:
            self._treo = None
            self.async_write_ha_state()

    async def _luong_moi(self, uri: str, *, ep: bool = False) -> str | None:
        """Địa chỉ dùng được để mở lại ``uri``. Luồng TriTue YouTube chỉ sống một giờ: sắp hết hạn (hoặc ``ep``: vừa mở hỏng) thì xin luồng mới.
        Trả None khi ``ep`` mà không có gì để xin."""
        tk = doc_token_luong(uri)
        if (tk is None or tk[1] not in NGUON_XIN_LAI or not self.hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM)
                or (not ep and tk[0] - time.time() > HAN_CON_LAI_S)):
            return None if ep else uri
        try:
            kq = await self.hass.services.async_call(YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM, {
                **({"entry_id": self._yt[0]} if self._yt else {}), "source": tk[1], "target": tk[2]}, blocking=True, return_response=True)
        except (HomeAssistantError, vol.Invalid) as exc:
            _LOGGER.warning("%s: không xin được luồng mới cho bài đang tạm dừng (%s)", self.entity_id, exc)
            return None if ep else uri
        return str((kq or {}).get("stream_url") or "") or (None if ep else uri)

    async def _phat_lai_treo(self) -> None:
        """Bấm Phát khi loa không còn mang bài đang tạm dừng: mở lại đúng bài, đúng giây. Hỏng thì vẫn là «tạm dừng» để bấm lại được."""
        treo = self._treo
        if treo is None or self._dang_mo_lai:
            return
        if (n := treo.nguon) is not None:
            await n.tua(treo.vi_tri)                        # loa không mang bài của nó nên chỉ đặt chỗ bắt đầu
            await n.phat()
            return
        extra = {"title": treo.bai.tieu_de, "thumb": treo.bai.anh, "metadata": {"artist": treo.bai.ca_si}}
        self._dang_mo_lai = True
        luot = self._luot_phat + 1                          # số của lệnh phát ngay dưới đây
        try:
            try:
                await self._phat("music", await self._luong_moi(treo.uri), extra=extra, bat_dau=treo.vi_tri, mo_lai=True)
            except HomeAssistantError as exc:
                if self._treo is not treo or luot != self._luot_phat or (moi := await self._luong_moi(treo.uri, ep=True)) is None:
                    raise
                _LOGGER.info("%s: mở lại bài đang tạm dừng hỏng (%s), thử bằng luồng mới", self.entity_id, exc)
                await self._phat("music", moi, extra=extra, bat_dau=treo.vi_tri, mo_lai=True)
        except HomeAssistantError:
            if self._treo is treo:
                self._ghi_idle()                            # loa im + còn ``_treo`` = khai «paused»
            raise
        finally:
            self._dang_mo_lai = False

    async def async_phat_tu_dien_thoai(self, url: str, extra: dict[str, Any], bat_dau: float) -> None:
        await self._phat("music", url, extra=extra, bat_dau=bat_dau)

    @callback
    def _loc_youtube(self, data) -> bool:
        if data["entity_id"] == self.entity_id or not data["entity_id"].startswith("media_player."):
            return False
        return any(st is not None and "sessions" in st.attributes for st in (data["old_state"], data["new_state"]))

    @callback
    def _cap_nhat_youtube(self, _event=None) -> None:
        moi = phien_youtube(self.hass, self.entity_id)
        if moi != self._yt:
            self._yt = moi
            self.async_write_ha_state()

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        f = self._attr_supported_features
        if self._yt is not None or ((n := self._nguon_giu_loa) is not None and n.CHUYEN_BAI):
            f |= MediaPlayerEntityFeature.NEXT_TRACK | MediaPlayerEntityFeature.PREVIOUS_TRACK
        return f

    async def async_chuyen_bai(self, buoc: int) -> None:
        """Bài kế (``buoc`` = 1) / bài trước (-1) của phiên TriTue YouTube đang phát trên loa này."""
        if (n := self._nguon_giu_loa) is not None and n.CHUYEN_BAI:
            await n.async_chuyen_bai(buoc)
            return
        yt = phien_youtube(self.hass, self.entity_id)
        if yt is None:
            raise ServiceValidationError(f"{self.entity_id}: không có phiên TriTue YouTube nào đang phát trên loa này để chuyển bài")
        await self.hass.services.async_call(YOUTUBE_DOMAIN, YOUTUBE_SKIP, {
            "entry_id": yt[0], "session_id": yt[1], "step": -1 if buoc < 0 else 1}, blocking=True)

    async def async_media_next_track(self) -> None:
        await self.async_chuyen_bai(1)

    async def async_media_previous_track(self) -> None:
        await self.async_chuyen_bai(-1)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Mỗi chu kỳ coordinator (10 giây) mà DLNA của loa đang bật và ta không có vòng hỏi nào: đọc lại trạng thái renderer, để
        thẻ thấy cả nhạc do thiết bị khác bật (điện thoại, DLNA controller). Không thêm bộ hẹn giờ mới."""
        super()._handle_coordinator_update()
        data = self.coordinator.data
        if (data is not None and data.dlna_open and not self._dang_dong_bo
                and (self._cham is None or self._cham.done())):
            self._dang_dong_bo = True
            self.coordinator.config_entry.async_create_background_task(
                self.hass, self._dong_bo_nen(), f"{self.entity_id} dmr sync")

    async def _dong_bo_nen(self) -> None:
        try:
            await self.async_lam_moi()
        finally:
            self._dang_dong_bo = False

    @callback
    def _huy_airplay(self) -> None:
        if self._ap_tac is not None and not self._ap_tac.done():
            self._ap_tac.cancel()

    @callback
    def _huy_cham(self) -> None:
        self.coordinator.lam_moi_loa = None
        if self._cham is not None and not self._cham.done():
            self._cham.cancel()

    # Âm lượng nhạc qua APK (cùng đường với ``number.r1_am_luong``): thẻ YouTube chỉnh âm lượng loa bằng ``volume_set``.
    @property
    def volume_level(self) -> float | None:
        am = self.coordinator.mic_server.am_luong
        return round(am[0] / am[1], 4) if am else None

    @property
    def volume_step(self) -> float:
        am = self.coordinator.mic_server.am_luong
        return 1 / am[1] if am else 1 / const.VOL_MAX

    @property
    def is_volume_muted(self) -> bool | None:
        """Tắt tiếng LOA (âm lượng nhạc = 0), khác «Tắt mic»: đúng khi ta đã tắt tiếng hoặc loa/người dùng đưa âm lượng về 0."""
        am = self.coordinator.mic_server.am_luong
        if am is None:
            return None
        return am[0] == 0

    async def async_mute_volume(self, mute: bool) -> None:
        """Tắt/bật tiếng loa bằng đúng đường âm lượng APK đã kiểm (``gui_am_luong``): tắt = nhớ mức hiện tại rồi đặt 0; bật = trả về mức đã nhớ
        (chưa nhớ thì lấy nửa thang) — không dùng lệnh mute riêng của DLNA (chưa kiểm trên loa thật)."""
        am = self.coordinator.mic_server.am_luong
        toi_da = am[1] if am else const.VOL_MAX
        if mute:
            if am is not None and am[0] > 0:
                self._muc_truoc_tat = am[0]
            muc = 0
        else:
            muc = self._muc_truoc_tat or max(1, round(toi_da * 0.5))
            if am is not None and am[0] > 0:
                muc = am[0]                                   # đã có tiếng (người dùng tự chỉnh lên): giữ nguyên
        try:
            await self.coordinator.mic_server.gui_am_luong(muc)
        except (ConnectionError, OSError, TimeoutError, ValueError) as exc:
            raise HomeAssistantError("Loa chưa nối về HA (APK mic): chưa tắt/bật tiếng được") from exc
        if not mute:
            self._muc_truoc_tat = None

    async def async_set_volume_level(self, volume: float) -> None:
        am = self.coordinator.mic_server.am_luong
        toi_da = am[1] if am else const.VOL_MAX
        muc = min(max(round(volume * toi_da), 0), toi_da)
        try:
            await self.coordinator.mic_server.gui_am_luong(muc)
        except (ConnectionError, OSError, TimeoutError, ValueError) as exc:
            raise HomeAssistantError("Loa chưa nối về HA (APK mic): chưa đổi được âm lượng") from exc

    # ── trạng thái ─────────────────────────────────────────────────────────────

    @property
    def state(self) -> MediaPlayerState:
        if self._treo_im is not None:
            return MediaPlayerState.PAUSED
        # Đang GIỮ nhạc (tin báo / phiên đàm thoại) và renderer về idle: idle này là của tin, nhạc sẽ phát lại. Báo ``paused`` chứ KHÔNG báo ``idle``:
        # bộ phát nhạc nào không đọc ``idle_reason`` (Music Assistant, nhóm loa, danh sách phát tự viết…) thấy playing→idle là «hết bài» rồi nhảy bài
        # kế hoặc kết thúc (lỗi chủ máy/người dùng báo 10/11/2026: «phát TTS xong nhạc không phát tiếp mà next bài/end bài»). ``idle_reason`` vẫn
        # là ``dang_giu`` nên bộ điều khiển đã vá chạy như cũ.
        if self._tt.state == "idle" and self._ly_do == IDLE_DANG_GIU:
            return MediaPlayerState.PAUSED
        return _STATES.get(self._tt.state, MediaPlayerState.IDLE)

    @property
    def media_title(self) -> str | None:
        if (treo := self._treo_im) is not None:
            return treo.bai.ten
        return self._bai.ten if self._tt.state != "idle" and self._uri else None

    @property
    def media_artist(self) -> str | None:
        if (treo := self._treo_im) is not None:
            return treo.bai.ca_si
        return self._bai.ca_si if self._tt.state != "idle" else None

    @property
    def media_image_url(self) -> str | None:
        if (treo := self._treo_im) is not None:
            return treo.bai.anh
        return self._bai.anh if self._tt.state != "idle" else None

    @property
    def media_content_id(self) -> str | None:
        if (treo := self._treo_im) is not None:
            return treo.uri
        return (self._uri or self._tt.uri) if self._tt.state != "idle" else None

    @property
    def media_position(self) -> float | None:
        if (treo := self._treo_im) is not None:
            return round(treo.vi_tri, 1)
        return None if self._tt.position is None else round(self._tt.position, 1)

    @property
    def media_position_updated_at(self):
        if (treo := self._treo_im) is not None:
            return treo.luc
        return self._tt_utc if self._tt.position is not None else None

    @property
    def media_duration(self) -> int | None:
        if (treo := self._treo_im) is not None:
            return int(treo.dai) if treo.dai else None
        return None if not self._tt.duration else int(self._tt.duration)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """``idle_reason``: vì sao loa đang idle (``finished`` hết bài / ``stopped`` người dùng dừng / ``interrupted`` bị bài mới
        thay / ``error`` lỗi phát / ``dang_giu`` idle của tin báo trong lúc loa giữ nhạc, nhạc sẽ phát lại). Chỉ có khi idle; tích hợp phát nhạc (YouTube) đọc nó thay vì đoán bằng thời lượng bài."""
        a: dict[str, Any] = {}
        if (treo := self._treo_im) is not None:
            return {"nguon_ngoai": treo.nguon.nguon} if treo.nguon is not None else None
        if self._duong and self._tt.state != "idle":
            a["duong_phat"] = self._duong                       # dlna | airplay: đường đang thực sự ra tiếng
        if self._tt.state != "idle" and (n := self._nguon_giu_loa) is not None:
            a["nguon_ngoai"] = n.nguon                           # youtube_cast: nhạc từ điện thoại, không phải của Home Assistant
        if self._tt.state == "idle" and self._ly_do:
            a["idle_reason"] = self._ly_do
        return a or None

    @property
    def available(self) -> bool:
        # Khác các thực thể khác: DLNA tắt (dlna_open False/None) vẫn phát được vì ta bật nó.
        return CoordinatorEntity.available.fget(self)

    def _dang_giu_nhac(self) -> bool:
        """NV287: loa đang tạm dừng nhạc và SẼ phát lại nó (phiên đàm thoại / tin báo) không? Dùng để phân biệt «hết bài» thật với
        «bị tin chen ngang»: lúc đó renderer về idle là do tin, không phải bài đã hết. Lượt giữ không chụp được gì (không có nhạc) hoặc
        chỉ hạ nhỏ nhạc (nhạc vẫn phát) thì KHÔNG tính — bài hết trong lúc ấy là hết thật."""
        try:
            return bool(self.coordinator.talk.music.se_phat_lai)
        except (AttributeError, TypeError):
            return False

    @callback
    def _mat_loa(self) -> None:
        """App khác vừa phát thẳng vào loa: thứ đang phát không còn là của Home Assistant. Nhạc cast chốt vị trí rồi thành tạm dừng."""
        for n in self._nguon_ngoai:
            n.sap_doi()
        _LOGGER.info("%s: app khác vừa phát thẳng vào loa, nhường loa", self.entity_id)
        self._uri, self._url_loa, self._loa_da_nhan, self._bai = None, None, False, ThongTinBai()
        self._treo, self._la_tin = None, False

    @callback
    def _xet_app_khac(self, tt: TrangThaiDmr) -> None:
        """Chỉ kết luận khi renderer ĐÃ báo đúng địa chỉ của ta rồi mới đổi: ngay sau lệnh phát nó có thể còn báo bài cũ, và có loa viết lại địa chỉ."""
        if self._duong != "dlna" or tt.state == "idle" or not tt.uri or self._url_loa is None:
            return
        if cung_dia_chi(tt.uri, self._url_loa):
            self._loa_da_nhan = True
        elif self._loa_da_nhan:
            self._mat_loa()

    def _im_giua_bai(self, tt: TrangThaiDmr) -> bool:
        """Renderer im khi bài của ta còn dài mà không do lệnh của ta: có thể app khác vừa gửi Stop, sắp phát bài của nó."""
        if tt.state != "idle" or tt.loi or not self._loa_da_nhan or self._ly_do is not None or self._nhanh:
            return False
        vt = self.vi_tri_nghe
        return self._tt.state in ("playing", "buffering") and vt is not None and bool(self._tt.duration) and vt < self._tt.duration - CON_LAI_NGHI

    @callback
    def _ap_dung(self, tt: TrangThaiDmr) -> None:
        self._xet_app_khac(tt)
        cu = self._tt
        if self._treo is not None and tt.state in ("playing", "buffering") and not self._la_tin and not self._dang_mo_lai:
            # Loa tự có tiếng khi ta không ra lệnh nào: app khác phát bài của nó, hoặc bấm phát tiếp ngay trên bài cũ.
            if tt.uri and not cung_dia_chi(tt.uri, self._treo.uri):
                self._mat_loa()
            self._treo = None
        if tt.state == "idle" and cu.state == "paused" and self._ly_do is None:
            self._ghi_treo()                                  # loa khởi động lại / tự nhả bài trong lúc tạm dừng
        elif tt.state == "paused" and cu.state != "paused":
            self._dung_luc = time.monotonic()
        if tt.state == "idle":
            if self._dang_giu_nhac() and self._ly_do != "stopped":
                # NV287: đang GIỮ nhạc (tin báo / phiên đàm thoại) mà renderer về idle: idle này là của tin báo, không phải của bài.
                # Khai «dang_giu», KHÔNG khai «finished» (bộ điều khiển danh sách phát đọc finished là sang bài kế — đúng triệu
                # chứng NV287; trước đây _ly_do bị xoá ở nhánh playing bên dưới nên tin dứt lại thành finished) và cũng KHÔNG khai
                # «interrupted» (tritue_youtube_player coi interrupted là bị bài khác đè và GỠ LOA khỏi phiên). Giá trị lạ với bộ
                # điều khiển chưa vá thì nó rơi về đoán bằng thời lượng bài, vị trí đã đóng băng lúc tạm dừng → không nhảy bài.
                # Người dùng bấm Stop («stopped») vẫn được giữ nguyên.
                self._ly_do = IDLE_DANG_GIU
            elif self._ly_do is None and cu.state in ("playing", "buffering"):
                self._ly_do = "error" if tt.loi else "finished"        # renderer tự dừng: không do lệnh của ta
        else:
            self._ly_do = None
        now_m = time.monotonic()
        now_u = dt_util.utcnow()
        # Vị trí: RelTime chỉ có số NGUYÊN giây (cắt xuống) → ước chính xác hơn bằng giao các ràng buộc (UocViTri). Chỉ khi đang phát;
        # tạm dừng/dừng/đổi trạng thái thì ước bắt đầu lại (đồng hồ không còn chạy cùng nhịp với vị trí).
        if tt.state == "playing" and tt.position is not None and cu.state == "playing" and cu.uri == tt.uri:
            uoc = self._uoc.them(tt.position, now_m)
        else:
            self._uoc.reset()
            uoc = self._uoc.them(tt.position, now_m) if tt.state == "playing" and tt.position is not None else None
        if uoc is not None:
            tt = replace(tt, position=uoc)
        du_kien = None
        if cu.position is not None and cu.state == "playing" and self._tt_utc is not None:
            du_kien = cu.position + (now_u - self._tt_utc).total_seconds()
        # Ghi lại khi vị trí đã lệch khỏi lời khai cũ (ngoại suy) quá 0,3 giây, hoặc đã 15 giây chưa làm mới: để người đọc
        # (youtube đồng bộ nhiều loa) luôn có cặp (vị trí, thời điểm) mới — trước đây chỉ ghi khi nhảy 2,5 giây nên cặp cũ dần sai.
        nhay = tt.position is not None and (du_kien is None or abs(tt.position - du_kien) > 0.3
                                            or now_m - self._ghi_luc >= 15.0)
        thay = (tt.state, tt.uri, tt.duration) != (cu.state, cu.uri, cu.duration)
        if thay or nhay:
            self._tt, self._tt_utc, self._ghi_luc = tt, now_u, now_m
        else:
            self._tt = replace(tt, position=cu.position)             # giữ cặp (vị trí, thời điểm) đã khai: không ghi
        if tt.state not in ("playing", "buffering") and self._cham is not None and self._cham is not asyncio.current_task():
            # Không còn phát: vòng hỏi lại thôi ngay, không thức thêm lượt. Bỏ tham chiếu NGAY: tác vụ đã huỷ chưa «xong» cho tới
            # vòng lặp kế, nên giữ lại thì ``_bat_dau_cham`` tưởng nó còn sống và không bật vòng mới khi nhạc phát lại.
            cham, self._cham = self._cham, None
            cham.cancel()
        if thay or nhay:
            self.async_write_ha_state()

    async def _doc(self) -> TrangThaiDmr | None:
        """Hỏi trạng thái renderer; không trả lời được thì coi như dừng vì lỗi (ghi một dòng nhật ký).

        CỔNG DUY NHẤT giữa hai đường: AirPlay đang phát thì không hỏi DLNA (kết quả của nó là của lần phát CŨ, ghi vào sẽ đè trạng thái thật);
        ``async_lam_moi``, ``_cham_vong``, ``_cho_trang_thai`` đều đi qua đây nên không chỗ nào phải tự kiểm."""
        if self._duong == "airplay":
            return None
        try:
            tt = await self._dmr.async_doc()
            if self._im_giua_bai(tt):
                await asyncio.sleep(CHO_APP_KHAC)
                tt = await self._dmr.async_doc()
        except R1DmrError as exc:
            self._loi_doc += 1
            if self._tt.state != "idle" and self._loi_doc >= LOI_DOC_TOI_DA:
                _LOGGER.warning("%s: %s (hỏng %d lần liên tiếp)", self.entity_id, exc, self._loi_doc)
                self._ghi_treo()
                self._ly_do = "error"
                self._ap_dung(TrangThaiDmr(state="idle", loi=True))
            elif self._tt.state != "idle":
                _LOGGER.debug("%s: hỏi trạng thái hỏng lần %d/%d: %s", self.entity_id, self._loi_doc, LOI_DOC_TOI_DA, exc)
            return None
        self._loi_doc = 0
        if self._duong == "airplay":                        # đổi sang AirPlay trong lúc chờ renderer trả lời
            return None
        self._ap_dung(tt)
        return tt

    async def async_lam_moi(self, *, chi_khi_da_noi: bool = False) -> None:
        """Đọc trạng thái ngay; đang phát thì bật vòng hỏi lại có chu kỳ. DLNA của loa đang tắt thì không có renderer để hỏi.
        ``chi_khi_da_noi``: bên giữ nhạc gọi mỗi lần mở phiên đàm thoại — chưa nối renderer thì bỏ qua (đừng chờ SSDP làm chậm
        việc mở phiên; vòng đọc theo chu kỳ coordinator sẽ nối trong nền)."""
        data = self.coordinator.data
        if data is None or not data.dlna_open or (chi_khi_da_noi and not self._dmr.da_noi):
            return
        tt = await self._doc()
        if tt is not None and tt.state in ("playing", "buffering"):
            self._bat_dau_cham()

    def _bat_dau_cham(self) -> None:
        if self._cham is None or self._cham.done():
            self._cham = self.coordinator.config_entry.async_create_background_task(
                self.hass, self._cham_vong(), f"{self.entity_id} dmr poll")

    async def _cham_vong(self) -> None:
        """Chỉ chạy khi đang phát; idle/tạm dừng/lỗi thì dừng (không hỏi nền)."""
        while True:
            await asyncio.sleep(CHAM_TIN if self._nhanh else CHAM_NHAC)
            tt = await self._doc()
            if tt is None and self._loi_doc and self._tt.state in ("playing", "buffering"):
                continue                                    # lỗi thoáng qua: hỏi lại ở chu kỳ sau, chưa kết luận loa dừng
            if tt is None or tt.state not in ("playing", "buffering"):
                return

    async def _cho_trang_thai(self, mong_doi: set[str], toi_da: float = 3.0) -> None:
        """Sau một lệnh, đọc lại cho tới khi renderer đổi sang trạng thái mong đợi (loa trả lời trễ vài trăm mili giây)."""
        han = time.monotonic() + toi_da
        while True:
            tt = await self._doc()
            if tt is None or tt.state in mong_doi or time.monotonic() >= han:
                break
            await asyncio.sleep(0.25)
        if self._tt.state in ("playing", "buffering"):
            self._bat_dau_cham()

    # ── lệnh ───────────────────────────────────────────────────────────────────

    async def _lenh(self, viec, mong_doi: set[str], toi_da: float = 3.0) -> None:
        try:
            await viec()
        except R1DmrError as exc:
            raise HomeAssistantError(str(exc)) from exc
        await self._cho_trang_thai(mong_doi, toi_da)

    @property
    def _la_airplay(self) -> bool:
        """AirPlay đang giữ loa: đã phát (``_duong``) hoặc phiên đang khởi động (``_ap``, chưa có gói tiếng đầu). Lệnh Dừng bấm đúng lúc khởi động
        mà chỉ nhìn ``_duong`` sẽ đi sang DLNA (không có gì để dừng ở đó) và bỏ sót phiên AirPlay."""
        return self._duong == "airplay" or self._ap is not None

    async def _ap_lenh(self, ten: str) -> None:
        ap = self._ap
        if ap is None:
            return
        try:
            await getattr(ap, ten)()
        except (LoiAirPlay, OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            raise HomeAssistantError(f"AirPlay: {exc}") from exc

    async def async_media_pause(self) -> None:
        if self._treo is not None:                          # nhạc đã tạm dừng sẵn: nhiều nhất chỉ có tin báo để cắt
            if self._la_tin and self._tt.state != "idle":
                if self._la_airplay:
                    await self._dung_airplay()
                    self._ghi_idle()
                else:
                    await self._lenh(self._dmr.async_dung, {"idle"})
            return
        if self._la_airplay:
            await self._ap_lenh("tam_dung")
            return
        await self._lenh(self._dmr.async_tam_dung, {"paused", "idle"})

    async def async_media_play(self) -> None:
        if self._treo is not None:
            await self._phat_lai_treo()
            return
        if self._la_airplay:
            await self._ap_lenh("tiep")
            return
        if self._ghi_treo():                                # nhạc DLNA đang tạm dừng: phát tiếp tại chỗ, loa không làm được thì mở lại từ chỗ cũ
            tk = doc_token_luong(self._url_loa or self._treo.uri)
            if time.monotonic() - self._dung_luc <= DUNG_LAU_S and (tk is None or tk[0] > time.time()):
                try:
                    await self._lenh(self._dmr.async_tiep, {"playing", "buffering"})
                except HomeAssistantError as exc:
                    _LOGGER.info("%s: phát tiếp tại chỗ hỏng (%s), mở lại bài", self.entity_id, exc)
                if self._tt.state in ("playing", "buffering"):
                    self._treo = None
                    return
            await self._phat_lai_treo()
            return
        await self._lenh(self._dmr.async_tiep, {"playing", "buffering"})

    async def async_media_stop(self) -> None:
        """Dừng hẳn. Renderer có thể bỏ qua Stop khi đang nạp luồng (TRANSITIONING) nên một lệnh không đủ — người dùng phải bấm Stop 2–3
        lần (chủ máy 28/10/2026): kiểm loa đã idle chưa, chưa thì gửi lại (tối đa ``STOP_GUI_LAI`` lần thêm).

        Loa đang phát phiên TriTue YouTube: dừng cả PHIÊN (``stop_session``, như Bài kế/Bài trước) — chỉ dừng renderer thì bộ điều khiển
        YouTube coi là bị ngắt và phát tiếp/bài kế (chủ máy 25/12/2026). Phiên đó gửi Stop ngược về loa → nhánh dưới dừng renderer."""
        self._luot_phat += 1                                # lệnh phát đang mở dở (đang chờ thử lại) thì thôi
        if (treo_im := self._treo_im is not None):          # loa đang im, chỉ còn bài tạm dừng được nhớ: quên nó là xong
            self._ly_do = "stopped"
        self._treo = None
        if treo_im:
            self._ghi_idle()
        if not _DANG_DUNG_PHIEN.get() and self.hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_STOP) and not _tu_youtube():
            yt = phien_youtube(self.hass, self.entity_id)
            if yt is not None:
                try:
                    await async_dung_phien_youtube(self.hass, yt)
                except HomeAssistantError as err:      # phiên vừa hết / máy phát lỗi: vẫn phải dừng được loa
                    _LOGGER.warning("%s: dừng phiên TriTue YouTube %s lỗi (%s) — chỉ dừng loa", self.entity_id, yt[1], err)
                if self._tt.state == "idle":           # phiên đã gửi Stop về loa (nhánh dưới) — loa im rồi
                    return
        for n in self._nguon_ngoai:
            n.sap_doi()
        self._ly_do = "stopped"
        if self._la_airplay:
            await self._dung_airplay()
            self._ghi_idle()
            return
        if treo_im or (self._tt.state == "idle" and self._duong is None and not (self.coordinator.data and self.coordinator.data.dlna_open)):
            self.async_write_ha_state()                     # loa im và DLNA đang tắt: không có renderer nào để gửi Stop
            return
        for lan in range(STOP_GUI_LAI + 1):
            await self._lenh(self._dmr.async_dung, {"idle"}, toi_da=STOP_CHO_XAC_NHAN)
            if self._tt.state == "idle":
                return
            _LOGGER.warning("%s: renderer vẫn %s sau lệnh Stop (lần %d/%d) — gửi lại",
                            self.entity_id, self._tt.state, lan + 1, STOP_GUI_LAI + 1)

    async def async_media_seek(self, position: float) -> None:
        if self._treo is not None and not self._dang_mo_lai:
            self._treo.vi_tri = min(max(0.0, float(position)), max(0.0, self._treo.dai - 1.0) if self._treo.dai else float("inf"))
            self._treo.luc = dt_util.utcnow()
            self.async_write_ha_state()
            return
        if self._la_airplay:
            if self._ap_url is None:
                raise HomeAssistantError("AirPlay: không biết nguồn đang phát để tua")
            await self._tua_airplay(max(0.0, float(position)))
            return
        await self._lenh(lambda: self._dmr.async_tua(position), {"playing", "buffering", "paused"})

    async def async_browse_media(self, media_content_type: MediaType | str | None = None,
                                 media_content_id: str | None = None) -> BrowseMedia:
        """Duyệt nguồn phương tiện của HA (media source: thư viện nội bộ, đài, TTS...) và chỉ lọc ra âm thanh, như ``dlna_dmr``."""
        return await media_source.async_browse_media(
            self.hass, media_content_id, content_filter=lambda item: item.media_content_type.startswith("audio/"))

    async def async_play_media(self, media_type: MediaType | str, media_id: str,
                               **kwargs: Any) -> None:
        """Nhạc: phát thẳng qua renderer. Báo tin (TTS / announce): tạm dừng nhạc trước, phát tin, rồi NỀN theo dõi tin phát
        xong và khôi phục nhạc — lệnh này trả về ngay sau khi đã gửi tin đi, không chờ hết tin (``tts.speak`` khỏi bị treo).
        ``tts_song_song_airplay`` bật và nhạc đang ở AirPlay thì tin được TRỘN vào chính luồng nhạc (``_chen_tin``): nhạc không dừng. Nhạc ở
        DLNA thì loa tự tải nhạc nên không trộn được: đi đường tạm dừng / phát lại như khi tắt tuỳ chọn.
        Nhạc đang TẠM DỪNG: AirPlay đọc tin ngay trong phiên đang dừng (bật hay tắt tuỳ chọn đều vậy); đường khác thì tin thay bài và bài được nhớ
        lại (``_treo``). Cả hai cách đọc xong loa vẫn tạm dừng, không tự phát."""
        if not is_announcement(media_id, kwargs):
            await self._phat(media_type, media_id, **kwargs)
            return
        talk = self.coordinator.talk
        dang_dung = not self._la_tin and self._ap is not None and self._ap.trang_thai == "tam_dung"
        if (dang_dung or tts_song_song_airplay(self.coordinator.config_entry)) and await self._chen_tin(media_id, kwargs, dang_dung):
            return
        giu = await talk.music.hold()
        muc_cu = await self._dat_am_luong_tin(kwargs)
        try:
            self._nhanh = True
            await self._phat(media_type, media_id, **kwargs)
        except BaseException:
            self._nhanh = False
            await self._tra_am_luong_tin(muc_cu)
            if self._treo is not None and self._la_tin and self._tt.state != "idle":
                self._ghi_idle()                            # tin không phát được nhưng đã thay bài đang tạm dừng: vẫn khai «paused»
            await giu.release()
            raise
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self._theo_doi_tin(giu, muc_cu), f"{self.entity_id} announce")

    async def _dat_am_luong_tin(self, kwargs: dict[str, Any]) -> int | None:
        """Đặt âm lượng LOA cho tin báo / TTS. Trả mức CŨ để trả lại khi tin xong, hoặc ``None`` nếu không đổi gì. Thứ tự: ``extra.volume``
        (0.0–1.0, mỗi lần gọi) > tuỳ chọn «Âm lượng tin báo» (0–15; 0 = không đổi). Không đọc/đặt được thì để nguyên (tin vẫn phát)."""
        am = self.coordinator.mic_server.am_luong
        if am is None:
            return None
        extra = kwargs.get("extra") if isinstance(kwargs.get("extra"), dict) else {}
        muc = None
        try:
            if extra.get("volume") is not None:
                muc = min(max(round(float(extra["volume"]) * am[1]), 0), am[1])
            elif am_luong_tin(self.coordinator.config_entry) > 0:
                muc = min(am_luong_tin(self.coordinator.config_entry), am[1])
        except (TypeError, ValueError):
            _LOGGER.warning("%s: extra.volume không phải số 0–1, bỏ qua", self.entity_id)
        if muc is None or muc == am[0]:
            return None
        try:
            await self.coordinator.mic_server.gui_am_luong(muc)
        except (ConnectionError, OSError, TimeoutError, ValueError) as exc:
            _LOGGER.warning("%s: không đặt được âm lượng tin báo (%s)", self.entity_id, type(exc).__name__)
            return None
        return am[0]

    async def _tra_am_luong_tin(self, muc_cu: int | None) -> None:
        if muc_cu is None:
            return
        try:
            await self.coordinator.mic_server.gui_am_luong(muc_cu)
        except (ConnectionError, OSError, TimeoutError, ValueError) as exc:
            _LOGGER.warning("%s: không trả được âm lượng cũ %s sau tin báo (%s)", self.entity_id, muc_cu, type(exc).__name__)

    async def _theo_doi_tin(self, giu, muc_cu: int | None = None) -> None:
        """Chờ tin bắt đầu rồi kết thúc (theo trạng thái renderer), báo vệ tinh, nhả nhạc."""
        talk = self.coordinator.talk
        try:
            def dang_phat() -> bool:
                return self._tt.state in ("playing", "buffering")

            async with asyncio.timeout(const.ANNOUNCE_START_WAIT + const.ANNOUNCE_MAX):
                for _ in range(int(const.ANNOUNCE_START_WAIT / 0.05) + 1):
                    if dang_phat():
                        break
                    await asyncio.sleep(0.05)
                else:
                    return
                while dang_phat():
                    await asyncio.sleep(0.05)
        except TimeoutError:
            _LOGGER.warning("tin trên %s chưa xong sau %.0f giây — khôi phục nhạc",
                            self.entity_id, const.ANNOUNCE_MAX)
        finally:
            self._nhanh = False
            talk.announce_done()
            await self._tra_am_luong_tin(muc_cu)             # trả âm lượng TRƯỚC khi nhạc phát lại
            await giu.release()

    # ── Tin song song: trộn vào luồng nhạc AirPlay ──────────────────────────────
    # Trước đây tin đi đường NGƯỢC với nhạc (nhạc DLNA ⇒ tin AirPlay và ngược lại, NV287/NV303). Loa thật không làm được: ứng dụng phát của loa chỉ
    # cho một nguồn, tin vừa phát là nhạc bị dừng hẳn và không phát lại (người dùng báo 25/12/2026; xem ``airplay.TinChen``).

    async def _chen_tin(self, media_id: str, kwargs: dict[str, Any], dang_dung: bool) -> bool:
        """Trộn tin vào nhạc AirPlay đang phát, hoặc đọc tin trong phiên đang tạm dừng (``dang_dung``: khi đó áp âm lượng tin báo vì không có nhạc nào
        bị ảnh hưởng). False = không trộn được (nhạc không ở AirPlay, tin không giải mã được): bên gọi đi đường thường."""
        def ap_dang_phat() -> PhienAirPlay | None:
            return self._ap if self._ap is not None and not self._la_tin and self._ap.trang_thai == ("tam_dung" if dang_dung else "phat") else None

        if ap_dang_phat() is None:
            return False
        url = media_id
        if media_source.is_media_source_id(media_id):
            url = (await media_source.async_resolve_media(self.hass, media_id, self.entity_id)).url
        entry = self.coordinator.config_entry
        tin = TinChen(tao_nguon(self._url_cho_loa(url), 0.0),
                      10 ** (-DB_MOI_NAC * ha_nhac_nac(entry) / 20) if ha_nhac_xuong(entry) else 1.0)
        try:
            async with asyncio.timeout(AIRPLAY_BAT_DAU_TOI_DA):
                await tin.san.wait()                        # nhạc vẫn phát trong lúc chờ tin giải mã
        except TimeoutError:
            tin.loi = LoiAirPlay(f"tin chưa có tiếng sau {AIRPLAY_BAT_DAU_TOI_DA:.0f} giây")
        except BaseException:
            tin.huy()
            raise
        ap = ap_dang_phat()                                 # nhạc có thể đã hết / bị dừng / đổi bài trong lúc chờ
        if tin.loi is not None or ap is None:
            tin.huy()
            _LOGGER.warning("%s: không trộn được tin vào nhạc (%s), về đường tin thường", self.entity_id, tin.loi or "nhạc không còn phát")
            return False
        muc_cu = await self._dat_am_luong_tin(kwargs) if dang_dung else None
        ap.chen(tin)
        entry.async_create_background_task(self.hass, self._theo_doi_tin_chen(ap, tin, muc_cu), f"{self.entity_id} announce tron")
        return True

    async def _theo_doi_tin_chen(self, ap: PhienAirPlay, tin: TinChen, muc_cu: int | None = None) -> None:
        """Chờ tin được NGHE hết rồi báo vệ tinh. Không giữ nhạc, không đụng trạng thái: nhạc chưa từng dừng."""
        try:
            async with asyncio.timeout(const.ANNOUNCE_MAX):
                await tin.xong.wait()
                if not tin.bi_huy:
                    await asyncio.sleep(ap.do_tre_nghe)     # phần cuối của tin còn nằm trong bộ đệm của loa
        except TimeoutError:
            _LOGGER.warning("tin trộn trên %s chưa xong sau %.0f giây — bỏ tin", self.entity_id, const.ANNOUNCE_MAX)
            ap.bo_chen()
        finally:
            self.coordinator.talk.announce_done()
            await self._tra_am_luong_tin(muc_cu)

    #: Thứ tự thử các đường theo tuỳ chọn ``duong_phat``.
    _THU_TU = {"dlna": ("dlna",), "dlna_truoc": ("dlna", "airplay"), "airplay_truoc": ("airplay", "dlna"), "airplay": ("airplay",)}
    _TEN_DUONG = {"dlna": "DLNA", "airplay": "AirPlay"}

    async def _giai_nguon(self, media_id: str, extra: Any = None) -> tuple[str, str, ThongTinBai]:
        """``(url cho loa, media_id để khai, thông tin bài)``. Nguồn phương tiện có thể trả kèm ``extra`` (TriTue YouTube): lấy tên/ảnh ở đó khi lệnh
        gọi không có, và khai URL luồng đã giải thay cho ``media-source://…`` để tích hợp nguồn nhận ra luồng của mình (tự chuyển bài, Dừng)."""
        url, khai, bai = media_id, media_id, doc_bai(extra)
        if media_source.is_media_source_id(media_id):
            nguon = await media_source.async_resolve_media(self.hass, media_id, self.entity_id)
            url = nguon.url
            if isinstance(them := getattr(nguon, "extra", None), dict):
                khai = url
                bai = ThongTinBai(*(a or b for a, b in zip(bai, doc_bai(them))))
        return self._url_cho_loa(url), khai, bai

    async def async_phat_nhom(self, nhom_loa: list[R1Player], media_id: str, tieu_de: str | None) -> None:
        """Phát NHÓM chỉ qua AirPlay (đường đồng bộ): một bộ giải mã, mọi loa neo cùng một mốc (``NguonChung``). Loa nào hỏng thì nhóm vẫn phát,
        nhưng cuối cùng báo lỗi nêu tên loa hỏng (không im lặng)."""
        url, media_id, bai = await self._giai_nguon(media_id, {"title": tieu_de})
        for p in nhom_loa:
            p._nho_bai = (media_id, bai)
            p._treo, p._la_tin = None, False
        nhom = NguonChung(url, [p.entity_id for p in nhom_loa])
        nhom.bat_dau()
        kq = await asyncio.gather(*(p._phat_airplay(url, media_id, bai, nhom=nhom) for p in nhom_loa), return_exceptions=True)
        loi = [f"{p.entity_id}: {r}" for p, r in zip(nhom_loa, kq) if isinstance(r, BaseException)]
        for p, r in zip(nhom_loa, kq):
            if isinstance(r, BaseException) and not isinstance(r, HomeAssistantError):
                raise r
        if loi:
            raise HomeAssistantError(("Cả nhóm không phát được: " if len(loi) == len(nhom_loa) else "Một số loa trong nhóm không phát được (các loa còn lại vẫn phát): ")
                                     + "; ".join(loi))

    def _url_cho_loa(self, url: str) -> str:
        """URL mà LOA tải được. Mục của HA (đường dẫn tương đối hoặc địa chỉ HA tuyệt đối) được KÝ rồi gắn địa chỉ gốc là ``ha_url`` đã đặt, không thì
        địa chỉ NỘI BỘ của HA (http). KHÔNG dùng ``get_url(hass)`` mặc định của ``async_process_play_media_url``: nó ưu tiên địa chỉ NGOÀI (https, tên miền,
        Nabu Casa) khi HA bật SSL hoặc theo địa chỉ trình duyệt của người bấm — loa R1 không tải được những địa chỉ đó nên chọn mục trong media browser
        «không phát được» còn tự động hoá thì phát (người dùng báo 10/11/2026). URL ngoài HA (đài, YouTube…) giữ nguyên."""
        p = yarl.URL(url)
        if p.scheme and p.scheme not in ("http", "https"):
            return url
        if p.is_absolute():
            if not is_hass_url(self.hass, url):
                return url
            tuong_doi = p.raw_path_qs
        elif url.startswith("/"):
            tuong_doi = url
        else:
            return url
        da_ky = async_process_play_media_url(self.hass, tuong_doi, allow_relative_url=True)
        goc = ha_url(self.coordinator.config_entry)
        if not goc:
            try:
                goc = get_url(self.hass, allow_external=False, allow_cloud=False, prefer_external=False, allow_ip=True)   # allow_ip: HA bật SSL thì mặc định KHÔNG cấp địa chỉ IP
            except NoURLAvailableError as exc:
                raise HomeAssistantError(
                    "Chưa biết địa chỉ NỘI BỘ của HA để loa tải nhạc: đặt «Địa chỉ HA mà loa nối tới» trong tuỳ chọn tích hợp R1 "
                    "(hoặc Cài đặt → Hệ thống → Mạng → URL nội bộ).") from exc
        return goc.rstrip("/") + da_ky

    async def _phat(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        """Giải địa chỉ rồi thử lần lượt các đường theo ``duong_phat``. Đường hỏng được DỪNG trước khi thử đường kế (loa không phát hai nơi)."""
        la_tin = is_announcement(media_id, kwargs)
        bat_dau = float(kwargs.get("bat_dau") or 0.0)       # nguồn từ điện thoại / mở lại bài đang tạm dừng: tiếp tục từ chỗ đã dừng
        mo_lai = bool(kwargs.get("mo_lai"))                 # mở lại ``_treo``: phát được rồi mới quên nó
        self._luot_phat += 1
        luot = self._luot_phat
        for n in self._nguon_ngoai:
            n.sap_doi()
        url, media_id, bai = await self._giai_nguon(media_id, kwargs.get("extra"))
        if mo_lai and self._treo is None:                   # người dùng bấm Dừng / chọn bài khác trong lúc chờ giải địa chỉ
            raise HomeAssistantError("Đã có lệnh khác, không mở lại bài đang tạm dừng")
        if la_tin:
            self._ghi_treo()                                # tin sắp thay bài đang tạm dừng: nhớ bài và chỗ dừng
        elif not mo_lai:
            self._treo = None
        self._la_tin = la_tin
        if not la_tin:
            if bai == ThongTinBai() and self._nho_bai is not None and self._nho_bai[0] == media_id:
                bai = self._nho_bai[1]                      # ``giu_nhac`` đặt lại nhạc sau tin báo: không kèm ``extra``
            self._nho_bai = (media_id, bai)
        thu_tu = self._THU_TU[duong_phat(self.coordinator.config_entry)]
        loi: list[str] = []
        for duong in thu_tu:
            try:
                if duong == "dlna":
                    await self._phat_dlna(url, media_id, bai)
                    if bat_dau >= 1.0 and mo_lai:
                        await self._tua_dlna_chac(bat_dau)
                    elif bat_dau >= 1.0:
                        await self._lenh(lambda: self._dmr.async_tua(bat_dau), {"playing", "buffering"})
                else:
                    await self._phat_airplay(url, media_id, bai, bat_dau=bat_dau)
                if mo_lai and luot == self._luot_phat:
                    self._treo = None
                return
            except HomeAssistantError as exc:
                if len(thu_tu) == 1 or luot != self._luot_phat:
                    raise
                loi.append(f"{self._TEN_DUONG[duong]}: {exc}")
                _LOGGER.error("%s: phát qua %s hỏng (%s)%s", self.entity_id, self._TEN_DUONG[duong], exc,
                                "" if duong == thu_tu[-1] else " — thử đường còn lại")
                await self._don_duong(duong)
        raise HomeAssistantError("Cả hai đường phát đều hỏng — " + "; ".join(loi))

    async def _tua_dlna_chac(self, giay: float) -> None:
        """Tua rồi ĐỌC LẠI vị trí: renderer vừa mở bài thường bỏ qua lệnh tua gửi quá sớm (cùng lý do với ``giu_nhac._tua_va_kiem``). Tua không được
        thì bài phát từ đầu và ghi cảnh báo, không coi là hỏng đường phát."""
        luot = self._luot_phat
        await self._cho_trang_thai({"playing"}, CHO_DOC_LAI_S * 5)
        for _ in range(SO_LAN_TUA):
            try:
                await self._lenh(lambda: self._dmr.async_tua(giay), {"playing", "buffering"})
            except HomeAssistantError as exc:
                _LOGGER.debug("%s: tua về %.0f s lỗi: %s", self.entity_id, giay, exc)
            await asyncio.sleep(CHO_DOC_LAI_S)
            if luot != self._luot_phat or ((tt := await self._doc()) is not None and tt.position is not None and tt.position >= giay - DUNG_SAI_TUA_S):
                return
        _LOGGER.warning("%s: renderer không tua được về %.0f s, bài phát từ đầu", self.entity_id, giay)

    async def _phat_dlna(self, url: str, media_id: str, bai: ThongTinBai) -> None:
        await self._dung_airplay()                          # bài mới thay phiên AirPlay cũ (nếu có)
        self._duong = "dlna"
        data = self.coordinator.data
        vua_bat = data is None or not data.dlna_open
        if vua_bat:
            await self.coordinator.async_command(
                lambda: self.coordinator.client.set_dlna_open(True), dlna_open=True)
        try:
            # DLNA đã bật sẵn mà vài giây không thấy renderer thì renderer kẹt (thường sau khi HA khởi động lại): tự chữa ngay, khỏi chờ hết hạn.
            await self._dmr.async_san_sang(DLNA_READY_TIMEOUT, cho_dau=None if vua_bat else CHO_TRUOC_KHI_CHUA)
        except R1DmrError as exc:
            raise HomeAssistantError(str(exc)) from exc
        self._ly_do, self._uri, self._bai = "interrupted", media_id, bai
        self._url_loa, self._loa_da_nhan = url, False
        self._tt = replace(self._tt, loi=False)             # cờ lỗi của lần phát trước không được tính cho lần này
        try:
            await self._dmr.async_phat(url, bai.ten)
        except R1DmrError as exc:
            self._ly_do = "error"
            raise HomeAssistantError(str(exc)) from exc
        await self._cho_trang_thai({"playing", "buffering"})
        if self._tt.state == "idle" and self._tt.loi:       # tín hiệu chắc chắn duy nhất ngoài lỗi SOAP; idle thường (chậm) KHÔNG tính
            self._ly_do = "error"
            raise HomeAssistantError("renderer của loa báo lỗi khi phát (ERROR_OCCURRED)")

    # ── AirPlay ───────────────────────────────────────────────────────────────

    async def _phat_airplay(self, url: str, media_id: str, bai: ThongTinBai, bat_dau: float = 0.0, nhom: NguonChung | None = None) -> None:
        await self._dung_airplay()
        if self._duong == "dlna" or self._tt.state in ("playing", "buffering", "paused"):
            await self._don_duong("dlna")                   # DLNA còn phát thì dừng trước: không để hai nơi cùng ra tiếng
        data = self.coordinator.data
        vua_bat = data is None or not data.airplay_open
        if vua_bat:
            await self.coordinator.async_command(
                lambda: self.coordinator.client.set_airplay_open(True), airplay_open=True)
        self._ly_do, self._uri, self._bai = "interrupted", media_id, bai
        self._ap_nhom, self._ap_dai = nhom, None
        loi: LoiAirPlay | None = None
        luot = self._luot_phat
        # Loa vừa bật AirPlay: cổng RAOP lên chậm, thử lại tới ~2,5 giây. Loa đóng kết nối lúc bắt tay (vừa đóng phiên cũ xong): cũng thử lại.
        for lan in range(6 if vua_bat else 1 + THU_LAI_BAT_TAY):
            if lan:
                await asyncio.sleep(CHO_BAT_TAY_LAI_S)
                if luot != self._luot_phat:
                    raise HomeAssistantError(f"{loi} (đã có lệnh khác, không thử lại)")
            loi = await self._mo_airplay(url, bat_dau, nhom)
            if loi is None:
                return
            if not (isinstance(loi, LoiDutRtsp) or (vua_bat and isinstance(loi, LoiKhongNoi))):
                break
        self._ly_do = "error"
        if nhom is not None:
            nhom.bo(self.entity_id)                         # loa hỏng không giữ cả nhóm chờ
        raise HomeAssistantError(str(loi))

    async def _mo_airplay(self, url: str, bat_dau: float, nhom: NguonChung | None = None) -> LoiAirPlay | None:
        """Mở một phiên và chờ gói tiếng đầu. Trả ``None`` nếu đã phát; còn lại trả lỗi (phiên đã được dọn)."""
        entry = self.coordinator.config_entry
        ap = PhienAirPlay(self._host, airplay_port(entry),
                          tao_nguon(url, bat_dau) if nhom is None else nhom.nguon(self.entity_id),
                          tren_doi=lambda tt: self._ap_doi(ap, tt), he_so=lambda: am_luong_media(entry),   # NHẠC: có âm lượng media; tin báo thì không
                          cho_dong_bo=None if nhom is None else (lambda: nhom.san_sang(self.entity_id)))
        tac = entry.async_create_background_task(self.hass, self._chay_ap(ap), f"{self.entity_id} airplay")
        self._ap, self._ap_tac, self._ap_goc, self._ap_url = ap, tac, bat_dau, url
        bd = asyncio.ensure_future(ap.da_bat_dau.wait())
        try:
            xong, _ = await asyncio.wait({tac, bd}, timeout=AIRPLAY_BAT_DAU_TOI_DA, return_when=asyncio.FIRST_COMPLETED)
        finally:
            bd.cancel()
        if ap.da_bat_dau.is_set():
            if self._ap is ap and not self._nhanh:          # tin báo thì không cần thanh tua
                self._ap_do = entry.async_create_background_task(self.hass, self._do_dai_nen(ap, url), f"{self.entity_id} thoi luong")
            return None
        self._ap = self._ap_tac = None
        if tac in xong:
            return tac.result() or LoiAirPlay("phiên AirPlay kết thúc mà chưa phát được")
        tac.cancel()
        await asyncio.wait({tac})
        return LoiAirPlay(f"AirPlay chưa phát được sau {AIRPLAY_BAT_DAU_TOI_DA:.0f} giây")

    async def _do_dai_nen(self, ap: PhienAirPlay, url: str) -> None:
        """Đo thời lượng trong nền rồi mới cho hiện thanh tua; không đo được thì để trống. Hỏng kiểu gì cũng không đụng tới nhạc đang phát."""
        await asyncio.sleep(DO_DAI_SAU_S)
        if self._ap is not ap:
            return
        giay = await do_thoi_luong(url)
        if giay is not None and self._ap is ap and self._duong == "airplay":      # đã đổi bài / dừng trong lúc đo thì bỏ
            self._ap_dai = giay
            self._tt = replace(self._tt, duration=giay)
            self.async_write_ha_state()

    async def _tua_airplay(self, giay: float) -> None:
        """Tua trong phiên đang mở: giải mã sẵn từ vị trí mới (nhạc cũ vẫn phát) rồi đổi nguồn, loa không phải nối lại. Loa thuộc nhóm đang phát thì
        tua CẢ NHÓM (tua riêng một loa là lệch nhóm). Giải mã hỏng thì báo lỗi, nhạc đang phát giữ nguyên."""
        if self._ap_dai:
            giay = min(giay, max(0.0, self._ap_dai - 1.0))  # kéo hết thanh: vẫn còn tiếng để phát rồi hết bài bình thường
        url = self._ap_url
        if self._ap is None or self._ap.trang_thai not in ("phat", "tam_dung"):      # phiên còn đang mở: mở lại từ vị trí mới
            await self._phat_airplay(url, self._uri or url, self._bai, bat_dau=giay)
            return
        cung = [self]
        if self._ap_nhom is not None:
            cung += [p for p in self.hass.data[DOMAIN][HOA_LOA].values()
                     if p is not self and p._ap_nhom is self._ap_nhom and p._ap is not None and p._ap.trang_thai in ("phat", "tam_dung")]
        nhom = NguonChung(url, [p.entity_id for p in cung], tu_giay=giay) if len(cung) > 1 else None
        luot = []
        for p in cung:
            p._ap_tua += 1
            luot.append((p, p._ap, p._ap_tua))
        if nhom is not None:
            nhom.bat_dau()
        kq = await asyncio.gather(*(
            NguonSan.mo(tao_nguon(url, giay) if nhom is None else nhom.nguon(p.entity_id), AIRPLAY_BAT_DAU_TOI_DA) for p in cung), return_exceptions=True)
        loi = next((k for k in kq if isinstance(k, BaseException)), None)
        doi, bo = [], []
        for (p, ap, so), san in zip(luot, kq):
            if isinstance(san, BaseException):
                continue
            # Trong lúc giải mã người dùng có thể đã dừng, đổi bài hoặc tua tiếp: bỏ lượt này.
            (doi if loi is None and p._ap is ap and p._ap_tua == so else bo).append((p, ap, san))
        for p, _, san in bo:
            await san.aclose()
        if loi is not None:
            if nhom is not None:
                for p in cung:
                    nhom.bo(p.entity_id)
            if isinstance(loi, (LoiAirPlay, OSError)):
                raise HomeAssistantError(f"AirPlay: không tua được: {loi}") from loi
            raise loi
        kq = await asyncio.gather(*(p._doi_nguon_ap(ap, san, giay, nhom) for p, ap, san in doi), return_exceptions=True)
        for k in kq:
            if isinstance(k, (LoiAirPlay, OSError, TimeoutError, asyncio.IncompleteReadError)):
                raise HomeAssistantError(f"AirPlay: không tua được: {k}") from k
            if isinstance(k, BaseException):
                raise k

    async def _doi_nguon_ap(self, ap: PhienAirPlay, san: NguonSan, giay: float, nhom: NguonChung | None) -> None:
        self._ap_goc, self._ap_nhom = giay, nhom
        await ap.doi_nguon(san)
        if self._ap is ap:
            self._ghi_ap("paused" if ap.trang_thai == "tam_dung" else "playing")

    async def _chay_ap(self, ap: PhienAirPlay) -> LoiAirPlay | None:
        """Chạy phiên tới hết. Trả lỗi nếu hỏng (bên mở phiên đọc kết quả khi chưa bắt đầu phát). Bị huỷ thì KHÔNG đụng trạng thái: bên huỷ lo."""
        loi: LoiAirPlay | None = None
        try:
            await ap.chay()
        except LoiAirPlay as exc:
            loi = exc
        except Exception as exc:  # noqa: BLE001 — lỗi không ngờ của bộ gửi: ghi đủ vết, báo thành lỗi AirPlay
            _LOGGER.exception("%s: bộ gửi AirPlay lỗi không ngờ", self.entity_id)
            loi = LoiAirPlay(f"lỗi không ngờ: {type(exc).__name__}")
        if self._ap is not ap or not ap.da_bat_dau.is_set():
            return loi
        # Còn giữ ``_ap`` trong lúc hỏi: lệnh phát / dừng mới sẽ huỷ tác vụ này như huỷ một phiên đang chạy.
        # Hết bài bình thường cũng hỏi khi đang cast: loa có thể vẫn nhận gói AirPlay dù đã phát nhạc của app khác, mà Cast thì sắp mở bài kế.
        if (loi is not None or self._nguon_giu_loa is not None) and (tt := await self._doc_app_khac(0.0 if loi is None else CHO_APP_KHAC)) is not None:
            self._mat_loa()
            self._ap = self._ap_tac = None
            self._duong = "dlna"
            self._ap_dung(tt)
            self._bat_dau_cham()
            return loi
        if loi is not None and self._ghi_treo():            # đang tạm dừng mà phiên chết (loa khởi động lại...): bài vẫn tạm dừng
            self._ap = self._ap_tac = None
            _LOGGER.warning("%s: mất phiên AirPlay lúc đang tạm dừng (%s) — giữ bài ở %.0f s, bấm Phát là nghe tiếp",
                            self.entity_id, loi, self._treo.vi_tri)
            self._ghi_idle()
            return loi
        self._ap = self._ap_tac = None                      # đã phát rồi mới hết/hỏng: tự kết thúc
        if loi is not None:
            _LOGGER.error("%s: AirPlay dừng giữa chừng: %s", self.entity_id, loi)
        # NV287: phiên AirPlay này là tin báo trong lúc giữ nhạc thì hết cũng là
        # «dang_giu», không phải «finished» (xem _ap_dung).
        self._ly_do = "error" if loi is not None else (IDLE_DANG_GIU if self._dang_giu_nhac() else "finished")
        self._ghi_idle()
        return loi

    async def _doc_app_khac(self, cho: float) -> TrangThaiDmr | None:
        """Phiên AirPlay vừa đứt / hết bài: renderer DLNA đang phát thì đó là app khác (ta luôn dừng DLNA trước khi mở AirPlay). Không phải thì None."""
        if (data := self.coordinator.data) is None or not data.dlna_open:
            return None
        try:
            async with asyncio.timeout(HOI_DLNA_TOI_DA):
                await asyncio.sleep(cho)
                tt = await self._dmr.async_doc()
        except (R1DmrError, TimeoutError):
            return None
        return tt if tt.state in ("playing", "buffering") else None

    @callback
    def _ap_doi(self, ap: PhienAirPlay, tt: str) -> None:
        if self._ap is not ap:
            return
        if tt == "phat":
            self._ghi_ap("playing")
        elif tt == "tam_dung":
            self._ghi_ap("paused")

    def _dung_cham(self) -> None:
        cham, self._cham = self._cham, None
        if cham is not None and cham is not asyncio.current_task():
            cham.cancel()

    def _ghi_ap(self, state: str) -> None:
        ap = self._ap
        self._duong = "airplay"
        self._ly_do = None
        self._uoc.reset()
        self._tt = TrangThaiDmr(state=state, position=self._ap_goc + (ap.vi_tri if ap else 0.0), duration=self._ap_dai, uri=self._ap_url)
        self._tt_utc, self._ghi_luc = dt_util.utcnow(), time.monotonic()
        self._dung_cham()
        self.async_write_ha_state()

    def _ghi_idle(self) -> None:
        self._duong = None
        self._tt = TrangThaiDmr(state="idle")
        self._tt_utc, self._ghi_luc = dt_util.utcnow(), time.monotonic()
        self.async_write_ha_state()

    async def _dung_airplay(self) -> None:
        """Dừng phiên AirPlay đang có (nếu có; tin đang trộn trong nó cũng im) mà KHÔNG ghi trạng thái: bên gọi quyết định trạng thái kế tiếp."""
        tac = self._ap_tac
        self._ap = self._ap_tac = None
        if self._ap_do is not None:
            self._ap_do.cancel()
            self._ap_do = None
        if tac is not None and not tac.done():
            tac.cancel()
            await asyncio.wait({tac})

    async def _don_duong(self, duong: str) -> None:
        """Dừng một đường vừa hỏng (hoặc sắp bị thay) để loa không phát hai nơi."""
        if duong == "airplay":
            await self._dung_airplay()
            return
        # ``R1Dmr`` bỏ thiết bị đã nhớ sau MỌI lỗi (``da_noi`` thành False) trong khi bài trước có thể còn đang phát: nên dừng cả khi trạng thái
        # đã biết cho thấy loa có thể đang phát. Loa idle và chưa nối thì không có gì để dừng (khỏi tốn một lượt dò SSDP).
        if self._dmr.da_noi or self._tt.state in ("playing", "buffering", "paused"):
            try:
                await self._dmr.async_dung(tu_chua=False)
            except R1DmrError as exc:
                _LOGGER.debug("%s: không dừng được DLNA trước khi đổi đường: %s", self.entity_id, exc)

    # ── nhạc qua cổng 8082 (firmware có sẵn) ────────────────────────────────────

    @property
    def _music(self) -> R1Music:
        return R1Music(async_get_clientsession(self.hass), self._host)

    @staticmethod
    def _wrap(exc: R1Error) -> HomeAssistantError:
        return HomeAssistantError(f"Loa R1: {exc}")

    async def async_music_play(self, source: str, video_id: str | None = None,
                               song_id: str | None = None, song_name: str | None = None,
                               artist_name: str | None = None) -> None:
        try:
            if source == "youtube":
                await self._music.play_youtube(video_id or "")
            else:
                await self._music.play_zing(song_id, song_name, artist_name)
        except R1Error as exc:
            raise self._wrap(exc) from exc

    async def async_music_search(self, source: str, query: str) -> ServiceResponse:
        try:
            return {"result": await self._music.search(source, query)}
        except R1Error as exc:
            raise self._wrap(exc) from exc

    async def async_music_control(self, command: str, position_ms: int | None = None) -> None:
        try:
            if command == "seek":
                if position_ms is None:
                    raise R1Error("seek cần position_ms")
                await self._music.seek(position_ms)
            else:
                await self._music.control(command)
        except R1Error as exc:
            raise self._wrap(exc) from exc

    async def async_music_playlist(self, command: str,
                                   params: dict[str, Any] | None = None) -> ServiceResponse:
        try:
            return {"result": await self._music.playlist(command, params)}
        except R1Error as exc:
            raise self._wrap(exc) from exc
