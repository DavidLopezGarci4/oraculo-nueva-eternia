
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import statistics
from typing import List, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import func
from src.domain.models import OfferModel, PriceHistoryModel, ProductModel, ProductMonthlyStatsModel
from src.application.services.historical_valuation_service import (
    ensure_utc,
    is_quarterly_stat_row,
)


class MarketIntelligenceService:
    def __init__(self, db: Session):
        self.db = db

    def get_monthly_price_evolution(self, product_id: int) -> Dict[str, List[Dict[str, Any]]]:
        """
        Calcula la evolución mensual del precio medio ponderado para un producto,
        segregando por Retail y P2P, combinando histórico compactado (> 6M) con
        historial granular reciente deduplicado por oferta (`1 oferta = 1 voto/mes`).
        """
        now = datetime.now(timezone.utc)
        current_month_key = f"{now.year}-{now.month:02d}"

        results = {
            "Retail": [],
            "Peer-to-Peer": []
        }

        monthly_stats = (
            self.db.query(ProductMonthlyStatsModel)
            .filter(
                ProductMonthlyStatsModel.product_id == product_id,
                ProductMonthlyStatsModel.month <= 12,
            )
            .order_by(ProductMonthlyStatsModel.year.asc(), ProductMonthlyStatsModel.month.asc())
            .all()
        )
        monthly_by_source: Dict[str, Dict[tuple, float]] = defaultdict(dict)
        for ms in monthly_stats:
            if not ms.year or not ms.month or ms.month < 1 or ms.month > 12:
                continue
            src = ms.source_type or "Retail"
            rep_p = float(ms.median_price or ms.avg_price or 0.0)
            if rep_p > 0:
                monthly_by_source[src][(int(ms.year), int(ms.month))] = round(rep_p, 2)

        for source_type in ["Retail", "Peer-to-Peer"]:
            rows = (
                self.db.query(
                    PriceHistoryModel.offer_id,
                    PriceHistoryModel.price,
                    PriceHistoryModel.recorded_at,
                )
                .join(OfferModel, PriceHistoryModel.offer_id == OfferModel.id)
                .filter(
                    OfferModel.product_id == product_id,
                    OfferModel.source_type == source_type,
                    PriceHistoryModel.price > 0,
                )
                .order_by(PriceHistoryModel.recorded_at.asc())
                .all()
            )

            # Deduplicar por (año, mes, offer_id) antes de promediar el mes
            per_month_offer: Dict[tuple, Dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
            for offer_id, price_val, rec_at in rows:
                dt_utc = ensure_utc(rec_at)
                if dt_utc is None or price_val is None or float(price_val) <= 0:
                    continue
                per_month_offer[(dt_utc.year, dt_utc.month)][offer_id].append(float(price_val))

            combined_months: Dict[tuple, float] = dict(monthly_by_source.get(source_type, {}))
            for ym, offer_prices in per_month_offer.items():
                offer_medians = [float(statistics.median(plist)) for plist in offer_prices.values() if plist]
                if offer_medians:
                    combined_months[ym] = round(float(statistics.mean(offer_medians)), 2)

            for (yr, mo) in sorted(combined_months.keys()):
                results[source_type].append({
                    "date": f"{yr}-{mo:02d}",
                    "avg_price": combined_months[(yr, mo)],
                })

            # FALLBACK: Si no hay historial, usamos el precio medio actual de las ofertas activas
            if not results[source_type]:
                current_avg = self.db.query(func.avg(OfferModel.price)).filter(
                    OfferModel.product_id == product_id,
                    OfferModel.source_type == source_type,
                    OfferModel.is_available == True
                ).scalar()

                if current_avg:
                    results[source_type].append({
                        "date": current_month_key,
                        "avg_price": round(float(current_avg), 2)
                    })

        return results

    def calculate_ideal_bid(self, product_id: int) -> Dict[str, Any]:
        """
        Calcula el precio idóneo (Guía de Compra P25) priorizando:
        1. Transacciones P2P vendidas reales.
        2. Percentil 25 de ofertas P2P activas.
        3. Memoria histórica ponderada de fotos trimestrales (`Quarterly-Weighted` / `p25_price`),
           evitando colapsar al PVP de salida si existió mercado histórico.
        4. Último recurso: precio de lanzamiento (`retail_price`).
        """
        # 1. Intentamos obtener precios de items VENDIDOS (Realidad de mercado)
        sold_prices = self.db.query(OfferModel.price).filter(
            OfferModel.product_id == product_id,
            OfferModel.source_type == "Peer-to-Peer",
            OfferModel.is_sold == True
        ).all()

        prices = [float(p[0]) for p in sold_prices if p[0] and p[0] > 0]
        confidence = "high" if len(prices) > 5 else "medium"
        reason = "Basado en transacciones reales (P2P Sold)"

        if not prices:
            # 2. Percentil 25 de items P2P ACTIVOS
            active_prices = self.db.query(OfferModel.price).filter(
                OfferModel.product_id == product_id,
                OfferModel.source_type == "Peer-to-Peer",
                OfferModel.is_available == True
            ).all()
            prices = [float(p[0]) for p in active_prices if p[0] and p[0] > 0]
            confidence = "low"
            reason = "Basado en el percentil 25 de ofertas activas (Cálculo Táctico)"

        if prices:
            prices.sort()
            idx = int(len(prices) * 0.25)
            ideal = prices[idx]
            return {
                "ideal_bid": round(ideal, 2),
                "confidence": confidence,
                "avg_sold": round(sum(prices) / len(prices), 2),
                "total_samples": len(prices),
                "reason": reason
            }

        # 3. MEMORIA HISTÓRICA PONDERADA (Figuras escasas sin ofertas activas hoy)
        product = self.db.query(ProductModel).filter(ProductModel.id == product_id).first()
        stats_rows = (
            self.db.query(ProductMonthlyStatsModel)
            .filter(ProductMonthlyStatsModel.product_id == product_id)
            .order_by(ProductMonthlyStatsModel.year.desc(), ProductMonthlyStatsModel.month.desc())
            .all()
        )
        q_rows = [s for s in stats_rows if is_quarterly_stat_row(s) and (s.p25_price or s.avg_price)]
        fallback_rows = q_rows or [s for s in stats_rows if (s.p25_price or s.avg_price)]
        if fallback_rows:
            hist_p25 = [float(s.p25_price or s.avg_price) for s in fallback_rows if (s.p25_price or s.avg_price) > 0]
            hist_avg = [float(s.avg_price or s.median_price) for s in fallback_rows if (s.avg_price or s.median_price) > 0]
            if hist_p25:
                return {
                    "ideal_bid": round(hist_p25[0], 2),
                    "confidence": "historical",
                    "avg_sold": round(hist_avg[0], 2) if hist_avg else round(hist_p25[0], 2),
                    "total_samples": sum(max(1, int(s.offers_count or 1)) for s in fallback_rows),
                    "reason": "Guía de compra histórica ponderada (fotos trimestrales, sin ofertas activas hoy)",
                }

        if product and ((product.p25_price and product.p25_price > 0) or (product.avg_market_price and product.avg_market_price > 0)):
            guide_val = float(product.p25_price) if (product.p25_price and product.p25_price > 0) else round(float(product.avg_market_price) * 0.88, 2)
            return {
                "ideal_bid": round(guide_val, 2),
                "confidence": "historical",
                "avg_sold": round(float(product.avg_market_price or guide_val), 2),
                "total_samples": 1,
                "reason": "Guía de compra histórica conservada del precio medio ponderado",
            }

        # 4. ÚLTIMO RECURSO: Precio de lanzamiento o 0
        retail = float(product.retail_price or 0.0) if product else 0.0
        return {
            "ideal_bid": retail,
            "confidence": "minimum",
            "reason": "Sin datos de mercado previos. Se usa precio de venta sugerido (Retail)."
        }

    def get_market_summary(self, product_id: int) -> Dict[str, Any]:
        """
        Resumen ejecutivo para el dashboard de inteligencia.
        """
        product = self.db.query(ProductModel).filter(ProductModel.id == product_id).first()
        if not product:
            return {}
            
        evolution = self.get_monthly_price_evolution(product_id)
        bid_strategy = self.calculate_ideal_bid(product_id)
        
        # Segregated Market Lows
        retail_low = self.db.query(func.min(OfferModel.price)).filter(
            OfferModel.product_id == product_id,
            OfferModel.source_type == "Retail",
            OfferModel.is_available == True
        ).scalar()
        
        p2p_low = self.db.query(func.min(OfferModel.price)).filter(
            OfferModel.product_id == product_id,
            OfferModel.source_type == "Peer-to-Peer",
            OfferModel.is_available == True
        ).scalar()
        
        return {
            "product_name": product.name,
            "retail_price_official": product.retail_price,
            "evolution": evolution,
            "bid_strategy": bid_strategy,
            "current_retail_low": retail_low,
            "current_p2p_low": p2p_low,
            "popularity_score": product.popularity_score,
            "market_momentum": product.market_momentum,
            "asin": product.asin,
            "upc": product.upc,
            # Fallback for old UI
            "current_market_low": retail_low or p2p_low
        }

    def sync_product_statistics(self, product_id: int):
        """
        Calcula y persiste las estadísticas segregadas y la continuidad histórica en el ProductModel.
        """
        product = self.db.query(ProductModel).filter(ProductModel.id == product_id).first()
        if not product:
            return False

        from src.application.services.catalog_consolidation_service import sync_product_market_stats_in_session
        sync_product_market_stats_in_session(self.db, product)
        self.db.add(product)
        self.db.commit()
        return True
