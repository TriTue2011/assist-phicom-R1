"""Phát qua ``media_player.r1_loa`` → Set_DLNA_Open → renderer của loa (tự điều khiển, không cần ``dlna_dmr``). Renderer giả ở
127.0.0.1; SSDP được thay bằng hàm trả địa chỉ renderer giả khi nó đang «bật»."""

import asyncio
from unittest import mock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.r1_speaker import dmr as dmr_mod
from custom_components.r1_speaker import media_player as r1_mp

from .fake_dmr import FakeDMR
from .test_r1 import _them

URL = "http://stream.example/tts.mp3"
LOA = "media_player.r1_loa"


@pytest.fixture
async def dmr(r1):
    """Renderer giả, chỉ lên khi loa giả đã nhận Set_DLNA_Open(open=true)."""
    d = FakeDMR(lambda: any(m.get("open") is True for m in r1.commands("Set_DLNA_Open")))
    await d.start()

    async def ssdp(host, **kw):
        return d.location if d.enabled() else None

    with mock.patch.object(dmr_mod, "tim_mo_ta", new=ssdp):
        yield d
    await d.stop()


@pytest.fixture(autouse=True)
def _nhanh_hon():
    with mock.patch.object(r1_mp, "CHAM_NHAC", 0.05), mock.patch.object(r1_mp, "CHAM_TIN", 0.05):
        yield


async def _phat(hass, **extra):
    await hass.services.async_call(
        "media_player", "play_media",
        {"entity_id": LOA, "media_content_id": URL, "media_content_type": "music", **extra}, blocking=True)


async def _cho_state(hass, mong_doi, han=3.0):
    async with asyncio.timeout(han):
        while hass.states.get(LOA).state != mong_doi:
            await asyncio.sleep(0.02)


async def test_ten_thuc_the_theo_mau_camera(hass, r1):
    await _them(hass, r1)
    assert hass.states.get(LOA) is not None
    assert hass.states.get("media_player.phicomm_r1_loa") is None


async def test_dlna_tat_bat_roi_phat(hass, r1, dmr):
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    assert [m["open"] for m in r1.commands("Set_DLNA_Open")] == [True]
    # đúng thứ tự: bật DLNA trước, rồi SetAVTransportURI với đúng URL, rồi Play
    assert [d["CurrentURI"] for d in dmr.called("SetAVTransportURI")] == [URL]
    assert len(dmr.called("Play")) == 1
    names = [n for n, _ in dmr.actions]
    assert names.index("SetAVTransportURI") < names.index("Play")
    assert hass.states.get(LOA).state == "playing"


async def test_dlna_dang_bat_khong_gui_lai_set_dlna_open(hass, r1, dmr):
    r1.state["dlna_open"] = True
    r1.received.append({"type": "Set_DLNA_Open", "open": True})  # renderer giả coi là đã bật
    await _them(hass, r1)
    n = len(r1.commands("Set_DLNA_Open"))
    await _phat(hass)
    assert len(r1.commands("Set_DLNA_Open")) == n
    assert [d["CurrentURI"] for d in dmr.called("SetAVTransportURI")] == [URL]


async def test_dlna_khong_len_het_gio_bao_loi(hass, r1, dmr):
    r1.state["dlna_open"] = False
    dmr.enabled = lambda: False  # loa nhận lệnh bật nhưng renderer không lên
    await _them(hass, r1)
    with mock.patch.object(r1_mp, "DLNA_READY_TIMEOUT", 0.6), pytest.raises(HomeAssistantError, match="chưa lên"):
        await _phat(hass)
    assert dmr.called("SetAVTransportURI") == []


