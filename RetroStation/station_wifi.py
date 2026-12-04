"""Windows Wi-Fi listing and user-initiated connections."""

import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import Element, SubElement, ElementTree


def wlan(*args):
    if os.name != "nt":
        raise OSError("Wi-Fi controls require Windows.")
    netsh = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "netsh.exe"
    result = subprocess.run([str(netsh), "wlan", *args], capture_output=True, timeout=20,
                            text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    return result.returncode, result.stdout.strip()


def connected_ssid():
    code, output = wlan("show", "interfaces")
    if code:
        return None
    connected = False
    for line in output.splitlines():
        field, separator, value = line.partition(":")
        if not separator:
            continue
        field, value = field.strip().casefold(), value.strip()
        if field == "name":
            connected = False
        elif field == "state":
            connected = value.casefold() == "connected"
        elif field == "ssid" and connected and value:
            return value
    return None


def scan_networks():
    code, output = wlan("show", "networks", "mode=bssid")
    if code or re.search(r"location permission|access is denied|no wireless interface", output, re.I):
        raise OSError("Wi-Fi scan unavailable. Check the adapter and Windows Location permissions.")
    networks = {}
    current = None
    for line in output.splitlines():
        match = re.match(r"\s*SSID\s+\d+\s*:\s*(.+)", line)
        if match:
            ssid = match.group(1).strip()
            current = networks.setdefault(ssid, [ssid, "", ""])
        elif current and ":" in line:
            field, value = (part.strip() for part in line.split(":", 1))
            if field.casefold() == "authentication":
                current[1] = value
            elif field.casefold() == "encryption":
                current[2] = value
    return sorted((tuple(row) for row in networks.values()), key=lambda row: row[0].casefold())


def write_profile(path, name, ssid, authentication, cipher, password):
    root = Element("WLANProfile", xmlns="http://www.microsoft.com/networking/WLAN/profile/v1")
    SubElement(root, "name").text = name
    ssid_element = SubElement(SubElement(root, "SSIDConfig"), "SSID")
    SubElement(ssid_element, "name").text = ssid
    SubElement(root, "connectionType").text = "ESS"
    SubElement(root, "connectionMode").text = "manual"
    security = SubElement(SubElement(root, "MSM"), "security")
    auth = SubElement(security, "authEncryption")
    for tag, value in (("authentication", authentication), ("encryption", cipher), ("useOneX", "false")):
        SubElement(auth, tag).text = value
    if password:
        shared = SubElement(security, "sharedKey")
        key_type = "networkKey" if re.fullmatch(r"[a-fA-F0-9]{64}", password) else "passPhrase"
        for tag, value in (("keyType", key_type), ("protected", "false"), ("keyMaterial", password)):
            SubElement(shared, tag).text = value
    ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def connect(network, password):
    ssid, security, encryption = network
    auth = {"open": "open", "wpa2-personal": "WPA2PSK", "wpa3-personal": "WPA3SAE",
            "wpa-personal": "WPAPSK"}.get(security.casefold())
    if not password and auth != "open":
        for saved in (ssid, "RetroStation - " + ssid):
            code, output = wlan("connect", f"name={saved}", f"ssid={ssid}")
            if code == 0 and not re.search(r"not available|not found|no profile|failed", output, re.I):
                return
        raise OSError("No saved Wi-Fi profile matched. Enter its password or open Windows settings.")
    if auth is None or auth == "open" and encryption.casefold() not in ("none", ""):
        raise OSError("Use Windows settings to connect to this network.")
    if password and not (8 <= len(password) <= 63 or re.fullmatch(r"[a-fA-F0-9]{64}", password)):
        raise OSError("Enter a valid Wi-Fi passphrase.")
    # A separate manual-connect profile avoids replacing a user's existing saved profile.
    name = "RetroStation - " + ssid
    cipher = "none" if auth == "open" else "TKIP" if encryption.casefold() == "tkip" else "AES"
    with TemporaryDirectory(prefix="retrostation-wifi-") as directory:
        path = Path(directory) / "network.xml"
        write_profile(path, name, ssid, auth, cipher, password if auth != "open" else "")
        code, _ = wlan("add", "profile", f"filename={path}", "user=current")
    if code:
        raise OSError("Windows could not save the Wi-Fi profile. Try Windows settings.")
    code, _ = wlan("connect", f"name={name}", f"ssid={ssid}")
    if code:
        raise OSError("Windows could not start the Wi-Fi connection.")
