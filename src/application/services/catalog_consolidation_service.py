"""
Canonical Identity, Atomic Product/Offer/History Consolidation, and Discrepancy Auditor.

Enforces the architectural invariants for `ActionFigure411 -> Supabase -> Excel <-> Fortaleza`:
1. Triple Canonical AF411 ID extraction (checkbox `figureid` + AF411 image filename ID + detail URL ID),
   immune to missing, delayed, or swapped UPC/ASIN codes on ActionFigure411.
2. Sub-line uniqueness `(is_vintage, sub_category, lower(name))` while allowing identical character
   names across distinct sub-lines (e.g. `He-Man` in Origins vs Thundercats Crossover).
3. Zero-loss atomic merging of duplicate products, active/inactive `offers` (deduplicated by normalized
   URL), `price_history`, `product_monthly_stats` (preventing `ON DELETE CASCADE` destruction),
   `product_aliases`, and 100% preservation of user-entered `collection_items` fields
   (`acquired`, `purchase_price`, `condition`, `grading`, `notes`, `acquired_at`).
"""
from __future__ import annotations

import difflib
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from loguru import logger
from sqlalchemy.orm import Session

from src.core.url_utils import normalize_url
from src.domain.models import (
    CollectionItemModel,
    KaizenInsightModel,
    OfferHistoryModel,
    OfferModel,
    PriceAlertModel,
    PriceHistoryModel,
    ProductAliasModel,
    ProductLoreModel,
    ProductModel,
    ProductMonthlyStatsModel,
    SystemConfigModel,
    VintageProductModel,
)


_AF411_ASSET_ID_RE = re.compile(
    r"-(\d{3,6})\.(?:php|jpg|jpeg|png|webp)(?:$|[?#])", re.IGNORECASE
)
_PURE_NUMERIC_ASSET_RE = re.compile(
    r"(?:^|[\\/])(\d{3,6})\.(?:php|jpg|jpeg|png|webp)(?:$|[?#])", re.IGNORECASE
)

# Canonical Modern sub_category mapping (Sheet name / raw string -> DB canonical sub_category)
_MODERN_SUBCATEGORY_CANONICAL: Dict[str, str] = {
    "origins": "Origins",
    "origins action figures": "Origins",
    "origins action figures checklis": "Origins",
    "origins action figures checklist": "Origins",
    "origins checklist": "Origins",
    "origins deluxe": "Origins Deluxe",
    "origins deluxe checklist": "Origins Deluxe",
    "origins exclusives": "Origins Exclusives",
    "origins exclusives checklist": "Origins Exclusives",
    "beasts, vehicles and playsets": "Beasts, Vehicles and Playsets",
    "beasts vehicles and playsets": "Beasts, Vehicles and Playsets",
    "origins beasts vehicles and pla": "Beasts, Vehicles and Playsets",
    "origins beasts vehicles and playsets": "Beasts, Vehicles and Playsets",
    "origins beasts, vehicles and playsets": "Beasts, Vehicles and Playsets",
    "origins beasts, vehicles and playsets checklist": "Beasts, Vehicles and Playsets",
    "stranger things crossover": "Stranger Things Crossover",
    "stranger things crossover check": "Stranger Things Crossover",
    "stranger things crossover checklist": "Stranger Things Crossover",
    "turtles of grayskull": "Turtles of Grayskull",
    "turtles of grayskull checklist": "Turtles of Grayskull",
    "thundercats crossover": "Thundercats Crossover",
    "thundercats crossover checklist": "Thundercats Crossover",
    "transformers collaboration": "Transformers Collaboration",
    "transformers collaboration chec": "Transformers Collaboration",
    "transformers collaboration checklist": "Transformers Collaboration",
    "masters of the wwe universe action figures": "Masters of the WWE Universe Action Figures",
    "masters of the wwe universe act": "Masters of the WWE Universe Action Figures",
    "masters of the wwe universe action figures checklist": "Masters of the WWE Universe Action Figures",
    "masters of the wwe universe ring": "Masters of the WWE Universe Ring",
    "masters of the wwe universe rin": "Masters of the WWE Universe Ring",
    "masters of the wwe universe rings": "Masters of the WWE Universe Ring",
    "masters of the wwe universe rings and playsets checklist": "Masters of the WWE Universe Ring",
}


def clean_figure_id_str(raw_val: Any) -> Optional[str]:
    """Normalizes a Figure ID cell/value (`12345.0` -> `'12345'`, `'nan'` -> `None`)."""
    if raw_val is None:
        return None
    if isinstance(raw_val, float):
        if math.isnan(raw_val):
            return None
        if raw_val.is_integer():
            return str(int(raw_val))
    s = str(raw_val).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return None
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s or None