async def test_nhac_youtube_di_qua_dlna_cua_loa(hass, r1, dmr):
    """Nhạc YouTube: tích hợp YouTube gọi ``media_player.play_media`` với ``stream_url`` http(s) và kiểu ``audio/*``. URL đó phải tới
    ``SetAVTransportURI`` của renderer rồi ``Play`` — KHÔNG đi cổng 8082 (AI box đã gỡ)."""
    yt = "http://ha.example:8123/api/tritue_youtube_player/proxy/TOKEN-GIA-123"
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await hass.services.async_call("media_player", "play_media", {
        "entity_id": LOA, "media_content_id": yt, "media_content_type": "audio/mpeg"}, blocking=True)
    assert [d["CurrentURI"] for d in dmr.called("SetAVTransportURI")] == [yt]
    assert len(dmr.called("Play")) == 1
    assert [m["open"] for m in r1.commands("Set_DLNA_Open")] == [True]
    assert not hass.services.has_service("r1_speaker", "music_play")


async def test_trang_thai_tien_do_thoi_luong_hien_tren_thuc_the(hass, r1, dmr):
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass, extra={"title": "Bài thử"})
    st = hass.states.get(LOA)
    assert st.state == "playing" and st.attributes["media_title"] == "Bài thử"
    assert st.attributes["media_content_id"] == URL
    await _cho_state(hass, "playing")
    await asyncio.sleep(0.2)
    st = hass.states.get(LOA)
    assert st.attributes.get("media_duration") == 180 and 5 <= st.attributes.get("media_position") < 6   # ước trong khoảng nguyên giây đọc được
    assert "idle_reason" not in st.attributes


async def test_idle_reason_het_bai_dung_loi_va_bi_thay(hass, r1, dmr):
    """Loa khai vì sao idle: hết bài / người dùng dừng / lỗi (chủ máy 28/10/2026: phân biệt Stop với hết bài bằng tín hiệu thật)."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    # hết bài: renderer tự về STOPPED
    await _phat(hass)
    dmr.transport_state = "STOPPED"
    await _cho_state(hass, "idle")
    assert hass.states.get(LOA).attributes["idle_reason"] == "finished"
    # người dùng bấm dừng trong Home Assistant
    await _phat(hass)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    assert hass.states.get(LOA).state == "idle" and hass.states.get(LOA).attributes["idle_reason"] == "stopped"
    # lỗi phát: renderer báo ERROR_OCCURRED
    await _phat(hass)
    dmr.transport_state, dmr.transport_status = "STOPPED", "ERROR_OCCURRED"
    await _cho_state(hass, "idle")
    assert hass.states.get(LOA).attributes["idle_reason"] == "error"


async def test_tam_dung_va_phat_tiep_qua_dich_vu(hass, r1, dmr):
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    await hass.services.async_call("media_player", "media_pause", {"entity_id": LOA}, blocking=True)
    assert hass.states.get(LOA).state == "paused"
    await hass.services.async_call("media_player", "media_play", {"entity_id": LOA}, blocking=True)
    assert hass.states.get(LOA).state == "playing"


async def test_khong_hoi_nen_khi_idle_hoac_tam_dung(hass, r1, dmr):
    """Quy tắc tài nguyên: vòng hỏi lại chỉ chạy khi đang phát; dừng rồi thì im."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    cho = len(dmr.called("GetTransportInfo"))
    await asyncio.sleep(0.4)                                        # nhiều chu kỳ 0,05 giây
    assert len(dmr.called("GetTransportInfo")) == cho


