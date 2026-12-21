import json
import re
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from loguru import logger
from sqlalchemy import desc, func
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel
from typing import Optional

PROCESSING_IDS = set()
_PROCESSING_LOCK = threading.Lock()


def _snapshot_processing() -> list[int]:
    with _PROCESSING_LOCK:
        return list(PROCESSING_IDS)


def _is_processing(pending_id: int) -> bool:
    with _PROCESSING_LOCK:
        return pending_id in PROCESSING_IDS


def _try_claim_processing(pending_id: int) -> bool:
    with _PROCESSING_LOCK:
        if pending_id in PROCESSING_IDS:
            return False
        PROCESSING_IDS.add(pending_id)
        return True


def _release_processing(*pending_ids: int) -> None:
    with _PROCESSING_LOCK:
        for pid in pending_ids:
            PROCESSING_IDS.discard(pid)


def _upsert_pending_match(
    db,
    *,
    url: str,
    scraped_name: str,
    price: float,
    currency: str,
    shop_name: str,
    source_type: str,
    ean: Optional[str] = None,
    image_url: Optional[str] = None,
    condition: Optional[str] = None,
    grading: Optional[float] = None,
    is_vintage: Optional[bool] = None,
) -> None:
    existing = db.query(PendingMatchModel).filter(PendingMatchModel.url == url).first()
    if existing is not None:
        existing.scraped_name = scraped_name
        existing.price = price
        existing.currency = currency
        existing.shop_name = shop_name
        existing.source_type = source_type
        if ean is not None:
            existing.ean = ean
        if image_url is not None:
            existing.image_url = image_url
        if condition is not None:
            existing.condition = condition
        if grading is not None:
            existing.grading = grading
        if is_vintage is not None:
            existing.is_vintage = is_vintage
        return

    kwargs = dict(
        scraped_name=scraped_name,
        ean=ean,
        price=price,
        currency=currency,
        url=url,
        shop_name=shop_name,
        image_url=image_url,
        source_type=source_type,
    )
    if condition is not None:
        kwargs["condition"] = condition
    if grading is not None:
        kwargs["grading"] = grading
    if is_vintage is not None:
        kwargs["is_vintage"] = is_vintage
    db.add(PendingMatchModel(**kwargs))

class VintageMatchRequest(BaseModel):
    custom_name: Optional[str] = None
    product_id: Optional[int] = None
    is_vintage: Optional[bool] = True
    sub_category: Optional[str] = None


from src.application.services.deal_scorer import DealScorer
from src.application.services.logistics_service import LogisticsService
from src.domain.models import (
    BlackcludedItemModel,
    OfferHistoryModel,
    OfferModel,
    PendingMatchModel,
    ProductAliasModel,
    ProductModel,
    UserModel,
)
from src.infrastructure.database_cloud import SessionCloud
from src.interfaces.api.deps import verify_api_key
from src.interfaces.api.schemas import (
    PurgatoryBulkDiscardRequest,
    PurgatoryDiscardRequest,
    PurgatoryMatchRequest,
    PurgatoryBulkMatchRequest,
    RelinkOfferRequest,
    StatusMessageOutput,
    PurgatoryItemOutput,
)
from typing import List

router = APIRouter(tags=["purgatory"])


# Tokens demasiado comunes para usarlos como llave del índice de candidatos
_INDEX_STOP_WORDS = {"masters", "origins", "turtles"}
MAX_MODERN_SUGGESTIONS = 5
MAX_VINTAGE_SUGGESTIONS = 5
MIN_SUGGESTION_SCORE = 0.30


def _build_product_index(products: list) -> tuple[dict, dict]:
    """
    Builds two lookup structures from the product list (called once per request):
      token_index : token → [ProductModel, ...]  — for name-based pre-filtering
      ean_index   : normalized EAN/UPC → [ProductModel, ...]  — for exact EAN-13 ↔ UPC-12 matches

    Reduces the matching loop from O(pending × all_products) to
    O(pending × avg_candidates), typically a 10-50x speedup.
    Uses the shared normalization (he-man == heman, synonyms, stopwords).
    """
    from src.core.text_normalization import tokenize

    token_index: dict = {}
    ean_index: dict = {}
    for p in products:
        for token in tokenize(p.name or "") - _INDEX_STOP_WORDS:
            token_index.setdefault(token, []).append(p)
        for code in (getattr(p, "ean", None), getattr(p, "upc", None)):
            ean_key = _ean_key(code)
            if ean_key:
                bucket = ean_index.setdefault(ean_key, [])
                if p not in bucket:
                    bucket.append(p)
    return token_index, ean_index


def _build_asin_index(products: list) -> dict:
    """Índice exacto Amazon ASIN (mayúsculas) → [ProductModel, ...]."""
    asin_index: dict = {}
    for p in products:
        raw_asin = (getattr(p, "asin", None) or "").strip().upper()
        if len(raw_asin) == 10:
            asin_index.setdefault(raw_asin, []).append(p)
    return asin_index


_AMAZON_ASIN_RE = re.compile(r"/dp/([A-Z0-9]{10})(?:[/?#]|$)", re.IGNORECASE)


def _extract_amazon_asin(url: Optional[str]) -> str:
    if not url or "amazon." not in url.lower():
        return ""
    m = _AMAZON_ASIN_RE.search(url)
    return m.group(1).upper() if m else ""


def _ean_key(ean) -> str:
    """Clave de EAN/UPC normalizada (solo dígitos, sin ceros a la izquierda)."""
    return re.sub(r"\D", "", str(ean or "")).lstrip("0")


