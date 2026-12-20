"""Hàng đợi có trần cho luồng tiếng: đầy thì bỏ khúc CŨ NHẤT, luôn giữ tiếng mới nhất và dấu kết thúc.

Quy tắc tài nguyên của kho (docs/PHAT-TRIEN.md, «Quy tắc tài nguyên»): hàng đợi KHÔNG BAO GIỜ không có trần. Tiếng PCM
16 kHz mono là khoảng 32 KB mỗi giây; nếu kênh phát về loa tắc mà bên đẩy vẫn đẩy thì hàng đợi không trần sẽ phình
vài chục MB mỗi phút và làm Home Assistant đầy RAM."""

from __future__ import annotations

import asyncio
import time
from typing import Any


def day_bo_cu_nhat(hang: "asyncio.Queue[Any]", muc: Any) -> bool:
    """Đẩy ``muc`` vào ``hang``; đầy thì bỏ phần tử cũ nhất trước. Trả True nếu phải bỏ khúc cũ."""
    da_bo = False
    while hang.full():
        try:
            hang.get_nowait()
        except asyncio.QueueEmpty:      # bên đọc vừa lấy hết: còn chỗ
            break
        da_bo = True
    hang.put_nowait(muc)
    return da_bo


class HangDoiPhatMs:
    """Hàng đợi phát giới hạn theo thời lượng (ms) và số khúc tối đa; đầy thì bỏ khúc cũ nhất."""

    def __init__(self, max_ms: float = 120.0, byte_moi_giay: int = 32000, max_khuc: int = 64) -> None:
        self.max_ms = float(max_ms)
        self._bps = max(2, int(byte_moi_giay))
        self.max_bytes = max(2, int(self.max_ms * self._bps / 1000.0) // 2 * 2)
        self._q: asyncio.Queue[tuple[bytes, float] | None] = asyncio.Queue(maxsize=max(2, int(max_khuc)))
        self._bytes = 0
        self.da_bo_khuc = 0
        self.da_bo_byte = 0
        self._da_dong = False

    @property
    def do_sau_byte(self) -> int:
        return self._bytes

    @property
    def do_sau_ms(self) -> float:
        return self._bytes * 1000.0 / self._bps

    def qsize(self) -> int:
        return self._q.qsize()

    def empty(self) -> bool:
        return self._q.empty()

    def day(self, khuc: bytes, t_vao: float | None = None) -> tuple[bool, float]:
        if not khuc or self._da_dong:
            return (False, self.do_sau_ms)
        n = len(khuc)
        da_bo = False
        while (self._bytes + n > self.max_bytes or self._q.full()) and not self._q.empty():
            try:
                cu_muc = self._q.get_nowait()
            except asyncio.QueueEmpty:
                break
            if cu_muc is not None:
                cu_len = len(cu_muc[0])
                self._bytes = max(0, self._bytes - cu_len)
                self.da_bo_khuc += 1
                self.da_bo_byte += cu_len
                da_bo = True
        self._q.put_nowait((khuc, time.monotonic() if t_vao is None else t_vao))
        self._bytes += n
        return (da_bo, self.do_sau_ms)

    def day_ket_thuc(self) -> None:
        if self._da_dong:
            return
        self._da_dong = True
        if self._q.full():
            try:
                cu_muc = self._q.get_nowait()
            except asyncio.QueueEmpty:
                cu_muc = None
            if cu_muc is not None:
                cu_len = len(cu_muc[0])
                self._bytes = max(0, self._bytes - cu_len)
                self.da_bo_khuc += 1
                self.da_bo_byte += cu_len
        self._q.put_nowait(None)

    def put_nowait(self, muc: bytes | tuple[bytes, float] | None) -> None:
        if muc is None:
            self.day_ket_thuc()
        elif isinstance(muc, tuple):
            self.day(muc[0], muc[1])
        else:
            self.day(muc)

    async def lay(self) -> tuple[bytes, float] | None:
        muc = await self._q.get()
        if muc is None:
            return None
        self._bytes = max(0, self._bytes - len(muc[0]))
        return muc
