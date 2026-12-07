"""Fast hermetic unit tests for Gate G3 HTTP 206 Range server, CSP, and bundle audit."""

from __future__ import annotations

import io
import json
import socket
import struct
import time
from http.client import HTTPResponse
from pathlib import Path
from typing import Any

import pytest

from clinic_atlas.gates.g3 import (
    CSP_HEADER_VALUE,
    G3_BUDGET_SECONDS,
    G3CheckResult,
    G3CheckStatus,
    G3Report,
    RangeStaticBundleServer,
    audit_static_bundle,
    resolve_web_bundle_dir,
)


class _InMemoryWireSocket:
    """Minimal socket adapter for testing BaseHTTPRequestHandler over BytesIO."""

    def __init__(self, request_bytes: bytes) -> None:
        self._rfile = io.BytesIO(request_bytes)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *_args: object, **_kwargs: object) -> io.BytesIO:
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def close(self) -> None:
        return

    def parse_response(self) -> tuple[int, dict[str, str], bytes]:
        raw = self._wfile.getvalue()

        class _RespSock:
            def __init__(self, data: bytes) -> None:
                self._buf = io.BytesIO(data)

            def makefile(self, *_args: object, **_kwargs: object) -> io.BytesIO:
                return self._buf

        resp = HTTPResponse(_RespSock(raw))  # type: ignore[arg-type]
        resp.begin()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        body = resp.read()
        return resp.status, headers, body


def _dispatch_wire_request(
    handler_cls: type[Any],
    raw_http: bytes,
) -> tuple[int, dict[str, str], bytes]:
    sock = _InMemoryWireSocket(raw_http)
    handler_cls(sock, ("127.0.0.1", 0), None)
    return sock.parse_response()


def _write_minimal_bundle(bundle_dir: Path) -> None:
    (bundle_dir / "assets").mkdir(parents=True)
    (bundle_dir / "basemap" / "sprites").mkdir(parents=True)
    (bundle_dir / "basemap" / "glyphs" / "Noto Sans Regular").mkdir(parents=True)
    (bundle_dir / "data" / "c5").mkdir(parents=True)
    (bundle_dir / "data" / "c6b").mkdir(parents=True)

    (bundle_dir / "index.html").write_text("<!doctype html><html></html>\n", encoding="utf-8")
    (bundle_dir / "assets" / "app.js").write_text("console.log('ok');\n", encoding="utf-8")
    (bundle_dir / "assets" / "app.css").write_text("body { margin: 0; }\n", encoding="utf-8")
    (bundle_dir / "assets" / "maplibre-gl-worker.js").write_text("self;\n", encoding="utf-8")
    (bundle_dir / "basemap" / "style.json").write_text('{"version":8}\n', encoding="utf-8")
    (bundle_dir / "basemap" / "la_mainland.pmtiles").write_bytes(b"PMTILES_0123456789")
    (bundle_dir / "basemap" / "sprites" / "light.json").write_text("{}\n", encoding="utf-8")
    (bundle_dir / "data" / "c4_clinic_summary.geojson").write_text(
        '{"type":"FeatureCollection","features":[]}\n', encoding="utf-8"
    )
    (bundle_dir / "data" / "c6a_peer_matrix.json").write_text("{}\n", encoding="utf-8")
    (bundle_dir / "data" / "build_manifest.json").write_text("{}\n", encoding="utf-8")

    for i in range(15):
        cid = f"6300000{i:02d}"
        (bundle_dir / "data" / "c5" / f"{cid}.json").write_text(
            json.dumps({"clinic_id": cid}), encoding="utf-8"
        )
        (bundle_dir / "data" / "c6b" / f"{cid}.json").write_text(
            json.dumps({"origin_clinic_id": cid}), encoding="utf-8"
        )


