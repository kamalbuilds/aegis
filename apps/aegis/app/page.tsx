"use client";

import { useEffect, useState, useCallback } from "react";
import { NavBar } from "@/components/NavBar";
import { StatsBar } from "@/components/StatsBar";
import { GovernorCurve } from "@/components/GovernorCurve";
import { DecisionCard } from "@/components/DecisionCard";
import { DecisionDetail } from "@/components/DecisionDetail";
import type { Decision } from "@/app/api/decisions/route";

interface ApiResponse {
  decisions: Decision[];
  count: number;
  error?: string;
}

const FEATURES = [
  {
    badge: "TWAK",
    badgeColor: "#22d3ee",
    title: "Self-Custody via TWAK",
    body: "The private key lives at ~/.twak/wallet.json (AES-256-GCM). Signing for every swap and x402 payment happens on-device. The Trust Wallet backend receives only signed transactions, never the key.",
  },
  {
    badge: "x402",
    badgeColor: "#f59e0b",
    title: "x402-Gated Execution",
    body: "Each CMC signal fetch is paid via EIP-3009 transferWithAuthorization through the TWAK x402 client. Every data payment produces an on-chain settlement tx on Base mainnet, logged as cryptographic proof.",
  },
  {
    badge: "GOVERNOR",
    badgeColor: "#10b981",
    title: "Convex Drawdown Governor",
    body: "r(DD) = max(0, 1 - (DD / 0.26)^2.5). The risk fraction declines convexly, not linearly. At 20% drawdown only 11.5% of the portfolio stays in volatile assets, so the 30% DQ gate is structurally unreachable.",
  },
];

