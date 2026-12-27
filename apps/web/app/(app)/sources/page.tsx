import type { Metadata } from 'next';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { SourcesView } from '@/features/sources/sources-view';
import { getMe } from '@/lib/api/server';
import { can } from '@/lib/permissions';

export const metadata: Metadata = { title: 'Data Sources' };

export default async function SourcesPage() {
  const me = await getMe();
  return (
    <div>
      <PageHeader
        eyebrow="Connections"
        title="Data sources"
        description="Register the databases and files DataSentinel may inspect. Checks and profiles execute at the source; only aggregate metrics and metadata are stored."
        actions={<RefreshButton />}
      />
      <SourcesView canWrite={can(me.permissions, 'sources:write')} />
    </div>
  );
}
