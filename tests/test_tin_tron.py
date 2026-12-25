"""Tin báo (TTS) phát cùng lúc với nhạc: HA trộn tin vào chính luồng nhạc AirPlay.

Loa thật chỉ cho MỘT nguồn phát: tin đi đường khác (DLNA) là nhạc AirPlay bị dừng hẳn, tin xong không phát lại (người dùng báo 25/12/2026). Nên
ở đây kiểm từng mẫu tiếng tới loa giả: nhạc liên tục, tin nằm CÙNG gói với nhạc, và DLNA không bao giờ bị đụng khi nhạc ở AirPlay."""

import array
import asyncio
import struct
from unittest import mock

import pytest

from custom_components.r1_speaker import airplay as A
from custom_components.r1_speaker import media_player as r1_mp

from .test_airplay import loa, nguon as nguon_pcm, pcm_hang, phien  # noqa: F401
from .test_nv287_giu_nhac import (LOA, MUSIC, TTS, _nhanh, _nhanh_hon, cho, cho_state, dmr, phat, raop,  # noqa: F401
                                  them)

NHAC, TIN = 1000, 300


class Nguon:
    """Thay ``tao_nguon``: nhạc là các mẫu 1000, tin là các mẫu 300 → gói trộn đọc ra 1300 (hoặc nhạc đã hạ + 300)."""

    def __init__(self):
        self.goi, self.so_goi, self.hong = [], {MUSIC: 4000, TTS: 50}, set()

    def __call__(self, url, bat_dau=0.0, ffmpeg=None):
        self.goi.append(url)

        async def gen():
            if url in self.hong:
                raise A.LoiAirPlay("ffmpeg thoát mã 1 (giả)")
            yield pcm_hang(NHAC if url == MUSIC else TIN, self.so_goi.get(url, 50))
        return gen


@pytest.fixture
def nguon():
    n = Nguon()
    with mock.patch.object(r1_mp, "tao_nguon", new=n):
        yield n


def mau(loa_gia) -> list[int]:
    """Mẫu đầu của từng gói RTP, theo thứ tự số gói."""
    goi = sorted(((struct.unpack(">H", d[2:4])[0], d) for _, d, _ in loa_gia.audio))
    return [struct.unpack(">h", d[12:14])[0] for _, d in goi]


def seq_lien_tuc(loa_gia) -> bool:
    s = [struct.unpack(">H", d[2:4])[0] for _, d, _ in loa_gia.audio]
    return all((b - a) & 0xFFFF == 1 for a, b in zip(s, s[1:]))


def thuc_the(hass):
    return hass.data["entity_components"]["media_player"].get_entity(LOA)


async def nhac_airplay(hass, r1, raop, **tuy_chon):
    await them(hass, r1, raop, "airplay_truoc", tts_song_song_airplay=True, **tuy_chon)
    await phat(hass, MUSIC)
    await cho_state(hass, "playing")


async def dung(hass):
    await hass.services.async_call("media_player", "media_stop", {"entity_id": LOA}, blocking=True)
    await hass.async_block_till_done()


# ── hàm trộn / phiên AirPlay ─────────────────────────────────────────────────

def test_tron_cong_mau_ha_nhac_va_cat_bien():
    def tr(a, b, h=1.0):
        return array.array("h", A.tron_tin(array.array("h", a).tobytes(), array.array("h", b).tobytes(), h)).tolist()
    assert tr([1000, -1000], [300, 300]) == [1300, -700]
    assert tr([1000, -1000], [300, 300], 0.5) == [800, -200]
    assert tr([30000, -30000], [30000, -30000]) == [32767, -32768]


async def test_het_nhac_khi_tin_con_do_thi_noi_not(loa):
    ap = phien(loa, nguon_pcm(pcm_hang(NHAC, 30)))
    tin = A.TinChen(nguon_pcm(pcm_hang(TIN, 60)))
    await tin.san.wait()
    tac = asyncio.create_task(ap.chay())
    await ap.da_bat_dau.wait()
    ap.chen(tin)
    assert await tac == "finished"
    m = mau(loa)
    assert m.count(TIN) + m.count(NHAC + TIN) == 60 and m[-1] == TIN and tin.xong.is_set() and not tin.bi_huy


async def test_bo_giai_ma_tin_cham_thi_nhac_van_chay_deu(loa):
    ap = phien(loa, nguon_pcm(pcm_hang(NHAC, 250)))
    tin = A.TinChen(nguon_pcm(pcm_hang(TIN, 35), pcm_hang(TIN, 5), cho=0.5))       # hụt giữa chừng: bù im lặng
    await tin.san.wait()
    tac = asyncio.create_task(ap.chay())
    await ap.da_bat_dau.wait()
    ap.chen(tin)
    await tac
    m = mau(loa)
    assert len(m) == 250 and set(m) == {NHAC, NHAC + TIN} and m.count(NHAC + TIN) == 40 and seq_lien_tuc(loa)


# ── thực thể ─────────────────────────────────────────────────────────────────

