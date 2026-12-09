import type { ValueFormat } from "./types";

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const full0 = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
const full2 = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });

/** Value for display. Currency has no symbol because the source currency is unknown. */
export function fmtValue(v: unknown, format: ValueFormat | undefined = "number", opts: { compact?: boolean } = {}): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(n)) return String(v);
  if (format === "percent") return `${full2.format(Math.round(n * 10) / 10)}%`;
  if (format === "ratio") return `${full2.format(Math.round(n * 1000) / 10)}%`;
  if (opts.compact && Math.abs(n) >= 10_000) return compact.format(n);
  if (format === "integer") return full0.format(n);
  if (format === "currency") return Math.abs(n) >= 1000 ? full0.format(n) : full2.format(n);
  return Math.abs(n) >= 1000 ? full0.format(n) : full2.format(n);
}

/** Axis ticks: in full under 10,000, compact above. */
export function fmtTick(v: number, format?: ValueFormat): string {
  if (format === "percent") return `${v}%`;
  if (format === "ratio") return `${Math.round(v * 100)}%`;
  return Math.abs(v) >= 10_000 ? compact.format(v) : full0.format(v);
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function fmtCell(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : full2.format(v);
  if (typeof v === "boolean") return v ? "true" : "false";
  const s = String(v);
  if (/^\d{4}-\d{2}-\d{2}T00:00:00$/.test(s)) return s.slice(0, 10);
  return s;
}
