'use client';

import * as React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, RefreshCw, Search, Siren } from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { StatusBadge } from '@/components/status-badge';
import { Button } from '@/components/ui/button';
import { Input, Select } from '@/components/ui/input';
import { Switch } from '@/components/ui/tabs';
import { TBody, TD, TH, THead, Table, TableSkeleton, TableWrap } from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { AssetOut } from '@/lib/api/types';
import { formatDateTime, shortId } from '@/lib/format';
import { cn } from '@/lib/utils';

export function IncidentsTable({
  initialSeverity = '',
  initialState = '',
}: {
  initialSeverity?: string;
  initialState?: string;
}) {
  const [state, setState] = React.useState(initialState);
  const [severity, setSeverity] = React.useState(initialSeverity);
  const [searchInput, setSearchInput] = React.useState('');
  const [q, setQ] = React.useState('');
  const [cursor, setCursor] = React.useState<string | null>(null);
  const [stack, setStack] = React.useState<(string | null)[]>([]);
  const [auto, setAuto] = React.useState(false);

  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(searchInput.trim());
      setCursor(null);
      setStack([]);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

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

  const incidentsQuery = useQuery({
    queryKey: ['incidents', { state, severity, q, cursor }],
    refetchInterval: auto ? 4000 : false,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/incidents', {
        params: {
          query: {
            limit: 25,
            state: state || undefined,
            severity: severity || undefined,
            q: q || undefined,
            cursor: cursor || undefined,
          },
        },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data;
    },
  });
  const items = incidentsQuery.data?.items ?? [];
  const nextCursor = incidentsQuery.data?.next_cursor ?? null;
  const hasFilters = Boolean(state || severity || q);

  function resetPaging() {
    setCursor(null);
    setStack([]);
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-3.5 shadow-card lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" />
          <Input
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search incidents by title or check…"
            className="pl-9"
            aria-label="Search incidents"
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="Filter by state"
            value={state}
            onChange={(e) => {
              setState(e.target.value);
              resetPaging();
            }}
            className="w-[165px]"
          >
            <option value="">All states</option>
            <option value="OPEN">Open</option>
            <option value="ACKNOWLEDGED">Acknowledged</option>
            <option value="RESOLVED">Resolved</option>
          </Select>
          <Select
            aria-label="Filter by severity"
            value={severity}
            onChange={(e) => {
              setSeverity(e.target.value);
              resetPaging();
            }}
            className="w-[155px]"
          >
            <option value="">All severities</option>
            <option value="CRITICAL">Critical</option>
            <option value="ERROR">Error</option>
            <option value="WARNING">Warning</option>
            <option value="INFO">Info</option>
          </Select>
          {hasFilters ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setState('');
                setSeverity('');
                setSearchInput('');
                setQ('');
                resetPaging();
              }}
            >
              Clear
            </Button>
          ) : null}
          <label className="ml-1 flex items-center gap-2 text-[12.5px] font-medium text-ink-soft">
            <Switch checked={auto} onCheckedChange={setAuto} aria-label="Auto refresh incidents" />
            Auto
          </label>
          <Button
            variant="outline"
            size="sm"
            onClick={() => incidentsQuery.refetch()}
            disabled={incidentsQuery.isFetching}
          >
            <RefreshCw className={cn(incidentsQuery.isFetching && 'animate-spin')} />
          </Button>
        </div>
      </div>

      {incidentsQuery.isError ? (
        <div className="rounded-xl border border-[#efc0ba] bg-danger-soft p-5 text-sm text-danger">
          <p className="font-medium">Could not load incidents</p>
          <p className="mt-1 text-[13px]">
            {failureMessage(incidentsQuery.error as unknown as ReturnType<typeof toApiFailure>)}
          </p>
          <Button
            size="sm"
            variant="outline"
            className="mt-3"
            onClick={() => incidentsQuery.refetch()}
          >
            Retry
          </Button>
        </div>
      ) : incidentsQuery.isLoading ? (
        <TableSkeleton rows={6} cols={6} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Siren />}
          title={hasFilters ? 'No incidents match these filters' : 'No incidents recorded'}
          description={
            hasFilters
              ? 'Try a different state, severity or search term.'
              : 'Incidents open when a contract check fails. Recurrent failures update the existing incident instead of creating duplicates, and passing runs auto-resolve it.'
          }
          action={
            hasFilters ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setState('');
                  setSeverity('');
                  setSearchInput('');
                  setQ('');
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
          <Table className="min-w-[1000px]">
            <THead>
              <tr>
                <TH>Severity</TH>
                <TH>State</TH>
                <TH>Incident</TH>
                <TH>Asset</TH>
                <TH>Check</TH>
                <TH className="text-right">Seen</TH>
                <TH>Last seen</TH>
                <TH>Run</TH>
              </tr>
            </THead>
            <TBody>
              {items.map((incident) => (
                <tr key={incident.id} className="hover:bg-paper/70">
                  <TD>
                    <StatusBadge status={incident.severity} size="sm" />
                  </TD>
                  <TD>
                    <StatusBadge status={incident.state} size="sm" />
                  </TD>
                  <TD>
                    <Link
                      href={`/incidents/${incident.id}`}
                      className="block max-w-[300px] truncate font-medium text-ink hover:text-brand"
                    >
                      {incident.title}
                    </Link>
                    <div className="mt-0.5 max-w-[300px] truncate text-[11.5px] text-muted">
                      {incident.explanation ?? '—'}
                    </div>
                  </TD>
                  <TD>
                    <Link
                      href={`/assets/${incident.asset_id}`}
                      className="font-mono text-[12px] text-ink-soft hover:text-brand"
                    >
                      {assetNames.get(incident.asset_id) ?? shortId(incident.asset_id, 8)}
                    </Link>
                  </TD>
                  <TD>
                    <span className="font-mono text-[12px] text-ink-soft">
                      {incident.check_key}
                    </span>
                  </TD>
                  <TD className="text-right">
                    <span className="font-mono text-[12px]">{incident.event_count}×</span>
                  </TD>
                  <TD>
                    <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                      {formatDateTime(incident.last_seen_at)}
                    </span>
                  </TD>
                  <TD>
                    {incident.current_run_id ? (
                      <Link
                        href={`/runs/${incident.current_run_id}`}
                        className="font-mono text-[12px] text-brand hover:underline"
                      >
                        {shortId(incident.current_run_id, 10)}
                      </Link>
                    ) : (
                      '—'
                    )}
                  </TD>
                </tr>
              ))}
            </TBody>
          </Table>
        </TableWrap>
      )}

      <div className="flex items-center justify-between text-[12px] text-muted">
        <span>
          {incidentsQuery.isLoading
            ? 'Loading…'
            : `${items.length} incident${items.length === 1 ? '' : 's'} on this page`}
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={stack.length === 0 || incidentsQuery.isFetching}
            onClick={() =>
              setStack((s) => {
                if (s.length === 0) return s;
                setCursor(s[s.length - 1] ?? null);
                return s.slice(0, -1);
              })
            }
          >
            <ChevronLeft /> Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={!nextCursor || incidentsQuery.isFetching}
            onClick={() => {
              if (!nextCursor) return;
              setStack((s) => [...s, cursor]);
              setCursor(nextCursor);
            }}
          >
            Next <ChevronRight />
          </Button>
        </div>
      </div>
    </div>
  );
}
