import os
import sys
import io
import asyncio
import logging
import re
import random
import json
from dotenv import load_dotenv
from pathlib import Path

# Load environment variables from absolute project root .env
project_root = Path(__file__).resolve().parent.parent.parent.parent
env_path = project_root / ".env"
load_dotenv(dotenv_path=env_path, override=True)

from abc import ABC, abstractmethod
from typing import List, Optional
from pydantic import BaseModel, Field
from datetime import datetime
from curl_cffi.requests import AsyncSession
from playwright.async_api import Page, BrowserContext

# [3OX] Unicode Resilience Shield
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
elif isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', line_buffering=True)

logger = logging.getLogger(__name__)

class ScrapedOffer(BaseModel):
    product_name: str
    price: float
    currency: str = "EUR"
    url: str
    shop_name: str
    is_available: bool = True
    image_url: Optional[str] = None
    ean: Optional[str] = None
    scraped_at: datetime = Field(default_factory=datetime.utcnow)
    source_type: str = "Retail" # Retail, Peer-to-Peer
    
    # Phase 39: Auction Intelligence
    sale_type: str = "Retail" # Retail, Auction, Fixed_P2P
    expiry_at: Optional[datetime] = None
    bids_count: int = 0
    time_left_raw: Optional[str] = None

    # Phase 41: Market Intelligence
    first_seen_at: Optional[datetime] = None
    sold_at: Optional[datetime] = None
    is_sold: bool = False
    original_listing_date: Optional[datetime] = None
    last_price_update: Optional[datetime] = None
    
    # Phase 42: Price Intelligence (Research-backed)
    shipping_price: Optional[float] = 0.0
    total_price: Optional[float] = None
    asin: Optional[str] = None

