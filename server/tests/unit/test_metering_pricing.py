"""Historical estimate contracts; no provider, SQL or billing activation."""

import uuid
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_UP, Decimal, Inexact, Rounded, localcontext
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sbam_api.metering.identity import Attribution, Measurement, Observation, PhysicalEventKey
from sbam_api.metering.pricing import (
    DispatchPriceBinding,
    PriceRule,
    PriceVersion,
    quote_usage,
)

START = datetime(2026, 1, 1, tzinfo=UTC)
WHEN = START + timedelta(seconds=1)
END = START + timedelta(days=365)
ACCOUNT = uuid.UUID(int=1)
PRICE_ID = uuid.UUID(int=2)
FACT = Observation(
    PhysicalEventKey(uuid.UUID(int=3), "account-lifetime", "request-1"),
    Attribution(uuid.UUID(int=4), attempt_id=uuid.UUID(int=5)),
    (
        Measurement("input/v1", "token", Decimal(100)),
        Measurement("cache-read/v1", "token", Decimal(30)),
        Measurement("output/v1", "token", Decimal(20)),
        Measurement("reasoning/v1", "token", Decimal(5)),
    ),
)
PRICE = PriceVersion(
    PRICE_ID,
    ACCOUNT,
    "provider/model-version",
    "USD",
    START,
    END,
    "sha256:" + "a" * 64,
    (
        PriceRule("input/v1", "token", Decimal("0.000002"), ("cache-read/v1",)),
        PriceRule("cache-read/v1", "token", Decimal("0.000001")),
        PriceRule("output/v1", "token", Decimal("0.000004"), ("reasoning/v1",)),
        PriceRule("reasoning/v1", "token", Decimal("0.000004")),
    ),
)
BINDING = DispatchPriceBinding(PRICE_ID, PRICE.fingerprint(), ACCOUNT, PRICE.model, WHEN)


def bind(price: PriceVersion, when: datetime = WHEN) -> DispatchPriceBinding:
    return DispatchPriceBinding(
        price.id, price.fingerprint(), price.financial_account_id, price.model, when
    )


def test_price_t01_subset_categories_charged_once_with_lineage() -> None:
    estimate = quote_usage(FACT, PRICE, BINDING)
    assert estimate.amount == Decimal("0.000250000000")
    assert {line.meter_version: line.exclusive_quantity for line in estimate.lines} == {
        "input/v1": Decimal(70),
        "cache-read/v1": Decimal(30),
        "output/v1": Decimal(15),
        "reasoning/v1": Decimal(5),
    }
    assert sum(line.exact_amount for line in estimate.lines) == estimate.amount
    assert estimate.observation_fingerprint == FACT.fingerprint()
    assert estimate.physical_event_digest == FACT.key.digest()
    assert estimate.binding == BINDING
    assert estimate.currency == "USD"
    with pytest.raises(FrozenInstanceError):
        estimate.amount = Decimal(0)  # type: ignore[misc]


def test_price_t02_canonical_order_scale_timezone_and_context_independence() -> None:
    rules = tuple(
        replace(rule, rate_amount=Decimal(str(rule.rate_amount) + "0"))
        for rule in reversed(PRICE.rules)
    )
    price = replace(
        PRICE, rules=rules, effective_from=START.astimezone(timezone(timedelta(hours=5)))
    )
    assert price.fingerprint() == PRICE.fingerprint()
    expected = quote_usage(FACT, PRICE, BINDING)
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.rounding = ROUND_UP
        ctx.traps[Inexact] = True
        ctx.traps[Rounded] = True
        observed = quote_usage(
            replace(FACT, measurements=tuple(reversed(FACT.measurements))), price, BINDING
        )
    assert observed == expected
    assert observed.fingerprint() == expected.fingerprint()
    payload = price.canonical_payload()
    payload["currency"] = "EUR"
    assert price.fingerprint() == PRICE.fingerprint()


