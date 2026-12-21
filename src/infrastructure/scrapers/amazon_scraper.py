import asyncio
import os
import logging
import re
import io
import sys
import random
from typing import List, Optional
from datetime import datetime
from bs4 import BeautifulSoup
from playwright.async_api import Page, BrowserContext
from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer

# Force UTF-8 for console output to handle emojis safely
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
elif isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', line_buffering=True)

logger = logging.getLogger(__name__)

class AmazonScraper(BaseScraper):
    """
    Amazon Spain Scraper for Masters of the Universe: Origins.
    Optimized for amazon.es with anti-bot measures, pagination, and ASIN extraction.
    """
    AUTO_QUERIES = [
        "masters of the universe origins",
        "turtles of grayskull",
        "masters of the universe cartoon collection",
    ]

    def __init__(self):
        super().__init__(shop_name="Amazon.es", base_url="https://www.amazon.es")
        self.search_url = "https://www.amazon.es/s?k="

    @staticmethod
    def _load_priority_catalog_asins(max_asins: int = 8) -> List[str]:
        """Carga ASINs modernos prioritarios (Wishlist o PriceAlert activos) sin coste externo."""
        try:
            from sqlalchemy import or_
            from src.domain.models import CollectionItemModel, PriceAlertModel, ProductModel
            from src.infrastructure.database_cloud import SessionCloud

            with SessionCloud() as db:
                wishlist_ids = db.query(CollectionItemModel.product_id).filter(
                    CollectionItemModel.acquired.is_(False)
                )
                alert_ids = db.query(PriceAlertModel.product_id).filter(
                    PriceAlertModel.is_active.is_(True)
                )
                rows = (
                    db.query(ProductModel.asin)
                    .filter(
                        ProductModel.asin.isnot(None),
                        or_(ProductModel.is_vintage.is_(False), ProductModel.is_vintage.is_(None)),
                        or_(ProductModel.id.in_(wishlist_ids), ProductModel.id.in_(alert_ids)),
                    )
                    .order_by(ProductModel.id.asc())
                    .all()
                )

            asins: List[str] = []
            seen: set[str] = set()
            for (raw_asin,) in rows:
                cand = (raw_asin or "").strip().upper()
                if re.match(r"^[A-Z0-9]{10}$", cand) and cand not in seen:
                    seen.add(cand)
                    asins.append(cand)
                    if len(asins) >= max_asins:
                        break
            return asins
        except Exception:
            return []

    async def search(self, query: str) -> List[ScrapedOffer]:
        """
        Searches Amazon.es for MOTU Origins items.
        Evolved Zero-Cost Cascade Strategy:
        1. Nivel 1 (Gratis): Infiltración rápida curl-cffi con TLS Chrome 124 y paginación (hasta 3 págs).
        2. Nivel 2 (Gratis): Escalamiento a Sirius A1 (Playwright Stealth con navegación directa de respaldo).
        3. Nivel 3 (Reserva): ScraperAPI Premium SIN render=true (5x más económico) en págs 1-2.
        4. Extra Gratis (auto): Watch de hasta 8 ASINs de Wishlist/PriceAlert no vistos, solo vía curl-cffi (0 créditos).
        """
        if query != "auto" and check_is_vintage(query):
            self._log(f"🚫 Amazon.es: Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []

        queries = list(self.AUTO_QUERIES) if query == "auto" else [query]
        self.blocked = False
        self.is_partial_scan = False
        all_offers: List[ScrapedOffer] = []
        seen_keys: set[str] = set()
        any_query_blocked = False
        any_query_partial = False

        try:
            for search_query in queries:
                url = f"{self.search_url}{search_query.replace(' ', '+')}"
                self._log(f"🕸️ Amazon.es: Iniciando incursión para '{search_query}'...")

                # Nivel 1: Fast Infiltration directa y gratuita (curl-cffi sin ScraperAPI)
                self._log("⚡ Amazon.es [Nivel 1 Gratis]: Probando infiltración directa con curl-cffi...")
                offers = await self._fast_infiltration(url, search_query, use_scraperapi=False, max_pages=3)

                # Nivel 2: Playwright Headless Sigiloso (Gratis)
                if not offers or self.blocked:
                    self._log("🛡️ Amazon.es [Nivel 2 Gratis]: Infiltración rápida bloqueada/vacía. Escalamiento a Playwright Antidetect...", level="warning")
                    self.blocked = False
                    offers = await self._sirius_a1_human_search(search_query)

                # Nivel 3: ScraperAPI (Último recurso si hay clave configurada, SIN render=true para ahorrar créditos 5x)
                if (not offers or self.blocked) and os.environ.get("SCRAPERAPI_KEY"):
                    self._log("📡 Amazon.es [Nivel 3 Reserva]: Activando ScraperAPI de rescate (sin render JS)...", level="warning")
                    self.blocked = False
                    offers = await self._fast_infiltration(url, search_query, use_scraperapi=True, max_pages=2)
                    if offers:
                        any_query_partial = True

                if not offers and self.blocked:
                    any_query_blocked = True
                    self._log(f"⚠️ Amazon.es: Bloqueado temporalmente para '{search_query}'.", level="warning")
                    if query == "auto":
                        any_query_partial = True
                        break

                for o in offers:
                    if check_is_vintage(o.product_name) or is_excluded_motu_merchandise(o.product_name, o.url):
                        continue
                    dedup_key = o.asin or o.url
                    if dedup_key not in seen_keys:
                        seen_keys.add(dedup_key)
                        all_offers.append(o)

                if len(queries) > 1:
                    await asyncio.sleep(random.uniform(0.8, 1.8))

            # Paso aditivo 0-créditos: seguimiento puntual de ASINs en Wishlist / PriceAlert no vistos
            if query == "auto" and not any_query_blocked and not self.blocked and not self._is_curl_get_mocked():
                priority_asins = await asyncio.to_thread(self._load_priority_catalog_asins, 8)
                unseen_asins = [a for a in priority_asins if a not in seen_keys]
                if unseen_asins:
                    self._log(
                        f"🎯 Amazon.es [Wishlist ASIN Watch]: Verificando {len(unseen_asins)} ASINs prioritarios vía curl-cffi gratuito..."
                    )
                    watch_hits = 0
                    for target_asin in unseen_asins:
                        asin_url = f"{self.search_url}{target_asin}"
                        asin_offers = await self._fast_infiltration(
                            asin_url,
                            target_asin,
                            use_scraperapi=False,
                            max_pages=1,
                        )
                        if self.blocked:
                            any_query_partial = True
                            break
                        for o in asin_offers:
                            if (o.asin or "").upper() != target_asin:
                                continue
                            if check_is_vintage(o.product_name) or is_excluded_motu_merchandise(o.product_name, o.url):
                                continue
                            if target_asin not in seen_keys:
                                seen_keys.add(target_asin)
                                all_offers.append(o)
                                watch_hits += 1
                        await asyncio.sleep(random.uniform(0.7, 1.4))
                    if watch_hits:
                        self._log(f"🎯 Amazon.es [Wishlist ASIN Watch]: {watch_hits} ASINs prioritarios recuperados.")
        finally:
            await self._close_http_session()

        if all_offers:
            self.blocked = False
        elif any_query_blocked:
            self.blocked = True
            self._log("⚠️ Amazon.es: Todos los niveles de extracción fueron bloqueados temporalmente.", level="warning")

        if any_query_partial:
            self.is_partial_scan = True

        self._log(f"📊 [{self.shop_name}] Total extraído: {len(all_offers)} ofertas.")
        return all_offers

    async def _fast_infiltration(
        self,
        url: str,
        search_query: str,
        use_scraperapi: bool = False,
        max_pages: int = 3,
    ) -> List[ScrapedOffer]:
        """Attempt paginated extraction via curl-cffi (or ScraperAPI without render=true)."""
        offers: List[ScrapedOffer] = []
        seen_asins: set[str] = set()
        current_url = url
        scraper_params = {"premium": "true", "country_code": "es"} if use_scraperapi else None

        for page_num in range(1, max_pages + 1):
            html = await self._curl_get(
                current_url,
                impersonate="chrome124",
                use_scraperapi=use_scraperapi,
                scraperapi_params=scraper_params,
            )

            if not html:
                if page_num > 1:
                    self.is_partial_scan = True
                break

            lower_html = html.lower()
            if (
                "g-recaptcha" in lower_html
                or "robot check" in lower_html
                or "api-services-support" in lower_html
                or "introduce los caracteres" in lower_html
                or "enter the characters" in lower_html
            ):
                self._log("🛡️ Amazon.es: Bloqueo detectado en curl-cffi (CAPTCHA/503).", level="debug")
                if page_num == 1:
                    self.blocked = True
                else:
                    self.is_partial_scan = True
                break

            soup = BeautifulSoup(html, "html.parser")
            results = soup.select("[data-asin]")
            page_count = 0

            for res in results:
                asin = (res.get("data-asin") or "").strip().upper()
                if not asin or len(asin) != 10 or asin in seen_asins:
                    continue

                try:
                    title_el = (
                        res.select_one("h2 span")
                        or res.select_one(".s-line-clamp-2 span")
                        or res.select_one("h2 a span")
                        or res.select_one(".a-size-medium")
                        or res.select_one("h2")
                    )
                    title = title_el.get_text(strip=True) if title_el else "Unknown"
                    if not title or title == "Unknown" or is_excluded_motu_merchandise(title):
                        continue

                    price_el = res.select_one(".a-price .a-offscreen") or res.select_one(".a-price-whole")
                    price = self._normalize_price(price_el.get_text()) if price_el else 0.0

                    if price > 0:
                        link_el = res.select_one("h2 a") or res.select_one("a.a-link-normal")
                        rel_url = link_el.get("href") if link_el else f"/dp/{asin}"
                        if not rel_url or rel_url.startswith("/sspa/") or "picassoRedirect" in rel_url:
                            full_url = f"https://www.amazon.es/dp/{asin}"
                        elif rel_url.startswith("http"):
                            full_url = rel_url.split("/ref=")[0]
                        else:
                            full_url = f"https://www.amazon.es{rel_url.split('/ref=')[0]}"

                        img_el = res.select_one("img.s-image")
                        image_url = img_el.get("src") if img_el else None

                        seen_asins.add(asin)
                        offers.append(
                            ScrapedOffer(
                                product_name=title,
                                price=price,
                                url=full_url,
                                shop_name=self.shop_name,
                                image_url=image_url,
                                asin=asin,
                                source_type="Retail",
                            )
                        )
                        self.items_scraped += 1
                        page_count += 1
                except Exception:
                    continue

            self._log(f"📄 [{self.shop_name}] Página {page_num}: {page_count} ofertas extraídas.")

            next_el = soup.select_one("a.s-pagination-next:not(.s-pagination-disabled)")
            if not next_el or not next_el.get("href"):
                break
            if page_num >= max_pages:
                self.is_partial_scan = True
                break

            next_href = next_el.get("href")
            current_url = next_href if next_href.startswith("http") else f"https://www.amazon.es{next_href}"
            await asyncio.sleep(random.uniform(0.6, 1.4))

        return offers

    async def _sirius_a1_human_search(self, search_query: str) -> List[ScrapedOffer]:
        """
        Ultra-Resilient Human-Like Search Strategy.
        1. Navigate to Home
        2. Accept Cookies
        3. Type in search bar with delays
        4. Scroll and extract
        """
        offers = []
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=True,
                    args=['--disable-blink-features=AutomationControlled', '--no-sandbox']
                )
                
                context = await browser.new_context(
                    user_agent=self._get_random_header()["User-Agent"],
                    viewport={'width': 1920, 'height': 1080},
                    locale='es-ES'
                )
                
                # Enhanced Stealth
                await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
                
                page = await context.new_page()
                
                # 1. Navigate to Home (Legitimization)
                self._log(f"🏠 Amazon.es: Legitimando sesión en la Home...")
                await page.goto("https://www.amazon.es", wait_until="domcontentloaded", timeout=45000)
                await self._random_sleep(1, 2)
                
                # 2. Accept Cookies / Interstitial
                try:
                    continue_btn = await page.query_selector("button:has-text('Seguir comprando'), button:has-text('Continue shopping')")
                    if continue_btn and await continue_btn.is_visible():
                        await continue_btn.click()
                        await self._random_sleep(0.8, 1.5)
                except Exception:
                    pass
                try:
                    cookie_btn = await page.wait_for_selector("#sp-cc-accept", timeout=4000)
                    if cookie_btn:
                        self._log("🍪 Amazon.es: Aceptando cookies...")
                        await cookie_btn.click()
                        await self._random_sleep(0.5, 1.5)
                except Exception:
                    pass

                # 3. Type Search Term (Human Interaction) with direct /s?k=... fallback
                self._log(f"⌨️ Amazon.es: Escribiendo '{search_query}' letra a letra...")
                search_box = None
                try:
                    search_box = await page.wait_for_selector(
                        "#twotabsearchtextbox, #nav-bb-search, input[name='field-keywords']",
                        timeout=8000,
                    )
                except Exception:
                    search_box = None

                if search_box:
                    await search_box.click()
                    for char in search_query:
                        await page.keyboard.type(char)
                        await asyncio.sleep(random.uniform(0.05, 0.2))
                    await page.keyboard.press("Enter")
                    self._log("🔍 Amazon.es: Búsqueda enviada. Esperando resultados...")
                else:
                    direct_url = f"{self.search_url}{search_query.replace(' ', '+')}"
                    self._log(f"↪️ Amazon.es: Cuadro de búsqueda no visible; navegando directo a {direct_url}...")
                    await page.goto(direct_url, wait_until="domcontentloaded", timeout=45000)
                
                # 4. Wait for results with adaptive timeout
                try:
                    await page.wait_for_selector("[data-component-type='s-search-result']", timeout=20000)
                except Exception:
                    # Check for CAPTCHA at this stage too
                    content = await page.content()
                    if "captcha" in content.lower() or "robot" in content.lower():
                        self._log("🚫 Amazon.es: CAPTCHA detectado tras búsqueda humana.", level="error")
                        self.blocked = True
                        if not os.path.exists("logs/screenshots"): os.makedirs("logs/screenshots")
                        await page.screenshot(path="logs/screenshots/amazon_sirius_captcha.png")
                        await browser.close()
                        return []
                    self._log("⚠️ Amazon.es: Sin resultados visibles tras 20s. Probando extracción de emergencia...", level="warning")

                # 5. Extraction Loop with Pagination
                current_page = 1
                max_pages = 3
                all_offers = []
                seen_asins_pw: set[str] = set()
                
                while current_page <= max_pages:
                    self._log(f"📄 Amazon.es: Procesando página {current_page}...")
                    
                    # Deep Human-like Scroll to trigger lazy loading
                    for i in range(3):
                        scroll_y = 1000
                        await page.evaluate(f"window.scrollBy(0, {scroll_y})")
                        self._log(f"⏬ Amazon.es: Scroll profundo ({i+1}/3)...", level="debug")
                        await self._random_sleep(1.0, 2.0)
                    
                    # Extract from current page
                    page_results = await page.query_selector_all("[data-asin]")
                    self._log(f"📊 Amazon.es: Detectados {len(page_results)} bloques en página {current_page}.")

                    page_count = 0
                    for res in page_results:
                        try:
                            asin = ((await res.get_attribute("data-asin")) or "").strip().upper()
                            if not asin or len(asin) != 10 or asin in seen_asins_pw:
                                continue

                            # Title
                            title_el = (
                                await res.query_selector("h2 span")
                                or await res.query_selector(".s-line-clamp-2 span")
                                or await res.query_selector("h2 a span")
                                or await res.query_selector(".a-size-medium")
                                or await res.query_selector("h2")
                            )
                            title = await title_el.text_content() if title_el else "Unknown"
                            title = title.strip() if title else "Unknown"
                            if not title or title == "Unknown" or is_excluded_motu_merchandise(title):
                                continue
                            
                            # Price
                            price_el = await res.query_selector(".a-price .a-offscreen")
                            price = self._normalize_price(await price_el.text_content()) if price_el else 0.0

                            if price > 0:
                                link_el = await res.query_selector("h2 a") or await res.query_selector("a.a-link-normal")
                                rel_url = await link_el.get_attribute("href") if link_el else f"/dp/{asin}"
                                if not rel_url or rel_url.startswith("/sspa/") or "picassoRedirect" in rel_url:
                                    full_url = f"https://www.amazon.es/dp/{asin}"
                                elif rel_url.startswith("http"):
                                    full_url = rel_url.split("/ref=")[0]
                                else:
                                    full_url = f"https://www.amazon.es{rel_url.split('/ref=')[0]}"
                                
                                img_el = await res.query_selector("img.s-image")
                                image_url = await img_el.get_attribute("src") if img_el else None

                                seen_asins_pw.add(asin)
                                all_offers.append(ScrapedOffer(
                                    product_name=title,
                                    price=price,
                                    url=full_url,
                                    shop_name=self.shop_name,
                                    image_url=image_url,
                                    asin=asin,
                                    source_type="Retail",
                                ))
                                self.items_scraped += 1
                                page_count += 1
                        except Exception:
                            continue

                    self._log(
                        f"📄 [{self.shop_name}] Página {current_page}: {page_count} ofertas extraídas (de {len(page_results)} bloques)."
                    )

                    if current_page >= max_pages:
                        break

                    # Tactical Page Flip
                    try:
                        self._log("↪️ Amazon.es: Intentando pasar a la siguiente página...")
                        next_btn = await page.query_selector("a.s-pagination-next, .s-pagination-next")
                        if next_btn and await next_btn.is_visible():
                            await next_btn.click()
                            await page.wait_for_load_state("domcontentloaded")
                            await self._random_sleep(2, 4)
                            current_page += 1
                        else:
                            self._log("🏁 Amazon.es: No se encontró botón 'Siguiente' o es el final.")
                            break
                    except Exception as e:
                        self._log(f"⚠️ Error al paginar: {e}", level="warning")
                        break

                await browser.close()
                self._log(f"✅ Amazon.es: Extracción Sirius A1 completada con {len(all_offers)} ofertas totales.")
                return all_offers
                
        except Exception as e:
            self._log(f"❌ Fallo crítico en Sirius A1: {e}", level="error")
            self.errors += 1
        
        return offers

if __name__ == "__main__":
    # Test block for internal verification
    async def test():
        scraper = AmazonScraper()
        results = await scraper.search("auto")
        print(f"\n--- RESULTADOS ({len(results)}) ---")
        for res in results[:5]:
            print(f"[{res.shop_name}] {res.product_name} - {res.price}{res.currency}")
    
    asyncio.run(test())
