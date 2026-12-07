"""Off-repo DuckDB clinical staging, billing-column stripping, FK closure & C2 hashing."""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from clinic_atlas.clinical.config import (
    CORE_TABLES,
    DISALLOWED_STAGED_COLUMN_TOKENS,
    NULLABLE_ENCOUNTER_CHILD_TABLES,
    WINDOW_END_DATE,
    BillingQuarantineError,
    CohortMode,
    ForeignKeyClosureError,
    OrganizationConflictError,
    OutpatientClosureError,
    UuidCollisionError,
)
from clinic_atlas.clinical.db import DuckDbSession
from clinic_atlas.clinical.synthea import C1ProviderMapping, SyntheaBatchResult
from clinic_atlas.contracts import (
    RUN_SEED_MASTER,
    ClinicRegistry,
    SimulationManifest,
    canonical_sha256,
    canonical_sort_city_batches,
)
from clinic_atlas.contracts.constants import REQUIRED_THREAD_POOL_SIZE

# Exact Synthea v4.0.0 CSVConstants headers for the 8 core tables.
EXPECTED_RAW_HEADERS: dict[str, tuple[str, ...]] = {
    "conditions": ("START", "STOP", "PATIENT", "ENCOUNTER", "SYSTEM", "CODE", "DESCRIPTION"),
    "encounters": (
        "Id",
        "START",
        "STOP",
        "PATIENT",
        "ORGANIZATION",
        "PROVIDER",
        "PAYER",
        "ENCOUNTERCLASS",
        "CODE",
        "DESCRIPTION",
        "BASE_ENCOUNTER_COST",
        "TOTAL_CLAIM_COST",
        "PAYER_COVERAGE",
        "REASONCODE",
        "REASONDESCRIPTION",
    ),
    "imaging_studies": (
        "Id",
        "DATE",
        "PATIENT",
        "ENCOUNTER",
        "SERIES_UID",
        "BODYSITE_CODE",
        "BODYSITE_DESCRIPTION",
        "MODALITY_CODE",
        "MODALITY_DESCRIPTION",
        "INSTANCE_UID",
        "SOP_CODE",
        "SOP_DESCRIPTION",
        "PROCEDURE_CODE",
    ),
    "observations": (
        "DATE",
        "PATIENT",
        "ENCOUNTER",
        "CATEGORY",
        "CODE",
        "DESCRIPTION",
        "VALUE",
        "UNITS",
        "TYPE",
    ),
    "organizations": (
        "Id",
        "NAME",
        "ADDRESS",
        "CITY",
        "STATE",
        "ZIP",
        "LAT",
        "LON",
        "PHONE",
        "REVENUE",
        "UTILIZATION",
    ),
    "patients": (
        "Id",
        "BIRTHDATE",
        "DEATHDATE",
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "MIDDLE",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "MARITAL",
        "RACE",
        "ETHNICITY",
        "GENDER",
        "BIRTHPLACE",
        "ADDRESS",
        "CITY",
        "STATE",
        "COUNTY",
        "FIPS",
        "ZIP",
        "LAT",
        "LON",
        "HEALTHCARE_EXPENSES",
        "HEALTHCARE_COVERAGE",
        "INCOME",
    ),
    "procedures": (
        "START",
        "STOP",
        "PATIENT",
        "ENCOUNTER",
        "SYSTEM",
        "CODE",
        "DESCRIPTION",
        "BASE_COST",
        "REASONCODE",
        "REASONDESCRIPTION",
    ),
    "providers": (
        "Id",
        "ORGANIZATION",
        "NAME",
        "GENDER",
        "SPECIALITY",
        "ADDRESS",
        "CITY",
        "STATE",
        "ZIP",
        "LAT",
        "LON",
        "ENCOUNTERS",
        "PROCEDURES",
    ),
}