async def test_phat_lai_sau_khi_dung_van_hoi_lai_trang_thai(hass, r1, dmr):
    """Bẫy: huỷ vòng hỏi khi dừng mà giữ tham chiếu → lần phát sau không có vòng hỏi, thẻ đứng ở «đang phát» mãi."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    await _phat(hass)
    dmr.transport_state = "STOPPED"                                 # hết bài lần hai
    await _cho_state(hass, "idle")
    assert hass.states.get(LOA).attributes["idle_reason"] == "finished"


async def test_bat_lai_vong_hoi_ngay_sau_khi_huy_khong_cho_tac_vu_cu_xong(hass, r1, dmr):
    """Tái hiện đúng chuỗi không có khoảng chờ: dừng (huỷ vòng hỏi) rồi phát lại ngay. Tác vụ đã huỷ chưa «xong» cho tới vòng lặp
    kế; vòng hỏi mới vẫn phải được bật (trước đây giữ tham chiếu cũ nên không bao giờ bật)."""
    from homeassistant.components.media_player import DATA_COMPONENT

    from custom_components.r1_speaker.dmr import TrangThaiDmr

    r1.state["dlna_open"] = False
    await _them(hass, r1)
    ent = hass.data[DATA_COMPONENT].get_entity(LOA)
    ent._ap_dung(TrangThaiDmr(state="playing"))
    ent._bat_dau_cham()
    cu = ent._cham
    ent._ap_dung(TrangThaiDmr(state="idle"))               # huỷ vòng hỏi
    ent._ap_dung(TrangThaiDmr(state="playing"))
    ent._bat_dau_cham()                                    # phát lại ngay, chưa có lượt chờ nào xen vào
    assert ent._cham is not cu and ent._cham.cancelling() == 0
    ent._huy_cham()


async def test_stop_renderer_bo_qua_lenh_dau_thi_tu_gui_lai(hass, r1, dmr):
    """Chủ máy 28/10/2026: «Stop không được ngay, phải stop lần 2, 2–3 lần». Renderer bỏ qua Stop khi đang nạp luồng: thực thể phải tự gửi lại."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    so_stop = {"n": 0}
    goc = dmr._ctrl_handler

    def bo_qua_hai_lan_dau(svc):
        h = goc(svc)

        async def handler(request):
            if request.headers.get("SOAPAction", "").strip('"').endswith("#Stop"):
                so_stop["n"] += 1
                if so_stop["n"] <= 2:                                  # nhận nhưng KHÔNG dừng (vẫn PLAYING)
                    return await h_phat_dung_yen(request)
            return await h(request)
        return handler

    async def h_phat_dung_yen(request):
        from aiohttp import web
        return web.Response(text=('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                                  's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:StopResponse '
                                  'xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"></u:StopResponse></s:Body></s:Envelope>'),
                            content_type="text/xml")

    # chèn bộ xử lý lỗi vào các tuyến điều khiển của renderer giả
    for tuyen in dmr._runner.app.router.routes():
        if tuyen.method == "POST" and tuyen.resource.canonical.endswith("/avt/ctrl"):
            tuyen._handler = bo_qua_hai_lan_dau("AVT")
    with mock.patch.object(r1_mp, "STOP_CHO_XAC_NHAN", 0.3):
        await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    assert so_stop["n"] == 3, "phải tự gửi lại Stop tới khi renderer dừng"
    assert hass.states.get(LOA).state == "idle"


