"use client";

import { Database, FileSpreadsheet, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { UploadDropzone } from "@/components/upload-dropzone";
import { StatusBadge } from "@/components/status-badge";
import { Button, Card, EmptyState, Modal, Skeleton } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { fmtBytes, fmtDate } from "@/lib/format";
import type { Dataset } from "@/lib/types";

export default function DatasetsPage() {
  const router = useRouter();
  const [items, setItems] = useState<Dataset[] | null>(null);
  const [toDelete, setToDelete] = useState<Dataset | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(async () => {
    try {
      setItems(await api.get<Dataset[]>("/datasets"));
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
      await api.del(`/datasets/${toDelete.id}`);
      toast.success("Dataset deleted");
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
        <h1 className="text-xl font-semibold tracking-tight text-ink">Datasets</h1>
        <p className="mt-1 text-sm text-ink-2">Upload a spreadsheet to generate a dashboard, insights and reports.</p>
      </div>

      <UploadDropzone onUploaded={(ds) => router.push(`/app/datasets/${ds.id}`)} />

      <Card>
        {items === null ? (
          <div className="space-y-3 p-5">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
        ) : items.length === 0 ? (
          <EmptyState icon={<Database className="size-5" />} title="No datasets yet" description="Upload a CSV or Excel file above to get started. Try one of the sample files in backend/sample_data." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-line text-left text-xs text-ink-2">
                  <th className="px-5 py-2.5 font-medium">Name</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 text-right font-medium">Rows</th>
                  <th className="px-3 py-2.5 text-right font-medium">Columns</th>
                  <th className="px-3 py-2.5 text-right font-medium">Size</th>
                  <th className="px-3 py-2.5 font-medium">Uploaded</th>
                  <th className="px-5 py-2.5"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {items.map((d) => (
                  <tr key={d.id} className="border-b border-line last:border-0 hover:bg-surface-2/60">
                    <td className="px-5 py-3">
                      <Link href={`/app/datasets/${d.id}`} className="flex items-center gap-2.5 font-medium text-ink hover:text-accent">
                        <FileSpreadsheet className="size-4 shrink-0 text-ink-3" aria-hidden />
                        <span className="truncate">{d.dataset_name}</span>
                      </Link>
                      <p className="ml-6.5 truncate text-xs text-ink-3">{d.original_filename}{d.selected_sheet ? ` · ${d.selected_sheet}` : ""}{d.has_cleaned_version ? " · cleaned" : ""}</p>
                    </td>
                    <td className="px-3 py-3"><StatusBadge status={d.processing_status} /></td>
                    <td className="px-3 py-3 text-right tabular text-ink-2">{d.row_count?.toLocaleString() ?? "—"}</td>
                    <td className="px-3 py-3 text-right tabular text-ink-2">{d.column_count ?? "—"}</td>
                    <td className="px-3 py-3 text-right tabular text-ink-2">{fmtBytes(d.file_size)}</td>
                    <td className="px-3 py-3 text-ink-2">{fmtDate(d.created_at)}</td>
                    <td className="px-5 py-3 text-right">
                      <button onClick={() => setToDelete(d)} className="rounded p-1.5 text-ink-3 hover:bg-surface-2 hover:text-bad" aria-label={`Delete ${d.dataset_name}`}>
                        <Trash2 className="size-4" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Modal open={toDelete !== null} onClose={() => setToDelete(null)} title="Delete dataset?"
        footer={<>
          <Button onClick={() => setToDelete(null)}>Cancel</Button>
          <Button variant="danger" loading={deleting} onClick={confirmDelete}>Delete</Button>
        </>}>
        <p className="text-sm text-ink-2">
          This permanently deletes <span className="font-medium text-ink">{toDelete?.dataset_name}</span>, its cleaned copy, saved dashboards, insights and reports.
        </p>
      </Modal>
    </div>
  );
}
