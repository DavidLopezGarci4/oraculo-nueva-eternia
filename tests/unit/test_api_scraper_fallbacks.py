"""
Tests unitarios (offline) para las opciones aditivas de ejecución y API fallback
de los scrapers del Purgatorio (Bixoto, Wallapop, Ebay.es, Fantasia, SmythsToys, Nexus Bridge).
"""
from __future__ import annotations

import gzip
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.conftest import ADMIN_HEADERS


# ─── 1. Bixoto SvelteKit __data.json Fallback ──────────────────────────────────

@pytest.mark.asyncio
async def test_bixoto_sveltekit_json_fallback_prices_ean_vintage_and_null_image(monkeypatch):
    from src.infrastructure.scrapers.bixoto_scraper import BixotoScraper

    monkeypatch.delenv("BIXOTO_FEED_URL", raising=False)
    scraper = BixotoScraper()
    logs: list[str] = []
    scraper.log_callback = logs.append

    # Construir un payload SvelteKit `devalue` realista:
    # node 2 -> data[0] = {"search": 1}, data[1] = {"products": 2}, data[2] = [3, 4, 5]
    devalue_data = [
        {"search": 1},
        {"products": 2},
        [3, 13, 21],
        # Producto 1 (idx 3): válido con imagen e IVA
        {
            "name": 4,
            "slug": 5,
            "price": 6,
            "final_price_with_tax": 7,
            "ean13": 8,
            "in_stock": 9,
            "images": 10,
        },
        "Mattel Masters of the Universe Origins Snake Armor He-Man",
        "mattel-masters-of-the-universe-origins-snake-armor-he-man-b1test1",
        17.02,
        20.59,
        "0194735104222",
        True,
        [11],
        {"url": 12},
        "https://catalog.cdn.bixoto.com/heman.jpg",
        # Producto 2 (idx 13): válido SIN imagen (image_url=None) y sin stock
        {
            "name": 14,
            "slug": 15,
            "price": 16,
            "vat_rate": 17,
            "ean13s": 18,
            "in_stock": 20,
        },
        "Mattel Masters of the Universe Origins Skeletor",
        "mattel-masters-of-the-universe-origins-skeletor-b1test2",
        10.0,
        21.0,
        [19],
        "0194735000001",
        False,
        # Producto 3 (idx 21): Vintage 1984 (debe filtrarse)
        {
            "name": 22,
            "slug": 23,
            "final_price_with_tax": 24,
            "in_stock": 9,
        },
        "Masters of the Universe Skeletor Vintage 1984",
        "masters-skeletor-vintage-1984",
        99.0,
    ]
    payload = {"type": "data", "nodes": [{"type": "skip"}, {"type": "data", "data": []}, {"type": "data", "data": devalue_data}]}

    # HTML vacío de cards genéricas (simula el fallo real de /es/u/games)
    generic_html = '<html><body><div class="product-card"><div class="product-card__name">Liderpapel Cartón</div><a href="/es/p/carton">x</a><div class="price">10,00 €</div></div></body></html>'

    mock_session = MagicMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    mock_session.get = AsyncMock(
        return_value=SimpleNamespace(status_code=200, json=lambda: payload)
    )

    with patch.object(scraper, "_curl_get", new_callable=AsyncMock, return_value=generic_html), \
         patch.object(scraper, "_random_sleep", new_callable=AsyncMock), \
         patch("src.infrastructure.scrapers.bixoto_scraper.AsyncSession", return_value=mock_session):
        offers = await scraper.search("auto")

    assert len(offers) == 2
    by_url = {o.url: o for o in offers}
    u1 = "https://bixoto.com/es/p/mattel-masters-of-the-universe-origins-snake-armor-he-man-b1test1"
    u2 = "https://bixoto.com/es/p/mattel-masters-of-the-universe-origins-skeletor-b1test2"
    assert u1 in by_url
    assert by_url[u1].price == 20.59
    assert by_url[u1].ean == "0194735104222"
    assert by_url[u1].image_url == "https://catalog.cdn.bixoto.com/heman.jpg"
    assert by_url[u1].is_available is True

    assert u2 in by_url
    assert by_url[u2].price == 12.10  # 10.0 * 1.21
    assert by_url[u2].image_url is None
    assert by_url[u2].is_available is False
    assert all("1984" not in o.product_name for o in offers)


# ─── 2. eBay Browse API Oficial (EBAY_ES) ────────────────────────────────────

