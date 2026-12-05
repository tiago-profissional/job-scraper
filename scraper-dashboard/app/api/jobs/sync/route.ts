import { NextResponse } from "next/server";

import { isAuthorizedBearer } from "@/lib/security";

const MAX_BODY_BYTES = 5 * 1024 * 1024;
const MAX_JOBS = 5000;

export async function POST(request: Request) {
  // Segredo compartilhado entre o GitHub Actions e a Vercel (falha fechado).
  if (!isAuthorizedBearer(request, process.env.SCRAPER_API_SECRET)) {
    return NextResponse.json({ error: "Não autorizado" }, { status: 401 });
  }

  const declared = Number(request.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) {
    return NextResponse.json({ error: "Payload muito grande" }, { status: 413 });
  }

  try {
    const raw = await request.text();
    if (Buffer.byteLength(raw) > MAX_BODY_BYTES) {
      return NextResponse.json({ error: "Payload muito grande" }, { status: 413 });
    }
    const jobs: unknown = JSON.parse(raw);

    if (!Array.isArray(jobs) || jobs.length > MAX_JOBS) {
      return NextResponse.json({ error: "Payload inválido" }, { status: 400 });
    }

    // TODO: Salvar/atualizar vagas no banco de dados (ex: Supabase, Prisma, Vercel KV)
    console.log(`[Sync Successful] ${jobs.length} vagas recebidas do scraper Python.`);

    return NextResponse.json({
      success: true,
      received: jobs.length,
      timestamp: new Date().toISOString(),
    });
  } catch (error) {
    console.error("Erro na rota de sync:", error instanceof Error ? error.name : "UNKNOWN");
    return NextResponse.json({ error: "Erro ao processar dados" }, { status: 400 });
  }
}
