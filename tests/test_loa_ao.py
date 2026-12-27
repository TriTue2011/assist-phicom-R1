"""Loa DLNA ảo (``loa_ao.py``): máy khách UPnP THẬT (``async_upnp_client``) điều khiển qua HTTP, ra loa AirPlay / DLNA giả.

Phần dò tìm SSDP bị tắt trong test (không có multicast); mọi thứ khác là đường chạy thật."""

import asyncio
import socket
from unittest import mock

import pytest
from aiohttp import web
from async_upnp_client.aiohttp import AiohttpSessionRequester
from async_upnp_client.client_factory import UpnpFactory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.r1_speaker import loa_ao
from custom_components.r1_speaker import media_player as r1_mp
from custom_components.r1_speaker.const import DOMAIN

from .test_airplay_song_song import LOA, Nguon, _nhanh_hon, dmr, nguon, raop  # noqa: F401 — fixture dùng chung

YT = "http://127.0.0.1:8018/stream/" + "a" * 32 + ".m4a"
YT2 = "http://127.0.0.1:8018/stream/" + "b" * 32 + ".m4a"
HA_BAI = "http://stream.example/ha.mp3"
DIDL = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"><item id="0" parentID="-1" restricted="1">'
        '<dc:title>Nguyệt Lão &amp; 《财神爷》 | "Vietsub"</dc:title><upnp:artist>Lâm Vị Hy</upnp:artist>'
        '<upnp:albumArtURI>https://img.example/a.jpg</upnp:albumArtURI><upnp:class>object.item.audioItem.musicTrack</upnp:class>'
        '<res protocolInfo="http-get:*:audio/mp4:*" duration="0:03:20.000">x</res></item></DIDL-Lite>')


def cong_trong() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App:
    """Bộ điều khiển DLNA (đóng vai tube2upnp / app điện thoại)."""

    def __init__(self, dev):
        self.dev = dev

    async def goi(self, ten, sv="AVTransport", **kw):
        kenh = {"Channel": "Master"} if ten in ("GetVolume", "SetVolume", "GetMute", "SetMute") else {}
        return await self.dev.service(f"urn:schemas-upnp-org:service:{sv}:1").action(ten).async_call(InstanceID=0, **kenh, **kw)

    async def rc(self, ten, **kw):
        return await self.goi(ten, "RenderingControl", **kw)

    async def tt(self):
        return (await self.goi("GetTransportInfo"))["CurrentTransportState"]

    async def cho(self, mong, han=8.0):
        async with asyncio.timeout(han):
            while (tt := await self.tt()) != mong:
                await asyncio.sleep(0.05)
        return tt

    async def phat(self, uri=YT, didl=DIDL):
        await self.goi("Stop")
        await self.goi("SetAVTransportURI", CurrentURI=uri, CurrentURIMetaData=didl)
        await self.goi("Play", Speed="1")
        await self.cho("PLAYING")


async def _dung(hass, r1, raop, che_do="airplay", **tuy_chon):  # noqa: F811
    r1.state["dlna_open"], r1.state["airplay_open"] = False, True
    cong = cong_trong()
    e = MockConfigEntry(domain=DOMAIN, data={"host": "127.0.0.1", "port": r1.port}, unique_id=f"127.0.0.1:{r1.port}",
                        options={"duong_phat": che_do, "airplay_port": raop.port, "loa_ao": True, "loa_ao_port": cong, **tuy_chon})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    dev = await UpnpFactory(AiohttpSessionRequester(async_get_clientsession(hass))).async_create_device(f"http://127.0.0.1:{cong}/device.xml")
    return e, App(dev)


@pytest.fixture(autouse=True)
def _khong_ssdp():
    async def bo_qua(self):
        return None

    with (mock.patch.object(loa_ao.MayChu, "_async_start_ssdp", new=bo_qua),
          mock.patch.object(loa_ao.network, "async_get_source_ip", new=mock.AsyncMock(return_value="127.0.0.1"))):
        yield


def _loa(hass):
    return hass.data[DOMAIN][r1_mp.HOA_LOA][LOA]


async def _ha_phat(hass, url=HA_BAI, **kw):
    await hass.services.async_call("media_player", "play_media", {
        "entity_id": LOA, "media_content_id": url, "media_content_type": "music", **kw}, blocking=True)


async def _nut(hass, lenh, **kw):
    await hass.services.async_call("media_player", lenh, {"entity_id": LOA, **kw}, blocking=True)


async def test_mac_dinh_tat_thi_khong_mo_cong(hass, r1, raop):  # noqa: F811
    from .test_r1 import _them
    await _them(hass, r1)
    assert _loa(hass)._loa_ao is None


