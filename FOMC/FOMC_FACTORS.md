# FOMC FACTORS AFFECTING XAUUSD (GOLD)
## Complete Research & Trading Reference

---

## THE MASTER PRINCIPLE

> **Gold trades the SURPRISE vs. market pricing, NOT the decision itself.**
> If a 25bp cut is 95% priced in and delivered → gold barely moves or dips ("sell the fact").
> The DEVIATION from expectations drives the move.

```
FOMC Surprise → Real Yields + USD → XAUUSD
Hawkish surprise → Higher real yields → Stronger USD → SELL gold
Dovish  surprise → Lower  real yields → Weaker  USD → BUY  gold
```

**The Master Variable:** All factors flow through **real interest rates** (nominal yields − inflation expectations).
Real yields have the strongest inverse correlation with gold over any timeframe.

---

## 1. ALL COMPONENTS OF AN FOMC DECISION

There are **4 sequential components**, each capable of moving gold independently:

| Component | Release Time (EST) | Frequency | Relative Impact |
|---|---|---|---|
| **Rate Decision + Statement** | 2:00 PM | Every meeting (8×/year) | HIGH – sets initial direction |
| **Dot Plot / SEP** | 2:00 PM (with statement) | Quarterly (Mar/Jun/Sep/Dec) | **VERY HIGH** – often matters MORE than rate decision |
| **Press Conference** | 2:30 PM | Every meeting | **VERY HIGH** – can completely reverse initial move |
| **FOMC Minutes** | 3 weeks later | Every meeting | MODERATE – cements medium-term trends |

> **Key insight:** The rate decision itself is usually the LEAST important because it's typically
> priced in. The dot plot (when available) and press conference tone are the primary drivers.

---

## 2. SCORING WEIGHTS USED IN FOMC SNIPER

| Factor | Weight | What It Scores | Positive = |
|--------|--------|---------------|------------|
| **Rate Decision** | **0.30** | (actual bp − expected bp) / 25 | Hawkish (SELL gold) |
| **Dot Plot Path** | **0.25** | Median rate path vs expected/previous | Hawkish (SELL gold) |
| **Statement Tone** | **0.20** | Hawkish − dovish phrase changes vs prior | Hawkish (SELL gold) |
| **Dissent Votes** | **0.10** | Net hawkish dissent change | Hawkish (SELL gold) |
| **Forward Guidance** | **0.10** | Forward guidance language shifts | Hawkish (SELL gold) |
| **Balance Sheet** | **0.05** | QT/QE guidance changes | Hawkish (SELL gold) |

### Composite Formula:
```
For each factor with a score:
    weighted = W[factor] × score

composite = Σ(weighted) / Σ(W[scored_factors])

Signal:  composite ≥ +0.25 → SELL  |  ≤ -0.25 → BUY  |  else NEUTRAL
STRONG:  |composite| ≥ 0.75  or  decision surprise ≥ 0.8
```

---

## 3. RATE DECISION vs. MARKET EXPECTATIONS

### How to Use CME FedWatch:
1. Before the meeting, check CME FedWatch probabilities
2. Compare the actual decision + guidance to those probabilities
3. The gap between expectation and reality drives the move

| Scenario | Gold Reaction |
|----------|---------------|
| Decision fully priced in (95%+ prob) | Minimal move, often "sell the fact" |
| Hawkish surprise (less dovish than expected) | Gold drops sharply |
| Dovish surprise (more dovish than expected) | Gold rallies sharply |
| Unexpected rate change direction | Extreme volatility, $50-150+/oz moves |

### CLI Usage:
```bash
# Default (auto-detects today's date & reads live calendar Forecast automatically):
python fomc_sniper.py --fullscreen

# Optional CME FedWatch override (e.g. 94% chance of 25bp hike, 6% hold):
python fomc_sniper.py --probs hike25=94,hold=6 --fullscreen
```

---

## 4. STATEMENT LANGUAGE ANALYSIS

### Hawkish Phrases (BEARISH for Gold ↓):

**Inflation Risk:**
- "Inflation remains/has remained elevated/above/too high"
- "Inflation has moved up/increased/picked up/accelerated"
- "Upside risks to inflation"
- "Inflation is heading in the wrong direction"
- "Not yet confident that inflation [is returning to target]"

**Policy Stance:**
- "Additional policy firming/tightening may be appropriate"
- "Further increases"
- "Prepared to raise/increase/tighten"
- "Keeping policy restrictive for an extended period"
- "Needs to remain restrictive"

**Economic Strength:**
- "Solid/strong/robust pace of growth"
- "Labor market remains solid/strong/tight/resilient"
- "Unemployment rate has edged down/remained low"
- "Job gains have been strong/solid/robust"
- "Wage growth/pressures remain elevated/strong"

