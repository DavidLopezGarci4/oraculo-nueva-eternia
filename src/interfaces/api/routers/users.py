import json
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger

from src.application.services.logistics_service import LogisticsService
from src.domain.models import (
    OfferModel,
    PendingMatchModel,
    PriceHistoryModel,
    ProductModel,
    UserModel,
    BlackcludedItemModel,
    VintageMiscellaneousModel,
    OfferHistoryModel,
)
from src.infrastructure.database_cloud import SessionCloud
from src.interfaces.api.deps import (
    get_current_user,
    invalidate_user_auth_cache,
    require_admin,
    scope_user_id,
    verify_device,
    verify_wallapop_import,
)
from src.interfaces.api.schemas import (
    WallapopImportRequest,
    UserImagePathsUpdateRequest,
    UserSettingsOutput,
    UserImagePathsOutput,
    UserLocationOutput,
    UserPublicShowcaseOutput,
    P2POpportunityOutput,
)

router = APIRouter(tags=["users"])


@router.get("/api/users/{user_id}", response_model=UserSettingsOutput, dependencies=[Depends(verify_device)])
def get_user_settings(user_id: int, current_user: UserModel = Depends(get_current_user)):
    user_id = scope_user_id(current_user, user_id)
    with SessionCloud() as db:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "location": user.location,
            "role": user.role,
            "is_public_showcase": user.is_public_showcase,
            "pc_image_path": user.pc_image_path,
            "mobile_image_path": user.mobile_image_path,
        }


@router.post("/api/users/{user_id}/image-paths", response_model=UserImagePathsOutput)
def update_user_image_paths(
    user_id: int,
    request: UserImagePathsUpdateRequest,
    current_user: UserModel = Depends(require_admin),
):
    # Fase AAA-2.1: antes cualquiera (sin auth) podía fijar la ruta de imágenes
    # personalizada de OTRO usuario, con impacto directo en qué ficheros sirve
    # /api/static/images (main.py). Ahora exige sesión y queda limitado a la
    # propia cuenta (salvo admin).
    user_id = scope_user_id(current_user, user_id)
    with SessionCloud() as db:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        user.pc_image_path = request.pc_path
        user.mobile_image_path = request.mobile_path
        db.commit()
        from src.interfaces.api.main import invalidate_user_image_paths_cache
        invalidate_user_image_paths_cache(user_id)
        invalidate_user_auth_cache(user_id)
        return {
            "status": "success",
            "pc_image_path": user.pc_image_path,
            "mobile_image_path": user.mobile_image_path
        }


@router.post("/api/users/{user_id}/location", response_model=UserLocationOutput)
def update_user_location(
    user_id: int,
    location: str,
    current_user: UserModel = Depends(get_current_user),
):
    user_id = scope_user_id(current_user, user_id)
    with SessionCloud() as db:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        user.location = location.upper()
        db.commit()
        invalidate_user_auth_cache(user_id)
        return {"status": "success", "location": user.location}


@router.post("/api/users/{user_id}/public-showcase", response_model=UserPublicShowcaseOutput)
def update_user_showcase(
    user_id: int,
    is_public: bool,
    current_user: UserModel = Depends(get_current_user),
):
    # Fase AAA-2.1: este era el hallazgo más grave del router — sin auth,
    # cualquiera podía activar el escaparate PÚBLICO de otra persona
    # (/santuario/{username}, sin login) y exponer su colección privada sin
    # consentimiento. Ahora exige sesión y queda limitado a la propia cuenta.
    user_id = scope_user_id(current_user, user_id)
    with SessionCloud() as db:
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        user.is_public_showcase = is_public
        db.commit()
        invalidate_user_auth_cache(user_id)
        return {"status": "success", "is_public_showcase": user.is_public_showcase}


