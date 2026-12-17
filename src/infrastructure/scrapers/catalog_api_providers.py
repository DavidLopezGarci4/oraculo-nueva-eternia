"""
Proveedores oficiales de API y Feeds de producto para fallback de extracción
cuando los scrapers HTML en datacenter sufren bloqueos perimetrales o cambios de DOM.

Reglas de diseño:
- 100% aditivo: nunca elimina ni reemplaza los scrapers existentes.
- Sin evasión/resolución de CAPTCHAs ni retos anti-bot: usa únicamente APIs
  oficiales de primera parte (eBay Browse API), feeds de comercio/afiliación
  (XML/RSS/Atom/CSV/JSON, incluido gzip) y APIs de índice/Google Shopping.
- Tolerante a `image_url=None` (si una API no devuelve imagen, la oferta es válida).
- Respeta estrictamente la prohibición temporal de artículos vintage (AGENTS.md).
"""
from __future__ import annotations

import base64
import csv
import gzip
import io
import json
import logging
import os
import re
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import httpx

from src.core.vintage_utils import check_is_vintage
from src.infrastructure.scrapers.base import ScrapedOffer

logger = logging.getLogger(__name__)

# Caché en memoria para tokens OAuth2 Application Access de eBay Browse API:
# (client_id, sandbox) -> (access_token, monotonic_expiry_ts)
_EBAY_TOKEN_CACHE: Dict[Tuple[str, bool], Tuple[str, float]] = {}

MOTU_API_KEYWORDS = (
    "masters",
    "universe",
    "universo",
    "origins",
    "origenes",
    "orígenes",
    "motu",
    "he-man",
    "heman",
    "skeletor",
    "grayskull",
    "eternia",
    "masterverse",
    "cartoon collection",
    "turtles of grayskull",
    "snakemen",
    "snake mountain",
    "hordak",
    "she-ra",
    "man-at-arms",
)


def _emit_log(
    log_callback: Optional[Callable[[str], None]],
    msg: str,
    level: str = "info",
) -> None:
    lvl = getattr(logging, level.upper(), logging.INFO)
    logger.log(lvl, msg)
    if log_callback:
        try:
            log_callback(msg)
        except Exception:
            pass


def _normalize_accents(text: str) -> str:
    if not text:
        return ""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


def _normalize_price_value(raw: Any) -> float:
    """Convierte importes numéricos o cadenas localizadas ('24,95 €', '$19.99', '1.234,56') a float."""
    if raw is None or isinstance(raw, bool):
        return 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if val > 0 else 0.0

    text = str(raw).strip()
    if not text:
        return 0.0

    cleaned = re.sub(r"[^0-9.,]", "", text)
    if not cleaned:
        return 0.0

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        if cleaned.count(",") > 1:
            parts = cleaned.split(",")
            cleaned = "".join(parts[:-1]) + "." + parts[-1]
        else:
            cleaned = cleaned.replace(",", ".")
    elif cleaned.count(".") > 1:
        parts = cleaned.split(".")
        if len(parts[-1]) == 2:
            cleaned = "".join(parts[:-1]) + "." + parts[-1]
        else:
            cleaned = "".join(parts)

    try:
        val = float(cleaned)
        return round(val, 2) if val > 0 else 0.0
    except ValueError:
        return 0.0


def _extract_canonical_domain(url: str) -> str:
    if not url:
        return ""
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().strip()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def _matches_merchant(
    source: Optional[str],
    link: Optional[str],
    domain_filter: str,
    merchant_aliases: Iterable[str],
) -> bool:
    domain_norm = (domain_filter or "").lower().strip()
    if domain_norm.startswith("www."):
        domain_norm = domain_norm[4:]

    link_domain = _extract_canonical_domain(link or "")
    if domain_norm and link_domain:
        if link_domain == domain_norm or link_domain.endswith(f".{domain_norm}"):
            return True

    source_norm = _normalize_accents((source or "").lower().strip())
    if source_norm:
        for alias in merchant_aliases:
            alias_norm = _normalize_accents(str(alias).lower().strip())
            if alias_norm and alias_norm in source_norm:
                return True

    return False


