export function NavBar() {
  return (
    <header
      className="sticky top-0 z-50"
      style={{
        backgroundColor: "rgba(10,11,13,0.92)",
        backdropFilter: "blur(12px)",
        borderBottom: "1px solid rgba(255,255,255,0.06)",
      }}
    >
      <div className="max-w-7xl mx-auto px-6 lg:px-8 h-14 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <path
              d="M10 2L3 5v5c0 4.418 3 7.6 7 8.5C17 17.6 20 14.418 20 10V5L10 2z"
              fill="rgba(34,211,238,0.15)"
              stroke="#22d3ee"
              strokeWidth="1.5"
              strokeLinejoin="round"
            />
            <path
              d="M7 10l2 2 4-4"
              stroke="#22d3ee"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span style={{ color: "#ededed", fontWeight: 600, letterSpacing: "-0.01em" }}>AEGIS</span>
          <span
            style={{
              color: "#22d3ee",
              fontSize: "10px",
              textTransform: "uppercase",
              letterSpacing: "0.1em",
              padding: "2px 8px",
              borderRadius: "4px",
              backgroundColor: "rgba(34,211,238,0.08)",
              border: "1px solid rgba(34,211,238,0.15)",
            }}
          >
            BSC Mainnet
          </span>
        </div>
        <nav className="flex items-center gap-6">
          <a href="#dashboard" style={{ color: "#6b7280", fontSize: "14px", textDecoration: "none" }}>
            Dashboard
          </a>
          <a href="#governor" style={{ color: "#6b7280", fontSize: "14px", textDecoration: "none" }}>
            Governor
          </a>
          <a
            href={
              process.env.NEXT_PUBLIC_TWAK_ADDRESS
                ? `https://bscscan.com/address/${process.env.NEXT_PUBLIC_TWAK_ADDRESS}`
                : "https://bscscan.com"
            }
            target="_blank"
            rel="noopener noreferrer"
            style={{
              color: "#22d3ee",
              fontSize: "13px",
              padding: "6px 12px",
              border: "1px solid rgba(34,211,238,0.25)",
              borderRadius: "8px",
              textDecoration: "none",
            }}
          >
            BSCScan
          </a>
        </nav>
      </div>
    </header>
  );
}
