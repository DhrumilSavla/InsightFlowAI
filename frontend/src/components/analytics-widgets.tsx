"use client";

import { AlertCircle, AlertOctagon, AlertTriangle, ArrowDownRight, ArrowUpRight, Info, Lightbulb, ListChecks, Minus, Sparkles, TrendingDown, TrendingUp, X } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, CardHeader, EmptyState, Input, Select } from "@/components/ui";
import { fmtValue } from "@/lib/format";
import type { Anomaly, Filter, FilterOption, InsightItem, Kpi } from "@/lib/types";
import { cn } from "@/lib/utils";

export function KpiCard({ kpi }: { kpi: Kpi }) {
  const comp = kpi.comparison;
  const change = comp?.change_pct ?? null;
  const [open, setOpen] = useState(false);
  return (
    <Card className="flex flex-col p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-[13px] text-ink-2">{kpi.name}</p>
        <div className="flex items-center gap-1">
          {kpi.status === "suggested" && <Badge tone="warn">Needs confirmation</Badge>}
          {kpi.status === "unavailable" && <Badge>Unavailable</Badge>}
          <button onClick={() => setOpen((v) => !v)} className="rounded p-0.5 text-ink-3 hover:text-ink" aria-label={`How ${kpi.name} is calculated`} aria-expanded={open}>
            <Info className="size-3.5" />
          </button>
        </div>
      </div>
      <p className={cn("mt-1.5 text-2xl font-semibold tracking-tight text-ink", kpi.value === null && "text-ink-3")}>
        {fmtValue(kpi.value, kpi.format, { compact: true })}
      </p>
      {comp && change !== null && (
        <p className="mt-1 flex items-center gap-1 text-xs text-ink-2">
          <span className={cn("inline-flex items-center gap-0.5 font-medium", change > 0 ? "text-good" : change < 0 ? "text-bad" : "text-ink-2")}>
            {change > 0 ? <ArrowUpRight className="size-3.5" /> : change < 0 ? <ArrowDownRight className="size-3.5" /> : <Minus className="size-3.5" />}
            {change > 0 ? "+" : ""}{fmtValue(change, "percent")}
          </span>
          vs {comp.previous_period}
          {comp.partial_latest_period && <span title="The latest period may be incomplete">· partial</span>}
        </p>
      )}
      {kpi.status !== "calculated" && kpi.reason && <p className="mt-1 text-xs text-ink-3">{kpi.reason}</p>}
      {open && (
        <div className="mt-3 space-y-1 border-t border-line pt-2.5 text-xs text-ink-2">
          <p>{kpi.description}</p>
          <p><span className="text-ink-3">Formula:</span> <code className="font-mono text-ink">{kpi.formula}</code></p>
          <p><span className="text-ink-3">Confidence:</span> {Math.round(kpi.confidence * 100)}%</p>
          {kpi.assumptions.length > 0 && <p><span className="text-ink-3">Assumes:</span> {kpi.assumptions.join("; ")}</p>}
          {comp?.note && <p>{comp.note}</p>}
        </div>
      )}
    </Card>
  );
}

const SEVERITY = {
  high: { icon: AlertOctagon, label: "High", color: "var(--status-critical)" },
  medium: { icon: AlertTriangle, label: "Medium", color: "var(--status-serious)" },
  low: { icon: AlertCircle, label: "Low", color: "var(--status-warning)" },
} as const;

function refText(a: Anomaly): string | null {
  const r = a.record_reference as Record<string, unknown> | null;
  if (!r) return null;
  if (r.identifier !== undefined && r.identifier !== null) return `${r.identifier_column}: ${r.identifier}`;
  if (r.period) return `Period ${r.period}`;
  if (r.row_number) return `Row ${r.row_number}`;
  return null;
}

