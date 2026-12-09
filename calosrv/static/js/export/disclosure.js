/* The disclosures of one spatial panel, read from the payload's structured fields.
 *
 * ## Why these are not derived from the on-screen prose
 *
 * The prose the reader sees (frame_views.js) is assembled for the screen: a
 * sentence can be shortened for a narrow card, a number can be rounded for a
 * tooltip, and a future edit to it would silently change what the panel
 * discloses. The disclosures CLAUDE.md section 2 makes mandatory - the
 * clipping counts, the percentile window and the energy it leaves out, the
 * reference density a colour is relative to, the ensemble statistics behind a
 * drawn axis - are numbers with a definite home in the JSON. Reading them
 * from there means the panel states what was *computed*, not what happened to
 * be rendered.
 *
 * The sentences feed the panel's Details drawer (panel_notes.js), where they
 * follow the prose; the drawer drops any sentence the prose already states
 * verbatim. No exported figure carries them: a figure is the plot canvas
 * alone (export/figure.js), and the drawer is what an author carries into a
 * manuscript caption.
 *
 * ## Contract
 *
 * `figureDisclosure(payload, panelId, state)` returns an array of short English
 * sentences in a fixed order. Every read is guarded: a lab-frame payload has no
 * `frame` block and must never throw, and the energy panel gets nothing because
 * its disclosures live in its fitted-parameter table and its own notes.
 */

import { formatSci, formatInt, formatSigned } from '../scale.js';
import { frameMeanOverflowText } from '../panels/canonical_overlays.js';
import { panelSymbols } from '../axis_symbols.js';
import { percentValueText } from '../format.js';

const PANELS = new Set(['xy', 'yz', 'xz']);

const SHOWER_NAME = { a: 'A', b: 'B' };

const TRANSLATED = 'Per-shower translated frame (legacy): every hit is moved by its own shower\'s entry point P₀ '
  + '(energy-weighted x, y centroid of its first populated layer, at that layer\'s z); no '
  + 'rotation; the two showers of each event are superimposed at the origin.';

const FRAME_DEFINITION = {
  canonical: 'Separation-Aligned (D-Frame), Translated: each shower\'s 3-D '
    + 'centroid back-projected to the front face along its incident direction; '
    + 'entry midpoint at the origin, A→B entry separation along +x′, written D on the entry panel.',
  // The same frame anchored on the notebook's origin (API anchor=p0).
  canonical_p0: 'Separation-Aligned (D-Frame), Translated, anchored on P₀: each shower\'s '
    + 'first-layer entry point P₀ (the energy-weighted centroid of its first populated layer) '
    + 'back-projected to the front face along its incident direction; entry midpoint at the '
    + 'origin, A→B entry separation along +x′, written D on the entry panel.',
  trans: TRANSLATED,
  local: 'Separation-Aligned (D-Frame), Local: every hit is moved by its own shower\'s entry point P₀ (energy-weighted '
    + 'x, y centroid of its first populated layer, at that layer\'s z) and rotated by that '
    + 'shower\'s own R(θ, φ), so its incident direction lies along +w; the two showers of each '
    + 'event are superimposed at the origin.',
};

/* A single-shower experiment's per-shower frames: one shower per event, so
 * nothing is superimposed on a partner and no A–B offset or separation exists. */
const SINGLE_DEFINITION = {
  trans: 'Translated (each shower from its own entry point): every hit is moved by its shower\'s entry '
    + 'point P₀ (energy-weighted x, y centroid of its first populated layer, at that layer\'s z); no '
    + 'rotation; one shower per event, every one at the origin.',
  local: 'Shower-Aligned, Local: every hit is moved by its shower\'s entry point P₀ (energy-weighted '
    + 'x, y centroid of its first populated layer, at that layer\'s z) and rotated by that shower\'s '
    + 'own R(θ, φ), so its incident direction lies along +w; one shower per event, every one at the origin.',
};

/**
 * How many showers an event of this payload holds: the experiment's own
 * count (capabilities `n_showers`) when the caller states it, else what the
 * payload shows - a single-shower response reports no undefined-separation
 * count (`selection.n_events_no_d: null`), and its negative-depth block
 * counts one shower per event.
 */
export function showersPerEvent(payload, stated = null) {
  if (stated === 1 || stated === 2) return stated;
  const block = payload?.frame?.negative_w?.showers_per_event;
  if (block === 1 || block === 2) return block;
  const selection = payload?.selection;
  return selection && selection.n_events_no_d === null ? 1 : 2;
}