def _resolve_extension_shop(raw_shop_name: str | None, url: str) -> tuple[str, str, str]:
    """Resuelve (shop_name, source_type, sale_type) de forma determinista para la extensión multitienda."""
    raw = (raw_shop_name or "").strip().lower()
    u = (url or "").strip().lower()

    if "smythstoys" in raw or "smythstoys" in u:
        return "SmythsToys", "Retail", "Retail"
    if "fantasia" in raw or "fantasiapersonajes" in u:
        return "Fantasia Personajes", "Retail", "Retail"
    if "ebay" in raw or "ebay." in u:
        return "Ebay.es", "Peer-to-Peer", "Fixed_P2P"
    if "vinted" in raw or "vinted." in u:
        return "Vinted", "Peer-to-Peer", "Fixed_P2P"
    return "Wallapop", "Peer-to-Peer", "Fixed_P2P"


@router.post("/api/wallapop/import", dependencies=[Depends(verify_wallapop_import)])
def import_wallapop_products(request: WallapopImportRequest):
    # Fase AAA-3d: la extensión de Chrome (chrome-extension/content.js) manda
    # su propia clave de bajo privilegio (X-Extension-Key, distinta de
    # ORACULO_API_KEY — si se filtra desde el navegador no da acceso
    # administrativo). La SPA (import manual por texto en Purgatory) sigue
    # funcionando igual, cae al flujo normal de verify_device.
    imported = 0
    price_updated = 0
    skipped_irrelevant = 0
    from src.core.url_utils import normalize_url
    from src.core.vintage_utils import validate_motu_relevance
    from src.infrastructure.scrapers.pipeline import clean_purgatory_globally, check_is_vintage

    # Normalize all incoming URLs first
    for p in request.products:
        if p.url:
            p.url = normalize_url(p.url)

    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)

    with SessionCloud() as db:
        # Global proactive cleanup before processing new ones
        clean_purgatory_globally(db)

        urls = [p.url for p in request.products if p.url]
        if not urls:
            return {
                "status": "success",
                "imported": 0,
                "price_updated": 0,
                "skipped_irrelevant": 0,
                "total_received": 0,
            }

        active_offers_by_url = {
            o.url: o
            for o in db.query(OfferModel).filter(OfferModel.url.in_(urls)).all()
        }
        blocked_urls = set(
            x[0] for x in db.query(BlackcludedItemModel.url).filter(BlackcludedItemModel.url.in_(urls)).all()
        )
        misc_urls = set(
            x[0] for x in db.query(VintageMiscellaneousModel.url).filter(VintageMiscellaneousModel.url.in_(urls)).all()
        )
        pending_by_url = {
            pm.url: pm
            for pm in db.query(PendingMatchModel).filter(PendingMatchModel.url.in_(urls)).all()
        }

        touched_products_by_id: dict[int, ProductModel] = {}

        for product in request.products:
            url_str = product.url
            if not url_str:
                continue

            if url_str in blocked_urls or url_str in misc_urls:
                continue

            shop_name, source_type, sale_type = _resolve_extension_shop(
                getattr(product, "shop_name", None), url_str
            )

            # 1. Oferta ya vinculada al catálogo: refrescar disponibilidad y actualizar precio + histórico
            if url_str in active_offers_by_url:
                if check_is_vintage(product.title) or check_is_vintage(url_str):
                    skipped_irrelevant += 1
                    continue

                existing_offer = active_offers_by_url[url_str]
                existing_offer.last_seen = now_naive
                if getattr(product, "is_available", None) is not None:
                    existing_offer.is_available = bool(product.is_available)

                if product.price > 0 and (
                    existing_offer.price is None
                    or abs(existing_offer.price - product.price) > 0.01
                ):
                    existing_offer.price = product.price
                    existing_offer.last_price_update = now_naive
                    if existing_offer.id is not None:
                        db.add(
                            PriceHistoryModel(
                                offer_id=existing_offer.id,
                                price=product.price,
                                recorded_at=now_naive,
                            )
                        )
                    if existing_offer.product is not None and existing_offer.product.id is not None:
                        touched_products_by_id[existing_offer.product.id] = existing_offer.product
                    price_updated += 1
                continue

            # 2. Oferta esperando en el Purgatorio: actualizar precio si ha cambiado
            if url_str in pending_by_url:
                pending_item = pending_by_url[url_str]
                if product.price > 0 and (
                    pending_item.price is None
                    or abs(pending_item.price - product.price) > 0.01
                ):
                    pending_item.price = product.price
                    pending_item.last_price_update = now_naive
                    pending_item.found_at = now_naive
                    price_updated += 1
                continue

            # Regla 2 AGENTS.md: Filtrar artículos vintage de los 80 en importación
            if check_is_vintage(product.title) or check_is_vintage(url_str):
                logger.info(f"🚫 [Extension Import] Ignorando artículo vintage: '{product.title}'")
                skipped_irrelevant += 1
                continue

            # Apply MOTU Relevance check
            is_relevant, reason = validate_motu_relevance(product.title)
            if not is_relevant:
                bl = BlackcludedItemModel(
                    url=url_str,
                    scraped_name=product.title,
                    reason=f"Descarte automático (Importación): {reason}",
                    source_type=source_type,
                )
                db.add(bl)

                history = OfferHistoryModel(
                    offer_url=url_str,
                    product_name=product.title,
                    shop_name=shop_name,
                    price=product.price,
                    action_type="AUTO_DISCARDED_RELEVANCE",
                    details=json.dumps({"reason": reason}),
                )
                db.add(history)
                blocked_urls.add(url_str)
                skipped_irrelevant += 1
                continue

            scraped_name = f"[Wallapop] {product.title}" if shop_name == "Wallapop" else product.title
            pending = PendingMatchModel(
                scraped_name=scraped_name,
                price=product.price,
                currency=(getattr(product, "currency", None) or "EUR").upper(),
                url=url_str,
                shop_name=shop_name,
                source_type=source_type,
                sale_type=sale_type,
                image_url=product.imageUrl,
                found_at=now_naive,
            )
            db.add(pending)
            pending_by_url[url_str] = pending
            imported += 1

        if touched_products_by_id:
            from src.application.services.catalog_consolidation_service import sync_products_market_stats_bulk
            sync_products_market_stats_bulk(db, list(touched_products_by_id.values()))

        # Clean up once more after addition, then commit
        clean_purgatory_globally(db)
        db.commit()

        if price_updated > 0:
            try:
                from src.application.services.market_analytics_service import MarketAnalyticsService
                MarketAnalyticsService.invalidate_market_index_cache()
            except Exception:
                pass
        if imported > 0:
            try:
                from src.interfaces.api.routers.products import clear_purgatory_counts_cache
                clear_purgatory_counts_cache()
            except Exception:
                pass

    logger.info(
        f"[Extension Import] Importados={imported}, precios_actualizados={price_updated}, omitidos={skipped_irrelevant}"
    )
    return {
        "status": "success",
        "imported": imported,
        "price_updated": price_updated,
        "skipped_irrelevant": skipped_irrelevant,
        "total_received": len(request.products),
    }