async def test_cast_ra_airplay_co_ten_anh_va_nut(hass, r1, raop, dmr, nguon):  # noqa: F811
    e, app = await _dung(hass, r1, raop)
    assert app.dev.device_type == "urn:schemas-upnp-org:device:MediaRenderer:1" and app.dev.friendly_name == "Phicomm R1"
    assert await app.tt() == "NO_MEDIA_PRESENT"
    nguon.so_goi[YT] = 4000
    await app.phat()
    a = hass.states.get(LOA)
    assert a.state == "playing" and a.attributes["duong_phat"] == "airplay" and a.attributes["nguon_ngoai"] == "youtube_cast"
    assert a.attributes["media_title"] == 'Nguyệt Lão & 《财神爷》 | "Vietsub"' and a.attributes["media_artist"] == "Lâm Vị Hy"
    assert _loa(hass).media_image_url == "https://img.example/a.jpg"
    assert a.attributes["supported_features"] & 48 == 48                   # Bài kế / Bài trước
    vt = await app.goi("GetPositionInfo")
    assert vt["TrackURI"] == YT and vt["TrackDuration"] == "0:03:20" and "Lâm Vị Hy" in vt["TrackMetaData"]
    assert dmr.called("SetAVTransportURI") == []                          # đúng «Đường phát»: không đụng DLNA của loa
    # tạm dừng / phát tiếp / tua từ app
    await app.goi("Pause")
    assert await app.tt() == "PAUSED_PLAYBACK" and hass.states.get(LOA).state == "paused"
    await app.goi("Play", Speed="1")
    await app.cho("PLAYING")
    await app.goi("Seek", Unit="REL_TIME", Target="0:01:40")
    assert nguon.goi[-1] == (YT, 100.0)
    # đổi bài
    await app.phat(YT2, "")
    assert hass.states.get(LOA).attributes["media_title"] == "Home Assistant" and "entity_picture" not in hass.states.get(LOA).attributes
    # tạm dừng trên thẻ → app thấy
    await _nut(hass, "media_pause")
    assert await app.tt() == "PAUSED_PLAYBACK"


async def test_duong_dlna_van_dung_duoc(hass, r1, raop, dmr, nguon):  # noqa: F811
    _, app = await _dung(hass, r1, raop, "dlna")
    await app.phat()
    assert [d["CurrentURI"] for d in dmr.called("SetAVTransportURI")] == [YT] and nguon.goi == []


async def test_het_bai_moi_la_stopped(hass, r1, raop, nguon):  # noqa: F811
    _, app = await _dung(hass, r1, raop)
    nguon.so_goi[YT] = 60
    await app.phat()
    await app.cho("STOPPED")
    assert (await app.goi("GetTransportInfo"))["CurrentTransportStatus"] == "OK"


async def test_ha_phat_thi_cast_nhuong_va_khong_dung_nham_nhac_ha(hass, r1, raop, nguon):  # noqa: F811
    _, app = await _dung(hass, r1, raop)
    nguon.so_goi.update({YT: 4000, HA_BAI: 4000})
    await app.phat()
    await app.goi("Seek", Unit="REL_TIME", Target="0:01:40")
    await _ha_phat(hass)
    assert await app.tt() == "PAUSED_PLAYBACK"                            # KHÔNG phải STOPPED: tube2upnp không được sang bài kế
    assert 100 <= loa_ao.giay((await app.goi("GetPositionInfo"))["RelTime"]) < 110
    a = hass.states.get(LOA).attributes
    assert a["media_content_id"] == HA_BAI and "nguon_ngoai" not in a
    # điện thoại tạm dừng / ngắt cast: nhạc của HA vẫn phát
    await app.goi("Pause")
    await app.goi("Stop")
    assert hass.states.get(LOA).state == "playing" and hass.states.get(LOA).attributes["media_content_id"] == HA_BAI


async def test_bam_dung_tren_the_roi_phat_lai_o_app(hass, r1, raop, nguon):  # noqa: F811
    _, app = await _dung(hass, r1, raop)
    nguon.so_goi[YT] = 4000
    await app.phat()
    await app.goi("Seek", Unit="REL_TIME", Target="0:01:40")
    await _nut(hass, "media_stop")
    assert hass.states.get(LOA).state == "idle" and await app.tt() == "PAUSED_PLAYBACK"
    await app.goi("Play", Speed="1")
    await app.cho("PLAYING")
    assert nguon.goi[-1][0] == YT and 99 <= nguon.goi[-1][1] < 110         # tiếp tục chỗ đã dừng, không phát lại từ đầu


async def test_cast_go_loa_khoi_phien_youtube_truoc_khi_phat(hass, r1, raop, nguon):  # noqa: F811
    e, app = await _dung(hass, r1, raop)
    yt = MockConfigEntry(domain="tritue_youtube_player")
    yt.add_to_hass(hass)
    thu_tu = []

    async def go(call):
        thu_tu.append((dict(call.data), [u for u, _ in nguon.goi]))
        hass.states.async_set("media_player.yt", "idle", {"config_entry_id": yt.entry_id, "sessions": []})

    async def skip(call):
        thu_tu.append("skip")
    hass.services.async_register("tritue_youtube_player", "remove_players", go)
    hass.services.async_register("tritue_youtube_player", "skip", skip)
    hass.states.async_set("media_player.yt", "playing", {
        "config_entry_id": yt.entry_id, "sessions": [{"session_id": "s1", "output_entity_ids": [LOA, "media_player.khac"]}]})
    await app.phat()
    assert thu_tu == [({"entry_id": yt.entry_id, "entity_id": [LOA]}, [])]  # chỉ loa này, và TRƯỚC khi mở luồng


