"""Giao thức «lounge» của YouTube, phần GỐC: chỉ dựng yêu cầu và đọc trả lời, không mở kết nối nào.

Viết lại bằng Python theo thư viện yt-cast-receiver 2.1.0 (Copyright (c) patrickkfkan, giấy phép MIT).
YouTube không công bố giao thức này và thỉnh thoảng đổi: chỗ đổi ghi ở ``ban_va.py``, KHÔNG sửa vào đây.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

GOC = "https://www.youtube.com"
#: Hai app, hai «màn hình» riêng phía YouTube.
APP_YOUTUBE, APP_MUSIC = "cl", "m"
#: Mã trạng thái trình phát mà app hiểu.
CHUA_CO, DANG_PHAT, TAM_DUNG, DANG_TAI, DA_DUNG = -1, 1, 2, 3, 4
TU_PHAT, KHONG_TU_PHAT, KHONG_HO_TRO = "ENABLED", "DISABLED", "UNSUPPORTED"
MA_VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
#: Một tin lớn hơn ngần này ký tự là hỏng (hàng đợi vài trăm bài chỉ vài KB): bỏ, không để bộ đệm phình mãi.
TIN_TOI_DA = 2_000_000

Tin = tuple[str, dict[str, Any]]


@dataclass(slots=True)
class YeuCau:
    url: str
    method: str = "GET"
    params: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] | None = None
    json: dict[str, Any] | None = None
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ManHinh:
    """Danh tính của loa với YouTube, giữ qua lần khởi động lại để app nhận ra loa cũ."""

    thiet_bi: str
    ma: str = ""
    bi_mat: str = ""


@dataclass(slots=True)
class KetNoi:
    """Số hiệu của MỘT lần nối. Nối lại là tạo cái mới, không dùng lại số cũ."""

    the: str                    # loungeIdToken
    sid: str = ""
    gsession: str = ""
    aid: int = 0                # số hiệu tin gần nhất đã NHẬN
    rid: int = field(default_factory=lambda: 41000 + secrets.randbelow(9000))
    ofs: int = 0


@dataclass(slots=True, frozen=True)
class DienThoai:
    id: str
    ten: str
    tu_phat: bool               # app có nút «Tự động phát»


@dataclass(slots=True)
class TrangThai:
    """Ảnh chụp trình phát để báo cho app."""

    ma: int = CHUA_CO
    video: str = ""
    vi_tri: float = 0.0
    dai: float = 0.0
    cpn: str = ""
    list_id: str = ""
    chi_so: int | None = None
    params: str = ""
    ctt: str = ""
    co_truoc: bool = False
    co_ke: bool = False


class GiaoThucGoc:
    """Mỗi việc một hàm nhỏ để ``ban_va.GiaoThuc`` ghi đè đúng chỗ YouTube đổi."""

    # ── màn hình, thẻ, mã ghép ──────────────────────────────────────────────

    def yc_tao_man_hinh(self) -> YeuCau:
        return YeuCau(f"{GOC}/api/lounge/pairing/generate_screen_id")

    def doc_man_hinh(self, chu: str, man_hinh: ManHinh) -> None:
        man_hinh.ma = chu.strip()

    def man_hinh_dung_duoc(self, man_hinh: ManHinh) -> bool:
        return bool(man_hinh.ma)

    def yc_the(self, man_hinh: ManHinh) -> YeuCau:
        return YeuCau(f"{GOC}/api/lounge/pairing/get_lounge_token_batch", "POST", data={"screen_ids": man_hinh.ma})

    def doc_the(self, chu: str) -> str:
        """Thẻ phiên; ValueError nếu YouTube không cấp (mã màn hình đã bị xoá)."""
        try:
            return str(json.loads(chu)["screens"][0]["loungeToken"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("YouTube không cấp loungeToken") from exc

    def yc_ghep(self, man_hinh: ManHinh, ten: str, ma_ghep: str) -> YeuCau:
        return YeuCau(f"{GOC}/api/lounge/pairing/register_pairing_code", "POST", data={
            "access_type": "permanent", "app": "ytcr", "pairing_code": ma_ghep, "screen_id": man_hinh.ma,
            "screen_name": ten, "device_id": man_hinh.thiet_bi})

    # ── kênh tin ────────────────────────────────────────────────────────────

    def tham_so_chung(self, man_hinh: ManHinh, ten: str, app: str, kn: KetNoi) -> dict[str, Any]:
        return {
            "device": "LOUNGE_SCREEN", "id": man_hinh.thiet_bi, "obfuscatedGaiaId": "", "name": ten, "app": "ytcr", "theme": app,
            "capabilities": "dsp,mic,dpa,ntb", "cst": "m", "mdxVersion": 2, "loungeIdToken": kn.the, "VER": 8, "v": 2,
            "zx": secrets.token_hex(6), "t": 1}

    def thong_tin_may(self) -> str:
        return json.dumps({
            "brand": "Phicomm", "model": "R1", "year": 0, "os": "Windows", "osVersion": "10.0", "chipset": "", "clientName": "TVHTML5",
            "dialAdditionalDataSupportLevel": "unsupported", "mdxDialServerType": "MDX_DIAL_SERVER_TYPE_UNKNOWN"})

    def yc_mo(self, man_hinh: ManHinh, ten: str, app: str, kn: KetNoi) -> YeuCau:
        p = {**self.tham_so_chung(man_hinh, ten, app, kn), "deviceInfo": self.thong_tin_may(), "RID": kn.rid, "CVER": 1}
        kn.rid += 1
        return YeuCau(f"{GOC}/api/lounge/bc/bind", "POST", p, data={"count": "0"})

    def yc_nghe(self, man_hinh: ManHinh, ten: str, app: str, kn: KetNoi) -> YeuCau:
        return YeuCau(f"{GOC}/api/lounge/bc/bind", params={
            **self.tham_so_chung(man_hinh, ten, app, kn), "RID": "rpc", "SID": kn.sid, "CI": 0, "AID": kn.aid, "gsessionid": kn.gsession,
            "TYPE": "xmlhttp"})

    def yc_gui(self, man_hinh: ManHinh, ten: str, app: str, kn: KetNoi, tin: list[Tin]) -> YeuCau:
        p = {**self.tham_so_chung(man_hinh, ten, app, kn), "deviceInfo": self.thong_tin_may(), "SID": kn.sid, "RID": kn.rid, "AID": kn.aid,
             "gsessionid": kn.gsession}
        than: dict[str, Any] = {"count": len(tin), "ofs": kn.ofs}
        for i, (ten_tin, noi_dung) in enumerate(tin):
            than[f"req{i}__sc"] = ten_tin
            than.update({f"req{i}_{k}": self._chu(v) for k, v in noi_dung.items()})
        kn.rid += 1
        kn.ofs += len(tin)
        return YeuCau(f"{GOC}/api/lounge/bc/bind", "POST", p, data=than)

    @staticmethod
    def _chu(v: Any) -> Any:
        return ("true" if v else "false") if isinstance(v, bool) else v

    # ── đọc lệnh của app ────────────────────────────────────────────────────

    def doc_mo_app(self, than: Mapping[str, list[str]]) -> tuple[str, str]:
        """Thân của lệnh DIAL «mở YouTube» → (app, mã ghép). ValueError nếu thiếu."""
        app, ma = (than.get("theme") or [""])[0], (than.get("pairingCode") or [""])[0]
        if not ma or app not in (APP_YOUTUBE, APP_MUSIC):
            raise ValueError("thiếu pairingCode hoặc theme lạ")
        return app, ma

    def doc_dien_thoai(self, noi_dung: Mapping[str, Any]) -> tuple[dict[str, DienThoai], bool]:
        """``loungeStatus`` → (các điện thoại đang nối, lần đổi này có phải do người dùng bấm NGẮT không)."""
        may: dict[str, DienThoai] = {}
        for d in self._json(noi_dung.get("devices"), []):
            if isinstance(d, dict) and d.get("type") == "REMOTE_CONTROL" and d.get("id"):
                may[str(d["id"])] = DienThoai(str(d["id"]), str(d.get("user") or d.get("name") or d.get("clientName") or "?"),
                                             "atp" in str(d.get("capabilities") or "").split(","))
        su_kien = self._json(noi_dung.get("connectionEventDetails"), {})
        return may, isinstance(su_kien, dict) and str(su_kien.get("ui")).lower() == "true"

    @staticmethod
    def _json(chu: Any, khong_co: Any) -> Any:
        try:
            return json.loads(chu) if chu else khong_co
        except (TypeError, ValueError):
            return khong_co

    # ── dựng tin báo cho app ────────────────────────────────────────────────

    def tin_dang_phat(self, tt: TrangThai) -> Tin:
        if not tt.video:
            return "nowPlaying", {}
        p = {**self.tin_trang_thai(tt)[1], "videoId": tt.video}
        for k, v in (("listId", tt.list_id), ("currentIndex", tt.chi_so), ("ctt", tt.ctt), ("params", tt.params)):
            if v not in ("", None):
                p[k] = v
        return "nowPlaying", p

    def tin_trang_thai(self, tt: TrangThai) -> Tin:
        return "onStateChange", {"state": tt.ma, "currentTime": round(tt.vi_tri, 3), "duration": round(tt.dai, 3), "cpn": tt.cpn,
                                 "loadedTime": round(tt.dai, 3) if tt.ma in (DANG_PHAT, TAM_DUNG, DANG_TAI) else 0,
                                 "seekableStartTime": 0, "seekableEndTime": round(tt.dai, 3)}

    def tin_nut(self, tt: TrangThai) -> Tin:
        return "onHasPreviousNextChanged", {"hasPrevious": tt.co_truoc, "hasNext": tt.co_ke}

    def tin_am_luong(self, muc: int, tat: bool) -> Tin:
        return "onVolumeChanged", {"volume": muc, "muted": tat}

    def tin_tu_phat(self, che_do: str) -> Tin:
        return "onAutoplayModeChanged", {"autoplayMode": che_do}

    def tin_bai_tu_phat(self, video: str | None) -> Tin:
        return "autoplayUpNext", {"videoId": video} if video else {}

    def tin_dong(self) -> Tin:
        return "loungeScreenDisconnected", {}

    # ── bài tự phát khi hết hàng đợi ────────────────────────────────────────

    def yc_bai_ke(self, video: str, list_id: str = "") -> YeuCau:
        than: dict[str, Any] = {"context": {"client": {"clientName": "TVHTML5", "clientVersion": "7.20230405.08.01"}}, "videoId": video,
                                "enableMdxAutoplay": True, "isMdxPlayback": True}
        if list_id:
            than["playlistId"] = list_id
        return YeuCau(f"{GOC}/youtubei/v1/next", "POST", {"prettyPrint": "false"}, json=than, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) SMART-TV; Tizen 4.0"})

    def doc_bai_ke(self, tra_loi: Any) -> str | None:
        """Mã video YouTube định phát tiếp, hoặc None."""
        o = self._di(tra_loi, "contents", "singleColumnWatchNextResults", "autoplay", "autoplay", "sets", 0)
        ma = (self._di(o, "nextVideoRenderer", "autoplayEndpointRenderer", "endpoint", "watchEndpoint", "videoId")
              or self._di(o, "autoplayVideoRenderer", "mdxAutoplayVideoRenderer", "navigationEndpoint", "watchEndpoint", "videoId"))
        return ma if isinstance(ma, str) and MA_VIDEO.fullmatch(ma) else None

    # ── tên, ca sĩ, ảnh bìa của một bài ─────────────────────────────────────

    def yc_thong_tin(self, video: str) -> YeuCau:
        return YeuCau(f"{GOC}/oembed", params={"url": f"https://www.youtube.com/watch?v={video}", "format": "json"})

    def doc_thong_tin(self, chu: str) -> dict[str, str]:
        """``title`` / ``artist`` / ``thumbnail``, thiếu gì thì vắng khoá đó. ValueError nếu không phải JSON."""
        d = json.loads(chu)
        d = d if isinstance(d, dict) else {}
        bai = {"title": str(d.get("title") or "")[:300], "artist": str(d.get("author_name") or "").removesuffix(" - Topic")[:200],
               "thumbnail": str(d.get("thumbnail_url") or "")}
        return {k: v for k, v in bai.items() if v}

    @staticmethod
    def anh_bia(video: str) -> str:
        """Ảnh bìa suy ra từ mã video, dùng khi không hỏi được YouTube."""
        return f"https://i.ytimg.com/vi/{video}/hqdefault.jpg"

    @staticmethod
    def _di(o: Any, *duong: str | int) -> Any:
        for k in duong:
            try:
                o = o[k]
            except (KeyError, IndexError, TypeError):
                return None
        return o


class BoTach:
    """Tách dòng chữ của kênh tin (``<độ dài>\\n[[số, ["tên", …]], …]``) thành từng tin. Tin tới cụt thì chờ phần sau."""

    def __init__(self) -> None:
        self._dem = ""
        self._giai = json.JSONDecoder()

    def them(self, chu: str) -> Iterator[tuple[int, str, Any]]:
        """(số hiệu, tên, nội dung). Nội dung: phần tử thứ hai; nhiều phần tử thì cả danh sách."""
        self._dem += chu
        while (dau := self._dem.find("[")) >= 0:
            try:
                goi, het = self._giai.raw_decode(self._dem, dau)
            except ValueError:
                if len(self._dem) > TIN_TOI_DA:
                    self._dem = ""
                return
            self._dem = self._dem[het:]
            for muc in goi:
                if not (isinstance(muc, list) and len(muc) == 2 and isinstance(muc[0], int) and isinstance(muc[1], list) and muc[1]):
                    continue
                ten, *nd = muc[1]
                yield muc[0], str(ten), nd[0] if len(nd) == 1 else nd
        self._dem = ""                      # chỉ còn dòng độ dài


def doc_than(than: str) -> dict[str, list[str]]:
    return parse_qs(than, max_num_fields=50)
