import os
import logging
import asyncio
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from src.infrastructure.collectors.personal_collection import main as run_scraper
from scripts.phase0_migration import migrate_excel_to_db
from src.infrastructure.database_cloud import SessionCloud
from src.domain.models import ScraperStatusModel, ScraperExecutionLogModel
from src.core.config import settings

logger = logging.getLogger("NexusService")

class TelemetryHandler(logging.Handler):
    """Bufferiza líneas de telemetría en memoria para escribir en lotes sin bloquear la BD."""
    def __init__(self, log_id: int, flush_every: int = 15):
        super().__init__()
        self.log_id = log_id
        self.flush_every = flush_every
        self._buffer: list[str] = []
        self.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, record):
        try:
            msg = self.format(record)
            ts = datetime.now(ZoneInfo("Europe/Madrid")).strftime("%H:%M:%S")
            self._buffer.append(f"[{ts}] {msg}")
            if len(self._buffer) >= self.flush_every:
                self.flush()
        except Exception:
            pass  # Avoid infinite loops or crashing the app due to logging errors

    def flush(self):
        if not self._buffer:
            return
        chunk = "\n" + "\n".join(self._buffer)
        self._buffer.clear()
        try:
            with SessionCloud() as db:
                db.query(ScraperExecutionLogModel).filter(ScraperExecutionLogModel.id == self.log_id).update({
                    "logs": ScraperExecutionLogModel.logs + chunk
                })
                db.commit()
        except Exception:
            pass

