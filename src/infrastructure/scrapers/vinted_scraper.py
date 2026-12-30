import asyncio
import logging
import random
import re
import time
from typing import List, Optional
from datetime import datetime, timezone
from bs4 import BeautifulSoup
from curl_cffi.requests import AsyncSession
from src.core.vintage_utils import check_is_vintage, is_excluded_motu_merchandise, validate_motu_relevance
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer

logger = logging.getLogger(__name__)

class VintedScraper(BaseScraper):
    """
    Scraper de Vinted basado en la vista de catálogo SSR web.
    Requiere inicialización de sesión para evitar bloqueos y evasión perimetral.
    """
    
    CATALOG_URL = "https://www.vinted.es/catalog"

    AUTO_QUERIES = [
        # Búsquedas enfocadas a MOTU Origins (sin 'mattel origins' para evitar Barbie/Hot Wheels)
        ("motu origins", 2),
        ("masters of the universe origins", 2),
        ("maitres de l'univers origins", 2),
        ("masters del universo origins", 1),
        ("he-man origins", 1),
        ("turtles of grayskull", 1),
    ]

    ROTATING_EXTRA_QUERIES = [
        ("motu cartoon", 1),
        ("masters of the universe filmation", 1),
    ]

    WATERMARK_MIN_ITEMS = 5
    WATERMARK_KNOWN_RATIO = 0.85

    USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ]

    @classmethod
    def _get_auto_queries(cls, now: Optional[datetime] = None) -> List[tuple[str, int]]:
        """Devuelve la batería base + 1 consulta rotativa por franja (mañana/tarde) sin inflar peticiones."""
        ref = now or datetime.now(timezone.utc)
        slot = (ref.timetuple().tm_yday * 2) + (0 if ref.hour < 12 else 1)
        extra = cls.ROTATING_EXTRA_QUERIES[slot % len(cls.ROTATING_EXTRA_QUERIES)]
        return [*cls.AUTO_QUERIES, extra]
    
    def __init__(self):
        super().__init__(shop_name="Vinted", base_url="https://www.vinted.es")
        self.is_auction_source = True
        self._session: Optional[AsyncSession] = None
        
    async def _init_session(self):
        """Inicializa la sesión visitando la home para obtener cookies."""
        if self._session is None:
            self._session = AsyncSession(impersonate="chrome124")
            
        headers = self._get_random_header()
        
        try:
            # Petición a la home para "calentar" cookies
            self._log("🍪 Vinted: Inicializando sesión (Warm-up)...")
            await self._session.get(self.base_url, headers=headers, timeout=30)
            await asyncio.sleep(random.uniform(1, 2))
        except Exception as e:
            self._log(f"⚠️ Error inicializando sesión de Vinted: {e}", level="warning")

    async def search(self, query: str) -> List[ScrapedOffer]:
        self.blocked = False
        self.is_partial_scan = False
        offers = []
        seen_ids = set()
        seen_urls = set()
        filtered_noise = 0

        if query != "auto" and check_is_vintage(query):
            self._log(f"🚫 Vinted: Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []

        # 1. Configuración inteligente de palabras clave y límites de página
        if query == "auto":
            queries_config = self._get_auto_queries()
        else:
            queries_config = [(query, self.max_pages)]

        known_urls = await asyncio.to_thread(self._load_known_urls, self.shop_name, "vinted.")
        known_item_ids = set()
        for ku in known_urls:
            m_id = re.search(r"/items/(\d+)", ku)
            if m_id:
                known_item_ids.add(m_id.group(1))

        try:
            await self._init_session()
            
            headers = {
                **self._get_random_header(),
                "Referer": f"{self.base_url}/",
                "sec-fetch-site": "same-origin",
            }
            
            for search_query, pages_limit in queries_config:
                if self.blocked:
                    self._log("🛡️ Bloqueo activo. Saltando consultas restantes.", level="warning")
                    break
                    
                self._log(f"🕵️ Vinted Master Nexus: Buscando: {search_query} (Límite: {pages_limit} páginas)")
                
                try:
                    for page in range(1, pages_limit + 1):
                        params = {
                            "search_text": search_query,
                            "order": "newest_first",
                            "page": page
                        }
                        self._log(f"📄 Vinted: Escaneando '{search_query}' - Página {page}...")
                        
                        response = await self._session.get(self.CATALOG_URL, params=params, headers=headers, timeout=30)
                        
                        if response.status_code != 200:
                            self._log(f"⚠️ Vinted Error ({search_query} - Página {page}): {response.status_code}", level="warning")
                            if response.status_code in [403, 429]:
                                self.blocked = True
                                self._log("🛡️ Bloqueo detectado durante la búsqueda. Abortando esta consulta.", level="error")
                                break
                            break
                            
                        soup = BeautifulSoup(response.text, "html.parser")
                        overlay_links = soup.find_all("a", attrs={"data-testid": re.compile(r"^product-item-id-\d+--overlay-link$")})
                        
                        if not overlay_links:
                            self._log(f"🏁 Vinted: No hay más items para '{search_query}' en página {page}.")
                            break
                            
                        self._log(f"🎁 Vinted: Hallados {len(overlay_links)} items en página {page} para '{search_query}'.")
                        
                        page_count = 0
                        known_on_page = 0
                        for link in overlay_links:
                            try:
                                href = link.get("href", "")
                                title_attr = link.get("title", "")
                                test_id = link.get("data-testid", "")
                                
                                item_id_match = re.search(r"product-item-id-(\d+)", test_id)
                                item_id = item_id_match.group(1) if item_id_match else None

                                clean_href = href.split("?")[0]
                                url = f"https://www.vinted.es{clean_href}" if clean_href.startswith("/") else clean_href

                                norm_url = self._normalize_known_url(url)
                                if (item_id and item_id in known_item_ids) or norm_url in known_urls:
                                    known_on_page += 1

                                if (item_id and item_id in seen_ids) or url in seen_urls:
                                    continue

                                # Extracción limpia de título
                                if ", Marca:" in title_attr:
                                    title = title_attr.split(", Marca:")[0].strip()
                                elif ", Estado:" in title_attr:
                                    title = title_attr.split(", Estado:")[0].strip()
                                else:
                                    slug_match = re.search(r"/items/\d+-([a-zA-Z0-9\-]+)", href)
                                    if slug_match:
                                        title = slug_match.group(1).replace("-", " ").title()
                                    else:
                                        title = title_attr.strip() or "Figura MOTU"

                                if check_is_vintage(title) or check_is_vintage(url):
                                    continue

                                ok_motu, _ = validate_motu_relevance(title, url=url)
                                if not ok_motu or is_excluded_motu_merchandise(title, url):
                                    filtered_noise += 1
                                    continue

                                # Extracción de precio
                                price = None
                                if item_id:
                                    price_elem = soup.find(attrs={"data-testid": f"product-item-id-{item_id}--price-text"})
                                    if price_elem:
                                        raw_p = price_elem.get_text(strip=True).replace("€", "").replace("\xa0", "").strip()
                                        raw_p = raw_p.replace(",", ".")
                                        try:
                                            price = float(raw_p)
                                        except ValueError:
                                            pass
                                            
                                if price is None and title_attr:
                                    p_matches = re.findall(r"(\d+(?:[.,]\d+)?)\s*€", title_attr)
                                    if p_matches:
                                        try:
                                            price = float(p_matches[0].replace(",", "."))
                                        except ValueError:
                                            pass
                                            
                                if not price or price <= 0:
                                    continue

                                if item_id:
                                    seen_ids.add(item_id)
                                seen_urls.add(url)
                                
                                # Extracción de imagen
                                image_url = None
                                if item_id:
                                    img_elem = soup.find("div", attrs={"data-testid": f"product-item-id-{item_id}--image"})
                                    if img_elem:
                                        img_tag = img_elem.find("img")
                                        if img_tag:
                                            image_url = img_tag.get("src")
                                            
                                offers.append(ScrapedOffer(
                                    product_name=title,
                                    price=price,
                                    url=url,
                                    shop_name="Vinted",
                                    image_url=image_url,
                                    source_type="Peer-to-Peer",
                                    sale_type="Fixed_P2P",
                                    first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None),
                                    is_sold=False
                                ))
                                self.items_scraped += 1
                                page_count += 1
                            except Exception as e:
                                logger.warning(f"Error parseando item de Vinted: {e}")

                        self._log(
                            f"📄 [{self.shop_name}] '{search_query}' - Página {page}: {page_count} ofertas válidas (de {len(overlay_links)} anuncios)."
                        )

                        # Parada temprana por watermark: si la página ya es casi toda conocida en BD, evita pedir páginas siguientes
                        if (
                            page < pages_limit
                            and (known_urls or known_item_ids)
                            and len(overlay_links) >= self.WATERMARK_MIN_ITEMS
                            and (known_on_page / len(overlay_links)) >= self.WATERMARK_KNOWN_RATIO
                        ):
                            self.is_partial_scan = True
                            self._log(
                                f"⏭️ [{self.shop_name}] Watermark alcanzado en '{search_query}' pág. {page} "
                                f"({known_on_page}/{len(overlay_links)} ya conocidos). Saltando páginas restantes."
                            )
                            break

                        # Retardo de cortesía entre páginas
                        if page < pages_limit:
                            await asyncio.sleep(random.uniform(2.0, 3.5))
                    
                    # Si quedan consultas por realizar, hacemos una pausa mayor
                    if not self.blocked:
                        await asyncio.sleep(random.uniform(3.0, 5.0))
                    
                except Exception as e:
                    self._log(f"⚠️ Error escaneando término '{search_query}': {e}", level="warning")
                    
        except Exception as e:
            self._log(f"❌ Error crítico en VintedScraper: {e}", level="error")
        finally:
            if self._session:
                await self._session.close()
                self._session = None

        if filtered_noise > 0:
            self._log(f"🧹 [{self.shop_name}] Filtrados {filtered_noise} anuncios colaterales no-MOTU/merch en memoria.")
        self._log(f"📊 [{self.shop_name}] Total extraído: {len(offers)} ofertas.")
        return offers
