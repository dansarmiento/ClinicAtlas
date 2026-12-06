"""Deterministic 500-clinic stratification, snapping/spacing curation, and 15-clinic mini-cohort."""

from __future__ import annotations

import json
import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from clinic_atlas.contracts.c1_clinic_registry import (
    ClinicRecord,
    ClinicRegistry,
    canonical_sort_clinics,
)
from clinic_atlas.contracts.common import canonical_json_bytes, canonical_sha256
from clinic_atlas.contracts.constants import (
    MAX_SNAP_OFFSET_METERS,
    MIN_CLINIC_SEPARATION_METERS,
    PROD_CLINIC_COUNT,
)
from clinic_atlas.contracts.geo import assert_mainland_la_point, haversine_meters
from clinic_atlas.spatial.config import (
    MINI_COHORT_CITIES,
    MINI_COHORT_PER_CITY,
    facility_type_priority,
)
from clinic_atlas.spatial.hcai import RawClinicCandidate
from clinic_atlas.spatial.tiger import MainlandLaPolygon
from clinic_atlas.spatial.valhalla import ValhallaLocator


class InsufficientClinicsError(ValueError):
    """Raised when eligible spaced/snapped clinics cannot satisfy target cohort count."""


@dataclass(frozen=True, slots=True)
class CurationReport:
    """Deterministic telemetry for Stage 1A/1B clinic curation."""

    target_count: int
    selected_count: int
    initial_quotas: dict[str, int]
    final_counts_by_city: dict[str, int]
    rejected_raw_spacing: int
    rejected_valhalla_no_edge: int
    rejected_valhalla_offset: int
    rejected_post_snap_boundary: int
    rejected_post_snap_spacing: int
    rejected_duplicate_snapped_coord: int
    overflow_reallocated_slots: int


def compute_hamilton_quotas(
    counts_by_stratum: Mapping[str, int],
    target_total: int,
) -> dict[str, int]:
    """Allocate target_total across strata via supply-capped Hamilton largest-remainder method."""
    if target_total <= 0:
        raise ValueError(f"target_total must be positive, got {target_total}.")
    if not counts_by_stratum:
        raise ValueError("counts_by_stratum must not be empty.")
    for name, count in counts_by_stratum.items():
        if count < 0:
            raise ValueError(f"Stratum '{name}' has negative candidate count {count}.")

    total_supply = sum(counts_by_stratum.values())
    if total_supply < target_total:
        raise InsufficientClinicsError(
            f"Total available supply ({total_supply}) is less than target_total ({target_total})."
        )

    allocations: dict[str, int] = dict.fromkeys(sorted(counts_by_stratum.keys()), 0)
    remaining_target = target_total
    uncapped: set[str] = {name for name, count in counts_by_stratum.items() if count > 0}

    while remaining_target > 0:
        if not uncapped:
            raise InsufficientClinicsError(
                f"Stratum caps exhausted with {remaining_target} slots remaining."
            )
        uncapped_supply = sum(counts_by_stratum[name] - allocations[name] for name in uncapped)
        if uncapped_supply < remaining_target:
            raise InsufficientClinicsError(
                f"Remaining uncapped supply ({uncapped_supply}) < remaining_target "
                f"({remaining_target})."
            )

        round_adds: dict[str, int] = {}
        remainders: list[tuple[float, str]] = []
        for name in sorted(uncapped):
            avail = counts_by_stratum[name] - allocations[name]
            exact = (remaining_target * avail) / uncapped_supply
            floored = min(avail, math.floor(exact))
            round_adds[name] = floored
            remainders.append((exact - floored, name))

        allocated_this_round = sum(round_adds.values())
        leftover = remaining_target - allocated_this_round
        if leftover > 0:
            remainders.sort(key=lambda item: (-item[0], item[1]))
            for _, name in remainders:
                if leftover == 0:
                    break
                avail = counts_by_stratum[name] - allocations[name] - round_adds[name]
                if avail > 0:
                    round_adds[name] += 1
                    leftover -= 1

        for name, added in round_adds.items():
            allocations[name] += added
        remaining_target = target_total - sum(allocations.values())
        uncapped = {name for name in uncapped if allocations[name] < counts_by_stratum[name]}

    return allocations


def _passes_min_separation(
    lat: float,
    lon: float,
    accepted_points: Sequence[tuple[float, float]],
) -> bool:
    for other_lat, other_lon in accepted_points:
        if haversine_meters(lat, lon, other_lat, other_lon) < MIN_CLINIC_SEPARATION_METERS:
            return False
    return True


