'use client';

import * as React from 'react';
import dynamic from 'next/dynamic';
import { useRouter } from 'next/navigation';
import { Loader2, Save, ShieldCheck } from 'lucide-react';
import { useToast } from '@/components/toast';
import { ValidationPanel } from '@/components/validation-panel';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { ContractOut, ValidationIssueOut } from '@/lib/api/types';
import { specToYaml } from '@/lib/yaml';

const YamlEditor = dynamic(() => import('@/components/yaml-editor').then((m) => m.YamlEditor), {
  ssr: false,
  loading: () => <Skeleton className="h-[520px] w-full rounded-xl" />,
});

export function ContractEditPanel({
  contract,
  canWrite,
}: {
  contract: ContractOut;
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const version = contract.current_version;
  const [yamlText, setYamlText] = React.useState(() => specToYaml(contract.current?.spec_json));
  const [report, setReport] = React.useState<{
    state: 'idle' | 'valid' | 'invalid';
    errors: ValidationIssueOut[];
  }>({ state: 'idle', errors: [] });
  const [validating, setValidating] = React.useState(false);
  const [saving, setSaving] = React.useState(false);

  async function validate() {
    setValidating(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/contracts/{contract_id}/validate', {
        params: { path: { contract_id: contract.id } },
        body: { yaml: yamlText },
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        setReport({ state: 'invalid', errors: failure.fieldErrors });
        return;
      }
      setReport({ state: data.valid ? 'valid' : 'invalid', errors: data.errors });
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

  async function save() {
    setSaving(true);
    try {
      const { data, error, response } = await api.PUT('/api/v1/contracts/{contract_id}', {
        params: { path: { contract_id: contract.id } },
        body: { yaml: yamlText },
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        setReport({ state: 'invalid', errors: failure.fieldErrors });
        toast({
          title: 'Could not save contract',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      setReport({ state: 'valid', errors: [] });
      toast({
        title: `Saved version ${data.current_version}`,
        description: 'Previous versions stay immutable for audit and evidence.',
        variant: 'success',
      });
      router.refresh();
    } catch {
      toast({
        title: 'Could not save contract',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex-row items-start justify-between gap-3">
          <div>
            <CardTitle>Edit contract · current v{version}</CardTitle>
            <CardDescription>
              Saving creates a new immutable version (v{version + 1}). Existing runs and check
              evidence remain linked to the version that produced them.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <YamlEditor
            value={yamlText}
            onChange={(value) => {
              setYamlText(value);
              setReport({ state: 'idle', errors: [] });
            }}
            readOnly={!canWrite}
          />
          <ValidationPanel
            state={report.state}
            errors={report.errors}
            successMessage="Draft is valid against the contract schema and target asset."
          />
          {!canWrite ? (
            <p className="rounded-lg border border-line bg-paper px-3.5 py-2.5 text-[12.5px] text-muted">
              Your role can view this contract but not publish new versions. Ask an owner, admin or
              data engineer.
            </p>
          ) : null}
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button variant="outline" onClick={validate} disabled={validating || saving}>
              {validating ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
              Validate draft
            </Button>
            <Button onClick={save} disabled={saving || validating || !canWrite}>
              {saving ? <Loader2 className="animate-spin" /> : <Save />}
              Save as v{version + 1}
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