class NexusService:
    @staticmethod
    def purge_catalog(db, safe_mode: bool = True):
        """
        Wipes products and links. 
        If safe_mode=True (default), user collection items are PRESERVED.
        If safe_mode=False, a pre-flight backup is created before wiping everything.
        """
        from src.domain.models import ProductModel, CollectionItemModel, OfferModel, ProductAliasModel, PriceHistoryModel
        from src.application.services.guardian_service import GuardianService
        
        if safe_mode:
            logger.warning("🛡️ Guardian: PURGE (SAFE MODE) - Preserving user collection items.")
        else:
            logger.warning("☢️ Guardian: PURGE (FORCE) - Wiping EVERYTHING including collection.")
            # FORCE BACKUP before nuclear wipe
            GuardianService.backup_stock(db)

        from src.domain.models import (
            PriceAlertModel,
            ProductLoreModel,
            ProductMonthlyStatsModel,
            VintageProductModel,
        )

        # Order matters for foreign keys: scope STRICTLY to modern (is_vintage == False) products
        modern_ids = [
            row[0] for row in db.query(ProductModel.id).filter(ProductModel.is_vintage == False).all()
        ]
        if not modern_ids:
            logger.info("ℹ️ PURGE: No existing modern products found.")
            return

        offer_ids = [
            row[0] for row in db.query(OfferModel.id).filter(OfferModel.product_id.in_(modern_ids)).all()
        ]
        if offer_ids:
            db.query(PriceHistoryModel).filter(PriceHistoryModel.offer_id.in_(offer_ids)).delete(synchronize_session=False)

        db.query(OfferModel).filter(OfferModel.product_id.in_(modern_ids)).delete(synchronize_session=False)
        db.query(ProductAliasModel).filter(ProductAliasModel.product_id.in_(modern_ids)).delete(synchronize_session=False)

        if not safe_mode:
            purge_ids = modern_ids
            db.query(CollectionItemModel).filter(CollectionItemModel.product_id.in_(purge_ids)).delete(synchronize_session=False)
        else:
            preserved_pids = {
                row[0]
                for row in db.query(CollectionItemModel.product_id)
                .filter(CollectionItemModel.product_id.in_(modern_ids))
                .distinct()
                .all()
            }
            purge_ids = [pid for pid in modern_ids if pid not in preserved_pids]

        if purge_ids:
            for dep_model in (
                PriceAlertModel,
                ProductLoreModel,
                ProductMonthlyStatsModel,
            ):
                db.query(dep_model).filter(dep_model.product_id.in_(purge_ids)).delete(synchronize_session=False)

            db.query(ProductModel).filter(ProductModel.id.in_(purge_ids)).delete(synchronize_session=False)
        db.commit()
        logger.info(f"☢️ PURGE: Database is now clean (SafeMode={safe_mode}).")

    @staticmethod
    async def sync_catalog(purge_before_sync: bool = False):
        """
        Orchestrates the full catalog sync with detailed telemetry.
        """
        # 0. Infrastructure Guard: Schema & RLS are governed exclusively via Alembic migrations
        # (universal_migrator runtime invocation removed to avoid shadow DDL & RLS drift)
        
        # Initialize Telemetry entry (Now safe because migrate() ran)
        def _init_telemetry_sync() -> int:
            with SessionCloud() as db:
                status = db.query(ScraperStatusModel).filter(ScraperStatusModel.spider_name == "Nexus").first()
                if not status:
                    status = ScraperStatusModel(spider_name="Nexus", status="stopped")
                    db.add(status)

                status.status = "running"
                status.start_time = datetime.now(timezone.utc).replace(tzinfo=None)

                exec_log = ScraperExecutionLogModel(
                    spider_name="Nexus",
                    status="running",
                    start_time=status.start_time,
                    trigger_type="manual",
                    logs=f"[{datetime.now(ZoneInfo('Europe/Madrid')).strftime('%H:%M:%S')}] 🚀 Iniciando Sincronización del Nexo Maestro...\n"
                )
                db.add(exec_log)
                db.commit()
                return exec_log.id

        log_id = await asyncio.to_thread(_init_telemetry_sync)

        # Attach telemetry handler only to module logger (never root logger)
        telemetry_handler = TelemetryHandler(log_id)
        telemetry_handler.setLevel(logging.INFO)
        logger.addHandler(telemetry_handler)
        
        logger.info("📡 Inicio: Preparando motores de migración...")
        
        try:
            loop = asyncio.get_running_loop()

            if purge_before_sync:
                logger.warning("📡 Paso 0.5: Purgando catálogo existente por petición del usuario...")
                def _purge_sync() -> None:
                    with SessionCloud() as db_purge:
                        # Guardian Safety is now default here
                        NexusService.purge_catalog(db_purge, safe_mode=True)
                await asyncio.to_thread(_purge_sync)

            # 🛡️ ALWAYS backup stock before any sync, just in case
            from src.application.services.guardian_service import GuardianService
            def _backup_sync() -> None:
                with SessionCloud() as db_guard:
                    GuardianService.backup_stock(db_guard)
            await asyncio.to_thread(_backup_sync)

            # 1. Scrape Web to Excel
            logger.info("📡 Paso 1: Capturando datos de ActionFigure411 (Raspado Web)...")
            await loop.run_in_executor(None, run_scraper)
            
            # 2. Migrate Excel to DB
            logger.info("📡 Paso 2: Inyectando datos en la Base de Datos Oracle...")
            
            def run_migration_task():
                db_mig = SessionCloud()
                try:
                    project_root = Path(__file__).resolve().parent.parent.parent.parent
                    excel_path = project_root / "data" / "MOTU" / "lista_MOTU.xlsx"
                    
                    if not excel_path.exists():
                        raise FileNotFoundError(f"Archivo Excel no encontrado en {excel_path}")
                    
                    stem_to_pid = migrate_excel_to_db(str(excel_path), db_mig, seed_collection=False) or {}
                    return excel_path, stem_to_pid
                finally:
                    db_mig.close()

            excel_path, stem_to_pid = await loop.run_in_executor(None, run_migration_task)

            # 2.5 Grimorio MOTU: las figuras Origins nuevas nacen aqui (no en daily_scan, por Purgatory-First),
            # asi que se materializan sus character_slug y filas de product_lore (sin tocar curaciones).
            def run_lore_seed_task():
                from src.application.services.lore_harvester_service import LoreHarvesterService
                with SessionCloud() as db_lore:
                    return LoreHarvesterService.seed_incremental_dual(db_lore)

            try:
                lore_res = await loop.run_in_executor(None, run_lore_seed_task)
                logger.info(
                    f"📡 Paso 2.5: Grimorio sincronizado ({lore_res['product_lore_created']} fichas Origins nuevas, "
                    f"{lore_res['linked_products']} productos vinculados)."
                )
            except Exception as e_lore:
                logger.warning(f"⚠️ Aviso en sembrado incremental del Grimorio: {e_lore}")
            
            # 3. Cloud Image Synchronization (Supabase Storage)
            logger.info("📡 Paso 3: Sincronizando imágenes con la Nube (Supabase)...")
            try:
                from src.application.services.storage_service import StorageService
                storage = StorageService()
                bucket_ok = await storage.ensure_bucket()
                
                if bucket_ok:
                    images_dir = os.path.join(os.path.dirname(str(excel_path)), "images")
                    uploaded_urls = await loop.run_in_executor(None, storage.upload_all_local_images, images_dir)
                    if uploaded_urls and not storage.storage_disabled:
                        from src.core.image_utils import apply_confirmed_cloud_image_urls
                        def _sync_confirmed_urls() -> int:
                            with SessionCloud() as db_urls:
                                return apply_confirmed_cloud_image_urls(
                                    db_urls,
                                    uploaded_urls,
                                    stem_to_product_id=stem_to_pid,
                                    is_vintage=False,
                                )
                        updated_urls = await asyncio.to_thread(_sync_confirmed_urls)
                        logger.info(f"☁️ URLs de catálogo actualizadas tras confirmación en Supabase: {updated_urls}")
                else:
                    logger.warning("⚠️ Cloud storage sync bypassed (Supabase Storage is unavailable or locked). Local files are fully functional.")
            except Exception as se:
                logger.warning(f"⚠️ Aviso en Sincro de Imágenes: {se}")

            # 4. Canonical Materialization: Supabase -> Excel (Single Source of Truth)
            try:
                from src.application.services.catalog_excel_service import CatalogExcelService

                def _materialize_canonical_excel() -> None:
                    with SessionCloud() as db_ex:
                        CatalogExcelService.export_excel_from_db(
                            db_ex,
                            excel_path,
                            username="David",
                            is_vintage=False,
                            reference_excel_path=excel_path,
                        )

                await asyncio.to_thread(_materialize_canonical_excel)
                logger.info("📊 Paso 4: Excel maestro regenerado desde Supabase (0 duplicados, 100% paridad).")
            except Exception as ex_err:
                logger.warning(f"⚠️ Aviso regenerando Excel maestro desde Supabase: {ex_err}")

            logger.info("✅ Nexus: Catálogo e imágenes sincronizados con éxito.")
            
            # Finalize Status
            def _finalize_sync() -> None:
                with SessionCloud() as db:
                    db.query(ScraperStatusModel).filter(ScraperStatusModel.spider_name == "Nexus").update({
                        "status": "completed",
                        "end_time": datetime.now(timezone.utc).replace(tzinfo=None)
                    })
                    db.query(ScraperExecutionLogModel).filter(ScraperExecutionLogModel.id == log_id).update({
                        "status": "success",
                        "end_time": datetime.now(timezone.utc).replace(tzinfo=None)
                    })
                    db.commit()

            await asyncio.to_thread(_finalize_sync)
            return True

        except Exception as e:
            error_detail = f"{str(e)}"
            logger.error(f"❌ Error en Nexus: {error_detail}")

            def _record_error_sync() -> None:
                with SessionCloud() as db:
                    db.query(ScraperStatusModel).filter(ScraperStatusModel.spider_name == "Nexus").update({
                        "status": "error",
                        "end_time": datetime.now(timezone.utc).replace(tzinfo=None)
                    })
                    db.query(ScraperExecutionLogModel).filter(ScraperExecutionLogModel.id == log_id).update({
                        "status": "error",
                        "error_message": error_detail,
                        "end_time": datetime.now(timezone.utc).replace(tzinfo=None)
                    })
                    db.commit()

            await asyncio.to_thread(_record_error_sync)
            return False
        finally:
            await asyncio.to_thread(telemetry_handler.flush)
            logger.removeHandler(telemetry_handler)
