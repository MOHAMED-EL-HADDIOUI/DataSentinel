import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bell,
  BellOff,
  CheckCircle2,
  CircleDot,
  Eye,
  GitBranch,
  RotateCcw,
} from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { FlatEvidence, JsonBlock, KeyValueGrid } from '@/components/json-block';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { StatusBadge } from '@/components/status-badge';
import { Badge } from '@/components/ui/badge';
import { buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { IncidentActions } from '@/features/incidents/incident-actions';
import { getMe, serverGet, ServerApiError } from '@/lib/api/server';
import type { IncidentDetailOut } from '@/lib/api/types';
import { formatDateTime, shortId } from '@/lib/format';
import { can } from '@/lib/permissions';

type PageProps = { params: Promise<{ id: string }> };

export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const { id } = await params;
  try {
    const detail = await serverGet<IncidentDetailOut>(`/api/v1/incidents/${id}`);
    return { title: detail.incident.title };
  } catch {
    return { title: 'Incident' };
  }
}

const EVENT_META: Record<
  string,
  { label: string; icon: React.ComponentType<{ className?: string }>; tone: string }
> = {
  OPENED: { label: 'Opened', icon: AlertTriangle, tone: 'text-danger bg-danger-soft' },
  RECURRED: { label: 'Recurred', icon: RotateCcw, tone: 'text-warn bg-warn-soft' },
  ACKNOWLEDGED: { label: 'Acknowledged', icon: Eye, tone: 'text-info bg-info-soft' },
  RESOLVED: { label: 'Resolved', icon: CheckCircle2, tone: 'text-ok bg-ok-soft' },
  AUTO_RESOLVED: { label: 'Auto-resolved', icon: Activity, tone: 'text-ok bg-ok-soft' },
};

