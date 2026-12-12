"""Client for the Kemenag SIHAT prayer-time endpoints.

These endpoints are the ones https://sihat.kemenag.go.id/jadwal-salat uses
internally. They are undocumented, so this client is deliberately polite
(throttled, honours the rate-limit headers) and strict about response shape.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://sihat.kemenag.go.id"
USER_AGENT = "prayer-reminder/0.1 (+personal project)"

log = logging.getLogger(__name__)


class KemenagError(RuntimeError):
    """The API answered, but not with usable data."""


@dataclass(frozen=True)
class ApiResponse:
    url: str
    payload: Any


class KemenagClient:
    def __init__(
        self,
        min_interval: float = 0.6,  # ~100 req/min, below the observed limit of 120
        max_retries: int = 4,
        timeout: float = 30.0,
    ) -> None:
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
            follow_redirects=True,
        )
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._last_request = 0.0

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> KemenagClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------- low level ----------

    def _throttle(self) -> None:
        wait = self._min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in range(1, self._max_retries + 1):
            self._throttle()
            try:
                resp = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise KemenagError(f"network error for {path}: {exc}") from exc
                backoff = 2**attempt
                log.warning("network error (%s), retrying in %ss", exc, backoff)
                time.sleep(backoff)
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == self._max_retries:
                    raise KemenagError(f"HTTP {resp.status_code} for {resp.url}")
                backoff = _int_header(resp, "ratelimit-reset", default=2**attempt) + 1
                log.warning("HTTP %s, retrying in %ss", resp.status_code, backoff)
                time.sleep(backoff)
                continue

            if resp.status_code >= 400:
                # e.g. 400 {"ok":false,"pesan":"Wilayah atau koordinat tidak dikenali."}
                try:
                    msg = resp.json().get("pesan")
                except (json.JSONDecodeError, AttributeError):
                    msg = None
                raise KemenagError(f"HTTP {resp.status_code} for {resp.url}: {msg or resp.reason_phrase}")

            # Slow down before we hit the limit rather than after.
            if _int_header(resp, "ratelimit-remaining", default=99) <= 2:
                pause = _int_header(resp, "ratelimit-reset", default=30) + 1
                log.info("rate limit nearly used, pausing %ss", pause)
                time.sleep(pause)
            return resp
        raise AssertionError("unreachable")

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> ApiResponse:
        resp = self._get(path, params)
        try:
            payload = resp.json()
        except json.JSONDecodeError as exc:
            raise KemenagError(f"non-JSON response from {resp.url}") from exc
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            msg = payload.get("pesan") if isinstance(payload, dict) else None
            raise KemenagError(f"API returned ok=false for {resp.url}: {msg}")
        return ApiResponse(url=str(resp.url), payload=payload)

    # ---------- regions ----------

    def provinces(self) -> ApiResponse:
        """The 38 provinces. No JSON endpoint exists; the list is embedded in
        the page's server-rendered data as `provinsiAwal`."""
        resp = self._get("/jadwal-salat", None)
        html = resp.text
        marker = 'provinsiAwal\\":'
        start = html.find(marker)
        if start == -1:
            raise KemenagError("province list not found in page (site layout changed?)")
        # The data is a JSON string embedded in JS, so quotes are escaped.
        chunk = html[start + len(marker) :].replace('\\"', '"')
        try:
            provinces, _ = json.JSONDecoder().raw_decode(chunk)
        except json.JSONDecodeError as exc:
            raise KemenagError("could not parse embedded province list") from exc
        if not isinstance(provinces, list) or not provinces:
            raise KemenagError("embedded province list is empty")
        return ApiResponse(url=str(resp.url), payload={"ok": True, "data": provinces})

    def regencies(self) -> ApiResponse:
        """All regencies/cities (kabupaten/kota)."""
        return self._get_json("/api/wilayah", {"semua": 1})

    def districts(self, kabupaten_id: int) -> ApiResponse:
        """Districts (kecamatan) of one regency, with names and coordinates."""
        return self._get_json("/api/wilayah", {"kabupaten": kabupaten_id})

    def district_points(self) -> ApiResponse:
        """Coordinates of every district as [id, lat, lng] (no names)."""
        return self._get_json("/api/wilayah", {"titik": 1})

    # ---------- schedules ----------

    def monthly(self, wilayah_id: int, bulan: str) -> ApiResponse:
        """Schedule for a whole month. `bulan` is YYYY-MM."""
        r = self._get_json("/api/jadwal", {"wilayah": wilayah_id, "bulan": bulan})
        _check_wilayah(r, wilayah_id)
        return r

    def daily(self, wilayah_id: int, tanggal: str) -> ApiResponse:
        """Schedule for one day. `tanggal` is YYYY-MM-DD."""
        r = self._get_json("/api/jadwal", {"wilayah": wilayah_id, "tanggal": tanggal})
        _check_wilayah(r, wilayah_id)
        return r


def _check_wilayah(r: ApiResponse, wilayah_id: int) -> None:
    # The site itself does this check: a reply for another region is an error.
    got = r.payload.get("data", {}).get("wilayah")
    if str(got) != str(wilayah_id):
        raise KemenagError(f"asked for wilayah {wilayah_id}, got {got} ({r.url})")


def _int_header(resp: httpx.Response, name: str, default: int) -> int:
    try:
        return int(resp.headers[name])
    except (KeyError, ValueError):
        return default
