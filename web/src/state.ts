import type {
  C4MetricKey,
  ClinicDashboardShard,
  ClinicRouteShard,
  ClinicSummaryFeature,
  PeerMatrixPack,
} from "./contracts.ts";
import { fetchC6aMatrix } from "./assets.ts";

export type UiMode = "S0" | "S1" | "S2";
export type RouteMode = "none" | "polyline" | "matrix_only";
export type IsochroneBand = 10 | 20 | 30;

export interface AppState {
  uiState: UiMode;
  selectedClinicId: string | null;
  peerClinicId: string | null;
  routeMode: RouteMode;
  activeMetric: C4MetricKey;
  selectedCity: string;
  searchQuery: string;
  comparePickMode: boolean;
  visibleBands: Record<IsochroneBand, boolean>;
  selectionSeq: number;
}

export class SessionDataStore {
  public allFeatures: readonly ClinicSummaryFeature[] = [];
  public readonly featureById = new Map<string, ClinicSummaryFeature>();
  public totalCohortPatients = 0;

  public readonly c5Cache = new Map<string, ClinicDashboardShard>();
  public readonly c6bCache = new Map<string, ClinicRouteShard>();
  private c6aPromise: Promise<PeerMatrixPack> | null = null;
  private c6aResolved: PeerMatrixPack | null = null;

  public setC4Features(features: readonly ClinicSummaryFeature[]): void {
    this.allFeatures = features;
    this.featureById.clear();
    let totalPatients = 0;
    for (const feat of features) {
      this.featureById.set(feat.properties.clinic_id, feat);
      totalPatients += feat.properties.panel_size;
    }
    this.totalCohortPatients = totalPatients;
  }

  /**
   * DOC-06 Three-Tier Lazy Loading:
   * Never invoked at S0 startup; triggered only when entering S1 or S2.
   */
  public ensureC6aMatrix(): Promise<PeerMatrixPack> {
    if (this.c6aResolved) {
      return Promise.resolve(this.c6aResolved);
    }
    if (!this.c6aPromise) {
      this.c6aPromise = fetchC6aMatrix()
        .then((pack) => {
          this.c6aResolved = pack;
          return pack;
        })
        .catch((err: unknown) => {
          this.c6aPromise = null;
          throw err;
        });
    }
    return this.c6aPromise;
  }
}

export function createInitialAppState(): AppState {
  return {
    uiState: "S0",
    selectedClinicId: null,
    peerClinicId: null,
    routeMode: "none",
    activeMetric: "proc_count_24m",
    selectedCity: "",
    searchQuery: "",
    comparePickMode: false,
    visibleBands: { 10: true, 20: true, 30: true },
    selectionSeq: 0,
  };
}

export function syncAppDomAttributes(rootEl: HTMLElement, state: AppState): void {
  rootEl.dataset["uiState"] = state.uiState;
  rootEl.dataset["selectedClinic"] = state.selectedClinicId ?? "";
  rootEl.dataset["peerClinic"] = state.peerClinicId ?? "";
  rootEl.dataset["routeMode"] = state.routeMode;
  rootEl.dataset["activeMetric"] = state.activeMetric;
  rootEl.dataset["cityFilter"] = state.selectedCity;
  rootEl.dataset["comparePickMode"] = state.comparePickMode ? "true" : "false";
}