export default function Home() {
  const [data, setData] = useState<ApiResponse | null>(null);
  const [selected, setSelected] = useState<Decision | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchData = useCallback(async () => {
    try {
      const res = await fetch("/api/decisions", { cache: "no-store" });
      const j = (await res.json()) as ApiResponse;
      if (!res.ok) {
        setError(j.error ?? `HTTP ${res.status}`);
        return;
      }
      setData(j);
      setSelected((prev) => prev ?? j.decisions[0] ?? null);
      setError(null);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      console.error("[aegis] fetch decisions failed:", e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    const id = setInterval(fetchData, 30_000);
    return () => clearInterval(id);
  }, [fetchData]);

  const latest = data?.decisions?.[0] ?? null;

  return (
    <div style={{ backgroundColor: "#0a0b0d", minHeight: "100vh" }}>
      <NavBar />

      {/* Hero */}
      <section className="max-w-7xl mx-auto px-6 lg:px-8 py-16 lg:py-20">
        <div style={{ maxWidth: "640px" }}>
          <div
            className="inline-flex items-center gap-2 mb-6"
            style={{
              fontSize: "11px",
              color: "#22d3ee",
              backgroundColor: "rgba(34,211,238,0.06)",
              border: "1px solid rgba(34,211,238,0.15)",
              padding: "4px 12px",
              borderRadius: "100px",
            }}
          >
            <span
              style={{ width: "6px", height: "6px", borderRadius: "50%", backgroundColor: "#10b981", display: "inline-block" }}
            />
            Live on BSC Mainnet
          </div>

          <h1
            className="mb-5"
            style={{
              fontSize: "clamp(2.5rem, 5vw, 3.5rem)",
              fontWeight: 600,
              letterSpacing: "-0.02em",
              color: "#ededed",
              lineHeight: 1.08,
            }}
          >
            Survival is the alpha.
          </h1>

          <p className="mb-4" style={{ fontSize: "17px", color: "#9ca3af", maxWidth: "520px", lineHeight: 1.6 }}>
            AEGIS is a self-custodial autonomous spot-trading agent on BSC. It holds a conviction-weighted basket
            of BEP-20 tokens and governs all risk through a convex drawdown function that makes the 30%
            disqualification gate mathematically implausible.
          </p>

          <p className="mb-8" style={{ fontSize: "15px", color: "#6b7280", maxWidth: "520px", lineHeight: 1.6 }}>
            Every trade is signed locally by Trust Wallet Agent Kit. The private key never leaves the machine.
            CMC market data is gated behind x402 micropayments, creating a single on-chain signing identity for
            both trade execution and data acquisition.
          </p>

          <div className="flex items-center gap-4 flex-wrap">
            <a
              href="#dashboard"
              style={{
                padding: "10px 20px",
                borderRadius: "8px",
                fontSize: "14px",
                fontWeight: 500,
                backgroundColor: "#22d3ee",
                color: "#0a0b0d",
                textDecoration: "none",
              }}
            >
              Live dashboard
            </a>
            <a
              href="#governor"
              style={{
                padding: "10px 20px",
                borderRadius: "8px",
                fontSize: "14px",
                fontWeight: 500,
                color: "#ededed",
                border: "1px solid rgba(255,255,255,0.1)",
                textDecoration: "none",
              }}
            >
              Governor math
            </a>
          </div>
        </div>
      </section>

      {/* Feature cards */}
      <section className="max-w-7xl mx-auto px-6 lg:px-8 pb-16">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {FEATURES.map((f) => (
            <div
              key={f.title}
              className="rounded-xl p-6"
              style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <div
                style={{
                  display: "inline-block",
                  fontSize: "9px",
                  textTransform: "uppercase",
                  letterSpacing: "0.12em",
                  padding: "2px 8px",
                  borderRadius: "4px",
                  color: f.badgeColor,
                  backgroundColor: `${f.badgeColor}12`,
                  border: `1px solid ${f.badgeColor}22`,
                  marginBottom: "12px",
                }}
              >
                {f.badge}
              </div>
              <h3 style={{ fontSize: "15px", fontWeight: 600, color: "#ededed", marginBottom: "8px" }}>{f.title}</h3>
              <p style={{ fontSize: "13px", color: "#6b7280", lineHeight: 1.6 }}>{f.body}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Dashboard */}
      <section id="dashboard" className="max-w-7xl mx-auto px-6 lg:px-8 pb-20">
        <div className="flex items-center justify-between mb-6">
          <h2 style={{ fontSize: "18px", fontWeight: 600, color: "#ededed" }}>Live Dashboard</h2>
          <div className="flex items-center gap-3">
            {loading && <span style={{ fontSize: "12px", color: "#6b7280" }}>Loading...</span>}
            {error && <span style={{ fontSize: "12px", color: "#ef4444" }}>{error}</span>}
          </div>
        </div>

        <div className="mb-8">
          <StatsBar latest={latest} decisions={data?.decisions ?? []} />
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
          {/* Left column */}
          <div className="lg:col-span-3 space-y-6">
            <div
              id="governor"
              className="rounded-xl p-6"
              style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <div className="mb-4">
                <div
                  style={{
                    fontSize: "10px",
                    textTransform: "uppercase",
                    letterSpacing: "0.1em",
                    color: "#6b7280",
                    marginBottom: "4px",
                  }}
                >
                  Convex Drawdown Governor
                </div>
                <div className="font-mono" style={{ fontSize: "13px", color: "#22d3ee" }}>
                  r(DD) = max(0, 1 - (DD / 0.26)^2.5)
                </div>
              </div>
              {/* drawdown_pct is a percentage (e.g. 15.0); GovernorCurve expects fraction (0..1) */}
              <GovernorCurve currentDrawdown={(latest?.drawdown_pct ?? 0) / 100} />
            </div>

            <div>
              <div className="flex items-center justify-between mb-3">
                <div style={{ fontSize: "10px", textTransform: "uppercase", letterSpacing: "0.1em", color: "#6b7280" }}>
                  Decision Feed
                </div>
                {data && (
                  <span style={{ fontSize: "11px", color: "#6b7280" }}>
                    {data.count} cycle{data.count !== 1 ? "s" : ""}
                  </span>
                )}
              </div>

              {!loading && data?.decisions.length === 0 && (
                <div
                  className="rounded-xl p-6 text-center"
                  style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.06)" }}
                >
                  <div style={{ fontSize: "14px", color: "#6b7280", marginBottom: "4px" }}>
                    No decision cycles recorded yet.
                  </div>
                  <div style={{ fontSize: "12px", color: "#6b7280" }}>
                    Run{" "}
                    <code
                      style={{
                        fontFamily: "monospace",
                        padding: "1px 6px",
                        borderRadius: "3px",
                        backgroundColor: "rgba(255,255,255,0.05)",
                      }}
                    >
                      python -m aegis.run --paper
                    </code>{" "}
                    to start the agent.
                  </div>
                </div>
              )}

              <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                {data?.decisions.map((d, i) => (
                  <DecisionCard
                    key={`${d.ts}-${i}`}
                    decision={d}
                    onClick={() => setSelected(d)}
                    selected={selected?.ts === d.ts}
                  />
                ))}
              </div>
            </div>
          </div>

          {/* Right column */}
          <div className="lg:col-span-2">
            <div className="sticky top-20 space-y-4">
              {selected ? (
                <DecisionDetail decision={selected} />
              ) : (
                <div
                  className="rounded-xl p-6"
                  style={{ backgroundColor: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.06)" }}
                >
                  <div style={{ fontSize: "14px", color: "#6b7280", textAlign: "center" }}>
                    Select a decision cycle to see detail.
                  </div>
                </div>
              )}

              {/* Trades empty state */}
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
                    marginBottom: "10px",
                  }}
                >
                  Trades
                </div>
                <div style={{ fontSize: "13px", color: "#6b7280", lineHeight: 1.6 }}>
                  F&amp;G = {latest?.fear_greed ?? "—"}. The entry signal requires F&amp;G below 28. The agent is
                  scanning the full {latest?.signals_scanned ?? 93}-token universe each cycle and holding capital in
                  stablecoins until the fear threshold is met.
                </div>
                <div style={{ marginTop: "10px", fontSize: "12px", color: "#6b7280" }}>
                  No trades is a position. AEGIS is designed to outlast, not outrun.
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer style={{ borderTop: "1px solid rgba(255,255,255,0.06)", paddingTop: "40px", paddingBottom: "40px" }}>
        <div className="max-w-7xl mx-auto px-6 lg:px-8 flex items-center justify-between flex-wrap gap-4">
          <div>
            <div style={{ fontSize: "14px", fontWeight: 600, color: "#ededed", marginBottom: "4px" }}>AEGIS</div>
            <div style={{ fontSize: "12px", color: "#6b7280" }}>
              Autonomous Execution Governor for Intelligent Spot-Trading. BNB Hack 2026.
            </div>
          </div>
          <div style={{ display: "flex", gap: "16px", fontSize: "12px", color: "#6b7280" }}>
            <span>BSC Chain ID 56</span>
            <span>TWAK v0.18.0+</span>
            <span>x402 via Base</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