def _suggestion_sort_key(sug: dict) -> tuple:
    """Desempate determinista: puntuación, modernas primero, línea Origins principal, nombre corto, id."""
    return (
        -sug["match_score"],
        bool(sug.get("is_vintage")),
        (sug.get("sub_category") or "").strip().lower() != "origins",
        len(sug.get("name") or ""),
        sug.get("product_id") or 0,
    )


def _serialize_suggestion(p, score: float, reason: str) -> dict:
    return {
        "product_id": p.id,
        "name": p.name,
        "figure_id": p.figure_id,
        "sub_category": p.sub_category,
        "is_vintage": p.is_vintage,
        "release_year": p.release_year,
        "variant_name": p.variant_name,
        "match_score": round(score * 100, 1),
        "reason": reason,
    }


def build_suggestion_context(products: list, learned_links: list | None = None) -> dict:
    """
    Prepara índices y pesos IDF con el catálogo real de la petición (una vez por request).
    learned_links: memoria de vinculaciones manuales (src.core.link_memory), opcional.
    """
    from src.core.weight_engine import weights_manager

    weights_manager.refresh_from_products(products)
    from src.core.purgatory_companions import build_companion_lookup

    token_index, ean_index = _build_product_index(products)
    asin_index = _build_asin_index(products)
    return {
        "products": products,
        "token_index": token_index,
        "ean_index": ean_index,
        "asin_index": asin_index,
        "companion_lookup": build_companion_lookup(products),
        "products_by_id": {p.id: p for p in products},
        "learned_links": learned_links or [],
    }


def compute_suggestions(item, ctx: dict, use_memory: bool = True) -> list:
    """
    Calcula las predicciones de un anuncio del Purgatorio (ordenadas, deterministas).
    Mantiene Purgatory-First: los matches exactos EAN-13↔UPC y Amazon ASIN se devuelven
    como sugerencia 100.0% en primera posición para confirmación manual en 1 clic.
    """
    from src.core.brain_engine import engine
    from src.core.text_normalization import tokenize
    from src.core.weight_engine import weights_manager
    from src.core.purgatory_companions import inject_vintage_sculpt_companions
    from src.core.link_memory import find_learned_hits, apply_learned_hits

    search_tokens = tokenize(item.scraped_name or "") - _INDEX_STOP_WORDS

    # Gather candidates via index — avoids iterating over every product
    candidates: dict = {}
    for token in search_tokens:
        for p in ctx["token_index"].get(token, []):
            candidates[p.id] = p

    exact_hits: dict[int, tuple[object, str]] = {}
    item_ean_key = _ean_key(getattr(item, "ean", None))
    if item_ean_key and len(item_ean_key) >= 8:
        for p in ctx["ean_index"].get(item_ean_key, []):
            candidates[p.id] = p
            exact_hits[p.id] = (p, "EAN Match")

    item_asin = _extract_amazon_asin(getattr(item, "url", None))
    if item_asin:
        for p in ctx.get("asin_index", {}).get(item_asin, []):
            candidates[p.id] = p
            if p.id not in exact_hits:
                exact_hits[p.id] = (p, "Exact Amazon ASIN Match")

    suggestions = []
    for p in candidates.values():
        if p.id in exact_hits:
            suggestions.append(_serialize_suggestion(p, 1.0, exact_hits[p.id][1]))
            continue
        catalog_code = getattr(p, "ean", None) or getattr(p, "upc", None)
        _, score, reason = engine.calculate_match(
            p.name, item.scraped_name, catalog_code, getattr(item, "ean", None), db_context=p.sub_category
        )
        if score > MIN_SUGGESTION_SCORE:
            suggestions.append(_serialize_suggestion(p, score, reason))

    # Refuerzo por vinculaciones manuales anteriores (nunca vincula solo, máx. 99)
    if use_memory and ctx.get("learned_links"):
        hits = find_learned_hits(item.scraped_name or "", ctx["learned_links"])
        suggestions = apply_learned_hits(suggestions, hits, ctx["products_by_id"], _serialize_suggestion)

    suggestions.sort(key=_suggestion_sort_key)
    modern = [s for s in suggestions if not s.get("is_vintage")][:MAX_MODERN_SUGGESTIONS]
    vintage = [s for s in suggestions if s.get("is_vintage")][:MAX_VINTAGE_SUGGESTIONS]

    modern = inject_vintage_sculpt_companions(
        modern,
        ctx.get("companion_lookup", {}),
        item.scraped_name or "",
        weights_manager.is_identity,
        _serialize_suggestion,
    )
    return modern + vintage


def _invalidate_link_memory() -> None:
    """Fuerza recargar la memoria de vinculaciones y cachés tras mutaciones del Purgatorio."""
    try:
        from src.core.link_memory import link_memory
        link_memory.invalidate()
        from src.application.services.market_analytics_service import MarketAnalyticsService
        MarketAnalyticsService.invalidate_market_index_cache()
        from src.interfaces.api.routers.products import clear_purgatory_counts_cache
        clear_purgatory_counts_cache()
    except Exception:
        pass


