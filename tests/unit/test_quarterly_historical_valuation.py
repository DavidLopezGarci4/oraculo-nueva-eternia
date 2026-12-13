"""
Tests enfocados para las fotos trimestrales de precio medio ponderado ("Quarterly-Weighted"),
continuidad de valoración histórica en figuras escasas (sin ofertas activas),
endpoint individual `/api/products/{id}/valuation-history`, índice por categoría y fusión atómica.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from src.application.services.catalog_consolidation_service import merge_products_atomic
from src.application.services.historical_valuation_service import (
    QUARTERLY_SOURCE_TYPE,
    encode_quarter_month,
    quarter_from_month,
)
from src.application.services.maintenance_service import MaintenanceService
from src.application.services.market_analytics_service import MarketAnalyticsService
from src.application.services.market_intelligence import MarketIntelligenceService
from src.application.services.valuation_service import ValuationService
from src.domain.models import (
    Base,
    CollectionItemModel,
    OfferModel,
    PriceHistoryModel,
    ProductModel,
    ProductMonthlyStatsModel,
    UserModel,
)
from tests.conftest import _TestSession


def _make_memory_session():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _set_fk_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def test_quarterly_snapshot_deduplicates_per_offer_and_survives_purge_without_reverting_to_msrp():
    """
    Verifica:
    1. Deduplicación 1 oferta = 1 voto dentro de un trimestre: una oferta repetida 10 veces
       a 80 EUR no domina 10:1 sobre otra oferta única a 40 EUR (su voto es 1:1 -> media 60 EUR).
    2. Tras la purga de ofertas inactivas (> 180 días) en `MaintenanceService.compact_database`,
       una figura escasa con 0 ofertas activas conserva la foto trimestral sellada, su
       `avg_market_price` histórico (~60 EUR) y su guía de compra `p25_price`, sin degradarse
       al PVP de salida (`retail_price = 19.99`).
    3. `ValuationService` y `MarketIntelligenceService.calculate_ideal_bid` mantienen el valor
       histórico y la guía de compra P25 incluso con 0 ofertas activas.
    """
    SessionLocal = _make_memory_session()
    now = datetime.now(timezone.utc)
    # Trimestre pasado cerrado (> 180 días)
    old_dt = now - timedelta(days=230)
    expected_q_month = encode_quarter_month(quarter_from_month(old_dt.month))

    with SessionLocal() as db:
        user = UserModel(id=1, username="David", email="d@eternia.local", hashed_password="pw", role="admin")
        scarce = ProductModel(
            name="Duplico Origins (Escasa)",
            figure_id="QVAL-DUPLICO-1",
            category="Masters of the Universe",
            sub_category="Origins",
            is_vintage=False,
            retail_price=19.99,
        )
        db.add_all([user, scarce])
        db.flush()

        # Oferta A con 10 registros diarios a 80 EUR
        off_a = OfferModel(
            product_id=scarce.id,
            shop_name="Wallapop",
            price=80.0,
            url="https://wallapop.com/item/duplico-a",
            is_available=False,
            source_type="Peer-to-Peer",
            first_seen_at=old_dt,
            last_seen=old_dt,
        )
        # Oferta B con 1 único registro a 40 EUR
        off_b = OfferModel(
            product_id=scarce.id,
            shop_name="Vinted",
            price=40.0,
            url="https://vinted.es/items/duplico-b",
            is_available=False,
            source_type="Peer-to-Peer",
            first_seen_at=old_dt,
            last_seen=old_dt,
        )
        db.add_all([off_a, off_b])
        db.flush()

        history_rows = [
            PriceHistoryModel(offer_id=off_a.id, price=80.0, recorded_at=old_dt - timedelta(days=i))
            for i in range(10)
        ] + [
            PriceHistoryModel(offer_id=off_b.id, price=40.0, recorded_at=old_dt),
        ]
        db.add_all(history_rows)
        db.add(
            CollectionItemModel(
                owner_id=user.id,
                product_id=scarce.id,
                acquired=True,
                condition="MOC",
                grading=10.0,
                purchase_price=20.0,
            )
        )
        db.commit()
        scarce_id = scarce.id

        # Pasada 1 de compactación: sella foto trimestral y purga ofertas inactivas > 180 días
        stats = MaintenanceService.compact_database(db)
        assert stats["quarterly_snapshots_saved"] >= 1
        assert stats["offers_purged"] == 2

        remaining_offers = db.query(OfferModel).filter(OfferModel.product_id == scarce_id).all()
        assert len(remaining_offers) == 0

        q_row = (
            db.query(ProductMonthlyStatsModel)
            .filter(
                ProductMonthlyStatsModel.product_id == scarce_id,
                ProductMonthlyStatsModel.year == old_dt.year,
                ProductMonthlyStatsModel.month == expected_q_month,
                ProductMonthlyStatsModel.source_type == QUARTERLY_SOURCE_TYPE,
            )
            .one()
        )
        # 1 oferta = 1 voto => media ponderada entre 40 y 80 = 60.0 (NO ~76.4!)
        assert abs(q_row.avg_price - 60.0) <= 0.5
        assert q_row.offers_count == 2
        assert 40.0 <= q_row.p25_price <= 60.0

        db.refresh(scarce)
        # Crítico: sin ofertas activas hoy, NO cae ni a 0.0 ni a retail_price (19.99)
        assert abs(scarce.avg_market_price - 60.0) <= 0.5
        assert scarce.p25_price > 35.0
        assert scarce.avg_market_price > scarce.retail_price * 2

        val_srv = ValuationService(db)
        consolidated = val_srv.get_consolidated_value(scarce, "ES")
        assert abs(consolidated - 60.0) <= 0.5
        col_val = val_srv.get_collection_valuation(user.id, "ES", is_vintage=False)
        assert abs(col_val["total_value"] - 60.0) <= 0.5

        intel = MarketIntelligenceService(db)
        bid = intel.calculate_ideal_bid(scarce_id)
        assert bid["confidence"] == "historical"
        assert bid["ideal_bid"] > 35.0

        # Pasada 2 idempotente: no borra ni degrada la foto trimestral sellada
        MaintenanceService.compact_database(db)
        q_row_after = (
            db.query(ProductMonthlyStatsModel)
            .filter_by(id=q_row.id)
            .one()
        )
        assert q_row_after.offers_count == 2
        assert abs(q_row_after.avg_price - 60.0) <= 0.5


def test_valuation_history_endpoint_and_category_emi_series(client):
    """
    Verifica:
    1. `GET /api/products/{id}/valuation-history` devuelve la serie trimestral, apreciación vs PVP
       y Guía de Compra P25 incluso sin ofertas activas (`valuation_source == "historical_memory"`).
    2. `GET /api/products/{id}/price-history` sigue devolviendo 200 sin fallar cuando hay filas 101..104.
    3. `MarketAnalyticsService.get_market_index` expone `waves_breakdown[*].historical_series` por categoría.
    """
    with _TestSession() as db:
        p = ProductModel(
            name="Webstor Quarterly Test",
            figure_id="QVAL-WEBSTOR-1",
            category="Masters of the Universe",
            sub_category="Origins Wave 3",
            is_vintage=False,
            retail_price=20.0,
            avg_market_price=54.0,
            p25_price=46.0,
        )
        db.add(p)
        db.flush()

        db.add_all([
            ProductMonthlyStatsModel(
                product_id=p.id,
                year=2025,
                month=encode_quarter_month(3),
                source_type=QUARTERLY_SOURCE_TYPE,
                avg_price=40.0,
                median_price=40.0,
                min_price=36.0,
                max_price=45.0,
                std_dev_price=2.0,
                p25_price=37.5,
                p75_price=43.0,
                offers_count=3,
            ),
            ProductMonthlyStatsModel(
                product_id=p.id,
                year=2025,
                month=encode_quarter_month(4),
                source_type=QUARTERLY_SOURCE_TYPE,
                avg_price=56.0,
                median_price=56.0,
                min_price=50.0,
                max_price=62.0,
                std_dev_price=3.0,
                p25_price=51.0,
                p75_price=59.0,
                offers_count=4,
            ),
        ])
        db.commit()
        pid = p.id

        emi = MarketAnalyticsService.get_market_index(period="ALL", user_id=1, db_session=db)
        assert len(emi["historical_series"]) > 0
        wave3 = next((w for w in emi["waves_breakdown"] if w["category"] == "Origins Wave 3"), None)
        assert wave3 is not None
        assert len(wave3.get("historical_series", [])) == len(emi["historical_series"])

    resp = client.get(f"/api/products/{pid}/valuation-history")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["product_id"] == pid
    assert payload["active_offers_count"] == 0
    assert payload["valuation_source"] == "historical_memory"
    assert payload["current_weighted_price"] > 40.0
    assert payload["recommended_buy_price"] > 35.0
    assert payload["appreciation_vs_msrp_pct"] > 50.0
    assert payload["historical_quarters_count"] == 2
    assert any(pt["period_label"] == "2025-T3" for pt in payload["series"])
    assert any(pt["period_label"] == "2025-T4" for pt in payload["series"])

    # Endpoint legado /price-history no debe romper al existir filas month=103/104
    legacy_resp = client.get(f"/api/products/{pid}/price-history")
    assert legacy_resp.status_code == 200


def test_merge_products_atomic_preserves_quarterly_snapshots():
    SessionLocal = _make_memory_session()
    with SessionLocal() as db:
        src = ProductModel(name="Fang Man (Temp)", figure_id="ORIG-Q99", sub_category="Origins", is_vintage=False)
        tgt = ProductModel(name="Fang Man", figure_id="99999", sub_category="Origins", is_vintage=False)
        db.add_all([src, tgt])
        db.flush()

        q_mo = encode_quarter_month(1)
        db.add_all([
            ProductMonthlyStatsModel(
                product_id=src.id,
                year=2026,
                month=q_mo,
                source_type=QUARTERLY_SOURCE_TYPE,
                avg_price=60.0,
                median_price=60.0,
                min_price=55.0,
                max_price=65.0,
                std_dev_price=2.0,
                p25_price=56.0,
                p75_price=64.0,
                offers_count=2,
            ),
            ProductMonthlyStatsModel(
                product_id=tgt.id,
                year=2026,
                month=q_mo,
                source_type=QUARTERLY_SOURCE_TYPE,
                avg_price=50.0,
                median_price=50.0,
                min_price=48.0,
                max_price=52.0,
                std_dev_price=1.0,
                p25_price=49.0,
                p75_price=51.0,
                offers_count=2,
            ),
        ])
        db.commit()

        merge_products_atomic(db, src.id, tgt.id, commit=True)

        merged_q = (
            db.query(ProductMonthlyStatsModel)
            .filter_by(product_id=tgt.id, year=2026, month=q_mo, source_type=QUARTERLY_SOURCE_TYPE)
            .one()
        )
        assert merged_q.offers_count == 4
        assert merged_q.avg_price == 55.0
        assert merged_q.min_price == 48.0
        assert merged_q.max_price == 65.0