def clean_barcode_string(raw_val: Any) -> Optional[str]:
    """
    Cleans UPC / EAN / ASIN values coming from pandas/Excel or scrapers.
    Strips floating-point `.0` suffixes (`'887961875355.0'` -> `'887961875355'`)
    and restores 11-digit numeric UPC-A codes whose leading zero was stripped by Excel.
    """
    if raw_val is None:
        return None
    if isinstance(raw_val, float):
        if math.isnan(raw_val):
            return None
        if raw_val.is_integer():
            s = str(int(raw_val))
        else:
            s = str(raw_val).strip()
    else:
        s = str(raw_val).strip()

    if not s or s.lower() in ("nan", "none", "null", "0", "0.0"):
        return None

    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]

    # Scientific notation rescue if Excel exported float string like 8.87962E+11
    if re.fullmatch(r"\d+(?:\.\d+)?[eE]\+\d+", s):
        try:
            as_int = int(round(float(s)))
            s = str(as_int)
        except Exception:
            pass

    # Restore stripped leading 0 on 11-digit numeric UPC-A codes
    if s.isdigit() and len(s) == 11:
        s = s.zfill(12)

    return s or None


def extract_af411_id_from_text(text_val: Any) -> Optional[str]:
    """
    Extracts the immutable numeric ActionFigure411 primary ID embedded in image filenames
    (e.g. `panthor-version-2-13005.jpg`, `man-at-arms-movie-13977.webp`) or detail URLs
    (e.g. `.../samurai-he-man-200x-cartoon-collection-12143.php`).
    """
    if text_val is None:
        return None
    s = str(text_val).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return None
    m = _AF411_ASSET_ID_RE.search(s)
    if m:
        return m.group(1)
    # Avoid treating local cache paths like `image_cache/906.webp` (which use internal DB product.id)
    # as AF411 IDs unless the URL/path comes from AF411 or MOTU catalog images.
    lower_s = s.lower()
    if "actionfigure411.com" in lower_s or "data/motu/" in lower_s.replace("\\", "/"):
        m2 = _PURE_NUMERIC_ASSET_RE.search(s)
        if m2:
            return m2.group(1)
    return None


def resolve_canonical_af411_id(
    *,
    figure_id: Any = None,
    image_url: Any = None,
    image_path: Any = None,
    detail_link: Any = None,
) -> Tuple[Optional[str], bool]:
    """
    Triple Canonical ID resolution:
      1. AF411 Image filename ID (`Image URL` / `Image Path`)
      2. AF411 Detail URL ID (`Detail Link`)
      3. Checkbox `Figure ID`

    Returns `(canonical_id, had_discrepancy)`.
    If `figure_id` is missing or provisional (`ORIG-*`/`VINT-*`), rescues the official ID from
    the AF411 image or detail URL. If `figure_id` conflicts with the verified AF411 image/detail ID,
    prioritizes the AF411 image/detail ID and flags `had_discrepancy = True`.
    """
    clean_fid = clean_figure_id_str(figure_id)
    img_url_id = extract_af411_id_from_text(image_url)
    img_path_id = extract_af411_id_from_text(image_path)
    detail_id = extract_af411_id_from_text(detail_link)

    asset_id = img_url_id or detail_id or img_path_id
    had_discrepancy = False

    if asset_id:
        if not clean_fid or clean_fid.upper().startswith(("ORIG-", "VINT-")):
            return asset_id, False
        if clean_fid != asset_id:
            had_discrepancy = True
            return asset_id, True
        return clean_fid, False

    return clean_fid, had_discrepancy


def normalize_sub_category(raw_sub: Optional[str], *, is_vintage: bool = False) -> str:
    """Standardizes sub-category / sheet title names into canonical `ProductModel.sub_category`."""
    s = (raw_sub or "").strip()
    if not s:
        return "Masters of the Universe Vintage" if is_vintage else "Origins"

    cleaned = (
        s.replace("_Checklist", "")
        .replace("_Checklis", "")
        .replace(" Checklist", "")
        .replace("_", " ")
        .strip()
    )
    cleaned_key = re.sub(r"\s+", " ", cleaned.lower()).strip()

    if is_vintage:
        if cleaned_key in ("vintage", "masters of the universe vintage", "original", "vintage original"):
            return "Masters of the Universe Vintage"
        if "vehicles" in cleaned_key and "playsets" in cleaned_key:
            return "Vintage Original Vehicles and Playsets"
        if "princess of power" in cleaned_key:
            return "Princess Of Power"
        if not cleaned.lower().startswith("vintage") and cleaned_key.isdigit():
            return f"Vintage {cleaned}"
        return cleaned

    if cleaned_key in _MODERN_SUBCATEGORY_CANONICAL:
        return _MODERN_SUBCATEGORY_CANONICAL[cleaned_key]
    if "beasts" in cleaned_key and "vehicles" in cleaned_key:
        return "Beasts, Vehicles and Playsets"
    if "wwe" in cleaned_key and ("ring" in cleaned_key or cleaned_key.endswith("rin")):
        return "Masters of the WWE Universe Ring"
    if "wwe" in cleaned_key:
        return "Masters of the WWE Universe Action Figures"
    if "origins" in cleaned_key and "deluxe" in cleaned_key:
        return "Origins Deluxe"
    if "origins" in cleaned_key and "exclusive" in cleaned_key:
        return "Origins Exclusives"
    if "origins action" in cleaned_key:
        return "Origins"
    return cleaned


def normalize_name_key(name: Optional[str]) -> str:
    """Case- and whitespace-normalized name key for intra-subline uniqueness checks."""
    s = (name or "").strip().lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", " ", s)
    return s


