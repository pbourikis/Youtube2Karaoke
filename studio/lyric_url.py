"""Fetch one public lyrics page without running scripts or loading page resources."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import time
import zlib
from email.message import Message
from http.client import HTTPException
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
import urllib3

from .common import UserError
from .lyric_html import extract, prepare

MAX_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_SECONDS = 25
BAD_LINK = "Enter a public HTTPS lyrics page. Private addresses and sign-in links are unsupported."
TOO_LARGE = "This page is too large. Paste the lyrics or open a TXT or LRC file."
UNREADABLE = "Could not read this public page. Check the URL or paste the lyrics."
HEADERS = {
    "User-Agent": "Kyma Karaoke/1.1 (https://github.com/pbourikis/Youtube2Karaoke)",
    "Accept": "text/html,application/xhtml+xml,text/plain,text/lrc",
    "Accept-Encoding": "identity",
}
REDIRECTS = {301, 302, 303, 307, 308}
LOCAL_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
    ".home.arpa",
    ".lan",
    ".onion",
)


def page_url(value: str) -> str:
    if not isinstance(value, str):
        raise UserError(BAD_LINK)
    value = value.strip()
    if not value or len(value) > 4096 or "\\" in value or re.search(r"[\x00-\x1f\x7f]", value):
        raise UserError(BAD_LINK)
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.port not in (None, 443)
            or not parts.hostname
        ):
            raise UserError(BAD_LINK)
        host = parts.hostname.encode("idna").decode("ascii").rstrip(".").lower()
    except ValueError as error:
        raise UserError(BAD_LINK) from error
    if (
        len(host) > 253
        or not re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}", host
        )
        or host.endswith(LOCAL_SUFFIXES)
    ):
        raise UserError(BAD_LINK)
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


def _addresses(host: str) -> list[str]:
    # Validate every A and AAAA record on every hop, including mixed public/private DNS.
    entries = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = []
    for entry in entries:
        address = ipaddress.ip_address(entry[4][0])
        if isinstance(address, ipaddress.IPv6Address):
            if (
                address.sixtofour
                or address.teredo
                or address in ipaddress.ip_network("64:ff9b::/96")
            ):
                raise UserError(BAD_LINK)
            address = address.ipv4_mapped or address
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise UserError(BAD_LINK)
        if str(address) not in addresses:
            addresses.append(str(address))
    if not addresses:
        raise UserError(UNREADABLE)
    return addresses


def _get(url: str, deadline: float):
    parts = urlsplit(url)
    host = parts.hostname
    addresses = _addresses(host)
    # A configured HTTPS proxy manages its own remote connection and DNS.
    # Direct connections use only the checked IP, with the original TLS name and Host.
    proxy = requests.utils.select_proxy(url, requests.utils.get_environ_proxies(url))
    ca = (
        os.environ.get("REQUESTS_CA_BUNDLE")
        or os.environ.get("CURL_CA_BUNDLE")
        or os.environ.get("SSL_CERT_FILE")
        or requests.certs.where()
    )
    options = {"cert_reqs": "CERT_REQUIRED", "ca_cert_dir" if os.path.isdir(ca) else "ca_certs": ca}
    for index, address in enumerate(addresses[:3]):
        left = deadline - time.monotonic()
        if left <= 0:
            raise UserError(UNREADABLE)
        if proxy:
            pool = urllib3.ProxyManager(proxy, **options)
            target = url
        else:
            pool = urllib3.HTTPSConnectionPool(
                address, port=443, server_hostname=host, assert_hostname=host, **options
            )
            target = urlunsplit(("", "", parts.path, parts.query, ""))
        try:
            return pool.urlopen(
                "GET",
                target,
                headers={**HEADERS, "Host": host},
                timeout=urllib3.Timeout(connect=min(5, left), read=min(9, left), total=left),
                redirect=False,
                retries=False,
                preload_content=False,
                decode_content=False,
            )
        except (urllib3.exceptions.NewConnectionError, urllib3.exceptions.ConnectTimeoutError):
            if proxy or index + 1 == min(3, len(addresses)):
                raise
    raise UserError(UNREADABLE)


def _read(response, deadline: float, url: str) -> str:
    headers = Message()
    headers["Content-Type"] = response.headers.get("Content-Type", "")
    mime = headers.get_content_type()
    if mime == "application/octet-stream" and urlsplit(url).path.lower().endswith((".txt", ".lrc")):
        # Some hosts serve LRC downloads as generic files. Apply the same size,
        # character decoding and NUL checks as for an explicit text response.
        mime = "text/plain"
    if mime not in (
        "text/html",
        "application/xhtml+xml",
        "text/plain",
        "text/lrc",
        "application/lrc",
    ):
        raise UserError("Choose an HTML lyrics page, a TXT file or an LRC file.")
    size = int(response.headers.get("Content-Length") or 0)
    if size > MAX_BYTES:
        raise UserError(TOO_LARGE)
    encoding = response.headers.get("Content-Encoding", "").lower().strip()
    if encoding not in ("", "identity", "gzip", "deflate"):
        raise UserError(UNREADABLE)
    compressed = {"gzip": 31, "deflate": 15}.get(encoding)
    decoder = zlib.decompressobj(compressed) if compressed else None
    data = bytearray()
    received = 0
    for chunk in response.stream(65536, decode_content=False):
        if time.monotonic() > deadline:
            raise UserError(UNREADABLE)
        received += len(chunk)
        if received > MAX_BYTES:
            raise UserError(TOO_LARGE)
        if decoder:
            chunk = decoder.decompress(chunk, MAX_BYTES + 1 - len(data))
        data.extend(chunk)
        if len(data) > MAX_BYTES:
            raise UserError(TOO_LARGE)
    if not data or (decoder and not decoder.eof):
        raise UserError(UNREADABLE)
    charset = headers.get_content_charset()
    if not charset:
        meta = re.search(rb"""charset\s*=\s*["']?([a-z0-9_-]+)""", data[:4096], re.IGNORECASE)
        charset = meta[1].decode("ascii").lower() if meta else ""
    if charset not in {
        "windows-1253",
        "windows-1252",
        "iso-8859-1",
        "iso-8859-7",
        "cp1253",
        "cp1252",
    }:
        charset = "utf-8-sig"
    document = data.decode(charset)
    if "\x00" in document:
        raise UserError(UNREADABLE)
    if mime in ("text/html", "application/xhtml+xml") or re.search(
        r"(?i)<(?:!doctype|html|body|article|div|script)\b", document[:2048]
    ):
        return extract(document)
    return document


def import_url(value: str) -> dict:
    """Return editable text only. Never store the submitted URL or its query parameters."""
    url = page_url(value)
    deadline = time.monotonic() + MAX_SECONDS
    try:
        for _ in range(MAX_REDIRECTS + 1):
            response = _get(url, deadline)
            try:
                if response.status in REDIRECTS:
                    location = response.headers.get("Location")
                    if not location:
                        raise UserError(UNREADABLE)
                    url = page_url(urljoin(url, location))
                    continue
                if response.status != 200:
                    raise UserError(
                        f"This page returned HTTP {response.status}. Try another public page or paste the lyrics."
                    )
                text = _read(response, deadline, url)
            finally:
                response.close()
            return prepare(text, urlsplit(url).hostname)
    except (OSError, ValueError, HTTPException, urllib3.exceptions.HTTPError, zlib.error) as error:
        raise UserError(UNREADABLE) from error
    raise UserError("Too many redirects. Paste a direct link to the lyrics page.")
