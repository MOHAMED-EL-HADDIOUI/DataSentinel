import * as React from 'react';
import { Badge, type BadgeProps } from '@/components/ui/badge';
import { cn } from '@/lib/utils';

type Tone = NonNullable<BadgeProps['variant']>;

const STATUS_TONES: Record<string, Tone> = {
  // Checks & runs
  PASSED: 'ok',
  SUCCEEDED: 'ok',
  FAILED: 'danger',
  ERROR: 'warn',
  SKIPPED: 'neutral',
  QUEUED: 'neutral',
  RUNNING: 'info',
  CANCELLED: 'neutral',
  TIMED_OUT: 'warn',
  // Health
  HEALTHY: 'ok',
  WARNING: 'warn',
  CRITICAL: 'danger',
  UNKNOWN: 'neutral',
  // Incidents
  OPEN: 'danger',
  ACKNOWLEDGED: 'warn',
  RESOLVED: 'ok',
  INFO: 'info',
  // Sources / contracts / channels / deliveries
  OK: 'ok',
  UNTESTED: 'neutral',
  ACTIVE: 'ok',
  DISABLED: 'neutral',
  PENDING: 'warn',
  SENT: 'ok',
  WEBHOOK: 'info',
  EMAIL: 'neutral',
  // Run kinds
  VALIDATION: 'brand',
  PROFILE: 'info',
  DISCOVERY: 'neutral',
};

const PULSE_STATUSES = new Set(['RUNNING', 'QUEUED', 'OPEN']);

export function StatusBadge({
  status,
  className,
  size = 'md',
  label,
}: {
  status: string | null | undefined;
  className?: string;
  size?: 'sm' | 'md';
  label?: React.ReactNode;
}) {
  const value = (status ?? 'UNKNOWN').toUpperCase();
  const tone = STATUS_TONES[value] ?? 'neutral';
  return (
    <Badge variant={tone} size={size} className={cn('gap-1.5 font-mono tracking-tight', className)}>
      <span
        className={cn(
          'size-1.5 rounded-full bg-current opacity-80',
          PULSE_STATUSES.has(value) && 'animate-pulse-dot',
        )}
        aria-hidden
      />
      {label ?? value.replace('_', ' ')}
    </Badge>
  );
}