def test_range_server_206_subpath_redirect_and_csp(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    _write_minimal_bundle(bundle)

    server = RangeStaticBundleServer(bundle)
    handler_cls = server.build_handler_class()

    # Root & subpath index with strict CSP headers
    for path in ("/", "/ClinicAtlas/"):
        status, headers, body = _dispatch_wire_request(
            handler_cls,
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode(),
        )
        assert status == 200
        assert headers["content-security-policy"] == CSP_HEADER_VALUE
        assert headers["accept-ranges"] == "bytes"
        assert b"<!doctype html>" in body

    # /ClinicAtlas without trailing slash redirects to /ClinicAtlas/
    status, headers, _ = _dispatch_wire_request(
        handler_cls,
        b"GET /ClinicAtlas HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
    )
    assert status == 302
    assert headers["location"] == "/ClinicAtlas/"

    # RFC 7233 partial content on .pmtiles via /ClinicAtlas/
    status, headers, body = _dispatch_wire_request(
        handler_cls,
        b"GET /ClinicAtlas/basemap/la_mainland.pmtiles HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\nRange: bytes=0-7\r\nConnection: close\r\n\r\n",
    )
    assert status == 206
    assert headers["content-range"] == "bytes 0-7/18"
    assert body == b"PMTILES_"

    # Unsatisfiable range returns 416
    status, headers, _ = _dispatch_wire_request(
        handler_cls,
        b"GET /basemap/la_mainland.pmtiles HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\nRange: bytes=999-1000\r\nConnection: close\r\n\r\n",
    )
    assert status == 416
    assert headers["content-range"] == "bytes */18"

    # Path traversal rejected with 404
    status, _, _ = _dispatch_wire_request(
        handler_cls,
        b"GET /../pyproject.toml HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
    )
    assert status == 404


def test_audit_static_bundle_enforces_ceilings_hygiene_and_budget(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    _write_minimal_bundle(bundle)

    summary = audit_static_bundle(bundle, "mini")
    assert summary.c5_count == 15
    assert summary.c6b_count == 15
    assert summary.pmtiles_bytes == 18

    # External URL in index.html must fail
    index_path = bundle / "index.html"
    orig_index = index_path.read_text(encoding="utf-8")
    index_path.write_text("<script src='https:" + "//cdn.example/x.js'></script>", encoding="utf-8")
    with pytest.raises(ValueError, match="Disallowed external URL"):
        audit_static_bundle(bundle, "mini")
    index_path.write_text(orig_index, encoding="utf-8")

    # Billing token in data/ must fail
    c4_path = bundle / "data" / "c4_clinic_summary.geojson"
    orig_c4 = c4_path.read_text(encoding="utf-8")
    c4_path.write_text('{"copay": 10}', encoding="utf-8")
    with pytest.raises(ValueError, match="billing/RCM"):
        audit_static_bundle(bundle, "mini")
    c4_path.write_text(orig_c4, encoding="utf-8")

    # Local home path leak must fail
    css_path = bundle / "assets" / "app.css"
    css_path.write_text("/* /" + "Us" + "ers/alice/secret */\n", encoding="utf-8")
    with pytest.raises(ValueError, match="home path"):
        audit_static_bundle(bundle, "mini")

    # Off-repo check
    repo_root = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="strictly outside"):
        resolve_web_bundle_dir(repo_root, "mini", bundle_dir_override=repo_root / "web")

    # release_manifest.json is permitted, included in SI bytes, and hygiene-scanned
    clean_rm: dict[str, object] = {
        "schema_version": "1.0",
        "cohort_mode": "mini",
        "bundle_tree_sha256": "0" * 64,
        "files": [],
    }
    rm_path = bundle / "release_manifest.json"
    rm_path.write_text(json.dumps(clean_rm), encoding="utf-8")
    css_path.write_text("body { margin: 0; }\n", encoding="utf-8")
    summary_with_rm = audit_static_bundle(bundle, "mini")
    assert summary_with_rm.total_bundle_bytes > summary.total_bundle_bytes
    rm_path.write_text('{"note": "copay"}', encoding="utf-8")
    with pytest.raises(ValueError, match="billing/RCM"):
        audit_static_bundle(bundle, "mini")
    rm_path.write_text(json.dumps(clean_rm), encoding="utf-8")

    # Opaque encoded polyline5 substrings like @rCM` in data/c6b/*.json pass; keys fail closed.
    c6b_sample = sorted((bundle / "data" / "c6b").glob("*.json"))[0]
    orig_c6b = c6b_sample.read_text(encoding="utf-8")
    c6b_poly_payload: dict[str, object] = {
        "cohort_mode": "mini",
        "origin_clinic_id": c6b_sample.stem,
        "polyline_precision": 5,
        "peer_polylines": {"P1": "Un@CFELGVi@rBe@rCM`BIrB"},
    }
    c6b_sample.write_text(json.dumps(c6b_poly_payload), encoding="utf-8")
    assert audit_static_bundle(bundle, "mini").c6b_count == 15

    c6b_poly_payload["origin_clinic_id"] = "rcm"
    c6b_sample.write_text(json.dumps(c6b_poly_payload), encoding="utf-8")
    with pytest.raises(ValueError, match="billing/RCM"):
        audit_static_bundle(bundle, "mini")
    c6b_sample.write_text(orig_c6b, encoding="utf-8")

    over_budget = G3Report(
        cohort_mode="mini",
        results=(
            G3CheckResult(
                name="mock",
                status=G3CheckStatus.PASS,
                elapsed_seconds=G3_BUDGET_SECONDS + 1.0,
                detail="ok",
            ),
        ),
        total_elapsed_seconds=G3_BUDGET_SECONDS + 1.0,
    )
    assert over_budget.passed is False


def test_range_server_suppresses_keepalive_tcp_rst_stderr(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bundle = tmp_path / "bundle"
    _write_minimal_bundle(bundle)

    srv = RangeStaticBundleServer(bundle)
    port = srv.start()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=5.0)
        try:
            sock.sendall(
                b"GET /index.html HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: keep-alive\r\n\r\n"
            )
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                assert chunk
                buf += chunk
            header_bytes, rest = buf.split(b"\r\n\r\n", 1)
            content_len = 0
            for line in header_bytes.decode("latin1").split("\r\n")[1:]:
                if line.lower().startswith("content-length:"):
                    content_len = int(line.split(":", 1)[1].strip())
                    break
            while len(rest) < content_len:
                chunk = sock.recv(4096)
                assert chunk
                rest += chunk
            # Terminate keep-alive socket with abrupt TCP RST (SO_LINGER=1, timeout=0)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        finally:
            sock.close()
        time.sleep(0.05)
    finally:
        srv.stop()

    assert capsys.readouterr().err == ""
