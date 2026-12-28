"""Renderer DLNA giả (UPnP MediaRenderer:1) chạy ở 127.0.0.1 — fixture của test, KHÔNG phải
giao thức dùng thật. Chỉ trả lời khi ``enabled()`` đúng (mô phỏng "DLNA của loa đang bật"),
và ghi lại mọi hành động SOAP nhận được để test đối chiếu."""

import re
from xml.sax.saxutils import escape

from aiohttp import web

UDN = "uuid:r1-fake-0001"
_NS = {"AVT": "urn:schemas-upnp-org:service:AVTransport:1",
       "RC": "urn:schemas-upnp-org:service:RenderingControl:1",
       "CM": "urn:schemas-upnp-org:service:ConnectionManager:1"}
_PATH = {"AVT": "avt", "RC": "rc", "CM": "cm"}
_SID = {"AVT": "AVTransport", "RC": "RenderingControl", "CM": "ConnectionManager"}

#: dịch vụ -> {hành động: ([đối số vào], {đối số ra: giá trị})}
_ACTIONS = {
    "AVT": {
        "SetAVTransportURI": (["InstanceID", "CurrentURI", "CurrentURIMetaData"], {}),
        "Play": (["InstanceID", "Speed"], {}),
        "Stop": (["InstanceID"], {}),
        "Pause": (["InstanceID"], {}),
        "Seek": (["InstanceID", "Unit", "Target"], {}),
        "GetTransportInfo": (["InstanceID"], {
            "CurrentTransportState": "STOPPED", "CurrentTransportStatus": "OK",
            "CurrentSpeed": "1"}),
        "GetMediaInfo": (["InstanceID"], {
            "NrTracks": "0", "MediaDuration": "00:00:00", "CurrentURI": "",
            "CurrentURIMetaData": "", "NextURI": "", "NextURIMetaData": "",
            "PlayMedium": "NONE", "RecordMedium": "NOT_IMPLEMENTED",
            "WriteStatus": "NOT_IMPLEMENTED"}),
        "GetPositionInfo": (["InstanceID"], {
            "Track": "0", "TrackDuration": "00:00:00", "TrackMetaData": "",
            "TrackURI": "", "RelTime": "00:00:00", "AbsTime": "00:00:00",
            "RelCount": "0", "AbsCount": "0"}),
    },
    "RC": {
        "GetVolume": (["InstanceID", "Channel"], {"CurrentVolume": "50"}),
        "SetVolume": (["InstanceID", "Channel", "DesiredVolume"], {}),
        "GetMute": (["InstanceID", "Channel"], {"CurrentMute": "0"}),
        "SetMute": (["InstanceID", "Channel", "DesiredMute"], {}),
    },
    "CM": {
        "GetProtocolInfo": ([], {"Source": "", "Sink": "http-get:*:audio/mpeg:*,"
                                                       "http-get:*:audio/x-wav:*"}),
    },
}
_STATE_VARS = {
    "AVT": {"TransportState": "string", "TransportStatus": "string",
            "PlaybackStorageMedium": "string", "PossiblePlaybackStorageMedia": "string",
            "CurrentPlayMode": "string", "TransportPlaySpeed": "string",
            "NumberOfTracks": "ui4", "CurrentMediaDuration": "string",
            "AVTransportURI": "string", "AVTransportURIMetaData": "string",
            "NextAVTransportURI": "string", "NextAVTransportURIMetaData": "string",
            "CurrentTrack": "ui4", "CurrentTrackDuration": "string",
            "CurrentTrackMetaData": "string", "CurrentTrackURI": "string",
            "RelativeTimePosition": "string", "AbsoluteTimePosition": "string", "A_ARG_TYPE_SeekMode": "string", "A_ARG_TYPE_SeekTarget": "string",
            "RelativeCounterPosition": "i4", "AbsoluteCounterPosition": "i4",
            "RecordStorageMedium": "string", "RecordMediumWriteStatus": "string",
            "A_ARG_TYPE_InstanceID": "ui4", "A_ARG_TYPE_Speed": "string"},
    "RC": {"Volume": "ui2", "Mute": "boolean", "A_ARG_TYPE_InstanceID": "ui4",
           "A_ARG_TYPE_Channel": "string"},
    "CM": {"SourceProtocolInfo": "string", "SinkProtocolInfo": "string"},
}
#: ánh xạ tên đối số -> biến trạng thái liên quan
_REL = {"AVT": {"InstanceID": "A_ARG_TYPE_InstanceID", "Speed": "A_ARG_TYPE_Speed",
                "CurrentURI": "AVTransportURI", "CurrentURIMetaData": "AVTransportURIMetaData",
                "CurrentTransportState": "TransportState",
                "CurrentTransportStatus": "TransportStatus", "CurrentSpeed": "TransportPlaySpeed",
                "NrTracks": "NumberOfTracks", "MediaDuration": "CurrentMediaDuration",
                "NextURI": "NextAVTransportURI", "NextURIMetaData": "NextAVTransportURIMetaData",
                "PlayMedium": "PlaybackStorageMedium", "RecordMedium": "RecordStorageMedium",
                "WriteStatus": "RecordMediumWriteStatus", "Track": "CurrentTrack",
                "TrackDuration": "CurrentTrackDuration", "TrackMetaData": "CurrentTrackMetaData",
                "TrackURI": "CurrentTrackURI", "RelTime": "RelativeTimePosition",
                "AbsTime": "AbsoluteTimePosition", "Unit": "A_ARG_TYPE_SeekMode", "Target": "A_ARG_TYPE_SeekTarget", "RelCount": "RelativeCounterPosition",
                "AbsCount": "AbsoluteCounterPosition"},
        "RC": {"InstanceID": "A_ARG_TYPE_InstanceID", "Channel": "A_ARG_TYPE_Channel",
               "CurrentVolume": "Volume", "DesiredVolume": "Volume",
               "CurrentMute": "Mute", "DesiredMute": "Mute"},
        "CM": {"Source": "SourceProtocolInfo", "Sink": "SinkProtocolInfo"}}