async def test_nhac_airplay_khong_dung_tin_nam_trong_nhac(hass, r1, dmr, raop, nguon):
    await nhac_airplay(hass, r1, raop)
    trang_thai = []
    hass.bus.async_listen("state_changed", lambda e: e.data["entity_id"] == LOA and trang_thai.append(e.data["new_state"].state))
    await phat(hass, TTS, announce=True)
    await cho(hass, lambda: thuc_the(hass).coordinator.talk.announce_seq == 1)
    n = len(raop.audio)
    await cho(hass, lambda: len(raop.audio) > n + 20)
    m = mau(raop)
    assert m.count(NHAC + TIN) == 50 and set(m) == {NHAC, NHAC + TIN} and m[-1] == NHAC        # tin đủ, nhạc trước/trong/sau tin
    assert seq_lien_tuc(raop) and raop.phuong_thuc().count("RECORD") == 1
    assert not {"FLUSH", "TEARDOWN"} & set(raop.phuong_thuc())
    assert dmr.actions == [] and not any(c["open"] for c in r1.commands("Set_DLNA_Open"))       # đụng DLNA là loa thật tắt nhạc
    assert nguon.goi == [MUSIC, TTS] and set(trang_thai) <= {"playing"}
    await dung(hass)


async def test_ha_nhac_chi_ha_nhac_khong_ha_tin_khong_dung_am_luong_loa(hass, r1, dmr, raop, nguon):
    await nhac_airplay(hass, r1, raop, ha_nhac_xuong=True, ha_nhac_nac=5)
    mic = thuc_the(hass).coordinator.mic_server
    mic.am_luong, mic.gui_am_luong = (10, 15), mock.AsyncMock()
    await phat(hass, TTS, announce=True)
    await cho(hass, lambda: thuc_the(hass).coordinator.talk.announce_seq == 1)
    m = mau(raop)
    assert m.count(int(NHAC * 10 ** (-15 / 20)) + TIN) == 50 and m[-1] == NHAC                 # hạ 15 dB rồi trả đúng mức
    mic.gui_am_luong.assert_not_awaited()
    await dung(hass)


async def test_tin_hong_ve_duong_thuong_nhac_phat_lai(hass, r1, dmr, raop, nguon):
    await nhac_airplay(hass, r1, raop)
    goc, lan = nguon.__call__, []

    def hong_lan_dau(url, bat_dau=0.0, ffmpeg=None):
        if url == TTS:
            lan.append(1)
            nguon.hong = {TTS} if len(lan) == 1 else set()
        return goc(url, bat_dau)

    def nguon_moi(url, bat_dau=0.0, ffmpeg=None):
        gen, hong = hong_lan_dau(url, bat_dau), url in nguon.hong

        async def ra():
            if hong:
                raise A.LoiAirPlay("giả")
            async for c in gen():
                yield c
        return ra

    with mock.patch.object(r1_mp, "tao_nguon", new=nguon_moi):
        await phat(hass, TTS, announce=True)
        await cho(hass, lambda: nguon.goi.count(MUSIC) >= 2)
    assert nguon.goi[:4] == [MUSIC, TTS, TTS, MUSIC]
    await dung(hass)


async def test_nhac_dlna_thi_tam_dung_phat_tin_roi_phat_lai_khong_mo_airplay(hass, r1, dmr, raop, nguon):
    """Nhạc DLNA: mở AirPlay là loa thật tắt DLNA, nên tin phải đi đường thường."""
    await them(hass, r1, raop, "dlna", tts_song_song_airplay=True, ha_nhac_xuong=True)
    await phat(hass, MUSIC)
    await cho_state(hass, "playing")
    await phat(hass, TTS, announce=True)
    await cho(hass, lambda: [a["CurrentURI"] for a in dmr.called("SetAVTransportURI")] == [MUSIC, TTS] and dmr.transport_state == "PLAYING")
    dmr.transport_state = "STOPPED"
    await cho(hass, lambda: [a["CurrentURI"] for a in dmr.called("SetAVTransportURI")] == [MUSIC, TTS, MUSIC])
    assert raop.yeu_cau == [] and "Pause" in [n for n, _ in dmr.actions]


async def test_tin_moi_thay_tin_cu_va_stop_dung_ca_hai(hass, r1, dmr, raop, nguon):
    nguon.so_goi[TTS] = 2000
    await nhac_airplay(hass, r1, raop)
    talk = thuc_the(hass).coordinator.talk
    await phat(hass, TTS, announce=True)
    await cho(hass, lambda: NHAC + TIN in mau(raop))
    await phat(hass, TTS + "2", announce=True)
    await cho(hass, lambda: talk.announce_seq == 1)
    assert max(mau(raop)) == NHAC + TIN                         # không bao giờ hai tin chồng nhau
    await dung(hass)
    await cho(hass, lambda: talk.announce_seq == 2)
    assert hass.states.get(LOA).state == "idle" and talk.music.holds == 0


async def test_tam_dung_nhac_giua_tin_thi_tin_im_va_nhac_tiep_duoc(hass, r1, dmr, raop, nguon):
    nguon.so_goi[TTS] = 2000
    await nhac_airplay(hass, r1, raop)
    await phat(hass, TTS, announce=True)
    await cho(hass, lambda: NHAC + TIN in mau(raop))
    await hass.services.async_call("media_player", "media_pause", {"entity_id": LOA}, blocking=True)
    await cho(hass, lambda: thuc_the(hass).coordinator.talk.announce_seq == 1)
    n = len(raop.audio)
    await hass.services.async_call("media_player", "media_play", {"entity_id": LOA}, blocking=True)
    await cho(hass, lambda: len(raop.audio) > n + 60)
    assert set(mau(raop)[n + 5:]) == {NHAC}
    await dung(hass)
