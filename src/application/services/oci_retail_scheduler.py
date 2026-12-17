"""
OCI Retail Scheduler (Paso 1):
Ejecución pasiva 1x/día para tiendas minoristas accesibles desde la IP de OCI
que sufren bloqueos Cloudflare en runners de GitHub Actions (p.ej. Fantasia Personajes).
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from loguru import logger
from sqlalchemy import desc

from src.core.config import settings
from src.domain.models import ScraperExecutionLogModel, ScraperStatusModel
from src.infrastructure.database_cloud import SessionCloud

FANTASIA_SPIDER_NAME = "Fantasia Personajes"


class OciRetailSchedulerService:
    """
    Planificador autónomo ligero dentro de FastAPI para ejecutar `Fantasia Personajes`
    una vez cada 24h en producción (`ENV=production`) evitando solapamientos con el Daily Scan
    y respetando un enfriamiento mínimo tras reinicios del contenedor.
    """

    _instance = None

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        self.is_running: bool = False
        self.current_task: Optional[asyncio.Task] = None
        self.last_run: Optional[datetime] = None
        self.next_run_eta: Optional[datetime] = None
        self.last_stats: Optional[Dict[str, Any]] = None

    @staticmethod
    def should_activate() -> bool:
        """Solo se activa automáticamente en producción salvo force explícito."""
        if not getattr(settings, "OCI_FANTASIA_SCHEDULER_ENABLED", True):
            return False
        if getattr(settings, "OCI_FANTASIA_SCHEDULER_FORCE", False):
            return True
        return (getattr(settings, "ENV", "") or "").strip().lower() == "production"

    def start(self) -> None:
        if self.is_running and self.current_task and not self.current_task.done():
            logger.info("🛒 OciRetailScheduler: Ya se encuentra en ejecución.")
            return
        self.is_running = True
        self.current_task = asyncio.create_task(self._scheduler_loop())
        logger.info("🛒 OciRetailScheduler: Planificador diario OCI para Fantasia Personajes INICIADO.")

    def stop(self) -> None:
        self.is_running = False
        if self.current_task:
            self.current_task.cancel()
            self.current_task = None
        self.next_run_eta = None
        logger.info("🛒 OciRetailScheduler: Planificador diario OCI DETENIDO.")

    def get_status(self) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        mins_remaining = 0
        if self.next_run_eta and self.next_run_eta > now:
            mins_remaining = max(1, int((self.next_run_eta - now).total_seconds() / 60))
        return {
            "is_running": self.is_running,
            "should_activate": self.should_activate(),
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "next_run_eta": self.next_run_eta.isoformat() if self.next_run_eta else None,
            "next_run_in_minutes": mins_remaining,
            "last_stats": self.last_stats,
        }

    @staticmethod
    def _is_daily_scan_blackout(dt: datetime) -> bool:
        """
        Ventanas de exclusión alrededor del Daily Scan de GitHub Actions:
        - 01:50 - 02:35 UTC
        - 14:20 - 15:05 UTC
        """
        hour = dt.hour
        minute = dt.minute
        if (hour == 1 and minute >= 50) or (hour == 2 and minute <= 35):
            return True
        if (hour == 14 and minute >= 20) or (hour == 15 and minute <= 5):
            return True
        return False

    @staticmethod
    def _hours_since_last_success_sync() -> Optional[float]:
        """Devuelve horas transcurridas desde la última ejecución exitosa de Fantasia (>0 ítems)."""
        try:
            with SessionCloud() as db:
                row = (
                    db.query(ScraperExecutionLogModel.start_time)
                    .filter(
                        ScraperExecutionLogModel.spider_name == FANTASIA_SPIDER_NAME,
                        ScraperExecutionLogModel.status == "success",
                        ScraperExecutionLogModel.items_found > 0,
                    )
                    .order_by(desc(ScraperExecutionLogModel.start_time))
                    .first()
                )
                if not row or not row[0]:
                    return None
                last_dt = row[0]
                if last_dt.tzinfo is not None:
                    last_dt = last_dt.astimezone(timezone.utc).replace(tzinfo=None)
                now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
                elapsed = (now_naive - last_dt).total_seconds() / 3600.0
                return max(0.0, elapsed)
        except Exception as e:
            logger.warning(f"⚠️ OciRetailScheduler: No se pudo consultar última ejecución en BD: {e}")
            return None

    async def run_fantasia_once(self) -> Dict[str, Any]:
        """Ejecuta una incursión diaria de Fantasia Personajes sin bloquear el event loop."""
        from src.infrastructure.scrapers.fantasia_scraper import FantasiaScraper
        from src.infrastructure.scrapers.pipeline import ScrapingPipeline

        self.last_run = datetime.now(timezone.utc)
        start_naive = self.last_run.replace(tzinfo=None)
        log_lines: list[str] = [
            f"[{start_naive.strftime('%H:%M:%S')}] 🛒 [OCI Scheduler] Iniciando incursión diaria de {FANTASIA_SPIDER_NAME}..."
        ]

        def _append_log(msg: str) -> None:
            ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
            log_lines.append(f"[{ts}] {msg}")

        def _start_log_sync() -> Optional[int]:
            with SessionCloud() as db:
                st = (
                    db.query(ScraperStatusModel)
                    .filter(ScraperStatusModel.spider_name == FANTASIA_SPIDER_NAME)
                    .first()
                )
                if not st:
                    st = ScraperStatusModel(spider_name=FANTASIA_SPIDER_NAME)
                    db.add(st)
                st.status = "running"
                st.start_time = start_naive
                st.last_update = start_naive

                entry = ScraperExecutionLogModel(
                    spider_name=FANTASIA_SPIDER_NAME,
                    status="running",
                    start_time=start_naive,
                    trigger_type="oci_scheduled",
                    logs=log_lines[0],
                )
                db.add(entry)
                db.commit()
                db.refresh(entry)
                return entry.id

        log_id: Optional[int] = None
        try:
            log_id = await asyncio.to_thread(_start_log_sync)
        except Exception as e:
            logger.warning(f"⚠️ OciRetailScheduler: Error creando log inicial: {e}")

        scraper = FantasiaScraper()
        scraper.log_callback = _append_log

        offers = []
        new_items = 0
        error_msg: Optional[str] = None
        final_status = "success_empty"

        try:
            offers = await scraper.search("auto")
            is_blocked = bool(getattr(scraper, "blocked", False))

            if offers:
                def _persist_sync() -> int:
                    pipeline = ScrapingPipeline([])
                    pipeline.log_callback = _append_log
                    return (
                        pipeline.update_database(
                            offers,
                            shop_names=[FANTASIA_SPIDER_NAME],
                            allow_deactivation=(not is_blocked),
                        )
                        or 0
                    )

                new_items = await asyncio.to_thread(_persist_sync)
                final_status = "success"
                _append_log(
                    f"✅ [OCI Scheduler] Completado: {len(offers)} ofertas encontradas, {new_items} nuevas en Purgatorio."
                )
            elif is_blocked:
                final_status = "blocked"
                _append_log("🛡️ [OCI Scheduler] Fantasia Personajes bloqueada. Ofertas activas preservadas.")
            else:
                final_status = "success_empty"
                _append_log("⚪ [OCI Scheduler] Incursión finalizada con 0 ofertas.")
        except Exception as e:
            final_status = "error"
            error_msg = str(e)[:500]
            _append_log(f"❌ [OCI Scheduler] Error en incursión: {error_msg}")
            logger.error(f"❌ OciRetailScheduler ({FANTASIA_SPIDER_NAME}): {e}")

        end_naive = datetime.now(timezone.utc).replace(tzinfo=None)

        def _finish_log_sync() -> None:
            with SessionCloud() as db:
                st = (
                    db.query(ScraperStatusModel)
                    .filter(ScraperStatusModel.spider_name == FANTASIA_SPIDER_NAME)
                    .first()
                )
                if st:
                    if final_status == "blocked":
                        st.status = "blocked"
                    elif final_status == "error":
                        st.status = f"error: {error_msg}"
                    else:
                        st.status = "completed"
                    st.items_scraped = len(offers)
                    st.end_time = end_naive
                    st.last_update = end_naive

                if log_id is not None:
                    entry = (
                        db.query(ScraperExecutionLogModel)
                        .filter(ScraperExecutionLogModel.id == log_id)
                        .first()
                    )
                    if entry:
                        entry.status = final_status
                        entry.items_found = len(offers)
                        entry.new_items = new_items
                        entry.errors = 1 if final_status == "error" else 0
                        entry.error_message = error_msg
                        entry.end_time = end_naive
                        entry.logs = "\n".join(log_lines[-200:])
                db.commit()

        try:
            await asyncio.to_thread(_finish_log_sync)
        except Exception as e:
            logger.warning(f"⚠️ OciRetailScheduler: Error guardando cierre en BD: {e}")

        summary = {
            "spider_name": FANTASIA_SPIDER_NAME,
            "status": final_status,
            "items_found": len(offers),
            "new_items": new_items,
        }
        self.last_stats = summary
        return summary

    async def _scheduler_loop(self) -> None:
        logger.info("🛒 OciRetailScheduler: Esperando 180s de estabilización tras el arranque...")
        try:
            await asyncio.sleep(180)
            while self.is_running:
                try:
                    interval_hours = max(1, int(getattr(settings, "OCI_FANTASIA_INTERVAL_HOURS", 24)))
                    cooldown_hours = max(0, int(getattr(settings, "OCI_FANTASIA_MIN_COOLDOWN_HOURS", 20)))

                    elapsed = await asyncio.to_thread(self._hours_since_last_success_sync)
                    if elapsed is not None and elapsed < cooldown_hours:
                        remaining_hours = max(0.25, interval_hours - elapsed)
                        jitter_secs = random.randint(0, 15 * 60)
                        wait_secs = int(remaining_hours * 3600) + jitter_secs
                        self.next_run_eta = datetime.now(timezone.utc) + timedelta(seconds=wait_secs)
                        logger.info(
                            f"🛒 OciRetailScheduler: Última ejecución exitosa hace {elapsed:.1f}h (< {cooldown_hours}h). "
                            f"Próxima incursión en {wait_secs // 60} min."
                        )
                        await asyncio.sleep(wait_secs)
                        continue

                    now_utc = datetime.now(timezone.utc)
                    if self._is_daily_scan_blackout(now_utc):
                        self.next_run_eta = now_utc + timedelta(minutes=20)
                        logger.info("🛒 OciRetailScheduler: Ventana de exclusión Daily Scan activa. Pospone 20 min.")
                        await asyncio.sleep(20 * 60)
                        continue

                    await self.run_fantasia_once()

                    jitter_secs = random.randint(0, 15 * 60)
                    wait_secs = interval_hours * 3600 + jitter_secs
                    self.next_run_eta = datetime.now(timezone.utc) + timedelta(seconds=wait_secs)
                    logger.info(
                        f"🛒 OciRetailScheduler: Próxima incursión de {FANTASIA_SPIDER_NAME} en {wait_secs // 3600}h "
                        f"(ETA: {self.next_run_eta.strftime('%Y-%m-%d %H:%M UTC')})."
                    )
                    await asyncio.sleep(wait_secs)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"🛒 OciRetailScheduler: Error en ciclo diario: {e}")
                    await asyncio.sleep(300)
        except asyncio.CancelledError:
            logger.info("🛒 OciRetailScheduler: Bucle detenido limpiamente.")


oci_retail_scheduler = OciRetailSchedulerService()