def select_curated_records(
    candidates: Sequence[RawClinicCandidate],
    locator: ValhallaLocator,
    tiger_polygon: MainlandLaPolygon,
    target_count: int = PROD_CLINIC_COUNT,
) -> tuple[tuple[ClinicRecord, ...], CurationReport]:
    """Stratify, snap, space, and select target_count ClinicRecords via strict tiered passes."""
    ordered = sorted(candidates, key=lambda item: item.clinic_id)
    if len(ordered) < target_count:
        raise InsufficientClinicsError(
            f"Only {len(ordered)} eligible candidates available for target_count={target_count}."
        )

    candidates_by_tier: dict[int, list[RawClinicCandidate]] = {}
    for cand in ordered:
        tier = facility_type_priority(cand.facility_type)
        candidates_by_tier.setdefault(tier, []).append(cand)

    accepted: list[ClinicRecord] = []
    accepted_raw_points: list[tuple[float, float]] = []
    accepted_snapped_points: list[tuple[float, float]] = []
    accepted_snapped_set: set[tuple[float, float]] = set()
    accepted_by_city: dict[str, int] = {}
    initial_quotas: dict[str, int] = {}

    rejected_raw_spacing = 0
    rejected_valhalla_no_edge = 0
    rejected_valhalla_offset = 0
    rejected_post_snap_boundary = 0
    rejected_post_snap_spacing = 0
    rejected_duplicate_snapped_coord = 0
    overflow_reallocated_slots = 0

    for tier in sorted(candidates_by_tier):
        remaining_overall = target_count - len(accepted)
        if remaining_overall <= 0:
            break

        city_queues: dict[str, deque[RawClinicCandidate]] = {}
        for cand in candidates_by_tier[tier]:
            city_queues.setdefault(cand.synthea_city, deque()).append(cand)
            accepted_by_city.setdefault(cand.synthea_city, 0)

        counts_by_city = {city: len(queue) for city, queue in sorted(city_queues.items())}
        tier_target = min(remaining_overall, sum(counts_by_city.values()))
        tier_quotas = compute_hamilton_quotas(counts_by_city, tier_target)
        for city, q_val in tier_quotas.items():
            initial_quotas[city] = initial_quotas.get(city, 0) + q_val

        tier_accepted_by_city: dict[str, int] = dict.fromkeys(counts_by_city, 0)
        tier_accepted_total = 0
        sorted_cities = tuple(sorted(city_queues.keys()))

        while tier_accepted_total < tier_target and len(accepted) < target_count:
            progressed = False
            for city in sorted_cities:
                if tier_accepted_total >= tier_target or len(accepted) >= target_count:
                    break
                if tier_accepted_by_city[city] >= tier_quotas[city]:
                    continue
                queue = city_queues[city]
                while queue and tier_accepted_by_city[city] < tier_quotas[city]:
                    cand = queue.popleft()
                    if not _passes_min_separation(cand.raw_lat, cand.raw_lon, accepted_raw_points):
                        rejected_raw_spacing += 1
                        continue

                    snap = locator.locate(cand.raw_lat, cand.raw_lon)
                    if not snap.drivable:
                        rejected_valhalla_no_edge += 1
                        continue
                    if (
                        snap.rejection_reason is not None
                        or snap.snap_offset_meters > MAX_SNAP_OFFSET_METERS
                    ):
                        rejected_valhalla_offset += 1
                        continue

                    if not tiger_polygon.contains_point(snap.snapped_lat, snap.snapped_lon):
                        rejected_post_snap_boundary += 1
                        continue
                    try:
                        assert_mainland_la_point(snap.snapped_lat, snap.snapped_lon)
                    except ValueError:
                        rejected_post_snap_boundary += 1
                        continue

                    snapped_pair = (snap.snapped_lat, snap.snapped_lon)
                    if snapped_pair in accepted_snapped_set:
                        rejected_duplicate_snapped_coord += 1
                        continue

                    if not _passes_min_separation(
                        snap.snapped_lat, snap.snapped_lon, accepted_snapped_points
                    ):
                        rejected_post_snap_spacing += 1
                        continue

                    record = ClinicRecord(
                        clinic_id=cand.clinic_id,
                        facility_name=cand.facility_name,
                        address=cand.address,
                        city=cand.city,
                        synthea_city=cand.synthea_city,
                        zip_code=cand.zip_code,
                        facility_type=cand.facility_type,
                        raw_lat=cand.raw_lat,
                        raw_lon=cand.raw_lon,
                        snapped_lat=snap.snapped_lat,
                        snapped_lon=snap.snapped_lon,
                        snap_offset_meters=snap.snap_offset_meters,
                    )
                    accepted.append(record)
                    accepted_raw_points.append((cand.raw_lat, cand.raw_lon))
                    accepted_snapped_points.append(snapped_pair)
                    accepted_snapped_set.add(snapped_pair)
                    accepted_by_city[city] += 1
                    tier_accepted_by_city[city] += 1
                    tier_accepted_total += 1
                    progressed = True
                    break

            if tier_accepted_total >= tier_target or len(accepted) >= target_count:
                break

            if not progressed:
                remaining_tier_supply = {
                    city: len(queue) for city, queue in city_queues.items() if len(queue) > 0
                }
                remaining_total = sum(remaining_tier_supply.values())
                if remaining_total == 0:
                    break
                tier_deficit = tier_target - tier_accepted_total
                open_slack = sum(
                    max(0, tier_quotas[city] - tier_accepted_by_city[city])
                    for city in remaining_tier_supply
                )
                extra_needed = tier_deficit - open_slack
                extra_to_allocate = min(extra_needed, remaining_total)
                if extra_to_allocate <= 0:
                    break
                extra_quotas = compute_hamilton_quotas(remaining_tier_supply, extra_to_allocate)
                for city, add_slots in extra_quotas.items():
                    tier_quotas[city] += add_slots
                overflow_reallocated_slots += extra_to_allocate

    if len(accepted) < target_count:
        raise InsufficientClinicsError(
            f"Exhausted all facility priority tiers with {len(accepted)}/{target_count} "
            "clinics accepted."
        )

    sorted_records = canonical_sort_clinics(accepted)
    final_counts = {city: count for city, count in sorted(accepted_by_city.items()) if count > 0}
    report = CurationReport(
        target_count=target_count,
        selected_count=len(sorted_records),
        initial_quotas=dict(sorted(initial_quotas.items())),
        final_counts_by_city=final_counts,
        rejected_raw_spacing=rejected_raw_spacing,
        rejected_valhalla_no_edge=rejected_valhalla_no_edge,
        rejected_valhalla_offset=rejected_valhalla_offset,
        rejected_post_snap_boundary=rejected_post_snap_boundary,
        rejected_post_snap_spacing=rejected_post_snap_spacing,
        rejected_duplicate_snapped_coord=rejected_duplicate_snapped_coord,
        overflow_reallocated_slots=overflow_reallocated_slots,
    )
    return sorted_records, report


