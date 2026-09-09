"""Deciding whether a run may retire what it did not see.

Retiring a row is a claim: the source no longer lists it. That claim is only
true when the run actually covered the source. Run it after a collection that
reached half the catalogue and it retires the half the run never saw — a
rewrite of the catalogue dressed as housekeeping.

So coverage is measured before anything is retired. If the run touched
materially less than the catalogue holds, nothing is retired and the report
says how far short it fell, because a silent skip would be as bad as a silent
delete.

Pure: it takes counts and returns a decision. The counting and the UPDATE live
in db.repository, and pipeline.flows wires the two together.
"""

from pydantic import BaseModel, ConfigDict, Field

NOTHING = 0
NO_SHORTFALL = 0.0


class Coverage(BaseModel):
    """How much of what the catalogue holds for a source the run touched."""

    model_config = ConfigDict(frozen=True)

    existing: int = Field(ge=0)
    touched: int = Field(ge=0)

    @property
    def shortfall(self) -> float:
        """The share of live rows the run did not reach, on a 0..1 scale."""
        if self.existing == NOTHING:
            return NO_SHORTFALL
        missed = max(self.existing - self.touched, NOTHING)
        return missed / self.existing


class Decision(BaseModel):
    """Whether absence may be acted on, and why not when it may not."""

    model_config = ConfigDict(frozen=True)

    retire: bool
    shortfall: float
    reason: str | None = None


def decide(coverage: Coverage, max_shortfall: float) -> Decision:
    """Whether a run that produced this coverage may retire what it missed.

    An empty catalogue is not a shortfall: there is nothing to retire and
    nothing to protect, so the first run for a source is allowed through rather
    than reported as a failure.
    """
    shortfall = coverage.shortfall
    if coverage.existing == NOTHING:
        return Decision(retire=True, shortfall=shortfall)
    if shortfall > max_shortfall:
        return Decision(
            retire=False,
            shortfall=shortfall,
            reason=(
                f"the run touched {coverage.touched} of {coverage.existing} rows "
                f"({shortfall:.1%} short, tolerance {max_shortfall:.1%}); retiring "
                "the difference would withdraw inventory the run never reached"
            ),
        )
    return Decision(retire=True, shortfall=shortfall)


class AbsenceReport(BaseModel):
    """What one sweep retired for one source, or why it retired nothing."""

    model_config = ConfigDict(frozen=True)

    source: str
    projects: Decision
    units: Decision
    retired_projects: int = NOTHING
    retired_units: int = NOTHING

    @property
    def skipped(self) -> bool:
        return not (self.projects.retire and self.units.retire)
