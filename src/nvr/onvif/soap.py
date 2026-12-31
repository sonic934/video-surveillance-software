"""Минимальный SOAP-клиент ONVIF с WS-UsernameToken."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape

import requests
from requests.auth import HTTPBasicAuth, HTTPDigestAuth

from nvr.onvif.parse import parse_xml, soap_fault_text

log = logging.getLogger(__name__)

SOAP_ENV = "http://www.w3.org/2003/05/soap-envelope"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"


class OnvifError(RuntimeError):
    pass


def username_token(username: str, password: str) -> str:
    nonce = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    digest = hashlib.sha1(nonce + created.encode("utf-8") + password.encode("utf-8")).digest()
    nonce_b64 = base64.b64encode(nonce).decode("ascii")
    digest_b64 = base64.b64encode(digest).decode("ascii")
    return f"""
    <wsse:Security s:mustUnderstand="1"
        xmlns:wsse="{WSSE}" xmlns:wsu="{WSU}">
      <wsse:UsernameToken>
        <wsse:Username>{escape(username)}</wsse:Username>
        <wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest_b64}</wsse:Password>
        <wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">{nonce_b64}</wsse:Nonce>
        <wsu:Created>{created}</wsu:Created>
      </wsse:UsernameToken>
    </wsse:Security>
    """


def envelope(body: str, username: str = "", password: str = "") -> str:
    header = username_token(username, password) if username else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="{SOAP_ENV}"
            xmlns:tds="http://www.onvif.org/ver10/device/wsdl"
            xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
            xmlns:tr2="http://www.onvif.org/ver20/media/wsdl"
            xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"
            xmlns:tt="http://www.onvif.org/ver10/schema"
            xmlns:wsse="{WSSE}"
            xmlns:wsu="{WSU}">
  <s:Header>{header}</s:Header>
  <s:Body>{body}</s:Body>
</s:Envelope>
"""


def _short_timeout(timeout: float | tuple[float, float]) -> tuple[float, float]:
    """Короткий connect и ограниченное чтение, чтобы ONVIF не держал поток десятки секунд."""
    if isinstance(timeout, tuple):
        connect, read = timeout
        return (max(0.5, float(connect)), max(0.5, float(read)))
    read = max(0.5, float(timeout or 4.0))
    return (min(2.0, read), min(4.0, read))


class SoapClient:
    def __init__(
        self,
        username: str = "",
        password: str = "",
        timeout: float | tuple[float, float] = 8.0,
        session: requests.Session | None = None,
    ) -> None:
        self.username = username
        self.password = password
        self.timeout = _short_timeout(timeout)
        self.session = session or requests.Session()

    def call(self, url: str, action: str, body: str) -> Any:
        xml = envelope(body, self.username, self.password)
        headers = {
            "Content-Type": "application/soap+xml; charset=utf-8; action=\"%s\"" % action,
            "SOAPAction": action,
        }
        response = self._post(url, xml, headers)
        try:
            root = parse_xml(response.content)
        except Exception as exc:
            raise OnvifError(f"Некорректный XML от {url}: {exc}") from exc
        fault = soap_fault_text(root)
        if fault:
            raise OnvifError(fault)
        if response.status_code >= 400:
            raise OnvifError(f"HTTP {response.status_code} от {url}")
        return root

    def _post(self, url: str, xml: str, headers: dict[str, str]) -> requests.Response:
        try:
            response = self.session.post(
                url,
                data=xml.encode("utf-8"),
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise OnvifError(f"Нет связи с {url}: {exc}") from exc

        if response.status_code == 401 and self.username:
            for auth in (
                HTTPDigestAuth(self.username, self.password),
                HTTPBasicAuth(self.username, self.password),
            ):
                try:
                    retry = self.session.post(
                        url,
                        data=xml.encode("utf-8"),
                        headers=headers,
                        timeout=self.timeout,
                        auth=auth,
                    )
                except requests.RequestException as exc:
                    raise OnvifError(f"Нет связи с {url}: {exc}") from exc
                if retry.status_code != 401:
                    return retry
        return response