@router.get("/api/purgatory", response_model=List[PurgatoryItemOutput], dependencies=[Depends(verify_api_key)])
def get_purgatory(page: int = 1, limit: int = 500):
    # Read-only endpoint: global cleanup runs in ScrapingPipeline.update_database, not on GET

    with SessionCloud() as db:
        # Limpieza global proactiva del purgatorio
        # (Removed clean_purgatory_globally on GET to prevent write locks & 4 full-table scans)
        
        offset = (page - 1) * limit
        query = db.query(PendingMatchModel)
        processing_snapshot = _snapshot_processing()
        if processing_snapshot:
            query = query.filter(~PendingMatchModel.id.in_(processing_snapshot))
            
        pending = (
            query.order_by(desc(PendingMatchModel.found_at))
            .offset(offset)
            .limit(limit)
            .all()
        )

        # Single DB round-trip; index + IDF built once for the whole page
        products = db.query(ProductModel).all()
        from src.core.link_memory import link_memory
        ctx = build_suggestion_context(products, learned_links=link_memory.get_entries(db))

        results = []
        for item in pending:
            try:
                suggestions = compute_suggestions(item, ctx)

                results.append({
                    "id": item.id,
                    "scraped_name": item.scraped_name,
                    "ean": item.ean,
                    "price": item.price,
                    "currency": item.currency,
                    "url": item.url,
                    "shop_name": item.shop_name,
                    "image_url": item.image_url,
                    "found_at": item.found_at,
                    "source_type": item.source_type,
                    "validation_status": item.validation_status,
                    "is_blocked": item.is_blocked,
                    "opportunity_score": item.opportunity_score,
                    "anomaly_flags": json.loads(item.anomaly_flags) if item.anomaly_flags else [],
                    "suggestions": suggestions,
                })
            except Exception as e:
                logger.error(f"Error procesando item {getattr(item, 'id', 'unknown')} en Purgatorio: {e}")
                continue

        return results


def run_match_task(pending_id: int, product_id: int):
    try:
        with SessionCloud() as db:
            item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
            product = db.query(ProductModel).filter(ProductModel.id == product_id).first()
            if not item or not product:
                return

            from src.infrastructure.repositories.product import ProductRepository
            repo = ProductRepository(db)

            user_location = "ES"
            user = db.query(UserModel).filter(UserModel.id == 1).first()
            if user:
                user_location = user.location

            landed_p = LogisticsService.get_landing_price(item.price, item.shop_name, user_location)
            is_wish = any(ci.owner_id == 1 and not ci.acquired for ci in product.collection_items)
            fresh_score = DealScorer.calculate_score(product, landed_p, is_wish)

            is_v = bool(product.is_vintage)
            if is_v:
                from src.domain.models import VintageProductModel
                exists_v = db.query(VintageProductModel).filter(VintageProductModel.product_id == product.id).first()
                if not exists_v:
                    v_prod = VintageProductModel(product_id=product.id, notes="Auto-detectado vintage al vincular en Purgatorio")
                    db.add(v_prod)

            offer_data = {
                "shop_name": item.shop_name,
                "price": item.price,
                "currency": item.currency,
                "url": item.url,
                "is_available": True,
                "source_type": item.source_type,
                "receipt_id": item.receipt_id,
                "opportunity_score": fresh_score,
                "first_seen_at": item.found_at,
                "last_price_update": datetime.now(timezone.utc),
                "is_vintage": is_v,
                "condition": item.condition or "Loose",
                "grading": item.grading or 7.5,
            }

            new_offer, _ = repo.add_offer(product, offer_data, commit=False)

            item_data = {
                "scraped_name": item.scraped_name,
                "ean": item.ean,
                "price": item.price,
                "currency": item.currency,
                "url": item.url,
                "shop_name": item.shop_name,
                "image_url": item.image_url,
                "condition": item.condition,
                "grading": item.grading,
                "is_vintage": is_v,
                "source_type": item.source_type,
                "receipt_id": item.receipt_id,
            }

            history = OfferHistoryModel(
                offer_url=item.url,
                product_name=product.name,
                shop_name=item.shop_name,
                price=item.price,
                action_type="LINKED_MANUAL",
                details=json.dumps({"product_id": product.id, "receipt_id": item.receipt_id, "is_vintage": is_v, "original_item": item_data}),
            )
            db.add(history)

            db.query(ProductAliasModel).filter(ProductAliasModel.source_url == item.url).delete()
            new_alias = ProductAliasModel(product_id=product.id, source_url=item.url, confirmed=True)
            db.add(new_alias)

            db.delete(item)
            db.commit()
            _invalidate_link_memory()
    except Exception as e:
        logger.error(f"Error inesperado en background match_purgatory para item {pending_id}: {e}")
    finally:
        _release_processing(pending_id)


