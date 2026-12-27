import type { Metadata } from 'next';
import { redirect } from 'next/navigation';
import { getBootstrapStatus } from '@/lib/api/server';
import { SetupForm } from '@/features/auth/setup-form';

export const metadata: Metadata = { title: 'Create workspace' };

export default async function SetupPage() {
  let bootstrapped = false;
  let apiReachable = true;
  try {
    bootstrapped = (await getBootstrapStatus()).bootstrapped;
  } catch {
    apiReachable = false;
  }
  if (apiReachable && bootstrapped) redirect('/login');
  return (
    <>
      {!apiReachable ? (
        <div className="mb-5 rounded-xl border border-[#efc0ba] bg-danger-soft px-4 py-3 text-[13px] leading-relaxed text-danger">
          The DataSentinel API is not reachable. Start the backend with{' '}
          <span className="font-mono">scripts/dev-services.sh start</span> and reload this page.
        </div>
      ) : null}
      <SetupForm />
    </>
  );
}