@pytest.mark.parametrize(
    "changed",
    [
        {"id": uuid.UUID(int=8)},
        {"financial_account_id": uuid.UUID(int=8)},
        {"model": "other-model"},
        {"currency": "EUR"},
        {"effective_until": END + timedelta(seconds=1)},
        {"source_sha256": "sha256:" + "b" * 64},
        {"rules": (replace(PRICE.rules[0], rate_amount=Decimal("0.000003")), *PRICE.rules[1:])},
    ],
)
def test_price_t03_same_id_or_mutated_history_cannot_reprice_dispatch(
    changed: dict[str, object],
) -> None:
    price = replace(PRICE, **changed)  # type: ignore[arg-type]
    assert price.fingerprint() != PRICE.fingerprint()
    with pytest.raises(ValueError, match="exact price"):
        quote_usage(FACT, price, BINDING)


@pytest.mark.parametrize(
    "field,value",
    [
        ("price_version_id", uuid.UUID(int=9)),
        ("financial_account_id", uuid.UUID(int=9)),
        ("model", "other"),
        ("price_fingerprint", "sha256:" + "b" * 64),
    ],
)
def test_price_t04_dispatch_identity_mismatch(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="exact price"):
        quote_usage(FACT, PRICE, replace(BINDING, **{field: value}))  # type: ignore[arg-type]


def test_price_t05_frozen_start_instant_half_open_validity() -> None:
    # Completion/receipt may happen after expiration; never substitute that clock for dispatch.
    late = replace(FACT, source_observed_at=END + timedelta(days=30))
    assert quote_usage(late, PRICE, bind(PRICE, START)).amount == Decimal("0.00025")
    for instant in (START - timedelta(microseconds=1), END):
        with pytest.raises(ValueError, match="outside"):
            quote_usage(FACT, PRICE, bind(PRICE, instant))
    assert quote_usage(FACT, PRICE, bind(PRICE, END - timedelta(microseconds=1)))


@pytest.mark.parametrize(
    "quality,quantity,semantics",
    [
        ("UNKNOWN", None, "DELTA"),
        ("INCOMPLETE", None, "DELTA"),
        ("INCOMPLETE", Decimal(0), "DELTA"),
        ("REPORTED", Decimal(0), "GAUGE"),
        ("REPORTED", Decimal(0), "CUMULATIVE"),
    ],
)
def test_price_t06_unknown_incomplete_or_nondelta_never_becomes_free(
    quality: str,
    quantity: Decimal | None,
    semantics: str,
) -> None:
    changed = replace(FACT.measurements[0], quantity=quantity, quality=quality, semantics=semantics)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="complete same-unit"):
        quote_usage(replace(FACT, measurements=(changed, *FACT.measurements[1:])), PRICE, BINDING)


def test_price_t07_missing_extra_and_unit_mismatch_refuse() -> None:
    for measures in (
        FACT.measurements[1:],
        (*FACT.measurements, Measurement("tools/v1", "call", Decimal(1))),
    ):
        with pytest.raises(ValueError, match="exactly one"):
            quote_usage(replace(FACT, measurements=measures), PRICE, BINDING)
    with pytest.raises(ValueError, match="same-unit"):
        quote_usage(
            replace(
                FACT,
                measurements=(replace(FACT.measurements[0], unit="byte"), *FACT.measurements[1:]),
            ),
            PRICE,
            BINDING,
        )


@pytest.mark.parametrize(
    "rules",
    [
        (PriceRule("x", "token", Decimal(1), ("missing",)),),
        (PriceRule("x", "token", Decimal(1), ("x",)),),
        (PriceRule("x", "token", Decimal(1), ("y",)), PriceRule("y", "byte", Decimal(1))),
        (
            PriceRule("x", "token", Decimal(1), ("y",)),
            PriceRule("y", "token", Decimal(1), ("z",)),
            PriceRule("z", "token", Decimal(1)),
        ),
        (
            PriceRule("x", "token", Decimal(1), ("z",)),
            PriceRule("y", "token", Decimal(1), ("z",)),
            PriceRule("z", "token", Decimal(1)),
        ),
        (PRICE.rules[0], PRICE.rules[0]),
    ],
)
def test_price_t08_invalid_category_graph_refuses(rules: tuple[PriceRule, ...]) -> None:
    with pytest.raises(ValueError):
        replace(PRICE, rules=rules)


