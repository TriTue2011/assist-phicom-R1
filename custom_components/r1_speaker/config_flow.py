"""Thêm loa R1: nhập IP + cổng, kiểm bằng một lần get_info."""

from __future__ import annotations

import asyncio
import secrets
from datetime import time
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (ConfigEntry, ConfigFlow, ConfigFlowResult,
                                          OptionsFlowWithReload)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .adb_client import AdbDevice, AdbError
from .client import R1Client, R1Error
from .const import ADB_PORT, CONF_MIC_CHUA_GHEP
from .cong_vao import kiem_tra_ha_url, xoa_canh_bao_khoa
from .const import (
    CONF_AM_LUONG_MEDIA, DEFAULT_AM_LUONG_MEDIA,
    CONF_DSP_DONG_CO, CONF_DUPLEX_AEC, DEFAULT_DSP_DONG_CO, DEFAULT_DUPLEX_AEC,CONF_AGC_ENABLE, CONF_AGC_MAX_GAIN_DB, CONF_AGC_SILENCE_DB, CONF_AGC_TARGET_DB,
                    CONF_DUPLEX_DUCK, CONF_DUPLEX_DUCK_DB, CONF_DUPLEX_HANGOVER,
                    CONF_DUPLEX_VONG_TRE, CONF_DUPLEX_VONG_TRE_CAO_MS, CONF_DUPLEX_VONG_TRE_THAP_MS, CONF_DUPLEX_VONG_TRE_TY_LE,
                    CONF_DUPLEX_GHI_MAU, DEFAULT_DUPLEX_GHI_MAU,
                    CONF_DUPLEX_MIC_GAIN_DB, DEFAULT_DUPLEX_MIC_GAIN_DB,
                    CONF_DUPLEX_CONG_ON, DEFAULT_DUPLEX_CONG_ON,
                    CONF_DUPLEX_CONG_ON_NGUONG_DB, DEFAULT_DUPLEX_CONG_ON_NGUONG_DB,
                    CONF_DUPLEX_CONG_ON_GIAM_DB, DEFAULT_DUPLEX_CONG_ON_GIAM_DB,
                    CONF_DUPLEX_CONG_ON_DUOI_MS, DEFAULT_DUPLEX_CONG_ON_DUOI_MS,
                    CONF_DUPLEX_MAX_S, CONF_DUPLEX_PREROLL, CONF_DUPLEX_VAD_THRESHOLD,
                    DEFAULT_DUPLEX_DUCK, DEFAULT_DUPLEX_DUCK_DB, DEFAULT_DUPLEX_HANGOVER,
                    DEFAULT_DUPLEX_VONG_TRE, DEFAULT_DUPLEX_VONG_TRE_CAO_MS, DEFAULT_DUPLEX_VONG_TRE_THAP_MS, DEFAULT_DUPLEX_VONG_TRE_TY_LE,
                    DEFAULT_DUPLEX_MAX_S, DEFAULT_DUPLEX_PREROLL, DEFAULT_DUPLEX_VAD_THRESHOLD,
                    CONF_LIMITER_CEILING, CONF_LIMITER_ENABLE, CONF_NOISE_ENABLE,
                    CONF_NOISE_STRENGTH_DB, CONF_NOISE_VOICE_DB, DEFAULT_AGC_ENABLE,
                    DEFAULT_AGC_MAX_GAIN_DB, DEFAULT_AGC_SILENCE_DB, DEFAULT_AGC_TARGET_DB,
                    DEFAULT_LIMITER_CEILING, DEFAULT_LIMITER_ENABLE, DEFAULT_NOISE_ENABLE,
                    DEFAULT_NOISE_STRENGTH_DB, DEFAULT_NOISE_VOICE_DB,
                    CONF_HA_URL, CONF_WAKE_MODE, DEFAULT_WAKE_MODE, WAKE_HA, WAKE_SPEAKER, CONF_HOST, CONF_INTERCOM_KEY, CONF_MIC_HOST, CONF_MIC_LISTEN_KEY, CONF_MIC_LISTEN_PORT, CONF_MIC_PORT,
                    CONF_PLAY_HOST, CONF_PLAY_PORT, CONF_PORT, CONF_TALK_PREROLL,
                    CONF_TALK_SILENCE, CONF_TALK_TAIL, CONF_TALK_THRESHOLD_DB, DEFAULT_HOST,
                    DEFAULT_MIC_LISTEN_PORT, DEFAULT_MIC_PORT, DEFAULT_PLAY_PORT, DEFAULT_PORT, DEFAULT_TALK_PREROLL,
                    DEFAULT_TALK_SILENCE, DEFAULT_TALK_TAIL, DEFAULT_TALK_THRESHOLD_DB, DOMAIN)
