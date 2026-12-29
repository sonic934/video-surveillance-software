"""ONVIF: обнаружение, SOAP-клиент, PTZ."""

from nvr.onvif.client import OnvifClient, OnvifError
from nvr.onvif.discovery import discover_devices

__all__ = ["OnvifClient", "OnvifError", "discover_devices"]
