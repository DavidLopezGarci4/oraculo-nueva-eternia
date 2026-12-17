"""
Tests unitarios (offline) para:
- Paso 1: OciRetailSchedulerService (Fantasia Personajes 1x/día desde OCI)
- Paso 2: Extensión Chrome multitienda y actualización de precios en POST /api/wallapop/import
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import EXTENSION_KEY


def test_oci_scheduler_activation_and_blackout_windows(monkeypatch):
    from src.application.services.oci_retail_scheduler import OciRetailSchedulerService, settings

    scheduler = OciRetailSchedulerService()

    monkeypatch.setattr(settings, "OCI_FANTASIA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(settings, "OCI_FANTASIA_SCHEDULER_FORCE", False)
    monkeypatch.setattr(settings, "ENV", "development")
    assert scheduler.should_activate() is False

    monkeypatch.setattr(settings, "ENV", "production")
    assert scheduler.should_activate() is True

    monkeypatch.setattr(settings, "OCI_FANTASIA_SCHEDULER_ENABLED", False)
    assert scheduler.should_activate() is False

    monkeypatch.setattr(settings, "OCI_FANTASIA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "OCI_FANTASIA_SCHEDULER_FORCE", True)
    assert scheduler.should_activate() is True

    # Ventanas Daily Scan: 01:50-02:35 UTC y 14:20-15:05 UTC
    assert scheduler._is_daily_scan_blackout(datetime(2026, 12, 17, 1, 55, tzinfo=timezone.utc)) is True
    assert scheduler._is_daily_scan_blackout(datetime(2026, 12, 17, 2, 20, tzinfo=timezone.utc)) is True
    assert scheduler._is_daily_scan_blackout(datetime(2026, 12, 17, 14, 30, tzinfo=timezone.utc)) is True
    assert scheduler._is_daily_scan_blackout(datetime(2026, 12, 17, 15, 2, tzinfo=timezone.utc)) is True
    assert scheduler._is_daily_scan_blackout(datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc)) is False


@pytest.mark.asyncio
async def test_oci_scheduler_run_once_happy_blocked_and_cooldown(client):
    from src.application.services.oci_retail_scheduler import (
        FANTASIA_SPIDER_NAME,
        OciRetailSchedulerService,
        SessionCloud,
    )
    from src.domain.models import PendingMatchModel, ScraperExecutionLogModel, ScraperStatusModel
    from src.infrastructure.scrapers.base import ScrapedOffer

    scheduler = OciRetailSchedulerService()
    test_url = "https://fantasiapersonajes.es/test-oci-scheduler-man-at-arms"

    try:
        # 1. Happy path: 1 oferta nueva -> Purgatorio + Log oci_scheduled + Cooldown < 20h
        offer = ScrapedOffer(
            product_name="Masters of the Universe Origins Man-At-Arms",
            price=19.95,
            url=test_url,
            shop_name=FANTASIA_SPIDER_NAME,
            image_url=None,
            is_available=True,
        )

        with patch("src.infrastructure.scrapers.fantasia_scraper.FantasiaScraper.search", new_callable=AsyncMock, return_value=[offer]):
            res_ok = await scheduler.run_fantasia_once()

        assert res_ok["status"] == "success"
        assert res_ok["items_found"] == 1

        elapsed = scheduler._hours_since_last_success_sync()
        assert elapsed is not None and elapsed < 1.0

        with SessionCloud() as db:
            st = db.query(ScraperStatusModel).filter(ScraperStatusModel.spider_name == FANTASIA_SPIDER_NAME).first()
            assert st is not None
            assert st.status == "completed"
            assert st.items_scraped == 1

            log = (
                db.query(ScraperExecutionLogModel)
                .filter(
                    ScraperExecutionLogModel.spider_name == FANTASIA_SPIDER_NAME,
                    ScraperExecutionLogModel.trigger_type == "oci_scheduled",
                )
                .order_by(ScraperExecutionLogModel.id.desc())
                .first()
            )
            assert log is not None
            assert log.status == "success"
            assert log.items_found == 1

        # 2. Blocked path: marca status='blocked' sin desactivar ofertas
        class _BlockedFantasia:
            def __init__(self):
                self.blocked = True
                self.log_callback = None

            async def search(self, query="auto"):
                self.blocked = True
                return []

        with patch("src.infrastructure.scrapers.fantasia_scraper.FantasiaScraper", _BlockedFantasia):
            res_blk = await scheduler.run_fantasia_once()

        assert res_blk["status"] == "blocked"
        assert res_blk["items_found"] == 0

        with SessionCloud() as db:
            st = db.query(ScraperStatusModel).filter(ScraperStatusModel.spider_name == FANTASIA_SPIDER_NAME).first()
            assert st.status == "blocked"
    finally:
        with SessionCloud() as db:
            db.query(PendingMatchModel).filter(PendingMatchModel.url == test_url).delete(synchronize_session=False)
            db.query(ScraperExecutionLogModel).filter(
                ScraperExecutionLogModel.spider_name == FANTASIA_SPIDER_NAME,
                ScraperExecutionLogModel.trigger_type == "oci_scheduled",
            ).delete(synchronize_session=False)
            db.commit()


def test_extension_import_multistore_price_updates_and_vintage_guard(client):
    from src.domain.models import (
        BlackcludedItemModel,
        OfferHistoryModel,
        OfferModel,
        PendingMatchModel,
        PriceHistoryModel,
        ProductModel,
    )
    from src.interfaces.api.routers.users import SessionCloud

    headers = {"X-Extension-Key": EXTENSION_KEY}
    urls = {
        "smyths": "https://www.smythstoys.com/de/de-de/p/ext-test-101",
        "ebay": "https://www.ebay.es/itm/909090909090",
        "fantasia": "https://fantasiapersonajes.es/ext-test-he-man",
        "vinted": "https://www.vinted.es/items/80808080-skeletor-origins",
        "wallapop": "https://es.wallapop.com/item/ext-test-trap-jaw-1",
        "vintage_title": "https://www.ebay.es/itm/198419841984",
        "vintage_url": "https://www.smythstoys.com/de/de-de/p/vintage-1985-figure",
        "linked_offer": "https://www.smythstoys.com/de/de-de/p/ext-linked-202",
    }

    created_product_id = None
    try:
        # Crear un producto y oferta vinculada previa para validar actualización de precio + histórico
        with SessionCloud() as db:
            prod = ProductModel(name="He-Man Ext Test", category="Origins", is_vintage=False)
            db.add(prod)
            db.flush()
            created_product_id = prod.id

            linked = OfferModel(
                product_id=prod.id,
                shop_name="SmythsToys",
                price=24.99,
                currency="EUR",
                url=urls["linked_offer"],
                is_available=True,
                source_type="Retail",
                sale_type="Retail",
            )
            db.add(linked)
            db.commit()

        # 1. Importación multitienda inicial (5 nuevas + 2 vintage filtradas)
        resp1 = client.post(
            "/api/wallapop/import",
            headers=headers,
            json={
                "products": [
                    {
                        "title": "Masters of the Universe Origins He-Man",
                        "price": 19.99,
                        "url": f"{urls['smyths']}?ref=nav",
                        "shop_name": "SmythsToys",
                        "is_available": True,
                    },
                    {
                        "title": "Masters of the Universe Origins Skeletor",
                        "price": 27.50,
                        "url": f"{urls['ebay']}?hash=abc",
                        "imageUrl": None,
                        "shop_name": "Ebay.es",
                    },
                    {
                        "title": "Masters of the Universe Origins Teela",
                        "price": 21.00,
                        "url": urls["fantasia"],
                        "shop_name": "Fantasia Personajes",
                        "is_available": False,
                    },
                    {
                        "title": "Skeletor MOTU Origins",
                        "price": 16.00,
                        "url": urls["vinted"],
                        "shop_name": "Vinted",
                    },
                    {
                        "title": "Trap Jaw MOTU Origins",
                        "price": 18.00,
                        "url": urls["wallapop"],
                    },
                    {
                        "title": "He-Man Vintage 1984 Mattel",
                        "price": 90.00,
                        "url": urls["vintage_title"],
                        "shop_name": "Ebay.es",
                    },
                    {
                        "title": "He-Man Origins Mattel",
                        "price": 20.00,
                        "url": urls["vintage_url"],
                        "shop_name": "SmythsToys",
                    },
                ]
            },
        )
        assert resp1.status_code == 200, resp1.text
        data1 = resp1.json()
        assert data1["imported"] == 5
        assert data1["price_updated"] == 0
        assert data1["skipped_irrelevant"] == 2

        with SessionCloud() as db:
            pm_rows = {
                r.url: r
                for r in db.query(PendingMatchModel).filter(
                    PendingMatchModel.url.in_([urls["smyths"], urls["ebay"], urls["fantasia"], urls["vinted"], urls["wallapop"]])
                ).all()
            }
            assert pm_rows[urls["smyths"]].shop_name == "SmythsToys"
            assert pm_rows[urls["smyths"]].source_type == "Retail"
            assert pm_rows[urls["ebay"]].shop_name == "Ebay.es"
            assert pm_rows[urls["ebay"]].source_type == "Peer-to-Peer"
            assert pm_rows[urls["ebay"]].image_url is None
            assert pm_rows[urls["fantasia"]].shop_name == "Fantasia Personajes"
            assert pm_rows[urls["fantasia"]].source_type == "Retail"
            assert pm_rows[urls["vinted"]].shop_name == "Vinted"
            assert pm_rows[urls["wallapop"]].shop_name == "Wallapop"
            assert pm_rows[urls["wallapop"]].scraped_name.startswith("[Wallapop] ")

        # 2. Reenvío con cambio de precio sobre oferta vinculada + item en Purgatorio
        resp2 = client.post(
            "/api/wallapop/import",
            headers=headers,
            json={
                "products": [
                    {
                        "title": "Masters of the Universe Origins He-Man",
                        "price": 17.99,
                        "url": urls["linked_offer"],
                        "shop_name": "SmythsToys",
                        "is_available": False,
                    },
                    {
                        "title": "Masters of the Universe Origins Skeletor",
                        "price": 23.00,
                        "url": urls["ebay"],
                        "shop_name": "Ebay.es",
                    },
                ]
            },
        )
        assert resp2.status_code == 200, resp2.text
        data2 = resp2.json()
        assert data2["imported"] == 0
        assert data2["price_updated"] == 2

        with SessionCloud() as db:
            linked_after = db.query(OfferModel).filter(OfferModel.url == urls["linked_offer"]).first()
            assert linked_after.price == 17.99
            assert linked_after.is_available is False
            ph_rows = db.query(PriceHistoryModel).filter(PriceHistoryModel.offer_id == linked_after.id).all()
            assert len(ph_rows) == 1
            assert ph_rows[0].price == 17.99

            pm_ebay = db.query(PendingMatchModel).filter(PendingMatchModel.url == urls["ebay"]).first()
            assert pm_ebay.price == 23.00
    finally:
        with SessionCloud() as db:
            all_urls = list(urls.values())
            db.query(PendingMatchModel).filter(PendingMatchModel.url.in_(all_urls)).delete(synchronize_session=False)
            db.query(BlackcludedItemModel).filter(BlackcludedItemModel.url.in_(all_urls)).delete(synchronize_session=False)
            db.query(OfferHistoryModel).filter(OfferHistoryModel.offer_url.in_(all_urls)).delete(synchronize_session=False)
            linked_row = db.query(OfferModel).filter(OfferModel.url == urls["linked_offer"]).first()
            if linked_row:
                db.query(PriceHistoryModel).filter(PriceHistoryModel.offer_id == linked_row.id).delete(synchronize_session=False)
                db.delete(linked_row)
            if created_product_id is not None:
                db.query(ProductModel).filter(ProductModel.id == created_product_id).delete(synchronize_session=False)
            db.commit()


def test_chrome_extension_manifest_multistore_permissions():
    manifest_path = Path(__file__).resolve().parents[2] / "chrome-extension" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["version"] == "1.1.0"
    required_patterns = {
        "https://*.wallapop.com/*",
        "https://*.vinted.es/*",
        "https://*.ebay.es/*",
        "https://*.smythstoys.com/*",
        "https://*.fantasiapersonajes.es/*",
    }
    assert required_patterns.issubset(set(manifest["host_permissions"]))
    assert required_patterns.issubset(set(manifest["content_scripts"][0]["matches"]))
