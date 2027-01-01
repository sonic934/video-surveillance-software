"""Высокоуровневый клиент ONVIF: устройство, медиа, снимок, PTZ."""

from __future__ import annotations

import logging
from urllib.parse import quote, urlparse, urlunparse
from xml.sax.saxutils import escape

import requests
from requests.auth import HTTPBasicAuth, HTTPDigestAuth

from nvr.models import Camera, DeviceInfo, MediaProfile, PtzPreset
from nvr.onvif.parse import (
    choose_main_sub,
    parse_capabilities,
    parse_device_information,
    parse_presets,
    parse_profiles,
    parse_ptz_nodes,
    parse_snapshot_uri,
    parse_stream_uri,
)
from nvr.onvif.soap import OnvifError, SoapClient

log = logging.getLogger(__name__)

DEVICE_INFO_BODY = "<tds:GetDeviceInformation/>"
CAPABILITIES_BODY = "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>"
PROFILES_BODY = "<trt:GetProfiles/>"
PROFILES2_BODY = "<tr2:GetProfiles><tr2:Type>All</tr2:Type></tr2:GetProfiles>"
PTZ_NODES_BODY = "<tptz:GetNodes/>"


def _format_host(host: str) -> str:
    host = host or ""
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def align_url_host(url: str, host: str, port: int | None = None, *, rewrite_port: bool = False) -> str:
    """Подменяет адрес в URL камеры на тот, по которому клиент реально достучался.

    Многие камеры в XAddr и RTSP URI пишут свой LAN-адрес. Если подключаться
    по другому IP или проброшенному порту, без подмены следующие запросы уходят в никуда.
    """
    if not url or not host:
        return url
    parsed = urlparse(url)
    if not parsed.scheme:
        return url
    advertised = parsed.hostname or ""
    if advertised.lower() == host.lower() and not rewrite_port:
        return url
    target_host = host if advertised.lower() != host.lower() else advertised
    target_port = parsed.port
    if rewrite_port and port and advertised.lower() != host.lower():
        target_port = int(port)
    userinfo = ""
    if parsed.username:
        userinfo = quote(parsed.username, safe="")
        if parsed.password is not None:
            userinfo += ":" + quote(parsed.password, safe="")
        userinfo += "@"
    netloc = _format_host(target_host)
    if target_port:
        netloc = f"{netloc}:{target_port}"
    return urlunparse((parsed.scheme, f"{userinfo}{netloc}", parsed.path, parsed.params, parsed.query, parsed.fragment))


def inject_rtsp_credentials(uri: str, username: str, password: str) -> str:
    if not uri or not username:
        return uri
    parsed = urlparse(uri)
    if parsed.username:
        return uri
    host = _format_host(parsed.hostname or "")
    if parsed.port:
        host = f"{host}:{parsed.port}"
    user = quote(username, safe="")
    pwd = quote(password or "", safe="")
    netloc = f"{user}:{pwd}@{host}"
    return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))


def device_service_url(host: str, port: int, path: str = "/onvif/device_service") -> str:
    path = path or "/onvif/device_service"
    if not path.startswith("/"):
        path = "/" + path
    scheme = "https" if int(port) == 443 else "http"
    return f"{scheme}://{_format_host(host)}:{int(port)}{path}"