/**
 * The C9 sentence of the Local frame: how much of the selection lies behind
 * its own entry plane, w = z_local < −10⁻⁶ mm (the notebook's tolerance), as
 * the server summarised it with its intervals - or why it could not.
 */
export function negativeDepthSentence(block) {
  if (!block || typeof block.summary !== 'string' || !block.summary) return '';
  if (block.available === false) return block.summary;
  return `Hits behind their shower's entry plane, ${block.summary}. They are drawn, counted in `
    + 'every sum and normalised with their shower.';
}

const ENSEMBLE_LEGEND = 'Dashed line = mean direction, shaded band = sample spread '
  + '(SD) of per-event slopes, thin envelope = 95% t-interval of the mean.';

/**
 * Sentences the figure must carry, derived from the projections payload.
 *
 * `payload` is the JSON of GET /api/projections, `panelId` one of
 * 'xy' | 'yz' | 'xz' | 'energy'. `state` is consulted only for the display
 * mode, and only when the payload does not say itself.
 */
export function figureDisclosure(payload, panelId, state, extra = {}) {
  if (!payload || panelId === 'energy' || !PANELS.has(panelId)) return [];

  const frame = payload.frame ?? null;
  const kind = ['canonical', 'trans', 'local'].includes(frame?.kind) ? frame.kind : 'lab';
  const canonical = kind === 'canonical';
  const coregistered = kind !== 'lab';
  const single = showersPerEvent(payload, extra.nShowers) === 1;
  const panel = payload.panels?.[panelId] ?? null;
  const scale = panel?.scale ?? null;
  const out = [];

  if (coregistered) {
    if (single && SINGLE_DEFINITION[kind]) out.push(SINGLE_DEFINITION[kind]);
    else out.push(canonical && frame.anchor_choice === 'p0' ? FRAME_DEFINITION.canonical_p0 : FRAME_DEFINITION[kind]);
    if (panelId === 'xy' && typeof payload.slab?.note === 'string') out.push(payload.slab.note);
    const counts = canonical ? frameCounts(frame) : showerCounts(frame, single);
    if (counts) out.push(counts);
    if (frame.n_events === 0) {
      if (canonical) out.push('No selected event has a defined frame; the panels are empty and no ensemble axis is drawn.');
      else if (single) out.push('No selected shower has a defined entry point and incident direction; the panels are empty.');
      else out.push('No selected event has a defined A-B separation; the panels are empty.');
    }
  }

  for (const line of colourScale(scale, coregistered, panel, payload.meta?.weighting)) out.push(line);
  if (scale?.quantity && scale.quantity !== 'density') {
    const note = payload.meta?.cam?.note;
    if (typeof note === 'string' && note) out.push(note);
  }

  if (coregistered) {
    for (const line of displayWindow(frame, panel, panelId, kind)) out.push(line);
    const beyond = beyondGridSentence(frame);
    if (beyond) out.push(beyond);
    for (const line of splatting(frame)) out.push(line);
  } else if (panelId === 'xy') {
    // The comb is a product of the two transverse axes, so it is only visible
    // on the XY panel - which is also the only panel `main.js` warns on.
    const stagger = payload.meta?.stagger ?? payload.frame?.comb;
    if (stagger?.staggered && payload.meta?.resolution?.mode === 'native'
        && typeof stagger.note === 'string' && stagger.note) {
      out.push(stagger.note);
    }
  }

  if (coregistered) {
    const coordinates = frame.coordinates?.note;
    if (!canonical && typeof coordinates === 'string' && coordinates) out.push(coordinates);
    if (canonical) {
      const ill = illConditioned(frame);
      if (ill) out.push(ill);
      if (panelId === 'xy') {
        const residual = anchorResidual(frame);
        if (residual) out.push(residual);
        const offsets = anchorOffsets(frame);
        if (offsets) out.push(offsets);
      }
      if (panelId === 'yz' || panelId === 'xz') {
        for (const line of ensembleAxes(frame)) out.push(line);
      }
    } else if (panelId === 'xy') {
      if (!single) {
        out.push('The A–B offset of the superimposed centroids is not a separation; D is the absolute-frame '
          + '3-D centroid distance.');
      }
      const overflow = frameMeanOverflowText(payload);
      if (overflow) out.push(overflow);
    } else if (kind === 'local') {
      out.push('w is each shower\'s incident direction by construction; no ensemble axis or Rayleigh '
        + 'statistic is drawn because none could carry information.');
    } else {
      const r = payload.overlays?.coherence?.r_a;
      out.push((payload.overlays?.trajectories || []).length
        ? 'Dashed lines: individual incident directions from the origin along each event\'s absolute-frame (θ, φ).'
        : `No averaged direction is drawn: the azimuth keeps its absolute-frame distribution`
          + `${Number.isFinite(r) ? ` (R̄ = ${r.toFixed(3)})` : ''}.`);
    }
    if (kind === 'local' && panelId !== 'xy') {
      const behind = negativeDepthSentence(frame.negative_w);
      if (behind) out.push(behind);
    }
    if (typeof extra.isometric === 'boolean') {
      out.push(extra.isometric
        ? 'Drawn at a 1:1 metric aspect.'
        : 'Axes carry true extents; the aspect is not 1:1.');
    }
  }

  if (payload.meta?.exact === false) {
    const percent = Number.isFinite(payload.meta?.sample_percent)
      ? payload.meta.sample_percent
      : null;
    out.push(percent === null
      ? 'Values are estimated from an unbiased sample, not the full selection.'
      : `Values are estimated from a ${percentValueText(percent)}% unbiased sample.`);
  }

  void state;
  return out.filter((s) => typeof s === 'string' && s.length);
}

