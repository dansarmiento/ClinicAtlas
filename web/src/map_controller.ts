import * as maplibregl from "maplibre-gl";
import type {
  AddProtocolAction,
  ExpressionSpecification,
  GeoJSONSource,
  MapLayerMouseEvent,
  StyleSpecification,
} from "maplibre-gl";
import type * as GeoJSON from "geojson";
import { PMTiles, Protocol } from "pmtiles";
import { resolveAssetUrl, resolvePmtilesArchiveUrl, type RewrittenStyleSpec } from "./assets.ts";
import {
  C4_METRICS,
  type C4MetricKey,
  type ClinicSummaryFeature,
  type IsochroneBandFeature,
} from "./contracts.ts";
import type { LonLat } from "./polyline.ts";
import type { IsochroneBand, RouteMode } from "./state.ts";

export interface LegendStop {
  readonly label: string;
  readonly toneClass: string;
  readonly swatchClass: string;
  readonly value: number;
  readonly color: string;
  readonly radius: number;
}

export interface ClinicAtlasDebugSnapshot {
  readonly isLoaded: boolean;
  readonly styleLoaded: boolean;
  readonly zoom: number;
  readonly activeMetric: C4MetricKey;
  readonly clinicFeatureCount: number;
  readonly isochroneFeatureCount: number;
  readonly routeFeatureCount: number;
  readonly routeMode: RouteMode;
  readonly midpointFeatureCount: number;
  readonly selectedRingCount: number;
  readonly peerRingCount: number;
  readonly clusterCount: number;
  projectClinic(clinicId: string): { x: number; y: number } | null;
}

declare global {
  interface Window {
    __clinicAtlasDebug?: ClinicAtlasDebugSnapshot;
  }
}

const VOLUME_COLORS = ["#bae6fd", "#38bdf8", "#0284c7", "#1e3a8a"] as const;
const DRIVE_COLORS = ["#99f6e4", "#fde047", "#f59e0b", "#dc2626"] as const;
const RADII = [6.5, 9, 12, 15] as const;
const SWATCH_CLASSES = ["swatch-xs", "swatch-sm", "swatch-md", "swatch-lg"] as const;

let protocolRegistered = false;

function ensurePmtilesProtocol(): void {
  if (protocolRegistered) return;
  const protocol = new Protocol();
  const pmtilesUrl = resolvePmtilesArchiveUrl();
  protocol.add(new PMTiles(pmtilesUrl));
  maplibregl.addProtocol(
    "pmtiles",
    ((params: Parameters<AddProtocolAction>[0], abortController: AbortController) =>
      protocol.tilev4(
        params as unknown as Parameters<Protocol["tilev4"]>[0],
        abortController,
      )) as unknown as AddProtocolAction,
  );
  protocolRegistered = true;
}

function quantile(sorted: readonly number[], p: number): number {
  if (sorted.length === 0) return 0;
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.round(p * (sorted.length - 1))));
  return sorted[idx] ?? 0;
}

export function computeMetricStops(
  features: readonly ClinicSummaryFeature[],
  metric: C4MetricKey,
): LegendStop[] {
  const meta = C4_METRICS[metric];
  const tonePrefix = meta.isTravelBurden ? "tone-drv" : "tone-vol";
  const palette = meta.isTravelBurden ? DRIVE_COLORS : VOLUME_COLORS;
  const rawValues = features.map((f) => f.properties[metric]).sort((a, b) => a - b);

  if (rawValues.length === 0) {
    return [0, 1, 2, 3].map((i) => ({
      label: meta.format(0),
      toneClass: `${tonePrefix}-${i}`,
      swatchClass: SWATCH_CLASSES[i] ?? "swatch-xs",
      value: i,
      color: palette[i] ?? "#0284c7",
      radius: RADII[i] ?? 8,
    }));
  }

  const rawStops = [
    quantile(rawValues, 0.0),
    quantile(rawValues, 0.33),
    quantile(rawValues, 0.67),
    quantile(rawValues, 1.0),
  ];

  // Guarantee strictly ascending stop inputs for MapLibre interpolate expressions.
  const stops: number[] = [];
  for (let i = 0; i < 4; i += 1) {
    const base = rawStops[i] ?? 0;
    const prev = stops[i - 1];
    const val = prev !== undefined && base <= prev ? prev + 0.001 : base;
    stops.push(val);
  }

  return stops.map((val, i) => ({
    label: meta.format(rawStops[i] ?? val),
    toneClass: `${tonePrefix}-${i}`,
    swatchClass: SWATCH_CLASSES[i] ?? "swatch-xs",
    value: val,
    color: palette[i] ?? "#0284c7",
    radius: RADII[i] ?? 8,
  }));
}

