"use client";

import { AlertTriangle, Calendar, Hash, KeyRound, ToggleLeft, Type, TextQuote } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, Button, Card, CardHeader, Notice, Select, Skeleton } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { fmtCell, fmtValue } from "@/lib/format";
import type { ColumnProfile, Dataset, Profile } from "@/lib/types";

const TYPE_ICON: Record<string, React.ElementType> = {
  numeric: Hash, categorical: Type, datetime: Calendar, boolean: ToggleLeft, identifier: KeyRound, text: TextQuote,
};

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-[13px] text-ink-2">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight text-ink">{value}</p>
      {hint && <p className="mt-0.5 text-xs text-ink-3">{hint}</p>}
    </Card>
  );
}

function ColumnSummary({ c }: { c: ColumnProfile }) {
  if (c.numeric) {
    const n = c.numeric as Record<string, number | null>;
    return <span>mean {fmtValue(n.mean)} · median {fmtValue(n.median)} · min {fmtValue(n.min)} · max {fmtValue(n.max)}</span>;
  }
  if (c.datetime) return <span>{c.datetime.min?.slice(0, 10)} → {c.datetime.max?.slice(0, 10)} · {c.datetime.native_granularity ?? "irregular"}</span>;
  if (c.boolean) return <span>{fmtValue(c.boolean.true_pct, "percent")} true</span>;
  if (c.categorical) {
    const top = c.categorical.top_values.slice(0, 3).map((t) => `${t.value} (${fmtValue(t.pct, "percent")})`).join(", ");
    return <span className="truncate">{top}</span>;
  }
  return null;
}

type Preview = { columns: { name: string; detected_type: string }[]; rows: Record<string, unknown>[]; total_rows: number; offset: number; limit: number; version: string };

export function OverviewTab({ dataset, profile }: { dataset: Dataset; profile: Profile | null }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [offset, setOffset] = useState(0);
  const [version, setVersion] = useState<"cleaned" | "original">("cleaned");
  const [error, setError] = useState<string | null>(null);
  const limit = 25;

  useEffect(() => {
    let cancelled = false;
    api.get<Preview>(`/datasets/${dataset.id}/preview`, { offset, limit, version })
      .then((p) => { if (!cancelled) { setPreview(p); setError(null); } })
      .catch((e) => !cancelled && setError(errorMessage(e)));
    return () => { cancelled = true; };
  }, [dataset.id, dataset.data_version, offset, version]);

  if (!profile) return <div className="grid gap-4 sm:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-24" />)}</div>;

  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Rows" value={profile.row_count.toLocaleString()} hint={profile.is_cleaned ? "Cleaned version" : "Original data"} />
        <Stat label="Columns" value={String(profile.column_count)} hint={Object.entries(profile.columns_by_type).map(([t, c]) => `${c.length} ${t}`).join(" · ")} />
        <Stat label="Missing cells" value={fmtValue(profile.missing_pct, "percent")} hint={`${profile.missing_total.toLocaleString()} cells`} />
        <Stat label="Data quality" value={`${profile.quality_score}/100`} hint={`${profile.duplicate_rows.toLocaleString()} duplicate rows`} />
      </div>

      {profile.warnings.length > 0 && (
        <Notice>
          <div className="flex gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
            <ul className="space-y-0.5">{profile.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          </div>
        </Notice>
      )}

      <Card>
        <CardHeader title="Columns" description="Detected types and data-quality per column." />
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="border-y border-line text-left text-xs text-ink-2">
                <th className="px-5 py-2 font-medium">Column</th>
                <th className="px-3 py-2 font-medium">Type</th>
                <th className="px-3 py-2 text-right font-medium">Missing</th>
                <th className="px-3 py-2 text-right font-medium">Unique</th>
                <th className="px-3 py-2 font-medium">Summary</th>
              </tr>
            </thead>
            <tbody>
              {profile.columns.map((c) => {
                const Icon = TYPE_ICON[c.detected_type] ?? Type;
                return (
                  <tr key={c.name} className="border-b border-line last:border-0 align-top">
                    <td className="px-5 py-2.5">
                      <p className="font-medium text-ink">{c.name}</p>
                      {c.warnings.map((w) => <p key={w} className="mt-0.5 text-xs text-warn-fg">{w}</p>)}
                    </td>
                    <td className="px-3 py-2.5"><Badge><Icon className="size-3" aria-hidden />{c.detected_type}</Badge></td>
                    <td className="px-3 py-2.5 text-right tabular text-ink-2">{c.missing_count ? `${c.missing_count.toLocaleString()} (${fmtValue(c.missing_pct, "percent")})` : "—"}</td>
                    <td className="px-3 py-2.5 text-right tabular text-ink-2">{c.unique_count.toLocaleString()}</td>
                    <td className="max-w-md px-3 py-2.5 text-ink-2"><ColumnSummary c={c} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <Card>
        <CardHeader title="Data preview"
          description={preview ? `Rows ${preview.total_rows ? offset + 1 : 0}–${Math.min(offset + limit, preview.total_rows)} of ${preview.total_rows.toLocaleString()}` : "Loading…"}
          actions={dataset.has_cleaned_version ? (
            <Select value={version} onChange={(e) => { setVersion(e.target.value as "cleaned" | "original"); setOffset(0); }} className="h-8 text-[13px]" aria-label="Data version">
              <option value="cleaned">Cleaned</option>
              <option value="original">Original</option>
            </Select>
          ) : undefined} />
        {error && <p className="px-5 py-3 text-sm text-bad">{error}</p>}
        {preview && (
          <>
            <div className="mt-3 max-h-[480px] overflow-auto border-t border-line">
              <table className="w-full text-xs">
                <thead className="sticky top-0 bg-surface">
                  <tr>{preview.columns.map((c) => <th key={c.name} className="border-b border-line px-3 py-2 text-left font-medium whitespace-nowrap text-ink-2">{c.name}</th>)}</tr>
                </thead>
                <tbody>
                  {preview.rows.map((r, i) => (
                    <tr key={i} className="border-b border-line/60">
                      {preview.columns.map((c) => (
                        <td key={c.name} className={`max-w-64 truncate px-3 py-1.5 whitespace-nowrap ${typeof r[c.name] === "number" ? "text-right tabular" : ""} ${r[c.name] === null ? "text-ink-3" : "text-ink"}`}>
                          {r[c.name] === null ? "null" : fmtCell(r[c.name])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex justify-end gap-2 px-5 py-3">
              <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</Button>
              <Button size="sm" disabled={offset + limit >= preview.total_rows} onClick={() => setOffset(offset + limit)}>Next</Button>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
