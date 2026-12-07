"""Layer 2 CLI (`clinic-atlas-clinical`) for preflight, build, and M2 verification."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from clinic_atlas.clinical.config import CohortMode
from clinic_atlas.clinical.verify import (
    run_clinical_build,
    run_preflight,
    verify_clinical_determinism,
)


def _find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return current


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="clinic-atlas-clinical",
        description="ClinicAtlas Layer 2 Synthea clinical synthesis & DuckDB rollup CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for cmd_name, help_text in (
        ("preflight", "Verify OpenJDK 17, locked Synthea JAR, C1 registry, and dual CSVs."),
        ("build", "Run multi-city Synthea v4.0.0, DuckDB staging, rollups, and reconciliation."),
        ("verify", "Run 2x clean-scratch builds and verify bitwise SHA-256 determinism."),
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
                help="Sync deterministic mini JSON manifests into data/clinical/.",
            )
            sub.add_argument(
                "--max-workers",
                type=int,
                default=None,
                help="Max concurrent single-threaded Synthea city JVMs (default: 4).",
            )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `clinic-atlas-clinical`."""
    args = _parse_args(argv)
    repo_root = _find_repo_root()
    cohort = cast(CohortMode, args.cohort)

    try:
        if args.command == "preflight":
            report = run_preflight(repo_root, cohort)
            print(f"ClinicAtlas Clinical Preflight PASS (cohort={report.cohort_mode}):")
            print(f"  - Java 17: {report.java_bin} ({report.java_version_banner})")
            print(f"  - Synthea v{report.synthea_version} JAR SHA-256: {report.synthea_jar_sha256}")
            print(
                f"  - Cohort: {report.clinic_count} clinics across "
                f"{report.city_batch_count} cities ({report.total_target_population} patients)"
            )
            return 0

        if args.command == "build":
            if args.max_workers is not None:
                receipt = run_clinical_build(
                    repo_root,
                    cohort,
                    sync_committed_mini=bool(args.sync_committed),
                    max_workers=args.max_workers,
                )
            else:
                receipt = run_clinical_build(
                    repo_root,
                    cohort,
                    sync_committed_mini=bool(args.sync_committed),
                )
            print(f"ClinicAtlas Clinical Build PASS (cohort={receipt.cohort_mode}):")
            print(f"  - C2 Manifest SHA-256: {receipt.c2_sha256}")
            print(f"  - Rollups SHA-256: {receipt.rollups_sha256}")
            print(f"  - Reconciliation SHA-256: {receipt.reconciliation_sha256}")
            for table, count in sorted(receipt.c2_manifest.table_row_counts.items()):
                digest = receipt.c2_manifest.output_table_hashes[table]
                print(f"  - {table}: rows={count} sha256={digest}")
            return 0

        verify_report = verify_clinical_determinism(repo_root, cohort)
        print(f"ClinicAtlas Clinical Verify PASS (cohort={verify_report.cohort_mode}):")
        print(
            f"  - Clinics: {verify_report.clinic_count}, "
            f"Empaneled Panel Size: {verify_report.total_panel_size}"
        )
        for key, sha in sorted(verify_report.double_run_sha256s.items()):
            print(f"  - 2x SHA-256 verified [{key}]: {sha}")
        for table, sha in sorted(verify_report.table_hashes.items()):
            print(f"  - 2x Table SHA-256 [{table}]: {sha}")
        return 0
    except Exception as exc:
        print(f"ClinicAtlas Clinical {args.command} FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
