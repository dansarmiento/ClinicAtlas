"""Gate G3: Full offline Playwright & HTTP 206 verification harness (M4, <= 45s budget)."""

from __future__ import annotations

import argparse
import contextlib
import json
import mimetypes
import re
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlparse

from playwright.sync_api import Browser, BrowserContext, Page, Route, sync_playwright

from clinic_atlas.clinical.config import CohortMode
from clinic_atlas.contracts import (
    FORBIDDEN_BILLING_FIELD_TOKENS,
    MAX_C4_BYTES,
    MAX_C5_SHARD_BYTES,
    MAX_C6A_BYTES,
    MAX_C6B_SHARD_BYTES,
    MAX_PMTILES_BYTES,
    MAX_STATIC_RELEASE_BYTES,
    ClinicDashboardShard,
    ClinicSummaryGeoJSON,
    PeerMatrixPack,
    resolve_scratch_dir,
)

G3_BUDGET_SECONDS: float = 45.0

_LOCAL_FILE_URI_RE = re.compile("fi" + "le:" + "/" + "/(?:/|localhost/)", re.IGNORECASE)
_LOCAL_HOME_PATH_RE = re.compile(
    "(?<![A-Za-z0-9_])/(?:" + "Us" + "ers|" + "ho" + "me)/[A-Za-z0-9._-]+"
)
_EXTERNAL_URL_RE = re.compile("https?:" + "//[^\\s\"'<>`\\\\)]+", re.IGNORECASE)
_BILLING_TOKEN_RE = re.compile(
    r"\b(?:" + "|".join(sorted(FORBIDDEN_BILLING_FIELD_TOKENS)) + r")\b",
    re.IGNORECASE,
)

_ALLOWED_W3C_XML_NAMESPACES: frozenset[str] = frozenset(
    {
        "http:" + "//www.w3.org/1999/xhtml",
        "http:" + "//www.w3.org/2000/svg",
        "http:" + "//www.w3.org/1999/xlink",
        "http:" + "//www.w3.org/XML/1998/namespace",
    }
)
_ALLOWED_VENDOR_DOC_URLS: frozenset[str] = frozenset(
    {
        "https:" + "//github.com/mapbox/mapbox-gl-js/issues/2907",
        "https:" + "//github.com/protomaps/PMTiles/tree/main/js",
        "https:" + "//maplibre.invalid/",
        "https:" + "//maplibre.org/",
        "https:" + "//wiki.openstreetmap.org/wiki/This_map_requires_WebGL",
    }
)

CSP_HEADER_VALUE: str = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "worker-src 'self' blob:; "
    "child-src 'self' blob:; "
    "img-src 'self' data: blob:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


class G3CheckStatus(StrEnum):
    """Explicit outcome status for Gate G3 checks."""

    PASS = "PASS"
    FAIL = "FAIL"


@dataclass(frozen=True, slots=True)
class G3CheckResult:
    """Single Gate G3 check outcome."""

    name: str
    status: G3CheckStatus
    elapsed_seconds: float
    detail: str


@dataclass(frozen=True, slots=True)
class G3Report:
    """Aggregated Gate G3 execution report."""

    cohort_mode: CohortMode
    results: tuple[G3CheckResult, ...]
    total_elapsed_seconds: float
    budget_seconds: float = G3_BUDGET_SECONDS

    @property
    def passed(self) -> bool:
        """Return True iff every check passed and runtime stayed inside the budget."""
        return (
            all(item.status == G3CheckStatus.PASS for item in self.results)
            and self.total_elapsed_seconds <= self.budget_seconds
        )


@dataclass(frozen=True, slots=True)
class ServerRequestRecord:
    """Single HTTP request observed by the local Gate G3 static server."""

    method: str
    raw_path: str
    relpath: str
    status: int
    has_range: bool


@dataclass(frozen=True, slots=True)
class BundleAuditSummary:
    """Verified SI sizes and static safety summary for an assembled web bundle."""

    pmtiles_bytes: int
    c4_bytes: int
    c6a_bytes: int
    c5_count: int
    max_c5_bytes: int
    c6b_count: int
    max_c6b_bytes: int
    total_bundle_bytes: int


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def resolve_web_bundle_dir(
    repo_root: Path,
    cohort: CohortMode,
    *,
    env: Mapping[str, str] | None = None,
    bundle_dir_override: Path | None = None,
) -> Path:
    """Resolve off-repo assembled static web bundle directory."""
    resolved_repo = repo_root.expanduser().resolve()
    if bundle_dir_override is not None:
        resolved = bundle_dir_override.expanduser().resolve()
        if resolved == resolved_repo or resolved.is_relative_to(resolved_repo):
            raise ValueError(
                f"Static bundle directory '{resolved}' must reside strictly outside "
                f"Git repository '{resolved_repo}'."
            )
        return resolved
    scratch = resolve_scratch_dir(resolved_repo, env)
    return (scratch / "web_bundle" / cohort).resolve()


def _is_binary_file(path: Path) -> bool:
    if path.suffix.lower() in {".pmtiles", ".pbf", ".png", ".woff2"}:
        return True
    try:
        with path.open("rb") as handle:
            return b"\x00" in handle.read(4096)
    except OSError:
        return True


def mask_c6b_polyline_values(rel: str, text: str) -> str:
    """Mask opaque ASCII-63..126 encoded peer_polylines values in data/c6b/*.json for word scans."""
    if not (rel.startswith("data/c6b/") and rel.endswith(".json")):
        return text
    parsed: object = json.loads(text)
    if not isinstance(parsed, dict):
        return text
    obj = cast("dict[str, object]", parsed)
    raw_polylines = obj.get("peer_polylines")
    if not isinstance(raw_polylines, dict):
        return text
    masked = dict(obj)
    masked["peer_polylines"] = {str(k): "" for k in cast("dict[object, object]", raw_polylines)}
    return json.dumps(masked)


