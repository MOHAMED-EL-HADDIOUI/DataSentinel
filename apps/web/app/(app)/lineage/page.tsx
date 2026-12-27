import type { Metadata } from 'next';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { LineageExplorer } from '@/features/lineage/lineage-explorer';
import { serverGet } from '@/lib/api/server';
import type { AssetOut } from '@/lib/api/types';

export const metadata: Metadata = { title: 'Lineage' };

export default async function LineagePage({
  searchParams,
}: {
  searchParams: Promise<{ asset?: string }>;
}) {
  const { asset } = await searchParams;
  const assetsResp = await serverGet<{ items: AssetOut[] }>('/api/v1/assets?limit=200&sort=name');
  return (
    <div>
      <PageHeader
        eyebrow="Data flow"
        title="Lineage"
        description="Upstream and downstream context built from OpenLineage-shaped RunEvents and dbt artifacts. Select an asset to see which jobs and datasets surround it."
        actions={<RefreshButton />}
      />
      <LineageExplorer assets={assetsResp.items} initialAssetId={asset} />
    </div>
  );
}