from .settings import (cast_youtube, cast_youtube_port_dat, loa_ao, loa_ao_port_dat, khoi_dong_lai_bat, khoi_dong_lai_gio, khoi_dong_lai_khi_treo, khoi_dong_lai_ngay, airplay_port, duong_phat, tts_song_song_airplay, ha_nhac_xuong, ha_nhac_nac, adb_settings, adb_tu_dong_dong, phim_ma, phim_nguon, DuplexSettings, TalkSettings, agc_settings, conf, limiter_settings, noise_settings, wake_settings, ha_url, mic_address, mic_listen, play_address, speaker_host,
                       speaker_port, wake_mode, kenh_ten, kenh_kieu)
from .const import CONF_KENH, CONF_KENH_KIEU, DEFAULT_KENH_KIEU, KENH_KIEU
from .const import CONF_ADB_MODE, CONF_ADB_SERVER, CONF_ADB_TU_DONG, CONF_PHIM_MA, CONF_PHIM_NGUON, DEFAULT_ADB_MODE, DEFAULT_ADB_SERVER, DEFAULT_PHIM_MA, DEFAULT_PHIM_NGUON
from .cast_youtube.bo_nhan import YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM
from .const import CONF_CAST_YOUTUBE, CONF_CAST_YOUTUBE_PORT, CONF_LOA_AO, CONF_LOA_AO_PORT, DEFAULT_CAST_YOUTUBE, DEFAULT_CAST_YOUTUBE_PORT, DEFAULT_LOA_AO, DEFAULT_LOA_AO_PORT
from .const import CONF_AIRPLAY_PORT, CONF_DUONG_PHAT, DEFAULT_AIRPLAY_PORT, DEFAULT_DUONG_PHAT, DUONG_PHAT_GIA_TRI
from .const import (CONF_KDL_BAT, CONF_KDL_GIO, CONF_KDL_NGAY, CONF_KDL_TU_PHUC_HOI, DEFAULT_KDL_BAT, DEFAULT_KDL_GIO, DEFAULT_KDL_NGAY,
                    DEFAULT_KDL_TU_PHUC_HOI, KDL_NGAY_MA)
from .const import CONF_TTS_SONG_SONG, DEFAULT_TTS_SONG_SONG, CONF_HA_NHAC_XUONG, DEFAULT_HA_NHAC_XUONG, CONF_HA_NHAC_NAC, DEFAULT_HA_NHAC_NAC
from .const import (CONF_WAKE_ENABLE, CONF_WAKE_SENSITIVITY, CONF_WAKE_WORD,
                    DEFAULT_WAKE_ENABLE, DEFAULT_WAKE_SENSITIVITY, DEFAULT_WAKE_WORD)

CONF_ROTATE_KEY = "rotate_intercom_key"
CONF_NANG_CAO = "nang_cao"
CONF_GHEP_LAI = "ghep_lai_apk"


async def _thu_adb(host: str) -> bool:
    """ADB của loa (cổng 5555) có trả lời không. Loa mới reset chưa có ứng dụng phục vụ cổng điều khiển (8080) nhưng vẫn trả lời ADB:
    khi đó vẫn phải thêm được tích hợp để cài các ứng dụng đó qua ADB."""
    dev = AdbDevice(host, ADB_PORT, "", "direct")
    try:
        return (await dev.shell("echo r1", timeout=8)).strip() == "r1"
    except (AdbError, OSError, asyncio.TimeoutError):
        return False
    finally:
        try:
            await dev.close()                 # nhả kết nối ngay: adbd chỉ phục vụ một kết nối, tích hợp sắp cần nó
        except Exception:                     # noqa: BLE001 - dọn dẹp, không để che kết quả
            pass


class R1ConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "R1OptionsFlow":
        return R1OptionsFlow()

    async def async_step_chua_co_dich_vu(self, user_input: dict[str, Any] | None = None
                                         ) -> ConfigFlowResult:
        """Loa trả lời ADB nhưng chưa trả lời cổng điều khiển (loa mới reset hoặc vừa khởi động): cho thêm để cài ứng dụng qua ADB."""
        if user_input is not None:
            return self.async_create_entry(
                title=f"Phicomm R1 ({self._host})", data={CONF_HOST: self._host, CONF_PORT: self._port})
        return self.async_show_form(
            step_id="chua_co_dich_vu", data_schema=vol.Schema({}),
            description_placeholders={"host": self._host, "port": str(self._port), "adb_port": str(ADB_PORT)})

    async def async_step_user(self, user_input: dict[str, Any] | None = None
                              ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            await self.async_set_unique_id(f"{host}:{port}")
            self._abort_if_unique_id_configured()
            try:
                await R1Client(async_get_clientsession(self.hass), host, port).async_fetch()
            except R1Error:
                if await _thu_adb(host):                       # loa mới reset: ADB sống, cổng điều khiển chưa có
                    self._host, self._port = host, port
                    return await self.async_step_chua_co_dich_vu()
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=f"Phicomm R1 ({host})", data={CONF_HOST: host, CONF_PORT: port})
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=vol.Schema({
                vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
                    int, vol.Range(min=1, max=65535)),
            }))