async def test_hoi_trang_thai_hong_thoang_qua_khong_bao_da_dung(hass, r1, dmr):
    """«Đang phát lại dừng» (chủ máy 28/10/2026): loa R1 yếu trả lời trễ một lần thì thực thể báo «lỗi, đã dừng» dù nhạc vẫn chạy. Phải hỏng 3 lần
    LIÊN TIẾP mới coi là lỗi; một lần hỏng rồi hỏi lại được thì vẫn «đang phát», không có idle_reason."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    ent = hass.data[__import__("homeassistant.components.media_player", fromlist=["DATA_COMPONENT"]).DATA_COMPONENT].get_entity(LOA)
    hien = dmr.enabled
    dmr.enabled = lambda: False                                    # renderer không trả lời
    await ent._doc()
    await ent._doc()
    assert hass.states.get(LOA).state == "playing" and "idle_reason" not in hass.states.get(LOA).attributes
    dmr.enabled = hien                                             # hồi lại trước lần hỏng thứ ba
    await ent._doc()
    assert ent._loi_doc == 0 and hass.states.get(LOA).state == "playing"
    dmr.enabled = lambda: False                                    # hỏng liên tiếp đủ 3 lần thì mới báo lỗi
    for _ in range(3):
        await ent._doc()
    assert hass.states.get(LOA).state == "idle" and hass.states.get(LOA).attributes["idle_reason"] == "error"


async def test_nut_dung_nhac_gui_stop_toi_renderer(hass, r1, dmr):
    """Nút «Dừng nhạc» (trang thiết bị): bấm là gọi media_stop của loa → Stop tới renderer."""
    from homeassistant.helpers import entity_registry as er
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass)
    nut = next(e.entity_id for e in er.async_get(hass).entities.values()
               if e.platform == "r1_speaker" and e.domain == "button" and e.translation_key == "dung_nhac")
    await hass.services.async_call("button", "press", {"entity_id": nut}, blocking=True)
    assert len(dmr.called("Stop")) >= 1 and hass.states.get(LOA).state == "idle"


async def test_loa_co_browse_media_de_hien_trong_trang_phuong_tien_va_duyet_duoc_nguon_am_thanh(hass, r1, dmr):
    """Hộp «Media sources» của trang Phương tiện chỉ liệt kê loa có BROWSE_MEDIA: thiếu thì R1 không chọn được từ giao diện."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature as F
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "media_source", {})
    await _them(hass, r1)
    assert hass.states.get(LOA).attributes["supported_features"] & F.BROWSE_MEDIA
    from homeassistant.components import media_player
    loa = hass.data[media_player.DATA_COMPONENT].get_entity(LOA)
    goc = await loa.async_browse_media()                                      # gốc: danh sách nguồn phương tiện của HA
    assert goc.media_content_id == "media-source://" and goc.can_expand


async def test_loa_mot_nut_phat_tam_dung_khong_assumed_state(hass, r1, dmr):
    """Hộp media của HA vẽ MỘT nút phát/tạm dừng (chủ máy 25/12/2026 bỏ kiểu tách riêng Phát/Tạm dừng/Dừng nhờ ``assumed_state``)."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature as F
    await _them(hass, r1)
    at = hass.states.get(LOA).attributes
    assert not at.get("assumed_state")
    assert all(at["supported_features"] & f for f in (F.PLAY, F.PAUSE, F.STOP))


# ── Dừng khi TriTue YouTube đang phát trên loa: dừng cả phiên (chủ máy 25/12/2026) ─────────────────────────────────────────────────────────

async def _phien_youtube_gia(hass, stop_handler):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    MockConfigEntry(domain=r1_mp.YOUTUBE_DOMAIN, entry_id="yt1").add_to_hass(hass)
    hass.states.async_set("media_player.youtube_player", "playing", {
        "config_entry_id": "yt1", "sessions": [{"session_id": "s1", "output_entity_ids": [LOA]}]})
    hass.services.async_register(r1_mp.YOUTUBE_DOMAIN, r1_mp.YOUTUBE_SKIP, lambda c: None)
    goi = []

    async def stop(call):
        goi.append(dict(call.data))
        await stop_handler(call)
    hass.services.async_register(r1_mp.YOUTUBE_DOMAIN, r1_mp.YOUTUBE_STOP, stop)
    await hass.async_block_till_done()
    return goi


async def test_dung_loa_dang_phat_youtube_thi_dung_ca_phien(hass, r1, dmr):
    """Như ``stop_session`` thật: nó gửi Stop ngược về loa — loa chỉ dừng renderer, không gọi lại (không vòng lặp)."""
    async def stop_session_that(call):
        await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    goi = await _phien_youtube_gia(hass, stop_session_that)
    await _phat(hass)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    assert goi == [{"entry_id": "yt1", "session_id": "s1"}]
    assert hass.states.get(LOA).state == "idle" and hass.states.get(LOA).attributes["idle_reason"] == "stopped"
    assert dmr.called("Stop")


async def test_dung_phien_loi_van_dung_loa(hass, r1, dmr):
    async def hong(call):
        raise HomeAssistantError("session_not_found")
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    goi = await _phien_youtube_gia(hass, hong)
    await _phat(hass)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    assert len(goi) == 1 and hass.states.get(LOA).state == "idle"


async def test_stop_do_tritue_gui_toi_chi_dung_loa(hass, r1, dmr):
    """Stop đến từ mã của ``tritue_youtube_player`` (dừng phiên / gỡ loa do nó tự gọi) thì không dừng phiên lần nữa."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)

    async def khong_duoc_goi(call):
        raise AssertionError("không được gọi stop_session")
    goi = await _phien_youtube_gia(hass, khong_duoc_goi)
    await _phat(hass)
    mo_dun = {"__name__": "custom_components.tritue_youtube_player.dung_loa"}
    exec("async def dung(hass, e):\n    await hass.services.async_call('media_player', 'media_stop', {'entity_id': e}, blocking=True)", mo_dun)
    await mo_dun["dung"](hass, LOA)
    assert goi == [] and hass.states.get(LOA).state == "idle"


