"""Hàng đợi do app YouTube gửi (``setPlaylist`` / ``updatePlaylist``). Không mạng, không Home Assistant.

Bài kế / bài trước lấy từ chính danh sách app gửi: YouTube không còn trả hai bài đó cho loa (12/2026)."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .giao_thuc import MA_VIDEO


@dataclass(slots=True, frozen=True)
class Bai:
    video: str
    chi_so: int | None = None       # None: bài tự phát, không nằm trong danh sách của app
    params: str = ""
    ctt: str = ""


class HangDoi:
    def __init__(self) -> None:
        self.list_id = ""
        self.videos: list[str] = []
        self.hien_tai: Bai | None = None
        self.tu_phat: str | None = None                     # bài YouTube gợi ý khi hết danh sách
        self.da_nghe: deque[str] = deque(maxlen=20)         # để «tự động phát» không quẩn giữa hai bài

    def dat(self, nd: Mapping[str, Any], *, thay_bai: bool) -> None:
        """``thay_bai``: ``setPlaylist`` (chỉ định bài phát); ngược lại chỉ sửa danh sách và giữ bài đang phát nếu nó còn."""
        self.videos = [v for v in str(nd.get("videoIds") or "").split(",") if MA_VIDEO.fullmatch(v)]
        self.list_id = str(nd.get("listId") or "")
        self.tu_phat = None
        cu = self.hien_tai
        if thay_bai:
            video = str(nd.get("videoId") or "")
            if not MA_VIDEO.fullmatch(video):
                self.hien_tai = None
                return
            self.videos = self.videos or [video]
            self.hien_tai = Bai(video, self._chi_so(video, nd.get("currentIndex")), str(nd.get("params") or ""), str(nd.get("ctt") or ""))
        elif cu is not None and cu.video in self.videos:
            self.hien_tai = Bai(cu.video, self._chi_so(cu.video, cu.chi_so), str(nd.get("params") or ""), cu.ctt)
        elif cu is not None and (cu.chi_so is not None or not self.videos):
            self.hien_tai = None                            # bài đang phát đã bị xoá khỏi danh sách

    def _chi_so(self, video: str, goi_y: Any) -> int | None:
        """Một bài có thể có hai lần trong danh sách: tin chỉ số app gửi nếu khớp."""
        try:
            i = int(goi_y)
            if 0 <= i < len(self.videos) and self.videos[i] == video:
                return i
        except (TypeError, ValueError):
            pass
        return self.videos.index(video) if video in self.videos else None

    def ben_canh(self, buoc: int) -> Bai | None:
        """Bài kế (1) / bài trước (-1), không đổi bài hiện tại."""
        if self.hien_tai is None:
            return None
        i = self.hien_tai.chi_so
        if i is None:                                       # đang ở bài tự phát, sau cuối danh sách
            i = len(self.videos)
        if 0 <= i + buoc < len(self.videos):
            return Bai(self.videos[i + buoc], i + buoc, self.hien_tai.params, self.hien_tai.ctt)
        return Bai(self.tu_phat) if buoc > 0 and self.tu_phat else None

    @property
    def o_cuoi(self) -> bool:
        return self.hien_tai is not None and (self.hien_tai.chi_so is None or self.hien_tai.chi_so >= len(self.videos) - 1)

    def chuyen(self, bai: Bai) -> None:
        self.hien_tai, self.tu_phat = bai, None

    def xoa(self) -> None:
        self.list_id, self.videos, self.hien_tai, self.tu_phat = "", [], None, None
        self.da_nghe.clear()