# Exact non-clinical / billing / financial / unused PII columns stripped at DuckDB ingest.
STRIPPED_RAW_COLUMNS: dict[str, tuple[str, ...]] = {
    "conditions": (),
    "encounters": ("PAYER", "BASE_ENCOUNTER_COST", "TOTAL_CLAIM_COST", "PAYER_COVERAGE"),
    "imaging_studies": (),
    "observations": (),
    "organizations": ("REVENUE",),
    "patients": (
        "SSN",
        "DRIVERS",
        "PASSPORT",
        "PREFIX",
        "FIRST",
        "MIDDLE",
        "LAST",
        "SUFFIX",
        "MAIDEN",
        "BIRTHPLACE",
        "HEALTHCARE_EXPENSES",
        "HEALTHCARE_COVERAGE",
        "INCOME",
    ),
    "procedures": ("BASE_COST",),
    "providers": (),
}

STRIPPED_NON_CLINICAL_COLUMN_COUNT: int = sum(len(cols) for cols in STRIPPED_RAW_COLUMNS.values())


@dataclass(frozen=True, slots=True)
class StagingAudit:
    """Deterministic audit summary emitted during DuckDB staging and C2 hashing."""

    table_row_counts: dict[str, int]
    output_table_hashes: dict[str, str]
    null_encounter_audit_counts: dict[str, int]
    stripped_non_clinical_column_count: int
    unexpected_csv_count: int


def _normalize_clean_name(name: str) -> str:
    return " ".join(name.replace(",", " ").replace("\r", "").replace("\n", "").split()).upper()


def _create_staging_tables(session: DuckDbSession) -> None:
    statements = (
        """
        CREATE TABLE c1_clinics (
            clinic_id        VARCHAR PRIMARY KEY,
            synthea_org_uuid VARCHAR UNIQUE NOT NULL,
            facility_name    VARCHAR NOT NULL,
            synthea_city     VARCHAR NOT NULL,
            snapped_lat      DOUBLE NOT NULL,
            snapped_lon      DOUBLE NOT NULL
        )
        """,
        """
        CREATE TABLE patients (
            id         VARCHAR NOT NULL,
            birthdate  DATE NOT NULL,
            deathdate  DATE,
            marital    VARCHAR,
            race       VARCHAR,
            ethnicity  VARCHAR,
            gender     VARCHAR NOT NULL,
            address    VARCHAR,
            city       VARCHAR,
            state      VARCHAR,
            county     VARCHAR,
            fips       VARCHAR,
            zip        VARCHAR,
            lat        DOUBLE,
            lon        DOUBLE,
            batch_city VARCHAR NOT NULL
        )
        """,
        """
        CREATE TABLE organizations_raw (
            id          VARCHAR NOT NULL,
            name        VARCHAR NOT NULL,
            address     VARCHAR,
            city        VARCHAR,
            state       VARCHAR,
            zip         VARCHAR,
            lat         DOUBLE,
            lon         DOUBLE,
            phone       VARCHAR,
            utilization BIGINT
        )
        """,
        """
        CREATE TABLE organizations (
            id          VARCHAR PRIMARY KEY,
            name        VARCHAR NOT NULL,
            address     VARCHAR,
            city        VARCHAR,
            state       VARCHAR,
            zip         VARCHAR,
            lat         DOUBLE,
            lon         DOUBLE,
            phone       VARCHAR,
            utilization BIGINT
        )
        """,
        """
        CREATE TABLE providers (
            id           VARCHAR NOT NULL,
            organization VARCHAR NOT NULL,
            name         VARCHAR NOT NULL,
            gender       VARCHAR,
            speciality   VARCHAR,
            address      VARCHAR,
            city         VARCHAR,
            state        VARCHAR,
            zip          VARCHAR,
            lat          DOUBLE,
            lon          DOUBLE,
            encounters   BIGINT,
            procedures   BIGINT,
            batch_city   VARCHAR NOT NULL
        )
        """,
        """
        CREATE TABLE encounters (
            id                VARCHAR NOT NULL,
            start_ts          TIMESTAMPTZ NOT NULL,
            stop_ts           TIMESTAMPTZ,
            patient           VARCHAR NOT NULL,
            organization      VARCHAR NOT NULL,
            provider          VARCHAR NOT NULL,
            encounterclass    VARCHAR NOT NULL,
            code              VARCHAR NOT NULL,
            description       VARCHAR NOT NULL,
            reasoncode        VARCHAR,
            reasondescription VARCHAR,
            batch_city        VARCHAR NOT NULL
        )
        """,
        """
        CREATE TABLE procedures (
            start_ts          TIMESTAMPTZ NOT NULL,
            stop_ts           TIMESTAMPTZ,
            patient           VARCHAR NOT NULL,
            encounter         VARCHAR,
            code_system       VARCHAR,
            code              VARCHAR NOT NULL,
            description       VARCHAR NOT NULL,
            reasoncode        VARCHAR,
            reasondescription VARCHAR,
            batch_city        VARCHAR NOT NULL
        )
        """,
        """
        CREATE TABLE observations (
            obs_ts      TIMESTAMPTZ NOT NULL,
            patient     VARCHAR NOT NULL,
            encounter   VARCHAR,
            category    VARCHAR,
            code        VARCHAR NOT NULL,
            description VARCHAR NOT NULL,
            obs_value   VARCHAR,
            units       VARCHAR,
            obs_type    VARCHAR,
            batch_city  VARCHAR NOT NULL
        )
        """,
        """
        CREATE TABLE imaging_studies (
            id                   VARCHAR NOT NULL,
            study_ts             TIMESTAMPTZ NOT NULL,
            patient              VARCHAR NOT NULL,
            encounter            VARCHAR,
            series_uid           VARCHAR,
            bodysite_code        VARCHAR,
            bodysite_description VARCHAR,
            modality_code        VARCHAR,
            modality_description VARCHAR,
            instance_uid         VARCHAR,
            sop_code             VARCHAR,
            sop_description      VARCHAR,
            procedure_code       VARCHAR,
            batch_city           VARCHAR NOT NULL
        )
        """,
        """
        CREATE TABLE conditions (
            start_date  DATE NOT NULL,
            stop_date   DATE,
            patient     VARCHAR NOT NULL,
            encounter   VARCHAR,
            code_system VARCHAR,
            code        VARCHAR NOT NULL,
            description VARCHAR NOT NULL,
            batch_city  VARCHAR NOT NULL
        )
        """,
    )
    for stmt in statements:
        session.execute(stmt)


