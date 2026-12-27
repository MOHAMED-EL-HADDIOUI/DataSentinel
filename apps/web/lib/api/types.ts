import type { components } from './schema';

type Schemas = components['schemas'];

export type AssetOut = Schemas['AssetOut'];
export type AssetProfileOut = Schemas['AssetProfileOut'];
export type BaselineOut = Schemas['BaselineOut'];
export type SchemaSnapshotOut = Schemas['SchemaSnapshotOut'];
export type SourceOut = Schemas['DataSourceOut'];
export type ConnectionTestOut = Schemas['ConnectionTestOut'];
export type ContractOut = Schemas['ContractOut'];
export type ContractVersionOut = Schemas['ContractVersionOut'];
export type CheckOut = Schemas['CheckOut'];
export type RunOut = Schemas['RunOut'];
export type RunAcceptedOut = Schemas['RunAcceptedOut'];
export type CheckResultOut = Schemas['CheckResultOut'];
export type IncidentOut = Schemas['IncidentOut'];
export type IncidentEventOut = Schemas['IncidentEventOut'];
export type IncidentDetailOut = Schemas['IncidentDetailOut'];
export type ChannelOut = Schemas['ChannelOut'];
export type DeliveryOut = Schemas['DeliveryOut'];
export type MemberOut = Schemas['MemberOut'];
export type ApiKeyOut = Schemas['ApiKeyOut'];
export type ApiKeyCreated = Schemas['ApiKeyCreated'];
export type AuditEventOut = Schemas['AuditEventOut'];
export type MeResponse = Schemas['MeResponse'];
export type InvitationOut = Schemas['InvitationOut'];
export type InvitationCreated = Schemas['InvitationCreated'];
export type RetentionOut = Schemas['RetentionOut'];
export type WorkspaceOut = Schemas['WorkspaceOut'];
export type ValidationReportOut = Schemas['ValidationReportOut'];
export type ValidationIssueOut = Schemas['ValidationIssueOut'];
export type ValidationReport = {
  valid: boolean;
  errors: ValidationIssueOut[];
  spec?: Record<string, unknown> | null;
};
export type OverviewResponse = {
  generated_at: string;
  assets: { total: number; healthy: number; warning: number; critical: number; unknown: number };
  incidents: {
    open_by_severity: Record<string, number>;
    acknowledged_by_severity: Record<string, number>;
    open_total: number;
    acknowledged_total: number;
    resolved_7d: number;
  };
  check_timeline: {
    date: string;
    passed: number;
    failed: number;
    errors: number;
    skipped: number;
  }[];
  stale_assets: {
    id: string;
    qualified_name: string;
    namespace: string | null;
    health_status: string;
    last_successful_check_at: string | null;
    last_discovered_at: string | null;
  }[];
  recent_runs: RunOut[];
  sources_count: number;
  contracts_count: number;
};
export type LineageNodeView = {
  id: string;
  namespace: string;
  name: string;
  node_type: string;
  asset_id: string | null;
  direction?: 'target' | 'upstream' | 'downstream' | 'both';
  depth?: number;
};
export type LineageEdgeView = {
  id: string;
  source: string;
  target: string;
  last_run_id: string | null;
  observed_at: string;
};
export type LineageGraphResponse = {
  target_node_id: string | null;
  nodes: LineageNodeView[];
  edges: LineageEdgeView[];
  truncated?: boolean;
  table?: {
    id: string;
    namespace: string;
    name: string;
    node_type: string;
    direction: string;
    depth: number;
    asset_id: string | null;
  }[];
};
export type ColumnProfile = {
  name: string;
  data_type: string;
  type_category: string;
  is_nullable: boolean;
  null_count?: number | null;
  null_percentage?: number | null;
  distinct_count?: number | null;
  distinct_is_approximate?: boolean;
  min_value?: unknown;
  max_value?: unknown;
  mean?: number | null;
  stddev?: number | null;
  quantiles?: Record<string, number>;
  min_length?: number | null;
  max_length?: number | null;
  avg_length?: number | null;
  top_values?: { value: unknown; count: number }[] | null;
  histogram?: { lower: number; upper: number; count: number }[] | null;
};
export type TableProfile = {
  row_count: number;
  column_count: number;
  schema_fingerprint: string;
  size_bytes?: number | null;
  freshness_column?: string | null;
  freshness_max_value?: string | null;
  strategy: 'FULL' | 'SAMPLE';
  is_exact: boolean;
  sample_percent?: number | null;
  columns: ColumnProfile[];
  collected_at: string;
  duration_ms: number;
  connector: string;
  notes: string[];
};
export type SchemaColumn = {
  name: string;
  data_type: string;
  type_category: string;
  is_nullable: boolean;
  ordinal_position: number;
};
export type SchemaSnapshotJson = { columns: SchemaColumn[]; fingerprint: string };
export type ContractSpecJson = {
  version: number;
  asset: {
    source: string;
    name: string;
    owner?: string | null;
    tags?: string[];
    description?: string | null;
  };
  schedule?: { mode?: string; cron?: string | null; timezone?: string };
  checks: Record<string, unknown>[];
};
export type ProfileLatestResponse = { latest: AssetProfileOut | null };
export type ApiErrorEnvelope = {
  error: {
    code: string;
    message: string;
    request_id?: string | null;
    field_errors?: {
      path: string;
      message: string;
      line?: number | null;
      column?: number | null;
    }[];
  };
};
