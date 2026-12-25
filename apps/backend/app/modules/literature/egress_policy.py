"""Linux startup only. The root Compose service has its own private network namespace."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.modules.literature.egress_protocol import UID

_TABLE = "pr_literature"
_NFT = "/usr/sbin/nft"
_BLOCK4 = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.88.99.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "224.0.0.0/3",
)
_BLOCK6 = ("2001::/23", "2001:db8::/32", "2002::/16", "3fff::/20")


def _require(condition: bool) -> None:
    if not condition:
        raise RuntimeError("literature isolation unavailable")


def _status() -> dict[str, str]:
    return {
        k: v.strip()
        for k, v in (
            line.split(":", 1)
            for line in Path("/proc/self/status").read_text().splitlines()
            if ":" in line
        )
    }


def drop_privileges() -> None:
    if sys.platform != "linux":
        raise RuntimeError
    os.setgroups([])
    os.setgid(UID)
    os.setuid(UID)
    status = _status()
    _require(os.getresuid() == (UID, UID, UID) and os.getresgid() == (UID, UID, UID))
    _require(not os.getgroups() and status["NoNewPrivs"] == "1")
    _require(all(int(status[k], 16) == 0 for k in ("CapEff", "CapInh", "CapPrm", "CapAmb")))


def _nft(*args: str, data: str | None = None) -> list[dict[str, Any]]:
    # The transaction uses nft syntax. Request JSON only for readback.
    options = ["-j"] if data is None else []
    result = subprocess.run(
        [_NFT, *options, *args], input=data, text=True, capture_output=True, check=True, timeout=5
    )
    if not result.stdout:
        return []
    return list(json.loads(result.stdout)["nftables"])


def install(settings: Settings) -> None:
    _require(sys.platform == "linux" and Path("/.dockerenv").exists() and os.getpid() == 1)
    status = _status()
    _require(status["NoNewPrivs"] == "1")
    _require(int(status["CapEff"], 16) == sum(1 << x for x in (6, 7, 12)))
    _require(
        {p.name for p in Path("/sys/class/net").iterdir()}
        in ({"lo", "eth0"}, {"lo", "eth0", "eth1"})
    )
    _require(
        [
            line.split()[1]
            for line in Path("/etc/resolv.conf").read_text().splitlines()
            if line.startswith("nameserver ")
        ]
        == ["127.0.0.11"]
    )
    rules = [
        "ip daddr 127.0.0.11 udp dport 53 counter accept",
        "ip daddr 127.0.0.11 tcp dport 53 counter accept",
        "ip saddr 127.0.0.11 ip daddr 127.0.0.1 meta l4proto { tcp, udp } "
        "ct direction reply ct original proto-dst 53 counter accept",
    ]
    for net in settings.literature_protected_networks:
        family = "ip" if net.version == 4 else "ip6"
        rules.append(f"{family} daddr {net} counter drop")
    rules.extend(
        [
            "ip daddr { " + ", ".join(_BLOCK4) + " } counter drop",
            "ip6 daddr { " + ", ".join(_BLOCK6) + " } counter drop",
            "meta nfproto ipv4 tcp dport 443 counter accept",
            "ip6 daddr 2000::/3 tcp dport 443 counter accept",
            "counter drop",
        ]
    )
    replace = any(
        t.get("table", {}).get("name") == _TABLE and t["table"]["family"] == "inet"
        for t in _nft("list", "tables")
    )
    script = f"delete table inet {_TABLE}\n" if replace else ""
    script += f"table inet {_TABLE} {{\n chain outbound {{\n"
    script += "type filter hook output priority -150; policy drop;\n"
    script += "".join(f'{rule} comment "gate-{n}"\n' for n, rule in enumerate(rules)) + " }\n}\n"
    _nft("-f", "-", data=script)
    # An atomic transaction must have installed this exact chain, in order.
    state = _nft("list", "table", "inet", _TABLE)
    (chain,) = [obj["chain"] for obj in state if "chain" in obj]
    _require(
        chain["hook"] == "output"
        and chain["prio"] == -150
        and chain["policy"] == "drop"
        and chain["type"] == "filter"
        and chain["family"] == "inet"
    )
    active = [obj["rule"] for obj in state if "rule" in obj]
    _require(len(active) == len(rules))
    for index, rule in enumerate(active):
        _require(
            rule["comment"] == f"gate-{index}"
            and rule["chain"] == "outbound"
            and rules[index].split()[-1] in rule["expr"][-1]
        )
    drop_privileges()
