from typing import List, Optional
import asyncio
import logging
from playwright.async_api import BrowserContext, Page
from bs4 import BeautifulSoup

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer

logger = logging.getLogger(__name__)

class DeToyboysNLScraper(BaseScraper):
    """
    Scraper for De Toyboys (Netherlands) - European MOTU Collector Shop.
    Fast curl-cffi primary path with automatic Playwright fallback, dedup guard & image_url.
    """
    def __init__(self):
        super().__init__(
            shop_name="DeToyboys",
            base_url="https://detoyboys.nl/en/8489-masters-of-the-universe-origins-mattel"
        )

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
        """
        Executes the scraping logic for De Toyboys.
        """
        seen_urls = set()
        try:
            products = await self._search_curl(seen_urls)
            if not products:
                products = await self._search_playwright(seen_urls)
        finally:
            await self._close_http_session()

        self._log(f"📊 [{self.shop_name}] Total extraído: {len(products)} ofertas.")
        return products

    async def _search_curl(self, seen_urls: set) -> List[ScrapedOffer]:
        products: List[ScrapedOffer] = []
        current_url = self.base_url
        page_num = 1
        max_pages = min(self.max_pages, 10)

        while current_url and page_num <= max_pages:
            html_content = await self._curl_get(current_url)
            if not html_content:
                break

            soup = BeautifulSoup(html_content, 'html.parser')
            items = soup.select('li.ajax_block_product, .product-miniature, .product-card')
            if not items:
                items = soup.select('[data-product-id], .product, li.product')
            if not items:
                break

            page_count = 0
            for item in items:
                prod = self._parse_item(item)
                if prod and prod.url not in seen_urls:
                    seen_urls.add(prod.url)
                    products.append(prod)
                    self.items_scraped += 1
                    page_count += 1
            self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

            if page_count == 0:
                break

            next_btn = soup.select_one('li.pagination_next a, a.next, [rel="next"], .pagination__next')
            if next_btn and next_btn.get('href'):
                next_href = next_btn.get('href')
                next_url = next_href if next_href.startswith('http') else f"https://detoyboys.nl{next_href}"
                if next_url == current_url:
                    break
                current_url = next_url
                page_num += 1
                await asyncio.sleep(0.5)
            else:
                break

        return products

    async def _search_playwright(self, seen_urls: set) -> List[ScrapedOffer]:
        from playwright.async_api import async_playwright
        products: List[ScrapedOffer] = []
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=self._get_random_header()["User-Agent"]
            )
            page = await context.new_page()
            
            try:
                current_url = self.base_url
                page_num = 1
                
                while current_url and page_num <= self.max_pages:
                    logger.info(f"[{self.spider_name}] Scraping page {page_num}: {current_url}")
                    
                    if not await self._safe_navigate(page, current_url):
                        break
                    
                    await self._random_sleep(1.5, 3.0)
                    
                    html_content = await page.content()
                    soup = BeautifulSoup(html_content, 'html.parser')
                    
                    items = soup.select('li.ajax_block_product, .product-miniature, .product-card')
                    if not items:
                        items = soup.select('[data-product-id], .product, li.product')
                    
                    logger.info(f"[{self.spider_name}] Found {len(items)} items on page {page_num}")
                    
                    page_count = 0
                    for item in items:
                        prod = self._parse_item(item)
                        if prod and prod.url not in seen_urls:
                            seen_urls.add(prod.url)
                            products.append(prod)
                            self.items_scraped += 1
                            page_count += 1
                    self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

                    if page_count == 0:
                        break
                    
                    next_btn = soup.select_one('li.pagination_next a, a.next, [rel="next"], .pagination__next')
                    if next_btn and next_btn.get('href'):
                        next_href = next_btn.get('href')
                        next_url = next_href if next_href.startswith('http') else f"https://detoyboys.nl{next_href}"
                        if next_url == current_url:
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

    def _parse_item(self, item) -> Optional[ScrapedOffer]:
        try:
            a_tag = item.select_one('a[href]') or item
            link = a_tag.get('href') if hasattr(a_tag, 'get') else None
            
            if not link:
                return None
            
            if not link.startswith('http'):
                link = f"https://detoyboys.nl{link}"
            
            title_tag = item.select_one('a.product-name, .product-title, .product-name, h2, h3, .title')
            name = title_tag.get_text(strip=True) if title_tag else "Unknown"
            if check_is_vintage(name) or "masterverse" in name.lower() or is_excluded_motu_merchandise(name, link):
                return None
            
            price_tag = item.select_one('span.price.product-price, .price, .product-price, [data-price]')
            price_val = 0.0
            if price_tag:
                price_val = self._normalize_price(price_tag.get_text(strip=True))
            
            if price_val == 0.0:
                return None

            img_url: Optional[str] = None
            img_tag = item.select_one('img')
            if img_tag:
                cand = img_tag.get('data-src') or img_tag.get('src')
                if cand and not cand.startswith('data:'):
                    img_url = cand if cand.startswith('http') else f"https://detoyboys.nl{cand}"
            
            is_avl = True
            if item.select_one('.out-of-stock, .sold-out, .unavailable, .product-unavailable'):
                is_avl = False
            
            item_text = item.get_text(strip=True).lower()
            if any(term in item_text for term in ["sold out", "out of stock", "no disponible", "unavailable", "coming soon"]):
                is_avl = False
            
            return ScrapedOffer(
                product_name=name,
                price=price_val,
                currency="EUR",
                url=link,
                shop_name=self.spider_name,
                image_url=img_url,
                is_available=is_avl
            )
        except Exception as e:
            logger.warning(f"[{self.spider_name}] Item parsing error: {e}")
            return None
