import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CircleCheck,
  Clock,
  FileCheck2,
  History,
  ListChecks,
} from 'lucide-react';
import { AutoRefresh } from '@/components/auto-refresh';
import { CancelRunButton } from '@/components/cancel-run-button';
import { EmptyState } from '@/components/empty-state';
import { FlatEvidence, JsonBlock, KeyValueGrid } from '@/components/json-block';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { StatusBadge, StatusBadge as Badge2 } from '@/components/status-badge';
import { Badge } from '@/components/ui/badge';
import { buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { getMe, serverGet, ServerApiError } from '@/lib/api/server';
import type { AssetOut, CheckResultOut, ContractOut, RunOut } from '@/lib/api/types';
import {
  formatDateTime,
  formatDurationFromMs,
  formatMetric,
  formatNumber,
  formatRunDuration,
  humanize,
} from '@/lib/format';
import { can } from '@/lib/permissions';
import { cn } from '@/lib/utils';

type PageProps = { params: Promise<{ id: string }> };

const KIND_LABEL: Record<string, string> = {
  VALIDATION: 'Contract validation',
  PROFILE: 'Asset profile',
  DISCOVERY: 'Asset discovery',
};

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { id } = await params;
  return { title: `Run ${id.slice(0, 8)}` };
}

