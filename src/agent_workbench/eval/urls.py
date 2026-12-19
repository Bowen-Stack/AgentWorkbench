"""评测层引用 URL 规范化（仅用于比较，不修改执行阶段记录的引用内容）.

模型抓取 fixture 页面时常在地址后追加查询参数或片段；评测的 fixture 服务
已经忽略查询参数，因此引用 URL 与必引 URL 的比较也必须忽略查询参数与片段，
并统一协议/主机大小写与末尾多余的斜杠。路径（大小写敏感）、主机名、端口与协议
本身仍必须一致，不放宽其他匹配条件。
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def normalize_citation_url(url: str) -> str:
    """规范化用于比较的引用 URL；非法/相对地址做保守处理."""
    raw = url.strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    if not parts.scheme and not parts.netloc:
        # 无协议/主机的相对引用：只去掉查询、片段与末尾多余斜杠
        return parts.path.rstrip("/")
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    userinfo = ""
    if parts.username is not None:
        userinfo = parts.username
        if parts.password is not None:
            userinfo += f":{parts.password}"
        userinfo += "@"
    try:
        port = parts.port
    except ValueError:
        # 非法端口：不猜测，原样保留小写 scheme/netloc（去掉查询与片段）
        netloc = parts.netloc.lower()
    else:
        netloc = f"{userinfo}{host}"
        if port is not None:
            netloc = f"{netloc}:{port}"
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, "", ""))


def citation_urls_match(left: str, right: str) -> bool:
    """判断两个引用/必引 URL 在规范化后是否指向同一来源."""
    return normalize_citation_url(left) == normalize_citation_url(right)