export interface MapControllerCallbacks {
  onClinicClick(clinicId: string, shiftKey: boolean): void;
  onMapReady(): void;
  onMapError(message: string): void;
}

export class MapController {
  private readonly map: maplibregl.Map;
  private readonly tooltipEl: HTMLElement;
  private readonly midpointBadgeEl: HTMLElement;
  private readonly callbacks: MapControllerCallbacks;

  private activeMetric: C4MetricKey = "proc_count_24m";
  private allFeatures: readonly ClinicSummaryFeature[] = [];
  private visibleFeatures: readonly ClinicSummaryFeature[] = [];
  private selectedClinicId: string | null = null;
  private currentIsochroneCount = 0;
  private currentRouteCount = 0;
  private currentRouteMode: RouteMode = "none";
  private currentMidpointCount = 0;
  private currentSelectedRingCount = 0;
  private currentPeerRingCount = 0;
  private sourcesReady = false;

  public constructor(
    container: HTMLElement,
    tooltipEl: HTMLElement,
    midpointBadgeEl: HTMLElement,
    style: RewrittenStyleSpec,
    initialFeatures: readonly ClinicSummaryFeature[],
    callbacks: MapControllerCallbacks,
  ) {
    this.tooltipEl = tooltipEl;
    this.midpointBadgeEl = midpointBadgeEl;
    this.callbacks = callbacks;
    this.allFeatures = initialFeatures;
    this.visibleFeatures = initialFeatures;

    maplibregl.setWorkerUrl(resolveAssetUrl("./assets/maplibre-gl-worker.js"));
    ensurePmtilesProtocol();

    this.map = new maplibregl.Map({
      container,
      style: style as unknown as StyleSpecification,
      center: [-118.2437, 34.03],
      zoom: 9.5,
      minZoom: 8,
      maxZoom: 16,
      attributionControl: { compact: true },
    });

    this.map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");

    this.map.on("error", (ev: { error?: unknown }) => {
      const msg = ev.error instanceof Error ? ev.error.message : "MapLibre rendering error";
      this.callbacks.onMapError(msg);
    });

    this.map.once("load", () => {
      this.installLayers();
      this.fitToFeatures(this.allFeatures);
      this.sourcesReady = true;
      this.publishDebugSnapshot();
      this.callbacks.onMapReady();
    });

    this.map.on("idle", () => {
      this.publishDebugSnapshot();
    });
  }