export function AnomalyList({ items, disclaimer, total, limit = 8 }: { items: Anomaly[]; disclaimer?: string; total?: number; limit?: number }) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? items : items.slice(0, limit);
  return (
    <Card>
      <CardHeader title="Potential anomalies" description={disclaimer ?? "Statistically unusual values — not confirmed problems."}
        actions={total !== undefined ? <Badge>{total} detected</Badge> : undefined} />
      {items.length === 0 ? (
        <EmptyState title="No anomalies detected" description="No values fell outside the statistical thresholds." />
      ) : (
        <ul className="divide-y divide-line px-5 pb-2">
          {shown.map((a) => {
            const s = SEVERITY[a.severity];
            const ref = refText(a);
            return (
              <li key={a.id} className="flex gap-3 py-3">
                <s.icon className="mt-0.5 size-4 shrink-0" style={{ color: s.color }} aria-hidden />
                <div className="min-w-0 text-[13px]">
                  <p className="font-medium text-ink">
                    <span className="sr-only">{s.label} severity: </span>{a.column}
                    <span className="ml-2 text-xs font-normal text-ink-3">{s.label} · {a.method}{ref ? ` · ${ref}` : ""}</span>
                  </p>
                  <p className="mt-0.5 text-ink-2">{a.explanation}</p>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {items.length > limit && (
        <div className="px-5 pb-4">
          <Button size="sm" variant="ghost" onClick={() => setShowAll((v) => !v)}>{showAll ? "Show fewer" : `Show all ${items.length}`}</Button>
        </div>
      )}
    </Card>
  );
}

const INSIGHT_SECTIONS: { type: string; title: string; icon: React.ElementType }[] = [
  { type: "key_finding", title: "Key findings", icon: ListChecks },
  { type: "positive_trend", title: "Positive trends", icon: TrendingUp },
  { type: "negative_trend", title: "Negative trends", icon: TrendingDown },
  { type: "anomaly", title: "Anomalies", icon: AlertTriangle },
  { type: "recommendation", title: "Recommendations", icon: Lightbulb },
  { type: "caveat", title: "Caveats", icon: Info },
];

export function InsightSections({ items, source }: { items: InsightItem[]; source?: string | null }) {
  const summary = items.find((i) => i.type === "executive_summary");
  return (
    <div className="space-y-4">
      {summary && (
        <Card className="p-5">
          <div className="mb-2 flex items-center gap-2">
            <Sparkles className="size-4 text-accent" aria-hidden />
            <h3 className="text-sm font-semibold text-ink">Executive summary</h3>
            {source && <Badge tone={source.startsWith("llm") ? "accent" : "neutral"}>{source.startsWith("llm") ? "AI-generated · verified numbers" : "Rule-based"}</Badge>}
          </div>
          <p className="text-sm leading-relaxed text-ink">{summary.text}</p>
        </Card>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        {INSIGHT_SECTIONS.map((sec) => {
          const list = items.filter((i) => i.type === sec.type);
          if (!list.length) return null;
          return (
            <Card key={sec.type} className="p-5">
              <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-ink"><sec.icon className="size-4 text-ink-2" aria-hidden />{sec.title}</h3>
              <ul className="space-y-2">
                {list.map((i, idx) => <li key={i.id ?? idx} className="text-[13px] leading-relaxed text-ink-2">{i.text}</li>)}
              </ul>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

function filterLabel(f: Filter): string {
  const v = Array.isArray(f.value) ? f.value.join(" – ") : String(f.value);
  const op = { eq: "is", neq: "is not", gte: "≥", lte: "≤", between: "between", in: "in" }[f.op] ?? f.op;
  return `${f.column} ${op} ${v}`;
}

/** One row of filters above the charts: pick a field, pick a value, chips for active filters. */
export function FilterBar({ options, filters, onChange }: { options: FilterOption[]; filters: Filter[]; onChange: (f: Filter[]) => void }) {
  const [col, setCol] = useState("");
  const [val, setVal] = useState("");
  const [lo, setLo] = useState("");
  const [hi, setHi] = useState("");
  const opt = options.find((o) => o.column === col);

  function add() {
    if (!opt) return;
    let f: Filter | null = null;
    if (opt.kind === "category" && val) f = { column: col, op: "eq", value: val };
    if ((opt.kind === "date" || opt.kind === "number") && (lo || hi)) {
      const conv = (s: string) => (opt.kind === "number" ? (s === "" ? null : Number(s)) : s || null);
      f = { column: col, op: "between", value: [conv(lo) ?? opt.min, conv(hi) ?? opt.max] };
    }
    if (!f) return;
    onChange([...filters.filter((x) => x.column !== col), f]);
    setVal(""); setLo(""); setHi("");
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select value={col} onChange={(e) => { setCol(e.target.value); setVal(""); setLo(""); setHi(""); }} aria-label="Filter field" className="h-8 text-[13px]">
        <option value="">Add filter…</option>
        {options.map((o) => <option key={o.column} value={o.column}>{o.label}</option>)}
      </Select>
      {opt?.kind === "category" && (
        <Select value={val} onChange={(e) => setVal(e.target.value)} aria-label="Filter value" className="h-8 max-w-56 text-[13px]">
          <option value="">Choose value…</option>
          {opt.values.map((v) => <option key={v} value={v}>{v}</option>)}
        </Select>
      )}
      {opt && opt.kind !== "category" && (
        <>
          <Input className="h-8 w-36 text-[13px]" type={opt.kind === "date" ? "date" : "number"} value={lo} onChange={(e) => setLo(e.target.value)}
            aria-label="From" placeholder={opt.kind === "number" ? `≥ ${opt.min}` : undefined}
            min={opt.kind === "date" ? String(opt.min).slice(0, 10) : undefined} max={opt.kind === "date" ? String(opt.max).slice(0, 10) : undefined} />
          <span className="text-xs text-ink-3">to</span>
          <Input className="h-8 w-36 text-[13px]" type={opt.kind === "date" ? "date" : "number"} value={hi} onChange={(e) => setHi(e.target.value)}
            aria-label="To" placeholder={opt.kind === "number" ? `≤ ${opt.max}` : undefined}
            min={opt.kind === "date" ? String(opt.min).slice(0, 10) : undefined} max={opt.kind === "date" ? String(opt.max).slice(0, 10) : undefined} />
        </>
      )}
      {opt && <Button size="sm" onClick={add}>Apply</Button>}
      {filters.map((f) => (
        <span key={f.column} className="inline-flex items-center gap-1 rounded-full border border-line bg-surface px-2.5 py-1 text-xs text-ink">
          {filterLabel(f)}
          <button onClick={() => onChange(filters.filter((x) => x !== f))} aria-label={`Remove filter ${filterLabel(f)}`} className="text-ink-3 hover:text-ink">
            <X className="size-3" />
          </button>
        </span>
      ))}
      {filters.length > 1 && <Button size="sm" variant="ghost" onClick={() => onChange([])}>Clear all</Button>}
    </div>
  );
}
