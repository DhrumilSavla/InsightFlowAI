"use client";

import { BarChart3, LineChart as LineIcon, PieChart as PieIcon, Table2 } from "lucide-react";
import { useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Scatter,
  ScatterChart, Tooltip, XAxis, YAxis,
} from "recharts";
import { Card, CardHeader } from "@/components/ui";
import { fmtTick, fmtValue } from "@/lib/format";
import type { ChartConfig, ChartType, ValueFormat } from "@/lib/types";
import { cn } from "@/lib/utils";

// Categorical slots in fixed order (validated palette). Never cycled: >8 series fold upstream.
const SLOT = (i: number) => `var(--series-${Math.min(i, 7) + 1})`;
const AXIS_TICK = { fontSize: 11 };

function TooltipBox({ active, payload, label, format, xLabel }: {
  active?: boolean; payload?: { name?: string; value?: number; color?: string; payload?: Record<string, unknown> }[];
  label?: string | number; format?: ValueFormat; xLabel?: string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-line bg-surface px-3 py-2 text-xs shadow-lg">
      {label !== undefined && <p className="mb-1 font-medium text-ink">{xLabel ? `${xLabel}: ` : ""}{String(label)}</p>}
      {payload.map((p, i) => (
        <div key={i} className="flex items-center gap-2 text-ink-2">
          <span className="inline-block size-2 rounded-full" style={{ background: p.color }} aria-hidden />
          <span>{p.name}</span>
          <span className="ml-auto pl-3 font-medium text-ink tabular">{fmtValue(p.value, format)}</span>
          {typeof p.payload?.share_pct === "number" && <span className="text-ink-3">({fmtValue(p.payload.share_pct, "percent")})</span>}
        </div>
      ))}
    </div>
  );
}

function legendFormatter(value: string) {
  return <span className="text-xs text-ink-2">{value}</span>;
}

