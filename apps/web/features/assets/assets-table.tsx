'use client';

import * as React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from '@tanstack/react-table';
import { ArrowDownUp, ChevronLeft, ChevronRight, Database, Search, X } from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { StatusBadge } from '@/components/status-badge';
import { Badge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input, Select } from '@/components/ui/input';
import {
  Skeleton,
  TBody,
  TD,
  TH,
  THead,
  Table,
  TableSkeleton,
  TableWrap,
} from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { AssetOut, SourceOut } from '@/lib/api/types';
import { formatDateTime } from '@/lib/format';

const SORT_MAP: Record<string, string> = {
  qualified_name: 'name',
  last_discovered_at: 'last_discovered',
  last_successful_check_at: 'last_checked',
  health_status: 'health',
};

function SortHeader({
  label,
  column,
  sort,
  onSort,
  className,
}: {
  label: string;
  column?: string;
  sort: string;
  onSort: (sort: string) => void;
  className?: string;
}) {
  const apiSort = column ? SORT_MAP[column] : undefined;
  const active = apiSort === sort;
  return (
    <th scope="col" className={`border-b border-line px-4 py-3 font-semibold ${className ?? ''}`}>
      {apiSort ? (
        <button
          type="button"
          onClick={() => onSort(apiSort)}
          className={`inline-flex items-center gap-1.5 uppercase tracking-[0.1em] transition-colors hover:text-ink ${active ? 'text-brand' : ''}`}
        >
          {label}
          <ArrowDownUp className="size-3" />
        </button>
      ) : (
        label
      )}
    </th>
  );
}

