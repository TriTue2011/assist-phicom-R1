"""Nhận Cast từ app YouTube: máy chủ YouTube GIẢ nói đúng giao thức lounge qua HTTP thật, ra loa AirPlay giả.

Kiểm với YouTube thật: ``python tools/thu_cast_youtube.py``."""

import asyncio
import json
import socket
from unittest import mock

import pytest
from aiohttp import web
from async_upnp_client.utils import CaseInsensitiveDict
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.r1_speaker import airplay, may_chu, nguon_ngoai
from custom_components.r1_speaker import media_player as r1_mp
from custom_components.r1_speaker.cast_youtube import ban_va, bo_nhan, giao_thuc, phien
from custom_components.r1_speaker.cast_youtube.hang_doi import HangDoi
from custom_components.r1_speaker.const import DOMAIN

from .test_airplay_song_song import LOA, Nguon, _nhanh_hon, dmr, nguon, raop  # noqa: F401 — fixture dùng chung

A, B, C, D = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd"
HA_BAI = "http://stream.example/ha.mp3"


def cong_trong() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def luong(video):
    return f"http://127.0.0.1:8099/api/stream/{video}"


class YouTubeGia:
    """Máy chủ YouTube giả + điện thoại."""

    def __init__(self):
        self.so, self.lan_mo, self.ghep, self.gui, self.kenh = 10, 0, [], [], None
        self.sid_hong = False
        self.bai_ke = D
        self.oembed = []
        self.co = asyncio.Event()

    def app(self):
        app = web.Application()
        app.router.add_get("/api/lounge/pairing/generate_screen_id", self._man_hinh)
        app.router.add_post("/api/lounge/pairing/get_lounge_token_batch", self._the)
        app.router.add_post("/api/lounge/pairing/register_pairing_code", self._ghep)
        app.router.add_route("*", "/api/lounge/bc/bind", self._bind)
        app.router.add_post("/youtubei/v1/next", self._ke)
        app.router.add_get("/oembed", self._ten_bai)
        return app

    async def _man_hinh(self, req):
        assert req.query["enable_screen_id_secret_generation"] == "true"
        return web.json_response({"screenId": "man1", "screenIdSecret": "bimat"})

    async def _the(self, req):
        return web.json_response({"screens": [{"loungeToken": "the"}]})

    async def _ghep(self, req):
        d = dict(await req.post())
        if d.get("screenIdSecret") != "bimat":
            return web.Response(status=403)
        self.ghep.append(d)
        return web.Response()

    async def _ten_bai(self, req):
        video = req.query["url"].removeprefix("https://www.youtube.com/watch?v=")
        self.oembed.append(video)
        if video == B:                                                     # bài riêng tư
            return web.Response(status=401, text="Unauthorized")
        return web.json_response({"title": f"Tên {video[0]}", "author_name": "Sơn Tùng M-TP - Topic", "thumbnail_url": "https://i.ytimg.com/o.jpg"})

    async def _ke(self, req):
        return web.json_response({"contents": {"singleColumnWatchNextResults": {"autoplay": {"autoplay": {"sets": [{
            "autoplayVideoRenderer": {"autonavEndpointRenderer": {"endpoint": {"watchEndpoint": {"videoId": self.bai_ke}}}}}]}}}}})

    @staticmethod
    def goi(tin):
        chu = json.dumps(tin)
        return f"{len(chu)}\n{chu}\n".encode()

    async def _bind(self, req):
        q = req.query
        assert q["screenIdSecret"] == "bimat" and q["loungeIdToken"] == "the"
        if "SID" not in q:
            self.lan_mo += 1
            self.sid_hong = False
            self.so += 2
            return web.Response(body=self.goi([[self.so - 1, ["c", f"sid{self.lan_mo}", "", 8]], [self.so, ["S", "gs"]]]))
        if self.sid_hong or q["SID"] != f"sid{self.lan_mo}":
            return web.Response(status=400, text="Unknown SID")
        if req.method == "POST":
            d = dict(await req.post())
            self.gui.append([(d[f"req{i}__sc"], {k.split("_", 1)[1]: v for k, v in d.items() if k.startswith(f"req{i}_") and k != f"req{i}__sc"})
                             for i in range(int(d["count"]))])
            return web.Response(text="ok")
        self.kenh = kenh = web.StreamResponse()
        await kenh.prepare(req)
        self.co.set()
        while req.transport is not None and not req.transport.is_closing():   # tới khi bên kia ngắt
            await asyncio.sleep(0.02)
        return kenh                                                        # không phải self.kenh: lúc này có thể đã là kênh của phiên sau

    # ── vai điện thoại ──

    async def lenh(self, ten, nd=None, cat=False):
        await asyncio.wait_for(self.co.wait(), 5)
        self.so += 1
        d = self.goi([[self.so, [ten] if nd is None else [ten, nd]]])
        for khuc in ([d[:9], d[9:]] if cat else [d]):
            await self.kenh.write(khuc)
            await asyncio.sleep(0.01)

    async def noi(self, may=("dt1",), ngat=False, atp=True):
        await self.lenh("loungeStatus", {"devices": json.dumps([
            {"type": "LOUNGE_SCREEN", "id": "loa"},
            *({"type": "REMOTE_CONTROL", "id": m, "name": "Máy " + m, "capabilities": "que,atp" if atp else "que"} for m in may)]),
            "connectionEventDetails": json.dumps({"deviceId": "dt1", "ui": "true" if ngat else "false"})})

    async def phat(self, video, videos=None, **kw):
        videos = videos or [video]
        await self.lenh("setPlaylist", {"videoId": video, "videoIds": ",".join(videos), "currentIndex": str(videos.index(video)),
                                        "currentTime": "0", "listId": "RQ1", **kw})

    def cuoi(self, ten):
        return next((nd for goi in reversed(self.gui) for t, nd in reversed(goi) if t == ten), None)

    async def cho(self, ten, han=8.0, **mong):
        async with asyncio.timeout(han):
            while not ((nd := self.cuoi(ten)) is not None and all(nd.get(k) == v for k, v in mong.items())):
                await asyncio.sleep(0.02)
        return nd