### Dovish Phrases (BULLISH for Gold ↑):

**Inflation Easing:**
- "Inflation has eased/moderated/cooled/come down"
- "Inflation moving sustainably toward 2 percent"
- "Progress toward the 2 percent target"
- "Inflation expectations remain well-anchored"

**Policy Easing:**
- "Appropriate to begin/consider lowering/reducing rates"
- "Patient / pause / on hold / wait and see"
- "Act flexibly if conditions soften"
- "May soon be appropriate to recalibrate"

**Economic Weakness:**
- "Labor market has softened/weakened/cooled"
- "Job gains have slowed/moderated/weakened"
- "Unemployment rate has edged up/risen/increased"
- "Economic activity has slowed/moderated/softened"
- "Downside risks to economic activity/employment"

> **Critical:** Algorithmic traders scan for keywords in milliseconds.
> Even a SINGLE altered sentence can flip market momentum.
> Always compare current vs. prior statement **word-by-word**.

---

## 5. DOT PLOT / SUMMARY OF ECONOMIC PROJECTIONS (SEP)

Released quarterly (March, June, September, December). Often matters **MORE than the rate decision**.

### A. Dot Plot (Median Rate Path)
- Shows each member's anonymous projection for year-end fed funds rate
- Covers: current year, next 2-3 years, and "longer run"
- Even if rates stay unchanged, a shift of 2-3 dots can dramatically alter gold
- **Hawkish dots** (fewer cuts / higher terminal rate) = BEARISH for gold
- **Dovish dots** (more cuts / lower terminal rate) = BULLISH for gold

### B. GDP Growth Projections
- Sharp GDP downgrade → recession fears → safe-haven gold demand ↑ (bullish)
- GDP upgrade → economy strong → Fed stays restrictive (bearish)

### C. Unemployment Rate Projections
- Rising unemployment projections → economic distress → bullish for gold
- Stable/low unemployment → Fed has room to stay tight → bearish

### D. PCE Inflation Projections
- Upgraded inflation forecasts = hawkish = bearish for gold
- **Stagflationary projections** (high inflation + rising unemployment) = historically **VERY BULLISH** for gold

### CLI Usage:
```bash
# Expected median dots for this year, next year, year after
python fomc_sniper.py --dots-expect 4.1,3.9,3.6
```

---

## 6. PRESS CONFERENCE & THE REVERSAL PATTERN

The press conference (2:30 PM EST) **frequently REVERSES** the initial move.

### Why Reversals Happen:
1. **Phase 1 (2:00 PM):** Algorithms parse statement in milliseconds → violent knee-jerk
2. **Phase 2 (2:30 PM):** Fed Chair elaborates → narrative can shift
3. **Phase 3 (Q&A):** Chair's tone, nuance, and body language provide context text cannot

### The "Headfake" Pattern:
- Initial spike runs into support/resistance → triggers stop-losses
- Retail breakout traders get trapped
- Smart money executes rapid reversal
- The initial move stalls within 30-90 minutes, often during presser
- Price reverses, erasing initial gains/losses

### Professional Approach:
- **DO NOT** trade the raw 2:00 PM release
- Wait 15-30 minutes into press conference
- Look for reversal candlestick patterns on 5M/15M charts
- Confirm with inverse DXY pattern

### Manual Press Conference Input:
Since the script can't hear audio, type during press conference:
```
h + Enter  =  hawkish → SELL
d + Enter  =  dovish  → BUY
n + Enter  =  neutral → NO TRADE
```

---

## 7. DISSENT VOTES

| Type | Signal | Gold Impact |
|------|--------|-------------|
| **Single dissent** | Lone voice, minor | Small short-term impact |
| **Multiple dissents** (e.g., 9-3) | Deeply divided committee | HIGH significance |
| **Hawkish dissents** (wanting higher rates) | Rates may need to stay higher | Bearish short-term |
| **Dovish dissents** (wanting lower rates) | Pivot/cut is closer | Bullish for gold |

**Medium-term:** Persistent dissents erode forward guidance credibility → higher volatility → benefits gold as safe haven.

---

## 8. FORWARD GUIDANCE LANGUAGE

Changes fall into 3 categories:

| Type | Description | Gold Impact |
|------|-------------|-------------|
| **Dovish Pivot** | Shifts from "persistent inflation" → "softening labor" | Gold rallies WELL BEFORE actual cuts |
| **Hawkish Surprise** | Emphasizes sticky inflation, need for restraint | Gold corrects severely |
| **Abandoning Guidance** | "Data dependent" only | High volatility, gold sensitive to every data release |

> **The "Micro-Change" Effect:** Even changing one word
> (e.g., "patient" → "concerned," "some" → "significant")
> can trigger massive repricing.

---

