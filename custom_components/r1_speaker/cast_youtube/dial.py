"""Máy chủ DIAL: để app YouTube thấy loa trong nút Cast và «mở app YouTube» trên loa (chuẩn DIAL 1.7).

Dò tìm (SSDP), lọc mạng nhà và dọn cổng dùng chung lớp ``MayChu`` của loa DLNA ảo."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from functools import partial
from urllib.parse import urlsplit

from aiohttp import web
from async_upnp_client.const import DeviceInfo, ServiceInfo
from async_upnp_client.server import UpnpServerDevice, UpnpServerService, to_xml

from ..may_chu import MayChu, chi_mang_nha
from .giao_thuc import doc_than
from .phien import LoiCast

_LOGGER = logging.getLogger(__name__)
DUONG = "/apps/YouTube"
THAN_TOI_DA = 4096


def thiet_bi(ten: str, udn: str) -> type[UpnpServerDevice]:
    dich_vu = type("DialService", (UpnpServerService,), {
        "SERVICE_DEFINITION": ServiceInfo(
            service_id="urn:dial-multiscreen-org:serviceId:dial", service_type="urn:dial-multiscreen-org:service:dial:1",
            control_url="/dial/control", event_sub_url="/dial/event", scpd_url="/dial/scpd.xml", xml=ET.Element("server_service")),
        "STATE_VARIABLE_DEFINITIONS": {}})
    return type("DialDevice", (UpnpServerDevice,), {
        "DEVICE_DEFINITION": DeviceInfo(
            device_type="urn:dial-multiscreen-org:device:dial:1", friendly_name=ten, manufacturer="Phicomm", manufacturer_url=None,
            model_description="Loa R1 qua Home Assistant", model_name="R1", model_number="1", model_url=None, serial_number=None,
            udn=f"uuid:{udn}", upc=None, presentation_url=None, url="/dd.xml", icons=[], xml=ET.Element("server_device")),
        "EMBEDDED_DEVICES": [], "SERVICES": [dich_vu]})


class MayChuDial(MayChu):
    """``mo_app(thân đã tách)`` chạy khi app bấm Cast; ``dang_chay()`` cho biết đã có phiên chưa."""

    def dat_app(self, mo_app: Callable[[dict[str, list[str]]], Awaitable[None]], dang_chay: Callable[[], bool]) -> None:
        self._mo_app, self._dang_chay = mo_app, dang_chay

    def _dung_app(self) -> web.Application:
        app = web.Application(middlewares=[chi_mang_nha, _chan_trang_la], client_max_size=THAN_TOI_DA)
        app.router.add_get(self._device.device_url, self._mo_ta)
        app.router.add_get("/dial/scpd.xml", partial(to_xml, self._device.all_services[0]))
        app.router.add_get(DUONG, self._trang_thai)
        app.router.add_post(DUONG, self._mo)
        return app

    async def _mo_ta(self, request: web.Request) -> web.Response:
        tl = await to_xml(self._device, request)
        tl.headers["Application-URL"] = f"{self.base_uri}/apps"            # không có «/» cuối: chuẩn DIAL bảo app tự nối «/YouTube»
        return tl

    async def _trang_thai(self, request: web.Request) -> web.Response:
        chay = self._dang_chay()
        goc = ET.Element("service", {"xmlns": "urn:dial-multiscreen-org:schemas:dial", "dialVer": "1.7"})
        ET.SubElement(goc, "name").text = "YouTube"
        ET.SubElement(goc, "options", {"allowStop": "false"})
        ET.SubElement(goc, "state").text = "running" if chay else "stopped"
        if chay:
            ET.SubElement(goc, "link", {"rel": "run", "href": "run"})
        return web.Response(body=ET.tostring(goc, encoding="utf-8", xml_declaration=True), content_type="text/xml", charset="utf-8")

    async def _mo(self, request: web.Request) -> web.Response:
        try:
            await self._mo_app(doc_than(await request.text()))
        except ValueError as exc:
            _LOGGER.debug("Cast: lệnh mở app không hợp lệ (%s)", exc)
            return web.Response(status=400)
        except LoiCast as exc:
            _LOGGER.error("Cast YouTube: không mở được phiên cho loa: %s", exc)
            return web.Response(status=503)
        return web.Response(status=201, headers={"Location": f"{self.base_uri}{DUONG}/run"})


@web.middleware
async def _chan_trang_la(request: web.Request, handler) -> web.StreamResponse:
    """DIAL đòi kiểm ``Origin``: một trang web lạ mở trên máy trong nhà không được tự cast ra loa."""
    goc = urlsplit(request.headers.get("Origin", ""))
    may = goc.hostname or ""
    if goc.scheme in ("http", "https") and may != "youtube.com" and not may.endswith(".youtube.com"):
        return web.Response(status=403)
    return await handler(request)