def split_character_and_variant(name: Optional[str]) -> Tuple[str, str]:
    """Splits `'Panthro (Dark Steel Armor)'` into `('panthro', 'dark steel armor')`."""
    s = normalize_name_key(name)
    m = re.match(r"^([^(]+?)\s*(?:\((.+)\))?$", s)
    if not m:
        return re.sub(r"[^a-z0-9]+", " ", s).strip(), ""
    base = re.sub(r"[^a-z0-9]+", " ", m.group(1)).strip()
    var = re.sub(r"[^a-z0-9]+", " ", m.group(2) or "").strip()
    return base, var


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def consolidate_duplicate_offers_for_product(db: Session, product_id: int) -> Dict[str, int]:
    """
    Collapses duplicate `OfferModel` rows sharing the same `(product_id, normalize_url(url))`
    into a single canonical `OfferModel` while preserving 100% of distinct `PriceHistoryModel`
    points, min/max historical extremes, and earliest/latest timestamps.
    """
    offers: List[OfferModel] = (
        db.query(OfferModel)
        .filter(OfferModel.product_id == product_id)
        .order_by(OfferModel.id.asc())
        .all()
    )
    if not offers:
        return {"urls_consolidated": 0, "offers_removed": 0, "history_reassigned": 0}

    by_norm_url: Dict[str, List[OfferModel]] = defaultdict(list)
    for off in offers:
        n_url = normalize_url(off.url or "")
        if n_url and off.url != n_url:
            off.url = n_url
        if n_url:
            by_norm_url[n_url].append(off)

    urls_consolidated = 0
    offers_removed = 0
    history_reassigned = 0

    for n_url, grp in by_norm_url.items():
        if len(grp) <= 1:
            continue

        urls_consolidated += 1
        # ScrapingPipeline updates the highest-ID / most-recently-seen row in `existing_offers = {o.url: o}`
        grp_sorted = sorted(
            grp,
            key=lambda o: (_to_naive_utc(o.last_seen) or datetime.min, o.id or 0),
        )
        keeper = grp_sorted[-1]
        duplicates = grp_sorted[:-1]
        dup_ids = [d.id for d in duplicates if d.id is not None]

        # Consolidate historical bounds & timestamps across all clones
        positive_prices = [
            float(val)
            for o in grp
            for val in (o.price, o.min_price, o.max_price)
            if val is not None and float(val) > 0
        ]
        if positive_prices:
            keeper.min_price = min(positive_prices)
            keeper.max_price = max(positive_prices)

        first_dates = [_to_naive_utc(o.first_seen_at) for o in grp if o.first_seen_at is not None]
        if first_dates:
            keeper.first_seen_at = min(first_dates)

        last_dates = [_to_naive_utc(o.last_seen) for o in grp if o.last_seen is not None]
        if last_dates:
            keeper.last_seen = max(last_dates)

        if not keeper.image_url:
            keeper.image_url = next((o.image_url for o in reversed(grp_sorted) if o.image_url), None)
        if not keeper.receipt_id:
            keeper.receipt_id = next((o.receipt_id for o in reversed(grp_sorted) if o.receipt_id), None)

        keeper.url = n_url

        # Consolidate PriceHistoryModel points without losing distinct transitions
        all_offer_ids = [keeper.id] + dup_ids
        all_history = (
            db.query(PriceHistoryModel)
            .filter(PriceHistoryModel.offer_id.in_(all_offer_ids))
            .order_by(PriceHistoryModel.recorded_at.asc(), PriceHistoryModel.id.asc())
            .all()
        )
        seen_points: Set[Tuple[Optional[str], float]] = set()
        for ph in all_history:
            rec_naive = _to_naive_utc(ph.recorded_at)
            # Deduplicate exact second + price duplicates while keeping every distinct price/timestamp point
            ts_key = rec_naive.strftime("%Y-%m-%d %H:%M:%S") if rec_naive else None
            pt_key = (ts_key, round(float(ph.price or 0.0), 2))
            if ph.offer_id == keeper.id:
                if pt_key in seen_points:
                    db.delete(ph)
                else:
                    seen_points.add(pt_key)
            else:
                if pt_key in seen_points:
                    db.delete(ph)
                else:
                    ph.offer_id = keeper.id
                    seen_points.add(pt_key)
                    history_reassigned += 1

        db.flush()

        for dup in duplicates:
            db.delete(dup)
            offers_removed += 1

        db.flush()

    return {
        "urls_consolidated": urls_consolidated,
        "offers_removed": offers_removed,
        "history_reassigned": history_reassigned,
    }


def consolidate_all_duplicate_offers(db: Session, *, commit: bool = True) -> Dict[str, int]:
    """Scans all products with duplicate normalized offer URLs and consolidates them atomically."""
    all_offers = db.query(OfferModel.product_id, OfferModel.url).filter(OfferModel.product_id.isnot(None)).all()
    counts: Dict[Tuple[int, str], int] = defaultdict(int)
    for pid, url in all_offers:
        n_url = normalize_url(url or "")
        if pid and n_url:
            counts[(pid, n_url)] += 1

    affected_pids = sorted({pid for (pid, _), cnt in counts.items() if cnt > 1})
    totals = {"products_affected": len(affected_pids), "urls_consolidated": 0, "offers_removed": 0, "history_reassigned": 0}

    for pid in affected_pids:
        res = consolidate_duplicate_offers_for_product(db, pid)
        totals["urls_consolidated"] += res["urls_consolidated"]
        totals["offers_removed"] += res["offers_removed"]
        totals["history_reassigned"] += res["history_reassigned"]

    if commit and affected_pids:
        db.commit()
        _invalidate_analytics_and_memory_caches()

    return totals


