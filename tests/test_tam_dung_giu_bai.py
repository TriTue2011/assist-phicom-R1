"""Nhạc đang TẠM DỪNG thì phải giữ nguyên tạm dừng: tin báo (TTS) chen vào, loa khởi động lại, để qua đêm (người dùng báo 28/12/2026).
Chỉ nút Phát mới chạy lại, đúng bài và đúng giây. Kiểm trên cả bốn tuỳ chọn đường phát với DLNA giả + AirPlay giả."""

import asyncio
import base64
import json
import time
from unittest import mock

import pytest
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError

from custom_components.r1_speaker import airplay as A
from custom_components.r1_speaker import media_player as r1_mp

from .test_nv287_giu_nhac import (LOA, MUSIC, TTS, Nguon, _nhanh_hon, cho, cho_state, dmr, nguon, phat, raop,  # noqa: F401
                                  them, thuoc_tinh)

CHE_DO = ["airplay", "airplay_truoc", "dlna", "dlna_truoc"]


def la_airplay(che_do):
    return che_do.startswith("airplay")


def luong(het_han_sau: float, ten="abc", source="youtube") -> str:
    than = base64.urlsafe_b64encode(json.dumps({"exp": int(time.time() + het_han_sau), "source": source, "target": ten}).encode()).decode().rstrip("=")
    return f"http://192.0.2.9:3030/api/stream/{than}.{'k' * 20}"


def thuc_the(hass):
    return hass.data["entity_components"]["media_player"].get_entity(LOA)


async def goi(hass, dich_vu, **them_vao):
    await hass.services.async_call("media_player", dich_vu, {"entity_id": LOA, **them_vao}, blocking=True)


def nghe(hass):
    """Mọi (trạng thái, idle_reason) mà thực thể ghi ra: bộ điều khiển danh sách phát chỉ thấy đúng chừng này."""
    ghi = []
    hass.bus.async_listen("state_changed", lambda e: e.data["entity_id"] == LOA and ghi.append(
        (e.data["new_state"].state, e.data["new_state"].attributes.get("idle_reason"))))
    return ghi


async def tam_dung_o(hass, r1, dmr, raop, nguon, che_do, bai=MUSIC, giay=62.0, **tuy_chon):
    """Đang phát ``bai`` rồi tạm dừng ở ``giay``."""
    nguon.so_goi[bai] = 40000
    nguon.so_goi[TTS] = 30
    await them(hass, r1, raop, che_do, **tuy_chon)
    await phat(hass, bai, extra={"title": "Bài A", "thumb": "https://img.example/a.jpg"})
    await cho_state(hass, "playing")
    if la_airplay(che_do):
        await goi(hass, "media_seek", seek_position=giay)
    else:
        dmr.vi_tri = giay
        thuc_the(hass)._tt = r1_mp.replace(thuc_the(hass)._tt, position=giay)
    await goi(hass, "media_pause")
    await cho_state(hass, "paused")


def kiem_dang_dung(hass, bai=MUSIC, giay=62.0):
    st = hass.states.get(LOA)
    assert st.state == "paused", (st.state, dict(st.attributes))
    assert st.attributes["media_content_id"] == bai and st.attributes["media_title"] == "Bài A"
    assert abs(st.attributes["media_position"] - giay) < 2.5 and "idle_reason" not in st.attributes


async def doc_tin(hass, dmr, che_do, tin=TTS):
    """Phát tin và chờ đọc xong."""
    talk, truoc = thuc_the(hass).coordinator.talk, thuc_the(hass).coordinator.talk.announce_seq
    await phat(hass, tin, announce=True)
    if not la_airplay(che_do):
        await cho(hass, lambda: dmr.called("SetAVTransportURI")[-1]["CurrentURI"] == tin and dmr.transport_state == "PLAYING")
        await cho_state(hass, "playing")
        dmr.transport_state = "STOPPED"
    await cho(hass, lambda: talk.announce_seq == truoc + 1)
    await hass.async_block_till_done()


def da_phat(dmr, nguon, che_do):
    return [u for u, _ in nguon.goi] if la_airplay(che_do) else [a["CurrentURI"] for a in dmr.called("SetAVTransportURI")]


def kiem_phat_tiep(hass, dmr, nguon, che_do, bai=MUSIC, giay=62.0, mo_lai=True):
    st = hass.states.get(LOA)
    assert st.state == "playing" and st.attributes["media_content_id"] == bai and st.attributes["media_title"] == "Bài A"
    if not mo_lai:
        return
    if la_airplay(che_do):
        url, tu = nguon.goi[-1]
        assert url == bai and abs(tu - giay) < 2.5
    else:
        assert dmr.called("SetAVTransportURI")[-1]["CurrentURI"] == bai
        h, m, s = dmr.called("Seek")[-1]["Target"].split(":")
        assert abs(int(h) * 3600 + int(m) * 60 + float(s) - giay) < 2.5


