"""Choose between the exact projection table and its sampled companion.

The honest position on latency: a cold projection query over 22.5 million rows
cannot be answered in under 100 ms. The floor is decompressing and hashing a few
hundred megabytes, and no amount of DuckDB tuning moves it.

What *can* be delivered is a sub-100 ms interactive feel, by serving a fixed
sample while a slider is being dragged and swapping in the exact result when it
is released. Every aggregate the projection query computes is a sum, and a
sample in which each hit is kept independently with probability ``p`` is an
unbiased estimator of a sum once scaled by ``1/p``, so the preview is a genuine
statistical estimate rather than a crop of the data. Its relative error on a
cell holding ``k`` hits is about ``1 / sqrt(p * k)``: a fraction of a percent
in the bright cells that carry the structure, and below the 8-bit quantisation
step everywhere else.

The sample is a hash of each hit's key (``ingest/derive_proj.build_sample``),
so it is the same across ingests, and its share ``p = min(0.10, cap / n_hits)``
is stored on the experiment's record: every table up to ``cap / 0.10`` hits
keeps 10%, a larger one about ``cap`` rows. :func:`decide` returns that share
as a percent, which is the scale every reader applies (``100 / percent``). A
record written before the hash sample carries no share; its ``_s10`` is the
legacy 10% Bernoulli sample, and the passed ``sample_percent`` (10) applies.

Every payload produced from the sample is marked ``exact: false`` so the
interface can say so rather than quietly showing an estimate.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..db.registry import ExperimentRecord
from ..text import typographic

#: Below this row count the exact scan is already fast enough that sampling
#: would add inaccuracy for no perceptible gain.
SAMPLE_THRESHOLD_ROWS = 2_000_000


@dataclass(frozen=True)
class SamplingDecision:
    sampled: bool
    reason: str
    percent: float


def decide(
    record: ExperimentRecord,
    preview: bool,
    sample_percent: float,
    cap_rows: int | None = None,
) -> SamplingDecision:
    """Whether to serve this request from the sampled table, and at which percent.

    The percent is the experiment's own stored share when its record carries
    one, and ``sample_percent`` (the legacy 10%) otherwise, so every reader's
    ``100 / percent`` scale matches the table it reads. ``cap_rows`` (the
    service's ``preview_cap_rows``) is only for the notice: it names the cap of
    a 10% sample, which the record cannot.
    """
    if not preview:
        return SamplingDecision(False, "Exact scan requested.", 100.0)
    if not record.has_sample:
        return SamplingDecision(
            False, "No sampled companion table exists for this experiment.", 100.0
        )
    if record.n_hits < SAMPLE_THRESHOLD_ROWS:
        return SamplingDecision(
            False,
            f"Experiment holds {record.n_hits:,} rows, below the "
            f"{SAMPLE_THRESHOLD_ROWS:,}-row threshold where preview sampling "
            "becomes worthwhile.",
            100.0,
        )
    if record.sample_fraction is not None and record.sample_fraction > 0:
        percent = 100.0 * record.sample_fraction
        return SamplingDecision(True, _reason(record, percent, cap_rows), percent)
    return SamplingDecision(
        True,
        f"Drag preview served from a {sample_percent:g}% unbiased sample; "
        "release the slider for the exact result.",
        sample_percent,
    )


#: The largest share a preview sample keeps (``derive_proj.PREVIEW_MAX_FRACTION``,
#: repeated here so the query side does not import the ingest package).
_MAX_PERCENT = 10.0


def percent_text(percent: float) -> str:
    """A share for a sentence: two significant digits below 10%, so 0.45% is not printed as 0%.

    ``g`` turns to an exponent only below 10^-4 %, a table of more than 10^13
    hits at the default cap; ``typographic`` sets its sign if it ever does.
    """
    return f"{percent:.0f}" if percent >= 10.0 else f"{percent:.2g}"


def _reason(record: ExperimentRecord, percent: float, cap_rows: int | None) -> str:
    """The preview notice: how many hits the sample holds, its share, and the cap.

    When the share is below 10% the cap bound it, and the cap is the sample's
    expected size, ``p * n_hits``, read from the record itself. At 10% the cap
    did not bind and only the passed ``cap_rows`` can name it, provided the
    sample is within it: a cap lowered after the ingest did not build this
    sample, and naming it would misdescribe the table.
    """
    rows = round(record.sample_fraction * record.n_hits)
    share = f"{percent_text(percent)}% of the table"
    if percent < _MAX_PERCENT - 1e-9:
        cap = f"cap {rows:,} hits"
    elif cap_rows is not None and rows <= int(cap_rows):
        cap = f"below the cap of {int(cap_rows):,} hits"
    else:
        cap = "below the hit cap"
    return typographic(
        f"Drag preview served from a fixed sample of about {rows:,} hits ({share}, {cap}); "
        "release the slider for the exact result."
    )
