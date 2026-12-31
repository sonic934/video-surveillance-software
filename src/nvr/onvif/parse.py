"""Разбор XML-ответов ONVIF и WS-Discovery без привязки к пространствам имён."""

from __future__ import annotations

import re
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from nvr.models import DeviceInfo, DiscoveredDevice, MediaProfile, PtzPreset


def local_name(tag: str) -> str:
    if not tag:
        return ""
    if tag[0] == "{":
        return tag.rsplit("}", 1)[-1]
    if ":" in tag:
        return tag.split(":", 1)[-1]
    return tag


def parse_xml(payload: str | bytes) -> ET.Element:
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    payload = payload.strip()
    return ET.fromstring(payload)


def iter_by_name(root: ET.Element, name: str):
    target = name.lower()
    for element in root.iter():
        if local_name(element.tag).lower() == target:
            yield element


def find_first(root: ET.Element, name: str) -> ET.Element | None:
    for element in iter_by_name(root, name):
        return element
    return None


def find_text(root: ET.Element, name: str, default: str = "") -> str:
    element = find_first(root, name)
    if element is None or element.text is None:
        return default
    return element.text.strip()


def find_all_text(root: ET.Element, name: str) -> list[str]:
    values: list[str] = []
    for element in iter_by_name(root, name):
        if element.text and element.text.strip():
            values.append(element.text.strip())
    return values


def attr_or_child(element: ET.Element, attr: str, child: str | None = None) -> str:
    if attr in element.attrib and element.attrib[attr]:
        return element.attrib[attr]
    # Некоторые камеры пишут token как атрибут с пространством имён.
    for key, value in element.attrib.items():
        if local_name(key).lower() == attr.lower() and value:
            return value
    if child:
        return find_text(element, child)
    return ""


def parse_device_information(xml: str | bytes) -> DeviceInfo:
    root = parse_xml(xml)
    fault = soap_fault_text(root)
    if fault:
        raise ValueError(fault)
    return DeviceInfo(
        manufacturer=find_text(root, "Manufacturer"),
        model=find_text(root, "Model"),
        firmware=find_text(root, "FirmwareVersion"),
        serial=find_text(root, "SerialNumber"),
        hardware=find_text(root, "HardwareId"),
    )


def soap_fault_text(root: ET.Element) -> str:
    fault = find_first(root, "Fault")
    if fault is None:
        return ""
    reason = find_text(fault, "Text") or find_text(fault, "faultstring") or find_text(fault, "Reason")
    return reason or "SOAP Fault"


def parse_capabilities(xml: str | bytes) -> dict[str, str]:
    root = parse_xml(xml)
    fault = soap_fault_text(root)
    if fault:
        raise ValueError(fault)
    result = {"media": "", "media2": "", "ptz": "", "imaging": "", "device": ""}
    capabilities = find_first(root, "Capabilities")
    search_root = capabilities if capabilities is not None else root
    mapping = {
        "Media": "media",
        "Media2": "media2",
        "PTZ": "ptz",
        "Imaging": "imaging",
        "Device": "device",
    }
    for element in search_root.iter():
        key = mapping.get(local_name(element.tag))
        if not key:
            continue
        xaddr = find_text(element, "XAddr")
        if xaddr and not result[key]:
            result[key] = xaddr
    return result


def parse_profiles(xml: str | bytes) -> list[MediaProfile]:
    root = parse_xml(xml)
    fault = soap_fault_text(root)
    if fault:
        raise ValueError(fault)
    profiles: list[MediaProfile] = []
    for element in iter_by_name(root, "Profiles"):
        token = attr_or_child(element, "token")
        if not token:
            continue
        name = find_text(element, "Name")
        width = 0
        height = 0
        encoding = ""
        encoder = find_first(element, "VideoEncoderConfiguration")
        if encoder is None:
            encoder = find_first(element, "VideoEncoder")
        if encoder is not None:
            encoding = find_text(encoder, "Encoding")
            resolution = find_first(encoder, "Resolution")
            if resolution is not None:
                try:
                    width = int(find_text(resolution, "Width") or 0)
                    height = int(find_text(resolution, "Height") or 0)
                except ValueError:
                    width, height = 0, 0
        audio_encoding = ""
        audio_source = ""
        audio_encoder_token = ""
        audio_encoder = find_first(element, "AudioEncoderConfiguration")
        if audio_encoder is not None:
            audio_encoding = find_text(audio_encoder, "Encoding")
            audio_encoder_token = attr_or_child(audio_encoder, "token")
        audio_src = find_first(element, "AudioSourceConfiguration")
        if audio_src is not None:
            audio_source = attr_or_child(audio_src, "token") or find_text(audio_src, "SourceToken")
        profiles.append(
            MediaProfile(
                token=token,
                name=name,
                width=width,
                height=height,
                encoding=encoding,
                audio_encoding=audio_encoding,
                audio_source=audio_source,
                audio_encoder_token=audio_encoder_token,
            )
        )
    return profiles


