/** Liveness probe for the web service (Railway / Docker health checks). */
export const dynamic = 'force-dynamic';

export function GET(): Response {
  return Response.json({ status: 'ok' });
}
