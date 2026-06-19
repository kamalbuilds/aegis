"use client";

import type { Decision } from "@/app/api/decisions/route";

function fmtTs(ts: string): string {
  return new Date(ts).toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

function fgDesc(fg: number): string {
  if (fg <= 24) return "Extreme Fear. Aggressive buy mode, conviction scaled 1.3x.";
  if (fg <= 49) return "Fear. Normal buy mode, conviction at 1.0x.";
  if (fg <= 74) return "Greed. Cautious mode, conviction scaled 0.75x, raising cash.";
  return "Extreme Greed. Defensive mode, holding existing winners only.";
}

interface DecisionDetailProps {
  decision: Decision;
}

export function DecisionDetail({ decision }: DecisionDetailProps) {
  const stats: { label: string; value: string; color?: string; sub?: string }[] = [
    { label: "NAV", value: `$${decision.nav_usd.toFixed(2)}` },
    { label: "Peak NAV", value: `$${decision.peak_nav_usd.toFixed(2)}` },
    {
      label: "Drawdown",
      // drawdown_pct is stored as a percentage (e.g., 15.0 means 15%)
      value: `${decision.drawdown_pct.toFixed(2)}%`,
      color: decision.drawdown_pct > 15 ? "#ef4444" : "#ededed",
    },
    { label: "r(DD)", value: decision.governor_r.toFixed(4), color: "#22d3ee" },
    { label: "Fear & Greed", value: `${decision.fear_greed} / 100`, sub: fgDesc(decision.fear_greed) },
    { label: "Tokens Scanned", value: String(decision.signals_scanned) },
  ];

  return (
    <div
      className="rounded-xl p-5"
      style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.06)" }}
    >
      <div
        style={{
          fontSize: "10px",
          textTransform: "uppercase",
          letterSpacing: "0.1em",
          color: "#6b7280",
          marginBottom: "16px",
        }}
      >
        Decision detail
      </div>

      <div style={{ marginBottom: "12px" }}>
        <span style={{ fontSize: "11px", color: "#6b7280" }}>Timestamp </span>
        <span className="num" style={{ fontSize: "11px", color: "#ededed" }}>
          {fmtTs(decision.ts)}
        </span>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px", marginBottom: "16px" }}>
        {stats.map((s) => (
          <div key={s.label}>
            <div style={{ fontSize: "9px", textTransform: "uppercase", letterSpacing: "0.08em", color: "#6b7280" }}>
              {s.label}
            </div>
            <div
              className="num"
              style={{ fontSize: "13px", fontWeight: 500, color: s.color ?? "#ededed", marginTop: "1px" }}
            >
              {s.value}
            </div>
            {s.sub && <div style={{ fontSize: "10px", color: "#6b7280", marginTop: "2px", lineHeight: 1.4 }}>{s.sub}</div>}
          </div>
        ))}
      </div>

      <div style={{ fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.1em", color: "#6b7280", marginBottom: "8px" }}>
        Actions ({decision.actions.length})
      </div>

      {decision.actions.length === 0 ? (
        <div
          className="rounded-lg p-3"
          style={{ backgroundColor: "rgba(107,114,128,0.08)", color: "#6b7280", fontSize: "13px", lineHeight: 1.6 }}
        >
          F&G = {decision.fear_greed} is in the neutral/greed zone. The entry signal requires F&G below 28.
          Scanning {decision.signals_scanned} tokens, no positions opened. Capital is preserved in stablecoins.
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          {decision.actions.map((action, i) => (
            <div
              key={i}
              className="rounded-lg p-3"
              style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.05)" }}
            >
              <div className="flex items-center gap-2 mb-2">
                <span
                  className="font-mono"
                  style={{
                    fontSize: "11px",
                    fontWeight: 600,
                    padding: "2px 8px",
                    borderRadius: "4px",
                    color: action.type === "BUY" ? "#10b981" : action.type === "SELL" ? "#ef4444" : "#f59e0b",
                    backgroundColor:
                      action.type === "BUY"
                        ? "rgba(16,185,129,0.1)"
                        : action.type === "SELL"
                        ? "rgba(239,68,68,0.1)"
                        : "rgba(245,158,11,0.1)",
                  }}
                >
                  {action.type}
                </span>
                {action.symbol && (
                  <span style={{ fontSize: "14px", fontWeight: 500, color: "#ededed" }}>{action.symbol}</span>
                )}
                {action.conviction !== undefined && (
                  <span className="num ml-auto" style={{ fontSize: "11px", color: "#6b7280" }}>
                    conviction {action.conviction.toFixed(3)}
                  </span>
                )}
              </div>

              {action.amount_usd !== undefined && (
                <div className="num" style={{ fontSize: "11px", color: "#ededed", marginBottom: "2px" }}>
                  Amount: ${action.amount_usd.toFixed(2)}
                </div>
              )}
              {action.price !== undefined && (
                <div className="num" style={{ fontSize: "11px", color: "#6b7280", marginBottom: "2px" }}>
                  Price: ${action.price.toFixed(4)}
                </div>
              )}
              {action.reason && <div style={{ fontSize: "11px", color: "#6b7280" }}>{action.reason}</div>}

              {action.tx_hash && (
                <div style={{ marginTop: "8px", display: "flex", alignItems: "center", gap: "8px" }}>
                  <span
                    style={{
                      fontSize: "9px",
                      textTransform: "uppercase",
                      letterSpacing: "0.1em",
                      padding: "2px 6px",
                      borderRadius: "4px",
                      color: "#22d3ee",
                      backgroundColor: "rgba(34,211,238,0.08)",
                      border: "1px solid rgba(34,211,238,0.15)",
                    }}
                  >
                    TWAK
                  </span>
                  <a
                    href={action.bscscan_url ?? `https://bscscan.com/tx/${action.tx_hash}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="num"
                    style={{ fontSize: "11px", color: "#22d3ee", textDecoration: "none" }}
                  >
                    {action.tx_hash.slice(0, 20)}...{action.tx_hash.slice(-6)}
                  </a>
                </div>
              )}

              {action.x402_receipt && (
                <div style={{ marginTop: "4px", display: "flex", alignItems: "center", gap: "8px" }}>
                  <span
                    style={{
                      fontSize: "9px",
                      textTransform: "uppercase",
                      letterSpacing: "0.1em",
                      padding: "2px 6px",
                      borderRadius: "4px",
                      color: "#f59e0b",
                      backgroundColor: "rgba(245,158,11,0.08)",
                      border: "1px solid rgba(245,158,11,0.15)",
                    }}
                  >
                    x402
                  </span>
                  <span className="num" style={{ fontSize: "11px", color: "#6b7280" }}>
                    {action.x402_receipt.slice(0, 20)}...
                  </span>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