class BaseScraper(ABC):
    """
    Base Class for all Oracle Scrapers.
    Provides robust navigation, anti-detection, and metrics.
    """
    def __init__(self, shop_name: str, base_url: str = ""):
        self.spider_name = shop_name # Architecture Phase 41 Standard
        self.shop_name = shop_name # For repository compatibility
        self.base_url = base_url
        self.items_scraped = 0
        self.errors = 0
        self.blocked = False
        self.is_partial_scan = False
        self._http_session: Optional[AsyncSession] = None
        self._http_session_impersonate: Optional[str] = None
        self._last_visited_url: Optional[str] = None
        self.audit_logger = None # Optional AuditLogger injection
        self.log_callback = None # Function(str) to bridge logs to UI
        self.max_pages = 100  # Default max pages to crawl
        self.is_auction_source = False # True for Wallapop/eBay

    @abstractmethod
    async def search(self, query: str) -> List[ScrapedOffer]:
        """Entry point for searching items by query or 'auto' for global scan."""
        pass
    
    def _log(self, message: str, level: str = "info"):
        """Internal logger that also triggers the UI callback if registered."""
        msg_lower = message.lower()
        has_prefix = (
            f"[{self.spider_name.lower()}]" in msg_lower
            or f"[{self.shop_name.lower()}]" in msg_lower
            or msg_lower.startswith(f"{self.shop_name.lower()}:")
            or msg_lower.startswith(f"{self.spider_name.lower()}:")
        )
        prefixed_msg = message if has_prefix else f"[{self.shop_name}] {message}"

        # 1. Standard Python Logging
        lvl = getattr(logging, level.upper(), logging.INFO)
        logger.log(lvl, prefixed_msg)

        # 2. UI Tactical Console Bridge
        if self.log_callback:
            try:
                self.log_callback(prefixed_msg)
            except Exception:
                pass

    def _get_random_header(self) -> dict:
        """Returns a header suite aligned with curl-cffi TLS impersonation (Chrome 124)."""
        # Keep Chrome version consistent with default impersonate="chrome124" to avoid TLS/UA mismatch.
        versions = [
            ("124.0.0.0", "124"),
        ]
        ver_full, ver_major = random.choice(versions)
        
        ua = f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{ver_full} Safari/537.36"
        
        return {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "sec-ch-ua": f'"Not_A Brand";v="8", "Chromium";v="{ver_major}", "Google Chrome";v="{ver_major}"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1"
        }

    async def run(self, *args, **kwargs):
        """Legacy compatibility wrapper."""
        raise NotImplementedError("Oracle Scrapers now use .search(query)")

    async def _safe_navigate(self, page: Page, url: str, timeout: int = 60000, page_num: Optional[int] = None) -> bool:
        """Navigates with exponential backoff and randomized wait strategies."""
        wait_strategies = ["domcontentloaded", "load", "networkidle"]

        for attempt in range(3):
            try:
                strategy = random.choice(wait_strategies) if attempt > 0 else "domcontentloaded"
                # Clean URL logging to extract and show page number
                import urllib.parse
                resolved_page = page_num
                if resolved_page is None:
                    resolved_page = 1
                    try:
                        parsed = urllib.parse.urlparse(url)
                        query_lower = {
                            k.lower(): v for k, v in urllib.parse.parse_qs(parsed.query).items()
                        }
                        found_in_query = False
                        for param in ['page', 'p', 'start', 'offset', 'pagenum', 'pag', 'pageindex']:
                            if param in query_lower and query_lower[param]:
                                val = query_lower[param][0]
                                if param in ['start', 'offset']:
                                    resolved_page = (int(val) // 20) + 1
                                else:
                                    resolved_page = int(val)
                                found_in_query = True
                                break
                        if not found_in_query:
                            path_match = re.search(r"(?:_s|/page/)(\d+)", parsed.path, re.IGNORECASE)
                            if path_match:
                                resolved_page = int(path_match.group(1))
                    except Exception:
                        pass
                self._log(f"🧭 [{self.spider_name}] Accediendo a página {resolved_page}...")
                await page.goto(url, wait_until=strategy, timeout=timeout)
                return True
            except Exception as e:
                self._log(f"⚠️ Reintento {attempt+1} fallido: {str(e)[:50]}...", level="warning")
                # Exponential backoff: 3s, 6s, 12s...
                await asyncio.sleep(3 * (2 ** attempt))
        
        self.blocked = True
        return False

    def _normalize_price(self, raw_price_text: str) -> float:
        """Cleans messy price strings like '25,32 €' or 'Desde 12.00$'."""
        if not raw_price_text: return 0.0
        try:
            # Remove currency symbols and spaces
            txt = re.sub(r'[^0-9,.]', '', raw_price_text)
            # Handle European / US thousands + decimal separators
            if ',' in txt and '.' in txt:
                if txt.rfind(',') > txt.rfind('.'):
                    txt = txt.replace('.', '').replace(',', '.') # 1.234,56 -> 1234.56
                else:
                    txt = txt.replace(',', '') # 1,234.56 -> 1234.56
            elif ',' in txt:
                txt = txt.replace(',', '.') # 12,34 -> 12.34
            
            # Final cleanup
            return float(txt)
        except Exception:
            return 0.0

    async def _random_sleep(self, min_sec: float = 0.5, max_sec: float = 2.0):
        await asyncio.sleep(random.uniform(min_sec, max_sec))

    def _is_curl_get_mocked(self) -> bool:
        """Detecta si _curl_get fue mockeado en tests unitarios para no lanzar red real en helpers JSON."""
        return "unittest.mock" in type(self._curl_get).__module__

    async def _get_or_create_http_session(self, impersonate: str = "chrome124") -> AsyncSession:
        if self._http_session is None or self._http_session_impersonate != impersonate:
            await self._close_http_session()
            self._http_session = AsyncSession(impersonate=impersonate)
            self._http_session_impersonate = impersonate
        return self._http_session

    async def _close_http_session(self) -> None:
        if self._http_session is not None:
            try:
                await self._http_session.close()
            except Exception:
                pass
            self._http_session = None
            self._http_session_impersonate = None
        self._last_visited_url = None

    def _build_session_headers(self, url: str, extra_headers: Optional[dict] = None) -> dict:
        import urllib.parse

        headers = self._get_random_header()
        if self._last_visited_url:
            try:
                prev_host = urllib.parse.urlparse(self._last_visited_url).netloc.lower()
                curr_host = urllib.parse.urlparse(url).netloc.lower()
                if prev_host and prev_host == curr_host:
                    headers["Referer"] = self._last_visited_url
                    headers["sec-fetch-site"] = "same-origin"
            except Exception:
                pass
        if extra_headers:
            headers.update(extra_headers)
        return headers

    async def _curl_get(
        self, 
        url: str, 
        impersonate: str = "chrome124", 
        use_scraperapi: bool = False,
        scraperapi_params: dict = None
    ) -> Optional[str]:
        """
        Stealth GET request using curl-cffi impersonation with persistent session,
        cookie jar, same-origin Referer chaining, and polite 429 Retry-After handling.
        Optionally routes through ScraperAPI on cloud.
        """
        try:
            api_key = os.environ.get("SCRAPERAPI_KEY")
            if use_scraperapi and api_key:
                import urllib.parse
                params = {"api_key": api_key, "url": url}
                if scraperapi_params:
                    params.update(scraperapi_params)
                
                query_string = urllib.parse.urlencode(params)
                scraperapi_url = f"http://api.scraperapi.com?{query_string}"
                self._log(f"📡 Ruteando a través de ScraperAPI: {url}")
                # For ScraperAPI, do NOT send custom headers since ScraperAPI manages them
                async with AsyncSession() as session:
                    resp = await session.get(scraperapi_url, timeout=60)
                    if resp.status_code == 200:
                        return resp.text
                    
                    self._log(f"❌ ScraperAPI devolvió HTTP {resp.status_code} para {url}", level="error")
                    if resp.status_code in [403, 429]:
                        self.blocked = True
                    return None
            
            headers = self._build_session_headers(url)
            session = await self._get_or_create_http_session(impersonate=impersonate)
            self._log(f"🌩️ Infiltración vía curl-cffi (impersonate={impersonate}) a {url}...")
            resp = await session.get(url, headers=headers, impersonate=impersonate, timeout=30)

            if resp.status_code == 429:
                retry_hdr = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
                try:
                    wait_s = min(max(float(retry_hdr), 1.0), 6.0) if retry_hdr else 2.0
                except (TypeError, ValueError):
                    wait_s = 2.0
                self._log(f"⏳ HTTP 429 en {url}. Esperando {wait_s:.1f}s (Retry-After) antes de reintentar...", level="warning")
                await asyncio.sleep(wait_s)
                resp = await session.get(url, headers=headers, impersonate=impersonate, timeout=30)

            if resp.status_code == 200:
                self._last_visited_url = url
                return resp.text
            
            if resp.status_code in [403, 429]:
                self._log(f"⚠️ Bloqueo detectado (HTTP {resp.status_code})...", level="warning")
                self._detect_block(resp.text)
                self.blocked = True
            else:
                self._log(f"❌ Error HTTP {resp.status_code} en {url}", level="error")
            
            return None
        except Exception as e:
            self._log(f"❌ Fallo crítico en curl-get: {str(e)[:100]}", level="error")
            return None

    async def _curl_get_json(
        self,
        url: str,
        params: Optional[dict] = None,
        extra_headers: Optional[dict] = None,
        impersonate: str = "chrome124",
    ) -> Optional[object]:
        """
        Lightweight AJAX/REST JSON GET reusing the scraper's persistent TLS session & cookie jar.
        Returns parsed JSON object (dict/list) on HTTP 200 valid JSON; returns None on HTML/non-JSON
        without marking blocked; marks self.blocked=True on HTTP 403/429.
        """
        try:
            merged_extra = {
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "sec-fetch-dest": "empty",
                "sec-fetch-mode": "cors",
            }
            if extra_headers:
                merged_extra.update(extra_headers)
            headers = self._build_session_headers(url, extra_headers=merged_extra)
            session = await self._get_or_create_http_session(impersonate=impersonate)
            resp = await session.get(url, params=params, headers=headers, impersonate=impersonate, timeout=25)

            if resp.status_code == 429:
                retry_hdr = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
                try:
                    wait_s = min(max(float(retry_hdr), 1.0), 6.0) if retry_hdr else 2.0
                except (TypeError, ValueError):
                    wait_s = 2.0
                await asyncio.sleep(wait_s)
                resp = await session.get(url, params=params, headers=headers, impersonate=impersonate, timeout=25)

            if resp.status_code in (403, 429):
                self._log(f"⚠️ Bloqueo JSON detectado (HTTP {resp.status_code}) en {url}", level="warning")
                self.blocked = True
                return None
            if resp.status_code != 200:
                return None

            self._last_visited_url = url
            try:
                return resp.json()
            except Exception:
                return None
        except Exception as e:
            self._log(f"⚠️ Fallo en _curl_get_json ({url}): {str(e)[:100]}", level="debug")
            return None

    def _detect_block(self, html_content: str):
        """Analyzes HTML for common block patterns and logs snippets."""
        if not html_content:
            return False

        patterns = {
            "Cloudflare Turnstile / Challenge": r"<title>just a moment|cf-chl|turnstile|cloudflare|ray id|checking your browser",
            "eBay Anti-Bot / CAPTCHA": r"splashui/captcha|pardon our interruption",
            "CAPTCHA": r"captcha|robot|verify you are human",
            "CloudFront": r"cloudfront|request could not be satisfied|request blocked",
            "DataDome": r"datadome|dd=",
            "Amazon Block": r"api-services-support|access denied|request could not be satisfied",
        }
        
        for name, pattern in patterns.items():
            if re.search(pattern, html_content, re.IGNORECASE):
                self._log(f"🛡️ Bloqueo detectado: {name}", level="warning")
                # Log snippet for diagnosis
                snippet = html_content[:200].replace('\n', ' ')
                self._log(f"🔍 Snippet: {snippet}...", level="debug")
                return True
        return False

    @staticmethod
    def _normalize_known_url(url: str) -> str:
        """Normaliza una URL para comparaciones de watermark (sin querystring, hash ni barra final)."""
        if not url:
            return ""
        return str(url).split("?")[0].split("#")[0].rstrip("/").lower()

    def _load_known_urls(
        self,
        shop_name: Optional[str] = None,
        url_domain_hint: Optional[str] = None,
        max_per_table: int = 5000,
    ) -> set[str]:
        """
        Carga URLs normalizadas ya conocidas en BD (offers + pending_matches + blackcluded_items)
        para habilitar parada temprana (watermark) en búsquedas ordenadas por novedades.
        Best-effort: devuelve set() si la BD no está disponible o en tests offline sin BD en memoria.
        """
        target_shop = shop_name or self.shop_name
        try:
            from src.domain.models import BlackcludedItemModel, OfferModel, PendingMatchModel
            from src.infrastructure.database_cloud import SessionCloud

            if os.environ.get("PYTEST_CURRENT_TEST"):
                bind = getattr(SessionCloud, "kw", {}).get("bind")
                bind_url = str(getattr(bind, "url", "")) if bind is not None else ""
                if "memory" not in bind_url:
                    return set()

            known: set[str] = set()
            with SessionCloud() as db:
                offer_rows = (
                    db.query(OfferModel.url)
                    .filter(OfferModel.shop_name == target_shop)
                    .order_by(OfferModel.id.desc())
                    .limit(max_per_table)
                    .all()
                )
                pending_rows = (
                    db.query(PendingMatchModel.url)
                    .filter(PendingMatchModel.shop_name == target_shop)
                    .order_by(PendingMatchModel.id.desc())
                    .limit(max_per_table)
                    .all()
                )
                black_rows = []
                if url_domain_hint:
                    black_rows = (
                        db.query(BlackcludedItemModel.url)
                        .filter(BlackcludedItemModel.url.ilike(f"%{url_domain_hint}%"))
                        .order_by(BlackcludedItemModel.id.desc())
                        .limit(max_per_table)
                        .all()
                    )

            for rows in (offer_rows, pending_rows, black_rows):
                for (raw_url,) in rows:
                    norm = self._normalize_known_url(raw_url)
                    if norm:
                        known.add(norm)
            return known
        except Exception:
            return set()


# end of file
