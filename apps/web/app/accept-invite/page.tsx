import type { Metadata } from 'next';
import { AcceptInviteForm } from '@/features/auth/accept-invite-form';

export const metadata: Metadata = { title: 'Accept invitation' };

export default async function AcceptInvitePage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token } = await searchParams;
  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="w-full max-w-md rounded-2xl border border-line bg-surface px-6 py-8 shadow-card sm:px-8">
        <AcceptInviteForm token={token ?? ''} />
      </div>
    </main>
  );
}
