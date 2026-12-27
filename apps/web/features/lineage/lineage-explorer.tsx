'use client';

import * as React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import {
  ArrowRight,
  Crosshair,
  GitBranch,
  Minus,
  Plus,
  RotateCcw,
  Search,
  Table2,
  Waypoints,
} from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { Badge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type {
  AssetOut,
  LineageEdgeView,
  LineageGraphResponse,
  LineageNodeView,
} from '@/lib/api/types';
import { cn } from '@/lib/utils';

const NODE_W = 208;
const NODE_H = 58;
const COL_GAP = 278;
const ROW_GAP = 84;

type Positioned = LineageNodeView & { x: number; y: number; level: number };

function computeLevels(
  nodes: LineageNodeView[],
  edges: LineageEdgeView[],
  focus: boolean,
): Map<string, number> {
  const levels = new Map<string, number>();
  if (focus) {
    for (const n of nodes) {
      const dir = n.direction ?? 'target';
      const depth = n.depth ?? 0;
      if (dir === 'target') levels.set(n.id, 0);
      else if (dir === 'upstream') levels.set(n.id, -Math.max(depth, 1));
      else if (dir === 'downstream') levels.set(n.id, Math.max(depth, 1));
      else levels.set(n.id, 0);
    }
    const min = Math.min(0, ...Array.from(levels.values()));
    for (const [id, value] of levels) levels.set(id, value - min);
    return levels;
  }
  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();
  for (const n of nodes) {
    incoming.set(n.id, []);
    outgoing.set(n.id, []);
  }
  for (const e of edges) {
    if (incoming.has(e.target) && outgoing.has(e.source)) {
      incoming.get(e.target)!.push(e.source);
      outgoing.get(e.source)!.push(e.target);
    }
  }
  const queue: string[] = [];
  for (const n of nodes) {
    if ((incoming.get(n.id) ?? []).length === 0) {
      levels.set(n.id, 0);
      queue.push(n.id);
    }
  }
  if (queue.length === 0) {
    for (const n of nodes) levels.set(n.id, 0);
    return levels;
  }
  let cursor = 0;
  while (cursor < queue.length) {
    const id = queue[cursor++]!;
    const current = levels.get(id) ?? 0;
    for (const next of outgoing.get(id) ?? []) {
      const nextLevel = Math.max(levels.get(next) ?? 0, current + 1);
      levels.set(next, Math.min(nextLevel, 12));
      if (!queue.includes(next) && (incoming.get(next) ?? []).every((p) => levels.has(p)))
        queue.push(next);
    }
  }
  for (const n of nodes) {
    if (!levels.has(n.id)) levels.set(n.id, 0);
  }
  return levels;
}

function layoutNodes(
  nodes: LineageNodeView[],
  edges: LineageEdgeView[],
  focus: boolean,
): { nodes: Positioned[]; width: number; height: number } {
  const levels = computeLevels(nodes, edges, focus);
  const byLevel = new Map<number, LineageNodeView[]>();
  for (const n of nodes) {
    const lvl = levels.get(n.id) ?? 0;
    const list = byLevel.get(lvl) ?? [];
    list.push(n);
    byLevel.set(lvl, list);
  }
  const positioned: Positioned[] = [];
  let maxRows = 0;
  for (const [lvl, list] of Array.from(byLevel.entries()).sort((a, b) => a[0] - b[0])) {
    list.sort((a, b) => a.name.localeCompare(b.name));
    maxRows = Math.max(maxRows, list.length);
    list.forEach((n, row) => {
      positioned.push({ ...n, level: lvl, x: lvl * COL_GAP + 28, y: row * ROW_GAP + 28 });
    });
  }
  return {
    nodes: positioned,
    width: Math.max(640, (Math.max(0, ...Array.from(byLevel.keys())) + 1) * COL_GAP + 28),
    height: Math.max(260, maxRows * ROW_GAP + 28),
  };
}

function nodePalette(node: LineageNodeView) {
  if (node.direction === 'target')
    return { fill: '#0f766e', stroke: '#0b4f4a', text: '#ffffff', sub: '#c7e8e2' };
  if (node.direction === 'downstream')
    return { fill: '#e3f3f0', stroke: '#0f766e', text: '#0b3f3b', sub: '#3f6e68' };
  if (node.direction === 'upstream')
    return { fill: '#fdf0dc', stroke: '#c2740c', text: '#5a3206', sub: '#8a5a1f' };
  if (node.direction === 'both')
    return { fill: '#e6edfb', stroke: '#1d4ed8', text: '#1e3a8a', sub: '#53688f' };
  if (node.node_type === 'JOB')
    return { fill: '#f1efe9', stroke: '#667085', text: '#11181c', sub: '#667085' };
  return { fill: '#ffffff', stroke: '#cfc9bb', text: '#11181c', sub: '#667085' };
}

function truncate(value: string, max: number) {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

function LineageGraphCanvas({
  nodes,
  edges,
  focus,
  selectedNodeId,
  onSelectNode,
}: {
  nodes: LineageNodeView[];
  edges: LineageEdgeView[];
  focus: boolean;
  selectedNodeId: string | null;
  onSelectNode: (id: string | null) => void;
}) {
  const layout = React.useMemo(() => layoutNodes(nodes, edges, focus), [nodes, edges, focus]);
  const [view, setView] = React.useState({ x: 12, y: 8, k: 0.92 });
  const dragRef = React.useRef<{ x: number; y: number; vx: number; vy: number } | null>(null);
  const [dragging, setDragging] = React.useState(false);

  const posById = new Map(layout.nodes.map((n) => [n.id, n]));
  const neighborIds = React.useMemo(() => {
    if (!selectedNodeId) return new Set<string>();
    const set = new Set<string>([selectedNodeId]);
    for (const e of edges) {
      if (e.source === selectedNodeId) set.add(e.target);
      if (e.target === selectedNodeId) set.add(e.source);
    }
    return set;
  }, [edges, selectedNodeId]);

  function zoom(factor: number) {
    setView((v) => ({ ...v, k: Math.min(2.2, Math.max(0.35, v.k * factor)) }));
  }

  return (
    <div className="relative overflow-hidden rounded-xl border border-line bg-[#faf9f5]">
      <div className="absolute left-3 top-3 z-10 flex items-center gap-1.5 rounded-lg border border-line bg-paper/95 p-1 shadow-sm backdrop-blur">
        <Button variant="ghost" size="icon-sm" onClick={() => zoom(1.18)} aria-label="Zoom in">
          <Plus />
        </Button>
        <Button variant="ghost" size="icon-sm" onClick={() => zoom(0.85)} aria-label="Zoom out">
          <Minus />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={() => setView({ x: 12, y: 8, k: 0.92 })}
          aria-label="Reset view"
        >
          <RotateCcw />
        </Button>
        <span className="px-1.5 font-mono text-[11px] text-muted">{Math.round(view.k * 100)}%</span>
      </div>
      <div className="absolute bottom-3 left-3 z-10 flex flex-wrap items-center gap-3 rounded-lg border border-line bg-paper/95 px-3 py-1.5 text-[11px] text-muted shadow-sm backdrop-blur">
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm bg-brand" /> Selected asset
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm border border-brand bg-brand-soft" /> Downstream
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm border border-warn bg-warn-soft" /> Upstream
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2.5 rounded-sm border border-line-strong bg-paper" /> Dataset / job
        </span>
      </div>
      <svg
        viewBox={`0 0 ${Math.round(layout.width + 60)} ${Math.round(layout.height + 70)}`}
        className={cn(
          'h-[540px] w-full touch-none select-none',
          dragging ? 'cursor-grabbing' : 'cursor-grab',
        )}
        role="application"
        aria-label="Lineage graph. Use the table view for a text alternative."
        onPointerDown={(event) => {
          if ((event.target as Element).closest('[data-node]')) return;
          dragRef.current = { x: event.clientX, y: event.clientY, vx: view.x, vy: view.y };
          setDragging(true);
          (event.currentTarget as SVGSVGElement).setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          if (!dragRef.current) return;
          const dx = event.clientX - dragRef.current.x;
          const dy = event.clientY - dragRef.current.y;
          setView((v) => ({ ...v, x: dragRef.current!.vx + dx, y: dragRef.current!.vy + dy }));
        }}
        onPointerUp={() => {
          dragRef.current = null;
          setDragging(false);
        }}
        onPointerLeave={() => {
          dragRef.current = null;
          setDragging(false);
        }}
        onDoubleClick={() => onSelectNode(null)}
      >
        <defs>
          {['#94a3b8', '#0f766e', '#b45309'].map((color, i) => (
            <marker
              key={color}
              id={`arrow-${i}`}
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path d="M 0 0 L 10 5 L 0 10 z" fill={color} />
            </marker>
          ))}
        </defs>
        <g transform={`translate(${view.x}, ${view.y}) scale(${view.k})`}>
          {edges.map((edge) => {
            const src = posById.get(edge.source);
            const dst = posById.get(edge.target);
            if (!src || !dst) return null;
            const x1 = src.x + NODE_W;
            const y1 = src.y + NODE_H / 2;
            const x2 = dst.x;
            const y2 = dst.y + NODE_H / 2;
            const forward = x2 > x1;
            const c1x = forward ? x1 + (x2 - x1) * 0.45 : x1 + 70;
            const c2x = forward ? x2 - (x2 - x1) * 0.45 : x2 - 70;
            const path = forward
              ? `M ${x1} ${y1} C ${c1x} ${y1}, ${c2x} ${y2}, ${x2} ${y2}`
              : `M ${x1} ${y1} C ${x1 + 90} ${y1 + 70}, ${x2 - 90} ${y2 + 70}, ${x2} ${y2}`;
            const highlight = selectedNodeId
              ? edge.source === selectedNodeId || edge.target === selectedNodeId
              : false;
            const muted = selectedNodeId ? !highlight : false;
            return (
              <g key={edge.id}>
                <path
                  d={path}
                  fill="none"
                  stroke={highlight ? '#0f766e' : '#94a3b8'}
                  strokeWidth={highlight ? 2 : 1.4}
                  strokeDasharray={highlight ? undefined : '0'}
                  opacity={muted ? 0.25 : 0.9}
                  markerEnd={highlight ? 'url(#arrow-1)' : 'url(#arrow-0)'}
                />
                {highlight ? (
                  <text
                    x={forward ? (x1 + x2) / 2 : Math.max(x1, x2) + 8}
                    y={forward ? (y1 + y2) / 2 - 6 : Math.max(y1, y2) + 56}
                    textAnchor="middle"
                    fontSize="9.5"
                    fill="#0f766e"
                    fontFamily="var(--font-geist-mono)"
                  >
                    {edge.last_run_id ? truncate(edge.last_run_id, 16) : 'lineage'}
                  </text>
                ) : null}
              </g>
            );
          })}
          {layout.nodes.map((node) => {
            const palette = nodePalette(node);
            const selected = selectedNodeId === node.id;
            const dim = selectedNodeId ? !neighborIds.has(node.id) : false;
            return (
              <g
                key={node.id}
                data-node
                transform={`translate(${node.x}, ${node.y})`}
                opacity={dim ? 0.35 : 1}
                onClick={() => onSelectNode(selected ? null : node.id)}
                className="cursor-pointer"
                role="button"
                tabIndex={0}
                aria-label={`${node.node_type} ${node.name}`}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onSelectNode(selected ? null : node.id);
                  }
                }}
              >
                <rect
                  width={NODE_W}
                  height={NODE_H}
                  rx={12}
                  fill={palette.fill}
                  stroke={selected ? '#5eead4' : palette.stroke}
                  strokeWidth={selected ? 3 : 1.3}
                  strokeDasharray={node.node_type === 'JOB' ? '5 3' : undefined}
                  filter={selected ? 'drop-shadow(0 6px 12px rgba(15,118,110,0.28))' : undefined}
                />
                <text
                  x={12}
                  y={22}
                  fontSize="11.5"
                  fontWeight={600}
                  fill={palette.text}
                  fontFamily="var(--font-geist-mono)"
                >
                  {truncate(node.name, 25)}
                </text>
                <text
                  x={12}
                  y={39}
                  fontSize="9.5"
                  fill={palette.sub}
                  fontFamily="var(--font-geist-mono)"
                >
                  {truncate(node.namespace, 30)}
                </text>
                <text
                  x={NODE_W - 10}
                  y={50}
                  fontSize="8.5"
                  fontWeight={700}
                  textAnchor="end"
                  fill={palette.sub}
                  letterSpacing="0.08em"
                >
                  {node.node_type}
                </text>
                {node.direction && node.direction !== 'target' ? (
                  <circle
                    cx={NODE_W - 10}
                    cy={12}
                    r={4}
                    fill={
                      node.direction === 'downstream'
                        ? '#0f766e'
                        : node.direction === 'upstream'
                          ? '#b45309'
                          : '#1d4ed8'
                    }
                  />
                ) : null}
              </g>
            );
          })}
        </g>
      </svg>
    </div>
  );
}

