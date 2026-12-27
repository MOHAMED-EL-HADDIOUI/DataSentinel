import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { StatusBadge } from '@/components/status-badge';
import { ValidationPanel } from '@/components/validation-panel';
import { EmptyState } from '@/components/empty-state';

describe('StatusBadge', () => {
  it.each([
    ['PASSED', 'PASSED'],
    ['SUCCEEDED', 'SUCCEEDED'],
    ['FAILED', 'FAILED'],
    ['TIMED_OUT', 'TIMED OUT'],
    ['HEALTHY', 'HEALTHY'],
    ['CRITICAL', 'CRITICAL'],
  ])('renders %s with a label', (status, label) => {
    render(<StatusBadge status={status} />);
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it('renders a custom label and falls back for unknown statuses', () => {
    render(<StatusBadge status="SOMETHING_NEW" label="Custom label" />);
    expect(screen.getByText('Custom label')).toBeInTheDocument();
  });
});

describe('ValidationPanel', () => {
  it('renders nothing when idle', () => {
    const { container } = render(<ValidationPanel state="idle" errors={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders a success message', () => {
    render(<ValidationPanel state="valid" errors={[]} successMessage="Parsed cleanly" />);
    expect(screen.getByText('Contract is valid')).toBeInTheDocument();
    expect(screen.getByText('Parsed cleanly')).toBeInTheDocument();
  });

  it('lists line, path and message for issues', () => {
    render(
      <ValidationPanel
        state="invalid"
        errors={[
          {
            path: 'checks[0].severity',
            message: 'Input should be INFO, WARNING, ERROR or CRITICAL',
            line: 7,
            column: 5,
          },
          {
            path: 'checks[2].type',
            message: 'Input should be a valid enum value',
            line: 12,
            column: null,
          },
        ]}
      />,
    );
    expect(screen.getByText('2 validation issues found')).toBeInTheDocument();
    expect(screen.getByText('line 7:5')).toBeInTheDocument();
    expect(screen.getByText('checks[0].severity')).toBeInTheDocument();
    expect(screen.getByText('line 12')).toBeInTheDocument();
    expect(screen.getByText('Input should be a valid enum value')).toBeInTheDocument();
  });
});

describe('EmptyState', () => {
  it('renders title, description and action', () => {
    render(
      <EmptyState
        title="Nothing here"
        description="Try again"
        action={<button type="button">Act</button>}
      />,
    );
    expect(screen.getByText('Nothing here')).toBeInTheDocument();
    expect(screen.getByText('Try again')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Act' })).toBeInTheDocument();
  });
});