@pytest.fixture
async def yt(monkeypatch):
    g = YouTubeGia()
    chay = web.AppRunner(g.app(), shutdown_timeout=0.1)
    await chay.setup()
    cong = cong_trong()
    await web.TCPSite(chay, "127.0.0.1", cong).start()
    monkeypatch.setattr(giao_thuc, "GOC", f"http://127.0.0.1:{cong}")
    yield g
    await chay.cleanup()


@pytest.fixture(autouse=True)
def _khong_ssdp(monkeypatch):
    async def bo_qua(self):
        return None
    monkeypatch.setattr(may_chu.MayChu, "_async_start_ssdp", bo_qua)
    monkeypatch.setattr(nguon_ngoai.network, "async_get_source_ip", mock.AsyncMock(return_value="127.0.0.1"))
    monkeypatch.setattr(phien, "CHO_DAU", 0.05)
    monkeypatch.setattr(bo_nhan, "CHO_BAM_TIEP", 0.05)


class Bo:
    def __init__(self, hass, e, cong, xin, hong, bo_khoa):
        self.hass, self.e, self.cong, self.xin, self.hong, self.bo_khoa = hass, e, cong, xin, hong, bo_khoa

    @property
    def cast(self) -> bo_nhan.CastYouTube:
        return self.hass.data[DOMAIN][r1_mp.HOA_LOA][LOA]._nguon_ngoai[0]

    async def dial(self, than="pairingCode=ma1&theme=cl", **kw):
        async with async_get_clientsession(self.hass).post(f"http://127.0.0.1:{self.cong}/apps/YouTube", data=than, **kw) as tl:
            return tl.status

    async def nut(self, lenh, **kw):
        await self.hass.services.async_call("media_player", lenh, {"entity_id": LOA, **kw}, blocking=True)

    def viec(self):
        return [t.get_name() for t in asyncio.all_tasks() if " cast " in t.get_name() or "cast_youtube" in t.get_name()]


@pytest.fixture
async def bo(hass, r1, raop, nguon, yt):  # noqa: F811
    may = MockConfigEntry(domain="tritue_youtube_player", state=ConfigEntryState.LOADED)
    may.add_to_hass(hass)
    xin, hong, bo_khoa = [], set(), set()

    async def get_stream(call):
        xin.append(call.data["target"])
        if call.data["target"] in hong:
            raise HomeAssistantError("bài không phát được")
        v = call.data["target"]
        kq = {"stream_url": luong(v), "media_content_type": "audio/mp4", "expires_in": 3600, "title": f"Bài {v[0]}", "artist": "Ca sĩ",
              "thumbnail": "https://img.example/a.jpg", "duration": 200}
        return {k: gt for k, gt in kq.items() if k not in bo_khoa}
    hass.services.async_register("tritue_youtube_player", "get_stream", get_stream, supports_response=SupportsResponse.ONLY)
    for v in (A, B, C, D):
        nguon.so_goi[luong(v)] = 4000
    nguon.so_goi[HA_BAI] = 4000
    r1.state["dlna_open"], r1.state["airplay_open"] = False, True
    cong = cong_trong()
    e = MockConfigEntry(domain=DOMAIN, data={"host": "127.0.0.1", "port": r1.port}, unique_id=f"127.0.0.1:{r1.port}",
                        options={"duong_phat": "airplay", "airplay_port": raop.port, "cast_youtube": True, "cast_youtube_port": cong})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return Bo(hass, e, cong, xin, hong, bo_khoa)


