"""Zero-dependency read-only smoke verifier for live or local ClinicAtlas static deployments.

Works identically against:
  - Local offline HTTP 206 server: http://127.0.0.1:<port>/ClinicAtlas/
  - Live GitHub Pages deployment:  https://dansarmiento.github.io/ClinicAtlas/
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import ssl
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, cast
from urllib.parse import urljoin, urlparse

DEFAULT_BASE_URL: str = "https://dansarmiento.github.io/ClinicAtlas/"
DEFAULT_MANIFEST_SHA256: str = "5fb5abea98ae5151da7f4f136057365feae133de83d1ce3a1cbd8c3fb9e0ca83"
DEFAULT_TREE_SHA256: str = "d901d8b24f21df20ba93f4ef641108afdc3731fc3c739573e6c86fff820d2e0a"
DEFAULT_PMTILES_BYTES: int = 80_082_058
DEFAULT_TOTAL_FILES: int = 1525
RANGE_PROBE_END: int = 16_383
RANGE_PROBE_LEN: int = RANGE_PROBE_END + 1


class _IndexHtmlInspector(HTMLParser):
    """Stdlib HTML parser extracting CSP <meta> tags and external <script>/<link> URLs."""

    def __init__(self) -> None:
        super().__init__()
        self.csp_values: list[str] = []
        self.external_asset_urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if lower_tag == "meta":
            if attr_map.get("http-equiv", "").lower() == "content-security-policy":
                content = attr_map.get("content", "")
                if content:
                    self.csp_values.append(content)
        elif lower_tag in {"script", "link"}:
            url = attr_map.get("src" if lower_tag == "script" else "href", "")
            if url.lower().startswith(("http://", "https://", "//")):
                self.external_asset_urls.append(f"<{lower_tag}> {url}")


@dataclass(frozen=True, slots=True)
class HttpResult:
    """Raw HTTP response returned by stdlib http.client."""

    status: int
    headers: Mapping[str, str]
    body: bytes


@dataclass(frozen=True, slots=True)
class SmokeCheckResult:
    """Single read-only smoke verification outcome."""

    name: str
    passed: bool
    elapsed_ms: float
    detail: str


def _normalize_base_url(raw_url: str) -> str:
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("--base-url must not be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid --base-url (must be http:// or https://): {raw_url!r}")
    return cleaned if cleaned.endswith("/") else f"{cleaned}/"


def _http_get(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 20.0,
    max_redirects: int = 3,
) -> HttpResult:
    current_url = url
    req_headers = {"User-Agent": "ClinicAtlas-SmokeVerifier/1.0"}
    if headers:
        req_headers.update(headers)

    for _ in range(max_redirects + 1):
        parsed = urlparse(current_url)
        is_https = parsed.scheme == "https"
        host = parsed.hostname
        if not host:
            raise ValueError(f"URL missing host: {current_url}")
        port = parsed.port or (443 if is_https else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        conn: http.client.HTTPConnection
        if is_https:
            conn = http.client.HTTPSConnection(
                host,
                port,
                timeout=timeout,
                context=ssl.create_default_context(),
            )
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)

        try:
            conn.request("GET", path, headers=req_headers)
            resp = conn.getresponse()
            body = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            status = resp.status
        finally:
            conn.close()

        if status in {301, 302, 303, 307, 308} and "location" in resp_headers:
            current_url = urljoin(current_url, resp_headers["location"])
            continue
        return HttpResult(status=status, headers=resp_headers, body=body)

    raise RuntimeError(f"Exceeded {max_redirects} redirects requesting {url}")


def run_smoke_checks(
    base_url: str,
    *,
    expected_manifest_sha256: str = DEFAULT_MANIFEST_SHA256,
    expected_tree_sha256: str = DEFAULT_TREE_SHA256,
    expected_pmtiles_bytes: int = DEFAULT_PMTILES_BYTES,
    expected_total_files: int = DEFAULT_TOTAL_FILES,
    timeout: float = 20.0,
) -> list[SmokeCheckResult]:
    """Execute all 4 read-only deployment smoke checks against base_url."""
    normalized = _normalize_base_url(base_url)
    results: list[SmokeCheckResult] = []

    # 1. GET / (index.html) -> HTTP 200, strict CSP, zero external CDN tags
    t0 = time.monotonic()
    try:
        res = _http_get(normalized, timeout=timeout)
        if res.status != 200:
            raise AssertionError(f"GET / returned HTTP {res.status} (expected 200).")
        html = res.body.decode("utf-8", errors="replace")
        inspector = _IndexHtmlInspector()
        inspector.feed(html)
        if not inspector.csp_values:
            raise AssertionError("Missing <meta http-equiv='Content-Security-Policy'> tag.")
        if not any("default-src 'self'" in val for val in inspector.csp_values):
            raise AssertionError(
                f"CSP meta missing \"default-src 'self'\": {inspector.csp_values!r}"
            )
        if inspector.external_asset_urls:
            raise AssertionError(
                f"External CDN <script>/<link> tag(s) detected: {inspector.external_asset_urls[:3]}"
            )
        results.append(
            SmokeCheckResult(
                name="index_html_and_csp",
                passed=True,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=f"HTTP 200 ({len(res.body)} B), CSP default-src 'self', 0 external CDN tags",
            )
        )
    except Exception as exc:
        results.append(
            SmokeCheckResult(
                name="index_html_and_csp",
                passed=False,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=str(exc),
            )
        )

    # 2. GET release_manifest.json -> HTTP 200, exact SHA-256, tree SHA-256, total_files
    t0 = time.monotonic()
    try:
        manifest_url = urljoin(normalized, "release_manifest.json")
        res = _http_get(manifest_url, timeout=timeout)
        if res.status != 200:
            raise AssertionError(
                f"GET release_manifest.json returned HTTP {res.status} (expected 200)."
            )
        actual_sha = hashlib.sha256(res.body).hexdigest()
        if actual_sha != expected_manifest_sha256:
            raise AssertionError(
                f"release_manifest.json SHA-256 mismatch: got {actual_sha}, "
                f"expected {expected_manifest_sha256}."
            )
        parsed: dict[str, Any] = json.loads(res.body.decode("utf-8"))
        actual_tree = str(parsed.get("bundle_tree_sha256", ""))
        if actual_tree != expected_tree_sha256:
            raise AssertionError(
                f"bundle_tree_sha256 mismatch: got {actual_tree}, expected {expected_tree_sha256}."
            )
        total_files = int(parsed.get("total_files", -1))
        raw_files = parsed.get("files")
        if total_files != expected_total_files or not isinstance(raw_files, list):
            raise AssertionError(f"total_files={total_files} != expected {expected_total_files}.")
        files_list = cast("list[object]", raw_files)
        if len(files_list) != expected_total_files:
            raise AssertionError(
                f"len(files)={len(files_list)} != expected {expected_total_files}."
            )
        results.append(
            SmokeCheckResult(
                name="release_manifest_seal",
                passed=True,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=(
                    f"HTTP 200, total_files={total_files}, "
                    f"manifest_sha256={actual_sha[:12]}..., tree_sha256={actual_tree[:12]}..."
                ),
            )
        )
    except Exception as exc:
        results.append(
            SmokeCheckResult(
                name="release_manifest_seal",
                passed=False,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=str(exc),
            )
        )

    # 3. GET basemap/la_mainland.pmtiles Range: bytes=0-16383 -> strict HTTP 206 + PMTiles magic
    t0 = time.monotonic()
    try:
        pm_url = urljoin(normalized, "basemap/la_mainland.pmtiles")
        res = _http_get(
            pm_url,
            headers={"Range": f"bytes=0-{RANGE_PROBE_END}"},
            timeout=timeout,
        )
        if res.status != 206:
            raise AssertionError(
                f"Range request on la_mainland.pmtiles returned HTTP {res.status} (expected 206)."
            )
        expected_cr = f"bytes 0-{RANGE_PROBE_END}/{expected_pmtiles_bytes}"
        actual_cr = res.headers.get("content-range", "").strip()
        if actual_cr != expected_cr:
            raise AssertionError(
                f"Content-Range mismatch: got {actual_cr!r}, expected {expected_cr!r}."
            )
        if len(res.body) != RANGE_PROBE_LEN:
            raise AssertionError(
                f"Range body length {len(res.body)} != expected {RANGE_PROBE_LEN}."
            )
        if not res.body.startswith(b"PMTiles"):
            raise AssertionError(
                f"PMTiles header magic mismatch: got {res.body[:7]!r}, expected b'PMTiles'."
            )
        results.append(
            SmokeCheckResult(
                name="pmtiles_http_206_range",
                passed=True,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=f"HTTP 206, Content-Range='{actual_cr}', {len(res.body)} B, magic=PMTiles",
            )
        )
    except Exception as exc:
        results.append(
            SmokeCheckResult(
                name="pmtiles_http_206_range",
                passed=False,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=str(exc),
            )
        )

    # 4. Sample data & JS bundle sanity (C4=500 features, 1 C5, 1 C6b, assets/app.js)
    t0 = time.monotonic()
    try:
        app_js = _http_get(urljoin(normalized, "assets/app.js"), timeout=timeout)
        if app_js.status != 200 or len(app_js.body) < 10_000:
            raise AssertionError(
                f"GET assets/app.js failed: status={app_js.status}, bytes={len(app_js.body)}."
            )

        c4_res = _http_get(urljoin(normalized, "data/c4_clinic_summary.geojson"), timeout=timeout)
        if c4_res.status != 200:
            raise AssertionError(f"GET C4 returned HTTP {c4_res.status} (expected 200).")
        c4_obj: dict[str, Any] = json.loads(c4_res.body.decode("utf-8"))
        raw_features = c4_obj.get("features")
        if not isinstance(raw_features, list):
            raise AssertionError("C4 feature count -1 != expected 500.")
        features = cast("list[dict[str, Any]]", raw_features)
        if len(features) != 500:
            raise AssertionError(f"C4 feature count {len(features)} != expected 500.")
        first_props = cast("dict[str, Any]", features[0]["properties"])
        sample_cid = str(first_props["clinic_id"])

        c5_res = _http_get(urljoin(normalized, f"data/c5/{sample_cid}.json"), timeout=timeout)
        if c5_res.status != 200:
            raise AssertionError(
                f"GET data/c5/{sample_cid}.json returned HTTP {c5_res.status} (expected 200)."
            )
        c5_obj: dict[str, Any] = json.loads(c5_res.body.decode("utf-8"))
        if c5_obj.get("clinic_metadata", {}).get("clinic_id") != sample_cid:
            raise AssertionError(f"C5 clinic_id mismatch on {sample_cid}.")
        iso_feats = c5_obj.get("isochrone_10_20_30_geojson", {}).get("features", [])
        if len(iso_feats) != 3:
            raise AssertionError(f"C5 {sample_cid} expected 3 isochrones, got {len(iso_feats)}.")

        c6b_res = _http_get(urljoin(normalized, f"data/c6b/{sample_cid}.json"), timeout=timeout)
        if c6b_res.status != 200:
            raise AssertionError(
                f"GET data/c6b/{sample_cid}.json returned HTTP {c6b_res.status} (expected 200)."
            )
        c6b_obj: dict[str, Any] = json.loads(c6b_res.body.decode("utf-8"))
        if c6b_obj.get("origin_clinic_id") != sample_cid:
            raise AssertionError(f"C6b origin_clinic_id mismatch on {sample_cid}.")
        if c6b_obj.get("polyline_precision") != 5:
            raise AssertionError(
                f"C6b {sample_cid} polyline_precision={c6b_obj.get('polyline_precision')} != 5."
            )
        raw_peer_polys = c6b_obj.get("peer_polylines")
        if not isinstance(raw_peer_polys, dict):
            raise AssertionError(f"C6b {sample_cid} expected 15 peer polylines.")
        peer_polys = cast("dict[str, object]", raw_peer_polys)
        if len(peer_polys) != 15:
            raise AssertionError(f"C6b {sample_cid} expected 15 peer polylines.")

        results.append(
            SmokeCheckResult(
                name="sample_assets_and_shards",
                passed=True,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=(
                    f"app.js={len(app_js.body)} B, C4=500 features, "
                    f"C5/{sample_cid} (3 isochrones) + C6b/{sample_cid} (15 routes) HTTP 200"
                ),
            )
        )
    except Exception as exc:
        results.append(
            SmokeCheckResult(
                name="sample_assets_and_shards",
                passed=False,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                detail=str(exc),
            )
        )

    return results


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only smoke verifier for live or local ClinicAtlas static deployments."
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"Target deployment base URL (default: {DEFAULT_BASE_URL}).",
    )
    parser.add_argument(
        "--expected-manifest-sha256",
        default=DEFAULT_MANIFEST_SHA256,
        help="Expected SHA-256 hex digest of release_manifest.json.",
    )
    parser.add_argument(
        "--expected-tree-sha256",
        default=DEFAULT_TREE_SHA256,
        help="Expected bundle_tree_sha256 inside release_manifest.json.",
    )
    parser.add_argument(
        "--expected-pmtiles-bytes",
        type=int,
        default=DEFAULT_PMTILES_BYTES,
        help=(
            f"Expected byte length of basemap/la_mainland.pmtiles "
            f"(default: {DEFAULT_PMTILES_BYTES})."
        ),
    )
    parser.add_argument(
        "--expected-total-files",
        type=int,
        default=DEFAULT_TOTAL_FILES,
        help=(
            f"Expected total_files count in release_manifest.json (default: {DEFAULT_TOTAL_FILES})."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="Per-request HTTP timeout in seconds (default: 20.0).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    started = time.monotonic()
    results = run_smoke_checks(
        args.base_url,
        expected_manifest_sha256=args.expected_manifest_sha256,
        expected_tree_sha256=args.expected_tree_sha256,
        expected_pmtiles_bytes=args.expected_pmtiles_bytes,
        expected_total_files=args.expected_total_files,
        timeout=args.timeout,
    )
    total_ms = (time.monotonic() - started) * 1000.0
    all_passed = all(r.passed for r in results)

    print(f"ClinicAtlas Static Deployment Smoke Check ({_normalize_base_url(args.base_url)})")
    print("-" * 78)
    for r in results:
        status = "PASS" if r.passed else "FAIL"
        print(f"[{status}] {r.name:26s} {r.detail} ({r.elapsed_ms:.1f}ms)")
    print("-" * 78)
    passed_n = sum(r.passed for r in results)
    status_word = "PASS" if all_passed else "FAIL"
    print(f"Overall: {status_word} ({passed_n}/{len(results)}) in {total_ms:.1f}ms")
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
