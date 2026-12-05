import { NextResponse } from "next/server";

import { getJobs } from "@/lib/jobs";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  try {
    const { searchParams } = new URL(request.url);
    const jobs = await getJobs(
      Number(searchParams.get("limit")) || undefined,
      Number(searchParams.get("offset")) || 0,
    );
    return NextResponse.json({ jobs });
  } catch (error) {
    console.error("Failed to load jobs from MySQL:", error);
    return NextResponse.json(
      { error: "Não foi possível carregar as vagas do MySQL." },
      { status: 500 }
    );
  }
}