async def _cast(bo, yt, video=A, videos=None, **kw):
    assert await bo.dial() == 201
    await yt.noi()
    await yt.phat(video, videos, **kw)
    await yt.cho("nowPlaying", videoId=video, state="1")


# ── DIAL ─────────────────────────────────────────────────────────────────────


async def test_tra_loi_do_tim_co_dau_cach_sau_hai_cham(hass, bo):
    """App YouTube Android bỏ qua gói viết liền «LOCATION:http…» nên không hiện loa."""
    tl = may_chu.TraLoiDoTim(bo.cast._may_chu._device, source=("127.0.0.1", 0))
    st = "urn:dial-multiscreen-org:service:dial:1"
    goi, = tl._build_responses(CaseInsensitiveDict({"st": st}))
    assert goi.endswith(b"\r\n\r\n")
    dau, *dong = goi.decode().rstrip().split("\r\n")
    assert dau == "HTTP/1.1 200 OK" and all(": " in d for d in dong)
    h = dict(d.split(": ", 1) for d in dong)
    assert h["LOCATION"] == f"http://127.0.0.1:{bo.cong}/dd.xml" and h["ST"] == st and h["USN"].endswith(f"::{st}")


async def test_dial_app_thay_loa_va_mo_phien(hass, bo, yt):
    http = async_get_clientsession(hass)
    async with http.get(f"http://127.0.0.1:{bo.cong}/dd.xml") as tl:
        assert tl.headers["Application-URL"] == f"http://127.0.0.1:{bo.cong}/apps" and "Phicomm R1" in await tl.text()
    async with http.get(f"http://127.0.0.1:{bo.cong}/apps/YouTube") as tl:
        assert "<state>stopped</state>" in await tl.text()
    assert yt.lan_mo == 0 and bo.viec() == []                              # rảnh: chưa có kết nối nào tới YouTube
    assert await bo.dial() == 201
    assert yt.ghep[0]["pairing_code"] == "ma1" and yt.ghep[0]["screen_name"] == "Phicomm R1"
    async with http.get(f"http://127.0.0.1:{bo.cong}/apps/YouTube") as tl:
        assert "<state>running</state>" in await tl.text()


async def test_dial_tu_choi_lenh_sai_trang_la_va_than_to(hass, bo, yt):
    assert await bo.dial("theme=cl") == 400
    assert await bo.dial(headers={"Origin": "https://trang-la.example"}) == 403
    assert await bo.dial("a" * 5000) == 413
    assert yt.lan_mo == 0
    assert await bo.dial(headers={"Origin": "https://www.youtube.com"}) == 201


async def test_chua_co_youtube_player_thi_bao_ro(hass, bo, yt, caplog):
    hass.services.async_remove("tritue_youtube_player", "get_stream")
    assert await bo.dial() == 503 and "TriTue YouTube Player" in caplog.text


async def test_dang_nho_man_hinh_qua_lan_khoi_dong(hass, bo, yt, hass_storage):
    assert await bo.dial() == 201
    luu = hass_storage[f"r1_speaker.cast.{bo.e.entry_id}"]["data"]["cl"]
    assert (luu["ma"], luu["bi_mat"]) == ("man1", "bimat")


# ── phát, điều khiển ─────────────────────────────────────────────────────────


async def test_cast_phat_co_ten_anh_va_dieu_khien(hass, bo, yt, nguon):  # noqa: F811
    await _cast(bo, yt, A, [A, B])
    s = hass.states.get(LOA)
    assert s.state == "playing" and s.attributes["nguon_ngoai"] == "youtube_cast" and s.attributes["supported_features"] & 48 == 48
    assert s.attributes["media_title"] == "Bài a" and s.attributes["media_artist"] == "Ca sĩ"
    assert bo.cast.player.media_image_url == "https://img.example/a.jpg" and yt.oembed == []
    np = yt.cuoi("nowPlaying")
    assert np["duration"] == "200.0" and np["currentIndex"] == "0" and np["listId"] == "RQ1"
    assert (await yt.cho("onHasPreviousNextChanged", hasNext="true"))["hasPrevious"] == "false"
    assert yt.cuoi("onAutoplayModeChanged") == {"autoplayMode": "ENABLED"}
    await yt.lenh("pause")
    await yt.cho("onStateChange", state="2")
    assert hass.states.get(LOA).state == "paused"
    await yt.lenh("play")
    await yt.cho("onStateChange", state="1")
    await yt.lenh("seekTo", {"newTime": "100"}, cat=True)                  # tin tới làm hai khúc
    async with asyncio.timeout(5):
        while nguon.goi[-1] != (luong(A), 100.0):
            await asyncio.sleep(0.02)
    # bài kế từ app, bài trước từ thẻ
    await yt.lenh("next")
    await yt.cho("nowPlaying", videoId=B, state="1", currentIndex="1")
    await bo.nut("media_previous_track")
    await yt.cho("nowPlaying", videoId=A, state="1")
    with pytest.raises(HomeAssistantError):
        await bo.nut("media_previous_track")
    # tạm dừng trên thẻ → app thấy
    await bo.nut("media_pause")
    await yt.cho("onStateChange", state="2")