def _has_motu_keyword(text: str) -> bool:
    if not text:
        return False
    norm = _normalize_accents(text.lower())
    return any(_normalize_accents(kw) in norm for kw in MOTU_API_KEYWORDS)


def _matches_ebay_query_context(title: str, search_query: str) -> bool:
    title_norm = _normalize_accents((title or "").lower())
    query_norm = _normalize_accents((search_query or "").lower())
    if "origins" in query_norm or "origenes" in query_norm:
        return any(
            kw in title_norm
            for kw in ("origins", "origenes", "cartoon collection", "turtles of grayskull")
        )
    return True


def _extract_ebay_itm_id(url: str) -> str:
    m = re.search(r"/itm/(?:[^/]+/)?(\d+)", url or "")
    return m.group(1) if m else (url or "")


def _canonical_ebay_url(raw_url: str, item_id: str = "") -> Optional[str]:
    clean = (raw_url or "").split("?")[0].strip()
    if clean.startswith("/itm/"):
        clean = f"https://www.ebay.es{clean}"
    if not clean and item_id:
        m = re.search(r"\|(\d+)\|", item_id)
        if m:
            clean = f"https://www.ebay.es/itm/{m.group(1)}"
    if not clean or "/itm/" not in clean:
        return None
    if re.search(r"/itm/(?:[^/]+/)?123456/?$", clean):
        return None
    return clean


async def _get_ebay_oauth_token(
    client: httpx.AsyncClient,
    client_id: str,
    client_secret: str,
    sandbox: bool = False,
) -> Optional[str]:
    cache_key = (client_id, sandbox)
    cached = _EBAY_TOKEN_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and cached[1] > now + 60.0:
        return cached[0]

    base_host = "https://api.sandbox.ebay.com" if sandbox else "https://api.ebay.com"
    token_url = f"{base_host}/identity/v1/oauth2/token"
    creds = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")

    resp = await client.post(
        token_url,
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        data={
            "grant_type": "client_credentials",
            "scope": "https://api.ebay.com/oauth/api_scope",
        },
        timeout=20.0,
    )
    if resp.status_code != 200:
        logger.warning(f"[eBay Browse API] Error OAuth HTTP {resp.status_code}: {resp.text[:200]}")
        return None

    payload = resp.json()
    token = payload.get("access_token")
    expires_in = float(payload.get("expires_in") or 7200)
    if token:
        _EBAY_TOKEN_CACHE[cache_key] = (token, now + expires_in)
    return token


