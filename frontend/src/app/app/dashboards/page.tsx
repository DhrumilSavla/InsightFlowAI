"use client";

import { LayoutDashboard, Trash2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button, Card, EmptyState, Modal, Skeleton } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { DashboardSummary } from "@/lib/types";

export default function DashboardsPage() {
  const [items, setItems] = useState<DashboardSummary[] | null>(null);
  const [toDelete, setToDelete] = useState<DashboardSummary | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(async () => {
    try {
      setItems(await api.get<DashboardSummary[]>("/dashboards"));
    } catch (e) {
      toast.error(errorMessage(e));
      setItems([]);
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  async function confirmDelete() {
    if (!toDelete) return;
    setDeleting(true);
    try {
      await api.del(`/dashboards/${toDelete.id}`);
      setToDelete(null);
      await load();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-ink">Dashboards</h1>
        <p className="mt-1 text-sm text-ink-2">Saved views. Numbers are recalculated from the current data each time you open one.</p>
      </div>
      {items === null ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-28" />)}</div>
      ) : items.length === 0 ? (
        <Card><EmptyState icon={<LayoutDashboard className="size-5" />} title="No saved dashboards" description="Open a dataset, go to its Dashboard tab and choose “Save dashboard”." action={<Link href="/app"><Button>Go to datasets</Button></Link>} /></Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((d) => (
            <Card key={d.id} className="group relative p-5 transition-colors hover:border-accent">
              <Link href={`/app/dashboards/${d.id}`} className="absolute inset-0" aria-label={`Open ${d.dashboard_name}`} />
              <p className="truncate text-sm font-semibold text-ink">{d.dashboard_name}</p>
              <p className="mt-1 truncate text-[13px] text-ink-2">{d.dataset_name}</p>
              <p className="mt-4 text-xs text-ink-3">
                {d.dashboard_config.kpis.length} KPIs · {d.dashboard_config.charts.length} charts
                {d.dashboard_config.filters.length > 0 && <> · {d.dashboard_config.filters.length} filters</>} · updated {fmtDate(d.updated_at)}
              </p>
              <button onClick={() => setToDelete(d)} className="absolute right-3 top-3 z-10 rounded p-1.5 text-ink-3 opacity-0 hover:bg-surface-2 hover:text-bad focus:opacity-100 group-hover:opacity-100" aria-label={`Delete ${d.dashboard_name}`}>
                <Trash2 className="size-4" />
              </button>
            </Card>
          ))}
        </div>
      )}
      <Modal open={!!toDelete} onClose={() => setToDelete(null)} title="Delete dashboard?"
        footer={<><Button onClick={() => setToDelete(null)}>Cancel</Button><Button variant="danger" loading={deleting} onClick={confirmDelete}>Delete</Button></>}>
        <p className="text-sm text-ink-2">“{toDelete?.dashboard_name}” will be removed. The dataset is not affected.</p>
      </Modal>
    </div>
  );
}