export function ChartView({ chart, height = 280 }: { chart: ChartConfig; height?: number }) {
  const fmt = chart.y[0]?.format;
  const data = chart.data;
  const xKey = chart.x.field;
  const many = data.length > 8;
  const xAxis = (
    <XAxis dataKey={xKey} tick={AXIS_TICK} tickLine={false} interval={many ? "preserveStartEnd" : 0}
      angle={many && chart.x.type !== "time" ? -30 : 0} textAnchor={many && chart.x.type !== "time" ? "end" : "middle"}
      height={many && chart.x.type !== "time" ? 56 : 30} minTickGap={8} />
  );
  const yAxis = <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={52} tickFormatter={(v) => fmtTick(v, fmt)} />;
  const grid = <CartesianGrid vertical={false} strokeWidth={1} />;
  const tooltip = (cursor: boolean | object = { fill: "var(--surface-2)" }) => (
    <Tooltip cursor={cursor} content={<TooltipBox format={fmt} xLabel={chart.x.label} />} isAnimationActive={false} />
  );

  switch (chart.type) {
    case "line":
    case "multi_line": {
      const lines = chart.series.length
        ? chart.series.map((s, i) => ({ key: s.key, name: s.label, color: SLOT(i), dashed: false }))
        : chart.y.map((y, i) => ({ key: y.field, name: y.label, color: y.field === "moving_avg" ? "var(--text-3)" : SLOT(i), dashed: y.style === "dashed" }));
      return (
        <ResponsiveContainer width="100%" height={height}>
          <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            {grid}{xAxis}{yAxis}
            {tooltip({ stroke: "var(--axis)", strokeWidth: 1 })}
            {lines.length > 1 && <Legend verticalAlign="top" align="right" height={28} iconType="plainline" formatter={legendFormatter} />}
            {lines.map((l) => (
              <Line key={l.key} type="monotone" dataKey={l.key} name={l.name} stroke={l.color} strokeWidth={l.dashed ? 1.5 : 2}
                strokeDasharray={l.dashed ? "4 3" : undefined} dot={false} connectNulls={false} isAnimationActive={false}
                activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }} strokeLinecap="round" strokeLinejoin="round" />
            ))}
          </LineChart>
        </ResponsiveContainer>
      );
    }
    case "bar":
    case "histogram":
    case "grouped_bar":
    case "stacked_bar": {
      const stacked = chart.type === "stacked_bar";
      const bars = chart.series.length
        ? chart.series.map((s, i) => ({ key: s.key, name: s.label, color: SLOT(i) }))
        : [{ key: chart.y[0].field, name: chart.y[0].label, color: SLOT(0) }];
      return (
        <ResponsiveContainer width="100%" height={height}>
          <BarChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }} barGap={2} barCategoryGap={chart.type === "histogram" ? 2 : "20%"}>
            {grid}{xAxis}{yAxis}
            {tooltip()}
            {bars.length > 1 && <Legend verticalAlign="top" align="right" height={28} iconType="circle" iconSize={8} formatter={legendFormatter} />}
            {bars.map((b, i) => (
              <Bar key={b.key} dataKey={b.key} name={b.name} fill={b.color} maxBarSize={chart.type === "histogram" ? 48 : 24}
                stackId={stacked ? "s" : undefined} isAnimationActive={false}
                stroke={stacked ? "var(--surface)" : undefined} strokeWidth={stacked ? 2 : 0}
                radius={stacked ? (i === bars.length - 1 ? [4, 4, 0, 0] : [0, 0, 0, 0]) : [4, 4, 0, 0]} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      );
    }
    case "pie":
    case "donut": {
      const field = chart.y[0].field;
      return (
        <ResponsiveContainer width="100%" height={height}>
          <PieChart>
            <Tooltip content={<TooltipBox format={fmt} />} isAnimationActive={false} />
            <Legend verticalAlign="middle" align="right" layout="vertical" iconType="circle" iconSize={8}
              formatter={(value, entry) => {
                const share = (entry?.payload as { share_pct?: number } | undefined)?.share_pct;
                return <span className="text-xs text-ink-2">{value}{share != null && <span className="ml-1.5 text-ink tabular">{fmtValue(share, "percent")}</span>}</span>;
              }} />
            <Pie data={data} dataKey={field} nameKey={xKey} innerRadius={chart.type === "donut" ? "55%" : 0} outerRadius="85%"
              stroke="var(--surface)" strokeWidth={2} isAnimationActive={false}>
              {data.map((_, i) => <Cell key={i} fill={SLOT(i)} />)}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
      );
    }
    case "scatter": {
      const yfmt = chart.y[0]?.format;
      return (
        <ResponsiveContainer width="100%" height={height}>
          <ScatterChart margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid strokeWidth={1} />
            <XAxis type="number" dataKey="x" name={chart.x.label} tick={AXIS_TICK} tickLine={false} tickFormatter={(v) => fmtTick(v, chart.x.format)} />
            <YAxis type="number" dataKey="y" name={chart.y[0].label} tick={AXIS_TICK} tickLine={false} axisLine={false} width={52} tickFormatter={(v) => fmtTick(v, yfmt)} />
            <Tooltip cursor={{ stroke: "var(--axis)" }} isAnimationActive={false}
              content={({ active, payload }) => active && payload?.length ? (
                <div className="rounded-lg border border-line bg-surface px-3 py-2 text-xs shadow-lg">
                  <p className="text-ink-2">{chart.x.label}: <span className="font-medium text-ink">{fmtValue(payload[0].payload.x, chart.x.format)}</span></p>
                  <p className="text-ink-2">{chart.y[0].label}: <span className="font-medium text-ink">{fmtValue(payload[0].payload.y, yfmt)}</span></p>
                </div>) : null} />
            <Scatter data={data} fill={SLOT(0)} fillOpacity={0.75} stroke="var(--surface)" strokeWidth={1} isAnimationActive={false} />
          </ScatterChart>
        </ResponsiveContainer>
      );
    }
    default:
      return <p className="text-sm text-ink-2">Unsupported chart type.</p>;
  }
}

