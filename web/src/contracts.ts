export type C4MetricKey =
  | "proc_count_24m"
  | "lab_count_24m"
  | "img_count_24m"
  | "panel_size"
  | "median_drive_seconds";

export interface C4MetricMeta {
  readonly key: C4MetricKey;
  readonly label: string;
  readonly shortUnit: string;
  readonly isTravelBurden: boolean;
  format(rawValue: number): string;
}

export const C4_METRIC_ORDER: readonly C4MetricKey[] = [
  "proc_count_24m",
  "lab_count_24m",
  "img_count_24m",
  "panel_size",
  "median_drive_seconds",
];

export const C4_METRICS: Record<C4MetricKey, C4MetricMeta> = {
  proc_count_24m: {
    key: "proc_count_24m",
    label: "24m Procedures",
    shortUnit: "procs",
    isTravelBurden: false,
    format: (v) => Math.round(v).toLocaleString("en-US"),
  },
  lab_count_24m: {
    key: "lab_count_24m",
    label: "24m LOINC Labs",
    shortUnit: "labs",
    isTravelBurden: false,
    format: (v) => Math.round(v).toLocaleString("en-US"),
  },
  img_count_24m: {
    key: "img_count_24m",
    label: "24m Imaging Studies",
    shortUnit: "studies",
    isTravelBurden: false,
    format: (v) => Math.round(v).toLocaleString("en-US"),
  },
  panel_size: {
    key: "panel_size",
    label: "Empaneled Patients",
    shortUnit: "patients",
    isTravelBurden: false,
    format: (v) => Math.round(v).toLocaleString("en-US"),
  },
  median_drive_seconds: {
    key: "median_drive_seconds",
    label: "Median Drive Time (min)",
    shortUnit: "min",
    isTravelBurden: true,
    format: (v) => `${(v / 60).toFixed(1)} min`,
  },
};

export interface ClinicSummaryProperties {
  readonly clinic_id: string;
  readonly snapped_lon: number;
  readonly snapped_lat: number;
  readonly facility_name: string;
  readonly city: string;
  readonly panel_size: number;
  readonly proc_count_24m: number;
  readonly lab_count_24m: number;
  readonly img_count_24m: number;
  readonly median_drive_seconds: number;
  readonly catchment_20m_patients: number;
}

export interface ClinicSummaryFeature {
  readonly type: "Feature";
  readonly geometry: {
    readonly type: "Point";
    readonly coordinates: readonly [number, number];
  };
  readonly properties: ClinicSummaryProperties;
}

export interface ClinicSummaryGeoJSON {
  readonly type: "FeatureCollection";
  readonly features: readonly ClinicSummaryFeature[];
}

export interface ClinicMetadata {
  readonly clinic_id: string;
  readonly facility_name: string;
  readonly address: string;
  readonly city: string;
  readonly synthea_city: string;
  readonly zip_code: string;
  readonly facility_type: string;
  readonly snapped_lat: number;
  readonly snapped_lon: number;
}

export interface WindowBounds {
  readonly window_start_date: string;
  readonly window_end_date: string;
  readonly window_months: 24;
}

export interface HeadlineKPIs {
  readonly panel_size: number;
  readonly direct_clinic_encounters_24m: number;
  readonly direct_clinic_procedures_24m: number;
  readonly direct_clinic_labs_24m: number;
  readonly direct_clinic_imaging_24m: number;
  readonly downstream_hospital_referrals_24m: number;
  readonly downstream_hospital_procedures_24m: number;
  readonly downstream_hospital_imaging_24m: number;
  readonly median_drive_seconds: number;
  readonly catchment_20m_patients: number;
  readonly reassigned_from_straight_line_pct: number;
}

export interface SnomedProcedureCount {
  readonly snomed_code: string;
  readonly description: string;
  readonly count_24m: number;
}

export interface LoincLabCount {
  readonly loinc_code: string;
  readonly description: string;
  readonly category: "laboratory";
  readonly count_24m: number;
}

export interface ImagingModalityCount {
  readonly modality: string;
  readonly body_site: string;
  readonly direct_count_24m: number;
  readonly referral_count_24m: number;
  readonly total_count_24m: number;
}

