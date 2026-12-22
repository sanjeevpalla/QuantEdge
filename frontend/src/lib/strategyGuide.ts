// Plain-language summaries of the 15 approved strategies (docs/STRATEGY_RULEBOOK.md §4, v0.18.0) and the
// schematic each Strategies card draws. The rulebook and the YAML files are the contract; this is display text.
// Sketch prices are illustrative units (0-100), not market data.

export type Family = "opening" | "candle1" | "levels" | "daypattern";

export const FAMILIES: Record<Family, string> = {
  opening: "Opening & gap",
  candle1: "First-candle retest / breakout",
  levels: "CPR & gap levels",
  daypattern: "Day high / low patterns",
};

/** [open, close, high, low] */
export type K = [number, number, number, number];

export interface SketchLevel { y: number; label: string; kind: "pd" | "pivot" | "ref" | "day"; }
export interface Sketch {
  prev?: K[];              // previous-day candles, drawn faded before the session divider
  today: K[];
  levels?: SketchLevel[];
  band?: { lo: number; hi: number; label: string; virgin?: boolean };
  entry: number;           // index into `today`
  side: "long" | "short";
}

export interface Guide {
  family: Family;
  idea: string;
  setup: string[];
  trigger: string;
  stop: string;
  window: string;
  notes?: string[];
  sketch: Sketch;
}

export const SHARED_EXIT =
  "Target is a 2R reference; the stop then trails behind each pivot or CPR edge that a final 5-minute candle closes beyond, until it is hit or the day squares off (rulebook §2.9.1).";

