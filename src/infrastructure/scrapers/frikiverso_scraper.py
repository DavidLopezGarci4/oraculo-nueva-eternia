from typing import List, Optional
import asyncio
import logging
import urllib.parse
from playwright.async_api import BrowserContext, Page
from bs4 import BeautifulSoup

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper
from src.infrastructure.scrapers.base import ScrapedOffer
from src.infrastructure.scrapers.prestashop_json_utils import crawl_prestashop_json_urls

# Configure Logger
logger = logging.getLogger(__name__)

class FrikiversoScraper(BaseScraper):
    """
    Scraper for Frikiverso (PrestaShop).
    Fast curl-cffi primary path with ES+EN MOTU queries and automatic Playwright fallback.
    """
    AUTO_URLS = [
        "https://frikiverso.es/es/buscar?controller=search&s=masters+del+universo",
        "https://frikiverso.es/es/buscar?controller=search&s=masters+of+the+universe",
    ]

    def __init__(self):
        super().__init__(shop_name="Frikiverso", base_url=self.AUTO_URLS[0])

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
        if query and query not in ("auto", "*") and check_is_vintage(query):
            self._log(f"🚫 Frikiverso: Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []

        if query and query not in ("auto", "*"):
            encoded = urllib.parse.quote_plus(query)
            target_urls = [f"https://frikiverso.es/es/buscar?controller=search&s={encoded}"]
        else:
            target_urls = list(self.AUTO_URLS)

        products: List[ScrapedOffer] = []
        seen_urls = set()

        try:
            # 1. Native PrestaShop AJAX JSON (lightweight + EAN-13)
            products = await crawl_prestashop_json_urls(self, target_urls, seen_urls, max_pages=10)

            # 2. Fast HTML path vía curl-cffi
            if not products and not self.blocked:
                products = await self._search_curl(target_urls, seen_urls)

            # 3. Fallback automático a Playwright si curl-cffi no obtuvo resultados
            if not products and not self.blocked:
                products = await self._search_playwright(target_urls, seen_urls)
        finally:
            await self._close_http_session()

        self._log(f"📊 [{self.shop_name}] Total extraído: {len(products)} ofertas.")
        return products

    async def _search_curl(self, target_urls: List[str], seen_urls: set) -> List[ScrapedOffer]:
        products: List[ScrapedOffer] = []
        max_pages = 10

        for start_url in target_urls:
            current_url = start_url
            page_num = 1
            while current_url and page_num <= max_pages:
                html_content = await self._curl_get(current_url)
                if not html_content:
                    break

                soup = BeautifulSoup(html_content, 'html.parser')
                items = soup.select('article.js-product-miniature, article.ajax_block_product, article.product-miniature')
                if not items:
                    break

                page_count = 0
                for item in items:
                    prod = self._parse_html_item(item)
                    if prod and prod.url not in seen_urls:
                        seen_urls.add(prod.url)
                        products.append(prod)
                        self.items_scraped += 1
                        page_count += 1
                self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

                next_tag = soup.select_one('a.next.js-search-link, .pagination a.next, a[rel="next"]')
                if next_tag and next_tag.get('href') and 'javascript' not in next_tag.get('href'):
                    next_url = next_tag.get('href')
                    if next_url.startswith('/'):
                        next_url = f"https://frikiverso.es{next_url}"
                    if next_url == current_url or page_count == 0:
                        break
                    current_url = next_url
                    page_num += 1
                    await asyncio.sleep(0.5)
                else:
                    break

        return products

    async def _search_playwright(self, target_urls: List[str], seen_urls: set) -> List[ScrapedOffer]:
        from playwright.async_api import async_playwright
        products: List[ScrapedOffer] = []
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(user_agent=self._get_random_header()["User-Agent"])
            page = await context.new_page()
            
            try:
                max_pages = 25
                for start_url in target_urls:
                    current_url = start_url
                    page_num = 1
                    while current_url and page_num <= max_pages:
                        logger.info(f"[{self.spider_name}] Scraping page {page_num}: {current_url}")
                        
                        if not await self._safe_navigate(page, current_url):
                            break
                        
                        await self._handle_popups(page)
                        await asyncio.sleep(2.0) 
                        
                        # Human-like interaction (Kaizen Hardening)
                        await page.mouse.wheel(0, 500)
                        await asyncio.sleep(1.0)
                        
                        html_content = await page.content()
                        soup = BeautifulSoup(html_content, 'html.parser')
                        
                        items = soup.select('article.js-product-miniature, article.ajax_block_product, article.product-miniature')
                        logger.info(f"[{self.spider_name}] Found {len(items)} items on page {page_num}")
                        
                        if not items:
                            self._log(f"📄 [{self.shop_name}] Página {page_num}: 0 ofertas extraídas.")
                            break

                        page_count = 0
                        for item in items:
                            prod = self._parse_html_item(item)
                            if prod and prod.url not in seen_urls:
                                seen_urls.add(prod.url)
                                products.append(prod)
                                self.items_scraped += 1
                                page_count += 1
                        self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")
                        
                        # Pagination
                        next_tag = soup.select_one('a.next.js-search-link, .pagination a.next, a[rel="next"]')
                        if next_tag and next_tag.get('href') and 'javascript' not in next_tag.get('href'):
                            next_url = next_tag.get('href')
                            if next_url.startswith('/'):
                                next_url = f"https://frikiverso.es{next_url}"
                            if next_url == current_url or page_count == 0:
                                break
                            current_url = next_url
                            page_num += 1
                        else:
                            break
                        
            except Exception as e:
                logger.error(f"[{self.spider_name}] Critical Error: {e}", exc_info=True)
                self._log(f"❌ [{self.shop_name}] Error crítico: {e}", level="error")
                self.errors += 1
            finally:
                await browser.close()
                
        return products

    def _parse_html_item(self, item) -> Optional[ScrapedOffer]:
        try:
            # 1. Link & Name (preferir title completo si el texto está truncado)
            a_tag = item.select_one('.product-title a, h3.s_title_block a, h3.product-title a')
            if not a_tag: return None
            
            link = a_tag.get('href')
            raw_name = a_tag.get_text(strip=True)
            title_attr = (a_tag.get('title') or '').strip()
            name = title_attr if (raw_name.endswith(('...', '…')) and title_attr) else (raw_name or title_attr)
            if not name or check_is_vintage(name) or "masterverse" in name.lower() or is_excluded_motu_merchandise(name, link or ""):
                return None
            
            if link and link.startswith('/'):
                 link = f"https://frikiverso.es{link}"

            # 2. Price (PrestaShop Text Pattern)
            price_val = 0.0
            price_span = item.select_one('.product-price-and-shipping .price, span.price')
            
            if price_span:
                # Text parsing "25,32 €"
                raw_txt = price_span.get_text(strip=True)
                price_val = self._normalize_price(raw_txt)
            
            if price_val == 0.0:
                # Try to find price in meta tags within the article
                meta_price = item.select_one('meta[itemprop="price"]')
                if meta_price and meta_price.has_attr('content'):
                    try:
                        price_val = float(meta_price['content'].replace(',', '.'))
                    except:
                        pass

            if price_val == 0.0:
                return None

            # 3. Availability
            is_avl = True
            
            # Selector-based check (Existing classes)
            if item.select_one('.product-flag.out_of_stock, .out-of-stock, .product-unavailable, .available-from-date'):
                is_avl = False
            
            # Text-based check (Robustness Kaizen)
            # PrestaShop items might have "Agotado" or "Reservar" on the image or button
            item_text = item.get_text(strip=True).lower()
            if any(term in item_text for term in ["agotado", "no disponible", "reservar", "próximamente", "avísame"]):
                is_avl = False
            
            # 4. Image
            img_tag = item.select_one('.product-thumbnail img, img')
            img_url = None
            if img_tag:
                 img_url = img_tag.get('data-src') or img_tag.get('src')
                 if img_url and img_url.startswith('/'):
                     img_url = f"https://frikiverso.es{img_url}"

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

    async def _handle_popups(self, page: Page):
        """
        Frikiverso specific: Close cookie banners and newsletter popups.
        """
        try:
            # Cookie Consent (CookieScript)
            accept_cookies = page.locator("#cookiescript_accept")
            if await accept_cookies.is_visible(timeout=3000):
                logger.info(f"[{self.spider_name}] 🍪 Accepting cookies...")
                await accept_cookies.click()
                await asyncio.sleep(0.5)

            # Newsletter popup
            close_btn = page.locator(".newsletter-popup button.close, .newsletter-close, button[aria-label='Close'], #st_newsletter_popup .close")
            if await close_btn.is_visible(timeout=2000):
                logger.info(f"[{self.spider_name}] 🤫 Closing newsletter popup...")
                await close_btn.click()
                await asyncio.sleep(0.5)
        except Exception:
            pass

    async def _scrape_detail(self, page: Page, url: str) -> dict:
        """
        Frikiverso specific: Extract EAN from detail page.
        """
        if not await self._safe_navigate(page, url):
            return {}
        
        try:
            # Audit showed it's inside .product-prices near a <strong>EAN:</strong>
            # We'll use JS for precision
            ean = await page.evaluate("""() => {
                const label = Array.from(document.querySelectorAll('strong')).find(st => st.textContent.includes('EAN:'));
                return label ? label.parentElement.innerText.replace('EAN:', '').trim() : null;
            }""")
            return {"ean": ean} if ean else {}
        except Exception:
            return {}
