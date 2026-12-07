import {
  AGE_BAND_ORDER,
  type MonthlyUtilizationPoint,
  type PanelDemographics,
} from "./contracts.ts";

const SVG_NS = "http:" + "//www.w3.org/2000/svg";

export type TrendSeriesKey =
  | "direct_procedures"
  | "direct_labs"
  | "direct_encounters"
  | "direct_imaging"
  | "downstream_hospital_referrals";

export const TREND_SERIES_LABELS: Record<TrendSeriesKey, string> = {
  direct_procedures: "Direct Procedures",
  direct_labs: "Direct Labs",
  direct_encounters: "Direct Encounters",
  direct_imaging: "Direct Imaging",
  downstream_hospital_referrals: "Hospital Referrals",
};

function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number>,
): SVGElementTagNameMap[K] {
  const el = document.createElementNS(SVG_NS, tag) as SVGElementTagNameMap[K];
  for (const [key, val] of Object.entries(attrs)) {
    el.setAttribute(key, String(val));
  }
  return el;
}

export function buildMonthlyTrendSvg(
  points: readonly MonthlyUtilizationPoint[],
  seriesKey: TrendSeriesKey,
): SVGSVGElement {
  const width = 360;
  const height = 128;
  const padLeft = 36;
  const padRight = 10;
  const padTop = 12;
  const padBottom = 24;
  const innerW = width - padLeft - padRight;
  const innerH = height - padTop - padBottom;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": `24-month ${TREND_SERIES_LABELS[seriesKey]} trend`,
  });

  const values = points.map((pt) => pt[seriesKey]);
  const maxVal = Math.max(1, ...values);

  svg.appendChild(
    svgEl("line", {
      x1: padLeft,
      y1: padTop,
      x2: padLeft,
      y2: padTop + innerH,
      class: "svg-axis",
    }),
  );
  svg.appendChild(
    svgEl("line", {
      x1: padLeft,
      y1: padTop + innerH,
      x2: padLeft + innerW,
      y2: padTop + innerH,
      class: "svg-axis",
    }),
  );

  const maxLabel = svgEl("text", { x: 2, y: padTop + 8, class: "svg-label" });
  maxLabel.textContent = String(maxVal);
  svg.appendChild(maxLabel);

  const zeroLabel = svgEl("text", { x: 2, y: padTop + innerH, class: "svg-label" });
  zeroLabel.textContent = "0";
  svg.appendChild(zeroLabel);

  if (points.length > 0) {
    const pathParts: string[] = [];
    const denom = Math.max(1, points.length - 1);
    for (let i = 0; i < points.length; i += 1) {
      const val = values[i] ?? 0;
      const x = padLeft + (i / denom) * innerW;
      const y = padTop + innerH - (val / maxVal) * innerH;
      pathParts.push(`${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`);
    }
    svg.appendChild(
      svgEl("path", {
        d: pathParts.join(" "),
        class: "svg-line-direct",
      }),
    );

    const firstPt = points[0];
    const lastPt = points[points.length - 1];
    if (firstPt) {
      const firstLbl = svgEl("text", { x: padLeft, y: height - 5, class: "svg-label" });
      firstLbl.textContent = firstPt.year_month;
      svg.appendChild(firstLbl);
    }
    if (lastPt) {
      const lastLbl = svgEl("text", {
        x: width - padRight - 44,
        y: height - 5,
        class: "svg-label",
      });
      lastLbl.textContent = lastPt.year_month;
      svg.appendChild(lastLbl);
    }
  }

  return svg;
}

export function buildAgeBandsSvg(demographics: PanelDemographics): SVGSVGElement {
  const width = 360;
  const rowHeight = 20;
  const height = AGE_BAND_ORDER.length * rowHeight + 8;
  const labelW = 46;
  const countW = 44;
  const barMaxW = width - labelW - countW - 10;
  const maxBand = Math.max(
    1,
    ...AGE_BAND_ORDER.map((band) => demographics.age_bands[band] ?? 0),
  );

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": "Panel age band distribution",
  });

  AGE_BAND_ORDER.forEach((band, idx) => {
    const count = demographics.age_bands[band] ?? 0;
    const y = idx * rowHeight + 4;
    const barW = Math.max(0, (count / maxBand) * barMaxW);

    const lbl = svgEl("text", { x: 2, y: y + 12, class: "svg-label" });
    lbl.textContent = band;
    svg.appendChild(lbl);

    svg.appendChild(
      svgEl("rect", {
        x: labelW,
        y: y + 2,
        width: barW.toFixed(1),
        height: 12,
        rx: 2,
        class: "svg-bar-age",
      }),
    );

    const val = svgEl("text", {
      x: labelW + barMaxW + 6,
      y: y + 12,
      class: "svg-label",
    });
    val.textContent = String(count);
    svg.appendChild(val);
  });

  return svg;
}

export function buildSexDistributionSvg(demographics: PanelDemographics): SVGSVGElement {
  const width = 360;
  const height = 40;
  const { female, male, other_or_unknown } = demographics.sex_distribution;
  const total = Math.max(1, female + male + other_or_unknown);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": "Panel sex distribution",
  });

  const barW = width - 4;
  const wFemale = (female / total) * barW;
  const wMale = (male / total) * barW;
  const wOther = Math.max(0, barW - wFemale - wMale);

  svg.appendChild(
    svgEl("rect", { x: 2, y: 4, width: wFemale.toFixed(1), height: 14, class: "svg-bar-female" }),
  );
  svg.appendChild(
    svgEl("rect", {
      x: (2 + wFemale).toFixed(1),
      y: 4,
      width: wMale.toFixed(1),
      height: 14,
      class: "svg-bar-male",
    }),
  );
  if (wOther > 0.5) {
    svg.appendChild(
      svgEl("rect", {
        x: (2 + wFemale + wMale).toFixed(1),
        y: 4,
        width: wOther.toFixed(1),
        height: 14,
        class: "svg-bar-other",
      }),
    );
  }

  const caption = svgEl("text", { x: 2, y: 33, class: "svg-label" });
  caption.textContent = `Female: ${female} (${((female / total) * 100).toFixed(0)}%)  |  Male: ${male} (${((male / total) * 100).toFixed(0)}%)  |  Other/Unk: ${other_or_unknown}`;
  svg.appendChild(caption);

  return svg;
}
