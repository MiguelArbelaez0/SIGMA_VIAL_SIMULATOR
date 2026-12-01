"""Perfil de Windows utilizado por el punto de acceso del ESP32."""

import ctypes
import re
from uuid import UUID

PRESENTATION_SSID = "SIGMA-VIAL-Prueba-cf98"


def wlan_ssids(output):
    return {
        name.strip()
        for name in re.findall(rb"(?m)^[ \t]*SSID(?: \d+)?[ \t]*:[ \t]*([^\r\n]*)", output)
    }


def active_windows_profile(interfaces):
    """Perfil que se puede restaurar al terminar un intento en el único adaptador."""
    if len(re.findall(rb"(?im)^\s*GUID\s*:", interfaces)) != 1:
        return None
    name = re.search(rb"(?im)^\s*(?:Nombre|Name)\s*:\s*([^\r\n]+)", interfaces)
    profile = re.search(rb"(?im)^\s*(?:Perfil|Profile)\s*:\s*([^\r\n]+)", interfaces)
    if name and profile:
        return tuple(m[1].strip().decode("oem") for m in (name, profile))
    return None


def refresh_windows_scan(interfaces):
    """Solicita el escaneo asíncrono antes de usar el perfil guardado."""
    guids = re.findall(rb"(?im)^\s*GUID\s*:\s*([0-9a-f-]{36})\s*$", interfaces)
    if not guids:
        return
    wlan = ctypes.windll.wlanapi
    version = ctypes.c_uint32()
    handle = ctypes.c_void_p()
    if wlan.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle)):
        return
    try:
        for guid in guids:
            interface = ctypes.create_string_buffer(UUID(guid.decode("ascii")).bytes_le)
            wlan.WlanScan(handle, interface, None, None, None)
    finally:
        wlan.WlanCloseHandle(handle, None)
