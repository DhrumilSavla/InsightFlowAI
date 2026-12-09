"use client";

import { Download, FileSpreadsheet, FileText, Sheet, Table, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge, Card, CardHeader, EmptyState, Spinner } from "@/components/ui";
import { api, errorMessage, waitForTask } from "@/lib/api";
import { fmtBytes, fmtDate } from "@/lib/format";
import type { Dataset, Report } from "@/lib/types";

const TYPES = [
  { id: "pdf", label: "PDF report", desc: "Summary, KPIs, charts, findings and recommendations.", icon: FileText },
  { id: "xlsx", label: "Excel workbook", desc: "Sheets for summary, KPIs, statistics, insights and anomalies.", icon: FileSpreadsheet },
  { id: "csv", label: "CSV summary", desc: "KPIs, column profile, anomalies and insights as rows.", icon: Sheet },
  { id: "cleaned_csv", label: "Data export (CSV)", desc: "The current (cleaned if available) dataset.", icon: Table },
] as const;

export function ReportsTab({ dataset }: { dataset: Dataset }) {
  const [reports, setReports] = useState<Report[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => api.get<Report[]>(`/reports/${dataset.id}`).then(setReports).catch((e) => toast.error(errorMessage(e))), [dataset.id]);
  useEffect(() => { void load(); }, [load]);

  async function generate(type: string) {
    setBusy(type);
    try {
      const r = await api.post<{ task_id: string }>(`/reports/${dataset.id}/generate`, { report_type: type, background: true });
      const t = await waitForTask(r.task_id);
      const reportId = (t.result as { report_id: number }).report_id;
      await load();
      const rep = (await api.get<Report[]>(`/reports/${dataset.id}`)).find((x) => x.id === reportId);
      await api.download(`/reports/${reportId}/download`, rep?.file_name ?? "report");
      toast.success("Report ready");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }

  async function remove(r: Report) {
    try {
      await api.del(`/reports/file/${r.id}`);
      await load();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {TYPES.map((t) => (
          <button key={t.id} onClick={() => generate(t.id)} disabled={busy !== null}
            className="group rounded-xl border border-line bg-surface p-4 text-left transition-colors hover:border-accent disabled:opacity-60">
            <div className="flex items-center justify-between">
              <t.icon className="size-5 text-accent" aria-hidden />
              {busy === t.id ? <Spinner /> : <Download className="size-4 text-ink-3 group-hover:text-accent" aria-hidden />}
            </div>
            <p className="mt-3 text-sm font-semibold text-ink">{t.label}</p>
            <p className="mt-1 text-xs text-ink-2">{t.desc}</p>
          </button>
        ))}
      </div>
      <Card>
        <CardHeader title="Generated reports" description="Downloads require your account; reports are never public." />
        {reports === null ? <div className="p-5"><Spinner /></div> : reports.length === 0 ? (
          <EmptyState title="No reports yet" description="Generate a report above; it downloads automatically and is kept here." />
        ) : (
          <ul className="mt-2 divide-y divide-line">
            {reports.map((r) => (
              <li key={r.id} className="flex items-center gap-3 px-5 py-3 text-[13px]">
                <Badge>{r.report_type.replace("_", " ")}</Badge>
                <span className="min-w-0 flex-1 truncate font-medium text-ink">{r.file_name}</span>
                <span className="text-ink-3">{fmtBytes(r.file_size)} · {fmtDate(r.generated_at)}</span>
                <button onClick={() => api.download(`/reports/${r.id}/download`, r.file_name).catch((e) => toast.error(errorMessage(e)))}
                  className="rounded p-1.5 text-ink-2 hover:bg-surface-2 hover:text-ink" aria-label={`Download ${r.file_name}`}><Download className="size-4" /></button>
                <button onClick={() => remove(r)} className="rounded p-1.5 text-ink-3 hover:bg-surface-2 hover:text-bad" aria-label={`Delete ${r.file_name}`}><Trash2 className="size-4" /></button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
