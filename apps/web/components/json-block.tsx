import * as React from 'react';
import { cn } from '@/lib/utils';

export function JsonBlock({
  value,
  className,
  maxHeight = 'max-h-80',
}: {
  value: unknown;
  className?: string;
  maxHeight?: string;
}) {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  return (
    <pre
      className={cn(
        'scrollbar-thin overflow-auto rounded-lg border border-line bg-[#101a19] p-3.5 font-mono text-[12px] leading-relaxed text-[#d7e5e2]',
        maxHeight,
        className,
      )}
    >
      <code>{text}</code>
    </pre>
  );
}

export function KeyValueGrid({
  items,
  columns = 2,
  className,
}: {
  items: { label: React.ReactNode; value: React.ReactNode; mono?: boolean }[];
  columns?: 1 | 2 | 3;
  className?: string;
}) {
  const cols =
    columns === 1
      ? 'grid-cols-1'
      : columns === 3
        ? 'grid-cols-1 sm:grid-cols-3'
        : 'grid-cols-1 sm:grid-cols-2';
  return (
    <dl className={cn('grid gap-x-6 gap-y-3.5', cols, className)}>
      {items.map((item, index) => (
        <div key={index} className="min-w-0 space-y-1">
          <dt className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">
            {item.label}
          </dt>
          <dd className={cn('break-words text-sm text-ink', item.mono && 'font-mono text-[13px]')}>
            {item.value ?? '—'}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function FlatEvidence({
  data,
  className,
}: {
  data: Record<string, unknown>;
  className?: string;
}) {
  const entries = Object.entries(data ?? {});
  if (entries.length === 0) {
    return <p className="text-[13px] text-muted">No additional evidence recorded.</p>;
  }
  return (
    <div className={cn('overflow-hidden rounded-lg border border-line', className)}>
      <table className="w-full text-left text-[13px]">
        <tbody>
          {entries.map(([key, value]) => (
            <tr key={key} className="border-b border-line last:border-b-0">
              <th
                scope="row"
                className="w-1/3 bg-surface/70 px-3 py-2 align-top font-mono text-xs font-medium text-muted"
              >
                {key}
              </th>
              <td className="break-words px-3 py-2 font-mono text-[12px] text-ink">
                {value === null || value === undefined
                  ? '—'
                  : typeof value === 'object'
                    ? JSON.stringify(value)
                    : String(value)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