# ── Chọn mục trong media browser «không phát được» (người dùng báo 10/11/2026): URL phải là địa chỉ loa tải được ──────────────────────────────

async def test_muc_cua_ha_phat_bang_dia_chi_noi_bo_khong_phai_dia_chi_ngoai_https(hass, r1, dmr):
    """HA có URL ngoài https: ``get_url`` mặc định của HA ưu tiên nó (loa R1 không tải được https/tên miền). Phải dùng địa chỉ NỘI BỘ."""
    from homeassistant.components.http import ApiConfig
    from homeassistant.helpers.network import get_url
    r1.state["dlna_open"] = False                           # để loa giả nhận Set_DLNA_Open rồi renderer giả mới «lên»
    await _them(hass, r1)
    await hass.config.async_update(internal_url="http://192.168.1.10:8123", external_url="https://ha.example.com")
    hass.config.api = ApiConfig("192.168.1.10", "192.168.1.10", 8123, True)
    assert get_url(hass).startswith("https://ha.example.com")      # hành vi cũ của HA (mặc định): địa chỉ NGOÀI — đúng điều làm loa không phát được
    for mc in ("/media/local/nhac/a.mp3", "https://ha.example.com/media/local/nhac/a.mp3"):
        dmr.actions.clear()
        await hass.services.async_call("media_player", "play_media", {
            "entity_id": LOA, "media_content_id": mc, "media_content_type": "music"}, blocking=True)
        (muc,) = [a["CurrentURI"] for a in dmr.called("SetAVTransportURI")]
        assert muc.startswith("http://192.168.1.10:8123/media/local/nhac/a.mp3?authSig="), muc     # ký + địa chỉ nội bộ
        assert "ha.example.com" not in muc


async def test_ha_url_da_dat_duoc_dung_lam_goc_va_url_ngoai_ha_giu_nguyen(hass, r1, dmr):
    r1.state["dlna_open"] = False
    e = await _them(hass, r1)
    hass.config_entries.async_update_entry(e, options={**e.options, "ha_url": "http://172.16.10.200:8123/"})
    await hass.async_block_till_done()
    await hass.config.async_update(internal_url="http://192.168.1.10:8123")
    await hass.services.async_call("media_player", "play_media", {
        "entity_id": LOA, "media_content_id": "/api/tts_proxy/x.mp3", "media_content_type": "music"}, blocking=True)
    assert dmr.called("SetAVTransportURI")[-1]["CurrentURI"] == "http://172.16.10.200:8123/api/tts_proxy/x.mp3"   # ha_url thắng; đường không cần ký
    await hass.services.async_call("media_player", "play_media", {
        "entity_id": LOA, "media_content_id": "http://vov.example/live.mp3", "media_content_type": "music"}, blocking=True)
    assert dmr.called("SetAVTransportURI")[-1]["CurrentURI"] == "http://vov.example/live.mp3"                    # URL ngoài HA giữ nguyên