@pytest.mark.asyncio
async def test_ebay_browse_api_oauth_cache_and_null_image_support():
    from src.infrastructure.scrapers import catalog_api_providers as cap

    cap._EBAY_TOKEN_CACHE.clear()
    token_calls = {"n": 0}

    async def fake_post(url, **kwargs):
        token_calls["n"] += 1
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"access_token": "ebay-token-abc", "expires_in": 7200},
            text="ok",
        )

    async def fake_get(url, **kwargs):
        q = kwargs.get("params", {}).get("q", "")
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "total": 3,
                "itemSummaries": [
                    {
                        "itemId": "v1|111222333444|0",
                        "title": "Masters of the Universe Origins He-Man Mattel",
                        "itemWebUrl": "https://www.ebay.es/itm/111222333444?mkcid=16",
                        "price": {"value": "21.50", "currency": "EUR"},
                        "shippingOptions": [{"shippingCost": {"value": "4.50", "currency": "EUR"}}],
                        "buyingOptions": ["FIXED_PRICE"],
                        # Sin campo image -> image_url=None debe aceptarse
                    },
                    {
                        "itemId": "v1|999888777666|0",
                        "title": "He-Man Vintage 1983 Los Amos del Universo",
                        "itemWebUrl": "https://www.ebay.es/itm/999888777666",
                        "price": {"value": "85.00", "currency": "EUR"},
                    },
                    {
                        "itemId": "v1|555444333222|0",
                        "title": f"Skeletor Cartoon Collection ({q})",
                        "itemWebUrl": "https://www.ebay.es/itm/555444333222?hash=xyz",
                        "price": {"value": "24.00", "currency": "EUR"},
                        "image": {"imageUrl": "https://i.ebayimg.com/skeletor.jpg"},
                        "buyingOptions": ["FIXED_PRICE"],
                    },
                ],
            },
        )

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    fake_client.post = AsyncMock(side_effect=fake_post)
    fake_client.get = AsyncMock(side_effect=fake_get)

    with patch("src.infrastructure.scrapers.catalog_api_providers.httpx.AsyncClient", return_value=fake_client):
        offers = await cap.fetch_ebay_browse_api_offers(
            queries=["masters of the universe origins", "masters del universo origenes"],
            client_id="cid-test",
            client_secret="csec-test",
        )

    assert token_calls["n"] == 1  # Token cacheado entre múltiples consultas
    assert len(offers) == 2
    assert offers[0].url == "https://www.ebay.es/itm/111222333444"
    assert offers[0].price == 21.50
    assert offers[0].shipping_price == 4.50
    assert offers[0].total_price == 26.00
    assert offers[0].image_url is None
    assert offers[1].url == "https://www.ebay.es/itm/555444333222"
    assert offers[1].image_url == "https://i.ebayimg.com/skeletor.jpg"


@pytest.mark.asyncio
async def test_ebay_scraper_falls_back_to_browse_api_when_scraping_blocked(monkeypatch):
    from src.infrastructure.scrapers.ebay_scraper import EbayScraper
    from src.infrastructure.scrapers.base import ScrapedOffer

    monkeypatch.setenv("EBAY_CLIENT_ID", "cid")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "csec")

    scraper = EbayScraper()
    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=MagicMock(status_code=403, text="Forbidden"))
    mock_session.close = AsyncMock()

    mock_pw_page = AsyncMock()
    mock_pw_page.goto = AsyncMock(return_value=MagicMock(status=200))
    mock_pw_page.url = "https://www.ebay.es/splashui/captcha"
    mock_pw_page.content = AsyncMock(return_value="<html>Pardon Our Interruption</html>")
    mock_context = AsyncMock()
    mock_context.new_page = AsyncMock(return_value=mock_pw_page)
    mock_browser = AsyncMock()
    mock_browser.new_context = AsyncMock(return_value=mock_context)
    mock_browser.close = AsyncMock()
    mock_pw = MagicMock()
    mock_pw.chromium.launch = AsyncMock(return_value=mock_browser)
    mock_pw_cm = MagicMock()
    mock_pw_cm.__aenter__ = AsyncMock(return_value=mock_pw)
    mock_pw_cm.__aexit__ = AsyncMock(return_value=False)

    api_offer = ScrapedOffer(
        product_name="Masters of the Universe Origins Trap Jaw",
        price=29.99,
        url="https://www.ebay.es/itm/777888999000",
        shop_name="Ebay.es",
        image_url=None,
        source_type="Peer-to-Peer",
        sale_type="Fixed_P2P",
    )

    with patch("curl_cffi.requests.AsyncSession", return_value=mock_session), \
         patch("playwright.async_api.async_playwright", return_value=mock_pw_cm), \
         patch("asyncio.sleep", new_callable=AsyncMock), \
         patch("src.infrastructure.scrapers.catalog_api_providers.fetch_ebay_browse_api_offers", new_callable=AsyncMock, return_value=[api_offer]):
        res = await scraper.search("auto")

    assert len(res) == 1
    assert res[0].url == "https://www.ebay.es/itm/777888999000"
    assert res[0].image_url is None
    assert scraper.blocked is False


