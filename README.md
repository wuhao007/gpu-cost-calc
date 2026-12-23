# Serverless GPU Cost & Break-Even Calculator

Interactive single-page calculator comparing scale-to-zero serverless GPU inference pricing against dedicated 24/7 always-on baselines (`730 hrs/mo`).

**Live app:** https://wuhao007.github.io/gpu-cost-calc/

## What It Models
- **GPU tiers:** H200 (141GB), H100 (80GB), A100 (80GB), and L4 / A10G / L40S.
- **Providers (`2026-12-22` snapshot):** Modal, RunPod Serverless Flex, Baseten, Replicate, Together AI (dedicated hourly baseline — does not scale to zero), and Fireworks AI.
- **Real billing nuances:**
  - Per-second vs. 60-second rounding (Baseten) vs. hourly dedicated billing (Together AI).
  - Modal optional `+2 vCPU / 16 GiB RAM` extra compute overhead and region-pin multipliers (`1.0x` / `1.5x` / `1.75x`).
  - Confidence badges separating `official`, `third_party_verified_docs`, `official_discrepancy` (e.g., Baseten L4 pricing page vs. docs), `third_party_index`, and `third_party_unverified`.
- **Break-even curve:** Monthly cost vs. daily active hours (`0–24h`) to pinpoint exact serverless vs. dedicated crossover.
- **Bilingual UI & sharing:** Chinese/English toggle, dark/light theme, shareable URL query parameters, and embedded `pricing.json` viewer/export.

## Repository Structure
```text
.
├── index.html                           # Self-contained interactive web app
├── data/pricing.json                    # Verified December 2026 pricing dataset
├── scripts/validate_pricing.py          # Zero-dependency Python 3 schema & drift validator
├── .github/workflows/check-pricing.yml  # PR schema check + weekly Monday 14:00 UTC drift check
└── README.md
```

## Local Usage
Open `index.html` directly in any modern browser, or serve locally:
```bash
python3 -m http.server 8000
```

Run the pricing validator:
```bash
# Schema, sec/hr math (<=1.5% tolerance), and >14 day staleness warnings
python3 scripts/validate_pricing.py

# Check live source URLs and write markdown report
python3 scripts/validate_pricing.py --check-urls --write-report --fail-on-drift

# Update stored page hashes after verifying legitimate pricing updates
python3 scripts/validate_pricing.py --check-urls --update-hashes
```

## Contributing Pricing Updates
1. Update the affected entry in `data/pricing.json` and bump `last_verified` to `YYYY-MM-DD`.
2. Verify `source_url`, `confidence`, and billing increment (`1`, `60`, or `3600`).
3. Run `python3 scripts/validate_pricing.py` locally (PRs touching `data/pricing.json` or `scripts/validate_pricing.py` run this automatically).
4. Keep the embedded dataset in `index.html` in sync when updating rates.

## Disclaimer
Pricing figures are estimates based on the `2026-12-22` snapshot. Entries marked `third_party_index`, `third_party_unverified`, or `official_discrepancy` are indicative only—always confirm production budgets against each provider's official pricing page and invoice terms.
