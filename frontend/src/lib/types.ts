export type User = { id: number; name: string; email: string; is_active: boolean; llm_consent: boolean; created_at: string };

export type ProcessingStatus = "UPLOADED" | "AWAITING_SHEET_SELECTION" | "PROCESSING" | "READY" | "FAILED";

export type Dataset = {
  id: number;
  dataset_name: string;
  original_filename: string;
  file_type: "csv" | "xls" | "xlsx";
  file_size: number;
  sheet_names: string[] | null;
  selected_sheet: string | null;
  encoding: string | null;
  delimiter: string | null;
  row_count: number | null;
  column_count: number | null;
  processing_status: ProcessingStatus;
  error_message: string | null;
  has_cleaned_version: boolean;
  data_version: number;
  created_at: string;
  updated_at: string;
};

export type DetectedType = "numeric" | "categorical" | "datetime" | "boolean" | "identifier" | "text";

export type ColumnProfile = {
  name: string;
  label: string;
  dtype: string;
  detected_type: DetectedType;
  missing_count: number;
  missing_pct: number;
  unique_count: number;
  unique_pct: number;
  semantic_hints: string[];
  sample_values: unknown[];
  warnings: string[];
  numeric?: Record<string, number | null | boolean>;
  categorical?: { category_count: number; top_values: { value: string; count: number; pct: number }[]; other_count: number };
  datetime?: { min: string; max: string; span_days: number; unique_dates: number; native_granularity: string | null; recommended_granularity: string };
  boolean?: { true_count: number; false_count: number; true_pct: number | null };
  inconsistent_categories?: string[];
  numeric_like_text?: boolean;
};

export type Profile = {
  dataset_id: number;
  data_version: number;
  is_cleaned: boolean;
  row_count: number;
  column_count: number;
  missing_total: number;
  missing_pct: number;
  duplicate_rows: number;
  duplicate_pct: number;
  quality_score: number;
  columns_by_type: Record<string, string[]>;
  columns: ColumnProfile[];
  warnings: string[];
};

export type ValueFormat = "currency" | "percent" | "ratio" | "integer" | "number";

export type Kpi = {
  id: string;
  name: string;
  description: string;
  formula: string;
  required_columns: string[];
  value: number | null;
  format: ValueFormat;
  confidence: number;
  status: "calculated" | "suggested" | "unavailable";
  category: string;
  reason: string | null;
  assumptions: string[];
  comparison: null | {
    granularity: string;
    current_period: string;
    previous_period: string;
    current_value: number | null;
    previous_value: number | null;
    change_pct: number | null;
    partial_latest_period: boolean;
    note: string | null;
  };
};

export type ChartType = "line" | "multi_line" | "bar" | "donut" | "pie" | "scatter" | "grouped_bar" | "stacked_bar" | "histogram";

export type ChartConfig = {
  id?: string;
  type: ChartType;
  title: string | null;
  description?: string;
  reason?: string;
  score?: number;
  x: { field: string; label: string; column?: string; type?: string; format?: ValueFormat };
  y: { field: string; label: string; column?: string | null; aggregation?: string; format?: ValueFormat; style?: string }[];
  series: { key: string; label: string }[];
  data: Record<string, string | number | null>[];
  meta?: Record<string, unknown>;
};

export type Anomaly = {
  id: string;
  type: "outlier" | "missing_values" | "time_series_change";
  label: string;
  column: string;
  record_reference: Record<string, unknown> | null;
  observed_value: number | null;
  expected_range: [number, number] | null;
  method: string;
  severity: "high" | "medium" | "low";
  explanation: string;
};

export type Analytics = {
  engine_version: string;
  generated_at: string;
  data_version: number;
  filters: Filter[];
  row_count: number;
  total_row_count: number;
  empty: boolean;
  message?: string;
  dataset_overview?: { row_count: number; column_count: number; missing_pct: number; duplicate_rows: number; quality_score: number; warnings: string[] };
  kpis: Kpi[];
  charts: ChartConfig[];
  statistics: Record<string, unknown>;
  anomalies: { items: Anomaly[]; total_detected: number; by_severity?: Record<string, number>; disclaimer?: string };
};

export type Filter = { column: string; op: string; value: unknown };

export type FilterOption =
  | { column: string; label: string; kind: "category"; values: string[] }
  | { column: string; label: string; kind: "date"; min: string; max: string }
  | { column: string; label: string; kind: "number"; min: number; max: number };

export type InsightItem = { id?: number; type: string; text: string; evidence: string[] };
export type Insights = {
  generation_id: string | null;
  source: string | null;
  fallback_reason?: string | null;
  validation?: { statements_rejected: number } | null;
  generated_at: string | null;
  items: InsightItem[];
};

export type ChatResponse = {
  session_id: string;
  answer: string;
  plan: { operation: string; params: Record<string, unknown>; filters: Filter[] };
  planner: string;
  planner_note: string | null;
  result: { columns: string[]; rows: Record<string, unknown>[]; value_label?: string };
  chart: ChartConfig | null;
  suggestions: string[];
};

export type Report = { id: number; dataset_id: number; report_type: string; file_name: string; file_size: number; generated_at: string };

export type DashboardConfig = {
  version: number;
  kpis: string[];
  charts: string[];
  filters: Filter[];
  layout: unknown[];
  chart_overrides: Record<string, { type?: ChartType; title?: string }>;
  show_insights: boolean;
  show_anomalies: boolean;
};

export type DashboardSummary = {
  id: number;
  dataset_id: number;
  dataset_name: string;
  dashboard_name: string;
  dashboard_config: DashboardConfig;
  created_at: string;
  updated_at: string;
};
