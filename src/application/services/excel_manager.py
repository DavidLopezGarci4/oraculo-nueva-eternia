import os
import shutil
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from src.application.services.catalog_excel_service import CatalogExcelService
from src.core.logger import logger
from src.domain.models import CollectionItemModel
from src.infrastructure.database_cloud import SessionCloud


class ExcelManager:
    """
    Gestor del Excel Bridge para sincronización de inventario (`Supabase -> Excel`).
    Materializa el catálogo canónico de Supabase y las adquisiciones exclusivas del `user_id`
    conservando las pestañas por sub-línea, formato condicional, validaciones y enlaces web.
    """

    HEADER_ROW = 2
    DATA_START_ROW = 3
    ADQ_COL = 1
    FIG_ID_COL = 17
    NAME_COL = 2

    def __init__(self, excel_path: str):
        self.excel_path = excel_path

    def _create_backup(self) -> Optional[str]:
        """Crea un backup del Excel antes de modificarlo si ya existía en disco."""
        if not os.path.exists(self.excel_path):
            return None
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = os.path.dirname(self.excel_path)
        basename = os.path.splitext(os.path.basename(self.excel_path))[0]
        backup_path = os.path.join(backup_dir, f"{basename}_backup_{timestamp}.xlsx")
        shutil.copy2(self.excel_path, backup_path)
        logger.info(f"🛡️ Backup creado: {os.path.basename(backup_path)}")
        return backup_path

    def sync_acquisitions_from_db(
        self,
        user_id: int,
        *,
        is_vintage: Optional[bool] = None,
        create_backup: bool = False,
        db_session: Optional[Session] = None,
    ) -> bool:
        """
        Sincroniza el archivo Excel objetivo desde Supabase (`products` + `collection_items` del `user_id`):
        - Todo ítem no poseído o eliminado en Fortaleza queda en `'No'`.
        - Cero fugas de `'Sí'` entre usuarios y cero duplicados de `Figure ID` o `(sub-línea, Name)`.
        """
        try:
            effective_vintage = (
                bool(is_vintage)
                if is_vintage is not None
                else ("vintage" in os.path.basename(self.excel_path).lower())
            )
            logger.info(
                f"📊 Sincronizando Excel Bridge canónico: {os.path.basename(self.excel_path)} "
                f"(user_id={user_id}, vintage={effective_vintage})..."
            )

            if create_backup and os.path.exists(self.excel_path):
                self._create_backup()

            ref_path: Optional[Path] = None
            if os.path.exists(self.excel_path):
                ref_path = Path(self.excel_path)
            else:
                default_master = (
                    Path(self.excel_path).resolve().parent
                    / ("lista_vintage.xlsx" if effective_vintage else "lista_MOTU.xlsx")
                )
                if default_master.exists():
                    ref_path = default_master

            ctx = nullcontext(db_session) if db_session is not None else SessionCloud()
            with ctx as db:
                CatalogExcelService.export_excel_from_db(
                    db,
                    self.excel_path,
                    user_id=user_id,
                    is_vintage=effective_vintage,
                    reference_excel_path=ref_path,
                )

            logger.success(
                f"✅ Excel Bridge sincronizado desde Supabase en {os.path.basename(self.excel_path)}."
            )
            return True
        except Exception as e:
            logger.error(f"❌ Error crítico en Excel Bridge: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return False

    def export_full_backup(
        self,
        user_id: int,
        output_path: str,
        *,
        db_session: Optional[Session] = None,
    ) -> bool:
        """
        Genera un Excel de respaldo puro con el 100% de los datos introducidos por el usuario
        (estado, grading, precio manual de compra, notas, fecha e identificadores).
        """
        try:
            import pandas as pd

            ctx = nullcontext(db_session) if db_session is not None else SessionCloud()
            with ctx as db:
                items = (
                    db.query(CollectionItemModel)
                    .options(joinedload(CollectionItemModel.product))
                    .filter(CollectionItemModel.owner_id == user_id)
                    .all()
                )
                data = []
                for it in items:
                    if not it.product:
                        continue
                    data.append({
                        "ID": it.product.id,
                        "Figure ID": it.product.figure_id,
                        "Producto": it.product.name,
                        "Sub-Línea": it.product.sub_category,
                        "Vintage": bool(it.product.is_vintage),
                        "EAN": it.product.ean,
                        "UPC": it.product.upc,
                        "ASIN": it.product.asin,
                        "Categoría": it.product.category,
                        "Adquirido": "SÍ" if it.acquired else "NO",
                        "Estado": it.condition,
                        "Grading": it.grading,
                        "Precio Compra": it.purchase_price,
                        "Notas": it.notes,
                        "Fecha": it.acquired_at,
                    })

                df = pd.DataFrame(data)
                Path(output_path).parent.mkdir(parents=True, exist_ok=True)
                df.to_excel(output_path, index=False)
                logger.success(f"🛡️ Resguardo Humano generado: {output_path}")
                return True
        except Exception as e:
            logger.error(f"❌ Error al generar resguardo Excel: {e}")
            return False