async def fetch_ebay_browse_api_offers(
    queries: List[str],
    client_id: str,
    client_secret: str,
    marketplace_id: str = "EBAY_ES",
    sandbox: bool = False,
    log_callback: Optional[Callable[[str], None]] = None,
) -> List[ScrapedOffer]:
    """
    Consulta oficial 1st-party a eBay Browse API (`item_summary/search`).
    Devuelve ofertas válidas aunque `image.imageUrl` venga vacío (`image_url=None`).
    """
    if not client_id or not client_secret or not queries:
        return []

    base_host = "https://api.sandbox.ebay.com" if sandbox else "https://api.ebay.com"
    search_endpoint = f"{base_host}/buy/browse/v1/item_summary/search"
    offers: List[ScrapedOffer] = []
    seen_itm_ids: set[str] = set()

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            token = await _get_ebay_oauth_token(client, client_id, client_secret, sandbox=sandbox)
            if not token:
                _emit_log(log_callback, "⚠️ [Ebay.es] No se pudo obtener token OAuth2 de eBay Browse API.", level="warning")
                return []

            headers = {
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
                "Accept": "application/json",
            }

            for q in queries:
                if not q or check_is_vintage(q):
                    continue
                q_count = 0
                for page_idx in range(2):
                    offset = page_idx * 100
                    params = {
                        "q": q,
                        "limit": 100,
                        "offset": offset,
                        "sort": "newlyListed",
                        "filter": "buyingOptions:{FIXED_PRICE},conditions:{NEW},itemLocationCountry:ES",
                    }
                    resp = await client.get(search_endpoint, headers=headers, params=params, timeout=25.0)
                    if resp.status_code == 401:
                        _EBAY_TOKEN_CACHE.pop((client_id, sandbox), None)
                        token = await _get_ebay_oauth_token(client, client_id, client_secret, sandbox=sandbox)
                        if not token:
                            break
                        headers["Authorization"] = f"Bearer {token}"
                        resp = await client.get(search_endpoint, headers=headers, params=params, timeout=25.0)

                    if resp.status_code != 200:
                        _emit_log(
                            log_callback,
                            f"⚠️ [Ebay.es] eBay Browse API devolvió HTTP {resp.status_code} para '{q}'.",
                            level="warning",
                        )
                        break

                    data = resp.json()
                    summaries = data.get("itemSummaries") or []
                    if not summaries:
                        break

                    for item in summaries:
                        title = str(item.get("title") or "").strip()
                        if not title:
                            continue
                        if check_is_vintage(title):
                            continue
                        if not _matches_ebay_query_context(title, q):
                            continue

                        price_obj = item.get("price") or {}
                        price_val = _normalize_price_value(price_obj.get("value"))
                        if price_val <= 0:
                            continue
                        currency = str(price_obj.get("currency") or "EUR").upper()

                        shipping_val = 0.0
                        for ship in item.get("shippingOptions") or []:
                            cost_obj = ship.get("shippingCost") if isinstance(ship, dict) else None
                            if isinstance(cost_obj, dict) and cost_obj.get("value") is not None:
                                shipping_val = _normalize_price_value(cost_obj.get("value"))
                                break

                        canonical_url = _canonical_ebay_url(
                            str(item.get("itemWebUrl") or ""),
                            str(item.get("itemId") or ""),
                        )
                        if not canonical_url:
                            continue
                        itm_key = _extract_ebay_itm_id(canonical_url)
                        if itm_key in seen_itm_ids:
                            continue
                        seen_itm_ids.add(itm_key)

                        img_obj = item.get("image")
                        image_url = img_obj.get("imageUrl") if isinstance(img_obj, dict) else None
                        if not image_url:
                            image_url = None

                        buying_opts = item.get("buyingOptions") or []
                        sale_type = (
                            "Auction"
                            if ("AUCTION" in buying_opts and "FIXED_PRICE" not in buying_opts)
                            else "Fixed_P2P"
                        )

                        offers.append(
                            ScrapedOffer(
                                product_name=title,
                                price=price_val,
                                currency=currency,
                                shipping_price=shipping_val,
                                total_price=round(price_val + shipping_val, 2),
                                url=canonical_url,
                                shop_name="Ebay.es",
                                image_url=image_url,
                                source_type="Peer-to-Peer",
                                sale_type=sale_type,
                                first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None),
                                is_sold=False,
                            )
                        )
                        q_count += 1

                    total = int(data.get("total") or 0)
                    if len(summaries) < 100 or (offset + 100) >= total:
                        break

                _emit_log(log_callback, f"🔑 [Ebay.es] Browse API '{q}': {q_count} ofertas extraídas.")
    except Exception as e:
        _emit_log(log_callback, f"⚠️ [Ebay.es] Error consultando eBay Browse API: {e}", level="warning")

    return offers


def _local_tag_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    if ":" in tag:
        return tag.split(":", 1)[1].lower()
    return tag.lower()


def _parse_availability_flag(raw_val: Any) -> bool:
    if raw_val is None:
        return True
    if isinstance(raw_val, bool):
        return raw_val
    txt = str(raw_val).strip().lower()
    if not txt:
        return True
    if txt in ("0", "false", "no", "n", "out of stock", "out_of_stock", "outofstock", "preorder", "agotado", "nicht lieferbar"):
        return False
    return True


