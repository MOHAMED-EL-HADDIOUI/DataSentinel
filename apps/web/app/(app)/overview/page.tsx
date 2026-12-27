import type { Metadata } from 'next';
import Link from 'next/link';
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  CircleCheck,
  Database,
  FilePlus2,
  GitBranch,
  ShieldAlert,
  Siren,
} from 'lucide-react';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { StatusBadge } from '@/components/status-badge';
import { buttonVariants } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  SectionLabel,
} from '@/components/ui/card';
import { EmptyState } from '@/components/empty-state';
import { ChecksTimelineChart, ChecksTimelineLegend } from '@/features/overview/checks-chart';
import type { AssetOut, OverviewResponse } from '@/lib/api/types';
import { serverGet } from '@/lib/api/server';
import {
  formatDateTime,
  formatNumber,
  formatRunDuration,
  formatShortDateTime,
  humanize,
  shortId,
} from '@/lib/format';
import { cn } from '@/lib/utils';

export const metadata: Metadata = { title: 'Overview' };

const SEVERITY_ORDER = ['CRITICAL', 'ERROR', 'WARNING', 'INFO'] as const;

export default async function OverviewPage() {
  const [overview, assetsPage] = await Promise.all([
    serverGet<OverviewResponse>('/api/v1/overview'),
    serverGet<{ items: AssetOut[] }>('/api/v1/assets?limit=200&sort=name'),
  ]);
  const assetNames = new Map(assetsPage.items.map((a) => [a.id, a.qualified_name]));
  const {
    assets,
    incidents,
    check_timeline: timeline,
    stale_assets: staleAssets,
    recent_runs: recentRuns,
  } = overview;
  const openIncidents = incidents.open_total;
  const totalAssets = assets.total;
  const pct = (n: number) => (totalAssets > 0 ? Math.round((n / totalAssets) * 100) : 0);
  const statusLabel =
    totalAssets === 0
      ? 'No assets monitored yet'
      : assets.critical > 0
        ? 'Attention needed on monitored assets'
        : assets.warning > 0
          ? 'A few signals need a look'
          : 'All monitored assets are healthy';
  const hasTimelineData = timeline.some((d) => d.passed + d.failed + d.errors + d.skipped > 0);
  const healthyPct = pct(assets.healthy);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Control room"
        title="Data health overview"
        description="Live signals from your connected sources, contracts and baselines — computed from persisted runs, never demo data."
        actions={
          <>
            <RefreshButton />
            <Link href="/contracts" className={buttonVariants({ variant: 'default', size: 'sm' })}>
              <FilePlus2 />
              Contracts &amp; checks
            </Link>
          </>
        }
      />

      {/* Hero band */}
      <section className="dark-grid relative overflow-hidden rounded-2xl bg-sidebar text-sidebar-ink">
        <div className="grid gap-8 p-6 lg:grid-cols-[1.15fr_1fr] lg:p-8">
          <div className="flex flex-col justify-between gap-6">
            <div className="space-y-3">
              <div className="inline-flex items-center gap-2 rounded-full border border-sidebar-line bg-sidebar-raised/70 px-3 py-1 text-[11px] font-medium uppercase tracking-[0.16em] text-[#5eead4]">
                <span className="size-1.5 rounded-full bg-[#5eead4]" aria-hidden />
                Workspace health
              </div>
              <h2 className="text-balance text-2xl font-semibold leading-tight tracking-tight text-white lg:text-[30px]">
                {statusLabel}
              </h2>
              <p className="max-w-xl text-sm leading-relaxed text-sidebar-muted">
                {totalAssets === 0
                  ? 'Register a data source and run discovery to start profiling assets and validating contracts.'
                  : `${formatNumber(assets.healthy)} of ${formatNumber(totalAssets)} assets are healthy. ${incidents.open_total} open incident${incidents.open_total === 1 ? '' : 's'} across ${overview.contracts_count} contract${overview.contracts_count === 1 ? '' : 's'}.`}
              </p>
            </div>
            <div>
              <div className="mb-2 flex items-center justify-between text-[12px] text-sidebar-muted">
                <span>Asset health distribution</span>
                <span className="font-mono">{healthyPct}% healthy</span>
              </div>
              <div
                className="flex h-2.5 w-full overflow-hidden rounded-full bg-sidebar-raised"
                aria-hidden
              >
                <span className="bg-[#2dd4bf]" style={{ width: `${pct(assets.healthy)}%` }} />
                <span className="bg-[#f59e0b]" style={{ width: `${pct(assets.warning)}%` }} />
                <span className="bg-[#f87171]" style={{ width: `${pct(assets.critical)}%` }} />
                <span className="bg-[#64748b]" style={{ width: `${pct(assets.unknown)}%` }} />
              </div>
              <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1.5 text-[12px] text-sidebar-ink/85">
                <span>
                  <span className="mr-1.5 inline-block size-2 rounded-full bg-[#2dd4bf]" />
                  Healthy {assets.healthy}
                </span>
                <span>
                  <span className="mr-1.5 inline-block size-2 rounded-full bg-[#f59e0b]" />
                  Warning {assets.warning}
                </span>
                <span>
                  <span className="mr-1.5 inline-block size-2 rounded-full bg-[#f87171]" />
                  Critical {assets.critical}
                </span>
                <span>
                  <span className="mr-1.5 inline-block size-2 rounded-full bg-[#64748b]" />
                  Unknown {assets.unknown}
                </span>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 self-stretch">
            <div className="flex flex-col justify-between rounded-xl border border-sidebar-line bg-sidebar-raised/60 p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-[0.14em] text-sidebar-muted">
                Assets <Database className="size-3.5" />
              </div>
              <div className="mt-4">
                <div className="font-mono text-3xl font-semibold tracking-tight text-white">
                  {formatNumber(totalAssets)}
                </div>
                <div className="mt-1 text-[12px] text-sidebar-muted">
                  {overview.sources_count} source{overview.sources_count === 1 ? '' : 's'} connected
                </div>
              </div>
            </div>
            <div className="flex flex-col justify-between rounded-xl border border-sidebar-line bg-sidebar-raised/60 p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-[0.14em] text-sidebar-muted">
                Healthy <CircleCheck className="size-3.5" />
              </div>
              <div className="mt-4">
                <div className="font-mono text-3xl font-semibold tracking-tight text-[#5eead4]">
                  {formatNumber(assets.healthy)}
                </div>
                <div className="mt-1 text-[12px] text-sidebar-muted">
                  {healthyPct}% of catalogue
                </div>
              </div>
            </div>
            <div className="flex flex-col justify-between rounded-xl border border-sidebar-line bg-sidebar-raised/60 p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-[0.14em] text-sidebar-muted">
                Open incidents <Siren className="size-3.5" />
              </div>
              <div className="mt-4">
                <div
                  className={cn(
                    'font-mono text-3xl font-semibold tracking-tight',
                    openIncidents > 0 ? 'text-[#fca5a5]' : 'text-white',
                  )}
                >
                  {formatNumber(openIncidents)}
                </div>
                <div className="mt-1 text-[12px] text-sidebar-muted">
                  {incidents.acknowledged_total} acknowledged
                </div>
              </div>
            </div>
            <div className="flex flex-col justify-between rounded-xl border border-sidebar-line bg-sidebar-raised/60 p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-[0.14em] text-sidebar-muted">
                Resolved · 7d <Activity className="size-3.5" />
              </div>
              <div className="mt-4">
                <div className="font-mono text-3xl font-semibold tracking-tight text-white">
                  {formatNumber(incidents.resolved_7d)}
                </div>
                <div className="mt-1 text-[12px] text-sidebar-muted">
                  {overview.contracts_count} contract{overview.contracts_count === 1 ? '' : 's'}{' '}
                  active
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Timeline + active incidents */}
      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div>
              <CardTitle>Check outcomes · last 14 days</CardTitle>
              <CardDescription>
                Every deterministic check result recorded by validation runs, grouped by UTC day.
              </CardDescription>
            </div>
            <ChecksTimelineLegend />
          </CardHeader>
          <CardContent>
            {hasTimelineData ? (
              <ChecksTimelineChart data={timeline} />
            ) : (
              <EmptyState
                compact
                icon={<Activity />}
                title="No check results yet"
                description="Create a contract for a discovered asset and run it. Results and failures will appear here over time."
                action={
                  <Link href="/contracts" className={buttonVariants({ size: 'sm' })}>
                    Go to contracts
                    <ArrowRight />
                  </Link>
                }
              />
            )}
          </CardContent>
        </Card>

        <Card className="flex flex-col">
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div>
              <CardTitle>Active incidents</CardTitle>
              <CardDescription>Open and acknowledged failures by severity.</CardDescription>
            </div>
            <Link href="/incidents" className={buttonVariants({ variant: 'outline', size: 'sm' })}>
              View all
              <ArrowUpRight />
            </Link>
          </CardHeader>
          <CardContent className="flex-1">
            {openIncidents + incidents.acknowledged_total === 0 ? (
              <EmptyState
                compact
                icon={<CircleCheck />}
                title="No active incidents"
                description="When a check crosses its alert condition, an incident opens here with evidence and notification history."
              />
            ) : (
              <div className="space-y-5">
                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded-xl border border-line bg-paper px-4 py-3">
                    <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">
                      Open
                    </div>
                    <div className="mt-1 font-mono text-2xl font-semibold text-ink">
                      {openIncidents}
                    </div>
                  </div>
                  <div className="rounded-xl border border-line bg-paper px-4 py-3">
                    <div className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">
                      Acknowledged
                    </div>
                    <div className="mt-1 font-mono text-2xl font-semibold text-ink">
                      {incidents.acknowledged_total}
                    </div>
                  </div>
                </div>
                <div className="space-y-2.5">
                  <SectionLabel>Open by severity</SectionLabel>
                  {SEVERITY_ORDER.map((severity) => {
                    const count = incidents.open_by_severity[severity] ?? 0;
                    const ack = incidents.acknowledged_by_severity[severity] ?? 0;
                    if (count + ack === 0) return null;
                    return (
                      <Link
                        key={severity}
                        href={`/incidents?severity=${severity}&state=OPEN`}
                        className="flex items-center justify-between rounded-lg border border-line bg-paper px-3.5 py-2.5 transition-colors hover:border-line-strong hover:bg-canvas/60"
                      >
                        <StatusBadge status={severity} />
                        <span className="flex items-center gap-3 font-mono text-sm text-ink">
                          {count} open
                          {ack > 0 ? <span className="text-muted">· {ack} ack</span> : null}
                          <ArrowRight className="size-3.5 text-muted" />
                        </span>
                      </Link>
                    );
                  })}
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Recent runs + side rail */}
      <div className="grid gap-5 xl:grid-cols-[1.55fr_1fr]">
        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div>
              <CardTitle>Recent runs</CardTitle>
              <CardDescription>
                Discovery, profiling and validation executions across all sources.
              </CardDescription>
            </div>
            <Link href="/runs" className={buttonVariants({ variant: 'outline', size: 'sm' })}>
              All runs
              <ArrowUpRight />
            </Link>
          </CardHeader>
          <CardContent className="px-0 pb-0">
            {recentRuns.length === 0 ? (
              <div className="px-5 pb-5">
                <EmptyState
                  compact
                  icon={<Activity />}
                  title="Nothing has run yet"
                  description="Run discovery on a data source to populate the catalogue and generate your first run."
                  action={
                    <Link href="/sources" className={buttonVariants({ size: 'sm' })}>
                      Connect a source
                      <ArrowRight />
                    </Link>
                  }
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[620px] text-left text-[13px]">
                  <thead>
                    <tr className="border-y border-line bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                      <th className="px-5 py-2.5">Run</th>
                      <th className="px-3 py-2.5">Kind</th>
                      <th className="px-3 py-2.5">Status</th>
                      <th className="px-3 py-2.5">Trigger</th>
                      <th className="px-3 py-2.5">Started</th>
                      <th className="px-5 py-2.5 text-right">Duration</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentRuns.map((run) => {
                      const target = run.asset_id ? assetNames.get(run.asset_id) : null;
                      const summary = run.summary_json ?? {};
                      return (
                        <tr
                          key={run.id}
                          className="border-b border-line last:border-b-0 hover:bg-paper/70"
                        >
                          <td className="px-5 py-3">
                            <Link href={`/runs/${run.id}`} className="group block">
                              <div className="font-mono text-[12px] text-ink group-hover:text-brand">
                                {shortId(run.id, 10)}
                              </div>
                              <div className="mt-0.5 max-w-[210px] truncate text-[12px] text-muted">
                                {target ??
                                  (run.kind === 'DISCOVERY' ? 'Asset discovery' : 'Workspace')}
                              </div>
                            </Link>
                          </td>
                          <td className="px-3 py-3">
                            <StatusBadge status={run.kind} size="sm" />
                          </td>
                          <td className="px-3 py-3">
                            <StatusBadge status={run.status} size="sm" />
                          </td>
                          <td className="px-3 py-3 text-[12px] text-muted">
                            {humanize(run.trigger_type)}
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-mono text-[12px] text-ink-soft">
                            {formatShortDateTime(run.started_at ?? run.queued_at)}
                          </td>
                          <td className="whitespace-nowrap px-5 py-3 text-right font-mono text-[12px] text-ink-soft">
                            {run.kind === 'VALIDATION' && typeof summary.failed === 'number'
                              ? `${summary.passed ?? 0}✓ ${summary.failed}✕`
                              : formatRunDuration(run.started_at, run.finished_at)}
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

        <div className="space-y-5">
          <Card>
            <CardHeader>
              <CardTitle>Needs validation</CardTitle>
              <CardDescription>
                Assets never validated or without a successful validation in 24 hours.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {staleAssets.length === 0 ? (
                <EmptyState
                  compact
                  icon={<CircleCheck />}
                  title="Everything is fresh"
                  description="Every discovered asset has been validated within the last 24 hours."
                />
              ) : (
                <ul className="divide-y divide-line">
                  {staleAssets.map((asset) => (
                    <li
                      key={asset.id}
                      className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                    >
                      <div className="min-w-0">
                        <Link
                          href={`/assets/${asset.id}`}
                          className="block truncate font-mono text-[12.5px] font-medium text-ink hover:text-brand"
                        >
                          {asset.qualified_name}
                        </Link>
                        <div className="mt-0.5 text-[11.5px] text-muted">
                          {asset.last_successful_check_at
                            ? `Last validated ${formatDateTime(asset.last_successful_check_at)}`
                            : 'Never validated'}
                        </div>
                      </div>
                      <StatusBadge status={asset.health_status} size="sm" />
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card className="bg-gradient-to-br from-surface to-brand-soft/40">
            <CardHeader>
              <CardTitle>Quick actions</CardTitle>
              <CardDescription>Common next steps for this workspace.</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-2">
              <Link
                href="/sources"
                className={cn(
                  buttonVariants({ variant: 'outline', size: 'sm' }),
                  'justify-between',
                )}
              >
                <span className="flex items-center gap-2">
                  <Database className="size-4 text-brand" /> Connect a data source
                </span>
                <ArrowRight className="text-muted" />
              </Link>
              <Link
                href="/contracts/new"
                className={cn(
                  buttonVariants({ variant: 'outline', size: 'sm' }),
                  'justify-between',
                )}
              >
                <span className="flex items-center gap-2">
                  <FilePlus2 className="size-4 text-brand" /> Author a data contract
                </span>
                <ArrowRight className="text-muted" />
              </Link>
              <Link
                href="/lineage"
                className={cn(
                  buttonVariants({ variant: 'outline', size: 'sm' }),
                  'justify-between',
                )}
              >
                <span className="flex items-center gap-2">
                  <GitBranch className="size-4 text-brand" /> Explore lineage
                </span>
                <ArrowRight className="text-muted" />
              </Link>
              {openIncidents > 0 ? (
                <Link
                  href="/incidents?state=OPEN"
                  className={cn(
                    buttonVariants({ variant: 'destructive-outline', size: 'sm' }),
                    'justify-between',
                  )}
                >
                  <span className="flex items-center gap-2">
                    <ShieldAlert className="size-4" /> Triage {openIncidents} open incident
                    {openIncidents === 1 ? '' : 's'}
                  </span>
                  <ArrowRight />
                </Link>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
