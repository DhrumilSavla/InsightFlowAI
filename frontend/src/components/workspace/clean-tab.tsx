"use client";

import { History, RotateCcw, Wand2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge, Button, Card, CardHeader, EmptyState, Input, Label, Select } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { Dataset, Profile } from "@/lib/types";

type Op = Record<string, unknown> & { op: string };
type Suggestion = { op: string; column?: string; reason: string; operation: Op };
type Run = { id: number; operations: Op[]; summary: { rows_before?: number; rows_after?: number; columns_before?: number; columns_after?: number; reset?: boolean }; created_at: string };

const OP_LABEL: Record<string, string> = {
  drop_duplicates: "Remove duplicate rows",
  fill_missing: "Fill missing values",
  drop_missing_rows: "Drop rows with missing values",
  drop_columns: "Drop columns",
  convert_type: "Convert column type",
  parse_dates: "Parse dates",
  normalize_column_names: "Normalize column names (snake_case)",
  trim_whitespace: "Trim whitespace",
  standardize_categories: "Standardize category text",
  handle_outliers: "Handle outliers",
  rename_column: "Rename column",
};

function describe(op: Op): string {
  const cols = (op.columns as string[] | undefined)?.join(", ") ?? (op.column as string | undefined);
  const extras = [op.strategy && `strategy: ${op.strategy}`, op.to && `to ${op.to}`, op.action && `action: ${op.action}`, op.case && `case: ${op.case}`, op.new_name && `→ ${op.new_name}`]
    .filter(Boolean).join(", ");
  return `${OP_LABEL[op.op] ?? op.op}${cols ? ` — ${cols}` : ""}${extras ? ` (${extras})` : ""}`;
}