def _merge_monthly_stats(db: Session, source_id: int, target_id: int) -> int:
    """
    Transfers and consolidates `ProductMonthlyStatsModel` from `source_id` into `target_id`
    BEFORE `source` is deleted so PostgreSQL `ON DELETE CASCADE` never destroys >6M history.
    """
    source_stats = (
        db.query(ProductMonthlyStatsModel)
        .filter(ProductMonthlyStatsModel.product_id == source_id)
        .all()
    )
    if not source_stats:
        return 0

    target_stats_map: Dict[Tuple[int, int, str], ProductMonthlyStatsModel] = {
        (int(s.year), int(s.month), s.source_type or "Retail"): s
        for s in db.query(ProductMonthlyStatsModel)
        .filter(ProductMonthlyStatsModel.product_id == target_id)
        .all()
    }

    merged_count = 0
    for s_row in source_stats:
        bucket_key = (int(s_row.year), int(s_row.month), s_row.source_type or "Retail")
        t_row = target_stats_map.get(bucket_key)
        if t_row is None:
            s_row.product_id = target_id
            target_stats_map[bucket_key] = s_row
            merged_count += 1
        else:
            c1 = int(t_row.offers_count or 0)
            c2 = int(s_row.offers_count or 0)
            if c1 == 0 and c2 > 0:
                # Reemplazar foto arrastrada (0 ofertas) por la foto observada real
                t_row.avg_price = s_row.avg_price
                t_row.median_price = s_row.median_price
                t_row.p25_price = s_row.p25_price
                t_row.p75_price = s_row.p75_price
                t_row.min_price = s_row.min_price
                t_row.max_price = s_row.max_price
                t_row.std_dev_price = s_row.std_dev_price
                t_row.offers_count = c2
                t_row.updated_at = datetime.now(timezone.utc)
                db.delete(s_row)
                merged_count += 1
                continue
            elif c2 == 0 and c1 > 0:
                # Conservar foto observada real sin promediar la foto arrastrada
                db.delete(s_row)
                merged_count += 1
                continue

            eff_c1 = max(1, c1)
            eff_c2 = max(1, c2)
            tot = eff_c1 + eff_c2

            def _w_avg(v1: Optional[float], v2: Optional[float]) -> float:
                a = float(v1 or 0.0)
                b = float(v2 or 0.0)
                if a > 0 and b > 0:
                    return round((a * eff_c1 + b * eff_c2) / tot, 4)
                return a if a > 0 else b

            old_mean_t = float(t_row.avg_price or 0.0)
            old_mean_s = float(s_row.avg_price or 0.0)
            new_mean = _w_avg(old_mean_t, old_mean_s)

            # Pooled standard deviation approximation across merged monthly samples
            var1 = float(t_row.std_dev_price or 0.0) ** 2
            var2 = float(s_row.std_dev_price or 0.0) ** 2
            pooled_var = (
                eff_c1 * (var1 + (old_mean_t - new_mean) ** 2)
                + eff_c2 * (var2 + (old_mean_s - new_mean) ** 2)
            ) / max(1, tot)

            pos_mins = [float(v) for v in (t_row.min_price, s_row.min_price) if v is not None and float(v) > 0]
            t_row.avg_price = new_mean
            t_row.median_price = _w_avg(t_row.median_price, s_row.median_price)
            t_row.p25_price = _w_avg(t_row.p25_price, s_row.p25_price)
            t_row.p75_price = _w_avg(t_row.p75_price, s_row.p75_price)
            t_row.min_price = min(pos_mins) if pos_mins else 0.0
            t_row.max_price = max(float(t_row.max_price or 0.0), float(s_row.max_price or 0.0))
            t_row.std_dev_price = round(math.sqrt(max(0.0, pooled_var)), 4)
            t_row.offers_count = c1 + c2
            t_row.updated_at = datetime.now(timezone.utc)

            db.delete(s_row)
            merged_count += 1

    db.flush()
    return merged_count


