"""BẢN VÁ giao thức Cast của YouTube. App YouTube cast lỗi sau một lần Google đổi máy chủ thì sửa ở tệp NÀY.

Mỗi bản vá là một lớp nhỏ, ghi đè đúng hàm liên quan của ``GiaoThucGoc``, kèm: triệu chứng, ngày thấy, cách kiểm còn cần không.
Thêm bản vá: viết lớp ``Va…`` rồi thêm vào danh sách cha của ``GiaoThuc`` (đứng trước thì được gọi trước).
Bỏ bản vá: xoá khỏi danh sách đó. Các tệp khác chỉ dùng ``GiaoThuc``, không biết có bản vá nào.

Kiểm nhanh với máy chủ YouTube thật, không cần điện thoại hay loa: ``python tools/thu_cast_youtube.py``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from .giao_thuc import APP_MUSIC, MA_VIDEO, GiaoThucGoc, KetNoi, ManHinh, YeuCau


class VaBiMatManHinh(GiaoThucGoc):
    """Mã màn hình phải kèm «bí mật».

    Triệu chứng (12/2026): YouTube Music nối được nhưng đứng ở 0:00, không có nút điều khiển, vì YouTube bỏ qua mọi trạng thái loa gửi.
    Cách vá: xin mã kèm bí mật như app trên TV rồi gửi lại bí mật ở mọi yêu cầu. Mã cũ không có bí mật thì xin mã mới.
    """

    def yc_tao_man_hinh(self) -> YeuCau:
        yc = super().yc_tao_man_hinh()
        yc.params["enable_screen_id_secret_generation"] = "true"
        return yc

    def doc_man_hinh(self, chu: str, man_hinh: ManHinh) -> None:
        if not chu.lstrip().startswith("{"):
            super().doc_man_hinh(chu, man_hinh)              # YouTube quay lại kiểu cũ: chỉ có mã
            return
        d = json.loads(chu)
        man_hinh.ma, man_hinh.bi_mat = str(d["screenId"]), str(d.get("screenIdSecret") or "")

    def man_hinh_dung_duoc(self, man_hinh: ManHinh) -> bool:
        return super().man_hinh_dung_duoc(man_hinh) and bool(man_hinh.bi_mat)

    @staticmethod
    def _bi_mat(man_hinh: ManHinh) -> dict[str, str]:
        return {"screenIdSecret": man_hinh.bi_mat, "enforce_screen_id_secret_validation": "true"} if man_hinh.bi_mat else {}

    def yc_ghep(self, man_hinh: ManHinh, ten: str, ma_ghep: str) -> YeuCau:
        yc = super().yc_ghep(man_hinh, ten, ma_ghep)
        yc.data = {**(yc.data or {}), **self._bi_mat(man_hinh)}
        return yc

    def tham_so_chung(self, man_hinh: ManHinh, ten: str, app: str, kn: KetNoi) -> dict[str, Any]:
        return {**super().tham_so_chung(man_hinh, ten, app, kn), **self._bi_mat(man_hinh)}


class VaMusicKhaiNhamApp(GiaoThucGoc):
    """YouTube Music tự khai là app YouTube.

    Triệu chứng (YouTube Music 9.49, 12/2026): mở cast với ``theme=cl&topic=music`` nên vào nhầm màn hình của app YouTube; Music không theo
    kịp bài, còn app YouTube thành «điều khiển phụ» không đổi được bài. Cách vá: thấy ``topic=music`` thì coi là YouTube Music.
    """

    def doc_mo_app(self, than: Mapping[str, list[str]]) -> tuple[str, str]:
        if "music" in than.get("topic", []):
            than = {**than, "theme": [APP_MUSIC]}
        return super().doc_mo_app(than)


class VaBaiTuPhatDoiCho(GiaoThucGoc):
    """Bài «tự động phát» nằm ở chỗ khác trong câu trả lời.

    Đo 27/12/2026: ``autoplayVideoRenderer`` chứa ``autonavEndpointRenderer``, không còn ``mdxAutoplayVideoRenderer``, nên hết danh sách là im.
    Cách vá: tìm ``watchEndpoint`` đầu tiên trong từng mục, không theo tên lớp vỏ.
    """

    def doc_bai_ke(self, tra_loi: Any) -> str | None:
        if ma := super().doc_bai_ke(tra_loi):
            return ma
        o = self._di(tra_loi, "contents", "singleColumnWatchNextResults", "autoplay", "autoplay", "sets", 0)
        for muc in ("nextVideoRenderer", "autoplayVideoRenderer"):
            if ma := self._tim(self._di(o, muc)):
                return ma
        return None

    @classmethod
    def _tim(cls, o: Any) -> str | None:
        if isinstance(o, dict):
            ma = cls._di(o, "watchEndpoint", "videoId")
            if isinstance(ma, str) and MA_VIDEO.fullmatch(ma):
                return ma
        con = o.values() if isinstance(o, dict) else o if isinstance(o, list) else ()
        return next((ma for v in con if (ma := cls._tim(v))), None)


class GiaoThuc(VaBiMatManHinh, VaMusicKhaiNhamApp, VaBaiTuPhatDoiCho):
    """Giao thức đang dùng = phần gốc + các bản vá ở trên."""