def parse_stream_uri(xml: str | bytes) -> str:
    root = parse_xml(xml)
    fault = soap_fault_text(root)
    if fault:
        raise ValueError(fault)
    media_uri = find_first(root, "MediaUri")
    if media_uri is not None:
        uri = find_text(media_uri, "Uri")
        if uri:
            return uri
    return find_text(root, "Uri")


def parse_snapshot_uri(xml: str | bytes) -> str:
    return parse_stream_uri(xml)


def parse_presets(xml: str | bytes) -> list[PtzPreset]:
    root = parse_xml(xml)
    fault = soap_fault_text(root)
    if fault:
        raise ValueError(fault)
    presets: list[PtzPreset] = []
    for element in iter_by_name(root, "Preset"):
        token = attr_or_child(element, "token")
        name = find_text(element, "Name")
        if token or name:
            presets.append(PtzPreset(token=token or name, name=name or token))
    return presets


def parse_ptz_nodes(xml: str | bytes) -> bool:
    root = parse_xml(xml)
    if soap_fault_text(root):
        return False
    return find_first(root, "PTZNode") is not None or find_first(root, "PTZConfiguration") is not None


_SCOPE_NAME = re.compile(r"onvif://www\.onvif\.org/name/(.+)$", re.I)
_SCOPE_HARDWARE = re.compile(r"onvif://www\.onvif\.org/hardware/(.+)$", re.I)
_SCOPE_LOCATION = re.compile(r"onvif://www\.onvif\.org/location/(.+)$", re.I)


def parse_scopes(scopes_text: str) -> tuple[str, str, str]:
    name = hardware = location = ""
    for raw in scopes_text.split():
        scope = raw.strip()
        if not scope:
            continue
        decoded = scope.replace("%20", " ")
        match = _SCOPE_NAME.search(decoded)
        if match and not name:
            name = match.group(1)
            continue
        match = _SCOPE_HARDWARE.search(decoded)
        if match and not hardware:
            hardware = match.group(1)
            continue
        match = _SCOPE_LOCATION.search(decoded)
        if match and not location:
            location = match.group(1)
    return name, hardware, location


def parse_xaddr_host_port(xaddr: str) -> tuple[str, int, str]:
    parsed = urlparse(xaddr)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/onvif/device_service"
    return host, port, path


def parse_probe_matches(xml: str | bytes) -> list[DiscoveredDevice]:
    root = parse_xml(xml)
    devices: list[DiscoveredDevice] = []
    matches = list(iter_by_name(root, "ProbeMatch"))
    if not matches:
        matches = list(iter_by_name(root, "Hello"))
    for match in matches:
        xaddrs_text = find_text(match, "XAddrs")
        xaddrs = [item for item in xaddrs_text.split() if item]
        scopes_text = find_text(match, "Scopes")
        scopes = [item for item in scopes_text.split() if item]
        types = find_text(match, "Types")
        endpoint = ""
        epr = find_first(match, "EndpointReference")
        if epr is not None:
            endpoint = find_text(epr, "Address")
        name, hardware, location = parse_scopes(scopes_text)
        host, port = "", 80
        if xaddrs:
            host, port, _path = parse_xaddr_host_port(xaddrs[0])
        devices.append(
            DiscoveredDevice(
                endpoint=endpoint,
                xaddrs=xaddrs,
                scopes=scopes,
                types=types,
                host=host,
                port=port,
                name=name or hardware or host,
                hardware=hardware,
                location=location,
            )
        )
    return devices


def choose_main_sub(profiles: list[MediaProfile]) -> tuple[MediaProfile | None, MediaProfile | None]:
    if not profiles:
        return None, None
    ranked = sorted(profiles, key=lambda p: (p.pixels, p.width, p.height), reverse=True)
    main = ranked[0]
    sub = None
    for profile in reversed(ranked):
        if profile.token != main.token:
            sub = profile
            break
    # Если имена явно указывают sub/substream — предпочитаем их.
    for profile in profiles:
        lowered = (profile.name or "").lower()
        if any(token in lowered for token in ("sub", "second", "minor", "low")) and profile.token != main.token:
            sub = profile
            break
    if sub is None:
        sub = main
    return main, sub
