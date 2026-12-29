"""WS-Discovery для поиска ONVIF-камер в локальной сети."""

from __future__ import annotations

import logging
import socket
import time
import uuid
from collections.abc import Callable

from nvr.models import DiscoveredDevice
from nvr.onvif.parse import parse_probe_matches

log = logging.getLogger(__name__)

MULTICAST_ADDR = "239.255.255.250"
MULTICAST_PORT = 3702

PROBE_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope"
            xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing"
            xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
            xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
  <e:Header>
    <w:MessageID>uuid:{message_id}</w:MessageID>
    <w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>
    <w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>
  </e:Header>
  <e:Body>
    <d:Probe>
      <d:Types>dn:NetworkVideoTransmitter</d:Types>
    </d:Probe>
  </e:Body>
</e:Envelope>
"""


def build_probe(message_id: str | None = None) -> bytes:
    return PROBE_TEMPLATE.format(message_id=message_id or uuid.uuid4()).encode("utf-8")


def discover_devices(
    timeout: float = 3.0,
    retries: int = 2,
    bind_ip: str = "0.0.0.0",
    on_device: Callable[[DiscoveredDevice], None] | None = None,
) -> list[DiscoveredDevice]:
    found: dict[str, DiscoveredDevice] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        sock.bind((bind_ip, 0))
        sock.settimeout(0.3)
        ttl = 2
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl)
        probe = build_probe()
        deadline = time.time() + timeout
        sent = 0
        next_send = 0.0
        while time.time() < deadline:
            now = time.time()
            if sent <= retries and now >= next_send:
                try:
                    sock.sendto(probe, (MULTICAST_ADDR, MULTICAST_PORT))
                except OSError:
                    log.exception("Не удалось отправить WS-Discovery Probe")
                sent += 1
                next_send = now + 0.6
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                devices = parse_probe_matches(data)
            except Exception:
                log.debug("Пропуск не-ONVIF пакета от %s", addr, exc_info=True)
                continue
            for device in devices:
                key = device.endpoint or (device.xaddrs[0] if device.xaddrs else f"{addr[0]}:{device.name}")
                if key in found:
                    continue
                if not device.host:
                    device.host = addr[0]
                found[key] = device
                if on_device:
                    on_device(device)
        return list(found.values())
    finally:
        sock.close()
