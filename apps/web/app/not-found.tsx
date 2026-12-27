import Link from 'next/link';
import { Compass } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button';

export default function NotFound() {
  return (
    <div className="flex min-h-screen items-center justify-center px-6">
      <div className="max-w-md text-center">
        <div className="mx-auto mb-5 flex size-12 items-center justify-center rounded-2xl border border-line bg-surface text-brand">
          <Compass className="size-6" />
        </div>
        <div className="font-mono text-[12px] font-semibold uppercase tracking-[0.18em] text-brand">
          404 · Not found
        </div>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight">We couldn’t find that page</h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          The asset, contract, run or incident may have been removed, or the link is incorrect.
        </p>
        <Link href="/overview" className={`${buttonVariants({ size: 'md' })} mt-6`}>
          Back to overview
        </Link>
      </div>
    </div>
  );
}
