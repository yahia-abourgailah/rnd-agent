"""Reading a source's published payment terms through declared paths.

Where a portal puts a figure is a property of that portal, not of our
catalogue, so each collector declares the dotted path to each field and this
module does the walking and the coercion. Nawy nests its plan under
`developerPlan`; Property Finder puts the same figure at the top level. Before
this, both paths lived in a SQL expression in the insights API, which meant a
portal renaming a key silently emptied an endpoint.

A field that cannot be read is reported rather than guessed at: `read_terms`
returns the terms it could read alongside the problems it hit, so a caller
keeps the project and logs the field.
"""

from pydantic import BaseModel

from collect.coerce import CoercionError, as_number

_PATH_SEPARATOR = "."

MINIMUM_PERCENT = 0.0
MAXIMUM_PERCENT = 100.0


class PaymentTermsMap(BaseModel):
    """Dotted paths from one source's project record to each payment field.

    A path of None means the source does not publish that field, which is
    missing data rather than a zero.
    """

    down_payment_pct: str | None = None
    installment_years: str | None = None
    monthly_installment: str | None = None


class PaymentTerms(BaseModel):
    """What a source published about how a project is paid for."""

    down_payment_pct: float | None = None
    installment_years: float | None = None
    monthly_installment: float | None = None


class FieldProblem(BaseModel):
    """One field that was present in the record but could not be used."""

    field: str
    path: str
    reason: str


def walk(record: object, path: str) -> object:
    """Follow a dotted path of mapping keys, returning None if any key is absent."""
    current = record
    for key in path.split(_PATH_SEPARATOR):
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def read_terms(
    record: dict, field_map: PaymentTermsMap
) -> tuple[PaymentTerms, list[FieldProblem]]:
    """The payment terms a record publishes, and the fields that were unreadable."""
    values: dict[str, float | None] = {}
    problems: list[FieldProblem] = []

    for field, path in field_map.model_dump().items():
        if path is None:
            values[field] = None
            continue
        try:
            value = as_number(walk(record, path))
        except CoercionError as exc:
            values[field] = None
            problems.append(FieldProblem(field=field, path=path, reason=str(exc)))
            continue
        values[field] = value

    percent = values.get("down_payment_pct")
    if percent is not None and not MINIMUM_PERCENT <= percent <= MAXIMUM_PERCENT:
        values["down_payment_pct"] = None
        problems.append(
            FieldProblem(
                field="down_payment_pct",
                path=field_map.down_payment_pct or "",
                reason=(
                    f"{percent} is outside {MINIMUM_PERCENT}..{MAXIMUM_PERCENT}; "
                    "a down payment is a percentage of the price"
                ),
            )
        )

    return PaymentTerms(**values), problems


NO_TERMS_MAP = PaymentTermsMap()
"""For a source that publishes no payment terms at all."""