#: Giá trị gốc của từng khoá tuỳ chọn: nhập đúng giá trị gốc thì KHÔNG lưu (xem ``_overrides``).
_GOC = {
    CONF_MIC_HOST: "", CONF_MIC_PORT: DEFAULT_MIC_PORT,
    CONF_MIC_LISTEN_PORT: DEFAULT_MIC_LISTEN_PORT, CONF_MIC_LISTEN_KEY: "",
    CONF_PLAY_HOST: "",
    CONF_PLAY_PORT: DEFAULT_PLAY_PORT, CONF_TALK_THRESHOLD_DB: DEFAULT_TALK_THRESHOLD_DB,
    CONF_TALK_SILENCE: DEFAULT_TALK_SILENCE, CONF_TALK_PREROLL: DEFAULT_TALK_PREROLL,
    CONF_TALK_TAIL: DEFAULT_TALK_TAIL, CONF_WAKE_MODE: DEFAULT_WAKE_MODE, CONF_HA_URL: "",
    CONF_NOISE_ENABLE: DEFAULT_NOISE_ENABLE, CONF_NOISE_STRENGTH_DB: DEFAULT_NOISE_STRENGTH_DB,
    CONF_NOISE_VOICE_DB: DEFAULT_NOISE_VOICE_DB, CONF_AGC_ENABLE: DEFAULT_AGC_ENABLE,
    CONF_AGC_TARGET_DB: DEFAULT_AGC_TARGET_DB, CONF_AGC_MAX_GAIN_DB: DEFAULT_AGC_MAX_GAIN_DB,
    CONF_AGC_SILENCE_DB: DEFAULT_AGC_SILENCE_DB, CONF_LIMITER_ENABLE: DEFAULT_LIMITER_ENABLE,
    CONF_LIMITER_CEILING: DEFAULT_LIMITER_CEILING,
    CONF_DUPLEX_VAD_THRESHOLD: DEFAULT_DUPLEX_VAD_THRESHOLD,
    CONF_DUPLEX_PREROLL: DEFAULT_DUPLEX_PREROLL, CONF_DUPLEX_HANGOVER: DEFAULT_DUPLEX_HANGOVER,
    CONF_DUPLEX_MAX_S: DEFAULT_DUPLEX_MAX_S, CONF_DUPLEX_DUCK: DEFAULT_DUPLEX_DUCK,
    CONF_DUPLEX_DUCK_DB: DEFAULT_DUPLEX_DUCK_DB,
    CONF_DUPLEX_VONG_TRE: DEFAULT_DUPLEX_VONG_TRE, CONF_DUPLEX_VONG_TRE_THAP_MS: DEFAULT_DUPLEX_VONG_TRE_THAP_MS,
    CONF_DUPLEX_VONG_TRE_CAO_MS: DEFAULT_DUPLEX_VONG_TRE_CAO_MS, CONF_DUPLEX_VONG_TRE_TY_LE: DEFAULT_DUPLEX_VONG_TRE_TY_LE,
    CONF_DUPLEX_GHI_MAU: DEFAULT_DUPLEX_GHI_MAU,
    CONF_DUPLEX_MIC_GAIN_DB: DEFAULT_DUPLEX_MIC_GAIN_DB,
    CONF_DUPLEX_CONG_ON: DEFAULT_DUPLEX_CONG_ON,
    CONF_DUPLEX_CONG_ON_NGUONG_DB: DEFAULT_DUPLEX_CONG_ON_NGUONG_DB,
    CONF_DUPLEX_CONG_ON_GIAM_DB: DEFAULT_DUPLEX_CONG_ON_GIAM_DB,
    CONF_DUPLEX_CONG_ON_DUOI_MS: DEFAULT_DUPLEX_CONG_ON_DUOI_MS,
    CONF_WAKE_ENABLE: DEFAULT_WAKE_ENABLE, CONF_WAKE_WORD: DEFAULT_WAKE_WORD,
    CONF_WAKE_SENSITIVITY: DEFAULT_WAKE_SENSITIVITY,
    CONF_ADB_SERVER: DEFAULT_ADB_SERVER, CONF_ADB_MODE: DEFAULT_ADB_MODE, CONF_ADB_TU_DONG: False, CONF_PHIM_MA: DEFAULT_PHIM_MA, CONF_PHIM_NGUON: DEFAULT_PHIM_NGUON,
    CONF_DUONG_PHAT: DEFAULT_DUONG_PHAT, CONF_AIRPLAY_PORT: DEFAULT_AIRPLAY_PORT,
    CONF_TTS_SONG_SONG: DEFAULT_TTS_SONG_SONG, CONF_HA_NHAC_XUONG: DEFAULT_HA_NHAC_XUONG,
    CONF_HA_NHAC_NAC: DEFAULT_HA_NHAC_NAC,
    CONF_LOA_AO: DEFAULT_LOA_AO, CONF_LOA_AO_PORT: DEFAULT_LOA_AO_PORT,
    CONF_CAST_YOUTUBE: DEFAULT_CAST_YOUTUBE, CONF_CAST_YOUTUBE_PORT: DEFAULT_CAST_YOUTUBE_PORT,
    CONF_KDL_BAT: DEFAULT_KDL_BAT, CONF_KDL_GIO: DEFAULT_KDL_GIO, CONF_KDL_NGAY: list(DEFAULT_KDL_NGAY),
    CONF_KDL_TU_PHUC_HOI: DEFAULT_KDL_TU_PHUC_HOI,
    CONF_DSP_DONG_CO: DEFAULT_DSP_DONG_CO, CONF_DUPLEX_AEC: DEFAULT_DUPLEX_AEC,
    CONF_AM_LUONG_MEDIA: DEFAULT_AM_LUONG_MEDIA,
    # NV292: kênh đàm thoại loa–loa (mặc định: không vào kênh nào).
    CONF_KENH: "", CONF_KENH_KIEU: DEFAULT_KENH_KIEU,
}


