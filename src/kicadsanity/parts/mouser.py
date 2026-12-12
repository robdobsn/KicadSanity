"""Mouser's Search API: what Mouser states about a part (needs the user's own API key).

Only one call is used: ``search/partnumber`` with an exact match, which takes a Mouser number
(713-102010550) or a maker's number. Mouser allows 30 calls a minute and 1000 a day, so calls
are spaced out here and the answers are kept on disk by the caller (``rohs.lookup_mouser``).

The key is the user's secret: it travels in the request only. It is never written to the
cache, a report or an error message.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from .lcsc import AGENT, SourceError

API = "https://api.mouser.com/api/v1/search/partnumber"
SECONDS_BETWEEN_CALLS = 2.1  # 30 a minute is the limit
_lock = threading.Lock()
_last_call = [0.0]


def _post(url: str, body: bytes, timeout: int) -> dict:
    request = urllib.request.Request(
        url, data=body,
        headers={"User-Agent": AGENT, "Accept": "application/json",
                 "Content-Type": "application/json"},
    )  # fmt: skip
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def search(number: str, key: str, timeout: int = 30, post=_post, wait=time.sleep) -> list[dict]:
    """The parts Mouser has under exactly this Mouser or maker's number (usually one)."""
    if not key:
        raise SourceError("no Mouser API key is set")
    body = json.dumps(
        {"SearchByPartRequest": {"mouserPartNumber": number, "partSearchOptions": "Exact"}}
    ).encode()
    with _lock:  # one at a time, spaced out: the limit is per key, not per thread
        pause = SECONDS_BETWEEN_CALLS - (time.monotonic() - _last_call[0])
        if pause > 0 and post is _post:
            wait(pause)
        try:
            data = post(f"{API}?apiKey={key}", body, timeout)
        except urllib.error.HTTPError as e:
            refused = "the API key was not accepted"
            busy = "too many questions for now (30 a minute, 1000 a day)"
            why = {401: refused, 403: refused, 429: busy}.get(e.code, "")
            raise SourceError(f"Mouser answered {e.code}" + (f": {why}" if why else "")) from None
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            raise SourceError(
                f"Mouser could not be reached: {str(e).replace(key, '***')}"
            ) from None
        finally:
            _last_call[0] = time.monotonic()
    errors = data.get("Errors") or []
    if errors:
        text = "; ".join(str(e.get("Message") or e) for e in errors).replace(key, "***")
        raise SourceError(f"Mouser: {text}")
    return (data.get("SearchResults") or {}).get("Parts") or []


def exact(number: str, parts: list[dict]) -> dict | None:
    """The one part whose Mouser or maker's number IS the number asked about."""

    def same(a: str) -> bool:
        return "".join(a.split()).lower() == "".join(number.split()).lower()

    for field in ("MouserPartNumber", "ManufacturerPartNumber"):
        for part in parts:
            if same(part.get(field) or ""):
                return part
    return None


def rohs_state(part: dict) -> tuple[bool | None, str]:
    """(listed as RoHS: yes / no / not stated, Mouser's own words)."""
    words = (part.get("ROHSStatus") or "").strip()
    low = words.lower()
    if not low:
        return None, ""
    if "not" in low or "non" in low:
        return False, words
    if "compliant" in low or "rohs" in low:
        return True, words  # "RoHS Compliant", "RoHS Compliant By Exemption"
    return None, words
