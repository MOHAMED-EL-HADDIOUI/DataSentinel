import { cn } from '@/lib/utils';

type Loader3DProps = {
  label?: string;
  className?: string;
};

/**
 * Lightweight CSS-only 3D loader used during route transitions and app startup.
 * The animation runs on transform/opacity only and degrades to a calm static
 * cube with a soft opacity pulse when reduced motion is requested.
 */
export function Loader3D({ label = 'Loading workspace…', className }: Loader3DProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        'inline-flex flex-col items-center gap-3 rounded-2xl border border-line bg-surface/85 px-8 py-7 shadow-card backdrop-blur-sm',
        className,
      )}
    >
      <div className="ds-loader__scene" aria-hidden="true">
        <span className="ds-loader__halo" />
        <span className="ds-loader__orbit ds-loader__orbit--one">
          <span className="ds-loader__ring" />
        </span>
        <span className="ds-loader__orbit ds-loader__orbit--two">
          <span className="ds-loader__ring" />
        </span>
        <span className="ds-loader__float">
          <span className="ds-loader__cube">
            <span className="ds-loader__face ds-loader__face--front" />
            <span className="ds-loader__face ds-loader__face--back" />
            <span className="ds-loader__face ds-loader__face--right" />
            <span className="ds-loader__face ds-loader__face--left" />
            <span className="ds-loader__face ds-loader__face--top" />
            <span className="ds-loader__face ds-loader__face--bottom" />
          </span>
        </span>
      </div>
      <div className="flex flex-col items-center gap-1">
        <span className="text-[10px] font-semibold uppercase tracking-[0.18em] text-brand">
          DataSentinel
        </span>
        <span className="text-[13px] font-medium text-ink-soft">{label}</span>
      </div>
    </div>
  );
}
