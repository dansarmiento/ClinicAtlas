export type LonLat = readonly [number, number];

/**
 * Decode a precision-5 encoded polyline ([lat, lon] order) strictly into
 * GeoJSON [lon, lat] coordinate tuples.
 */
export function decodePrecision5ToLonLat(encoded: string, precision = 5): LonLat[] {
  const factor = 10 ** precision;
  const coords: LonLat[] = [];
  let index = 0;
  let lat = 0;
  let lon = 0;

  while (index < encoded.length) {
    let shift = 0;
    let result = 0;
    let byte = 0;
    do {
      byte = encoded.charCodeAt(index) - 63;
      index += 1;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20 && index < encoded.length);
    const dLat = (result & 1) !== 0 ? ~(result >> 1) : result >> 1;
    lat += dLat;

    shift = 0;
    result = 0;
    do {
      byte = encoded.charCodeAt(index) - 63;
      index += 1;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20 && index < encoded.length);
    const dLon = (result & 1) !== 0 ? ~(result >> 1) : result >> 1;
    lon += dLon;

    coords.push([Number((lon / factor).toFixed(precision)), Number((lat / factor).toFixed(precision))]);
  }
  return coords;
}

function approxSegmentLength(a: LonLat, b: LonLat): number {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  return Math.hypot(dx, dy);
}

/**
 * Compute the geometric midpoint along a GeoJSON [lon, lat] polyline.
 */
export function polylineMidpoint(coords: readonly LonLat[]): LonLat {
  const first = coords[0];
  if (!first) {
    return [-118.2437, 34.0522];
  }
  if (coords.length === 1) {
    return first;
  }
  let total = 0;
  for (let i = 1; i < coords.length; i += 1) {
    const prev = coords[i - 1];
    const curr = coords[i];
    if (prev && curr) {
      total += approxSegmentLength(prev, curr);
    }
  }
  if (total <= 0) {
    return first;
  }
  const half = total / 2;
  let walked = 0;
  for (let i = 1; i < coords.length; i += 1) {
    const prev = coords[i - 1];
    const curr = coords[i];
    if (!prev || !curr) continue;
    const seg = approxSegmentLength(prev, curr);
    if (walked + seg >= half && seg > 0) {
      const t = (half - walked) / seg;
      return [
        Number((prev[0] + (curr[0] - prev[0]) * t).toFixed(6)),
        Number((prev[1] + (curr[1] - prev[1]) * t).toFixed(6)),
      ];
    }
    walked += seg;
  }
  return coords[coords.length - 1] ?? first;
}

export function straightMidpoint(a: LonLat, b: LonLat): LonLat {
  return [Number(((a[0] + b[0]) / 2).toFixed(6)), Number(((a[1] + b[1]) / 2).toFixed(6))];
}
