import * as React from 'react';
import Link from 'next/link';
import { cn } from '@/lib/utils';

export type LinkTab = { key: string; label: string; href: string; count?: number };

export function LinkTabs({
  tabs,
  active,
  className,
}: {
  tabs: LinkTab[];
  active: string;
  className?: string;
}) {
  return (
    <nav
      aria-label="Section tabs"
      className={cn('scrollbar-thin -mx-1 overflow-x-auto px-1 pb-1', className)}
    >
      <div className="inline-flex items-center gap-1 rounded-xl border border-line bg-surface p-1">
        {tabs.map((tab) => {
          const isActive = tab.key === active;
          return (
            <Link
              key={tab.key}
              href={tab.href}
              aria-current={isActive ? 'page' : undefined}
              className={cn(
                'inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-[13px] font-medium transition-colors',
                isActive ? 'bg-ink text-white shadow-sm' : 'text-muted hover:text-ink',
              )}
            >
              {tab.label}
              {typeof tab.count === 'number' ? (
                <span
                  className={cn(
                    'rounded-full px-1.5 py-0.5 font-mono text-[10px] leading-none',
                    isActive ? 'bg-white/15 text-white' : 'bg-neutral-soft text-ink-soft',
                  )}
                >
                  {tab.count}
                </span>
              ) : null}
            </Link>
          );
        })}
      </div>
    </nav>
  );
}
