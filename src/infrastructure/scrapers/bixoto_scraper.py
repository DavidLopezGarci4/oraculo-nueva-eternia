from typing import Any, Dict, List, Optional
import asyncio
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from bs4 import BeautifulSoup
from curl_cffi.requests import AsyncSession

from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer

logger = logging.getLogger(__name__)

class BixotoScraper(BaseScraper):
    """
    Scraper para Bixoto (Tienda Online de Juguetes / Juegos en Francia/España).
    Extracción ultrarrápida (SvelteKit SSR) para reliquias Masters of the Universe: Origins.
    
    Características clave:
    - Búsqueda multi-consulta enfocada a MOTU (Mattel) sin perder variantes en español o sublíneas.
    - Extracción de códigos de barras EAN-13 (GTIN-13) para matching determinista.
    - Tarifas logísticas: 3.99€ base a España, gratis a partir de 69.00€.
    """

    AUTO_SEARCH_URLS = [
        "https://bixoto.com/es/u/games?search=masters+of+the+universe+origins&brands=mattel",
        "https://bixoto.com/es/u/games?search=masters+of+the+universe&brands=mattel",
        "https://bixoto.com/es/u/games?search=masters+del+universo&brands=mattel",
    ]

    MOTU_KEYWORDS = [
        "masters", "universe", "universo", "origins", "origenes", "orígenes",
        "motu", "skeletor", "he-man", "grayskull", "eternia",
    ]

    def __init__(self):
        super().__init__(
            shop_name="Bixoto",
            base_url=self.AUTO_SEARCH_URLS[0],
        )

    def _urllib_fetch(self, url: str) -> str:
        req = urllib.request.Request(url, headers=self._get_random_header())
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode('utf-8', errors='ignore')

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
        self.blocked = False
        if query and query not in ("auto", "*") and check_is_vintage(query):
            self._log(f"🚫 [{self.spider_name}] Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []

        products: List[ScrapedOffer] = []
        seen_urls = set()

        # 1. Resolver lista de URLs de búsqueda
        if query and query not in ("auto", "*"):
            encoded = urllib.parse.quote_plus(query)
            target_urls = [f"https://bixoto.com/es/u/games?search={encoded}&brands=mattel"]
        else:
            target_urls = list(self.AUTO_SEARCH_URLS)

        self._log(f"🧭 [{self.spider_name}] Iniciando incursión en Bixoto...")

        try:
            max_pages = 5
            for q_idx, target_url in enumerate(target_urls, start=1):
                if self.blocked:
                    break
                logger.info(f"[{self.spider_name}] Scraping target: {target_url}")
                page_num = 1

                while target_url and page_num <= max_pages:
                    current_url = f"{target_url}&page={page_num}" if page_num > 1 else target_url
                    self._log(f"📡 [{self.spider_name}] Consulta {q_idx}/{len(target_urls)} - Accediendo a página {page_num}...")

                    html = await self._curl_get(current_url)
                    if not html:
                        if self.blocked:
                            break
                        # Fallback nativo ligero con urllib solo si _curl_get falló por red/error no-bloqueo
                        try:
                            html = await asyncio.to_thread(self._urllib_fetch, current_url)
                        except urllib.error.HTTPError as http_err:
                            if http_err.code in (403, 429):
                                self.blocked = True
                            self._log(f"⚠️ [{self.spider_name}] Error HTTP {http_err.code} en {current_url}", level="warning")
                            break
                        except Exception as e:
                            self._log(f"⚠️ [{self.spider_name}] Error conectando a {current_url}: {e}", level="warning")
                            break

                    soup = BeautifulSoup(html, 'html.parser')
                    cards = soup.select('.product-card') or soup.select('.product-card__top')
                    if not cards:
                        logger.info(f"[{self.spider_name}] No se encontraron más tarjetas en página {page_num}.")
                        self._log(f"📄 [{self.spider_name}] Consulta {q_idx}/{len(target_urls)} - Página {page_num}: 0 tarjetas encontradas.")
                        break

                    # 2. Extraer mapa de EAN-13 desde los metadatos SvelteKit en scripts
                    slug_ean_map = {}
                    for m in re.finditer(r'slug:"([^"]+)".*?ean13s:\["([0-9]{13})"', html):
                        slug, ean = m.group(1), m.group(2)
                        if slug not in slug_ean_map:
                            slug_ean_map[slug] = ean

                    page_items_count = 0
                    for card in cards:
                        try:
                            title_el = card.select_one('.product-card__name')
                            title = title_el.get_text(strip=True) if title_el else ''
                            if not title:
                                continue

                            # Filtro MOTU + Bloqueo Vintage (AGENTS.md Regla 2)
                            t_lower = title.lower()
                            if not any(k in t_lower for k in self.MOTU_KEYWORDS):
                                continue
                            if check_is_vintage(title):
                                continue

                            # Extraer enlace canónico
                            link_el = card.find('a', href=lambda h: h and '/es/p/' in h)
                            if not link_el:
                                continue

                            href = link_el['href']
                            full_url = f"https://bixoto.com{href}" if href.startswith('/') else href
                            if is_excluded_motu_merchandise(title, full_url):
                                continue
                            if full_url in seen_urls:
                                continue
                            seen_urls.add(full_url)

                            # Extraer precio (especial > original > div general)
                            price_div = card.select_one('.price')
                            price_val = 0.0
                            if price_div:
                                special = price_div.select_one('.special')
                                original = price_div.select_one('.original')
                                if special:
                                    price_val = self._normalize_price(special.get_text(strip=True))
                                elif original:
                                    price_val = self._normalize_price(original.get_text(strip=True))
                                else:
                                    price_val = self._normalize_price(price_div.get_text(strip=True))

                            if price_val <= 0.0:
                                continue

                            # Extraer imagen
                            img_el = card.find('img')
                            img_url = (img_el.get('src') or img_el.get('data-src')) if img_el else None

                            # Extraer EAN si está disponible por slug o en URL
                            slug_match = re.search(r'/es/p/([^/?#]+)', full_url)
                            extracted_slug = slug_match.group(1) if slug_match else ""
                            ean = slug_ean_map.get(extracted_slug)

                            offer = ScrapedOffer(
                                product_name=title,
                                price=price_val,
                                currency="EUR",
                                url=full_url,
                                shop_name=self.shop_name,
                                is_available=True,
                                image_url=img_url,
                                ean=ean,
                                shipping_price=0.0 if price_val >= 69.0 else 3.99,
                                source_type="Retail",
                                sale_type="Retail"
                            )

                            products.append(offer)
                            self.items_scraped += 1
                            page_items_count += 1

                        except Exception as parse_err:
                            logger.debug(f"[{self.spider_name}] Error parseando tarjeta: {parse_err}")
                            continue

                    logger.info(f"[{self.spider_name}] Página {page_num}: {page_items_count} ofertas extraídas.")
                    self._log(
                        f"📄 [{self.spider_name}] Consulta {q_idx}/{len(target_urls)} - Página {page_num}: {page_items_count} ofertas nuevas (de {len(cards)} tarjetas)."
                    )

                    # Comprobar si hay paginación activa
                    has_next = soup.find('a', href=re.compile(rf'page={page_num + 1}'))
                    if not has_next or page_items_count == 0:
                        break

                    page_num += 1
                    await self._random_sleep(0.5, 1.5)

            # Opción 2 (Aditiva): Endpoint público SvelteKit __data.json (cuando el SSR HTML devuelve tarjetas genéricas)
            if not products and not self.blocked:
                self._log(
                    f"⚡ [{self.spider_name}] [Opción 2 API SvelteKit]: Consultando endpoint público __data.json...",
                    level="info",
                )
                json_offers = await self._search_sveltekit_json_api(query, seen_urls)
                products.extend(json_offers)

            # Opción 3 (Aditiva): Feed de catálogo oficial/afiliación si está configurado
            feed_url = os.environ.get("BIXOTO_FEED_URL")
            if not products and feed_url:
                from src.infrastructure.scrapers.catalog_api_providers import fetch_product_feed_offers
                feed_offers = await fetch_product_feed_offers(
                    feed_url=feed_url,
                    shop_name=self.shop_name,
                    currency="EUR",
                    log_callback=self._log,
                )
                for fo in feed_offers:
                    if fo.url not in seen_urls:
                        seen_urls.add(fo.url)
                        fo.shipping_price = 3.99
                        products.append(fo)
                        self.items_scraped += 1
        finally:
            await self._close_http_session()

        self._log(f"📊 [{self.spider_name}] Total extraído: {len(products)} reliquias únicas.")
        return products

    @staticmethod
    def _resolve_sveltekit_devalue(
        arr: List[Any],
        idx: Any,
        depth: int = 0,
        visiting: Optional[set] = None,
    ) -> Any:
        """Deserializa referencias de índices del formato SvelteKit `devalue`."""
        if depth > 12 or not isinstance(idx, int) or idx < 0 or idx >= len(arr):
            return idx
        if visiting is None:
            visiting = set()
        if idx in visiting:
            return None
        visiting.add(idx)
        try:
            val = arr[idx]
            if isinstance(val, dict):
                return {
                    k: BixotoScraper._resolve_sveltekit_devalue(arr, v, depth + 1, visiting)
                    for k, v in val.items()
                }
            if isinstance(val, list):
                if len(val) == 2 and val[0] == "EmptyRef":
                    return None
                if len(val) == 2 and isinstance(val[0], str) and val[0] in ("ShallowReactive", "Reactive", "Ref"):
                    return BixotoScraper._resolve_sveltekit_devalue(arr, val[1], depth + 1, visiting)
                if len(val) >= 1 and val[0] == "Set":
                    return [
                        BixotoScraper._resolve_sveltekit_devalue(arr, x, depth + 1, visiting)
                        for x in val[1:]
                    ]
                return [
                    BixotoScraper._resolve_sveltekit_devalue(arr, x, depth + 1, visiting)
                    for x in val
                ]
            return val
        finally:
            visiting.discard(idx)

    @staticmethod
    def _extract_bixoto_price(prod: Dict[str, Any]) -> float:
        for key in ("final_price_with_tax", "price_with_tax", "regular_price_with_tax"):
            raw = prod.get(key)
            if isinstance(raw, (int, float)) and raw > 0:
                return round(float(raw), 2)

        raw_net = prod.get("final_price") or prod.get("price") or prod.get("regular_price")
        if isinstance(raw_net, (int, float)) and raw_net > 0:
            vat = prod.get("vat_rate")
            if isinstance(vat, (int, float)) and 0 <= vat <= 50:
                return round(float(raw_net) * (1.0 + float(vat) / 100.0), 2)
            return round(float(raw_net), 2)
        return 0.0

    def _parse_sveltekit_json(self, payload: Dict[str, Any], seen_urls: set) -> List[ScrapedOffer]:
        """Extrae ofertas válidas del payload JSON SvelteKit (`__data.json`)."""
        offers: List[ScrapedOffer] = []
        nodes = payload.get("nodes")
        if not isinstance(nodes, list):
            return offers

        for node in nodes:
            if not isinstance(node, dict) or node.get("type") != "data":
                continue
            arr = node.get("data")
            if not isinstance(arr, list) or not arr or not isinstance(arr[0], dict):
                continue
            search_idx = arr[0].get("search")
            if not isinstance(search_idx, int) or search_idx < 0 or search_idx >= len(arr):
                continue
            search_raw = arr[search_idx]
            if not isinstance(search_raw, dict) or "products" not in search_raw:
                continue

            raw_products = self._resolve_sveltekit_devalue(arr, search_raw["products"])
            if not isinstance(raw_products, list):
                continue

            for prod in raw_products:
                if not isinstance(prod, dict):
                    continue
                title = str(prod.get("name") or prod.get("title") or "").strip()
                slug = str(prod.get("slug") or "").strip()
                if not title or not slug:
                    continue

                t_lower = title.lower()
                if not any(k in t_lower for k in self.MOTU_KEYWORDS):
                    continue
                if check_is_vintage(title) or check_is_vintage(slug) or is_excluded_motu_merchandise(title, slug):
                    continue

                full_url = f"https://bixoto.com/es/p/{slug.lstrip('/')}"
                if full_url in seen_urls:
                    continue

                price_val = self._extract_bixoto_price(prod)
                if price_val <= 0.0:
                    continue
                seen_urls.add(full_url)

                img_url: Optional[str] = None
                images = prod.get("images")
                if isinstance(images, list) and images:
                    first_img = images[0]
                    if isinstance(first_img, dict):
                        img_url = first_img.get("url") or None
                    elif isinstance(first_img, str) and first_img.strip():
                        img_url = first_img.strip()

                ean: Optional[str] = None
                raw_ean = str(prod.get("ean13") or "").strip()
                if re.match(r"^\d{8,14}$", raw_ean):
                    ean = raw_ean
                elif isinstance(prod.get("ean13s"), list):
                    for cand in prod["ean13s"]:
                        cand_str = str(cand or "").strip()
                        if re.match(r"^\d{8,14}$", cand_str):
                            ean = cand_str
                            break

                is_avl = True
                if prod.get("in_stock") is False:
                    is_avl = False
                elif isinstance(prod.get("stock"), dict):
                    st = prod["stock"]
                    if st.get("status") == 0 or st.get("quantity") == 0:
                        is_avl = False

                offers.append(
                    ScrapedOffer(
                        product_name=title,
                        price=price_val,
                        currency="EUR",
                        url=full_url,
                        shop_name=self.shop_name,
                        is_available=is_avl,
                        image_url=img_url,
                        ean=ean,
                        shipping_price=0.0 if price_val >= 69.0 else 3.99,
                        source_type="Retail",
                        sale_type="Retail",
                    )
                )
                self.items_scraped += 1

        return offers

    async def _search_sveltekit_json_api(self, query: str, seen_urls: set) -> List[ScrapedOffer]:
        """Consulta el endpoint JSON interno público de SvelteKit `/es/__data.json`."""
        if query and query not in ("auto", "*"):
            terms = [query]
        else:
            terms = [
                "masters of the universe origins",
                "masters of the universe",
                "masters del universo",
                "turtles of grayskull",
                "he-man",
                "skeletor",
                "motu",
                "grayskull",
                "cartoon",
            ]

        offers: List[ScrapedOffer] = []
        headers = {**self._get_random_header(), "Accept": "application/json"}
        max_json_pages = 2

        try:
            async with AsyncSession(impersonate="chrome124") as session:
                for idx, term in enumerate(terms, start=1):
                    if self.blocked:
                        break
                    for page_num in range(1, max_json_pages + 1):
                        if self.blocked:
                            break
                        params = {"search": term, "brands": "mattel"}
                        if page_num > 1:
                            params["page"] = page_num
                        resp = await session.get(
                            "https://bixoto.com/es/__data.json",
                            params=params,
                            headers=headers,
                            timeout=25,
                        )
                        if resp.status_code in (403, 429):
                            self.blocked = True
                            self._log(
                                f"🛡️ [{self.spider_name}] Bloqueo HTTP {resp.status_code} en __data.json.",
                                level="warning",
                            )
                            break
                        if resp.status_code != 200:
                            self._log(
                                f"⚠️ [{self.spider_name}] __data.json devolvió HTTP {resp.status_code} para '{term}' (pág {page_num}).",
                                level="warning",
                            )
                            break

                        try:
                            payload = resp.json()
                        except Exception as json_err:
                            self._log(
                                f"⚠️ [{self.spider_name}] Error parseando JSON SvelteKit para '{term}' (pág {page_num}): {json_err}",
                                level="warning",
                            )
                            break

                        batch = self._parse_sveltekit_json(payload, seen_urls)
                        offers.extend(batch)
                        self._log(
                            f"📄 [{self.spider_name}] [API SvelteKit] Consulta {idx}/{len(terms)} (pág {page_num}): {len(batch)} ofertas nuevas."
                        )
                        if not batch:
                            break
                        await self._random_sleep(0.3, 0.8)
        except Exception as e:
            self._log(f"⚠️ [{self.spider_name}] Error en API SvelteKit: {e}", level="warning")

        return offers
