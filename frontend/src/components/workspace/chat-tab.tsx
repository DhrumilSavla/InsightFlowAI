"use client";

import { Bot, ChevronDown, Send, User } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ChartView } from "@/components/charts";
import { Button, Card, Spinner } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { fmtCell } from "@/lib/format";
import type { ChatResponse, Dataset } from "@/lib/types";

const HEADER: Record<string, string> = { value: "Value", share_pct: "Share %", change_pct: "Change %", period: "Period", records: "Rows", count: "Count" };

type Msg = { role: "user" | "assistant"; content: string; response?: ChatResponse; error?: boolean };

function ResultTable({ r }: { r: ChatResponse["result"] }) {
  if (!r.rows.length) return null;
  const cols = r.columns.length ? r.columns : Object.keys(r.rows[0]);
  return (
    <div className="mt-3 max-h-64 overflow-auto rounded-lg border border-line">
      <table className="w-full text-xs">
        <thead className="sticky top-0 bg-surface-2">
          <tr>{cols.map((c) => <th key={c} className="px-2.5 py-1.5 text-left font-medium text-ink-2">{(c === "value" && r.value_label) || HEADER[c] || c.replace(/_/g, " ")}</th>)}</tr>
        </thead>
        <tbody>
          {r.rows.slice(0, 50).map((row, i) => (
            <tr key={i} className="border-t border-line">
              {cols.map((c) => <td key={c} className={`px-2.5 py-1.5 text-ink ${typeof row[c] === "number" ? "text-right tabular" : ""}`}>{fmtCell(row[c])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ChatTab({ dataset }: { dataset: Dataset }) {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.get<{ suggestions: string[] }>(`/chat/${dataset.id}/history`, { session_id: "none" })
      .then((r) => setSuggestions(r.suggestions)).catch(() => {});
  }, [dataset.id]);
  // Braces matter: an effect may only return a cleanup function, and scrollIntoView can return a Promise.
  useEffect(() => {
    if (messages.length) end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  async function ask(question: string) {
    const text = question.trim();
    if (!text || busy) return;
    setQ("");
    setMessages((m) => [...m, { role: "user", content: text }]);
    setBusy(true);
    try {
      const r = await api.post<ChatResponse>(`/chat/${dataset.id}`, { question: text, session_id: session });
      setSession(r.session_id);
      setMessages((m) => [...m, { role: "assistant", content: r.answer, response: r }]);
    } catch (e) {
      setMessages((m) => [...m, { role: "assistant", content: errorMessage(e), error: true }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="flex h-[calc(100vh-260px)] min-h-[480px] flex-col">
      <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
        {messages.length === 0 && (
          <div className="mx-auto max-w-lg pt-6 text-center">
            <div className="mx-auto flex size-10 items-center justify-center rounded-full bg-accent-soft text-accent"><Bot className="size-5" /></div>
            <p className="mt-3 text-sm font-semibold text-ink">Ask a question about {dataset.dataset_name}</p>
            <p className="mt-1 text-[13px] text-ink-2">Questions become validated, allow-listed analyses — never generated code. Follow-ups like “what about by quarter?” keep the context.</p>
            <div className="mt-5 flex flex-wrap justify-center gap-2">
              {suggestions.map((s) => (
                <button key={s} onClick={() => ask(s)} className="rounded-full border border-line bg-surface px-3 py-1.5 text-[13px] text-ink-2 hover:border-accent hover:text-ink">{s}</button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className="flex gap-3">
            <div className={`flex size-7 shrink-0 items-center justify-center rounded-full ${m.role === "user" ? "bg-surface-2 text-ink-2" : "bg-accent-soft text-accent"}`}>
              {m.role === "user" ? <User className="size-3.5" /> : <Bot className="size-3.5" />}
            </div>
            <div className="min-w-0 flex-1">
              <p className={`whitespace-pre-line text-sm leading-relaxed ${m.error ? "text-bad" : "text-ink"}`}>{m.content}</p>
              {m.response?.chart && m.response.chart.data.length > 1 && (
                <div className="mt-3 rounded-lg border border-line p-2"><ChartView chart={m.response.chart} height={220} /></div>
              )}
              {m.response && <ResultTable r={m.response.result} />}
              {m.response && (
                <details className="mt-2 text-xs text-ink-3">
                  <summary className="flex cursor-pointer list-none items-center gap-1 hover:text-ink-2"><ChevronDown className="size-3" />How this was computed</summary>
                  <pre className="mt-1.5 overflow-x-auto rounded-md bg-surface-2 p-2.5 font-mono text-[11px] text-ink-2">
                    {JSON.stringify({ operation: m.response.plan.operation, params: m.response.plan.params, filters: m.response.plan.filters, planner: m.response.planner }, null, 2)}
                  </pre>
                  {m.response.planner_note && <p className="mt-1">{m.response.planner_note}</p>}
                </details>
              )}
            </div>
          </div>
        ))}
        {busy && <div className="flex items-center gap-2 pl-10 text-[13px] text-ink-2"><Spinner /> Analysing…</div>}
        <div ref={end} />
      </div>
      <form onSubmit={(e) => { e.preventDefault(); void ask(q); }} className="flex gap-2 border-t border-line p-3">
        <input value={q} onChange={(e) => setQ(e.target.value)} maxLength={1000} placeholder="e.g. Which region has the highest revenue?"
          className="h-10 flex-1 rounded-md border border-line bg-surface px-3 text-sm text-ink placeholder:text-ink-3 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
          aria-label="Question" />
        <Button type="submit" variant="primary" className="h-10" disabled={!q.trim()} loading={busy}><Send className="size-4" /><span className="sr-only sm:not-sr-only">Ask</span></Button>
      </form>
    </Card>
  );
}
