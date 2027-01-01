"""Find a Samsung Frame on the local network, so a new DHCP address doesn't break Docent.

A Samsung TV describes itself at ``http://<ip>:8001/api/v2/`` without pairing.
Finding one is a read-only sweep of the local /24 for that endpoint.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger("docent")

INFO_PORT = 8001
CONNECT_TIMEOUT = 0.6
INFO_TIMEOUT = 3.0


def probe(ip: str) -> dict | None:
    """Return ``{ip, id, mac, name}`` if ``ip`` is a Frame TV, else ``None``."""
    try:
        with socket.create_connection((ip, INFO_PORT), timeout=CONNECT_TIMEOUT):
            pass
        with urllib.request.urlopen(f"http://{ip}:{INFO_PORT}/api/v2/", timeout=INFO_TIMEOUT) as resp:
            device = json.load(resp)["device"]
        if str(device.get("FrameTVSupport")).lower() != "true":
            return None
        tv_id = device.get("duid") or device.get("id") or device.get("wifiMac")
        if not tv_id:
            return None
        return {"ip": ip, "id": tv_id, "mac": device.get("wifiMac", ""), "name": device.get("name", "")}
    except Exception:
        return None


def _own_address() -> str | None:
    """The address this machine uses to reach the LAN. Sends no packets."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.254.254.254", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _scan_targets(hints: list[str]) -> list[str]:
    """Every host on this machine's /24 and on the /24 of each known address."""
    networks = []
    for address in [_own_address(), *hints]:
        try:
            ip = ipaddress.ip_address(address or "")
        except ValueError:
            continue
        if ip.version != 4 or not ip.is_private or ip.is_loopback:
            continue
        network = ipaddress.ip_network(f"{ip}/24", strict=False)
        if network not in networks:
            networks.append(network)
    return [str(host) for network in networks for host in network.hosts()]


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(path: Path, tv: dict) -> None:
    try:
        path.write_text(json.dumps(tv, indent=2))
    except OSError as e:
        log.warning("Could not remember the TV's address: %s", e)


def find_tv(configured_ip: str, state_path: Path) -> dict | None:
    """Locate the TV: the configured address, then the last known one, then a sweep.

    A Frame at the configured address is taken as the owner's choice. Anywhere
    else, only the TV Docent remembers is accepted; with nothing remembered, the
    sweep must turn up exactly one Frame, so Docent never guesses between two.
    """
    state = load_state(state_path)
    known_id = state.get("id")

    if configured_ip:
        tv = probe(configured_ip)
        if tv:
            save_state(state_path, tv)
            return tv

    last_ip = state.get("ip")
    if last_ip and last_ip != configured_ip:
        tv = probe(last_ip)
        if tv and tv["id"] == known_id:
            return tv

    hints = [ip for ip in (configured_ip, last_ip) if ip]
    with ThreadPoolExecutor(max_workers=64) as pool:
        found = [tv for tv in pool.map(probe, _scan_targets(hints)) if tv]

    if known_id:
        matches = [tv for tv in found if tv["id"] == known_id]
    else:
        matches = found
    # One TV on both Wi-Fi and Ethernet answers twice; that is still one TV.
    if len({tv["id"] for tv in matches}) != 1:
        if found:
            log.warning(
                "Found Frame TV(s) at %s but can't tell which is yours — set DOCENT_TV_IP",
                ", ".join(tv["ip"] for tv in found),
            )
        return None
    save_state(state_path, matches[0])
    return matches[0]
