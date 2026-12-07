"""Offline tests for DuckDB clinical staging, billing stripping, closures & C2 hashing."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from clinic_atlas.clinical.config import (
    DISALLOWED_STAGED_COLUMN_TOKENS,
    ForeignKeyClosureError,
    OrganizationConflictError,
    OutpatientClosureError,
    UuidCollisionError,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.staging import (
    EXPECTED_RAW_HEADERS,
    STRIPPED_NON_CLINICAL_COLUMN_COUNT,
    stage_synthea_batches_to_duckdb,
)
from clinic_atlas.clinical.synthea import (
    C1ProviderMapping,
    SyntheaBatchResult,
    plan_city_batches,
    synthea_provider_uuid,
)
from clinic_atlas.contracts import ClinicRecord, ClinicRegistry, haversine_meters


def _build_fixture_registry() -> tuple[ClinicRegistry, tuple[C1ProviderMapping, ...]]:
    clinics: list[ClinicRecord] = []
    mappings: list[C1ProviderMapping] = []
    specs = [
        ("CL-0001", "Clinic Alpha", "Long Beach", 33.770100, -118.193700),
        ("CL-0002", "Clinic Beta", "Los Angeles", 34.052200, -118.243700),
        ("CL-0003", "Clinic Gamma", "Pasadena", 34.147800, -118.144500),
    ]
    for idx in range(12):
        cid = f"CL-{idx + 4:04d}"
        lat = round(34.080000 + (idx // 4) * 0.012000, 6)
        lon = round(-118.280000 + (idx % 4) * 0.015000, 6)
        specs.append((cid, f"Clinic {cid}", "Pasadena", lat, lon))

    for idx, (cid, name, city, raw_lat, raw_lon) in enumerate(specs):
        s_lat = round(raw_lat + 0.000100, 6)
        s_lon = round(raw_lon + 0.000100, 6)
        clinics.append(
            ClinicRecord(
                clinic_id=cid,
                facility_name=name,
                address="100 Main St",
                city=city,
                synthea_city=city,
                zip_code="90012",
                facility_type="PRIMARY CARE CLINIC",
                raw_lat=raw_lat,
                raw_lon=raw_lon,
                snapped_lat=s_lat,
                snapped_lon=s_lon,
                snap_offset_meters=round(haversine_meters(raw_lat, raw_lon, s_lat, s_lon), 2),
            )
        )
        npi = f"180000{idx:04d}"
        mappings.append(
            C1ProviderMapping(
                clinic_id=cid,
                npi=npi,
                facility_name=name,
                synthea_org_uuid=synthea_provider_uuid(npi, name),
                synthea_city=city,
                snapped_lat=s_lat,
                snapped_lon=s_lon,
            )
        )
    return ClinicRegistry(cohort_mode="mini", clinics=tuple(clinics)), tuple(mappings)


def _write_csv(path: Path, header: tuple[str, ...], rows: list[list[str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def _make_batch_csvs(
    batch_dir: Path,
    *,
    patient_id: str,
    encounter_id: str,
    provider_id: str,
    c1_mapping: C1ProviderMapping,
    include_hospital: bool = False,
    hospital_org_id: str = "hosp-uuid-0001",
    encounter_class: str = "wellness",
    null_obs_encounter: bool = False,
    include_imaging: bool = True,
    extra_c1_orgs: Sequence[C1ProviderMapping] = (),
) -> dict[str, Path]:
    orgs = [
        [
            c1_mapping.synthea_org_uuid,
            c1_mapping.facility_name,
            "100 Main St",
            c1_mapping.synthea_city,
            "CA",
            "90012",
            f"{c1_mapping.snapped_lat:.6f}",
            f"{c1_mapping.snapped_lon:.6f}",
            "000-000-0000",
            "999999.00",
            "10",
        ]
    ]
    for extra_org in extra_c1_orgs:
        orgs.append(
            [
                extra_org.synthea_org_uuid,
                extra_org.facility_name,
                "100 Main St",
                extra_org.synthea_city,
                "CA",
                "90012",
                f"{extra_org.snapped_lat:.6f}",
                f"{extra_org.snapped_lon:.6f}",
                "000-000-0000",
                "999999.00",
                "1",
            ]
        )
    if include_hospital:
        orgs.append(
            [
                hospital_org_id,
                "LA General Hospital",
                "2051 Marengo St",
                "Los Angeles",
                "CA",
                "90033",
                "34.059700",
                "-118.208900",
                "000-000-0000",
                "5000000.00",
                "25",
            ]
        )

    enc_org = hospital_org_id if encounter_class == "ambulatory" else c1_mapping.synthea_org_uuid
    rows_by_table: dict[str, list[list[str]]] = {
        "patients": [
            [
                patient_id,
                "1985-04-12",
                "",
                "999-99-9999",
                "D1234",
                "P1234",
                "Ms.",
                "Ana",
                "M",
                "Lopez",
                "",
                "",
                "S",
                "white",
                "hispanic",
                "F",
                "Los Angeles  California  US",
                "10 Oak St",
                c1_mapping.synthea_city,
                "California",
                "Los Angeles County",
                "037",
                "90012",
                "34.050000",
                "-118.240000",
                "1234.56",
                "4567.89",
                "65000",
            ]
        ],
        "organizations": orgs,
        "providers": [
            [
                provider_id,
                enc_org,
                "Dr. Jordan Lee",
                "M",
                "GENERAL PRACTICE",
                "100 Main St",
                c1_mapping.synthea_city,
                "CA",
                "90012",
                f"{c1_mapping.snapped_lat:.6f}",
                f"{c1_mapping.snapped_lon:.6f}",
                "5",
                "2",
            ]
        ],
        "encounters": [
            [
                encounter_id,
                "2024-06-15T10:00:00Z",
                "2024-06-15T10:30:00Z",
                patient_id,
                enc_org,
                provider_id,
                "payer-secret-001",
                encounter_class,
                "162673000",
                "General examination of patient",
                "125.00",
                "250.00",
                "200.00",
                "",
                "",
            ]
        ],
        "procedures": [
            [
                "2024-06-15T10:05:00Z",
                "2024-06-15T10:15:00Z",
                patient_id,
                encounter_id,
                "SNOMED-CT",
                "430193006",
                "Medication reconciliation (procedure)",
                "500.00",
                "",
                "",
            ]
        ],
        "observations": [
            [
                "2024-06-15T10:10:00Z",
                patient_id,
                "" if null_obs_encounter else encounter_id,
                "laboratory",
                "4548-4",
                "Hemoglobin A1c",
                "5.4",
                "%",
                "numeric",
            ]
        ],
        "imaging_studies": (
            [
                [
                    f"img-{encounter_id}",
                    "2024-06-15T10:20:00Z",
                    patient_id,
                    encounter_id,
                    "1.2.3.4",
                    "39607008",
                    "Lung structure",
                    "DX",
                    "Digital Radiography",
                    "1.2.3.5",
                    "1.2.840.10008",
                    "Digital X-Ray",
                    "168731009",
                ]
            ]
            if include_imaging
            else []
        ),
        "conditions": [
            [
                "2024-06-15",
                "",
                patient_id,
                encounter_id,
                "SNOMED-CT",
                "44054006",
                "Diabetes mellitus type 2",
            ]
        ],
    }
    return {
        table: _write_csv(batch_dir / f"{table}.csv", EXPECTED_RAW_HEADERS[table], rows)
        for table, rows in rows_by_table.items()
    }


def test_staging_strips_billing_dedups_orgs_and_is_batch_order_invariant(tmp_path: Path) -> None:
    registry, mappings = _build_fixture_registry()
    batches = plan_city_batches(registry)
    m_by_city = {m.synthea_city: m for m in mappings}

    results_a: list[SyntheaBatchResult] = []
    for idx, batch in enumerate(batches):
        c1_shared = mappings[0]  # Shared org across batches to verify SUM(utilization) dedup
        primary_org = c1_shared if idx < 2 else m_by_city[batch.synthea_city]
        extra_orgs = (
            [m for m in mappings if m.clinic_id not in {c1_shared.clinic_id, primary_org.clinic_id}]
            if idx == 2
            else []
        )
        batch_dir = tmp_path / "run_a" / f"b_{idx}"
        csv_paths = _make_batch_csvs(
            batch_dir,
            patient_id=f"pat-{idx}",
            encounter_id=f"enc-{idx}",
            provider_id=f"prov-{idx}",
            c1_mapping=primary_org,
            null_obs_encounter=(idx == 0),
            include_imaging=(idx != 2),  # Test empty 0-row imaging_studies.csv in one batch
            extra_c1_orgs=extra_orgs,
        )
        results_a.append(SyntheaBatchResult(batch=batch, csv_dir=batch_dir, csv_paths=csv_paths))

    db_a = tmp_path / "staging_a.duckdb"
    c2_a, audit_a = stage_synthea_batches_to_duckdb(
        db_path=db_a,
        registry=registry,
        provider_mappings=mappings,
        batch_results=results_a,
        synthea_version="4.0.0",
    )

    # Reverse batch_results order to verify batch-order-invariant C2 & SUM(utilization)
    db_b = tmp_path / "staging_b.duckdb"
    c2_b, audit_b = stage_synthea_batches_to_duckdb(
        db_path=db_b,
        registry=registry,
        provider_mappings=mappings,
        batch_results=list(reversed(results_a)),
        synthea_version="4.0.0",
    )

    assert tuple(sorted(c2_a.table_row_counts.keys())) == tuple(sorted(EXPECTED_RAW_HEADERS.keys()))
    assert "c1_clinics" not in c2_a.table_row_counts
    assert c2_a.synthea_version == "4.0.0"
    assert c2_a.table_row_counts["organizations"] == 15
    assert c2_a.output_table_hashes == c2_b.output_table_hashes
    assert audit_a.stripped_non_clinical_column_count == STRIPPED_NON_CLINICAL_COLUMN_COUNT
    assert audit_a.null_encounter_audit_counts["observations"] == 1
    assert audit_b.null_encounter_audit_counts["observations"] == 1

    with DuckDbSession(db_a) as session:
        # Shared organization summed utilization across first 2 batches (10 + 10 = 20)
        util = session.fetch_int(
            "SELECT utilization FROM organizations WHERE id = ?",
            [mappings[0].synthea_org_uuid],
        )
        assert util == 20
        for table in EXPECTED_RAW_HEADERS:
            for col in session.table_columns(table):
                for token in DISALLOWED_STAGED_COLUMN_TOKENS:
                    assert token not in col.lower()


def test_staging_rejects_uuid_collisions_org_conflicts_fk_and_outpatient_leakage(
    tmp_path: Path,
) -> None:
    registry, mappings = _build_fixture_registry()
    batches = plan_city_batches(registry)

    def _run_two_batches(
        *,
        pat_b: str = "pat-2",
        enc_b: str = "enc-2",
        prov_b: str = "prov-2",
        org_conflict: bool = False,
        enc_class_b: str = "wellness",
        include_hosp_b: bool = False,
        orphan_obs_enc: bool = False,
    ) -> None:
        b1_dir = tmp_path / "neg" / "b1"
        b2_dir = tmp_path / "neg" / "b2"
        paths_1 = _make_batch_csvs(
            b1_dir,
            patient_id="pat-1",
            encounter_id="enc-1",
            provider_id="prov-1",
            c1_mapping=mappings[0],
            extra_c1_orgs=mappings[2:],
        )
        paths_2 = _make_batch_csvs(
            b2_dir,
            patient_id=pat_b,
            encounter_id=enc_b,
            provider_id=prov_b,
            c1_mapping=mappings[0] if org_conflict else mappings[1],
            include_hospital=include_hosp_b,
            encounter_class=enc_class_b,
        )
        if org_conflict:
            # Overwrite b2 organizations.csv with conflicting NAME for mappings[0]
            _write_csv(
                paths_2["organizations"],
                EXPECTED_RAW_HEADERS["organizations"],
                [
                    [
                        mappings[0].synthea_org_uuid,
                        "CONFLICTING CLINIC NAME",
                        "999 Wrong St",
                        "Los Angeles",
                        "CA",
                        "90012",
                        "34.0",
                        "-118.0",
                        "000-000-0000",
                        "0.0",
                        "5",
                    ]
                ],
            )
        if orphan_obs_enc:
            _write_csv(
                paths_2["observations"],
                EXPECTED_RAW_HEADERS["observations"],
                [
                    [
                        "2024-06-15T10:10:00Z",
                        pat_b,
                        "nonexistent-enc-uuid",
                        "laboratory",
                        "4548-4",
                        "Hemoglobin A1c",
                        "5.4",
                        "%",
                        "numeric",
                    ]
                ],
            )

        stage_synthea_batches_to_duckdb(
            db_path=tmp_path / "neg.duckdb",
            registry=registry,
            provider_mappings=mappings,
            batch_results=[
                SyntheaBatchResult(batch=batches[0], csv_dir=b1_dir, csv_paths=paths_1),
                SyntheaBatchResult(batch=batches[1], csv_dir=b2_dir, csv_paths=paths_2),
            ],
            synthea_version="4.0.0",
        )

    with pytest.raises(UuidCollisionError, match="patients"):
        _run_two_batches(pat_b="pat-1")

    with pytest.raises(UuidCollisionError, match="encounters"):
        _run_two_batches(enc_b="enc-1")

    with pytest.raises(UuidCollisionError, match="providers"):
        _run_two_batches(prov_b="prov-1")

    with pytest.raises(OrganizationConflictError, match="conflicting attributes"):
        _run_two_batches(org_conflict=True)

    with pytest.raises(ForeignKeyClosureError, match="orphan non-null ENCOUNTER"):
        _run_two_batches(orphan_obs_enc=True)

    # WELLNESS/URGENTCARE routed to non-C1 hospital UUID must fail closed
    b1_dir = tmp_path / "leak" / "b1"
    paths_leak = _make_batch_csvs(
        b1_dir,
        patient_id="pat-leak",
        encounter_id="enc-leak",
        provider_id="prov-leak",
        c1_mapping=mappings[0],
        include_hospital=True,
        encounter_class="wellness",
        extra_c1_orgs=mappings[1:],
    )
    # Force encounter to reference hospital_org_id while keeping encounterclass='wellness'
    _write_csv(
        paths_leak["encounters"],
        EXPECTED_RAW_HEADERS["encounters"],
        [
            [
                "enc-leak",
                "2024-06-15T10:00:00Z",
                "2024-06-15T10:30:00Z",
                "pat-leak",
                "hosp-uuid-0001",
                "prov-leak",
                "payer-secret",
                "wellness",
                "162673000",
                "Well visit",
                "100.00",
                "100.00",
                "0.00",
                "",
                "",
            ]
        ],
    )
    with pytest.raises(OutpatientClosureError, match="WELLNESS/URGENTCARE"):
        stage_synthea_batches_to_duckdb(
            db_path=tmp_path / "leak.duckdb",
            registry=registry,
            provider_mappings=mappings,
            batch_results=[
                SyntheaBatchResult(batch=batches[0], csv_dir=b1_dir, csv_paths=paths_leak)
            ],
            synthea_version="4.0.0",
        )


def test_staging_strips_wall_clock_gbd_observations_only_when_null_enc_and_category(
    tmp_path: Path,
) -> None:
    registry, mappings = _build_fixture_registry()
    batches = plan_city_batches(registry)

    def _stage_variant(tag: str, gbd_rows: list[list[str]]) -> tuple[str, int, dict[str, int]]:
        batch_dir = tmp_path / tag / "b0"
        paths = _make_batch_csvs(
            batch_dir,
            patient_id="pat-gbd-1",
            encounter_id="enc-gbd-1",
            provider_id="prov-gbd-1",
            c1_mapping=mappings[0],
            extra_c1_orgs=mappings[1:],
        )
        obs_rows: list[list[str]] = [
            # Encounter-linked lab observation (must keep)
            [
                "2024-06-15T10:10:00Z",
                "pat-gbd-1",
                "enc-gbd-1",
                "laboratory",
                "4548-4",
                "Hemoglobin A1c",
                "5.4",
                "%",
                "numeric",
            ],
            # Non-GBD null-encounter observation (must keep and stay in null audit)
            [
                "2024-06-15T10:12:00Z",
                "pat-gbd-1",
                "",
                "",
                "72514-3",
                "Pain severity",
                "2",
                "{score}",
                "numeric",
            ],
            # QALY with non-null ENCOUNTER (must NOT be stripped)
            [
                "2024-06-15T10:15:00Z",
                "pat-gbd-1",
                "enc-gbd-1",
                "",
                "QALY",
                "Quality adjusted life years",
                "1.0",
                "a",
                "numeric",
            ],
            # DALY with non-null CATEGORY (must NOT be stripped; stays in null audit)
            [
                "2024-06-15T10:16:00Z",
                "pat-gbd-1",
                "",
                "survey",
                "DALY",
                "Disability adjusted life years",
                "0.1",
                "a",
                "numeric",
            ],
            *gbd_rows,
        ]
        _write_csv(paths["observations"], EXPECTED_RAW_HEADERS["observations"], obs_rows)
        db_path = tmp_path / f"{tag}.duckdb"
        batch_res = SyntheaBatchResult(batch=batches[0], csv_dir=batch_dir, csv_paths=paths)
        c2, audit = stage_synthea_batches_to_duckdb(
            db_path=db_path,
            registry=registry,
            provider_mappings=mappings,
            batch_results=[batch_res],
            synthea_version="4.0.0",
        )
        with DuckDbSession(db_path) as session:
            qaly_enc_cnt = session.fetch_int(
                "SELECT COUNT(*) FROM observations WHERE code = 'QALY' AND encounter = 'enc-gbd-1'"
            )
            daly_cat_cnt = session.fetch_int(
                "SELECT COUNT(*) FROM observations WHERE code = 'DALY' AND category = 'survey'"
            )
            assert qaly_enc_cnt == 1
            assert daly_cat_cnt == 1
        return (
            c2.output_table_hashes["observations"],
            c2.table_row_counts["observations"],
            audit.null_encounter_audit_counts,
        )

    hash_a, count_a, audit_a = _stage_variant(
        "gbd_run_a",
        [
            [
                "2026-12-06T08:00:00Z",
                "pat-gbd-1",
                "",
                "",
                "QALY",
                "QALY",
                "40.1",
                "a",
                "numeric",
            ],
            [
                "2026-12-06T08:00:00Z",
                "pat-gbd-1",
                "",
                "",
                "DALY",
                "DALY",
                "0.2",
                "a",
                "numeric",
            ],
            [
                "2026-12-06T08:00:00Z",
                "pat-gbd-1",
                "",
                "",
                "QOLS",
                "QOLS",
                "0.9",
                "{score}",
                "numeric",
            ],
        ],
    )
    hash_b, count_b, audit_b = _stage_variant(
        "gbd_run_b",
        [
            ["2026-12-07T01:23:45Z", "pat-gbd-1", "", "", "qaly", "QALY", "40.2", "a", "numeric"],
        ],
    )
    assert count_a == 4
    assert count_b == 4
    assert hash_a == hash_b
    assert audit_a["observations"] == 2
    assert audit_b["observations"] == 2


def test_staging_rejects_missing_mini_c1_organization(tmp_path: Path) -> None:
    registry, mappings = _build_fixture_registry()
    batches = plan_city_batches(registry)
    batch_dir = tmp_path / "missing_org" / "b0"
    paths = _make_batch_csvs(
        batch_dir,
        patient_id="pat-miss-1",
        encounter_id="enc-miss-1",
        provider_id="prov-miss-1",
        c1_mapping=mappings[0],
        extra_c1_orgs=mappings[1:-1],  # Omit final C1 clinic
    )
    batch_res = SyntheaBatchResult(batch=batches[0], csv_dir=batch_dir, csv_paths=paths)
    with pytest.raises(OrganizationConflictError, match="Missing 1 C1 clinic"):
        stage_synthea_batches_to_duckdb(
            db_path=tmp_path / "missing_org.duckdb",
            registry=registry,
            provider_mappings=mappings,
            batch_results=[batch_res],
            synthea_version="4.0.0",
        )


def test_staging_normalizes_comma_without_space_to_space(tmp_path: Path) -> None:
    registry, mappings = _build_fixture_registry()
    comma_name = "ASIAN PACIFIC HEALTH CARE VENTURE,INC. - BELMONT HEALTH CENTER"
    synthea_name = "ASIAN PACIFIC HEALTH CARE VENTURE INC. - BELMONT HEALTH CENTER"

    clinics = list(registry.clinics)
    clinics[0] = clinics[0].model_copy(update={"facility_name": comma_name})
    comma_registry = ClinicRegistry(cohort_mode="mini", clinics=tuple(clinics))

    c1_mappings = list(mappings)
    c1_mappings[0] = replace(c1_mappings[0], facility_name=comma_name)
    batches = plan_city_batches(comma_registry)

    batch_dir = tmp_path / "comma_pass" / "b0"
    org_variant = replace(c1_mappings[0], facility_name=synthea_name)
    paths = _make_batch_csvs(
        batch_dir,
        patient_id="pat-comma-1",
        encounter_id="enc-comma-1",
        provider_id="prov-comma-1",
        c1_mapping=org_variant,
        extra_c1_orgs=c1_mappings[1:],
    )
    batch_res = SyntheaBatchResult(batch=batches[0], csv_dir=batch_dir, csv_paths=paths)
    c2_manifest, audit = stage_synthea_batches_to_duckdb(
        db_path=tmp_path / "comma_pass.duckdb",
        registry=comma_registry,
        provider_mappings=tuple(c1_mappings),
        batch_results=[batch_res],
        synthea_version="4.0.0",
    )
    assert audit.table_row_counts["patients"] == 1
    assert c2_manifest.thread_pool_size == 1

    bad_dir = tmp_path / "comma_fail" / "b0"
    bad_variant = replace(c1_mappings[0], facility_name="UNRELATED WRONG CLINIC INC.")
    bad_paths = _make_batch_csvs(
        bad_dir,
        patient_id="pat-comma-2",
        encounter_id="enc-comma-2",
        provider_id="prov-comma-2",
        c1_mapping=bad_variant,
        extra_c1_orgs=c1_mappings[1:],
    )
    bad_res = SyntheaBatchResult(batch=batches[0], csv_dir=bad_dir, csv_paths=bad_paths)
    with pytest.raises(OrganizationConflictError, match="Organization name mismatch"):
        stage_synthea_batches_to_duckdb(
            db_path=tmp_path / "comma_fail.duckdb",
            registry=comma_registry,
            provider_mappings=tuple(c1_mappings),
            batch_results=[bad_res],
            synthea_version="4.0.0",
        )