def test_price_t09_subsets_cannot_exceed_inclusive_total() -> None:
    measurements = (replace(FACT.measurements[0], quantity=Decimal(29)), *FACT.measurements[1:])
    with pytest.raises(ValueError, match="exceed"):
        quote_usage(replace(FACT, measurements=measurements), PRICE, BINDING)


@pytest.mark.parametrize(
    "rate",
    [
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal(-1),
        Decimal("1e-13"),
        Decimal("1e16"),
        Decimal("1e1000000000"),
        0.1,
    ],
)
def test_price_t10_invalid_rates_do_not_round_or_expand(rate: Decimal) -> None:
    with pytest.raises(ValueError):
        PriceRule("x", "token", rate)


@pytest.mark.parametrize("currency", ["usd", "US", "USD\n", " U$D", "EURO"])
def test_price_t11_exact_currency_and_aware_intervals(currency: str) -> None:
    with pytest.raises(ValueError):
        replace(PRICE, currency=currency)


def test_price_t12_invalid_immutable_and_instant_inputs() -> None:
    changes: tuple[dict[str, object], ...] = (
        {"effective_until": START},
        {"effective_from": START.replace(tzinfo=None)},
        {"source_sha256": "not-a-proof"},
        {"rules": []},
        {"id": uuid.UUID(int=0)},
    )
    for change in changes:
        with pytest.raises(ValueError):
            replace(PRICE, **change)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        replace(BINDING, pricing_at=WHEN.replace(tzinfo=None))
    with pytest.raises(ValueError):
        PriceRule("x", "token", Decimal(1), ("y", "y"))


def scalar(quantity: Decimal, rate: Decimal) -> Decimal:
    fact = replace(FACT, measurements=(Measurement("compute/v1", "second", quantity),))
    price = replace(PRICE, rules=(PriceRule("compute/v1", "second", rate),))
    return quote_usage(fact, price, bind(price)).amount


@pytest.mark.parametrize(
    "quantity,expected",
    [("0.5", "0"), ("1.5", "0.000000000002"), ("2.5", "0.000000000002"), ("3.5", "0.000000000004")],
)
def test_price_t13_half_even_rounds_once(quantity: str, expected: str) -> None:
    assert scalar(Decimal(quantity), Decimal("1e-12")) == Decimal(expected)
    # Two independently rounded halves would incorrectly produce zero.
    fact = replace(
        FACT,
        measurements=(
            Measurement("a", "unit", Decimal("0.5")),
            Measurement("b", "unit", Decimal("0.5")),
        ),
    )
    price = replace(
        PRICE,
        rules=(PriceRule("a", "unit", Decimal("1e-12")), PriceRule("b", "unit", Decimal("1e-12"))),
    )
    assert quote_usage(fact, price, bind(price)).amount == Decimal("1e-12")


def test_price_t14_zero_explicit_free_category_and_overflow() -> None:
    assert scalar(Decimal("9999999999999999999.999999999"), Decimal(0)) == 0
    assert scalar(Decimal(1), Decimal("9999999999999999.999999999999")) == Decimal(
        "9999999999999999.999999999999"
    )
    with pytest.raises(ValueError, match="exceeds"):
        scalar(Decimal(2), Decimal("9999999999999999.999999999999"))
    assert scalar(Decimal("0e-1000000000"), Decimal("0e1000000000")) == 0


