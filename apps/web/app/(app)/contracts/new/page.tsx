import type { Metadata } from 'next';
import Link from 'next/link';
import { ArrowLeft } from 'lucide-react';
import { PageHeader } from '@/components/page-header';
import { NewContractForm } from '@/features/contracts/new-contract-form';
import { getMe, serverGet } from '@/lib/api/server';
import type { AssetOut, SourceOut } from '@/lib/api/types';
import { can } from '@/lib/permissions';

export const metadata: Metadata = { title: 'New contract' };

export default async function NewContractPage({
  searchParams,
}: {
  searchParams: Promise<{ asset_id?: string }>;
}) {
  const { asset_id } = await searchParams;
  const [me, assetsResp, sourcesResp] = await Promise.all([
    getMe(),
    serverGet<{ items: AssetOut[] }>('/api/v1/assets?limit=200&sort=name'),
    serverGet<{ items: SourceOut[] }>('/api/v1/data-sources?limit=200'),
  ]);
  return (
    <div>
      <div className="mb-4">
        <Link
          href="/contracts"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-muted hover:text-ink"
        >
          <ArrowLeft className="size-3.5" /> Contracts
        </Link>
      </div>
      <PageHeader
        eyebrow="Contract authoring"
        title="New data contract"
        description="Pick a discovered asset, shape the starter YAML, validate it against the strict schema and publish version 1."
      />
      <NewContractForm
        assets={assetsResp.items}
        sources={sourcesResp.items}
        initialAssetId={asset_id}
        canWrite={can(me.permissions, 'contracts:write')}
      />
    </div>
  );
}
