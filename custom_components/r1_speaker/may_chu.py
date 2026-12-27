"""Máy chủ HTTP + SSDP dùng chung cho loa DLNA ảo (``loa_ao.py``) và máy nhận Cast (``cast_youtube``)."""

from __future__ import annotations

import ipaddress
from typing import Any

from aiohttp import web
from async_upnp_client.server import UpnpServer


@web.middleware
async def chi_mang_nha(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        dia_chi = ipaddress.ip_address(request.remote or "")
    except ValueError:
        dia_chi = None
    if dia_chi is None or not (dia_chi.is_private or dia_chi.is_loopback):
        return web.Response(status=403)
    return await handler(request)


class MayChu(UpnpServer):
    """``UpnpServer`` với bộ lọc mạng nhà và dọn hết khi tắt (bản gốc để sót ``AppRunner`` và một ổ cắm SSDP)."""

    _runner: web.AppRunner | None = None

    def _dung_app(self) -> web.Application:
        raise NotImplementedError

    async def _async_start_http_server(self) -> None:
        self._runner = web.AppRunner(self._dung_app(), access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.source[0], self.http_port, reuse_address=True)
        await self._site.start()

    async def async_stop(self) -> None:
        tra_loi = self._search_responder
        if tra_loi is not None and tra_loi._transport is not None:
            await self._async_stop_ssdp()
            if tra_loi._response_transport is not None:
                tra_loi._response_transport.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
