import type { Metadata } from 'next';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { IntegrationsView } from '@/features/integrations/integrations-view';
import { getMe, serverGet } from '@/lib/api/server';
import type { AssetOut, SourceOut } from '@/lib/api/types';
import { can } from '@/lib/permissions';

export const metadata: Metadata = { title: 'Integrations' };

export default async function IntegrationsPage() {
  const [me, assetsResp, sourcesResp] = await Promise.all([
    getMe(),
    serverGet<{ items: AssetOut[] }>('/api/v1/assets?limit=200&sort=name'),
    serverGet<{ items: SourceOut[] }>('/api/v1/data-sources?limit=200'),
  ]);
  const sourceById = new Map(sourcesResp.items.map((s) => [s.id, s]));
  const sampleAsset = assetsResp.items[0] ?? null;
  const sampleSource = sampleAsset ? sourceById.get(sampleAsset.data_source_id) : null;
  const inputNamespace = sampleSource
    ? `${sampleSource.type}://${sampleSource.name}`
    : 'postgres://warehouse';
  const inputName = sampleAsset?.qualified_name ?? 'analytics.orders';
  const sampleEvent = {
    eventType: 'COMPLETE',
    eventTime: new Date().toISOString(),
    run: { runId: 'manual-demo-run-001' },
    job: { namespace: 'airflow://local', name: 'nightly_orders' },
    inputs: [{ namespace: inputNamespace, name: inputName }],
    outputs: [{ namespace: inputNamespace, name: `${inputName}_summary` }],
    producer: 'https://datasentinel.local/integrations',
  };
  return (
    <div>
      <PageHeader
        eyebrow="Ecosystem"
        title="Integrations"
        description="Send OpenLineage-shaped events and dbt artifacts into DataSentinel, or validate contracts from CI. Ingested lineage is idempotent and validated strictly."
        actions={<RefreshButton />}
      />
      <IntegrationsView canWrite={can(me.permissions, 'lineage:write')} sampleEvent={sampleEvent} />
    </div>
  );
}
