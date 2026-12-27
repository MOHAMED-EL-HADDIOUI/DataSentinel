import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import {
  ArrowLeft,
  ArrowRight,
  Columns3,
  FileCheck2,
  Fingerprint,
  GitBranch,
  History,
  LineChart,
  Table2,
} from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { KeyValueGrid } from '@/components/json-block';
import { LinkTabs } from '@/components/link-tabs';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { StatusBadge } from '@/components/status-badge';
import { Badge } from '@/components/ui/badge';
import { buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { AssetMetadataForm } from '@/features/assets/asset-metadata-form';
import { ProfileExplorer } from '@/features/assets/profile-explorer';
import { ProfileRunControl } from '@/features/assets/profile-run-control';
import { getMe, serverGet, ServerApiError } from '@/lib/api/server';
import type {
  AssetOut,
  AssetProfileOut,
  BaselineOut,
  ContractOut,
  LineageGraphResponse,
  ProfileLatestResponse,
  SchemaColumn,
  SchemaSnapshotJson,
  SchemaSnapshotOut,
  SourceOut,
  TableProfile,
} from '@/lib/api/types';
import { formatDateTime, formatDurationFromMs, formatNumber, shortId } from '@/lib/format';
import { can } from '@/lib/permissions';

type PageProps = { params: Promise<{ id: string }>; searchParams: Promise<{ tab?: string }> };

const TABS = ['overview', 'profile', 'contracts', 'history', 'baselines'] as const;
type TabKey = (typeof TABS)[number];

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { id } = await params;
  try {
    const asset = await serverGet<AssetOut>(`/api/v1/assets/${id}`);
    return { title: asset.qualified_name };
  } catch {
    return { title: 'Asset' };
  }
}

