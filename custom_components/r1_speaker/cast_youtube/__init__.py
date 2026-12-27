"""Nhận Cast từ app YouTube / YouTube Music, chạy ngay trong Home Assistant (thay cho tube2upnp).

* ``giao_thuc.py`` — giao thức «lounge» của YouTube: địa chỉ, tham số, đọc / dựng tin. Hàm thuần, không mạng.
* ``ban_va.py``    — BẢN VÁ: mọi chỗ YouTube đổi khác giao thức gốc. App YouTube cast lỗi thì xem và sửa ở ĐÂY trước.
* ``phien.py``     — một phiên lounge: nối, nghe, gửi, nối lại.
* ``dial.py``      — để app thấy loa trong nút Cast (SSDP + DIAL).
* ``hang_doi.py``  — hàng đợi do app gửi.
* ``bo_nhan.py``   — ghép tất cả với ``R1Player``.

Luồng nhạc lấy từ action ``tritue_youtube_player.get_stream``; tích hợp này không chạy yt-dlp.
"""

from .bo_nhan import CastYouTube

__all__ = ["CastYouTube"]
