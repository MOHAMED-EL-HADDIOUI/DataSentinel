'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Download, Loader2, Save } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { RetentionOut } from '@/lib/api/types';

type RetentionKey = keyof RetentionOut;

const FIELDS: { key: RetentionKey; label: string; hint: string }[] = [
  {
    key: 'completed_runs_days',
    label: 'Completed runs (days)',
    hint: 'Finished runs and their check results older than this are deleted. Running or queued runs are never deleted.',
  },
  {
    key: 'published_outbox_days',
    label: 'Published outbox events (days)',
    hint: 'Published outbox rows older than this are deleted; unpublished events are always kept.',
  },
  {
    key: 'asset_profiles_days',
    label: 'Asset profiles (days)',
    hint: 'Stored profile snapshots older than this are deleted.',
  },
  {
    key: 'metric_observations_days',
    label: 'Metric observations (days)',
    hint: 'Baseline metric observations older than this are deleted. Shorter values narrow anomaly baselines.',
  },
  {
    key: 'resolved_incidents_days',
    label: 'Resolved incidents (days)',
    hint: 'Resolved/closed incidents older than this are deleted. Open and acknowledged incidents are never deleted.',
  },
  {
    key: 'audit_events_days',
    label: 'Audit events (days)',
    hint: 'Minimum 30 days. Leave empty to keep the audit trail indefinitely.',
  },
];

function parseDays(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isInteger(parsed) ? parsed : null;
}

export function RetentionManager({
  retention,
  canWrite,
  canExport,
}: {
  retention: RetentionOut;
  canWrite: boolean;
  canExport: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [values, setValues] = React.useState<Record<RetentionKey, string>>({
    completed_runs_days: retention.completed_runs_days?.toString() ?? '',
    published_outbox_days: retention.published_outbox_days?.toString() ?? '',
    asset_profiles_days: retention.asset_profiles_days?.toString() ?? '',
    metric_observations_days: retention.metric_observations_days?.toString() ?? '',
    resolved_incidents_days: retention.resolved_incidents_days?.toString() ?? '',
    audit_events_days: retention.audit_events_days?.toString() ?? '',
  });
  const [busy, setBusy] = React.useState(false);
  const [exportBusy, setExportBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body: Record<RetentionKey, number | null> = {
        completed_runs_days: parseDays(values.completed_runs_days),
        published_outbox_days: parseDays(values.published_outbox_days),
        asset_profiles_days: parseDays(values.asset_profiles_days),
        metric_observations_days: parseDays(values.metric_observations_days),
        resolved_incidents_days: parseDays(values.resolved_incidents_days),
        audit_events_days: parseDays(values.audit_events_days),
      };
      const {
        data,
        error: apiError,
        response,
      } = await api.PATCH('/api/v1/workspace/retention', {
        body: { retention: body },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      toast({
        title: 'Retention updated',
        description: 'The hourly worker will purge data older than the configured windows.',
        variant: 'success',
      });
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  async function exportWorkspace() {
    setExportBusy(true);
    setError(null);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.GET('/api/v1/workspace/export', {
        params: { query: { limit: 500 } },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'datasentinel-workspace-export.json';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      toast({
        title: 'Workspace export downloaded',
        description: 'Secrets and credentials are never included in exports.',
        variant: 'success',
      });
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setExportBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <form onSubmit={save} className="grid gap-4">
        <div className="grid gap-4 sm:grid-cols-2">
          {FIELDS.map((field) => (
            <Field
              key={field.key}
              label={field.label}
              htmlFor={`retention-${field.key}`}
              hint={field.hint}
            >
              <Input
                id={`retention-${field.key}`}
                type="number"
                min={field.key === 'audit_events_days' ? 30 : 1}
                max={3650}
                disabled={!canWrite}
                placeholder="Keep indefinitely"
                value={values[field.key]}
                onChange={(e) =>
                  setValues((current) => ({ ...current, [field.key]: e.target.value }))
                }
              />
            </Field>
          ))}
        </div>
        {error ? (
          <p className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
            {error}
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" size="sm" disabled={busy || !canWrite}>
            {busy ? <Loader2 className="animate-spin" /> : <Save />} Save retention
          </Button>
          {!canWrite ? (
            <span className="text-[12px] text-muted">
              Only a workspace OWNER can change retention settings.
            </span>
          ) : null}
        </div>
      </form>
      <div className="border-t border-line pt-4">
        <p className="text-[12.5px] leading-relaxed text-muted">
          Export a JSON snapshot of this workspace (members, sources without secrets, assets,
          contracts, runs, incidents, notification channels and audit events). Encrypted secrets,
          API keys and password hashes are never included.
        </p>
        <div className="mt-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void exportWorkspace()}
            disabled={exportBusy || !canExport}
          >
            {exportBusy ? <Loader2 className="animate-spin" /> : <Download />} Export workspace JSON
          </Button>
          {!canExport ? (
            <span className="ml-2 text-[12px] text-muted">
              Export requires the audit:read permission.
            </span>
          ) : null}
        </div>
      </div>
    </div>
  );
}