@router.post("/api/purgatory/match", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def match_purgatory(request: PurgatoryMatchRequest, background_tasks: BackgroundTasks):
    if _is_processing(request.pending_id):
        return {"status": "success", "message": "Vinculación ya se está procesando en segundo plano"}

    with SessionCloud() as db:
        item = db.query(PendingMatchModel).filter(PendingMatchModel.id == request.pending_id).first()
        product = db.query(ProductModel).filter(ProductModel.id == request.product_id).first()

        if not item:
            raise HTTPException(status_code=404, detail="Reliquia no encontrada en el Purgatorio")

        if not product:
            raise HTTPException(status_code=404, detail="Producto objetivo no encontrado")

    if not _try_claim_processing(request.pending_id):
        return {"status": "success", "message": "Vinculación ya se está procesando en segundo plano"}
    background_tasks.add_task(run_match_task, request.pending_id, request.product_id)
    return {"status": "success", "message": "Vinculación programada en segundo plano"}


def run_match_bulk_task(matches: list[dict]):
    from src.infrastructure.repositories.product import ProductRepository
    
    with SessionCloud() as db:
        repo = ProductRepository(db)
        user_location = "ES"
        user = db.query(UserModel).filter(UserModel.id == 1).first()
        if user:
            user_location = user.location
            
        for m in matches:
            pending_id = m["pending_id"]
            product_id = m["product_id"]
            
            try:
                with db.begin_nested():
                    item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
                    product = db.query(ProductModel).filter(ProductModel.id == product_id).first()
                    
                    if not item:
                        existing_offer = db.query(OfferModel).filter(OfferModel.product_id == product_id).first()
                        if existing_offer:
                            logger.info(f"Bulk match item {pending_id} already matched previously.")
                            continue
                        raise ValueError(f"Reliquia {pending_id} no encontrada.")
                        
                    if not product:
                        raise ValueError(f"Producto {product_id} no encontrado.")
                        
                    landed_p = LogisticsService.get_landing_price(item.price, item.shop_name, user_location)
                    is_wish = any(ci.owner_id == 1 and not ci.acquired for ci in product.collection_items)
                    fresh_score = DealScorer.calculate_score(product, landed_p, is_wish)
                    
                    is_v = bool(product.is_vintage)
                    if is_v:
                        from src.domain.models import VintageProductModel
                        exists_v = db.query(VintageProductModel).filter(VintageProductModel.product_id == product.id).first()
                        if not exists_v:
                            v_prod = VintageProductModel(product_id=product.id, notes="Auto-detectado vintage al vincular (Bulk)")
                            db.add(v_prod)
                            
                    offer_data = {
                        "shop_name": item.shop_name,
                        "price": item.price,
                        "currency": item.currency,
                        "url": item.url,
                        "is_available": True,
                        "source_type": item.source_type,
                        "receipt_id": item.receipt_id,
                        "opportunity_score": fresh_score,
                        "first_seen_at": item.found_at,
                        "last_price_update": datetime.now(timezone.utc),
                        "is_vintage": is_v,
                        "condition": item.condition or "Loose",
                        "grading": item.grading or 7.5,
                    }
                    
                    repo.add_offer(product, offer_data, commit=False)
                    
                    item_data = {
                        "scraped_name": item.scraped_name,
                        "ean": item.ean,
                        "price": item.price,
                        "currency": item.currency,
                        "url": item.url,
                        "shop_name": item.shop_name,
                        "image_url": item.image_url,
                        "condition": item.condition,
                        "grading": item.grading,
                        "is_vintage": is_v,
                        "source_type": item.source_type,
                        "receipt_id": item.receipt_id,
                    }
                    
                    history = OfferHistoryModel(
                        offer_url=item.url,
                        product_name=product.name,
                        shop_name=item.shop_name,
                        price=item.price,
                        action_type="LINKED_MANUAL_BULK",
                        details=json.dumps({"product_id": product.id, "receipt_id": item.receipt_id, "is_vintage": is_v, "original_item": item_data}),
                    )
                    db.add(history)
                    
                    db.query(ProductAliasModel).filter(ProductAliasModel.source_url == item.url).delete()
                    db.add(ProductAliasModel(product_id=product.id, source_url=item.url, confirmed=True))
                    
                    db.delete(item)
                logger.info(f"Bulk match item {pending_id} staged successfully.")
            except Exception as e:
                logger.error(f"Error procesando bulk match item {pending_id} -> producto {product_id}: {e}")
            finally:
                _release_processing(pending_id)
                
        try:
            db.commit()
            _invalidate_link_memory()
            logger.info("Committed successful bulk matches.")
        except Exception as e:
            db.rollback()
            logger.error(f"Fallo crítico al hacer commit del lote bulk match: {e}")


@router.post("/api/purgatory/match/bulk", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def match_purgatory_bulk(request: PurgatoryBulkMatchRequest, background_tasks: BackgroundTasks):
    to_process = [
        {"pending_id": m.pending_id, "product_id": m.product_id}
        for m in request.matches
        if _try_claim_processing(m.pending_id)
    ]
            
    if not to_process:
        return {"status": "success", "message": "Todas las vinculaciones ya se están procesando"}
        
    background_tasks.add_task(run_match_bulk_task, to_process)
    return {"status": "success", "message": f"{len(to_process)} vinculaciones programadas en segundo plano"}


def run_discard_task(pending_id: int, reason: str):
    try:
        with SessionCloud() as db:
            item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
            if not item:
                return

            item_data = {
                "scraped_name": item.scraped_name,
                "ean": item.ean,
                "price": item.price,
                "currency": item.currency,
                "url": item.url,
                "shop_name": item.shop_name,
                "image_url": item.image_url,
                "receipt_id": item.receipt_id,
            }

            from src.core.url_utils import normalize_url
            normalized_url = normalize_url(item.url)

            exists = db.query(BlackcludedItemModel).filter(BlackcludedItemModel.url == normalized_url).first()
            if not exists:
                bl = BlackcludedItemModel(
                    url=normalized_url,
                    scraped_name=item.scraped_name,
                    reason=reason,
                    source_type=item.source_type,
                )
                db.add(bl)

            history = OfferHistoryModel(
                offer_url=item.url,
                product_name=item.scraped_name,
                shop_name=item.shop_name,
                price=item.price,
                action_type="DISCARDED_MANUAL",
                details=json.dumps({"reason": reason, "original_item": item_data}),
            )
            db.add(history)

            db.delete(item)
            db.commit()
            _invalidate_link_memory()
    except IntegrityError as e:
        db.rollback()
        # Idempotent cleanup if it already exists in blacklist
        try:
            with SessionCloud() as db2:
                item2 = db2.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
                if item2:
                    db2.delete(item2)
                    db2.commit()
        except:
            pass
    except Exception as e:
        logger.error(f"Error inesperado en background discard_purgatory para item {pending_id}: {e}")
    finally:
        _release_processing(pending_id)


@router.post("/api/purgatory/discard", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def discard_purgatory(request: PurgatoryDiscardRequest, background_tasks: BackgroundTasks):
    if _is_processing(request.pending_id):
        return {"status": "success", "message": "El descarte ya se está procesando en segundo plano"}

    with SessionCloud() as db:
        item = db.query(PendingMatchModel).filter(PendingMatchModel.id == request.pending_id).first()
        if not item:
            return {"status": "success", "message": "Reliquia ya procesada o inexistente (Idempotencia)"}

    if not _try_claim_processing(request.pending_id):
        return {"status": "success", "message": "El descarte ya se está procesando en segundo plano"}
    background_tasks.add_task(run_discard_task, request.pending_id, request.reason)
    return {"status": "success", "message": "Descarte programado en segundo plano"}


def run_discard_bulk_task(pending_ids: list[int], reason: str):
    try:
        with SessionCloud() as db:
            items = db.query(PendingMatchModel).filter(PendingMatchModel.id.in_(pending_ids)).all()
            from src.core.url_utils import normalize_url as _norm_url
            norm_urls = [_norm_url(it.url) for it in items if it.url]
            existing_bl_urls = {r[0] for r in db.query(BlackcludedItemModel.url).filter(BlackcludedItemModel.url.in_(norm_urls)).all()} if norm_urls else set()
            from src.core.url_utils import normalize_url
            for item in items:
                normalized_url = normalize_url(item.url)
                exists = normalized_url in existing_bl_urls
                existing_bl_urls.add(normalized_url)
                if not exists:
                    blacklist = BlackcludedItemModel(
                        url=normalized_url,
                        scraped_name=item.scraped_name,
                        reason=reason,
                    )
                    blacklist_ref = db.add(blacklist)

                item_data = {
                    "scraped_name": item.scraped_name,
                    "ean": item.ean,
                    "price": item.price,
                    "currency": item.currency,
                    "url": item.url,
                    "shop_name": item.shop_name,
                    "image_url": item.image_url,
                    "condition": item.condition,
                    "grading": item.grading,
                    "is_vintage": item.is_vintage,
                    "source_type": item.source_type,
                    "receipt_id": item.receipt_id,
                }
                history = OfferHistoryModel(
                    offer_url=item.url,
                    product_name=item.scraped_name,
                    shop_name=item.shop_name,
                    price=item.price,
                    action_type="DISCARDED_BULK",
                    details=json.dumps({"reason": reason, "original_item": item_data}),
                )
                db.add(history)

                db.delete(item)
            db.commit()
            _invalidate_link_memory()
    except Exception as e:
        logger.error(f"Error inesperado en background discard_purgatory_bulk: {e}")
    finally:
        _release_processing(*pending_ids)


@router.post("/api/purgatory/discard/bulk", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def discard_purgatory_bulk(request: PurgatoryBulkDiscardRequest, background_tasks: BackgroundTasks):
    to_process = [pid for pid in request.pending_ids if _try_claim_processing(pid)]
    if not to_process:
        return {"status": "success", "message": "Todos los descartes ya se están procesando"}

    background_tasks.add_task(run_discard_bulk_task, to_process, request.reason)
    return {"status": "success", "message": f"Descarte en lote de {len(to_process)} items programado en segundo plano"}


@router.post("/api/offers/{offer_id}/unlink", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def unlink_offer(offer_id: int):
    with SessionCloud() as db:
        offer = db.query(OfferModel).filter(OfferModel.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Oferta no encontrada")

        product_name = offer.product.name if offer.product else "Reliquia Desconocida"

        _upsert_pending_match(
            db,
            url=offer.url,
            scraped_name=product_name,
            price=offer.price,
            currency=offer.currency,
            shop_name=offer.shop_name,
            source_type=offer.source_type,
        )

        history = OfferHistoryModel(
            offer_url=offer.url,
            product_name=product_name,
            shop_name=offer.shop_name,
            price=offer.price,
            action_type="UNLINKED_MANUAL_ADMIN",
            details=json.dumps({"reason": "Desvinculación manual por el Arquitecto"}),
        )
        db.add(history)

        db.query(ProductAliasModel).filter(ProductAliasModel.source_url == offer.url).delete()
        db.delete(offer)
        db.commit()
        _invalidate_link_memory()
        return {"status": "success", "message": f"Justicia del Arquitecto: '{product_name}' ha sido devuelto al Purgatorio"}


@router.post("/api/offers/{offer_id}/relink", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def relink_offer(offer_id: int, request: RelinkOfferRequest):
    from src.application.services.catalog_consolidation_service import (
        consolidate_duplicate_offers_for_product,
        sync_product_market_stats_in_session,
    )
    from src.core.url_utils import normalize_url

    with SessionCloud() as db:
        offer = db.query(OfferModel).filter(OfferModel.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Oferta no encontrada")

        old_product = offer.product
        old_product_name = old_product.name if old_product else "Desconocido"
        new_product = db.query(ProductModel).filter(ProductModel.id == request.target_product_id).first()
        if not new_product:
            raise HTTPException(status_code=404, detail="Producto destino no encontrado")

        norm_url = normalize_url(offer.url or "") or offer.url
        offer.url = norm_url
        offer.product_id = new_product.id
        offer.is_vintage = bool(new_product.is_vintage)

        user_location = "ES"
        user = db.query(UserModel).filter(UserModel.id == 1).first()
        if user:
            user_location = user.location

        landed_p = LogisticsService.get_landing_price(offer.price, offer.shop_name, user_location)
        is_wish = any(ci.owner_id == 1 and not ci.acquired for ci in new_product.collection_items)
        offer.opportunity_score = DealScorer.calculate_score(new_product, landed_p, is_wish)

        db.flush()
        consolidate_duplicate_offers_for_product(db, new_product.id)

        db.query(ProductAliasModel).filter(
            ProductAliasModel.source_url.in_([ u for u in {offer.url, norm_url} if u ])
        ).delete(synchronize_session=False)
        new_alias = ProductAliasModel(product_id=new_product.id, source_url=norm_url, confirmed=True)
        db.add(new_alias)

        history = OfferHistoryModel(
            offer_url=norm_url,
            product_name=new_product.name,
            shop_name=offer.shop_name,
            price=offer.price,
            action_type="RELINKED_MANUAL_ADMIN",
            details=json.dumps({
                "from_product": old_product_name,
                "to_product": new_product.name,
                "reason": "Redirección manual por el Arquitecto",
            }),
        )
        db.add(history)

        if old_product and old_product.id != new_product.id:
            sync_product_market_stats_in_session(db, old_product)
        sync_product_market_stats_in_session(db, new_product)

        db.commit()
        _invalidate_link_memory()
        return {"status": "success", "message": f"Decreto del Arquitecto: Oferta reasignada a '{new_product.name}'"}


def run_match_vintage_task(pending_id: int, custom_name: Optional[str], product_id: Optional[int], is_vintage: bool = True, sub_category: Optional[str] = None):
    try:
        with SessionCloud() as db:
            item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
            if not item:
                return

            product = None
            if product_id:
                product = db.query(ProductModel).filter(ProductModel.id == product_id).first()

            if not product and custom_name:
                clean_name = custom_name.strip()
                if is_vintage:
                    if not clean_name.lower().endswith(" vintage"):
                        clean_name = f"{clean_name} Vintage"

                    product = db.query(ProductModel).filter(
                        func.lower(ProductModel.name) == func.lower(clean_name),
                        ProductModel.is_vintage == True
                    ).first()
                else:
                    product = db.query(ProductModel).filter(
                        func.lower(ProductModel.name) == func.lower(clean_name),
                        ProductModel.is_vintage.is_not(True)
                    ).first()

                if not product:
                    import random
                    if is_vintage:
                        rand_id = f"VINT-{random.randint(1000, 9999)}"
                        product = ProductModel(
                            name=clean_name,
                            ean=item.ean,
                            image_url=item.image_url,
                            category="Masters of the Universe",
                            sub_category="Vintage",
                            is_vintage=True,
                            figure_id=rand_id
                        )
                    else:
                        rand_id = f"ORIG-{random.randint(1000, 9999)}"
                        product = ProductModel(
                            name=clean_name,
                            ean=item.ean,
                            image_url=item.image_url,
                            category="Masters of the Universe",
                            sub_category=sub_category or "Origins",
                            is_vintage=False,
                            figure_id=rand_id
                        )
                    db.add(product)
                    db.flush()

            # Fallback
            if not product:
                clean_scraped = item.scraped_name.strip()
                if is_vintage:
                    if not clean_scraped.lower().endswith(" vintage"):
                        clean_scraped = f"{clean_scraped} Vintage"

                    product = db.query(ProductModel).filter(
                        func.lower(ProductModel.name) == func.lower(clean_scraped),
                        ProductModel.is_vintage == True
                    ).first()
                else:
                    product = db.query(ProductModel).filter(
                        func.lower(ProductModel.name) == func.lower(clean_scraped),
                        ProductModel.is_vintage.is_not(True)
                    ).first()

                if not product:
                    import random
                    if is_vintage:
                        rand_id = f"VINT-{random.randint(1000, 9999)}"
                        product = ProductModel(
                            name=clean_scraped,
                            ean=item.ean,
                            image_url=item.image_url,
                            category="Masters of the Universe",
                            sub_category="Vintage",
                            is_vintage=True,
                            figure_id=rand_id
                        )
                    else:
                        rand_id = f"ORIG-{random.randint(1000, 9999)}"
                        product = ProductModel(
                            name=clean_scraped,
                            ean=item.ean,
                            image_url=item.image_url,
                            category="Masters of the Universe",
                            sub_category=sub_category or "Origins",
                            is_vintage=False,
                            figure_id=rand_id
                        )
                    db.add(product)
                    db.flush()
            else:
                if is_vintage:
                    product.is_vintage = True

            if is_vintage:
                # Register in the vintage_products table
                from src.domain.models import VintageProductModel
                exists_v = db.query(VintageProductModel).filter(VintageProductModel.product_id == product.id).first()
                if not exists_v:
                    v_prod = VintageProductModel(
                        product_id=product.id,
                        notes=f"Clasificado manualmente como Vintage desde Purgatorio para {item.shop_name}"
                    )
                    db.add(v_prod)

            # Create individual offer marked as vintage
            from src.infrastructure.repositories.product import ProductRepository
            repo = ProductRepository(db)

            user_location = "ES"
            user = db.query(UserModel).filter(UserModel.id == 1).first()
            if user:
                user_location = user.location

            landed_p = LogisticsService.get_landing_price(item.price, item.shop_name, user_location)
            is_wish = any(ci.owner_id == 1 and not ci.acquired for ci in product.collection_items)
            fresh_score = DealScorer.calculate_score(product, landed_p, is_wish)

            # Detect condition and grading from scraped name if not present
            cond = item.condition or ("MOC" if "moc" in item.scraped_name.lower() or "caja" in item.scraped_name.lower() or "nuevo" in item.scraped_name.lower() else "Loose")
            grad = item.grading or (9.0 if cond == "MOC" else 7.5)

            offer_data = {
                "shop_name": item.shop_name,
                "price": item.price,
                "currency": item.currency,
                "url": item.url,
                "is_available": True,
                "source_type": item.source_type,
                "receipt_id": item.receipt_id,
                "opportunity_score": fresh_score,
                "first_seen_at": item.found_at,
                "last_price_update": datetime.now(timezone.utc),
                "is_vintage": is_vintage,
                "condition": cond,
                "grading": grad,
                "image_url": item.image_url,
            }

            new_offer, _ = repo.add_offer(product, offer_data, commit=False)

            item_data = {
                "scraped_name": item.scraped_name,
                "ean": item.ean,
                "price": item.price,
                "currency": item.currency,
                "url": item.url,
                "shop_name": item.shop_name,
                "image_url": item.image_url,
                "condition": cond,
                "grading": grad,
                "is_vintage": is_vintage,
                "source_type": item.source_type,
                "receipt_id": item.receipt_id,
            }

            # Audit Trail
            from src.domain.models import OfferHistoryModel
            history = OfferHistoryModel(
                offer_url=item.url,
                product_name=product.name,
                shop_name=item.shop_name,
                price=item.price,
                action_type="LINKED_VINTAGE" if is_vintage else "LINKED_MANUAL",
                details=json.dumps({"product_id": product.id, "receipt_id": item.receipt_id, "condition": cond, "grading": grad, "original_item": item_data}),
            )
            db.add(history)

            # Create alias
            db.query(ProductAliasModel).filter(ProductAliasModel.source_url == item.url).delete()
            new_alias = ProductAliasModel(product_id=product.id, source_url=item.url, confirmed=True)
            db.add(new_alias)

            db.delete(item)
            db.commit()
            _invalidate_link_memory()
    except Exception as e:
        logger.error(f"Error en background match_purgatory_vintage para item {pending_id}: {e}")
    finally:
        _release_processing(pending_id)


@router.post("/api/purgatory/{pending_id}/vintage", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def match_purgatory_vintage(pending_id: int, background_tasks: BackgroundTasks, request: Optional[VintageMatchRequest] = None):
    if _is_processing(pending_id):
        return {"status": "success", "message": "La clasificación ya se está procesando en segundo plano"}

    with SessionCloud() as db:
        item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
        if not item:
            raise HTTPException(status_code=404, detail="Reliquia no encontrada en el Purgatorio")

    custom_name = request.custom_name if request else None
    product_id = request.product_id if request else None
    is_vintage = request.is_vintage if (request and request.is_vintage is not None) else True
    sub_category = request.sub_category if request else None

    if not _try_claim_processing(pending_id):
        return {"status": "success", "message": "La clasificación ya se está procesando en segundo plano"}
    background_tasks.add_task(run_match_vintage_task, pending_id, custom_name, product_id, is_vintage, sub_category)
    return {"status": "success", "message": "Clasificación programada en segundo plano."}


@router.post("/api/vintage/revert-offer/{offer_id}", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def revert_vintage_offer(offer_id: int):
    with SessionCloud() as db:
        offer = db.query(OfferModel).filter(OfferModel.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Oferta Vintage no encontrada")

        product = offer.product
        try:
            # Recreate pending match
            _upsert_pending_match(
                db,
                url=offer.url,
                scraped_name=product.name if product else "Reliquia Vintage Revertida",
                ean=product.ean if product else None,
                price=offer.price,
                currency=offer.currency,
                shop_name=offer.shop_name,
                image_url=offer.image_url or (product.image_url if product else None),
                source_type=offer.source_type,
                condition=offer.condition or "Loose",
                grading=offer.grading or 7.5,
                is_vintage=True,
            )

            # Add History
            from src.domain.models import OfferHistoryModel
            history = OfferHistoryModel(
                offer_url=offer.url,
                product_name=product.name if product else "Reliquia Vintage",
                shop_name=offer.shop_name,
                price=offer.price,
                action_type="REVERTED_VINTAGE",
                details=json.dumps({"reason": "Reversión manual desde Pabellón Vintage", "offer_id": offer.id}),
            )
            db.add(history)

            # Unlink alias
            db.query(ProductAliasModel).filter(ProductAliasModel.source_url == offer.url).delete()

            # Delete the individual offer
            db.delete(offer)
            
            # Check if there are any remaining vintage offers for this product. If not, clear its is_vintage flag.
            db.flush()
            if product is not None:
                remaining_v_offers = db.query(OfferModel).filter(
                    OfferModel.product_id == product.id,
                    OfferModel.is_vintage == True
                ).count()
                if remaining_v_offers == 0:
                    product.is_vintage = False
                    from src.domain.models import VintageProductModel
                    db.query(VintageProductModel).filter(VintageProductModel.product_id == product.id).delete()

            db.commit()
            _invalidate_link_memory()
            return {"status": "success", "message": "Oferta desclasificada de Vintage y devuelta al Purgatorio"}

        except Exception as e:
            db.rollback()
            logger.error(f"Error al revertir oferta vintage: {e}")
            raise HTTPException(status_code=500, detail=str(e))


def run_match_miscellaneous_task(pending_id: int):
    try:
        with SessionCloud() as db:
            item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
            if not item:
                return

            from src.domain.models import VintageMiscellaneousModel
            from src.core.url_utils import normalize_url
            normalized_url = normalize_url(item.url)

            misc_item = VintageMiscellaneousModel(
                title=item.scraped_name,
                url=normalized_url,
                price=item.price,
                currency=item.currency,
                shop_name=item.shop_name,
                image_url=item.image_url,
                condition=item.condition or "Loose",
                grading=item.grading or 7.5,
                notes=f"Clasificado como Lote/Miscelánea Vintage desde Purgatorio para {item.shop_name}"
            )
            db.add(misc_item)

            item_data = {
                "scraped_name": item.scraped_name,
                "ean": item.ean,
                "price": item.price,
                "currency": item.currency,
                "url": item.url,
                "shop_name": item.shop_name,
                "image_url": item.image_url,
                "condition": item.condition or "Loose",
                "grading": item.grading or 7.5,
                "is_vintage": True,
                "source_type": item.source_type,
                "receipt_id": item.receipt_id,
            }
            from src.domain.models import OfferHistoryModel
            history = OfferHistoryModel(
                offer_url=normalized_url,
                product_name=item.scraped_name,
                shop_name=item.shop_name,
                price=item.price,
                action_type="LINKED_MISCELLANEOUS",
                details=json.dumps({"receipt_id": item.receipt_id, "shop_name": item.shop_name, "original_item": item_data}),
            )
            db.add(history)

            db.delete(item)
            db.commit()
            _invalidate_link_memory()
    except IntegrityError as e:
        db.rollback()
        # Deduplicate: if it already existed in miscellaneous, just delete the pending match to keep it clean
        try:
            with SessionCloud() as db2:
                item2 = db2.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
                if item2:
                    db2.delete(item2)
                    db2.commit()
        except:
            pass
    except Exception as e:
        logger.error(f"Error en background match_purgatory_miscellaneous para item {pending_id}: {e}")
    finally:
        _release_processing(pending_id)


@router.post("/api/purgatory/{pending_id}/miscellaneous", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def match_purgatory_miscellaneous(pending_id: int, background_tasks: BackgroundTasks):
    if _is_processing(pending_id):
        return {"status": "success", "message": "La clasificación miscelánea ya se está procesando en segundo plano"}

    with SessionCloud() as db:
        item = db.query(PendingMatchModel).filter(PendingMatchModel.id == pending_id).first()
        if not item:
            raise HTTPException(status_code=404, detail="Reliquia no encontrada en el Purgatorio")

    if not _try_claim_processing(pending_id):
        return {"status": "success", "message": "La clasificación miscelánea ya se está procesando en segundo plano"}
    background_tasks.add_task(run_match_miscellaneous_task, pending_id)
    return {"status": "success", "message": "Clasificación miscelánea programada en segundo plano."}


@router.post("/api/vintage/miscellaneous/revert/{item_id}", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def revert_miscellaneous_item(item_id: int):
    with SessionCloud() as db:
        from src.domain.models import VintageMiscellaneousModel
        misc_item = db.query(VintageMiscellaneousModel).filter(VintageMiscellaneousModel.id == item_id).first()
        if not misc_item:
            raise HTTPException(status_code=404, detail="Artículo de Miscelánea no encontrado")

        try:
            purgatory_item = PendingMatchModel(
                scraped_name=misc_item.title,
                ean=None,
                price=misc_item.price,
                currency=misc_item.currency,
                url=misc_item.url,
                shop_name=misc_item.shop_name,
                image_url=misc_item.image_url,
                source_type="Peer-to-Peer",
                condition=misc_item.condition or "Loose",
                grading=misc_item.grading or 7.5,
                is_vintage=True
            )
            db.add(purgatory_item)

            from src.domain.models import OfferHistoryModel
            history = OfferHistoryModel(
                offer_url=misc_item.url,
                product_name=misc_item.title,
                shop_name=misc_item.shop_name,
                price=misc_item.price,
                action_type="REVERTED_MISCELLANEOUS",
                details=json.dumps({"reason": "Reversión manual desde Miscelánea Vintage", "item_id": misc_item.id}),
            )
            db.add(history)

            db.delete(misc_item)
            db.commit()
            _invalidate_link_memory()
            return {"status": "success", "message": "Artículo devuelto al Purgatorio con éxito."}

        except Exception as e:
            db.rollback()
            logger.error(f"Error al revertir miscelánea vintage: {e}")
            raise HTTPException(status_code=500, detail=str(e))


@router.delete("/api/vintage/miscellaneous/{item_id}", response_model=StatusMessageOutput, dependencies=[Depends(verify_api_key)])
def delete_miscellaneous_item(item_id: int):
    with SessionCloud() as db:
        from src.domain.models import VintageMiscellaneousModel
        misc_item = db.query(VintageMiscellaneousModel).filter(VintageMiscellaneousModel.id == item_id).first()
        if not misc_item:
            raise HTTPException(status_code=404, detail="Artículo de Miscelánea no encontrado")

        try:
            from src.domain.models import OfferHistoryModel
            history = OfferHistoryModel(
                offer_url=misc_item.url,
                product_name=misc_item.title,
                shop_name=misc_item.shop_name,
                price=misc_item.price,
                action_type="DELETED_MISCELLANEOUS",
                details=json.dumps({"reason": "Eliminación manual desde Miscelánea Vintage", "item_id": misc_item.id}),
            )
            db.add(history)

            db.delete(misc_item)
            db.commit()
            _invalidate_link_memory()
            return {"status": "success", "message": "Artículo de Miscelánea eliminado con éxito."}

        except Exception as e:
            db.rollback()
            logger.error(f"Error al eliminar artículo de miscelánea: {e}")
            raise HTTPException(status_code=500, detail=str(e))
