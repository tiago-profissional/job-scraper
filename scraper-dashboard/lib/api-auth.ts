import { createHash, timingSafeEqual } from "node:crypto";

const digest = (value: string) => createHash("sha256").update(value).digest();

/** Exige `Authorization: Bearer <SCRAPER_API_SECRET>`. Sem segredo configurado, nega tudo. */
export function isAuthorized(request: Request) {
  const secret = process.env.SCRAPER_API_SECRET?.trim();
  if (!secret || secret.length < 24) return false;
  const header = request.headers.get("authorization") ?? "";
  return timingSafeEqual(digest(header), digest(`Bearer ${secret}`));
}
