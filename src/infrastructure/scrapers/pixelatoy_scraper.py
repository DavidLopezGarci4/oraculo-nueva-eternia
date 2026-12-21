from typing import List, Optional
import asyncio
import json
import logging
import re
from playwright.async_api import BrowserContext, Page
from bs4 import BeautifulSoup

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper
from src.infrastructure.scrapers.base import ScrapedOffer
from src.infrastructure.scrapers.prestashop_json_utils import crawl_prestashop_json_urls

# Configure Logger
logger = logging.getLogger(__name__)

class PixelatoyScraper(BaseScraper):
    """
    Scraper for Pixelatoy (PrestaShop).
    Fast curl-cffi primary path with automatic Playwright fallback, EAN extraction & stock text check.
    """
    def __init__(self):
        super().__init__(shop_name="Pixelatoy", base_url="https://www.pixelatoy.com/es/309-masters-del-universo")

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
        if query and query.lower() not in ("auto", "*") and check_is_vintage(query):
            self._log(f"🚫 Pixelatoy: Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []

        if not query or query.lower() == "auto":
            start_url = self.base_url
        else:
            start_url = f"https://www.pixelatoy.com/es/busqueda?s={query.replace(' ', '+')}"

        seen_urls = set()
        try:
            products = await crawl_prestashop_json_urls(self, [start_url], seen_urls, max_pages=10)
            if not products and not self.blocked:
                products = await self._search_curl(start_url, seen_urls)
            if not products and not self.blocked:
                products = await self._search_playwright(start_url, seen_urls)
        finally:
            await self._close_http_session()

        self._log(f"📊 [{self.shop_name}] Total extraído: {len(products)} ofertas.")
        return products

    @staticmethod
    def _extract_ean_map(soup: BeautifulSoup) -> dict:
        """Extrae mapeos URL -> EAN-13 desde JSON-LD embebido en el HTML si existe."""
        ean_map = {}
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.get_text(strip=True))
                entries = data if isinstance(data, list) else [data]
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    items = []
                    if entry.get("@type") == "ItemList":
                        for pos in entry.get("itemListElement", []):
                            it = pos.get("item") if isinstance(pos, dict) else None
                            if isinstance(it, dict):
                                items.append(it)
                    elif entry.get("@type") == "Product":
                        items.append(entry)
                    for it in items:
                        url = str(it.get("url") or "").strip()
                        raw_ean = str(it.get("gtin13") or it.get("gtin") or it.get("ean") or "").strip()
                        digits = re.sub(r"\D", "", raw_ean)
                        if url and 8 <= len(digits) <= 14:
                            ean_map[url] = digits
            except Exception:
                continue
        return ean_map

    async def _search_curl(self, start_url: str, seen_urls: set) -> List[ScrapedOffer]:
        products: List[ScrapedOffer] = []
        current_url = start_url
        page_num = 1
        max_pages = 10

        while current_url and page_num <= max_pages:
            html_content = await self._curl_get(current_url)
            if not html_content:
                break

            soup = BeautifulSoup(html_content, 'html.parser')
            items = soup.select('article.product-miniature, article.js-product-miniature, .product-miniature')
            if not items:
                break

            ean_map = self._extract_ean_map(soup)
            page_count = 0
            for item in items:
                prod = self._parse_html_item(item, ean_map=ean_map)
                if prod and prod.url not in seen_urls:
                    seen_urls.add(prod.url)
                    products.append(prod)
                    self.items_scraped += 1
                    page_count += 1
            self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

            next_tag = soup.select_one('a.next.js-search-link, .pagination .next a, a#infinity-url')
            if next_tag and next_tag.get('href') and 'javascript:void' not in next_tag.get('href'):
                new_url = next_tag.get('href')
                if new_url.startswith('/'):
                    new_url = f"https://www.pixelatoy.com{new_url}"
                if new_url == current_url or page_count == 0:
                    break
                current_url = new_url
                page_num += 1
                await asyncio.sleep(0.5)
            else:
                break

        return products

    async def _search_playwright(self, start_url: str, seen_urls: set) -> List[ScrapedOffer]:
        from playwright.async_api import async_playwright
        products: List[ScrapedOffer] = []
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(user_agent=self._get_random_header()["User-Agent"])
            page = await context.new_page()
            
            try:
                current_url = start_url
                page_num = 1
                max_pages = 10 
                
                while current_url and page_num <= max_pages:
                    logger.info(f"[{self.spider_name}] Scraping page {page_num}: {current_url}")
                    
                    if not await self._safe_navigate(page, current_url):
                        break
                    
                    await self._handle_popups(page)
                    try:
                        await page.wait_for_selector("article.product-miniature", timeout=10000)
                    except:
                        logger.warning(f"[{self.spider_name}] Timeout waiting for product-miniature on {current_url}")
                    
                    html_content = await page.content()
                    soup = BeautifulSoup(html_content, 'html.parser')
                    
                    items = soup.select('article.product-miniature, article.js-product-miniature, .product-miniature')
                    logger.info(f"[{self.spider_name}] Found {len(items)} items on page {page_num}")
                    
                    if not items:
                        if "mmm...eso de momento no lo tenemos" in html_content:
                            logger.info(f"[{self.spider_name}] No results message detected.")
                        self._log(f"📄 [{self.shop_name}] Página {page_num}: 0 ofertas extraídas.")
                        break

                    ean_map = self._extract_ean_map(soup)
                    page_count = 0
                    for item in items:
                        prod = self._parse_html_item(item, ean_map=ean_map)
                        if prod and prod.url not in seen_urls:
                            seen_urls.add(prod.url)
                            products.append(prod)
                            self.items_scraped += 1
                            page_count += 1
                    self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")
                    
                    next_tag = soup.select_one('a.next.js-search-link, .pagination .next a, a#infinity-url')
                    if next_tag and next_tag.get('href') and 'javascript:void' not in next_tag.get('href'):
                        new_url = next_tag.get('href')
                        if new_url.startswith('/'):
                            new_url = f"https://www.pixelatoy.com{new_url}"
                        if new_url == current_url or page_count == 0:
                            break
                        current_url = new_url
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

    def _parse_html_item(self, item, ean_map: Optional[dict] = None) -> Optional[ScrapedOffer]:
        try:
            # 1. Link & Name
            a_tag = item.select_one('.product-title a, h3.product-title a, a.product-thumbnail')
            if not a_tag: return None
            
            link = a_tag.get('href')
            name_tag = item.select_one('.product-title, h3.product-title')
            raw_name = name_tag.get_text(strip=True) if name_tag else ""
            title_attr = (a_tag.get('title') or '').strip()
            name = title_attr if (raw_name.endswith(('...', '…')) and title_attr) else raw_name
            
            if not name:
                img_alt = item.select_one('img')
                name = img_alt.get('alt', '').strip() if img_alt else ""
            
            if not name or not link: return None
            if check_is_vintage(name) or "masterverse" in name.lower() or is_excluded_motu_merchandise(name, link):
                return None
            
            if link and link.startswith('/'):
                 link = f"https://www.pixelatoy.com{link}"

            # 2. Price
            price_val = 0.0
            price_span = item.select_one('.product-price, span.product-price, span.price')
            
            if price_span:
                if price_span.has_attr('content'):
                    try:
                        price_val = float(price_span['content'].replace(',', '.'))
                    except:
                        pass
                
                if price_val == 0.0:
                    raw_text = price_span.get_text(strip=True)
                    price_val = self._normalize_price(raw_text)
            
            if price_val == 0.0:
                 meta_price = item.select_one('meta[itemprop="price"]')
                 if meta_price and meta_price.has_attr('content'):
                     try:
                         price_val = float(meta_price['content'].replace(',', '.'))
                     except:
                         pass

            if price_val == 0.0:
                return None

            # 3. Availability (clases CSS + texto)
            is_avl = True
            if item.select_one('.product-unavailable, .out-of-stock'):
                is_avl = False
            else:
                item_txt = item.get_text(" ", strip=True).lower()
                if any(t in item_txt for t in ("agotado", "sin stock", "no disponible", "sin existencias")):
                    is_avl = False
            
            # 4. Image
            img_tag = item.select_one('img')
            img_url = None
            if img_tag:
                 img_url = img_tag.get('data-src') or img_tag.get('src') 
                 if img_url and img_url.startswith('/'):
                     img_url = f"https://www.pixelatoy.com{img_url}"

            # 5. EAN (JSON-LD map o atributo data-ean / gtin)
            ean_val = ean_map.get(link) if ean_map else None
            if not ean_val:
                for attr in ("data-ean", "data-ean13", "data-gtin"):
                    cand = item.get(attr)
                    if cand:
                        digits = re.sub(r"\D", "", str(cand))
                        if 8 <= len(digits) <= 14:
                            ean_val = digits
                            break

            return ScrapedOffer(
                product_name=name,
                price=price_val,
                currency="EUR",
                url=link,
                shop_name=self.spider_name,
                is_available=is_avl,
                image_url=img_url,
                ean=ean_val,
            )
        except Exception as e:
            logger.warning(f"[{self.spider_name}] Item parsing error: {e}")
            return None

    async def _scrape_detail(self, page: Page, url: str) -> dict:
        """
        Pixelatoy specific: Extract EAN/Referencia.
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
        Pixelatoy specific: Close cookie banners and newsletters.
        """
        try:
            # Common PrestaShop cookie accept button + Pixelatoy specific
            accept_btn = page.locator("#iqitcookielaw-accept, button:has-text('ACEPTAR'), .btn-primary:has-text('Aceptar'), button[aria-label='Accept']")
            if await accept_btn.is_visible(timeout=3000):
                logger.info(f"[{self.spider_name}] 🍪 Accepting cookies...")
                await accept_btn.click()
                await asyncio.sleep(0.5)
            
            # Additional newsletter check (iqitnewsletter)
            close_newsletter = page.locator(".iqitnewsletter-close, #iqitnewsletter-close")
            if await close_newsletter.is_visible(timeout=2000):
                logger.info(f"[{self.spider_name}] 📧 Closing newsletter...")
                await close_newsletter.click()
        except Exception:
            pass