  private installLayers(): void {
    const emptyFc = { type: "FeatureCollection" as const, features: [] };

    this.map.addSource("isochrones", { type: "geojson", data: emptyFc });
    this.map.addSource("route-source", { type: "geojson", data: emptyFc });
    this.map.addSource("route-midpoint-source", { type: "geojson", data: emptyFc });
    this.map.addSource("selected-ring", { type: "geojson", data: emptyFc });
    this.map.addSource("peer-ring", { type: "geojson", data: emptyFc });
    this.map.addSource("clinics", {
      type: "geojson",
      data: {
        type: "FeatureCollection",
        features: this.visibleFeatures as unknown as GeoJSON.Feature[],
      },
      promoteId: "clinic_id",
      cluster: true,
      clusterMaxZoom: 12,
      clusterRadius: 42,
    });

    // 1. Isochrone bands strictly beneath clinic markers
    this.map.addLayer({
      id: "isochrone-fill",
      type: "fill",
      source: "isochrones",
      paint: {
        "fill-color": [
          "match",
          ["get", "contour_minutes"],
          10,
          "#0284c7",
          20,
          "#38bdf8",
          30,
          "#bae6fd",
          "#bae6fd",
        ],
        "fill-opacity": [
          "match",
          ["get", "contour_minutes"],
          10,
          0.3,
          20,
          0.22,
          30,
          0.16,
          0.16,
        ],
      },
    });

    this.map.addLayer({
      id: "isochrone-outline",
      type: "line",
      source: "isochrones",
      paint: {
        "line-color": [
          "match",
          ["get", "contour_minutes"],
          10,
          "#0369a1",
          20,
          "#0284c7",
          30,
          "#0ea5e9",
          "#0ea5e9",
        ],
        "line-width": 1.6,
      },
    });

    // 2. Pairwise route lines (solid C6b vs. dashed C6a matrix-only)
    this.map.addLayer({
      id: "route-line-solid",
      type: "line",
      source: "route-source",
      filter: ["==", ["get", "mode"], "polyline"],
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": "#0f172a",
        "line-width": 4,
      },
    });

