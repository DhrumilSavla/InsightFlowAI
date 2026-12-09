"use client";

import { FileUp, UploadCloud } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { Spinner } from "@/components/ui";
import { api, errorMessage, waitForTask } from "@/lib/api";
import type { Dataset } from "@/lib/types";
import { cn } from "@/lib/utils";

const ACCEPT = ".csv,.xls,.xlsx";

export function UploadDropzone({ onUploaded }: { onUploaded: (ds: Dataset, needsSheet: boolean) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [status, setStatus] = useState<string | null>(null);

  async function handle(file: File | undefined) {
    if (!file) return;
    const ext = file.name.split(".").pop()?.toLowerCase();
    if (!ext || !["csv", "xls", "xlsx"].includes(ext)) {
      toast.error("Unsupported file type. Upload a CSV, XLS or XLSX file.");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    try {
      setStatus(`Uploading ${file.name}…`);
      const r = await api.post<{ dataset: Dataset; task_id: string | null; requires_sheet_selection: boolean }>("/datasets/upload", fd);
      if (r.requires_sheet_selection) {
        toast.message("Workbook has several sheets — choose one to analyse.");
        onUploaded(r.dataset, true);
        return;
      }
      setStatus("Parsing and profiling…");
      if (r.task_id) await waitForTask(r.task_id);
      const ds = await api.get<Dataset>(`/datasets/${r.dataset.id}`);
      toast.success(`${ds.dataset_name} is ready`);
      onUploaded(ds, false);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setStatus(null);
      if (input.current) input.current.value = "";
    }
  }

  const busy = status !== null;
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); if (!busy) void handle(e.dataTransfer.files?.[0]); }}
      className={cn(
        "flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-10 text-center transition-colors",
        over ? "border-accent bg-accent-soft" : "border-line bg-surface",
      )}
    >
      {busy ? (
        <>
          <Spinner className="size-6" />
          <p className="mt-3 text-sm font-medium text-ink">{status}</p>
          <p className="mt-1 text-xs text-ink-3">Large files can take a little while.</p>
        </>
      ) : (
        <>
          <div className="flex size-11 items-center justify-center rounded-full bg-accent-soft text-accent"><UploadCloud className="size-5" /></div>
          <p className="mt-3 text-sm font-medium text-ink">Drop a CSV or Excel file here</p>
          <p className="mt-1 text-xs text-ink-3">CSV, XLS or XLSX · your original file is never modified</p>
          <button onClick={() => input.current?.click()}
            className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-accent px-3.5 py-2 text-sm font-medium text-accent-fg hover:opacity-90">
            <FileUp className="size-4" /> Choose file
          </button>
        </>
      )}
      <input ref={input} type="file" accept={ACCEPT} className="hidden" onChange={(e) => void handle(e.target.files?.[0])} />
    </div>
  );
}