def _parse_feed_xml(
    text: str,
    shop_name: str,
    default_currency: str,
    require_motu_filter: bool,
    source_type: str,
    sale_type: str,
    seen_urls: set[str],
) -> List[ScrapedOffer]:
    offers: List[ScrapedOffer] = []
    root = ET.fromstring(text)

    candidate_nodes: List[ET.Element] = []
    for elem in root.iter():
        lname = _local_tag_name(elem.tag)
        if lname in ("item", "entry", "product", "offer"):
            candidate_nodes.append(elem)

    for node in candidate_nodes:
        fields: Dict[str, str] = {}
        link_href: Optional[str] = None
        for child in node:
            cname = _local_tag_name(child.tag)
            ctext = (child.text or "").strip()
            if cname == "link":
                href_attr = (child.attrib.get("href") or "").strip()
                link_href = href_attr or ctext or link_href
            elif cname not in fields and ctext:
                fields[cname] = ctext

        title = fields.get("title") or fields.get("name") or fields.get("product_name") or ""
        url = (link_href or fields.get("url") or fields.get("product_url") or fields.get("aw_deep_link") or fields.get("merchant_deep_link") or "").strip()
        if not title or not url:
            continue
        if check_is_vintage(title) or check_is_vintage(url):
            continue
        if require_motu_filter and not _has_motu_keyword(title):
            continue

        sale_p = _normalize_price_value(fields.get("sale_price"))
        base_p = _normalize_price_value(fields.get("price") or fields.get("search_price") or fields.get("store_price"))
        price_val = sale_p if sale_p > 0 else base_p
        if price_val <= 0:
            continue

        if url in seen_urls:
            continue
        seen_urls.add(url)

        raw_price_str = fields.get("sale_price") or fields.get("price") or ""
        curr = default_currency
        curr_match = re.search(r"\b(EUR|USD|GBP)\b", raw_price_str, re.IGNORECASE)
        if curr_match:
            curr = curr_match.group(1).upper()
        elif fields.get("currency"):
            curr = fields["currency"].upper()

        img_url = fields.get("image_link") or fields.get("image_url") or fields.get("merchant_image_url") or None
        ean = fields.get("gtin") or fields.get("ean") or fields.get("gtin13") or None
        if ean and not re.match(r"^\d{8,14}$", ean.strip()):
            ean = None

        is_avl = _parse_availability_flag(fields.get("availability") or fields.get("in_stock"))

        offers.append(
            ScrapedOffer(
                product_name=title,
                price=price_val,
                currency=curr,
                url=url,
                shop_name=shop_name,
                image_url=img_url,
                ean=ean.strip() if ean else None,
                is_available=is_avl,
                source_type=source_type,
                sale_type=sale_type,
            )
        )

    return offers


