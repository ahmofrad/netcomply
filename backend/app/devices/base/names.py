"""Interface identifier normalization (DEVICE_DRIVERS.md §10).

'Gi1/0/15' and 'GigabitEthernet1/0/15' are the same resource. The driver
layer normalizes; the core never sees raw variants.
"""

from __future__ import annotations

_PREFIXES = {
    "gi": "GigabitEthernet",
    "gigabitethernet": "GigabitEthernet",
    "te": "TenGigabitEthernet",
    "tengigabitethernet": "TenGigabitEthernet",
    "fa": "FastEthernet",
    "fastethernet": "FastEthernet",
    "et": "Ethernet",
    "eth": "Ethernet",
    "ethernet": "Ethernet",
    "po": "Port-channel",
    "port-channel": "Port-channel",
    "vl": "Vlan",
    "vlan": "Vlan",
    "lo": "Loopback",
    "loopback": "Loopback",
}

_SHORT_PREFIXES = {
    "GigabitEthernet": "Gi",
    "TenGigabitEthernet": "Te",
    "FastEthernet": "Fa",
    "Ethernet": "Et",
    "Port-channel": "Po",
    "Vlan": "Vl",
    "Loopback": "Lo",
}


def split_interface(name: str) -> tuple[str, str] | None:
    """Split 'Gi1/0/15' -> ('Gi', '1/0/15'). Returns None when unrecognizable."""
    stripped = name.strip()
    for i, ch in enumerate(stripped):
        if ch.isdigit():
            prefix, rest = stripped[:i], stripped[i:]
            if prefix and rest:
                return prefix, rest
            return None
    return None


def expand_interface_name(name: str) -> str:
    """'Gi1/0/15' -> 'GigabitEthernet1/0/15'. Unknown prefixes pass through."""
    parts = split_interface(name)
    if parts is None:
        return name.strip()
    prefix, rest = parts
    long = _PREFIXES.get(prefix.lower())
    return f"{long}{rest}" if long else name.strip()


def shorten_interface_name(name: str) -> str:
    """'GigabitEthernet1/0/15' -> 'Gi1/0/15'."""
    expanded = expand_interface_name(name)
    for long, short in _SHORT_PREFIXES.items():
        if expanded.startswith(long):
            return short + expanded[len(long) :]
    return expanded


def interfaces_equal(a: str, b: str) -> bool:
    return expand_interface_name(a).lower() == expand_interface_name(b).lower()