def _merge_collection_items_preserving_user_data(db: Session, source_id: int, target_id: int) -> int:
    """
    Transfers `CollectionItemModel` records from `source_id` to `target_id` while strictly
    preserving every user's `acquired`, `purchase_price`, `condition`, `grading`, `notes`,
    and `acquired_at` data.
    """
    source_items = (
        db.query(CollectionItemModel)
        .filter(CollectionItemModel.product_id == source_id)
        .all()
    )
    moved_or_merged = 0

    for item in source_items:
        target_item = (
            db.query(CollectionItemModel)
            .filter(
                CollectionItemModel.product_id == target_id,
                CollectionItemModel.owner_id == item.owner_id,
            )
            .first()
        )
        if target_item is None:
            item.product_id = target_id
            moved_or_merged += 1
        else:
            # Never lose owned status (`acquired=True` wins over wish `acquired=False`)
            if item.acquired and not target_item.acquired:
                target_item.acquired = True

            # Preserve manual purchase_price entered by the user
            t_price = float(target_item.purchase_price or 0.0)
            s_price = float(item.purchase_price or 0.0)
            if t_price <= 0 and s_price > 0:
                target_item.purchase_price = item.purchase_price

            # Preserve non-default condition and grading
            if (not target_item.condition or target_item.condition in ("MOC", "New")) and item.condition and item.condition not in ("MOC", "New"):
                target_item.condition = item.condition
            if (target_item.grading is None or target_item.grading == 10.0) and item.grading is not None and item.grading != 10.0:
                target_item.grading = item.grading

            # Preserve custom user notes
            s_notes = (item.notes or "").strip()
            t_notes = (target_item.notes or "").strip()
            is_auto_note = s_notes.startswith(("Imported from Phase 0 Excel", "Imported from Vintage Checklist"))
            if s_notes and not is_auto_note:
                if not t_notes or t_notes.startswith(("Imported from Phase 0 Excel", "Imported from Vintage Checklist")):
                    target_item.notes = s_notes
                elif s_notes not in t_notes:
                    target_item.notes = f"{t_notes} | {s_notes}"

            # Keep earliest acquisition timestamp
            t_acq = _to_naive_utc(target_item.acquired_at)
            s_acq = _to_naive_utc(item.acquired_at)
            if s_acq and (not t_acq or s_acq < t_acq):
                target_item.acquired_at = item.acquired_at

            db.delete(item)
            moved_or_merged += 1

    db.flush()
    return moved_or_merged


def _invalidate_analytics_and_memory_caches() -> None:
    try:
        from src.application.services.market_analytics_service import MarketAnalyticsService
        MarketAnalyticsService.invalidate_market_index_cache()
    except Exception:
        pass
    try:
        from src.core.link_memory import link_memory
        link_memory.invalidate()
    except Exception:
        pass
    try:
        from src.interfaces.api.routers.products import clear_purgatory_counts_cache
        clear_purgatory_counts_cache()
    except Exception:
        pass