async def test_action_stop_nhieu_loa_cung_phien_chi_dung_phien_mot_lan(hass, r1, dmr):
    """``media_player.media_stop`` nhắm nhiều loa: HA chạy song song Stop từng loa — cùng phiên thì chỉ ``stop_session`` một lần."""
    async def cham(call):
        await asyncio.sleep(0.05)
    await _them(hass, r1)
    goi = await _phien_youtube_gia(hass, cham)
    yt = ("yt1", "s1")
    await asyncio.gather(r1_mp.async_dung_phien_youtube(hass, yt), r1_mp.async_dung_phien_youtube(hass, yt))
    assert goi == [{"entry_id": "yt1", "session_id": "s1"}]
    await r1_mp.async_dung_phien_youtube(hass, yt)                 # xong rồi thì lần Stop sau lại gọi bình thường
    assert len(goi) == 2


EXTRA = {"title": "Bài YT", "thumb": "https://img.example/a.jpg",
         "metadata": {"title": "Bài YT", "artist": "Ca sĩ", "images": [{"url": "https://img.example/a.jpg"}]}}


def _the(hass):
    a = hass.states.get(LOA).attributes
    return a.get("media_title"), a.get("media_artist"), hass.data["r1_speaker"][r1_mp.HOA_LOA][LOA].media_image_url


async def test_ten_ca_si_anh_tu_extra_va_xoa_khi_dung(hass, r1, dmr):
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    await _phat(hass, extra=EXTRA)
    assert _the(hass) == ("Bài YT", "Ca sĩ", "https://img.example/a.jpg")
    assert hass.states.get(LOA).attributes["entity_picture"].startswith("/api/media_player_proxy/")
    await _phat(hass, media_content_id="http://stream.example/khac.mp3")      # bài khác không kèm gì: không dính ảnh bài cũ
    assert _the(hass) == ("Home Assistant", None, None)
    await _phat(hass, extra=EXTRA)
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    assert _the(hass) == (None, None, None)
    assert "entity_picture" not in hass.states.get(LOA).attributes


async def test_ten_anh_tu_nguon_phuong_tien(hass, r1, dmr):
    """Trình duyệt phương tiện không gửi ``extra``: lấy ở kết quả resolve, và khai URL luồng thật."""
    r1.state["dlna_open"] = False
    await _them(hass, r1)
    luong = "http://yt.example/api/stream/abc.def"
    nguon = mock.Mock(url=luong, mime_type="audio/mp4", extra=EXTRA)
    with mock.patch.object(r1_mp.media_source, "async_resolve_media", new=mock.AsyncMock(return_value=nguon)):
        await _phat(hass, media_content_id="media-source://tritue_youtube_player/e/quick")
    assert _the(hass) == ("Bài YT", "Ca sĩ", "https://img.example/a.jpg")
    assert hass.states.get(LOA).attributes["media_content_id"] == luong
    # nguồn thường của HA không kèm gì: giữ nguyên hành vi cũ
    thuong = mock.Mock(spec=["url", "mime_type"], url="http://x.example/b.mp3", mime_type="audio/mpeg")
    with mock.patch.object(r1_mp.media_source, "async_resolve_media", new=mock.AsyncMock(return_value=thuong)):
        await _phat(hass, media_content_id="media-source://radio_browser/b")
    assert _the(hass) == ("Home Assistant", None, None)
    assert hass.states.get(LOA).attributes["media_content_id"] == "media-source://radio_browser/b"


def test_doc_bai_chiu_du_lieu_la():
    assert r1_mp.doc_bai(None) == r1_mp.doc_bai({"metadata": "x", "thumb": "file:///etc/passwd"}) == r1_mp.ThongTinBai()
    assert r1_mp.doc_bai({"metadata": {"title": "A", "images": [{"url": "http://a/b.jpg"}]}}) == ("A", None, "http://a/b.jpg")