export const GUIDE: Record<string, Guide> = {
  S01: {
    family: "opening",
    idea: "Candle 1 drives straight through yesterday's high or low with room to run.",
    setup: [
      "Long: candle 1 is green and closes above PDH. Short: candle 1 is red and closes below PDL.",
      "Where candle 1 opens does not matter; only its close.",
      "The next major opposing level must be at least 2× the stop distance away (room filter).",
    ],
    trigger: "Close of candle 1 (09:20).",
    stop: "Beyond PDH/PDL (and a pivot just beyond it); if wider than 0.60%, beyond candle 1. Still too wide: no trade.",
    window: "Candle 1 only.",
    notes: ["A gap-up candle 1 that fails the room filter hands over to the ODR watch.", "Pin bar or strong candle is recorded as PREFERRED_SHAPE (not required)."],
    sketch: {
      prev: [[40, 45, 47, 38], [45, 48, 50, 44], [48, 44, 49, 42]],
      today: [[47, 62, 63, 46], [62, 66, 68, 60], [66, 70, 72, 64], [70, 74, 76, 68]],
      levels: [{ y: 50, label: "PDH", kind: "pd" }],
      entry: 0, side: "long",
    },
  },
  S02: {
    family: "opening",
    idea: "A gap-up drive straight into resistance fails: short the break of candle 1's low.",
    setup: [
      "Gap up: open at least 0.15% above PDH.",
      "Candle 1 is green (a pin bar counts).",
      "A daily/weekly pivot, supply zone or daily swing high lies within 0.15% above candle 1's close.",
    ],
    trigger: "Short at the close of the first later candle that closes below candle 1's low.",
    stop: "Above the resistance cluster over candle 1, plus buffer (≤ 0.60%).",
    window: "Candle 2 to candle 18 (by 10:45). A close above the resistance first cancels it.",
    notes: ["Bearish only: there is no gap-down mirror."],
    sketch: {
      prev: [[40, 44, 46, 38], [44, 47, 48, 43], [47, 45, 48, 44]],
      today: [[56, 62, 63, 55], [62, 60, 63, 59], [60, 58, 61, 57], [58, 52, 58.5, 51], [52, 48, 53, 47]],
      levels: [{ y: 48, label: "PDH", kind: "pd" }, { y: 64.5, label: "R1", kind: "pivot" }, { y: 55, label: "C1 low", kind: "ref" }],
      entry: 3, side: "short",
    },
  },
  S03: {
    family: "levels",
    idea: "Candle 1 engulfs one side of today's CPR and closes through it.",
    setup: [
      "Long: green candle 1 opens at or below the CPR top and closes at least 0.02% above it.",
      "Short: red candle 1 opens at or above the CPR bottom and closes at least 0.02% below it.",
      "The other index must show PPT the same way or trade on the same side of its own CPR.",
    ],
    trigger: "Close of candle 1.",
    stop: "Beyond the other side of the CPR, plus buffer (a CPR wider than ~0.55% is rejected).",
    window: "Candle 1 only.",
    notes: ["If candle 1 also closed beyond PDH/PDL it merges with Open Drive into one setup."],
    sketch: {
      prev: [[38, 42, 43, 36], [42, 40, 44, 39], [40, 43, 44, 39]],
      today: [[44, 60, 61, 43], [60, 63, 65, 59], [63, 67, 68, 62], [67, 70, 72, 66]],
      band: { lo: 47, hi: 53, label: "CPR" },
      levels: [{ y: 76, label: "PDH", kind: "pd" }],
      entry: 0, side: "long",
    },
  },
  S04: {
    family: "opening",
    idea: "Gap up opens weak; short once price closes back below yesterday's high.",
    setup: [
      "Gap up of at least 0.15% over PDH.",
      "Candle 1 is red, or candle 1 is a doji and candle 2 is red.",
    ],
    trigger: "Short at the close of the first candle that closes below PDH (can be candle 1).",
    stop: "Above the nearest resistance over entry (R1, supply zone, weekly pivot) or above the entry candle.",
    window: "Up to candle 12 (by 10:15). A close above candle 1's high first cancels it.",
    notes: ["Suppressed for the day when Gap Up Rejection has already signalled (one trade per gap)."],
    sketch: {
      prev: [[40, 44, 45, 39], [44, 47, 49, 43], [47, 46, 50, 45]],
      today: [[60, 56, 61, 55], [56, 54, 57, 53], [54, 47, 55, 46], [47, 43, 48, 42], [43, 40, 44, 39]],
      levels: [{ y: 50, label: "PDH", kind: "pd" }],
      band: { lo: 33, hi: 36, label: "CPR" },
      entry: 2, side: "short",
    },
  },
  S05: {
    family: "opening",
    idea: "Gap down opens strong; buy once price closes back above yesterday's low.",
    setup: [
      "Gap down of at least 0.15% under PDL.",
      "Candle 1 is green, or candle 1 is a doji and candle 2 is green.",
    ],
    trigger: "Long at the close of the first candle that closes above PDL (can be candle 1).",
    stop: "Below PDL; if wider than 0.60%, below the entry candle.",
    window: "Up to candle 12 (by 10:15). A close below candle 1's low first cancels it.",
    notes: ["Mirror of Evening Star; usually exits at today's CPR."],
    sketch: {
      prev: [[60, 56, 61, 55], [56, 53, 57, 51], [53, 54, 55, 50]],
      today: [[40, 44, 45, 39], [44, 46, 47, 43], [46, 53, 54, 45], [53, 57, 58, 52], [57, 60, 61, 56]],
      levels: [{ y: 50, label: "PDL", kind: "pd" }],
      band: { lo: 64, hi: 67, label: "CPR" },
      entry: 2, side: "long",
    },
  },
  S06: {
    family: "levels",
    idea: "Reversal at an untouched (virgin) CPR from the last 6 sessions, on confirmation.",
    setup: [
      "Every virgin CPR up to 6 trading days old is tracked.",
      "Approach from below = resistance (short); from above = support (long).",
      "A touch alone is not traded.",
    ],
    trigger: "A confirmation candle (pin bar, strong candle, or doji + confirm) at or within 0.10% of the zone; or a failed break that closes back beyond the near side.",
    stop: "Beyond the trigger candle (extended to R1/S1 within 0.10%), else beyond the virgin CPR's pivot.",
    window: "09:15–13:30 (opening and midday sessions).",
    notes: ["A close through the far side ends the zone's eligibility."],
    sketch: {
      today: [[40, 46, 47, 39], [46, 52, 53, 45], [52, 58, 59, 51], [58, 64, 65, 57], [64, 68, 69, 63], [68, 66, 74, 65], [66, 60, 67, 59], [60, 55, 61, 54]],
      band: { lo: 71, hi: 77, label: "Virgin CPR", virgin: true },
      entry: 5, side: "short",
    },
  },
  S07: {
    family: "candle1",
    idea: "After a big red first candle, short the rejection when price comes back to its high.",
    setup: [
      "Reference: today's candle 1 (or yesterday's) is red and big or average size.",
      "Price later climbs back to its high; no minimum pullback is needed.",
      "A close above the reference high first cancels it and hands over to RCBO.",
    ],
    trigger: "A bearish confirmation candle whose high reaches within 0.10% of the reference high.",
    stop: "Above the CPR top when the CPR sits at that high, else above the reference or confirmation high.",
    window: "09:15–13:30.",
    notes: ["Reference high inside a wide CPR adds the flag CPR_CONFLUENCE."],
    sketch: {
      today: [[70, 52, 72, 50], [52, 55, 56, 48], [55, 60, 61, 54], [60, 66, 67, 59], [66, 70, 71, 65], [70, 67, 72, 66], [67, 61, 68, 60], [61, 56, 62, 55]],
      levels: [{ y: 72, label: "C1 high", kind: "ref" }],
      entry: 5, side: "short",
    },
  },
  S08: {
    family: "candle1",
    idea: "After a big green first candle, buy the rejection when price falls back to its low.",
    setup: [
      "Reference: today's candle 1 (or yesterday's) is green and big or average, or a bullish pin bar.",
      "Price may overshoot the low by up to 0.10%; no minimum pullback.",
      "A close more than 0.10% below the low cancels it and hands over to GCBO.",
    ],
    trigger: "A bullish pin bar or strong green candle whose low is at, within 0.10% of, or ≤ 0.10% under the reference low.",
    stop: "Below the nearest of PDH / central pivot / CPR bottom under the trigger, else below the trigger candle.",
    window: "09:15–13:30.",
    notes: ["Base pattern (fig. 5.31) is disabled in V1."],
    sketch: {
      today: [[30, 48, 50, 28], [48, 45, 52, 44], [45, 40, 46, 39], [40, 34, 41, 33], [34, 30, 35, 29], [30, 33, 34, 27.5], [33, 39, 40, 32], [39, 44, 45, 38]],
      levels: [{ y: 28, label: "C1 low", kind: "ref" }],
      entry: 5, side: "long",
    },
  },
  S09: {
    family: "opening",
    idea: "Big gap up meets resistance and candle 1 turns red: short for the gap fill.",
    setup: [
      "Big gap up: open at least 0.50% above PDH.",
      "Candle 1 is red and still closes above PDH (gap not yet filled).",
      "A pivot, supply zone or daily swing high lies within 0.15% above candle 1's high.",
    ],
    trigger: "Short at candle 1's close.",
    stop: "Above the higher of candle 1's high and the resistance (≤ 0.60%).",
    window: "Candle 1 only; the exit often comes late in the day as the gap fills.",
    notes: ["Once it signals, Evening Star is suppressed on that index for the day."],
    sketch: {
      prev: [[36, 40, 41, 35], [40, 43, 44, 39], [43, 42, 45, 41]],
      today: [[62, 57, 63, 56], [57, 54, 58, 53], [54, 50, 55, 49], [50, 46, 51, 45]],
      levels: [{ y: 45, label: "PDH", kind: "pd" }, { y: 64.5, label: "R2", kind: "pivot" }],
      entry: 0, side: "short",
    },
  },
  S10: {
    family: "levels",
    idea: "After a gap down fills, buy the first strong close back above the gap's upper border.",
    setup: [
      "Gap down: a session opens at least 0.15% below its PDL (that PDL is the border).",
      "The gap stays eligible for 3 trading days, counting the gap day.",
      "Price trades back up to the border (the fill).",
    ],
    trigger: "The first candle after the fill that closes above the border with a body ≥ 60% of its range. A weaker close uses up the breakout.",
    stop: "Below the breakout candle's low (≤ 0.60%).",
    window: "Until 15:00.",
    notes: ["A base of 3+ candles at the border adds the flag BASE_PRESENT."],
    sketch: {
      prev: [[60, 56, 61, 55], [56, 53, 57, 52], [53, 54, 55, 52]],
      today: [[42, 40, 43, 38], [40, 44, 45, 39], [44, 48, 49, 43], [48, 51, 52, 47], [51, 50.5, 52, 50], [50.5, 51.5, 52.5, 50], [51.5, 59, 59.5, 51], [59, 62, 63, 58]],
      levels: [{ y: 52, label: "Gap border", kind: "pd" }],
      entry: 6, side: "long",
    },
  },
  S11: {
    family: "daypattern",
    idea: "M top: a trend-day rally, a deep drop, then a failed retest of the day's high.",
    setup: [
      "Leg 1: the day's high is at least 0.40% above the open.",
      "Leg 2: price gives back at least 75% of leg 1.",
      "Leg 3: price returns within 0.10% of the day's high, at least 6 candles after it was made.",
    ],
    trigger: "A bearish confirmation candle in the high zone (0.10% under to 0.10% over); entry on its close only.",
    stop: "Above the higher of the day's high and the trigger candle, plus buffer (≤ 0.60%).",
    window: "Until 15:00. A close more than 0.10% above the high resets the pattern.",
    sketch: {
      today: [[40, 46, 47, 39], [46, 54, 55, 45], [54, 62, 63, 53], [62, 55, 62.5, 54], [55, 48, 56, 47], [48, 44, 49, 43], [44, 50, 51, 43], [50, 57, 58, 49], [57, 61, 62, 56], [61, 57, 63.2, 56], [57, 51, 58, 50]],
      levels: [{ y: 63, label: "Day high", kind: "day" }],
      entry: 9, side: "short",
    },
  },
  S12: {
    family: "daypattern",
    idea: "W bottom: a falling open, a strong rally, then a held retest of the day's low.",
    setup: [
      "Leg 1: the day's low is at least 0.40% below the open.",
      "Leg 2: price rallies at least 75% of leg 1 (it may exceed the day's high).",
      "Leg 3: price returns within 0.10% of the day's low, at least 6 candles after it was made.",
    ],
    trigger: "A bullish confirmation candle in the low zone; entry on its close only.",
    stop: "Below the lower of the day's low and the trigger candle, extended to S1 when S1 is within 0.10%.",
    window: "Until 15:00. A close more than 0.10% below the low resets the pattern.",
    sketch: {
      today: [[60, 54, 61, 53], [54, 46, 55, 45], [46, 38, 47, 37], [38, 45, 46, 37.5], [45, 52, 53, 44], [52, 56, 57, 51], [56, 50, 57, 49], [50, 43, 51, 42], [43, 39, 44, 38], [39, 43, 44, 36.8], [43, 49, 50, 42]],
      levels: [{ y: 37, label: "Day low", kind: "day" }],
      entry: 9, side: "long",
    },
  },
  S13: {
    family: "levels",
    idea: "The first approach into today's CPR breaks out of the far side.",
    setup: [
      "Today's CPR is average or wide (narrow and very wide CPRs are blocked).",
      "Only the session's first approach into the CPR counts; a bounce ends the day's chance.",
      "Consolidation inside is optional (3+ candles inside adds the CONSOLIDATION flag).",
    ],
    trigger: "The candle that closes at least 0.02% beyond the opposite side from where price came in.",
    stop: "Beyond the other side of the CPR, else the central pivot, else the breakout candle (≤ 0.60%).",
    window: "Until 15:00.",
    notes: ["Pivots don't block the room check; only a virgin CPR in the path does.", "Same-direction breakout on both indices adds DUAL_INDEX_CPRBO."],
    sketch: {
      today: [[38, 42, 43, 37], [42, 47, 48, 41], [47, 50, 51, 46], [50, 52, 53, 49], [52, 51, 54, 50], [51, 53, 55, 50], [53, 61, 62, 52], [61, 65, 66, 60]],
      band: { lo: 48, hi: 56, label: "CPR" },
      levels: [{ y: 71, label: "R1", kind: "pivot" }],
      entry: 6, side: "long",
    },
  },
  S14: {
    family: "candle1",
    idea: "Buy the first close above a big red first candle's high.",
    setup: [
      "Reference: today's candle 1 is red and big or average; or yesterday's candle 1 if its high is still unbroken.",
      "The breakout candle needs no minimum size.",
      "Blocked when the breakout closes inside the CPR or within 0.10% under its bottom.",
    ],
    trigger: "The first later candle that closes above the reference high.",
    stop: "Below the breakout candle; if wider than 0.60%, below PDH when it is under entry and within 0.60%.",
    window: "Candle 2 to 15:00 (most common mid-to-late afternoon).",
    notes: ["A close above the high also cancels any pending RCR on the same candle."],
    sketch: {
      today: [[62, 48, 64, 46], [48, 46, 50, 44], [46, 51, 52, 45], [51, 56, 57, 50], [56, 60, 61, 55], [60, 63, 63.5, 59], [63, 68, 69, 62], [68, 72, 73, 67]],
      levels: [{ y: 64, label: "C1 high", kind: "ref" }],
      entry: 6, side: "long",
    },
  },
  S15: {
    family: "candle1",
    idea: "Short the first close below a big green first candle's low.",
    setup: [
      "Reference: today's candle 1 is green and big or average, or a bullish pin bar; or yesterday's if its low is unbroken.",
      "The breakdown candle needs no minimum size.",
      "Blocked when the breakdown closes inside the CPR or within 0.10% above its top.",
    ],
    trigger: "The first later candle that closes below the reference low.",
    stop: "Above the nearest resistance over entry (≤ 0.60%), else above the breakdown candle.",
    window: "Candle 2 to 15:00 (most common late afternoon).",
    notes: ["A close below the low also cancels any pending GCR on the same candle."],
    sketch: {
      today: [[38, 52, 54, 36], [52, 54, 56, 51], [54, 50, 55, 49], [50, 45, 51, 44], [45, 41, 46, 40], [41, 38, 42, 37], [38, 33, 38.5, 32], [33, 29, 34, 28]],
      levels: [{ y: 36, label: "C1 low", kind: "ref" }],
      entry: 6, side: "short",
    },
  },
};
