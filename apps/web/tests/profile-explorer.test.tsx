import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { ProfileExplorer } from '@/features/assets/profile-explorer';
import type { TableProfile } from '@/lib/api/types';

const PROFILE: TableProfile = {
  row_count: 3,
  column_count: 3,
  schema_fingerprint: 'abc',
  size_bytes: 2048,
  strategy: 'SAMPLE',
  is_exact: false,
  sample_percent: 10,
  collected_at: '2026-12-20T10:00:00Z',
  duration_ms: 42,
  connector: 'files:csv',
  notes: [
    'Sampled profile: each aggregate uses an independent Bernoulli sample of 10% of rows; counts are approximate, not exact full-table results.',
  ],
  columns: [
    {
      name: 'amount',
      data_type: 'DOUBLE',
      type_category: 'float',
      is_nullable: true,
      null_count: 0,
      null_percentage: 0,
      distinct_count: 3,
      min_value: 1.5,
      max_value: 30,
      mean: 12.25,
      stddev: 4.2,
      quantiles: { p25: 2, p50: 5, p75: 20 },
      histogram: [
        { lower: 1.5, upper: 4.35, count: 2 },
        { lower: 4.35, upper: 7.2, count: 0 },
      ],
    },
    {
      name: 'status',
      data_type: 'VARCHAR',
      type_category: 'string',
      is_nullable: true,
      null_count: 0,
      null_percentage: 0,
      distinct_count: 1,
      min_value: 'paid',
      max_value: 'paid',
      min_length: 4,
      max_length: 4,
      avg_length: 4,
      top_values: [{ value: 'paid', count: 3 }],
    },
    {
      name: 'created_at',
      data_type: 'TIMESTAMP',
      type_category: 'timestamp',
      is_nullable: false,
      null_percentage: 0,
      distinct_count: 3,
    },
  ],
};

describe('ProfileExplorer', () => {
  it('labels sampled profiles as approximate and shows the sample percent', () => {
    render(
      <ProfileExplorer
        table={PROFILE}
        isExact={false}
        strategy="SAMPLE"
        samplePercent={10}
        durationMs={42}
        connector="files:csv"
        notes={PROFILE.notes}
      />,
    );
    expect(screen.getByText(/APPROXIMATE · SAMPLE 10%/)).toBeInTheDocument();
    expect(screen.getByText(/counts are approximate/i)).toBeInTheDocument();
    expect(screen.getByText(/3 rows · 3 columns/)).toBeInTheDocument();
  });

  it('shows numeric stats for the selected numeric column and switches inspector on column click', () => {
    const { container } = render(
      <ProfileExplorer
        table={PROFILE}
        isExact={true}
        strategy="FULL"
        durationMs={10}
        connector="files:csv"
        notes={[]}
      />,
    );
    expect(screen.getByText('EXACT RESULTS')).toBeInTheDocument();
    expect(screen.getAllByText('Mean').length).toBeGreaterThan(0);
    expect(screen.getAllByText('12.25').length).toBeGreaterThan(0);
    // Click the string column -> inspector shows string length stats + top values.
    const table = within(container.querySelector('table') as HTMLElement);
    fireEvent.click(table.getByText('status'));
    expect(screen.getByText('Min length')).toBeInTheDocument();
    expect(screen.getByText('Top values (opt-in)')).toBeInTheDocument();
    expect(screen.getAllByText('paid').length).toBeGreaterThanOrEqual(2);
  });

  it('renders all columns in the profile table', () => {
    const { container } = render(
      <ProfileExplorer
        table={PROFILE}
        isExact={true}
        strategy="FULL"
        durationMs={10}
        connector="files:csv"
        notes={[]}
      />,
    );
    const table = within(container.querySelector('table') as HTMLElement);
    expect(table.getByText('amount')).toBeInTheDocument();
    expect(table.getByText('status')).toBeInTheDocument();
    expect(table.getByText('created_at')).toBeInTheDocument();
  });
});
