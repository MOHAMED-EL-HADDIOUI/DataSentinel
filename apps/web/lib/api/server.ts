import 'server-only';

import { cookies } from 'next/headers';
import { redirect } from 'next/navigation';
import type { MeResponse } from './types';

const INTERNAL_URL = process.env.DATASENTINEL_API_INTERNAL_URL ?? 'http://localhost:8000';

export class ServerApiError extends Error {
  status: number;
  code: string;
  fieldErrors: unknown[];
  constructor(status: number, code: string, message: string, fieldErrors: unknown[] = []) {
    super(message);
    this.status = status;
    this.code = code;
    this.fieldErrors = fieldErrors;
  }
}

type ServerGetOptions = {
  redirectOn401?: boolean;
  allow404?: boolean;
};

export async function serverGet<T>(path: string, options: ServerGetOptions = {}): Promise<T> {
  const { redirectOn401 = true, allow404 = false } = options;
  const cookieStore = await cookies();
  const cookieHeader = cookieStore
    .getAll()
    .map((c) => `${c.name}=${c.value}`)
    .join('; ');
  let response: Response;
  try {
    response = await fetch(`${INTERNAL_URL}${path}`, {
      headers: cookieHeader ? { cookie: cookieHeader } : {},
      cache: 'no-store',
    });
  } catch {
    throw new ServerApiError(503, 'api_unreachable', 'The DataSentinel API is not reachable.');
  }
  if (response.status === 401) {
    if (redirectOn401) redirect('/login');
    throw new ServerApiError(401, 'unauthenticated', 'Authentication required.');
  }
  if (response.status === 404 && allow404) {
    throw new ServerApiError(404, 'not_found', 'Not found.');
  }
  if (!response.ok) {
    let code = 'request_failed';
    let message = `Request failed (HTTP ${response.status})`;
    let fieldErrors: unknown[] = [];
    try {
      const body = (await response.json()) as {
        error?: { code?: string; message?: string; field_errors?: unknown[] };
      };
      if (body.error) {
        code = body.error.code ?? code;
        message = body.error.message ?? message;
        fieldErrors = body.error.field_errors ?? [];
      }
    } catch {
      // keep defaults
    }
    throw new ServerApiError(response.status, code, message, fieldErrors);
  }
  return (await response.json()) as T;
}

export async function getMe(options: ServerGetOptions = {}): Promise<MeResponse> {
  return serverGet<MeResponse>('/api/v1/auth/me', options);
}

export async function getBootstrapStatus(): Promise<{ bootstrapped: boolean; version: string }> {
  const response = await fetch(`${INTERNAL_URL}/api/v1/auth/bootstrap-status`, {
    cache: 'no-store',
  });
  if (!response.ok)
    throw new ServerApiError(response.status, 'request_failed', 'Unable to reach the API.');
  return (await response.json()) as { bootstrapped: boolean; version: string };
}

export async function getOptionalMe(): Promise<MeResponse | null> {
  try {
    return await getMe({ redirectOn401: false });
  } catch (error) {
    if (error instanceof ServerApiError) return null;
    throw error;
  }
}
