import {
  buildAgeBandsSvg,
  buildMonthlyTrendSvg,
  buildSexDistributionSvg,
  TREND_SERIES_LABELS,
  type TrendSeriesKey,
} from "./charts.ts";
import {
  formatDriveMinutes,
  formatMilesFromTenths,
  type ClinicDashboardShard,
  type ClinicSummaryFeature,
  type PairwiseMatrixLookup,
} from "./contracts.ts";
import type { IsochroneBand, RouteMode } from "./state.ts";

export interface DashboardCallbacks {
  onCloseDrawer(): void;
  onToggleIsochroneBand(band: IsochroneBand, visible: boolean): void;
  onSelectPeerComparison(peerClinicId: string): void;
  onToggleComparePickMode(): void;
  onCloseComparison(): void;
}

function makeKpiCard(
  label: string,
  value: string,
  variant: "direct" | "referral",
  testId: string,
): HTMLElement {
  const card = document.createElement("div");
  card.className = `kpi-card ${variant === "direct" ? "kpi-card-direct" : "kpi-card-referral"}`;
  const lbl = document.createElement("span");
  lbl.className = "kpi-label";
  lbl.textContent = label;
  const val = document.createElement("span");
  val.className = "kpi-value";
  val.dataset["testid"] = testId;
  val.textContent = value;
  card.append(lbl, val);
  return card;
}

function formatSignedDelta(originVal: number, peerVal: number, formatter: (v: number) => string): string {
  const diff = peerVal - originVal;
  const sign = diff > 0 ? "+" : diff < 0 ? "-" : "";
  return `${sign}${formatter(Math.abs(diff))}`;
}

export class DashboardController {
  private readonly drawerEl: HTMLElement;
  private readonly pairwiseEl: HTMLElement;
  private readonly callbacks: DashboardCallbacks;
  private activeTrendSeries: TrendSeriesKey = "direct_procedures";

  public constructor(callbacks: DashboardCallbacks) {
    this.callbacks = callbacks;
    this.drawerEl = document.getElementById("clinic-drawer") as HTMLElement;
    this.pairwiseEl = document.getElementById("pairwise-card") as HTMLElement;
  }

