import { Badge } from "@/components/ui";
import type { Dataset } from "@/lib/types";

export function StatusBadge({ status }: { status: Dataset["processing_status"] }) {
  const map = {
    READY: { tone: "good", label: "Ready" },
    PROCESSING: { tone: "accent", label: "Processing" },
    UPLOADED: { tone: "accent", label: "Uploaded" },
    AWAITING_SHEET_SELECTION: { tone: "warn", label: "Choose sheet" },
    FAILED: { tone: "bad", label: "Failed" },
  } as const;
  const s = map[status];
  return <Badge tone={s.tone}>{s.label}</Badge>;
}
