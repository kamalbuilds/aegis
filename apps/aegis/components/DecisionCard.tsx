"use client";

import type { Decision, Action } from "@/app/api/decisions/route";

const TYPE_STYLES: Record<string, { color: string; bg: string }> = {
  BUY: { color: "#10b981", bg: "rgba(16,185,129,0.1)" },
  SELL: { color: "#ef4444", bg: "rgba(239,68,68,0.1)" },
  HOLD: { color: "#f59e0b", bg: "rgba(245,158,11,0.1)" },
  SCAN: { color: "#6b7280", bg: "rgba(107,114,128,0.08)" },
};

function ActionBadge({ action }: { action: Action }) {
  const s = TYPE_STYLES[action.type] ?? TYPE_STYLES.SCAN;
  return (
    <span
      className="inline-flex items-center gap-1 px-2 py-0.5 rounded font-mono"
      style={{
        fontSize: "11px",
        color: s.color,
        backgroundColor: s.bg,
        border: `1px solid ${s.color}22`,
        fontWeight: 500,
      }}
    >
      <span
        style={{ width: "6px", height: "6px", borderRadius: "50%", backgroundColor: s.color, display: "inline-block" }}
      />
      {action.type}
      {action.symbol ? ` ${action.symbol}` : ""}
    </span>
  );
}

function rel(ts: string): string {
  const diff = Date.now() - new Date(ts).getTime();
  const m = Math.floor(diff / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function fgColor(fg: number): string {
  if (fg <= 24) return "#10b981";
  if (fg <= 49) return "#22d3ee";
  if (fg <= 74) return "#f59e0b";
  return "#ef4444";
}

interface DecisionCardProps {
  decision: Decision;
  onClick?: () => void;
  selected?: boolean;
}

export function DecisionCard({ decision, onClick, selected }: DecisionCardProps) {
  // drawdown_pct is stored as a percentage (e.g., 15.0 means 15%)
  const stats: { label: string; value: string; color: string }[] = [
    { label: "NAV", value: `$${decision.nav_usd.toFixed(2)}`, color: "#ededed" },
    {
      label: "DD",
      value: `${decision.drawdown_pct.toFixed(1)}%`,
      color: decision.drawdown_pct > 15 ? "#ef4444" : "#ededed",
    },
    { label: "r(DD)", value: decision.governor_r.toFixed(3), color: "#22d3ee" },
    { label: "F&G", value: String(decision.fear_greed), color: fgColor(decision.fear_greed) },
  ];

  return (
    <button
      onClick={onClick}
      className="w-full text-left rounded-xl p-4 transition-all duration-150"
      style={{
        backgroundColor: selected ? "rgba(34,211,238,0.05)" : "rgba(255,255,255,0.02)",
        border: selected ? "1px solid rgba(34,211,238,0.25)" : "1px solid rgba(255,255,255,0.06)",
        cursor: onClick ? "pointer" : "default",
      }}
    >
      <div className="flex items-center justify-between gap-2 mb-2">
        <span className="num" style={{ fontSize: "11px", color: "#6b7280" }}>
          {rel(decision.ts)}
        </span>
        <div className="flex gap-1.5 flex-wrap justify-end">
          {decision.actions.length === 0 ? (
            <span
              style={{
                fontSize: "11px",
                color: "#6b7280",
                padding: "2px 8px",
                borderRadius: "4px",
                backgroundColor: "rgba(107,114,128,0.08)",
                border: "1px solid rgba(107,114,128,0.12)",
              }}
            >
              SCAN
            </span>
          ) : (
            decision.actions.map((a, i) => <ActionBadge key={i} action={a} />)
          )}
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "8px", marginTop: "4px" }}>
        {stats.map((s) => (
          <div key={s.label}>
            <div
              style={{
                fontSize: "9px",
                textTransform: "uppercase",
                letterSpacing: "0.08em",
                color: "#6b7280",
                marginBottom: "1px",
              }}
            >
              {s.label}
            </div>
            <div className="num" style={{ fontSize: "13px", fontWeight: 500, color: s.color }}>
              {s.value}
            </div>
          </div>
        ))}
      </div>

      <div className="num" style={{ marginTop: "6px", fontSize: "11px", color: "#6b7280" }}>
        {decision.signals_scanned} tokens scanned
      </div>
    </button>
  );
}
