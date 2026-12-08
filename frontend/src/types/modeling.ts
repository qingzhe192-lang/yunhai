import type { DatasetTableSchema } from '.';

export interface TableRef {
  dataset_id: number;
  table_name: string;
}

export interface ModelingTable extends DatasetTableSchema, TableRef {
  dataset_name: string;
}

export interface TableSelection {
  tables: TableRef[];
  primary: number;
}

export type Strategy = 'auto' | 'first' | 'latest' | 'sum' | 'avg' | 'detail';

export interface JoinRule {
  left: number;
  right: number;
  left_key: string;
  right_key: string;
  kind: 'left' | 'inner';
  strategy: Strategy;
  order_by: string;
  aggregate_columns: string[];
}

export interface CleaningRules {
  trim: boolean;
  deduplicate: boolean;
  drop_empty_keys: boolean;
  fill_text: boolean;
  fill_numeric: boolean;
}

export interface OutputColumn {
  table: number;
  column: string;
  description?: string;
}

export interface DerivedColumn {
  name: string;
  kind: 'month' | 'formula';
  expression: string;
  description: string;
}

export interface ModelingConfig extends TableSelection {
  mode: 'dwd' | 'union';
  joins: JoinRule[];
  cleaning: CleaningRules;
  columns?: OutputColumn[];
  derived: DerivedColumn[];
  grain: string;
}

export interface JoinAudit extends JoinRule {
  left_rows: number;
  matched_rows: number;
  unmatched_rows: number;
  match_rate: number;
  left_join_rows: number;
  inner_join_rows: number;
  expansion: number;
  relationship: string;
  recommended_strategy: Strategy;
  trimmed_match_rate?: number;
  output_rows?: number;
  left_table?: string;
  right_table?: string;
}

export interface QualityAudit {
  table: number;
  before: number;
  after: number;
  duplicate_rows: number;
  empty_key_rows: number;
  whitespace_rows: number;
  missing_rows: number;
}

export interface ModelingLineage {
  mode: ModelingConfig['mode'];
  primary: number;
  sources: Array<TableRef & { dataset_name: string; output_table?: string }>;
  quality: QualityAudit[];
  joins: JoinAudit[];
  cleaning?: CleaningRules;
  row_count: number;
  table_name: string;
  grain: string;
}

export interface ModelingPreview {
  lineage: ModelingLineage;
  columns: string[];
  rows: Record<string, unknown>[];
}