def _parse_feed_csv(
    text: str,
    shop_name: str,
    default_currency: str,
    require_motu_filter: bool,
    source_type: str,
    sale_type: str,
    seen_urls: set[str],
) -> List[ScrapedOffer]:
    offers: List[ScrapedOffer] = []
    sample = text[:4096]
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    delimiter = ","
    for cand in ("\t", ";", ","):
        if first_line.count(cand) >= 2:
            delimiter = cand
            break

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        norm_row = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None}
        title = (
            norm_row.get("product_name")
            or norm_row.get("title")
            or norm_row.get("name")
            or ""
        )
        url = (
            norm_row.get("merchant_deep_link")
            or norm_row.get("aw_deep_link")
            or norm_row.get("product_url")
            or norm_row.get("link")
            or norm_row.get("url")
            or ""
        )
        if not title or not url:
            continue
        if check_is_vintage(title) or check_is_vintage(url):
            continue
        if require_motu_filter and not _has_motu_keyword(title):
            continue

        sale_p = _normalize_price_value(norm_row.get("sale_price") or norm_row.get("promo_price"))
        base_p = _normalize_price_value(
            norm_row.get("search_price")
            or norm_row.get("store_price")
            or norm_row.get("price")
        )
        price_val = sale_p if sale_p > 0 else base_p
        if price_val <= 0:
            continue

        if url in seen_urls:
            continue
        seen_urls.add(url)

        img_url = (
            norm_row.get("merchant_image_url")
            or norm_row.get("aw_image_url")
            or norm_row.get("image_link")
            or norm_row.get("image_url")
            or None
        )
        if img_url == "":
            img_url = None

        ean_raw = norm_row.get("ean") or norm_row.get("gtin") or norm_row.get("gtin13") or ""
        ean = ean_raw if re.match(r"^\d{8,14}$", ean_raw) else None

        is_avl = _parse_availability_flag(
            norm_row.get("in_stock")
            or norm_row.get("stock_status")
            or norm_row.get("availability")
        )
        curr = (norm_row.get("currency") or default_currency).upper()

        offers.append(
            ScrapedOffer(
                product_name=title,
                price=price_val,
                currency=curr,
                url=url,
                shop_name=shop_name,
                image_url=img_url,
                ean=ean,
                is_available=is_avl,
                source_type=source_type,
                sale_type=sale_type,
            )
        )
    return offers


def _parse_feed_json(
    text: str,
    shop_name: str,
    default_currency: str,
    require_motu_filter: bool,
    source_type: str,
    sale_type: str,
    seen_urls: set[str],
) -> List[ScrapedOffer]:
    data = json.loads(text)
    if isinstance(data, dict):
        items = data.get("items") or data.get("products") or data.get("offers") or data.get("data") or []
    elif isinstance(data, list):
        items = data
    else:
        return []

    offers: List[ScrapedOffer] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("product_name") or item.get("title") or item.get("name") or "").strip()
        url = str(item.get("url") or item.get("link") or item.get("product_url") or "").strip()
        if not title or not url:
            continue
        if check_is_vintage(title) or check_is_vintage(url):
            continue
        if require_motu_filter and not _has_motu_keyword(title):
            continue

        price_val = _normalize_price_value(item.get("sale_price") or item.get("price"))
        if price_val <= 0:
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)

        img_url = item.get("image_url") or item.get("image_link") or item.get("image") or None
        if isinstance(img_url, dict):
            img_url = img_url.get("url") or img_url.get("imageUrl")
        if not img_url:
            img_url = None

        ean_raw = str(item.get("ean") or item.get("gtin") or "").strip()
        ean = ean_raw if re.match(r"^\d{8,14}$", ean_raw) else None
        is_avl = _parse_availability_flag(item.get("is_available") if "is_available" in item else item.get("availability"))

        offers.append(
            ScrapedOffer(
                product_name=title,
                price=price_val,
                currency=str(item.get("currency") or default_currency).upper(),
                url=url,
                shop_name=shop_name,
                image_url=img_url,
                ean=ean,
                is_available=is_avl,
                source_type=source_type,
                sale_type=sale_type,
            )
        )
    return offers


