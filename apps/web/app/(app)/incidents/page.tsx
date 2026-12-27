import type { Metadata } from 'next';
import { PageHeader } from '@/components/page-header';
import { IncidentsTable } from '@/features/incidents/incidents-table';

export const metadata: Metadata = { title: 'Incidents' };

export default async function IncidentsPage({
  searchParams,
}: {
  searchParams: Promise<{ state?: string; severity?: string }>;
}) {
  const { state = '', severity = '' } = await searchParams;
  return (
    <div>
      <PageHeader
        eyebrow="Response"
        title="Incidents"
        description="Incidents deduplicate by asset and check: repeated failures update the same incident, passing runs auto-resolve it, and manual acknowledgements and resolutions are audited."
      />
      <IncidentsTable initialState={state.toUpperCase()} initialSeverity={severity.toUpperCase()} />
    </div>
  );
}