# ─── 3. Product Feed API (XML / Gzipped CSV / JSON) ──────────────────────────

@pytest.mark.asyncio
async def test_product_feed_parses_xml_and_gzipped_csv_allowing_missing_images():
    from src.infrastructure.scrapers.catalog_api_providers import fetch_product_feed_offers

    xml_feed = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:g="http://base.google.com/ns/1.0">
      <channel>
        <item>
          <g:title>Masters of the Universe Origins Man-At-Arms</g:title>
          <g:link>https://fantasiapersonajes.es/man-at-arms</g:link>
          <g:price>22.95 EUR</g:price>
          <g:sale_price>18.50 EUR</g:sale_price>
          <g:gtin>0194735001122</g:gtin>
          <g:availability>in stock</g:availability>
        </item>
        <item>
          <g:title>He-Man Vintage 1982 Original</g:title>
          <g:link>https://fantasiapersonajes.es/vintage-82</g:link>
          <g:price>150.00 EUR</g:price>
        </item>
      </channel>
    </rss>""".encode("utf-8")

    csv_raw = (
        "product_name,aw_deep_link,search_price,ean,in_stock,merchant_image_url\n"
        "Masters of the Universe Origins Skeletor,https://www.smythstoys.com/de/de-de/p/123,19.99,0194735002233,1,\n"
        "Barbie Dreamhouse,https://www.smythstoys.com/de/de-de/p/999,199.00,0194735009999,1,\n"
    ).encode("utf-8")
    csv_gz = gzip.compress(csv_raw)

    fake_client_xml = MagicMock()
    fake_client_xml.__aenter__ = AsyncMock(return_value=fake_client_xml)
    fake_client_xml.__aexit__ = AsyncMock(return_value=False)
    fake_client_xml.get = AsyncMock(
        return_value=SimpleNamespace(status_code=200, headers={}, content=xml_feed)
    )

    with patch("src.infrastructure.scrapers.catalog_api_providers.httpx.AsyncClient", return_value=fake_client_xml):
        xml_offers = await fetch_product_feed_offers(
            "https://fantasiapersonajes.es/feed.xml",
            shop_name="Fantasia Personajes",
        )

    assert len(xml_offers) == 1
    assert xml_offers[0].price == 18.50
    assert xml_offers[0].ean == "0194735001122"
    assert xml_offers[0].image_url is None

    fake_client_csv = MagicMock()
    fake_client_csv.__aenter__ = AsyncMock(return_value=fake_client_csv)
    fake_client_csv.__aexit__ = AsyncMock(return_value=False)
    fake_client_csv.get = AsyncMock(
        return_value=SimpleNamespace(status_code=200, headers={}, content=csv_gz)
    )

    with patch("src.infrastructure.scrapers.catalog_api_providers.httpx.AsyncClient", return_value=fake_client_csv):
        csv_offers = await fetch_product_feed_offers(
            "https://productdata.awin.com/smyths.csv.gz",
            shop_name="SmythsToys",
        )

    assert len(csv_offers) == 1
    assert csv_offers[0].product_name == "Masters of the Universe Origins Skeletor"
    assert csv_offers[0].price == 19.99
    assert csv_offers[0].image_url is None


# ─── 4. Google Shopping / Search Index APIs (Serper, SerpApi, ScraperAPI) ─────

@pytest.mark.asyncio
async def test_google_shopping_serper_shopping_and_organic_site_fallback(monkeypatch):
    from src.infrastructure.scrapers.catalog_api_providers import fetch_google_shopping_api_offers

    monkeypatch.setenv("SERPER_API_KEY", "serper-test")
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    monkeypatch.delenv("SCRAPERAPI_GOOGLE_SHOPPING", raising=False)

    async def fake_post(url, **kwargs):
        if url.endswith("/shopping"):
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "shopping": [
                        {
                            "title": "Masters of the Universe Origins Mer-Man",
                            "source": "OtraTienda",
                            "link": "https://otratienda.es/mer-man",
                            "price": "19,95 €",
                        }
                    ]
                },
            )
        # Fallback /search site:fantasiapersonajes.es
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "organic": [
                    {
                        "title": "Masters of the Universe Origins Orko",
                        "link": "https://fantasiapersonajes.es/orko-origins",
                        "snippet": "Figura articulada 14cm. Precio: 21,90 € en stock.",
                        # Sin imageUrl -> permitido
                    },
                    {
                        "title": "He-Man Vintage 1983 Fantasia",
                        "link": "https://fantasiapersonajes.es/he-man-vintage-1983",
                        "snippet": "Precio: 99,00 €",
                    },
                ]
            },
        )

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    fake_client.post = AsyncMock(side_effect=fake_post)

    with patch("src.infrastructure.scrapers.catalog_api_providers.httpx.AsyncClient", return_value=fake_client):
        offers = await fetch_google_shopping_api_offers(
            shop_name="Fantasia Personajes",
            domain_filter="fantasiapersonajes.es",
            merchant_aliases=["fantasia personajes"],
            queries=["masters of the universe origins"],
        )

    assert len(offers) == 1
    assert offers[0].product_name == "Masters of the Universe Origins Orko"
    assert offers[0].price == 21.90
    assert offers[0].image_url is None


@pytest.mark.asyncio
async def test_google_shopping_scraperapi_opt_in_only(monkeypatch):
    from src.infrastructure.scrapers.catalog_api_providers import fetch_google_shopping_api_offers

    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    monkeypatch.setenv("SCRAPERAPI_KEY", "sa-key")
    monkeypatch.setenv("SCRAPERAPI_GOOGLE_SHOPPING", "false")

    # Con SCRAPERAPI_GOOGLE_SHOPPING=false no debe hacer llamadas
    with patch("src.infrastructure.scrapers.catalog_api_providers.httpx.AsyncClient") as mock_client_cls:
        res_off = await fetch_google_shopping_api_offers(
            shop_name="SmythsToys",
            domain_filter="smythstoys.com",
            merchant_aliases=["smyths toys"],
            queries=["masters of the universe origins"],
            country="de",
            hl="de",
        )
    assert res_off == []
    assert mock_client_cls.call_count == 0

    # Con SCRAPERAPI_GOOGLE_SHOPPING=true consulta /structured/google/shopping
    monkeypatch.setenv("SCRAPERAPI_GOOGLE_SHOPPING", "true")
    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    fake_client.get = AsyncMock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {
                "shopping_results": [
                    {
                        "title": "Masters of the Universe Origins He-Man",
                        "seller": "Smyths Toys",
                        "link": "https://www.smythstoys.com/de/de-de/p/12345",
                        "price": "19,99 €",
                    },
                    {
                        "title": "Masters of the Universe Origins Skeletor",
                        "seller": "Otro Comercio",
                        "link": "https://otro.de/p/999",
                        "price": "24,99 €",
                    },
                ]
            },
        )
    )

    with patch("src.infrastructure.scrapers.catalog_api_providers.httpx.AsyncClient", return_value=fake_client):
        res_on = await fetch_google_shopping_api_offers(
            shop_name="SmythsToys",
            domain_filter="smythstoys.com",
            merchant_aliases=["smyths toys"],
            queries=["masters of the universe origins"],
            country="de",
            hl="de",
        )

    assert len(res_on) == 1
    assert res_on[0].shop_name == "SmythsToys"
    assert res_on[0].price == 19.99
    assert res_on[0].image_url is None


# ─── 5. Fantasia & SmythsToys Integración de Fallbacks ────────────────────────

@pytest.mark.asyncio
async def test_fantasia_and_smythstoys_reset_blocked_when_api_fallback_recovers_offers(monkeypatch):
    from src.infrastructure.scrapers.fantasia_scraper import FantasiaScraper
    from src.infrastructure.scrapers.smythstoys_scraper import SmythsToysScraper
    from src.infrastructure.scrapers.base import ScrapedOffer

    # Fantasia bloqueada por Cloudflare -> recupera vía API fallback
    fan = FantasiaScraper()
    async def blocked_curl(url, **kwargs):
        fan.blocked = True
        return None

    recovered = ScrapedOffer(
        product_name="Masters of the Universe Origins Beast Man",
        price=21.0,
        url="https://fantasiapersonajes.es/beast-man",
        shop_name="Fantasia Personajes",
        image_url=None,
    )
    with patch.object(fan, "_curl_get", side_effect=blocked_curl), \
         patch.object(fan, "_search_api_fallbacks", new_callable=AsyncMock, return_value=[recovered]):
        fan_res = await fan.search("auto")

    assert len(fan_res) == 1
    assert fan.blocked is False

    # SmythsToys bloqueada en niveles 1-3 -> recupera vía Feed/API fallback
    monkeypatch.delenv("SCRAPERAPI_KEY", raising=False)
    smy = SmythsToysScraper()
    async def smy_blocked(*args, **kwargs):
        smy.blocked = True
        return []

    smy_offer = ScrapedOffer(
        product_name="Masters of the Universe Origins Teela",
        price=19.99,
        url="https://www.smythstoys.com/de/de-de/p/789",
        shop_name="SmythsToys",
        image_url=None,
    )
    with patch.object(smy, "_fast_infiltration", side_effect=smy_blocked), \
         patch.object(smy, "_search_rea_cdp", side_effect=smy_blocked), \
         patch.object(smy, "_search_api_fallbacks", new_callable=AsyncMock, return_value=[smy_offer]):
        smy_res = await smy.search("auto")

    assert len(smy_res) == 1
    assert smy.blocked is False


# ─── 6. WallapopManualScraper WARP + Apify Fallback ──────────────────────────

@pytest.mark.asyncio
async def test_wallapop_manual_warp_fallback_and_apify_gate(monkeypatch):
    from src.infrastructure.scrapers.wallapop_manual_scraper import WallapopManualScraper
    from src.infrastructure.scrapers.wallapop_scraper import WallapopScraper
    from src.infrastructure.scrapers.base import ScrapedOffer

    # Caso A: WARP_PROXY activo recupera cuando directo da blocked=True
    monkeypatch.delenv("WALLAPOP_RESIDENTIAL_PROXY", raising=False)
    monkeypatch.setenv("WARP_PROXY", "socks5://127.0.0.1:40000")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("WALLAPOP_ENABLE_APIFY_FALLBACK", raising=False)

    w1 = WallapopManualScraper()

    async def fake_search_single(session, q, proxy, start=0, next_page=None):
        if proxy == "socks5://127.0.0.1:40000":
            return SimpleNamespace(
                offers=[
                    ScrapedOffer(
                        product_name="He-Man MOTU Origins",
                        price=20.0,
                        url="https://es.wallapop.com/item/he-man-warp-1",
                        shop_name="Wallapop",
                    )
                ],
                blocked=False,
                next_page=None,
            )
        w1.blocked = True
        return SimpleNamespace(offers=[], blocked=True, next_page=None)

    with patch.object(w1, "_search_single", side_effect=fake_search_single), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        res_warp = await w1.search("he-man origins")

    assert len(res_warp) == 1
    assert w1.blocked is False

    # Caso B: Local (sin GITHUB_ACTIONS) NO llama a Apify aunque haya token
    monkeypatch.delenv("WARP_PROXY", raising=False)
    monkeypatch.setenv("APIFY_TOKEN", "tok-local-1")
    w2 = WallapopManualScraper()

    async def always_blocked(*args, **kwargs):
        w2.blocked = True
        return SimpleNamespace(offers=[], blocked=True, next_page=None)

    with patch.object(w2, "_search_single", side_effect=always_blocked), \
         patch.object(w2, "_search_apify_fallback", new_callable=AsyncMock) as mock_apify, \
         patch("asyncio.sleep", new_callable=AsyncMock):
        res_local = await w2.search("he-man origins")

    assert res_local == []
    assert w2.blocked is True
    assert mock_apify.call_count == 0

    # Caso C: GITHUB_ACTIONS=true rota Apify 402 -> Token 2 y recupera oferta
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("APIFY_TOKEN", "tok-1")
    monkeypatch.setenv("APIFY_TOKEN2", "tok-2")
    monkeypatch.delenv("APIFY_TOKEN3", raising=False)
    WallapopScraper.global_apify_exhausted_tokens.clear()

    mock_session = MagicMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    mock_session.post = AsyncMock(
        side_effect=[
            SimpleNamespace(status_code=402),
            SimpleNamespace(
                status_code=200,
                json=lambda: [
                    {
                        "id": "w123",
                        "title": "Skeletor MOTU Origins",
                        "price": 25.0,
                        "web_slug": "skeletor-motu-origins-w123",
                        "images": [],
                    }
                ],
            ),
        ]
    )

    w3 = WallapopManualScraper()
    async def w3_blocked(*args, **kwargs):
        w3.blocked = True
        return SimpleNamespace(offers=[], blocked=True, next_page=None)

    with patch.object(w3, "_search_single", side_effect=w3_blocked), \
         patch("src.infrastructure.scrapers.wallapop_manual_scraper.AsyncSession", return_value=mock_session), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        res_apify = await w3.search("skeletor origins")

    assert len(res_apify) == 1
    assert res_apify[0].shop_name == "Wallapop"
    assert res_apify[0].image_url is None
    assert w3.blocked is False
    assert "tok-1" in WallapopScraper.global_apify_exhausted_tokens


# ─── 7. Nexus Bridge Multi-Shop Preservation ─────────────────────────────────

def test_wallapop_jobs_submit_preserves_multishop_names(client):
    from src.domain.models import PendingMatchModel
    from src.interfaces.api.routers.wallapop_jobs import SessionCloud

    create_resp = client.post("/api/wallapop/jobs", json={"query": "fantasia"}, headers=ADMIN_HEADERS)
    assert create_resp.status_code == 200
    job_id = create_resp.json()["job_id"]

    urls = [
        "https://fantasiapersonajes.es/test-he-man-nexus-bridge",
        "https://www.ebay.es/itm/919191919191",
        "https://www.smythstoys.com/de/de-de/p/test-nexus-123",
    ]
    try:
        with patch("src.infrastructure.services.telegram_service.telegram_service.send_message", new_callable=AsyncMock):
            res = client.post(
                f"/api/wallapop/jobs/{job_id}/results",
                json={
                    "worker_id": "test-pc",
                    "blocked": False,
                    "offers": [
                        {
                            "product_name": "Masters of the Universe Origins He-Man",
                            "price": 19.99,
                            "url": urls[0],
                            "shop_name": "Fantasia Personajes",
                            "source_type": "Retail",
                            "sale_type": "Retail",
                        },
                        {
                            "product_name": "Masters of the Universe Origins Skeletor",
                            "price": 24.50,
                            "url": urls[1],
                            "source_type": "Peer-to-Peer",
                            "sale_type": "Fixed_P2P",
                        },
                        {
                            "product_name": "Masters of the Universe Origins Teela",
                            "price": 18.99,
                            "url": urls[2],
                            "source_type": "Retail",
                            "sale_type": "Retail",
                        },
                    ],
                },
                headers=ADMIN_HEADERS,
            )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["job_status"] == "done"

        with SessionCloud() as db:
            rows = db.query(PendingMatchModel).filter(PendingMatchModel.url.in_(urls)).all()
            shop_by_url = {r.url: r.shop_name for r in rows}

        assert shop_by_url[urls[0]] == "Fantasia Personajes"
        assert shop_by_url[urls[1]] == "Ebay.es"
        assert shop_by_url[urls[2]] == "SmythsToys"
    finally:
        with SessionCloud() as db:
            db.query(PendingMatchModel).filter(PendingMatchModel.url.in_(urls)).delete(synchronize_session=False)
            db.commit()


# ─── 8. GitHub Actions Workflow Runner & APT Resilience ───────────────────────

def test_scrapers_workflow_pins_ubuntu_lts_and_sanitizes_microsoft_apt_sources():
    from pathlib import Path
    import yaml

    wf_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "scrapers.yml"
    data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))

    scrape_job = data["jobs"]["scrape"]
    assert scrape_job["runs-on"] == "ubuntu-24.04"

    install_steps = [
        step for step in (scrape_job.get("steps") or [])
        if step.get("name") == "Install dependencies"
    ]
    assert len(install_steps) == 1
    run_script = install_steps[0]["run"]

    idx_ms = run_script.find("packages.microsoft.com")
    idx_ubuntu = run_script.find("ubuntu.sources")
    idx_pw = run_script.find("playwright install --with-deps chromium")

    assert idx_ms != -1, "Missing Microsoft APT sanitizer before Playwright install"
    assert idx_ubuntu != -1, "APT fallback must preserve ubuntu.sources"
    assert idx_pw != -1, "Missing playwright install --with-deps chromium"
    assert idx_ms < idx_pw and idx_ubuntu < idx_pw
