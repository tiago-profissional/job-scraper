import type { RowDataPacket } from "mysql2";

import pool from "@/lib/db";
import { safeHttpUrl } from "@/lib/security";

export interface JobRecord extends RowDataPacket {
  id: number;
  source: string;
  source_url: string | null;
  apply_url: string | null;
  title: string;
  company: string | null;
  description: string | null;
  work_mode: string | null;
  seniority: string | null;
  employment_type: string | null;
  city: string | null;
  state: string | null;
  published_at: Date | string | null;
  fetched_at: Date | string | null;
}

export const DEFAULT_JOBS_LIMIT = 200;
export const MAX_JOBS_LIMIT = 500;

export async function getJobs(
  limit = DEFAULT_JOBS_LIMIT,
  offset = 0,
): Promise<JobRecord[]> {
  const safeLimit = Math.min(Math.max(Math.trunc(limit) || DEFAULT_JOBS_LIMIT, 1), MAX_JOBS_LIMIT);
  const safeOffset = Math.max(Math.trunc(offset) || 0, 0);
  const [rows] = await pool.query<JobRecord[]>(`
    SELECT
      id, source, source_url, apply_url, title, company, description,
      work_mode, seniority, employment_type, city, state, published_at,
      fetched_at
    FROM jobs
    ORDER BY COALESCE(published_at, fetched_at) DESC, id DESC
    LIMIT ? OFFSET ?
  `, [safeLimit, safeOffset]);

  // Defesa em profundidade: links só http(s) (bloqueia javascript:/data:).
  return rows.map((row) => ({
    ...row,
    apply_url: safeHttpUrl(row.apply_url),
    source_url: safeHttpUrl(row.source_url),
  })) as JobRecord[];
}