export default async function RunDetailPage({ params }: PageProps) {
  const { id: runId } = await params;
  const [me, run] = await Promise.all([
    getMe(),
    serverGet<RunOut>(`/api/v1/runs/${runId}`).catch((error) => {
      if (error instanceof ServerApiError && error.status === 404) notFound();
      throw error;
    }),
  ]);
  const [resultsResp, asset, contract] = await Promise.all([
    serverGet<{ items: CheckResultOut[] }>(`/api/v1/runs/${runId}/results`),
    run.asset_id
      ? serverGet<AssetOut>(`/api/v1/assets/${run.asset_id}`).catch(() => null)
      : Promise.resolve(null),
    (run.params_json as { contract_id?: string } | null)?.contract_id
      ? serverGet<ContractOut>(
          `/api/v1/contracts/${(run.params_json as { contract_id?: string }).contract_id}`,
        ).catch(() => null)
      : Promise.resolve(null),
  ]);
  const results = resultsResp.items;
  const summary = run.summary_json ?? {};
  const active = run.status === 'QUEUED' || run.status === 'RUNNING';
  const canCancel = can(me.permissions, 'runs:cancel') && active;
  const runParams = run.params_json ?? {};
  const profileOptions = (runParams.options ?? null) as Record<string, unknown> | null;
  const failureCount = typeof summary.failed === 'number' ? summary.failed : 0;
  const errorCount = typeof summary.errors === 'number' ? summary.errors : 0;

  return (
    <div>
      <AutoRefresh active={active} />
      <div className="mb-4">
        <Link
          href="/runs"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-muted hover:text-ink"
        >
          <ArrowLeft className="size-3.5" /> All runs
        </Link>
      </div>
      <PageHeader
        eyebrow={`Run · ${KIND_LABEL[run.kind] ?? run.kind}`}
        title={
          <span className="font-mono text-[24px] sm:text-[26px]">Run {run.id.slice(0, 18)}</span>
        }
        description={
          asset
            ? `Executed against ${asset.qualified_name}${contract ? ` using contract ${contract.name}` : ''}.`
            : run.kind === 'DISCOVERY'
              ? 'Discovers tables, views and files for a registered data source.'
              : 'Execution details, timing and evidence.'
        }
        actions={
          <>
            <RefreshButton />
            {canCancel ? <CancelRunButton runId={run.id} size="sm" /> : null}
            {run.kind === 'VALIDATION' && contract ? (
              <Link
                href={`/contracts/${contract.id}`}
                className={buttonVariants({ variant: 'outline', size: 'sm' })}
              >
                <FileCheck2 /> Open contract
              </Link>
            ) : null}
          </>
        }
      />
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <StatusBadge status={run.status} />
        <StatusBadge status={run.kind} />
        <Badge variant="outline" className="font-mono">
          {humanize(run.trigger_type)}
        </Badge>
        {run.contract_version_id && contract ? (
          <Badge variant="outline" className="font-mono">
            v{contract.current_version}
          </Badge>
        ) : null}
        {active ? (
          <span className="text-[12.5px] text-muted">Auto-refreshing while the run is active…</span>
        ) : null}
      </div>

      {run.error_code || run.error_message ? (
        <div className="mb-5 flex items-start gap-3 rounded-xl border border-[#efc0ba] bg-danger-soft px-4 py-3.5 text-danger">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <div>
            <div className="text-[13.5px] font-semibold">
              Run {run.status.toLowerCase().replace('_', ' ')} · {run.error_code}
            </div>
            <div className="mt-0.5 text-[13px] leading-relaxed text-ink">{run.error_message}</div>
          </div>
        </div>
      ) : null}

      {/* Progress steps */}
      <Card className="mb-5">
        <CardContent className="grid gap-4 pt-5 sm:grid-cols-3">
          <Step
            index={1}
            title="Queued"
            detail={formatDateTime(run.queued_at)}
            done={Boolean(run.queued_at)}
          />
          <Step
            index={2}
            title="Started"
            detail={
              run.started_at
                ? formatDateTime(run.started_at)
                : active
                  ? 'Waiting for a worker…'
                  : '—'
            }
            done={Boolean(run.started_at)}
            active={run.status === 'RUNNING'}
          />
          <Step
            index={3}
            title="Finished"
            detail={
              run.finished_at
                ? `${formatDateTime(run.finished_at)} · ${formatRunDuration(run.started_at, run.finished_at)}`
                : active
                  ? 'In progress'
                  : '—'
            }
            done={Boolean(run.finished_at)}
            active={active}
          />
        </CardContent>
      </Card>

      <div className="mb-5 grid gap-5 xl:grid-cols-[1.4fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>Execution details</CardTitle>
            <CardDescription>
              Durable state, retry accounting and timing recorded by the worker.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <KeyValueGrid
              columns={2}
              items={[
                {
                  label: 'Run ID',
                  value: <span className="break-all font-mono text-[12px]">{run.id}</span>,
                },
                { label: 'Status', value: <StatusBadge status={run.status} size="sm" /> },
                { label: 'Kind', value: KIND_LABEL[run.kind] ?? run.kind },
                { label: 'Trigger', value: humanize(run.trigger_type) },
                {
                  label: 'Asset',
                  value: asset ? (
                    <Link
                      href={`/assets/${asset.id}`}
                      className="font-mono text-[12px] text-brand hover:underline"
                    >
                      {asset.qualified_name}
                    </Link>
                  ) : (
                    '—'
                  ),
                },
                {
                  label: 'Contract',
                  value: contract ? (
                    <Link href={`/contracts/${contract.id}`} className="text-brand hover:underline">
                      {contract.name}
                    </Link>
                  ) : (
                    '—'
                  ),
                },
                {
                  label: 'Attempts',
                  value: (
                    <span className="font-mono">
                      {run.attempt_count + 1} / {run.max_attempts}
                    </span>
                  ),
                },
                { label: 'Cancel requested', value: run.cancel_requested ? 'Yes' : 'No' },
                { label: 'Queued at', value: formatDateTime(run.queued_at), mono: true },
                {
                  label: 'Started at',
                  value: run.started_at ? formatDateTime(run.started_at) : '—',
                  mono: true,
                },
                {
                  label: 'Finished at',
                  value: run.finished_at ? formatDateTime(run.finished_at) : '—',
                  mono: true,
                },
                {
                  label: 'Last heartbeat',
                  value: run.heartbeat_at ? formatDateTime(run.heartbeat_at) : '—',
                  mono: true,
                },
              ]}
            />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Outcome</CardTitle>
            <CardDescription>
              {run.kind === 'VALIDATION'
                ? 'Pass/fail is decided only by deterministic checks; incidents are created for failures.'
                : 'Summary persisted by the worker at completion.'}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {run.kind === 'VALIDATION' && run.status === 'SUCCEEDED' ? (
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <SummaryTile label="Passed" value={String(summary.passed ?? 0)} tone="ok" />
                  <SummaryTile
                    label="Failed"
                    value={String(failureCount)}
                    tone={failureCount > 0 ? 'danger' : 'neutral'}
                  />
                  <SummaryTile
                    label="Errors"
                    value={String(errorCount)}
                    tone={errorCount > 0 ? 'warn' : 'neutral'}
                  />
                  <SummaryTile
                    label="Skipped"
                    value={String(summary.skipped ?? 0)}
                    tone="neutral"
                  />
                </div>
                {failureCount + errorCount > 0 ? (
                  <Link
                    href="/incidents?state=OPEN"
                    className={cn(
                      buttonVariants({ variant: 'destructive-outline', size: 'sm' }),
                      'w-full',
                    )}
                  >
                    <AlertTriangle /> Review open incidents <ArrowRight />
                  </Link>
                ) : (
                  <div className="flex items-center gap-2 rounded-lg border border-[#b9e0d9] bg-ok-soft px-3.5 py-2.5 text-[13px] text-ok">
                    <CircleCheck className="size-4" /> All enabled checks passed.
                  </div>
                )}
              </div>
            ) : null}

            {run.kind === 'PROFILE' && run.status === 'SUCCEEDED' ? (
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <SummaryTile
                    label="Rows"
                    value={formatNumber(Number(summary.row_count ?? 0))}
                    tone="neutral"
                  />
                  <SummaryTile
                    label="Columns"
                    value={String(summary.column_count ?? 0)}
                    tone="neutral"
                  />
                  <SummaryTile
                    label="Strategy"
                    value={String(summary.strategy ?? 'FULL')}
                    tone={summary.is_exact === false ? 'warn' : 'ok'}
                  />
                  <SummaryTile
                    label="Runtime"
                    value={formatDurationFromMs(Number(summary.duration_ms ?? 0))}
                    tone="neutral"
                  />
                </div>
                {asset ? (
                  <Link
                    href={`/assets/${asset.id}?tab=profile`}
                    className={cn(buttonVariants({ variant: 'outline', size: 'sm' }), 'w-full')}
                  >
                    Open profile explorer <ArrowRight />
                  </Link>
                ) : null}
              </div>
            ) : null}

            {run.kind === 'DISCOVERY' && run.status === 'SUCCEEDED' ? (
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <SummaryTile
                    label="Discovered"
                    value={String(summary.discovered ?? 0)}
                    tone="neutral"
                  />
                  <SummaryTile label="Created" value={String(summary.created ?? 0)} tone="ok" />
                  <SummaryTile
                    label="Updated"
                    value={String(summary.updated ?? 0)}
                    tone="neutral"
                  />
                  <SummaryTile
                    label="Schema changes"
                    value={String(summary.schema_changes ?? 0)}
                    tone={Number(summary.schema_changes ?? 0) > 0 ? 'warn' : 'neutral'}
                  />
                </div>
                <Link
                  href="/assets"
                  className={cn(buttonVariants({ variant: 'outline', size: 'sm' }), 'w-full')}
                >
                  Browse assets <ArrowRight />
                </Link>
              </div>
            ) : null}

            {active ||
            run.status === 'SUCCEEDED' ||
            (run.kind === 'VALIDATION' && results.length > 0) ? null : (
              <p className="text-[13px] text-muted">No summary is available for this run state.</p>
            )}

            {run.kind === 'PROFILE' && profileOptions ? (
              <div className="mt-4 rounded-lg border border-line bg-paper px-3.5 py-3">
                <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                  Profile options
                </div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  <Badge variant="outline" size="sm" className="font-mono">
                    strategy {String(profileOptions.strategy ?? 'FULL')}
                  </Badge>
                  {profileOptions.strategy === 'SAMPLE' ? (
                    <Badge variant="warn" size="sm" className="font-mono">
                      sample {String(profileOptions.sample_percent ?? 10)}%
                    </Badge>
                  ) : null}
                  {profileOptions.include_top_values ? (
                    <Badge variant="warn" size="sm">
                      top values enabled
                    </Badge>
                  ) : null}
                  {Array.isArray(profileOptions.excluded_columns) &&
                  profileOptions.excluded_columns.length > 0 ? (
                    <Badge variant="neutral" size="sm" className="font-mono">
                      excluded: {(profileOptions.excluded_columns as string[]).join(', ')}
                    </Badge>
                  ) : null}
                </div>
              </div>
            ) : null}
            {typeof runParams.scheduled_for === 'string' ? (
              <p className="mt-4 text-[12px] text-muted">
                Scheduled for <span className="font-mono">{String(runParams.scheduled_for)}</span>
              </p>
            ) : null}
          </CardContent>
        </Card>
      </div>

      {run.kind === 'VALIDATION' ? (
        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2">
                <ListChecks className="size-4 text-brand" /> Check results
              </CardTitle>
              <CardDescription>
                Every result stores the rule, status, observed aggregate, expected threshold and
                duration. Expand a row for evidence.
              </CardDescription>
            </div>
            <Badge variant="outline" className="font-mono">
              {results.length} checks
            </Badge>
          </CardHeader>
          <CardContent className="px-0 pb-0">
            {results.length === 0 ? (
              <div className="px-5 pb-5">
                <EmptyState
                  compact
                  icon={<Clock />}
                  title={active ? 'Waiting for the worker' : 'No check results recorded'}
                  description={
                    active
                      ? 'Results appear here as soon as the worker finishes executing the checks. The page refreshes automatically.'
                      : 'The run did not execute any checks (it may have been cancelled or failed before execution).'
                  }
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[900px] text-left text-[13px]">
                  <thead>
                    <tr className="border-y border-line bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                      <th className="px-5 py-2.5">Status</th>
                      <th className="px-3 py-2.5">Severity</th>
                      <th className="px-3 py-2.5">Check</th>
                      <th className="px-3 py-2.5">Message</th>
                      <th className="px-3 py-2.5 text-right">Duration</th>
                      <th className="px-5 py-2.5">Evidence</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {results.map((result) => (
                      <tr key={result.id} className="align-top hover:bg-paper/60">
                        <td className="px-5 py-3.5">
                          <Badge2 status={result.status} size="sm" />
                        </td>
                        <td className="px-3 py-3.5">
                          <StatusBadge status={result.severity} size="sm" />
                        </td>
                        <td className="px-3 py-3.5">
                          <div className="font-mono text-[12.5px] font-medium text-ink">
                            {result.check_key}
                          </div>
                          <div className="mt-0.5 text-[11.5px] text-muted">
                            {result.name ?? result.rule_type}
                          </div>
                          <Badge variant="outline" size="sm" className="mt-1.5 font-mono">
                            {result.rule_type}
                          </Badge>
                        </td>
                        <td className="max-w-[360px] px-3 py-3.5">
                          <p className="text-[12.5px] leading-relaxed text-ink">
                            {result.message ?? '—'}
                          </p>
                          {result.error_code ? (
                            <div className="mt-1.5">
                              <Badge variant="warn" size="sm" className="font-mono">
                                {result.error_code}
                              </Badge>
                            </div>
                          ) : null}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3.5 text-right font-mono text-[12px] text-ink-soft">
                          {formatDurationFromMs(result.duration_ms)}
                        </td>
                        <td className="px-5 py-3.5">
                          <details className="group">
                            <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 rounded-md border border-line bg-paper px-2.5 py-1 text-[12px] font-medium text-ink-soft transition-colors hover:border-line-strong hover:text-ink">
                              <History className="size-3.5" /> Observed / expected
                            </summary>
                            <div className="mt-2 w-[min(74vw,520px)] space-y-2.5">
                              <div>
                                <div className="mb-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                                  Observed (aggregate)
                                </div>
                                <FlatEvidence data={result.observed_json} />
                              </div>
                              <div>
                                <div className="mb-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                                  Expected
                                </div>
                                <JsonBlock value={result.expected_json} maxHeight="max-h-48" />
                              </div>
                            </div>
                          </details>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>
      ) : null}

      {run.kind === 'VALIDATION' && Object.keys(summary).length > 0 && results.length > 0 ? (
        <div className="mt-5">
          <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
            Persisted run summary
          </div>
          <JsonBlock value={summary} maxHeight="max-h-64" />
        </div>
      ) : null}
      <p className="mt-4 text-[11.5px] text-muted">
        Duration values in tiles: {formatMetric(summary.duration_ms ?? 0)} ms
      </p>
    </div>
  );
}

function Step({
  index,
  title,
  detail,
  done,
  active,
}: {
  index: number;
  title: string;
  detail: string;
  done: boolean;
  active?: boolean;
}) {
  return (
    <div className="flex items-start gap-3">
      <div
        className={cn(
          'flex size-7 shrink-0 items-center justify-center rounded-full border font-mono text-[11px] font-semibold',
          done
            ? 'border-brand bg-brand text-white'
            : active
              ? 'border-brand bg-brand-soft text-brand'
              : 'border-line-strong bg-surface text-muted',
        )}
      >
        {index}
      </div>
      <div className="min-w-0">
        <div className="text-[13px] font-semibold text-ink">
          {title}{' '}
          {active && !done ? (
            <span className="ml-1.5 inline-block size-1.5 animate-pulse-dot rounded-full bg-brand align-middle" />
          ) : null}
        </div>
        <div className="mt-0.5 font-mono text-[11.5px] text-muted">{detail}</div>
      </div>
    </div>
  );
}

function SummaryTile({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone: 'ok' | 'danger' | 'warn' | 'neutral';
}) {
  return (
    <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
      <div className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
        {label}
      </div>
      <div
        className={cn(
          'mt-1 font-mono text-xl font-semibold',
          tone === 'ok' && 'text-ok',
          tone === 'danger' && 'text-danger',
          tone === 'warn' && 'text-warn',
          tone === 'neutral' && 'text-ink',
        )}
      >
        {value}
      </div>
    </div>
  );
}
