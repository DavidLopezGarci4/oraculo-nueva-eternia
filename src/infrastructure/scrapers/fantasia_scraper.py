from typing import List, Optional
import asyncio
import logging
import os
from playwright.async_api import BrowserContext, Page
from bs4 import BeautifulSoup

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer
from src.infrastructure.scrapers.prestashop_json_utils import crawl_prestashop_json_urls

# Configure Logger
logger = logging.getLogger(__name__)

class FantasiaScraper(BaseScraper):
    """
    Scraper for Fantasia Personajes (PrestaShop).
    Uses fast curl-cffi impersonation with automatic fallback to Playwright
    only when not blocked by anti-bot/Cloudflare challenges, plus direct tracking
    of known catalog items.
    """
    AUTO_SEARCH_URLS: List[str] = [
        "https://fantasiapersonajes.es/busqueda?controller=search&s=masters+of+the+universe&resultsPerPage=96",
        "https://fantasiapersonajes.es/busqueda?controller=search&s=turtles+of+grayskull&resultsPerPage=36",
    ]
    KNOWN_PRODUCT_URLS: List[str] = [
        "https://fantasiapersonajes.es/masters-of-the-universe-origins-man-at-arms-14-cm-mattel"
    ]

    def __init__(self):
        super().__init__(
            shop_name="Fantasia Personajes",
            base_url="https://fantasiapersonajes.es/busqueda?controller=search&s=masters+of+the+universe+origins&resultsPerPage=36"
        )

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
        import urllib.parse

        self.blocked = False
        if query and query not in ("auto", "*") and check_is_vintage(query):
            self._log(f"🚫 [{self.spider_name}] Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []

        products: List[ScrapedOffer] = []
        seen_urls = set()

        # 1. Resolve search URLs
        if query and query not in ("auto", "*"):
            encoded = urllib.parse.quote_plus(query)
            search_urls = [f"https://fantasiapersonajes.es/busqueda?controller=search&s={encoded}&resultsPerPage=96"]
        else:
            search_urls = list(self.AUTO_SEARCH_URLS)
        search_url = search_urls[0]

        # 2. Try Native PrestaShop AJAX JSON first (lightweight + EAN-13), then fast HTML curl-cffi
        try:
            json_offers = await crawl_prestashop_json_urls(self, search_urls, seen_urls, max_pages=10)
            products.extend(json_offers)

            if not products and not self.blocked:
                for base_search_url in search_urls:
                    if self.blocked:
                        break
                    current_url = base_search_url
                    page_num = 1
                    max_pages = 10

                    while current_url and page_num <= max_pages:
                        self._log(f"📡 [{self.spider_name}] Escaneando página {page_num}...")
                        html = await self._curl_get(current_url)
                        if not html:
                            break

                        soup = BeautifulSoup(html, 'html.parser')
                        items = soup.select('article.product-miniature, .product-miniature')
                        page_count = 0
                        if not items:
                            # Check JSON-LD fallback
                            json_prods = self._extract_from_json_ld(soup)
                            for jp in json_prods:
                                if (
                                    jp.url not in seen_urls
                                    and not check_is_vintage(jp.product_name)
                                    and "masterverse" not in jp.product_name.lower()
                                    and not is_excluded_motu_merchandise(jp.product_name, jp.url)
                                ):
                                    seen_urls.add(jp.url)
                                    products.append(jp)
                                    self.items_scraped += 1
                                    page_count += 1
                        else:
                            for item in items:
                                prod = self._parse_html_item(item)
                                if (
                                    prod
                                    and prod.url not in seen_urls
                                    and not check_is_vintage(prod.product_name)
                                    and "masterverse" not in prod.product_name.lower()
                                    and not is_excluded_motu_merchandise(prod.product_name, prod.url)
                                ):
                                    seen_urls.add(prod.url)
                                    products.append(prod)
                                    self.items_scraped += 1
                                    page_count += 1
                        self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

                        # Pagination
                        next_tag = soup.select_one('a.next.js-search-link, li.next a')
                        if next_tag and next_tag.get('href') and 'javascript:void' not in next_tag.get('href'):
                            next_url = next_tag.get('href')
                            if next_url.startswith('/'):
                                next_url = f"https://fantasiapersonajes.es{next_url}"
                            if next_url == current_url:
                                break
                            current_url = next_url
                            page_num += 1
                            await asyncio.sleep(0.5)
                        else:
                            break

            # Fail-fast si Cloudflare/CAPTCHA bloqueó la búsqueda: evitar golpear URLs directas o Playwright
            if self.blocked and not products:
                api_offers = await self._search_api_fallbacks(query)
                if api_offers:
                    self.blocked = False
                    self.items_scraped += len(api_offers)
                    self._log(f"📊 [{self.shop_name}] Total extraído: {len(api_offers)} ofertas.")
                    return api_offers
                self._log(
                    f"🛡️ [{self.spider_name}] Bloqueo Cloudflare/CAPTCHA activo en origen (HTTP 403). Abortando incursión para preservar ofertas activas.",
                    level="warning",
                )
                self._log(f"📊 [{self.shop_name}] Total extraído: 0 ofertas.")
                return []

            # 3. Process known catalog items that might be hidden from search (solo en modo auto y sin bloqueo)
            if not self.blocked and query in ("auto", "*"):
                for direct_url in self.KNOWN_PRODUCT_URLS:
                    if direct_url not in seen_urls:
                        p_html = await self._curl_get(direct_url)
                        if self.blocked:
                            break
                        if p_html:
                            p_soup = BeautifulSoup(p_html, 'html.parser')
                            p_prod = self._parse_product_page(p_soup, direct_url)
                            if p_prod and p_prod.url not in seen_urls and not check_is_vintage(p_prod.product_name):
                                seen_urls.add(p_prod.url)
                                products.append(p_prod)
                                self.items_scraped += 1

            if products:
                self._log(f"📊 [{self.shop_name}] Total extraído: {len(products)} ofertas.")
                return products

        except Exception as e:
            logger.warning(f"[{self.spider_name}] Fast crawl encountered error: {e}. Falling back to Playwright.")
        finally:
            await self._close_http_session()

        if self.blocked:
            api_offers = await self._search_api_fallbacks(query)
            if api_offers:
                self.blocked = False
                self.items_scraped += len(api_offers)
                self._log(f"📊 [{self.shop_name}] Total extraído: {len(api_offers)} ofertas.")
                return api_offers
            self._log(f"📊 [{self.shop_name}] Total extraído: 0 ofertas.")
            return []

        # Fallback to Playwright solo si curl-cffi devolvió 0 resultados sin bloqueo explícito
        pw_offers = await self._search_playwright(search_url)
        if not pw_offers:
            api_offers = await self._search_api_fallbacks(query)
            if api_offers:
                self.blocked = False
                self.items_scraped += len(api_offers)
                self._log(f"📊 [{self.shop_name}] Total extraído: {len(api_offers)} ofertas.")
                return api_offers
        return pw_offers

    async def _search_api_fallbacks(self, query: str) -> List[ScrapedOffer]:
        """Opciones 3 y 4 (Aditivas): Feed de catálogo oficial y Google Shopping/Search Index API."""
        from src.infrastructure.scrapers.catalog_api_providers import (
            fetch_google_shopping_api_offers,
            fetch_product_feed_offers,
        )

        feed_url = os.environ.get("FANTASIA_FEED_URL")
        if feed_url:
            self._log(f"📦 [{self.spider_name}] [Opción 3 Feed API]: Consultando feed de catálogo...")
            feed_offers = await fetch_product_feed_offers(
                feed_url=feed_url,
                shop_name=self.shop_name,
                currency="EUR",
                log_callback=self._log,
            )
            if feed_offers:
                return feed_offers

        queries = (
            ["masters of the universe origins", "masters del universo origins"]
            if not query or query in ("auto", "*")
            else [query]
        )
        return await fetch_google_shopping_api_offers(
            shop_name=self.shop_name,
            domain_filter="fantasiapersonajes.es",
            merchant_aliases=["fantasia personajes", "fantasía personajes", "fantasiapersonajes"],
            queries=queries,
            country="es",
            hl="es",
            source_type="Retail",
            sale_type="Retail",
            log_callback=self._log,
        )

    async def _search_playwright(self, search_url: str) -> List[ScrapedOffer]:
        from playwright.async_api import async_playwright
        products: List[ScrapedOffer] = []
        seen_urls = set()

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(user_agent=self._get_random_header()["User-Agent"])
            page = await context.new_page()

            try:
                current_url = search_url
                page_num = 1
                max_pages = 10

                while current_url and page_num <= max_pages:
                    self._log(f"🧭 [{self.spider_name}] [Playwright] Explorando página {page_num}...")

                    if not await self._safe_navigate(page, current_url):
                        break

                    html_content = await page.content()
                    if self._detect_block(html_content):
                        self._log(
                            f"🛡️ [{self.spider_name}] Desafío anti-bot detectado en Playwright. Abortando.",
                            level="warning",
                        )
                        self.blocked = True
                        break

                    await self._handle_popups(page)
                    await asyncio.sleep(1.0)

                    html_content = await page.content()
                    soup = BeautifulSoup(html_content, 'html.parser')

                    items = soup.select('article.product-miniature, .product-miniature')
                    page_count = 0
                    for item in items:
                        prod = self._parse_html_item(item)
                        if prod and prod.url not in seen_urls and not check_is_vintage(prod.product_name):
                            seen_urls.add(prod.url)
                            products.append(prod)
                            self.items_scraped += 1
                            page_count += 1
                    self._log(f"📄 [{self.shop_name}] Página {page_num} [Playwright]: {page_count} ofertas extraídas.")

                    next_tag = soup.select_one('a.next.js-search-link, li.next a')
                    if next_tag and next_tag.get('href') and 'javascript:void' not in next_tag.get('href'):
                        next_url = next_tag.get('href')
                        if next_url.startswith('/'):
                            next_url = f"https://fantasiapersonajes.es{next_url}"
                        current_url = next_url
                        page_num += 1
                    else:
                        break

            except Exception as e:
                logger.error(f"[{self.spider_name}] Playwright Critical Error: {e}", exc_info=True)
                self.errors += 1
            finally:
                await browser.close()

        self._log(f"📊 [{self.shop_name}] Total extraído: {len(products)} ofertas.")
        return products

    def _parse_product_page(self, soup: BeautifulSoup, url: str) -> Optional[ScrapedOffer]:
        try:
            h1 = soup.select_one('h1[itemprop="name"], h1.h1, h1')
            if not h1:
                return None
            name = h1.get_text(strip=True)

            price_val = 0.0
            price_el = soup.select_one('span[itemprop="price"], .current-price span[itemprop="price"], .current-price span, .product-prices span')
            if price_el:
                if price_el.has_attr('content'):
                    try:
                        price_val = float(price_el['content'].replace(',', '.'))
                    except:
                        pass
                if price_val == 0.0:
                    price_val = self._normalize_price(price_el.get_text(strip=True))

            if price_val == 0.0:
                return None

            is_avl = True
            if soup.select_one('.product-flags .out-of-stock, .product-unavailable'):
                is_avl = False

            item_text = soup.get_text(strip=True).lower()
            if any(term in item_text for term in ["agotado", "no disponible", "sin existencias"]):
                if soup.select_one('.product-unavailable, .out-of-stock'):
                    is_avl = False

            img = soup.select_one('.product-cover img, img[itemprop="image"]')
            img_url = None
            if img:
                img_url = img.get('data-src') or img.get('src')
                if img_url and img_url.startswith('/'):
                    img_url = f"https://fantasiapersonajes.es{img_url}"

            return ScrapedOffer(
                product_name=name,
                price=price_val,
                currency="EUR",
                url=url,
                shop_name=self.spider_name,
                is_available=is_avl,
                image_url=img_url
            )
        except Exception as e:
            logger.warning(f"[{self.spider_name}] Direct product page parse error: {e}")
            return None

    def _parse_html_item(self, item) -> Optional[ScrapedOffer]:
        try:
            # 1. Link & Name
            # Site changed h3 to h2 in current structure
            a_tag = item.select_one('h2.product-title a, h3.product-title a, .product-title a')
            if not a_tag: return None
            
            link = a_tag.get('href')
            raw_name = a_tag.get_text(strip=True)
            title_attr = (a_tag.get('title') or '').strip()
            if (not raw_name or raw_name.endswith(('...', '…'))) and title_attr and not title_attr.endswith(('...', '…')):
                name = title_attr
            else:
                name = raw_name or title_attr
            
            if link and link.startswith('/'):
                 link = f"https://fantasiapersonajes.es{link}"
            if is_excluded_motu_merchandise(name, link or ""):
                return None

            # 2. Price (PrestaShop Content Attribute Pattern)
            price_val = 0.0
            # Current display price selector
            price_span = item.select_one('span.product-price, span.price')
            
            if price_span:
                # Try attribute first (very reliable for EUR)
                if price_span.has_attr('content'):
                    try:
                        price_val = float(price_span['content'].replace(',', '.'))
                    except:
                        pass
                
                # Fallback to text cleaning
                if price_val == 0.0:
                    price_val = self._normalize_price(price_span.get_text(strip=True))
            
            if price_val == 0.0:
                # One last attempt: look for meta[itemprop="price"]
                meta_price = item.select_one('meta[itemprop="price"]')
                if meta_price and meta_price.has_attr('content'):
                    try:
                        price_val = float(meta_price['content'].replace(',', '.'))
                    except:
                        pass
            
            if price_val == 0.0:
                logger.debug(f"[{self.spider_name}] Skipping item {name} - Price could not be parsed.")
                return None

            # 3. Availability
            is_avl = True
            
            # Selector-based check (Existing classes)
            if item.select_one('.product-flags .out-of-stock, .product-unavailable, .available-from-date'):
                is_avl = False
            
            # Text-based check (Robustness Kaizen)
            item_text = item.get_text(strip=True).lower()
            if any(term in item_text for term in ["agotado", "no disponible", "reservar", "próximamente", "sin existencias"]):
                is_avl = False
            
            # 4. Image
            img_tag = item.select_one('img')
            img_url = None
            if img_tag:
                 img_url = img_tag.get('data-src') or img_tag.get('src') 
                 if img_url and img_url.startswith('/'):
                     img_url = f"https://fantasiapersonajes.es{img_url}"

            return ScrapedOffer(
                product_name=name,
                price=price_val,
                currency="EUR",
                url=link,
                shop_name=self.spider_name,
                is_available=is_avl,
                image_url=img_url
            )
        except Exception as e:
            logger.warning(f"[{self.spider_name}] Item parsing error: {e}")
            return None

    def _extract_from_json_ld(self, soup) -> List[ScrapedOffer]:
        """
        Attempts to parse schema.org JSON-LD data.
        Looking for @type: ItemList or list of Product.
        """
        import json
        scraped = []
        try:
            scripts = soup.find_all('script', type='application/ld+json')
            for script in scripts:
                try:
                    data = json.loads(script.get_text(strip=True))
                    
                    # Normalizing list vs dict
                    if isinstance(data, dict):
                        data_list = [data]
                    else:
                        data_list = data
                        
                    for entry in data_list:
                        item_type = entry.get('@type')
                        
                        # Handle "ItemList" which contains "itemListElement"
                        if item_type == 'ItemList' and 'itemListElement' in entry:
                            for pos in entry['itemListElement']:
                                # Sometimes it's just a URL, sometimes a full object
                                item = pos.get('item', {})
                                if item and item.get('@type') == 'Product':
                                    prod = self._parse_json_product(item)
                                    if prod: scraped.append(prod)
                                    
                        # Handle direct "Product"
                        elif item_type == 'Product':
                            prod = self._parse_json_product(entry)
                            if prod: scraped.append(prod)
                            
                except json.JSONDecodeError:
                    continue
        except Exception as e:
            logger.warning(f"[{self.spider_name}] JSON-LD Error: {e}")
            
        return scraped

    def _parse_json_product(self, data: dict) -> Optional[ScrapedOffer]:
        try:
            name = data.get('name')
            link = data.get('url')
            img_url = data.get('image')
            
            # Ensure URL is absolute
            if img_url and isinstance(img_url, list):
                img_url = img_url[0]
            
            # Price parsing from 'offers'
            offers = data.get('offers', {})
            # It can be a list or dict
            if isinstance(offers, list):
                if not offers: return None
                offers = offers[0]
                
            price = offers.get('price')
            currency = offers.get('priceCurrency', 'EUR')
            status = offers.get('availability', 'InStock')
            
            if not name or not price: return None
            
            is_avl = "InStock" in status
            ean_val = None
            import re as _re
            for cand in (data.get('gtin13'), data.get('gtin'), data.get('sku')):
                if cand is not None:
                    digits = _re.sub(r'\D', '', str(cand))
                    if 8 <= len(digits) <= 14:
                        ean_val = digits
                        break
            
            return ScrapedOffer(
                product_name=name,
                price=float(price),
                currency=currency,
                url=link,
                shop_name=self.spider_name,
                is_available=is_avl,
                image_url=img_url,
                ean=ean_val,
            )
        except Exception:
            return None

    async def _scrape_detail(self, page: Page, url: str) -> dict:
        """
        Fantasia specific: Extract EAN/Referencia.
        """
        if not await self._safe_navigate(page, url):
            return {}
        
        try:
            # Selector from audit: .product-reference span[itemprop="sku"]
            ean_tag = page.locator(".product-reference span[itemprop='sku']")
            if await ean_tag.is_visible(timeout=3000):
                ean = await ean_tag.inner_text()
                return {"ean": ean.strip()}
        except Exception:
            pass
        return {}

    async def _handle_popups(self, page: Page):
        """
        Fantasia specific: Close the 'LOGÍSTICA REYES' modal and accept cookies.
        """
        try:
            # 1. Logistics Modal
            # Based on audit, it has a "CERRAR AVISO" button.
            close_modal = page.locator("button:has-text('CERRAR AVISO'), .modal-header .close")
            if await close_modal.is_visible(timeout=3000):
                logger.info(f"[{self.spider_name}] 📦 Closing Logistics modal...")
                await close_modal.click()
                await asyncio.sleep(0.5)

            # 2. Cookie Banner
            accept_cookies = page.locator("button:has-text('ACEPTO')")
            if await accept_cookies.is_visible(timeout=2000):
                logger.info(f"[{self.spider_name}] 🍪 Accepting cookies...")
                await accept_cookies.click()
                await asyncio.sleep(0.5)
        except Exception:
            pass
