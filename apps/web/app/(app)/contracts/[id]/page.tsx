import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import {
  ArrowLeft,
  ArrowRight,
  CalendarClock,
  FileCode2,
  History,
  ListChecks,
  PencilLine,
  PlayCircle,
} from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { LinkTabs } from '@/components/link-tabs';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { StatusBadge } from '@/components/status-badge';
import { TriggerRunButton } from '@/components/trigger-run-button';
import { Badge } from '@/components/ui/badge';
import { buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { YamlBlock } from '@/components/yaml-editor';
import { ContractEditPanel } from '@/features/contracts/contract-edit-panel';
import { ContractStatusToggle } from '@/features/contracts/contract-status-toggle';
import { getMe, serverGet, ServerApiError } from '@/lib/api/server';
import type {
  AssetOut,
  ContractOut,
  ContractSpecJson,
  ContractVersionOut,
  RunOut,
} from '@/lib/api/types';
import { checkParamsSummary, ruleDescription, ruleLabel } from '@/lib/checks';
import { formatDateTime, formatRunDuration, humanize, shortId } from '@/lib/format';
import { can } from '@/lib/permissions';
import { cn } from '@/lib/utils';
import { specToYaml } from '@/lib/yaml';

type PageProps = { params: Promise<{ id: string }>; searchParams: Promise<{ tab?: string }> };

const TABS = ['checks', 'edit', 'runs', 'versions'] as const;
type TabKey = (typeof TABS)[number];

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { id } = await params;
  try {
    const contract = await serverGet<ContractOut>(`/api/v1/contracts/${id}`);
    return { title: `${contract.name} · Contract` };
  } catch {
    return { title: 'Contract' };
  }
}

