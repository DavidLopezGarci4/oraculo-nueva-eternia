from typing import List, Optional
import asyncio
import logging
import random
from playwright.async_api import BrowserContext, Page
from bs4 import BeautifulSoup

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer

logger = logging.getLogger(__name__)

class Time4ActionToysDEScraper(BaseScraper):
    """
    Scraper for Time4ActionToys.de (Germany - Specialized Action Figures Shop).
    Fast curl-cffi primary path with automatic Playwright fallback, dedup pagination stop,
    Masterverse/vintage filtering & image_url extraction.
    """
    def __init__(self):
        super().__init__(
            shop_name="Time4ActionToysDE",
            base_url="https://time4actiontoys.de/masters-of-the-universe"
        )

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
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
        max_pages = 10

        for page_num in range(1, max_pages + 1):
            current_url = f"{self.base_url}?p={page_num}"
            html_content = await self._curl_get(current_url)
            if not html_content:
                break

            soup = BeautifulSoup(html_content, 'html.parser')
            items = soup.select('.product-box, .product--box, .product-card, article.product')
            if not items:
                items = soup.select('[class*="product"], .cms-listing-col')
            if not items:
                self._log(f"📄 [{self.shop_name}] Página {page_num}: 0 ofertas extraídas.")
                break

            page_count = 0
            new_urls_on_page = 0
            for item in items:
                a_tag = item.select_one('a[href]')
                raw_href = a_tag.get('href') if a_tag else None
                if raw_href:
                    norm_href = raw_href if raw_href.startswith('http') else f"https://time4actiontoys.de{raw_href}"
                    if norm_href in seen_urls:
                        continue
                    seen_urls.add(norm_href)
                    new_urls_on_page += 1

                prod = self._parse_item(item)
                if prod:
                    products.append(prod)
                    self.items_scraped += 1
                    page_count += 1
            self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

            if new_urls_on_page == 0:
                break

            await asyncio.sleep(0.5)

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
                page_num = 1
                max_pages = 10
                
                while page_num <= max_pages:
                    current_url = f"{self.base_url}?p={page_num}"
                    logger.info(f"[{self.spider_name}] Scraping page {page_num}: {current_url}")
                    
                    if not await self._safe_navigate(page, current_url):
                        break
                    
                    await self._random_sleep(1.5, 3.0)
                    
                    html_content = await page.content()
                    soup = BeautifulSoup(html_content, 'html.parser')
                    
                    items = soup.select('.product-box, .product--box, .product-card, article.product')
                    if not items:
                        items = soup.select('[class*="product"], .cms-listing-col')
                    
                    logger.info(f"[{self.spider_name}] Found {len(items)} items on page {page_num}")
                    
                    if not items:
                        self._log(f"📄 [{self.shop_name}] Página {page_num}: 0 ofertas extraídas.")
                        break
                    
                    page_count = 0
                    new_urls_on_page = 0
                    for item in items:
                        a_tag = item.select_one('a[href]')
                        raw_href = a_tag.get('href') if a_tag else None
                        if raw_href:
                            norm_href = raw_href if raw_href.startswith('http') else f"https://time4actiontoys.de{raw_href}"
                            if norm_href in seen_urls:
                                continue
                            seen_urls.add(norm_href)
                            new_urls_on_page += 1

                        prod = self._parse_item(item)
                        if prod:
                            products.append(prod)
                            self.items_scraped += 1
                            page_count += 1
                    self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

                    if new_urls_on_page == 0:
                        break
                    
                    page_num += 1
                        
            except Exception as e:
                logger.error(f"[{self.spider_name}] Critical Error: {e}", exc_info=True)
                self._log(f"❌ [{self.shop_name}] Error crítico: {e}", level="error")
                self.errors += 1
            finally:
                await browser.close()
                
        return products

    def _parse_item(self, item) -> Optional[ScrapedOffer]:
        try:
            a_tag = item.select_one('a[href]')
            if not a_tag:
                return None
            
            link = a_tag.get('href')
            if not link.startswith('http'):
                link = f"https://time4actiontoys.de{link}"
            
            title_tag = item.select_one('.product-name, .product--title, .product-title, h2, h3')
            name = title_tag.get_text(strip=True) if title_tag else a_tag.get('title', '')
            
            if not name or len(name) < 5:
                return None

            low_name = name.lower()
            if check_is_vintage(name) or "masterverse" in low_name or "funko" in low_name or is_excluded_motu_merchandise(name, link):
                return None
            
            price_tag = item.select_one('.product-price, .product--price, .price')
            price_val = 0.0
            if price_tag:
                list_price_tag = price_tag.select_one('.list-price')
                if list_price_tag:
                    list_price_tag.decompose()
                price_val = self._normalize_price(price_tag.get_text(strip=True))
            
            if price_val == 0.0:
                return None

            img_url: Optional[str] = None
            img_tag = item.select_one('img')
            if img_tag:
                cand = img_tag.get('data-src') or img_tag.get('src')
                if cand and not cand.startswith('data:'):
                    img_url = cand if cand.startswith('http') else f"https://time4actiontoys.de{cand}"
            
            is_avl = True
            if item.select_one('.is--not-available, .out-of-stock, .sold-out'):
                is_avl = False
            
            item_text = item.get_text(strip=True).lower()
            if any(term in item_text for term in ["vorbestellung", "erscheint am", "nicht lieferbar", "ausverkauft"]):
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
