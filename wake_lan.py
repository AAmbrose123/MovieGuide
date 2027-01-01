"""Wake a known Movie Guide receiver through the source PC's local network."""
import ctypes
import ipaddress
import os
import re
import socket
import time


def usable(address):
    return (isinstance(address, str) and bool(re.fullmatch("[0-9a-f]{12}", address))
            and address != "000000000000" and not int(address[:2], 16) & 1)


def interfaces():
    """IPv4 Ethernet/Wi-Fi adapters via Windows IP Helper, without admin rights."""
    if os.name != "nt":
        return {}
    from ctypes import c_char, c_void_p, c_uint32, c_ubyte, POINTER, Structure

    class Address(Structure):
        pass
    Address._fields_ = [("next", POINTER(Address)), ("ip", c_char*16),
                        ("mask", c_char*16), ("context", c_uint32)]

    class Adapter(Structure):
        pass
    # Only the leading fields of IP_ADAPTER_INFO are needed. Follow Next for each entry.
    Adapter._fields_ = [("next", POINTER(Adapter)), ("combo", c_uint32),
                        ("name", c_char*260), ("description", c_char*132),
                        ("length", c_uint32), ("mac", c_ubyte*8), ("index", c_uint32),
                        ("kind", c_uint32), ("dhcp", c_uint32), ("current", c_void_p),
                        ("addresses", Address)]
    size = c_uint32()
    get = ctypes.windll.iphlpapi.GetAdaptersInfo
    if get(None, ctypes.byref(size)) != 111 or not size.value:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    if get(buf, ctypes.byref(size)):
        return {}
    results = {}
    current = ctypes.cast(buf, POINTER(Adapter))
    while current:
        adapter = current.contents
        current = adapter.next
        mac = bytes(adapter.mac[:6]).hex()
        if adapter.kind not in (6, 71) or adapter.length != 6 or not usable(mac):
            continue
        entry = adapter.addresses
        while True:
            ip = entry.ip.decode("ascii")
            if ip != "0.0.0.0":
                results[ip] = (mac, entry.mask.decode("ascii"))
            if not entry.next:
                break
            entry = entry.next.contents
    return results


def adapter_mac(ip):
    try:
        return interfaces().get(ip, ("", ""))[0]
    except (OSError, AttributeError, ValueError):
        return ""


def wake(ip, mac):
    if not usable(mac):
        return False
    packet = b"\xff"*6 + bytes.fromhex(mac)*16
    sent = False
    try:
        # Use only the directly attached adapter for the remembered LAN.
        for source, (_, mask) in interfaces().items():
            network = ipaddress.IPv4Network((source, mask), strict=False)
            if network.prefixlen not in range(1, 31) or ipaddress.IPv4Address(ip) not in network:
                continue
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.bind((source, 0))
                for _ in range(3):
                    for dst in (str(network.broadcast_address), "255.255.255.255"):
                        try:
                            sock.sendto(packet, (dst, 9))
                            sent = True
                        except OSError:
                            pass
                    time.sleep(.15)
    except (OSError, AttributeError, ValueError):
        pass
    return sent
