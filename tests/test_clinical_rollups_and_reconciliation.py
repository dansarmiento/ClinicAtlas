"""Offline tests for 24m event-timestamp rollups, anti-fan-out, age bands & reconciliation."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from clinic_atlas.clinical.config import ReconciliationError
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.reconciliation import (
    assert_hygiene_clean_json,
    build_and_verify_reconciliation_baseline,
)
from clinic_atlas.clinical.rollups import classify_procedure_category, compute_clinical_rollups
from clinic_atlas.clinical.staging import StagingAudit
from clinic_atlas.clinical.synthea import synthea_provider_uuid
from clinic_atlas.contracts import (
    AgeBand,
    CityBatchSpec,
    ClinicRecord,
    ClinicRegistry,
    SimulationManifest,
    canonical_sha256,
    haversine_meters,
)


def _setup_synthetic_duckdb(
    db_path: Path,
) -> tuple[ClinicRegistry, SimulationManifest, StagingAudit]:
    clinics: list[ClinicRecord] = []
    for idx in range(15):
        cid = f"CL-{idx + 1:04d}"
        city = ("Long Beach", "Los Angeles", "Pasadena")[idx % 3]
        raw_lat = round(34.000000 + (idx // 5) * 0.012000, 6)
        raw_lon = round(-118.250000 + (idx % 5) * 0.015000, 6)
        s_lat = round(raw_lat + 0.000100, 6)
        s_lon = round(raw_lon + 0.000100, 6)
        clinics.append(
            ClinicRecord(
                clinic_id=cid,
                facility_name=f"Clinic {cid}",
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
    registry = ClinicRegistry(cohort_mode="mini", clinics=tuple(clinics))

    with DuckDbSession(db_path) as session:
        session.execute(
            """
            CREATE TABLE c1_clinics (
                clinic_id VARCHAR PRIMARY KEY, synthea_org_uuid VARCHAR UNIQUE NOT NULL,
                facility_name VARCHAR NOT NULL, synthea_city VARCHAR NOT NULL,
                snapped_lat DOUBLE NOT NULL, snapped_lon DOUBLE NOT NULL
            );
            CREATE TABLE patients (
                id VARCHAR NOT NULL, birthdate DATE NOT NULL, deathdate DATE,
                marital VARCHAR, race VARCHAR, ethnicity VARCHAR, gender VARCHAR NOT NULL,
                address VARCHAR, city VARCHAR, state VARCHAR, county VARCHAR,
                fips VARCHAR, zip VARCHAR, lat DOUBLE, lon DOUBLE, batch_city VARCHAR NOT NULL
            );
            CREATE TABLE organizations (
                id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL, address VARCHAR, city VARCHAR,
                state VARCHAR, zip VARCHAR, lat DOUBLE, lon DOUBLE,
                phone VARCHAR, utilization BIGINT
            );
            CREATE TABLE providers (
                id VARCHAR NOT NULL, organization VARCHAR NOT NULL, name VARCHAR NOT NULL,
                gender VARCHAR, speciality VARCHAR, address VARCHAR, city VARCHAR, state VARCHAR,
                zip VARCHAR, lat DOUBLE, lon DOUBLE, encounters BIGINT, procedures BIGINT,
                batch_city VARCHAR NOT NULL
            );
            CREATE TABLE encounters (
                id VARCHAR NOT NULL, start_ts TIMESTAMPTZ NOT NULL, stop_ts TIMESTAMPTZ,
                patient VARCHAR NOT NULL, organization VARCHAR NOT NULL,
                provider VARCHAR NOT NULL, encounterclass VARCHAR NOT NULL,
                code VARCHAR NOT NULL, description VARCHAR NOT NULL,
                reasoncode VARCHAR, reasondescription VARCHAR, batch_city VARCHAR NOT NULL
            );
            CREATE TABLE procedures (
                start_ts TIMESTAMPTZ NOT NULL, stop_ts TIMESTAMPTZ, patient VARCHAR NOT NULL,
                encounter VARCHAR, code_system VARCHAR, code VARCHAR NOT NULL,
                description VARCHAR NOT NULL, reasoncode VARCHAR, reasondescription VARCHAR,
                batch_city VARCHAR NOT NULL
            );
            CREATE TABLE observations (
                obs_ts TIMESTAMPTZ NOT NULL, patient VARCHAR NOT NULL, encounter VARCHAR,
                category VARCHAR, code VARCHAR NOT NULL, description VARCHAR NOT NULL,
                obs_value VARCHAR, units VARCHAR, obs_type VARCHAR, batch_city VARCHAR NOT NULL
            );
            CREATE TABLE imaging_studies (
                id VARCHAR NOT NULL, study_ts TIMESTAMPTZ NOT NULL, patient VARCHAR NOT NULL,
                encounter VARCHAR, series_uid VARCHAR, bodysite_code VARCHAR,
                bodysite_description VARCHAR, modality_code VARCHAR, modality_description VARCHAR,
                instance_uid VARCHAR, sop_code VARCHAR, sop_description VARCHAR,
                procedure_code VARCHAR, batch_city VARCHAR NOT NULL
            );
            CREATE TABLE conditions (
                start_date DATE NOT NULL, stop_date DATE, patient VARCHAR NOT NULL,
                encounter VARCHAR, code_system VARCHAR, code VARCHAR NOT NULL,
                description VARCHAR NOT NULL, batch_city VARCHAR NOT NULL
            );
            """
        )

        org_uuid_by_cid: dict[str, str] = {}
        for idx, c in enumerate(clinics):
            org_uuid = synthea_provider_uuid(f"170000{idx:04d}", c.facility_name)
            org_uuid_by_cid[c.clinic_id] = org_uuid
            session.execute(
                "INSERT INTO c1_clinics VALUES (?, ?, ?, ?, ?, ?)",
                [
                    c.clinic_id,
                    org_uuid,
                    c.facility_name,
                    c.synthea_city,
                    c.snapped_lat,
                    c.snapped_lon,
                ],
            )
            session.execute(
                "INSERT INTO organizations VALUES "
                "(?, ?, '100 Main St', ?, 'CA', '90012', ?, ?, '000', 1)",
                [org_uuid, c.facility_name, c.synthea_city, c.snapped_lat, c.snapped_lon],
            )
            session.execute(
                "INSERT INTO providers VALUES "
                "(?, ?, 'Dr. One', 'F', 'GP', '100', ?, 'CA', '90012', ?, ?, 1, 1, ?)",
                [
                    f"prov-{c.clinic_id}",
                    org_uuid,
                    c.synthea_city,
                    c.snapped_lat,
                    c.snapped_lon,
                    c.synthea_city,
                ],
            )

        hosp_uuid = "hosp-uuid-9999"
        session.execute(
            "INSERT INTO organizations VALUES "
            "(?, 'LA Hospital', '200 Hosp', 'Los Angeles', 'CA', '90033', "
            "34.06, -118.21, '000', 1)",
            [hosp_uuid],
        )
        session.execute(
            "INSERT INTO providers VALUES "
            "('prov-hosp', ?, 'Dr. Hosp', 'M', 'EM', '200', 'Los Angeles', 'CA', "
            "'90033', 34.06, -118.21, 1, 1, 'Los Angeles')",
            [hosp_uuid],
        )

        # Birthday boundary patients empaneled at CL-0001 (as of 2026-01-01):
        # p_b1: 2008-01-01 -> 18 (18-34)
        # p_b2: 2008-01-02 -> 17 (0-17)
        # p_b3: 1961-01-01 -> 65 (65+)
        # p_b4: 1961-01-02 -> 64 (50-64)
        # p_b5: 1991-01-01 -> 35 (35-49)
        # p_b6: 1991-01-02 -> 34 (18-34)
        bday_patients = [
            ("p_b1", "2008-01-01", "F"),
            ("p_b2", "2008-01-02", "M"),
            ("p_b3", "1961-01-01", "F"),
            ("p_b4", "1961-01-02", "M"),
            ("p_b5", "1991-01-01", "X"),
            ("p_b6", "1991-01-02", "F"),
        ]
        for pid, bday, sex in bday_patients:
            session.execute(
                "INSERT INTO patients VALUES "
                "(?, CAST(? AS DATE), NULL, 'S', 'white', 'nonhispanic', ?, '10 St', "
                "'Long Beach', 'CA', 'LA', '037', '90012', 34.0, -118.2, 'Long Beach')",
                [pid, bday, sex],
            )
            session.execute(
                "INSERT INTO encounters VALUES "
                "(?, TIMESTAMPTZ '2024-03-15T12:00:00Z', TIMESTAMPTZ '2024-03-15T12:30:00Z', "
                "?, ?, 'prov-CL-0001', 'wellness', '162673000', 'Well visit', "
                "NULL, NULL, 'Long Beach')",
                [f"enc-{pid}", pid, org_uuid_by_cid["CL-0001"]],
            )

        # Cross-midnight & anti-fan-out test on CL-0001 (using p_b1):
        # 1) Encounter before window (2023-12-31T23:30Z) with events inside window
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-xmid-in', TIMESTAMPTZ '2023-12-31T23:30:00Z', "
            "TIMESTAMPTZ '2024-01-01T00:30:00Z', 'p_b1', ?, 'prov-CL-0001', "
            "'wellness', '162673000', 'Well visit', NULL, NULL, 'Long Beach')",
            [org_uuid_by_cid["CL-0001"]],
        )
        # 2) Encounter inside window (2025-12-31T23:30Z) with events after window
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-xmid-out', TIMESTAMPTZ '2025-12-31T23:30:00Z', "
            "TIMESTAMPTZ '2026-01-01T00:30:00Z', 'p_b1', ?, 'prov-CL-0001', "
            "'urgentcare', '185349003', 'Urgent visit', NULL, NULL, 'Long Beach')",
            [org_uuid_by_cid["CL-0001"]],
        )
        # 3) Exact boundary encounters: 2023-12-31T23:59:59Z, 2024-01-01T00:00:00Z, 2026-01-01Z
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-before', TIMESTAMPTZ '2023-12-31T23:59:59Z', NULL, 'p_b1', ?, "
            "'prov-CL-0001', 'wellness', '162673000', 'Before', NULL, NULL, 'Long Beach')",
            [org_uuid_by_cid["CL-0001"]],
        )
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-start-eq', TIMESTAMPTZ '2024-01-01T00:00:00Z', NULL, 'p_b1', ?, "
            "'prov-CL-0001', 'wellness', '162673000', 'Start eq', NULL, NULL, 'Long Beach')",
            [org_uuid_by_cid["CL-0001"]],
        )
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-end-eq', TIMESTAMPTZ '2026-01-01T00:00:00Z', NULL, 'p_b1', ?, "
            "'prov-CL-0001', 'wellness', '162673000', 'End eq', NULL, NULL, 'Long Beach')",
            [org_uuid_by_cid["CL-0001"]],
        )

        # Anti-fan-out: attach 5 conditions to enc-p_b1 (must NOT multiply events)
        for c_idx in range(5):
            session.execute(
                "INSERT INTO conditions VALUES "
                "(DATE '2024-03-15', NULL, 'p_b1', 'enc-p_b1', 'SNOMED-CT', ?, ?, 'Long Beach')",
                [f"1000{c_idx}", f"Condition {c_idx}"],
            )

        # Procedures on enc-p_b1 (2 distinct + 1 exact duplicate to test dedup audit)
        # Plus 1 cross-midnight IN on enc-xmid-in (2024-01-01T00:15:00Z)
        # Plus 1 cross-midnight OUT on enc-xmid-out (2026-01-01T00:15:00Z)
        procs = [
            (
                "2024-03-15T12:05:00Z",
                "2024-03-15T12:15:00Z",
                "enc-p_b1",
                "430193006",
                "Medication reconciliation (procedure)",
            ),
            (
                "2024-03-15T12:05:00Z",
                "2024-03-15T12:15:00Z",
                "enc-p_b1",
                "430193006",
                "Medication reconciliation (procedure)",
            ),
            (
                "2024-03-15T12:20:00Z",
                "2024-03-15T12:25:00Z",
                "enc-p_b1",
                "80146002",
                "Excision of lesion",
            ),
            (
                "2024-01-01T00:15:00Z",
                "2024-01-01T00:20:00Z",
                "enc-xmid-in",
                "171207006",
                "Depression screening",
            ),
            (
                "2026-01-01T00:15:00Z",
                "2026-01-01T00:20:00Z",
                "enc-xmid-out",
                "999999999",
                "Post-cutoff proc",
            ),
        ]
        for st, sp, eid, code, desc in procs:
            session.execute(
                "INSERT INTO procedures VALUES "
                "(CAST(? AS TIMESTAMPTZ), CAST(? AS TIMESTAMPTZ), 'p_b1', ?, "
                "'SNOMED-CT', ?, ?, NULL, NULL, 'Long Beach')",
                [st, sp, eid, code, desc],
            )

        # Observations: 2 'laboratory' (enc-p_b1 + cross-midnight IN enc-xmid-in)
        # + 1 'vital-signs' + 1 'survey' + 1 null-ENCOUNTER + 1 post-cutoff (excluded)
        obs = [
            ("2024-03-15T12:10:00Z", "enc-p_b1", "laboratory", "4548-4", "Hemoglobin A1c"),
            ("2024-01-01T00:15:00Z", "enc-xmid-in", "laboratory", "2093-3", "Cholesterol"),
            ("2024-03-15T12:10:00Z", "enc-p_b1", "vital-signs", "8480-6", "Systolic BP"),
            ("2024-03-15T12:10:00Z", "enc-p_b1", "survey", "72514-3", "Pain severity"),
            ("2024-03-15T12:10:00Z", None, "laboratory", "718-7", "Hemoglobin"),
            ("2026-01-01T00:15:00Z", "enc-xmid-out", "laboratory", "6690-2", "Leukocytes"),
        ]
        for ts, eid, cat, code, desc in obs:
            session.execute(
                "INSERT INTO observations VALUES "
                "(CAST(? AS TIMESTAMPTZ), 'p_b1', ?, ?, ?, ?, '1.0', 'u', "
                "'numeric', 'Long Beach')",
                [ts, eid, cat, code, desc],
            )

        # Imaging on CL-0001: 1 cross-midnight IN (2024-01-01) + 1 post-cutoff OUT (2026-01-01)
        session.execute(
            "INSERT INTO imaging_studies VALUES "
            "('img-in', TIMESTAMPTZ '2024-01-01T00:15:00Z', 'p_b1', 'enc-xmid-in', 's1', "
            "'39607008', 'Lung', 'DX', 'Digital Radiography', 'i1', 'sop', 'X-Ray', "
            "'168731009', 'Long Beach')",
        )
        session.execute(
            "INSERT INTO imaging_studies VALUES "
            "('img-out', TIMESTAMPTZ '2026-01-01T00:15:00Z', 'p_b1', 'enc-xmid-out', 's2', "
            "'39607008', 'Lung', 'DX', 'Digital Radiography', 'i2', 'sop', 'X-Ray', "
            "'168731009', 'Long Beach')",
        )

        # Downstream hospital referral for empaneled p_b1 (with 1 proc + 1 imaging)
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-hosp-p_b1', TIMESTAMPTZ '2024-07-01T14:00:00Z', "
            "TIMESTAMPTZ '2024-07-01T16:00:00Z', 'p_b1', ?, 'prov-hosp', 'ambulatory', "
            "'50849002', 'Hospital visit', NULL, NULL, 'Los Angeles')",
            [hosp_uuid],
        )
        session.execute(
            "INSERT INTO procedures VALUES "
            "(TIMESTAMPTZ '2024-07-01T14:15:00Z', TIMESTAMPTZ '2024-07-01T14:45:00Z', "
            "'p_b1', 'enc-hosp-p_b1', 'SNOMED-CT', '710824005', 'CT scan procedure', "
            "NULL, NULL, 'Los Angeles')",
        )
        session.execute(
            "INSERT INTO imaging_studies VALUES "
            "('img-hosp-1', TIMESTAMPTZ '2024-07-01T14:30:00Z', 'p_b1', 'enc-hosp-p_b1', "
            "'s3', '12738006', 'Brain', 'CT', 'Computed Tomography', 'i3', 'sop', 'CT', "
            "'710824005', 'Los Angeles')",
        )

        # Unempaneled patient p_old: only 2023 C1 visit + 2024 Hospital visit (not in panel_size!)
        session.execute(
            "INSERT INTO patients VALUES "
            "('p_old', DATE '1980-05-05', NULL, 'S', 'white', 'nonhispanic', 'F', '10 St', "
            "'Los Angeles', 'CA', 'LA', '037', '90012', 34.0, -118.2, 'Los Angeles')",
        )
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-p_old-2023', TIMESTAMPTZ '2023-06-01T10:00:00Z', NULL, 'p_old', ?, "
            "'prov-CL-0002', 'wellness', '162673000', 'Old well visit', "
            "NULL, NULL, 'Los Angeles')",
            [org_uuid_by_cid["CL-0002"]],
        )
        session.execute(
            "INSERT INTO encounters VALUES "
            "('enc-p_old-hosp', TIMESTAMPTZ '2024-08-01T10:00:00Z', NULL, 'p_old', ?, "
            "'prov-hosp', 'emergency', '50849002', 'ER visit', NULL, NULL, 'Los Angeles')",
            [hosp_uuid],
        )
        session.execute(
            "INSERT INTO procedures VALUES "
            "(TIMESTAMPTZ '2024-08-01T10:15:00Z', NULL, 'p_old', 'enc-p_old-hosp', "
            "'SNOMED-CT', '80146002', 'Emergency intervention', NULL, NULL, 'Los Angeles')",
        )

        # Remaining clinics CL-0002..CL-0015: 1 active patient each (zero imaging -> explicit 0)
        for idx in range(1, 15):
            cid = f"CL-{idx + 1:04d}"
            pid = f"pat-{cid}"
            session.execute(
                "INSERT INTO patients VALUES "
                "(?, DATE '1990-02-02', NULL, 'S', 'white', 'nonhispanic', 'F', '10 St', "
                "'Pasadena', 'CA', 'LA', '037', '90012', 34.0, -118.2, 'Pasadena')",
                [pid],
            )
            session.execute(
                "INSERT INTO encounters VALUES "
                "(?, TIMESTAMPTZ '2025-02-10T09:00:00Z', NULL, ?, ?, ?, 'wellness', "
                "'162673000', 'Well visit', NULL, NULL, 'Pasadena')",
                [f"enc-{cid}", pid, org_uuid_by_cid[cid], f"prov-{cid}"],
            )

    sha_a = "a" * 64
    c2 = SimulationManifest(
        run_seed_master=20260500,
        synthea_version="4.0.0",
        reference_cutoff_date=date(2026, 1, 1),
        thread_pool_size=1,
        city_batch_specs=(
            CityBatchSpec(
                synthea_city="Long Beach", population_size=350, seed_s=11, clinician_seed_cs=21
            ),
            CityBatchSpec(
                synthea_city="Los Angeles", population_size=350, seed_s=12, clinician_seed_cs=22
            ),
            CityBatchSpec(
                synthea_city="Pasadena", population_size=350, seed_s=13, clinician_seed_cs=23
            ),
        ),
        input_clinic_registry_sha256=canonical_sha256(registry),
        table_row_counts={
            t: 1
            for t in (
                "conditions",
                "encounters",
                "imaging_studies",
                "observations",
                "organizations",
                "patients",
                "procedures",
                "providers",
            )
        },
        output_table_hashes={
            t: sha_a
            for t in (
                "conditions",
                "encounters",
                "imaging_studies",
                "observations",
                "organizations",
                "patients",
                "procedures",
                "providers",
            )
        },
    )
    audit = StagingAudit(
        table_row_counts=dict(c2.table_row_counts),
        output_table_hashes=dict(c2.output_table_hashes),
        null_encounter_audit_counts={
            "conditions": 0,
            "imaging_studies": 0,
            "observations": 1,
            "procedures": 0,
        },
        stripped_non_clinical_column_count=19,
        unexpected_csv_count=0,
    )
    return registry, c2, audit


def test_event_timestamp_24m_window_anti_fanout_birthdays_and_conservation(tmp_path: Path) -> None:
    db_path = tmp_path / "rollup_test.duckdb"
    registry, c2, audit = _setup_synthetic_duckdb(db_path)

    with DuckDbSession(db_path) as session:
        bundle = compute_clinical_rollups(
            session,
            registry,
            registry_sha256=canonical_sha256(registry),
        )
        baseline = build_and_verify_reconciliation_baseline(session, registry, c2, audit, bundle)

    assert_hygiene_clean_json(c2, "SimulationManifest")
    assert_hygiene_clean_json(bundle, "ClinicalRollupBundle", check_full_text_tokens=False)
    assert_hygiene_clean_json(baseline, "ReconciliationBaseline")

    c1_rollup = bundle.clinics[0].payload
    assert c1_rollup.clinic_id == "CL-0001"
    # 6 birthday patients empaneled at CL-0001
    assert c1_rollup.kpis.panel_size == 6
    # Encounters on CL-0001 inside [2024-01-01, 2026-01-01):
    # 6 (2024-03-15) + enc-xmid-out (2025-12-31T23:30Z) + enc-start-eq (2024-01-01T00:00Z) = 8
    assert c1_rollup.kpis.direct_clinic_encounters_24m == 8
    # Procedures on CL-0001: 2 distinct on enc-p_b1 + 1 cross-midnight IN = 3 reconciled, 4 raw
    assert c1_rollup.kpis.direct_clinic_procedures_24m == 3
    assert c1_rollup.procedure_raw_direct_24m == 4
    assert c1_rollup.procedure_collapsed_direct_24m == 1
    # Screening/counseling ("Medication reconciliation" + "Depression screening") = 2; Excision = 1
    assert c1_rollup.procedure_routine_screening_or_counseling_direct_24m == 2
    assert c1_rollup.procedure_clinical_intervention_direct_24m == 1
    # Labs on CL-0001: strictly 'laboratory' with non-null encounter in 24m window: 2
    assert c1_rollup.kpis.direct_clinic_labs_24m == 2
    # Imaging on CL-0001: 1 direct cross-midnight IN + 1 downstream hospital referral
    assert c1_rollup.kpis.direct_clinic_imaging_24m == 1
    assert c1_rollup.kpis.downstream_hospital_referrals_24m == 1
    assert c1_rollup.kpis.downstream_hospital_procedures_24m == 1
    assert c1_rollup.kpis.downstream_hospital_imaging_24m == 1

    # Cross-midnight 2024-01 bucket captures 2024-01-01T00:15Z proc/lab/imaging + enc-start-eq
    jan_2024 = c1_rollup.monthly_utilization_24m[0]
    assert jan_2024.year_month == "2024-01"
    assert jan_2024.direct_encounters == 1
    assert jan_2024.direct_procedures == 1
    assert jan_2024.direct_labs == 1
    assert jan_2024.direct_imaging == 1

    # Birthday arithmetic as of 2026-01-01:
    # 2008-01-02 -> 0-17 (1); 2008-01-01 & 1991-01-02 -> 18-34 (2);
    # 1991-01-01 -> 35-49 (1); 1961-01-02 -> 50-64 (1); 1961-01-01 -> 65+ (1)
    assert c1_rollup.panel_demographics.age_bands == {
        AgeBand.AGE_0_17: 1,
        AgeBand.AGE_18_34: 2,
        AgeBand.AGE_35_49: 1,
        AgeBand.AGE_50_64: 1,
        AgeBand.AGE_65_PLUS: 1,
    }
    assert c1_rollup.panel_demographics.sex_distribution.female == 3
    assert c1_rollup.panel_demographics.sex_distribution.male == 2
    assert c1_rollup.panel_demographics.sex_distribution.other_or_unknown == 1

    # Zero-imaging clinic CL-0002 emits explicit 0s, never None or omitted
    c2_rollup = bundle.clinics[1].payload
    assert c2_rollup.clinic_id == "CL-0002"
    assert c2_rollup.kpis.direct_clinic_imaging_24m == 0
    assert c2_rollup.kpis.downstream_hospital_imaging_24m == 0
    assert c2_rollup.imaging_by_modality == ()
    assert all(pt.direct_imaging == 0 for pt in c2_rollup.monthly_utilization_24m)

    # Active 24m panel scope & Tier 2 conservation:
    # 6 + 14 = 20 empaneled; p_old = 1 unempaneled -> 21 total staged patients
    t2 = baseline.tier2_countywide
    assert t2.total_staged_patients == 21
    assert t2.empaneled_patients == 20
    assert t2.unempaneled_patients == 1
    assert t2.encounters_24m.direct_c1_24m == 8 + 14
    assert t2.encounters_24m.downstream_empaneled_24m == 1
    assert t2.encounters_24m.unempaneled_non_c1_24m == 1
    assert t2.encounters_24m.staged_24m_grand_total == 24
    assert t2.procedures_24m_reconciled.unempaneled_non_c1_24m == 1
    assert t2.procedures_24m_reconciled.staged_24m_grand_total == 3 + 1 + 1
    assert t2.null_encounter_audit_counts["observations"] == 1
    assert classify_procedure_category("Medication reconciliation (procedure)") == (
        "routine_screening_or_counseling"
    )
    assert classify_procedure_category("Appendectomy") == "clinical_intervention"


def test_reconciliation_fails_on_empty_mini_clinic_panel(tmp_path: Path) -> None:
    db_path = tmp_path / "empty_panel.duckdb"
    registry, c2, audit = _setup_synthetic_duckdb(db_path)

    with DuckDbSession(db_path) as session:
        # Remove CL-0015 encounter so CL-0015 has panel_size == 0
        session.execute("DELETE FROM encounters WHERE id = 'enc-CL-0015'")
        bundle = compute_clinical_rollups(
            session,
            registry,
            registry_sha256=canonical_sha256(registry),
        )
        with pytest.raises(ReconciliationError, match="CL-0015"):
            build_and_verify_reconciliation_baseline(session, registry, c2, audit, bundle)
