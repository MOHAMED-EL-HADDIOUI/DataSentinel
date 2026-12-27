import { NextResponse, type NextRequest } from 'next/server';

// Runtime reverse proxy to the FastAPI control plane. Keeping the proxy as a
// route handler (instead of build-time rewrites) lets one web image talk to any
// API host configured at container start via DATASENTINEL_API_INTERNAL_URL.
const INTERNAL_URL = () =>
  (process.env.DATASENTINEL_API_INTERNAL_URL ?? 'http://localhost:8000').replace(/\/$/, '');

const HOP_BY_HOP = new Set([
  'host',
  'connection',
  'keep-alive',
  'transfer-encoding',
  'upgrade',
  'content-length',
  'accept-encoding',
  'te',
  'trailer',
  'proxy-authorization',
  'proxy-authenticate',
]);

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await context.params;
  const target = `${INTERNAL_URL()}/${path.map(encodeURIComponent).join('/')}${request.nextUrl.search}`;

  const headers = new Headers();
  request.headers.forEach((value, key) => {
    if (HOP_BY_HOP.has(key.toLowerCase())) return;
    headers.set(key, value);
  });
  headers.set('x-forwarded-host', request.headers.get('host') ?? '');
  headers.set('x-forwarded-proto', request.nextUrl.protocol.replace(':', ''));

  const init: RequestInit = {
    method: request.method,
    headers,
    redirect: 'manual',
    cache: 'no-store',
  };
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    init.body = await request.arrayBuffer();
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch {
    return NextResponse.json(
      { error: { code: 'api_unreachable', message: 'The DataSentinel API is not reachable.' } },
      { status: 502 },
    );
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (HOP_BY_HOP.has(lower) || lower === 'set-cookie' || lower === 'content-encoding') return;
    responseHeaders.append(key, value);
  });
  for (const cookie of upstream.headers.getSetCookie()) {
    responseHeaders.append('set-cookie', cookie);
  }
  // 204/205/304 responses must not carry a body; undici rejects constructing
  // a Response with a body for these statuses.
  const nullBodyStatuses = new Set([204, 205, 304]);
  const body = nullBodyStatuses.has(upstream.status) ? null : await upstream.arrayBuffer();
  return new NextResponse(body, { status: upstream.status, headers: responseHeaders });
}

export {
  proxy as DELETE,
  proxy as GET,
  proxy as HEAD,
  proxy as OPTIONS,
  proxy as PATCH,
  proxy as POST,
  proxy as PUT,
};