def _validate_raw_csv_header(table_name: str, csv_path: Path) -> None:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
    if header is None:
        raise ValueError(f"CSV file '{csv_path}' is empty (missing header row).")
    expected = EXPECTED_RAW_HEADERS[table_name]
    missing = [col for col in expected if col not in header]
    if missing:
        raise ValueError(
            f"Synthea CSV '{csv_path}' for table '{table_name}' missing expected columns: {missing}"
        )


def _insert_batch_tables(session: DuckDbSession, batch_result: SyntheaBatchResult) -> None:
    city = batch_result.batch.synthea_city
    paths = batch_result.csv_paths
    for table_name in CORE_TABLES:
        _validate_raw_csv_header(table_name, paths[table_name])

    csv_opts = (
        "header=true, all_varchar=true, nullstr='', quote='\"', escape='\"', strict_mode=true"
    )

    session.execute(
        f"""
        INSERT INTO patients
        SELECT
            Id AS id,
            CAST(BIRTHDATE AS DATE) AS birthdate,
            TRY_CAST(DEATHDATE AS DATE) AS deathdate,
            MARITAL AS marital,
            RACE AS race,
            ETHNICITY AS ethnicity,
            GENDER AS gender,
            ADDRESS AS address,
            CITY AS city,
            STATE AS state,
            COUNTY AS county,
            FIPS AS fips,
            ZIP AS zip,
            TRY_CAST(LAT AS DOUBLE) AS lat,
            TRY_CAST(LON AS DOUBLE) AS lon,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        """,
        [city, paths["patients"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO organizations_raw
        SELECT
            Id AS id,
            NAME AS name,
            ADDRESS AS address,
            CITY AS city,
            STATE AS state,
            ZIP AS zip,
            TRY_CAST(LAT AS DOUBLE) AS lat,
            TRY_CAST(LON AS DOUBLE) AS lon,
            PHONE AS phone,
            TRY_CAST(UTILIZATION AS BIGINT) AS utilization
        FROM read_csv(?, {csv_opts})
        """,
        [paths["organizations"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO providers
        SELECT
            Id AS id,
            ORGANIZATION AS organization,
            NAME AS name,
            GENDER AS gender,
            SPECIALITY AS speciality,
            ADDRESS AS address,
            CITY AS city,
            STATE AS state,
            ZIP AS zip,
            TRY_CAST(LAT AS DOUBLE) AS lat,
            TRY_CAST(LON AS DOUBLE) AS lon,
            TRY_CAST(ENCOUNTERS AS BIGINT) AS encounters,
            TRY_CAST(PROCEDURES AS BIGINT) AS procedures,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        """,
        [city, paths["providers"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO encounters
        SELECT
            Id AS id,
            CAST(START AS TIMESTAMPTZ) AS start_ts,
            TRY_CAST(STOP AS TIMESTAMPTZ) AS stop_ts,
            PATIENT AS patient,
            ORGANIZATION AS organization,
            PROVIDER AS provider,
            ENCOUNTERCLASS AS encounterclass,
            CODE AS code,
            DESCRIPTION AS description,
            REASONCODE AS reasoncode,
            REASONDESCRIPTION AS reasondescription,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        """,
        [city, paths["encounters"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO procedures
        SELECT
            CAST(START AS TIMESTAMPTZ) AS start_ts,
            TRY_CAST(STOP AS TIMESTAMPTZ) AS stop_ts,
            PATIENT AS patient,
            ENCOUNTER AS encounter,
            SYSTEM AS code_system,
            CODE AS code,
            DESCRIPTION AS description,
            REASONCODE AS reasoncode,
            REASONDESCRIPTION AS reasondescription,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        """,
        [city, paths["procedures"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO observations
        SELECT
            CAST(DATE AS TIMESTAMPTZ) AS obs_ts,
            PATIENT AS patient,
            ENCOUNTER AS encounter,
            CATEGORY AS category,
            CODE AS code,
            DESCRIPTION AS description,
            VALUE AS obs_value,
            UNITS AS units,
            TYPE AS obs_type,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        WHERE NOT (
            NULLIF(TRIM(COALESCE(ENCOUNTER, '')), '') IS NULL
            AND NULLIF(TRIM(COALESCE(CATEGORY, '')), '') IS NULL
            AND UPPER(TRIM(COALESCE(CODE, ''))) IN ('QALY', 'DALY', 'QOLS')
        )
        """,
        [city, paths["observations"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO imaging_studies
        SELECT
            Id AS id,
            CAST(DATE AS TIMESTAMPTZ) AS study_ts,
            PATIENT AS patient,
            ENCOUNTER AS encounter,
            SERIES_UID AS series_uid,
            BODYSITE_CODE AS bodysite_code,
            BODYSITE_DESCRIPTION AS bodysite_description,
            MODALITY_CODE AS modality_code,
            MODALITY_DESCRIPTION AS modality_description,
            INSTANCE_UID AS instance_uid,
            SOP_CODE AS sop_code,
            SOP_DESCRIPTION AS sop_description,
            PROCEDURE_CODE AS procedure_code,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        """,
        [city, paths["imaging_studies"].as_posix()],
    )

    session.execute(
        f"""
        INSERT INTO conditions
        SELECT
            CAST(START AS DATE) AS start_date,
            TRY_CAST(STOP AS DATE) AS stop_date,
            PATIENT AS patient,
            ENCOUNTER AS encounter,
            SYSTEM AS code_system,
            CODE AS code,
            DESCRIPTION AS description,
            ? AS batch_city
        FROM read_csv(?, {csv_opts})
        """,
        [city, paths["conditions"].as_posix()],
    )


def _deduplicate_organizations(session: DuckDbSession) -> None:
    conflicts = session.fetchall(
        """
        SELECT id
        FROM organizations_raw
        GROUP BY id
        HAVING COUNT(DISTINCT {
            'name': name,
            'address': address,
            'city': city,
            'state': state,
            'zip': zip,
            'lat': lat,
            'lon': lon,
            'phone': phone
        }) > 1
        ORDER BY id
        """
    )
    if conflicts:
        conflict_ids = [str(row[0]) for row in conflicts[:10]]
        raise OrganizationConflictError(
            f"Shared organization UUIDs carry conflicting attributes across batches: {conflict_ids}"
        )

    session.execute(
        """
        INSERT INTO organizations
        SELECT
            id,
            name,
            address,
            city,
            state,
            zip,
            lat,
            lon,
            phone,
            CAST(SUM(COALESCE(utilization, 0)) AS BIGINT) AS utilization
        FROM organizations_raw
        GROUP BY id, name, address, city, state, zip, lat, lon, phone
        """
    )
    session.execute("DROP TABLE organizations_raw")


def _assert_zero_billing_columns(session: DuckDbSession) -> None:
    for table_name in CORE_TABLES:
        for col in session.table_columns(table_name):
            norm = col.strip().lower()
            for token in DISALLOWED_STAGED_COLUMN_TOKENS:
                if token in norm:
                    raise BillingQuarantineError(
                        f"Disallowed billing/financial column '{col}' found in staged table "
                        f"'{table_name}' (matched token '{token}')."
                    )


def _assert_uuid_uniqueness(session: DuckDbSession) -> None:
    for table_name in ("patients", "encounters", "providers"):
        dup_rows = session.fetchall(
            f"""
            SELECT id, COUNT(*) AS cnt
            FROM {table_name}
            GROUP BY id
            HAVING COUNT(*) > 1
            ORDER BY id
            LIMIT 10
            """
        )
        if dup_rows:
            sample = [(str(row[0]), row[1]) for row in dup_rows]
            raise UuidCollisionError(
                f"Cross-batch UUID collision detected in '{table_name}': {sample}"
            )


def _assert_c1_organization_parity(
    session: DuckDbSession,
    *,
    cohort_mode: CohortMode,
) -> None:
    if cohort_mode == "mini":
        missing_rows = session.fetchall(
            """
            SELECT c.clinic_id
            FROM c1_clinics c
            LEFT JOIN organizations o ON c.synthea_org_uuid = o.id
            WHERE o.id IS NULL
            ORDER BY c.clinic_id
            """
        )
        if missing_rows:
            missing_ids = [str(row[0]) for row in missing_rows]
            raise OrganizationConflictError(
                f"Missing {len(missing_ids)} C1 clinic(s) in staged organizations for mini cohort: "
                f"{missing_ids}"
            )

    rows = session.fetchall(
        """
        SELECT
            c.clinic_id,
            c.facility_name,
            o.name,
            c.snapped_lat,
            o.lat,
            c.snapped_lon,
            o.lon
        FROM c1_clinics c
        INNER JOIN organizations o ON c.synthea_org_uuid = o.id
        ORDER BY c.clinic_id
        """
    )
    for row in rows:
        clinic_id = str(row[0])
        c1_name = _normalize_clean_name(str(row[1]))
        org_name = _normalize_clean_name(str(row[2]))
        if c1_name != org_name:
            raise OrganizationConflictError(
                f"Organization name mismatch for {clinic_id}: C1={c1_name!r}, org={org_name!r}"
            )
        c1_lat, org_lat = row[3], row[4]
        c1_lon, org_lon = row[5], row[6]
        if (
            isinstance(c1_lat, (int, float))
            and isinstance(org_lat, (int, float))
            and isinstance(c1_lon, (int, float))
            and isinstance(org_lon, (int, float))
        ):
            if (
                abs(float(c1_lat) - float(org_lat)) > 1e-5
                or abs(float(c1_lon) - float(org_lon)) > 1e-5
            ):
                raise OrganizationConflictError(
                    f"Organization coordinate mismatch for {clinic_id}: "
                    f"C1=({c1_lat}, {c1_lon}), org=({org_lat}, {org_lon})"
                )
        else:
            raise OrganizationConflictError(
                f"Missing coordinate on staged organization for {clinic_id}."
            )


def _assert_fk_and_outpatient_closure(session: DuckDbSession) -> dict[str, int]:
    for child in ("encounters", *NULLABLE_ENCOUNTER_CHILD_TABLES):
        orphan_patients = session.fetch_int(
            f"""
            SELECT COUNT(*)
            FROM {child} ch
            LEFT JOIN patients p ON ch.patient = p.id
            WHERE p.id IS NULL
            """
        )
        if orphan_patients != 0:
            raise ForeignKeyClosureError(
                f"Table '{child}' has {orphan_patients} orphan PATIENT foreign keys."
            )

    null_encounter_counts: dict[str, int] = {}
    for child in NULLABLE_ENCOUNTER_CHILD_TABLES:
        orphan_enc = session.fetch_int(
            f"""
            SELECT COUNT(*)
            FROM {child} ch
            LEFT JOIN encounters e ON ch.encounter = e.id
            WHERE ch.encounter IS NOT NULL
              AND TRIM(ch.encounter) <> ''
              AND e.id IS NULL
            """
        )
        if orphan_enc != 0:
            raise ForeignKeyClosureError(
                f"Table '{child}' has {orphan_enc} orphan non-null ENCOUNTER foreign keys."
            )
        null_cnt = session.fetch_int(
            f"""
            SELECT COUNT(*)
            FROM {child}
            WHERE encounter IS NULL OR TRIM(encounter) = ''
            """
        )
        null_encounter_counts[child] = null_cnt

    orphan_enc_org = session.fetch_int(
        """
        SELECT COUNT(*)
        FROM encounters e
        LEFT JOIN organizations o ON e.organization = o.id
        WHERE o.id IS NULL
        """
    )
    if orphan_enc_org != 0:
        raise ForeignKeyClosureError(
            f"Table 'encounters' has {orphan_enc_org} orphan ORGANIZATION foreign keys."
        )

    orphan_enc_prov = session.fetch_int(
        """
        SELECT COUNT(*)
        FROM encounters e
        LEFT JOIN providers p ON e.provider = p.id
        WHERE p.id IS NULL
        """
    )
    if orphan_enc_prov != 0:
        raise ForeignKeyClosureError(
            f"Table 'encounters' has {orphan_enc_prov} orphan PROVIDER foreign keys."
        )

    orphan_prov_org = session.fetch_int(
        """
        SELECT COUNT(*)
        FROM providers p
        LEFT JOIN organizations o ON p.organization = o.id
        WHERE o.id IS NULL
        """
    )
    if orphan_prov_org != 0:
        raise ForeignKeyClosureError(
            f"Table 'providers' has {orphan_prov_org} orphan ORGANIZATION foreign keys."
        )

    leaked_outpatient = session.fetch_int(
        """
        SELECT COUNT(*)
        FROM encounters e
        LEFT JOIN c1_clinics c ON e.organization = c.synthea_org_uuid
        WHERE LOWER(TRIM(e.encounterclass)) IN ('wellness', 'urgentcare')
          AND c.clinic_id IS NULL
        """
    )
    if leaked_outpatient != 0:
        raise OutpatientClosureError(
            f"Detected {leaked_outpatient} WELLNESS/URGENTCARE encounters routed outside C1 "
            f"(possible VA/IHS or hospital leakage)."
        )

    return dict(sorted(null_encounter_counts.items()))


def _format_canonical_cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        utc_dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _compute_canonical_table_hashes(
    session: DuckDbSession,
) -> tuple[dict[str, int], dict[str, str]]:
    row_counts: dict[str, int] = {}
    table_hashes: dict[str, str] = {}

    for table_name in sorted(CORE_TABLES):
        info_rows = session.fetchall(f"PRAGMA table_info('{table_name}')")
        col_specs: list[tuple[str, str]] = []
        for info in info_rows:
            name, dtype = info[1], info[2]
            if not isinstance(name, str) or not isinstance(dtype, str):
                raise RuntimeError(f"Unexpected column metadata for {table_name}: {info!r}")
            col_specs.append((name, dtype.upper()))

        cols = [name for name, _ in col_specs]
        select_exprs = [
            (
                f"strftime(timezone('UTC', t.{name}), '%Y-%m-%dT%H:%M:%SZ')"
                if "TIME ZONE" in dtype or dtype == "TIMESTAMPTZ"
                else f"t.{name}"
            )
            for name, dtype in col_specs
        ]
        order_expr = ", ".join(f"t.{name} ASC NULLS LAST" for name in cols)
        row_counts[table_name] = session.fetch_int(f"SELECT COUNT(*) FROM {table_name}")

        hasher = hashlib.sha256()
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(cols)
        hasher.update(buf.getvalue().encode("utf-8"))

        query = f"SELECT {', '.join(select_exprs)} FROM {table_name} t ORDER BY {order_expr}"
        for row_batch in session.iter_batches(query, batch_size=50_000):
            for row in row_batch:
                buf.seek(0)
                buf.truncate(0)
                writer.writerow([_format_canonical_cell(cell) for cell in row])
                hasher.update(buf.getvalue().encode("utf-8"))

        table_hashes[table_name] = hasher.hexdigest()

    return row_counts, table_hashes


def stage_synthea_batches_to_duckdb(
    *,
    db_path: Path,
    registry: ClinicRegistry,
    provider_mappings: Sequence[C1ProviderMapping],
    batch_results: Sequence[SyntheaBatchResult],
    synthea_version: str,
) -> tuple[SimulationManifest, StagingAudit]:
    """Stage 8 utilization-only Synthea CSV tables into DuckDB, enforce closures, and emit C2."""
    wal_path = db_path.with_name(db_path.name + ".wal")
    for candidate in (db_path, wal_path):
        if candidate.exists():
            candidate.unlink()

    ordered_batches = sorted(batch_results, key=lambda item: item.batch.synthea_city)
    with DuckDbSession(db_path) as session:
        _create_staging_tables(session)
        session.executemany(
            """
            INSERT INTO c1_clinics (
                clinic_id, synthea_org_uuid, facility_name, synthea_city, snapped_lat, snapped_lon
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    mapping.clinic_id,
                    mapping.synthea_org_uuid,
                    mapping.facility_name,
                    mapping.synthea_city,
                    mapping.snapped_lat,
                    mapping.snapped_lon,
                )
                for mapping in provider_mappings
            ],
        )

        for batch_result in ordered_batches:
            _insert_batch_tables(session, batch_result)

        _deduplicate_organizations(session)
        _assert_zero_billing_columns(session)
        _assert_uuid_uniqueness(session)
        _assert_c1_organization_parity(session, cohort_mode=registry.cohort_mode)
        null_encounter_counts = _assert_fk_and_outpatient_closure(session)
        row_counts, table_hashes = _compute_canonical_table_hashes(session)

    c2_manifest = SimulationManifest(
        run_seed_master=RUN_SEED_MASTER,
        synthea_version=synthea_version,
        reference_cutoff_date=WINDOW_END_DATE,
        thread_pool_size=REQUIRED_THREAD_POOL_SIZE,
        city_batch_specs=canonical_sort_city_batches([item.batch for item in ordered_batches]),
        input_clinic_registry_sha256=canonical_sha256(registry),
        table_row_counts=row_counts,
        output_table_hashes=table_hashes,
    )
    audit = StagingAudit(
        table_row_counts=row_counts,
        output_table_hashes=table_hashes,
        null_encounter_audit_counts=null_encounter_counts,
        stripped_non_clinical_column_count=STRIPPED_NON_CLINICAL_COLUMN_COUNT,
        unexpected_csv_count=0,
    )
    return c2_manifest, audit