## 9. BALANCE SHEET (QT/QE) GUIDANCE

| Policy | Balance Sheet | Real Yields | USD | Gold |
|--------|-------------|-------------|-----|------|
| **QE** (buying assets) | Expanding | Falling/Negative | Weakens | **STRONGLY BULLISH** |
| **QT** (maturing assets) | Shrinking | Rising | Strengthens | Headwind/Neutral |
| **QT Slowdown/End** | Signaling end | Expected to fall | Softens | **BULLISH** |
| **QE Resume** | Signaling purchases | Plunging | Weakening | **EXTREMELY BULLISH** |

> Any hint of slowing QT pace, pausing QT, or resuming QE = major bullish signal for gold.

---

## 10. PRE-FOMC POSITIONING

### The Lucca-Moench Pre-FOMC Drift:
- Academic research found S&P 500 excess returns in 24 hours prior to FOMC
- **This drift does NOT apply to gold** — no statistically significant pre-announcement drift
- Gold tends to be **choppy and range-bound** before FOMC, not directional

### What Happens Pre-FOMC:
1. Options implied volatility spikes → "volatility crush" right before announcement
2. If pre-meeting data hints at hawkish pivot → funds cut net-long gold positions
3. CFTC CoT data shows institutional positioning shifts ahead of meetings
4. ETF flows (GLD/IAU) signal institutional sentiment

---

## 11. POST-FOMC REVERSAL PATTERNS

### The Three-Phase Lifecycle:
1. **Pre-Meeting Compression** ("Buy the Rumor"): Gold trends in anticipation
2. **Knee-Jerk Reaction** ("Sell the News"): Sharp spike/plunge at 2:00 PM
3. **The Reversal** ("True Pivot"): Initial move stalls in 30-90 min → reverses

### Key Statistics:
- FOMC days expand gold's daily range WELL above average
- Net change (open-to-close) is frequently MUTED vs intraday swing → indicates retracement
- True trend continuation often materializes the NEXT session
- Pattern = **initial overreaction → mean reversion**

---

## 12. "DATA-DEPENDENT" LANGUAGE

When the Fed says "data dependent":
- They've abandoned a preset roadmap → maximum uncertainty
- Gold becomes **hyper-sensitive to every economic release** (CPI, NFP, PCE)
- Choppy, range-bound action dominates
- Each major data release becomes a **mini-FOMC**

### Most Critical Data in Data-Dependent Regime:
1. CPI and PCE inflation reports (most important)
2. Nonfarm Payrolls, unemployment rate, wage growth
3. GDP prints
4. ISM/PMI surveys

---

## 13. THREE TRANSMISSION CHANNELS

All FOMC factors affect gold through 3 channels:

### Channel 1: Real Interest Rates (THE Dominant Driver)
- Gold yields nothing → competes with yield-bearing Treasuries
- Rising real yields = bearish | Falling/negative real yields = bullish

### Channel 2: US Dollar (DXY)
- Gold priced in USD globally → inverse relationship
- Hawkish Fed strengthens USD = bearish | Dovish Fed weakens USD = bullish

### Channel 3: Inflation Expectations & Safe-Haven Demand
- Gold = classic inflation hedge → benefits when Fed loses inflation credibility
- Gold = safe-haven → benefits in recession/crisis/policy uncertainty
- **Stagflation** (high inflation + economic weakness) = historically the STRONGEST gold backdrop

> **Monitor in real-time:** 2-year & 10-year Treasury real yields + DXY.
> Gold will almost always move inversely to these two.
> If yields and gold rise TOGETHER → structural safe-haven demand overriding yield model (rare but significant).

---

## FOMC TRADING CHECKLIST

### Before FOMC:
- [ ] Check CME FedWatch probabilities (what's priced in)
- [ ] Note recent CPI/PCE/NFP results (data context)
- [ ] Is this a SEP meeting? (dot plot = bigger move potential)
- [ ] Set `--probs` and `--dots-expect` in the sniper
- [ ] Identify key XAUUSD technical levels

### At 2:00 PM EST:
- [ ] **DO NOT** trade the initial spike
- [ ] Check rate decision vs expectations
- [ ] Read statement for language changes vs prior
- [ ] Check dot plot (if SEP meeting) vs expectations
- [ ] Check dissent votes

### At 2:30 PM EST (Press Conference):
- [ ] Watch for tone — hawkish or dovish?
- [ ] Look for reversal patterns on 5M/15M charts
- [ ] Type h/d/n in terminal for manual signal
- [ ] Wait for institutional positioning to clarify
- [ ] Cross-reference DXY and real yields

### After FOMC:
- [ ] True trend often shows next session
- [ ] Watch for position unwinds
- [ ] FOMC Minutes (3 weeks later) can extend the move