async def test_bai_ke_tren_the_goi_tube2upnp(hass, r1, raop, nguon):  # noqa: F811
    thay = []

    async def nhan(req):
        if req.headers.get("X-Tube2upnp") != "1":            # như tube2upnp thật (csrfOk)
            return web.json_response({"error": "Cross-site request refused"}, status=403)
        thay.append((req.path, await req.json()))
        return web.json_response({"ok": True}, status=200 if len(thay) < 3 else 409)
    proxy = web.Application()
    proxy.router.add_post("/api/renderers/{id}/control", nhan)
    chay = web.AppRunner(proxy)
    await chay.setup()
    cong = cong_trong()
    await web.TCPSite(chay, "127.0.0.1", cong).start()
    _, app = await _dung(hass, r1, raop, cast_proxy=f"http://127.0.0.1:{cong}/")
    nguon.so_goi[YT] = 4000
    await app.phat()
    await _nut(hass, "media_next_track")
    await _nut(hass, "media_previous_track")
    duong = f"/api/renderers/{_loa(hass)._loa_ao.udn}/control"
    assert thay == [(duong, {"action": "next"}), (duong, {"action": "previous"})]
    with pytest.raises(HomeAssistantError):
        await _nut(hass, "media_next_track")
    await chay.cleanup()


async def test_tin_bao_khi_dang_cast(hass, r1, raop, nguon):  # noqa: F811
    _, app = await _dung(hass, r1, raop)
    tin = "http://stream.example/tin.mp3"
    nguon.so_goi.update({YT: 4000, tin: 120})
    await app.phat()
    thay = []
    await _ha_phat(hass, tin, announce=True)
    async with asyncio.timeout(15):
        while not (nguon.goi[-1][0] == YT and len(nguon.goi) > 2 and hass.states.get(LOA).state == "playing"):
            thay.append(await app.tt())
            await asyncio.sleep(0.05)
    assert set(thay) <= {"PAUSED_PLAYBACK", "PLAYING"} and "PAUSED_PLAYBACK" in thay, thay
    await app.cho("PLAYING")
    assert hass.states.get(LOA).attributes["nguon_ngoai"] == "youtube_cast"
    assert hass.states.get(LOA).attributes["media_artist"] == "Lâm Vị Hy"


async def test_luong_hong_bao_loi(hass, r1, raop, nguon):  # noqa: F811
    _, app = await _dung(hass, r1, raop)
    nguon.hong.add(YT)
    await app.goi("SetAVTransportURI", CurrentURI=YT, CurrentURIMetaData="<không phải xml")
    await app.goi("Play", Speed="1")
    await app.cho("STOPPED")
    assert (await app.goi("GetTransportInfo"))["CurrentTransportStatus"] == "ERROR_OCCURRED"


async def test_am_luong(hass, r1, raop):  # noqa: F811
    _, app = await _dung(hass, r1, raop)
    may = _loa(hass).coordinator.mic_server
    may.am_luong = (6, 15)

    async def gui(v):
        may.am_luong = (v, 15)
    with mock.patch.object(may, "gui_am_luong", new=gui):
        assert (await app.rc("GetVolume"))["CurrentVolume"] == 40
        await app.rc("SetVolume", DesiredVolume=55)
        assert may.am_luong[0] == 8 and (await app.rc("GetVolume"))["CurrentVolume"] == 55     # trả đúng số app đặt
        may.am_luong = (3, 15)                                                   # vặn ở loa
        assert (await app.rc("GetVolume"))["CurrentVolume"] == 20
        await app.rc("SetVolume", DesiredVolume=0)
        await app.rc("SetMute", DesiredMute=False)
        assert may.am_luong[0] == 0


async def test_tu_choi_dia_chi_la_va_ngoai_mang_nha(hass, r1, raop):  # noqa: F811
    from async_upnp_client.exceptions import UpnpError
    _, app = await _dung(hass, r1, raop)
    with pytest.raises(UpnpError):
        await app.goi("SetAVTransportURI", CurrentURI="file:///etc/passwd", CurrentURIMetaData="")
    tl = await loa_ao._chi_mang_nha(mock.Mock(remote="8.8.8.8"), mock.AsyncMock())
    assert tl.status == 403


async def test_tat_tich_hop_dong_cong(hass, r1, raop):  # noqa: F811
    e, _ = await _dung(hass, r1, raop)
    assert await hass.config_entries.async_unload(e.entry_id)
    await hass.async_block_till_done()
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1", e.options["loa_ao_port"])) != 0
