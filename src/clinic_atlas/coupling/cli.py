"""Layer 3 CLI (`clinic-atlas-coupling`) for preflight, build, and M3 verification."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from clinic_atlas.clinical.config import CohortMode
from clinic_atlas.coupling.verify import (
    run_coupling_build,
    run_coupling_preflight,
    verify_coupling_determinism,
)


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="clinic-atlas-coupling",
        description="ClinicAtlas Layer 3 Valhalla road coupling, sharding, and M3 CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for cmd_name, help_text in (
        ("preflight", "Verify Valhalla 3.5.1, locked .pmtiles, Synthea JAR, C1, and M2 DuckDB."),
        ("build", "Run Stage 3A-3C coupling, sharding, DuckDB re-aggregation, and manifest."),
        ("verify", "Run 2x wiped clean-scratch coupling builds and assert SHA-256 parity."),
    ):
        sub = subparsers.add_parser(cmd_name, help=help_text)
        sub.add_argument(
            "--cohort",
            choices=["mini", "prod"],
            default="mini",
            help="Target clinic cohort (default: mini).",
        )
        if cmd_name == "build":
            sub.add_argument(
                "--sync-committed",
                action="store_true",
                help="Sync deterministic mini manifest & reconciliation into data/coupling/.",
            )
            sub.add_argument(
                "--valhalla-workers",
                type=int,
                default=None,
                help="Max concurrent Valhalla requests in Stage 3B (default: 4).",
            )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-coupling`."""
    args = _parse_args(argv)
    repo_root = _find_repo_root()
    cohort = cast(CohortMode, args.cohort)

    try:
        if args.command == "preflight":
            report = run_coupling_preflight(repo_root, cohort)
            print(f"ClinicAtlas Coupling Preflight PASS (cohort={report.cohort_mode}):")
            print(f"  - Valhalla Version: {report.valhalla_version}")
            print(f"  - C1 Clinics: {report.clinic_count} (sha256={report.c1_sha256})")
            print(f"  - C2 Manifest SHA-256: {report.c2_sha256}")
            print(
                f"  - Basemap .pmtiles: {report.pmtiles_bytes} bytes "
                f"(sha256={report.pmtiles_sha256})"
            )
            return 0

        if args.command == "build":
            if args.valhalla_workers is not None:
                receipt = run_coupling_build(
                    repo_root,
                    cohort,
                    sync_committed_mini=bool(args.sync_committed),
                    valhalla_workers=args.valhalla_workers,
                )
            else:
                receipt = run_coupling_build(
                    repo_root,
                    cohort,
                    sync_committed_mini=bool(args.sync_committed),
                )
            manifest = receipt.build_manifest
            print(f"ClinicAtlas Coupling Build PASS (cohort={receipt.cohort_mode}):")
            print(f"  - Coupled Patients: {receipt.reconciliation.tier2_patients_coupled}")
            print(
                f"  - Panel Bounds: min={receipt.reconciliation.panel_min}, "
                f"median={receipt.reconciliation.panel_median}, "
                f"max={receipt.reconciliation.panel_max}, "
                f"empty={receipt.reconciliation.empty_panel_count}"
            )
            print(f"  - C3 SHA-256: {receipt.c3_sha256}")
            print(f"  - C4 SHA-256: {receipt.c4_sha256} ({manifest.c4_artifact.bytes} B)")
            print(f"  - C6a SHA-256: {receipt.c6a_sha256} ({manifest.c6a_artifact.bytes} B)")
            print(f"  - Max C5 Shard Bytes: {manifest.max_c5_shard_bytes} (< 40000)")
            print(f"  - Max C6b Shard Bytes: {manifest.max_c6b_shard_bytes} (< 25000)")
            print(
                f"  - Total Static Release: {manifest.total_static_release_bytes} B (< 250000000)"
            )
            print(f"  - Build Manifest SHA-256: {receipt.build_manifest_sha256}")
            return 0

        verify_report = verify_coupling_determinism(repo_root, cohort)
        print(f"ClinicAtlas Coupling Verify PASS (cohort={verify_report.cohort_mode}):")
        print(
            f"  - Clinics: {verify_report.clinic_count}, "
            f"Coupled Patients: {verify_report.coupled_patients}"
        )
        print(
            f"  - Total Static Release Bytes: {verify_report.total_static_release_bytes} "
            "(< 250000000)"
        )
        for key, sha in sorted(verify_report.double_run_sha256s.items()):
            print(f"  - 2x SHA-256 verified [{key}]: {sha}")
        return 0
    except Exception as exc:
        print(f"ClinicAtlas Coupling {args.command} FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
