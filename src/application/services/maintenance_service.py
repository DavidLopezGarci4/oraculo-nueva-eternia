import logging
import statistics
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Dict, Any

from loguru import logger

from src.domain.models import (
    ProductModel,
    OfferModel,
    PriceHistoryModel,
    ProductMonthlyStatsModel,
    ScraperExecutionLogModel,
    BlackcludedItemModel,
)
from src.application.services.historical_valuation_service import (
    QUARTERLY_SOURCE_TYPE,
    apply_computed_metrics_to_product,
    compute_product_historical_metrics,
    compute_quarterly_snapshots_for_product,
    encode_quarter_month,
    quarter_from_month,
)


class MaintenanceService:
    @staticmethod
    def compact_database(db) -> Dict[str, Any]:
        """
        Orquesta el mantenimiento FinOps de la base de datos (Ventana Hot = 6 meses / 180 días):
        1. Consolida el historial detallado de price_history en product_monthly_stats (mensual 1..12 y fotos trimestrales Quarterly-Weighted 101..104).
        2. Preserva intactas las ofertas con link activo (is_available=True) y su historial para mantener accesibilidad y trazabilidad.
        3. Conserva durante 6 meses (180 días) el historial granular de ofertas inactivas para alimentar las curvas de 1M, 3M y 6M.
        4. Sella fotos trimestrales ponderadas y actualiza avg_market_price / p25_price / market_momentum antes de purgar > 180 días.
        5. Purga el historial detallado (> 180 días) de ofertas inactivas y elimina las ofertas inactivas obsoletas (> 180 días).
        6. Trunca logs extensos de scrapers antiguos (> 15 días) y exclusiones antiguas (> 90 días).

        Optimizado en lotes (O(1) consultas SQL e I/O de disco) sin N+1 por producto u oferta.
        """
        logger.info("🧹 Iniciando proceso de compactación y mantenimiento de base de datos...")

        stats = {
            "products_processed": 0,
            "monthly_stats_saved": 0,
            "quarterly_snapshots_saved": 0,
            "offers_purged": 0,
            "price_history_purged": 0,
            "logs_truncated": 0,
            "blacklist_purged": 0,
        }

        try:
            # 1. Cargar todos los productos en 1 sola consulta
            products = db.query(ProductModel).all()
            stats["products_processed"] = len(products)

            now = datetime.now(timezone.utc)
            history_cutoff = now - timedelta(days=180)
            history_cutoff_naive = history_cutoff.replace(tzinfo=None)
            current_yq = (now.year, quarter_from_month(now.month))

            # 2. Cargar todo el historial de precios vinculado a productos en 1 sola consulta
            all_price_rows = (
                db.query(
                    OfferModel.product_id,
                    PriceHistoryModel.offer_id,
                    PriceHistoryModel.price,
                    PriceHistoryModel.recorded_at,
                    OfferModel.source_type,
                    OfferModel.is_sold,
                )
                .join(OfferModel, PriceHistoryModel.offer_id == OfferModel.id)
                .filter(OfferModel.product_id.isnot(None))
                .all()
            )

            grouped_prices: dict[tuple[int, int, int, str], list[float]] = {}
            raw_history_by_pid: dict[int, list[tuple]] = defaultdict(list)
            for prod_id, offer_id, price_val, recorded_at, source_type, is_sold in all_price_rows:
                if not recorded_at or prod_id is None:
                    continue
                if recorded_at.tzinfo is None:
                    recorded_at = recorded_at.replace(tzinfo=timezone.utc)
                key = (prod_id, recorded_at.year, recorded_at.month, source_type or "Retail")
                grouped_prices.setdefault(key, []).append(float(price_val))
                raw_history_by_pid[prod_id].append(
                    (offer_id, float(price_val), recorded_at, source_type or "Retail", bool(is_sold))
                )

            # 3. Pre-cargar estadísticas mensuales/trimestrales existentes y todas las ofertas vinculadas en 2 consultas
            existing_stats_rows = db.query(ProductMonthlyStatsModel).all()
            existing_stats_map: dict[tuple[int, int, int, str], ProductMonthlyStatsModel] = {}
            stats_by_pid: dict[int, list[ProductMonthlyStatsModel]] = defaultdict(list)
            for s in existing_stats_rows:
                existing_stats_map[(s.product_id, s.year, s.month, s.source_type)] = s
                stats_by_pid[s.product_id].append(s)

            all_linked_offers = (
                db.query(OfferModel)
                .filter(OfferModel.product_id.isnot(None))
                .all()
            )
            offers_by_pid: dict[int, list[OfferModel]] = defaultdict(list)
            inactive_offers: list[OfferModel] = []
            for off in all_linked_offers:
                offers_by_pid[off.product_id].append(off)
                if not off.is_available:
                    inactive_offers.append(off)

            # 3a. Consolidación mensual (meses 1..12) preservando contrato exacto de histórico granular
            for (prod_id, year, month, source_type), price_list in grouped_prices.items():
                if not price_list:
                    continue

                count = len(price_list)
                avg_p = float(statistics.mean(price_list))
                median_p = float(statistics.median(price_list))
                min_p = float(min(price_list))
                max_p = float(max(price_list))

                if count >= 2:
                    try:
                        std_dev = float(statistics.stdev(price_list))
                    except Exception:
                        std_dev = 0.0
                    try:
                        q = statistics.quantiles(price_list, n=4)
                        p25 = float(q[0])
                        p75 = float(q[2])
                    except Exception:
                        p25 = avg_p
                        p75 = avg_p
                else:
                    std_dev = 0.0
                    p25 = price_list[0]
                    p75 = price_list[0]

                stat_key = (prod_id, year, month, source_type)
                stat_record = existing_stats_map.get(stat_key)
                if not stat_record:
                    stat_record = ProductMonthlyStatsModel(
                        product_id=prod_id,
                        year=year,
                        month=month,
                        source_type=source_type,
                    )
                    db.add(stat_record)
                    existing_stats_map[stat_key] = stat_record
                    stats_by_pid[prod_id].append(stat_record)
                else:
                    existing_count = stat_record.offers_count or 0
                    if count < existing_count:
                        continue

                stat_record.avg_price = avg_p
                stat_record.median_price = median_p
                stat_record.min_price = min_p
                stat_record.max_price = max_p
                stat_record.std_dev_price = std_dev
                stat_record.p25_price = p25
                stat_record.p75_price = p75
                stat_record.offers_count = count
                stat_record.updated_at = now

                stats["monthly_stats_saved"] += 1

            # 3b. Sellar fotos trimestrales ponderadas ("Quarterly-Weighted", mes 101..104, incl. arrastre en vacíos) ANTES de purgar
            for prod in products:
                pid = prod.id
                q_snapshots = compute_quarterly_snapshots_for_product(
                    raw_history_by_pid.get(pid, []),
                    offers_by_pid.get(pid, []),
                    stats_by_pid.get(pid, []),
                    now=now,
                )
                for (yr, q_num), snap in q_snapshots.items():
                    if snap.get("avg_price", 0.0) <= 0:
                        continue
                    q_month = encode_quarter_month(q_num)
                    q_key = (pid, yr, q_month, QUARTERLY_SOURCE_TYPE)
                    q_record = existing_stats_map.get(q_key)
                    new_cnt = int(snap.get("offers_count") or 0)
                    if not q_record:
                        q_record = ProductMonthlyStatsModel(
                            product_id=pid,
                            year=yr,
                            month=q_month,
                            source_type=QUARTERLY_SOURCE_TYPE,
                        )
                        db.add(q_record)
                        existing_stats_map[q_key] = q_record
                        stats_by_pid[pid].append(q_record)
                    else:
                        existing_cnt = int(q_record.offers_count or 0)
                        if (yr, q_num) < current_yq and existing_cnt > 0 and new_cnt < existing_cnt:
                            continue

                    q_record.avg_price = snap["avg_price"]
                    q_record.median_price = snap["median_price"]
                    q_record.min_price = snap["min_price"]
                    q_record.max_price = snap["max_price"]
                    q_record.std_dev_price = snap["std_dev_price"]
                    q_record.p25_price = snap["p25_price"]
                    q_record.p75_price = snap["p75_price"]
                    q_record.offers_count = new_cnt
                    q_record.updated_at = now
                    stats["quarterly_snapshots_saved"] += 1

            # 4. Purga por lotes de ofertas inactivas e historial (> 6 meses)
            inactive_offer_ids = [o.id for o in inactive_offers]
            offers_to_delete_set: set[int] = set()

            if inactive_offer_ids:
                # Borrar historial antiguo en lotes de 500 IDs para compatibilidad SQLite/Postgres
                chunk_size = 500
                for i in range(0, len(inactive_offer_ids), chunk_size):
                    chunk = inactive_offer_ids[i : i + chunk_size]
                    deleted_history_count = (
                        db.query(PriceHistoryModel)
                        .filter(
                            PriceHistoryModel.offer_id.in_(chunk),
                            PriceHistoryModel.recorded_at < history_cutoff_naive,
                        )
                        .delete(synchronize_session=False)
                    )
                    stats["price_history_purged"] += deleted_history_count

                db.flush()

                # Identificar ofertas inactivas antiguas (> 180 días)
                old_inactive_offers = []
                for off in inactive_offers:
                    ref_date = off.last_seen or off.first_seen_at
                    if ref_date is not None and ref_date.tzinfo is None:
                        ref_date = ref_date.replace(tzinfo=timezone.utc)
                    if (ref_date is None) or (ref_date < history_cutoff):
                        old_inactive_offers.append(off)

                if old_inactive_offers:
                    old_inactive_ids = [o.id for o in old_inactive_offers]
                    offers_with_remaining_history: set[int] = set()
                    for i in range(0, len(old_inactive_ids), chunk_size):
                        chunk = old_inactive_ids[i : i + chunk_size]
                        rows = (
                            db.query(PriceHistoryModel.offer_id)
                            .filter(PriceHistoryModel.offer_id.in_(chunk))
                            .distinct()
                            .all()
                        )
                        offers_with_remaining_history.update(r[0] for r in rows)

                    offers_to_delete_ids = [
                        off.id
                        for off in old_inactive_offers
                        if off.id not in offers_with_remaining_history
                    ]
                    offers_to_delete_set = set(offers_to_delete_ids)
                    for i in range(0, len(offers_to_delete_ids), chunk_size):
                        chunk = offers_to_delete_ids[i : i + chunk_size]
                        deleted_offers = (
                            db.query(OfferModel)
                            .filter(OfferModel.id.in_(chunk))
                            .delete(synchronize_session=False)
                        )
                        stats["offers_purged"] += deleted_offers

            # 4b. Actualizar valoración histórica ponderada persistida en cada ProductModel (0 queries adicionales)
            for prod in products:
                pid = prod.id
                surviving_offers = [
                    o for o in offers_by_pid.get(pid, [])
                    if o.id not in offers_to_delete_set
                ]
                surviving_history = [
                    row for row in raw_history_by_pid.get(pid, [])
                    if row[0] not in offers_to_delete_set
                ]
                if not surviving_offers and not stats_by_pid.get(pid) and not (prod.avg_market_price or 0.0) and not (prod.avg_p2p_price_us or 0.0):
                    continue
                metrics = compute_product_historical_metrics(
                    prod,
                    surviving_offers,
                    stats_by_pid.get(pid, []),
                    raw_history_rows=surviving_history,
                    now=now,
                )
                apply_computed_metrics_to_product(prod, metrics)

            # 5. Truncar logs de scrapers antiguos (> 15 días)
            logs_cutoff = now - timedelta(days=15)
            logs_to_truncate = (
                db.query(ScraperExecutionLogModel)
                .filter(
                    ScraperExecutionLogModel.start_time < logs_cutoff,
                    ScraperExecutionLogModel.logs != None,
                    ScraperExecutionLogModel.logs != "Logs consolidados y purgados por mantenimiento FinOps.",
                )
                .all()
            )

            for log_record in logs_to_truncate:
                log_record.logs = "Logs consolidados y purgados por mantenimiento FinOps."
                stats["logs_truncated"] += 1

            # 6. Limpiar lista negra antigua (> 90 días)
            blacklist_cutoff = now - timedelta(days=90)
            deleted_blacklist_count = (
                db.query(BlackcludedItemModel)
                .filter(BlackcludedItemModel.created_at < blacklist_cutoff)
                .delete(synchronize_session=False)
            )
            stats["blacklist_purged"] += deleted_blacklist_count

            db.commit()

            try:
                from src.application.services.market_analytics_service import MarketAnalyticsService
                MarketAnalyticsService.invalidate_market_index_cache()
            except Exception:
                pass

            logger.info("✅ Compactación y mantenimiento de base de datos completados con éxito.")
            logger.info(f"Resumen de Optimización: {stats}")
            return stats

        except Exception as e:
            db.rollback()
            logger.error(f"❌ Error durante el mantenimiento de base de datos: {e}")
            raise e

    @staticmethod
    def reconcile_historical_valuations(db) -> Dict[str, Any]:
        """
        Reconciliación idempotente O(1) de valoraciones 100% europeas y fotos trimestrales
        continuas (con arrastre de última foto en trimestres vacíos), sin purgar ni
        modificar ofertas ni esquema (cero DDL).
        """
        now = datetime.now(timezone.utc)
        current_yq = (now.year, quarter_from_month(now.month))
        products = db.query(ProductModel).all()

        all_price_rows = (
            db.query(
                OfferModel.product_id,
                PriceHistoryModel.offer_id,
                PriceHistoryModel.price,
                PriceHistoryModel.recorded_at,
                OfferModel.source_type,
                OfferModel.is_sold,
            )
            .join(OfferModel, PriceHistoryModel.offer_id == OfferModel.id)
            .filter(OfferModel.product_id.isnot(None))
            .all()
        )
        raw_history_by_pid: dict[int, list[tuple]] = defaultdict(list)
        for prod_id, offer_id, price_val, recorded_at, source_type, is_sold in all_price_rows:
            if not recorded_at or prod_id is None:
                continue
            if recorded_at.tzinfo is None:
                recorded_at = recorded_at.replace(tzinfo=timezone.utc)
            raw_history_by_pid[prod_id].append(
                (offer_id, float(price_val), recorded_at, source_type or "Retail", bool(is_sold))
            )

        existing_stats_rows = db.query(ProductMonthlyStatsModel).all()
        existing_stats_map: dict[tuple[int, int, int, str], ProductMonthlyStatsModel] = {}
        stats_by_pid: dict[int, list[ProductMonthlyStatsModel]] = defaultdict(list)
        for s in existing_stats_rows:
            existing_stats_map[(s.product_id, s.year, s.month, s.source_type)] = s
            stats_by_pid[s.product_id].append(s)

        all_linked_offers = (
            db.query(OfferModel)
            .filter(OfferModel.product_id.isnot(None))
            .all()
        )
        offers_by_pid: dict[int, list[OfferModel]] = defaultdict(list)
        for off in all_linked_offers:
            offers_by_pid[off.product_id].append(off)

        snapshots_saved = 0
        products_updated = 0

        for prod in products:
            pid = prod.id
            p_hist = raw_history_by_pid.get(pid, [])
            p_offers = offers_by_pid.get(pid, [])
            p_stats = stats_by_pid.get(pid, [])
            if not p_offers and not p_stats and not (prod.avg_market_price or 0.0) and not (prod.avg_p2p_price_us or 0.0):
                continue

            q_snapshots = compute_quarterly_snapshots_for_product(
                p_hist, p_offers, p_stats, now=now
            )
            for (yr, q_num), snap in q_snapshots.items():
                if snap.get("avg_price", 0.0) <= 0:
                    continue
                q_month = encode_quarter_month(q_num)
                q_key = (pid, yr, q_month, QUARTERLY_SOURCE_TYPE)
                q_record = existing_stats_map.get(q_key)
                new_cnt = int(snap.get("offers_count") or 0)
                if not q_record:
                    q_record = ProductMonthlyStatsModel(
                        product_id=pid,
                        year=yr,
                        month=q_month,
                        source_type=QUARTERLY_SOURCE_TYPE,
                    )
                    db.add(q_record)
                    existing_stats_map[q_key] = q_record
                    p_stats.append(q_record)
                else:
                    existing_cnt = int(q_record.offers_count or 0)
                    if (yr, q_num) < current_yq and existing_cnt > 0 and new_cnt < existing_cnt:
                        continue

                q_record.avg_price = snap["avg_price"]
                q_record.median_price = snap["median_price"]
                q_record.min_price = snap["min_price"]
                q_record.max_price = snap["max_price"]
                q_record.std_dev_price = snap["std_dev_price"]
                q_record.p25_price = snap["p25_price"]
                q_record.p75_price = snap["p75_price"]
                q_record.offers_count = new_cnt
                q_record.updated_at = now
                snapshots_saved += 1

            metrics = compute_product_historical_metrics(
                prod, p_offers, p_stats, raw_history_rows=p_hist, now=now
            )
            apply_computed_metrics_to_product(prod, metrics)
            products_updated += 1

        db.commit()
        try:
            from src.application.services.market_analytics_service import MarketAnalyticsService
            MarketAnalyticsService.invalidate_market_index_cache()
        except Exception:
            pass

        return {
            "products_updated": products_updated,
            "quarterly_snapshots_saved": snapshots_saved,
        }