export default async function ContractDetailPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const { tab: rawTab } = await searchParams;
  const tab: TabKey = TABS.includes(rawTab as TabKey) ? (rawTab as TabKey) : 'checks';
  const [me, contract] = await Promise.all([
    getMe(),
    serverGet<ContractOut>(`/api/v1/contracts/${id}`).catch((error) => {
      if (error instanceof ServerApiError && error.status === 404) notFound();
      throw error;
    }),
  ]);
  const [versionsResp, asset, runsResp] = await Promise.all([
    serverGet<{ items: ContractVersionOut[] }>(`/api/v1/contracts/${id}/versions?limit=100`),
    serverGet<AssetOut>(`/api/v1/assets/${contract.asset_id}`).catch(() => null),
    serverGet<{ items: RunOut[] }>(`/api/v1/runs?asset_id=${contract.asset_id}&limit=200`),
  ]);
  const versions = versionsResp.items;
  const versionIds = new Set<string>(
    [contract.current?.id, ...versions.map((v) => v.id)].filter(Boolean) as string[],
  );
  const versionNumber = new Map(versions.map((v) => [v.id, v.version]));
  const runs = runsResp.items.filter(
    (r) => r.contract_version_id && versionIds.has(r.contract_version_id),
  );
  const spec = (contract.current?.spec_json ?? {}) as unknown as ContractSpecJson;
  const checks = contract.current?.checks ?? [];
  const schedule = spec.schedule;
  const canWrite = can(me.permissions, 'contracts:write');
  const canRun = can(me.permissions, 'runs:create');
  const specYaml = specToYaml(contract.current?.spec_json);
  const tabHref = (key: TabKey) => `/contracts/${id}?tab=${key}`;

  return (
    <div>
      <div className="mb-4">
        <Link
          href="/contracts"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-muted hover:text-ink"
        >
          <ArrowLeft className="size-3.5" /> All contracts
        </Link>
      </div>
      <PageHeader
        eyebrow={asset ? `Contract · ${asset.qualified_name}` : 'Contract'}
        title={contract.name}
        description={
          spec.asset?.description ??
          `Contract version ${contract.current_version} attached to ${asset?.qualified_name ?? contract.asset_id}. ${checks.length} check${checks.length === 1 ? '' : 's'}.`
        }
        actions={
          <>
            <RefreshButton />
            <ContractStatusToggle
              contractId={contract.id}
              status={contract.status}
              canWrite={canWrite}
            />
            {canWrite ? (
              <Link
                href={tabHref('edit')}
                className={buttonVariants({ variant: 'outline', size: 'sm' })}
              >
                <PencilLine /> Edit YAML
              </Link>
            ) : null}
            <TriggerRunButton
              kind="contract-run"
              contractId={contract.id}
              label="Run checks"
              runningLabel="Queueing run…"
              size="sm"
              redirectToRun
              disabled={!canRun || contract.status !== 'ACTIVE'}
            />
          </>
        }
      />
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <StatusBadge status={contract.status} />
        <Badge variant="outline" className="font-mono">
          v{contract.current_version}
        </Badge>
        <Badge variant="neutral" className="font-mono">
          {checks.length} checks
        </Badge>
        {schedule?.mode === 'datasentinel' ? (
          <Badge variant="brand" className="gap-1.5 font-mono">
            <CalendarClock className="size-3" /> {schedule.cron} · {schedule.timezone ?? 'UTC'}
          </Badge>
        ) : (
          <Badge variant="neutral">Orchestrator-driven</Badge>
        )}
        {asset ? (
          <Link
            href={`/assets/${asset.id}`}
            className="text-[12.5px] text-muted underline-offset-2 hover:text-brand hover:underline"
          >
            View asset →
          </Link>
        ) : null}
        {contract.status !== 'ACTIVE' ? (
          <span className="text-[12.5px] text-warn">
            Contract is disabled — re-enable it to run checks.
          </span>
        ) : null}
      </div>

      <LinkTabs
        active={tab}
        tabs={[
          { key: 'checks', label: 'Checks', href: tabHref('checks'), count: checks.length },
          { key: 'edit', label: 'Edit & validate', href: tabHref('edit') },
          { key: 'runs', label: 'Runs', href: tabHref('runs'), count: runs.length || undefined },
          { key: 'versions', label: 'Versions', href: tabHref('versions'), count: versions.length },
        ]}
      />

      <div className="mt-6">
        {tab === 'checks' ? (
          <div className="space-y-5">
            <Card>
              <CardHeader>
                <CardTitle>Check definitions · v{contract.current_version}</CardTitle>
                <CardDescription>
                  Severity drives incident severity and asset health. Disabled checks are kept in
                  the version but skipped at runtime.
                </CardDescription>
              </CardHeader>
              <CardContent className="px-0 pb-0">
                {checks.length === 0 ? (
                  <div className="px-5 pb-5">
                    <EmptyState compact icon={<ListChecks />} title="No checks in this version" />
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[860px] text-left text-[13px]">
                      <thead>
                        <tr className="border-y border-line bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                          <th className="px-5 py-2.5">Check</th>
                          <th className="px-3 py-2.5">Rule</th>
                          <th className="px-3 py-2.5">Severity</th>
                          <th className="px-3 py-2.5">State</th>
                          <th className="px-5 py-2.5">Configuration</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {checks.map((check) => {
                          const summary = checkParamsSummary(check.config_json);
                          return (
                            <tr key={check.id} className="align-top hover:bg-paper/60">
                              <td className="px-5 py-3.5">
                                <div className="font-mono text-[12.5px] font-medium text-ink">
                                  {check.check_key}
                                </div>
                                <div className="mt-0.5 text-[12px] text-muted">
                                  {check.name ?? check.check_key}
                                </div>
                                {check.description ? (
                                  <p className="mt-1 max-w-[260px] text-[12px] leading-relaxed text-muted">
                                    {check.description}
                                  </p>
                                ) : null}
                                {check.remediation ? (
                                  <p className="mt-1.5 max-w-[280px] rounded-md bg-surface px-2 py-1 text-[11.5px] leading-relaxed text-ink-soft">
                                    <span className="font-medium">Remediation:</span>{' '}
                                    {check.remediation}
                                  </p>
                                ) : null}
                              </td>
                              <td className="px-3 py-3.5">
                                <Badge variant="outline" className="font-mono">
                                  {ruleLabel(check.rule_type)}
                                </Badge>
                                <div className="mt-1 max-w-[200px] text-[11.5px] leading-relaxed text-muted">
                                  {ruleDescription(check.rule_type)}
                                </div>
                              </td>
                              <td className="px-3 py-3.5">
                                <StatusBadge status={check.severity} size="sm" />
                              </td>
                              <td className="px-3 py-3.5">
                                <Badge variant={check.enabled ? 'ok' : 'neutral'} size="sm">
                                  {check.enabled ? 'enabled' : 'disabled'}
                                </Badge>
                              </td>
                              <td className="px-5 py-3.5">
                                <div className="flex flex-wrap gap-1.5">
                                  {summary.length === 0 ? (
                                    <span className="font-mono text-[12px] text-muted">
                                      default
                                    </span>
                                  ) : (
                                    summary.map((part, i) => (
                                      <span
                                        key={i}
                                        className="rounded-md border border-line bg-paper px-2 py-1 font-mono text-[11.5px] text-ink-soft"
                                      >
                                        {part}
                                      </span>
                                    ))
                                  )}
                                </div>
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

            <Card>
              <CardHeader className="flex-row items-start justify-between gap-3">
                <div>
                  <CardTitle className="flex items-center gap-2">
                    <FileCode2 className="size-4 text-brand" /> Contract YAML · v
                    {contract.current_version}
                  </CardTitle>
                  <CardDescription>
                    Canonical representation of the immutable stored version.
                  </CardDescription>
                </div>
                <span className="font-mono text-[11px] text-muted">
                  created {formatDateTime(contract.current?.created_at)}
                </span>
              </CardHeader>
              <CardContent>
                <YamlBlock code={specYaml} />
              </CardContent>
            </Card>
          </div>
        ) : null}

        {tab === 'edit' ? (
          <ContractEditPanel
            key={`${contract.id}-v${contract.current_version}`}
            contract={contract}
            canWrite={canWrite}
          />
        ) : null}

        {tab === 'runs' ? (
          <Card>
            <CardHeader className="flex-row items-start justify-between gap-3">
              <div>
                <CardTitle>Validation runs</CardTitle>
                <CardDescription>
                  Runs executed against any version of this contract on{' '}
                  {asset?.qualified_name ?? 'this asset'}.
                </CardDescription>
              </div>
              <TriggerRunButton
                kind="contract-run"
                contractId={contract.id}
                label="Run checks"
                runningLabel="Queueing run…"
                size="sm"
                redirectToRun
                disabled={!canRun || contract.status !== 'ACTIVE'}
              />
            </CardHeader>
            <CardContent className="px-0 pb-0">
              {runs.length === 0 ? (
                <div className="px-5 pb-5">
                  <EmptyState
                    compact
                    icon={<PlayCircle />}
                    title="No validation runs yet"
                    description={
                      contract.status === 'ACTIVE'
                        ? 'Run checks to execute every enabled check at the source. Results are stored with observed values, expected thresholds and durations.'
                        : 'Enable the contract before running checks.'
                    }
                  />
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[820px] text-left text-[13px]">
                    <thead>
                      <tr className="border-y border-line bg-surface/80 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">
                        <th className="px-5 py-2.5">Run</th>
                        <th className="px-3 py-2.5">Version</th>
                        <th className="px-3 py-2.5">Status</th>
                        <th className="px-3 py-2.5">Trigger</th>
                        <th className="px-3 py-2.5">Started</th>
                        <th className="px-3 py-2.5">Duration</th>
                        <th className="px-5 py-2.5">Outcome</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {runs.map((run) => {
                        const s = run.summary_json ?? {};
                        const passed = Number(s.passed ?? 0);
                        const failed = Number(s.failed ?? 0);
                        const errors = Number(s.errors ?? 0);
                        return (
                          <tr key={run.id} className="hover:bg-paper/60">
                            <td className="px-5 py-3">
                              <Link
                                href={`/runs/${run.id}`}
                                className="font-mono text-[12px] font-medium text-brand hover:underline"
                              >
                                {shortId(run.id, 12)}
                              </Link>
                            </td>
                            <td className="px-3 py-3 font-mono text-[12px]">
                              {run.contract_version_id
                                ? `v${versionNumber.get(run.contract_version_id) ?? '?'}`
                                : '—'}
                            </td>
                            <td className="px-3 py-3">
                              <StatusBadge status={run.status} size="sm" />
                            </td>
                            <td className="px-3 py-3 text-[12px] text-muted">
                              {humanize(run.trigger_type)}
                            </td>
                            <td className="whitespace-nowrap px-3 py-3 font-mono text-[12px] text-ink-soft">
                              {formatDateTime(run.started_at ?? run.queued_at)}
                            </td>
                            <td className="whitespace-nowrap px-3 py-3 font-mono text-[12px] text-ink-soft">
                              {formatRunDuration(run.started_at, run.finished_at)}
                            </td>
                            <td className="px-5 py-3">
                              {run.status === 'SUCCEEDED' ? (
                                <span className="font-mono text-[12px]">
                                  <span className="text-ok">{passed} passed</span>
                                  {failed > 0 ? (
                                    <span className="text-danger"> · {failed} failed</span>
                                  ) : null}
                                  {errors > 0 ? (
                                    <span className="text-warn"> · {errors} errors</span>
                                  ) : null}
                                </span>
                              ) : (
                                <span className="text-[12px] text-muted">
                                  {run.error_message ?? run.error_code ?? '—'}
                                </span>
                              )}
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

        {tab === 'versions' ? (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <History className="size-4 text-brand" /> Version history
              </CardTitle>
              <CardDescription>
                Versions are immutable. Every run records the exact version it executed.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {versions.length === 0 ? (
                <EmptyState compact icon={<History />} title="Version history unavailable" />
              ) : (
                <ol className="space-y-3">
                  {versions.map((version) => {
                    const vSpec = version.spec_json as unknown as ContractSpecJson;
                    const current = version.version === contract.current_version;
                    return (
                      <li
                        key={version.id}
                        className={cn(
                          'rounded-xl border bg-paper',
                          current ? 'border-brand/40' : 'border-line',
                        )}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                          <div className="flex items-center gap-2.5">
                            <span className="font-mono text-[13px] font-semibold text-ink">
                              v{version.version}
                            </span>
                            {current ? (
                              <Badge variant="brand" size="sm">
                                current
                              </Badge>
                            ) : (
                              <Badge variant="neutral" size="sm">
                                archived
                              </Badge>
                            )}
                            <span className="text-[12px] text-muted">
                              {vSpec.checks?.length ?? 0} checks · created{' '}
                              {formatDateTime(version.created_at)}
                            </span>
                          </div>
                          <Link
                            href={
                              current ? tabHref('checks') : `/contracts/${contract.id}?tab=versions`
                            }
                            className="text-[12px] font-medium text-brand hover:underline"
                          >
                            {current ? 'Inspect checks' : ''}
                          </Link>
                        </div>
                        <details className="group border-t border-line">
                          <summary className="flex cursor-pointer list-none items-center gap-1.5 px-4 py-2 text-[12.5px] font-medium text-ink-soft hover:text-ink">
                            <ArrowRight className="size-3.5 transition-transform group-open:rotate-90" />{' '}
                            View YAML snapshot
                          </summary>
                          <div className="px-4 pb-4">
                            <YamlBlock code={specToYaml(version.spec_json)} maxHeight="380px" />
                          </div>
                        </details>
                      </li>
                    );
                  })}
                </ol>
              )}
            </CardContent>
          </Card>
        ) : null}
      </div>
    </div>
  );
}
