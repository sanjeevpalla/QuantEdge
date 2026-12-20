# QuantEdge Strategy Rulebook

**Rulebook version:** 0.18.0 (shared parameters and all strategies S01–S15 approved 2026-12-20; implementation notes §8; 0.18.0: fixed 2R target and pivot trailing stop, §2.9, §2.9.1)
**Date:** 2026-12-20
**Source:** *Day Trading with Pivot Points & Price Action* (Vikram Prabhu, 2019), file `docs/Price Action Day Trading for Nifty & BankNifty.pdf`, 104 pages. Page numbers below are the book's printed page numbers, which equal the PDF page numbers.
**Spec reference:** `INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md` v1.8, §4, §9 and §10.5.

> **Status: all 15 strategies (S01–S15) are `READY` (approved 2026-12-20).** All 15 are implemented (Phase 3, rule version 0.2.0) with passing fixtures; each starts disabled and is switched on in Settings (spec v1.4 §9.3). §8 records how the code reads the rules where the wording left a choice. Each one depended on at least one qualitative term ("big candle", "near", "room to move", "small consolidation") that this rulebook turns into a named parameter with a *proposed* default. Proposed defaults are not source rules. A strategy may be marked `READY` only after the user approves its parameters and its stop/target policy (spec §4.4, §4.5).
>
> **Approval log:** 2026-12-20 — user approved all shared parameters in §2 (session buckets, CPR width, virgin CPR, swing/turning points, gaps, candle classification and confirmation patterns, proximity and room, stop/target policy, cross-index rule, previous-day first candle) and the conflict rule in §3, as proposed in v0.1.0. Strategy-specific parameters in §4 remain proposals.
> 2026-12-20 — user approved S04 Evening Star with the proposed parameters (latest trigger candle 12, retest disabled) and chose to cancel the setup on a candle close above candle 1's high.
> 2026-12-20 — user approved S01 OD with the proposed parameters (no shape rule), plus a hand-over to the ODR watch when a bullish gap-up candle fails the room check, and a fallback stop at candle 1's low when the PDH stop is wider than 0.60%.
> 2026-12-20 — user approved S03 PPT with the proposed parameters: engulf mode B (open inside or below the CPR, close beyond it by 0.02%), and a 2R-only target flagged `OVERLAP_S01` when candle 1 also closes beyond PDH/PDL.
> 2026-12-20 — user approved S14 RCBO with the proposed parameters: blocked when the breakout close is inside the CPR or within 0.10% below it; no strong-candle requirement.
> 2026-12-20 — user approved S15 GCBO with the proposed parameters: RCBO's CPR block applied by symmetry (breakdown close inside the CPR or within 0.10% above it is blocked).
> 2026-12-20 — user approved S02 ODR with the proposed parameters: bearish only (no gap-down mirror), resistance within 0.15% above candle 1's close, cancelled on a close above the resistance, latest trigger candle 18 (10:45), retest disabled.
> 2026-12-20 — user approved S13 CPRBO with the proposed parameters: first approach to the CPR only, average and wide CPRs only (narrow and very wide blocked), consolidation optional, breakouts bound by the 15:00 last entry time.
> 2026-12-20 — user approved S05 Morning Star with the proposed trigger (close above PDL, up to candle 12), the shared nearer-of-CPR-and-2R target, and cancellation on a candle close below candle 1's low.
> 2026-12-20 — user approved S06 Virgin CPR Reversal with the proposed parameters (opening and midday sessions only, all virgin CPRs up to 6 days tracked, fig. 5.21 read as resistance) and chose to count a confirmation candle within 0.10% of the zone.
> 2026-12-20 — user approved S07 RCR with the proposed parameters (CPR confluence as a flag only, opening and midday sessions only, a close above candle 1's high cancels the setup and passes it to S14) and chose no minimum pullback before the retest.
> 2026-12-20 — user approved S08 GCR with the proposed parameters (0.10% overshoot below candle 1's low, a close beyond it passes the setup to S15, base detection disabled in V1, CPR confluence as a flag only, opening and midday sessions only, no minimum pullback).
> 2026-12-20 — user approved S09 Gap Up Rejection with the proposed parameters (big gap ≥ 0.50%, resistance within 0.15% above candle 1's high, "late afternoon" read as the exit, one trade per gap with Evening Star suppressed after a valid S09 signal).
> 2026-12-20 — user approved S10 Gap Down Rejection with the proposed parameters (bullish breakout after the fill, gap open up to 3 days, strong or marubozu breakout candle required, first breakout only, base as a flag, signals until 15:00).
> 2026-12-20 — user approved S11 M and S12 W with the proposed parameters (leg 1 ≥ 0.40%, leg 2 ≥ 75% with no upper bound for W, 0.10% overshoot, close above/below beyond it resets, ≥ 6 candles between tests, candle-close entries only, signals until 15:00, W stop extended to S1 when within 0.10%). All 15 strategies are now approved.

> **Copyright.** The book is copyrighted. This rulebook paraphrases the rules and cites pages; it does not reproduce the text. Do not ship the PDF or long extracts in the application.

> **Extraction note.** Rules were taken from the book's text, captions and per-figure annotations (A, B, C…). The chart images themselves were not machine-read. Chart-level checks (for example, exactly where a stop sat in a figure) must be confirmed by the user against the PDF before approval.

---

## 1. How to read this rulebook

### 1.1 Provenance tags

| Tag | Meaning |
|---|---|
| `SOURCE_EXPLICIT` | Stated in the book's text or figure annotations. Page cited. |
| `SOURCE_EXAMPLE` | Not stated as a rule, but consistent across the book's worked examples. Needs user confirmation. |
| `NOT_FORMALIZED` | Qualitative in the book. Represented by a named parameter with a **proposed** default awaiting approval. |
| `USER_APPROVED_PARAMETER` | A parameter value the user has approved. All shared parameters in §2–§3 were approved on 2026-12-20. |
| `PLATFORM_RULE` | Not from the book; imposed by the spec (risk, session, no look-ahead). |

### 1.2 Book-wide statements that must appear in the product

These come from pp. 37–38 and must be shown in strategy documentation and the risk disclaimer (spec §4.1):

- The patterns are high-probability, not certain; any pattern can fail on any day.
- A stop-loss is mandatory on every trade.
- Paper trading is recommended until results are consistent.
- All patterns use the **5-minute timeframe** on the **spot (index) chart** (p. 38, p. 100).
- Event days (election results, exit polls, RBI policy, budget/FM press conferences) should be skipped (p. 27).

---

## 2. Shared definitions

All strategies use these definitions. Each item is a deterministic, unit-tested service in `market_context` or a shared candle-classification module.

### 2.1 Timeframe and session

| Item | Rule | Provenance |
|---|---|---|
| Signal timeframe | 5-minute candles of the NIFTY 50 / BANKNIFTY spot index | `SOURCE_EXPLICIT` p. 27, 38, 100 |
| First candle | The 09:15–09:20 IST candle | `SOURCE_EXPLICIT` (p. 39: "first 5 min candle of the day") |
| Candle numbering | Candle *n* = the *n*-th 5-minute candle of the session (09:15 = candle 1) | `PLATFORM_RULE` |
| Signal timing | A signal is emitted only after its trigger candle is final (end time + grace period) | `PLATFORM_RULE` (spec §8.2) |
| Entry reference | "Enter on candle close" = the trigger candle's close is the spot entry reference | `SOURCE_EXPLICIT` (used throughout ch. 5) |
| Square-off | 15:20 IST; no new entries after `last_entry_time` | `PLATFORM_RULE` |

**Session buckets** (the book uses "opening", "mid-afternoon", "late afternoon" without times) — `USER_APPROVED_PARAMETER` (2026-12-20):

| Parameter | Approved value |
|---|---|
| `session.opening` | 09:15–10:30 IST |
| `session.midday` | 10:30–13:30 IST |
| `session.late_afternoon` | 13:30–15:00 IST |
| `session.last_entry_time` | 15:00 IST |

### 2.2 Pivot points (p. 11)

Floor-trader pivots from the previous period's high (H), low (L) and close (C). Same formula for daily, weekly and monthly pivots. `SOURCE_EXPLICIT`.

```
PP = (H + L + C) / 3
R1 = 2·PP − L        S1 = 2·PP − H
R2 = PP + (H − L)    S2 = PP − (H − L)
R3 = H + 2·(PP − L)  S3 = L − 2·(H − PP)
```

Priority: nearer-period pivots are stronger (daily > weekly > monthly > yearly) (p. 12). When weekly or monthly pivots sit close to the CPR they are not considered strong (p. 50). `SOURCE_EXPLICIT`.

### 2.3 CPR — Central Pivot Range (p. 13, 23)

`SOURCE_EXPLICIT`:

```
Pivot = (H + L + C) / 3
BC    = (H + L) / 2
TC    = (Pivot − BC) + Pivot
```

BC can be above TC (p. 23). **Platform rule:** store `cpr_top = max(TC, BC)` and `cpr_bottom = min(TC, BC)`; strategies refer to `cpr_top` / `cpr_bottom` only.

Book statements about CPR (pp. 15–17, 20–21): price above CPR is a bullish-bias day, below is bearish-bias (a guideline, not a trigger); wide CPR is strong support/resistance and suggests a range day; narrow CPR is easily pierced and suggests a trending day; avoid going long just below the CPR or short just above it.

**CPR width classification** — `USER_APPROVED_PARAMETER` (2026-12-20):

| Parameter | Approved value |
|---|---|
| `cpr.width_pct` | `(cpr_top − cpr_bottom) / pivot × 100` |
| `cpr.class_lookback_days` | 60 trading days, per underlying |
| `cpr.narrow_below_percentile` | 30th percentile of `width_pct` over the lookback |
| `cpr.wide_above_percentile` | 70th percentile; between the two = average |
| `cpr.very_wide_above_percentile` | 90th percentile (used by CPRBO) |

### 2.4 Virgin CPR (pp. 18–19, 60, 63)

| Item | Rule | Provenance |
|---|---|---|
| Definition | A session whose price did not enter its own CPR. That CPR is "virgin" for following days | `SOURCE_EXPLICIT` p. 18, 60 |
| Wick tolerance | Still virgin if no candle *body* entered the CPR and only one or two wicks did | `SOURCE_EXPLICIT` p. 18, 63 |
| Strength by age | Most effective within roughly the last week (4–6 trading days); not considered at 15+ days | `SOURCE_EXPLICIT` p. 18, 60 |
| Strength by time of day | Strong at the opening; weak in mid-to-late afternoon | `SOURCE_EXPLICIT` p. 18–19, 60 |
| Invalidation | Once price trades through it, it is no longer virgin | `USER_APPROVED_PARAMETER` (2026-12-20) (consumption rule below) |

| Parameter | Approved value |
|---|---|
| `virgin_cpr.max_wick_entries` | 2 candles whose wick (not body) entered the CPR |
| `virgin_cpr.max_age_days` | 6 trading days (eligible); age reported on every signal |
| `virgin_cpr.consumed_when` | any later 5m candle *closes* inside or through the zone |

### 2.5 Previous-day and current-day levels (pp. 27–28)

| Level | Rule | Provenance |
|---|---|---|
| PDH / PDL | Previous session's high and low (5m spot) | `SOURCE_EXPLICIT` p. 27 |
| PDH/PDL strength | Stronger when today opened outside the previous day's range | `SOURCE_EXPLICIT` p. 27, 75 |
| Turning points | Prior-day levels where price turned from sideways to trend, broke out, or broke support/resistance | `SOURCE_EXPLICIT` p. 27 — detector disabled; manual annotation (approved) |
| Current-day high/low | Updated live; many stops sit there | `SOURCE_EXPLICIT` p. 28 |
| Swing highs/lows | Spikes at chart extremes on the **daily** timeframe | `SOURCE_EXPLICIT` p. 28, 31 — fractal detector, `USER_APPROVED_PARAMETER` (2026-12-20) |
| Supply/demand zones | Origin of a sell-off / rally, read on 30m or 1h (5m if recent) | `SOURCE_EXPLICIT` p. 28, 31 — **manual annotation in V1** (spec §8.3) |
| Gaps | Daily-chart gaps; gap borders are strong support/resistance; gaps tend to fill | `SOURCE_EXPLICIT` p. 33–34 |

| Parameter | Approved value |
|---|---|
| `swing.daily_fractal_bars` | 2 bars each side (daily) |
| `swing.intraday_fractal_bars` | 3 bars each side (5m), used for "previous swing low/high" targets |
| `turning_points.enabled` | false (manual annotation until a detector is approved) |

### 2.6 Gap definition (p. 72)

`SOURCE_EXPLICIT`: a **gap up** is measured from the previous day's high to today's open; a **gap down** from the previous day's low to today's open.

- `gap_up = open_today > PDH`, size = `open_today − PDH`
- `gap_down = open_today < PDL`, size = `PDL − open_today`
- Gap-fill (gap up) = price trades at or below PDH; (gap down) = at or above PDL. A gap may stay unfilled for days (p. 76–78).

| Parameter | Approved value |
|---|---|
| `gap.min_size_pct` | 0.15% of PDH/PDL (smaller openings outside the range count as "opened outside range" but not as a gap pattern) |
| `gap.big_size_pct` | 0.50% (used by Gap Up Rejection "big gap") |
| `gap.max_days_open` | 3 trading days (Gap Down Rejection eligibility) |

### 2.7 Candle classification (p. 24–25)

The book uses four candle types: marubozu, near-marubozu (small wicks), pin bar, doji. It stresses location over candle shape (p. 24). Numeric definitions are `USER_APPROVED_PARAMETER` (2026-12-20):

| Parameter | Approved value |
|---|---|
| `candle.bullish` / `bearish` | close > open / close < open |
| `candle.doji_max_body_ratio` | body ≤ 10% of range |
| `candle.marubozu_min_body_ratio` | body ≥ 80% of range |
| `candle.strong_min_body_ratio` | body ≥ 60% of range (near-marubozu) |
| `candle.pin_min_wick_ratio` | rejection wick ≥ 2× body and ≥ 60% of range |
| `candle.pin_body_zone` | body in the top third (bullish pin) / bottom third (bearish pin) of the range |
| `candle.big_first_candle` | first-candle range ≥ 1.5× median first-candle range of the last 20 sessions |
| `candle.average_first_candle` | first-candle range ≥ 1.0× that median |
| `candle.big_breakout_candle` | range ≥ 1.5× median 5m range of the session so far, and `strong_min_body_ratio` met |

"Bullish/bearish pattern" as a **confirmation** (used by Virgin CPR, RCR, GCR, M, W) — approved: a bullish confirmation is a bullish pin bar, a bullish strong/marubozu candle, or a doji followed by a bullish candle; bearish is the mirror. `USER_APPROVED_PARAMETER` (2026-12-20).

### 2.8 Proximity ("at", "near", "just above/below")

| Parameter | Approved value |
|---|---|
| `near.level_tolerance_pct` | 0.10% of price |
| `room.min_reward_multiple` | distance to the next major opposing level ≥ 2 × stop distance (book example: 20-point stop, 40–50 points of room, p. 41) |
| `major_level.set` | daily CPR, daily/weekly/monthly pivots, PDH/PDL, virgin CPRs, gap borders, manual supply/demand zones |

### 2.9 Stop and target conventions (pp. 41–43, 81–82)

Book-wide guidance, `SOURCE_EXPLICIT`:

- Place the stop beyond a support/resistance level (or a confluence of levels), not just beyond the entry candle; an entry-candle stop is acceptable but can be too large (p. 41).
- Check reward vs risk before entry; take only trades with reward clearly larger than risk (p. 41).
- Default target is the next pivot / support / resistance, or **2R**; trailing the stop on trend days is optional (p. 39, 42–43, 93).
- Breakouts can run through pivots; only a (wide) CPR in the path is a reason to skip a breakout (p. 81).
- When the stop is large, trade a smaller position (p. 82). **Platform rule (spec v1.8):** every trade is one lot and there is no rupee cap; `stop.max_distance_pct` is the only limit on stop size.

**Platform stop policy** — the book often lists several acceptable stops per strategy. Each strategy below lists its candidates in priority order. Approved resolution, `USER_APPROVED_PARAMETER` (2026-12-20):

| Parameter | Approved value |
|---|---|
| `stop.policy` | `STRUCTURAL_FIRST`: use the first listed structural level that lies beyond the entry; fall back to the entry/setup candle extreme |
| `stop.buffer_pct` | 0.03% of price beyond the chosen level |
| `stop.max_distance_pct` | 0.60% of price; a wider stop rejects the setup (`STOP_TOO_WIDE`) |
| `target.policy` | **`FIXED_R`** (owner decision 2026-12-20, v0.18.0): the target is always entry ± 2 × the stop distance. Levels neither set nor block it. *Was `NEAREST_OF(level_target, 2R)` up to v0.17.0.* |
| `target.min_rr` | 1.5, unused under `FIXED_R` (`INSUFFICIENT_ROOM` was the rejection when room was short; it no longer occurs) |
| `target.fixed_exit` | **false** (v0.18.0): 2R is a reference only; long options do not exit there |
| `trailing.enabled` | **true** (v0.18.0); rule in §2.9.1. *Was false.* |

**v0.18.0 supersedes the per-strategy target text below.** Each strategy's "Target" line, the S01 room filter, the S02 hand-over from S01 (which started on an S01 `INSUFFICIENT_ROOM`) and the CPR-in-path checks of S06/S13 describe v0.17.0. Under `FIXED_R` every confirmed signal's target is 2R, and none of those room checks rejects. The code keeps them for `NEAREST_OF` only.

#### 2.9.1 Pivot trailing stop (v0.18.0, `USER_APPROVED_PARAMETER` 2026-12-20)

The book allows trailing on trend days (p. 39, 42–43, 93–94). The platform rule:

| Parameter | Approved value |
|---|---|
| `trailing.levels` | daily `pp`, `r1`, `r2`, `r3`, `s1`, `s2`, `s3`, `cpr_top`, `cpr_bottom` (sorted, duplicates removed) |
| `trailing.trigger` | `CANDLE_CLOSE_BEYOND`: a final 5-minute spot candle closes beyond a level |

- **Long:** take the highest level strictly between the entry and the candle close. If there is one, the stop moves to the next level below it. Close above R1 → stop to the level just below R1 (CPR top or P); close above R2 → stop to R1. When the crossed level is the lowest level, the stop stays.
- **Short:** mirrored. Close below S1 → stop to the level just above S1; close below S2 → stop to S1.
- The stop never moves back. Exit is on the trailed stop or at square-off; there is no fixed target exit.
- The option stop follows the spot stop as spec v1.8 §10.5 describes. This applies to long options only; credit spreads close at square-off.

The **option** stop is derived from the spot stop per spec §10.1 step 6 and §11.2. The book's delta rule of thumb (ATM ≈ half the spot stop, p. 100–101) is **not** used, because the spec forbids assuming premium moves by delta × spot move.

### 2.10 Cross-index filter (pp. 28, 35–36, 99)

`SOURCE_EXPLICIT`: NIFTY and BANKNIFTY usually move together. Take a trade when both show the same pattern, or when the other index is flat but has no opposing barrier. Skip when the other index sits at a strong opposing level, especially its CPR (p. 36, 99, fig. 5.59).

Platform mapping to spec §9.2 modes:

| Mode | Rule |
|---|---|
| `BLOCK_ON_OPPOSING_MAJOR_LEVEL` (default for all strategies) | Allow if the other index confirms the direction or is neutral; block if the other index is within `near.level_tolerance_pct` of a major level that opposes the trade (resistance for longs, support for shorts) or is trading inside its CPR against the trade |
| `CONFIRM` | Other index must show the same direction state |
| `NEUTRAL_ALLOWED` | Other index may be anything except opposite direction |

"Direction state" of the other index — approved: bullish if price is above its `cpr_top` and above its session open; bearish if below `cpr_bottom` and below its open; neutral otherwise. `USER_APPROVED_PARAMETER` (2026-12-20).

### 2.11 "Previous day's first candle" extension

RCR, GCR, RCBO and GCBO also apply to the **previous** session's first candle if its high/low has not been broken since (p. 64, 68, 92, 95, fig. 5.54, 5.59). Platform: `use_previous_day_first_candle` per strategy, default `true`, and the setup records which candle it used.

---

## 3. Strategy catalogue

| ID | Strategy | Direction | Pages | Basis | Status |
|---|---|---|---|---|---|
| S01 | OD — Open Drive | Both | 39–43 | First candle vs PDH/PDL | **READY** (2026-12-20) |
| S02 | ODR — Open Drive Rejection | Bearish | 44–48 | Gap-up first candle into resistance | **READY** (2026-12-20) |
| S03 | PPT — Pivot Pressure Trade | Both | 49–51, 53 | First candle through CPR | **READY** (2026-12-20) |
| S04 | Evening Star | Bearish | 52, 54–56 | Gap-up, bearish start, close below PDH | **READY** (2026-12-20) |
| S05 | Morning Star | Bullish | 57–59 | Gap-down, bullish start, close above PDL | **READY** (2026-12-20) |
| S06 | Virgin CPR Reversal | Both | 18–19, 60–63 | Reaction at a virgin CPR | **READY** (2026-12-20) |
| S07 | RCR — Red Candle Retracement | Bearish | 64–67 | Retest of the first red candle's high | **READY** (2026-12-20) |
| S08 | GCR — Green Candle Retracement | Bullish | 68–71 | Retest of the first green candle's low | **READY** (2026-12-20) |
| S09 | Gap Up Rejection | Bearish | 72–74 | Bearish first candle on a big gap up | **READY** (2026-12-20) |
| S10 | Gap Down Rejection | Bullish | 75–78 | Breakout after a gap down fills | **READY** (2026-12-20) |
| S11 | M Pattern Reversal | Bearish | 83–86 | Retest of the day's high | **READY** (2026-12-20) |
| S12 | W Pattern Reversal | Bullish | 87–90 | Retest of the day's low | **READY** (2026-12-20) |
| S13 | CPRBO — CPR Breakout | Both | 79–82 | Breakout of today's CPR | **READY** (2026-12-20) |
| S14 | RCBO — Red Candle Breakout | Bullish | 91–94, 99 | Break above the first red candle's high | **READY** (2026-12-20) |
| S15 | GCBO — Green Candle Breakout | Bearish | 95–98 | Break below the first green candle's low | **READY** (2026-12-20) |

**Related setups that can conflict** (the engine must resolve these deterministically):

- S01 OD vs S02 ODR: a bullish gap-up first candle is OD if it has room above, and an ODR watch if resistance sits just above its close (p. 39, 44; fig. 5.7 is both).
- S07 RCR vs S14 RCBO: after a big red first candle, a rejection at its high is RCR; a close above its high is RCBO (p. 91).
- S08 GCR vs S15 GCBO: mirror of the above (p. 95).
- S04 Evening Star vs S09 Gap Up Rejection: both start from a gap up with a bearish first candle. Gap Up Rejection shorts the first candle's close (target PDH); Evening Star waits for a close below PDH (target CPR). Resolved (user decision 2026-12-20): one trade per gap — a valid S09 signal suppresses Evening Star on that underlying for the day (`DUPLICATE_SETUP`).
- S03 PPT vs S01 OD: a first candle that closes above both CPR and PDH meets both definitions.

Conflict rule (`USER_APPROVED_PARAMETER` (2026-12-20)): opposite-direction signals on the same underlying and candle cancel each other (`CONFLICTING_SIGNALS`); same-direction signals merge into one setup that lists all strategy IDs, using the most conservative stop.

---

## 4. Strategy rules

Each strategy lists: setup, entry, stop, target, filters, parameters, open questions, and test fixtures. Rule version for all: `0.1.0`.

### S01 — OD (Open Drive)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 39–43 (fig. 5.1–5.4). **Direction:** bullish and bearish. **Required levels:** PDH, PDL, daily/weekly/monthly pivots, CPR.
- **Setup** — `SOURCE_EXPLICIT` (p. 39):
  - Long: candle 1 is bullish and closes **above PDH**.
  - Short: candle 1 is bearish and closes **below PDL**.
  - Candle 1 may open gapped or inside the previous day's range; only its close matters.
  - Shape is not required (`od.require_preferred_shape` = false, `USER_APPROVED_PARAMETER` (2026-12-20)). A pin bar or strong candle is recorded as a quality flag `PREFERRED_SHAPE`.
- **Room filter** — `SOURCE_EXPLICIT` (p. 39), threshold `USER_APPROVED_PARAMETER` (2026-12-20): the next major opposing level (§2.8) must be at least 2 × the stop distance away (`room.min_reward_multiple` = 2.0). Otherwise reject with `INSUFFICIENT_ROOM`.
- **Hand-over to ODR** — `USER_APPROVED_PARAMETER` (2026-12-20): when a **bullish gap-up** candle 1 (open > PDH) closes above PDH but fails the room filter, log the OD rejection and start the S02 ODR watch for a close below candle 1's low (fig. 5.7 is this case). ODR emits signals only once S02 is approved. There is no hand-over for the bearish side, because ODR is bearish-only.
- **Entry:** candle 1 close. **Earliest signal:** 09:20 IST + grace. **Latest signal:** candle 1 only.
- **Stop** — candidates from p. 39, 41–43; order `USER_APPROVED_PARAMETER` (2026-12-20):
  1. Below PDH for longs / above PDL for shorts, beyond the confluence with the nearest pivot when one lies just beyond (e.g. PDH + R1), plus the 0.03% buffer.
  2. If stop 1 is wider than `stop.max_distance_pct` (0.60%), fall back to **below candle 1's low** (longs) / **above candle 1's high** (shorts), plus the buffer.
  3. If stop 2 is also wider than 0.60%, reject with `STOP_TOO_WIDE`.
  - The pivot-only stop (book option 3) is used only as part of the confluence in step 1.
- **Target:** the nearer of the next pivot / support / resistance and 2R, with at least 1.5R of room (shared target policy). No trailing (shared).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Session notes:** opening pattern by definition.
- **Parameters (approved 2026-12-20):** `od.require_preferred_shape` = false, `od.handover_to_odr` = true, `od.stop_fallback_to_candle1` = true, plus the shared `room.*`, `stop.*` and `target.*` values.
- **Resolved questions:**
  1. Shape: no shape rule; preferred shapes are a quality flag (user decision 2026-12-20).
  2. Failed room check on a bullish gap-up candle: hand over to the ODR watch (user decision 2026-12-20).
  3. PDH too far below the entry: fall back to candle 1's low; reject only if that is also too wide (user decision 2026-12-20).
- **Fixtures:** bullish close above PDH with room (signal); bullish close above PDH with daily R1 just above (no signal, `INSUFFICIENT_ROOM`); same on a gap-up open (no OD signal, ODR watch started); bearish close below PDL (signal short); bullish candle closing exactly at PDH (boundary: no signal); candle 1 bullish but close below PDH (no signal); bullish candle with a long upper wick closing above PDH with room (signal, no `PREFERRED_SHAPE` flag); 0.9% gap up where the PDH stop is 0.8% away and candle 1's low is 0.4% away (signal, stop at candle 1's low); same with candle 1's low 0.7% away (no signal, `STOP_TOO_WIDE`).

### S02 — ODR (Open Drive Rejection)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 44–48 (fig. 5.5–5.8). **Direction:** bearish only — no gap-down mirror (`USER_APPROVED_PARAMETER` (2026-12-20)). **Required levels:** PDH, daily/weekly pivots, manual supply zones, daily swing highs.
- **Setup** — `SOURCE_EXPLICIT` (p. 44–45):
  - Gap-up opening above PDH, using the shared gap definition (open ≥ PDH + 0.15%, `gap.min_size_pct`) (p. 44).
  - Candle 1 is bullish (a pin bar qualifies, fig. 5.6, 5.8).
  - A resistance lies **within 0.15% above candle 1's close** (`odr.resistance_max_distance_pct` = 0.15, `USER_APPROVED_PARAMETER` (2026-12-20)): a daily or weekly pivot, a manual supply zone, or a daily swing high (fig. 5.6–5.8).
  - Do not go long; wait for candle 1's low to break (p. 45).
- **Hand-over from OD:** when S01 rejects a bullish gap-up candle 1 for `INSUFFICIENT_ROOM`, this watch starts. ODR still applies its own conditions above; if no resistance lies within 0.15%, no ODR setup exists.
- **Entry trigger** — `SOURCE_EXPLICIT` (p. 45–48): short at the close of the first later candle that **closes below candle 1's low**. Examples triggered on candle 5, 7 and 16.
- **Earliest signal:** candle 2 close (09:25 + grace). **Latest signal:** candle 18, i.e. the 10:40–10:45 candle (`odr.max_trigger_candle` = 18, `USER_APPROVED_PARAMETER` (2026-12-20)). Reason code `SETUP_EXPIRED` after that.
- **Cancellation** — `USER_APPROVED_PARAMETER` (2026-12-20): the setup is cancelled if any candle **closes above the resistance** before the trigger. Reason code `SETUP_INVALIDATED_RESISTANCE_BROKEN`.
- **Stop:** above the resistance cluster over candle 1 (the highest level of the daily/weekly pivots, R1, supply zone or swing high that formed the resistance), plus the 0.03% buffer (p. 45–48). If wider than 0.60%, reject with `STOP_TOO_WIDE` (shared).
- **Target:** the nearer of today's CPR and 2R, with at least 1.5R of room (shared).
- **Re-entry:** a retest of candle 1's low from below after a missed trigger (p. 45–48) is not traded (`odr.retest_enabled` = false, `USER_APPROVED_PARAMETER` (2026-12-20)).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `odr.resistance_max_distance_pct` = 0.15, `odr.max_trigger_candle` = 18, `odr.cancel_on_close_above_resistance` = true, `odr.gap_down_mirror` = false, `odr.retest_enabled` = false, plus shared gap, stop, target and cross-index values.
- **Resolved questions:**
  1. Gap-down mirror: none; ODR is bearish only (user decision 2026-12-20).
  2. Close above the resistance before the trigger: cancels the setup (user decision 2026-12-20).
  3. Latest trigger: candle 18, by 10:45 IST (user decision 2026-12-20).
- **Fixtures:** gap-up bullish candle 1 with the weekly pivot 0.10% above its close, candle 5 closes below its low (signal); resistance 0.25% above (no ODR; may be OD); gap of 0.10% (no setup); trigger on candle 18 (signal); first close below the low on candle 19 (no signal, `SETUP_EXPIRED`); candle 3 closes above the resistance, candle 6 closes below candle 1's low (no signal, cancelled); a wick above the resistance without a close (still valid); OD rejected for room on a gap-up candle with resistance 0.10% above (ODR watch starts, signal on later trigger); bearish candle 1 on a gap down (no setup: no mirror); stop above the resistance cluster 0.7% from entry (no signal, `STOP_TOO_WIDE`).

### S03 — PPT (Pivot Pressure Trade)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 49–51, 53 (fig. 5.9–5.12; fig. 5.12 is a PPT example printed in the Evening Star section). **Direction:** both. **Required levels:** today's CPR, PDH, PDL, weekly/monthly pivots.
- **Setup** — `SOURCE_EXPLICIT` (p. 49): candle 1 is bullish (bearish), **engulfs one side of the CPR** and closes on the other side.
- **Engulf definition** — mode B, `USER_APPROVED_PARAMETER` (2026-12-20):
  - Long: candle 1 is bullish, **opens at or below `cpr_top`** (inside or below the CPR), and **closes above `cpr_top` by at least 0.02%** of price (`ppt.min_close_beyond_pct`).
  - Short: candle 1 is bearish, **opens at or above `cpr_bottom`** (inside or above the CPR), and **closes below `cpr_bottom` by at least 0.02%**.
  - Mode A (open fully beyond the far side of the CPR) is not used.
- **Cross-index** — `SOURCE_EXPLICIT` (p. 49), mode approved: take it if the other index also shows PPT in the same direction, **or** trades on the same side of its own CPR (above `cpr_top` for longs, below `cpr_bottom` for shorts). Skip if the other index is at an opposing major level (`BLOCK_ON_OPPOSING_MAJOR_LEVEL`), or is inside or on the wrong side of its CPR. Reason code `CROSS_INDEX_NOT_CONFIRMED`.
- **Entry:** candle 1 close. **Earliest/latest:** candle 1 only.
- **Stop** — candidates from p. 50–51, 53; shared `STRUCTURAL_FIRST` policy:
  1. Beyond the other side of the CPR (below `cpr_bottom` for longs, above `cpr_top` for shorts), plus the 0.03% buffer.
  2. Beyond candle 1 is used only if no CPR level lies beyond the entry (not expected for a valid setup).
  - If stop 1 is wider than 0.60%, reject with `STOP_TOO_WIDE`. In practice a PPT on a CPR wider than about 0.55% of price is rejected; the book notes wide-CPR PPTs carry a large stop (p. 53).
- **Target** — `USER_APPROVED_PARAMETER` (2026-12-20):
  - Normal case: the nearer of PDH (longs) / PDL (shorts) and 2R, with at least 1.5R of room.
  - If candle 1 has **also closed beyond PDH (longs) / PDL (shorts)**, that level is behind the entry: the target is **2R only**, and the setup is flagged `OVERLAP_S01`. The shared conflict rule then merges it with the S01 OD signal into one setup using the more conservative stop.
  - Weekly and monthly pivots within 0.15% of the CPR are ignored as obstacles (`ppt.ignore_htf_pivot_within_pct_of_cpr`, p. 50).
- **Session notes:** opening pattern by definition.
- **Parameters (approved 2026-12-20):** `ppt.engulf_mode` = B, `ppt.min_close_beyond_pct` = 0.02%, `ppt.ignore_htf_pivot_within_pct_of_cpr` = 0.15%, plus shared `stop.*`, `target.*` and cross-index values.
- **Resolved questions:**
  1. Engulf definition: mode B (user decision 2026-12-20).
  2. Candle 1 also beyond PDH/PDL: target 2R only, flagged `OVERLAP_S01` (user decision 2026-12-20).
- **Fixtures:** open below CPR, close above `cpr_top` + 0.02%, other index above its CPR (signal); open inside CPR, close above it (signal under mode B); same, other index at its CPR resistance (blocked); same, other index inside its CPR (blocked, `CROSS_INDEX_NOT_CONFIRMED`); close above `cpr_top` by only 0.01% (no signal); close inside CPR (no signal); open above `cpr_top` (no setup: nothing engulfed); bearish mirror (signal short); candle 1 closes above both CPR and PDH (signal, target 2R, `OVERLAP_S01`, merged with S01); CPR 0.7% wide (no signal, `STOP_TOO_WIDE`).

### S04 — Evening Star

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 52, 54–56 (fig. 5.13–5.16). **Direction:** bearish. **Required levels:** PDH, today's CPR, pivots, supply zones.
- **Setup** — `SOURCE_EXPLICIT` (p. 52): gap-up opening; candle 1 is bearish, **or** candle 1 is a doji and candle 2 is bearish.
- **Entry trigger** — `SOURCE_EXPLICIT` (p. 52, 54–56): short at the close of the first candle that **closes below PDH**; that candle is the entry candle. It may be candle 1 itself (fig. 5.15), candle 3 (fig. 5.14) or later (candle 6, fig. 5.16). Do not short while candles hold above PDH (p. 54, 56).
- **Earliest signal:** candle 1 close. **Latest signal:** `evening_star.max_trigger_candle` = 12, i.e. the 10:10–10:15 candle (`USER_APPROVED_PARAMETER` (2026-12-20)).
- **Invalidation** — `USER_APPROVED_PARAMETER` (2026-12-20): the setup is cancelled if any candle **closes above candle 1's high** before the trigger. A wick above it does not cancel. Reason code `SETUP_INVALIDATED_NEW_HIGH`.
- **Stop candidates:** (1) above the nearest resistance over the entry — R1, a higher-timeframe supply zone, or the weekly pivot; (2) above the entry candle (p. 54–56).
- **Target:** today's CPR or 2R (p. 52, 54–56).
- **Re-entry:** a retest of PDH from below after a missed entry (p. 56). Separate trigger, disabled (`evening_star.retest_enabled: false`, `USER_APPROVED_PARAMETER` (2026-12-20)).
- **Suppressed by S09:** if S09 Gap Up Rejection has emitted a valid signal on the same underlying that day, this setup is suppressed with `DUPLICATE_SETUP` (`USER_APPROVED_PARAMETER` (2026-12-20), see S09).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `gap.min_size_pct` = 0.15% (shared), `candle.doji_max_body_ratio` = 10% (shared), `evening_star.max_trigger_candle` = 12, `evening_star.invalidate_on_close_above_candle1_high` = true, `evening_star.retest_enabled` = false.
- **Resolved questions:**
  1. New high before the trigger: cancel on a candle **close** above candle 1's high; wicks do not cancel (user decision 2026-12-20).
  2. Latest trigger: candle 12, i.e. by 10:15 IST (user decision 2026-12-20).
- **Fixtures:** gap up, bearish candle 1 closes below PDH (signal at candle 1); bearish candle 1 above PDH, candle 3 closes below (signal at candle 3); doji then bearish then close below PDH (signal); bullish candle 1 (no setup); candle 2 wicks above candle 1's high, candle 4 closes below PDH (signal: wick does not cancel); candle 2 closes above candle 1's high, candle 5 closes below PDH (no signal, `SETUP_INVALIDATED_NEW_HIGH`); first close below PDH on candle 13 (no signal, expired); gap of 0.10% (no setup, below `gap.min_size_pct`).

### S05 — Morning Star

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 57–59 (fig. 5.17–5.19). **Direction:** bullish. **Required levels:** PDL, today's CPR.
- **Setup** — `SOURCE_EXPLICIT` (p. 57): mirror of Evening Star — gap-down opening (open ≤ PDL − 0.15%, shared `gap.min_size_pct`); candle 1 is bullish, **or** candle 1 is a doji and candle 2 is bullish.
- **Entry trigger** — `SOURCE_EXAMPLE` (fig. 5.18–5.19), confirmed `USER_APPROVED_PARAMETER` (2026-12-20): long at the close of the first candle that **closes above PDL**. It may be candle 1 (both book examples) or a later candle.
- **Earliest signal:** candle 1 close. **Latest signal:** candle 12, i.e. the 10:10–10:15 candle (`morning_star.max_trigger_candle` = 12, `USER_APPROVED_PARAMETER` (2026-12-20)). Reason code `SETUP_EXPIRED` after that.
- **Invalidation** — `USER_APPROVED_PARAMETER` (2026-12-20), mirror of S04: the setup is cancelled if any candle **closes below candle 1's low** before the trigger. A wick below it does not cancel. Reason code `SETUP_INVALIDATED_NEW_LOW`.
- **Stop** — candidates from fig. 5.18–5.19, in this order; the first one within 0.60% is used, plus the 0.03% buffer:
  1. Below PDL (fig. 5.18).
  2. Below the entry candle (fig. 5.19).
  - If neither is within 0.60%, reject with `STOP_TOO_WIDE`.
- **Target** — `USER_APPROVED_PARAMETER` (2026-12-20): the nearer of today's CPR and 2R, with at least 1.5R of room (shared target policy). This usually exits at the CPR, matching the book's quick exits (fig. 5.18–5.19). No trailing.
- **Re-entry:** a retest of PDL from above after a missed entry is not traded (`morning_star.retest_enabled` = false, mirror of S04).
- **Session notes:** the author rates Morning Star below Evening Star; it occurs less often (p. 57).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `morning_star.max_trigger_candle` = 12, `morning_star.invalidate_on_close_below_candle1_low` = true, `morning_star.retest_enabled` = false, plus shared gap, doji, stop, target and cross-index values.
- **Resolved questions:**
  1. Trigger: close above PDL, allowed after candle 1 up to candle 12 (user decision 2026-12-20).
  2. Target: the shared nearer-of-CPR-and-2R policy, not CPR only (user decision 2026-12-20).
  3. New low before the trigger: cancel on a candle close below candle 1's low; wicks do not cancel (user decision 2026-12-20).
- **Fixtures:** gap down, bullish candle 1 closes above PDL (signal at candle 1); bullish candle 1 below PDL, candle 4 closes above it (signal at candle 4); doji then bullish then close above PDL (signal); bearish candle 1 (no setup); candle 2 wicks below candle 1's low, candle 3 closes above PDL (signal: wick does not cancel); candle 2 closes below candle 1's low, candle 5 closes above PDL (no signal, `SETUP_INVALIDATED_NEW_LOW`); first close above PDL on candle 13 (no signal, expired); gap of 0.10% (no setup); PDL stop 0.8% away and entry-candle stop 0.4% away (signal, stop below entry candle).

### S06 — Virgin CPR Reversal

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 18–19, 60–63 (fig. 2.7–2.8, 5.20–5.23). **Direction:** both. **Required levels:** virgin CPRs (§2.4), today's CPR, pivots.
- **Eligible zones** — `USER_APPROVED_PARAMETER` (2026-12-20): **every** virgin CPR up to 6 trading days old is tracked at the same time (fig. 2.8 shows two); each signal records the zone's date and age.
- **Zone eligibility during the session** — clarification of the shared consumption rule (§2.4) for this strategy, `USER_APPROVED_PARAMETER` (2026-12-20) (see note below):
  - A candle closing **through** the zone (beyond its far side) ends the zone's eligibility immediately.
  - A candle closing **inside** the zone (including the confirmation candle) does not stop today's reversal signal; the zone stops being virgin from the next session.
- **Setup** — `SOURCE_EXPLICIT` (p. 60): price reaches an eligible virgin CPR. Do **not** trade the touch alone; wait for a confirmation. "Reaches" = a candle's range overlaps the zone or comes within 0.10% of it (`near.level_tolerance_pct`, `USER_APPROVED_PARAMETER` (2026-12-20)).
- **Direction** — `USER_APPROVED_PARAMETER` (2026-12-20): approach from below = resistance = bearish; approach from above = support = bullish. Fig. 5.21's caption ("taking support" before a short) is read as resistance.
- **Triggers:**
  - **A — confirmation (fig. 5.21, 5.23):** a candle printing the shared confirmation pattern in the trade direction (§2.7: pin bar, strong/marubozu candle, or doji followed by a confirming candle) whose range overlaps the zone or comes **within 0.10%** of it.
  - **B — failed break (fig. 5.22):** price trades at or in the zone without closing beyond its far side, then a candle **closes back beyond the near side** (below the zone bottom for shorts, above the zone top for longs). Used mainly when the session opens at the zone.
- **Entry:** close of the trigger candle.
- **Stop** — candidates from fig. 5.21–5.23, in this order; the first one within 0.60% is used, plus the 0.03% buffer:
  1. Beyond the trigger candle's extreme, extended to R1 (shorts) / S1 (longs) when that pivot lies within 0.10% beyond it (fig. 5.22).
  2. Beyond the virgin CPR's central pivot (fig. 5.23).
  - If neither is within 0.60%, reject with `STOP_TOO_WIDE`.
- **Target:** the nearer of today's CPR and 2R, with at least 1.5R of room (shared).
- **Session filter** — `USER_APPROVED_PARAMETER` (2026-12-20): allowed only in `session.opening` and `session.midday` (09:15–13:30 IST); later signals are blocked with `SESSION_NOT_ALLOWED` (the book says virgin CPRs are weak from mid-afternoon, p. 18–19, 60).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `vcpr.allowed_sessions` = [opening, midday], `vcpr.track_all_eligible_zones` = true, `vcpr.confirmation_tolerance_pct` = 0.10 (shared `near.level_tolerance_pct`), plus shared virgin-CPR (2 wick entries, 6 days), confirmation-pattern, stop, target and cross-index values.
- **Resolved questions:**
  1. Fig. 5.21's "taking support" is read as resistance (user decision 2026-12-20).
  2. All eligible virgin CPRs (up to 6 days old) are tracked at once (user decision 2026-12-20).
  3. A confirmation candle within 0.10% of the zone counts (user decision 2026-12-20).
- **Fixtures:** 3-day-old virgin CPR above, price rallies into it, bearish pin bar (signal short); same at 14:00 (blocked, `SESSION_NOT_ALLOWED`); 10-day-old virgin CPR (ineligible); CPR with 3 wick entries (not virgin); bearish pin bar whose high stops 0.08% below the zone (signal); same stopping 0.15% below (no signal); session opens inside the zone, candle 6 closes below the zone bottom (signal short, trigger B); candle closes through the far side of the zone, then a bearish pin bar (no signal, zone consumed); two virgin CPRs, price reacts at the older one (signal records that zone's date); bullish pin bar at a virgin CPR below, stop beyond its central pivot (signal long).

### S07 — RCR (Red Candle Retracement)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 64–67 (fig. 5.24–5.27). **Direction:** bearish. **Required levels:** candle 1 (or the previous day's candle 1, §2.11), today's CPR, intraday swing lows.
- **Reference candle** — `SOURCE_EXPLICIT` (p. 64–65): today's candle 1 when it is red and classifies as big or average (§2.7). The previous day's first red candle also qualifies, under the shared extension rules (§2.11). Each signal records which reference candle it used.
- **Setup** — `SOURCE_EXPLICIT` (p. 64–65): after the reference candle closes, price later climbs back to, or near, its high, and a bearish pattern forms there.
  - **Pullback before the retest** — `USER_APPROVED_PARAMETER` (2026-12-20): no minimum. Any later approach to the reference high counts once the reference candle has closed; the confirmation pattern and the room check do the filtering.
  - **Invalidation** — `USER_APPROVED_PARAMETER` (2026-12-20): a candle close **above** the reference high before the bearish pattern forms cancels the setup for that reference candle. The case passes to S14 RCBO (§3 conflict rule).
- **Trigger:** a bearish confirmation pattern (§2.7) whose high touches the reference high or comes within 0.10% of it (`near.level_tolerance_pct`).
- **Entry:** close of the confirmation candle.
- **Quality filter** — `SOURCE_EXPLICIT` (p. 64–65), `USER_APPROVED_PARAMETER` (2026-12-20): CPR confluence is **not required**. When the reference high lies inside a wide CPR (§2.3), the signal carries the confidence flag `CPR_CONFLUENCE`.
- **Stop** — candidates in this order; the first one within 0.60% is used, plus the 0.03% buffer:
  1. Above the CPR's top, when the CPR sits at the reference high (within 0.10%) (fig. 5.25–5.27).
  2. Above the reference high, or above the confirmation candle's high if that is higher.
  - If neither is within 0.60%, reject with `STOP_TOO_WIDE`.
- **Target:** the nearer of the previous intraday swing low (§2.5) and 2R, with at least 1.5R of room (shared). The book prefers taking 2R before the swing low because this is not a breakout trade (p. 66).
- **Session filter** — `USER_APPROVED_PARAMETER` (2026-12-20): allowed only in `session.opening` and `session.midday` (09:15–13:30 IST); later signals are blocked with `SESSION_NOT_ALLOWED` (p. 64: not late afternoon).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `rcr.require_cpr_confluence` = false, `rcr.allowed_sessions` = [opening, midday], `rcr.min_pullback_pct` = 0 (none), `rcr.use_previous_day_first_candle` = true, plus shared candle-size, confirmation, stop, target and cross-index values.
- **Resolved questions:**
  1. A close above the reference high before the bearish pattern cancels the setup and passes it to S14 RCBO (user decision 2026-12-20).
  2. No minimum pullback before the retest (user decision 2026-12-20).
- **Fixtures:** big red candle 1, retest of its high at 11:00 with a bearish pin bar (signal short); same retest at 14:30 (blocked, `SESSION_NOT_ALLOWED`); close above candle 1's high first (setup cancelled, hands over to S14); small red candle 1 (no setup); green candle 1 (no setup); bearish pin bar whose high stops 0.08% below candle 1's high (signal); same stopping 0.15% below (no signal); retest on candle 3 with no pullback in between (signal, no minimum pullback); candle 1's high inside a wide CPR (signal with `CPR_CONFLUENCE`, stop above the CPR top); previous day's big red candle 1 retested today (signal records the previous-day reference); swing low only 1.2R away (rejected, insufficient room).

### S08 — GCR (Green Candle Retracement)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 68–71 (fig. 5.28–5.31). **Direction:** bullish. **Required levels:** candle 1 (or the previous day's candle 1, §2.11), PDH, central pivot, CPR, intraday swing highs.
- **Reference candle** — `SOURCE_EXPLICIT` (p. 68): today's candle 1 when it is green and classifies as big or average, or is a bullish pin bar (§2.7). The previous day's first green candle also qualifies, under the shared extension rules (§2.11). Each signal records which reference candle it used.
- **Setup** — `SOURCE_EXPLICIT` (p. 68–69): after the reference candle closes, price later falls back to, near, or slightly below its low, and a bullish pattern forms there.
  - **Overshoot** — `USER_APPROVED_PARAMETER` (2026-12-20): price may trade up to 0.10% below the reference low (`gcr.max_break_below_low_pct`) and the setup still counts.
  - **Pullback before the retest** — `USER_APPROVED_PARAMETER` (2026-12-20) (as S07): no minimum.
  - **"No follow-through after candle 1"** (p. 68) — `PLATFORM_RULE`, recorded as a flag, not a filter: the signal carries `NO_FOLLOW_THROUGH` when no candle closed above the reference high before the retest.
  - **Invalidation** — `USER_APPROVED_PARAMETER` (2026-12-20): a candle **close** more than 0.10% below the reference low, before the bullish pattern forms, cancels the setup for that reference candle. The case passes to S15 GCBO (§3 conflict rule).
- **Trigger** — `USER_APPROVED_PARAMETER` (2026-12-20): a bullish pin bar or a strong/marubozu bullish candle (§2.7) whose low touches the reference low, comes within 0.10% above it, or overshoots it by no more than 0.10%. The doji-then-confirm pattern also counts, as in the shared confirmation rule.
  - **Base pattern (fig. 5.31): disabled in V1** — `USER_APPROVED_PARAMETER` (2026-12-20). The book gives no numeric definition; status `NOT_FORMALIZED`.
- **Entry:** close of the confirmation candle.
- **CPR confluence:** not required (p. 69, `SOURCE_EXPLICIT`). When the reference low lies inside the CPR, the signal carries the flag `CPR_CONFLUENCE`.
- **Stop** — `SOURCE_EXAMPLE` (fig. 5.29–5.31), shared stop policy: the nearest of PDH, the central pivot and the CPR bottom that lies **below** the confirmation candle's low is the first candidate; the stop goes below it. If that is not within 0.60%, or there is none, the stop goes below the confirmation candle's low (or the reference low, if lower). Buffer 0.03%. If no candidate is within 0.60%, reject with `STOP_TOO_WIDE`.
- **Target:** the nearer of the intraday swing high (§2.5) and 2R, with at least 1.5R of room (shared, p. 70–71).
- **Session filter** — `USER_APPROVED_PARAMETER` (2026-12-20): allowed only in `session.opening` and `session.midday` (09:15–13:30 IST); later signals are blocked with `SESSION_NOT_ALLOWED` (p. 68).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `gcr.max_break_below_low_pct` = 0.10, `gcr.require_cpr_confluence` = false, `gcr.allowed_sessions` = [opening, midday], `gcr.min_pullback_pct` = 0 (none), `gcr.base_pattern_enabled` = false, `gcr.use_previous_day_first_candle` = true, plus shared candle-size, confirmation, stop, target and cross-index values.
- **Resolved questions:**
  1. A close more than 0.10% below the reference low cancels the setup and passes it to S15 GCBO (user decision 2026-12-20).
  2. Base detection is disabled in V1; pin bar and strong-candle confirmations only (user decision 2026-12-20).
- **Fixtures:** big green candle 1, retest of its low at 10:45 with a bullish pin bar (signal long); same at 14:15 (blocked, `SESSION_NOT_ALLOWED`); bullish pin bar candle 1, retest of its low (signal); small green candle 1 (no setup); red candle 1 (no setup); wick 0.07% below candle 1's low then a bullish close (signal); candle closes 0.20% below candle 1's low first (setup cancelled, hands over to S15); close only 0.05% below the low, then a bullish pin bar (signal, within overshoot); central pivot 0.25% below the confirmation low (stop below the central pivot); no level within 0.60% (stop below the confirmation candle); a sideways base at the low with no pin or strong candle (no signal, base disabled); previous day's big green candle 1 retested today (signal records the previous-day reference).

### S09 — Gap Up Rejection

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 72–75 (fig. 5.32–5.34). **Direction:** bearish. **Required levels:** PDH, daily/weekly pivots, manual supply zones, daily swing highs.
- **Setup** — `SOURCE_EXPLICIT` (p. 72), a gap-filling strategy:
  - **Big gap up:** today's open ≥ PDH + 0.50% (`gap.big_size_pct`, shared §2.6).
  - **Candle 1 is bearish** (close < open).
  - **Resistance just above candle 1's high** — `USER_APPROVED_PARAMETER` (2026-12-20): a daily or weekly pivot (R2 in both examples), a manual supply zone or a daily swing high, lying **within 0.15% above** candle 1's high (`gap_up_rejection.resistance_max_distance_pct` = 0.15).
  - **Gap still open** — `PLATFORM_RULE`: candle 1 must close above PDH; if it has already reached PDH, the target is gone and no setup exists (`GAP_ALREADY_FILLED`).
- **Entry:** short at candle 1's close (p. 72–74). The signal can only fire on candle 1 (09:20 + grace); there is no later trigger.
- **Stop** — `SOURCE_EXAMPLE` (p. 72–74): above the higher of candle 1's high and the resistance, plus the 0.03% buffer. If that is wider than 0.60%, reject with `STOP_TOO_WIDE` (shared). Wide gap candles will often be rejected here.
- **Target:** the nearer of the gap fill at PDH and 2R, with at least 1.5R of room (shared).
- **"Works well at late afternoon" (p. 75)** — `USER_APPROVED_PARAMETER` (2026-12-20): read as when the gap usually fills, so the exit often comes late; entry stays at candle 1. No session filter beyond the candle 1 timing.
- **One trade per gap** — `USER_APPROVED_PARAMETER` (2026-12-20): once S09 emits a signal that passes its own checks (stop and room), any S04 Evening Star setup on the same underlying that day is suppressed with `DUPLICATE_SETUP`, so one gap cannot use both daily trades. If S09 is rejected by its own checks, Evening Star stays eligible.
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `gap.big_size_pct` = 0.50 (shared), `gap_up_rejection.resistance_max_distance_pct` = 0.15, `gap_up_rejection.suppress_evening_star_same_day` = true, plus shared stop, target and cross-index values.
- **Resolved questions:**
  1. "Late afternoon" refers to the exit (gap fill); entry stays at candle 1 (user decision 2026-12-20).
  2. A big gap is ≥ 0.50%, the shared value (approved with the shared parameters 2026-12-20).
  3. Versus Evening Star: one trade per gap; S09 suppresses Evening Star that day (user decision 2026-12-20).
- **Fixtures:** 0.8% gap up, bearish candle 1, R2 0.10% above its high (signal short, target PDH or 2R); 0.2% gap up (no setup: not big); bullish candle 1 (no setup); R2 0.30% above candle 1's high (no setup: resistance too far); bearish candle 1 that closes below PDH (no setup, `GAP_ALREADY_FILLED`); stop distance 0.75% (rejected, `STOP_TOO_WIDE`); S09 signal, then an Evening Star trigger on candle 8 (Evening Star suppressed, `DUPLICATE_SETUP`); S09 rejected for `STOP_TOO_WIDE`, then an Evening Star trigger (Evening Star allowed); PDH only 1.2R away (rejected, insufficient room).

### S10 — Gap Down Rejection

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 75–78 (fig. 5.35–5.38). **Direction:** bullish. **Required levels:** gap borders (§2.6), PDL of the day before the gap, previous-day CPR, virgin CPRs (§2.4), today's CPR.
- **The trade** — `USER_APPROVED_PARAMETER` (2026-12-20): despite the name, this is a bullish **breakout after the gap fills**, as in the book's examples.
- **Setup** — `SOURCE_EXPLICIT` (p. 75–78):
  1. **Gap down:** a session opens at least 0.15% below its PDL (`gap.min_size_pct`, shared §2.6). The gap's upper border is that PDL.
  2. **Eligibility window:** the gap qualifies for up to 3 trading days, counting the gap day (`gap.max_days_open`, shared).
  3. **Gap fill:** price trades back up to the upper border, on the gap day or a later eligible day (fig. 5.36: next day).
- **Trigger** — `USER_APPROVED_PARAMETER` (2026-12-20): the **first** candle after the fill that **closes above the upper border** and is a strong or marubozu green candle (body ≥ 60% of range, §2.7) (`gdr.require_big_breakout` = true). A weaker candle closing above the border uses up the breakout and gives no signal (`BREAKOUT_CANDLE_TOO_WEAK`). One breakout per gap.
  - **Base:** not required. When a base forms at the border before the breakout (fig. 5.36), the signal is flagged `BASE_PRESENT`. Base detection uses ≥ 3 consecutive candles whose closes stay within 0.10% of the border (the CPRBO consolidation measure, flag only).
- **Entry:** close of the breakout candle.
- **Stop** — `SOURCE_EXAMPLE` (fig. 5.36–5.38): below the breakout candle's low, plus the 0.03% buffer. If wider than 0.60%, reject with `STOP_TOO_WIDE` (shared). Large marubozu candles will often be rejected here.
- **Target:** the nearest of the previous day's CPR, an eligible virgin CPR and today's CPR lying above entry, or 2R, whichever is nearer, with at least 1.5R of room (shared).
- **Session filter** — `USER_APPROVED_PARAMETER` (2026-12-20): allowed until 15:00 IST; later signals are blocked with `SESSION_NOT_ALLOWED`. Afternoons are not blocked, because the book says post-fill moves are larger late in the day (p. 77).
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `gap.min_size_pct` = 0.15 (shared), `gap.max_days_open` = 3 (shared), `gdr.require_big_breakout` = true, `gdr.breakout_min_body_pct` = 60, `gdr.require_base` = false, `gdr.signal_cutoff` = 15:00, plus shared stop, target and cross-index values.
- **Resolved questions:**
  1. The intended trade is the bullish breakout after the fill (user decision 2026-12-20).
  2. A base is not required; it is a flag only (user decision 2026-12-20).
  3. The gap qualifies for up to 3 trading days (shared parameter, approved 2026-12-20).
- **Fixtures:** gap down 0.4%, fill on day 2, big green marubozu closes above the border (signal long); fill, then a small green candle closes above the border (no signal, `BREAKOUT_CANDLE_TOO_WEAK`, and no later signal for that gap); gap opened 4 trading days ago (ineligible); 0.10% gap down (no setup: below the minimum); same-day fill and strong breakout at 11:30 (signal); strong breakout at 15:05 (blocked, `SESSION_NOT_ALLOWED`); three-candle base at the border before the breakout (signal flagged `BASE_PRESENT`); breakout candle 0.70% tall (rejected, `STOP_TOO_WIDE`); previous day's CPR only 1.2R above entry (rejected, insufficient room).

### S11 — M Pattern Reversal

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 83–86 (fig. 5.43–5.46). **Direction:** bearish. **Required levels:** current-day high (HOD) and low (LOD), intraday swing lows.
- **Setup** — `SOURCE_EXPLICIT` (p. 83–85): the market opens and moves up like a trend day (leg 1 makes the HOD), reverses almost to the LOD (leg 2), then rallies back to retest the HOD (leg 3). Short at the HOD retest.
- **Formalization** — `USER_APPROVED_PARAMETER` (2026-12-20):
  - **Leg 1:** HOD − session open ≥ 0.40% of the open (`m.min_leg1_pct`).
  - **Leg 2:** price falls back at least 75% of leg 1 (HOD − low after the HOD ≥ 0.75 × (HOD − open), `m.min_retrace_ratio`).
  - **Leg 3:** price returns within 0.10% of the HOD (`near.level_tolerance_pct`); a wick up to 0.10% above it is allowed (`m.max_overshoot_pct`).
  - **Minimum spacing:** at least 6 candles (about 30 minutes) between the candle that made the HOD and the trigger candle (`m.min_candles_between_tests`).
  - **Reset:** a candle **close** more than 0.10% above the HOD invalidates the pattern; that candle's high becomes the new HOD and leg counting starts again from it.
- **Trigger:** a bearish confirmation pattern (§2.7) whose high is in the HOD zone (within 0.10% below, or up to 0.10% above).
- **Entry** — `USER_APPROVED_PARAMETER` (2026-12-20): close of the trigger candle only. The book sells on the touch; touch (limit-style) entries are not used, even in paper mode.
- **Stop** — `SOURCE_EXPLICIT` (p. 84–85): above the higher of the HOD and the trigger candle's high, plus the 0.03% buffer. If wider than 0.60%, reject with `STOP_TOO_WIDE` (shared).
- **Target:** the nearer of the previous intraday swing low (§2.5) and 2R, with at least 1.5R of room (shared).
- **Session filter** — `USER_APPROVED_PARAMETER` (2026-12-20): allowed until 15:00 IST; later signals are blocked with `SESSION_NOT_ALLOWED`. The book states no session limit.
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `m.min_leg1_pct` = 0.40, `m.min_retrace_ratio` = 0.75, `m.max_overshoot_pct` = 0.10, `m.min_candles_between_tests` = 6, `m.entry_mode` = CANDLE_CLOSE, `m.signal_cutoff` = 15:00, plus shared confirmation, stop, target and cross-index values.
- **Resolved questions:**
  1. Candle-close entries only; no touch entries (user decision 2026-12-20).
  2. At least 6 candles between the HOD and the retest trigger (user decision 2026-12-20).
- **Fixtures:** up 0.6% from the open, back 80% of the move, retest at 12:30 with a bearish pin bar at the HOD (signal short); retracement only 40% (no pattern); leg 1 only 0.3% (no pattern); close 0.20% above the HOD (invalidated, new HOD); wick 0.07% above the HOD then a bearish close (signal, within overshoot); retest only 4 candles after the HOD (no signal, too soon); retest trigger at 15:10 (blocked, `SESSION_NOT_ALLOWED`); stop 0.70% away (rejected, `STOP_TOO_WIDE`); swing low 1.2R away (rejected, insufficient room).

### S12 — W Pattern Reversal

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 87–90 (fig. 5.47–5.50). **Direction:** bullish. **Required levels:** LOD, HOD, S1, intraday swing highs.
- **Setup** — `SOURCE_EXPLICIT`: mirror of S11. The market opens and falls (leg 1 makes the LOD), rallies to near the HOD (leg 2), then falls back to retest the LOD (leg 3). Go long at the LOD retest.
- **Formalization** — `USER_APPROVED_PARAMETER` (2026-12-20): S11 mirrored.
  - **Leg 1:** session open − LOD ≥ 0.40% of the open (`w.min_leg1_pct`).
  - **Leg 2:** price rallies at least 75% of leg 1 (`w.min_retrace_ratio`), with **no upper bound** — leg 2 may exceed the HOD (fig. 5.50).
  - **Leg 3:** price returns within 0.10% of the LOD; a wick up to 0.10% below it is allowed (`w.max_overshoot_pct`).
  - **Minimum spacing:** at least 6 candles between the candle that made the LOD and the trigger candle (`w.min_candles_between_tests`).
  - **Reset:** a candle close more than 0.10% below the LOD invalidates the pattern; that candle's low becomes the new LOD.
- **Trigger and entry:** a bullish confirmation pattern (§2.7) in the LOD zone; entry on its close only (no touch entries).
- **Stop** — `SOURCE_EXAMPLE` (fig. 5.48–5.50), candidates in this order; the first one within 0.60% is used, plus the 0.03% buffer:
  1. Below the lower of the LOD and the trigger candle's low (fig. 5.48, 5.50), extended to S1 when S1 lies within 0.10% below that point (fig. 5.49).
  - If not within 0.60%, reject with `STOP_TOO_WIDE`.
- **Target:** the nearer of the previous intraday swing high (§2.5) and 2R, with at least 1.5R of room (shared, p. 88–90).
- **Session filter:** allowed until 15:00 IST, as S11.
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Parameters (approved 2026-12-20):** `w.min_leg1_pct` = 0.40, `w.min_retrace_ratio` = 0.75 (no upper bound), `w.max_overshoot_pct` = 0.10, `w.min_candles_between_tests` = 6, `w.entry_mode` = CANDLE_CLOSE, `w.signal_cutoff` = 15:00, plus shared values.
- **Resolved questions:** as S11 — candle-close entries only; at least 6 candles between the LOD and the retest (user decision 2026-12-20).
- **Fixtures:** mirror of S11, plus: leg 2 exceeds the HOD, then the LOD retest with a bullish pin bar (still valid, signal long); S1 0.05% below the LOD (stop below S1); S1 0.30% below the LOD (stop below the LOD).

### S13 — CPRBO (CPR Breakout)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 79–82 (fig. 5.39–5.42). **Direction:** both (breakout side). **Required levels:** today's CPR and width class, pivots, virgin CPRs.
- **Book statements** — `SOURCE_EXPLICIT` (p. 79–81): watch price action when price comes into the CPR; a small consolidation inside the CPR before the breakout is preferred but not mandatory when the other side of the CPR gives a good stop (fig. 5.41); average to slightly wide CPRs give the strongest breakouts, narrow and very wide ones are weaker; a simultaneous NIFTY and BANKNIFTY CPRBO is very high probability; late-afternoon breakouts are often very powerful; breakouts can run through pivots, and only a wide CPR in the path is a reason to skip.
- **CPR width filter** — `USER_APPROVED_PARAMETER` (2026-12-20): allowed only when today's CPR is **average or wide** (`cprbo.allowed_width_classes` = [average, wide]). Narrow (below the 30th percentile) and very wide (above the 90th percentile) CPRs are blocked with `CPR_WIDTH_NOT_ALLOWED`.
- **First approach only** — reading of "no candles on its left" (p. 80), `USER_APPROVED_PARAMETER` (2026-12-20):
  - An *approach* starts with the first candle of the session whose range overlaps the CPR, and ends at the first candle that **closes outside** the CPR.
  - Only the session's **first approach** is eligible. If it ends in a bounce (close back outside on the side price came from), there is no CPRBO that day. Reason code `NOT_FIRST_APPROACH` for any later approach.
  - If the session opens inside the CPR, the first approach starts at candle 1 and a close outside either side is a breakout.
- **Breakout trigger:** the candle that ends the first approach by closing **beyond the opposite side** from where price came in (or either side if the session opened inside), by at least 0.02% (`cprbo.breakout_min_close_beyond_pct` = 0.02): above `cpr_top` → long, below `cpr_bottom` → short.
- **Consolidation:** not required (`cprbo.min_consolidation_candles` = 0). If 3 or more candles closed inside the CPR before the breakout, the signal carries the quality flag `CONSOLIDATION`.
- **Entry:** close of the breakout candle. **Latest signal:** `session.last_entry_time` (15:00), including breakouts after long consolidations such as fig. 5.42 (`USER_APPROVED_PARAMETER` (2026-12-20)).
- **Stop** — candidates from fig. 5.40–5.42, in this order; the first one within 0.60% is used, plus the 0.03% buffer:
  1. Beyond the other side of the CPR (fig. 5.41).
  2. Beyond the central pivot (fig. 5.40).
  3. Beyond the breakout (entry) candle (fig. 5.42).
  - If none is within 0.60%, reject with `STOP_TOO_WIDE`.
- **Target:** the next pivot beyond the entry (daily, weekly or a confluence, p. 80–82) if it is at least 1.5R away, otherwise 2R. Pivots do not count as obstacles for the room check, because breakouts can run through them (p. 81); only a wide or very wide CPR-type level in the path (a virgin CPR) blocks the trade with `INSUFFICIENT_ROOM`.
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`. A CPRBO in the same direction on the other index within the same or previous candle adds the quality flag `DUAL_INDEX_CPRBO`.
- **Session notes:** late-afternoon breakouts are recorded with the flag `LATE_SESSION` for analysis; no extra restriction.
- **Parameters (approved 2026-12-20):** `cprbo.allowed_width_classes` = [average, wide], `cprbo.first_approach_only` = true, `cprbo.min_consolidation_candles` = 0, `cprbo.consolidation_flag_candles` = 3, `cprbo.breakout_min_close_beyond_pct` = 0.02, plus shared CPR width, stop, target and cross-index values.
- **Resolved questions:**
  1. "No candles on its left": only the session's first approach to the CPR is eligible (user decision 2026-12-20).
  2. Narrow-CPR breakouts: blocked, as are very wide CPRs (user decision 2026-12-20).
  3. Late breakouts: still bound by the 15:00 last entry time (user decision 2026-12-20).
- **Fixtures:** average CPR, price falls into it, 4 candles inside, bearish close below `cpr_bottom` + 0.02% (signal, `CONSOLIDATION` flag); same with no consolidation (signal, no flag); narrow CPR breakout (blocked, `CPR_WIDTH_NOT_ALLOWED`); very wide CPR breakout (blocked); first approach bounces back up, second approach breaks down (no signal, `NOT_FIRST_APPROACH`); session opens inside the CPR, candle 6 closes above it (signal long); close beyond by only 0.01% (no signal; approach continues); breakout at 15:05 (no signal, after last entry); breakout into the other index's CPR resistance (blocked); both indices break down on the same candle (signal, `DUAL_INDEX_CPRBO`); CPR 0.7% wide with central pivot 0.4% from entry (signal, stop beyond central pivot); daily S1 just below a bearish breakout (signal: pivots don't block).

### S14 — RCBO (Red Candle Breakout)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 91–94, 99 (fig. 5.51–5.54, 5.59). **Direction:** bullish. **Required levels:** candle 1 (or previous day's candle 1), today's CPR, PDH.
- **Setup** — `SOURCE_EXPLICIT` (p. 91–92):
  - The reference candle is a red candle that is big or average size (shared `candle.big_first_candle` ≥ 1.5× / `candle.average_first_candle` ≥ 1.0× the 20-session median first-candle range).
  - Reference candle = today's candle 1, or the **previous day's candle 1** if its high has not been broken since (p. 92, fig. 5.54; `use_previous_day_first_candle` = true). If both qualify, today's candle 1 is used.
  - Trigger: the first later candle that **closes above the reference candle's high**. No minimum size or body is required for the breakout candle (`rcbo.require_strong_breakout` = false, `USER_APPROVED_PARAMETER` (2026-12-20)).
- **CPR block** — `SOURCE_EXPLICIT` (p. 92), threshold `USER_APPROVED_PARAMETER` (2026-12-20): skip if the breakout happens at the CPR, meaning the breakout candle's close is **inside the CPR**, or **within 0.10% below `cpr_bottom`** (`rcbo.cpr_block_distance_pct` = 0.10). Reason code `BREAKOUT_AT_CPR`.
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`; the book's example is the other index facing resistance at a wide CPR (fig. 5.59, p. 99).
- **Entry:** close of the breakout candle. **Earliest signal:** candle 2 close. **Latest signal:** `session.last_entry_time` (15:00, shared).
- **Stop** — candidates from fig. 5.52–5.54, in this order:
  1. Below the breakout (entry) candle's low, plus the 0.03% buffer.
  2. If stop 1 is wider than 0.60% (the "entry candle too large" case), use below PDH plus the buffer, provided PDH lies below the entry and within 0.60%.
  3. Otherwise reject with `STOP_TOO_WIDE`.
- **Target:** the nearer of the next pivot / resistance and 2R, with at least 1.5R of room (shared). No trailing (shared), although the book allows it (p. 93–94).
- **Session notes:** most common mid-to-late afternoon; can occur in the first hour (p. 91, fig. 5.53). No session restriction beyond the shared last entry time.
- **Relation to RCR (S07):** a bearish rejection at the reference high is RCR; a close above it is RCBO. A close above the high also invalidates any pending RCR setup on the same reference candle.
- **Parameters (approved 2026-12-20):** `rcbo.cpr_block_distance_pct` = 0.10, `rcbo.require_strong_breakout` = false, `use_previous_day_first_candle` = true, plus shared candle-size, stop, target and cross-index values.
- **Resolved questions:**
  1. "At the CPR": the breakout close is inside the CPR or within 0.10% below it (user decision 2026-12-20).
  2. Strong breakout candle: not required (user decision 2026-12-20).
- **Fixtures:** big red candle 1, close above its high at 14:00 with no CPR overhead (signal); close above its high inside the CPR (blocked, `BREAKOUT_AT_CPR`); close above its high 0.05% below `cpr_bottom` (blocked); close 0.15% below `cpr_bottom` (signal); previous day's unbroken red candle 1 high broken today (signal); previous day's candle 1 high already broken yesterday (no setup); other index at wide CPR resistance (blocked); small doji-like breakout candle closing above the high (signal: strength not required); entry candle 0.8% tall with PDH 0.4% below entry (signal, stop below PDH); red candle 1 below the average-size threshold (no setup).

### S15 — GCBO (Green Candle Breakout)

- **Status:** `READY` — rules and parameters approved 2026-12-20 (rule version 0.2.0). Not yet implemented; `enabled: false` until its code and fixtures pass.
- **Source:** pp. 95–98 (fig. 5.55–5.58). **Direction:** bearish. **Required levels:** candle 1 (or previous day's), pivots, CPR.
- **Setup** — `SOURCE_EXPLICIT` (p. 95–96), mirror of RCBO:
  - The reference candle is a green candle that is big or average size (shared candle-size thresholds), **or a bullish pin bar** of any size (p. 95).
  - Reference candle = today's candle 1, or the **previous day's candle 1** if its low has not been broken since (p. 95; `use_previous_day_first_candle` = true). If both qualify, today's candle 1 is used.
  - Trigger: the first later candle that **closes below the reference candle's low**; short once it has closed (fig. 5.57–5.58). No minimum size is required for the breakdown candle (`gcbo.require_strong_breakout` = false, `USER_APPROVED_PARAMETER` (2026-12-20)).
- **CPR block** — `USER_APPROVED_PARAMETER` (2026-12-20), applied by symmetry with RCBO (`gcbo.cpr_block_enabled` = true): skip if the breakdown candle's close is **inside the CPR** or **within 0.10% above `cpr_top`** (`gcbo.cpr_block_distance_pct` = 0.10). Reason code `BREAKOUT_AT_CPR`. This does not block fig. 5.57, where candle 1 was rejected *from* the CPR and the breakdown happened below it.
- **Cross-index:** `BLOCK_ON_OPPOSING_MAJOR_LEVEL`.
- **Entry:** close of the breakdown candle. **Earliest signal:** candle 2 close. **Latest signal:** `session.last_entry_time` (15:00, shared).
- **Stop** — candidates from fig. 5.56–5.58, shared `STRUCTURAL_FIRST` policy:
  1. Above the nearest resistance over the entry (R1, weekly pivot, S1 — whichever is nearest above), plus the 0.03% buffer, if it is within 0.60%.
  2. Otherwise above the breakdown (entry) candle's high, plus the buffer, if within 0.60%.
  3. Otherwise reject with `STOP_TOO_WIDE`.
- **Target:** the nearer of the next support (CPR, S2 or another major level below) and 2R, with at least 1.5R of room (shared). No trailing (shared).
- **Session notes:** most common in the late afternoon; can occur at the opening (p. 96, fig. 5.58 triggered on candle 4). No session restriction beyond the shared last entry time.
- **Relation to GCR (S08):** a bullish rejection at the reference low is GCR; a close below it (beyond GCR's allowed overshoot) is GCBO and invalidates any pending GCR setup on the same reference candle.
- **Parameters (approved 2026-12-20):** `gcbo.cpr_block_enabled` = true, `gcbo.cpr_block_distance_pct` = 0.10, `gcbo.require_strong_breakout` = false, `use_previous_day_first_candle` = true, plus shared candle-size, stop, target and cross-index values.
- **Resolved questions:**
  1. CPR filter by symmetry with RCBO: yes (user decision 2026-12-20).
- **Fixtures:** big green candle 1, close below its low at 14:30 with no CPR below (signal); bullish pin bar candle 1 below average size, later close below its low (signal: pin bar qualifies); close below its low inside the CPR (blocked, `BREAKOUT_AT_CPR`); close 0.05% above `cpr_top` (blocked); close 0.15% above `cpr_top` (signal); candle 1 rejected from the CPR, later close below its low under the CPR (signal, fig. 5.57 case); previous day's unbroken green candle 1 low broken today (signal); previous day's candle 1 low already broken (no setup); nearest resistance 0.8% above entry, entry candle high 0.3% above (signal, stop above entry candle); other index at an opposing major support (blocked).

---

## 5. Configuration format

Each strategy has a versioned YAML file in `backend/app/strategies/rulebook/`. Example — S01 OD as approved on 2026-12-20:

```yaml
strategy_id: S01
name: OD - Open Drive
version: 0.2.0
enabled: false               # switched on only after implementation + fixtures pass
status: READY                # NOT_READY | RESEARCH_ONLY | READY
source:
  book: "Day Trading with Pivot Points & Price Action"
  pages: "39-43"
direction: BOTH
required_levels: [PDH, PDL, DAILY_PIVOTS, WEEKLY_PIVOTS, MONTHLY_PIVOTS, CPR]
setup:
  candle_index: 1
  long:  { candle: BULLISH, close_above: PDH }
  short: { candle: BEARISH, close_below: PDL }
  require_preferred_shape: false        # approved; preferred shape = quality flag
  handover_to_odr: true                 # approved: bullish gap-up + failed room -> S02 watch
room:
  min_reward_multiple: 2.0              # approved shared value
entry:
  trigger: CANDLE_CLOSE
  earliest_candle: 1
  latest_candle: 1
stop:
  candidates: [BEYOND_PDH_PDL_CONFLUENCE, BEYOND_CANDLE1_EXTREME]   # fallback when the first is > max_distance
  policy: STRUCTURAL_FIRST              # approved shared value
  buffer_pct: 0.03
  max_distance_pct: 0.60
target:
  candidates: [NEXT_PIVOT_OR_LEVEL, R_MULTIPLE_2]
  policy: NEAREST_OF   # v0.17.0 example; shared.yaml now sets FIXED_R, fixed_exit false, trailing (§2.9.1)
  min_rr: 1.5
cross_index: BLOCK_ON_OPPOSING_MAJOR_LEVEL
allowed_sessions: [opening]
provenance:
  setup: SOURCE_EXPLICIT
  room.min_reward_multiple: USER_APPROVED_PARAMETER
  stop.policy: USER_APPROVED_PARAMETER
  setup.require_preferred_shape: USER_APPROVED_PARAMETER
  setup.handover_to_odr: USER_APPROVED_PARAMETER
approval:
  approved_by: owner
  approved_at: 2026-12-20
```

YAML is loaded with a safe loader into a Pydantic model; unknown keys are rejected (spec §17).

---

## 6. Test fixture requirements

For every strategy (spec §4.4, §18.1):

1. **Positive fixtures** — at least two, one per stop candidate where the book shows one.
2. **Negative fixtures** — each setup condition failing on its own.
3. **Boundary fixtures** — values exactly at each threshold (close equal to PDH, wick count = limit, last allowed trigger candle).
4. **Conflict fixtures** — the related-setup pairs in §3.
5. **Cross-index fixtures** — other index confirming, neutral, and at an opposing major level.
6. **No-look-ahead fixtures** — the signal must not appear before the trigger candle is final, and context levels must use only prior data.

Fixtures are synthetic OHLC sequences built from the book's described shapes, plus real NIFTY/BANKNIFTY sessions chosen by the user to match each figure (the book's figure dates are mostly given without a year, so the user must identify them).

---

## 7. Approval checklist

A strategy moves from `NOT_READY` to `READY` when every item below is approved for it. Shared items need approving once.

**Shared (once)** — all approved 2026-12-20

- [x] Session buckets (§2.1)
- [x] CPR width classification (§2.3)
- [x] Virgin CPR wick tolerance, age and consumption rule (§2.4)
- [x] Swing detection and turning points (§2.5)
- [x] Gap thresholds (§2.6)
- [x] Candle classification and confirmation patterns (§2.7)
- [x] Proximity and room thresholds (§2.8)
- [x] Stop policy, buffer, maximum stop distance; target policy (§2.9)
- [x] Cross-index direction state and blocking rule (§2.10)
- [x] Previous-day first candle extension default (§2.11)
- [x] Conflict rule for overlapping setups (§3)

**Per strategy**

| ID | Open questions | Parameters to approve | Approved |
|---|---|---|---|
| S01 OD | 0 (resolved) | no shape rule, hand-over to ODR, candle-1 stop fallback | [x] 2026-12-20 |
| S02 ODR | 0 (resolved) | resistance within 0.15%, trigger by candle 18, cancel on close above resistance, no mirror, retest off | [x] 2026-12-20 |
| S03 PPT | 0 (resolved) | engulf mode B, close-beyond 0.02%, 2R on PDH overlap | [x] 2026-12-20 |
| S04 Evening Star | 0 (resolved) | max trigger candle = 12, close-above invalidation, retest off | [x] 2026-12-20 |
| S05 Morning Star | 0 (resolved) | trigger by candle 12, nearer of CPR/2R, close-below invalidation | [x] 2026-12-20 |
| S06 Virgin CPR | 0 (resolved) | opening + midday only, all zones ≤ 6 days, confirmation within 0.10% | [x] 2026-12-20 |
| S07 RCR | 0 (resolved) | CPR confluence as a flag only, opening + midday only, no minimum pullback | [x] 2026-12-20 |
| S08 GCR | 0 (resolved) | 0.10% overshoot then hand over to S15, base disabled in V1 | [x] 2026-12-20 |
| S09 Gap Up Rejection | 0 (resolved) | big gap 0.50%, resistance within 0.15%, suppresses Evening Star | [x] 2026-12-20 |
| S10 Gap Down Rejection | 0 (resolved) | gap ≤ 3 days, strong breakout candle required, base as a flag, until 15:00 | [x] 2026-12-20 |
| S11 M | 0 (resolved) | leg 1 ≥ 0.40%, retrace ≥ 75%, 0.10% overshoot, ≥ 6 candles, close entries only | [x] 2026-12-20 |
| S12 W | 0 (resolved) | S11 mirrored, leg 2 unbounded, S1 stop extension | [x] 2026-12-20 |
| S13 CPRBO | 0 (resolved) | average/wide CPR only, first approach only, consolidation optional, 15:00 cutoff | [x] 2026-12-20 |
| S14 RCBO | 0 (resolved) | CPR block 0.10%, no strong-candle rule | [x] 2026-12-20 |
| S15 GCBO | 0 (resolved) | CPR block by symmetry (0.10%), no strong-candle rule | [x] 2026-12-20 |

**Suggested order of approval** (fewest open questions and most explicit rules first): ~~S04 Evening Star~~ (approved), ~~S01 OD~~ (approved), ~~S03 PPT~~ (approved), ~~S14 RCBO~~ (approved), ~~S15 GCBO~~ (approved), ~~S02 ODR~~ (approved), ~~S13 CPRBO~~ (approved), ~~S05 Morning Star~~ (approved), ~~S06 Virgin CPR~~ (approved), ~~S07 RCR~~ (approved), ~~S08 GCR~~ (approved), ~~S09 Gap Up Rejection~~ (approved), ~~S10 Gap Down Rejection~~ (approved), ~~S11 M~~ (approved), ~~S12 W~~ (approved). All strategies approved.

## 8. Implementation notes (Phase 3)

The code is in `backend/app/strategies/`; the approved parameters are in `rulebook/*.yaml`. Where the approved wording allowed more than one reading, the code does the following. Each item can be changed by a rulebook decision, which bumps the affected strategies' rule versions.

**Shared rules**

1. **Target and room (§2.9).** Levels beyond the entry are walked from nearest outwards. A level 2R or further away means the target is 2R. A level 1.5R–2R away becomes the target. A §2.8 major level closer than 1.5R blocks 2R and rejects the trade (`INSUFFICIENT_ROOM`). An intraday swing closer than 1.5R is passed over, because it is a level target but not a major level, and exiting there would give less than 1.5R. S01 OD keeps its stricter room filter: the nearest major level must be at least 2R away.
2. **Session (§2.1).** The trigger candle's *close* time must fall inside one of the strategy's allowed buckets and by 15:00.
3. **"Broken" previous-day reference (§2.11).** The previous day's candle 1 counts as broken once any later candle of that day closed beyond it.
4. **Size of the previous day's candle 1.** It is classed against the same 20-session median of first-candle ranges as today's candle 1.
5. **Conflicts (§3).** S09 suppresses S04 only when S09 is `CONFIRMED`. When confirmed same-direction setups merge, the merged signal uses the widest of their stops.
6. **Missing data.** A gap in today's candles stops evaluation at the gap (`DATA_INCOMPLETE`). Missing or gapped other-index candles reject the trigger (`CROSS_INDEX_DATA_MISSING`).

**Per strategy**

- **S02 ODR:** when several resistances sit within 0.15% above candle 1, the highest one is used for the cancellation rule and the stop.
- **S07 RCR, S08 GCR, S14 RCBO, S15 GCBO:** the reference candle can be confirmed from candle 2 onwards.
- **S10 Gap Down Rejection:** the breakout candle can be the gap-fill candle itself.
- **S15 GCBO:** the trigger needs a close more than 0.10% below the reference low (`break_beyond_pct`), matching the S08 overshoot hand-over.

**First replay (research mode, 2026-07-23 to 2026-12-18, both indices, all strategies).** 364 triggers, of which 30 were `CONFIRMED`. Most rejections came from a major level within 1.5R of the entry (`INSUFFICIENT_ROOM`), then the cross-index filter and the CPR-width rule of S13. That is the approved rules working as written, not a data problem.
