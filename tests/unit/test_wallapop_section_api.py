"""
Tests unitarios (offline) para el motor orgánico de búsqueda de Wallapop (/api/v3/search/section).
Implementa validación TDD para el puerto desde PokeCardTrack.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock

from src.infrastructure.scrapers.wallapop_section_api import (
    build_section_params,
    build_section_headers,
    extract_image_url,
    parse_section_items,
    search_wallapop_section,
    SectionSearchResult,
)


def test_build_section_params():
    # Búsqueda inicial (por defecto ordenada por novedades)
    params = build_section_params("masters origins")
    assert params["keywords"] == "masters origins"
    assert params["source"] == "deep_link"
    assert params["latitude"] == "40.4153"
    assert params["longitude"] == "-3.694"
    assert params["order_by"] == "newest"
    assert params["search_country"] == "ES"
    assert params["section_type"] == "organic_search_results"
    assert "next_page" not in params

    # Override explícito de ordenación
    rel_params = build_section_params("masters origins", order_by="most_relevance")
    assert rel_params["order_by"] == "most_relevance"

    # Paginación
    page_params = build_section_params("masters origins", next_page="token_abc_123")
    assert page_params == {"next_page": "token_abc_123"}


def test_build_section_headers():
    headers = build_section_headers()
    assert headers["x-deviceos"] == "0"
    assert "es.wallapop.com" in headers["Referer"]
    assert "es.wallapop.com" in headers["Origin"]
    assert "Chrome/128" in headers["User-Agent"]


def test_extract_image_url():
    # Caso 1: Estructura estándar con urls (prioridad medium > big > small)
    item_medium = {
        "images": [
            {
                "urls": {
                    "small": "https://cdn.wallapop.com/small.jpg",
                    "medium": "https://cdn.wallapop.com/medium.jpg",
                    "big": "https://cdn.wallapop.com/big.jpg",
                }
            }
        ]
    }
    assert extract_image_url(item_medium) == "https://cdn.wallapop.com/medium.jpg"

    # Caso 2: Solo big y small
    item_big = {
        "images": [
            {
                "urls": {
                    "small": "https://cdn.wallapop.com/small.jpg",
                    "big": "https://cdn.wallapop.com/big.jpg",
                }
            }
        ]
    }
    assert extract_image_url(item_big) == "https://cdn.wallapop.com/big.jpg"

    # Caso 3: Solo small
    item_small = {
        "images": [
            {
                "urls": {
                    "small": "https://cdn.wallapop.com/small.jpg",
                }
            }
        ]
    }
    assert extract_image_url(item_small) == "https://cdn.wallapop.com/small.jpg"

    # Caso 4: URLs en formato plano o fallback legacy
    item_legacy = {"images": [{"original": "https://cdn.wallapop.com/orig.jpg"}]}
    assert extract_image_url(item_legacy) == "https://cdn.wallapop.com/orig.jpg"

    # Caso 5: Sin imágenes
    assert extract_image_url({}) is None
    assert extract_image_url({"images": []}) is None


def test_parse_section_items():
    raw_items = [
        {
            "id": "item1",
            "title": "He-Man MOTU Origins Nuevo",
            "price": {"amount": 22.5, "currency": "EUR"},
            "web_slug": "he-man-motu-origins-nuevo-item1",
            "images": [
                {
                    "urls": {
                        "medium": "https://cdn.wallapop.com/img1.jpg"
                    }
                }
            ]
        },
        {
            # Debe descartarse por palabra clave basura
            "id": "item2",
            "title": "Camiseta He-Man Masters del Universo",
            "price": {"amount": 15.0, "currency": "EUR"},
            "web_slug": "camiseta-heman-item2",
            "images": []
        },
        {
            # Debe descartarse por precio inválido (<= 0)
            "id": "item3",
            "title": "Skeletor Origins",
            "price": {"amount": 0.0, "currency": "EUR"},
            "web_slug": "skeletor-item3",
        },
        {
            # Precio plano numérico
            "id": "item4",
            "title": "Man-At-Arms Origins",
            "price": 24.0,
            "web_slug": "man-at-arms-item4",
            "images": [{"urls": {"big": "https://cdn.wallapop.com/img4.jpg"}}]
        }
    ]

    offers = parse_section_items(raw_items, shop_name="Wallapop")
    assert len(offers) == 2
    assert offers[0].product_name == "He-Man MOTU Origins Nuevo"
    assert offers[0].price == 22.5
    assert offers[0].url == "https://es.wallapop.com/item/he-man-motu-origins-nuevo-item1"
    assert offers[0].image_url == "https://cdn.wallapop.com/img1.jpg"
    assert offers[0].shop_name == "Wallapop"
    assert offers[0].source_type == "Peer-to-Peer"
    assert offers[0].sale_type == "Fixed_P2P"

    assert offers[1].product_name == "Man-At-Arms Origins"
    assert offers[1].price == 24.0
    assert offers[1].image_url == "https://cdn.wallapop.com/img4.jpg"


@pytest.mark.asyncio
async def test_search_wallapop_section_success():
    session = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "data": {
            "section": {
                "items": [
                    {
                        "id": "item10",
                        "title": "Trap Jaw MOTU Origins",
                        "price": {"amount": 35.0, "currency": "EUR"},
                        "web_slug": "trap-jaw-item10",
                        "images": [{"urls": {"medium": "https://cdn.wallapop.com/trapjaw.jpg"}}]
                    }
                ]
            }
        },
        "meta": {
            "next_page": "token_next_xyz"
        }
    }
    session.get.return_value = mock_resp

    result = await search_wallapop_section(session, "trap jaw origins")
    assert isinstance(result, SectionSearchResult)
    assert not result.blocked
    assert len(result.offers) == 1
    assert result.offers[0].product_name == "Trap Jaw MOTU Origins"
    assert result.offers[0].price == 35.0
    assert result.next_page == "token_next_xyz"

    # Verificar llamada GET con impersonate chrome124
    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert kwargs.get("impersonate") == "chrome124"
    assert kwargs.get("headers")["x-deviceos"] == "0"


@pytest.mark.asyncio
async def test_search_wallapop_section_blocked():
    session = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 403
    session.get.return_value = mock_resp

    result = await search_wallapop_section(session, "origins")
    assert result.blocked
    assert len(result.offers) == 0
    assert result.next_page is None


def test_parse_section_items_skips_sold_and_merch():
    raw_items = [
        {
            "id": "sold1",
            "title": "He-Man MOTU Origins",
            "price": {"amount": 20.0},
            "web_slug": "he-man-sold-1",
            "flags": {"sold": True},
        },
        {
            "id": "merch1",
            "title": "Mochila Masters of the Universe",
            "price": {"amount": 25.0},
            "web_slug": "mochila-motu-1",
        },
        {
            "id": "ok1",
            "title": "Skeletor MOTU Origins",
            "price": {"amount": 21.0},
            "web_slug": "skeletor-ok-1",
            "flags": {"sold": False},
        },
    ]
    offers = parse_section_items(raw_items, shop_name="Wallapop")
    assert len(offers) == 1
    assert offers[0].url == "https://es.wallapop.com/item/skeletor-ok-1"


@pytest.mark.asyncio
async def test_wallapop_manual_circuit_breaker_and_watermark_and_noise_filter(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import patch
    from src.infrastructure.scrapers.base import ScrapedOffer
    from src.infrastructure.scrapers.wallapop_manual_scraper import WallapopManualScraper

    monkeypatch.delenv("WALLAPOP_RESIDENTIAL_PROXY", raising=False)
    monkeypatch.delenv("WARP_PROXY", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("WALLAPOP_ENABLE_APIFY_FALLBACK", raising=False)

    # 1. Rotación determinista de queries en auto (sin vintage)
    q_am = WallapopManualScraper._get_auto_queries(datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc))
    q_pm = WallapopManualScraper._get_auto_queries(datetime(2026, 12, 29, 14, 30, tzinfo=timezone.utc))
    assert len(q_am) == 4 and len(q_pm) == 4
    assert q_am[:3] == ["masters of the universe origins", "motu origins", "motu"]
    assert q_am[3] != q_pm[3]

    # 2. Circuit breaker estricto: si la 1ª query se bloquea, NO llama a las restantes
    w_blk = WallapopManualScraper()
    calls_blk: list[str] = []

    async def fake_blocked(session, q, proxy, start=0, next_page=None):
        calls_blk.append(q)
        w_blk.blocked = True
        return SimpleNamespace(offers=[], blocked=True, next_page=None)

    with patch.object(w_blk, "_search_single", side_effect=fake_blocked), \
         patch.object(w_blk, "_load_known_urls", return_value=set()), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        res_blk = await w_blk.search("auto")

    assert res_blk == []
    assert w_blk.blocked is True
    assert len(calls_blk) == 1

    # 3. Circuit breaker en modo 'completo': también corta al primer bloqueo
    w_deep = WallapopManualScraper()
    calls_deep: list[str] = []

    async def fake_deep_blocked(session, q, proxy, start=0, next_page=None):
        calls_deep.append(q)
        w_deep.blocked = True
        return SimpleNamespace(offers=[], blocked=True, next_page=None)

    with patch.object(w_deep, "_search_single", side_effect=fake_deep_blocked), \
         patch.object(w_deep, "_load_known_urls", return_value=set()), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        await w_deep.search("completo")

    assert len(calls_deep) == 1

    # 4. Watermark early-stop + filtrado en memoria de ruido (Masterverse/Vintage)
    w_wm = WallapopManualScraper()
    page_calls = {"n": 0}
    known_urls = {f"https://es.wallapop.com/item/motu-known-{i}" for i in range(1, 6)}

    async def fake_wm_search(session, q, proxy, start=0, next_page=None):
        page_calls["n"] += 1
        return SimpleNamespace(
            offers=[
                ScrapedOffer(product_name="He-Man MOTU Origins", price=20.0, url="https://es.wallapop.com/item/motu-known-1", shop_name="Wallapop"),
                ScrapedOffer(product_name="Skeletor MOTU Origins", price=21.0, url="https://es.wallapop.com/item/motu-known-2", shop_name="Wallapop"),
                ScrapedOffer(product_name="Teela MOTU Origins", price=22.0, url="https://es.wallapop.com/item/motu-known-3", shop_name="Wallapop"),
                ScrapedOffer(product_name="Orko MOTU Origins", price=23.0, url="https://es.wallapop.com/item/motu-known-4", shop_name="Wallapop"),
                ScrapedOffer(product_name="Trap Jaw MOTU Origins", price=24.0, url="https://es.wallapop.com/item/motu-known-5", shop_name="Wallapop"),
                ScrapedOffer(product_name="Skeletor Masterverse", price=25.0, url="https://es.wallapop.com/item/motu-mv-6", shop_name="Wallapop"),
            ],
            blocked=False,
            next_page="token_page_2",
        )

    with patch.object(w_wm, "_search_single", side_effect=fake_wm_search), \
         patch.object(w_wm, "_load_known_urls", return_value=known_urls), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        res_wm = await w_wm.search("motu")

    # 5/6 = 83.3% < 85% -> pide página 2; probemos ahora con 6/6 (100% >= 85%) -> corta en pág 1
    assert page_calls["n"] == 3  # 3 páginas porque 5/6 < 0.85
    assert all("masterverse" not in o.product_name.lower() for o in res_wm)
    assert len(res_wm) == 5

    w_wm2 = WallapopManualScraper()
    page_calls2 = {"n": 0}
    known_urls2 = {f"https://es.wallapop.com/item/motu-known-{i}" for i in range(1, 7)}

    async def fake_wm_stop(session, q, proxy, start=0, next_page=None):
        page_calls2["n"] += 1
        return SimpleNamespace(
            offers=[
                ScrapedOffer(product_name=f"He-Man MOTU Origins {i}", price=20.0, url=f"https://es.wallapop.com/item/motu-known-{i}", shop_name="Wallapop")
                for i in range(1, 7)
            ],
            blocked=False,
            next_page="token_page_2",
        )

    with patch.object(w_wm2, "_search_single", side_effect=fake_wm_stop), \
         patch.object(w_wm2, "_load_known_urls", return_value=known_urls2), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        await w_wm2.search("motu")

    assert page_calls2["n"] == 1
    assert w_wm2.is_partial_scan is True


@pytest.mark.asyncio
async def test_vinted_french_query_rotation_and_watermark_early_stop():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import patch
    from src.infrastructure.scrapers.vinted_scraper import VintedScraper

    q_am = VintedScraper._get_auto_queries(datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc))
    q_pm = VintedScraper._get_auto_queries(datetime(2026, 12, 29, 14, 30, tzinfo=timezone.utc))
    terms_am = [t for t, _ in q_am]
    terms_pm = [t for t, _ in q_pm]
    assert "maitres de l'univers origins" in terms_am
    assert "turtles of grayskull" in terms_am
    assert terms_am[-1] != terms_pm[-1]

    # Watermark early-stop en Vinted: 5/5 ítems conocidos por item_id en página 1 -> NO pide página 2
    v = VintedScraper()
    v.max_pages = 3
    html = "".join(
        f'<a data-testid="product-item-id-{5000 + i}--overlay-link" href="/items/{5000 + i}-he-man-origins" title="He-Man Origins {i}, Marca: Mattel"></a>'
        f'<span data-testid="product-item-id-{5000 + i}--price-text">19,00 €</span>'
        for i in range(5)
    )
    known_vinted_urls = {f"https://www.vinted.es/items/{5000 + i}" for i in range(5)}

    pages_requested: list[int] = []
    mock_session = AsyncMock()

    async def fake_get(url, params=None, headers=None, timeout=30):
        if params and "page" in params:
            pages_requested.append(params["page"])
        return SimpleNamespace(status_code=200, text=html)

    mock_session.get = AsyncMock(side_effect=fake_get)
    mock_session.close = AsyncMock()

    with patch("src.infrastructure.scrapers.vinted_scraper.AsyncSession", return_value=mock_session), \
         patch.object(v, "_load_known_urls", return_value=known_vinted_urls), \
         patch("asyncio.sleep", new_callable=AsyncMock):
        offers = await v.search("motu origins")

    assert pages_requested == [1]
    assert v.is_partial_scan is True
    assert len(offers) == 5
