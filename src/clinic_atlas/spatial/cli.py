"""Layer 1 CLI (`clinic-atlas-spatial`) for lock-check, build, and M1 verification."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from clinic_atlas.spatial.verify import (
    run_spatial_build,
    verify_locked_assets_on_disk,
    verify_m1_artifacts,
)


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="clinic-atlas-spatial",
        description="ClinicAtlas Layer 1 spatial curation, Valhalla snapping, and basemap CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("lock-check", help="Verify all M1 LOCKED scratch assets and digests.")
    subparsers.add_parser("build", help="Execute Stage 1A-1C spatial build into data/spatial/.")
    subparsers.add_parser(
        "verify",
        help="Verify locked assets, 2x uncached SHA-256 determinism, C1/Synthea, PMTiles & style.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-spatial`."""
    args = _parse_args(argv)
    repo_root = _find_repo_root()

    try:
        if args.command == "lock-check":
            digests = verify_locked_assets_on_disk(repo_root)
            print(f"ClinicAtlas Spatial Lock-Check PASS ({len(digests)} assets verified):")
            for asset_id, digest in sorted(digests.items()):
                print(f"  - {asset_id}: {digest}")
            return 0

        if args.command == "build":
            receipt = run_spatial_build(repo_root)
            print("ClinicAtlas Spatial Build PASS:")
            print(f"  - HCAI accepted candidates: {receipt.hcai_stats.accepted_candidates}")
            print(f"  - C1 prod canonical SHA-256: {receipt.c1_prod_canonical_sha256}")
            print(f"  - C1 mini canonical SHA-256: {receipt.c1_mini_canonical_sha256}")
            for key, sha in sorted(receipt.artifact_sha256s.items()):
                print(f"  - {key}: {sha}")
            return 0

        report = verify_m1_artifacts(repo_root)
        print("ClinicAtlas Spatial Verify PASS:")
        print(f"  - Locked assets verified: {len(report.locked_asset_digests)}")
        print(f"  - C1 counts: prod={report.prod_clinic_count}, mini={report.mini_clinic_count}")
        print(
            f"  - PMTiles v{report.pmtiles_header.spec_version}: "
            f"{report.pmtiles_header.file_size_bytes} bytes (< 90,000,000 SI)"
        )
        for key, sha in sorted(report.double_run_sha256s.items()):
            print(f"  - 2x SHA-256 verified [{key}]: {sha}")
        return 0
    except Exception as exc:
        print(f"ClinicAtlas Spatial {args.command} FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
