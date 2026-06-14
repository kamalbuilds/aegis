# AEGIS

A self-custodial spot-trading agent on BNB Chain. x402 micropayments gate execution, a convex drawdown governor keeps it below the disqualification gate, and every trade is signed locally through the Trust Wallet Agent Kit.

Built for the BNB Hack: AI Trading Agent Edition (CoinMarketCap x Trust Wallet x BNB Chain).

## Run (paper mode, no funds)
```bash
python3.12 -m venv .venv && .venv/bin/pip install -e packages/shared -e packages/aegis
cp .env.example .env   # add CMC_API_KEY
.venv/bin/python -m aegis.run --paper 2>/dev/null || .venv/bin/python -m aegis.run
```

## Tests
```bash
.venv/bin/pytest packages/aegis -q
```

## Frontend
```bash
cd apps/aegis && npm install && npm run dev
```

See DEMO.md for the full walkthrough.
