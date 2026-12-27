import type { Metadata } from 'next';
import { PageHeader } from '@/components/page-header';
import { RunsTable } from '@/features/runs/runs-table';

export const metadata: Metadata = { title: 'Runs' };

export default function RunsPage() {
  return (
    <div>
      <PageHeader
        eyebrow="Executions"
        title="Runs"
        description="Every discovery, profile and validation execution with durable state, retry attempts, durations and recorded outcomes."
      />
      <RunsTable />
    </div>
  );
}
