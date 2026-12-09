"""Durable price and dispatch selection; SQL guards/roles are proved separately on PG."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from sbam_api.accounting.models import DispatchPriceRecord, FinancialAccount, UsagePriceVersion
from sbam_api.accounting.repository import CatalogError, DispatchAuthorization, PriceCatalog
from sbam_api.db.base import Base
from sbam_api.db.session import make_engine
from sbam_api.identity.models import Tenant
from sbam_api.metering.identity import Attribution
from sbam_api.metering.pricing import DispatchPriceBinding
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_metering_pricing import ACCOUNT, BINDING, FACT, PRICE

assert FACT.attribution.attempt_id is not None
ATTEMPT = FACT.attribution.attempt_id
assert ATTEMPT is not None
AUTH = DispatchAuthorization(BINDING, FACT.attribution)


def prepare(engine: Engine) -> None:
    with Session(engine) as s:
        s.add(
            Tenant(id=FACT.attribution.tenant_id, name="synthetic", status="ACTIVE", row_version=1)
        )
        s.add(
            FinancialAccount(
                id=ACCOUNT,
                provider="synthetic",
                external_account_ref="account-1",
                verification_sha256="sha256:" + "b" * 64,
            )
        )
        s.commit()


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine(
        "sqlite:///" + str(tmp_path / "price.db"), poolclass=NullPool
    ).execution_options(schema_translate_map={"sbam": None})

    @event.listens_for(engine, "connect")
    def foreign_keys(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]

    names = ("tenants", "financial_accounts", "usage_price_versions", "dispatch_price_bindings")
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["sbam." + n] for n in names])
    prepare(engine)
    yield engine
    engine.dispose()


def test_catalog_t01_historical_publish_replay_and_dispatch_capture(db: Engine) -> None:
    with Session(db) as s:
        catalog = PriceCatalog(s)
        assert catalog.publish(PRICE).fingerprint() == PRICE.fingerprint()
        s.commit()
        assert catalog.publish(PRICE).fingerprint() == PRICE.fingerprint()
        s.commit()
        assert catalog.capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH) == AUTH
        s.commit()
        assert catalog.capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH) == AUTH
        s.commit()
        assert s.scalar(select(func.count()).select_from(UsagePriceVersion)) == 1
        assert s.scalar(select(func.count()).select_from(DispatchPriceRecord)) == 1
        assert catalog.get(PRICE.id).fingerprint() == PRICE.fingerprint()


def test_catalog_t02_same_version_cannot_change_historical_contents(db: Engine) -> None:
    with Session(db) as s:
        PriceCatalog(s).publish(PRICE)
        s.commit()
        with pytest.raises(CatalogError, match="different contents"):
            PriceCatalog(s).publish(replace(PRICE, currency="EUR"))
        s.rollback()
        assert PriceCatalog(s).get(PRICE.id).fingerprint() == PRICE.fingerprint()


def test_catalog_t03_registered_account_and_existing_version_required(db: Engine) -> None:
    with Session(db) as s:
        with pytest.raises(CatalogError, match="not registered"):
            PriceCatalog(s).publish(replace(PRICE, financial_account_id=uuid.uuid4()))
        s.rollback()
        with pytest.raises(CatalogError, match="does not exist"):
            PriceCatalog(s).get(PRICE.id)


@pytest.mark.parametrize(
    "changed",
    [
        replace(BINDING, pricing_at=PRICE.effective_until),
        replace(BINDING, model="wrong-model"),
        replace(BINDING, price_fingerprint="sha256:" + "c" * 64),
    ],
)
def test_catalog_t04_invalid_dispatch_selection_refuses(
    db: Engine, changed: DispatchPriceBinding
) -> None:
    with Session(db) as s:
        PriceCatalog(s).publish(PRICE)
        s.commit()
        with pytest.raises(CatalogError, match="validity"):
            PriceCatalog(s).capture_dispatch(
                ATTEMPT, changed, lambda _: DispatchAuthorization(changed, FACT.attribution)
            )
        s.rollback()
        assert s.scalar(select(func.count()).select_from(DispatchPriceRecord)) == 0


def test_catalog_t05_unknown_or_changed_authority_cannot_capture(db: Engine) -> None:
    with Session(db) as s:
        PriceCatalog(s).publish(PRICE)
        s.commit()
        for authorization in (None, replace(AUTH, binding=replace(BINDING, model="wrong"))):
            with pytest.raises(CatalogError, match="authority"):
                PriceCatalog(s).capture_dispatch(
                    ATTEMPT,
                    BINDING,
                    lambda _, value=authorization: value,  # type: ignore[misc]
                )
        with pytest.raises(CatalogError, match="exact dispatch"):
            PriceCatalog(s).capture_dispatch(uuid.uuid4(), BINDING, lambda _: AUTH)


def test_catalog_t06_same_attempt_changed_binding_or_tenant_conflicts(db: Engine) -> None:
    with Session(db) as s:
        catalog = PriceCatalog(s)
        catalog.publish(PRICE)
        s.commit()
        catalog.capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH)
        s.commit()
        later = replace(BINDING, pricing_at=BINDING.pricing_at + timedelta(microseconds=1))
        with pytest.raises(CatalogError, match="different pricing instant"):
            catalog.capture_dispatch(ATTEMPT, later, lambda _: replace(AUTH, binding=later))
        s.rollback()
        with pytest.raises(CatalogError, match="different immutable"):
            catalog.capture_dispatch(
                ATTEMPT, BINDING, lambda _: replace(AUTH, attribution=Attribution(None))
            )
        s.rollback()
        record = s.get(DispatchPriceRecord, ATTEMPT)
        assert record is not None
        assert record.attribution == [
            str(x) if x is not None else None
            for x in (FACT.attribution.tenant_id, None, None, None, ATTEMPT)
        ]


def test_catalog_t07_dirty_or_prelocked_session_and_callback_sql_refuse(db: Engine) -> None:
    with Session(db) as s:
        s.add(
            FinancialAccount(
                provider="x", external_account_ref="y", verification_sha256="sha256:" + "a" * 64
            )
        )
        with pytest.raises(CatalogError, match="clean dedicated"):
            PriceCatalog(s).publish(PRICE)
        s.rollback()
        s.scalar(select(FinancialAccount.id))
        with pytest.raises(CatalogError, match="fresh transaction"):
            PriceCatalog(s).capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH)
        s.rollback()

        def authority(_: uuid.UUID) -> DispatchAuthorization:
            s.scalar(select(FinancialAccount.id))
            return AUTH

        with pytest.raises(CatalogError, match="must not use"):
            PriceCatalog(s).capture_dispatch(ATTEMPT, BINDING, authority)


def test_catalog_t08_corrupt_stored_payload_or_projection_refuses(db: Engine) -> None:
    with Session(db) as s:
        catalog = PriceCatalog(s)
        catalog.publish(PRICE)
        s.commit()
        row = s.get(UsagePriceVersion, PRICE.id)
        assert row is not None
        row.currency = "EUR"
        s.commit()
        with pytest.raises(CatalogError, match="inconsistent"):
            catalog.get(PRICE.id)
        row.currency = "USD"
        row.payload = {**PRICE.canonical_payload(), "rules": []}
        s.commit()
        with pytest.raises(CatalogError, match="malformed"):
            catalog.get(PRICE.id)