/**
 * The distance between the two anchor definitions over the selection, read
 * from `frame.anchor_residual`: a measured number behind a stated choice.
 */
function anchorResidual(frame) {
  const residual = frame?.anchor_residual;
  if (!residual || !frame?.anchor_choice) return null;
  const parts = [];
  for (const key of ['a', 'b']) {
    const block = residual[key];
    if (!block || !Number.isFinite(block.median)) continue;
    let part = `shower ${SHOWER_NAME[key]} median ${mm(block.median)} mm`;
    if (Number.isFinite(block.p90)) part += `, p90 ${mm(block.p90)} mm`;
    if (Number.isFinite(residual.footprint_mm) && Number.isFinite(block.over_footprint)) {
      part += `, ${formatInt(block.over_footprint)} ${plural(block.over_footprint, 'shower')} more than one cell footprint apart`;
    }
    parts.push(part);
  }
  if (!parts.length) return null;
  const other = frame.anchor_choice === 'p0'
    ? 'the back-projected 3-D centroid' : 'the back-projected first-layer entry point P₀';
  return `Anchor = ${frame.anchor_choice}; the other definition (${other}) lands a transverse distance away `
    + `of ${parts.join('; ')} (N = ${formatInt(residual.n)}).`;
}

/** Measured ensemble entry centroids relative to the anchors (§1.6 of the plan). */
function anchorOffsets(frame) {
  const pair = frame.anchor_offsets?.truth_voxel;
  if (!pair || !Array.isArray(pair.a) || !Array.isArray(pair.b)) return null;
  const fmt = (v) => `${mm(v[0])}, ${mm(v[1])}`;
  if (![...pair.a, ...pair.b].every(Number.isFinite)) return null;
  return `Measured ensemble entry centroids sit at (${fmt(pair.a)}) mm from the A anchor `
    + `and (${fmt(pair.b)}) mm from the B anchor.`;
}

/* ------------------------------------------------------------ sentences -- */

/** Counts of a per-shower frame: events, superimposed showers, 'A+B' hits, D. */
function showerCounts(frame, single = false) {
  const n = frame.n_events;
  if (!Number.isFinite(n)) return null;
  if (single) {
    // One shower per event: no partner, no 'A+B' cell, no separation.
    const parts = [`N = ${formatInt(frame.n_showers ?? n)} ${plural(frame.n_showers ?? n, 'shower')} `
      + 'superimposed at their own entry points, one per event'];
    if (frame.n_excluded_no_frame > 0) {
      parts.push(`${formatInt(frame.n_excluded_no_frame)} selected ${plural(frame.n_excluded_no_frame, 'event')} `
        + 'excluded: no entry point or incident direction');
    }
    return `${parts.join('; ')}.`;
  }
  const parts = [`N = ${formatInt(n)} ${n === 1 ? 'event' : 'events'}, `
    + `${formatInt(frame.n_showers ?? 2 * n)} showers superimposed at their own entry points`];
  if (frame.n_ab_hits > 0) {
    parts.push(`${formatInt(frame.n_ab_hits)} 'A+B' ${plural(frame.n_ab_hits, 'hit')} at the origin, counted with B`);
  }
  if (frame.n_excluded_no_frame > 0) {
    parts.push(`${formatInt(frame.n_excluded_no_frame)} selected ${plural(frame.n_excluded_no_frame, 'event')} `
      + 'excluded: no A–B separation');
  }
  if (Number.isFinite(frame.d_dataset?.mean)) {
    parts.push(`D = absolute-frame 3-D centroid distance, ⟨D⟩ = ${mm(frame.d_dataset.mean)} mm`);
  }
  return `${parts.join('; ')}.`;
}

