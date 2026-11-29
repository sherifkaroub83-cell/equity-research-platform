# data/seed — starting data for a fresh installation

The rest of `data/` is local runtime data and is not versioned. This folder is.

On first start, `app/importer.py` (`materialize_seed`) copies these files into place **only when the target file does
not exist yet**:

| Seed | Copied to | Contents |
|---|---|---|
| `listings/*.json` | `data/listings/` | Company lists of nine exchanges as first captured: ADX, DFM, Nasdaq Dubai, EGX, Tadawul main market, Nomu, Nasdaq, NYSE, NYSE American |
| `issuers/*.json` | `data/issuers/` | Nine sample issuers with their disclosure history: du, three EGX companies, stc, Mobily, Zain KSA, Verizon and AT&T |
| `snapshot/stc-mobily.json` | `data/snapshot/` | A dated snapshot used by the first comparison |
| `../../config/tracked.example.json` | `config/tracked.json` | The older engine's starting list of tracked companies |

The app then imports these files into `data/research.db`, keeping their original dates and sources. Afterwards the
background services replace the lists with current official data.
