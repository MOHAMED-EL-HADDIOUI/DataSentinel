import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import type { ValidationIssueOut } from '@/lib/api/types';

export function ValidationPanel({
  state,
  errors,
  successMessage,
}: {
  state: 'idle' | 'valid' | 'invalid';
  errors: ValidationIssueOut[];
  successMessage?: string;
}) {
  if (state === 'idle') return null;
  if (state === 'valid') {
    return (
      <div
        className="flex items-start gap-2.5 rounded-xl border border-[#b9e0d9] bg-ok-soft px-4 py-3 text-[13px] text-ok"
        role="status"
      >
        <CheckCircle2 className="mt-0.5 size-4 shrink-0" />
        <div>
          <div className="font-medium">Contract is valid</div>
          {successMessage ? (
            <div className="mt-0.5 text-[12.5px] text-ok/90">{successMessage}</div>
          ) : null}
        </div>
      </div>
    );
  }
  return (
    <div
      className="rounded-xl border border-[#efc0ba] bg-danger-soft px-4 py-3 text-danger"
      role="alert"
    >
      <div className="flex items-center gap-2 text-[13px] font-semibold">
        <AlertTriangle className="size-4" />
        {errors.length} validation {errors.length === 1 ? 'issue' : 'issues'} found
      </div>
      <ul className="mt-2.5 space-y-1.5">
        {errors.map((issue, index) => (
          <li
            key={index}
            className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 rounded-lg bg-paper/70 px-3 py-2 text-[12.5px] leading-relaxed"
          >
            <span className="rounded bg-danger/10 px-1.5 py-0.5 font-mono text-[11px] font-semibold">
              {issue.line
                ? `line ${issue.line}${issue.column ? `:${issue.column}` : ''}`
                : issue.path || 'contract'}
            </span>
            <span className="font-mono text-[11.5px] text-danger/80">{issue.path}</span>
            <span className="w-full text-ink">{issue.message}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