async def test_addon_cu_khong_tra_ten_anh_thi_hoi_youtube(hass, bo, yt):
    """Add-on 0.9.9 chỉ trả luồng: thẻ từng hiện «Home Assistant», không có ảnh."""
    bo.bo_khoa.update({"title", "artist", "thumbnail", "duration"})
    await _cast(bo, yt, A, [A, B])
    s = hass.states.get(LOA)
    assert (s.attributes["media_title"], s.attributes["media_artist"]) == ("Tên a", "Sơn Tùng M-TP")
    assert bo.cast.player.media_image_url == "https://i.ytimg.com/o.jpg" and s.attributes["entity_picture"]
    await yt.lenh("next")                                                  # YouTube không cho xem tên: vẫn phát, vẫn có ảnh
    await yt.cho("nowPlaying", videoId=B, state="1")
    assert bo.cast.player.media_image_url == f"https://i.ytimg.com/vi/{B}/hqdefault.jpg"
    await yt.lenh("previous")
    await yt.cho("nowPlaying", videoId=A, state="1")
    assert yt.oembed == [A, B] and hass.states.get(LOA).attributes["media_title"] == "Tên a"   # nhớ cùng luồng, không hỏi lại


async def test_het_bai_sang_bai_ke_roi_tu_phat(hass, bo, yt, nguon):  # noqa: F811
    nguon.so_goi[luong(A)] = nguon.so_goi[luong(B)] = 60
    assert await bo.dial() == 201
    await yt.noi()
    await yt.phat(A, [A, B])
    await yt.cho("nowPlaying", videoId=D, state="1")                       # A → B → hết danh sách → bài YouTube gợi ý
    assert bo.xin == [A, B, D] and yt.cuoi("autoplayUpNext") is not None


async def test_app_tat_tu_dong_phat_thi_het_la_dung(hass, bo, yt, nguon):  # noqa: F811
    nguon.so_goi[luong(A)] = 150
    assert await bo.dial() == 201
    await yt.noi()
    await yt.lenh("setAutoplayMode", {"autoplayMode": "DISABLED"})
    await yt.phat(A)
    await yt.cho("onStateChange", state="4")
    assert bo.xin == [A]


async def test_bai_hong_thi_bo_qua_va_co_gioi_han(hass, bo, yt):
    bo.hong.add(A)
    assert await bo.dial() == 201
    await yt.noi()
    await yt.phat(A, [A, B])
    await yt.cho("nowPlaying", videoId=B, state="1")
    bo.hong.update({B, C, D})
    truoc = len(bo.xin)
    with mock.patch.object(ban_va.GiaoThuc, "doc_bai_ke", return_value=None):
        await yt.phat(C, [C, A] * 10)
        await yt.cho("onStateChange", state="4")
        await asyncio.sleep(0.3)
    assert len(bo.xin) - truoc <= bo_nhan.LOI_LIEN_TIEP                    # không chạy hết 20 bài


async def test_ha_giu_loa_thi_cast_tam_dung(hass, bo, yt):
    await _cast(bo, yt)
    await bo.nut("play_media", media_content_id=HA_BAI, media_content_type="music")
    await yt.cho("onStateChange", state="2")
    await yt.lenh("stopVideo")
    await yt.noi(may=(), ngat=True)                                        # ngắt cast không được dừng nhạc của HA
    await asyncio.sleep(0.2)
    s = hass.states.get(LOA)
    assert s.state == "playing" and s.attributes["media_content_id"] == HA_BAI and "nguon_ngoai" not in s.attributes