export default async function AssetDetailPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const { tab: rawTab } = await searchParams;
  const tab: TabKey = TABS.includes(rawTab as TabKey) ? (rawTab as TabKey) : 'overview';
  const [me, asset] = await Promise.all([
    getMe(),
    serverGet<AssetOut>(`/api/v1/assets/${id}`).catch((error) => {
      if (error instanceof ServerApiError && error.status === 404) notFound();
      throw error;
    }),
  ]);
  const [
    latestResp,
    profilesResp,
    snapshotsResp,
    baselinesResp,
    contractsResp,
    sourcesResp,
    lineage,
  ] = await Promise.all([
    serverGet<ProfileLatestResponse>(`/api/v1/assets/${id}/profile`),
    serverGet<{ items: AssetProfileOut[] }>(`/api/v1/assets/${id}/profiles?limit=30`),
    serverGet<{ items: SchemaSnapshotOut[] }>(`/api/v1/assets/${id}/schema-history?limit=20`),
    serverGet<{ items: BaselineOut[] }>(`/api/v1/assets/${id}/baselines`),
    serverGet<{ items: ContractOut[] }>(`/api/v1/contracts?asset_id=${id}&limit=100`),
    serverGet<{ items: SourceOut[] }>('/api/v1/data-sources?limit=200'),
    serverGet<LineageGraphResponse>(`/api/v1/lineage/${id}`),
  ]);
  const latest = latestResp.latest;
  const profiles = profilesResp.items;
  const snapshots = snapshotsResp.items;
  const baselines = baselinesResp.items;
  const contracts = contractsResp.items;
  const source = sourcesResp.items.find((s) => s.id === asset.data_source_id);
  const latestSchema = snapshots[0]?.schema_json as SchemaSnapshotJson | undefined;
  const columns: SchemaColumn[] = latestSchema?.columns ?? [];
  const profileTable = latest ? (latest.profile_json as unknown as TableProfile) : null;
  const lineageNodes = lineage.nodes ?? [];
  const downstream = lineageNodes.filter((n) => n.direction === 'downstream');
  const upstream = lineageNodes.filter((n) => n.direction === 'upstream');
  const canRunProfile = can(me.permissions, 'profile:run');
  const canWriteAssets = can(me.permissions, 'assets:write');
  const canWriteContracts = can(me.permissions, 'contracts:write');
  const tabHref = (key: TabKey) => `/assets/${id}?tab=${key}`;

  return (
    <div>
      <div className="mb-4">
        <Link
          href="/assets"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-muted hover:text-ink"
        >
          <ArrowLeft className="size-3.5" /> All assets
        </Link>
      </div>
      <PageHeader
        eyebrow={source ? `Source · ${source.name} (${source.type})` : 'Data asset'}
        title={<span className="font-mono text-[24px] sm:text-[26px]">{asset.qualified_name}</span>}
        description={
          asset.description ??
          'No description yet. Add one in a contract’s asset metadata or during discovery.'
        }
        actions={
          <>
            <RefreshButton />
            {canWriteContracts ? (
              <Link
                href={`/contracts/new?asset_id=${asset.id}`}
                className={buttonVariants({ size: 'sm' })}
              >
                <FileCheck2 /> New contract
              </Link>
            ) : null}
          </>
        }
      />
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <StatusBadge status={asset.health_status} />
        <Badge variant="outline" className="font-mono">
          {asset.asset_type}
        </Badge>
        {asset.owner ? <Badge variant="brand">Owner · {asset.owner}</Badge> : null}
        {asset.tags.map((tag) => (
          <Badge key={tag} variant="neutral" className="font-normal">
            {tag}
          </Badge>
        ))}
        {source ? (
          <Link
            href="/sources"
            className="text-[12.5px] text-muted underline-offset-2 hover:text-brand hover:underline"
          >
            {source.type} · {source.name}
          </Link>
        ) : null}
      </div>

      <LinkTabs
        active={tab}
        tabs={[
          {
            key: 'overview',
            label: 'Overview',
            href: tabHref('overview'),
            count: columns.length || undefined,
          },
          {
            key: 'profile',
            label: 'Profile',
            href: tabHref('profile'),
            count: profiles.length || undefined,
          },
          {
            key: 'contracts',
            label: 'Contracts',
            href: tabHref('contracts'),
            count: contracts.length || undefined,
          },
          {
            key: 'history',
            label: 'History',
            href: tabHref('history'),
            count: snapshots.length || undefined,
          },
          {
            key: 'baselines',
            label: 'Baselines',
            href: tabHref('baselines'),
            count: baselines.length || undefined,
          },
        ]}
      />

      <div className="mt-6">
        {tab === 'overview' ? (
          <div className="grid gap-5 xl:grid-cols-[1.5fr_1fr]">
            <div className="space-y-5">
              <Card>
                <CardHeader className="flex-row items-start justify-between gap-3">
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      <Table2 className="size-4 text-brand" /> Schema
                    </CardTitle>
                    <CardDescription>
                      {snapshots.length > 0
                        ? `Observed ${formatDateTime(snapshots[0]?.observed_at)} · fingerprint ${asset.schema_fingerprint?.slice(0, 12) ?? '—'}…`
                        : 'No schema snapshot captured yet. Run discovery or a profile.'}
                    </CardDescription>
                  </div>
                  {snapshots.length > 1 ? (
                    <Link
                      href={tabHref('history')}
                      className="text-[12.5px] font-medium text-brand hover:underline"
                    >
                      {snapshots.length} snapshots
                    </Link>
                  ) : null}
                </CardHeader>
                <CardContent className="px-0 pb-0">
                  {columns.length === 0 ? (
                    <div className="px-5 pb-5">
                      <EmptyState
                        compact
                        icon={<Columns3 />}
                        title="No schema captured"
                        description="Discover the source or run a profile to inspect columns and types."
                      />
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full min-w-[560px] text-left text-[13px]">
                        <thead>
                          <tr className="border-y border-line bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                            <th className="px-5 py-2.5">#</th>
                            <th className="px-3 py-2.5">Column</th>
                            <th className="px-3 py-2.5">Data type</th>
                            <th className="px-3 py-2.5">Category</th>
                            <th className="px-5 py-2.5">Nullable</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-line">
                          {columns.map((col, index) => (
                            <tr key={col.name} className="hover:bg-paper/60">
                              <td className="px-5 py-2.5 font-mono text-[11.5px] text-muted">
                                {col.ordinal_position || index + 1}
                              </td>
                              <td className="px-3 py-2.5 font-mono text-[12.5px] font-medium text-ink">
                                {col.name}
                              </td>
                              <td className="px-3 py-2.5 font-mono text-[12px] text-ink-soft">
                                {col.data_type}
                              </td>
                              <td className="px-3 py-2.5">
                                <Badge variant="outline" size="sm">
                                  {col.type_category}
                                </Badge>
                              </td>
                              <td className="px-5 py-2.5 text-[12.5px] text-ink-soft">
                                {col.is_nullable ? 'Yes' : 'No'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <LineChart className="size-4 text-brand" /> Data profile
                  </CardTitle>
                  <CardDescription>
                    Aggregated at the source with SQL pushdown — row values never leave the source
                    system.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {latest && profileTable ? (
                    <div className="space-y-4">
                      <div className="grid gap-3 sm:grid-cols-4">
                        <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                          <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                            Rows
                          </div>
                          <div className="mt-1 font-mono text-xl font-semibold">
                            {formatNumber(latest.row_count)}
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                          <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                            Columns
                          </div>
                          <div className="mt-1 font-mono text-xl font-semibold">
                            {latest.column_count}
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                          <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                            Strategy
                          </div>
                          <div className="mt-1 flex items-center gap-2">
                            <Badge
                              variant={latest.is_exact ? 'ok' : 'warn'}
                              size="sm"
                              className="font-mono"
                            >
                              {latest.strategy}
                            </Badge>
                            <span className="text-[12px] text-muted">
                              {latest.is_exact
                                ? 'exact'
                                : `sample ${profileTable.sample_percent ?? '?'}%`}
                            </span>
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                          <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                            Runtime
                          </div>
                          <div className="mt-1 font-mono text-xl font-semibold">
                            {formatDurationFromMs(latest.duration_ms)}
                          </div>
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[12.5px] text-muted">
                        <span>Collected {formatDateTime(latest.created_at)}</span>
                        <Link
                          href={tabHref('profile')}
                          className="font-medium text-brand hover:underline"
                        >
                          Open full profile →
                        </Link>
                      </div>
                    </div>
                  ) : (
                    <EmptyState
                      compact
                      icon={<LineChart />}
                      title="No profile yet"
                      description="Run a full or sampled profile to capture row counts, null rates, distinct counts, distributions and freshness at the source."
                      action={<ProfileRunControl assetId={asset.id} disabled={!canRunProfile} />}
                    />
                  )}
                </CardContent>
              </Card>
            </div>

            <div className="space-y-5">
              <Card>
                <CardHeader className="flex-row items-start justify-between gap-3">
                  <CardTitle>Details</CardTitle>
                  {canWriteAssets ? <AssetMetadataForm asset={asset} /> : null}
                </CardHeader>
                <CardContent>
                  <KeyValueGrid
                    columns={1}
                    items={[
                      { label: 'Qualified name', value: asset.qualified_name, mono: true },
                      {
                        label: 'Source',
                        value: source ? `${source.name} · ${source.type}` : asset.data_source_id,
                      },
                      { label: 'Namespace', value: asset.namespace || '—', mono: true },
                      { label: 'Asset type', value: asset.asset_type },
                      { label: 'Owner', value: asset.owner ?? 'Unassigned' },
                      { label: 'Tags', value: asset.tags.length > 0 ? asset.tags.join(', ') : '—' },
                      {
                        label: 'Schema fingerprint',
                        value: (
                          <span className="font-mono text-[12px]">
                            {asset.schema_fingerprint
                              ? `${asset.schema_fingerprint.slice(0, 24)}…`
                              : '—'}
                          </span>
                        ),
                      },
                      {
                        label: 'Last discovered',
                        value: formatDateTime(asset.last_discovered_at),
                        mono: true,
                      },
                      {
                        label: 'Last successful validation',
                        value: asset.last_successful_check_at
                          ? formatDateTime(asset.last_successful_check_at)
                          : 'Never',
                        mono: true,
                      },
                      { label: 'Created', value: formatDateTime(asset.created_at), mono: true },
                    ]}
                  />
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="flex-row items-start justify-between gap-2">
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      <GitBranch className="size-4 text-brand" /> Lineage context
                    </CardTitle>
                    <CardDescription>
                      Recorded upstream and downstream relationships for this asset.
                    </CardDescription>
                  </div>
                  <Link
                    href={`/lineage?asset=${asset.id}`}
                    className={buttonVariants({ variant: 'outline', size: 'sm' })}
                  >
                    Explore <ArrowRight />
                  </Link>
                </CardHeader>
                <CardContent>
                  {lineageNodes.length <= 1 ? (
                    <p className="rounded-lg border border-dashed border-line-strong bg-paper px-3.5 py-3 text-[12.5px] leading-relaxed text-muted">
                      No lineage edges recorded yet. Send OpenLineage events or import dbt artifacts
                      from the Integrations page to connect this asset to jobs and downstream
                      datasets.
                    </p>
                  ) : (
                    <div className="space-y-3">
                      <div className="grid grid-cols-2 gap-3">
                        <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                          <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                            Upstream
                          </div>
                          <div className="mt-1 font-mono text-xl font-semibold">
                            {upstream.length}
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                          <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                            Downstream
                          </div>
                          <div className="mt-1 font-mono text-xl font-semibold">
                            {downstream.length}
                          </div>
                        </div>
                      </div>
                      <ul className="space-y-1.5">
                        {downstream.slice(0, 4).map((node) => (
                          <li
                            key={node.id}
                            className="flex items-center justify-between gap-2 rounded-lg border border-line bg-paper px-3 py-2 text-[12.5px]"
                          >
                            <span className="truncate font-mono text-ink">{node.name}</span>
                            <Badge variant={node.node_type === 'JOB' ? 'info' : 'brand'} size="sm">
                              {node.node_type}
                            </Badge>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        ) : null}

        {tab === 'profile' ? (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-surface px-4 py-3 shadow-card">
              <div>
                <div className="text-[13.5px] font-semibold text-ink">Profile explorer</div>
                <div className="text-[12.5px] text-muted">
                  Latest profile with exact / approximate labelling and per-column inspection.
                </div>
              </div>
              <div className="flex items-center gap-2">
                {latest ? (
                  <span className="hidden text-[12px] text-muted sm:inline">
                    Latest: {formatDateTime(latest.created_at)}
                  </span>
                ) : null}
                <ProfileRunControl assetId={asset.id} disabled={!canRunProfile} />
              </div>
            </div>
            {latest && profileTable ? (
              <Card>
                <CardContent className="pt-5">
                  <ProfileExplorer
                    table={profileTable}
                    isExact={latest.is_exact}
                    strategy={latest.strategy}
                    samplePercent={profileTable.sample_percent}
                    durationMs={latest.duration_ms}
                    connector={profileTable.connector}
                    notes={profileTable.notes ?? []}
                    sizeBytes={profileTable.size_bytes}
                  />
                </CardContent>
              </Card>
            ) : (
              <EmptyState
                icon={<LineChart />}
                title="No profile recorded for this asset"
                description="Profiles compute row counts, null percentages, distinct counts, numeric quantiles and histograms, string lengths and freshness metadata at the source."
                action={<ProfileRunControl assetId={asset.id} disabled={!canRunProfile} />}
              />
            )}
          </div>
        ) : null}

        {tab === 'contracts' ? (
          <Card>
            <CardHeader className="flex-row items-start justify-between gap-3">
              <div>
                <CardTitle>Contracts for this asset</CardTitle>
                <CardDescription>
                  Versioned YAML contracts validated by the deterministic check engine.
                </CardDescription>
              </div>
              {canWriteContracts ? (
                <Link
                  href={`/contracts/new?asset_id=${asset.id}`}
                  className={buttonVariants({ size: 'sm' })}
                >
                  <FileCheck2 /> New contract
                </Link>
              ) : null}
            </CardHeader>
            <CardContent>
              {contracts.length === 0 ? (
                <EmptyState
                  compact
                  icon={<FileCheck2 />}
                  title="No contract yet"
                  description="Create a contract to define expected schema, completeness, validity, freshness and volume rules for this asset."
                  action={
                    canWriteContracts ? (
                      <Link
                        href={`/contracts/new?asset_id=${asset.id}`}
                        className={buttonVariants({ size: 'sm' })}
                      >
                        Author contract
                      </Link>
                    ) : undefined
                  }
                />
              ) : (
                <ul className="divide-y divide-line">
                  {contracts.map((contract) => {
                    const spec = contract.current?.spec_json as
                      | { checks?: unknown[]; schedule?: { mode?: string; cron?: string } }
                      | undefined;
                    return (
                      <li
                        key={contract.id}
                        className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0"
                      >
                        <div className="min-w-0">
                          <Link
                            href={`/contracts/${contract.id}`}
                            className="text-[14px] font-semibold text-ink hover:text-brand"
                          >
                            {contract.name}
                          </Link>
                          <div className="mt-1 flex flex-wrap items-center gap-2 text-[12px] text-muted">
                            <StatusBadge status={contract.status} size="sm" />
                            <span className="font-mono">v{contract.current_version}</span>
                            <span>
                              · {spec?.checks?.length ?? contract.current?.checks?.length ?? 0}{' '}
                              checks
                            </span>
                            {spec?.schedule?.mode === 'datasentinel' ? (
                              <span className="font-mono">· cron {spec.schedule.cron}</span>
                            ) : (
                              <span>· orchestrator-driven</span>
                            )}
                            <span>· updated {formatDateTime(contract.updated_at)}</span>
                          </div>
                        </div>
                        <Link
                          href={`/contracts/${contract.id}`}
                          className={buttonVariants({ variant: 'outline', size: 'sm' })}
                        >
                          Open <ArrowRight />
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              )}
            </CardContent>
          </Card>
        ) : null}

        {tab === 'history' ? (
          <div className="grid gap-5 xl:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <LineChart className="size-4 text-brand" /> Profile history
                </CardTitle>
                <CardDescription>
                  Newest first. Sampled profiles are marked approximate.
                </CardDescription>
              </CardHeader>
              <CardContent className="px-0 pb-0">
                {profiles.length === 0 ? (
                  <div className="px-5 pb-5">
                    <EmptyState compact icon={<History />} title="No profiles yet" />
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[560px] text-left text-[13px]">
                      <thead>
                        <tr className="border-y border-line bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                          <th className="px-5 py-2.5">Collected</th>
                          <th className="px-3 py-2.5">Strategy</th>
                          <th className="px-3 py-2.5 text-right">Rows</th>
                          <th className="px-3 py-2.5 text-right">Cols</th>
                          <th className="px-3 py-2.5 text-right">Runtime</th>
                          <th className="px-5 py-2.5">Run</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {profiles.map((p) => (
                          <tr key={p.id} className="hover:bg-paper/60">
                            <td className="whitespace-nowrap px-5 py-2.5 font-mono text-[12px] text-ink-soft">
                              {formatDateTime(p.created_at)}
                            </td>
                            <td className="px-3 py-2.5">
                              <Badge
                                variant={p.is_exact ? 'ok' : 'warn'}
                                size="sm"
                                className="font-mono"
                              >
                                {p.strategy}
                              </Badge>
                            </td>
                            <td className="px-3 py-2.5 text-right font-mono text-[12px]">
                              {formatNumber(p.row_count)}
                            </td>
                            <td className="px-3 py-2.5 text-right font-mono text-[12px]">
                              {p.column_count}
                            </td>
                            <td className="px-3 py-2.5 text-right font-mono text-[12px] text-ink-soft">
                              {formatDurationFromMs(p.duration_ms)}
                            </td>
                            <td className="px-5 py-2.5 font-mono text-[12px]">
                              {p.run_id ? (
                                <Link
                                  href={`/runs/${p.run_id}`}
                                  className="text-brand hover:underline"
                                >
                                  {shortId(p.run_id, 10)}
                                </Link>
                              ) : (
                                '—'
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Fingerprint className="size-4 text-brand" /> Schema snapshots
                </CardTitle>
                <CardDescription>
                  A new snapshot is stored only when the schema fingerprint changes.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {snapshots.length === 0 ? (
                  <EmptyState compact icon={<Fingerprint />} title="No schema snapshots" />
                ) : (
                  <ul className="space-y-2.5">
                    {snapshots.map((snapshot) => {
                      const snap = snapshot.schema_json as unknown as SchemaSnapshotJson;
                      return (
                        <li key={snapshot.id} className="rounded-lg border border-line bg-paper">
                          <details className="group">
                            <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-3.5 py-3">
                              <div className="min-w-0">
                                <div className="font-mono text-[12px] text-ink">
                                  {snapshot.fingerprint.slice(0, 20)}…
                                </div>
                                <div className="mt-0.5 text-[11.5px] text-muted">
                                  {formatDateTime(snapshot.observed_at)} ·{' '}
                                  {(snap.columns ?? []).length} columns
                                </div>
                              </div>
                              <Badge variant="outline" size="sm">
                                {(snap.columns ?? []).length} cols
                              </Badge>
                            </summary>
                            <div className="border-t border-line px-3.5 py-2.5">
                              <div className="flex flex-wrap gap-1.5">
                                {(snap.columns ?? []).map((col) => (
                                  <span
                                    key={col.name}
                                    className="rounded-md border border-line bg-surface px-2 py-1 font-mono text-[11px] text-ink-soft"
                                  >
                                    {col.name} <span className="text-muted">{col.data_type}</span>
                                  </span>
                                ))}
                              </div>
                            </div>
                          </details>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        ) : null}

        {tab === 'baselines' ? (
          <Card>
            <CardHeader>
              <CardTitle>Anomaly baselines</CardTitle>
              <CardDescription>
                Baseline state is persisted per asset and metric when anomaly checks run. Alerts
                only fire after the configured warm-up history exists.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {baselines.length === 0 ? (
                <EmptyState
                  compact
                  icon={<LineChart />}
                  title="No baselines yet"
                  description="Add a row_count_anomaly or null_rate_anomaly check to a contract and run it several times. The rolling median/MAD baseline is shown here once observations accumulate."
                />
              ) : (
                <div className="overflow-x-auto rounded-xl border border-line bg-paper">
                  <table className="w-full min-w-[760px] text-left text-[13px]">
                    <thead className="bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                      <tr>
                        <th className="px-4 py-2.5">Metric</th>
                        <th className="px-3 py-2.5">Strategy</th>
                        <th className="px-3 py-2.5 text-right">Baseline</th>
                        <th className="px-3 py-2.5 text-right">Sensitivity</th>
                        <th className="px-3 py-2.5 text-right">Window</th>
                        <th className="px-3 py-2.5">Version</th>
                        <th className="px-4 py-2.5">Updated</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {baselines.map((b) => {
                        const snap = b.snapshot_json as Record<string, unknown>;
                        return (
                          <tr key={b.id}>
                            <td className="px-4 py-3 font-mono text-[12.5px] font-medium text-ink">
                              {b.metric_key}
                            </td>
                            <td className="px-3 py-3">
                              <Badge variant="outline" size="sm" className="font-mono">
                                {b.strategy}
                              </Badge>
                            </td>
                            <td className="px-3 py-3 text-right font-mono text-[12.5px]">
                              {snap.baseline === null || snap.baseline === undefined
                                ? '—'
                                : String(snap.baseline)}
                            </td>
                            <td className="px-3 py-3 text-right font-mono text-[12.5px]">
                              {snap.threshold === undefined ? '—' : String(snap.threshold)}
                            </td>
                            <td className="px-3 py-3 text-right font-mono text-[12.5px]">
                              {snap.window_size === undefined ? '—' : String(snap.window_size)}
                            </td>
                            <td className="px-3 py-3 font-mono text-[11.5px] text-muted">
                              {b.version}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-[12px] text-ink-soft">
                              {formatDateTime(b.updated_at)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </CardContent>
          </Card>
        ) : null}
      </div>
    </div>
  );
}
