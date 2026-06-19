"use client";

import type { Decision } from "@/app/api/decisions/route";

interface StatsBarProps {
  latest: Decision | null;
  decisions?: Decision[];
}

function todayTrades(decisions: Decision[]): number {
  const utcMidnight = new Date();
  utcMidnight.setUTCHours(0, 0, 0, 0);
  return decisions
    .filter((d) => new Date(d.ts) >= utcMidnight)
    .reduce((count, d) => {
      const tradingActions = d.actions.filter(
        (a) => a.type === "BUY" || a.type === "SELL"
      );
      return count + tradingActions.length;
    }, 0);
}

function fgColor(fg: number): string {
  if (fg <= 24) return "#10b981";
  if (fg <= 49) return "#22d3ee";
  if (fg <= 74) return "#f59e0b";
  return "#ef4444";
}

function fgLabel(fg: number): string {
  if (fg <= 24) return "Extreme Fear";
  if (fg <= 49) return "Fear";
  if (fg <= 74) return "Greed";
  return "Extreme Greed";
}

export function StatsBar({ latest, decisions = [] }: StatsBarProps) {
  if (!latest) {
    return (
      <div
        className="rounded-xl p-4"
        style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.06)" }}
      >
        <div style={{ color: "#6b7280", fontSize: "14px" }}>Loading portfolio state...</div>
      </div>
    );
  }

  // drawdown_pct is stored as a percentage (e.g., 15.0 means 15%)
  const ddColor =
    latest.drawdown_pct > 15 ? "#ef4444" : latest.drawdown_pct > 5 ? "#f59e0b" : "#10b981";

  const items: { label: string; value: string; color: string; sub?: string }[] = [
    { label: "NAV", value: `$${latest.nav_usd.toFixed(2)}`, color: "#ededed" },
    { label: "Peak", value: `$${latest.peak_nav_usd.toFixed(2)}`, color: "#ededed" },
    {
      label: "Drawdown",
      value: `${latest.drawdown_pct.toFixed(2)}%`,
      color: ddColor,
      sub: latest.drawdown_pct === 0 ? "no drawdown" : undefined,
    },
    { label: "r(DD)", value: latest.governor_r.toFixed(3), color: "#22d3ee", sub: "risk fraction" },
    {
      label: "F&G",
      value: String(latest.fear_greed),
      color: fgColor(latest.fear_greed),
      sub: fgLabel(latest.fear_greed),
    },
    { label: "Scanned", value: String(latest.signals_scanned), color: "#ededed", sub: "tokens" },
  ];

  const tradesToday = todayTrades(decisions);
  const MIN_DAILY_ROUNDTRIP = 2; // buy + sell = 2 trade actions
  const tradesColor = tradesToday >= MIN_DAILY_ROUNDTRIP ? "#10b981" : tradesToday > 0 ? "#f59e0b" : "#ef4444";
  const tradesLabel = tradesToday >= MIN_DAILY_ROUNDTRIP ? "round-trip done" : `${MIN_DAILY_ROUNDTRIP - tradesToday} more needed`;

  return (
    <div
      className="grid grid-cols-3 lg:grid-cols-7"
      style={{
        gap: "1px",
        backgroundColor: "rgba(255,255,255,0.04)",
        border: "1px solid rgba(255,255,255,0.06)",
        borderRadius: "12px",
        overflow: "hidden",
      }}
    >
      {items.map((item) => (
        <div key={item.label} className="px-5 py-4" style={{ backgroundColor: "#0a0b0d" }}>
          <div
            style={{
              fontSize: "10px",
              textTransform: "uppercase",
              letterSpacing: "0.1em",
              color: "#6b7280",
              marginBottom: "4px",
            }}
          >
            {item.label}
          </div>
          <div className="num" style={{ fontSize: "20px", fontWeight: 600, color: item.color }}>
            {item.value}
          </div>
          {item.sub && <div style={{ fontSize: "10px", color: "#6b7280", marginTop: "2px" }}>{item.sub}</div>}
        </div>
      ))}
      {/* Trades Today: daily round-trip compliance indicator */}
      <div className="px-5 py-4" style={{ backgroundColor: "#0a0b0d" }}>
        <div
          style={{
            fontSize: "10px",
            textTransform: "uppercase",
            letterSpacing: "0.1em",
            color: "#6b7280",
            marginBottom: "4px",
          }}
        >
          Trades Today
        </div>
        <div className="num" style={{ fontSize: "20px", fontWeight: 600, color: tradesColor }}>
          {tradesToday}
        </div>
        <div style={{ fontSize: "10px", color: tradesColor, marginTop: "2px" }}>{tradesLabel}</div>
      </div>
    </div>
  );
}
