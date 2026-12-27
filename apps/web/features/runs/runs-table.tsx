'use client';

import * as React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Activity, ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { StatusBadge } from '@/components/status-badge';
import { Button } from '@/components/ui/button';
import { Select } from '@/components/ui/input';
import { Switch } from '@/components/ui/tabs';
import { TBody, TD, TH, THead, Table, TableSkeleton, TableWrap } from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { AssetOut } from '@/lib/api/types';
import { formatDateTime, formatRunDuration, humanize, shortId } from '@/lib/format';
import { cn } from '@/lib/utils';

const KINDS = ['DISCOVERY', 'PROFILE', 'VALIDATION'];
const STATUSES = ['QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT'];

export function RunsTable() {
  const [kind, setKind] = React.useState('');
  const [status, setStatus] = React.useState('');
  const [assetId, setAssetId] = React.useState('');
  const [cursor, setCursor] = React.useState<string | null>(null);
  const [stack, setStack] = React.useState<(string | null)[]>([]);
  const [auto, setAuto] = React.useState(false);

  function resetPaging() {
    setCursor(null);
    setStack([]);
  }

  const assetsQuery = useQuery({
    queryKey: ['assets', 'options'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/assets', {
        params: { query: { limit: 200, sort: 'name' } },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data.items;
    },
  });
  const assetNames = new Map(
    (assetsQuery.data ?? []).map((a: AssetOut) => [a.id, a.qualified_name]),
  );

  const runsQuery = useQuery({
    queryKey: ['runs', { kind, status, assetId, cursor }],
    refetchInterval: auto ? 3000 : false,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/runs', {
        params: {
          query: {
            limit: 25,
            kind: kind || undefined,
            status: status || undefined,
            asset_id: assetId || undefined,
            cursor: cursor || undefined,
          },
        },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data;
    },
  });

  const items = runsQuery.data?.items ?? [];
  const nextCursor = runsQuery.data?.next_cursor ?? null;
  const hasFilters = Boolean(kind || status || assetId);

  function goNext() {
    if (!nextCursor) return;
    setStack((s) => [...s, cursor]);
    setCursor(nextCursor);
  }
  function goPrev() {
    setStack((s) => {
      if (s.length === 0) return s;
      setCursor(s[s.length - 1] ?? null);
      return s.slice(0, -1);
    });
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-3.5 shadow-card lg:flex-row lg:items-center">
        <div className="flex flex-1 flex-wrap items-center gap-2">
          <Select
            aria-label="Filter by kind"
            value={kind}
            onChange={(e) => {
              setKind(e.target.value);
              resetPaging();
            }}
            className="w-[165px]"
          >
            <option value="">All kinds</option>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {humanize(k)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              resetPaging();
            }}
            className="w-[160px]"
          >
            <option value="">All statuses</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by asset"
            value={assetId}
            onChange={(e) => {
              setAssetId(e.target.value);
              resetPaging();
            }}
            className="w-[220px]"
          >
            <option value="">All assets</option>
            {(assetsQuery.data ?? []).map((a: AssetOut) => (
              <option key={a.id} value={a.id}>
                {a.qualified_name}
              </option>
            ))}
          </Select>
          {hasFilters ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setKind('');
                setStatus('');
                setAssetId('');
                resetPaging();
              }}
            >
              Clear
            </Button>
          ) : null}
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-[12.5px] font-medium text-ink-soft">
            <Switch checked={auto} onCheckedChange={setAuto} aria-label="Auto refresh runs" />
            Auto-refresh
          </label>
          <Button
            variant="outline"
            size="sm"
            onClick={() => runsQuery.refetch()}
            disabled={runsQuery.isFetching}
          >
            <RefreshCw className={cn(runsQuery.isFetching && 'animate-spin')} /> Refresh
          </Button>
        </div>
      </div>

      {runsQuery.isError ? (
        <div className="rounded-xl border border-[#efc0ba] bg-danger-soft p-5 text-sm text-danger">
          <p className="font-medium">Could not load runs</p>
          <p className="mt-1 text-[13px]">
            {failureMessage(runsQuery.error as unknown as ReturnType<typeof toApiFailure>)}
          </p>
          <Button size="sm" variant="outline" className="mt-3" onClick={() => runsQuery.refetch()}>
            Retry
          </Button>
        </div>
      ) : runsQuery.isLoading ? (
        <TableSkeleton rows={6} cols={6} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Activity />}
          title={hasFilters ? 'No runs match these filters' : 'No runs yet'}
          description={
            hasFilters
              ? 'Try clearing filters or widening the status filter.'
              : 'Runs appear when you discover a source, profile an asset or execute a contract.'
          }
          action={
            hasFilters ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setKind('');
                  setStatus('');
                  setAssetId('');
                  resetPaging();
                }}
              >
                Clear filters
              </Button>
            ) : undefined
          }
        />
      ) : (
        <TableWrap>
          <Table className="min-w-[980px]">
            <THead>
              <tr>
                <TH>Run</TH>
                <TH>Kind</TH>
                <TH>Status</TH>
                <TH>Asset / scope</TH>
                <TH>Trigger</TH>
                <TH>Queued</TH>
                <TH>Duration</TH>
                <TH>Outcome</TH>
              </tr>
            </THead>
            <TBody>
              {items.map((run) => {
                const s = run.summary_json ?? {};
                let outcome = '—';
                if (run.kind === 'VALIDATION' && run.status === 'SUCCEEDED') {
                  outcome = `${s.passed ?? 0} passed · ${s.failed ?? 0} failed · ${s.errors ?? 0} errors`;
                } else if (run.kind === 'DISCOVERY' && run.status === 'SUCCEEDED') {
                  outcome = `${s.discovered ?? 0} discovered · ${s.created ?? 0} new`;
                } else if (run.kind === 'PROFILE' && run.status === 'SUCCEEDED') {
                  outcome = `${s.row_count ?? 0} rows · ${s.column_count ?? 0} cols · ${s.strategy ?? ''}`;
                } else if (run.error_code) {
                  outcome = run.error_code;
                }
                return (
                  <tr key={run.id} className="hover:bg-paper/70">
                    <TD>
                      <Link
                        href={`/runs/${run.id}`}
                        className="font-mono text-[12px] font-medium text-brand hover:underline"
                      >
                        {shortId(run.id, 12)}
                      </Link>
                      <div className="mt-0.5 font-mono text-[10.5px] text-muted">
                        attempt {run.attempt_count + 1}/{run.max_attempts}
                      </div>
                    </TD>
                    <TD>
                      <StatusBadge status={run.kind} size="sm" />
                    </TD>
                    <TD>
                      <StatusBadge status={run.status} size="sm" />
                    </TD>
                    <TD>
                      {run.asset_id ? (
                        <Link
                          href={`/assets/${run.asset_id}`}
                          className="font-mono text-[12px] text-ink-soft hover:text-brand"
                        >
                          {assetNames.get(run.asset_id) ?? shortId(run.asset_id, 8)}
                        </Link>
                      ) : (
                        <span className="text-[12px] text-muted">Asset discovery</span>
                      )}
                    </TD>
                    <TD>
                      <span className="text-[12px] text-muted">{humanize(run.trigger_type)}</span>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {formatDateTime(run.queued_at)}
                      </span>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {formatRunDuration(run.started_at, run.finished_at)}
                      </span>
                    </TD>
                    <TD>
                      <span
                        className="block max-w-[230px] truncate text-[12px] text-ink-soft"
                        title={outcome}
                      >
                        {outcome}
                      </span>
                    </TD>
                  </tr>
                );
              })}
            </TBody>
          </Table>
        </TableWrap>
      )}

      <div className="flex items-center justify-between text-[12px] text-muted">
        <span>
          {runsQuery.isLoading
            ? 'Loading…'
            : `${items.length} run${items.length === 1 ? '' : 's'} on this page`}
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={goPrev}
            disabled={stack.length === 0 || runsQuery.isFetching}
          >
            <ChevronLeft /> Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={goNext}
            disabled={!nextCursor || runsQuery.isFetching}
          >
            Next <ChevronRight />
          </Button>
        </div>
      </div>
    </div>
  );
}