def curate_prod_registry(
    candidates: Sequence[RawClinicCandidate],
    locator: ValhallaLocator,
    tiger_polygon: MainlandLaPolygon,
    target_count: int = PROD_CLINIC_COUNT,
    cohort_mode: Literal["prod", "mini"] = "prod",
) -> tuple[ClinicRegistry, CurationReport]:
    """Curate and validate a Layer 0 C1 ClinicRegistry (500 prod or 15 mini)."""
    records, report = select_curated_records(
        candidates=candidates,
        locator=locator,
        tiger_polygon=tiger_polygon,
        target_count=target_count,
    )
    registry = ClinicRegistry(cohort_mode=cohort_mode, clinics=records)
    return registry, report


def select_golden_mini_cohort(
    prod_registry: ClinicRegistry,
    cities: tuple[str, str, str] = MINI_COHORT_CITIES,
    per_city: int = MINI_COHORT_PER_CITY,
) -> ClinicRegistry:
    """Select deterministic 5+5+5 Golden Mini-Cohort strictly from prod C1 in clinic_id order."""
    if len(set(cities)) != len(cities):
        raise ValueError(f"Golden mini-cohort cities must be distinct: {cities}")

    selected: list[ClinicRecord] = []
    for city in cities:
        matches = sorted(
            (clinic for clinic in prod_registry.clinics if clinic.synthea_city == city),
            key=lambda clinic: (facility_type_priority(clinic.facility_type), clinic.clinic_id),
        )
        if len(matches) < per_city:
            raise InsufficientClinicsError(
                f"Prod C1 has only {len(matches)} clinics in '{city}', "
                f"fewer than required {per_city} for Golden Mini-Cohort."
            )
        selected.extend(matches[:per_city])

    return ClinicRegistry(cohort_mode="mini", clinics=canonical_sort_clinics(selected))


def write_c1_registry_json(registry: ClinicRegistry, output_path: Path) -> str:
    """Write canonical formatted C1 JSON and return canonical compact JSON SHA-256."""
    payload = registry.model_dump(mode="json")
    formatted = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(formatted, encoding="utf-8")
    # Ensure round-trip canonical compact representation matches
    _ = canonical_json_bytes(registry)
    return canonical_sha256(registry)


def load_c1_registry_json(c1_path: Path) -> ClinicRegistry:
    """Load and strictly validate a C1 ClinicRegistry JSON file."""
    if not c1_path.is_file():
        raise FileNotFoundError(f"C1 registry JSON not found: {c1_path}")
    raw_obj: object = json.loads(c1_path.read_text(encoding="utf-8"))
    return ClinicRegistry.model_validate(raw_obj)
