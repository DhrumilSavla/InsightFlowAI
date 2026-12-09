"use client";

import { ArrowLeft, BarChart3, FileDown, LayoutGrid, MessageSquare, Pencil, Sparkles, Wand2 } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { StatusBadge } from "@/components/status-badge";
import { Button, Card, EmptyState, Input, Label, Notice, Select, Skeleton, Spinner, Tabs } from "@/components/ui";
import { ChatTab } from "@/components/workspace/chat-tab";
import { CleanTab } from "@/components/workspace/clean-tab";
import { DashboardView } from "@/components/workspace/dashboard-view";
import { InsightsTab } from "@/components/workspace/insights-tab";
import { OverviewTab } from "@/components/workspace/overview-tab";
import { ReportsTab } from "@/components/workspace/reports-tab";
import { api, ApiError, errorMessage } from "@/lib/api";
import { fmtBytes } from "@/lib/format";
import type { Dataset, Profile } from "@/lib/types";

type Tab = "overview" | "clean" | "dashboard" | "insights" | "chat" | "reports";

const TABS: { id: Tab; label: string; icon: React.ReactNode }[] = [
  { id: "overview", label: "Overview", icon: <LayoutGrid className="size-4" /> },
  { id: "clean", label: "Clean", icon: <Wand2 className="size-4" /> },
  { id: "dashboard", label: "Dashboard", icon: <BarChart3 className="size-4" /> },
  { id: "insights", label: "Insights", icon: <Sparkles className="size-4" /> },
  { id: "chat", label: "Chat", icon: <MessageSquare className="size-4" /> },
  { id: "reports", label: "Reports", icon: <FileDown className="size-4" /> },
];

function SheetPicker({ dataset, onPicked }: { dataset: Dataset; onPicked: () => void }) {
  const [sheet, setSheet] = useState(dataset.selected_sheet ?? dataset.sheet_names?.[0] ?? "");
  const [busy, setBusy] = useState(false);
  async function submit() {
    setBusy(true);
    try {
      await api.post(`/datasets/${dataset.id}/select-sheet`, { sheet_name: sheet });
      onPicked();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card className="max-w-md p-5">
      <p className="text-sm font-semibold text-ink">Choose a worksheet</p>
      <p className="mt-1 text-[13px] text-ink-2">This workbook has {dataset.sheet_names?.length} sheets. Pick the one to analyse.</p>
      <Label htmlFor="sheet" className="mt-4">Sheet</Label>
      <Select id="sheet" className="w-full" value={sheet} onChange={(e) => setSheet(e.target.value)}>
        {dataset.sheet_names?.map((s) => <option key={s} value={s}>{s}</option>)}
      </Select>
      <Button variant="primary" className="mt-4" loading={busy} disabled={!sheet} onClick={submit}>Analyse sheet</Button>
    </Card>
  );
}

export default function DatasetWorkspacePage() {
  const params = useParams<{ id: string }>();
  const id = Number(params.id);
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [tab, setTab] = useState<Tab>("overview");
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");

  const load = useCallback(async () => {
    try {
      const ds = await api.get<Dataset>(`/datasets/${id}`);
      setDataset(ds);
      if (ds.processing_status === "READY") setProfile(await api.get<Profile>(`/datasets/${id}/profile`));
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setNotFound(true);
      else toast.error(errorMessage(e));
    }
  }, [id]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  // Poll while the ingestion job runs.
  const status = dataset?.processing_status;
  useEffect(() => {
    if (status !== "PROCESSING" && status !== "UPLOADED") return;
    const t = setInterval(() => void load(), 1500);
    return () => clearInterval(t);
  }, [status, load]);

  async function rename() {
    if (!dataset || !name.trim() || name.trim() === dataset.dataset_name) return setEditing(false);
    try {
      setDataset(await api.patch<Dataset>(`/datasets/${id}`, { dataset_name: name.trim() }));
    } catch (e) {
      toast.error(errorMessage(e));
    }
    setEditing(false);
  }

  if (notFound || Number.isNaN(id)) {
    return <Card><EmptyState title="Dataset not found" description="It may have been deleted, or it belongs to another account." action={<Link href="/app"><Button>Back to datasets</Button></Link>} /></Card>;
  }
  if (!dataset) {
    return <div className="space-y-4"><Skeleton className="h-8 w-64" /><Skeleton className="h-10" /><Skeleton className="h-96" /></div>;
  }

  const ready = dataset.processing_status === "READY";
  return (
    <div className="space-y-6">
      <div>
        <Link href="/app" className="inline-flex items-center gap-1 text-[13px] text-ink-2 hover:text-ink"><ArrowLeft className="size-3.5" /> Datasets</Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          {editing ? (
            <form onSubmit={(e) => { e.preventDefault(); void rename(); }} className="flex items-center gap-2">
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus maxLength={255} onBlur={rename} className="h-9 w-72" aria-label="Dataset name" />
            </form>
          ) : (
            <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight text-ink">
              {dataset.dataset_name}
              <button onClick={() => { setName(dataset.dataset_name); setEditing(true); }} className="rounded p-1 text-ink-3 hover:bg-surface-2 hover:text-ink" aria-label="Rename dataset"><Pencil className="size-3.5" /></button>
            </h1>
          )}
          <StatusBadge status={dataset.processing_status} />
          {dataset.has_cleaned_version && <span className="text-xs text-ink-2">Using cleaned copy</span>}
        </div>
        <p className="mt-1 text-[13px] text-ink-2">
          {dataset.original_filename} · {fmtBytes(dataset.file_size)}
          {dataset.selected_sheet && <> · sheet “{dataset.selected_sheet}”</>}
          {ready && dataset.row_count != null && <> · {dataset.row_count.toLocaleString()} rows × {dataset.column_count} columns</>}
        </p>
      </div>

      {dataset.processing_status === "AWAITING_SHEET_SELECTION" && <SheetPicker dataset={dataset} onPicked={() => void load()} />}
      {(dataset.processing_status === "PROCESSING" || dataset.processing_status === "UPLOADED") && (
        <Card className="flex items-center gap-3 p-5 text-sm text-ink-2"><Spinner /> Reading, profiling and analysing your data…</Card>
      )}
      {dataset.processing_status === "FAILED" && (
        <div className="space-y-4">
          <Notice>{dataset.error_message || "Processing failed."}</Notice>
          {dataset.sheet_names && dataset.sheet_names.length > 1 && <SheetPicker dataset={dataset} onPicked={() => void load()} />}
        </div>
      )}

      {ready && (
        <>
          <Tabs tabs={TABS} value={tab} onChange={setTab} />
          <div role="tabpanel">
            {tab === "overview" && <OverviewTab dataset={dataset} profile={profile} />}
            {tab === "clean" && <CleanTab dataset={dataset} profile={profile} onChanged={load} />}
            {tab === "dashboard" && <DashboardView key={dataset.data_version} datasetId={dataset.id} version={dataset.data_version} />}
            {tab === "insights" && <InsightsTab dataset={dataset} />}
            {tab === "chat" && <ChatTab dataset={dataset} />}
            {tab === "reports" && <ReportsTab dataset={dataset} />}
          </div>
        </>
      )}
    </div>
  );
}
