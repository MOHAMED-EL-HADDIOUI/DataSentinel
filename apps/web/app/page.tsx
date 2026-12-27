import { redirect } from 'next/navigation';
import { getBootstrapStatus, getOptionalMe } from '@/lib/api/server';

export default async function RootPage() {
  let bootstrapped = false;
  try {
    bootstrapped = (await getBootstrapStatus()).bootstrapped;
  } catch {
    // API not reachable: send the user to the login screen which explains the problem.
    redirect('/login');
  }
  if (!bootstrapped) redirect('/setup');
  const me = await getOptionalMe();
  if (!me) redirect('/login');
  redirect('/overview');
}
