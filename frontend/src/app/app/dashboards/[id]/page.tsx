"use client";

import { ArrowLeft, Check, Pencil } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { InsightSections } from "@/components/analytics-widgets";
import { Button, Card, EmptyState, Input, Skeleton } from "@/components/ui";
import { DashboardView } from "@/components/workspace/dashboard-view";
import { api, ApiError, errorMessage } from "@/lib/api";
import type { DashboardConfig, DashboardSummary, Dataset, Insights } from "@/lib/types";

type Detail = DashboardSummary & { insights?: Insights };

export default function SavedDashboardPage() {
  const params = useParams<{ id: string }>();
  const id = Number(params.id);
  const [dash, setDash] = useState<Detail | null>(null);
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [missing, setMissing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const config = useRef<DashboardConfig | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const d = await api.get<Detail>(`/dashboards/${id}`, { resolve: "false" });
        const insights = await api.get<Insights>(`/insights/${d.dataset_id}`).catch(() => undefined);
        config.current = d.dashboard_config;
        setDash({ ...d, insights });
        setDataset(await api.get<Dataset>(`/datasets/${d.dataset_id}`));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) setMissing(true);
        else toast.error(errorMessage(e));
      }
    })();
  }, [id]);

  async function persist(patch: { dashboard_name?: string; dashboard_config?: DashboardConfig }) {
    setSaving(true);
    try {
      const d = await api.put<DashboardSummary>(`/dashboards/${id}`, patch);
      setDash((prev) => (prev ? { ...prev, ...d, dataset_name: prev.dataset_name, insights: prev.insights } : prev));
      if (patch.dashboard_config) setDirty(false);
      toast.success("Dashboard updated");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  if (missing || Number.isNaN(id)) {
    return <Card><EmptyState title="Dashboard not found" action={<Link href="/app/dashboards"><Button>All dashboards</Button></Link>} /></Card>;
  }
  if (!dash || !dataset) return <div className="space-y-4"><Skeleton className="h-8 w-64" /><Skeleton className="h-96" /></div>;

  return (
    <div className="space-y-6">
      <div>
        <Link href="/app/dashboards" className="inline-flex items-center gap-1 text-[13px] text-ink-2 hover:text-ink"><ArrowLeft className="size-3.5" /> Dashboards</Link>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
          {editing ? (
            <form onSubmit={(e) => { e.preventDefault(); setEditing(false); if (name.trim() && name.trim() !== dash.dashboard_name) void persist({ dashboard_name: name.trim() }); }}>
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus maxLength={255} className="h-9 w-72" aria-label="Dashboard name"
                onBlur={(e) => e.currentTarget.form?.requestSubmit()} />
            </form>
          ) : (
            <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight text-ink">
              {dash.dashboard_name}
              <button onClick={() => { setName(dash.dashboard_name); setEditing(true); }} className="rounded p-1 text-ink-3 hover:bg-surface-2 hover:text-ink" aria-label="Rename dashboard"><Pencil className="size-3.5" /></button>
            </h1>
          )}
          {dirty && <Button variant="primary" size="sm" loading={saving} onClick={() => config.current && persist({ dashboard_config: config.current })}><Check className="size-3.5" /> Save changes</Button>}
        </div>
        <p className="mt-1 text-[13px] text-ink-2">Dataset: <Link href={`/app/datasets/${dataset.id}`} className="text-accent hover:underline">{dataset.dataset_name}</Link></p>
      </div>

      {dataset.processing_status !== "READY" ? (
        <Card><EmptyState title="The dataset is not ready" description="Open the dataset to finish processing it." /></Card>
      ) : (
        <DashboardView datasetId={dataset.id} version={dataset.data_version} config={dash.dashboard_config} initialFilters={dash.dashboard_config.filters}
          showSave={false} onConfigChange={(patch) => { config.current = { ...config.current!, ...patch }; setDirty(true); }} />
      )}

      {dash.dashboard_config.show_insights && dash.insights && dash.insights.items.length > 0 && (
        <div>
          <h2 className="mb-3 text-sm font-semibold text-ink">Insights</h2>
          <InsightSections items={dash.insights.items} source={dash.insights.source} />
        </div>
      )}
    </div>
  );
}