@pytest.mark.parametrize("che_do", CHE_DO)
@pytest.mark.parametrize("song_song", [False, True])
async def test_tts_luc_tam_dung_doc_xong_van_tam_dung_roi_phat_tiep_dung_cho(hass, r1, dmr, raop, nguon, che_do, song_song):
    await tam_dung_o(hass, r1, dmr, raop, nguon, che_do, tts_song_song_airplay=song_song)
    ghi = nghe(hass)
    for _ in range(2):
        await doc_tin(hass, dmr, che_do)
        kiem_dang_dung(hass)
    assert da_phat(dmr, nguon, che_do).count(TTS) == 2
    await asyncio.sleep(0.3)
    kiem_dang_dung(hass)                                            # không tự phát
    assert all(tt != "idle" and ly is None for tt, ly in ghi), ghi  # không ai được thấy «hết bài»
    await goi(hass, "media_play")
    await cho_state(hass, "playing")
    kiem_phat_tiep(hass, dmr, nguon, che_do, mo_lai=not la_airplay(che_do))
    assert thuc_the(hass)._treo is None
    await goi(hass, "media_stop")


async def test_airplay_doc_tin_ngay_trong_phien_dang_dung(hass, r1, dmr, raop, nguon):
    await tam_dung_o(hass, r1, dmr, raop, nguon, "airplay")
    mic = thuc_the(hass).coordinator.mic_server
    mic.am_luong, mic.gui_am_luong = (5, 15), mock.AsyncMock()
    await phat(hass, TTS, announce=True, extra={"volume": 0.8})
    await cho(hass, lambda: mic.gui_am_luong.await_count == 2)
    assert [c.args[0] for c in mic.gui_am_luong.await_args_list] == [12, 5]                    # âm lượng tin, rồi trả lại
    assert raop.phuong_thuc().count("RECORD") == 1 and "TEARDOWN" not in raop.phuong_thuc()    # không đóng / mở phiên
    assert dmr.actions == []
    await goi(hass, "media_stop")
    assert hass.states.get(LOA).state == "idle"


@pytest.mark.parametrize("che_do", CHE_DO)
async def test_stop_sau_tin_thi_het_han_khong_con_gi_de_phat_lai(hass, r1, dmr, raop, nguon, che_do):
    await tam_dung_o(hass, r1, dmr, raop, nguon, che_do)
    await doc_tin(hass, dmr, che_do)
    await goi(hass, "media_stop")
    assert hass.states.get(LOA).state == "idle" and thuc_the(hass)._treo is None
    assert thuoc_tinh(hass)["idle_reason"] == "stopped"


@pytest.mark.parametrize("che_do", CHE_DO)
async def test_phat_bai_khac_thi_bo_bai_dang_dung(hass, r1, dmr, raop, nguon, che_do):
    await tam_dung_o(hass, r1, dmr, raop, nguon, che_do)
    await doc_tin(hass, dmr, che_do)
    await phat(hass, "http://nhac.example/b.mp3")
    await cho_state(hass, "playing")
    assert thuc_the(hass)._treo is None and thuoc_tinh(hass)["media_content_id"] == "http://nhac.example/b.mp3"
    await goi(hass, "media_stop")


async def mat_loa(hass, dmr, raop, che_do):
    """Loa khởi động lại (04:00): AirPlay đứt kết nối / renderer lên lại trong trạng thái dừng."""
    if la_airplay(che_do):
        for w in list(raop._khach_dang_mo):
            w.close()
        await cho(hass, lambda: thuc_the(hass)._ap is None)
    else:
        dmr.transport_state, dmr.uri = "STOPPED", ""
        await thuc_the(hass).async_lam_moi()
    await hass.async_block_till_done()


@pytest.mark.parametrize("che_do", CHE_DO)
async def test_loa_khoi_dong_lai_luc_tam_dung_sang_bam_phat_nghe_tiep(hass, r1, dmr, raop, nguon, che_do):
    cu, moi = luong(-10), luong(3600, "abc")
    xin = []

    async def get_stream(call):
        xin.append(dict(call.data))
        return {"stream_url": moi}
    hass.services.async_register("tritue_youtube_player", "get_stream", get_stream, supports_response=SupportsResponse.ONLY)
    nguon.so_goi[moi] = 40000
    with mock.patch.object(A, "GIU_KET_NOI_S", 0.2):
        await tam_dung_o(hass, r1, dmr, raop, nguon, che_do, bai=cu)
        ghi = nghe(hass)
        await mat_loa(hass, dmr, raop, che_do)
    kiem_dang_dung(hass, cu)
    truoc = len(da_phat(dmr, nguon, che_do))
    await doc_tin(hass, dmr, che_do)                                # tin lúc loa vừa lên lại
    kiem_dang_dung(hass, cu)
    assert all(tt != "idle" for tt, _ in ghi) and da_phat(dmr, nguon, che_do)[truoc:] == [TTS]
    await goi(hass, "media_play")
    await cho_state(hass, "playing")
    assert [(x["source"], x["target"]) for x in xin] == [("youtube", "abc")]
    kiem_phat_tiep(hass, dmr, nguon, che_do, bai=moi)
    await goi(hass, "media_stop")


