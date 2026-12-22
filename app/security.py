"""敏感信息脱敏与 URL 规范化工具。"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "x-goog-api-key",
        "cookie",
        "set-cookie",
        "x-auth-token",
    }
)

SENSITIVE_QUERY_KEYS = frozenset({"key", "api_key", "apikey", "token", "access_token"})


def mask_secret(secret: str | None) -> str:
    """将 API Key 或令牌做前后保留脱敏，避免日志和前端回显明文。"""
    if not secret:
        return ""
    value = secret.strip()
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}***{value[-4:]}"


def mask_proxy_url(proxy_url: str | None) -> str | None:
    """对代理 URL 中的用户名和密码脱敏。"""
    if not proxy_url:
        return None
    raw = proxy_url.strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if "@" not in parts.netloc:
        return raw
    _, host_part = parts.netloc.rsplit("@", 1)
    return urlunsplit((parts.scheme, f"***@{host_part}", parts.path, parts.query, parts.fragment))


def sanitize_url(url: str) -> str:
    """对 URL 查询参数中的敏感 key（如 Gemini 的 ?key=...）执行脱敏。"""
    parts = urlsplit(url)
    if not parts.query:
        return url
    safe_pairs: list[tuple[str, str]] = []
    changed = False
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        if k.lower() in SENSITIVE_QUERY_KEYS:
            safe_pairs.append((k, mask_secret(v)))
            changed = True
        else:
            safe_pairs.append((k, v))
    if not changed:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(safe_pairs), parts.fragment))


def sanitize_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """对请求或响应头中的认证凭证做脱敏处理。"""
    result: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in SENSITIVE_HEADER_KEYS:
            if k.lower() == "authorization" and " " in v:
                scheme, token = v.split(" ", 1)
                result[k] = f"{scheme} {mask_secret(token)}"
            else:
                result[k] = mask_secret(v)
        else:
            result[k] = v
    return result


def normalize_base_url(base_url: str) -> str:
    """清理 Base URL 首尾空白与多余末尾斜杠。"""
    cleaned = base_url.strip()
    if not cleaned:
        raise ValueError("base_url 不能为空")
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    return cleaned.rstrip("/")
