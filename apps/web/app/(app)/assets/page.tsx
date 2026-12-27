import type { Metadata } from 'next';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { AssetsTable } from '@/features/assets/assets-table';
import { can } from '@/lib/permissions';
import { getMe } from '@/lib/api/server';

export const metadata: Metadata = { title: 'Data Assets' };

export default async function AssetsPage() {
  const me = await getMe();
  return (
    <div>
      <PageHeader
        eyebrow="Catalogue"
        title="Data assets"
        description="Every table, view and file discovered across your sources. Open an asset to inspect its schema, profile history, contracts and lineage."
        actions={<RefreshButton />}
      />
      <AssetsTable canWriteContract={can(me.permissions, 'contracts:write')} />
    </div>
  );
}