export function ChartTable({ chart }: { chart: ChartConfig }) {
  const keys = chart.data.length ? Object.keys(chart.data[0]) : [];
  const labels: Record<string, string> = { x: chart.x.label, share_pct: "Share", moving_avg: "Moving avg" };
  chart.y.forEach((y) => (labels[y.field] = y.label));
  chart.series.forEach((s) => (labels[s.key] = s.label));
  return (
    <div className="max-h-[280px] overflow-auto">
      <table className="w-full text-xs">
        <thead className="sticky top-0 bg-surface">
          <tr>{keys.map((k) => <th key={k} className="border-b border-line px-2 py-1.5 text-left font-medium text-ink-2">{labels[k] ?? k}</th>)}</tr>
        </thead>
        <tbody>
          {chart.data.map((row, i) => (
            <tr key={i} className="border-b border-line/60">
              {keys.map((k) => (
                <td key={k} className={cn("px-2 py-1.5 text-ink", typeof row[k] === "number" && "text-right tabular")}>
                  {typeof row[k] === "number" ? fmtValue(row[k], k === "share_pct" ? "percent" : chart.y[0]?.format) : String(row[k] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Compatible alternative renderings a user can switch between. */
function alternatives(chart: ChartConfig): ChartType[] {
  if (chart.type === "scatter") return [];
  if (chart.series.length) {
    if (chart.type === "stacked_bar" || chart.type === "grouped_bar") return ["stacked_bar", "grouped_bar"];
    return ["multi_line", "grouped_bar"];
  }
  if (chart.type === "donut" || chart.type === "pie") return ["donut", "bar"];
  if (chart.x.type === "time") return ["line", "bar"];
  if (chart.type === "histogram") return [];
  return ["bar", "line"];
}

const TYPE_ICON: Partial<Record<ChartType, React.ReactNode>> = {
  bar: <BarChart3 className="size-3.5" />, grouped_bar: <BarChart3 className="size-3.5" />, stacked_bar: <BarChart3 className="size-3.5" />,
  line: <LineIcon className="size-3.5" />, multi_line: <LineIcon className="size-3.5" />, donut: <PieIcon className="size-3.5" />,
};
const TYPE_LABEL: Partial<Record<ChartType, string>> = {
  bar: "Bar", line: "Line", donut: "Donut", multi_line: "Lines", grouped_bar: "Grouped", stacked_bar: "Stacked",
};

export function ChartCard({ chart, onTypeChange, className }: { chart: ChartConfig; onTypeChange?: (t: ChartType) => void; className?: string }) {
  const [table, setTable] = useState(false);
  const [localType, setLocalType] = useState<ChartType | null>(null);
  const type = localType ?? chart.type;
  // Line rendering of a single-series bar needs its moving-average column absent; that's fine.
  const shown: ChartConfig = { ...chart, type };
  const alts = alternatives(chart);
  return (
    <Card className={cn("flex flex-col", className)}>
      <CardHeader
        title={chart.title}
        description={chart.description}
        actions={
          <>
            {alts.length > 1 && !table && (
              <div className="flex rounded-md border border-line p-0.5" role="group" aria-label="Chart type">
                {alts.map((t) => (
                  <button key={t} onClick={() => { setLocalType(t); onTypeChange?.(t); }} title={TYPE_LABEL[t]} aria-pressed={type === t}
                    className={cn("rounded px-1.5 py-1 text-ink-2", type === t ? "bg-surface-2 text-ink" : "hover:text-ink")}>
                    {TYPE_ICON[t]}<span className="sr-only">{TYPE_LABEL[t]}</span>
                  </button>
                ))}
              </div>
            )}
            <button onClick={() => setTable((v) => !v)} aria-pressed={table} title={table ? "Show chart" : "Show as table"}
              className={cn("rounded-md border border-line p-1.5 text-ink-2 hover:text-ink", table && "bg-surface-2 text-ink")}>
              <Table2 className="size-3.5" /><span className="sr-only">Table view</span>
            </button>
          </>
        }
      />
      <div className="px-3 pt-3 pb-4">{table ? <ChartTable chart={chart} /> : <ChartView chart={shown} />}</div>
    </Card>
  );
}
