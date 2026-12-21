"""
Unit tests (100% offline) covering Scraper Optimizations Bloques 1, 2 & 3:
- Price normalization (EU/US thousands + decimals)
- MOTU relevance filter (new Origins keywords, truncated PrestaShop URL slug fallback, merch & crossover guards)
- ToymiEU & SmythsToys (no fake 19.99 fallback, root category skip, Playwright Chromium lookup, ES VAT ordering)
- Vinted (drops 'mattel origins', deduplicates item_id, vintage guard)
- Frikimaz (full title resolution for truncated '...')
- Bixoto (__data.json pagination + free shipping >= 69 EUR)
- Amazon (ASIN extraction, pagination, no render=true on ScraperAPI, 48h grace & partial-scan guard)
- Fast curl_cffi primary + image_url extraction on Frikiverso, Pixelatoy, DeToyboys, Time4ActionToysDE, Electropolis, BBTS
- eBay EU scope (LH_PrefLoc=3) + HTML shipping_price
- Purgatory-First deterministic 100.0% matches (EAN-13 <-> UPC-12 & Amazon ASIN)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bs4 import BeautifulSoup

from src.core.matching import SmartMatcher
from src.core.vintage_utils import is_excluded_motu_merchandise, validate_motu_relevance
from src.domain.models import OfferModel, ProductModel
from src.infrastructure.scrapers.adapter import Scraper3OXAdapter
from src.infrastructure.scrapers.amazon_scraper import AmazonScraper
from src.infrastructure.scrapers.base import ScrapedOffer
from src.infrastructure.scrapers.bbts_scraper import BigBadToyStoreScraper
from src.infrastructure.scrapers.bixoto_scraper import BixotoScraper
from src.infrastructure.scrapers.detoyboys_scraper import DeToyboysNLScraper
from src.infrastructure.scrapers.ebay_scraper import EbayScraper
from src.infrastructure.scrapers.electropolis_scraper import ElectropolisScraper
from src.infrastructure.scrapers.frikimaz_scraper import FrikimazScraper
from src.infrastructure.scrapers.frikiverso_scraper import FrikiversoScraper
from src.infrastructure.scrapers.pipeline import HTTP_ONLY_SCRAPER_CLASSES, ScrapingPipeline
from src.infrastructure.scrapers.pixelatoy_scraper import PixelatoyScraper
from src.infrastructure.scrapers.prestashop_json_utils import parse_prestashop_ajax_json
from src.infrastructure.scrapers.smythstoys_scraper import SmythsToysScraper
from src.infrastructure.scrapers.time4actiontoys_scraper import Time4ActionToysDEScraper
from src.infrastructure.scrapers.toymi_scraper import ToymiEUScraper
from src.infrastructure.scrapers.triguetech_scraper import TriguetechScraper
from src.infrastructure.scrapers.vinted_scraper import VintedScraper
from src.interfaces.api.routers.purgatory import build_suggestion_context, compute_suggestions


# ─── Bloque 1: Price Normalization & MOTU Relevance ───────────────────────────

def test_normalize_price_handles_eu_and_us_thousands_and_decimals():
    s = FrikimazScraper()
    assert s._normalize_price("1.234,56 €") == 1234.56
    assert s._normalize_price("1,234.56 $") == 1234.56
    assert s._normalize_price("19,99 €") == 19.99
    assert s._normalize_price("Desde 24.50 EUR") == 24.50


def test_validate_motu_relevance_new_keywords_url_fallback_and_exclusions():
    # New unambiguous MOTU Origins characters & sublines
    for title in (
        "Figurine Prince Adam",
        "Despara figure",
        "Orko 14 cm Mattel",
        "Battle Cat Mattel",
        "Cartoon Collection Skeletor",
    ):
        ok, reason = validate_motu_relevance(title)
        assert ok is True, f"Expected valid for {title!r}, got {reason!r}"

    # Truncated PrestaShop titles rescued via URL slug
    ok_trunc, _ = validate_motu_relevance(
        "Figura Michelangelo Turtles...",
        url="https://frikimaz.es/masters-of-the-universe/figura-michelangelo-turtles-of-grayskull-14cm",
    )
    assert ok_trunc is True

    # Non-figure merchandise must NOT be rescued by URL fallback
    ok_merch, _ = validate_motu_relevance(
        "Mochila Masters of the...",
        url="https://frikimaz.es/masters-of-the-universe/mochila-masters-of-the-universe-42cm",
    )
    assert ok_merch is False

    # Generic TMNT / Thundercats crossovers without MOTU context stay rejected
    ok_hw, _ = validate_motu_relevance(
        "Hot Wheels Monster Trucks Tortues Ninja Michelangelo TMNT",
        url="https://www.vinted.es/items/123-hot-wheels-michelangelo",
    )
    assert ok_hw is False

    # Excluded brands in URL or title stay rejected
    ok_mv, _ = validate_motu_relevance(
        "Figura He-Man...",
        url="https://frikimaz.es/masters-of-the-universe/he-man-masterverse-18cm",
    )
    assert ok_mv is False


# ─── Bloque 1: ToymiEU, SmythsToys, Vinted & Frikimaz ─────────────────────────

def test_toymi_and_smythstoys_never_inject_fake_1999_and_extract_images():
    toymi = ToymiEUScraper()
    no_price_soup = BeautifulSoup(
        '<div class="card"><a href="/Mattel-HKM76-Masters-of-the-Universe-Origins">Mattel Serpent Claw</a></div>',
        "html.parser",
    )
    assert toymi._parse_link(no_price_soup.find("a"), "https://www.toymi.eu/Mattel-HKM76-Masters-of-the-Universe-Origins") is None

    with_price_soup = BeautifulSoup(
        '<div class="card"><img data-src="/media/image/hkm76.jpg" /><a href="/Mattel-HKM76-Masters-of-the-Universe-Origins">Mattel Serpent Claw Origins</a><span class="price">24,50 €</span></div>',
        "html.parser",
    )
    offer = toymi._parse_link(with_price_soup.find("a"), "https://www.toymi.eu/Mattel-HKM76-Masters-of-the-Universe-Origins")
    assert offer is not None
    assert offer.price == 24.50
    assert offer.image_url == "https://www.toymi.eu/media/image/hkm76.jpg"

    smyths = SmythsToysScraper()
    assert "WWE" not in smyths.DEFAULT_MASTERS_SEARCH_URL
    assert "Masters of the Universe" in smyths._clean_product_title("Masters of the Universe Origins He-Man 19,99 €")
    smyths_no_price = BeautifulSoup(
        '<div class="product-item"><a href="/de/de-de/p/999"><span class="title">Masters of the Universe Ram Man</span></a></div>',
        "html.parser",
    )
    assert smyths._parse_html(smyths_no_price, set()) == []


@pytest.mark.asyncio
async def test_toymi_skips_root_category_link_and_sets_spain_after_navigation(monkeypatch):
    import playwright.async_api as pw_mod

    toymi = ToymiEUScraper()
    events: list[str] = []

    fake_page = AsyncMock()
    fake_page.content = AsyncMock(
        side_effect=[
            """
            <div>
              <a href="/Masters-of-the-Universe">Masters of the Universe</a>
              <div class="card"><img src="/img/heman.jpg"/><a href="/Mattel-JFW96-Masters-of-the-Universe-Tygra">Mattel Tygra Masters of the Universe</a><span class="price">21,90 €</span></div>
            </div>
            """,
            "<div></div>",
        ]
    )
    fake_page.keyboard.press = AsyncMock()

    async def fake_nav(page, url, timeout=60000, page_num=None):
        events.append("navigate")
        return True

    async def fake_set_es(page):
        events.append("set_spain")

    fake_ctx = AsyncMock()
    fake_ctx.new_page = AsyncMock(return_value=fake_page)
    fake_browser = AsyncMock()
    fake_browser.new_context = AsyncMock(return_value=fake_ctx)
    fake_browser.close = AsyncMock()
    fake_pw = MagicMock()
    fake_pw.chromium.launch = AsyncMock(return_value=fake_browser)
    fake_cm = MagicMock()
    fake_cm.__aenter__ = AsyncMock(return_value=fake_pw)
    fake_cm.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(pw_mod, "async_playwright", lambda: fake_cm)
    monkeypatch.setattr(toymi, "_safe_navigate", fake_nav)
    monkeypatch.setattr(toymi, "_set_country_spain", fake_set_es)
    monkeypatch.setattr(toymi, "_random_sleep", AsyncMock())

    offers = await toymi.search("auto")
    assert events[:2] == ["navigate", "set_spain"]
    assert len(offers) == 1
    assert "Tygra" in offers[0].product_name
    assert offers[0].url != "https://www.toymi.eu/Masters-of-the-Universe"


def test_smythstoys_find_chrome_executable_falls_back_to_playwright_glob(tmp_path, monkeypatch):
    fake_chrome = tmp_path / "chrome.exe"
    fake_chrome.write_bytes(b"bin")
    monkeypatch.delenv("CHROME_BIN", raising=False)
    monkeypatch.delenv("GOOGLE_CHROME_BIN", raising=False)
    monkeypatch.setattr("src.infrastructure.scrapers.smythstoys_scraper.os.path.exists", lambda p: str(p) == str(fake_chrome))
    monkeypatch.setattr("src.infrastructure.scrapers.smythstoys_scraper.shutil.which", lambda _: None)
    monkeypatch.setattr("glob.glob", lambda pat: [str(fake_chrome)] if "ms-playwright" in pat else [])

    assert SmythsToysScraper._find_chrome_executable() == str(fake_chrome)


@pytest.mark.asyncio
async def test_vinted_drops_mattel_origins_deduplicates_and_filters_vintage():
    v = VintedScraper()
    queried_terms: list[str] = []

    html = """
    <div>
      <a data-testid="product-item-id-1001--overlay-link" href="/items/1001-he-man-origins" title="He-Man Origins, Marca: Mattel, 19,00 €"></a>
      <span data-testid="product-item-id-1001--price-text">19,00 €</span>
      <a data-testid="product-item-id-1002--overlay-link" href="/items/1002-skeletor-vintage-1982" title="Skeletor Vintage 1982, Marca: Mattel, 85,00 €"></a>
      <span data-testid="product-item-id-1002--price-text">85,00 €</span>
    </div>
    """

    mock_session = AsyncMock()

    async def fake_get(url, params=None, headers=None, timeout=30):
        if params and "search_text" in params:
            queried_terms.append(params["search_text"])
        return SimpleNamespace(status_code=200, text=html)

    mock_session.get = AsyncMock(side_effect=fake_get)
    mock_session.close = AsyncMock()

    with patch("src.infrastructure.scrapers.vinted_scraper.AsyncSession", return_value=mock_session), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        offers = await v.search("auto")

    assert "mattel origins" not in queried_terms
    assert "turtles of grayskull" in queried_terms
    assert len(offers) == 1
    assert offers[0].url == "https://www.vinted.es/items/1001-he-man-origins"


def test_frikimaz_resolves_truncated_titles_and_filters_masterverse():
    fm = FrikimazScraper()
    html = """
    <article class="product-miniature">
      <a class="thumbnail product-thumbnail" href="https://frikimaz.es/masters-of-the-universe/figura-orko-cartoon-collection-origins">
        <img data-src="https://frikimaz.es/img/orko.jpg" alt="Figura Orko Cartoon Collection Origins 14cm" />
      </a>
      <h2 class="h3 product-title">
        <a href="https://frikimaz.es/masters-of-the-universe/figura-orko-cartoon-collection-origins">Figura Orko Cartoon...</a>
      </h2>
      <span class="price">18,95 €</span>
    </article>
    <article class="product-miniature">
      <h2 class="h3 product-title">
        <a href="https://frikimaz.es/masters-of-the-universe/figura-he-man-masterverse">Figura He-Man Masterverse</a>
      </h2>
      <span class="price">24,95 €</span>
    </article>
    """
    offers = fm._parse_listing(html)
    assert len(offers) == 1
    assert offers[0].product_name == "Figura Orko Cartoon Collection Origins 14cm"
    assert offers[0].image_url == "https://frikimaz.es/img/orko.jpg"


# ─── Bloque 2: Bixoto Pagination/Free Shipping, Amazon ASIN & Grace, eBay EU ─

@pytest.mark.asyncio
async def test_bixoto_sveltekit_paginates_and_applies_free_shipping_threshold():
    bx = BixotoScraper()
    seen_params: list[dict] = []

    def _make_payload(slug: str, name: str, price: float):
        return {
            "nodes": [
                {
                    "type": "data",
                    "data": [
                        {"search": 1},
                        {"products": 2},
                        [3],
                        {"name": 4, "slug": 5, "final_price_with_tax": 6, "ean13s": 7},
                        name,
                        slug,
                        price,
                        [8],
                        "0194735104222",
                    ],
                }
            ]
        }

    mock_session = AsyncMock()

    async def fake_get(url, params=None, headers=None, timeout=25):
        seen_params.append(dict(params or {}))
        page = (params or {}).get("page", 1)
        if page == 1 and params.get("search") == "masters of the universe origins":
            return SimpleNamespace(status_code=200, json=lambda: _make_payload("castle-grayskull", "Masters of the Universe Origins Castle Grayskull", 89.99))
        if page == 2 and params.get("search") == "masters of the universe origins":
            return SimpleNamespace(status_code=200, json=lambda: _make_payload("skeletor-origins", "Masters of the Universe Origins Skeletor", 19.99))
        return SimpleNamespace(status_code=200, json=lambda: {"nodes": []})

    mock_session.get = AsyncMock(side_effect=fake_get)
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_session)
    mock_cm.__aexit__ = AsyncMock(return_value=False)

    with patch("src.infrastructure.scrapers.bixoto_scraper.AsyncSession", return_value=mock_cm), \
         patch.object(bx, "_random_sleep", new_callable=AsyncMock):
        offers = await bx._search_sveltekit_json_api("auto", set())

    assert len(offers) == 2
    by_slug = {o.url.split("/")[-1]: o for o in offers}
    assert by_slug["castle-grayskull"].shipping_price == 0.0
    assert by_slug["skeletor-origins"].shipping_price == 3.99
    assert any(p.get("page") == 2 for p in seen_params)


@pytest.mark.asyncio
async def test_amazon_extracts_asin_paginates_and_skips_render_true_on_scraperapi():
    amz = AmazonScraper()
    calls: list[tuple[str, dict | None]] = []

    p1 = """
    <html><body>
      <div data-asin="B09H1V7XYZ">
        <h2><span>Masters of the Universe Origins He-Man</span></h2>
        <span class="a-price"><span class="a-offscreen">19,99 €</span></span>
        <a class="a-link-normal" href="/sspa/click?picassoRedirect=1"></a>
      </div>
      <a class="s-pagination-next" href="/s?k=motu&page=2">Siguiente</a>
    </body></html>
    """
    p2 = """
    <html><body>
      <div data-asin="B08ZZZZZZZ">
        <h2><span>Masters of the Universe Origins Skeletor</span></h2>
        <span class="a-price"><span class="a-offscreen">22,50 €</span></span>
        <a class="a-link-normal" href="/dp/B08ZZZZZZZ/ref=sr_1_2"></a>
      </div>
    </body></html>
    """

    async def fake_curl(url, impersonate="chrome124", use_scraperapi=False, scraperapi_params=None):
        calls.append((url, scraperapi_params))
        return p1 if "page=2" not in url else p2

    with patch.object(amz, "_curl_get", side_effect=fake_curl), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        offers = await amz._fast_infiltration(
            "https://www.amazon.es/s?k=masters+of+the+universe+origins",
            "masters of the universe origins",
            use_scraperapi=True,
            max_pages=2,
        )

    assert len(offers) == 2
    assert offers[0].asin == "B09H1V7XYZ"
    assert offers[0].url == "https://www.amazon.es/dp/B09H1V7XYZ"
    assert offers[1].asin == "B08ZZZZZZZ"
    assert calls[0][1] == {"premium": "true", "country_code": "es"}
    assert "render" not in (calls[0][1] or {})


def test_sync_availability_protects_amazon_48h_grace(client):
    from tests.conftest import _TestSession

    with _TestSession() as db:
        prod = ProductModel(name="Amz Grace Figure", category="MOTU", sub_category="Origins")
        db.add(prod)
        db.flush()
        recent_offer = OfferModel(
            product_id=prod.id,
            shop_name="Amazon.es",
            price=20.0,
            url="https://www.amazon.es/dp/B0GRACE123",
            is_available=True,
            is_vintage=False,
            last_seen=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=6),
        )
        old_offer = OfferModel(
            product_id=prod.id,
            shop_name="Amazon.es",
            price=20.0,
            url="https://www.amazon.es/dp/B0OLD00123",
            is_available=True,
            is_vintage=False,
            last_seen=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=72),
        )
        db.add_all([recent_offer, old_offer])
        db.commit()
        recent_id, old_id = recent_offer.id, old_offer.id

    pipeline = ScrapingPipeline([])
    pipeline.sync_availability(["https://www.amazon.es/dp/B0OTHER999"], ["Amazon.es"])

    with _TestSession() as db:
        assert db.query(OfferModel).filter(OfferModel.id == recent_id).first().is_available is True
        assert db.query(OfferModel).filter(OfferModel.id == old_id).first().is_available is False


def test_ebay_html_extracts_shipping_price_and_uses_eu_prefloc():
    import inspect

    assert "LH_PrefLoc=3" in inspect.getsource(EbayScraper._search_with_active_session)
    scraper = EbayScraper()
    html = """
    <ul>
      <li class="s-item__wrapper">
        <div class="s-item__title">Masters of the Universe Origins Trap Jaw</div>
        <span class="s-item__price">20,00 EUR</span>
        <span class="s-item__shipping">+ 5,50 EUR de envío</span>
        <a class="s-item__link" href="https://www.ebay.es/itm/444555666777">Ver</a>
      </li>
    </ul>
    """
    offers = scraper._parse_ebay_html(html, "masters of the universe origins")
    assert len(offers) == 1
    assert offers[0].shipping_price == 5.5
    assert offers[0].total_price == 25.5


# ─── Bloque 3: Fast curl_cffi, Images, CurrencyService & EAN↔UPC / ASIN ──────

@pytest.mark.asyncio
async def test_migrated_scrapers_use_curl_cffi_and_extract_images_and_ean():
    assert {"FrikiversoScraper", "PixelatoyScraper", "DeToyboysNLScraper", "Time4ActionToysDEScraper"}.issubset(
        HTTP_ONLY_SCRAPER_CLASSES
    )

    fv = FrikiversoScraper()
    fv_html = '<article class="js-product-miniature"><div class="product-title"><a href="/es/skeletor" title="Skeletor Origins Full Title">Skeletor...</a></div><span class="price">21,00 €</span><img src="/img/s.jpg"/></article>'
    with patch.object(fv, "_curl_get", new_callable=AsyncMock, return_value=fv_html), \
         patch.object(fv, "_search_playwright", new_callable=AsyncMock) as mock_pw:
        res_fv = await fv.search("auto")
    assert len(res_fv) == 1
    assert res_fv[0].product_name == "Skeletor Origins Full Title"
    assert mock_pw.call_count == 0

    px = PixelatoyScraper()
    px_html = """
    <script type="application/ld+json">{"@type":"Product","url":"https://www.pixelatoy.com/es/he-man","gtin13":"0194735104222"}</script>
    <article class="product-miniature" >
      <h3 class="product-title"><a href="https://www.pixelatoy.com/es/he-man">He-Man Origins</a></h3>
      <span class="product-price" content="18.90">18,90 €</span>
      <img data-src="https://www.pixelatoy.com/img/hm.jpg" />
      <span>Agotado</span>
    </article>
    """
    with patch.object(px, "_curl_get", new_callable=AsyncMock, return_value=px_html):
        res_px = await px.search("auto")
    assert len(res_px) == 1
    assert res_px[0].ean == "0194735104222"
    assert res_px[0].is_available is False

    dtb = DeToyboysNLScraper()
    dtb_html = '<li class="ajax_block_product"><a class="product-name" href="/en/beast-man">Beast Man Origins</a><span class="price">22,00 €</span><img data-src="/img/bm.jpg"/></li>'
    with patch.object(dtb, "_curl_get", new_callable=AsyncMock, return_value=dtb_html):
        res_dtb = await dtb.search("auto")
    assert len(res_dtb) == 1
    assert res_dtb[0].image_url == "https://detoyboys.nl/img/bm.jpg"

    t4 = Time4ActionToysDEScraper()
    t4_p1 = """
    <div class="product-box"><a href="/motu-teela"><span class="product-name">Teela MOTU Origins</span></a><span class="price">17,95 €</span><img src="/img/teela.jpg"/></div>
    <div class="product-box"><a href="/motu-mv"><span class="product-name">He-Man Masterverse</span></a><span class="price">25,00 €</span></div>
    """
    with patch.object(t4, "_curl_get", new_callable=AsyncMock, side_effect=[t4_p1, t4_p1]), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        res_t4 = await t4.search("auto")
    assert len(res_t4) == 1
    assert res_t4[0].image_url == "https://time4actiontoys.de/img/teela.jpg"

    el = ElectropolisScraper()
    el_soup = BeautifulSoup(
        '<div class="product-item-info"><a class="product-item-link" href="https://www.electropolis.es/he-man">He-Man Origins</a><span data-price-type="finalPrice" data-price-amount="19.95"></span><img class="product-image-photo" src="https://www.electropolis.es/img/heman.jpg"/></div>',
        "html.parser",
    )
    el_offer = el._parse_html_item(el_soup.select_one(".product-item-info"))
    assert el_offer is not None and el_offer.image_url == "https://www.electropolis.es/img/heman.jpg"

    bbts = BigBadToyStoreScraper()
    bbts._usd_to_eur_rate = 0.85
    bbts_soup = BeautifulSoup(
        '<div class="search-item"><a href="/Product/VariationDetails/1"></a><h2 class="product-name">Masters of the Universe Origins Trap Jaw</h2><span class="product-price">$20.00</span><img src="https://images.bigbadtoystore.com/tj.jpg"/></div>',
        "html.parser",
    )
    bbts_offer = bbts._parse_item(bbts_soup.select_one(".search-item"))
    assert bbts_offer is not None
    assert bbts_offer.price == 17.0
    assert bbts_offer.image_url == "https://images.bigbadtoystore.com/tj.jpg"


def test_adapter_preserves_asin():
    transformed = Scraper3OXAdapter.transform(
        [
            ScrapedOffer(
                product_name="He-Man Origins",
                price=19.99,
                url="https://www.amazon.es/dp/B09H1V7XYZ",
                shop_name="Amazon.es",
                asin="B09H1V7XYZ",
            )
        ]
    )
    assert transformed[0]["asin"] == "B09H1V7XYZ"


def test_smart_matcher_and_purgatory_exact_ean_upc_and_asin_match():
    matcher = SmartMatcher()
    ok, score, reason = matcher.match(
        "Snake Armor He-Man",
        "Mattel Figura 14 cm",
        "https://bixoto.com/es/p/test",
        db_ean="194735104222",
        scraped_ean="0194735104222",
    )
    assert ok is True and score == 1.0 and "EAN/UPC" in reason

    products = [
        SimpleNamespace(
            id=1,
            name="Snake Armor He-Man",
            figure_id="1001",
            sub_category="Origins",
            is_vintage=False,
            release_year=2023,
            variant_name=None,
            ean=None,
            upc="194735104222",
            asin="B09H1V7XYZ",
        ),
        SimpleNamespace(
            id=2,
            name="Bolt Man",
            figure_id="1002",
            sub_category="Origins",
            is_vintage=False,
            release_year=2023,
            variant_name=None,
            ean=None,
            upc="194735104192",
            asin="B08BOLT123",
        ),
    ]
    ctx = build_suggestion_context(products)

    sugs_ean = compute_suggestions(
        SimpleNamespace(scraped_name="Mattel Figura Especial", ean="0194735104222", url="https://bixoto.com/es/p/abc"),
        ctx,
    )
    assert sugs_ean and sugs_ean[0]["product_id"] == 1
    assert sugs_ean[0]["match_score"] == 100.0
    assert sugs_ean[0]["reason"] == "EAN Match"

    sugs_asin = compute_suggestions(
        SimpleNamespace(scraped_name="Figura Accion Mattel", ean=None, url="https://www.amazon.es/dp/B08BOLT123/ref=sr_1_1"),
        ctx,
    )
    assert sugs_asin and sugs_asin[0]["product_id"] == 2
    assert sugs_asin[0]["match_score"] == 100.0
    assert sugs_asin[0]["reason"] == "Exact Amazon ASIN Match"


# ─── Fase 2: Merch Filter, Persistent Session, PrestaShop JSON, WC API, Vinted & Amazon Watch ─

def test_is_excluded_motu_merchandise_filters_merch_but_preserves_mini_comic_figures():
    for merch in (
        "Mochila Infantil Masters of the Universe 42cm",
        "Peluche He-Man Masters of the Universe 25cm",
        "Camiseta Skeletor Talla L",
        "Taza Cerámica Castle Grayskull",
        "Llavero 3D He-Man",
        "Puzzle 1000 piezas Masters of the Universe",
        "Hörspiel CD Retrofabrik Masters of the Universe Folge 1",
    ):
        assert is_excluded_motu_merchandise(merch) is True, f"Should exclude merch: {merch!r}"

    # Crucial regression guard: real MOTU Origins figures with "Mini Comic" MUST pass
    for fig in (
        "Masters of the Universe Origins Stratos (Mini Comic)",
        "Masters of the Universe Origins Trap Jaw Mini-Comic Version",
        "Masters of the Universe Origins He-Man 14 cm Mattel",
        "Masters of the Universe Origins Castle Grayskull Playset",
    ):
        assert is_excluded_motu_merchandise(fig) is False, f"Must preserve real figure: {fig!r}"


@pytest.mark.asyncio
async def test_base_scraper_persistent_session_and_same_origin_referer_chaining():
    scraper = FrikimazScraper()
    recorded_headers: list[dict] = []
    mock_session = AsyncMock()
    mock_session.close = AsyncMock()

    async def fake_get(url, headers=None, impersonate=None, timeout=30, params=None):
        recorded_headers.append(dict(headers or {}))
        return SimpleNamespace(status_code=200, text="<html>ok</html>", headers={})

    mock_session.get = AsyncMock(side_effect=fake_get)

    with patch("src.infrastructure.scrapers.base.AsyncSession", return_value=mock_session) as mock_cls:
        r1 = await scraper._curl_get("https://frikimaz.es/busqueda?controller=search&s=motu&page=1")
        r2 = await scraper._curl_get("https://frikimaz.es/busqueda?controller=search&s=motu&page=2")
        r3 = await scraper._curl_get("https://other-shop.example/page/1")
        await scraper._close_http_session()

    assert r1 == "<html>ok</html>" and r2 == "<html>ok</html>" and r3 == "<html>ok</html>"
    assert mock_cls.call_count == 1
    assert "Referer" not in recorded_headers[0]
    assert recorded_headers[1]["Referer"] == "https://frikimaz.es/busqueda?controller=search&s=motu&page=1"
    assert recorded_headers[1]["sec-fetch-site"] == "same-origin"
    assert "Referer" not in recorded_headers[2]
    assert mock_session.close.call_count == 1


@pytest.mark.asyncio
async def test_prestashop_native_json_parser_extracts_ean_from_reference_and_stock_from_cart_url():
    payload = {
        "products": [
            {
                "name": "Masters of the Universe Origins Stratos (Mini Comic)",
                "canonical_url": "https://frikimaz.es/motu/stratos-mini-comic",
                "price_amount": 19.95,
                "reference": "0194735104222",
                "add_to_cart_url": "https://frikimaz.es/carrito?add=1&id_product=10",
                "availability": "available",
                "cover": {"bySize": {"home_default": {"url": "https://frikimaz.es/img/stratos.jpg"}}},
            },
            {
                "name": "Masters of the Universe Origins Skeletor",
                "canonical_url": "https://frikimaz.es/motu/skeletor",
                "price_amount": 18.5,
                "reference": "0194735104192",
                "add_to_cart_url": None,
                "availability": "unavailable",
                "flags": [{"type": "out_of_stock"}],
                "cover": {"large": {"url": "https://frikimaz.es/img/skeletor.jpg"}},
            },
            {
                "name": "Mochila Masters of the Universe 40cm",
                "canonical_url": "https://frikimaz.es/motu/mochila-motu",
                "price_amount": 29.95,
                "reference": "0194735999999",
                "add_to_cart_url": "https://frikimaz.es/carrito?add=1&id_product=12",
            },
        ],
        "pagination": {
            "pages": {
                "1": {"type": "page", "url": "https://frikimaz.es/busqueda?page=1"},
                "next": {"type": "next", "clickable": True, "url": "https://frikimaz.es/busqueda?page=2"},
            }
        },
    }

    offers, next_url = parse_prestashop_ajax_json(payload, "Frikimaz", "https://frikimaz.es")
    assert next_url == "https://frikimaz.es/busqueda?page=2"
    assert len(offers) == 2
    assert offers[0].ean == "0194735104222"
    assert offers[0].is_available is True
    assert offers[0].image_url == "https://frikimaz.es/img/stratos.jpg"
    assert offers[1].ean == "0194735104192"
    assert offers[1].is_available is False

    # Verify Frikimaz runtime JSON crawl never injects resultsPerPage=96 (WAF 403 trigger)
    fm = FrikimazScraper()
    called_urls: list[str] = []

    async def fake_json(url, params=None, extra_headers=None, impersonate="chrome124"):
        called_urls.append(url)
        return {**payload, "pagination": {}}

    with patch.object(fm, "_curl_get_json", side_effect=fake_json):
        live_offers = await fm.search("auto")

    assert len(called_urls) == 1
    assert "resultsPerPage" not in called_urls[0]
    assert len(live_offers) == 2


@pytest.mark.asyncio
async def test_triguetech_wc_store_api_and_bixoto_expanded_queries():
    tt = TriguetechScraper()
    wc_items = [
        {
            "name": "Masters of the Universe Origins &amp; Battle Cat",
            "permalink": "https://www.triguetech.es/producto/battle-cat-origins/",
            "global_unique_id": "0194735104222",
            "is_in_stock": True,
            "prices": {"price": "3495", "currency_minor_unit": 2},
            "images": [{"src": "https://www.triguetech.es/wp-content/uploads/bc.jpg"}],
        },
        {
            "name": "Taza Masters of the Universe",
            "permalink": "https://www.triguetech.es/producto/taza-motu/",
            "is_in_stock": True,
            "prices": {"price": "1295", "currency_minor_unit": 2},
        },
    ]

    with patch.object(tt, "_curl_get_json", new_callable=AsyncMock, side_effect=[wc_items, []]):
        offers = await tt._fetch_wc_store_api("auto", set())

    assert len(offers) == 1
    assert offers[0].product_name == "Masters of the Universe Origins & Battle Cat"
    assert offers[0].price == 34.95
    assert offers[0].ean == "0194735104222"
    assert offers[0].is_available is True
    assert offers[0].image_url == "https://www.triguetech.es/wp-content/uploads/bc.jpg"

    bx = BixotoScraper()
    queried_terms: list[str] = []
    mock_session = AsyncMock()

    async def fake_bx_get(url, params=None, headers=None, timeout=25):
        queried_terms.append((params or {}).get("search", ""))
        return SimpleNamespace(status_code=200, json=lambda: {"nodes": []})

    mock_session.get = AsyncMock(side_effect=fake_bx_get)
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_session)
    mock_cm.__aexit__ = AsyncMock(return_value=False)

    with patch("src.infrastructure.scrapers.bixoto_scraper.AsyncSession", return_value=mock_cm), \
         patch.object(bx, "_random_sleep", new_callable=AsyncMock):
        await bx._search_sveltekit_json_api("auto", set())

    for expected in ("turtles of grayskull", "he-man", "skeletor", "motu", "grayskull", "cartoon"):
        assert expected in queried_terms


@pytest.mark.asyncio
async def test_vinted_filters_non_motu_collateral_in_memory_and_amazon_wishlist_asin_watch():
    v = VintedScraper()
    html = """
    <div>
      <a data-testid="product-item-id-2001--overlay-link" href="/items/2001-motu-origins-orko" title="MOTU Origins Orko Mattel, Marca: Mattel, 22,00 €"></a>
      <span data-testid="product-item-id-2001--price-text">22,00 €</span>
      <a data-testid="product-item-id-2002--overlay-link" href="/items/2002-big-jim-mattel" title="Big Jim Aventurero Mattel, Marca: Mattel, 35,00 €"></a>
      <span data-testid="product-item-id-2002--price-text">35,00 €</span>
      <a data-testid="product-item-id-2003--overlay-link" href="/items/2003-taza-he-man" title="Taza He-Man Masters of the Universe, Marca: Mattel, 10,00 €"></a>
      <span data-testid="product-item-id-2003--price-text">10,00 €</span>
    </div>
    """
    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=SimpleNamespace(status_code=200, text=html))
    mock_session.close = AsyncMock()

    with patch("src.infrastructure.scrapers.vinted_scraper.AsyncSession", return_value=mock_session), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        v_offers = await v.search("motu origins")

    assert len(v_offers) == 1
    assert v_offers[0].url == "https://www.vinted.es/items/2001-motu-origins-orko"

    # Amazon Wishlist ASIN watch: free curl_cffi only, keeps only matching target ASIN
    amz = AmazonScraper()
    watch_calls: list[tuple[str, bool, int]] = []

    async def fake_fast(url, search_query, use_scraperapi=False, max_pages=3):
        watch_calls.append((search_query, use_scraperapi, max_pages))
        if search_query == "B089P4VYXT":
            return [
                ScrapedOffer(
                    product_name="Masters of the Universe Origins Tri-Klops",
                    price=24.99,
                    url="https://www.amazon.es/dp/B089P4VYXT",
                    shop_name="Amazon.es",
                    asin="B089P4VYXT",
                ),
                ScrapedOffer(
                    product_name="Sponsored Other Figure",
                    price=19.99,
                    url="https://www.amazon.es/dp/B0OTHER999",
                    shop_name="Amazon.es",
                    asin="B0OTHER999",
                ),
            ]
        return [
            ScrapedOffer(
                product_name="Masters of the Universe Origins He-Man",
                price=18.99,
                url="https://www.amazon.es/dp/B0ALREADY1",
                shop_name="Amazon.es",
                asin="B0ALREADY1",
            )
        ]

    with patch.object(amz, "_fast_infiltration", side_effect=fake_fast), \
         patch.object(amz, "_load_priority_catalog_asins", return_value=["B0ALREADY1", "B089P4VYXT"]), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        amz_offers = await amz.search("auto")

    found_asins = {o.asin for o in amz_offers}
    assert found_asins == {"B0ALREADY1", "B089P4VYXT"}
    assert ("B089P4VYXT", False, 1) in watch_calls
    assert not any(q == "B0ALREADY1" for q, _, _ in watch_calls)
