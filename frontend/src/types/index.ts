import type { ModelingLineage } from './modeling';

export interface User {
  id: number;
  username: string;
  email: string;
  full_name: string;
  department: string;
  bio: string;
  has_llm_key: boolean;
  llm_base_url: string;
  llm_model: string;
  auto_clean_dwd: boolean;
  created_at: string;
}

export interface DatasetColumn {
  name: string;
  type: string;
  primary_key: boolean;
  description: string;
  sample_values: unknown[];
}

export interface DatasetTableSchema {
  table_name: string;
  description: string;
  row_count: number;
  columns: DatasetColumn[];
}

export interface DatasetSummary {
  id: number;
  name: string;
  slug: string;
  description: string;
  category: string;
  row_count: number;
  table_count: number;
  is_builtin: boolean;
  sample_questions: string[];
  created_at: string;
}

export interface DatasetDetail extends DatasetSummary {
  schema_info: DatasetTableSchema[];
  lineage?: ModelingLineage | null;
}

export interface IntentInfo {
  intent_type: string;
  intent_label: string;
  confidence: number;
  rewritten_goal: string;
  metrics: string[];
  dimensions: string[];
  time_range: string;
  filters: string[];
  is_write_request?: boolean;
  is_feasible?: boolean;
  missing_fields?: string[];
  refusal_reason?: string;
  engine?: string;
}

export interface PlanStepOverview {
  step_id: number;
  title: string;
  goal: string;
  tables: string[];
}

export interface SqlValidationCheck {
  rule: string;
  passed: boolean;
  detail: string;
}

export interface SqlValidationReport {
  passed: boolean;
  risk_level: string;
  original_sql: string;
  safe_sql: string;
  blocked_reason: string;
  auto_limited: boolean;
  checks: SqlValidationCheck[];
  warnings: string[];
}

export interface SqlAttempt {
  attempt: number;
  sql: string;
  safe_sql: string;
  validation_passed: boolean;
  execution_success: boolean;
  error: string;
  exec_ms: number;
  row_count?: number;
  repair_applied: boolean;
  repair_reason: string;
}

export interface ChartConfig {
  recommended_type: string;
  title: string;
  reason: string;
  alternatives: string[];
  x_field: string | null;
  y_fields: string[];
  dual_axis?: boolean;
  y_axis_names?: string[];
  kpis?: Array<{ label: string; value: unknown }>;
  categories: string[];
  series: Array<{
    name: string;
    data: unknown[];
    yAxisIndex?: number;
    seriesType?: 'bar' | 'line';
  }>;
}

export interface ResultSummary {
  row_count: number;
  col_count: number;
  compressed_text: string;
  original_chars: number;
  compressed_chars: number;
  compression_ratio: number;
  numeric_highlights: Array<{
    column: string;
    sum: number;
    avg: number;
    max: number;
    max_label: string;
    min: number;
    min_label: string;
  }>;
  sample_rows: Record<string, unknown>[];
}

export interface ExecutedStep {
  step_id: number;
  title: string;
  goal: string;
  tables: string[];
  initial_sql: string;
  final_sql: string;
  validation: SqlValidationReport;
  attempts: SqlAttempt[];
  auto_repaired: boolean;
  execution_success: boolean;
  error: string;
  columns: string[];
  rows: Record<string, unknown>[];
  result_summary: ResultSummary;
  chart: ChartConfig;
}

export interface OverallInsight {
  headline: string;
  key_findings: string[];
  recommendations: string[];
  confidence_note?: string;
}

export interface TraceItem {
  seq: number;
  stage: string;
  title: string;
  status: string;
  duration_ms: number;
  detail: string;
  timestamp: string;
  payload?: Record<string, unknown>;
}

export interface AnalysisTurn {
  id: number;
  session_id: number;
  turn_index: number;
  user_query: string;
  intent: IntentInfo;
  plan: PlanStepOverview[];
  steps: ExecutedStep[];
  overall_insight: OverallInsight;
  followups: string[];
  trace: TraceItem[];
  status: string;
  duration_ms: number;
  created_at: string;
}

export interface SessionSummary {
  id: number;
  dataset_id: number;
  dataset_name: string;
  title: string;
  summary: string;
  is_archived: boolean;
  turn_count: number;
  created_at: string;
  updated_at: string;
}

export interface SessionDetail extends SessionSummary {
  turns: AnalysisTurn[];
}

export interface ReportSummary {
  id: number;
  session_id: number | null;
  dataset_id: number;
  dataset_name: string;
  title: string;
  summary: string;
  turn_count: number;
  chart_count: number;
  created_at: string;
}

export interface ReportDetail extends ReportSummary {
  content_markdown: string;
  charts: Array<{
    turn_index: number;
    step_id: number;
    title: string;
    chart: ChartConfig;
  }>;
  metadata: Record<string, unknown>;
}