export interface MonthlyUtilizationPoint {
  readonly year_month: string;
  readonly direct_encounters: number;
  readonly direct_procedures: number;
  readonly direct_labs: number;
  readonly direct_imaging: number;
  readonly downstream_hospital_referrals: number;
}

export type AgeBandKey = "0-17" | "18-34" | "35-49" | "50-64" | "65+";

export const AGE_BAND_ORDER: readonly AgeBandKey[] = ["0-17", "18-34", "35-49", "50-64", "65+"];

export interface PanelDemographics {
  readonly age_bands: Record<AgeBandKey, number>;
  readonly sex_distribution: {
    readonly female: number;
    readonly male: number;
    readonly other_or_unknown: number;
  };
}

export interface IsochroneBandFeature {
  readonly type: "Feature";
  readonly geometry: {
    readonly type: "Polygon" | "MultiPolygon";
    readonly coordinates: unknown;
  };
  readonly properties: {
    readonly contour_minutes: 10 | 20 | 30;
    readonly area_sq_km: number;
    readonly patient_count: number;
  };
}

export interface IsochroneFeatureCollection {
  readonly type: "FeatureCollection";
  readonly features: readonly IsochroneBandFeature[];
}

export interface NearestPeerSummary {
  readonly peer_clinic_id: string;
  readonly facility_name: string;
  readonly city: string;
  readonly drive_seconds: number;
  readonly drive_tenths_mile: number;
}

export interface ClinicDashboardShard {
  readonly schema_version: "1.0";
  readonly cohort_mode: "prod" | "mini";
  readonly clinic_metadata: ClinicMetadata;
  readonly window_bounds: WindowBounds;
  readonly headline_kpis: HeadlineKPIs;
  readonly top_procedures_by_snomed: readonly SnomedProcedureCount[];
  readonly top_labs_by_loinc: readonly LoincLabCount[];
  readonly imaging_by_modality: readonly ImagingModalityCount[];
  readonly monthly_utilization_24m: readonly MonthlyUtilizationPoint[];
  readonly panel_demographics: PanelDemographics;
  readonly isochrone_10_20_30_geojson: IsochroneFeatureCollection;
  readonly nearest_15_peers: readonly NearestPeerSummary[];
}

export interface PeerMatrixPack {
  readonly schema_version: "1.0";
  readonly cohort_mode: "prod" | "mini";
  readonly clinic_id_index_order: readonly string[];
  readonly duration_seconds_matrix: readonly number[];
  readonly distance_tenths_mile_matrix: readonly number[];
}

export interface ClinicRouteShard {
  readonly schema_version: "1.0";
  readonly cohort_mode: "prod" | "mini";
  readonly origin_clinic_id: string;
  readonly polyline_precision: 5;
  readonly peer_polylines: Readonly<Record<string, string>>;
}

export interface PairwiseMatrixLookup {
  readonly durationSeconds: number;
  readonly distanceTenthsMile: number;
  readonly driveMinutesText: string;
  readonly driveMilesText: string;
}

export function formatDriveMinutes(seconds: number): string {
  return `${(seconds / 60).toFixed(1)} min`;
}

export function formatMilesFromTenths(tenths: number): string {
  return `${(tenths / 10).toFixed(1)} mi`;
}

export function lookupPeerMatrix(
  matrix: PeerMatrixPack,
  originClinicId: string,
  peerClinicId: string,
): PairwiseMatrixLookup {
  const n = matrix.clinic_id_index_order.length;
  const i = matrix.clinic_id_index_order.indexOf(originClinicId);
  const j = matrix.clinic_id_index_order.indexOf(peerClinicId);
  if (i < 0 || j < 0) {
    throw new Error(`Missing clinic pair (${originClinicId}, ${peerClinicId}) in C6a peer matrix.`);
  }
  const idx = i * n + j;
  const sec = matrix.duration_seconds_matrix[idx];
  const tenths = matrix.distance_tenths_mile_matrix[idx];
  if (sec === undefined || tenths === undefined) {
    throw new Error(`Invalid C6a matrix index ${idx} for (${originClinicId}, ${peerClinicId}).`);
  }
  return {
    durationSeconds: sec,
    distanceTenthsMile: tenths,
    driveMinutesText: formatDriveMinutes(sec),
    driveMilesText: formatMilesFromTenths(tenths),
  };
}
