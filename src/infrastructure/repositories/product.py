from sqlalchemy.orm import Session
from datetime import datetime, timezone
from typing import Optional, List
from src.infrastructure.repositories.base import BaseRepository
from src.domain.models import ProductModel, OfferModel, PendingMatchModel, OfferHistoryModel

class ProductRepository(BaseRepository[ProductModel]):
    def __init__(self, db: Session):
        super().__init__(ProductModel, db)

    def get_by_name(self, name: str) -> Optional[ProductModel]:
        return self.db.query(ProductModel).filter(ProductModel.name == name).first()

    def get_by_figure_id(self, figure_id: str) -> Optional[ProductModel]:
        return self.db.query(ProductModel).filter(ProductModel.figure_id == figure_id).first()

    def get_by_series(self, series: str) -> List[ProductModel]:
        return self.db.query(ProductModel).filter(ProductModel.sub_category == series).all()

    def get_offer_by_url(self, url: str) -> Optional[OfferModel]:
        from src.core.url_utils import normalize_url
        return self.db.query(OfferModel).filter(OfferModel.url == normalize_url(url)).first()
    
    def add_offer(
        self,
        product: ProductModel,
        offer_data: dict,
        commit: bool = True,
        existing_offer: Optional[OfferModel] = None,
    ) -> tuple[OfferModel, Optional[float]]:
        from src.domain.models import PriceHistoryModel
        from src.core.url_utils import normalize_url
        
        target_url = normalize_url(offer_data["url"])
        if existing_offer is None:
            existing_offer = next((o for o in product.offers if normalize_url(o.url) == target_url), None)
        if existing_offer is None and getattr(product, "id", None) is not None:
            url_candidates = list({u for u in (target_url, offer_data["url"], f"{target_url}/") if u})
            existing_offer = (
                self.db.query(OfferModel)
                .filter(
                    OfferModel.product_id == product.id,
                    OfferModel.url.in_(url_candidates),
                )
                .order_by(OfferModel.id.desc())
                .first()
            )
        current_price = float(offer_data["price"])
        alert_discount = None
        
        # --- EAN KAIZEN: Update product EAN if missing ---
        if not product.ean and offer_data.get("ean"):
             product.ean = offer_data["ean"]
             self.db.add(product)
        
        if existing_offer:
            if target_url and existing_offer.url != target_url:
                existing_offer.url = target_url
            # Check for Price Changes
            if abs(existing_offer.price - current_price) > 0.01:
                 ph = PriceHistoryModel(offer_id=existing_offer.id, price=current_price)
                 self.db.add(ph)
            else:
                # --- PHASE 40: MARKET ANALYTICS (SNAPSHOTS) ---
                # Even if price didn't change, we record a snapshot if the last one was from > 24h ago
                # This allow us to calculate "time on market" and time-weighted averages.
                if "_last_history_at" in offer_data:
                    last_recorded_at = offer_data["_last_history_at"]
                else:
                    row = (
                        self.db.query(PriceHistoryModel.recorded_at)
                        .filter(PriceHistoryModel.offer_id == existing_offer.id)
                        .order_by(PriceHistoryModel.recorded_at.desc())
                        .first()
                    )
                    last_recorded_at = row[0] if row else None
                
                if not last_recorded_at or (datetime.now(timezone.utc).replace(tzinfo=None) - last_recorded_at).total_seconds() > 86400:
                    ph = PriceHistoryModel(offer_id=existing_offer.id, price=current_price, is_snapshot=True)
                    self.db.add(ph)

            # Check for Alert Condition (New Low + Significant Discount)
            if existing_offer.min_price > 0 and current_price < existing_offer.min_price:
                 if existing_offer.max_price > 0:
                     discount = 1.0 - (current_price / existing_offer.max_price)
                     if discount >= 0.20:
                         alert_discount = discount

            # Update Stats
            if existing_offer.min_price == 0 or current_price < existing_offer.min_price:
                existing_offer.min_price = current_price
            
            if current_price > existing_offer.max_price:
                existing_offer.max_price = current_price
                
            existing_offer.price = current_price
            existing_offer.is_available = offer_data.get("is_available", True)
            existing_offer.last_seen = datetime.now(timezone.utc).replace(tzinfo=None)
            
            if "source_type" in offer_data:
                existing_offer.source_type = offer_data["source_type"]

            # --- PHASE 39: AUCTION INTELLIGENCE ---
            if "sale_type" in offer_data:
                existing_offer.sale_type = offer_data["sale_type"]
            if "expiry_at" in offer_data:
                existing_offer.expiry_at = offer_data["expiry_at"]
            if "bids_count" in offer_data:
                existing_offer.bids_count = offer_data["bids_count"]
            if "time_left_raw" in offer_data:
                existing_offer.time_left_raw = offer_data["time_left_raw"]

            # Phase 41: Market Intelligence
            if "sold_at" in offer_data:
                existing_offer.sold_at = offer_data["sold_at"]
            if "is_sold" in offer_data:
                existing_offer.is_sold = offer_data["is_sold"]
            if "original_listing_date" in offer_data:
                existing_offer.original_listing_date = offer_data["original_listing_date"]
            if "last_price_update" in offer_data:
                existing_offer.last_price_update = offer_data["last_price_update"]

            # --- 3OX: Update Audit Receipt ---
            if "receipt_id" in offer_data:
                existing_offer.receipt_id = offer_data["receipt_id"]
            
            if "opportunity_score" in offer_data:
                existing_offer.opportunity_score = offer_data["opportunity_score"]

            if "is_vintage" in offer_data:
                existing_offer.is_vintage = offer_data["is_vintage"]
            if "condition" in offer_data:
                existing_offer.condition = offer_data["condition"]
            if "grading" in offer_data:
                existing_offer.grading = offer_data["grading"]
            if "image_url" in offer_data:
                existing_offer.image_url = offer_data["image_url"]
            
            self.db.add(existing_offer)
            if commit:
                self.db.commit()
                self.db.refresh(existing_offer)
            return existing_offer, alert_discount
        else:
            # Create new Offer
            new_offer = OfferModel(
                product_id=product.id,
                shop_name=offer_data["shop_name"],
                price=current_price,
                currency=offer_data.get("currency", "EUR"),
                url=target_url,
                is_available=offer_data.get("is_available", True),
                min_price=current_price,
                max_price=current_price,
                source_type=offer_data.get("source_type", "Retail"),
                receipt_id=offer_data.get("receipt_id"), # --- 3OX Audit ---
                opportunity_score=offer_data.get("opportunity_score", 0),
                is_vintage=offer_data.get("is_vintage", False),
                condition=offer_data.get("condition"),
                grading=offer_data.get("grading"),
                image_url=offer_data.get("image_url"),
                # Phase 39 Fields
                sale_type=offer_data.get("sale_type", "Retail"),
                expiry_at=offer_data.get("expiry_at"),
                bids_count=offer_data.get("bids_count", 0),
                time_left_raw=offer_data.get("time_left_raw"),
                # Phase 41: Market Intelligence
                first_seen_at=offer_data.get("first_seen_at", datetime.now(timezone.utc).replace(tzinfo=None)),
                sold_at=offer_data.get("sold_at"),
                is_sold=offer_data.get("is_sold", False),
                original_listing_date=offer_data.get("original_listing_date"),
                last_price_update=offer_data.get("last_price_update", datetime.now(timezone.utc).replace(tzinfo=None))
            )
            self.db.add(new_offer)
            self.db.flush() 
            
            # Initial History
            ph = PriceHistoryModel(offer_id=new_offer.id, price=current_price)
            self.db.add(ph)
            
            if commit:
                self.db.commit()
                self.db.refresh(new_offer)
            return new_offer, None

    def get_active_deals(self, min_discount: float = 0.20, max_original_price: float = None):
        """
        Find offers where current price is lower than max_price by at least min_discount.
        """
        from sqlalchemy import desc
        
        query = self.db.query(OfferModel).join(ProductModel).filter(
            OfferModel.is_available == True,
            OfferModel.max_price > 0,
            OfferModel.price < (OfferModel.max_price * (1 - min_discount))
        )
        
        if max_original_price is not None:
             query = query.filter(OfferModel.max_price <= max_original_price)
        
        offers = query.order_by(desc(OfferModel.last_seen)).all()
        
        deduped = {}
        for o in offers:
            key = (o.product_id, o.shop_name)
            if key not in deduped:
                discount = 1 - (o.price / o.max_price)
                deduped[key] = (o.product, o, discount)
        
        results = list(deduped.values())
        results.sort(key=lambda x: x[2], reverse=True)
        return results

    # --- Purgatorio & Audit Methods ---
    def get_pending_matches(self) -> List[PendingMatchModel]:
        return self.db.query(PendingMatchModel).all()

    def add_to_history(self, action_type: str, offer_url: str, product_name: str, shop_name: str, price: float, details: str = None):
        history = OfferHistoryModel(
            action_type=action_type,
            offer_url=offer_url,
            product_name=product_name,
            shop_name=shop_name,
            price=price,
            details=details
        )
        self.db.add(history)
        self.db.commit()
