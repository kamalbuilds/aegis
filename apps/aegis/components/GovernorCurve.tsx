"use client";

import { useMemo } from "react";

interface GovernorCurveProps {
  currentDrawdown?: number; // 0..1
}

const DD_HARD = 0.26;
const ALPHA = 2.5;

function riskFraction(dd: number): number {
  return Math.max(0, 1 - Math.pow(dd / DD_HARD, ALPHA));
}

export function GovernorCurve({ currentDrawdown = 0 }: GovernorCurveProps) {
  const points = useMemo(() => {
    const pts: [number, number][] = [];
    for (let i = 0; i <= 80; i++) {
      const dd = (i / 80) * DD_HARD;
      pts.push([dd, riskFraction(dd)]);
    }
    pts.push([0.3, 0]);
    return pts;
  }, []);

  const W = 540;
  const H = 210;
  const PAD = { top: 18, right: 20, bottom: 38, left: 44 };
  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;

  const toX = (dd: number) => PAD.left + (dd / 0.3) * plotW;
  const toY = (r: number) => PAD.top + (1 - r) * plotH;

  const svgPath = points
    .map(([dd, r], i) => `${i === 0 ? "M" : "L"} ${toX(dd).toFixed(1)} ${toY(r).toFixed(1)}`)
    .join(" ");
  const areaPath =
    svgPath + ` L ${toX(0.3).toFixed(1)} ${toY(0).toFixed(1)} L ${toX(0).toFixed(1)} ${toY(0).toFixed(1)} Z`;

  const clampedDD = Math.min(Math.max(currentDrawdown, 0), 0.3);
  const markerX = toX(clampedDD);
  const markerRisk = riskFraction(currentDrawdown);
  const markerY = toY(Math.max(0, markerRisk));

  const xTicks = [0, 0.05, 0.1, 0.15, 0.2, 0.26];
  const yTicks = [0, 0.25, 0.5, 0.75, 1.0];

  return (
    <div className="relative">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full"
        style={{ maxHeight: 210 }}
        aria-label="Convex drawdown governor curve"
      >
        {xTicks.map((x) => (
          <line
            key={`gx-${x}`}
            x1={toX(x)}
            x2={toX(x)}
            y1={PAD.top}
            y2={H - PAD.bottom}
            stroke="rgba(255,255,255,0.05)"
            strokeWidth="1"
          />
        ))}
        {yTicks.map((y) => (
          <line
            key={`gy-${y}`}
            x1={PAD.left}
            x2={W - PAD.right}
            y1={toY(y)}
            y2={toY(y)}
            stroke="rgba(255,255,255,0.05)"
            strokeWidth="1"
          />
        ))}

        {/* DQ gate 30% */}
        <line
          x1={toX(0.3)}
          x2={toX(0.3)}
          y1={PAD.top}
          y2={H - PAD.bottom}
          stroke="#ef4444"
          strokeWidth="1"
          strokeDasharray="4 3"
          opacity="0.5"
        />
        <text x={toX(0.3) - 38} y={PAD.top + 11} fill="#ef4444" fontSize="8.5" opacity="0.75">
          DQ 30%
        </text>

        {/* full cash 26% */}
        <line
          x1={toX(0.26)}
          x2={toX(0.26)}
          y1={PAD.top}
          y2={H - PAD.bottom}
          stroke="#f59e0b"
          strokeWidth="1"
          strokeDasharray="3 3"
          opacity="0.5"
        />
        <text x={toX(0.26) - 70} y={PAD.top + 11} fill="#f59e0b" fontSize="8.5" opacity="0.75">
          full cash 26%
        </text>

        <path d={areaPath} fill="rgba(34,211,238,0.05)" />
        <path
          d={svgPath}
          fill="none"
          stroke="#22d3ee"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />

        {/* axes */}
        <line
          x1={PAD.left}
          x2={W - PAD.right}
          y1={H - PAD.bottom}
          y2={H - PAD.bottom}
          stroke="rgba(255,255,255,0.15)"
          strokeWidth="1"
        />
        <line
          x1={PAD.left}
          x2={PAD.left}
          y1={PAD.top}
          y2={H - PAD.bottom}
          stroke="rgba(255,255,255,0.15)"
          strokeWidth="1"
        />

        {xTicks.map((x) => (
          <text
            key={`xl-${x}`}
            x={toX(x)}
            y={H - PAD.bottom + 13}
            textAnchor="middle"
            fill="rgba(255,255,255,0.35)"
            fontSize="8.5"
            fontFamily="monospace"
          >
            {(x * 100).toFixed(0)}%
          </text>
        ))}
        {yTicks.map((y) => (
          <text
            key={`yl-${y}`}
            x={PAD.left - 5}
            y={toY(y) + 3}
            textAnchor="end"
            fill="rgba(255,255,255,0.35)"
            fontSize="8.5"
            fontFamily="monospace"
          >
            {(y * 100).toFixed(0)}%
          </text>
        ))}

        <text
          x={PAD.left + plotW / 2}
          y={H - 3}
          textAnchor="middle"
          fill="rgba(255,255,255,0.22)"
          fontSize="8.5"
        >
          drawdown (DD)
        </text>
        <text
          x={9}
          y={PAD.top + plotH / 2}
          textAnchor="middle"
          fill="rgba(255,255,255,0.22)"
          fontSize="8.5"
          transform={`rotate(-90 9 ${PAD.top + plotH / 2})`}
        >
          risk fraction r(DD)
        </text>

        {/* live drawdown marker */}
        <line
          x1={markerX}
          x2={markerX}
          y1={markerY}
          y2={H - PAD.bottom}
          stroke="rgba(34,211,238,0.3)"
          strokeWidth="1"
          strokeDasharray="2 2"
        />
        <line
          x1={PAD.left}
          x2={markerX}
          y1={markerY}
          y2={markerY}
          stroke="rgba(34,211,238,0.3)"
          strokeWidth="1"
          strokeDasharray="2 2"
        />
        <circle cx={markerX} cy={markerY} r={5} fill="#22d3ee" stroke="#0a0b0d" strokeWidth="2" />
      </svg>

      <div className="absolute top-1 right-2 text-right">
        <div
          style={{
            color: "#6b7280",
            fontSize: "10px",
            textTransform: "uppercase",
            letterSpacing: "0.1em",
          }}
        >
          live
        </div>
        <div className="num" style={{ color: "#22d3ee", fontSize: "13px", fontWeight: 500 }}>
          DD {(currentDrawdown * 100).toFixed(1)}%
        </div>
        <div className="num" style={{ color: "#ededed", fontSize: "11px" }}>
          r = {markerRisk.toFixed(3)}
        </div>
      </div>
    </div>
  );
}
