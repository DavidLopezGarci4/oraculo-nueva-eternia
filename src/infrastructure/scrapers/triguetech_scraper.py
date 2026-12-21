import asyncio
import html as html_lib
import logging
import re
from typing import List, Optional
from bs4 import BeautifulSoup

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise, validate_motu_relevance
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer

logger = logging.getLogger(__name__)


class TriguetechScraper(BaseScraper):
    """
    Scraper for Triguetech.es (WooCommerce).
    """

    def __init__(self):
        super().__init__(shop_name="Triguetech", base_url="https://www.triguetech.es")
        # Base url for MOTU Origins catalog
        self.catalog_url = "https://www.triguetech.es/categoria-producto/motu/masters-del-universo-origins/"
        # Search URL if query is explicitly provided
        self.search_url = "https://www.triguetech.es/?s={}&post_type=product"

    async def search(self, query: str) -> List[ScrapedOffer]:
        self._log(f"🕵️‍♂️ Iniciando búsqueda en Triguetech para: {query}")

        if query and query.lower() != "auto":
            if check_is_vintage(query):
                self._log(f"🚫 Triguetech: Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
                return []
            encoded = query.replace(" ", "+")
            start_urls = [self.search_url.format(encoded)]
        else:
            # En 'auto': categoría Origins + búsqueda amplia para capturar sublíneas fuera de carpeta
            start_urls = [
                self.catalog_url,
                self.search_url.format("masters+del+universo"),
            ]

        offers: List[ScrapedOffer] = []
        seen_urls = set()
        try:
            # Estrategia 1 (Aditiva): WooCommerce Store REST API pública (EAN/GTIN + stock booleano exacto)
            api_offers = await self._fetch_wc_store_api(query, seen_urls)
            offers.extend(api_offers)

            # Estrategia 2: Escaneo HTML de catálogo + búsqueda (fusión sin duplicados)
            for s_url in start_urls:
                batch = await self._scrape_all_pages_curl(s_url)
                for o in batch:
                    low_name = o.product_name.lower()
                    if (
                        o.url not in seen_urls
                        and not check_is_vintage(o.product_name)
                        and not is_excluded_motu_merchandise(o.product_name, o.url)
                        and "masterverse" not in low_name
                        and "funko" not in low_name
                    ):
                        seen_urls.add(o.url)
                        offers.append(o)
        finally:
            await self._close_http_session()

        self.items_scraped = len(offers)
        self._log(f"📊 [{self.shop_name}] Total extraído: {len(offers)} ofertas.")
        return offers

    # ------------------------------------------------------------------
    # STRATEGY 1: WooCommerce Store REST API (/wp-json/wc/store/v1/products)
    # ------------------------------------------------------------------
    async def _fetch_wc_store_api(self, query: str, seen_urls: set) -> List[ScrapedOffer]:
        if self._is_curl_get_mocked():
            return []

        terms = ["origins", "masters"] if not query or query.lower() == "auto" else [query]
        api_url = f"{self.base_url}/wp-json/wc/store/v1/products"
        offers: List[ScrapedOffer] = []

        for term in terms:
            if self.blocked:
                break
            payload = await self._curl_get_json(api_url, params={"search": term, "per_page": 100})
            if not isinstance(payload, list):
                continue

            term_count = 0
            for item in payload:
                if not isinstance(item, dict):
                    continue
                name = html_lib.unescape(str(item.get("name") or "")).strip()
                link = str(item.get("permalink") or "").strip()
                if not name or not link or link in seen_urls:
                    continue

                low_name = name.lower()
                if (
                    check_is_vintage(name)
                    or is_excluded_motu_merchandise(name, link)
                    or "masterverse" in low_name
                    or "funko" in low_name
                ):
                    continue

                ok_motu, _ = validate_motu_relevance(name, url=link)
                if not ok_motu:
                    continue

                prices = item.get("prices") if isinstance(item.get("prices"), dict) else {}
                raw_price = prices.get("price")
                try:
                    minor_unit = int(prices.get("currency_minor_unit") or 2)
                    price_val = round(int(raw_price) / (10 ** minor_unit), 2) if raw_price is not None else 0.0
                except (TypeError, ValueError):
                    price_val = 0.0
                if price_val <= 0.0:
                    continue

                img_url: Optional[str] = None
                images = item.get("images")
                if isinstance(images, list) and images and isinstance(images[0], dict):
                    cand = images[0].get("src")
                    if isinstance(cand, str) and cand.strip():
                        img_url = cand.strip()

                ean_val: Optional[str] = None
                for cand in (item.get("global_unique_id"), item.get("sku")):
                    if cand:
                        digits = re.sub(r"\D", "", str(cand))
                        if 12 <= len(digits) <= 14:
                            ean_val = digits
                            break

                is_avl = bool(item.get("is_in_stock", True))
                seen_urls.add(link)
                offers.append(
                    ScrapedOffer(
                        product_name=name,
                        price=price_val,
                        url=link,
                        shop_name=self.shop_name,
                        image_url=img_url,
                        ean=ean_val,
                        is_available=is_avl,
                    )
                )
                term_count += 1

            if term_count:
                self._log(f"⚡ [{self.shop_name}] [WC Store API] '{term}': {term_count} ofertas extraídas.")

        return offers

    # ------------------------------------------------------------------
    # STRATEGY: curl-cffi pagination
    # ------------------------------------------------------------------
    async def _scrape_all_pages_curl(self, base_url: str) -> List[ScrapedOffer]:
        offers: List[ScrapedOffer] = []

        for page_num in range(1, self.max_pages + 1):
            if page_num == 1:
                url = base_url
            else:
                if "?" in base_url:
                    # For search results (?s=...)
                    url = f"{base_url}&paged={page_num}"
                else:
                    # For catalog (categoria-producto/...)
                    url = f"{base_url}page/{page_num}/"

            html = await self._curl_get(url)

            if not html:
                break

            page_offers = self._parse_listing(html)
            if not page_offers:
                break

            offers.extend(page_offers)
            self._log(f"📄 [{self.shop_name}] Página {page_num}: {len(page_offers)} ofertas extraídas.")

            # Stop if no next page link
            soup = BeautifulSoup(html, "html.parser")
            # In WooCommerce, pagination usually has class 'next' and 'page-numbers'
            next_link = soup.select_one("a.next.page-numbers")
            if not next_link:
                break

            await self._random_sleep(0.8, 2.0)

        return offers

    # ------------------------------------------------------------------
    # HTML parsing
    # ------------------------------------------------------------------
    def _parse_listing(self, html: str) -> List[ScrapedOffer]:
        soup = BeautifulSoup(html, "html.parser")
        products = soup.select("li.product.type-product")
        offers: List[ScrapedOffer] = []

        for product in products:
            try:
                # Title + URL
                title_tag = product.select_one(".woocommerce-loop-product__title a") or product.select_one(".woocommerce-loop-product__title")
                if not title_tag:
                    continue
                    
                name = title_tag.get_text(strip=True)
                
                # Try getting link from title or the image container
                link = ""
                if title_tag.name == "a":
                    link = title_tag.get("href", "")
                if not link:
                    media_container = product.select_one("a.ct-media-container")
                    link = media_container.get("href", "") if media_container else ""
                    
                if not link:
                    continue

                if not link.startswith("http"):
                    link = f"{self.base_url}{link}"

                # Price (WooCommerce structure)
                # First check for sale price <ins> element
                ins_price = product.select_one("ins .woocommerce-Price-amount.amount bdi")
                if ins_price:
                    raw_price = ins_price.get_text(strip=True)
                else:
                    # Then fallback to normal price
                    price_tag = product.select_one(".price .woocommerce-Price-amount.amount bdi")
                    raw_price = price_tag.get_text(strip=True) if price_tag else "0"

                price = self._normalize_price(raw_price)
                if price == 0.0:
                    continue

                # Image
                img_url: Optional[str] = None
                img_tag = product.select_one("a.ct-media-container img") or product.select_one("img")
                if img_tag:
                    img_url = (
                        img_tag.get("data-lazy-src")
                        or img_tag.get("data-src")
                        or img_tag.get("src")
                    )
                    if img_url and img_url.startswith("data:"):
                        img_url = img_tag.get("data-lazy-src") or img_tag.get("data-src")
                    
                if img_url and img_url.startswith("/"):
                    img_url = f"{self.base_url}{img_url}"

                # Availability
                # WooCommerce products use classes on the li element: 'instock', 'outofstock', 'onbackorder'
                classes = product.get("class", [])
                
                # It is available if it's not explicitly out of stock
                is_available = "outofstock" not in classes

                offers.append(
                    ScrapedOffer(
                        product_name=name,
                        price=price,
                        url=link,
                        shop_name=self.shop_name,
                        image_url=img_url,
                        is_available=is_available,
                    )
                )
            except Exception as e:
                self._log(f"Error parseando item en Triguetech: {str(e)}", level="debug")
                continue

        return offers