function frameCounts(frame) {
  const n = frame.n_events;
  if (!Number.isFinite(n)) return null;
  const excluded = Number.isFinite(frame.n_excluded_no_frame) ? frame.n_excluded_no_frame : 0;
  const parts = [
    `N = ${formatInt(n)} co-registered ${n === 1 ? 'event' : 'events'} `
      + `(${formatInt(excluded)} excluded without a frame)`,
  ];

  const entry = frame.d_entry ?? {};
  if (Number.isFinite(entry.mean)) {
    // The interval is named: at N = 2 the Student-t 95% half-width is 12.7
    // standard errors, so an unlabelled "±" would be read as whichever the
    // reader assumes.
    const ci = Number.isFinite(entry.ci95_half)
      ? ` (95% t-interval of the mean ± ${mm(entry.ci95_half)} mm)`
      : '';
    parts.push(`⟨D_entry⟩ = ${mm(entry.mean)} mm (transverse, at entry)${ci}`);
  }
  const dataset = frame.d_dataset ?? {};
  if (Number.isFinite(dataset.mean)) {
    parts.push(`⟨D⟩ = ${mm(dataset.mean)} mm (dataset, 3-D)`);
  }
  return `${parts.join('; ')}.`;
}

/**
 * Whether a panel's bins are a kernel reconstruction. The payload's `kernel`
 * is 'none' for the raw Native Grid (and a guard's box merge of it), and
 * absent on the lab frame, which reconstructs nothing either.
 */
function reconstructed(panel) {
  return typeof panel?.kernel === 'string' && panel.kernel !== 'none';
}