def merge_products_atomic(
    db: Session,
    source_id: int,
    target_id: int,
    *,
    commit: bool = True,
) -> Dict[str, Any]:
    """
    Atomically absorbs `source_id` into `target_id`:
    - Reassigns & URL-deduplicates all `OfferModel` + `PriceHistoryModel` rows.
    - Consolidates `ProductMonthlyStatsModel` BEFORE deleting `source` (preventing CASCADE data loss).
    - Preserves 100% of user `CollectionItemModel` items, manual purchase prices, grading, condition & notes.
    - Deduplicates `ProductAliasModel`, `PriceAlertModel`, `VintageProductModel`, and `ProductLoreModel`
      (preserving `is_customized=True` lore).
    - Backfills missing `upc`, `asin`, `ean`, `image_url`, and `avg_p2p_price_us` onto `target`.
    - Recomputes `MarketIntelligenceService.sync_product_statistics(target.id)` and invalidates EMI caches.
    """
    if source_id == target_id:
        raise ValueError("No se puede fusionar un producto consigo mismo.")

    source = db.query(ProductModel).filter(ProductModel.id == source_id).first()
    target = db.query(ProductModel).filter(ProductModel.id == target_id).first()
    if not source or not target:
        raise LookupError("Producto(s) no encontrado")

    source_name = source.name
    source_fid = source.figure_id

    # 0. Coalesce missing identifiers & US benchmarks onto target
    src_upc = clean_barcode_string(source.upc)
    tgt_upc = clean_barcode_string(target.upc)
    if tgt_upc != target.upc and tgt_upc:
        target.upc = tgt_upc
    elif not tgt_upc and src_upc:
        target.upc = src_upc

    src_asin = clean_barcode_string(source.asin)
    tgt_asin = clean_barcode_string(target.asin)
    if not tgt_asin and src_asin:
        target.asin = src_asin

    src_ean = clean_barcode_string(source.ean)
    tgt_ean = clean_barcode_string(target.ean)
    if not tgt_ean and src_ean:
        target.ean = src_ean

    if not target.image_url and source.image_url:
        target.image_url = source.image_url
    if not target.image_hash and source.image_hash:
        target.image_hash = source.image_hash
    if not target.master_image_hash and source.master_image_hash:
        target.master_image_hash = source.master_image_hash
    if not target.release_year and source.release_year:
        target.release_year = source.release_year
    if (not target.retail_price or target.retail_price <= 0) and (source.retail_price and source.retail_price > 0):
        target.retail_price = source.retail_price
    if (not target.avg_p2p_price_us or target.avg_p2p_price_us <= 0) and (
        source.avg_p2p_price_us and source.avg_p2p_price_us > 0
    ):
        target.avg_p2p_price_us = source.avg_p2p_price_us
    if (not target.popularity_score or target.popularity_score <= 0) and (
        source.popularity_score and source.popularity_score > 0
    ):
        target.popularity_score = source.popularity_score

    # 1. Reassign offers & deduplicate overlapping normalized URLs + PriceHistoryModel
    source_offers = db.query(OfferModel).filter(OfferModel.product_id == source.id).all()
    moved_offers_count = len(source_offers)
    for off in source_offers:
        off.product_id = target.id
        off.is_vintage = target.is_vintage
        if off.url:
            off.url = normalize_url(off.url)
    db.flush()

    offer_dedup_stats = consolidate_duplicate_offers_for_product(db, target.id)

    # 2. Consolidate ProductMonthlyStatsModel BEFORE deleting source (prevents ON DELETE CASCADE loss!)
    monthly_merged = _merge_monthly_stats(db, source.id, target.id)

    # 3. Transfer CollectionItemModel preserving 100% of user prices, grading, condition, notes & dates
    collections_merged = _merge_collection_items_preserving_user_data(db, source.id, target.id)

    # 4. Transfer/deduplicate ProductAliasModel
    source_aliases = db.query(ProductAliasModel).filter(ProductAliasModel.product_id == source.id).all()
    existing_target_urls = {
        a.source_url
        for a in db.query(ProductAliasModel).filter(ProductAliasModel.product_id == target.id).all()
    }
    for alias in source_aliases:
        if alias.source_url not in existing_target_urls:
            alias.product_id = target.id
            existing_target_urls.add(alias.source_url)
        else:
            db.delete(alias)

    # 5. Transfer/deduplicate PriceAlertModel (preserving active state and best target_price)
    source_alerts = db.query(PriceAlertModel).filter(PriceAlertModel.product_id == source.id).all()
    for alert in source_alerts:
        exists = (
            db.query(PriceAlertModel)
            .filter(
                PriceAlertModel.product_id == target.id,
                PriceAlertModel.user_id == alert.user_id,
            )
            .first()
        )
        if not exists:
            alert.product_id = target.id
        else:
            if alert.is_active and not exists.is_active:
                exists.is_active = True
            if alert.target_price and (not exists.target_price or alert.target_price > exists.target_price):
                exists.target_price = alert.target_price
            db.delete(alert)

    # 6. Transfer/deduplicate VintageProductModel
    source_vintage = db.query(VintageProductModel).filter(VintageProductModel.product_id == source.id).first()
    if source_vintage:
        exists_v = db.query(VintageProductModel).filter(VintageProductModel.product_id == target.id).first()
        if not exists_v and target.is_vintage:
            source_vintage.product_id = target.id
        else:
            db.delete(source_vintage)

    # 7. Transfer/deduplicate ProductLoreModel (preserving customized lore!)
    source_lore = db.query(ProductLoreModel).filter(ProductLoreModel.product_id == source.id).first()
    target_lore = db.query(ProductLoreModel).filter(ProductLoreModel.product_id == target.id).first()
    if source_lore:
        if target.is_vintage:
            db.delete(source_lore)
        elif target_lore is None:
            source_lore.product_id = target.id
        else:
            if source_lore.is_customized and not target_lore.is_customized:
                for field in (
                    "canonical_name", "subtitle", "faction", "theme_key", "type_line",
                    "special_move", "quote", "flavor_quote_author", "lore", "source_url",
                    "text_color", "card_version", "mana_cost", "fuerza", "magia", "defensa", "agilidad",
                ):
                    setattr(target_lore, field, getattr(source_lore, field))
                target_lore.is_customized = True
            db.delete(source_lore)
    if target.is_vintage and target_lore is not None:
        db.delete(target_lore)

    # Record audit trail if offers were involved
    if moved_offers_count > 0:
        db.add(
            OfferHistoryModel(
                offer_url=f"product-merge://{source_id}->{target_id}",
                product_name=target.name,
                shop_name="OracleConsolidator",
                price=float(target.avg_market_price or 0.0),
                action_type="PRODUCT_MERGED",
                details=json.dumps({
                    "source_id": source_id,
                    "source_figure_id": source_fid,
                    "source_name": source_name,
                    "target_id": target_id,
                    "target_figure_id": target.figure_id,
                    "moved_offers": moved_offers_count,
                    "monthly_stats_merged": monthly_merged,
                }),
            )
        )

    db.flush()
    db.expire(source)
    source_obj = db.query(ProductModel).filter(ProductModel.id == source_id).first()
    if source_obj is not None:
        db.delete(source_obj)
    db.flush()

    # 8. Recompute Master Nexus market statistics (80% EU / 20% US) without committing prematurely
    from src.application.services.market_intelligence import MarketIntelligenceService
    sync_product_market_stats_in_session(db, target)

    if commit:
        db.commit()
        try:
            from src.application.services.lore_dual_sync import LoreDualSync
            LoreDualSync.delete_product_lore(db, source_id)
            if target.is_vintage:
                LoreDualSync.delete_product_lore(db, target_id)
            else:
                LoreDualSync.replicate_product_lore(db, [target_id])
        except Exception as e_lore:
            logger.debug(f"LoreDualSync warning after merge {source_id}->{target_id}: {e_lore}")
        _invalidate_analytics_and_memory_caches()

    return {
        "source_id": source_id,
        "source_name": source_name,
        "target_id": target_id,
        "target_name": target.name,
        "moved_offers": moved_offers_count,
        "offer_dedup": offer_dedup_stats,
        "monthly_stats_merged": monthly_merged,
        "collections_merged": collections_merged,
    }


