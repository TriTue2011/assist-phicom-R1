#!/usr/bin/env python3
"""Thử giao thức Cast với máy chủ YouTube THẬT, không cần điện thoại, loa hay Home Assistant.

Chương trình đóng cả hai vai: «loa» chạy đúng mã của tích hợp (``cast_youtube/phien.py`` + ``ban_va.py``), «điện thoại» ghép mã, nối vào rồi gửi
danh sách bài. In ĐẠT / HỎNG cho từng bước; bước nào hỏng thì sửa bản vá tương ứng trong ``cast_youtube/ban_va.py``.

    pip install aiohttp
    python tools/thu_cast_youtube.py
"""

import asyncio
import importlib
import json
import sys
import types
import uuid
from pathlib import Path

import aiohttp

GOI = Path(__file__).resolve().parent.parent / "custom_components/r1_speaker/cast_youtube"
_goi = types.ModuleType("cast_youtube")           # nạp riêng các tệp giao thức, không kéo theo Home Assistant
_goi.__path__ = [str(GOI)]
sys.modules["cast_youtube"] = _goi
gt = importlib.import_module("cast_youtube.giao_thuc")
phien = importlib.import_module("cast_youtube.phien")

BAI = ["dQw4w9WgXcQ", "9bZkp7q19f0"]
hong = 0


def ghi(ten, dat, them=""):
    global hong
    hong += not dat
    print(("ĐẠT  " if dat else "HỎNG ") + ten + (f" — {them}" if them else ""), flush=True)


class DienThoaiGia:
    """Phần app YouTube, đủ để ghép, gửi lệnh và đọc trạng thái."""

    def __init__(self, http, the, app):
        self.http, self.the, self.app, self.aid, self.rid, self.ofs = http, the, app, 0, 1, 0
        self.tin = asyncio.Queue()

    async def _bind(self, params, data=None):
        return await self.http.request("POST" if data is not None else "GET", f"{gt.GOC}/api/lounge/bc/bind", params={
            "VER": 8, "v": 2, "loungeIdToken": self.the, "t": 1, **params}, data=data, timeout=aiohttp.ClientTimeout(total=60))

    async def noi(self):
        tl = await self._bind({"RID": self.rid, "CVER": 1}, {
            "app": "android-phone-13.14.55", "mdx-version": 3, "name": "Thu cast", "id": uuid.uuid4().hex, "device": "REMOTE_CONTROL",
            "capabilities": "que,dsdtr,atp", "method": "setPlaylist", "magnaKey": "cloudPairedDevice", "ui": "true", "theme": self.app,
            "loungeIdToken": self.the, "count": 0})
        for so, ten, nd in gt.BoTach().them(await tl.text()):
            self.aid = so
            if ten == "c":
                self.sid = nd[0]
            elif ten == "S":
                self.gs = nd
            else:
                self.tin.put_nowait((ten, nd))

    async def lenh(self, ten, **kw):
        self.rid += 1
        tl = await self._bind({"SID": self.sid, "gsessionid": self.gs, "RID": self.rid, "AID": self.aid, "CVER": 1},
                              {"count": 1, "ofs": self.ofs, "req0__sc": ten, **{f"req0_{k}": v for k, v in kw.items()}})
        self.ofs += 1
        tl.raise_for_status()

    async def nghe(self):
        while True:
            tach = gt.BoTach()
            async with await self._bind({"SID": self.sid, "gsessionid": self.gs, "RID": "rpc", "AID": self.aid, "CI": 0, "TYPE": "xmlhttp"}) as tl:
                async for khuc in tl.content.iter_any():
                    for so, ten, nd in tach.them(khuc.decode()):
                        self.aid = so
                        self.tin.put_nowait((ten, nd))

    async def cho(self, ten, dk=lambda nd: True, han=12):
        try:
            async with asyncio.timeout(han):
                while True:
                    t, nd = await self.tin.get()
                    if t == ten and dk(nd):
                        return nd
        except TimeoutError:
            return None


