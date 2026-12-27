'use client';

import * as React from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { BarChart3, Fingerprint } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { SectionLabel } from '@/components/ui/card';
import { formatBytes, formatDurationFromMs, formatMetric, formatNumber } from '@/lib/format';
import type { ColumnProfile, TableProfile } from '@/lib/api/types';
import { cn } from '@/lib/utils';

function formatRange(lower: number, upper: number) {
  const fmt = (n: number) =>
    Math.abs(n) >= 1000
      ? Number(n.toFixed(0)).toLocaleString('en-US')
      : Number(n.toFixed(2)).toString();
  return `${fmt(lower)}–${fmt(upper)}`;
}

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-line bg-paper px-3 py-2">
      <div className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">
        {label}
      </div>
      <div className="mt-0.5 break-words font-mono text-[13px] text-ink">{value}</div>
    </div>
  );
}

export function ProfileExplorer({
  table,
  isExact,
  strategy,
  samplePercent,
  durationMs,
  connector,
  notes,
  sizeBytes,
}: {
  table: TableProfile;
  isExact: boolean;
  strategy: string;
  samplePercent?: number | null;
  durationMs: number;
  connector: string;
  notes: string[];
  sizeBytes?: number | null;
}) {
  void sizeBytes;
  const firstNumeric = React.useMemo(
    () =>
      table.columns.find(
        (c) =>
          ['integer', 'float', 'decimal'].includes(c.type_category) &&
          (c.histogram?.length ?? 0) > 0,
      ),
    [table.columns],
  );
  const [selectedName, setSelectedName] = React.useState<string>(
    firstNumeric?.name ?? table.columns[0]?.name ?? '',
  );
  const selected = table.columns.find((c) => c.name === selectedName) ?? table.columns[0];
  const isNumeric = selected
    ? ['integer', 'float', 'decimal'].includes(selected.type_category)
    : false;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={isExact ? 'ok' : 'warn'} className="font-mono">
          {isExact ? 'EXACT RESULTS' : `APPROXIMATE · SAMPLE ${samplePercent ?? '?'}%`}
        </Badge>
        <Badge variant="outline" className="font-mono">
          {strategy}
        </Badge>
        <span className="text-[12px] text-muted">
          {formatNumber(table.row_count)} rows · {table.column_count} columns ·{' '}
          {formatDurationFromMs(durationMs)} · <span className="font-mono">{connector}</span>
          {table.size_bytes ? ` · ${formatBytes(table.size_bytes)} at source` : ''}
        </span>
      </div>
      {notes.length > 0 ? (
        <div className="rounded-lg border border-[#f0d9b5] bg-warn-soft px-3.5 py-2.5 text-[12.5px] leading-relaxed text-warn">
          {notes.map((note, i) => (
            <p key={i}>{note}</p>
          ))}
        </div>
      ) : null}

      <div className="grid gap-5 xl:grid-cols-[1.35fr_1fr]">
        <div className="overflow-hidden rounded-xl border border-line bg-paper">
          <div className="scrollbar-thin overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-[12.5px]">
              <thead className="bg-surface/90 text-[10.5px] font-semibold uppercase tracking-[0.1em] text-muted">
                <tr>
                  <th className="px-3.5 py-2.5">Column</th>
                  <th className="px-3 py-2.5">Type</th>
                  <th className="px-3 py-2.5 text-right">Nulls</th>
                  <th className="px-3 py-2.5 text-right">Distinct</th>
                  <th className="px-3 py-2.5">Min</th>
                  <th className="px-3 py-2.5">Max</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {table.columns.map((col) => {
                  const active = col.name === selected?.name;
                  return (
                    <tr
                      key={col.name}
                      onClick={() => setSelectedName(col.name)}
                      className={cn(
                        'cursor-pointer transition-colors hover:bg-canvas/60',
                        active && 'bg-brand-soft/50 hover:bg-brand-soft/60',
                      )}
                    >
                      <td className="px-3.5 py-2.5">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[12.5px] font-medium text-ink">
                            {col.name}
                          </span>
                          {active ? (
                            <Badge variant="brand" size="sm" className="px-1.5 py-0 text-[10px]">
                              Inspecting
                            </Badge>
                          ) : null}
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-mono text-[11.5px] text-ink-soft">{col.data_type}</div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-[12px]">
                        <span
                          className={cn(
                            (col.null_percentage ?? 0) > 0 ? 'text-warn' : 'text-muted',
                          )}
                        >
                          {col.null_percentage === null || col.null_percentage === undefined
                            ? '—'
                            : `${Number(col.null_percentage.toFixed(2))}%`}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-[12px] text-ink-soft">
                        {col.distinct_count ?? '—'}
                        {col.distinct_is_approximate ? '≈' : ''}
                      </td>
                      <td
                        className="max-w-[130px] truncate px-3 py-2.5 font-mono text-[12px] text-ink-soft"
                        title={formatMetric(col.min_value)}
                      >
                        {formatMetric(col.min_value)}
                      </td>
                      <td
                        className="max-w-[130px] truncate px-3 py-2.5 font-mono text-[12px] text-ink-soft"
                        title={formatMetric(col.max_value)}
                      >
                        {formatMetric(col.max_value)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div className="rounded-xl border border-line bg-paper p-4">
          {selected ? (
            <ColumnInspector column={selected} isNumeric={isNumeric} />
          ) : (
            <p className="text-sm text-muted">No columns were profiled.</p>
          )}
        </div>
      </div>
    </div>
  );
}

function ColumnInspector({ column, isNumeric }: { column: ColumnProfile; isNumeric: boolean }) {
  const histogram = column.histogram ?? [];
  const chartData = histogram.map((b) => ({
    label: formatRange(b.lower, b.upper),
    count: b.count,
  }));
  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate font-mono text-[14px] font-semibold text-ink">{column.name}</div>
          <div className="mt-0.5 text-[12px] text-muted">
            {column.data_type} · {column.type_category} ·{' '}
            {column.is_nullable ? 'nullable' : 'not null'}
          </div>
        </div>
        <Badge variant="outline" size="sm">
          {column.type_category}
        </Badge>
      </div>

      {isNumeric && chartData.length > 0 ? (
        <div>
          <SectionLabel className="mb-2 flex items-center gap-1.5">
            <BarChart3 className="size-3.5" /> Distribution (10 equal-width buckets)
          </SectionLabel>
          <div className="h-[180px] w-full" role="img" aria-label={`Histogram of ${column.name}`}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartData} margin={{ top: 4, right: 6, left: -10, bottom: 0 }}>
                <CartesianGrid stroke="#e3dfd5" vertical={false} strokeDasharray="3 3" />
                <XAxis
                  dataKey="label"
                  tick={{ fill: '#667085', fontSize: 9, fontFamily: 'var(--font-geist-mono)' }}
                  tickLine={false}
                  axisLine={{ stroke: '#cfc9bb' }}
                  interval="preserveStartEnd"
                  minTickGap={30}
                />
                <YAxis
                  allowDecimals={false}
                  tick={{ fill: '#667085', fontSize: 10, fontFamily: 'var(--font-geist-mono)' }}
                  tickLine={false}
                  axisLine={false}
                  width={40}
                />
                <Tooltip
                  cursor={{ fill: 'rgba(15,118,110,0.08)' }}
                  contentStyle={{
                    borderRadius: 10,
                    border: '1px solid #e3dfd5',
                    fontSize: 12,
                    fontFamily: 'var(--font-geist-mono)',
                  }}
                />
                <Bar
                  dataKey="count"
                  name="Rows"
                  fill="#0f766e"
                  radius={[3, 3, 0, 0]}
                  maxBarSize={22}
                  isAnimationActive={false}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      ) : null}

      <div className="grid grid-cols-2 gap-2">
        <Stat
          label="Nulls"
          value={`${column.null_count ?? '—'} (${column.null_percentage ?? '—'}%)`}
        />
        <Stat
          label="Distinct"
          value={`${column.distinct_count ?? '—'}${column.distinct_is_approximate ? ' (approx)' : ''}`}
        />
        {isNumeric ? (
          <>
            <Stat label="Min" value={formatMetric(column.min_value)} />
            <Stat label="Max" value={formatMetric(column.max_value)} />
            <Stat
              label="Mean"
              value={
                column.mean === null || column.mean === undefined
                  ? '—'
                  : formatMetric(column.mean, 4)
              }
            />
            <Stat
              label="Std dev"
              value={
                column.stddev === null || column.stddev === undefined
                  ? '—'
                  : formatMetric(column.stddev, 4)
              }
            />
          </>
        ) : (
          <>
            <Stat label="Min value" value={formatMetric(column.min_value)} />
            <Stat label="Max value" value={formatMetric(column.max_value)} />
            <Stat label="Min length" value={column.min_length ?? '—'} />
            <Stat label="Max length" value={column.max_length ?? '—'} />
            <Stat label="Avg length" value={column.avg_length ?? '—'} />
          </>
        )}
      </div>

      {isNumeric && Object.keys(column.quantiles ?? {}).length > 0 ? (
        <div>
          <SectionLabel className="mb-1.5">Quantiles</SectionLabel>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(column.quantiles ?? {}).map(([key, value]) => (
              <span
                key={key}
                className="rounded-md border border-line bg-surface px-2 py-1 font-mono text-[11.5px] text-ink-soft"
              >
                {key} <span className="text-ink">{formatMetric(value, 3)}</span>
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {column.top_values && column.top_values.length > 0 ? (
        <div>
          <SectionLabel className="mb-1.5">Top values (opt-in)</SectionLabel>
          <div className="overflow-hidden rounded-lg border border-line">
            <table className="w-full text-left text-[12px]">
              <tbody className="divide-y divide-line">
                {column.top_values.map((item, i) => (
                  <tr key={i}>
                    <td className="max-w-[200px] truncate px-2.5 py-1.5 font-mono text-ink">
                      {formatMetric(item.value)}
                    </td>
                    <td className="px-2.5 py-1.5 text-right font-mono text-muted">
                      {formatNumber(item.count)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {!isNumeric &&
      (column.data_type.toLowerCase().includes('timestamp') ||
        column.data_type.toLowerCase().includes('date')) ? (
        <p className="flex items-start gap-1.5 text-[12px] leading-relaxed text-muted">
          <Fingerprint className="mt-0.5 size-3.5 shrink-0" />
          Freshness checks can use this column with the <span className="font-mono">
            freshness
          </span>{' '}
          rule.
        </p>
      ) : null}
    </div>
  );
}
