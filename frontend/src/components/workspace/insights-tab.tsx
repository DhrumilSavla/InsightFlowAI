"use client";

import { Sparkles } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { InsightSections } from "@/components/analytics-widgets";
import { Button, Card, EmptyState, Notice, Skeleton } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { fmtDate } from "@/lib/format";
import type { Dataset, Insights } from "@/lib/types";

export function InsightsTab({ dataset }: { dataset: Dataset }) {
  const { user } = useAuth();
  const [data, setData] = useState<Insights | null>(null);
  const [busy, setBusy] = useState(false);
  const [llm, setLlm] = useState<{ llm_configured: boolean; llm_provider: string | null } | null>(null);

  useEffect(() => {
    api.get<Insights>(`/insights/${dataset.id}`).then(setData).catch((e) => toast.error(errorMessage(e)));
    api.get<{ llm_configured: boolean; llm_provider: string | null }>("/app/info").then(setLlm).catch(() => {});
  }, [dataset.id]);

  async function generate() {
    setBusy(true);
    try {
      const r = await api.post<Insights>(`/insights/${dataset.id}/generate`, { use_llm: true });
      setData(r);
      toast.success(r.source?.startsWith("llm") ? "AI insights generated and verified" : "Insights generated");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const stale = data?.generated_at && new Date(data.generated_at) < new Date(dataset.updated_at);
  const aiActive = llm?.llm_configured && user?.llm_consent;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-[13px] text-ink-2">
          {data?.generated_at ? <>Generated {fmtDate(data.generated_at)}</> : "No insights generated yet."}
          {" · "}
          {aiActive ? <>AI interpretation via {llm?.llm_provider} (numbers verified against computed evidence)</> :
            llm?.llm_configured ? <>Rule-based. <Link href="/app/settings" className="text-accent hover:underline">Allow AI interpretation</Link> to use the configured LLM.</> :
              <>Rule-based (no LLM configured).</>}
        </div>
        <Button variant="primary" loading={busy} onClick={generate}><Sparkles className="size-4" />{data?.items.length ? "Regenerate" : "Generate insights"}</Button>
      </div>
      {stale && <Notice>The data changed after these insights were generated. Regenerate to refresh them.</Notice>}
      {data?.fallback_reason && data.source === "rules" && aiActive && <Notice tone="info">{data.fallback_reason}</Notice>}
      {data === null ? <Skeleton className="h-40" /> : data.items.length === 0 ? (
        <Card><EmptyState icon={<Sparkles className="size-5" />} title="Generate insights" description="InsightFlow summarises KPIs, trends, anomalies and data quality into findings and recommendations." /></Card>
      ) : (
        <InsightSections items={data.items} source={data.source} />
      )}
    </div>
  );
}