async def thu(http, app):
    print(f"— {'YouTube Music' if app == gt.APP_MUSIC else 'YouTube'}")
    nhan = asyncio.Queue()
    mh = gt.ManHinh(str(uuid.uuid4()))

    async def khi_tin(ten, nd):
        nhan.put_nowait((ten, nd))

    async def cho_loa(ten, dk=lambda nd: True, han=12):
        try:
            async with asyncio.timeout(han):
                while True:
                    t, nd = await nhan.get()
                    if t == ten and dk(nd):
                        return nd
        except TimeoutError:
            return None

    loa = phien.PhienLounge(http, lambda viec, ten: asyncio.create_task(viec), mh, "Loa thu", app, khi_tin, lambda: None)
    nghe = None
    try:
        await loa.mo()
        ghi("mở phiên", True, "có bí mật màn hình" if mh.bi_mat else "KHÔNG có bí mật màn hình")
        ma = str(uuid.uuid4())
        await loa.ghep(ma)
        man = {}
        for _ in range(10):                       # mã vừa ghép mất một chút mới tra được; app thật cũng hỏi đi hỏi lại
            async with http.get(f"{gt.GOC}/api/lounge/pairing/get_screen", params={"pairing_code": ma}) as tl:
                if tl.status == 200:
                    man = json.loads(await tl.text())["screen"]
                    break
            await asyncio.sleep(0.5)
        ghi("ghép mã, app tìm thấy loa", man.get("screenId") == mh.ma, str(man.get("name")))
        dt = DienThoaiGia(http, man["loungeToken"], app)
        await dt.noi()
        nghe = asyncio.create_task(dt.nghe())
        nd = await cho_loa("loungeStatus", lambda nd: loa.gt.doc_dien_thoai(nd)[0])
        ghi("loa thấy điện thoại nối", nd is not None, ", ".join(d.ten for d in loa.gt.doc_dien_thoai(nd)[0].values()) if nd else "")
        await dt.lenh("setPlaylist", videoId=BAI[0], currentIndex=0, currentTime=5, listId="RQthu", videoIds=",".join(BAI))
        nd = await cho_loa("setPlaylist", lambda nd: isinstance(nd, dict) and nd.get("videoId") == BAI[0])
        ghi("loa nhận danh sách bài", nd is not None, str((nd or {}).get("videoIds")))
        tt = gt.TrangThai(gt.DANG_PHAT, BAI[0], 7.0, 213.0, "a" * 16, "RQthu", 0, co_ke=True)
        loa.gui(loa.gt.tin_dang_phat(tt), loa.gt.tin_trang_thai(tt), loa.gt.tin_nut(tt))
        nd = await dt.cho("nowPlaying", lambda nd: isinstance(nd, dict) and nd.get("videoId") == BAI[0] and str(nd.get("state")) == "1")
        ghi("app nhận bài đang phát", nd is not None, f"vị trí {nd.get('currentTime')} / {nd.get('duration')}" if nd else "")
        for ten in ("pause", "next"):
            await dt.lenh(ten)
            ghi(f"loa nhận lệnh {ten}", await cho_loa(ten) is not None)
        ghi("YouTube cho bài tự phát", bool(ke := await loa.bai_tu_phat(BAI[0], {BAI[0]})), str(ke))
        bai = await loa.thong_tin_bai(BAI[0])
        ghi("YouTube cho tên và ảnh bài", bool(bai.get("title") and bai.get("thumbnail")), str(bai.get("title")))
    except Exception as exc:  # noqa: BLE001
        ghi("chạy hết các bước", False, repr(exc))
    finally:
        if nghe is not None:
            nghe.cancel()
        await loa.dong()


async def main():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as http:
        for app in (gt.APP_YOUTUBE, gt.APP_MUSIC):
            await thu(http, app)
    print("Tất cả đạt" if not hong else f"{hong} bước hỏng")
    return 1 if hong else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
