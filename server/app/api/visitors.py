"""短期访客明细。使用每天轮换的浏览器编号，无需读取聊天 Cookie 或 GPS。"""

import hashlib
import hmac
import re
from datetime import datetime
from ipaddress import IPv6Address, ip_address, ip_network

from fastapi import Request
from nacl.exceptions import CryptoError
from nacl.public import PublicKey, SealedBox

from app.core.config import settings
from app.domain.astronomy import TZ


def visitor_key(value: str, tag: str = "") -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        return ""
    day = datetime.now(TZ).date()
    return hashlib.sha256(f"{day}/{value}{tag}".encode()).hexdigest()[:32]


def network(host: str) -> str:
    # 只取 ASGI 连接信息。转发地址必须由受信任代理覆盖，再由服务器校验。
    try:
        addr = ip_address(host)
    except ValueError:
        return ""
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.is_loopback and addr.version == 6:
        return "::1/128"
    bits = 24 if addr.version == 4 else 48
    return str(ip_network((addr, bits), strict=False))


def device(agent: str) -> dict[str, str]:
    ua = agent[:600]
    browser = "未知"
    for marker, name in [
        (r"MicroMessenger/", "微信"),
        (r"Edg(?:A|iOS)?/", "Edge"),
        (r"OPR/", "Opera"),
        (r"SamsungBrowser/", "三星浏览器"),
        (r"(?:Firefox|FxiOS)/", "Firefox"),
        (r"(?:Chrome|CriOS)/", "Chrome"),
        (r"Version/", "Safari"),
    ]:
        if match := re.search(marker + r"(\d{1,4})", ua, re.I):
            browser = f"{name} {match[1]}"
            break

    kind, os = "未知", "未知"
    if "iPad" in ua or ("Macintosh" in ua and "Mobile/" in ua):
        kind, os = "平板", "iPadOS"
    elif "iPhone" in ua or "iPod" in ua:
        kind, os = "手机", "iOS"
    elif "Android" in ua:
        kind, os = ("手机" if "Mobile" in ua else "平板"), "Android"
    elif "Windows" in ua:
        kind, os = "电脑", "Windows"
    elif "Macintosh" in ua:
        kind, os = "电脑", "macOS"
    elif "CrOS" in ua:
        kind, os = "电脑", "ChromeOS"
    elif "Linux" in ua:
        kind, os = "电脑", "Linux"
    if re.search(r"bot\b|spider|crawler|curl/|python-httpx|wget/", ua, re.I):
        kind = "自动程序"
    return {"device": kind, "os": os, "browser": browser}


def ip_tag(host: str) -> str:
    secret = settings.operations_ip_key.get_secret_value()
    if len(secret) < 32:
        return ""
    try:
        addr = ip_address(host)
    except ValueError:
        return ""
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return hmac.digest(secret.encode(), addr.packed, "sha256").hex()[:32]


def seal_ip(host: str, visitor: str) -> str:
    # 密文绑定当天的访客编号，私钥仅由本机管理端持有。异常不影响业务请求。
    if not settings.operations_ip_public_key:
        return ""
    try:
        key = PublicKey(bytes.fromhex(settings.operations_ip_public_key))
        addr = ip_address(host)
        if isinstance(addr, IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return SealedBox(key).encrypt(bytes.fromhex(visitor) + addr.packed).hex()
    except (ValueError, CryptoError, RuntimeError):
        return ""


def visit_info(request: Request, browser: str, *, profile: bool = True) -> dict:
    host = request.client.host if request.client else ""
    tag = ip_tag(host)
    if not (key := visitor_key(browser, tag)):
        return {}
    info = {"visitor": key}
    # 30 天的对话只带当日编号，网段和 IP 摘要只存在于 7 天的明细。
    if profile:
        info.update(network=network(host), **device(request.headers.get("user-agent", "")))
        if tag:
            info["ip_tag"] = tag
            if box := seal_ip(host, key):
                info["ip_box"] = box
    return info