_DSP_GOC = {k: _GOC[k] for k in (
    CONF_NOISE_ENABLE, CONF_NOISE_STRENGTH_DB, CONF_NOISE_VOICE_DB, CONF_AGC_ENABLE,
    CONF_AGC_TARGET_DB, CONF_AGC_MAX_GAIN_DB, CONF_AGC_SILENCE_DB, CONF_LIMITER_ENABLE,
    CONF_LIMITER_CEILING, CONF_WAKE_ENABLE, CONF_WAKE_WORD, CONF_WAKE_SENSITIVITY)}


#: Khoá tuỳ chọn KHÔNG còn hiện ở form nào (tự cấp hoặc chưa có dịch vụ phía loa) nhưng vẫn phải giữ nguyên
#: nếu đã có sẵn trong options — lưu form không được làm rơi khoá đầu nhận mic người dùng đã đặt từ trước.
_AN = (CONF_MIC_HOST, CONF_MIC_PORT, CONF_MIC_LISTEN_PORT, CONF_MIC_LISTEN_KEY, CONF_PLAY_HOST,
       CONF_PLAY_PORT, CONF_WAKE_MODE, CONF_WAKE_ENABLE, CONF_WAKE_WORD, CONF_WAKE_SENSITIVITY,
       CONF_DSP_DONG_CO, CONF_DUPLEX_AEC, CONF_AM_LUONG_MEDIA)      # đổi ở thực thể (NV302), không có ô trong form này nhưng phải giữ khi lưu form


def _gio_hhmm(v: Any) -> str:
    """Giờ từ bộ chọn giờ của HA («HH:MM:SS») về dạng lưu «HH:MM»; trống hoặc hỏng → mặc định."""
    try:
        return time.fromisoformat(str(v).strip()).strftime("%H:%M")
    except ValueError:
        return DEFAULT_KDL_GIO


def _overrides(entry: ConfigEntry, chosen: dict[str, Any]) -> dict[str, Any]:
    """Chỉ giữ giá trị KHÁC giá trị gốc (host/cổng: khác lúc thêm loa). Lý do: mặc định của
    bộ đàm còn CHƯA ĐO — khi có số đo và đổi mặc định, các mục chưa chỉnh tay tự theo mặc
    định mới thay vì kẹt ở số cũ."""
    goc = {**_GOC, CONF_HOST: entry.data.get(CONF_HOST), CONF_PORT: entry.data.get(CONF_PORT)}
    return {k: v for k, v in chosen.items() if k not in goc or v != goc[k]}


