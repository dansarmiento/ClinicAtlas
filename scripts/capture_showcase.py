"""Deterministic offline Playwright showcase capture for ClinicAtlas portfolio assets.

Serves `$CLINIC_ATLAS_SCRATCH_DIR/web_bundle/prod/` over local 127.0.0.1 HTTP 206 range
serving at `/ClinicAtlas/` with all outbound internet blocked, and writes:
  - docs/assets/s0_overview.png      (1280x840)
  - docs/assets/s1_clinic_drawer.png (1280x840)
  - docs/assets/s2_peer_routing.png  (1280x840)
  - docs/assets/social_preview.png   (1280x640)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import struct
import time
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from playwright.sync_api import Browser, Page, ViewportSize, sync_playwright

from clinic_atlas.contracts import ClinicDashboardShard, ClinicSummaryGeoJSON
from clinic_atlas.gates.g3 import (
    RangeStaticBundleServer,
    attach_strict_offline_guards,
    resolve_web_bundle_dir,
    wait_for_map_boot,
)

MAX_IMAGE_BYTES: int = 600_000
MAX_TOTAL_BYTES: int = 2_000_000
MAIN_VIEWPORT: ViewportSize = {"width": 1280, "height": 840}
SOCIAL_VIEWPORT: ViewportSize = {"width": 1280, "height": 640}
CHROMIUM_WEBGL_ARGS: list[str] = [
    "--use-gl=angle",
    "--ignore-gpu-blocklist",
    "--no-proxy-server",
]


@dataclass(frozen=True, slots=True)
class ShowcaseSelection:
    """Deterministic flagship clinic and top-15 peer chosen for S1/S2 showcase."""

    clinic_id: str
    facility_name: str
    city: str
    panel_size: int
    total_imaging: int
    peer_clinic_id: str
    peer_facility_name: str
    peer_distance_miles: float
    peer_drive_minutes: float


@dataclass(frozen=True, slots=True)
class CapturedImageMeta:
    """Verified metadata for a single generated showcase PNG."""

    relpath: str
    width: int
    height: int
    size_bytes: int
    sha256: str


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _read_png_dimensions(png_path: Path) -> tuple[int, int]:
    header = png_path.read_bytes()[:24]
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError(f"{png_path} is not a valid PNG file.")
    width, height = struct.unpack(">II", header[16:24])
    return int(width), int(height)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _select_flagship_clinic_and_peer(bundle_dir: Path) -> ShowcaseSelection:
    """Deterministically pick a high-signal central Mainland LA clinic and clear peer route."""
    c4_path = bundle_dir / "data" / "c4_clinic_summary.geojson"
    c4 = ClinicSummaryGeoJSON.model_validate(json.loads(c4_path.read_text(encoding="utf-8")))

    candidates: list[tuple[tuple[int, int, int, int, str], ShowcaseSelection]] = []
    for feat in sorted(c4.features, key=lambda f: f.properties.clinic_id):
        props = feat.properties
        if not (33.85 <= props.snapped_lat <= 34.22 and -118.52 <= props.snapped_lon <= -118.05):
            continue
        c5_path = bundle_dir / "data" / "c5" / f"{props.clinic_id}.json"
        shard = ClinicDashboardShard.model_validate(json.loads(c5_path.read_text(encoding="utf-8")))
        hk = shard.headline_kpis
        total_imaging = hk.direct_clinic_imaging_24m + hk.downstream_hospital_imaging_24m
        if (
            total_imaging <= 0
            or hk.downstream_hospital_referrals_24m <= 0
            or hk.direct_clinic_procedures_24m <= 0
            or hk.direct_clinic_labs_24m <= 0
            or len(shard.nearest_15_peers) < 5
        ):
            continue

        # Prefer a top-15 peer 3.5-10.0 mi away so the S2 polyline and badge read cleanly.
        ranked_peers = sorted(
            shard.nearest_15_peers,
            key=lambda p: (
                0 if 35 <= p.drive_tenths_mile <= 100 else 1,
                abs((p.drive_tenths_mile / 10.0) - 6.0),
                p.peer_clinic_id,
            ),
        )
        chosen_peer = ranked_peers[0]
        score_key = (
            0 if hk.direct_clinic_imaging_24m > 0 else 1,
            -hk.panel_size,
            -total_imaging,
            -hk.direct_clinic_procedures_24m,
            props.clinic_id,
        )
        candidates.append(
            (
                score_key,
                ShowcaseSelection(
                    clinic_id=props.clinic_id,
                    facility_name=shard.clinic_metadata.facility_name,
                    city=shard.clinic_metadata.city,
                    panel_size=hk.panel_size,
                    total_imaging=total_imaging,
                    peer_clinic_id=chosen_peer.peer_clinic_id,
                    peer_facility_name=chosen_peer.facility_name,
                    peer_distance_miles=round(chosen_peer.drive_tenths_mile / 10.0, 1),
                    peer_drive_minutes=round(chosen_peer.drive_seconds / 60.0, 1),
                ),
            )
        )

    if not candidates:
        raise RuntimeError("No high-signal flagship clinic found in production C4/C5 bundle.")
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _wait_for_map_settle(page: Page, *, settle_ms: int = 900) -> dict[str, Any]:
    """Wait until MapLibre style/tiles are loaded, network is idle, and camera zoom stabilizes."""
    page.wait_for_load_state("networkidle")
    page.wait_for_function(
        "() => Boolean(window.__clinicAtlasDebug && window.__clinicAtlasDebug.isLoaded "
        "&& window.__clinicAtlasDebug.styleLoaded)",
        timeout=15000,
    )

    last_zoom: float | None = None
    stable_since = time.monotonic()
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        dbg = cast("dict[str, Any]", page.evaluate("() => window.__clinicAtlasDebug"))
        zoom = float(dbg.get("zoom", 0.0))
        if last_zoom is not None and abs(zoom - last_zoom) < 0.005:
            if (time.monotonic() - stable_since) * 1000.0 >= settle_ms:
                break
        else:
            last_zoom = zoom
            stable_since = time.monotonic()
        page.wait_for_timeout(120)

    # Flush two animation frames so WebGL canvas and DOM overlays finish painting.
    page.evaluate(
        "() => new Promise((resolve) => "
        "requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    status_hidden = page.locator("#status-banner").evaluate(
        "(el) => el.classList.contains('is-hidden')"
    )
    if not status_hidden:
        banner_text = page.locator("#status-banner").inner_text()
        raise AssertionError(f"Unexpected visible status banner before capture: {banner_text}")
    return cast("dict[str, Any]", page.evaluate("() => window.__clinicAtlasDebug"))


def _zoom_out_clicks(page: Page, clicks: int) -> None:
    """Click the MapLibre zoom-out button cleanly so concentric isochrones/routes frame well."""
    zoom_out_btn = page.locator("button.maplibregl-ctrl-zoom-out")
    zoom_out_btn.wait_for(state="visible", timeout=5000)
    for _ in range(clicks):
        zoom_out_btn.click()
        page.wait_for_timeout(320)


def _pan_map_canvas(page: Page, dx: int, dy: int) -> None:
    """Drag the open left map canvas by (dx, dy) pixels to center routes above bottom cards."""
    start_x, start_y = 400, 360
    page.mouse.move(start_x, start_y)
    page.mouse.down()
    page.mouse.move(start_x + dx, start_y + dy, steps=12)
    page.mouse.up()
    page.wait_for_timeout(350)


def _zoom_in_clicks(page: Page, clicks: int) -> None:
    """Click the MapLibre zoom-in button cleanly."""
    zoom_in_btn = page.locator("button.maplibregl-ctrl-zoom-in")
    zoom_in_btn.wait_for(state="visible", timeout=5000)
    for _ in range(clicks):
        zoom_in_btn.click()
        page.wait_for_timeout(320)


def _recompress_png_lossless(png_path: Path) -> None:
    """Losslessly recompress PNG IDAT chunks with zlib level=9 (zero extra deps)."""
    data = png_path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"{png_path} is not a valid PNG file.")
    pos = 8
    chunks: list[tuple[bytes, bytes]] = []
    idat_parts: list[bytes] = []
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        cdata = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IDAT":
            idat_parts.append(cdata)
        else:
            chunks.append((ctype, cdata))

    raw_scanlines = zlib.decompress(b"".join(idat_parts))
    recompressed = zlib.compress(raw_scanlines, level=9)

    def _pack_chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    out = bytearray(b"\x89PNG\r\n\x1a\n")
    idat_written = False
    for ctype, cdata in chunks:
        if ctype == b"IEND" and not idat_written:
            out.extend(_pack_chunk(b"IDAT", recompressed))
            idat_written = True
        out.extend(_pack_chunk(ctype, cdata))
    if len(out) < len(data):
        png_path.write_bytes(bytes(out))


def _verify_png(
    path: Path,
    repo_root: Path,
    expected_w: int,
    expected_h: int,
) -> CapturedImageMeta:
    _recompress_png_lossless(path)
    width, height = _read_png_dimensions(path)
    if (width, height) != (expected_w, expected_h):
        raise AssertionError(
            f"{path.name} dimensions {width}x{height} != expected {expected_w}x{expected_h}."
        )
    size_bytes = path.stat().st_size
    if size_bytes <= 0 or size_bytes >= MAX_IMAGE_BYTES:
        raise AssertionError(
            f"{path.name} size {size_bytes} B violates (0, {MAX_IMAGE_BYTES}) budget."
        )
    return CapturedImageMeta(
        relpath=path.relative_to(repo_root).as_posix(),
        width=width,
        height=height,
        size_bytes=size_bytes,
        sha256=_sha256_file(path),
    )


def capture_all(bundle_dir: Path, output_dir: Path, repo_root: Path) -> list[CapturedImageMeta]:
    """Capture S0, S1, S2 (1280x840) and social_preview (1280x640) strictly offline."""
    output_dir.mkdir(parents=True, exist_ok=True)
    selection = _select_flagship_clinic_and_peer(bundle_dir)
    print(
        f"Selected flagship clinic: {selection.clinic_id} ({selection.facility_name}, "
        f"{selection.city}; panel={selection.panel_size}, total_img={selection.total_imaging})"
    )
    print(
        f"Selected peer route:      {selection.peer_clinic_id} ({selection.peer_facility_name}; "
        f"{selection.peer_distance_miles:.1f} mi, {selection.peer_drive_minutes:.1f} min)"
    )

    server = RangeStaticBundleServer(bundle_dir)
    port = server.start()
    origin_prefix = "http:" + f"//127.0.0.1:{port}"
    subpath_url = f"{origin_prefix}/ClinicAtlas/"

    captured: list[CapturedImageMeta] = []
    try:
        with sync_playwright() as pw:
            browser: Browser = pw.chromium.launch(headless=True, args=CHROMIUM_WEBGL_ARGS)
            try:
                # 1-3: S0, S1, S2 at 1280x840
                context = browser.new_context(viewport=MAIN_VIEWPORT, device_scale_factor=1)
                page = context.new_page()
                telemetry = attach_strict_offline_guards(context, page, origin_prefix)

                page.goto(subpath_url, wait_until="domcontentloaded")
                wait_for_map_boot(page)
                dbg_s0 = _wait_for_map_settle(page, settle_ms=1000)
                if int(dbg_s0["clinicFeatureCount"]) != 500:
                    raise AssertionError(
                        f"Expected 500 clinics in S0, got {dbg_s0['clinicFeatureCount']}."
                    )
                telemetry.assert_clean("showcase-S0")
                s0_path = output_dir / "s0_overview.png"
                page.screenshot(path=str(s0_path), full_page=False)
                captured.append(_verify_png(s0_path, repo_root, 1280, 840))

                # S1: Open flagship clinic drawer + 10/20/30-min isochrones
                search_input = page.locator('[data-testid="clinic-search"]')
                search_input.fill(selection.clinic_id)
                result_btn = page.locator(
                    f'[data-testid="search-results"] button[data-clinic-id="{selection.clinic_id}"]'
                )
                result_btn.wait_for(state="visible", timeout=5000)
                result_btn.click()
                page.wait_for_selector(
                    f'#clinic-atlas-app[data-ui-state="S1"]'
                    f'[data-selected-clinic="{selection.clinic_id}"]',
                    timeout=8000,
                )
                page.wait_for_selector(
                    f'#clinic-drawer[data-loaded-clinic="{selection.clinic_id}"]',
                    timeout=8000,
                )
                # Clear search box so the dropdown list does not occlude the map canvas.
                search_input.fill("")
                search_input.blur()
                _wait_for_map_settle(page, settle_ms=800)
                # Zoom out 3 steps so all three 10/20/30-min Valhalla isochrones frame cleanly.
                _zoom_out_clicks(page, 3)
                dbg_s1 = _wait_for_map_settle(page, settle_ms=1000)
                if int(dbg_s1["isochroneFeatureCount"]) != 3:
                    got_iso = dbg_s1["isochroneFeatureCount"]
                    raise AssertionError(f"Expected 3 isochrone contours in S1, got {got_iso}.")
                telemetry.assert_clean("showcase-S1")
                s1_path = output_dir / "s1_clinic_drawer.png"
                page.screenshot(path=str(s1_path), full_page=False)
                captured.append(_verify_png(s1_path, repo_root, 1280, 840))

                # S2: Click selected top-15 peer to render decoded Valhalla polyline + badge + card
                peer_btn = page.locator(f'[data-testid="peer-row-{selection.peer_clinic_id}"]')
                peer_btn.scroll_into_view_if_needed()
                peer_btn.click()
                page.wait_for_selector(
                    f'#clinic-atlas-app[data-ui-state="S2"]'
                    f'[data-peer-clinic="{selection.peer_clinic_id}"]'
                    f'[data-route-mode="polyline"]',
                    timeout=8000,
                )
                page.locator("#pairwise-card").wait_for(state="visible", timeout=5000)
                page.locator("#route-midpoint-badge").wait_for(state="visible", timeout=5000)
                # Frame the full road polyline + midpoint badge unobstructed above the bottom card.
                _zoom_in_clicks(page, 1)
                _pan_map_canvas(page, dx=-20, dy=-230)
                dbg_s2 = _wait_for_map_settle(page, settle_ms=1000)
                if int(dbg_s2["routeFeatureCount"]) != 1:
                    raise AssertionError(
                        f"Expected 1 route polyline in S2, got {dbg_s2['routeFeatureCount']}."
                    )
                telemetry.assert_clean("showcase-S2")
                s2_path = output_dir / "s2_peer_routing.png"
                page.screenshot(path=str(s2_path), full_page=False)
                captured.append(_verify_png(s2_path, repo_root, 1280, 840))
                context.close()

                # 4: GitHub repository social preview at 1280x640
                social_ctx = browser.new_context(viewport=SOCIAL_VIEWPORT, device_scale_factor=1)
                social_page = social_ctx.new_page()
                social_telemetry = attach_strict_offline_guards(
                    social_ctx, social_page, origin_prefix
                )
                social_page.goto(subpath_url, wait_until="domcontentloaded")
                wait_for_map_boot(social_page)
                dbg_social_boot = _wait_for_map_settle(social_page, settle_ms=800)
                if int(dbg_social_boot["clinicFeatureCount"]) != 500:
                    raise AssertionError(
                        f"Expected 500 clinics in social preview, "
                        f"got {dbg_social_boot['clinicFeatureCount']}."
                    )
                # Zoom in 1 step so the 2:1 viewport sits cleanly inside the PMTiles E/W bounds.
                _zoom_in_clicks(social_page, 1)
                _wait_for_map_settle(social_page, settle_ms=1000)
                social_telemetry.assert_clean("showcase-social")
                social_path = output_dir / "social_preview.png"
                social_page.screenshot(path=str(social_path), full_page=False)
                captured.append(_verify_png(social_path, repo_root, 1280, 640))
                social_ctx.close()
            finally:
                with contextlib.suppress(Exception):
                    browser.close()
    finally:
        server.stop()

    total_bytes = sum(item.size_bytes for item in captured)
    if total_bytes >= MAX_TOTAL_BYTES:
        raise AssertionError(
            f"Total showcase PNG bytes {total_bytes} >= {MAX_TOTAL_BYTES} ceiling."
        )
    return captured


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministically capture ClinicAtlas S0/S1/S2 & social preview PNGs offline."
    )
    parser.add_argument(
        "--bundle-dir",
        type=Path,
        default=None,
        help="Optional off-repo assembled prod bundle path override.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory for showcase PNGs (default: docs/assets).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_root = _repo_root()
    bundle_dir = resolve_web_bundle_dir(
        repo_root,
        "prod",
        bundle_dir_override=args.bundle_dir,
    )
    output_dir = (
        args.output_dir.resolve()
        if args.output_dir is not None
        else (repo_root / "docs" / "assets")
    )

    items = capture_all(bundle_dir, output_dir, repo_root)
    total_bytes = sum(item.size_bytes for item in items)
    print("-" * 76)
    for item in items:
        print(
            f"[PASS] {item.relpath:34s} {item.width}x{item.height}  "
            f"{item.size_bytes:7d} B  sha256={item.sha256[:16]}..."
        )
    print("-" * 76)
    print(f"Total: {len(items)} PNGs, {total_bytes:,} B (< {MAX_TOTAL_BYTES:,} B budget)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
