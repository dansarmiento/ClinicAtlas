import { C4_METRICS, type C4MetricKey, type ClinicSummaryFeature } from "./contracts.ts";
import type { LegendStop } from "./map_controller.ts";

export interface HudCallbacks {
  onMetricChange(metric: C4MetricKey): void;
  onCityFilterChange(city: string): void;
  onSearchQueryChange(query: string): void;
  onSearchSelectClinic(clinicId: string): void;
  onResetFilters(): void;
}

export class HudController {
  private readonly metricSelect: HTMLSelectElement;
  private readonly citySelect: HTMLSelectElement;
  private readonly searchInput: HTMLInputElement;
  private readonly searchResultsEl: HTMLUListElement;
  private readonly visibleCountEl: HTMLElement;
  private readonly resetBtn: HTMLButtonElement;
  private readonly legendEl: HTMLElement;
  private readonly callbacks: HudCallbacks;

  private searchMatches: readonly ClinicSummaryFeature[] = [];
  private activeResultIndex = -1;

  public constructor(callbacks: HudCallbacks) {
    this.callbacks = callbacks;
    this.metricSelect = document.getElementById("metric-select") as HTMLSelectElement;
    this.citySelect = document.getElementById("city-filter") as HTMLSelectElement;
    this.searchInput = document.getElementById("clinic-search") as HTMLInputElement;
    this.searchResultsEl = document.getElementById("search-results") as HTMLUListElement;
    this.visibleCountEl = document.getElementById("visible-count") as HTMLElement;
    this.resetBtn = document.getElementById("reset-filters") as HTMLButtonElement;
    this.legendEl = document.getElementById("map-legend") as HTMLElement;

    this.bindEvents();
  }

  private bindEvents(): void {
    this.metricSelect.addEventListener("change", () => {
      this.callbacks.onMetricChange(this.metricSelect.value as C4MetricKey);
    });

    this.citySelect.addEventListener("change", () => {
      this.callbacks.onCityFilterChange(this.citySelect.value);
    });

    this.searchInput.addEventListener("input", () => {
      this.activeResultIndex = -1;
      this.callbacks.onSearchQueryChange(this.searchInput.value);
    });

    this.searchInput.addEventListener("keydown", (ev) => {
      if (this.searchMatches.length === 0) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        this.activeResultIndex = Math.min(
          this.searchMatches.length - 1,
          this.activeResultIndex + 1,
        );
        this.highlightSearchItem();
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        this.activeResultIndex = Math.max(0, this.activeResultIndex - 1);
        this.highlightSearchItem();
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        const chosen = this.searchMatches[Math.max(0, this.activeResultIndex)];
        if (chosen) {
          this.searchResultsEl.classList.add("is-hidden");
          this.callbacks.onSearchSelectClinic(chosen.properties.clinic_id);
        }
      }
    });

    this.resetBtn.addEventListener("click", () => {
      this.callbacks.onResetFilters();
    });
  }

  public populateCities(features: readonly ClinicSummaryFeature[]): void {
    const counts = new Map<string, number>();
    for (const f of features) {
      const city = f.properties.city;
      counts.set(city, (counts.get(city) ?? 0) + 1);
    }
    const sortedCities = Array.from(counts.keys()).sort((a, b) => a.localeCompare(b));
    this.citySelect.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = `All Municipalities (${features.length})`;
    this.citySelect.appendChild(allOpt);
    for (const city of sortedCities) {
      const opt = document.createElement("option");
      opt.value = city;
      opt.textContent = `${city} (${counts.get(city) ?? 0})`;
      this.citySelect.appendChild(opt);
    }
  }

  public syncInputs(metric: C4MetricKey, city: string, query: string): void {
    this.metricSelect.value = metric;
    this.citySelect.value = city;
    this.searchInput.value = query;
  }

  public updateVisibleCount(visible: number, total: number): void {
    this.visibleCountEl.textContent = `${visible} / ${total} clinics`;
  }

  public renderSearchResults(query: string, matches: readonly ClinicSummaryFeature[]): void {
    this.searchMatches = matches;
    this.searchResultsEl.replaceChildren();
    const trimmed = query.trim();
    if (trimmed.length === 0) {
      this.searchResultsEl.classList.add("is-hidden");
      return;
    }

    if (matches.length === 0) {
      const li = document.createElement("li");
      li.className = "search-result-meta";
      li.textContent = "No matching Mainland LA clinics";
      this.searchResultsEl.appendChild(li);
      this.searchResultsEl.classList.remove("is-hidden");
      return;
    }

    matches.slice(0, 12).forEach((feat, idx) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-result-item";
      btn.dataset["clinicId"] = feat.properties.clinic_id;
      if (idx === this.activeResultIndex) {
        btn.classList.add("is-active");
      }
      const nameEl = document.createElement("span");
      nameEl.className = "search-result-name";
      nameEl.textContent = feat.properties.facility_name;
      const metaEl = document.createElement("span");
      metaEl.className = "search-result-meta";
      metaEl.textContent = `${feat.properties.clinic_id} · ${feat.properties.city}`;
      btn.append(nameEl, metaEl);
      btn.addEventListener("click", () => {
        this.searchResultsEl.classList.add("is-hidden");
        this.callbacks.onSearchSelectClinic(feat.properties.clinic_id);
      });
      li.appendChild(btn);
      this.searchResultsEl.appendChild(li);
    });

    this.searchResultsEl.classList.remove("is-hidden");
  }

  public hideSearchResults(): void {
    this.searchResultsEl.classList.add("is-hidden");
  }

  private highlightSearchItem(): void {
    const buttons = this.searchResultsEl.querySelectorAll<HTMLButtonElement>(".search-result-item");
    buttons.forEach((btn, idx) => {
      btn.classList.toggle("is-active", idx === this.activeResultIndex);
    });
  }

  public renderLegend(metric: C4MetricKey, stops: readonly LegendStop[]): void {
    const meta = C4_METRICS[metric];
    this.legendEl.replaceChildren();
    const title = document.createElement("div");
    title.className = "legend-title";
    title.textContent = meta.label;
    this.legendEl.appendChild(title);

    const list = document.createElement("div");
    list.className = "legend-stops";
    stops.forEach((stop, idx) => {
      const row = document.createElement("div");
      row.className = "legend-stop";
      const swatch = document.createElement("span");
      swatch.className = `legend-swatch ${stop.swatchClass} ${stop.toneClass}`;
      const label = document.createElement("span");
      const tier = idx === 0 ? "Min" : idx === stops.length - 1 ? "Max" : `Q${idx}`;
      label.textContent = `${tier}: ${stop.label}`;
      row.append(swatch, label);
      list.appendChild(row);
    });
    this.legendEl.appendChild(list);
  }
}