async def fetch_product_feed_offers(
    feed_url: str,
    shop_name: str,
    currency: str = "EUR",
    auth_header: Optional[str] = None,
    require_motu_filter: bool = True,
    source_type: str = "Retail",
    sale_type: str = "Retail",
    log_callback: Optional[Callable[[str], None]] = None,
) -> List[ScrapedOffer]:
    """
    Descarga y parsea feeds de catálogo oficiales o de afiliación (XML/RSS/Atom, CSV/TSV, JSON),
    soportando compresión gzip (.gz / magic bytes) e items sin imagen (`image_url=None`).
    """
    if not feed_url:
        return []

    headers = {"Accept": "*/*"}
    if auth_header:
        headers["Authorization"] = auth_header

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=45.0) as client:
            resp = await client.get(feed_url, headers=headers)
            if resp.status_code != 200:
                _emit_log(
                    log_callback,
                    f"⚠️ [{shop_name}] Feed API devolvió HTTP {resp.status_code}.",
                    level="warning",
                )
                return []

            raw_bytes = resp.content
            content_enc = (resp.headers.get("content-encoding") or "").lower()
            if feed_url.lower().endswith(".gz") or "gzip" in content_enc or raw_bytes[:2] == b"\x1f\x8b":
                try:
                    raw_bytes = gzip.decompress(raw_bytes)
                except Exception:
                    pass

            text = raw_bytes.decode("utf-8-sig", errors="replace").lstrip()
            if not text:
                return []

            seen_urls: set[str] = set()
            if text.startswith("{") or text.startswith("["):
                offers = _parse_feed_json(text, shop_name, currency, require_motu_filter, source_type, sale_type, seen_urls)
            elif text.startswith("<"):
                offers = _parse_feed_xml(text, shop_name, currency, require_motu_filter, source_type, sale_type, seen_urls)
            else:
                offers = _parse_feed_csv(text, shop_name, currency, require_motu_filter, source_type, sale_type, seen_urls)

            _emit_log(log_callback, f"📦 [{shop_name}] Feed API: {len(offers)} ofertas válidas extraídas.")
            return offers
    except Exception as e:
        _emit_log(log_callback, f"⚠️ [{shop_name}] Error leyendo Feed API: {e}", level="warning")
        return []


def _extract_serper_organic_price(item: Dict[str, Any]) -> float:
    for key in ("price", "priceRange"):
        if item.get(key) is not None:
            val = _normalize_price_value(item.get(key))
            if val > 0:
                return val

    attrs = item.get("attributes")
    if isinstance(attrs, dict):
        for k, v in attrs.items():
            if any(p in str(k).lower() for p in ("precio", "price")):
                val = _normalize_price_value(v)
                if val > 0:
                    return val

    snippet = str(item.get("snippet") or "")
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)\s*(?:€|EUR|\$)", snippet, re.IGNORECASE)
    if m:
        return _normalize_price_value(m.group(1))
    return 0.0


async def _fetch_serper_shopping_and_site(
    client: httpx.AsyncClient,
    api_key: str,
    shop_name: str,
    domain_filter: str,
    merchant_aliases: List[str],
    queries: List[str],
    country: str,
    hl: str,
    source_type: str,
    sale_type: str,
    log_callback: Optional[Callable[[str], None]],
) -> List[ScrapedOffer]:
    offers: List[ScrapedOffer] = []
    seen_urls: set[str] = set()
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}

    for q in queries:
        if not q or check_is_vintage(q):
            continue
        resp = await client.post(
            "https://google.serper.dev/shopping",
            headers=headers,
            json={"q": q, "gl": country, "hl": hl, "num": 40},
            timeout=25.0,
        )
        if resp.status_code != 200:
            _emit_log(log_callback, f"⚠️ [{shop_name}] Serper Shopping HTTP {resp.status_code}.", level="warning")
            continue

        for item in resp.json().get("shopping") or []:
            title = str(item.get("title") or "").strip()
            link = str(item.get("link") or "").strip()
            source = str(item.get("source") or "").strip()
            if not title or not link:
                continue
            if not _matches_merchant(source, link, domain_filter, merchant_aliases):
                continue
            if check_is_vintage(title) or check_is_vintage(link):
                continue
            if not _has_motu_keyword(title):
                continue

            price_val = _normalize_price_value(item.get("price"))
            if price_val <= 0:
                continue
            if link in seen_urls:
                continue
            seen_urls.add(link)

            img_url = item.get("imageUrl") or None
            offers.append(
                ScrapedOffer(
                    product_name=title,
                    price=price_val,
                    currency="EUR",
                    url=link,
                    shop_name=shop_name,
                    image_url=img_url,
                    source_type=source_type,
                    sale_type=sale_type,
                )
            )

    if not offers and domain_filter:
        for q in queries:
            if not q or check_is_vintage(q):
                continue
            resp = await client.post(
                "https://google.serper.dev/search",
                headers=headers,
                json={"q": f"site:{domain_filter} {q}", "gl": country, "hl": hl, "num": 20},
                timeout=25.0,
            )
            if resp.status_code != 200:
                continue
            for item in resp.json().get("organic") or []:
                title = str(item.get("title") or "").strip()
                link = str(item.get("link") or "").strip()
                if not title or not link:
                    continue
                if not _matches_merchant(None, link, domain_filter, merchant_aliases):
                    continue
                if check_is_vintage(title) or check_is_vintage(link):
                    continue
                if not _has_motu_keyword(title):
                    continue
                price_val = _extract_serper_organic_price(item)
                if price_val <= 0:
                    continue
                if link in seen_urls:
                    continue
                seen_urls.add(link)

                img_url = item.get("imageUrl") or item.get("thumbnailUrl") or None
                offers.append(
                    ScrapedOffer(
                        product_name=title,
                        price=price_val,
                        currency="EUR",
                        url=link,
                        shop_name=shop_name,
                        image_url=img_url,
                        source_type=source_type,
                        sale_type=sale_type,
                    )
                )

    if offers:
        _emit_log(log_callback, f"🔍 [{shop_name}] Serper API: {len(offers)} ofertas encontradas.")
    return offers