export function LineageExplorer({
  assets,
  initialAssetId,
}: {
  assets: AssetOut[];
  initialAssetId?: string;
}) {
  const [assetId, setAssetId] = React.useState(
    initialAssetId && assets.some((a) => a.id === initialAssetId) ? initialAssetId : '',
  );
  const [filter, setFilter] = React.useState('');
  const [view, setView] = React.useState<'graph' | 'table'>('graph');
  const [selectedNodeId, setSelectedNodeId] = React.useState<string | null>(null);

  const focus = Boolean(assetId);
  const graphQuery = useQuery({
    queryKey: ['lineage', assetId || 'all'],
    queryFn: async () => {
      if (assetId) {
        const { data, error, response } = await api.GET('/api/v1/lineage/{asset_id}', {
          params: { path: { asset_id: assetId } },
        });
        if (error || !data) throw toApiFailure(error, response);
        return data as unknown as LineageGraphResponse;
      }
      const { data, error, response } = await api.GET('/api/v1/lineage');
      if (error || !data) throw toApiFailure(error, response);
      const graph = data as unknown as LineageGraphResponse;
      return {
        target_node_id: null,
        nodes: graph.nodes ?? [],
        edges: graph.edges ?? [],
        table: [],
      };
    },
  });

  const chooseAsset = React.useCallback((next: string) => {
    setAssetId(next);
    setSelectedNodeId(null);
  }, []);

  const graph = graphQuery.data;
  const nodes = graph?.nodes ?? [];
  const edges = graph?.edges ?? [];
  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? null;
  const filteredAssets = assets.filter((a) => {
    const q = filter.trim().toLowerCase();
    return !q || a.qualified_name.toLowerCase().includes(q);
  });
  const focusAsset = assetId ? assets.find((a) => a.id === assetId) : null;
  const tableRows = nodes.map((n) => ({
    id: n.id,
    namespace: n.namespace,
    name: n.name,
    node_type: n.node_type,
    direction: n.direction ?? 'in graph',
    depth: n.depth ?? '—',
    asset_id: n.asset_id,
  }));

  return (
    <div className="grid gap-5 xl:grid-cols-[280px_1fr]">
      <Card className="h-fit">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Crosshair className="size-4 text-brand" /> Focus
          </CardTitle>
          <CardDescription>
            Select an asset to highlight its upstream and downstream context. Leave empty to view
            the full graph.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <button
            type="button"
            onClick={() => chooseAsset('')}
            className={cn(
              'flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-[13px] font-medium transition-colors',
              !assetId
                ? 'border-brand bg-brand-soft text-brand-dark'
                : 'border-line bg-paper text-ink-soft hover:border-line-strong',
            )}
          >
            <span className="flex items-center gap-2">
              <Waypoints className="size-4" /> Full lineage graph
            </span>
            {!assetId ? (
              <Badge variant="brand" size="sm">
                {nodes.length || '·'}
              </Badge>
            ) : null}
          </button>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted" />
            <Input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter assets…"
              className="h-8 pl-8 text-[12.5px]"
              aria-label="Filter assets for lineage"
            />
          </div>
          <ul className="scrollbar-thin max-h-[420px] space-y-1 overflow-y-auto pr-1">
            {filteredAssets.length === 0 ? (
              <li className="rounded-lg border border-dashed border-line px-3 py-3 text-[12.5px] text-muted">
                {assets.length === 0 ? 'No assets discovered yet.' : 'No assets match this filter.'}
              </li>
            ) : (
              filteredAssets.map((asset) => (
                <li key={asset.id}>
                  <button
                    type="button"
                    onClick={() => chooseAsset(asset.id)}
                    className={cn(
                      'w-full rounded-lg px-2.5 py-2 text-left font-mono text-[11.5px] leading-snug transition-colors',
                      assetId === asset.id
                        ? 'bg-ink text-white'
                        : 'text-ink-soft hover:bg-neutral-soft',
                    )}
                  >
                    <span className="block truncate">{asset.qualified_name}</span>
                    <span
                      className={cn(
                        'mt-0.5 block font-sans text-[10.5px]',
                        assetId === asset.id ? 'text-white/65' : 'text-muted',
                      )}
                    >
                      {asset.asset_type} · {asset.health_status}
                    </span>
                  </button>
                </li>
              ))
            )}
          </ul>
        </CardContent>
      </Card>

      <div className="min-w-0 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-[14px] font-semibold text-ink">
              {focusAsset ? (
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-mono">{focusAsset.qualified_name}</span>
                  <Badge variant="brand" size="sm">
                    focus asset
                  </Badge>
                </span>
              ) : (
                'Full lineage graph'
              )}
            </div>
            <p className="mt-0.5 text-[12.5px] text-muted">
              {graphQuery.isLoading
                ? 'Loading lineage…'
                : `${nodes.length} node${nodes.length === 1 ? '' : 's'} · ${edges.length} edge${edges.length === 1 ? '' : 's'}`}
              {focus
                ? ' · relative to the selected asset'
                : ' · across all ingested OpenLineage and dbt events'}
            </p>
          </div>
          <div className="inline-flex rounded-lg border border-line bg-surface p-1">
            <button
              type="button"
              onClick={() => setView('graph')}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12.5px] font-medium transition-colors',
                view === 'graph' ? 'bg-ink text-white' : 'text-muted hover:text-ink',
              )}
            >
              <GitBranch className="size-3.5" /> Graph
            </button>
            <button
              type="button"
              onClick={() => setView('table')}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12.5px] font-medium transition-colors',
                view === 'table' ? 'bg-ink text-white' : 'text-muted hover:text-ink',
              )}
            >
              <Table2 className="size-3.5" /> Table fallback
            </button>
          </div>
        </div>

        {graphQuery.isError ? (
          <div className="rounded-xl border border-[#efc0ba] bg-danger-soft p-5 text-sm text-danger">
            <p className="font-medium">Could not load lineage</p>
            <p className="mt-1 text-[13px]">
              {failureMessage(graphQuery.error as unknown as ReturnType<typeof toApiFailure>)}
            </p>
          </div>
        ) : graphQuery.isLoading ? (
          <div className="h-[560px] animate-pulse rounded-xl border border-line bg-surface" />
        ) : nodes.length === 0 ? (
          <EmptyState
            icon={<GitBranch />}
            title={focus ? 'No lineage recorded for this asset' : 'No lineage events ingested yet'}
            description={
              focus
                ? 'Send OpenLineage RunEvents or import dbt artifacts that reference this asset’s namespace and name to build its lineage graph.'
                : 'Ingest OpenLineage-shaped RunEvents or dbt manifest artifacts from the Integrations page. Lineage nodes and edges appear here as they arrive.'
            }
            action={
              <Link href="/integrations" className={buttonVariants({ size: 'sm' })}>
                Open integrations <ArrowRight />
              </Link>
            }
          />
        ) : view === 'table' ? (
          <div className="scrollbar-thin overflow-x-auto rounded-xl border border-line bg-surface shadow-card">
            <table className="w-full min-w-[760px] text-left text-[13px]">
              <thead className="bg-surface/90 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                <tr>
                  <th className="border-b border-line px-4 py-3">Node</th>
                  <th className="border-b border-line px-3 py-3">Type</th>
                  <th className="border-b border-line px-3 py-3">Relation</th>
                  <th className="border-b border-line px-3 py-3 text-right">Depth</th>
                  <th className="border-b border-line px-3 py-3">Namespace</th>
                  <th className="border-b border-line px-4 py-3">Linked asset</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {tableRows.map((row) => (
                  <tr key={row.id} className="hover:bg-paper/70">
                    <td className="px-4 py-2.5 font-mono text-[12.5px] font-medium text-ink">
                      {row.name}
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge variant={row.node_type === 'JOB' ? 'info' : 'outline'} size="sm">
                        {row.node_type}
                      </Badge>
                    </td>
                    <td className="px-3 py-2.5 text-[12.5px] capitalize text-ink-soft">
                      {row.direction}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-[12px] text-ink-soft">
                      {String(row.depth)}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11.5px] text-muted">
                      {row.namespace}
                    </td>
                    <td className="px-4 py-2.5">
                      {row.asset_id ? (
                        <Link
                          href={`/assets/${row.asset_id}`}
                          className="font-mono text-[11.5px] text-brand hover:underline"
                        >
                          Open asset →
                        </Link>
                      ) : (
                        <span className="text-[12px] text-muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="border-t border-line px-4 py-2.5 text-[11.5px] text-muted">
              Edges:{' '}
              {edges
                .map((e) => {
                  const s = nodes.find((n) => n.id === e.source)?.name ?? e.source;
                  const t = nodes.find((n) => n.id === e.target)?.name ?? e.target;
                  return `${s} → ${t}`;
                })
                .join(' · ') || 'none'}
            </div>
          </div>
        ) : (
          <>
            <LineageGraphCanvas
              key={`${focus ? assetId : 'all'}-${nodes.map((n) => n.id).join(',')}`}
              nodes={nodes}
              edges={edges}
              focus={focus}
              selectedNodeId={selectedNodeId}
              onSelectNode={setSelectedNodeId}
            />
            {selectedNode ? (
              <Card className="animate-fade-in">
                <CardContent className="flex flex-col gap-4 pt-5 sm:flex-row sm:items-center sm:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate font-mono text-[14px] font-semibold text-ink">
                        {selectedNode.name}
                      </span>
                      <Badge
                        variant={selectedNode.node_type === 'JOB' ? 'info' : 'brand'}
                        size="sm"
                      >
                        {selectedNode.node_type}
                      </Badge>
                      {selectedNode.direction ? (
                        <Badge variant="outline" size="sm" className="capitalize">
                          {selectedNode.direction}
                        </Badge>
                      ) : null}
                    </div>
                    <div className="mt-1 font-mono text-[12px] text-muted">
                      {selectedNode.namespace}
                    </div>
                  </div>
                  {selectedNode.asset_id ? (
                    <Link
                      href={`/assets/${selectedNode.asset_id}`}
                      className={buttonVariants({ size: 'sm' })}
                    >
                      Open asset <ArrowRight />
                    </Link>
                  ) : (
                    <span className="text-[12px] text-muted">
                      Discovered through ingested lineage events
                    </span>
                  )}
                </CardContent>
              </Card>
            ) : (
              <p className="text-[12px] text-muted">
                Drag to pan, use the controls to zoom, click a node to highlight its direct
                neighbors, double-click to clear the selection.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}
