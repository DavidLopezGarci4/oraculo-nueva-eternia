"""
WallapopManualScraper — Estrategia ALTERNATIVA de extracción de Wallapop.

Objetivo: resolver los bloqueos WAF de CloudFront que sufre el scraper automático
(`WallapopScraper`) cuando se ejecuta desde la IP de datacenter del servidor (OCI).

Diferencias clave frente al scraper clásico:

  1. FIRMA REAL DE LA API v3 (X-Signature): reproduce la firma HMAC que exige
     `api.wallapop.com/api/v3/search` mediante `WallapopSigner`. La llamada "directa"
     del scraper clásico NO firmaba, y CloudFront/Wallapop la penalizaba de inmediato.

  2. IMPERSONACIÓN TLS (curl_cffi chrome): huella TLS/JA3 de Chrome real, no de Python.

  3. PROXY RESIDENCIAL "BYO" (Bring Your Own): si se define la variable de entorno
     `WALLAPOP_RESIDENTIAL_PROXY` (p. ej. una IP residencial/móvil de España, o el túnel
     de la máquina local del usuario), la petición sale por una IP no vetada → bypass real.
     Sin proxy, desde el datacenter, seguirá bloqueado: en ese caso el sistema recomienda
     usar el "Nexus Local Bridge" (ver docs/technical/PLAN_WALLAPOP_NEXUS_LOCAL.md).

Se registra en el orquestador como spider "WallapopManual" y se dispara manualmente
desde el panel de Configuración (endpoint /api/scrapers/run).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
import random
from typing import List, Optional

from curl_cffi.requests import AsyncSession

from src.core.vintage_utils import (
    check_is_vintage,
    is_excluded_motu_merchandise,
    validate_motu_relevance,
)
from src.infrastructure.scrapers.base import BaseScraper, ScrapedOffer
from src.infrastructure.scrapers.wallapop_section_api import search_wallapop_section
from src.infrastructure.scrapers.wallapop_signed_api import search_wallapop_v3_signed


class WallapopManualScraper(BaseScraper):
    """
    Scraper de Wallapop basado en el endpoint orgánico /api/v3/search/section con
    TLS impersonation Chrome 124 (validado en PokeCardTrack).
    Soporta modo básico (tríada core) y modo completo escalonado (5 familias con paginación profunda).
    Incluye fallback defensivo a API v3 firmada si se requiere.
    """

    CORE_QUERIES = [
        "masters of the universe origins",
        "motu origins",
        "motu",
    ]

    ROTATING_QUERIES = [
        "turtles of grayskull",
        "masters del universo origins",
        "cartoon collection motu",
        "he-man origins",
    ]

    FULL_FAMILIES = {
        "1. Núcleo Canónico": [
            "masters of the universe origins",
            "motu origins",
            "masters del universo origins",
            "motu",
        ],
        "2. Vendedores Casuales": [
            "he-man origins",
            "skeletor origins",
        ],
        "3. Sub-líneas y Exclusivas": [
            "turtles of grayskull",
            "cartoon collection motu",
            "mattel creations motu",
        ],
        "4. Vehículos y Playsets": [
            "castillo grayskull origins",
            "snake mountain origins",
        ],
        "5. Lotes": [
            "lote motu origins",
        ],
    }

    WATERMARK_MIN_ITEMS = 5
    WATERMARK_KNOWN_RATIO = 0.85

    @classmethod
    def _get_auto_queries(cls, now: Optional[datetime] = None) -> List[str]:
        """Devuelve la tríada principal + 1 término rotativo por franja horaria (02:00 / 14:30)."""
        ref = now or datetime.now(timezone.utc)
        slot = (ref.timetuple().tm_yday * 2) + (0 if ref.hour < 12 else 1)
        rotating = cls.ROTATING_QUERIES[slot % len(cls.ROTATING_QUERIES)]
        return [*cls.CORE_QUERIES, rotating]

    def __init__(self):
        super().__init__(shop_name="Wallapop", base_url="https://es.wallapop.com")
        self.is_auction_source = True  # Peer-to-Peer -> Purgatorio

    async def _search_single(
        self, session: AsyncSession, query: str, proxy: str | None, start: int = 0, next_page: str | None = None
    ):
        # 1. Prioridad: Endpoint orgánico /api/v3/search/section (0 tokens, TLS chrome124)
        section_result = await search_wallapop_section(
            session,
            query,
            proxy=proxy,
            max_items=40,
            next_page=next_page,
            log_callback=self._log,
            shop_name_override=self.shop_name,
        )
        if not section_result.blocked and (section_result.offers or section_result.next_page):
            return section_result

        # 2. Si se detecta bloqueo WAF en section, intentar fallback defensivo a API v3 firmada
        if section_result.blocked:
            self._log("🛡️ Section API bloqueada. Probando fallback defensivo a API v3 firmada...", level="warning")
            signed_result = await search_wallapop_v3_signed(
                session,
                query,
                proxy=proxy,
                max_items=40,
                start=start,
                next_page=next_page,
                log_callback=self._log,
                shop_name_override=self.shop_name,
            )
            if signed_result.blocked:
                self.blocked = True
            return signed_result

        return section_result

    async def _search_with_pagination(
        self,
        session: AsyncSession,
        query: str,
        proxy: str | None,
        max_pages: int = 3,
        known_urls: Optional[set[str]] = None,
    ) -> List[ScrapedOffer]:
        offers: List[ScrapedOffer] = []
        next_page = None
        for page_idx in range(max_pages):
            if self.blocked:
                break
            res = await self._search_single(session, query, proxy, start=0, next_page=next_page)
            page_offers = res.offers or []
            page_count = len(page_offers)
            if page_offers:
                offers.extend(page_offers)
            self._log(f"📄 [{self.shop_name}] '{query}' - Página {page_idx + 1}: {page_count} ofertas extraídas.")
            if res.blocked:
                self.blocked = True
                break
            if not res.next_page:
                break

            # Parada temprana por watermark: al ordenar por novedades, si casi toda la página
            # ya existe en BD/Purgatorio/Lista Negra, cortamos para ahorrar peticiones.
            if (
                page_idx < max_pages - 1
                and known_urls
                and page_count >= self.WATERMARK_MIN_ITEMS
            ):
                known_on_page = sum(
                    1 for o in page_offers if self._normalize_known_url(o.url) in known_urls
                )
                if (known_on_page / page_count) >= self.WATERMARK_KNOWN_RATIO:
                    self.is_partial_scan = True
                    self._log(
                        f"⏭️ [{self.shop_name}] Watermark alcanzado en '{query}' pág. {page_idx + 1} "
                        f"({known_on_page}/{page_count} ya conocidos). Deteniendo paginación."
                    )
                    break

            next_page = res.next_page
            if page_idx < max_pages - 1:
                await asyncio.sleep(random.uniform(2.5, 4.5))
        return offers

    @staticmethod
    def _resolve_fallback_proxy() -> Optional[str]:
        return os.environ.get("WARP_PROXY") or None

    @staticmethod
    def _get_apify_tokens() -> List[str]:
        candidates = [
            os.environ.get("APIFY_TOKEN"),
            os.environ.get("APIFY_TOKEN2") or os.environ.get("APYFY_TOKEN2"),
            os.environ.get("APIFY_TOKEN3"),
        ]
        return [t for t in candidates if t]

    async def _search_apify_fallback(self, queries: List[str], max_items: int = 40) -> List[ScrapedOffer]:
        """Opción 4 (Aditiva): Fallback a Apify Actor en GitHub Actions cuando las IPs están bloqueadas por WAF."""
        from src.infrastructure.scrapers.wallapop_scraper import WallapopScraper

        tokens = self._get_apify_tokens()
        if not tokens:
            return []

        parser_helper = WallapopScraper()
        collected: List[ScrapedOffer] = []

        async with AsyncSession() as session:
            for q in queries:
                if not q or check_is_vintage(q):
                    continue
                for idx, token in enumerate(tokens, start=1):
                    if token in WallapopScraper.global_apify_exhausted_tokens:
                        continue
                    try:
                        apify_url = (
                            "https://api.apify.com/v2/acts/igolaizola~wallapop-scraper/"
                            f"run-sync-get-dataset-items?token={token}"
                        )
                        resp = await session.post(
                            apify_url,
                            json={
                                "query": q,
                                "maxItems": max_items,
                                "postalCode": "28001",
                                "orderBy": "newest",
                            },
                            headers={"Content-Type": "application/json"},
                            timeout=120,
                        )
                        if resp.status_code in (200, 201):
                            items = resp.json()
                            if isinstance(items, list):
                                parsed = parser_helper._parse_wallapop_json_objects(items[:max_items])
                                for o in parsed:
                                    o.shop_name = self.shop_name
                                collected.extend(parsed)
                                self._log(
                                    f"📄 [{self.shop_name}] [Apify Token {idx}] '{q}': {len(parsed)} ofertas extraídas."
                                )
                            break
                        if resp.status_code in (402, 429):
                            self._log(
                                f"⚠️ [{self.shop_name}] Apify Token {idx} agotado (HTTP {resp.status_code}). Rotando...",
                                level="warning",
                            )
                            WallapopScraper.global_apify_exhausted_tokens.add(token)
                        else:
                            self._log(
                                f"⚠️ [{self.shop_name}] Apify Token {idx} devolvió HTTP {resp.status_code}.",
                                level="warning",
                            )
                    except Exception as e:
                        self._log(
                            f"⚠️ [{self.shop_name}] Error consultando Apify Token {idx} para '{q}': {e}",
                            level="warning",
                        )

        return collected

    async def search(self, query: str = "auto") -> List[ScrapedOffer]:
        self.blocked = False
        self.is_partial_scan = False
        if query != "auto" and check_is_vintage(query):
            self._log(f"🚫 WallapopManual: Búsqueda vintage bloqueada por política AGENTS.md ({query}).", level="warning")
            return []
        self._log("⚔️ Wallapop: Extracción directa vía API v3 oficial (ingeniería inversa local, 100% gratuita sin APIs de terceros).")

        proxy = os.environ.get("WALLAPOP_RESIDENTIAL_PROXY") or None
        if proxy:
            self._log("🛰️ Proxy residencial detectado. Ruteando por IP no vetada.")
        else:
            self._log("ℹ️ Conexión directa residencial (coste 0€).")

        q_clean = (query or "").strip().lower()
        is_deep_mode = q_clean in ["completo", "full", "deep", "exhaustivo"]

        known_urls = await asyncio.to_thread(self._load_known_urls, self.shop_name, "wallapop.")

        all_offers: List[ScrapedOffer] = []
        active_queries: List[str] = []

        if is_deep_mode:
            self._log("🌟 [NEXUS COMPLETO] Iniciando Incursión Profunda Escalonada (5 Familias con Paginación Segura)...")
            active_queries = self._get_auto_queries()
            async with AsyncSession() as session:
                for family_name, terms in self.FULL_FAMILIES.items():
                    if self.blocked:
                        self._log("🛡️ [Wallapop] Circuit breaker activo tras bloqueo WAF. Abortando familias restantes.", level="warning")
                        break
                    self._log(f"📂 Procesando Familia: {family_name}...")
                    for t in terms:
                        if self.blocked:
                            break
                        term_offers = await self._search_with_pagination(
                            session, t, proxy, max_pages=2, known_urls=known_urls
                        )
                        all_offers.extend(term_offers)
                        if not self.blocked:
                            await asyncio.sleep(random.uniform(3.5, 5.5))
                    if not self.blocked:
                        await asyncio.sleep(random.uniform(4.5, 6.5))
        else:
            # Modo estándar (auto): novedades con paginación y parada temprana por watermark
            if q_clean in ["auto", "basico", "basic", ""]:
                queries = self._get_auto_queries()
            elif "," in query:
                queries = [q.strip() for q in query.split(",") if q.strip()]
            else:
                queries = [query.strip()]
            active_queries = list(queries)

            async with AsyncSession() as session:
                for idx, q in enumerate(queries):
                    if self.blocked:
                        self._log("🛡️ [Wallapop] Circuit breaker activo tras bloqueo WAF. Saltando consultas restantes.", level="warning")
                        break
                    term_offers = await self._search_with_pagination(
                        session, q, proxy, max_pages=3, known_urls=known_urls
                    )
                    all_offers.extend(term_offers)
                    if not self.blocked and idx < len(queries) - 1:
                        await asyncio.sleep(random.uniform(3.0, 5.0))

        # Opción 3 (Aditiva): Reintentar vía WARP_PROXY si la conexión directa fue bloqueada por WAF
        warp_proxy = self._resolve_fallback_proxy()
        if not all_offers and self.blocked and not proxy and warp_proxy:
            self.blocked = False
            self._log("🛰️ Wallapop [Opción 3 WARP]: Reintentando APIs v3 vía WARP_PROXY...")
            async with AsyncSession() as warp_session:
                for idx, q in enumerate(active_queries):
                    if self.blocked:
                        self._log("🛡️ [Wallapop WARP] Bloqueo detectado. Abortando consultas restantes.", level="warning")
                        break
                    term_offers = await self._search_with_pagination(
                        warp_session, q, warp_proxy, max_pages=2, known_urls=known_urls
                    )
                    all_offers.extend(term_offers)
                    if not self.blocked and idx < len(active_queries) - 1:
                        await asyncio.sleep(random.uniform(2.0, 3.5))

        # Opción 4 (Aditiva): Fallback a Apify Actor en GitHub Actions (o si se habilita explícitamente)
        apify_allowed = (
            os.environ.get("GITHUB_ACTIONS") == "true"
            or os.environ.get("WALLAPOP_ENABLE_APIFY_FALLBACK", "").strip().lower() == "true"
        )
        if not all_offers and self.blocked and apify_allowed and self._get_apify_tokens():
            self._log("📡 Wallapop [Opción 4 API Apify]: Activando rotación de tokens Apify (igolaizola~wallapop-scraper)...")
            apify_offers = await self._search_apify_fallback(active_queries, max_items=40)
            if apify_offers:
                all_offers.extend(apify_offers)

        # Deduplicar por URL y filtrar vintage + no-MOTU + merch en memoria (AGENTS.md Regla 2)
        seen = set()
        unique: List[ScrapedOffer] = []
        filtered_noise = 0
        for o in all_offers:
            if check_is_vintage(o.product_name) or check_is_vintage(o.url):
                continue
            ok_motu, _ = validate_motu_relevance(o.product_name, url=o.url)
            if not ok_motu or is_excluded_motu_merchandise(o.product_name, o.url):
                filtered_noise += 1
                continue
            if o.url not in seen:
                seen.add(o.url)
                unique.append(o)

        if filtered_noise > 0:
            self._log(f"🧹 [{self.shop_name}] Filtrados {filtered_noise} anuncios colaterales no-MOTU/merch en memoria.")

        self.items_scraped = len(unique)
        if unique:
            self.blocked = False
            self._log(f"📊 [{self.shop_name}] Total extraído: {self.items_scraped} reliquias únicas enviadas al Purgatorio.")
        elif self.blocked:
            self._log(
                "🛡️ WallapopManual: bloqueado por WAF en todas las búsquedas. "
                "Verifica que el Nexus Local Bridge (.\\oraculo.ps1 → Opción [4]) esté corriendo con IP residencial.",
                level="warning",
            )
        else:
            self._log(f"📊 [{self.shop_name}] Total extraído: 0 reliquias únicas enviadas al Purgatorio.")
        return unique


if __name__ == "__main__":
    import asyncio
    import logging
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    async def _test():
        s = WallapopManualScraper()
        res = await s.search("masters of the universe origins")
        print(f"\nTotal: {len(res)} (blocked={s.blocked})")
        for r in res[:10]:
            print(f"- {r.product_name}: {r.price}€ -> {r.url}")

    asyncio.run(_test())