async def test_mac_dinh_tat_thi_khong_mo_cong(hass, r1):
    """Mặc định, và cả khi còn sót tuỳ chọn «Loa DLNA ảo» đã bỏ: loa vẫn nạp, không nguồn nào mở cổng."""
    e = MockConfigEntry(domain=DOMAIN, data={"host": "127.0.0.1", "port": r1.port}, unique_id=f"127.0.0.1:{r1.port}",
                        options={"loa_ao": True, "loa_ao_port": 8021})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert hass.data[DOMAIN][r1_mp.HOA_LOA][LOA]._nguon_ngoai == []


async def test_duong_dlna_van_dung_duoc(hass, bo, yt, r1, dmr, nguon):  # noqa: F811
    hass.config_entries.async_update_entry(bo.e, options={**bo.e.options, "duong_phat": "dlna"})
    await hass.async_block_till_done()
    await _cast(bo, yt)
    assert [d["CurrentURI"] for d in dmr.called("SetAVTransportURI")] == [luong(A)] and nguon.goi == []
    assert hass.states.get(LOA).attributes["nguon_ngoai"] == "youtube_cast"


APP_KHAC = "http://192.168.1.50:8200/nhac/khac.mp3"


async def _cho_app_khac(hass, yt):
    await yt.cho("onStateChange", state="2")
    s = hass.states.get(LOA)
    assert s.state == "playing" and s.attributes["media_content_id"] == APP_KHAC
    assert "nguon_ngoai" not in s.attributes and "media_title" not in s.attributes


@pytest.mark.parametrize("dung_truoc", [False, True])
async def test_app_dlna_khac_phat_thang_vao_loa_thi_cast_nhuong(hass, bo, yt, dmr, monkeypatch, dung_truoc):  # noqa: F811
    monkeypatch.setattr(r1_mp, "CHO_APP_KHAC", 0.5)
    hass.config_entries.async_update_entry(bo.e, options={**bo.e.options, "duong_phat": "dlna"})
    await hass.async_block_till_done()
    await _cast(bo, yt, A, [A, B])
    if dung_truoc:                                                         # app gửi Stop trước: đọc trúng lúc này không được tưởng là hết bài
        dmr.transport_state = "STOPPED"
        await asyncio.sleep(0.2)
    dmr.uri, dmr.transport_state = APP_KHAC, "PLAYING"
    await _cho_app_khac(hass, yt)
    # ngắt / dừng ở app YouTube không được dừng nhạc của app kia; bài kia hết thì Cast không tự phát
    await yt.lenh("pause")
    await yt.lenh("stopVideo") if dung_truoc else None
    await asyncio.sleep(0.2)
    assert dmr.transport_state == "PLAYING"
    dmr.transport_state = "STOPPED"
    async with asyncio.timeout(5):
        while hass.states.get(LOA).state != "idle":
            await asyncio.sleep(0.02)
    await asyncio.sleep(0.8)
    assert [d["CurrentURI"] for d in dmr.called("SetAVTransportURI")] == [luong(A)]
    if not dung_truoc:                                                     # bấm phát ở app: lấy lại loa
        await yt.lenh("play")
        await yt.cho("onStateChange", state="1")
        assert dmr.uri == luong(A)


@pytest.mark.parametrize("dut", [True, False])
async def test_app_dlna_khac_khi_cast_qua_airplay_thi_cast_nhuong(hass, bo, yt, r1, raop, dmr, nguon, monkeypatch, dut):  # noqa: F811
    """``dut``: loa cắt phiên AirPlay; không thì loa vẫn nhận gói tới hết bài."""
    monkeypatch.setattr(r1_mp, "CHO_APP_KHAC", 0.1)
    monkeypatch.setattr(airplay, "GIU_KET_NOI_S", 0.5)
    nguon.so_goi[luong(A)] = 4000 if dut else 300
    await _cast(bo, yt, A, [A, B])
    may = hass.data[DOMAIN][r1_mp.HOA_LOA][LOA]
    await may.coordinator.async_command(lambda: may.coordinator.client.set_dlna_open(True), dlna_open=True)
    dmr.uri, dmr.transport_state = APP_KHAC, "PLAYING"
    for w in list(raop._khach_dang_mo) if dut else ():
        w.close()
    await _cho_app_khac(hass, yt)
    await asyncio.sleep(0.3)
    assert [u for u, _ in nguon.goi] == [luong(A)] and dmr.transport_state == "PLAYING"


