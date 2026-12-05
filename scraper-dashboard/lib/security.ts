import { timingSafeEqual } from "node:crypto";

/**
 * Compara o header Authorization com "Bearer <segredo>" em tempo constante.
 * Falha FECHADO: se o segredo não estiver configurado (ou for curto), nega
 * sempre. Antes, com SCRAPER_API_SECRET ausente, o header "Bearer undefined"
 * era aceito.
 */
export function isAuthorizedBearer(request: Request, secret: string | undefined) {
  const expected = secret?.trim();
  if (!expected || expected.length < 16) return false;

  const header = request.headers.get("authorization") ?? "";
  const prefix = "Bearer ";
  if (!header.startsWith(prefix)) return false;

  const provided = Buffer.from(header.slice(prefix.length));
  const wanted = Buffer.from(expected);
  return provided.length === wanted.length && timingSafeEqual(provided, wanted);
}

/** Aceita apenas URLs http(s); qualquer outra coisa (javascript:, data:) vira null. */
export function safeHttpUrl(value: unknown) {
  if (typeof value !== "string" || value.length > 2048) return null;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : null;
  } catch {
    return null;
  }
}

type Bucket = { count: number; resetAt: number };
const buckets = new Map<string, Bucket>();

/** Rate limit em memória (por instância). Para limite estrito, use Redis/MySQL. */
export function rateLimit(key: string, limit: number, windowMs: number) {
  const now = Date.now();
  if (buckets.size > 10_000) {
    for (const [k, b] of buckets) if (b.resetAt <= now) buckets.delete(k);
  }
  const bucket = buckets.get(key);
  if (!bucket || bucket.resetAt <= now) {
    buckets.set(key, { count: 1, resetAt: now + windowMs });
    return true;
  }
  if (bucket.count >= limit) return false;
  bucket.count += 1;
  return true;
}