async def _fetch_serpapi_shopping(
    client: httpx.AsyncClient,
    api_key: str,
    shop_name: str,
    domain_filter: str,
    merchant_aliases: List[str],
    queries: List[str],
    country: str,
    hl: str,
    source_type: str,
    sale_type: str,
    log_callback: Optional[Callable[[str], None]],
) -> List[ScrapedOffer]:
    offers: List[ScrapedOffer] = []
    seen_urls: set[str] = set()
    g_domain = f"google.{country}" if country else "google.es"

    for q in queries:
        if not q or check_is_vintage(q):
            continue
        resp = await client.get(
            "https://serpapi.com/search.json",
            params={
                "engine": "google_shopping",
                "q": q,
                "gl": country,
                "hl": hl,
                "google_domain": g_domain,
                "api_key": api_key,
            },
            timeout=30.0,
        )
        if resp.status_code != 200:
            _emit_log(log_callback, f"⚠️ [{shop_name}] SerpApi HTTP {resp.status_code}.", level="warning")
            continue

        for item in resp.json().get("shopping_results") or []:
            title = str(item.get("title") or "").strip()
            link = str(item.get("link") or item.get("product_link") or "").strip()
            source = str(item.get("source") or "").strip()
            if not title or not link:
                continue
            if not _matches_merchant(source, link, domain_filter, merchant_aliases):
                continue
            if check_is_vintage(title) or check_is_vintage(link):
                continue
            if not _has_motu_keyword(title):
                continue

            price_val = _normalize_price_value(item.get("extracted_price") or item.get("price"))
            if price_val <= 0:
                continue
            if link in seen_urls:
                continue
            seen_urls.add(link)

            img_url = item.get("thumbnail") or None
            offers.append(
                ScrapedOffer(
                    product_name=title,
                    price=price_val,
                    currency="EUR",
                    url=link,
                    shop_name=shop_name,
                    image_url=img_url,
                    source_type=source_type,
                    sale_type=sale_type,
                )
            )

    if offers:
        _emit_log(log_callback, f"🔍 [{shop_name}] SerpApi Google Shopping: {len(offers)} ofertas encontradas.")
    return offers


