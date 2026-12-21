"""Small shared helpers: time, text normalisation, URL canonicalisation."""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "trk", "trackingid",
    "refid", "ref", "src", "source", "lipi", "originalsubdomain", "rcm", "gclid", "fbclid",
    "mc_cid", "mc_eid", "si", "trackingId",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value) -> datetime | None:
    """Parse ISO-8601 strings, unix timestamps (s or ms) and common date formats."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    s = str(value).strip()
    if s.isdigit():
        return parse_iso(int(s))
    s = s.replace("Z", "+00:00")
    for candidate in (s, s.replace(" ", "T", 1)):
        try:
            dt = datetime.fromisoformat(candidate)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%d %b %Y", "%d %B %Y", "%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(str(value).strip(), fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def html_to_text(raw: str | None) -> str:
    """Convert HTML (or escaped HTML) into readable plain text with line breaks preserved."""
    if not raw:
        return ""
    raw = html.unescape(raw) if "&lt;" in raw else raw
    if "<" not in raw:
        return normalize_whitespace(html.unescape(raw))
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for br in soup.find_all(["br"]):
        br.replace_with("\n")
    for block in soup.find_all(["p", "li", "div", "h1", "h2", "h3", "h4", "tr", "section"]):
        block.insert_before("\n")
        block.insert_after("\n")
    # keep mailto addresses visible in text
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?")[0]
            if addr and addr not in a.get_text():
                a.append(f" ({addr})")
    return normalize_whitespace(soup.get_text())


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r", "\n").replace("\xa0", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def normalize_text(text: str | None) -> str:
    """Lowercase, accent-strip, collapse punctuation: used for comparison/fingerprints."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[^a-z0-9@.+#/ ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def canonical_url(url: str | None) -> str | None:
    """Strip tracking params, fragments, trailing slashes and normalise LinkedIn hosts."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url
    host = parts.netloc.lower()
    if host.endswith("linkedin.com"):
        host = "www.linkedin.com"
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
             if k.lower() not in {p.lower() for p in TRACKING_PARAMS}]
    path = re.sub(r"/+$", "", parts.path) or "/"
    return urlunsplit(("https" if parts.scheme in ("http", "https", "") else parts.scheme,
                       host, path, urlencode(query), ""))


def truncate(text: str | None, limit: int) -> str:
    if not text:
        return ""
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
