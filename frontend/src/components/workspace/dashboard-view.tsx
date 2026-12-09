"use client";

import { BarChart3, Save } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { AnomalyList, FilterBar, KpiCard } from "@/components/analytics-widgets";
import { ChartCard } from "@/components/charts";
import { Button, Card, EmptyState, Input, Label, Modal, Notice, Skeleton } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import type { Analytics, ChartType, DashboardConfig, Filter, FilterOption } from "@/lib/types";

/** Loads (optionally filtered) analytics for a dataset. */
export function useAnalytics(datasetId: number, filters: Filter[], version: number) {
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const key = JSON.stringify(filters);
  useEffect(() => {
    let cancelled = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true);
    api.get<Analytics>(`/analytics/${datasetId}/full`, { filters: filters.length ? key : undefined })
      .then((a) => { if (!cancelled) { setData(a); setError(null); } })
      .catch((e) => !cancelled && setError(errorMessage(e)))
      .finally(() => !cancelled && setLoading(false));
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datasetId, key, version]);
  return { data, error, loading };
}

export function useFilterOptions(datasetId: number, version: number) {
  const [opts, setOpts] = useState<FilterOption[]>([]);
  useEffect(() => {
    api.get<{ filters: FilterOption[] }>(`/analytics/${datasetId}/filters`).then((r) => setOpts(r.filters)).catch(() => setOpts([]));
  }, [datasetId, version]);
  return opts;
}

export function DashboardSkeleton() {
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-28" />)}</div>
      <div className="grid gap-4 lg:grid-cols-2">{[0, 1].map((i) => <Skeleton key={i} className="h-80" />)}</div>
    </div>
  );
}

type Props = {
  datasetId: number;
  version: number;
  /** When given, only these KPI/chart ids are shown (saved dashboard). */
  config?: DashboardConfig;
  initialFilters?: Filter[];
  onConfigChange?: (patch: Partial<DashboardConfig>) => void;
  showSave?: boolean;
};

export function DashboardView({ datasetId, version, config, initialFilters = [], onConfigChange, showSave = true }: Props) {
  const [filters, setFilters] = useState<Filter[]>(initialFilters);
  const [overrides, setOverrides] = useState<Record<string, { type?: ChartType }>>(config?.chart_overrides ?? {});
  const { data, error, loading } = useAnalytics(datasetId, filters, version);
  const options = useFilterOptions(datasetId, version);
  const [saveOpen, setSaveOpen] = useState(false);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);

  const kpis = useMemo(() => {
    if (!data) return [];
    if (config) return config.kpis.map((id) => data.kpis.find((k) => k.id === id)).filter((k): k is NonNullable<typeof k> => !!k);
    return data.kpis.filter((k) => k.status !== "unavailable").slice(0, 8);
  }, [data, config]);
  const charts = useMemo(() => {
    if (!data) return [];
    const base = config ? config.charts.map((id) => data.charts.find((c) => c.id === id)).filter((c): c is NonNullable<typeof c> => !!c) : data.charts;
    return base.map((c) => (c.id && overrides[c.id]?.type ? { ...c, type: overrides[c.id].type! } : c));
  }, [data, config, overrides]);

  function updateFilters(f: Filter[]) {
    setFilters(f);
    onConfigChange?.({ filters: f });
  }
  function changeType(id: string | undefined, t: ChartType) {
    if (!id) return;
    const next = { ...overrides, [id]: { type: t } };
    setOverrides(next);
    onConfigChange?.({ chart_overrides: next });
  }

  async function save() {
    if (!data || !name.trim()) return;
    setSaving(true);
    try {
      const cfg: DashboardConfig = {
        version: 1,
        kpis: kpis.map((k) => k.id),
        charts: data.charts.map((c) => c.id!).filter(Boolean),
        filters,
        layout: [],
        chart_overrides: overrides,
        show_insights: true,
        show_anomalies: true,
      };
      await api.post("/dashboards", { dataset_id: datasetId, dashboard_name: name.trim(), dashboard_config: cfg });
      toast.success("Dashboard saved");
      setSaveOpen(false);
      setName("");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <FilterBar options={options} filters={filters} onChange={updateFilters} />
        <div className="flex items-center gap-3">
          {data && !data.empty && filters.length > 0 && (
            <span className="text-xs text-ink-2">{data.row_count.toLocaleString()} of {data.total_row_count.toLocaleString()} rows</span>
          )}
          {showSave && <Button size="sm" onClick={() => setSaveOpen(true)} disabled={!data}><Save className="size-3.5" /> Save dashboard</Button>}
        </div>
      </div>

      {error && <Notice>{error}</Notice>}
      {loading && !data ? <DashboardSkeleton /> : data?.empty ? (
        <Card><EmptyState title="No rows match these filters" description="Remove or change a filter to see results." /></Card>
      ) : data ? (
        <div className={loading ? "opacity-60 transition-opacity" : "transition-opacity"} aria-busy={loading}>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {kpis.map((k) => <KpiCard key={k.id} kpi={k} />)}
          </div>
          {charts.length === 0 ? (
            <Card className="mt-4"><EmptyState icon={<BarChart3 className="size-5" />} title="No charts recommended" description="The dataset has no column combinations that make a meaningful chart." /></Card>
          ) : (
            <div className="mt-4 grid gap-4 lg:grid-cols-2">
              {charts.map((c) => <ChartCard key={c.id} chart={c} onTypeChange={(t) => changeType(c.id, t)} />)}
            </div>
          )}
          {(!config || config.show_anomalies) && (
            <div className="mt-4">
              <AnomalyList items={data.anomalies.items} total={data.anomalies.total_detected} disclaimer={data.anomalies.disclaimer} />
            </div>
          )}
          {!config && data.kpis.some((k) => k.status === "unavailable") && (
            <details className="mt-4 rounded-xl border border-line bg-surface px-5 py-3 text-[13px] text-ink-2">
              <summary className="cursor-pointer font-medium text-ink">KPIs that could not be calculated</summary>
              <ul className="mt-2 space-y-1">
                {data.kpis.filter((k) => k.status === "unavailable").map((k) => <li key={k.id}><span className="text-ink">{k.name}:</span> {k.reason}</li>)}
              </ul>
            </details>
          )}
        </div>
      ) : null}

      <Modal open={saveOpen} onClose={() => setSaveOpen(false)} title="Save dashboard"
        footer={<><Button onClick={() => setSaveOpen(false)}>Cancel</Button><Button variant="primary" loading={saving} disabled={!name.trim()} onClick={save}>Save</Button></>}>
        <Label htmlFor="dash-name">Name</Label>
        <Input id="dash-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Q2 regional performance" maxLength={255} autoFocus
          onKeyDown={(e) => e.key === "Enter" && save()} />
        <p className="mt-2 text-xs text-ink-3">Saves the current KPIs, charts, chart types and filters. Data is recalculated whenever you open it.</p>
      </Modal>
    </div>
  );
}
