import "maplibre-gl/dist/maplibre-gl.css";
import "../styles/main.css";
import { fetchC4GeoJson, fetchC5Shard, fetchC6bShard, loadAndRewriteStyle } from "./assets.ts";
import { lookupPeerMatrix, type C4MetricKey, type ClinicSummaryFeature } from "./contracts.ts";
import { DashboardController } from "./dashboard.ts";
import { HudController } from "./hud.ts";
import { MapController } from "./map_controller.ts";
import {
  decodePrecision5ToLonLat,
  polylineMidpoint,
  straightMidpoint,
  type LonLat,
} from "./polyline.ts";
import {
  createInitialAppState,
  SessionDataStore,
  syncAppDomAttributes,
  type IsochroneBand,
  type RouteMode,
} from "./state.ts";

async function bootstrap(): Promise<void> {
  const rootEl = document.getElementById("clinic-atlas-app") as HTMLElement;
  const mapEl = document.getElementById("map") as HTMLElement;
  const tooltipEl = document.getElementById("map-tooltip") as HTMLElement;
  const midpointBadgeEl = document.getElementById("route-midpoint-badge") as HTMLElement;
  const statusBannerEl = document.getElementById("status-banner") as HTMLElement;

  const state = createInitialAppState();
  const store = new SessionDataStore();
  let activeAbort: AbortController | null = null;
  let mapController: MapController | null = null;

  const showError = (message: string): void => {
    statusBannerEl.textContent = message;
    statusBannerEl.classList.remove("is-hidden");
  };

  const clearError = (): void => {
    statusBannerEl.textContent = "";
    statusBannerEl.classList.add("is-hidden");
  };

  const getFilteredFeatures = (): readonly ClinicSummaryFeature[] => {
    const city = state.selectedCity;
    const q = state.searchQuery.trim().toLowerCase();
    return store.allFeatures.filter((feat) => {
      if (city.length > 0 && feat.properties.city !== city) return false;
      if (q.length > 0) {
        const matchName = feat.properties.facility_name.toLowerCase().includes(q);
        const matchId = feat.properties.clinic_id.toLowerCase().includes(q);
        return matchName || matchId;
      }
      return true;
    });
  };

  const refreshFilterView = (): void => {
    const filtered = getFilteredFeatures();
    hud.updateVisibleCount(filtered.length, store.allFeatures.length);
    hud.renderSearchResults(state.searchQuery, filtered);
    mapController?.setVisibleClinics(filtered);
  };

  const teardownComparisonToS1 = (): void => {
    state.selectionSeq += 1;
    if (state.uiState === "S2") {
      state.uiState = "S1";
    }
    state.peerClinicId = null;
    state.routeMode = "none";
    state.comparePickMode = false;
    mapController?.clearPairwiseRoute();
    dashboard.hidePairwiseCard();
    syncAppDomAttributes(rootEl, state);
    if (state.selectedClinicId) {
      const shard = store.c5Cache.get(state.selectedClinicId);
      if (shard) {
        dashboard.renderClinicDrawer(
          shard,
          store.allFeatures,
          store.totalCohortPatients,
          state.visibleBands,
          null,
          false,
        );
      }
    }
  };

  const teardownToS0 = (): void => {
    activeAbort?.abort();
    activeAbort = null;
    state.selectionSeq += 1;
    state.uiState = "S0";
    state.selectedClinicId = null;
    state.peerClinicId = null;
    state.routeMode = "none";
    state.comparePickMode = false;
    mapController?.clearPairwiseRoute();
    mapController?.clearIsochrones();
    mapController?.setSelectedClinic(null);
    dashboard.hidePairwiseCard();
    dashboard.hideClinicDrawer();
    syncAppDomAttributes(rootEl, state);
  };

  const selectPrimaryClinic = async (clinicId: string, flyTo = false): Promise<void> => {
    const feature = store.featureById.get(clinicId);
    if (!feature) return;

    clearError();
    activeAbort?.abort();
    const controller = new AbortController();
    activeAbort = controller;
    state.selectionSeq += 1;
    const seq = state.selectionSeq;

    // Cleanly tear down any active S2 comparison before loading new primary clinic
    state.uiState = "S1";
    state.selectedClinicId = clinicId;
    state.peerClinicId = null;
    state.routeMode = "none";
    state.comparePickMode = false;
    dashboard.clearLoadedClinicMarker();
    mapController?.clearPairwiseRoute();
    dashboard.hidePairwiseCard();
    mapController?.setSelectedClinic(feature);
    if (flyTo) {
      mapController?.flyToClinic(feature, 13.4);
    }
    syncAppDomAttributes(rootEl, state);

    // DOC-06 Tier 3 background C6a fetch begins lazily on first S1 interaction
    const c6aPromise = store.ensureC6aMatrix();

    try {
      const cachedC5 = store.c5Cache.get(clinicId);
      const cachedC6b = store.c6bCache.get(clinicId);

      const [c5, c6b] = await Promise.all([
        cachedC5 ? Promise.resolve(cachedC5) : fetchC5Shard(clinicId, controller.signal),
        cachedC6b ? Promise.resolve(cachedC6b) : fetchC6bShard(clinicId, controller.signal),
      ]);

      if (seq !== state.selectionSeq || controller.signal.aborted) {
        return;
      }

      store.c5Cache.set(clinicId, c5);
      store.c6bCache.set(clinicId, c6b);

      mapController?.setIsochrones(c5.isochrone_10_20_30_geojson.features, state.visibleBands);
      dashboard.renderClinicDrawer(
        c5,
        store.allFeatures,
        store.totalCohortPatients,
        state.visibleBands,
        state.peerClinicId,
        state.comparePickMode,
      );
      void c6aPromise.catch(() => {
        // Handled explicitly if user enters S2
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      if (seq === state.selectionSeq) {
        showError(err instanceof Error ? err.message : "Failed to load clinic shard");
      }
    }
  };

  const enterPairwiseComparison = async (peerClinicId: string): Promise<void> => {
    const originId = state.selectedClinicId;
    if (!originId || originId === peerClinicId) return;
    const originFeature = store.featureById.get(originId);
    const destFeature = store.featureById.get(peerClinicId);
    if (!originFeature || !destFeature) return;

    clearError();
    const seq = state.selectionSeq;

    try {
      const [c6a, c6b] = await Promise.all([
        store.ensureC6aMatrix(),
        store.c6bCache.get(originId)
          ? Promise.resolve(store.c6bCache.get(originId)!)
          : fetchC6bShard(originId),
      ]);

      if (seq !== state.selectionSeq || state.selectedClinicId !== originId) {
        return;
      }
      store.c6bCache.set(originId, c6b);

      const matrixMetrics = lookupPeerMatrix(c6a, originId, peerClinicId);
      const encodedRoute = c6b.peer_polylines[peerClinicId];

      let routeMode: RouteMode;
      let coords: readonly LonLat[];
      let midpoint: LonLat;

      if (encodedRoute && encodedRoute.length > 0) {
        routeMode = "polyline";
        coords = decodePrecision5ToLonLat(encodedRoute, c6b.polyline_precision);
        midpoint = polylineMidpoint(coords);
      } else {
        routeMode = "matrix_only";
        const a: LonLat = [originFeature.geometry.coordinates[0], originFeature.geometry.coordinates[1]];
        const b: LonLat = [destFeature.geometry.coordinates[0], destFeature.geometry.coordinates[1]];
        coords = [a, b];
        midpoint = straightMidpoint(a, b);
      }

      const badgeLabel = `${matrixMetrics.driveMilesText} · ${matrixMetrics.driveMinutesText}`;
      state.uiState = "S2";
      state.peerClinicId = peerClinicId;
      state.routeMode = routeMode;
      state.comparePickMode = false;
      syncAppDomAttributes(rootEl, state);

      mapController?.setPairwiseRoute(routeMode, coords, midpoint, badgeLabel, destFeature);
      dashboard.renderPairwiseCard(originFeature, destFeature, matrixMetrics, routeMode);

      const originC5 = store.c5Cache.get(originId);
      if (originC5) {
        dashboard.renderClinicDrawer(
          originC5,
          store.allFeatures,
          store.totalCohortPatients,
          state.visibleBands,
          peerClinicId,
          false,
        );
      }
    } catch (err) {
      if (seq === state.selectionSeq) {
        showError(err instanceof Error ? err.message : "Failed to load peer route comparison");
      }
    }
  };

  const hud = new HudController({
    onMetricChange: (metric: C4MetricKey) => {
      state.activeMetric = metric;
      syncAppDomAttributes(rootEl, state);
      if (mapController) {
        const stops = mapController.setActiveMetric(metric);
        hud.renderLegend(metric, stops);
      }
    },
    onCityFilterChange: (city: string) => {
      state.selectedCity = city;
      syncAppDomAttributes(rootEl, state);
      refreshFilterView();
    },
    onSearchQueryChange: (query: string) => {
      state.searchQuery = query;
      refreshFilterView();
    },
    onSearchSelectClinic: (clinicId: string) => {
      state.searchQuery = "";
      hud.syncInputs(state.activeMetric, state.selectedCity, "");
      hud.hideSearchResults();
      refreshFilterView();
      void selectPrimaryClinic(clinicId, true);
    },
    onResetFilters: () => {
      state.selectedCity = "";
      state.searchQuery = "";
      hud.syncInputs(state.activeMetric, "", "");
      hud.hideSearchResults();
      syncAppDomAttributes(rootEl, state);
      refreshFilterView();
      mapController?.fitToFeatures(store.allFeatures);
    },
  });

  const dashboard = new DashboardController({
    onCloseDrawer: () => teardownToS0(),
    onToggleIsochroneBand: (band: IsochroneBand, visible: boolean) => {
      state.visibleBands = { ...state.visibleBands, [band]: visible };
      if (state.selectedClinicId) {
        const c5 = store.c5Cache.get(state.selectedClinicId);
        if (c5) {
          mapController?.setIsochrones(c5.isochrone_10_20_30_geojson.features, state.visibleBands);
        }
      }
    },
    onSelectPeerComparison: (peerId: string) => {
      void enterPairwiseComparison(peerId);
    },
    onToggleComparePickMode: () => {
      if (!state.selectedClinicId) return;
      state.comparePickMode = !state.comparePickMode;
      syncAppDomAttributes(rootEl, state);
      const c5 = store.c5Cache.get(state.selectedClinicId);
      if (c5) {
        dashboard.renderClinicDrawer(
          c5,
          store.allFeatures,
          store.totalCohortPatients,
          state.visibleBands,
          state.peerClinicId,
          state.comparePickMode,
        );
      }
    },
    onCloseComparison: () => teardownComparisonToS1(),
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if (state.uiState === "S2") {
      teardownComparisonToS1();
    } else if (state.uiState === "S1") {
      teardownToS0();
    }
  });

  syncAppDomAttributes(rootEl, state);

  try {
    // DOC-06 Tier 1 Startup: style.json + .pmtiles (HTTP 206) + C4 GeoJSON ONLY
    const [style, c4] = await Promise.all([loadAndRewriteStyle(), fetchC4GeoJson()]);
    store.setC4Features(c4.features);
    hud.populateCities(c4.features);
    hud.syncInputs(state.activeMetric, state.selectedCity, state.searchQuery);
    hud.updateVisibleCount(c4.features.length, c4.features.length);

    mapController = new MapController(
      mapEl,
      tooltipEl,
      midpointBadgeEl,
      style,
      c4.features,
      {
        onClinicClick: (clinicId: string, shiftKey: boolean) => {
          if (
            state.selectedClinicId &&
            clinicId !== state.selectedClinicId &&
            (state.comparePickMode || shiftKey)
          ) {
            void enterPairwiseComparison(clinicId);
            return;
          }
          void selectPrimaryClinic(clinicId, false);
        },
        onMapReady: () => {
          if (mapController) {
            const stops = mapController.setActiveMetric(state.activeMetric);
            hud.renderLegend(state.activeMetric, stops);
          }
        },
        onMapError: (message: string) => {
          showError(message);
        },
      },
    );
  } catch (err) {
    showError(err instanceof Error ? err.message : "Failed to initialize ClinicAtlas");
  }
}

void bootstrap();