function colourScale(scale, canonical, panel = null, weighting = 'energy') {
  if (!scale) return [];
  const out = [];
  // The lab's energy-weighted CAM ref is a per-bin sum in GeV; a co-registered
  // one is an areal density per event.
  const rawUnit = panel?.rho_unit ?? scale.ref_unit ?? scale.rho_unit;
  const unit = rawUnit === 'GeV' ? 'GeV' : 'GeV mm⁻² per event';
  const mean = weighting === 'count' ? 'count-weighted mean' : 'energy-weighted mean';

  if (scale.quantity === 'gradcam_energy' || scale.quantity === 'shapcam_energy') {
    const signed = scale.quantity === 'shapcam_energy';
    const floor = floorPower(scale.floor_ratio, -3);
    const cells = Number.isFinite(panel?.below_floor_cells) ? panel.below_floor_cells : 0;
    if (signed) {
      out.push(`Colour: Σ E·Shap-CAM, signed log₁₀ ±(10^−3…10^0) of the selection's peak |value| `
        + `(${formatSci(scale.ref, 3)} ${unit}), ColorBrewer PuOr (orange negative, purple positive); `
        + `${formatInt(cells)} ${plural(cells, 'bin')} with |v| below ${floor} not drawn; Σ E·Shap-CAM `
        + `drawn ${formatSci(scale.positive_total, 3)} GeV positive, ${formatSci(scale.negative_total, 3)} GeV negative. `
        + 'On white paper the near-zero end of PuOr is itself near-white, so the undrawn band\'s edge '
        + 'is not visible.');
    } else {
      const share = Number.isFinite(panel?.below_floor_energy_fraction)
        ? ` (${percent(panel.below_floor_energy_fraction)} of the panel's energy)` : '';
      out.push(`Colour: Σ E·Grad-CAM relative to this selection's peak (${formatSci(scale.ref, 3)} `
        + `${unit}), log₁₀ 10^−3…10^0; ${formatInt(cells)} ${plural(cells, 'bin')} below ${floor} `
        + `not drawn${share}; the dark outline is the ${floor} display floor, not a shower edge.`);
    }
    return out;
  }

  if (scale.quantity === 'shapcam') {
    out.push(`Colour: ${mean} Shap-CAM attribution, symmetric −1…+1 linear scale, `
      + 'ColorBrewer PuOr; nothing is clipped.');
    const mask = attentionMask(panel?.attention_mask);
    if (canonical && mask) out.push(mask);
    return out;
  }

  if (scale.quantity === 'gradcam' && !canonical) {
    const n = (scale.clipped_low || 0) + (scale.clipped_high || 0);
    out.push(`Colour: ${mean} Grad-CAM attention, fixed 0–1 linear scale; `
      + `${formatInt(n)} ${plural(n, 'bin')} outside.`);
    return out;
  }

  if (scale.unit === 'a.u.') {
    const norm = scale.norm === 'dataset' ? 'dataset peak' : 'selection peak';
    out.push(`Colour: average hit density (a.u.), 10^${exponent(scale.vmin)}…`
      + `10^${exponent(scale.vmax)} relative to ρ_ref = ${formatSci(scale.rho_ref, 3)} `
      + `${unit} (${norm}).`);
    if (scale.floor === 'transparent') {
      // The print raster has no fade (floorFadeDecades 0), so the floor is a
      // hard contour - which a reader will take for the edge of the shower
      // unless the figure says otherwise.
      const floor = floorPower(scale.floor_ratio, scale.vmin);
      const cells = Number.isFinite(panel?.below_floor_cells) ? panel.below_floor_cells : null;
      const energy = reconstructed(panel) ? 'in-window reconstructed energy' : 'in-window energy';
      const share = Number.isFinite(panel?.below_floor_energy_fraction)
        ? `, ${percent(panel.below_floor_energy_fraction)} of the panel's ${energy}`
        : '';
      const counted = cells !== null ? ` (${formatInt(cells)} ${plural(cells, 'bin')}${share})` : '';
      out.push(`Bins below ${floor} of ρ_ref are not drawn${counted}; the dark outline is the `
        + `${floor} display floor, not a shower edge.`);
    } else if (scale.clipped_low > 0) {
      out.push(`${formatInt(scale.clipped_low)} ${plural(scale.clipped_low, 'bin')} below `
        + 'the ramp floor are drawn at the lowest colour.');
    }
    return out;
  }

  if (scale.unit === 'attention' && canonical) {
    out.push(`Colour: ${mean} Grad-CAM attention on a fixed 0–1 linear scale.`);
    const mask = attentionMask(panel?.attention_mask);
    if (mask) out.push(mask);
    return out;
  }

  if (scale.unit === 'GeV') {
    const basis = scale.locked
      ? ' (locked to the dataset maximum)'
      : ' (autoscaled to this selection)';
    out.push(`Colour: summed energy, log₁₀ from 10^${exponent(scale.vmin)} to `
      + `10^${exponent(scale.vmax)} GeV${basis}.`);
    const lo = scale.clipped_low > 0 ? scale.clipped_low : 0;
    const hi = scale.clipped_high > 0 ? scale.clipped_high : 0;
    if (lo && hi) {
      out.push(`${formatInt(lo)} cells fall below and ${formatInt(hi)} above the ramp `
        + 'and are clipped to its ends.');
    } else if (lo) {
      out.push(`${formatInt(lo)} ${plural(lo, 'cell')} fall below the ramp and are `
        + 'clipped to its floor.');
    } else if (hi) {
      out.push(`${formatInt(hi)} ${plural(hi, 'cell')} fall above the ramp and are `
        + 'clipped to its ceiling.');
    }
    return out;
  }

  // The lab Grad-CAM channel is a fixed 0-1 attention scale with nothing to
  // disclose about its bounds; nothing is said rather than something
  // approximate. The canonical one is handled above, because its mask is.
  return out;
}

/**
 * The Grad-CAM masking rule of a canonical panel, from its `attention_mask`.
 *
 * Continuous Field masks bins whose reconstructed density falls below the
 * floor, because the kernel's tails paint attention over no energy; the
 * Native Grid masks only bins without hits, so no attention measured on a
 * real hit is ever hidden. The payload's own `rule` names which applies.
 */
function attentionMask(mask) {
  if (!mask) return null;
  const rule = typeof mask.rule === 'string' && mask.rule
    ? mask.rule.replace(/\.?\s*$/, '.')
    : null;
  const cells = Number.isFinite(mask.cells) ? mask.cells : 0;
  if (cells <= 0) return rule;
  const hits = Number.isFinite(mask.hit_fraction)
    ? `, holding ${percent(mask.hit_fraction)} of the panel's in-window hits`
    : '';
  const signed = Boolean(mask.max_is_magnitude);
  const peak = Number.isFinite(mask.max_attention)
    ? (signed
      ? `; the masked attribution of largest magnitude is ${formatSigned(mask.max_attention, 2, { plus: true })}`
      : `; the largest masked attention is ${formatSigned(mask.max_attention, 2)}`)
    : '';
  return `${rule ? `${rule} ` : ''}${signed ? 'Attribution' : 'Attention'} not drawn in ${formatInt(cells)} `
    + `${plural(cells, 'bin')}${hits}${peak}.`;
}

