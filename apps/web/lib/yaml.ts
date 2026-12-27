import { stringify } from 'yaml';
import type { ContractSpecJson } from './api/types';

const DEFAULT_FIELDS: Record<string, unknown> = {
  enabled: true,
  timeout_seconds: 30,
  allow_null: false,
  allow_future: true,
  min_inclusive: true,
  max_inclusive: true,
};

/**
 * Convert the stored (canonical JSON) contract spec into clean authoring YAML.
 */
export function specToYaml(
  spec: ContractSpecJson | Record<string, unknown> | null | undefined,
): string {
  if (!spec) return '';
  const raw = JSON.parse(JSON.stringify(spec)) as Record<string, unknown>;
  const checks = Array.isArray(raw.checks) ? (raw.checks as Record<string, unknown>[]) : [];
  raw.checks = checks.map((check) => {
    const next: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(check)) {
      if (value === null || value === undefined) continue;
      if (key in DEFAULT_FIELDS && value === DEFAULT_FIELDS[key]) continue;
      if (key === 'severity' && typeof value === 'string') {
        next[key] = value.toLowerCase();
        continue;
      }
      if (key === 'baseline' && value && typeof value === 'object') {
        const baseline: Record<string, unknown> = {};
        for (const [bk, bv] of Object.entries(value as Record<string, unknown>)) {
          if (bv !== null && bv !== undefined) baseline[bk] = bv;
        }
        next[key] = baseline;
        continue;
      }
      next[key] = value;
    }
    return next;
  });
  if (raw.schedule && typeof raw.schedule === 'object') {
    const schedule = raw.schedule as Record<string, unknown>;
    if (!schedule.cron) delete schedule.cron;
  }
  return stringify(raw, { indent: 2, lineWidth: 100 });
}

export function starterContractYaml(input: {
  sourceName: string;
  assetName: string;
  owner?: string | null;
  tags?: string[];
  columns?: { name: string; type_category?: string }[];
}): string {
  const firstColumn = input.columns?.[0]?.name;
  const firstString =
    input.columns?.find((c) => c.type_category === 'string')?.name ??
    input.columns?.[1]?.name ??
    firstColumn;
  const checks: Record<string, unknown>[] = [
    { id: 'row-count-present', type: 'row_count', min_rows: 1, severity: 'error' },
  ];
  const not_nullType = 'not_null';
  if (firstColumn) {
    const slug =
      firstColumn
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, 40) || 'column';
    checks.push({
      id: `required-${slug}`,
      type: 'not_null',
      column: firstColumn,
      severity: 'error',
    });
  }
  if (firstString && firstString !== firstColumn) {
    const slug =
      firstString
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, 40) || 'value';
    checks.push({
      id: `required-${slug}`,
      type: not_nullType,
      column: firstString,
      severity: 'warning',
    });
  }
  const spec: ContractSpecJson = {
    version: 1,
    asset: {
      source: input.sourceName,
      name: input.assetName,
      ...(input.owner ? { owner: input.owner } : {}),
      ...(input.tags && input.tags.length > 0 ? { tags: input.tags } : {}),
    },
    schedule: { mode: 'orchestrator', timezone: 'UTC' },
    checks,
  };
  return stringify(spec, { indent: 2, lineWidth: 100 });
}