class OnvifClient:
    def __init__(
        self,
        host: str,
        port: int = 80,
        username: str = "",
        password: str = "",
        onvif_path: str = "/onvif/device_service",
        timeout: float | tuple[float, float] = 8.0,
        soap: SoapClient | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.onvif_path = onvif_path or "/onvif/device_service"
        self.timeout = timeout
        self.soap = soap or SoapClient(username, password, timeout=timeout)
        self.device_url = device_service_url(host, port, self.onvif_path)
        self.media_url = ""
        self.ptz_url = ""
        self.profiles: list[MediaProfile] = []
        self.device_info = DeviceInfo()

    def connect(self) -> DeviceInfo:
        self.device_info = self.get_device_information()
        caps = self.get_capabilities()
        self.media_url = caps.get("media") or caps.get("media2") or self.device_url.replace(
            "/device_service", "/media_service"
        )
        self.ptz_url = caps.get("ptz") or ""
        if self.media_url:
            self.media_url = align_url_host(self.media_url, self.host, self.port, rewrite_port=True)
        if self.ptz_url:
            self.ptz_url = align_url_host(self.ptz_url, self.host, self.port, rewrite_port=True)
        self.profiles = self.get_profiles()
        for profile in self.profiles:
            try:
                profile.stream_uri = self.get_stream_uri(profile.token)
            except OnvifError:
                log.warning("Не удалось получить RTSP URI профиля %s", profile.token)
            try:
                profile.snapshot_uri = self.get_snapshot_uri(profile.token)
            except OnvifError:
                log.debug("Снимок недоступен для профиля %s", profile.token)
        return self.device_info

    def get_device_information(self) -> DeviceInfo:
        root = self.soap.call(
            self.device_url,
            "http://www.onvif.org/ver10/device/wsdl/GetDeviceInformation",
            DEVICE_INFO_BODY,
        )
        xml = _tostring(root)
        return parse_device_information(xml)

    def get_capabilities(self) -> dict[str, str]:
        root = self.soap.call(
            self.device_url,
            "http://www.onvif.org/ver10/device/wsdl/GetCapabilities",
            CAPABILITIES_BODY,
        )
        caps = parse_capabilities(_tostring(root))
        aligned: dict[str, str] = {}
        for key, url in caps.items():
            aligned[key] = align_url_host(url, self.host, self.port, rewrite_port=True) if url else ""
        return aligned

    def get_profiles(self) -> list[MediaProfile]:
        if not self.media_url:
            caps = self.get_capabilities()
            self.media_url = caps.get("media") or caps.get("media2") or self.device_url
        try:
            root = self.soap.call(
                self.media_url,
                "http://www.onvif.org/ver10/media/wsdl/GetProfiles",
                PROFILES_BODY,
            )
            profiles = parse_profiles(_tostring(root))
            if profiles:
                return profiles
        except OnvifError:
            profiles = []
        media2 = self.media_url
        try:
            caps = self.get_capabilities()
            media2 = caps.get("media2") or media2
        except OnvifError:
            pass
        root = self.soap.call(
            media2,
            "http://www.onvif.org/ver20/media/wsdl/GetProfiles",
            PROFILES2_BODY,
        )
        return parse_profiles(_tostring(root))

    def get_audio_sources(self) -> list[str]:
        try:
            root = self.soap.call(
                self.media_url or self.device_url,
                "http://www.onvif.org/ver10/media/wsdl/GetAudioSources",
                "<trt:GetAudioSources/>",
            )
        except OnvifError as exc:
            log.info("ONVIF GetAudioSources: %s", exc)
            return []
        from nvr.onvif.parse import iter_by_name, attr_or_child

        tokens = []
        for element in iter_by_name(root, "AudioSources"):
            token = attr_or_child(element, "token")
            if token:
                tokens.append(token)
        log.info("ONVIF источники звука: %s", ", ".join(tokens) or "нет")
        return tokens

    def get_audio_encoder_configurations(self) -> list[tuple[str, str]]:
        try:
            root = self.soap.call(
                self.media_url or self.device_url,
                "http://www.onvif.org/ver10/media/wsdl/GetAudioEncoderConfigurations",
                "<trt:GetAudioEncoderConfigurations/>",
            )
        except OnvifError as exc:
            log.info("ONVIF GetAudioEncoderConfigurations: %s", exc)
            return []
        from nvr.onvif.parse import find_text, iter_by_name, attr_or_child

        found = []
        for element in iter_by_name(root, "Configurations"):
            token = attr_or_child(element, "token")
            encoding = find_text(element, "Encoding")
            if token:
                found.append((token, encoding))
        log.info("ONVIF кодировщики звука: %s", ", ".join(f"{token}:{encoding or '?'}" for token, encoding in found) or "нет")
        return found

    def compatible_audio_tokens(self, profile_token: str) -> tuple[list[str], list[str]]:
        encoders: list[str] = []
        sources: list[str] = []
        try:
            root = self.soap.call(
                self.media_url or self.device_url,
                "http://www.onvif.org/ver10/media/wsdl/GetCompatibleAudioEncoderConfigurations",
                f"<trt:GetCompatibleAudioEncoderConfigurations><trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken></trt:GetCompatibleAudioEncoderConfigurations>",
            )
            from nvr.onvif.parse import iter_by_name, attr_or_child

            encoders = [attr_or_child(element, "token") for element in iter_by_name(root, "Configurations")]
            encoders = [token for token in encoders if token]
        except OnvifError as exc:
            log.info("ONVIF совместимые кодировщики звука для %s: %s", profile_token, exc)
        try:
            root = self.soap.call(
                self.media_url or self.device_url,
                "http://www.onvif.org/ver10/media/wsdl/GetCompatibleAudioSourceConfigurations",
                f"<trt:GetCompatibleAudioSourceConfigurations><trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken></trt:GetCompatibleAudioSourceConfigurations>",
            )
            from nvr.onvif.parse import iter_by_name, attr_or_child

            sources = [attr_or_child(element, "token") for element in iter_by_name(root, "Configurations")]
            sources = [token for token in sources if token]
        except OnvifError as exc:
            log.info("ONVIF совместимые источники звука для %s: %s", profile_token, exc)
        return encoders, sources

    def add_audio_to_profile(self, profile_token: str, encoder_token: str = "", source_token: str = "") -> None:
        if source_token:
            self.soap.call(
                self.media_url or self.device_url,
                "http://www.onvif.org/ver10/media/wsdl/AddAudioSourceConfiguration",
                "<trt:AddAudioSourceConfiguration>"
                f"<trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken>"
                f"<trt:ConfigurationToken>{escape(source_token)}</trt:ConfigurationToken>"
                "</trt:AddAudioSourceConfiguration>",
            )
        if encoder_token:
            self.soap.call(
                self.media_url or self.device_url,
                "http://www.onvif.org/ver10/media/wsdl/AddAudioEncoderConfiguration",
                "<trt:AddAudioEncoderConfiguration>"
                f"<trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken>"
                f"<trt:ConfigurationToken>{escape(encoder_token)}</trt:ConfigurationToken>"
                "</trt:AddAudioEncoderConfiguration>",
            )
        log.info("ONVIF: в профиль %s добавлен звук encoder=%s source=%s", profile_token, encoder_token or "-", source_token or "-")

    def get_stream_uri(self, profile_token: str) -> str:
        body = f"""
        <trt:GetStreamUri>
          <trt:StreamSetup>
            <tt:Stream>RTP-Unicast</tt:Stream>
            <tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>
          </trt:StreamSetup>
          <trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken>
        </trt:GetStreamUri>
        """
        try:
            root = self.soap.call(
                self.media_url,
                "http://www.onvif.org/ver10/media/wsdl/GetStreamUri",
                body,
            )
            uri = parse_stream_uri(_tostring(root))
            if uri:
                return align_url_host(uri, self.host)
        except OnvifError:
            pass
        return self._media2_stream_uri(profile_token)

    def get_snapshot_uri(self, profile_token: str) -> str:
        body = f"""
        <trt:GetSnapshotUri>
          <trt:ProfileToken>{escape(profile_token)}</trt:ProfileToken>
        </trt:GetSnapshotUri>
        """
        try:
            root = self.soap.call(
                self.media_url,
                "http://www.onvif.org/ver10/media/wsdl/GetSnapshotUri",
                body,
            )
            uri = parse_snapshot_uri(_tostring(root))
            if uri:
                return align_url_host(uri, self.host, self.port, rewrite_port=True)
        except OnvifError:
            pass
        return self._media2_snapshot_uri(profile_token)

    def _media2_stream_uri(self, profile_token: str) -> str:
        body = f"""
        <tr2:GetStreamUri>
          <tr2:Protocol>RTSP</tr2:Protocol>
          <tr2:ProfileToken>{escape(profile_token)}</tr2:ProfileToken>
        </tr2:GetStreamUri>
        """
        root = self.soap.call(
            self.media_url,
            "http://www.onvif.org/ver20/media/wsdl/GetStreamUri",
            body,
        )
        return align_url_host(parse_stream_uri(_tostring(root)), self.host)

    def _media2_snapshot_uri(self, profile_token: str) -> str:
        body = f"<tr2:GetSnapshotUri><tr2:ProfileToken>{escape(profile_token)}</tr2:ProfileToken></tr2:GetSnapshotUri>"
        root = self.soap.call(
            self.media_url,
            "http://www.onvif.org/ver20/media/wsdl/GetSnapshotUri",
            body,
        )
        return align_url_host(parse_snapshot_uri(_tostring(root)), self.host, self.port, rewrite_port=True)

    def ptz_available(self) -> bool:
        if not self.ptz_url:
            try:
                caps = self.get_capabilities()
                self.ptz_url = caps.get("ptz") or ""
            except OnvifError:
                return False
        if not self.ptz_url:
            return False
        try:
            root = self.soap.call(
                self.ptz_url,
                "http://www.onvif.org/ver20/ptz/wsdl/GetNodes",
                PTZ_NODES_BODY,
            )
            return parse_ptz_nodes(_tostring(root))
        except OnvifError:
            return bool(self.ptz_url)

    def _profile_token(self) -> str:
        if self.profiles:
            main, _sub = choose_main_sub(self.profiles)
            if main:
                return main.token
        profiles = self.get_profiles()
        self.profiles = profiles
        main, _sub = choose_main_sub(profiles)
        if not main:
            raise OnvifError("У камеры нет медиапрофилей")
        return main.token

    def continuous_move(self, pan: float = 0.0, tilt: float = 0.0, zoom: float = 0.0, timeout: str = "PT1S") -> None:
        token = self._profile_token()
        body = f"""
        <tptz:ContinuousMove>
          <tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>
          <tptz:Velocity>
            <tt:PanTilt x="{pan:.3f}" y="{tilt:.3f}"/>
            <tt:Zoom x="{zoom:.3f}"/>
          </tptz:Velocity>
          <tptz:Timeout>{escape(timeout)}</tptz:Timeout>
        </tptz:ContinuousMove>
        """
        self.soap.call(
            self.ptz_url,
            "http://www.onvif.org/ver20/ptz/wsdl/ContinuousMove",
            body,
        )

    def stop(self, pan_tilt: bool = True, zoom: bool = True) -> None:
        token = self._profile_token()
        body = f"""
        <tptz:Stop>
          <tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>
          <tptz:PanTilt>{"true" if pan_tilt else "false"}</tptz:PanTilt>
          <tptz:Zoom>{"true" if zoom else "false"}</tptz:Zoom>
        </tptz:Stop>
        """
        self.soap.call(
            self.ptz_url,
            "http://www.onvif.org/ver20/ptz/wsdl/Stop",
            body,
        )

    def get_presets(self) -> list[PtzPreset]:
        token = self._profile_token()
        body = f"<tptz:GetPresets><tptz:ProfileToken>{escape(token)}</tptz:ProfileToken></tptz:GetPresets>"
        root = self.soap.call(
            self.ptz_url,
            "http://www.onvif.org/ver20/ptz/wsdl/GetPresets",
            body,
        )
        return parse_presets(_tostring(root))

    def goto_preset(self, preset_token: str) -> None:
        token = self._profile_token()
        body = f"""
        <tptz:GotoPreset>
          <tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>
          <tptz:PresetToken>{escape(preset_token)}</tptz:PresetToken>
        </tptz:GotoPreset>
        """
        self.soap.call(
            self.ptz_url,
            "http://www.onvif.org/ver20/ptz/wsdl/GotoPreset",
            body,
        )

    def set_preset(self, name: str, preset_token: str = "") -> str:
        token = self._profile_token()
        preset_xml = f"<tptz:PresetToken>{escape(preset_token)}</tptz:PresetToken>" if preset_token else ""
        body = f"""
        <tptz:SetPreset>
          <tptz:ProfileToken>{escape(token)}</tptz:ProfileToken>
          <tptz:PresetName>{escape(name)}</tptz:PresetName>
          {preset_xml}
        </tptz:SetPreset>
        """
        root = self.soap.call(
            self.ptz_url,
            "http://www.onvif.org/ver20/ptz/wsdl/SetPreset",
            body,
        )
        from nvr.onvif.parse import find_text

        return find_text(root, "PresetToken")

    def fetch_snapshot(self, uri: str | None = None) -> bytes:
        url = uri or ""
        if not url:
            main, _sub = choose_main_sub(self.profiles)
            if main:
                url = main.snapshot_uri
        if not url:
            raise OnvifError("URI снимка недоступен")
        url = align_url_host(url, self.host, self.port, rewrite_port=True)
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise OnvifError("Некорректный адрес снимка")
        camera_host = (self.host or "").lower().strip("[]")
        if (parsed.hostname or "").lower() != camera_host:
            raise OnvifError("Адрес снимка не принадлежит этой камере")
        auth_handlers = [None]
        if self.username:
            auth_handlers = [
                HTTPDigestAuth(self.username, self.password),
                HTTPBasicAuth(self.username, self.password),
            ]
        last_error: Exception | None = None
        for auth in auth_handlers:
            try:
                response = requests.get(url, auth=auth, timeout=self.timeout)
                if response.status_code == 401:
                    continue
                response.raise_for_status()
                final_host = (urlparse(response.url).hostname or "").lower()
                if final_host != camera_host:
                    raise OnvifError("Адрес снимка не принадлежит этой камере")
                if response.content:
                    return response.content
            except requests.RequestException as exc:
                last_error = exc
        raise OnvifError(f"Не удалось получить снимок: {last_error}")

    def apply_to_camera(self, camera: Camera) -> Camera:
        info = self.device_info if self.device_info.model or self.device_info.manufacturer else self.connect()
        camera.manufacturer = info.manufacturer
        camera.model = info.model
        camera.firmware = info.firmware
        camera.serial = info.serial
        if not camera.name or camera.name == "Камера":
            camera.name = info.display_name() or camera.host
        main, sub = choose_main_sub(self.profiles)
        if main:
            camera.main_profile = main.token
            camera.main_rtsp = inject_rtsp_credentials(main.stream_uri, self.username, self.password)
            camera.snapshot_uri = main.snapshot_uri
        if sub:
            camera.sub_profile = sub.token
            camera.sub_rtsp = inject_rtsp_credentials(sub.stream_uri, self.username, self.password)
        camera.ptz_supported = self.ptz_available()
        return camera


def _tostring(root) -> bytes:
    from xml.etree import ElementTree as ET

    return ET.tostring(root, encoding="utf-8")