async def test_loa_bao_dia_chi_viet_lai_thi_khong_nhuong_nham(hass, bo, yt, dmr, monkeypatch):  # noqa: F811
    """Loa luôn báo địa chỉ khác thứ đã gửi (viết lại, hoặc còn báo bài cũ): không đủ căn cứ, Cast vẫn giữ loa."""
    hass.config_entries.async_update_entry(bo.e, options={**bo.e.options, "duong_phat": "dlna"})
    await hass.async_block_till_done()
    that = r1_mp.cung_dia_chi
    monkeypatch.setattr(r1_mp, "cung_dia_chi", lambda a, b: False)
    await _cast(bo, yt, A, [A, B])
    await asyncio.sleep(0.3)
    assert hass.states.get(LOA).attributes["nguon_ngoai"] == "youtube_cast"
    assert that("http://x/a%20b?x=1&amp;y=2", "http://x/a b?x=1&y=2") and not that("http://x/a", "http://x/b")


async def test_bam_dung_tren_the_roi_phat_lai_o_app(hass, bo, yt, nguon):  # noqa: F811
    await _cast(bo, yt)
    await yt.lenh("seekTo", {"newTime": "100"})
    async with asyncio.timeout(5):
        while nguon.goi[-1] != (luong(A), 100.0):
            await asyncio.sleep(0.02)
    await bo.nut("media_stop")
    await yt.cho("onStateChange", state="2")
    assert hass.states.get(LOA).state == "idle"
    await yt.lenh("play")
    await yt.cho("onStateChange", state="1")
    assert nguon.goi[-1][0] == luong(A) and 99 <= nguon.goi[-1][1] < 110    # tiếp tục chỗ đã dừng, không phát lại từ đầu


async def test_go_loa_khoi_phien_youtube_truoc_khi_phat(hass, bo, yt, nguon):  # noqa: F811
    may, = hass.config_entries.async_entries("tritue_youtube_player")
    thu_tu = []

    async def go(call):
        thu_tu.append((dict(call.data), [u for u, _ in nguon.goi]))
        hass.states.async_set("media_player.yt", "idle", {"config_entry_id": may.entry_id, "sessions": []})

    async def skip(call):
        thu_tu.append("skip")
    hass.services.async_register("tritue_youtube_player", "remove_players", go)
    hass.services.async_register("tritue_youtube_player", "skip", skip)
    hass.states.async_set("media_player.yt", "playing", {
        "config_entry_id": may.entry_id, "sessions": [{"session_id": "s1", "output_entity_ids": [LOA, "media_player.khac"]}]})
    await _cast(bo, yt)
    assert thu_tu == [({"entry_id": may.entry_id, "entity_id": [LOA]}, [])]  # chỉ loa này, và TRƯỚC khi mở luồng


async def test_tin_bao_khi_dang_cast(hass, bo, yt, nguon):  # noqa: F811
    tin = "http://stream.example/tin.mp3"
    nguon.so_goi[tin] = 120
    await _cast(bo, yt, A, [A, B])
    thay = set()
    await bo.nut("play_media", media_content_id=tin, media_content_type="music", announce=True)
    async with asyncio.timeout(15):
        while not (nguon.goi[-1][0] == luong(A) and len(nguon.goi) > 2 and hass.states.get(LOA).state == "playing"):
            thay.add(bo.cast.trang_thai)
            await asyncio.sleep(0.05)
    assert thay <= {nguon_ngoai.TAM_DUNG, nguon_ngoai.DANG_PHAT} and nguon_ngoai.TAM_DUNG in thay, thay
    a = hass.states.get(LOA).attributes
    assert a["nguon_ngoai"] == "youtube_cast" and a["media_title"] == "Bài a"   # vẫn bài cũ, không nhảy sang bài kế


async def test_chan_ngoai_mang_nha():
    tl = await may_chu.chi_mang_nha(mock.Mock(remote="8.8.8.8"), mock.AsyncMock())
    assert tl.status == 403


async def test_ngat_thi_dung_con_roi_mang_thi_phat_tiep(hass, bo, yt):
    await _cast(bo, yt)
    await yt.noi(may=())                                                   # điện thoại ra khỏi nhà
    await asyncio.sleep(0.2)
    assert hass.states.get(LOA).state == "playing"
    await yt.noi()
    await yt.noi(may=(), ngat=True)
    async with asyncio.timeout(5):
        while hass.states.get(LOA).state != "idle":
            await asyncio.sleep(0.02)


async def test_bam_tam_dung_luc_dang_mo_bai(hass, bo, yt):
    await _cast(bo, yt, A, [A, B])
    with mock.patch.object(bo_nhan, "CHO_BAM_TIEP", 5):
        await yt.lenh("next")
        await yt.lenh("previous")                                          # lần thứ hai: đang chờ trong lúc mở
        await yt.lenh("next")
        await yt.lenh("pause")
        await yt.cho("nowPlaying", videoId=B, state="2")
    await yt.lenh("play")
    await yt.cho("nowPlaying", videoId=B, state="1")


