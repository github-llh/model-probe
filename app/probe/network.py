"""网络层链路追踪：DNS 解析、CNAME、IP 范围、TCP/TLS 握手与证书信息。"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import urlsplit

from app.schemas import NetworkTrace
from app.security import mask_proxy_url, sanitize_url

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def classify_ip_scope(ip_str: str | None) -> str:
    """判断解析出的 IP 属于回环、内网还是公网地址。"""
    if not ip_str:
        return "unknown"
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return "unknown"
    if addr.is_loopback:
        return "loopback"
    if addr.is_private or addr.is_link_local:
        return "private"
    return "public"


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


async def _lookup_cname_chain(host: str, timeout_sec: float = 2.0) -> list[str]:
    """尝试查询域名 CNAME 链（优先使用系统 dig，失败时安全降级为空列表）。"""
    if _is_ip_literal(host) or not _HOSTNAME_RE.match(host) or host == "localhost":
        return []
    try:
        proc = await asyncio.create_subprocess_exec(
            "dig",
            "+short",
            "+time=1",
            "+tries=1",
            host,
            "CNAME",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        if proc.returncode != 0:
            return []
        lines = [line.strip().rstrip(".") for line in stdout.decode("utf-8", errors="ignore").splitlines()]
        return [item for item in lines if item and item != host]
    except Exception:
        return []


def _extract_cert_fields(cert: dict | None) -> tuple[str | None, str | None, list[str], str | None]:
    """从 Python ssl.getpeercert() 字典中提取 CN、签发者、SAN 与有效期。"""
    if not cert:
        return None, None, [], None

    subject_cn: str | None = None
    for rdn in cert.get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                subject_cn = str(value)

    issuer_parts: list[str] = []
    for rdn in cert.get("issuer", ()):
        for key, value in rdn:
            if key in {"organizationName", "commonName"}:
                issuer_parts.append(str(value))
    issuer = " / ".join(dict.fromkeys(issuer_parts)) if issuer_parts else None

    sans: list[str] = []
    for kind, value in cert.get("subjectAltName", ()):
        if kind in {"DNS", "IP Address"}:
            sans.append(str(value))

    not_after = cert.get("notAfter")
    return subject_cn, issuer, sans[:20], str(not_after) if not_after else None


async def trace_network(
    target_url: str,
    proxy_url: str | None = None,
    timeout_sec: float = 8.0,
) -> NetworkTrace:
    """对目标 URL 执行网络链路追踪，采集 DNS、IP、TCP 与 TLS 证书详情。

    若配置了 proxy_url，为防止泄露真实直连出口，跳过直连 TCP/TLS 握手，
    仅记录目标主机与脱敏代理信息，后续由 httpx 经代理执行实际请求。
    """
    parsed = urlsplit(target_url)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)

    trace = NetworkTrace(
        target_url=sanitize_url(target_url),
        target_host=host,
        target_port=port,
        scheme=scheme,
        proxy_used=bool(proxy_url and proxy_url.strip()),
        proxy_display=mask_proxy_url(proxy_url),
    )

    if not host:
        trace.network_error = "目标 URL 缺少有效主机名"
        return trace

    # 走代理时不执行直连 DNS/TCP 探测，避免绕过代理规则
    if trace.proxy_used:
        return trace

    loop = asyncio.get_running_loop()
    probe_timeout = min(timeout_sec, 8.0)

    # 1. DNS 解析 + CNAME 链
    dns_start = time.perf_counter()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
            timeout=probe_timeout,
        )
        trace.dns_ms = round((time.perf_counter() - dns_start) * 1000.0, 2)
        seen_ips: list[str] = []
        for info in infos:
            ip = str(info[4][0])
            if ip not in seen_ips:
                seen_ips.append(ip)
        trace.dns_records = seen_ips[:12]
        if seen_ips:
            trace.resolved_ip = seen_ips[0]
            trace.ip_scope = classify_ip_scope(trace.resolved_ip)
    except Exception as exc:
        trace.dns_ms = round((time.perf_counter() - dns_start) * 1000.0, 2)
        trace.network_error = f"DNS 解析失败: {exc}"
        return trace

    # CNAME 查询与 TCP 建连并行，减少探测总耗时
    cname_task = asyncio.create_task(_lookup_cname_chain(host, timeout_sec=1.5))

    # 2. TCP 建连（以及 HTTPS 时的 TLS 握手与证书检查）
    connect_target = trace.resolved_ip or host
    tcp_start = time.perf_counter()
    writer: asyncio.StreamWriter | None = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(connect_target, port),
            timeout=probe_timeout,
        )
        trace.tcp_ms = round((time.perf_counter() - tcp_start) * 1000.0, 2)

        if scheme == "https":
            tls_start = time.perf_counter()
            ssl_ctx = ssl.create_default_context()
            try:
                await asyncio.wait_for(
                    writer.start_tls(ssl_ctx, server_hostname=host),
                    timeout=probe_timeout,
                )
                trace.tls_ms = round((time.perf_counter() - tls_start) * 1000.0, 2)
                ssl_obj = writer.get_extra_info("ssl_object")
                if ssl_obj is not None:
                    trace.tls_version = ssl_obj.version()
                    cipher = ssl_obj.cipher()
                    if cipher:
                        trace.tls_cipher = str(cipher[0])
                    cert = ssl_obj.getpeercert()
                    cn, issuer, sans, not_after = _extract_cert_fields(cert)
                    trace.cert_subject_cn = cn
                    trace.cert_issuer = issuer
                    trace.cert_san = sans
                    trace.cert_not_after = not_after
            except Exception as tls_exc:
                trace.tls_ms = round((time.perf_counter() - tls_start) * 1000.0, 2)
                trace.network_error = f"TLS 握手失败: {tls_exc}"
        _ = reader
    except Exception as tcp_exc:
        trace.tcp_ms = round((time.perf_counter() - tcp_start) * 1000.0, 2)
        trace.network_error = f"TCP 建连失败: {tcp_exc}"
    finally:
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass

    try:
        trace.cname_chain = await cname_task
    except Exception:
        trace.cname_chain = []

    return trace
