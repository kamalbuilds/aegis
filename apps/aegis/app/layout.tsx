import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "AEGIS — Autonomous Execution Governor for Intelligent Spot-Trading",
  description:
    "Self-custodial autonomous spot-trading agent on BSC. Conviction-weighted basket, convex drawdown governor, TWAK execution, x402-gated CMC signals.",
  openGraph: {
    title: "AEGIS — Survival-First BSC Trading Agent",
    description:
      "Every trade signed locally by Trust Wallet Agent Kit. The convex governor makes the 30% DQ gate mathematically implausible.",
    siteName: "AEGIS",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body
        className="antialiased min-h-screen"
        style={{ backgroundColor: "#0a0b0d", color: "#ededed" }}
      >
        {children}
      </body>
    </html>
  );
}