async def test_am_luong_keo_nhieu_lan_khong_gui_tran_lan(hass, bo, yt):
    await _cast(bo, yt)
    may = bo.cast.player.coordinator.mic_server
    may.am_luong = (6, 15)

    async def gui(v):
        may.am_luong = (v, 15)
    with mock.patch.object(may, "gui_am_luong", new=gui):
        truoc = len(yt.gui)
        for v in range(0, 100, 2):
            bo.cast._phien._cho.clear()
            await bo.cast._khi_tin("setVolume", {"volume": str(v), "muted": "false"})
        await yt.cho("onVolumeChanged", volume="98", muted="false")
        assert may.am_luong[0] == 15 and len(yt.gui) - truoc < 25
        # vặn ở loa → app thấy
        may.am_luong = (3, 15)
        bo.cast.player.async_write_ha_state()
        await yt.lenh("getVolume")
        await yt.cho("onVolumeChanged", volume="20")


# ── nối lại, dọn dẹp, không rò rỉ ────────────────────────────────────────────


async def test_youtube_bo_phien_thi_noi_lai_va_gui_lai_trang_thai(hass, bo, yt):
    await _cast(bo, yt)
    yt.sid_hong = True
    yt.co.clear()
    await bo.nut("media_pause")                                            # gửi trạng thái → 400 → nối lại
    await yt.noi()
    await yt.cho("nowPlaying", videoId=A, state="2")
    assert yt.lan_mo == 2 and len(bo.viec()) <= 3


async def test_mat_mang_thi_cho_lau_dan_roi_bo_cuoc(hass, bo, yt, monkeypatch, caplog):
    await _cast(bo, yt)
    so = 0

    async def hong(self, *a, **kw):
        nonlocal so
        so += 1
        raise ValueError("HTTP 500")
    monkeypatch.setattr(phien, "BO_CUOC_SAU", 1.0)
    monkeypatch.setattr(phien.PhienLounge, "_goi", hong)
    bo.cast._phien._mat_sid = True
    bo.cast._phien._dang_nghe.close()
    async with asyncio.timeout(6):
        while bo.cast._phien is not None:
            await asyncio.sleep(0.02)
    assert so < 12 and "mất kết nối" in caplog.text                        # lùi dần, không gọi dồn dập
    assert hass.states.get(LOA).state == "playing"                         # nhạc đang nghe không bị cắt


async def test_ranh_thi_dong_phien_va_khong_con_gi_chay(hass, bo, yt, monkeypatch):
    await _cast(bo, yt)
    bo.cast._kiem_ranh()
    assert bo.cast._phien is not None                                      # đang phát thì không đóng
    await bo.nut("media_stop")
    bo.cast._luc_cuoi -= bo_nhan.RANH_CON_NGUOI
    bo.cast._hen_ranh.cancel()
    bo.cast._kiem_ranh()
    async with asyncio.timeout(5):
        while bo.viec():
            await asyncio.sleep(0.02)
    assert bo.cast._phien is None and bo.cast._hen_ranh is None and not bo.cast._luong
    assert yt.cuoi("loungeScreenDisconnected") is not None


async def test_dong_nen_khong_dong_nham_phien_moi(hass, bo, yt):
    assert await bo.dial() == 201
    cu = bo.cast._phien
    await asyncio.wait_for(yt.co.wait(), 5)                                # kênh cũ mở xong đã, kẻo nó tới sau và bị nhầm là kênh mới
    bo.cast._khi_mat()                                                     # đóng nền phiên cũ, cùng lúc người dùng bấm Cast lại
    yt.co.clear()
    assert await bo.dial() == 201
    await yt.noi()
    await yt.phat(A)
    await yt.cho("nowPlaying", videoId=A, state="1")
    assert bo.cast._phien is not None and bo.cast._phien is not cu


async def test_nghe_lau_khong_phinh_bo_nho(hass, bo, yt):
    videos = [f"bai{i:08d}" for i in range(40)]
    await _cast(bo, yt)
    await yt.phat(videos[0], videos)
    for _ in videos[1:]:
        bo.cast._chuyen(1)
        await asyncio.sleep(0)
    await yt.cho("nowPlaying", videoId=videos[-1])
    await asyncio.sleep(0.2)
    c = bo.cast
    assert len(c._luong) <= bo_nhan.NHO_LUONG and len(c.hang.da_nghe) <= 20 and len(c._phien._cho) <= 8
    assert len(bo.viec()) <= 5 and len(bo.xin) < 10                        # lướt 40 bài không bắt add-on trích xuất cả 40
    for _ in range(5):                                                     # cast lại nhiều lần: phiên cũ phải biến mất
        c._may = {}
        yt.co.clear()
        assert await bo.dial() == 201
    await asyncio.sleep(0.1)
    assert len([t for t in bo.viec() if t.endswith(("nghe", "gửi"))]) == 2