/**
 * The energy that fell outside the accumulation grid, and so is in no panel.
 *
 * The window shares are of the in-grid energy; this is the rest of the
 * selection, stated separately so no share of it goes unreported. '' when
 * nothing fell outside. Shared with the on-screen footnote (frame_views.js).
 */
export function beyondGridSentence(frame) {
  const fraction = frame?.window?.energy_fraction_outside;
  if (!(Number.isFinite(fraction) && fraction > 0)) return '';
  const share = fraction < 5e-5 ? '< 0.01%' : percent(fraction);
  const n = frame.window.hits_outside;
  const hits = Number.isFinite(n) ? ` (${formatInt(n)} hit${n === 1 ? '' : 's'})` : '';
  return `A further ${share} of the selection's energy${hits} fell outside the accumulation grid `
    + 'and is in no panel.';
}

function displayWindow(frame, panel, panelId, kind = 'canonical') {
  const fit = frame.fit?.[panelId];
  if (!fit) return [];
  // The symbols as the panel writes them: D on the D-frame entry panel.
  const symbols = panelSymbols(kind, panelId, panel?.axes);
  const out = [];

  if (frame.fit?.rule === 'symmetric') {
    const sentence = symmetricWindow(frame.fit, fit, panel, symbols);
    if (sentence) out.push(sentence);
    if (frame.fit?.provisional) {
      out.push(`Fitted ranges are provisional (N = ${formatInt(frame.n_events)}).`);
    }
    return out;
  }

  const cropped = [];
  for (const side of ['col', 'row']) {
    const axis = fit[side];
    if (!axis?.applied || !Array.isArray(axis.range) || axis.range.length < 2) continue;
    const [lo, hi] = axis.range;
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) continue;
    const symbol = symbols[side];
    cropped.push(`${symbol} ∈ [${mm(lo)}, ${mm(hi)}] mm`);
  }

  if (cropped.length) {
    const [p0, p1] = Array.isArray(frame.fit?.percentiles) && frame.fit.percentiles.length >= 2
      ? frame.fit.percentiles
      : [1, 99];
    const outside = Number.isFinite(fit.energy_fraction_outside)
      ? `${(100 * fit.energy_fraction_outside).toFixed(2)}%`
      : '—';
    out.push(`Display window: ${cropped.join(', ')} (${ordinal(p0)}–${ordinal(p1)} energy `
      + `percentile); ${outside} of the panel's energy lies outside it.`);
  }

  if (frame.fit?.provisional) {
    out.push(`Fitted ranges are provisional (N = ${formatInt(frame.n_events)}).`);
  }
  return out;
}

/**
 * The symmetric window as one sentence: half-widths, the percentile rule, any
 * floor or clamp that set a half-width instead, and the energy outside.
 *
 * The outside share is the panel's own, measured after reconstruction - what
 * the reader cannot see - falling back to the fit's pre-reconstruction figure
 * for a payload that does not carry it. A Native Grid panel has nothing
 * reconstructed, so its share is stated without the qualifier.
 */
