# Verification evidence

Each folder holds the screenshots, step files and check output of one verification. Most were taken from a test
instance running on a database copy. The dated reports in [../reports/](../reports/) and the change descriptions in
the Git history refer to them.

| Folder | Topic |
|---|---|
| `2026-11-27` | Automatic statement discovery (three Egyptian companies) |
| `2026-11-27b` | Research cross-checks, Arabic filings, retry |
| `2026-11-28-sme` | EGX SME directory reconciliation |
| `2026-11-29-prices` | Price freshness and EGX market watch |
| `2026-11-29-speed` | Fast market pages |
| `2026-11-29-sim` | Simulation v1 |
| `2026-11-29-sims` | Named simulations, setup flow, sidebar |
| `2026-11-29-layout` | Index coverage layout and sidebar flags |

These folders are **not versioned**:
- `*-live` folders, which hold checks against the live installation;
- `*/docs/`, which holds copies of third-party filings;
- the large generated dumps (`2026-11-27c`, `2026-11-27d`, `2026-11-28`, `2026-11-27-market`, `2026-11-28-markets`,
  `2026-11-28-prices`).

The scripts that produced them are in `scripts/browser/`.
