'use client';

import * as React from 'react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { ArrowRight, FileCheck2, Info, Loader2, Save, ShieldCheck } from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { useToast } from '@/components/toast';
import { ValidationPanel } from '@/components/validation-panel';
import { Button, buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, Input, Select } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type {
  AssetOut,
  SchemaSnapshotJson,
  SchemaSnapshotOut,
  SourceOut,
  ValidationIssueOut,
} from '@/lib/api/types';
import { starterContractYaml } from '@/lib/yaml';

const YamlEditor = dynamic(() => import('@/components/yaml-editor').then((m) => m.YamlEditor), {
  ssr: false,
  loading: () => <Skeleton className="h-[520px] w-full rounded-xl" />,
});

export function NewContractForm({
  assets,
  sources,
  initialAssetId,
  canWrite,
}: {
  assets: AssetOut[];
  sources: SourceOut[];
  initialAssetId?: string;
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const initial = assets.find((a) => a.id === initialAssetId) ?? assets[0];
  const [assetId, setAssetId] = React.useState(initial?.id ?? '');
  const [name, setName] = React.useState(initial?.qualified_name ?? '');
  const [editedYaml, setEditedYaml] = React.useState<string | null>(null);
  const [report, setReport] = React.useState<{
    state: 'idle' | 'valid' | 'invalid';
    errors: ValidationIssueOut[];
  }>({ state: 'idle', errors: [] });
  const [validating, setValidating] = React.useState(false);
  const [creating, setCreating] = React.useState(false);
  const sourceNames = React.useMemo(() => new Map(sources.map((s) => [s.id, s.name])), [sources]);
  const selectedAsset = assets.find((a) => a.id === assetId) ?? null;

  const schemaQuery = useQuery({
    queryKey: ['asset-schema-latest', assetId],
    enabled: Boolean(assetId),
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/assets/{asset_id}/schema-history', {
        params: { path: { asset_id: assetId }, query: { limit: 1 } },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data.items;
    },
  });

  const templateYaml = React.useMemo(() => {
    if (!selectedAsset) return '';
    if (schemaQuery.isLoading) return '';
    const sourceName = sourceNames.get(selectedAsset.data_source_id) ?? '';
    const latest = (schemaQuery.data ?? [])[0] as SchemaSnapshotOut | undefined;
    const columns =
      (latest?.schema_json as unknown as SchemaSnapshotJson | undefined)?.columns ?? [];
    return starterContractYaml({
      sourceName,
      assetName: selectedAsset.qualified_name,
      owner: selectedAsset.owner,
      tags: selectedAsset.tags,
      columns,
    });
  }, [selectedAsset, schemaQuery.data, schemaQuery.isLoading, sourceNames]);
  const yamlText = editedYaml ?? templateYaml;
  const setYamlText = (value: string) => setEditedYaml(value);

  function onAssetChange(id: string) {
    setAssetId(id);
    const asset = assets.find((a) => a.id === id);
    if (asset) setName(asset.qualified_name);
    setEditedYaml(null);
    setReport({ state: 'idle', errors: [] });
  }

  async function validate() {
    setValidating(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/contracts/validate', {
        body: { yaml: yamlText },
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        setReport({ state: 'invalid', errors: failure.fieldErrors });
        return;
      }
      setReport({ state: data.valid ? 'valid' : 'invalid', errors: data.errors });
      if (data.valid) {
        toast({
          title: 'Contract is valid',
          description: `${(data.spec?.checks as unknown[] | undefined)?.length ?? 0} checks parsed with no issues.`,
          variant: 'success',
        });
      }
    } catch {
      toast({
        title: 'Validation failed',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setValidating(false);
    }
  }

  async function create() {
    if (!assetId) {
      toast({ title: 'Select an asset first', variant: 'error' });
      return;
    }
    if (!name.trim()) {
      toast({ title: 'Give the contract a name', variant: 'error' });
      return;
    }
    setCreating(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/contracts', {
        body: { asset_id: assetId, name: name.trim(), yaml: yamlText },
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        setReport({ state: 'invalid', errors: failure.fieldErrors });
        toast({
          title: 'Could not create contract',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({
        title: 'Contract created',
        description: `Version 1 saved with ${data.current?.checks?.length ?? 0} checks.`,
        variant: 'success',
      });
      router.push(`/contracts/${data.id}`);
      router.refresh();
    } catch {
      toast({
        title: 'Could not create contract',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setCreating(false);
    }
  }

  if (assets.length === 0) {
    return (
      <EmptyState
        icon={<FileCheck2 />}
        title="Discover an asset before authoring a contract"
        description="Contracts are attached to a discovered asset and reference its source by name. Register a data source and run discovery first."
        action={
          <Link href="/sources" className={buttonVariants({ size: 'sm' })}>
            Connect a data source <ArrowRight />
          </Link>
        }
      />
    );
  }

  return (
    <div className="grid gap-5 xl:grid-cols-[1.6fr_1fr]">
      <div className="space-y-4">
        <Card>
          <CardHeader className="flex-row items-center justify-between gap-3">
            <div>
              <CardTitle>Contract YAML</CardTitle>
              <CardDescription>
                Validated strictly — unknown rules, unsupported options and duplicate ids are
                rejected with line numbers.
              </CardDescription>
            </div>
            <span className="shrink-0 font-mono text-[11px] text-muted">
              {yamlText.split('\n').length} lines
            </span>
          </CardHeader>
          <CardContent className="space-y-4">
            <YamlEditor
              value={yamlText}
              onChange={(value) => {
                setYamlText(value);
                setReport({ state: 'idle', errors: [] });
              }}
            />
            <ValidationPanel
              state={report.state}
              errors={report.errors}
              successMessage="The draft parsed cleanly. You can create the contract or keep editing."
            />
            <div className="flex flex-wrap items-center justify-end gap-2">
              <Button
                variant="outline"
                onClick={validate}
                disabled={validating || creating || !yamlText.trim()}
              >
                {validating ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
                Validate draft
              </Button>
              <Button
                onClick={create}
                disabled={creating || validating || !canWrite || !yamlText.trim()}
              >
                {creating ? <Loader2 className="animate-spin" /> : <Save />}
                Create contract
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>

      <div className="space-y-5">
        <Card>
          <CardHeader>
            <CardTitle>Target asset</CardTitle>
            <CardDescription>
              The contract’s <span className="font-mono">asset.source</span> and{' '}
              <span className="font-mono">asset.name</span> must match the selected asset.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Field label="Asset" htmlFor="contract-asset">
              <Select
                id="contract-asset"
                value={assetId}
                onChange={(e) => onAssetChange(e.target.value)}
              >
                {assets.map((asset) => (
                  <option key={asset.id} value={asset.id}>
                    {sourceNames.get(asset.data_source_id) ?? 'source'} / {asset.qualified_name} (
                    {asset.asset_type})
                  </option>
                ))}
              </Select>
            </Field>
            <Field
              label="Contract name"
              htmlFor="contract-name"
              hint="Unique per asset. Used by the CLI to match contracts to files."
            >
              <Input
                id="contract-name"
                value={name}
                maxLength={160}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. orders"
              />
            </Field>
            {selectedAsset ? (
              <dl className="grid grid-cols-2 gap-3 rounded-lg border border-line bg-paper px-3.5 py-3 text-[12.5px]">
                <div>
                  <dt className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                    Source
                  </dt>
                  <dd className="mt-0.5 font-mono text-ink">
                    {sourceNames.get(selectedAsset.data_source_id) ?? '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                    Qualified name
                  </dt>
                  <dd className="mt-0.5 break-all font-mono text-ink">
                    {selectedAsset.qualified_name}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                    Columns
                  </dt>
                  <dd className="mt-0.5 font-mono text-ink">
                    {schemaQuery.isLoading
                      ? '…'
                      : ((
                          schemaQuery.data?.[0]?.schema_json as unknown as
                            SchemaSnapshotJson | undefined
                        )?.columns?.length ?? 0)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                    Health
                  </dt>
                  <dd className="mt-0.5 font-mono text-ink">{selectedAsset.health_status}</dd>
                </div>
              </dl>
            ) : null}
          </CardContent>
        </Card>

        <Card className="bg-gradient-to-br from-surface to-brand-soft/40">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Info className="size-4 text-brand" /> Authorship tips
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2.5 text-[12.5px] leading-relaxed text-ink-soft">
            <p>
              <span className="font-mono text-ink">severity</span> accepts{' '}
              <span className="font-mono">info</span>, <span className="font-mono">warning</span>,{' '}
              <span className="font-mono">error</span> or{' '}
              <span className="font-mono">critical</span>.
            </p>
            <p>
              Use <span className="font-mono text-ink">schedule.mode: datasentinel</span> with a
              5-field cron expression to let DataSentinel schedule runs itself; keep{' '}
              <span className="font-mono text-ink">orchestrator</span> when Airflow, dbt or CI
              triggers runs.
            </p>
            <p>
              Anomaly checks (<span className="font-mono text-ink">row_count_anomaly</span>,{' '}
              <span className="font-mono text-ink">null_rate_anomaly</span>) stay in warm-up until{' '}
              <span className="font-mono text-ink">baseline.min_history</span> observations exist.
            </p>
            <p>
              Validate the same file locally with{' '}
              <span className="font-mono text-ink">
                datasentinel contract validate &lt;file&gt;
              </span>{' '}
              or the CLI reference in the repository docs.
            </p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
