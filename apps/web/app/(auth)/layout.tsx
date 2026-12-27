import { ShieldCheck } from 'lucide-react';

const highlights = [
  [
    'Profile at the source',
    'Aggregated metrics only — raw rows never leave your warehouse or files.',
  ],
  [
    'Versioned contracts',
    'Strict YAML rules for schema, completeness, uniqueness, validity and freshness.',
  ],
  [
    'Explainable incidents',
    'Every alert shows the rule, observed value, baseline and evidence behind it.',
  ],
  ['Lineage aware', 'OpenLineage-compatible context connects failures to downstream assets.'],
];

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[1.05fr_1fr]">
      <div className="dark-grid relative hidden flex-col justify-between overflow-hidden bg-sidebar p-10 text-sidebar-ink lg:flex xl:p-14">
        <div className="flex items-center gap-3">
          <span className="flex size-10 items-center justify-center rounded-xl bg-brand text-white">
            <ShieldCheck className="size-5" />
          </span>
          <div>
            <div className="text-[15px] font-semibold tracking-tight text-white">DataSentinel</div>
            <div className="text-[11px] font-medium uppercase tracking-[0.16em] text-sidebar-muted">
              Open Data Quality &amp; Observability
            </div>
          </div>
        </div>
        <div className="max-w-xl space-y-8">
          <div className="space-y-4">
            <div className="inline-flex items-center gap-2 rounded-full border border-sidebar-line bg-sidebar-raised px-3 py-1 text-[11px] font-medium uppercase tracking-[0.16em] text-[#5eead4]">
              Local-first · Privacy by default
            </div>
            <h1 className="text-balance text-4xl font-semibold leading-[1.08] tracking-tight text-white xl:text-[44px]">
              Detect data problems before they become business problems.
            </h1>
          </div>
          <dl className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
            {highlights.map(([title, body]) => (
              <div key={title} className="border-l border-sidebar-line pl-4">
                <dt className="text-[13px] font-semibold text-white">{title}</dt>
                <dd className="mt-1 text-[12.5px] leading-relaxed text-sidebar-muted">{body}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div className="flex items-center gap-4 text-[12px] text-sidebar-muted">
          <span>Apache-2.0</span>
          <span className="size-1 rounded-full bg-sidebar-line" aria-hidden />
          <span>Deterministic checks work without any LLM or external API.</span>
        </div>
        <div
          className="pointer-events-none absolute -right-28 -top-28 size-80 rounded-full bg-brand/20 blur-3xl"
          aria-hidden
        />
      </div>
      <div className="flex items-center justify-center px-5 py-10 sm:px-10">
        <div className="w-full max-w-[420px]">{children}</div>
      </div>
    </div>
  );
}