def _apply_market_stats_from_offers(
    product: ProductModel,
    product_offers: List[OfferModel],
    existing_stats: Optional[List[ProductMonthlyStatsModel]] = None,
) -> None:
    from src.application.services.historical_valuation_service import (
        apply_computed_metrics_to_product,
        compute_product_historical_metrics,
    )

    metrics = compute_product_historical_metrics(
        product,
        product_offers,
        existing_stats or [],
    )
    apply_computed_metrics_to_product(product, metrics)


def sync_product_market_stats_in_session(db: Session, product: ProductModel) -> None:
    """
    Computes Master Nexus segregated market metrics (Retail EU, P2P EU, P25, 80/20 EU/US
    weighted `avg_market_price`, historical quarterly continuity, and `market_gap`)
    for a single product in the active session.
    """
    active_or_sold_offers = (
        db.query(OfferModel)
        .filter(OfferModel.product_id == product.id, OfferModel.price > 0)
        .all()
    )
    existing_stats = (
        db.query(ProductMonthlyStatsModel)
        .filter(ProductMonthlyStatsModel.product_id == product.id)
        .all()
    )
    _apply_market_stats_from_offers(product, active_or_sold_offers, existing_stats)


def sync_products_market_stats_bulk(db: Session, products: Iterable[ProductModel]) -> int:
    """
    O(1)-query bulk computation of Master Nexus segregated market metrics and historical
    quarterly valuation continuity across many products.
    """
    prod_list = [p for p in products if p is not None and p.id is not None]
    if not prod_list:
        return 0

    pids = [p.id for p in prod_list]
    offers_by_pid: Dict[int, List[OfferModel]] = defaultdict(list)
    stats_by_pid: Dict[int, List[ProductMonthlyStatsModel]] = defaultdict(list)

    chunk_size = 500
    for idx in range(0, len(pids), chunk_size):
        chunk = pids[idx : idx + chunk_size]
        for off in (
            db.query(OfferModel)
            .filter(OfferModel.product_id.in_(chunk), OfferModel.price > 0)
            .all()
        ):
            offers_by_pid[off.product_id].append(off)
        for st in (
            db.query(ProductMonthlyStatsModel)
            .filter(ProductMonthlyStatsModel.product_id.in_(chunk))
            .all()
        ):
            stats_by_pid[st.product_id].append(st)

    for p in prod_list:
        _apply_market_stats_from_offers(p, offers_by_pid.get(p.id, []), stats_by_pid.get(p.id, []))

    return len(prod_list)