class R1OptionsFlow(OptionsFlowWithReload):
    """Chỉnh loa sau khi thêm (HA nạp lại mục khi lưu). Form chính chỉ còn thứ người dùng thật sự biết:

    * ``host`` + ``port`` — địa chỉ và cổng WebSocket điều khiển / EQ (đổi thì kiểm lại bằng get_info);
    * ``ha_url`` — địa chỉ HA mà loa / go2rtc gọi tới (trống = tự đoán). KIỂM NGAY khi lưu: sai dạng,
      trỏ về 127.0.0.1/localhost, hay HA không tự gọi được ``/api/r1_speaker/ping`` thì báo lỗi cụ thể
      và KHÔNG lưu gì;
    * ``rotate_intercom_key`` — sinh khoá URL bộ đàm / trigger mới;
    * ``nang_cao`` — tích để sang bước thứ hai chỉnh thông số âm thanh.

    Khoá và cổng nghe mic KHÔNG hỏi: ``async_setup_entry`` tự sinh khoá và cấp cổng riêng cho từng loa,
    IP mic lấy theo IP loa; lệnh cấu hình APK có sẵn khoá được thẻ «Kết nối» hiện cho quản trị viên.

    Bước nâng cao (mặc định CHƯA đo trên loa R1, đa số người dùng không cần đụng): bốn tham số cổng thoại
    nửa công, khử tạp / AGC / hạn đỉnh phía HA (mặc định TẮT), sáu tham số đàm thoại song công.
    """

    def __init__(self) -> None:
        self._co_ban: dict[str, Any] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None
                              ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self.config_entry
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            if not host:
                errors[CONF_HOST] = "invalid_host"
            elif (host, port) != (speaker_host(entry), speaker_port(entry)):
                try:
                    await R1Client(async_get_clientsession(self.hass), host, port).async_fetch()
                except R1Error:
                    if not await _thu_adb(host):               # loa mới reset (ADB sống, cổng điều khiển chưa có) vẫn lưu được
                        errors["base"] = "cannot_connect"
            if user_input.get(CONF_CAST_YOUTUBE) and not cast_youtube(entry) and not self.hass.services.has_service(YOUTUBE_DOMAIN, YOUTUBE_GET_STREAM):
                errors[CONF_CAST_YOUTUBE] = "can_youtube_player"      # nhạc của Cast lấy từ tích hợp đó
            url = (user_input.get(CONF_HA_URL) or "").strip()
            if not errors and url:
                loi = await kiem_tra_ha_url(
                    self.hass, url, entry.entry_id, str(entry.data.get(CONF_INTERCOM_KEY) or ""),
                    host)
                if loi:
                    errors[CONF_HA_URL] = loi
            if not errors:
                if user_input.pop(CONF_ROTATE_KEY, False):
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data,
                                     CONF_INTERCOM_KEY: secrets.token_urlsafe(24)})
                    xoa_canh_bao_khoa(self.hass, entry.entry_id)
                if user_input.pop(CONF_GHEP_LAI, False):
                    # Khoá nghe mic mới + mở lại cửa ghép: APK tự xin khoá mới, không phải copy tay.
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_MIC_LISTEN_KEY: secrets.token_urlsafe(24),
                                     CONF_MIC_CHUA_GHEP: True})
                    # Chỉ DỮ LIỆU đổi (tuỳ chọn không đổi) nên HA không tự nạp lại mục: máy chủ nghe mic đang chạy phải
                    # được nạp khoá mới tại chỗ, nếu không APK xin được khoá mới rồi bị chính HA từ chối hello.
                    may_chu = getattr(getattr(entry, "runtime_data", None), "mic_server", None)
                    if may_chu is not None:
                        may_chu.dat_khoa(entry.data[CONF_MIC_LISTEN_KEY])
                self._co_ban = {CONF_HOST: host, CONF_PORT: port, CONF_HA_URL: url.rstrip("/"),
                                CONF_ADB_SERVER: (user_input.get(CONF_ADB_SERVER) or DEFAULT_ADB_SERVER).strip(),
                                CONF_ADB_MODE: user_input.get(CONF_ADB_MODE, DEFAULT_ADB_MODE),
                                CONF_ADB_TU_DONG: user_input.get(CONF_ADB_TU_DONG, False),
                                CONF_PHIM_MA: (user_input.get(CONF_PHIM_MA) or DEFAULT_PHIM_MA).strip(),
                                CONF_PHIM_NGUON: user_input.get(CONF_PHIM_NGUON, DEFAULT_PHIM_NGUON),
                                CONF_DUONG_PHAT: user_input.get(CONF_DUONG_PHAT, DEFAULT_DUONG_PHAT),
                                CONF_AIRPLAY_PORT: user_input.get(CONF_AIRPLAY_PORT, DEFAULT_AIRPLAY_PORT),
                                CONF_TTS_SONG_SONG: user_input.get(CONF_TTS_SONG_SONG, DEFAULT_TTS_SONG_SONG),
                                CONF_HA_NHAC_XUONG: user_input.get(CONF_HA_NHAC_XUONG, DEFAULT_HA_NHAC_XUONG),
                                CONF_HA_NHAC_NAC: user_input.get(CONF_HA_NHAC_NAC, DEFAULT_HA_NHAC_NAC),
                                CONF_LOA_AO: user_input.get(CONF_LOA_AO, DEFAULT_LOA_AO),
                                CONF_LOA_AO_PORT: user_input.get(CONF_LOA_AO_PORT, DEFAULT_LOA_AO_PORT),
                                CONF_CAST_YOUTUBE: user_input.get(CONF_CAST_YOUTUBE, DEFAULT_CAST_YOUTUBE),
                                CONF_CAST_YOUTUBE_PORT: user_input.get(CONF_CAST_YOUTUBE_PORT, DEFAULT_CAST_YOUTUBE_PORT),
                                CONF_KDL_BAT: user_input.get(CONF_KDL_BAT, DEFAULT_KDL_BAT),
                                CONF_KDL_GIO: _gio_hhmm(user_input.get(CONF_KDL_GIO)),
                                CONF_KDL_NGAY: [m for m in KDL_NGAY_MA if m in user_input.get(CONF_KDL_NGAY, DEFAULT_KDL_NGAY)],
                                CONF_KDL_TU_PHUC_HOI: user_input.get(CONF_KDL_TU_PHUC_HOI, DEFAULT_KDL_TU_PHUC_HOI),
                                CONF_KENH: (user_input.get(CONF_KENH) or "").strip(),
                                CONF_KENH_KIEU: user_input.get(CONF_KENH_KIEU, DEFAULT_KENH_KIEU)}
                if user_input.get(CONF_NANG_CAO):
                    return await self.async_step_nang_cao()
                return self._luu({})
        v = user_input or {}
        return self.async_show_form(step_id="init", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_HOST, default=v.get(CONF_HOST, speaker_host(entry))): str,
            vol.Required(CONF_PORT, default=v.get(CONF_PORT, speaker_port(entry))): vol.All(
                int, vol.Range(min=1, max=65535)),
            vol.Optional(CONF_HA_URL, description={
                "suggested_value": v.get(CONF_HA_URL, ha_url(entry))}): str,
            vol.Optional(CONF_ADB_SERVER, default=v.get(CONF_ADB_SERVER, adb_settings(entry)[0])): str,
            vol.Optional(CONF_ADB_MODE, default=v.get(CONF_ADB_MODE, adb_settings(entry)[1])): vol.In(
                ["auto", "server", "direct"]),
            vol.Optional(CONF_ADB_TU_DONG, default=v.get(CONF_ADB_TU_DONG, adb_tu_dong_dong(entry))): bool,
            vol.Optional(CONF_PHIM_MA, default=v.get(CONF_PHIM_MA, ",".join(str(m) for m in sorted(phim_ma(entry))) or DEFAULT_PHIM_MA)): str,
            vol.Optional(CONF_PHIM_NGUON, default=v.get(CONF_PHIM_NGUON, phim_nguon(entry))): vol.In(["adb", "apk", "tat"]),
            vol.Optional(CONF_DUONG_PHAT, default=v.get(CONF_DUONG_PHAT, duong_phat(entry))): vol.In(list(DUONG_PHAT_GIA_TRI)),
            vol.Optional(CONF_AIRPLAY_PORT, default=v.get(CONF_AIRPLAY_PORT, airplay_port(entry))): vol.All(int, vol.Range(min=1, max=65535)),
            vol.Optional(CONF_TTS_SONG_SONG, default=v.get(CONF_TTS_SONG_SONG, tts_song_song_airplay(entry))): bool,
            vol.Optional(CONF_HA_NHAC_XUONG, default=v.get(CONF_HA_NHAC_XUONG, ha_nhac_xuong(entry))): bool,
            vol.Optional(CONF_HA_NHAC_NAC, default=v.get(CONF_HA_NHAC_NAC, ha_nhac_nac(entry))): vol.All(int, vol.Range(min=1, max=14)),
            vol.Optional(CONF_LOA_AO, default=v.get(CONF_LOA_AO, loa_ao(entry))): bool,
            vol.Optional(CONF_LOA_AO_PORT, default=v.get(CONF_LOA_AO_PORT, loa_ao_port_dat(entry))): vol.All(int, vol.Range(min=0, max=65535)),
            vol.Optional(CONF_CAST_YOUTUBE, default=v.get(CONF_CAST_YOUTUBE, cast_youtube(entry))): bool,
            vol.Optional(CONF_CAST_YOUTUBE_PORT, default=v.get(CONF_CAST_YOUTUBE_PORT, cast_youtube_port_dat(entry))): vol.All(
                int, vol.Range(min=0, max=65535)),
            vol.Optional(CONF_KDL_BAT, default=v.get(CONF_KDL_BAT, khoi_dong_lai_bat(entry))): bool,
            vol.Optional(CONF_KDL_GIO, default=v.get(CONF_KDL_GIO, khoi_dong_lai_gio(entry).strftime("%H:%M:%S"))): selector.TimeSelector(),
            vol.Optional(CONF_KDL_NGAY, default=v.get(CONF_KDL_NGAY, [m for m in KDL_NGAY_MA if m in khoi_dong_lai_ngay(entry)])):
                selector.SelectSelector(selector.SelectSelectorConfig(
                    options=list(KDL_NGAY_MA), multiple=True, mode=selector.SelectSelectorMode.LIST, translation_key="khoi_dong_lai_ngay")),
            vol.Optional(CONF_KDL_TU_PHUC_HOI, default=v.get(CONF_KDL_TU_PHUC_HOI, khoi_dong_lai_khi_treo(entry))): bool,
            vol.Optional(CONF_ROTATE_KEY, default=False): bool,
            vol.Optional(CONF_GHEP_LAI, default=False): bool,
            vol.Optional(CONF_NANG_CAO, default=False): bool,
            # NV292: kênh đàm thoại loa–loa (các loa khai cùng tên thì thành một kênh).
            vol.Optional(CONF_KENH, default=v.get(CONF_KENH, kenh_ten(entry))): str,
            vol.Optional(CONF_KENH_KIEU, default=v.get(CONF_KENH_KIEU, kenh_kieu(entry))): vol.In(list(KENH_KIEU)),
        }))

    def _luu(self, nang_cao: dict[str, Any]) -> ConfigFlowResult:
        """Gộp: khoá ẩn đang có + bước nâng cao (nếu đã qua) + bước chính. Bước nâng cao bị bỏ qua thì giữ nguyên
        các số nâng cao đang lưu, không đặt lại về mặc định."""
        entry = self.config_entry
        giu = {k: v for k, v in entry.options.items() if k in _AN}
        if not nang_cao:
            giu.update({k: v for k, v in entry.options.items() if k in _GOC and k not in _AN
                        and k != CONF_HA_URL})
        return self.async_create_entry(data=_overrides(entry, {**giu, **nang_cao, **self._co_ban}))

    async def async_step_nang_cao(self, user_input: dict[str, Any] | None = None
                                  ) -> ConfigFlowResult:
        entry = self.config_entry
        if user_input is not None:
            return self._luu({
                CONF_TALK_THRESHOLD_DB: user_input[CONF_TALK_THRESHOLD_DB],
                CONF_TALK_SILENCE: user_input[CONF_TALK_SILENCE],
                CONF_TALK_PREROLL: user_input[CONF_TALK_PREROLL],
                CONF_TALK_TAIL: user_input[CONF_TALK_TAIL],
                **{k: user_input.get(k, d) for k, d in _DSP_GOC.items()
                   if k in (CONF_NOISE_ENABLE, CONF_NOISE_STRENGTH_DB, CONF_NOISE_VOICE_DB,
                            CONF_AGC_ENABLE, CONF_AGC_TARGET_DB, CONF_AGC_MAX_GAIN_DB,
                            CONF_AGC_SILENCE_DB, CONF_LIMITER_ENABLE, CONF_LIMITER_CEILING)},
                CONF_DUPLEX_VAD_THRESHOLD: user_input[CONF_DUPLEX_VAD_THRESHOLD],
                CONF_DUPLEX_PREROLL: user_input[CONF_DUPLEX_PREROLL],
                CONF_DUPLEX_HANGOVER: user_input[CONF_DUPLEX_HANGOVER],
                CONF_DUPLEX_MAX_S: user_input[CONF_DUPLEX_MAX_S],
                CONF_DUPLEX_DUCK: user_input.get(CONF_DUPLEX_DUCK, DEFAULT_DUPLEX_DUCK),
                CONF_DUPLEX_DUCK_DB: user_input[CONF_DUPLEX_DUCK_DB],
                CONF_DUPLEX_VONG_TRE: user_input.get(CONF_DUPLEX_VONG_TRE, DEFAULT_DUPLEX_VONG_TRE),
                CONF_DUPLEX_VONG_TRE_THAP_MS: user_input[CONF_DUPLEX_VONG_TRE_THAP_MS],
                CONF_DUPLEX_VONG_TRE_CAO_MS: user_input[CONF_DUPLEX_VONG_TRE_CAO_MS],
                CONF_DUPLEX_VONG_TRE_TY_LE: user_input[CONF_DUPLEX_VONG_TRE_TY_LE],
                CONF_DUPLEX_GHI_MAU: user_input.get(CONF_DUPLEX_GHI_MAU, DEFAULT_DUPLEX_GHI_MAU),
                CONF_DUPLEX_MIC_GAIN_DB: user_input[CONF_DUPLEX_MIC_GAIN_DB],
                CONF_DUPLEX_CONG_ON: user_input.get(CONF_DUPLEX_CONG_ON, DEFAULT_DUPLEX_CONG_ON),
                CONF_DUPLEX_CONG_ON_NGUONG_DB: user_input[CONF_DUPLEX_CONG_ON_NGUONG_DB],
                CONF_DUPLEX_CONG_ON_GIAM_DB: user_input[CONF_DUPLEX_CONG_ON_GIAM_DB],
                CONF_DUPLEX_CONG_ON_DUOI_MS: user_input[CONF_DUPLEX_CONG_ON_DUOI_MS]})
        v = {}
        talk = TalkSettings.from_entry(entry)
        duplex = DuplexSettings.from_entry(entry)
        noise, agc, lim = noise_settings(entry), agc_settings(entry), limiter_settings(entry)
        dsp = {
            CONF_NOISE_ENABLE: (noise.enabled, bool),
            CONF_NOISE_STRENGTH_DB: (noise.strength_db, vol.All(
                vol.Coerce(float), vol.Range(min=0, max=40))),
            CONF_NOISE_VOICE_DB: (noise.voice_db, vol.All(
                vol.Coerce(float), vol.Range(min=0.5, max=12))),
            CONF_AGC_ENABLE: (agc.enabled, bool),
            CONF_AGC_TARGET_DB: (agc.target_db, vol.All(
                vol.Coerce(float), vol.Range(min=-50, max=-3))),
            CONF_AGC_MAX_GAIN_DB: (agc.max_gain_db, vol.All(
                vol.Coerce(float), vol.Range(min=0, max=40))),
            CONF_AGC_SILENCE_DB: (agc.silence_db, vol.All(
                vol.Coerce(float), vol.Range(min=-90, max=-20))),
            CONF_LIMITER_ENABLE: (lim.enabled, bool),
            CONF_LIMITER_CEILING: (lim.ceiling, vol.All(
                vol.Coerce(float), vol.Range(min=0.1, max=1.0))),
        }
        return self.async_show_form(step_id="nang_cao", data_schema=vol.Schema({
            vol.Required(CONF_TALK_THRESHOLD_DB,
                         default=v.get(CONF_TALK_THRESHOLD_DB, talk.threshold_db)): vol.All(
                             vol.Coerce(float), vol.Range(min=-90, max=-5)),
            vol.Required(CONF_TALK_SILENCE, default=v.get(CONF_TALK_SILENCE, talk.silence_s)):
                vol.All(vol.Coerce(float), vol.Range(min=0.2, max=10)),
            vol.Required(CONF_TALK_PREROLL, default=v.get(CONF_TALK_PREROLL, talk.preroll_s)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=2)),
            vol.Required(CONF_TALK_TAIL, default=v.get(CONF_TALK_TAIL, talk.tail_s)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
            **{vol.Required(k, default=v.get(k, cur)): typ for k, (cur, typ) in dsp.items()},
            vol.Required(CONF_DUPLEX_VAD_THRESHOLD,
                         default=v.get(CONF_DUPLEX_VAD_THRESHOLD, duplex.vad_threshold)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=0.95)),
            vol.Required(CONF_DUPLEX_PREROLL,
                         default=v.get(CONF_DUPLEX_PREROLL, duplex.preroll_s)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=2)),
            vol.Required(CONF_DUPLEX_HANGOVER,
                         default=v.get(CONF_DUPLEX_HANGOVER, duplex.hangover_s)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
            vol.Required(CONF_DUPLEX_MAX_S, default=v.get(CONF_DUPLEX_MAX_S, duplex.max_s)):
                vol.All(vol.Coerce(float), vol.Range(min=60, max=86400)),
            vol.Required(CONF_DUPLEX_DUCK, default=v.get(CONF_DUPLEX_DUCK, duplex.duck)): bool,
            vol.Required(CONF_DUPLEX_DUCK_DB,
                         default=v.get(CONF_DUPLEX_DUCK_DB, duplex.duck_db)):
                vol.All(vol.Coerce(float), vol.Range(min=-90, max=-5)),
            vol.Required(CONF_DUPLEX_VONG_TRE, default=v.get(CONF_DUPLEX_VONG_TRE, duplex.vong_tre)): bool,
            vol.Required(CONF_DUPLEX_VONG_TRE_THAP_MS,
                         default=v.get(CONF_DUPLEX_VONG_TRE_THAP_MS, duplex.vong_tre_thap_ms)):
                vol.All(vol.Coerce(float), vol.Range(min=50, max=2000)),
            vol.Required(CONF_DUPLEX_VONG_TRE_CAO_MS,
                         default=v.get(CONF_DUPLEX_VONG_TRE_CAO_MS, duplex.vong_tre_cao_ms)):
                vol.All(vol.Coerce(float), vol.Range(min=100, max=3000)),
            vol.Required(CONF_DUPLEX_VONG_TRE_TY_LE,
                         default=v.get(CONF_DUPLEX_VONG_TRE_TY_LE, duplex.vong_tre_ty_le)):
                vol.All(vol.Coerce(float), vol.Range(min=0.5, max=8)),
            vol.Required(CONF_DUPLEX_GHI_MAU,
                         default=bool(v.get(CONF_DUPLEX_GHI_MAU, duplex.ghi_mau))): bool,
            vol.Required(CONF_DUPLEX_MIC_GAIN_DB,
                         default=v.get(CONF_DUPLEX_MIC_GAIN_DB, duplex.mic_gain_db)):
                vol.All(vol.Coerce(float), vol.Range(min=0, max=30)),
            vol.Required(CONF_DUPLEX_CONG_ON,
                         default=bool(v.get(CONF_DUPLEX_CONG_ON, duplex.cong_on))): bool,
            vol.Required(CONF_DUPLEX_CONG_ON_NGUONG_DB,
                         default=v.get(CONF_DUPLEX_CONG_ON_NGUONG_DB, duplex.cong_on_nguong_db)):
                vol.All(vol.Coerce(float), vol.Range(min=3, max=25)),
            vol.Required(CONF_DUPLEX_CONG_ON_GIAM_DB,
                         default=v.get(CONF_DUPLEX_CONG_ON_GIAM_DB, duplex.cong_on_giam_db)):
                vol.All(vol.Coerce(float), vol.Range(min=6, max=40)),
            vol.Required(CONF_DUPLEX_CONG_ON_DUOI_MS,
                         default=v.get(CONF_DUPLEX_CONG_ON_DUOI_MS, duplex.cong_on_duoi_ms)):
                vol.All(vol.Coerce(float), vol.Range(min=50, max=1000)),
        }))
