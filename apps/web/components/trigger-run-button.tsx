'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, Play, RefreshCw, Search } from 'lucide-react';
import { Button, type ButtonProps } from '@/components/ui/button';
import { useToast } from '@/components/toast';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { RunOut } from '@/lib/api/types';

type ProfileOptions = {
  strategy: 'FULL' | 'SAMPLE' | 'INCREMENTAL';
  incremental_column?: string;
  sample_percent?: number;
  include_top_values?: boolean;
  top_values_limit?: number;
  excluded_columns?: string[];
  timeout_seconds?: number;
};

type TriggerRunButtonProps = {
  kind: 'discover' | 'contract-run' | 'profile';
  sourceId?: string;
  contractId?: string;
  assetId?: string;
  profileOptions?: ProfileOptions;
  label: string;
  runningLabel?: string;
  variant?: ButtonProps['variant'];
  size?: ButtonProps['size'];
  className?: string;
  redirectToRun?: boolean;
  onFinished?: () => void;
  disabled?: boolean;
};

const TERMINAL = new Set(['SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT']);

function sleep(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export function TriggerRunButton({
  kind,
  sourceId,
  contractId,
  assetId,
  profileOptions,
  label,
  runningLabel = 'Running…',
  variant = 'default',
  size = 'md',
  className,
  redirectToRun = false,
  onFinished,
  disabled = false,
}: TriggerRunButtonProps) {
  const router = useRouter();
  const { toast } = useToast();
  const [busy, setBusy] = React.useState(false);

  async function start() {
    if (busy) return;
    setBusy(true);
    try {
      let runId: string | null = null;
      if (kind === 'discover' && sourceId) {
        const { data, error, response } = await api.POST(
          '/api/v1/data-sources/{source_id}/discover',
          {
            params: { path: { source_id: sourceId } },
          },
        );
        if (error || !data) throw toApiFailure(error, response);
        runId = data.run_id;
      } else if (kind === 'contract-run' && contractId) {
        const { data, error, response } = await api.POST('/api/v1/contracts/{contract_id}/runs', {
          params: { path: { contract_id: contractId } },
        });
        if (error || !data) throw toApiFailure(error, response);
        runId = data.run_id;
      } else if (kind === 'profile' && assetId) {
        const { data, error, response } = await api.POST('/api/v1/assets/{asset_id}/profile-runs', {
          params: { path: { asset_id: assetId } },
          body: {
            strategy: profileOptions?.strategy ?? 'FULL',
            sample_percent: profileOptions?.sample_percent ?? 10,
            timeout_seconds: profileOptions?.timeout_seconds ?? 60,
            include_top_values: profileOptions?.include_top_values ?? false,
            top_values_limit: profileOptions?.top_values_limit ?? 5,
            excluded_columns: profileOptions?.excluded_columns ?? [],
            incremental_column: profileOptions?.incremental_column ?? null,
          },
        });
        if (error || !data) throw toApiFailure(error, response);
        runId = data.run_id;
      }
      if (!runId) throw new Error('No run was created');
      if (redirectToRun) {
        toast({
          title: 'Run queued',
          description: `Run ${runId.slice(0, 8)} is queued for execution.`,
        });
        router.push(`/runs/${runId}`);
        return;
      }
      // Poll the run until it reaches a terminal state so the user gets real feedback.
      let run: RunOut | null = null;
      for (let attempt = 0; attempt < 240; attempt += 1) {
        const { data: current } = await api.GET('/api/v1/runs/{run_id}', {
          params: { path: { run_id: runId } },
        });
        if (current) run = current;
        if (run && TERMINAL.has(run.status)) break;
        await sleep(1000);
      }
      if (!run) {
        toast({ title: 'Run queued', description: `Tracking run ${runId.slice(0, 8)}.` });
      } else if (run.status === 'SUCCEEDED') {
        const s = run.summary_json ?? {};
        let description = '';
        if (kind === 'discover') {
          description = `Discovered ${s.discovered ?? 0} assets · ${s.created ?? 0} new · ${s.updated ?? 0} updated · ${s.schema_changes ?? 0} schema changes`;
        } else if (kind === 'profile') {
          description = `Profiled ${s.row_count ?? 0} rows across ${s.column_count ?? 0} columns (${s.strategy ?? 'FULL'}${s.is_exact === false ? ', approximate' : ', exact'})`;
        } else if (kind === 'contract-run') {
          description = `${s.passed ?? 0} passed · ${s.failed ?? 0} failed · ${s.errors ?? 0} errors`;
        }
        toast({ title: 'Run succeeded', description, variant: 'success' });
      } else {
        toast({
          title: `Run ${run.status.toLowerCase().replace('_', ' ')}`,
          description: run.error_message ?? run.error_code ?? undefined,
          variant: 'error',
        });
      }
      onFinished?.();
      router.refresh();
    } catch (error) {
      const failure =
        error && typeof error === 'object' && 'code' in error && 'status' in error
          ? (error as ReturnType<typeof toApiFailure>)
          : null;
      toast({
        title: 'Could not start the run',
        description: failure
          ? failureMessage(failure)
          : error instanceof Error
            ? error.message
            : 'Unexpected error',
        variant: 'error',
      });
    } finally {
      setBusy(false);
    }
  }

  const Icon = busy
    ? Loader2
    : kind === 'discover'
      ? Search
      : kind === 'profile'
        ? RefreshCw
        : Play;
  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      onClick={start}
      disabled={busy || disabled}
      className={className}
    >
      <Icon className={busy ? 'animate-spin' : undefined} />
      {busy ? runningLabel : label}
    </Button>
  );
}
