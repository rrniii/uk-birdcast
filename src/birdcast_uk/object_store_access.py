"""Authenticate protected Avocet inputs while retaining their provenance URLs."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request

OBJECT_HOSTS = frozenset(("ncas-radar-o.s3-ext.jc.rl.ac.uk", "ncas-radar-o.s3.jc.rl.ac.uk"))
DEFAULT_GATEWAY = "https://130.246.212.190/avocet-access"
PUBLIC_PREFIXES = tuple(
    f"/uk-wsr-visualizer-public/{era}/{product}/"
    for era in ("ukmo-nimrod", "ukmo-nimrod-pre-dual-pol")
    for product in ("vp", "vpts", "catalog/vp", "catalog/vpts")
)


def access_request(source: str | Request) -> str | Request:
    url = source.full_url if isinstance(source, Request) else source
    parsed = urlsplit(url)
    if parsed.hostname not in OBJECT_HOSTS or parsed.path.startswith(PUBLIC_PREFIXES):
        return source
    gateway = os.environ.get("AVOCET_ACCESS_URL", DEFAULT_GATEWAY).rstrip("/")
    target = urlsplit(gateway)
    if target.scheme != "https" and target.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("The Avocet access service requires HTTPS")
    if target.username or target.password or target.query or target.fragment:
        raise ValueError("Invalid Avocet access service URL")
    headers = dict(source.header_items()) if isinstance(source, Request) else {}
    method = source.get_method() if isinstance(source, Request) else "GET"
    if method not in ("GET", "HEAD"):
        raise ValueError("The Avocet access service accepts GET and HEAD only")
    key = os.environ.get("AVOCET_ACCESS_KEY", "").strip()
    key_file = Path(
        os.environ.get("AVOCET_ACCESS_KEY_FILE", str(Path.home() / ".config/avocet/birdcast.key"))
    ).expanduser()
    if not key and key_file.exists():
        key = key_file.read_text().strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    return Request(
        urlunsplit(
            (
                target.scheme,
                target.netloc,
                target.path + "/v1/objects" + parsed.path,
                parsed.query,
                "",
            )
        ),
        headers=headers,
        method=method,
    )