function symmetricWindow(windowFit, fit, panel, symbols) {
  const parts = [];
  const limits = [];
  // The D-frame's x′ cap (query/window.py): drawn bins it leaves outside are
  // counted here, as CLAUDE.md's "clip it and say so" asks.
  let beyondBins = 0;
  let beyondEnergy = 0;
  for (const side of ['col', 'row']) {
    const axis = fit[side];
    if (!axis?.applied || !Array.isArray(axis.range) || axis.range.length < 2) continue;
    const [lo, hi] = axis.range;
    const half = Number.isFinite(axis.half_width)
      ? axis.half_width
      : Math.max(Math.abs(lo), Math.abs(hi));
    if (!Number.isFinite(half)) continue;
    const symbol = symbols[side];
    parts.push(`${symbol} ±${Math.round(half)} mm`);
    if (axis.floored && Number.isFinite(windowFit.floor_mm)) {
      limits.push(`${symbol} held at the ${Math.round(windowFit.floor_mm)} mm floor`);
    }
    if (axis.clamped) limits.push(`${symbol} clamped to the accumulation window`);
    const cap = axis.cap;
    if (cap?.applied && Number.isFinite(cap.percentile_half_width)) {
      // Islands left beyond the window are drawn: the claim concedes them.
      const except = cap.outside?.bins > 0 ? ' but the isolated bins counted below' : '';
      limits.push(`${symbol} capped at the drawn field's extent, below the `
        + `±${formatInt(cap.percentile_half_width)} mm the percentile rule gives, because nothing beyond it${except} is drawn`);
    }
    if (cap?.outside?.bins > 0) {
      beyondBins += cap.outside.bins;
      beyondEnergy += Number.isFinite(cap.outside.energy_fraction) ? cap.outside.energy_fraction : 0;
    }
  }
  if (!parts.length) return null;
  // Three decimals below 1%, as the drawer's prose writes the same share.
  const beyondShare = `${(100 * beyondEnergy).toFixed(beyondEnergy < 0.01 ? 3 : 2)}%`;
  const beyond = beyondBins > 0
    ? ` ${formatInt(beyondBins)} drawn ${plural(beyondBins, 'bin')} holding ${beyondShare} of the `
      + "panel's energy lie beyond the window, marked at its edge."
    : '';

  const [p0, p1] = Array.isArray(windowFit.percentiles) && windowFit.percentiles.length >= 2
    ? windowFit.percentiles
    : [0.1, 99.9];
  const after = panel?.energy_fraction_outside_window;
  const outside = Number.isFinite(after) ? after : fit.energy_fraction_outside;
  const tail = Number.isFinite(after) && reconstructed(panel) ? ' after reconstruction' : '';
  return `Display window: ${parts.join(', ')}, symmetric about the origin at the `
    + `${ordinal(p0)}–${ordinal(p1)} energy percentile`
    + `${limits.length ? `; ${limits.join('; ')}` : ''}; `
    + `${Number.isFinite(outside) ? percent(outside) : '—'} of the panel's energy lies outside it${tail}.`
    + beyond;
}

function splatting(frame) {
  const out = [];
  // What a displayed bin is - the kernel, its width, the gate - before the
  // comb verdict, which is measured on the raw grid underneath it.
  const recon = frame.reconstruction?.note;
  if (typeof recon === 'string' && recon) out.push(recon);
  const fp = frame.footprint_mm;
  const k = frame.subsample_k;
  const pitch = frame.pitch_mm;
  const regime = frame.splat?.regime;
  const cell = Array.isArray(fp) && fp.length >= 2 && Number.isFinite(fp[0]) && Number.isFinite(fp[1])
    ? `${fp[0].toFixed(1)} × ${fp[1].toFixed(1)} mm` : null;
  if (regime === 'box_overlap' && cell && Number.isFinite(pitch)) {
    out.push(`Cells (${cell}) were integrated exactly by area-weighted box overlap on a ${pitch} mm grid.`);
  } else if (regime === 'subdeposit3d' && cell && Number.isFinite(pitch)) {
    out.push(`Cells (${cell} × ${frame.depth?.pitch_mm ?? '—'} mm) were split into `
      + `${frame.splat.k} × ${frame.splat.k} × ${frame.splat.k_z} sub-deposits rotated with their shower `
      + `on a ${pitch} mm grid.`);
  } else if (cell && Number.isFinite(k) && Number.isFinite(pitch)) {
    out.push(`Cells (${cell}) were splatted as ${k} × ${k} sub-deposits on a ${pitch} mm grid.`);
  }
  const note = frame.comb?.note;
  if (typeof note === 'string' && note) out.push(note);
  return out;
}

function illConditioned(frame) {
  const n = frame.n_ill_conditioned;
  if (!(n > 0)) return null;
  const threshold = Number.isFinite(frame.ill_conditioned_threshold_mm)
    ? frame.ill_conditioned_threshold_mm
    : 80;
  // The count with its share of the selection, as the drawer's prose states it
  // (frame_views.js); a payload without the share field has it computed.
  const total = frame.n_events;
  const share = Number.isFinite(frame.ill_conditioned_share) ? frame.ill_conditioned_share
    : (total > 0 ? n / total : null);
  const count = total > 0 && Number.isFinite(share)
    ? `${formatInt(n)} of ${formatInt(total)} ${plural(total, 'event')} (${sharePercent(share)})`
    : `${formatInt(n)} ${plural(n, 'event')}`;
  const majority = frame.ill_conditioned_majority
    ? ' Most of the selection is ill-conditioned (judged on D_entry), so the panels show the showers '
      + 'superimposed about the origin rather than separated.'
    : '';
  return `${count} enter closer than ${threshold} mm apart, so `
    + 'their orientation is effectively random: their energy enters ⟨ρ⟩ averaged over '
    + `azimuth and their directions enter R̄′, the Rayleigh p and the dispersion band as noise.${majority}`;
}