@given(st.integers(0, 10**20), st.integers(0, 10**20))
def test_price_t15_exact_integer_and_fraction_oracle(quantity: int, rate: int) -> None:
    q = Decimal((0, tuple(int(d) for d in str(quantity)), -9))
    r = Decimal((0, tuple(int(d) for d in str(rate)), -12))
    exact = Fraction(quantity * rate, 10**9)
    rounded = round(exact)  # Fraction.__round__ uses exact half-even integer arithmetic.
    if rounded >= 10**28:
        with pytest.raises(ValueError, match="exceeds"):
            scalar(q, r)
    else:
        assert scalar(q, r) == Decimal((0, tuple(int(d) for d in str(rounded)), -12))


def test_price_t16_quote_identity_binds_source_attribution_and_dispatch_time() -> None:
    original = quote_usage(FACT, PRICE, BINDING)
    variants = [
        quote_usage(replace(FACT, attribution=Attribution(uuid.UUID(int=9))), PRICE, BINDING),
        quote_usage(replace(FACT, key=replace(FACT.key, revision=1)), PRICE, BINDING),
        quote_usage(FACT, PRICE, replace(BINDING, pricing_at=WHEN + timedelta(seconds=1))),
    ]
    assert all(value.amount == original.amount for value in variants)
    assert len({original.fingerprint(), *(value.fingerprint() for value in variants)}) == 4


@pytest.mark.parametrize("denominator", [0, -1, True, 1.5, 10**18 + 1])
def test_price_t17_invalid_rate_denominators(denominator: int) -> None:
    with pytest.raises(ValueError, match="denominator"):
        replace(PRICE.rules[0], units_per_rate=denominator)


def test_price_t18_exact_non_decimal_and_per_million_rates() -> None:
    fact = replace(FACT, measurements=(Measurement("storage/v1", "byte", Decimal(1)),))
    price = replace(
        PRICE, rules=(PriceRule("storage/v1", "byte", Decimal(1), units_per_rate=2**30),)
    )
    estimate = quote_usage(fact, price, bind(price))
    assert estimate.lines[0].exact_amount == Fraction(1, 2**30)
    assert estimate.amount == Decimal("0.000000000931")
    million = replace(price, rules=(replace(price.rules[0], units_per_rate=10**6),))
    assert quote_usage(fact, million, bind(million)).amount == Decimal("0.000001")
    # Denominator is part of history, not mutable presentation metadata.
    with pytest.raises(ValueError, match="exact price"):
        quote_usage(fact, million, bind(price))


@given(st.integers(0, 10**20), st.integers(0, 10**20), st.integers(1, 10**18))
def test_price_t19_rational_rate_oracle(quantity: int, rate: int, denominator: int) -> None:
    q = Decimal((0, tuple(int(d) for d in str(quantity)), -9))
    r = Decimal((0, tuple(int(d) for d in str(rate)), -12))
    fact = replace(FACT, measurements=(Measurement("x", "unit", q),))
    price = replace(PRICE, rules=(PriceRule("x", "unit", r, units_per_rate=denominator),))
    expected = round(Fraction(quantity * rate, 10**9 * denominator))
    if expected >= 10**28:
        with pytest.raises(ValueError, match="exceeds"):
            quote_usage(fact, price, bind(price))
    else:
        actual = quote_usage(fact, price, bind(price))
        assert actual.amount == Decimal((0, tuple(int(d) for d in str(expected)), -12))
        assert actual.lines[0].exact_amount == Fraction(quantity * rate, 10**21 * denominator)


@pytest.mark.parametrize("denominator", [2**53 - 1, 2**53, 2**53 + 1, 10**18])
def test_price_t20_large_denominator_canonical_identity(denominator: int) -> None:
    price = replace(PRICE, rules=(PriceRule("x", "unit", Decimal(1), units_per_rate=denominator),))
    fact = replace(FACT, measurements=(Measurement("x", "unit", Decimal(1)),))
    assert price.canonical_payload()["rules"][0][3] == str(denominator)
    result = quote_usage(fact, price, bind(price))
    assert result.lines[0].exact_amount == Fraction(1, denominator)
    assert result.fingerprint().startswith("sha256:")