class CatalogDiscrepancyAuditor:
    """
    Post-ingestion auditor for ActionFigure411 -> Supabase syncs:
    1. Automatically merges provisional (`ORIG-*`, `VINT-*`, `figure_id IS NULL`) or retired AF411
       records into their official AF411 counterpart within the same sub-line when matched by
       exact name, perceptual/MD5 `master_image_hash`, or same base character + high variant
       similarity without contradicting UPC/ASIN.
    2. Emits idempotent `KaizenInsightModel(target_type='catalog_duplicate')` alerts whenever two
       active official products in the same sub-line share an identical `Name` or ambiguous
       near-identical variant name with missing/inconsistent UPC/ASIN.
    """

    @staticmethod
    def _is_provisional_fid(fid: Optional[str]) -> bool:
        if not fid:
            return True
        return fid.strip().upper().startswith(("ORIG-", "VINT-"))

    @classmethod
    def audit_and_reconcile(
        cls,
        db: Session,
        *,
        is_vintage: Optional[bool] = None,
        active_af411_ids: Optional[Set[str]] = None,
        commit: bool = True,
    ) -> Dict[str, Any]:
        query = db.query(ProductModel)
        if is_vintage is True:
            query = query.filter(ProductModel.is_vintage == True)
        elif is_vintage is False:
            query = query.filter(ProductModel.is_vintage.is_not(True))

        products = query.order_by(ProductModel.id.asc()).all()
        by_subline: Dict[Tuple[bool, str], List[ProductModel]] = defaultdict(list)

        for p in products:
            era = bool(p.is_vintage)
            canon_sub = normalize_sub_category(p.sub_category, is_vintage=era)
            if p.sub_category != canon_sub:
                p.sub_category = canon_sub
            by_subline[(era, canon_sub)].append(p)

        auto_merged: List[Dict[str, Any]] = []
        discrepancies_flagged: List[str] = []

        # Detect whether physical `kaizen_insights` table supports `(target_type, description)`
        # (Live Supabase legacy schema has `spider_name` instead of `description`; use SAVEPOINT/inspector safely)
        supports_kaizen_desc = False
        existing_insights: Set[str] = set()
        try:
            from sqlalchemy import inspect as sa_inspect
            insp = sa_inspect(db.get_bind())
            if insp.has_table("kaizen_insights"):
                col_names = {c["name"] for c in insp.get_columns("kaizen_insights")}
                if {"target_type", "description"}.issubset(col_names) and "spider_name" not in col_names:
                    supports_kaizen_desc = True
                    existing_insights = {
                        r[0]
                        for r in db.query(KaizenInsightModel.description)
                        .filter(KaizenInsightModel.target_type == "catalog_duplicate")
                        .all()
                    }
        except Exception as insp_err:
            logger.debug(f"KaizenInsight schema check fallback to system_config: {insp_err}")
            supports_kaizen_desc = False

        for (era, sub_cat), items in by_subline.items():
            if len(items) < 2:
                continue

            absorbed_ids: Set[int] = set()
            for i in range(len(items)):
                p1 = items[i]
                if p1.id in absorbed_ids:
                    continue
                for j in range(i + 1, len(items)):
                    p2 = items[j]
                    if p2.id in absorbed_ids:
                        continue

                    n1, n2 = normalize_name_key(p1.name), normalize_name_key(p2.name)
                    b1, v1 = split_character_and_variant(p1.name)
                    b2, v2 = split_character_and_variant(p2.name)

                    same_exact_name = (n1 == n2) and bool(n1)
                    same_image_hash = bool(
                        (p1.master_image_hash and p1.master_image_hash == p2.master_image_hash)
                        or (p1.image_hash and p1.image_hash == p2.image_hash)
                    )
                    var_sim = difflib.SequenceMatcher(None, v1, v2).ratio() if (v1 or v2) else 1.0
                    near_same_name = bool(b1 and b1 == b2 and var_sim >= 0.85)

                    if not (same_exact_name or same_image_hash or near_same_name):
                        continue

                    p1_prov = cls._is_provisional_fid(p1.figure_id)
                    p2_prov = cls._is_provisional_fid(p2.figure_id)
                    p1_retired = bool(
                        active_af411_ids
                        and not p1_prov
                        and str(p1.figure_id).strip() not in active_af411_ids
                    )
                    p2_retired = bool(
                        active_af411_ids
                        and not p2_prov
                        and str(p2.figure_id).strip() not in active_af411_ids
                    )

                    # Check whether UPC/ASIN explicitly contradict on two active items
                    u1, u2 = clean_barcode_string(p1.upc), clean_barcode_string(p2.upc)
                    a1, a2 = clean_barcode_string(p1.asin), clean_barcode_string(p2.asin)
                    codes_contradict = bool((u1 and u2 and u1 != u2) or (a1 and a2 and a1 != a2))

                    source_prod: Optional[ProductModel] = None
                    target_prod: Optional[ProductModel] = None

                    if p1_prov and not p2_prov and not codes_contradict:
                        source_prod, target_prod = p1, p2
                    elif p2_prov and not p1_prov and not codes_contradict:
                        source_prod, target_prod = p2, p1
                    elif p1_prov and p2_prov and same_exact_name:
                        source_prod, target_prod = p2, p1
                    elif p1_retired and not p2_retired and not p2_prov:
                        source_prod, target_prod = p1, p2
                    elif p2_retired and not p1_retired and not p1_prov:
                        source_prod, target_prod = p2, p1

                    if source_prod is not None and target_prod is not None:
                        merge_res = merge_products_atomic(
                            db, source_prod.id, target_prod.id, commit=False
                        )
                        absorbed_ids.add(source_prod.id)
                        auto_merged.append(merge_res)
                        if source_prod.id == p1.id:
                            break
                    elif same_exact_name or (
                        near_same_name and var_sim >= 0.92 and (not u1 or not u2 or not a1 or not a2)
                    ):
                        # Only flag if it's NOT a well-known distinct sub-series (like Cartoon vs 200x Cartoon)
                        is_distinct_200x = ("200x" in v1) != ("200x" in v2)
                        if not is_distinct_200x:
                            desc = (
                                f"[Sub-línea '{sub_cat}'] Posible duplicado sin coincidencia de ID/UPC/ASIN: "
                                f"'{p1.name}' (#{p1.figure_id}, id={p1.id}) vs '{p2.name}' (#{p2.figure_id}, id={p2.id})."
                            )
                            discrepancies_flagged.append(desc)
                            if supports_kaizen_desc and desc not in existing_insights:
                                db.add(
                                    KaizenInsightModel(
                                        target_type="catalog_duplicate",
                                        description=desc,
                                        priority=2,
                                    )
                                )
                                existing_insights.add(desc)

        if discrepancies_flagged:
            try:
                with db.begin_nested():
                    cfg_key = "catalog_discrepancy_alerts"
                    cfg_row = db.query(SystemConfigModel).filter(SystemConfigModel.key == cfg_key).first()
                    existing_list: List[str] = []
                    if cfg_row and cfg_row.value:
                        try:
                            existing_list = json.loads(cfg_row.value)
                        except Exception:
                            existing_list = []
                    merged_alerts = list(dict.fromkeys(existing_list + discrepancies_flagged))
                    if cfg_row:
                        cfg_row.value = json.dumps(merged_alerts, ensure_ascii=False)
                    else:
                        db.add(SystemConfigModel(key=cfg_key, value=json.dumps(merged_alerts, ensure_ascii=False)))
            except Exception as cfg_err:
                logger.debug(f"Could not persist catalog_discrepancy_alerts in system_config: {cfg_err}")

        if commit:
            db.commit()
            if auto_merged:
                _invalidate_analytics_and_memory_caches()

        return {
            "auto_merged": auto_merged,
            "discrepancies_flagged": discrepancies_flagged,
        }