    this.map.addLayer({
      id: "route-line-dashed",
      type: "line",
      source: "route-source",
      filter: ["==", ["get", "mode"], "matrix_only"],
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": "#6d28d9",
        "line-width": 3,
        "line-dasharray": [3, 2],
      },
    });

    this.map.addLayer({
      id: "route-midpoint-label",
      type: "symbol",
      source: "route-midpoint-source",
      layout: {
        "text-field": ["get", "label"],
        "text-font": ["Noto Sans Medium"],
        "text-size": 12,
        "text-allow-overlap": true,
      },
      paint: {
        "text-color": "#0f172a",
        "text-halo-color": "#ffffff",
        "text-halo-width": 2,
      },
    });

    // 3. Clustered & unclustered clinic pins
    this.map.addLayer({
      id: "clinics-clusters",
      type: "circle",
      source: "clinics",
      filter: ["has", "point_count"],
      paint: {
        "circle-color": "#0f172a",
        "circle-radius": ["step", ["get", "point_count"], 16, 10, 20, 50, 25],
        "circle-stroke-width": 2,
        "circle-stroke-color": "#ffffff",
      },
    });

    this.map.addLayer({
      id: "clinics-cluster-count",
      type: "symbol",
      source: "clinics",
      filter: ["has", "point_count"],
      layout: {
        "text-field": ["get", "point_count_abbreviated"],
        "text-font": ["Noto Sans Medium"],
        "text-size": 12,
      },
      paint: {
        "text-color": "#ffffff",
      },
    });

    const stops = computeMetricStops(this.allFeatures, this.activeMetric);
    this.map.addLayer({
      id: "clinics-unclustered",
      type: "circle",
      source: "clinics",
      filter: ["!", ["has", "point_count"]],
      paint: {
        "circle-color": this.buildColorExpression(stops),
        "circle-radius": this.buildRadiusExpression(stops),
        "circle-stroke-width": ["case", ["boolean", ["feature-state", "selected"], false], 3, 1.5],
        "circle-stroke-color": [
          "case",
          ["boolean", ["feature-state", "selected"], false],
          "#0f172a",
          "#ffffff",
        ],
      },
    });

    // 4. Dedicated highlight rings
    this.map.addLayer({
      id: "selected-clinic-ring",
      type: "circle",
      source: "selected-ring",
      paint: {
        "circle-radius": 18,
        "circle-color": "rgba(3, 105, 161, 0.14)",
        "circle-stroke-width": 3,
        "circle-stroke-color": "#0f172a",
      },
    });

    this.map.addLayer({
      id: "peer-clinic-ring",
      type: "circle",
      source: "peer-ring",
      paint: {
        "circle-radius": 16,
        "circle-color": "rgba(109, 40, 217, 0.14)",
        "circle-stroke-width": 3,
        "circle-stroke-color": "#6d28d9",
      },
    });

    this.bindMapInteractions();
  }

  private buildColorExpression(stops: readonly LegendStop[]): ExpressionSpecification {
    const args: unknown[] = ["interpolate", ["linear"], ["get", this.activeMetric]];
    for (const stop of stops) {
      args.push(stop.value, stop.color);
    }
    return args as ExpressionSpecification;
  }

  private buildRadiusExpression(stops: readonly LegendStop[]): ExpressionSpecification {
    const args: unknown[] = ["interpolate", ["linear"], ["get", this.activeMetric]];
    for (const stop of stops) {
      args.push(stop.value, stop.radius);
    }
    return args as ExpressionSpecification;
  }

  private bindMapInteractions(): void {
    this.map.on("click", "clinics-clusters", (ev: MapLayerMouseEvent) => {
      const feat = ev.features?.[0];
      const clusterId = feat?.properties?.["cluster_id"];
      const geom = feat?.geometry;
      if (typeof clusterId !== "number" || !geom || geom.type !== "Point") return;
      const src = this.map.getSource("clinics") as GeoJSONSource | undefined;
      if (!src) return;
      void src.getClusterExpansionZoom(clusterId).then((zoom) => {
        this.map.easeTo({
          center: geom.coordinates as [number, number],
          zoom: Math.max(zoom, 13),
        });
      });
    });

    this.map.on("click", "clinics-unclustered", (ev: MapLayerMouseEvent) => {
      const feat = ev.features?.[0];
      const clinicId = feat?.properties?.["clinic_id"];
      if (typeof clinicId === "string" && clinicId.length > 0) {
        this.callbacks.onClinicClick(clinicId, ev.originalEvent.shiftKey);
      }
    });

    this.map.on("mouseenter", "clinics-clusters", () => {
      this.map.getCanvas().style.cursor = "pointer";
    });
    this.map.on("mouseleave", "clinics-clusters", () => {
      this.map.getCanvas().style.cursor = "";
    });

    this.map.on("mouseenter", "clinics-unclustered", (ev: MapLayerMouseEvent) => {
      this.map.getCanvas().style.cursor = "pointer";
      this.renderTooltip(ev);
    });
    this.map.on("mousemove", "clinics-unclustered", (ev: MapLayerMouseEvent) => {
      this.renderTooltip(ev);
    });
    this.map.on("mouseleave", "clinics-unclustered", () => {
      this.map.getCanvas().style.cursor = "";
      this.tooltipEl.classList.add("is-hidden");
    });
  }

  private renderTooltip(ev: MapLayerMouseEvent): void {
    const feat = ev.features?.[0];
    const props = feat?.properties;
    if (!props) return;
    const name = String(props["facility_name"] ?? "");
    const city = String(props["city"] ?? "");
    const id = String(props["clinic_id"] ?? "");
    const rawVal = Number(props[this.activeMetric] ?? 0);
    const meta = C4_METRICS[this.activeMetric];

    this.tooltipEl.replaceChildren();
    const titleEl = document.createElement("div");
    titleEl.textContent = name;
    const metaEl = document.createElement("div");
    metaEl.textContent = `${city} · ${id}`;
    const metricEl = document.createElement("div");
    metricEl.textContent = `${meta.label}: ${meta.format(rawVal)}`;
    this.tooltipEl.append(titleEl, metaEl, metricEl);

    const x = Math.round(ev.point.x + 14);
    const y = Math.round(ev.point.y + 14);
    this.tooltipEl.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    this.tooltipEl.classList.remove("is-hidden");
  }

  public fitToFeatures(features: readonly ClinicSummaryFeature[]): void {
    if (features.length === 0) return;
    let minLon = Infinity;
    let minLat = Infinity;
    let maxLon = -Infinity;
    let maxLat = -Infinity;
    for (const f of features) {
      const [lon, lat] = f.geometry.coordinates;
      if (lon < minLon) minLon = lon;
      if (lat < minLat) minLat = lat;
      if (lon > maxLon) maxLon = lon;
      if (lat > maxLat) maxLat = lat;
    }
    this.map.fitBounds(
      [
        [minLon, minLat],
        [maxLon, maxLat],
      ],
      { padding: { top: 96, bottom: 56, left: 60, right: 60 }, maxZoom: 13.2, duration: 0 },
    );
  }

  public setActiveMetric(metric: C4MetricKey): LegendStop[] {
    this.activeMetric = metric;
    const stops = computeMetricStops(this.allFeatures, metric);
    if (this.sourcesReady && this.map.getLayer("clinics-unclustered")) {
      this.map.setPaintProperty("clinics-unclustered", "circle-color", this.buildColorExpression(stops));
      this.map.setPaintProperty(
        "clinics-unclustered",
        "circle-radius",
        this.buildRadiusExpression(stops),
      );
    }
    this.publishDebugSnapshot();
    return stops;
  }

  public setVisibleClinics(features: readonly ClinicSummaryFeature[]): void {
    this.visibleFeatures = features;
    if (this.sourcesReady) {
      const src = this.map.getSource("clinics") as GeoJSONSource | undefined;
      src?.setData({
        type: "FeatureCollection",
        features: features as unknown as GeoJSON.Feature[],
      });
    }
    this.publishDebugSnapshot();
  }

  public setSelectedClinic(clinic: ClinicSummaryFeature | null): void {
    if (this.sourcesReady && this.selectedClinicId) {
      this.map.setFeatureState({ source: "clinics", id: this.selectedClinicId }, { selected: false });
    }
    this.selectedClinicId = clinic ? clinic.properties.clinic_id : null;
    if (this.sourcesReady && this.selectedClinicId) {
      this.map.setFeatureState({ source: "clinics", id: this.selectedClinicId }, { selected: true });
    }
    const ringFeatures = clinic ? [clinic as unknown as GeoJSON.Feature] : [];
    this.currentSelectedRingCount = ringFeatures.length;
    if (this.sourcesReady) {
      const ringSrc = this.map.getSource("selected-ring") as GeoJSONSource | undefined;
      ringSrc?.setData({ type: "FeatureCollection", features: ringFeatures });
    }
    this.publishDebugSnapshot();
  }

  public flyToClinic(clinic: ClinicSummaryFeature, minZoom = 13.4): void {
    const [lon, lat] = clinic.geometry.coordinates;
    this.map.easeTo({
      center: [lon, lat],
      zoom: Math.max(this.map.getZoom(), minZoom),
      duration: 250,
    });
  }

  public setIsochrones(
    features: readonly IsochroneBandFeature[],
    visibleBands: Record<IsochroneBand, boolean>,
  ): void {
    const filtered = features
      .filter((f) => visibleBands[f.properties.contour_minutes])
      .slice()
      .sort((a, b) => b.properties.contour_minutes - a.properties.contour_minutes);
    this.currentIsochroneCount = filtered.length;
    if (this.sourcesReady) {
      const src = this.map.getSource("isochrones") as GeoJSONSource | undefined;
      src?.setData({
        type: "FeatureCollection",
        features: filtered as unknown as GeoJSON.Feature[],
      });
    }
    this.publishDebugSnapshot();
  }

  public clearIsochrones(): void {
    this.currentIsochroneCount = 0;
    if (this.sourcesReady) {
      const src = this.map.getSource("isochrones") as GeoJSONSource | undefined;
      src?.setData({ type: "FeatureCollection", features: [] });
    }
    this.publishDebugSnapshot();
  }

  public setPairwiseRoute(
    mode: RouteMode,
    coords: readonly LonLat[],
    midpoint: LonLat,
    badgeLabel: string,
    peerClinic: ClinicSummaryFeature,
  ): void {
    this.currentRouteMode = mode;
    this.currentRouteCount = coords.length >= 2 ? 1 : 0;
    this.currentMidpointCount = 1;
    this.currentPeerRingCount = 1;

    if (this.sourcesReady) {
      const routeSrc = this.map.getSource("route-source") as GeoJSONSource | undefined;
      routeSrc?.setData({
        type: "FeatureCollection",
        features:
          coords.length >= 2
            ? [
                {
                  type: "Feature",
                  geometry: {
                    type: "LineString",
                    coordinates: coords as unknown as GeoJSON.Position[],
                  },
                  properties: { mode },
                },
              ]
            : [],
      });

      const midSrc = this.map.getSource("route-midpoint-source") as GeoJSONSource | undefined;
      midSrc?.setData({
        type: "FeatureCollection",
        features: [
          {
            type: "Feature",
            geometry: { type: "Point", coordinates: [midpoint[0], midpoint[1]] },
            properties: { label: badgeLabel },
          },
        ],
      });

      const peerSrc = this.map.getSource("peer-ring") as GeoJSONSource | undefined;
      peerSrc?.setData({
        type: "FeatureCollection",
        features: [peerClinic as unknown as GeoJSON.Feature],
      });
    }

    this.midpointBadgeEl.textContent = badgeLabel;
    this.midpointBadgeEl.classList.remove("is-hidden");
    this.publishDebugSnapshot();
  }

  public clearPairwiseRoute(): void {
    this.currentRouteMode = "none";
    this.currentRouteCount = 0;
    this.currentMidpointCount = 0;
    this.currentPeerRingCount = 0;
    if (this.sourcesReady) {
      const empty = { type: "FeatureCollection" as const, features: [] };
      (this.map.getSource("route-source") as GeoJSONSource | undefined)?.setData(empty);
      (this.map.getSource("route-midpoint-source") as GeoJSONSource | undefined)?.setData(empty);
      (this.map.getSource("peer-ring") as GeoJSONSource | undefined)?.setData(empty);
    }
    this.midpointBadgeEl.textContent = "";
    this.midpointBadgeEl.classList.add("is-hidden");
    this.publishDebugSnapshot();
  }

  private publishDebugSnapshot(): void {
    const mapRef = this.map;
    const clusters = this.sourcesReady
      ? mapRef.queryRenderedFeatures({ layers: ["clinics-clusters"] }).length
      : 0;
    window.__clinicAtlasDebug = {
      isLoaded: this.sourcesReady && mapRef.loaded(),
      styleLoaded: Boolean(mapRef.isStyleLoaded()),
      zoom: Number(mapRef.getZoom().toFixed(2)),
      activeMetric: this.activeMetric,
      clinicFeatureCount: this.visibleFeatures.length,
      isochroneFeatureCount: this.currentIsochroneCount,
      routeFeatureCount: this.currentRouteCount,
      routeMode: this.currentRouteMode,
      midpointFeatureCount: this.currentMidpointCount,
      selectedRingCount: this.currentSelectedRingCount,
      peerRingCount: this.currentPeerRingCount,
      clusterCount: clusters,
      projectClinic: (clinicId: string) => {
        const feat = this.visibleFeatures.find((f) => f.properties.clinic_id === clinicId);
        if (!feat) return null;
        const pt = mapRef.project([feat.geometry.coordinates[0], feat.geometry.coordinates[1]]);
        return { x: Number(pt.x.toFixed(1)), y: Number(pt.y.toFixed(1)) };
      },
    };
  }
}
