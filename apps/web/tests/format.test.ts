import { describe, expect, it } from 'vitest';
import {
  formatBytes,
  formatDateTime,
  formatDurationFromMs,
  formatMetric,
  formatRunDuration,
  humanize,
  shortId,
  timeAgo,
} from '@/lib/format';
import { specToYaml, starterContractYaml } from '@/lib/yaml';

describe('format helpers', () => {
  it('formats UTC timestamps deterministically', () => {
    expect(formatDateTime('2026-12-20T15:04:05Z')).toBe('2026-12-20 15:04 UTC');
    expect(formatDateTime(null)).toBe('—');
    expect(formatDateTime('not-a-date')).toBe('not-a-date');
  });

  it('formats metrics and humanizes enum values', () => {
    expect(formatMetric(1234.5678)).toBe('1,234.57');
    expect(formatMetric(12)).toBe('12');
    expect(formatMetric(true)).toBe('true');
    expect(formatMetric(null)).toBe('—');
    expect(humanize('DATA_ENGINEER')).toBe('Data Engineer');
    expect(humanize('TIMED_OUT')).toBe('Timed Out');
    expect(shortId('1234567890abcdef', 6)).toBe('123456');
  });

  it('formats durations and bytes', () => {
    expect(formatDurationFromMs(250)).toBe('250 ms');
    expect(formatDurationFromMs(1500)).toBe('1.50 s');
    expect(formatDurationFromMs(62_000)).toBe('1m 2s');
    expect(formatDurationFromMs(null)).toBe('—');
    expect(formatRunDuration('2026-12-20T10:00:00Z', '2026-12-20T10:00:02Z')).toBe('2.00 s');
    expect(formatRunDuration(null, null)).toBe('—');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.00 KB');
  });

  it('computes relative time', () => {
    const now = Date.parse('2026-12-20T12:00:00Z');
    expect(timeAgo('2026-12-20T11:59:40Z', now)).toBe('just now');
    expect(timeAgo('2026-12-20T11:30:00Z', now)).toBe('30m ago');
    expect(timeAgo('2026-12-20T09:00:00Z', now)).toBe('3h ago');
    expect(timeAgo('2026-12-18T12:00:00Z', now)).toBe('2d ago');
    expect(timeAgo(null, now)).toBe('never');
  });
});

describe('contract YAML helpers', () => {
  it('converts stored JSON specs into clean authoring YAML', () => {
    const yaml = specToYaml({
      version: 1,
      asset: { source: 'files', name: 'orders.csv' },
      schedule: { mode: 'orchestrator', timezone: 'UTC', cron: null },
      checks: [
        {
          id: 'id-not-null',
          type: 'not_null',
          column: 'order_id',
          severity: 'CRITICAL',
          enabled: true,
          timeout_seconds: 30,
          allow_null: false,
          allow_future: true,
          min_inclusive: true,
          max_inclusive: true,
        },
      ],
    });
    expect(yaml).toContain('severity: critical');
    expect(yaml).not.toContain('allow_null');
    expect(yaml).not.toContain('enabled');
    expect(yaml).not.toContain('cron');
    expect(yaml).toContain('column: order_id');
  });

  it('builds a starter contract for an asset without inventing value rules', () => {
    const yaml = starterContractYaml({
      sourceName: 'files',
      assetName: 'orders.csv',
      owner: 'data-platform',
      tags: ['finance'],
      columns: [
        { name: 'order_id', type_category: 'integer' },
        { name: 'status', type_category: 'string' },
      ],
    });
    expect(yaml).toContain('source: files');
    expect(yaml).toContain('name: orders.csv');
    expect(yaml).toContain('type: row_count');
    expect(yaml).toContain('type: not_null');
    expect(yaml).toContain('column: order_id');
    expect(yaml).not.toContain('type: unique');
    expect(yaml).not.toContain('accepted_values');
  });
});
