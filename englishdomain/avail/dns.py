"""DNS pre-filter. Soundness: only a positive NS answer decides (=> registered). NXDOMAIN / no data is a hint
that RDAP must still confirm; SERVFAIL, timeouts and garbage are 'unknown'. A self-test disables the stage
when the resolver cannot be trusted (hijacked NXDOMAIN, captive portal)."""
from __future__ import annotations

import os
import random
import socket
import string
import struct
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

DELEGATED, NXDOMAIN, NODATA, UNKNOWN = "delegated", "nxdomain", "nodata", "unknown"
FALLBACK_RESOLVERS = ["1.1.1.1", "8.8.8.8", "9.9.9.9"]


def encode_name(name: str) -> bytes:
    out = b""
    for label in name.strip(".").split("."):
        b = label.encode("ascii")
        if not 0 < len(b) < 64:
            raise ValueError("bad label")
        out += bytes([len(b)]) + b
    return out + b"\x00"


def build_query(name: str, qid: int, qtype: int = 2) -> bytes:
    """Standard recursive query (RD=1) for `name`, default type NS."""
    return struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + encode_name(name) + struct.pack("!HH", qtype, 1)


def _read_name(buf: bytes, off: int):
    labels, jumped, end, hops = [], False, off, 0
    while True:
        n = buf[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:
            ptr = ((n & 0x3F) << 8) | buf[off + 1]
            if not jumped:
                end = off + 2
            jumped, off, hops = True, ptr, hops + 1
            if hops > 20:
                raise ValueError("pointer loop")
            continue
        labels.append(buf[off + 1:off + 1 + n].decode("ascii", "replace").lower())
        off += 1 + n
    return ".".join(labels), (end if jumped else off)


def parse_response(data: bytes, qid: int, qname: str):
    """Return (rcode, has_ns_answer, truncated) or None when the packet is not a valid answer to our query."""
    try:
        rid, flags, qd, an, _ns, _ar = struct.unpack("!HHHHHH", data[:12])
        if rid != qid or not flags & 0x8000 or qd != 1:
            return None
        name, off = _read_name(data, 12)
        if name != qname.lower().strip("."):
            return None
        off += 4
        has_ns = False
        for _ in range(an):
            owner, off = _read_name(data, off)
            rtype, _cls, _ttl, rdlen = struct.unpack("!HHIH", data[off:off + 10])
            off += 10 + rdlen
            if off > len(data):
                return None
            if rtype == 2 and owner == name:
                has_ns = True
        return flags & 0xF, has_ns, bool(flags & 0x0200)
    except (struct.error, IndexError, ValueError, UnicodeError):
        return None


def classify(rcode: int, has_ns: bool) -> str:
    if rcode == 3:
        return NXDOMAIN
    if rcode == 0:
        return DELEGATED if has_ns else NODATA
    return UNKNOWN


def parse_server(s: str):
    """'1.2.3.4', '1.2.3.4:5353', '[::1]:53' -> (host, port)."""
    s = s.strip()
    if s.startswith("["):
        host, _, rest = s[1:].partition("]")
        return host, int(rest[1:]) if rest.startswith(":") else 53
    if s.count(":") == 1:
        host, port = s.split(":")
        return host, int(port)
    return s, 53


def system_resolvers() -> list:
    """Resolvers from /etc/resolv.conf (Linux/macOS); public fallbacks on Windows or when none found."""
    found = []
    if not sys.platform.startswith("win"):
        try:
            with open("/etc/resolv.conf", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0] == "nameserver" and "%" not in parts[1]:
                        found.append(parts[1])
        except OSError:
            pass
    return found or list(FALLBACK_RESOLVERS)


class StdlibDns:
    """Pure-stdlib UDP DNS client: one short-lived socket per query, many queries in parallel threads."""

    def __init__(self, servers: list, timeout: float = 2.0, retries: int = 2, parallel: int = 100):
        self.servers = [parse_server(s) for s in servers] or [parse_server(s) for s in FALLBACK_RESOLVERS]
        self.timeout, self.retries, self.parallel = timeout, retries, parallel
        self.name = "stdlib"

    def query_ns(self, name: str) -> str:
        for attempt in range(self.retries + 1):
            host, port = self.servers[(attempt + zlib.crc32(name.encode())) % len(self.servers)]
            qid = random.SystemRandom().randrange(65536)
            try:
                fam = socket.AF_INET6 if ":" in host else socket.AF_INET
                with socket.socket(fam, socket.SOCK_DGRAM) as s:
                    s.sendto(build_query(name, qid), (host, port))
                    deadline = time.monotonic() + self.timeout
                    while True:
                        s.settimeout(max(0.01, deadline - time.monotonic()))
                        data, addr = s.recvfrom(4096)
                        parsed = parse_response(data, qid, name) if addr[0] == host else None
                        if parsed:
                            kind = classify(parsed[0], parsed[1])
                            if kind != UNKNOWN:
                                return kind
                            break                              # SERVFAIL etc: try the next server
            except (socket.timeout, OSError, ValueError):
                continue
        return UNKNOWN

    def query_many(self, names: list) -> dict:
        names = list(dict.fromkeys(names))
        if not names:
            return {}
        with ThreadPoolExecutor(max_workers=min(self.parallel, len(names))) as ex:
            return dict(zip(names, ex.map(self.query_ns, names)))


def make_backend(servers: list, timeout: float, retries: int, parallel: int, use_dnspython: bool = True):
    """dnspython backend when installed and all servers share one port; otherwise the stdlib client."""
    if use_dnspython:
        try:
            import dns.exception, dns.resolver                       # noqa: E401
            ports = {parse_server(s)[1] for s in servers}
            if len(ports) == 1:
                return _DnspythonDns(dns, servers, timeout, parallel)
        except Exception:                                            # not installed / broken: fall back
            pass
    return StdlibDns(servers, timeout, retries, parallel)


class _DnspythonDns:
    def __init__(self, dns, servers, timeout, parallel):
        import dns.resolver
        self.name, self.parallel, self._dns = "dnspython", parallel, dns
        self.r = dns.resolver.Resolver(configure=False)
        self.r.nameservers = [parse_server(s)[0] for s in servers]
        self.r.port = parse_server(servers[0])[1]
        self.r.timeout = self.r.lifetime = timeout

    def query_ns(self, name: str) -> str:
        d = self._dns
        try:
            ans = self.r.resolve(name, "NS", raise_on_no_answer=False)
            return DELEGATED if ans.rrset is not None and len(ans.rrset) else NODATA
        except d.resolver.NXDOMAIN:
            return NXDOMAIN
        except Exception:
            return UNKNOWN

    def query_many(self, names: list) -> dict:
        names = list(dict.fromkeys(names))
        if not names:
            return {}
        with ThreadPoolExecutor(max_workers=min(self.parallel, len(names))) as ex:
            return dict(zip(names, ex.map(self.query_ns, names)))


class DnsPrefilter:
    """Trusted-or-off DNS stage for one TLD."""

    def __init__(self, backend):
        self.backend = backend
        self.enabled = False
        self.reason = "self-test not run"

    def selftest(self, controls: list, tld: str) -> tuple:
        """A known-registered control must answer NS; random unused names must NOT be delegated and must come
        back NXDOMAIN/NODATA. Anything else disables the stage."""
        try:
            ok_ctl = any(self.backend.query_ns(c) == DELEGATED for c in controls)
            junk = ["zzq" + "".join(random.SystemRandom().choices(string.ascii_lowercase, k=14)) + "." + tld
                    for _ in range(2)]
            res = [self.backend.query_ns(j) for j in junk]
        except Exception as e:                                       # never raise
            ok_ctl, res = False, [f"error {e}"]
        if not ok_ctl:
            self.enabled, self.reason = False, "no registered control answered NS (resolver unusable)"
        elif any(r not in (NXDOMAIN, NODATA) for r in res):
            self.enabled, self.reason = False, f"random unused name did not NXDOMAIN ({res}); resolver untrusted"
        else:
            self.enabled, self.reason = True, f"self-test ok via {self.backend.name}"
        return self.enabled, self.reason

    def classify_many(self, names: list) -> dict:
        if not self.enabled:
            return {n: UNKNOWN for n in names}
        try:
            return self.backend.query_many(names)
        except Exception:
            return {n: UNKNOWN for n in names}
