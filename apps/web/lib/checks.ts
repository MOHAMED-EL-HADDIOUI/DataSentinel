export const RULE_DOCS: Record<string, { label: string; description: string }> = {
  not_null: { label: 'Not null', description: 'Fails when the column contains any NULL value.' },
  null_percentage: {
    label: 'Null percentage',
    description: 'Fails when the NULL share of the column exceeds max_percentage.',
  },
  unique: {
    label: 'Unique',
    description: 'Fails when any duplicate group exists across the listed columns.',
  },
  duplicate_rows: {
    label: 'Duplicate rows',
    description: 'Limits duplicate rows across the listed columns by count and/or percentage.',
  },
  min_value: {
    label: 'Minimum value',
    description: 'Fails when the column minimum is below the configured bound.',
  },
  max_value: {
    label: 'Maximum value',
    description: 'Fails when the column maximum exceeds the configured bound.',
  },
  range: {
    label: 'Range',
    description: 'Checks both lower and upper bounds with optional inclusivity.',
  },
  accepted_values: {
    label: 'Accepted values',
    description:
      'Fails when values fall outside the allowed set (NULL is invalid unless allow_null).',
  },
  regex: {
    label: 'Regex match',
    description: 'Validates values against a regular expression at the source.',
  },
  string_length: { label: 'String length', description: 'Bounds string length in characters.' },
  row_count: { label: 'Row count', description: 'Checks minimum and/or maximum row counts.' },
  freshness: {
    label: 'Freshness',
    description: 'Fails when the latest timestamp is older than max_delay.',
  },
  column_exists: {
    label: 'Column exists',
    description: 'Schema check that a required column is present.',
  },
  column_type: {
    label: 'Column type',
    description: 'Schema check that a column matches expected type categories.',
  },
  column_set: {
    label: 'Column set',
    description: 'Allowlist or denylist of columns in the asset schema.',
  },
  column_nullability: {
    label: 'Column nullability',
    description: 'Schema check that a column accepts (or rejects) NULL values.',
  },
  row_count_anomaly: {
    label: 'Row count anomaly',
    description: 'Compares row count against a rolling median/MAD baseline with warm-up.',
  },
  null_rate_anomaly: {
    label: 'Null rate anomaly',
    description: 'Compares a column NULL percentage against a statistical baseline.',
  },
  sql_predicate: {
    label: 'SQL predicate',
    description: 'All rows must satisfy a restricted boolean SQL expression.',
  },
};

export function ruleLabel(ruleType: string): string {
  return RULE_DOCS[ruleType]?.label ?? ruleType;
}

export function ruleDescription(ruleType: string): string {
  return RULE_DOCS[ruleType]?.description ?? 'Custom rule.';
}

export function checkParamsSummary(config: Record<string, unknown>): string[] {
  const ignore = new Set([
    'id',
    'type',
    'name',
    'description',
    'severity',
    'enabled',
    'owner',
    'remediation',
    'timeout_seconds',
  ]);
  const parts: string[] = [];
  for (const [key, value] of Object.entries(config)) {
    if (ignore.has(key) || value === null || value === undefined) continue;
    if (key === 'baseline' && typeof value === 'object') {
      const b = value as Record<string, unknown>;
      parts.push(
        `baseline: ${String(b.strategy ?? 'rolling_median_mad')} · lookback ${String(b.lookback_runs ?? 28)} · min history ${String(b.min_history ?? 12)} · sensitivity ${String(b.sensitivity ?? 3.5)}${b.seasonality && b.seasonality !== 'none' ? ` · ${String(b.seasonality)}` : ''}`,
      );
      continue;
    }
    if (Array.isArray(value)) {
      parts.push(`${key}: ${value.map((v) => String(v)).join(', ')}`);
    } else if (typeof value === 'object') {
      parts.push(`${key}: ${JSON.stringify(value)}`);
    } else {
      parts.push(`${key}: ${String(value)}`);
    }
  }
  return parts;
}