  public renderClinicDrawer(
    shard: ClinicDashboardShard,
    allFeatures: readonly ClinicSummaryFeature[],
    totalCohortPatients: number,
    visibleBands: Record<IsochroneBand, boolean>,
    selectedPeerId: string | null,
    comparePickMode: boolean,
  ): void {
    this.drawerEl.replaceChildren();

    // Section 1: Identity & Spatial Attribution
    const sec1 = document.createElement("section");
    sec1.className = "drawer-section";
    sec1.dataset["testid"] = "section-identity";

    const header = document.createElement("div");
    header.className = "drawer-header";

    const titleWrap = document.createElement("div");
    const h2 = document.createElement("h2");
    h2.className = "drawer-title";
    h2.dataset["testid"] = "drawer-facility-name";
    h2.textContent = shard.clinic_metadata.facility_name;

    const sub = document.createElement("p");
    sub.className = "drawer-subtitle";
    sub.textContent = `${shard.clinic_metadata.address}, ${shard.clinic_metadata.city} CA ${shard.clinic_metadata.zip_code}`;
    titleWrap.append(h2, sub);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn btn-secondary";
    closeBtn.dataset["testid"] = "close-drawer";
    closeBtn.textContent = "Close";
    closeBtn.addEventListener("click", () => this.callbacks.onCloseDrawer());
    header.append(titleWrap, closeBtn);

    const badges = document.createElement("div");
    badges.className = "badge-row";

    const idBadge = document.createElement("span");
    idBadge.className = "pill-badge";
    idBadge.dataset["testid"] = "drawer-clinic-id";
    idBadge.textContent = `HCAI ${shard.clinic_metadata.clinic_id} · ${shard.clinic_metadata.facility_type}`;

    const winBadge = document.createElement("span");
    winBadge.className = "pill-badge";
    winBadge.textContent = `Window: ${shard.window_bounds.window_start_date} to ${shard.window_bounds.window_end_date}`;

    const reassignBadge = document.createElement("span");
    reassignBadge.className = "pill-badge pill-badge-warn";
    reassignBadge.dataset["testid"] = "reassigned-pct-badge";
    reassignBadge.textContent = `Road-reassigned vs straight-line: ${shard.headline_kpis.reassigned_from_straight_line_pct.toFixed(2)}%`;

    badges.append(idBadge, winBadge, reassignBadge);
    sec1.append(header, badges);

    // Section 2: 24-Month Headline KPIs (Direct Clinic vs Downstream Hospital)
    const sec2 = document.createElement("section");
    sec2.className = "drawer-section";
    sec2.dataset["testid"] = "section-kpis";

    const kpiHeading = document.createElement("h3");
    kpiHeading.className = "section-heading";
    kpiHeading.textContent = "24-Month Utilization & Panel KPIs";

    const directTitle = document.createElement("div");
    directTitle.className = "kpi-group-title";
    directTitle.textContent = "Direct Clinic Utilization";

    const directGrid = document.createElement("div");
    directGrid.className = "kpi-grid";
    const kpi = shard.headline_kpis;
    directGrid.append(
      makeKpiCard("Empaneled Patients", kpi.panel_size.toLocaleString("en-US"), "direct", "kpi-panel-size"),
      makeKpiCard("Direct Encounters", kpi.direct_clinic_encounters_24m.toLocaleString("en-US"), "direct", "kpi-direct-encounters"),
      makeKpiCard("Direct Procedures", kpi.direct_clinic_procedures_24m.toLocaleString("en-US"), "direct", "kpi-direct-procedures"),
      makeKpiCard("Direct LOINC Labs", kpi.direct_clinic_labs_24m.toLocaleString("en-US"), "direct", "kpi-direct-labs"),
      makeKpiCard("Direct Imaging", kpi.direct_clinic_imaging_24m.toLocaleString("en-US"), "direct", "kpi-direct-imaging"),
      makeKpiCard("Median Drive Time", formatDriveMinutes(kpi.median_drive_seconds), "direct", "kpi-median-drive"),
    );

    const hospTitle = document.createElement("div");
    hospTitle.className = "kpi-group-title";
    hospTitle.textContent = "Downstream Hospital Referrals";

    const hospGrid = document.createElement("div");
    hospGrid.className = "kpi-grid";
    hospGrid.append(
      makeKpiCard("Hospital Referrals", kpi.downstream_hospital_referrals_24m.toLocaleString("en-US"), "referral", "kpi-hosp-referrals"),
      makeKpiCard("Hospital Procedures", kpi.downstream_hospital_procedures_24m.toLocaleString("en-US"), "referral", "kpi-hosp-procedures"),
      makeKpiCard("Hospital Imaging", kpi.downstream_hospital_imaging_24m.toLocaleString("en-US"), "referral", "kpi-hosp-imaging"),
      makeKpiCard("20m Catchment Residents", kpi.catchment_20m_patients.toLocaleString("en-US"), "direct", "kpi-catchment-20m"),
    );

    sec2.append(kpiHeading, directTitle, directGrid, hospTitle, hospGrid);

    // Section 3: Clinical Breakdown (SNOMED, LOINC category='laboratory', DICOM imaging)
    const sec3 = document.createElement("section");
    sec3.className = "drawer-section";
    sec3.dataset["testid"] = "section-clinical";

    const clinHeading = document.createElement("h3");
    clinHeading.className = "section-heading";
    clinHeading.textContent = "Clinical Utilization Breakdown (24m)";
    sec3.appendChild(clinHeading);

    sec3.appendChild(
      this.buildClinicalTable(
        "Top SNOMED Procedures",
        ["Code", "Procedure", "24m"],
        shard.top_procedures_by_snomed.slice(0, 5).map((p) => [p.snomed_code, p.description, String(p.count_24m)]),
      ),
    );

    sec3.appendChild(
      this.buildClinicalTable(
        "Top LOINC Labs (CATEGORY='laboratory')",
        ["LOINC", "Laboratory Test", "24m"],
        shard.top_labs_by_loinc.slice(0, 5).map((l) => [l.loinc_code, l.description, String(l.count_24m)]),
      ),
    );

    const imgTitle = document.createElement("div");
    imgTitle.className = "kpi-group-title";
    imgTitle.textContent = "DICOM Imaging by Modality";
    sec3.appendChild(imgTitle);

    if (kpi.direct_clinic_imaging_24m === 0) {
      const zeroDirect = document.createElement("div");
      zeroDirect.className = "zero-state-note";
      zeroDirect.dataset["testid"] = "zero-direct-imaging-note";
      zeroDirect.textContent =
        kpi.downstream_hospital_imaging_24m > 0
          ? `0 direct on-site clinic imaging studies in 24m; ${kpi.downstream_hospital_imaging_24m} downstream hospital referral studies recorded.`
          : "0 direct on-site clinic imaging studies and 0 downstream referral imaging studies in 24m.";
      sec3.appendChild(zeroDirect);
    }

    if (shard.imaging_by_modality.length === 0) {
      const emptyImg = document.createElement("div");
      emptyImg.className = "zero-state-note";
      emptyImg.dataset["testid"] = "empty-imaging-table-note";
      emptyImg.textContent = "No DICOM imaging modality records in 24m window (total = 0).";
      sec3.appendChild(emptyImg);
    } else {
      sec3.appendChild(
        this.buildClinicalTable(
          "",
          ["Modality / Site", "Direct", "Ref", "Total"],
          shard.imaging_by_modality.slice(0, 5).map((im) => [
            `${im.modality} · ${im.body_site}`,
            String(im.direct_count_24m),
            String(im.referral_count_24m),
            String(im.total_count_24m),
          ]),
        ),
      );
    }

    // Section 4: 24m Monthly Trend & Panel Demographics
    const sec4 = document.createElement("section");
    sec4.className = "drawer-section";
    sec4.dataset["testid"] = "section-trends";

    const trendHeading = document.createElement("h3");
    trendHeading.className = "section-heading";
    trendHeading.textContent = "24m Monthly Trend & Panel Demographics";
    sec4.appendChild(trendHeading);

    const chartControls = document.createElement("div");
    chartControls.className = "chart-controls";
    const chartSlot = document.createElement("div");
    const renderTrend = (): void => {
      chartSlot.replaceChildren(buildMonthlyTrendSvg(shard.monthly_utilization_24m, this.activeTrendSeries));
    };

    (Object.keys(TREND_SERIES_LABELS) as TrendSeriesKey[]).forEach((seriesKey) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chart-btn${this.activeTrendSeries === seriesKey ? " is-active" : ""}`;
      btn.textContent = TREND_SERIES_LABELS[seriesKey];
      btn.addEventListener("click", () => {
        this.activeTrendSeries = seriesKey;
        chartControls.querySelectorAll(".chart-btn").forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        renderTrend();
      });
      chartControls.appendChild(btn);
    });
    renderTrend();

    const ageLabel = document.createElement("div");
    ageLabel.className = "kpi-group-title";
    ageLabel.textContent = "Empaneled Age Bands (Reconciled to Panel Size)";
    const sexLabel = document.createElement("div");
    sexLabel.className = "kpi-group-title";
    sexLabel.textContent = "Sex Distribution";

    sec4.append(
      chartControls,
      chartSlot,
      ageLabel,
      buildAgeBandsSvg(shard.panel_demographics),
      sexLabel,
      buildSexDistributionSvg(shard.panel_demographics),
    );

    // Section 5: 10/20/30m Drive-Time Catchments & Peer Comparison
    const sec5 = document.createElement("section");
    sec5.className = "drawer-section";
    sec5.dataset["testid"] = "section-catchment-peers";

    const catchHeading = document.createElement("h3");
    catchHeading.className = "section-heading";
    catchHeading.textContent = "Drive-Time Catchments & Peer Comparison";
    sec5.appendChild(catchHeading);

    const catchList = document.createElement("div");
    catchList.className = "catchment-list";
    const denom = Math.max(1, totalCohortPatients);
    for (const bandFeat of shard.isochrone_10_20_30_geojson.features) {
      const mins = bandFeat.properties.contour_minutes;
      const pct = ((bandFeat.properties.patient_count / denom) * 100).toFixed(1);
      const row = document.createElement("label");
      row.className = "catchment-row";
      row.dataset["testid"] = `catchment-${mins}m`;

      const left = document.createElement("span");
      left.className = "catchment-label";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = visibleBands[mins];
      cb.dataset["testid"] = `iso-toggle-${mins}`;
      cb.addEventListener("change", () => this.callbacks.onToggleIsochroneBand(mins, cb.checked));
      left.append(cb, document.createTextNode(`${mins}-min drive`));

      const right = document.createElement("span");
      right.textContent = `${bandFeat.properties.patient_count} / ${totalCohortPatients} (${pct}%) · ${bandFeat.properties.area_sq_km.toFixed(1)} km²`;
      row.append(left, right);
      catchList.appendChild(row);
    }
    sec5.appendChild(catchList);

    const compareToolbar = document.createElement("div");
    compareToolbar.className = "compare-toolbar";

    const anyLabel = document.createElement("label");
    anyLabel.className = "hud-field";
    const anySpan = document.createElement("span");
    anySpan.className = "hud-label";
    anySpan.textContent = "Compare Any Clinic (C6a Matrix)";
    const anySelect = document.createElement("select");
    anySelect.className = "hud-select";
    anySelect.dataset["testid"] = "compare-any-select";
    const placeholderOpt = document.createElement("option");
    placeholderOpt.value = "";
    placeholderOpt.textContent = "Select any destination clinic...";
    anySelect.appendChild(placeholderOpt);
    for (const feat of allFeatures) {
      if (feat.properties.clinic_id === shard.clinic_metadata.clinic_id) continue;
      const opt = document.createElement("option");
      opt.value = feat.properties.clinic_id;
      opt.textContent = `${feat.properties.facility_name} (${feat.properties.city})`;
      anySelect.appendChild(opt);
    }
    anySelect.value = selectedPeerId ?? "";
    anySelect.addEventListener("change", () => {
      if (anySelect.value) {
        this.callbacks.onSelectPeerComparison(anySelect.value);
      }
    });
    anyLabel.append(anySpan, anySelect);

    const pickBtn = document.createElement("button");
    pickBtn.type = "button";
    pickBtn.className = `btn btn-primary${comparePickMode ? " is-active" : ""}`;
    pickBtn.dataset["testid"] = "compare-pick-toggle";
    pickBtn.textContent = comparePickMode
      ? "Compare Map-Pick Active (Click Any Pin)"
      : "Compare to Any Clinic (Map Pick)";
    pickBtn.addEventListener("click", () => this.callbacks.onToggleComparePickMode());

    compareToolbar.append(anyLabel, pickBtn);
    sec5.appendChild(compareToolbar);

    const peerHeading = document.createElement("div");
    peerHeading.className = "kpi-group-title";
    peerHeading.textContent = `Nearest Peers (${shard.nearest_15_peers.length})`;
    sec5.appendChild(peerHeading);

    const peerList = document.createElement("div");
    peerList.className = "peer-list";
    for (const peer of shard.nearest_15_peers) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `peer-row${selectedPeerId === peer.peer_clinic_id ? " is-selected" : ""}`;
      btn.dataset["testid"] = `peer-row-${peer.peer_clinic_id}`;
      btn.dataset["peerId"] = peer.peer_clinic_id;

      const left = document.createElement("div");
      const nameDiv = document.createElement("div");
      nameDiv.className = "peer-name";
      nameDiv.textContent = peer.facility_name;
      const cityDiv = document.createElement("div");
      cityDiv.className = "peer-meta";
      cityDiv.textContent = `${peer.city} · ${peer.peer_clinic_id}`;
      left.append(nameDiv, cityDiv);

      const driveDiv = document.createElement("div");
      driveDiv.className = "peer-drive";
      driveDiv.textContent = `${formatDriveMinutes(peer.drive_seconds)} · ${formatMilesFromTenths(peer.drive_tenths_mile)}`;

      btn.append(left, driveDiv);
      btn.addEventListener("click", () => this.callbacks.onSelectPeerComparison(peer.peer_clinic_id));
      peerList.appendChild(btn);
    }
    sec5.appendChild(peerList);

    this.drawerEl.dataset["loadedClinic"] = shard.clinic_metadata.clinic_id;
    this.drawerEl.append(sec1, sec2, sec3, sec4, sec5);
    this.drawerEl.classList.remove("is-hidden");
  }

  public clearLoadedClinicMarker(): void {
    this.drawerEl.dataset["loadedClinic"] = "";
  }

  private buildClinicalTable(
    title: string,
    headers: readonly string[],
    rows: readonly (readonly string[])[],
  ): HTMLElement {
    const wrap = document.createElement("div");
    if (title.length > 0) {
      const lbl = document.createElement("div");
      lbl.className = "kpi-group-title";
      lbl.textContent = title;
      wrap.appendChild(lbl);
    }
    const table = document.createElement("table");
    table.className = "clinical-table";
    const thead = document.createElement("thead");
    const trHead = document.createElement("tr");
    headers.forEach((h, idx) => {
      const th = document.createElement("th");
      if (idx >= headers.length - (headers.length === 4 ? 3 : 1)) {
        th.className = "num";
      }
      th.textContent = h;
      trHead.appendChild(th);
    });
    thead.appendChild(trHead);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    for (const r of rows) {
      const tr = document.createElement("tr");
      r.forEach((cell, idx) => {
        const td = document.createElement("td");
        if (idx === 0 && headers.length === 3) {
          td.className = "code-chip";
        } else if (idx >= r.length - (headers.length === 4 ? 3 : 1)) {
          td.className = "num";
        }
        td.textContent = cell;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  public hideClinicDrawer(): void {
    this.drawerEl.dataset["loadedClinic"] = "";
    this.drawerEl.replaceChildren();
    this.drawerEl.classList.add("is-hidden");
  }

  public renderPairwiseCard(
    origin: ClinicSummaryFeature,
    destination: ClinicSummaryFeature,
    matrixMetrics: PairwiseMatrixLookup,
    routeMode: RouteMode,
  ): void {
    this.pairwiseEl.replaceChildren();

    const header = document.createElement("div");
    header.className = "drawer-header";
    const titleWrap = document.createElement("div");
    const h3 = document.createElement("h3");
    h3.className = "section-heading";
    h3.textContent = `${origin.properties.facility_name} -> ${destination.properties.facility_name}`;
    const summary = document.createElement("div");
    summary.className = "drawer-subtitle";
    summary.dataset["testid"] = "pairwise-drive-summary";
    summary.textContent = `${matrixMetrics.driveMinutesText} (${matrixMetrics.durationSeconds}s) · ${matrixMetrics.driveMilesText} (${matrixMetrics.distanceTenthsMile / 10} mi)`;
    titleWrap.append(h3, summary);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn btn-secondary";
    closeBtn.dataset["testid"] = "close-pairwise";
    closeBtn.textContent = "Close Route";
    closeBtn.addEventListener("click", () => this.callbacks.onCloseComparison());
    header.append(titleWrap, closeBtn);
    this.pairwiseEl.appendChild(header);

    const modeBadge = document.createElement("div");
    modeBadge.dataset["testid"] = "pairwise-route-mode";
    if (routeMode === "polyline") {
      modeBadge.className = "pill-badge";
      modeBadge.textContent = "Road Network Route (C6b Precision-5 Polyline)";
    } else {
      modeBadge.className = "pairwise-fallback-banner";
      modeBadge.textContent =
        "Matrix-Only Drive Metrics (C6a) — Straight Connector (Non-Top-15 Peer)";
    }
    this.pairwiseEl.appendChild(modeBadge);

    const origP = origin.properties;
    const destP = destination.properties;
    const rows: readonly [string, string, string, string][] = [
      [
        "Empaneled Panel",
        String(origP.panel_size),
        String(destP.panel_size),
        formatSignedDelta(origP.panel_size, destP.panel_size, (v) => String(Math.round(v))),
      ],
      [
        "24m Procedures",
        String(origP.proc_count_24m),
        String(destP.proc_count_24m),
        formatSignedDelta(origP.proc_count_24m, destP.proc_count_24m, (v) => String(Math.round(v))),
      ],
      [
        "24m LOINC Labs",
        String(origP.lab_count_24m),
        String(destP.lab_count_24m),
        formatSignedDelta(origP.lab_count_24m, destP.lab_count_24m, (v) => String(Math.round(v))),
      ],
      [
        "24m Imaging",
        String(origP.img_count_24m),
        String(destP.img_count_24m),
        formatSignedDelta(origP.img_count_24m, destP.img_count_24m, (v) => String(Math.round(v))),
      ],
      [
        "Median Drive",
        formatDriveMinutes(origP.median_drive_seconds),
        formatDriveMinutes(destP.median_drive_seconds),
        formatSignedDelta(
          origP.median_drive_seconds / 60,
          destP.median_drive_seconds / 60,
          (v) => `${v.toFixed(1)}m`,
        ),
      ],
      [
        "20m Catchment",
        String(origP.catchment_20m_patients),
        String(destP.catchment_20m_patients),
        formatSignedDelta(origP.catchment_20m_patients, destP.catchment_20m_patients, (v) =>
          String(Math.round(v)),
        ),
      ],
    ];

    this.pairwiseEl.appendChild(
      this.buildClinicalTable("", ["Metric", "Origin", "Dest (C4)", "Delta"], rows),
    );
    this.pairwiseEl.classList.remove("is-hidden");
  }

  public hidePairwiseCard(): void {
    this.pairwiseEl.replaceChildren();
    this.pairwiseEl.classList.add("is-hidden");
  }
}