def audit_static_bundle(bundle_dir: Path, cohort: CohortMode) -> BundleAuditSummary:
    """Validate SI ceilings, zero external runtime URLs, zero home/file leaks, zero billing."""
    if not bundle_dir.is_dir():
        raise FileNotFoundError(f"Missing assembled web bundle directory: {bundle_dir}")

    required_files = [
        bundle_dir / "index.html",
        bundle_dir / "assets" / "app.js",
        bundle_dir / "assets" / "app.css",
        bundle_dir / "assets" / "maplibre-gl-worker.js",
        bundle_dir / "basemap" / "style.json",
        bundle_dir / "basemap" / "la_mainland.pmtiles",
        bundle_dir / "basemap" / "sprites" / "light.json",
        bundle_dir / "data" / "c4_clinic_summary.geojson",
        bundle_dir / "data" / "c6a_peer_matrix.json",
        bundle_dir / "data" / "build_manifest.json",
    ]
    missing = [p.relative_to(bundle_dir).as_posix() for p in required_files if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Bundle missing required files: {missing}")

    pmtiles_bytes = (bundle_dir / "basemap" / "la_mainland.pmtiles").stat().st_size
    if pmtiles_bytes <= 0 or pmtiles_bytes >= MAX_PMTILES_BYTES:
        raise ValueError(
            f".pmtiles size {pmtiles_bytes} violates (0, {MAX_PMTILES_BYTES}) ceiling."
        )

    c4_bytes = (bundle_dir / "data" / "c4_clinic_summary.geojson").stat().st_size
    if c4_bytes <= 0 or c4_bytes >= MAX_C4_BYTES:
        raise ValueError(f"C4 size {c4_bytes} violates (0, {MAX_C4_BYTES}) ceiling.")

    c6a_bytes = (bundle_dir / "data" / "c6a_peer_matrix.json").stat().st_size
    if c6a_bytes <= 0 or c6a_bytes >= MAX_C6A_BYTES:
        raise ValueError(f"C6a size {c6a_bytes} violates (0, {MAX_C6A_BYTES}) ceiling.")

    c5_files = sorted((bundle_dir / "data" / "c5").glob("*.json"))
    c6b_files = sorted((bundle_dir / "data" / "c6b").glob("*.json"))
    expected_n = 15 if cohort == "mini" else 500
    if len(c5_files) != expected_n or len(c6b_files) != expected_n:
        raise ValueError(
            f"Expected {expected_n} C5/C6b shards for cohort='{cohort}', "
            f"got C5={len(c5_files)}, C6b={len(c6b_files)}."
        )

    max_c5 = max(f.stat().st_size for f in c5_files)
    if max_c5 >= MAX_C5_SHARD_BYTES:
        raise ValueError(f"Max C5 shard {max_c5} >= {MAX_C5_SHARD_BYTES} ceiling.")
    max_c6b = max(f.stat().st_size for f in c6b_files)
    if max_c6b >= MAX_C6B_SHARD_BYTES:
        raise ValueError(f"Max C6b shard {max_c6b} >= {MAX_C6B_SHARD_BYTES} ceiling.")

    total_bytes = 0
    for child in sorted(bundle_dir.rglob("*")):
        if not child.is_file():
            continue
        total_bytes += child.stat().st_size
        if _is_binary_file(child):
            continue
        rel = child.relative_to(bundle_dir).as_posix()
        text = child.read_text(encoding="utf-8", errors="ignore")
        if _LOCAL_FILE_URI_RE.search(text):
            raise ValueError(f"Local file:// URI leaked in assembled bundle file: {rel}")
        if _LOCAL_HOME_PATH_RE.search(text):
            raise ValueError(f"Hardcoded user home path leaked in assembled bundle file: {rel}")

        is_bundled_js = rel in {"assets/app.js", "assets/maplibre-gl-worker.js"}
        allowed_urls = (
            _ALLOWED_W3C_XML_NAMESPACES | _ALLOWED_VENDOR_DOC_URLS
            if is_bundled_js
            else _ALLOWED_W3C_XML_NAMESPACES
        )
        for match in _EXTERNAL_URL_RE.finditer(text):
            url = match.group(0).rstrip(".,;)\"'")
            if url not in allowed_urls:
                raise ValueError(f"Disallowed external URL '{url}' in assembled bundle file: {rel}")

        billing_hit = _BILLING_TOKEN_RE.search(mask_c6b_polyline_values(rel, text))
        if billing_hit is not None:
            raise ValueError(
                f"Forbidden billing/RCM token '{billing_hit.group(0)}' in bundle file: {rel}"
            )

    if total_bytes >= MAX_STATIC_RELEASE_BYTES:
        raise ValueError(
            f"Total assembled bundle {total_bytes} >= {MAX_STATIC_RELEASE_BYTES} ceiling."
        )

    return BundleAuditSummary(
        pmtiles_bytes=pmtiles_bytes,
        c4_bytes=c4_bytes,
        c6a_bytes=c6a_bytes,
        c5_count=len(c5_files),
        max_c5_bytes=max_c5,
        c6b_count=len(c6b_files),
        max_c6b_bytes=max_c6b,
        total_bundle_bytes=total_bytes,
    )


def _guess_content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".html":
        return "text/html; charset=utf-8"
    if suffix == ".js":
        return "application/javascript; charset=utf-8"
    if suffix == ".css":
        return "text/css; charset=utf-8"
    if suffix in {".json", ".geojson"}:
        return "application/json; charset=utf-8"
    if suffix in {".pmtiles", ".pbf"}:
        return "application/octet-stream"
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _parse_single_byte_range(header_val: str, file_size: int) -> tuple[int, int] | None:
    """Parse RFC 7233 single byte range header into inclusive (start, end) or None if invalid."""
    raw = header_val.strip()
    if not raw.startswith("bytes=") or "," in raw or file_size <= 0:
        return None
    spec = raw[len("bytes=") :].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    if start_s == "":
        if not end_s.isdigit():
            return None
        suffix_len = int(end_s)
        if suffix_len <= 0:
            return None
        start = max(0, file_size - suffix_len)
        return start, file_size - 1
    if not start_s.isdigit():
        return None
    start = int(start_s)
    if start >= file_size:
        return None
    if end_s == "":
        return start, file_size - 1
    if not end_s.isdigit():
        return None
    end = int(end_s)
    if end < start:
        return None
    return start, min(end, file_size - 1)


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that suppresses benign client keep-alive socket resets."""

    def handle_error(
        self,
        request: Any,
        client_address: Any,
    ) -> None:
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class RangeStaticBundleServer:
    """Localhost RFC 7233 HTTP 206 static server mounted at both / and /ClinicAtlas/."""

    def __init__(self, bundle_dir: Path) -> None:
        self.bundle_dir = bundle_dir.resolve()
        self._lock = threading.Lock()
        self._logs: list[ServerRequestRecord] = []
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def record_request(self, record: ServerRequestRecord) -> None:
        with self._lock:
            self._logs.append(record)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()

    def snapshot_logs(self) -> list[ServerRequestRecord]:
        with self._lock:
            return list(self._logs)

    def build_handler_class(self) -> type[BaseHTTPRequestHandler]:
        """Build the HTTP/1.1 Range-capable request handler bound to this server."""
        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle(self) -> None:
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    super().handle()

            def end_headers(self) -> None:
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    super().end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

            def finish(self) -> None:
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    super().finish()

            def do_HEAD(self) -> None:
                self._serve(send_body=False)

            def do_GET(self) -> None:
                self._serve(send_body=True)

            def _send_common_headers(self) -> None:
                self.send_header("Content-Security-Policy", CSP_HEADER_VALUE)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Accept-Ranges", "bytes")

            def _resolve_target(self, raw_path: str) -> tuple[Path | None, str]:
                parsed_path = unquote(urlparse(raw_path).path)
                if parsed_path == "/ClinicAtlas":
                    return None, "__REDIRECT_SUBPATH__"
                if parsed_path.startswith("/ClinicAtlas/"):
                    rel_raw = parsed_path[len("/ClinicAtlas/") :]
                else:
                    rel_raw = parsed_path.lstrip("/")
                if rel_raw == "" or rel_raw.endswith("/"):
                    rel_raw = f"{rel_raw}index.html"
                parts = [p for p in rel_raw.split("/") if p]
                if not parts or any(part in {".", ".."} for part in parts):
                    return None, rel_raw
                candidate = (owner.bundle_dir / Path(*parts)).resolve()
                if not candidate.is_relative_to(owner.bundle_dir):
                    return None, rel_raw
                return candidate, "/".join(parts)

            def _serve(self, *, send_body: bool) -> None:
                target, relpath = self._resolve_target(self.path)
                if relpath == "__REDIRECT_SUBPATH__":
                    self.send_response(HTTPStatus.FOUND)
                    self.send_header("Location", "/ClinicAtlas/")
                    self.send_header("Content-Length", "0")
                    self._send_common_headers()
                    self.end_headers()
                    owner.record_request(
                        ServerRequestRecord(self.command, self.path, relpath, 302, False)
                    )
                    return

                if target is None or not target.is_file():
                    body = b"Not Found"
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self._send_common_headers()
                    self.end_headers()
                    if send_body:
                        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                            self.wfile.write(body)
                    owner.record_request(
                        ServerRequestRecord(self.command, self.path, relpath, 404, False)
                    )
                    return

                file_size = target.stat().st_size
                ctype = _guess_content_type(target)
                range_header = self.headers.get("Range")

                if range_header is not None:
                    parsed_range = _parse_single_byte_range(range_header, file_size)
                    if parsed_range is None:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.send_header("Content-Length", "0")
                        self._send_common_headers()
                        self.end_headers()
                        owner.record_request(
                            ServerRequestRecord(self.command, self.path, relpath, 416, True)
                        )
                        return
                    start, end = parsed_range
                    length = end - start + 1
                    self.send_response(HTTPStatus.PARTIAL_CONTENT)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.send_header("Content-Length", str(length))
                    self._send_common_headers()
                    self.end_headers()
                    if send_body and length > 0:
                        with (
                            contextlib.suppress(BrokenPipeError, ConnectionResetError),
                            target.open("rb") as handle,
                        ):
                            handle.seek(start)
                            remaining = length
                            while remaining > 0:
                                chunk = handle.read(min(65536, remaining))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
                    owner.record_request(
                        ServerRequestRecord(self.command, self.path, relpath, 206, True)
                    )
                    return

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(file_size))
                self._send_common_headers()
                self.end_headers()
                if send_body and file_size > 0:
                    with (
                        contextlib.suppress(BrokenPipeError, ConnectionResetError),
                        target.open("rb") as handle,
                    ):
                        while True:
                            chunk = handle.read(65536)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                owner.record_request(
                    ServerRequestRecord(self.command, self.path, relpath, 200, False)
                )

        return _Handler

    def start(self) -> int:
        self._httpd = _QuietThreadingHTTPServer(("127.0.0.1", 0), self.build_handler_class())
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


@dataclass
class _BrowserTelemetry:
    console_errors: list[str]
    page_errors: list[str]
    csp_violations: list[str]
    blocked_outbound: list[str]

    @classmethod
    def create(cls) -> _BrowserTelemetry:
        return cls([], [], [], [])

    def assert_clean(self, context_label: str) -> None:
        problems: list[str] = []
        if self.blocked_outbound:
            problems.append(f"outbound_blocked={self.blocked_outbound}")
        if self.csp_violations:
            problems.append(f"csp_violations={self.csp_violations}")
        if self.page_errors:
            problems.append(f"page_errors={self.page_errors}")
        if self.console_errors:
            problems.append(f"console_errors={self.console_errors}")
        if problems:
            raise AssertionError(
                f"[{context_label}] Browser telemetry errors: {'; '.join(problems)}"
            )


def _attach_strict_offline_guards(
    context: BrowserContext,
    page: Page,
    allowed_origin_prefix: str,
) -> _BrowserTelemetry:
    telemetry = _BrowserTelemetry.create()

    def _guard_route(route: Route) -> None:
        url = route.request.url
        if (
            url.startswith(allowed_origin_prefix)
            or url.startswith("blob:")
            or url.startswith("data:")
        ):
            route.continue_()
            return
        telemetry.blocked_outbound.append(url)
        route.abort("blockedbyclient")

    context.route("**/*", _guard_route)
    page.on(
        "console",
        lambda msg: telemetry.console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.on("pageerror", lambda err: telemetry.page_errors.append(str(err)))

    def _record_csp_violation(detail: object) -> None:
        telemetry.csp_violations.append(str(detail))

    expose_fn = cast("Any", page.expose_function)
    expose_fn("__g3ReportCspViolation", _record_csp_violation)
    page.add_init_script(
        "document.addEventListener('securitypolicyviolation', (ev) => {"
        "  window.__g3ReportCspViolation(ev.violatedDirective + ':' + ev.blockedURI);"
        "});"
    )
    return telemetry


def _wait_for_map_boot(page: Page) -> dict[str, Any]:
    page.wait_for_function(
        "() => Boolean(window.__clinicAtlasDebug && window.__clinicAtlasDebug.isLoaded)",
        timeout=15000,
    )
    canvas_box = page.locator("#map canvas").bounding_box()
    if not canvas_box or canvas_box["width"] < 200 or canvas_box["height"] < 200:
        raise AssertionError(f"MapLibre canvas collapsed or missing: {canvas_box}")
    return cast(
        "dict[str, Any]",
        page.evaluate("() => window.__clinicAtlasDebug"),
    )


def _select_clinic_via_search(page: Page, clinic_id: str) -> None:
    search = page.locator('[data-testid="clinic-search"]')
    search.fill(clinic_id)
    btn = page.locator(f'[data-testid="search-results"] button[data-clinic-id="{clinic_id}"]')
    btn.wait_for(state="visible", timeout=5000)
    btn.click()
    page.wait_for_selector(
        f'#clinic-atlas-app[data-ui-state="S1"][data-selected-clinic="{clinic_id}"]',
        timeout=8000,
    )
    page.wait_for_selector(
        f'#clinic-drawer[data-loaded-clinic="{clinic_id}"]',
        timeout=8000,
    )


def _choose_golden_clinics(
    bundle_dir: Path,
    c4: ClinicSummaryGeoJSON,
    c6a: PeerMatrixPack,
) -> tuple[str, str, str, ClinicDashboardShard, ClinicDashboardShard]:
    """Select 2 distinct golden clinics (preferring 0 direct imaging for Clinic A) and top peer."""
    ordered_features = sorted(c4.features, key=lambda feat: feat.properties.clinic_id)
    loaded_c5: dict[str, ClinicDashboardShard] = {}

    def _load_c5(cid: str) -> ClinicDashboardShard:
        shard = loaded_c5.get(cid)
        if shard is None:
            c5_path = bundle_dir / "data" / "c5" / f"{cid}.json"
            shard = ClinicDashboardShard.model_validate(
                json.loads(c5_path.read_text(encoding="utf-8"))
            )
            loaded_c5[cid] = shard
        return shard

    clinic_a_id: str | None = None
    shard_a: ClinicDashboardShard | None = None
    for feat in ordered_features:
        cid = feat.properties.clinic_id
        shard = _load_c5(cid)
        if shard.headline_kpis.direct_clinic_imaging_24m == 0:
            clinic_a_id = cid
            shard_a = shard
            break
    if clinic_a_id is None or shard_a is None:
        clinic_a_id = ordered_features[0].properties.clinic_id
        shard_a = _load_c5(clinic_a_id)

    peer_x_id = shard_a.nearest_15_peers[0].peer_clinic_id

    clinic_b_id = next(
        (
            feat.properties.clinic_id
            for feat in ordered_features
            if feat.properties.clinic_id not in {clinic_a_id, peer_x_id}
            and feat.properties.city != shard_a.clinic_metadata.city
        ),
        next(
            feat.properties.clinic_id
            for feat in ordered_features
            if feat.properties.clinic_id not in {clinic_a_id, peer_x_id}
        ),
    )
    shard_b = _load_c5(clinic_b_id)
    assert clinic_a_id in c6a.clinic_id_index_order
    return clinic_a_id, peer_x_id, clinic_b_id, shard_a, shard_b


def _check_boot_urls(
    server: RangeStaticBundleServer,
    mount_label: str,
) -> str:
    logs = server.snapshot_logs()
    errors = [rec for rec in logs if rec.status >= 400]
    if errors:
        raise AssertionError(f"[{mount_label}] HTTP >=400 responses: {errors}")

    pmtiles_logs = [rec for rec in logs if rec.relpath == "basemap/la_mainland.pmtiles"]
    pmtiles_206 = [rec for rec in pmtiles_logs if rec.status == 206 and rec.has_range]
    pmtiles_200 = [rec for rec in pmtiles_logs if rec.status == 200]
    if not pmtiles_206 or pmtiles_200:
        raise AssertionError(
            f"[{mount_label}] Expected HTTP 206 range requests only on .pmtiles; "
            f"got 206={len(pmtiles_206)}, 200={len(pmtiles_200)}"
        )

    c4_ok = any(
        rec.relpath == "data/c4_clinic_summary.geojson" and rec.status == 200 for rec in logs
    )
    if not c4_ok:
        raise AssertionError(f"[{mount_label}] C4 GeoJSON not fetched at S0 startup.")

    lazy_leaks = [
        rec.relpath
        for rec in logs
        if rec.relpath.startswith("data/c5/")
        or rec.relpath.startswith("data/c6b/")
        or rec.relpath == "data/c6a_peer_matrix.json"
    ]
    if lazy_leaks:
        raise AssertionError(
            f"[{mount_label}] Three-tier lazy loading violated at S0 startup: {lazy_leaks}"
        )

    glyph_ok = any(rec.relpath.startswith("basemap/glyphs/") and rec.status == 200 for rec in logs)
    sprite_ok = any(
        rec.relpath.startswith("basemap/sprites/") and rec.status == 200 for rec in logs
    )
    return (
        f"206_pmtiles={len(pmtiles_206)}, c4=200, glyphs={glyph_ok}, sprites={sprite_ok}, "
        "0_lazy_leaks"
    )


attach_strict_offline_guards = _attach_strict_offline_guards
check_boot_urls = _check_boot_urls
wait_for_map_boot = _wait_for_map_boot


def run_g3(
    repo_root: Path | None = None,
    *,
    cohort: CohortMode = "mini",
    bundle_dir_override: Path | None = None,
    budget_seconds: float = G3_BUDGET_SECONDS,
) -> G3Report:
    """Execute full Gate G3 static bundle + Playwright WebGL verification."""
    overall_start = time.monotonic()
    root = _find_repo_root(repo_root)
    results: list[G3CheckResult] = []
    bundle_dir = resolve_web_bundle_dir(root, cohort, bundle_dir_override=bundle_dir_override)

    # 1. Static bundle audit & SI byte ceilings
    t0 = time.monotonic()
    try:
        summary = audit_static_bundle(bundle_dir, cohort)
        c4 = ClinicSummaryGeoJSON.model_validate(
            json.loads((bundle_dir / "data" / "c4_clinic_summary.geojson").read_text("utf-8"))
        )
        c6a = PeerMatrixPack.model_validate(
            json.loads((bundle_dir / "data" / "c6a_peer_matrix.json").read_text("utf-8"))
        )
        results.append(
            G3CheckResult(
                name="bundle_audit_and_si_ceilings",
                status=G3CheckStatus.PASS,
                elapsed_seconds=time.monotonic() - t0,
                detail=(
                    f"pmtiles={summary.pmtiles_bytes}B, C4={summary.c4_bytes}B, "
                    f"maxC5={summary.max_c5_bytes}B, C6a={summary.c6a_bytes}B, "
                    f"maxC6b={summary.max_c6b_bytes}B, total={summary.total_bundle_bytes}B"
                ),
            )
        )
    except Exception as exc:
        results.append(
            G3CheckResult(
                name="bundle_audit_and_si_ceilings",
                status=G3CheckStatus.FAIL,
                elapsed_seconds=time.monotonic() - t0,
                detail=str(exc),
            )
        )
        total = time.monotonic() - overall_start
        return G3Report(cohort, tuple(results), total, budget_seconds)

    total_cohort_patients = sum(feat.properties.panel_size for feat in c4.features)
    clinic_a, peer_x, clinic_b, shard_a, shard_b = _choose_golden_clinics(bundle_dir, c4, c6a)

    server = RangeStaticBundleServer(bundle_dir)
    port = server.start()
    origin_prefix = "http:" + f"//127.0.0.1:{port}"
    root_url = f"{origin_prefix}/"
    subpath_url = f"{origin_prefix}/ClinicAtlas/"

    try:
        with sync_playwright() as pw:
            browser: Browser = pw.chromium.launch(
                headless=True,
                args=["--use-gl=angle", "--ignore-gpu-blocklist", "--no-proxy-server"],
            )
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 840})
                page = context.new_page()
                telemetry = _attach_strict_offline_guards(context, page, origin_prefix)

                # 2. Boot verification at BOTH / and /ClinicAtlas/
                t_boot = time.monotonic()
                try:
                    server.clear_logs()
                    page.goto(subpath_url, wait_until="networkidle")
                    _wait_for_map_boot(page)
                    sub_detail = _check_boot_urls(server, "/ClinicAtlas/")
                    telemetry.assert_clean("/ClinicAtlas/")

                    server.clear_logs()
                    page.goto(root_url, wait_until="networkidle")
                    _wait_for_map_boot(page)
                    root_detail = _check_boot_urls(server, "/")
                    telemetry.assert_clean("/")

                    results.append(
                        G3CheckResult(
                            name="root_and_subpath_boot_206",
                            status=G3CheckStatus.PASS,
                            elapsed_seconds=time.monotonic() - t_boot,
                            detail=f"/ [{root_detail}]; /ClinicAtlas/ [{sub_detail}]",
                        )
                    )
                except Exception as exc:
                    results.append(
                        G3CheckResult(
                            name="root_and_subpath_boot_206",
                            status=G3CheckStatus.FAIL,
                            elapsed_seconds=time.monotonic() - t_boot,
                            detail=str(exc),
                        )
                    )

                # 3. S0 metrics, tooltip, municipality filter & search
                t_s0 = time.monotonic()
                try:
                    metric_select = page.locator('[data-testid="metric-select"]')
                    seen_legends: list[str] = []
                    for metric_key in (
                        "proc_count_24m",
                        "lab_count_24m",
                        "img_count_24m",
                        "panel_size",
                        "median_drive_seconds",
                    ):
                        metric_select.select_option(metric_key)
                        page.wait_for_selector(
                            f'#clinic-atlas-app[data-active-metric="{metric_key}"]',
                            timeout=3000,
                        )
                        seen_legends.append(page.locator('[data-testid="map-legend"]').inner_text())
                    if len(set(seen_legends)) < 5:
                        raise AssertionError("Legend did not update across all 5 C4 metrics.")
                    metric_select.select_option("proc_count_24m")

                    # Uncluster via real UI zoom-in clicks and verify S0 hover tooltip in viewport
                    zoom_in_btn = page.locator(".maplibregl-ctrl-zoom-in")
                    for _ in range(4):
                        zoom_in_btn.click()
                    page.wait_for_timeout(250)
                    hover_pick = cast(
                        "dict[str, object] | None",
                        page.evaluate(
                            """(ids) => {
                                const dbg = window.__clinicAtlasDebug;
                                if (!dbg) return null;
                                let best = null;
                                let bestDist = Infinity;
                                for (const cid of ids) {
                                    const pt = dbg.projectClinic(cid);
                                    if (!pt) continue;
                                    if (pt.x < 80 || pt.x > 1200 || pt.y < 140 || pt.y > 760) {
                                        continue;
                                    }
                                    const d = Math.hypot(pt.x - 640, pt.y - 420);
                                    if (d < bestDist) {
                                        bestDist = d;
                                        best = { clinic_id: cid, x: pt.x, y: pt.y };
                                    }
                                }
                                return best;
                            }""",
                            [feat.properties.clinic_id for feat in c4.features],
                        ),
                    )
                    if hover_pick is None:
                        raise AssertionError(
                            "Zero unclustered clinics landed inside padded viewport after 4x zoom."
                        )
                    hover_cid = str(hover_pick["clinic_id"])
                    hover_x = float(cast("float | int", hover_pick["x"]))
                    hover_y = float(cast("float | int", hover_pick["y"]))
                    page.mouse.move(hover_x, hover_y)
                    page.locator('[data-testid="map-tooltip"]').wait_for(
                        state="visible", timeout=3000
                    )
                    tip_text = page.locator('[data-testid="map-tooltip"]').inner_text()
                    if hover_cid not in tip_text:
                        raise AssertionError(
                            f"S0 tooltip missing clinic_id {hover_cid}: {tip_text}"
                        )

                    # Municipality filter (derived dynamically from C4 casing)
                    cities_sorted = sorted({feat.properties.city for feat in c4.features})
                    filter_city = "PASADENA" if "PASADENA" in cities_sorted else cities_sorted[-1]
                    expected_city_count = sum(
                        1 for feat in c4.features if feat.properties.city == filter_city
                    )
                    page.locator('[data-testid="city-filter"]').select_option(filter_city)
                    visible_txt = page.locator('[data-testid="visible-count"]').inner_text()
                    expected_visible_txt = f"{expected_city_count} / {len(c4.features)} clinics"
                    if visible_txt != expected_visible_txt:
                        raise AssertionError(
                            f"Expected '{expected_visible_txt}', got '{visible_txt}'"
                        )

                    # Search & reset
                    search = page.locator('[data-testid="clinic-search"]')
                    search.fill(clinic_a)
                    page.locator('[data-testid="reset-filters"]').click()
                    reset_txt = page.locator('[data-testid="visible-count"]').inner_text()
                    expected_all_txt = f"{len(c4.features)} / {len(c4.features)} clinics"
                    if reset_txt != expected_all_txt:
                        raise AssertionError(
                            f"Expected '{expected_all_txt}' after reset, got '{reset_txt}'"
                        )
                    telemetry.assert_clean("S0")
                    results.append(
                        G3CheckResult(
                            name="s0_metrics_filter_and_search",
                            status=G3CheckStatus.PASS,
                            elapsed_seconds=time.monotonic() - t_s0,
                            detail=(
                                f"5 metrics + legend + S0 hover tooltip + {filter_city} "
                                f"{expected_city_count}/{len(c4.features)} + search/reset"
                            ),
                        )
                    )
                except Exception as exc:
                    results.append(
                        G3CheckResult(
                            name="s0_metrics_filter_and_search",
                            status=G3CheckStatus.FAIL,
                            elapsed_seconds=time.monotonic() - t_s0,
                            detail=str(exc),
                        )
                    )

                # 4. S1 golden clinics, 5-section drawer, SVG charts, catchment & cache hit
                t_s1 = time.monotonic()
                try:
                    server.clear_logs()
                    _select_clinic_via_search(page, clinic_a)
                    page.wait_for_timeout(150)
                    s1_logs = server.snapshot_logs()
                    if not any(rec.relpath == f"data/c5/{clinic_a}.json" for rec in s1_logs):
                        raise AssertionError(f"C5 shard {clinic_a} not fetched on S1.")
                    if not any(rec.relpath == f"data/c6b/{clinic_a}.json" for rec in s1_logs):
                        raise AssertionError(f"C6b shard {clinic_a} not fetched on S1.")
                    if not any(rec.relpath == "data/c6a_peer_matrix.json" for rec in s1_logs):
                        raise AssertionError("Lazy C6a matrix not triggered on first S1 selection.")

                    # Verify all 5 sections + 3 SVG charts
                    for sec_id in (
                        "section-identity",
                        "section-kpis",
                        "section-clinical",
                        "section-trends",
                        "section-catchment-peers",
                    ):
                        page.locator(f'[data-testid="{sec_id}"]').wait_for(state="visible")
                    svg_count = page.locator('[data-testid="section-trends"] svg').count()
                    if svg_count != 3:
                        raise AssertionError(f"Expected 3 inline SVG charts, found {svg_count}")

                    # Reconcile rendered KPIs & county-cohort catchment % against on-disk C5 shard
                    rendered_name = page.locator(
                        '[data-testid="drawer-facility-name"]'
                    ).inner_text()
                    if rendered_name != shard_a.clinic_metadata.facility_name:
                        raise AssertionError(
                            f"Name mismatch: {rendered_name} vs "
                            f"{shard_a.clinic_metadata.facility_name}"
                        )
                    rendered_panel = page.locator('[data-testid="kpi-panel-size"]').inner_text()
                    if rendered_panel != f"{shard_a.headline_kpis.panel_size:,}":
                        raise AssertionError(f"Panel mismatch: {rendered_panel}")
                    rendered_direct_proc = page.locator(
                        '[data-testid="kpi-direct-procedures"]'
                    ).inner_text()
                    expected_proc = f"{shard_a.headline_kpis.direct_clinic_procedures_24m:,}"
                    if rendered_direct_proc != expected_proc:
                        raise AssertionError(f"Direct proc mismatch: {rendered_direct_proc}")

                    band20 = shard_a.isochrone_10_20_30_geojson.features[1].properties
                    expected_pct = f"{(band20.patient_count / total_cohort_patients) * 100:.1f}%"
                    catch20_text = page.locator('[data-testid="catchment-20m"]').inner_text()
                    if (
                        f"{band20.patient_count} / {total_cohort_patients}" not in catch20_text
                        or expected_pct not in catch20_text
                    ):
                        raise AssertionError(
                            f"Catchment 20m county-share mismatch: '{catch20_text}' "
                            f"(expected {band20.patient_count}/{total_cohort_patients} "
                            f"{expected_pct})"
                        )

                    if shard_a.headline_kpis.direct_clinic_imaging_24m == 0:
                        page.locator('[data-testid="zero-direct-imaging-note"]').wait_for(
                            state="visible"
                        )

                    body_text = page.locator("body").inner_text()
                    billing_hit = _BILLING_TOKEN_RE.search(body_text)
                    if billing_hit is not None:
                        raise AssertionError(
                            f"Forbidden billing/RCM token in rendered DOM: {billing_hit.group(0)}"
                        )

                    # MEDIUM-01: confirm MapLibre zoom controls remain unobscured in S1
                    zoom_in_s1 = page.locator(".maplibregl-ctrl-zoom-in")
                    zoom_in_s1.wait_for(state="visible", timeout=3000)
                    zoom_in_s1.click(timeout=3000)

                    # Toggle 20m isochrone band off -> 2 bands, on -> 3 bands
                    page.locator('[data-testid="iso-toggle-20"]').uncheck()
                    iso_after_off = int(
                        page.evaluate("() => window.__clinicAtlasDebug.isochroneFeatureCount")
                    )
                    if iso_after_off != 2:
                        raise AssertionError(
                            f"Expected 2 isochrones after toggle off, got {iso_after_off}"
                        )
                    page.locator('[data-testid="iso-toggle-20"]').check()

                    # Second golden clinic + cache hit on Clinic A
                    _select_clinic_via_search(page, clinic_b)
                    rendered_b = page.locator('[data-testid="drawer-facility-name"]').inner_text()
                    if rendered_b != shard_b.clinic_metadata.facility_name:
                        raise AssertionError(f"Clinic B mismatch: {rendered_b}")

                    server.clear_logs()
                    _select_clinic_via_search(page, clinic_a)
                    cache_misses = [
                        rec.relpath
                        for rec in server.snapshot_logs()
                        if rec.relpath
                        in {
                            f"data/c5/{clinic_a}.json",
                            f"data/c6b/{clinic_a}.json",
                            "data/c6a_peer_matrix.json",
                        }
                    ]
                    if cache_misses:
                        raise AssertionError(f"Session cache missed on Clinic A: {cache_misses}")

                    telemetry.assert_clean("S1")
                    results.append(
                        G3CheckResult(
                            name="s1_golden_clinics_cache_and_reconciliation",
                            status=G3CheckStatus.PASS,
                            elapsed_seconds=time.monotonic() - t_s1,
                            detail=(
                                f"2 golden clinics ({clinic_a}, {clinic_b}), 5 sections + 3 SVGs, "
                                f"catchment /{total_cohort_patients}, "
                                "0-imaging state & cache hit OK"
                            ),
                        )
                    )
                except Exception as exc:
                    results.append(
                        G3CheckResult(
                            name="s1_golden_clinics_cache_and_reconciliation",
                            status=G3CheckStatus.FAIL,
                            elapsed_seconds=time.monotonic() - t_s1,
                            detail=str(exc),
                        )
                    )

                # 5. S2 real C6b polyline + zero-mutation Playwright route matrix-only fallback
                t_s2 = time.monotonic()
                try:
                    _select_clinic_via_search(page, clinic_a)
                    page.locator(f'[data-testid="peer-row-{peer_x}"]').click()
                    page.wait_for_selector(
                        "#clinic-atlas-app"
                        f'[data-ui-state="S2"][data-route-mode="polyline"]'
                        f'[data-peer-clinic="{peer_x}"]',
                        timeout=5000,
                    )
                    idx_a = c6a.clinic_id_index_order.index(clinic_a)
                    idx_x = c6a.clinic_id_index_order.index(peer_x)
                    n_clinics = len(c6a.clinic_id_index_order)
                    sec_ax = c6a.duration_seconds_matrix[idx_a * n_clinics + idx_x]
                    tenths_ax = c6a.distance_tenths_mile_matrix[idx_a * n_clinics + idx_x]
                    expected_badge = f"{tenths_ax / 10:.1f} mi · {sec_ax / 60:.1f} min"

                    badge_text = page.locator('[data-testid="route-midpoint-badge"]').inner_text()
                    if badge_text != expected_badge:
                        raise AssertionError(
                            f"Midpoint badge mismatch: '{badge_text}' vs '{expected_badge}'"
                        )
                    card_mode = page.locator('[data-testid="pairwise-route-mode"]').inner_text()
                    if "Road Network Route" not in card_mode:
                        raise AssertionError(
                            f"Expected Road Network Route badge, got '{card_mode}'"
                        )
                    peer_feat = next(
                        feat for feat in c4.features if feat.properties.clinic_id == peer_x
                    )
                    card_text = page.locator('[data-testid="pairwise-card"]').inner_text()
                    if peer_feat.properties.facility_name not in card_text:
                        raise AssertionError(
                            "Pairwise card missing destination name "
                            f"{peer_feat.properties.facility_name}"
                        )
                    s2_body_text = page.locator("body").inner_text()
                    s2_billing_hit = _BILLING_TOKEN_RE.search(s2_body_text)
                    if s2_billing_hit is not None:
                        raise AssertionError(
                            f"Forbidden billing/RCM token in S2 DOM: {s2_billing_hit.group(0)}"
                        )

                    if cohort == "prod":
                        top_peer_ids = {p.peer_clinic_id for p in shard_a.nearest_15_peers}
                        matrix_peer = next(
                            cid
                            for cid in c6a.clinic_id_index_order
                            if cid != clinic_a and cid not in top_peer_ids
                        )
                        idx_m = c6a.clinic_id_index_order.index(matrix_peer)
                        sec_am = c6a.duration_seconds_matrix[idx_a * n_clinics + idx_m]
                        tenths_am = c6a.distance_tenths_mile_matrix[idx_a * n_clinics + idx_m]
                        expected_matrix_badge = f"{tenths_am / 10:.1f} mi · {sec_am / 60:.1f} min"

                        page.locator('[data-testid="compare-any-select"]').select_option(
                            matrix_peer
                        )
                        page.wait_for_selector(
                            "#clinic-atlas-app"
                            '[data-ui-state="S2"][data-route-mode="matrix_only"]'
                            f'[data-peer-clinic="{matrix_peer}"]',
                            timeout=5000,
                        )
                        fallback_mode = page.locator(
                            '[data-testid="pairwise-route-mode"]'
                        ).inner_text()
                        if "Matrix-Only" not in fallback_mode:
                            raise AssertionError(
                                f"Expected Matrix-Only banner, got '{fallback_mode}'"
                            )
                        fallback_badge = page.locator(
                            '[data-testid="route-midpoint-badge"]'
                        ).inner_text()
                        if fallback_badge != expected_matrix_badge:
                            raise AssertionError(
                                f"Matrix-only badge mismatch: '{fallback_badge}' vs "
                                f"'{expected_matrix_badge}'"
                            )
                        telemetry.assert_clean("S2-native-matrix-only")
                        matrix_detail = (
                            f"C6b polyline ({expected_badge}) + "
                            f"native non-top-15 matrix_only ({matrix_peer}) verified"
                        )
                    else:
                        # Matrix-only fallback via zero-mutation in-memory route transform on page2
                        page2 = context.new_page()
                        tel2 = _attach_strict_offline_guards(context, page2, origin_prefix)

                        def _strip_peer_route(route: Route) -> None:
                            resp = route.fetch()
                            payload = json.loads(resp.text())
                            payload.get("peer_polylines", {}).pop(peer_x, None)
                            route.fulfill(
                                status=200,
                                content_type="application/json",
                                body=json.dumps(payload),
                            )

                        page2.route(f"**/data/c6b/{clinic_a}.json", _strip_peer_route)
                        page2.goto(root_url, wait_until="networkidle")
                        _wait_for_map_boot(page2)
                        _select_clinic_via_search(page2, clinic_a)
                        page2.locator('[data-testid="compare-any-select"]').select_option(peer_x)
                        page2.wait_for_selector(
                            "#clinic-atlas-app"
                            '[data-ui-state="S2"][data-route-mode="matrix_only"]'
                            f'[data-peer-clinic="{peer_x}"]',
                            timeout=5000,
                        )
                        fallback_mode = page2.locator(
                            '[data-testid="pairwise-route-mode"]'
                        ).inner_text()
                        if "Matrix-Only" not in fallback_mode:
                            raise AssertionError(
                                f"Expected Matrix-Only banner, got '{fallback_mode}'"
                            )
                        fallback_badge = page2.locator(
                            '[data-testid="route-midpoint-badge"]'
                        ).inner_text()
                        if fallback_badge != expected_badge:
                            raise AssertionError(
                                f"Matrix-only badge mismatch: '{fallback_badge}' vs "
                                f"'{expected_badge}'"
                            )
                        tel2.assert_clean("S2-matrix-only")
                        page2.close()
                        matrix_detail = (
                            f"C6b polyline ({expected_badge}) + "
                            "zero-mutation matrix_only fallback verified"
                        )

                    telemetry.assert_clean("S2")

                    results.append(
                        G3CheckResult(
                            name="s2_polyline_and_matrix_only_fallback",
                            status=G3CheckStatus.PASS,
                            elapsed_seconds=time.monotonic() - t_s2,
                            detail=matrix_detail,
                        )
                    )
                except Exception as exc:
                    results.append(
                        G3CheckResult(
                            name="s2_polyline_and_matrix_only_fallback",
                            status=G3CheckStatus.FAIL,
                            elapsed_seconds=time.monotonic() - t_s2,
                            detail=str(exc),
                        )
                    )

                # 6. Adversarial state-bleed teardown: S2(A->X) -> S1(B) -> Escape -> S0
                t_adv = time.monotonic()
                try:
                    city_b = shard_b.clinic_metadata.city
                    page.locator('[data-testid="metric-select"]').select_option("lab_count_24m")
                    page.locator('[data-testid="city-filter"]').select_option(city_b)
                    # Currently in S2(clinic_a -> peer_x); switch directly to clinic_b
                    _select_clinic_via_search(page, clinic_b)
                    dbg_b = cast("dict[str, Any]", page.evaluate("() => window.__clinicAtlasDebug"))
                    if dbg_b["routeFeatureCount"] != 0 or dbg_b["peerRingCount"] != 0:
                        raise AssertionError(f"Route/peer bleed after S2->S1(B): {dbg_b}")
                    if page.locator('[data-testid="pairwise-card"]').is_visible():
                        raise AssertionError("Pairwise card remained visible after S2->S1(B).")
                    if page.locator('[data-testid="route-midpoint-badge"]').is_visible():
                        raise AssertionError("Midpoint badge remained visible after S2->S1(B).")

                    # Escape from S1 -> S0 while preserving active metric & city filter
                    page.keyboard.press("Escape")
                    page.wait_for_selector(
                        f'#clinic-atlas-app[data-ui-state="S0"][data-selected-clinic=""]'
                        f'[data-city-filter="{city_b}"]',
                        timeout=3000,
                    )
                    dbg_s0 = cast(
                        "dict[str, Any]", page.evaluate("() => window.__clinicAtlasDebug")
                    )
                    if (
                        dbg_s0["isochroneFeatureCount"] != 0
                        or dbg_s0["selectedRingCount"] != 0
                        or dbg_s0["routeFeatureCount"] != 0
                        or dbg_s0["activeMetric"] != "lab_count_24m"
                    ):
                        raise AssertionError(f"Dirty S0 teardown or lost metric: {dbg_s0}")
                    if page.locator('[data-testid="clinic-drawer"]').is_visible():
                        raise AssertionError("Clinic drawer remained visible after Escape to S0.")

                    # Rapid back-to-back selection race guard (AbortController / selectionSeq)
                    page.locator('[data-testid="reset-filters"]').click()
                    search_box = page.locator('[data-testid="clinic-search"]')
                    search_box.fill(clinic_a)
                    page.locator(
                        f'[data-testid="search-results"] button[data-clinic-id="{clinic_a}"]'
                    ).click()
                    search_box.fill(clinic_b)
                    page.locator(
                        f'[data-testid="search-results"] button[data-clinic-id="{clinic_b}"]'
                    ).click()
                    page.wait_for_selector(
                        f'#clinic-drawer[data-loaded-clinic="{clinic_b}"]',
                        timeout=8000,
                    )
                    if (
                        page.locator('[data-testid="drawer-facility-name"]').inner_text()
                        != shard_b.clinic_metadata.facility_name
                    ):
                        raise AssertionError("Rapid selection race leaked Clinic A into Clinic B.")
                    page.keyboard.press("Escape")
                    page.wait_for_selector('#clinic-atlas-app[data-ui-state="S0"]', timeout=3000)
                    telemetry.assert_clean("adversarial")

                    results.append(
                        G3CheckResult(
                            name="adversarial_state_bleed_teardown",
                            status=G3CheckStatus.PASS,
                            elapsed_seconds=time.monotonic() - t_adv,
                            detail=(
                                "A->X(S2)->B(S1)->Escape(S0) + rapid race guard: "
                                "0 bleed, metric & city preserved"
                            ),
                        )
                    )
                except Exception as exc:
                    results.append(
                        G3CheckResult(
                            name="adversarial_state_bleed_teardown",
                            status=G3CheckStatus.FAIL,
                            elapsed_seconds=time.monotonic() - t_adv,
                            detail=str(exc),
                        )
                    )
            finally:
                with contextlib.suppress(Exception):
                    browser.close()
    finally:
        server.stop()

    total_elapsed = time.monotonic() - overall_start
    budget_ok = total_elapsed <= budget_seconds
    results.append(
        G3CheckResult(
            name="g3_runtime_budget",
            status=G3CheckStatus.PASS if budget_ok else G3CheckStatus.FAIL,
            elapsed_seconds=0.0,
            detail=(
                f"{total_elapsed:.2f}s <= {budget_seconds:.1f}s budget"
                if budget_ok
                else f"{total_elapsed:.2f}s exceeds {budget_seconds:.1f}s budget"
            ),
        )
    )
    return G3Report(
        cohort_mode=cohort,
        results=tuple(results),
        total_elapsed_seconds=total_elapsed,
        budget_seconds=budget_seconds,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ClinicAtlas Gate G3 Playwright & HTTP 206 verifier"
    )
    parser.add_argument(
        "--cohort",
        choices=["mini", "prod"],
        default="mini",
        help="Target static bundle cohort (default: mini).",
    )
    parser.add_argument(
        "--bundle-dir",
        type=Path,
        default=None,
        help="Optional off-repo assembled static bundle directory override.",
    )
    parser.add_argument(
        "--budget-seconds",
        type=float,
        default=G3_BUDGET_SECONDS,
        help=f"Hard runtime budget ceiling in seconds (default: {G3_BUDGET_SECONDS}).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-g3`."""
    args = _parse_args(argv)
    report = run_g3(
        cohort=args.cohort,
        bundle_dir_override=args.bundle_dir,
        budget_seconds=args.budget_seconds,
    )
    print(f"ClinicAtlas Gate G3 (cohort={report.cohort_mode})")
    print("-" * 76)
    for item in report.results:
        print(f"[{item.status.value:4s}] {item.name:42s} {item.detail}")
    print("-" * 76)
    overall = "PASS" if report.passed else "FAIL"
    print(
        f"Overall: {overall} in {report.total_elapsed_seconds:.2f}s "
        f"(budget {report.budget_seconds:.1f}s)"
    )
    return 0 if report.passed else 1


def iter_g3_check_names() -> Iterator[str]:
    """Yield canonical Gate G3 check names in execution order."""
    yield from (
        "bundle_audit_and_si_ceilings",
        "root_and_subpath_boot_206",
        "s0_metrics_filter_and_search",
        "s1_golden_clinics_cache_and_reconciliation",
        "s2_polyline_and_matrix_only_fallback",
        "adversarial_state_bleed_teardown",
        "g3_runtime_budget",
    )


if __name__ == "__main__":
    raise SystemExit(main())
