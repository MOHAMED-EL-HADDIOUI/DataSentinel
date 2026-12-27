import createClient, { type Middleware } from 'openapi-fetch';
import type { paths } from './schema';
import type { ApiErrorEnvelope } from './types';

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || '/api/backend';

function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1] ?? '') : null;
}

const csrfMiddleware: Middleware = {
  onRequest({ request }) {
    const method = request.method.toUpperCase();
    if (method !== 'GET' && method !== 'HEAD') {
      const token = readCookie('ds_csrf');
      if (token) request.headers.set('X-CSRF-Token', token);
    }
    return request;
  },
};

export const api = createClient<paths>({
  baseUrl: API_BASE_URL,
  credentials: 'include',
});
api.use(csrfMiddleware);

export type ApiFailure = {
  code: string;
  message: string;
  status: number;
  fieldErrors: { path: string; message: string; line?: number | null; column?: number | null }[];
  requestId?: string | null;
};

export function toApiFailure(error: unknown, response?: Response): ApiFailure {
  const status = response?.status ?? 0;
  if (error && typeof error === 'object' && 'error' in error) {
    const envelope = error as ApiErrorEnvelope;
    return {
      code: envelope.error.code,
      message: envelope.error.message,
      status,
      fieldErrors: envelope.error.field_errors ?? [],
      requestId: envelope.error.request_id,
    };
  }
  if (status >= 500) {
    return {
      code: 'server_error',
      message: 'The DataSentinel API is unavailable right now.',
      status,
      fieldErrors: [],
    };
  }
  return {
    code: 'request_failed',
    message: error instanceof Error ? error.message : 'The request failed.',
    status,
    fieldErrors: [],
  };
}

export function failureMessage(failure: ApiFailure): string {
  if (failure.fieldErrors.length > 0) {
    const first = failure.fieldErrors[0];
    if (first) {
      const where = first.line ? ` (line ${first.line})` : first.path ? ` (${first.path})` : '';
      return `${failure.message}: ${first.message}${where}`;
    }
  }
  return failure.message;
}