async def _fetch_scraperapi_google_shopping(
    client: httpx.AsyncClient,
    api_key: str,
    shop_name: str,
    domain_filter: str,
    merchant_aliases: List[str],
    queries: List[str],
    country: str,
    source_type: str,
    sale_type: str,
    log_callback: Optional[Callable[[str], None]],
) -> List[ScrapedOffer]:
    offers: List[ScrapedOffer] = []
    seen_urls: set[str] = set()

    for q in queries:
        if not q or check_is_vintage(q):
            continue
        resp = await client.get(
            "https://api.scraperapi.com/structured/google/shopping",
            params={
                "api_key": api_key,
                "query": q,
                "country_code": country,
                "tld": country,
            },
            timeout=70.0,
        )
        if resp.status_code != 200:
            _emit_log(
                log_callback,
                f"⚠️ [{shop_name}] ScraperAPI Structured Shopping HTTP {resp.status_code}.",
                level="warning",
            )
            continue

        payload = resp.json()
        raw_items = payload.get("shopping_results") if isinstance(payload, dict) else payload
        if not isinstance(raw_items, list):
            continue

        for item in raw_items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or item.get("product_title") or "").strip()
            link = str(item.get("link") or item.get("product_link") or item.get("url") or "").strip()
            source = str(item.get("seller") or item.get("source") or item.get("merchant") or "").strip()
            if not title or not link:
                continue
            if not _matches_merchant(source, link, domain_filter, merchant_aliases):
                continue
            if check_is_vintage(title) or check_is_vintage(link):
                continue
            if not _has_motu_keyword(title):
                continue

            price_val = _normalize_price_value(item.get("extracted_price") or item.get("price"))
            if price_val <= 0:
                continue
            if link in seen_urls:
                continue
            seen_urls.add(link)

            img_url = item.get("thumbnail") or item.get("image") or None
            offers.append(
                ScrapedOffer(
                    product_name=title,
                    price=price_val,
                    currency="EUR",
                    url=link,
                    shop_name=shop_name,
                    image_url=img_url,
                    source_type=source_type,
                    sale_type=sale_type,
                )
            )

    if offers:
        _emit_log(log_callback, f"🔍 [{shop_name}] ScraperAPI Shopping: {len(offers)} ofertas encontradas.")
    return offers


async def fetch_google_shopping_api_offers(
    shop_name: str,
    domain_filter: str,
    merchant_aliases: List[str],
    queries: List[str],
    country: str = "es",
    hl: str = "es",
    source_type: str = "Retail",
    sale_type: str = "Retail",
    log_callback: Optional[Callable[[str], None]] = None,
) -> List[ScrapedOffer]:
    """
    Consulta APIs estructuradas de índice/Google Shopping (Serper.dev -> SerpApi ->
    ScraperAPI Google Shopping opt-in) cuando los endpoints directos de tienda bloquean IP.
    Soporta ofertas sin `image_url`.
    """
    serper_key = os.environ.get("SERPER_API_KEY")
    serpapi_key = os.environ.get("SERPAPI_KEY")
    sa_shopping_enabled = os.environ.get("SCRAPERAPI_GOOGLE_SHOPPING", "").strip().lower() == "true"
    sa_key = os.environ.get("SCRAPERAPI_KEY")

    if not any([serper_key, serpapi_key, sa_shopping_enabled and sa_key]):
        return []

    try:
        async with httpx.AsyncClient() as client:
            if serper_key:
                res = await _fetch_serper_shopping_and_site(
                    client,
                    serper_key,
                    shop_name,
                    domain_filter,
                    merchant_aliases,
                    queries,
                    country,
                    hl,
                    source_type,
                    sale_type,
                    log_callback,
                )
                if res:
                    return res

            if serpapi_key:
                res = await _fetch_serpapi_shopping(
                    client,
                    serpapi_key,
                    shop_name,
                    domain_filter,
                    merchant_aliases,
                    queries,
                    country,
                    hl,
                    source_type,
                    sale_type,
                    log_callback,
                )
                if res:
                    return res

            if sa_shopping_enabled and sa_key:
                res = await _fetch_scraperapi_google_shopping(
                    client,
                    sa_key,
                    shop_name,
                    domain_filter,
                    merchant_aliases,
                    queries,
                    country,
                    source_type,
                    sale_type,
                    log_callback,
                )
                if res:
                    return res
    except Exception as e:
        _emit_log(log_callback, f"⚠️ [{shop_name}] Error consultando Google Shopping API: {e}", level="warning")

    return []