export function CleanTab({ dataset, profile, onChanged }: { dataset: Dataset; profile: Profile | null; onChanged: () => Promise<void> }) {
  const [suggestions, setSuggestions] = useState<Suggestion[] | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [custom, setCustom] = useState<Op[]>([]);
  const [history, setHistory] = useState<Run[]>([]);
  const [busy, setBusy] = useState(false);
  const [reset, setReset] = useState(false);

  // builder state
  const [bOp, setBOp] = useState("fill_missing");
  const [bCol, setBCol] = useState("");
  const [bParam, setBParam] = useState("");
  const [bValue, setBValue] = useState("");

  const load = useCallback(async () => {
    const [s, h] = await Promise.all([
      api.get<{ suggestions: Suggestion[] }>(`/datasets/${dataset.id}/clean/suggestions`),
      api.get<{ history: Run[] }>(`/datasets/${dataset.id}/clean/history`),
    ]);
    setSuggestions(s.suggestions);
    setSelected(new Set());
    setHistory(h.history);
  }, [dataset.id]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load().catch((e) => toast.error(errorMessage(e)));
  }, [load, dataset.data_version]);

  const columns = profile?.columns.map((c) => c.name) ?? [];

  function addCustom() {
    const op: Op = { op: bOp };
    const needsCol = !["drop_duplicates", "normalize_column_names"].includes(bOp);
    if (needsCol && !bCol) return toast.error("Choose a column.");
    if (["convert_type", "handle_outliers", "rename_column"].includes(bOp)) op.column = bCol;
    else if (needsCol) op.columns = [bCol];
    if (bOp === "fill_missing") { op.strategy = bParam || "median"; if (op.strategy === "constant") op.value = bValue; }
    if (bOp === "convert_type") op.to = bParam || "numeric";
    if (bOp === "handle_outliers") { op.method = "iqr"; op.action = bParam || "flag"; }
    if (bOp === "standardize_categories") op.case = bParam || "title";
    if (bOp === "rename_column") { if (!bValue.trim()) return toast.error("Enter the new name."); op.new_name = bValue.trim(); }
    setCustom((c) => [...c, op]);
    setBValue("");
  }

  async function apply() {
    const ops = [...(suggestions ?? []).filter((_, i) => selected.has(i)).map((s) => s.operation), ...custom];
    if (!ops.length) return toast.error("Select at least one operation.");
    setBusy(true);
    try {
      const r = await api.post<{ summary: { rows_before: number; rows_after: number; columns_after: number } }>(`/datasets/${dataset.id}/clean`, { operations: ops, reset });
      toast.success(`Cleaned copy saved: ${r.summary.rows_before.toLocaleString()} → ${r.summary.rows_after.toLocaleString()} rows`);
      setCustom([]);
      await onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function resetAll() {
    setBusy(true);
    try {
      await api.post(`/datasets/${dataset.id}/clean/reset`);
      toast.success("Reverted to the original data");
      await onChanged();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const paramOptions: Record<string, string[]> = {
    fill_missing: ["median", "mean", "mode", "zero", "constant", "ffill", "bfill"],
    convert_type: ["numeric", "datetime", "string", "boolean", "category"],
    handle_outliers: ["flag", "cap", "remove"],
    standardize_categories: ["title", "lower", "upper", "none"],
  };

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
      <div className="space-y-6">
        <Card>
          <CardHeader title="Suggested cleaning" description="Recommendations from the profile. Nothing is applied until you choose." />
          <div className="px-5 py-3">
            {suggestions === null ? <p className="text-sm text-ink-2">Loading…</p> : suggestions.length === 0 ? (
              <EmptyState icon={<Wand2 className="size-5" />} title="No issues found" description="The profile did not reveal anything that obviously needs cleaning." />
            ) : (
              <ul className="divide-y divide-line">
                {suggestions.map((s, i) => (
                  <li key={i} className="flex items-start gap-3 py-2.5">
                    <input id={`s${i}`} type="checkbox" className="mt-1 size-4 accent-[var(--accent)]" checked={selected.has(i)}
                      onChange={(e) => { const n = new Set(selected); if (e.target.checked) n.add(i); else n.delete(i); setSelected(n); }} />
                    <label htmlFor={`s${i}`} className="text-[13px]">
                      <span className="font-medium text-ink">{describe(s.operation)}</span>
                      <span className="mt-0.5 block text-ink-2">{s.reason}</span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>

        <Card>
          <CardHeader title="Add an operation" description="Build your own cleaning steps; they run after the selected suggestions, in order." />
          <div className="grid gap-3 px-5 py-4 sm:grid-cols-4">
            <div className="sm:col-span-2">
              <Label htmlFor="b-op">Operation</Label>
              <Select id="b-op" className="w-full" value={bOp} onChange={(e) => { setBOp(e.target.value); setBParam(""); }}>
                {Object.entries(OP_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </Select>
            </div>
            {!["drop_duplicates", "normalize_column_names"].includes(bOp) && (
              <div className="sm:col-span-2">
                <Label htmlFor="b-col">Column</Label>
                <Select id="b-col" className="w-full" value={bCol} onChange={(e) => setBCol(e.target.value)}>
                  <option value="">Choose…</option>
                  {columns.map((c) => <option key={c} value={c}>{c}</option>)}
                </Select>
              </div>
            )}
            {paramOptions[bOp] && (
              <div className="sm:col-span-2">
                <Label htmlFor="b-param">Option</Label>
                <Select id="b-param" className="w-full" value={bParam} onChange={(e) => setBParam(e.target.value)}>
                  {paramOptions[bOp].map((p) => <option key={p} value={p}>{p}</option>)}
                </Select>
              </div>
            )}
            {((bOp === "fill_missing" && bParam === "constant") || bOp === "rename_column") && (
              <div className="sm:col-span-2">
                <Label htmlFor="b-value">{bOp === "rename_column" ? "New name" : "Fill value"}</Label>
                <Input id="b-value" value={bValue} onChange={(e) => setBValue(e.target.value)} />
              </div>
            )}
            <div className="flex items-end sm:col-span-4"><Button size="sm" onClick={addCustom}>Add step</Button></div>
          </div>
          {custom.length > 0 && (
            <ol className="mx-5 mb-4 space-y-1 rounded-lg bg-surface-2 px-4 py-3 text-[13px] text-ink">
              {custom.map((c, i) => (
                <li key={i} className="flex justify-between gap-2">
                  <span>{i + 1}. {describe(c)}</span>
                  <button className="text-xs text-ink-3 hover:text-bad" onClick={() => setCustom(custom.filter((_, j) => j !== i))}>Remove</button>
                </li>
              ))}
            </ol>
          )}
        </Card>

        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" loading={busy} onClick={apply}>Apply to a cleaned copy</Button>
          {dataset.has_cleaned_version && (
            <label className="flex items-center gap-2 text-[13px] text-ink-2">
              <input type="checkbox" className="size-4" checked={reset} onChange={(e) => setReset(e.target.checked)} />
              Start from the original instead of the current cleaned copy
            </label>
          )}
        </div>
      </div>

      <div className="space-y-4">
        <Card className="p-5">
          <p className="text-sm font-semibold text-ink">Your original stays untouched</p>
          <p className="mt-1 text-[13px] text-ink-2">Cleaning writes a separate copy. Analytics, insights and reports use the cleaned copy when one exists.</p>
          {dataset.has_cleaned_version && (
            <Button size="sm" className="mt-3" onClick={resetAll} loading={busy}><RotateCcw className="size-3.5" /> Revert to original</Button>
          )}
        </Card>
        <Card>
          <CardHeader title="Cleaning history" />
          <div className="px-5 py-3">
            {history.length === 0 ? <p className="text-[13px] text-ink-3">No cleaning applied yet.</p> : (
              <ul className="space-y-3">
                {history.map((h) => (
                  <li key={h.id} className="text-[13px]">
                    <p className="flex items-center gap-1.5 text-ink-2"><History className="size-3.5" aria-hidden />{fmtDate(h.created_at)}
                      {h.summary.reset && h.operations[0]?.op === "reset" ? <Badge>reverted</Badge> : h.summary.reset ? <Badge>from original</Badge> : null}</p>
                    {h.operations[0]?.op !== "reset" && (
                      <>
                        <ul className="mt-1 list-disc pl-5 text-ink">{h.operations.map((o, i) => <li key={i}>{describe(o)}</li>)}</ul>
                        <p className="mt-0.5 text-xs text-ink-3">Rows {h.summary.rows_before?.toLocaleString()} → {h.summary.rows_after?.toLocaleString()} · columns {h.summary.columns_before} → {h.summary.columns_after}</p>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