async def test_dlna_url_het_han_thi_mo_lai_chu_khong_chi_play(hass, r1, dmr, raop, nguon):
    cu, moi = luong(-10), luong(3600)

    async def get_stream(call):
        return {"stream_url": moi}
    hass.services.async_register("tritue_youtube_player", "get_stream", get_stream, supports_response=SupportsResponse.ONLY)
    await tam_dung_o(hass, r1, dmr, raop, nguon, "dlna", bai=cu)
    await goi(hass, "media_play")
    kiem_phat_tiep(hass, dmr, nguon, "dlna", bai=moi)


async def test_dlna_tam_dung_ngan_thi_chi_play(hass, r1, dmr, raop, nguon):
    await tam_dung_o(hass, r1, dmr, raop, nguon, "dlna")
    await goi(hass, "media_play")
    await cho_state(hass, "playing")
    assert len(dmr.called("SetAVTransportURI")) == 1 and thuc_the(hass)._treo is None


async def test_dlna_tam_dung_lau_thi_mo_lai_tu_cho_cu(hass, r1, dmr, raop, nguon):
    await tam_dung_o(hass, r1, dmr, raop, nguon, "dlna")
    thuc_the(hass)._dung_luc -= r1_mp.DUNG_LAU_S + 1
    await goi(hass, "media_play")
    assert len(dmr.called("SetAVTransportURI")) == 2
    kiem_phat_tiep(hass, dmr, nguon, "dlna")


@pytest.mark.parametrize("che_do", ["airplay", "dlna"])
async def test_mo_lai_hong_thi_van_tam_dung_de_bam_lai(hass, r1, dmr, raop, nguon, che_do):
    await tam_dung_o(hass, r1, dmr, raop, nguon, che_do)
    with mock.patch.object(A, "GIU_KET_NOI_S", 0.2):
        await mat_loa(hass, dmr, raop, che_do) if che_do == "dlna" else await _dut_ngay(hass, raop)
    if che_do == "airplay":
        raop.tra_ma = {"ANNOUNCE": 453}
    else:
        dmr.tu_choi = {"SetAVTransportURI"}
    with pytest.raises(HomeAssistantError):
        await goi(hass, "media_play")
    kiem_dang_dung(hass)
    raop.tra_ma, dmr.tu_choi = {}, set()
    await goi(hass, "media_play")
    await cho_state(hass, "playing")
    kiem_phat_tiep(hass, dmr, nguon, che_do)
    await goi(hass, "media_stop")


async def _dut_ngay(hass, raop):
    """Phiên AirPlay hỏng khi đang tạm dừng (không chờ chu kỳ giữ kết nối 20 giây)."""
    ap = thuc_the(hass)._ap

    async def hong():
        raise A.LoiAirPlay("mất kết nối AirPlay (giả)")
    with mock.patch.object(ap, "chay", new=hong):
        thuc_the(hass)._ap_tac.cancel()
        await asyncio.wait({thuc_the(hass)._ap_tac})
        await thuc_the(hass)._chay_ap(ap)


async def test_tua_luc_dang_treo_chi_doi_cho_dung(hass, r1, dmr, raop, nguon):
    await tam_dung_o(hass, r1, dmr, raop, nguon, "airplay")
    await _dut_ngay(hass, raop)
    await goi(hass, "media_seek", seek_position=120)
    kiem_dang_dung(hass, giay=120)
    await goi(hass, "media_pause")                                  # đã dừng: không làm gì, không lỗi
    await goi(hass, "media_play")
    kiem_phat_tiep(hass, dmr, nguon, "airplay", giay=120)
    await goi(hass, "media_stop")


async def test_loa_reset_luc_bat_tay_thi_thu_lai(hass, r1, dmr, raop, nguon):
    """Loa thật (28/12/2026) đóng kết nối RTSP mới mở ngay sau phiên cũ: thử lại chứ không mất tiếng."""
    await them(hass, r1, raop, "airplay")
    goc, lan = A._Rtsp.yeu_cau, []

    async def yeu_cau(self, phuong_thuc, *a, **k):
        if phuong_thuc == "ANNOUNCE" and len(lan) < 2:
            lan.append(1)
            raise ConnectionResetError(104, "Connection reset by peer") if len(lan) == 1 else A.LoiDutRtsp("loa đóng kết nối RTSP")
        return await goc(self, phuong_thuc, *a, **k)
    with mock.patch.object(A._Rtsp, "yeu_cau", new=yeu_cau):
        await phat(hass, MUSIC)
    assert len(lan) == 2 and hass.states.get(LOA).state == "playing"
    await goi(hass, "media_stop")


async def test_bam_dung_trong_luc_cho_thu_lai_thi_khong_phat_nua(hass, r1, dmr, raop, nguon):
    await them(hass, r1, raop, "airplay")

    async def yeu_cau(self, *a, **k):
        raise A.LoiDutRtsp("loa đóng kết nối RTSP")
    with mock.patch.object(A._Rtsp, "yeu_cau", new=yeu_cau):
        tac = hass.async_create_task(phat(hass, MUSIC))
        await asyncio.sleep(0.2)
        await goi(hass, "media_stop")
    with pytest.raises(HomeAssistantError):
        await tac
    assert hass.states.get(LOA).state == "idle" and raop.audio == []