export function AssetsTable({ canWriteContract }: { canWriteContract: boolean }) {
  const [searchInput, setSearchInput] = React.useState('');
  const [q, setQ] = React.useState('');
  const [health, setHealth] = React.useState('');
  const [sourceId, setSourceId] = React.useState('');
  const [sort, setSort] = React.useState('name');
  const [cursor, setCursor] = React.useState<string | null>(null);
  const [cursorStack, setCursorStack] = React.useState<(string | null)[]>([]);

  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(searchInput.trim());
      setCursor(null);
      setCursorStack([]);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  function resetPaging() {
    setCursor(null);
    setCursorStack([]);
  }

  const sourcesQuery = useQuery({
    queryKey: ['sources', 'options'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/data-sources', {
        params: { query: { limit: 200 } },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data.items;
    },
  });
  const sourceNames = React.useMemo(
    () => new Map((sourcesQuery.data ?? []).map((s) => [s.id, s.name])),
    [sourcesQuery.data],
  );

  const assetsQuery = useQuery({
    queryKey: ['assets', { q, health, sourceId, sort, cursor }],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/assets', {
        params: {
          query: {
            limit: 25,
            sort,
            q: q || undefined,
            health: health || undefined,
            source_id: sourceId || undefined,
            cursor: cursor || undefined,
          },
        },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data;
    },
  });

  const columns = React.useMemo<ColumnDef<AssetOut>[]>(
    () => [
      {
        accessorKey: 'qualified_name',
        header: 'Asset',
        cell: ({ row }) => (
          <div className="min-w-0">
            <Link
              href={`/assets/${row.original.id}`}
              className="block truncate font-mono text-[13px] font-medium text-ink hover:text-brand"
            >
              {row.original.qualified_name}
            </Link>
            <div className="mt-0.5 text-[11.5px] text-muted">
              {row.original.namespace ? `${row.original.namespace} · ` : ''}
              {row.original.asset_type}
            </div>
          </div>
        ),
      },
      {
        accessorKey: 'health_status',
        header: 'Health',
        cell: ({ row }) => <StatusBadge status={row.original.health_status} size="sm" />,
      },
      {
        id: 'source',
        header: 'Source',
        cell: ({ row }) => (
          <Link href={`/sources`} className="text-[13px] text-ink-soft hover:text-brand">
            {sourceNames.get(row.original.data_source_id) ?? '—'}
          </Link>
        ),
      },
      {
        accessorKey: 'owner',
        header: 'Owner',
        cell: ({ row }) => (
          <span className="text-[13px] text-ink-soft">{row.original.owner ?? '—'}</span>
        ),
      },
      {
        accessorKey: 'tags',
        header: 'Tags',
        cell: ({ row }) =>
          row.original.tags.length > 0 ? (
            <div className="flex max-w-[190px] flex-wrap gap-1">
              {row.original.tags.slice(0, 3).map((tag) => (
                <Badge key={tag} variant="outline" size="sm" className="font-normal">
                  {tag}
                </Badge>
              ))}
              {row.original.tags.length > 3 ? (
                <span className="text-[11px] text-muted">+{row.original.tags.length - 3}</span>
              ) : null}
            </div>
          ) : (
            <span className="text-muted">—</span>
          ),
      },
      {
        accessorKey: 'last_discovered_at',
        header: 'Discovered',
        cell: ({ row }) => (
          <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
            {formatDateTime(row.original.last_discovered_at)}
          </span>
        ),
      },
      {
        accessorKey: 'last_successful_check_at',
        header: 'Last validated',
        cell: ({ row }) => (
          <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
            {row.original.last_successful_check_at
              ? formatDateTime(row.original.last_successful_check_at)
              : 'Never'}
          </span>
        ),
      },
    ],
    [sourceNames],
  );

  const sorting: SortingState = React.useMemo(() => {
    const entry = Object.entries(SORT_MAP).find(([, value]) => value === sort);
    return entry ? [{ id: entry[0], desc: false }] : [];
  }, [sort]);

  // TanStack Table is not yet React-Compiler compatible; the table is intentionally memoized here.
  // eslint-disable-next-line react-hooks/incompatible-library
  const table = useReactTable({
    data: assetsQuery.data?.items ?? [],
    columns,
    getCoreRowModel: getCoreRowModel(),
    manualSorting: true,
    manualPagination: true,
    state: { sorting },
  });

  const hasFilters = Boolean(q || health || sourceId);
  const items = assetsQuery.data?.items ?? [];
  const nextCursor = assetsQuery.data?.next_cursor ?? null;

  function goNext() {
    if (!nextCursor) return;
    setCursorStack((stack) => [...stack, cursor]);
    setCursor(nextCursor);
  }
  function goPrev() {
    setCursorStack((stack) => {
      if (stack.length === 0) return stack;
      const previous = stack[stack.length - 1] ?? null;
      setCursor(previous);
      return stack.slice(0, -1);
    });
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-3.5 shadow-card lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" />
          <Input
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search assets by name or owner…"
            className="pl-9"
            aria-label="Search assets"
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="Filter by health"
            value={health}
            onChange={(e) => {
              setHealth(e.target.value);
              resetPaging();
            }}
            className="w-[150px]"
          >
            <option value="">All health states</option>
            <option value="HEALTHY">Healthy</option>
            <option value="WARNING">Warning</option>
            <option value="CRITICAL">Critical</option>
            <option value="UNKNOWN">Unknown</option>
          </Select>
          <Select
            aria-label="Filter by source"
            value={sourceId}
            onChange={(e) => {
              setSourceId(e.target.value);
              resetPaging();
            }}
            className="w-[170px]"
          >
            <option value="">All sources</option>
            {(sourcesQuery.data ?? []).map((source: SourceOut) => (
              <option key={source.id} value={source.id}>
                {source.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Sort assets"
            value={sort}
            onChange={(e) => {
              setSort(e.target.value);
              resetPaging();
            }}
            className="w-[170px]"
          >
            <option value="name">Sort: Name</option>
            <option value="health">Sort: Health</option>
            <option value="last_discovered">Sort: Recently discovered</option>
            <option value="last_checked">Sort: Recently validated</option>
          </Select>
          {hasFilters ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setSearchInput('');
                setQ('');
                setHealth('');
                setSourceId('');
                resetPaging();
              }}
            >
              <X /> Clear
            </Button>
          ) : null}
        </div>
      </div>

      {assetsQuery.isError ? (
        <div className="rounded-xl border border-[#efc0ba] bg-danger-soft p-5 text-sm text-danger">
          <p className="font-medium">Could not load assets</p>
          <p className="mt-1 text-[13px]">
            {failureMessage(assetsQuery.error as unknown as ReturnType<typeof toApiFailure>)}
          </p>
          <Button
            size="sm"
            variant="outline"
            className="mt-3"
            onClick={() => assetsQuery.refetch()}
          >
            Retry
          </Button>
        </div>
      ) : assetsQuery.isLoading ? (
        <TableSkeleton rows={6} cols={6} />
      ) : items.length === 0 ? (
        hasFilters ? (
          <EmptyState
            icon={<Search />}
            title="No assets match these filters"
            description="Try a different search term, health state or source."
            action={
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setSearchInput('');
                  setQ('');
                  setHealth('');
                  setSourceId('');
                  resetPaging();
                }}
              >
                Clear filters
              </Button>
            }
          />
        ) : (
          <EmptyState
            icon={<Database />}
            title="No assets discovered yet"
            description="Register a data source, test the connection and run discovery. Tables, views and files then appear here with schema, profiles and health."
            action={
              <Link href="/sources" className={buttonVariants({ size: 'sm' })}>
                Connect a data source
              </Link>
            }
          />
        )
      ) : (
        <TableWrap>
          <Table className="min-w-[980px]">
            <THead>
              <tr>
                <SortHeader
                  label="Asset"
                  column="qualified_name"
                  sort={sort}
                  onSort={(s) => {
                    setSort(s);
                    resetPaging();
                  }}
                />
                <SortHeader
                  label="Health"
                  column="health_status"
                  sort={sort}
                  onSort={(s) => {
                    setSort(s);
                    resetPaging();
                  }}
                />
                <TH>Source</TH>
                <TH>Owner</TH>
                <TH>Tags</TH>
                <SortHeader
                  label="Discovered"
                  column="last_discovered_at"
                  sort={sort}
                  onSort={(s) => {
                    setSort(s);
                    resetPaging();
                  }}
                />
                <SortHeader
                  label="Last validated"
                  column="last_successful_check_at"
                  sort={sort}
                  onSort={(s) => {
                    setSort(s);
                    resetPaging();
                  }}
                />
              </tr>
            </THead>
            <TBody>
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id} className="transition-colors hover:bg-paper/70">
                  {row.getVisibleCells().map((cell) => (
                    <TD key={cell.id}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TD>
                  ))}
                </tr>
              ))}
            </TBody>
          </Table>
        </TableWrap>
      )}

      <div className="flex items-center justify-between text-[12px] text-muted">
        <span>
          {assetsQuery.isLoading
            ? 'Loading…'
            : `${items.length} asset${items.length === 1 ? '' : 's'} on this page`}
          {canWriteContract ? '' : ''}
        </span>
        <div className="flex items-center gap-2">
          {assetsQuery.isFetching ? <Skeleton className="h-3 w-14" /> : null}
          <Button
            variant="outline"
            size="sm"
            onClick={goPrev}
            disabled={cursorStack.length === 0 || assetsQuery.isFetching}
          >
            <ChevronLeft /> Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={goNext}
            disabled={!nextCursor || assetsQuery.isFetching}
          >
            Next <ChevronRight />
          </Button>
        </div>
      </div>
    </div>
  );
}
