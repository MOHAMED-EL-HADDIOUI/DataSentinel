import type { Metadata } from 'next';
import { redirect } from 'next/navigation';
import { getBootstrapStatus, getOptionalMe } from '@/lib/api/server';
import { LoginForm } from '@/features/auth/login-form';

export const metadata: Metadata = { title: 'Sign in' };

export default async function LoginPage() {
  let bootstrapped = true;
  let apiReachable = true;
  try {
    bootstrapped = (await getBootstrapStatus()).bootstrapped;
  } catch {
    apiReachable = false;
  }
  if (apiReachable && !bootstrapped) redirect('/setup');
  const me = await getOptionalMe();
  if (me) redirect('/overview');
  return (
    <>
      {!apiReachable ? (
        <div className="mb-5 rounded-xl border border-[#efc0ba] bg-danger-soft px-4 py-3 text-[13px] leading-relaxed text-danger">
          The DataSentinel API is not reachable. Start the backend with{' '}
          <span className="font-mono">scripts/dev-services.sh start</span> and reload this page.
        </div>
      ) : null}
      <LoginForm />
    </>
  );
}