async def test_tai_truoc_bai_ke(hass, bo, yt, monkeypatch):
    monkeypatch.setattr(bo_nhan, "TAI_TRUOC", 199.8)
    await _cast(bo, yt, A, [A, B])
    async with asyncio.timeout(5):
        while bo.xin != [A, B]:
            await asyncio.sleep(0.02)
    await yt.lenh("next")
    await yt.cho("nowPlaying", videoId=B, state="1")
    assert bo.xin.count(B) == 1                                            # dùng luồng đã tải sẵn


async def test_luong_het_han_thi_lay_cai_moi_khi_tua(hass, bo, yt, nguon):  # noqa: F811
    await _cast(bo, yt)
    bo.cast._luong[A] = (0.0, bo.cast._luong[A][1])
    await yt.lenh("seekTo", {"newTime": "90"})
    async with asyncio.timeout(5):
        while nguon.goi[-1] != (luong(A), 90.0):
            await asyncio.sleep(0.02)
    assert bo.xin == [A, A]


async def test_go_tich_hop_dong_het(hass, bo, yt):
    await _cast(bo, yt)
    c = bo.cast
    assert await hass.config_entries.async_unload(bo.e.entry_id)
    await hass.async_block_till_done()
    assert bo.viec() == [] and c._http.closed and c._hen_tai is None and c._hen_ranh is None
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1", bo.cong)) != 0


# ── hàm thuần ────────────────────────────────────────────────────────────────


def test_tach_tin_cat_o_moi_vi_tri():
    chu = '55\n[[3,["setPlaylist",{"a":"[x]","b":[[1,2]]}]],[4,["noop"]]]\n12\n[[5,["next"]]]\n'
    mong = [(3, "setPlaylist", {"a": "[x]", "b": [[1, 2]]}), (4, "noop", []), (5, "next", [])]
    for i in range(len(chu)):
        t = giao_thuc.BoTach()
        assert [*t.them(chu[:i]), *t.them(chu[i:])] == mong and t._dem == ""


def test_tach_tin_rac_khong_phinh_mai(monkeypatch):
    monkeypatch.setattr(giao_thuc, "TIN_TOI_DA", 1000)
    t = giao_thuc.BoTach()
    for _ in range(50):
        assert list(t.them("[" + "x" * 100)) == []
    assert len(t._dem) < 1200


def test_ban_va():
    g, goc = ban_va.GiaoThuc(), giao_thuc.GiaoThucGoc()
    than = giao_thuc.doc_than("pairingCode=x&theme=cl&topic=music")
    assert g.doc_mo_app(than) == ("m", "x") and goc.doc_mo_app(than) == ("cl", "x")
    mh = giao_thuc.ManHinh("may")
    g.doc_man_hinh("machu", mh)                                            # YouTube quay lại trả chữ trần
    assert mh.ma == "machu" and not g.man_hinh_dung_duoc(mh) and goc.man_hinh_dung_duoc(mh)
    moi = {"contents": {"singleColumnWatchNextResults": {"autoplay": {"autoplay": {"sets": [
        {"autoplayVideoRenderer": {"autonavEndpointRenderer": {"endpoint": {"watchEndpoint": {"videoId": A}}}}}]}}}}}
    assert g.doc_bai_ke(moi) == A and goc.doc_bai_ke(moi) is None
    assert g.doc_bai_ke({}) is None and g.doc_bai_ke([1]) is None


def test_hang_doi():
    h = HangDoi()
    h.dat({"videoId": A, "videoIds": f"{A},{B},{A}", "currentIndex": "2", "listId": "L"}, thay_bai=True)
    assert h.hien_tai.chi_so == 2 and h.o_cuoi and h.ben_canh(1) is None and h.ben_canh(-1).video == B
    h.dat({"videoIds": f"{C},{A}", "listId": "L"}, thay_bai=False)
    assert h.hien_tai.chi_so == 1
    h.tu_phat = D
    h.chuyen(h.ben_canh(1))
    assert h.hien_tai.video == D and h.ben_canh(-1).video == A
    h.dat({"videoIds": f"{C},{A}", "listId": "L"}, thay_bai=False)
    assert h.hien_tai.video == D                                           # bài tự phát không nằm trong danh sách: giữ
    h.dat({"videoIds": "", "listId": ""}, thay_bai=False)
    assert h.hien_tai is None
    h.dat({"videoId": "hỏng", "videoIds": "../etc,<x>"}, thay_bai=True)
    assert h.hien_tai is None and h.videos == []