export default async function IncidentDetailPage({ params }: PageProps) {
  const { id } = await params;
  const [me, detail] = await Promise.all([
    getMe(),
    serverGet<IncidentDetailOut>(`/api/v1/incidents/${id}`).catch((error) => {
      if (error instanceof ServerApiError && error.status === 404) notFound();
      throw error;
    }),
  ]);
  const incident = detail.incident;
  const events = detail.events;
  const asset = detail.asset;
  const currentRun = detail.current_run;
  const canWrite = can(me.permissions, 'incidents:write');

  return (
    <div>
      <div className="mb-4">
        <Link
          href="/incidents"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-muted hover:text-ink"
        >
          <ArrowLeft className="size-3.5" /> All incidents
        </Link>
      </div>
      <PageHeader
        eyebrow={`Incident · ${incident.severity}`}
        title={incident.title}
        description={incident.explanation ?? 'No explanation recorded.'}
        actions={
          <>
            <RefreshButton />
            <IncidentActions incidentId={incident.id} state={incident.state} canWrite={canWrite} />
          </>
        }
      />
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <StatusBadge status={incident.severity} />
        <StatusBadge status={incident.state} />
        <Badge variant="outline" className="font-mono">
          {incident.check_key}
        </Badge>
        <span className="text-[12.5px] text-muted">
          Seen {incident.event_count}× · first {formatDateTime(incident.first_seen_at)} · last{' '}
          {formatDateTime(incident.last_seen_at)}
        </span>
      </div>

      {incident.state === 'RESOLVED' ? (
        <div className="mb-5 flex items-start gap-3 rounded-xl border border-[#b9e0d9] bg-ok-soft px-4 py-3.5 text-ok">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0" />
          <div>
            <div className="text-[13.5px] font-semibold">
              Resolved {formatDateTime(incident.resolved_at)}
            </div>
            <div className="mt-0.5 text-[13px] leading-relaxed text-ink">
              {incident.resolution_note ?? 'No resolution note was recorded.'}
            </div>
          </div>
        </div>
      ) : incident.state === 'ACKNOWLEDGED' ? (
        <div className="mb-5 flex items-start gap-3 rounded-xl border border-[#f0d9b5] bg-warn-soft px-4 py-3.5 text-warn">
          <Eye className="mt-0.5 size-4 shrink-0" />
          <div>
            <div className="text-[13.5px] font-semibold">
              Acknowledged {formatDateTime(incident.acknowledged_at)}
            </div>
            <div className="mt-0.5 text-[13px] leading-relaxed text-ink">
              Someone is investigating. Recurring failures keep updating this incident; resolve it
              with a note once fixed.
            </div>
          </div>
        </div>
      ) : null}

      <div className="grid gap-5 xl:grid-cols-[1.5fr_1fr]">
        <div className="space-y-5">
          <Card>
            <CardHeader>
              <CardTitle>Evidence at last occurrence</CardTitle>
              <CardDescription>
                Aggregated values only — no raw rows are stored or shown. Expected values come from
                the contract check configuration.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 lg:grid-cols-2">
              <div>
                <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                  Observed
                </div>
                <FlatEvidence data={incident.observed_json} />
              </div>
              <div>
                <div className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                  Expected
                </div>
                <JsonBlock value={incident.expected_json} maxHeight="max-h-[420px]" />
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Timeline</CardTitle>
              <CardDescription>
                Every state change and recurrence, in chronological order.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {events.length === 0 ? (
                <EmptyState compact icon={<CircleDot />} title="No timeline events recorded" />
              ) : (
                <ol className="relative space-y-5 border-l border-line pl-6">
                  {events.map((event) => {
                    const meta = EVENT_META[event.event_type] ?? {
                      label: event.event_type,
                      icon: CircleDot,
                      tone: 'text-muted bg-neutral-soft',
                    };
                    const Icon = meta.icon;
                    const payload = event.payload_safe_json ?? {};
                    const note = typeof payload.note === 'string' ? payload.note : null;
                    const message = typeof payload.message === 'string' ? payload.message : null;
                    const runId = typeof payload.run_id === 'string' ? payload.run_id : null;
                    const rest = Object.fromEntries(
                      Object.entries(payload).filter(
                        ([k]) => !['note', 'message', 'run_id'].includes(k),
                      ),
                    );
                    return (
                      <li key={event.id} className="relative">
                        <span
                          className={`absolute -left-[35px] flex size-7 items-center justify-center rounded-full border border-line ${meta.tone}`}
                        >
                          <Icon className="size-3.5" />
                        </span>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-[13px] font-semibold text-ink">{meta.label}</span>
                          <span className="font-mono text-[11.5px] text-muted">
                            {formatDateTime(event.created_at)}
                          </span>
                          {event.actor_id ? (
                            <Badge variant="neutral" size="sm">
                              actor {shortId(event.actor_id, 8)}
                            </Badge>
                          ) : (
                            <Badge variant="neutral" size="sm">
                              system
                            </Badge>
                          )}
                        </div>
                        {note ? (
                          <p className="mt-1.5 rounded-lg border border-line bg-paper px-3 py-2 text-[13px] leading-relaxed text-ink">
                            {note}
                          </p>
                        ) : null}
                        {message ? (
                          <p className="mt-1.5 text-[12.5px] leading-relaxed text-ink-soft">
                            {message}
                          </p>
                        ) : null}
                        {runId ? (
                          <div className="mt-1.5 text-[12px] text-muted">
                            Related run:{' '}
                            <Link
                              href={`/runs/${runId}`}
                              className="font-mono text-brand hover:underline"
                            >
                              {shortId(runId, 12)}
                            </Link>
                          </div>
                        ) : null}
                        {Object.keys(rest).length > 0 ? (
                          <details className="mt-2">
                            <summary className="cursor-pointer text-[12px] font-medium text-muted hover:text-ink">
                              Event evidence
                            </summary>
                            <div className="mt-2">
                              <JsonBlock value={rest} maxHeight="max-h-60" />
                            </div>
                          </details>
                        ) : null}
                      </li>
                    );
                  })}
                </ol>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-5">
          <Card>
            <CardHeader>
              <CardTitle>Context</CardTitle>
            </CardHeader>
            <CardContent>
              <KeyValueGrid
                columns={1}
                items={[
                  {
                    label: 'Asset',
                    value: asset ? (
                      <Link
                        href={`/assets/${asset.id}`}
                        className="font-mono text-[12.5px] text-brand hover:underline"
                      >
                        {asset.qualified_name}
                      </Link>
                    ) : (
                      incident.asset_id
                    ),
                  },
                  {
                    label: 'Check',
                    value: <span className="font-mono">{incident.check_key}</span>,
                  },
                  {
                    label: 'Incident ID',
                    value: <span className="break-all font-mono text-[12px]">{incident.id}</span>,
                  },
                  {
                    label: 'Fingerprint',
                    value: (
                      <span className="font-mono text-[12px]">{incident.fingerprint ?? '—'}</span>
                    ),
                  },
                  {
                    label: 'First seen',
                    value: formatDateTime(incident.first_seen_at),
                    mono: true,
                  },
                  { label: 'Last seen', value: formatDateTime(incident.last_seen_at), mono: true },
                  {
                    label: 'Acknowledged at',
                    value: incident.acknowledged_at
                      ? formatDateTime(incident.acknowledged_at)
                      : '—',
                    mono: true,
                  },
                  {
                    label: 'Resolved at',
                    value: incident.resolved_at ? formatDateTime(incident.resolved_at) : '—',
                    mono: true,
                  },
                  {
                    label: 'Occurrences',
                    value: <span className="font-mono">{incident.event_count}</span>,
                  },
                ]}
              />
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Related run &amp; lineage</CardTitle>
              <CardDescription>
                Jump to the run that last observed this failure or inspect the asset’s upstream and
                downstream context.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {currentRun ? (
                <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <Link
                      href={`/runs/${currentRun.id}`}
                      className="font-mono text-[12.5px] font-medium text-brand hover:underline"
                    >
                      Run {shortId(currentRun.id, 12)}
                    </Link>
                    <StatusBadge status={currentRun.status} size="sm" />
                  </div>
                  <div className="mt-1 text-[12px] text-muted">
                    {currentRun.trigger_type.toLowerCase()} ·{' '}
                    {formatDateTime(currentRun.finished_at ?? currentRun.queued_at)}
                  </div>
                </div>
              ) : (
                <p className="text-[12.5px] text-muted">No run is linked to this incident.</p>
              )}
              {asset ? (
                <Link
                  href={`/lineage?asset=${asset.id}`}
                  className={buttonVariants({
                    variant: 'outline',
                    size: 'sm',
                    className: 'w-full',
                  })}
                >
                  <GitBranch /> View lineage context
                </Link>
              ) : null}
              <Link
                href="/settings?tab=notifications"
                className={buttonVariants({ variant: 'ghost', size: 'sm', className: 'w-full' })}
              >
                <Bell /> Notification channels &amp; deliveries
              </Link>
            </CardContent>
          </Card>

          <Card className="bg-surface">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-[13.5px]">
                <BellOff className="size-4 text-muted" /> Notification behaviour
              </CardTitle>
            </CardHeader>
            <CardContent className="text-[12.5px] leading-relaxed text-muted">
              Enabled channels are notified once when an incident opens. Recurrences update the
              incident and timeline without sending duplicate alerts. Delivery attempts and errors
              are recorded per channel.
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