def _scpd(svc: str) -> str:
    actions = []
    for name, (ins, outs) in _ACTIONS[svc].items():
        args = "".join(f"<argument><name>{a}</name><direction>in</direction>"
                       f"<relatedStateVariable>{_REL[svc][a]}</relatedStateVariable></argument>"
                       for a in ins)
        args += "".join(f"<argument><name>{a}</name><direction>out</direction>"
                        f"<relatedStateVariable>{_REL[svc][a]}</relatedStateVariable></argument>"
                        for a in outs)
        actions.append(f"<action><name>{name}</name><argumentList>{args}</argumentList></action>")
    cho_phep = {"A_ARG_TYPE_SeekMode": ("REL_TIME", "TRACK_NR")}           # loa thật khai các kiểu tua hỗ trợ
    variables = "".join(
        f'<stateVariable sendEvents="{"no" if v.startswith("A_ARG") else "yes"}">'
        f"<name>{v}</name><dataType>{t}</dataType>"
        + (("<allowedValueList>" + "".join(f"<allowedValue>{x}</allowedValue>" for x in cho_phep[v]) + "</allowedValueList>")
           if v in cho_phep else "")
        + "</stateVariable>"
        for v, t in _STATE_VARS[svc].items())
    return ('<?xml version="1.0"?><scpd xmlns="urn:schemas-upnp-org:service-1-0">'
            "<specVersion><major>1</major><minor>0</minor></specVersion>"
            f"<actionList>{''.join(actions)}</actionList>"
            f"<serviceStateTable>{variables}</serviceStateTable></scpd>")


def _description(base: str) -> str:
    services = "".join(
        f"<service><serviceType>{_NS[s]}</serviceType>"
        f"<serviceId>urn:upnp-org:serviceId:{_SID[s]}</serviceId>"
        f"<SCPDURL>/{_PATH[s]}.xml</SCPDURL><controlURL>/{_PATH[s]}/ctrl</controlURL>"
        f"<eventSubURL>/{_PATH[s]}/evt</eventSubURL></service>" for s in _NS)
    return ('<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0">'
            "<specVersion><major>1</major><minor>0</minor></specVersion>"
            f"<URLBase>{base}</URLBase><device>"
            "<deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>"
            "<friendlyName>R1 giả</friendlyName><manufacturer>Fake</manufacturer>"
            f"<modelName>FakeDMR</modelName><UDN>{UDN}</UDN>"
            f"<serviceList>{services}</serviceList></device></root>")


