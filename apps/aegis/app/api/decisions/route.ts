import { NextResponse } from "next/server";
import fs from "fs";
import path from "path";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export interface Action {
  type: "BUY" | "SELL" | "HOLD" | "SCAN";
  symbol?: string;
  amount_usd?: number;
  price?: number;
  tx_hash?: string;
  bscscan_url?: string;
  x402_receipt?: string;
  reject_code?: string;
  reason?: string;
  conviction?: number;
}

export interface Decision {
  timestamp: string;
  ts: string;
  fear_greed: number;
  nav_usd: number;
  peak_nav_usd: number;
  drawdown_pct: number;
  governor_r: number;
  signals_scanned: number;
  actions: Action[];
}

function resolveDecisionsPath(): string {
  // apps/aegis runs from its own dir; the data lives in the monorepo at
  // build/domains/aegis/metrics/decisions.jsonl. Resolve relative first so the
  // app is portable, then fall back to the known absolute path.
  const candidates = [
    path.resolve(process.cwd(), "../../domains/aegis/metrics/decisions.jsonl"),
    path.resolve(process.cwd(), "../../../domains/aegis/metrics/decisions.jsonl"),
    "/Users/kamal/Desktop/BNB/build/domains/aegis/metrics/decisions.jsonl",
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return candidates[candidates.length - 1];
}

export async function GET() {
  const filePath = resolveDecisionsPath();

  if (!fs.existsSync(filePath)) {
    return NextResponse.json(
      { error: "decisions.jsonl not found", decisions: [], count: 0 },
      { status: 404 }
    );
  }

  try {
    const raw = fs.readFileSync(filePath, "utf-8").trim();
    const lines = raw.length ? raw.split("\n").filter(Boolean) : [];
    const decisions: Decision[] = lines
      .map((line) => {
        try {
          return JSON.parse(line) as Decision;
        } catch (err) {
          console.error("[aegis/api/decisions] skipped malformed line:", err);
          return null;
        }
      })
      .filter((d): d is Decision => d !== null)
      .reverse(); // newest first

    return NextResponse.json({ decisions, count: decisions.length });
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    console.error("[aegis/api/decisions] read error:", msg);
    return NextResponse.json({ error: msg, decisions: [], count: 0 }, { status: 500 });
  }
}