/** A share in percent to one decimal, never "100.0%" short of 1 nor "0.0%" above 0. */
function sharePercent(share) {
  const tenths = (100 * share).toFixed(1);
  if (share < 1 && tenths === '100.0') return '99.9%';
  if (share > 0 && tenths === '0.0') return '0.1%';
  return `${tenths}%`;
}

function ensembleAxes(frame) {
  const out = [];
  let anyEnsemble = false;
  for (const key of ['a', 'b']) {
    // The gated block: `frame.ensemble` withholds R̄′ and p below two events,
    // where a resultant length is trivially 1.0 and says nothing.
    const gated = frame.ensemble?.[key] ?? {};
    const axis = frame.axes?.[key] ?? {};
    const n = Number.isFinite(gated.n) ? gated.n : axis.n;
    if (!(n > 0)) continue;
    const name = SHOWER_NAME[key];
    const resultant = gated.resultant_transverse;
    if (n < 2 || !Number.isFinite(resultant)) {
      out.push(`Shower ${name} axis: ${gated.label || 'single event, not an ensemble'} `
        + `(N = ${formatInt(n)}); no dispersion band or interval can be drawn.`);
      continue;
    }
    anyEnsemble = true;
    const p = Number.isFinite(gated.rayleigh_p) ? gated.rayleigh_p.toPrecision(2) : '—';
    const faded = gated.faded
      ? ' (direction not distinguishable from uniform, drawn faded)'
      : '';
    const weak = gated.label ? ` — ${gated.label}` : '';
    out.push(`Shower ${name} ensemble axis: R̄′ = ${resultant.toFixed(3)}, `
      + `Rayleigh p = ${p}, N = ${formatInt(n)}${weak}${faded}.`);
  }
  if (anyEnsemble) out.push(ENSEMBLE_LEGEND);
  return out;
}

/* -------------------------------------------------------------- helpers -- */

/** Millimetres with no decimals and a typographic minus. */
function mm(value) {
  if (!Number.isFinite(value)) return '—';
  const rounded = Math.round(value);
  return rounded < 0 ? `−${Math.abs(rounded)}` : String(rounded);
}

/** A log₁₀ exponent: integers as-is, fractions to two decimals. */
function exponent(value) {
  if (!Number.isFinite(value)) return '—';
  const text = Number.isInteger(value) ? String(value) : value.toFixed(2);
  return text.startsWith('-') ? `−${text.slice(1)}` : text;
}

/**
 * An ordinal for a percentile, decimal-aware: 1 → "1st", 0.1 → "0.1st",
 * 99.9 → "99.9th".
 *
 * A decimal takes the suffix its last digit is read with ("nought point one
 * first"), which is the convention "0.1st percentile" follows. Exported for
 * the on-screen footnotes, so the screen and the figure word it the same way.
 */
export function ordinal(n) {
  if (!Number.isFinite(n)) return '—';
  const text = Number.isInteger(n) ? String(n) : String(Number(n.toFixed(3)));
  const digits = text.replace(/[^0-9]/g, '');
  const last = Number(digits.slice(-1));
  const lastTwo = Number(digits.slice(-2));
  const integral = !text.includes('.');
  if (integral && lastTwo >= 11 && lastTwo <= 13) return `${text}th`;
  switch (last) {
    case 1: return `${text}st`;
    case 2: return `${text}nd`;
    case 3: return `${text}rd`;
    default: return `${text}th`;
  }
}

/** log₁₀ floor of a relative ramp as a power of ten, e.g. 10^−3. */
function floorPower(ratio, fallbackExponent) {
  const exp = Number.isFinite(ratio) && ratio > 0 ? Math.log10(ratio) : fallbackExponent;
  if (!Number.isFinite(exp)) return 'the floor';
  const rounded = Math.round(exp * 10) / 10;
  return `10^${exponent(rounded)}`;
}

function percent(value) {
  return `${(100 * value).toFixed(2)}%`;
}

function plural(n, noun) {
  return Math.round(n) === 1 ? noun : `${noun}s`;
}