class FakeDMR:
    def __init__(self, enabled):
        self.enabled = enabled
        #: (hành động, {đối số: giá trị}) theo thứ tự nhận
        self.actions: list[tuple[str, dict[str, str]]] = []
        #: trạng thái truyền tải giả: Play → PLAYING, Pause → PAUSED_PLAYBACK, Stop → STOPPED (test đặt tay để mô phỏng hết bài)
        self.transport_state = "STOPPED"
        self.transport_status = "OK"
        #: True: loa từ chối đích tua có phần thập phân (SOAP lỗi 711), chỉ nhận nguyên giây
        self.tu_choi_thap_phan = False
        #: tên hành động mà loa từ chối bằng lỗi SOAP 501 (mô phỏng loa hỏng thật sự); hành động vẫn được ghi vào ``actions``
        self.tu_choi: set[str] = set()
        #: True: nhận ``Play`` nhưng KHÔNG đổi trạng thái (loa chậm nạp luồng: idle mà không báo lỗi)
        self.play_cham = False
        #: giây đang phát mà loa khai (None = luôn 5 giây); có giá trị thì bài mới về 0 và Seek đổi được nó
        self.vi_tri: float | None = None
        self.uri = ""
        #: giá trị đầu ``Connection`` của mọi yêu cầu HTTP nhận được (kiểm HA không để kết nối rảnh ở renderer)
        self.connection: list[str] = []
        self.port = 0
        self._runner = None

    @property
    def location(self) -> str:
        return f"http://127.0.0.1:{self.port}/desc.xml"

    def called(self, action: str) -> list[dict[str, str]]:
        return [a for n, a in self.actions if n == action]

    async def _guard(self, handler, request):
        self.connection.append(request.headers.get("Connection", ""))
        if not self.enabled():
            raise web.HTTPServiceUnavailable()
        return await handler(request)

    async def _desc(self, request):
        return web.Response(text=_description(f"http://127.0.0.1:{self.port}/"),
                            content_type="text/xml")

    def _scpd_handler(self, svc):
        async def handler(request):
            return web.Response(text=_scpd(svc), content_type="text/xml")
        return handler

    def _ctrl_handler(self, svc):
        async def handler(request):
            action = request.headers["SOAPAction"].strip('"').split("#")[-1]
            body = await request.text()
            args = {m.group(1): m.group(2) for m in re.finditer(
                r"<(\w+)>([^<]*)</\1>", body) if m.group(1) not in ("Body", "Envelope")}
            from html import unescape
            self.actions.append((action, {k: unescape(v) for k, v in args.items()}))
            if action == "Seek" and self.tu_choi_thap_phan and "." in args.get("Target", ""):
                return web.Response(status=500, content_type="text/xml", text=(
                    '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>'
                    "<faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>"
                    '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>711</errorCode>'
                    "<errorDescription>Illegal seek target</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"))
            if action in self.tu_choi:
                return web.Response(status=500, content_type="text/xml", text=(
                    '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>'
                    "<faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>"
                    '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>501</errorCode>'
                    "<errorDescription>Action Failed</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"))
            if action == "SetAVTransportURI":
                self.uri = unescape(args.get("CurrentURI", ""))
                if self.vi_tri is not None:
                    self.vi_tri = 0.0
            elif action == "Seek" and self.vi_tri is not None:
                h, m, s = args["Target"].split(":")
                self.vi_tri = int(h) * 3600 + int(m) * 60 + float(s)
            elif action == "Play":
                if not self.play_cham:
                    self.transport_state = "PLAYING"
            elif action == "Pause":
                self.transport_state = "PAUSED_PLAYBACK"
            elif action == "Stop":
                self.transport_state = "STOPPED"
            salida = dict(_ACTIONS[svc][action][1])
            if action == "GetTransportInfo":
                salida.update(CurrentTransportState=self.transport_state, CurrentTransportStatus=self.transport_status)
            elif action == "GetPositionInfo":
                if self.transport_state in ("PLAYING", "PAUSED_PLAYBACK"):
                    salida.update(TrackDuration="00:03:00", RelTime=f"00:{int(5 if self.vi_tri is None else self.vi_tri) // 60:02d}:{int(5 if self.vi_tri is None else self.vi_tri) % 60:02d}", TrackURI=self.uri)
            outs = "".join(f"<{k}>{escape(v)}</{k}>" for k, v in salida.items())
            xml = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/'
                   'envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                   f'<s:Body><u:{action}Response xmlns:u="{_NS[svc]}">{outs}'
                   f"</u:{action}Response></s:Body></s:Envelope>")
            return web.Response(text=xml, content_type="text/xml")
        return handler

    async def start(self):
        @web.middleware
        async def mw(request, handler):
            return await self._guard(handler, request)

        app = web.Application(middlewares=[mw])
        app.router.add_get("/desc.xml", self._desc)
        for s in _NS:
            app.router.add_get(f"/{_PATH[s]}.xml", self._scpd_handler(s))
            app.router.add_post(f"/{_PATH[s]}/ctrl", self._ctrl_handler(s))
            # Không đăng ký SUBSCRIBE: aiohttp trả 405, dlna_dmr coi là "loa từ chối
            # đăng ký sự kiện" và chuyển sang hỏi định kỳ — đúng đường chấp nhận được.
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def stop(self):
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