@router.get("/api/radar/p2p-opportunities", response_model=List[P2POpportunityOutput])
def get_p2p_opportunities(user_id: int = 2, current_user: UserModel = Depends(get_current_user)):
    user_id = scope_user_id(current_user, user_id)
    with SessionCloud() as db:
        user_location = "ES"
        user = db.query(UserModel).filter(UserModel.id == user_id).first()
        if user:
            user_location = user.location

        opportunities = (
            db.query(OfferModel)
            .join(ProductModel)
            .filter(
                OfferModel.is_available == True,
                OfferModel.source_type == "Peer-to-Peer",
                ProductModel.p25_price > 0,
                OfferModel.price <= ProductModel.p25_price,
            )
            .all()
        )

        results = []
        for o in opportunities:
            saving = o.product.p25_price - o.price
            saving_pct = (saving / o.product.p25_price * 100) if o.product.p25_price > 0 else 0.0
            results.append({
                "id": o.id,
                "product_name": o.product.name,
                "ean": o.product.ean,
                "image_url": o.product.image_url,
                "price": o.price,
                "p25_price": o.product.p25_price,
                "avg_market_price": o.product.avg_market_price,
                "saving": round(saving, 2),
                "saving_pct": round(saving_pct, 1),
                "shop_name": o.shop_name,
                "url": o.url,
                "opportunity_score": o.opportunity_score,
                "landing_price": LogisticsService.get_landing_price(o.price, o.shop_name, user_location),
            })

        return sorted(results, key=lambda x: x["saving_pct"], reverse=True)
