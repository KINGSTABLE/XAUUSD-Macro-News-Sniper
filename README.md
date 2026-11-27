# XAUUSD Macro News Sniper (NFP · CPI · FOMC)

Ultra-low-latency **XAUUSD (Gold)** economic-calendar and central-bank indicator suite in Python.  
Monitors live calendar feeds (Forex Factory & Trading Economics) plus direct Federal Reserve releases, evaluates **multi-factor macro surprises** in microseconds, and flashes an instant **`BUY XAUUSD` / `SELL XAUUSD` / `NO TRADE`** signal with audio alert.

> [!IMPORTANT]
> **Best Practice — Run 1 Minute Before News!**  
> Launch the matching script **~60 seconds before the scheduled release** (e.g., `08:29 ET` for NFP/CPI or `13:59 ET` for FOMC):
> 1. **Clean Baseline**: Snapshots already-released data on startup so stale prints don't trigger false alerts.
> 2. **Warm Connections**: Establishes persistent HTTP/TLS keep-alive sessions across staggered worker threads (`0.5s–1.0s` cadence).
> 3. **Pre-Fetch Complete**: For FOMC, automatically downloads the prior meeting's statement & dot plot (SEP) as the comparison baseline before `14:00:00 ET`.

---

## Project Structure

```text
NEWS/
├── NFP/
│   ├── xauusd_news_sniper.py    # Live NFP & US labor/macro calendar sniper
│   └── REQ.txt
├── CPI/
│   ├── cpi_sniper.py            # Composite CPI + inflation-driver sniper
│   ├── CPI_FACTORS.md           # Research notes: Core CPI, Supercore, Shelter/OER, PPI
│   └── REQ.txt
└── FOMC/
    ├── fomc_sniper.py           # General FOMC statement, dot plot & Fed-driver sniper
    ├── FOMC_FACTORS.md          # Research notes: FedWatch surprise, SEP dots, presser reversals
    └── REQ.txt
```

---

## Installation (Once)

```bash
pip install curl_cffi selectolax
```

- `curl_cffi`: Chrome TLS impersonation + persistent keep-alive connections (avoids Cloudflare blocks).
- `selectolax`: C-level HTML parsing (`LexborHTMLParser`) for microsecond extraction.

---

## Modules & Factor Logic

### 1. NFP Sniper — `NFP/xauusd_news_sniper.py`
Live multi-source USD calendar watcher (`FF` + `TE`) covering Non-Farm Payrolls and related macro drivers (`NFP`, `Unemployment Rate (-1)`, `Average Hourly Earnings`, `ADP`, `Jobless Claims (-1)`, `JOLTS`, `ECI`, `CPI`, `PPI`, `PCE`, `GDP`, `PMI`, `Retail Sales`, etc.).
- **Run (~1 min before `08:30 ET`)**:
  ```bash
  cd NFP
  python xauusd_news_sniper.py --fullscreen
  ```

### 2. CPI Sniper — `CPI/cpi_sniper.py`
Collects **all scheduled CPI components simultaneously** and scores the full inflation picture before firing a unified composite signal, while also tracking leading/related inflation releases (`PPI`, `PCE`, `Import/Export Prices`, `Michigan Inflation Expectations`, `ISM Prices`, `ECI`, `AHE`).

| Factor | Weight | Polarity | Notes |
|---|---:|---:|---|
| **Core CPI m/m** | `0.30` | `+1` | Primary driver of Fed rate & real-yield repricing |
| **Headline CPI m/m** | `0.20` | `+1` | Initial algo impulse |
| **Core CPI y/y** | `0.15` | `+1` | Structural trend |
| **Headline CPI y/y** | `0.10` | `+1` | Media headline |
| **Cross-Component Agreement** | `0.15` | — | `×1.25` when all agree; `×0.80` when mixed |
| **PPI Context** | `0.10` | — | `×1.10` if prior PPI confirms; `×0.85` if contradicts |

- **Polarity**: `+1` = higher than forecast → hawkish Fed → higher real yields & stronger USD → **`SELL XAUUSD`** (and vice versa).
- **Run (~1 min before `08:30 ET`)**:
  ```bash
  cd CPI
  python cpi_sniper.py --fullscreen
  ```

### 3. FOMC Sniper — `FOMC/fomc_sniper.py`
Generalized for **all FOMC meetings in any year** with zero hardcoded dates or required flags. Combines live `FF` + `TE` calendar consensus with direct polling of `federalreserve.gov` (`monetaryYYYYMMDDa.htm` + `fomcprojtablYYYYMMDD.htm`) and dynamically fetches the previous statement & SEP from the Fed calendar for comparison.

| Factor | Weight | What It Evaluates |
|---|---:|---|
| **Rate Decision Surprise** | `0.30` | Actual vs FedWatch `--probs` or live calendar `Forecast` |
| **Dot Plot / SEP Median Path** | `0.25` | Year-end rate projections vs expectations / prior SEP |
| **Statement Tone** | `0.20` | Net hawkish vs dovish phrase changes vs prior statement |
| **Dissent Votes** | `0.10` | Hawkish vs dovish vote splits (supports multi-clause dissents) |
| **Forward Guidance** | `0.10` | Policy-path language shifts |
| **Balance Sheet (QT/QE)** | `0.05` | Runoff pace changes or Treasury purchase language |

- **Press Conference (`14:30 ET`)**: Gold frequently reverses on Chair Q&A tone. Press `h` (hawkish → `SELL`), `d` (dovish → `BUY`), or `n` (neutral) + `Enter` in the terminal for live manual alerts.
- **Run (~1 min before `14:00 ET`)**:
  ```bash
  cd FOMC
  python fomc_sniper.py --fullscreen
  ```
  *(Optional FedWatch override on decision day: `python fomc_sniper.py --probs hold=90,hike25=10 --dots-expect 4.1,4.1,3.9 --fullscreen`)*

---

## CLI Options (All Scripts)

| Flag | Description |
|---|---|
| `--fullscreen` | Launch full-screen GUI (`F11` toggles, `Space`/`Esc`/Click resets) |
| `--no-gui` | Headless terminal mode (for VPS) |
| `--test` | Injects a simulated release to verify display & audio alerts |
| `--fire-existing` | Also score/fire releases already published before script startup |

### Optional Environment Variables
- `NEWS_PROXY`: HTTP/HTTPS proxy (`http://user:pass@host:port`)
- `FF_COOKIE` / `TE_COOKIE` / `FED_COOKIE`: Browser cookie header if Cloudflare challenges occur

---

## Measured Performance
- **HTTP Polling RTT**: `~206–526 ms` (`federalreserve.gov`), `~420–470 ms` (Trading Economics), `~890 ms` (Forex Factory)
- **Parse + Composite Decision Compute**: `~1–13 ms` (CPI), `~4–114 ms` (FOMC statement + SEP table)

---

*Disclaimer: Indicator and educational research tool only — not financial advice.*
