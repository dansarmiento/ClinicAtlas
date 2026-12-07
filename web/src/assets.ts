import type {
  ClinicDashboardShard,
  ClinicRouteShard,
  ClinicSummaryGeoJSON,
  PeerMatrixPack,
} from "./contracts.ts";

export interface RewrittenStyleSpec {
  readonly version: number;
  readonly name?: string;
  readonly glyphs: string;
  readonly sprite: string;
  readonly sources: Record<
    string,
    {
      readonly type: string;
      readonly url?: string;
      readonly attribution?: string;
    }
  >;
  readonly layers: readonly Record<string, unknown>[];
}

export function getAppBaseUrl(): URL {
  return new URL("./", document.baseURI);
}

export function resolveAssetUrl(relativePath: string): string {
  const clean = relativePath.replace(/^\.\//, "");
  return new URL(clean, getAppBaseUrl()).href;
}

export function resolvePmtilesArchiveUrl(): string {
  return resolveAssetUrl("basemap/la_mainland.pmtiles");
}

async function fetchJson<T>(relativePath: string, signal?: AbortSignal): Promise<T> {
  const url = resolveAssetUrl(relativePath);
  const response = await fetch(url, {
    method: "GET",
    headers: { Accept: "application/json" },
    ...(signal ? { signal } : {}),
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} fetching ${relativePath}`);
  }
  return (await response.json()) as T;
}

export async function loadAndRewriteStyle(signal?: AbortSignal): Promise<RewrittenStyleSpec> {
  const raw = await fetchJson<RewrittenStyleSpec>("basemap/style.json", signal);
  const glyphsBase = resolveAssetUrl("basemap/glyphs/");
  const spriteUrl = resolveAssetUrl("basemap/sprites/light");
  const pmtilesHttpUrl = resolvePmtilesArchiveUrl();

  const nextSources: RewrittenStyleSpec["sources"] = {};
  for (const [sourceId, sourceVal] of Object.entries(raw.sources)) {
    if (sourceVal.url && sourceVal.url.startsWith("pmtiles://")) {
      nextSources[sourceId] = {
        ...sourceVal,
        url: `pmtiles://${pmtilesHttpUrl}`,
      };
    } else {
      nextSources[sourceId] = sourceVal;
    }
  }

  return {
    ...raw,
    glyphs: `${glyphsBase}{fontstack}/{range}.pbf`,
    sprite: spriteUrl,
    sources: nextSources,
  };
}

export function fetchC4GeoJson(signal?: AbortSignal): Promise<ClinicSummaryGeoJSON> {
  return fetchJson<ClinicSummaryGeoJSON>("data/c4_clinic_summary.geojson", signal);
}

export function fetchC5Shard(
  clinicId: string,
  signal?: AbortSignal,
): Promise<ClinicDashboardShard> {
  return fetchJson<ClinicDashboardShard>(`data/c5/${encodeURIComponent(clinicId)}.json`, signal);
}

export function fetchC6aMatrix(signal?: AbortSignal): Promise<PeerMatrixPack> {
  return fetchJson<PeerMatrixPack>("data/c6a_peer_matrix.json", signal);
}

export function fetchC6bShard(clinicId: string, signal?: AbortSignal): Promise<ClinicRouteShard> {
  return fetchJson<ClinicRouteShard>(`data/c6b/${encodeURIComponent(clinicId)}.json`, signal);
}
