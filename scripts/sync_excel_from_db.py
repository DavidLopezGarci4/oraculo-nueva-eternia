import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from openpyxl import load_workbook

# Add src to path
root_dir = Path(__file__).parent.parent
sys.path.append(str(root_dir))

from src.application.services.catalog_consolidation_service import (
    clean_figure_id_str,
    normalize_name_key,
    normalize_sub_category,
    resolve_canonical_af411_id,
)
from src.application.services.catalog_excel_service import CatalogExcelService
from src.domain.models import CollectionItemModel, ProductModel, UserModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ReverseSync")


def get_db_collection_status(session, username: str = "David", is_vintage: Optional[bool] = None) -> dict:
    """
    Retrieves the collection status ('Sí' / 'No') for all products for a specific user.
    Keys are strictly scoped by:
      1. `ID:<figure_id>` (and raw `<figure_id>` for backward compatibility)
      2. `SUB_NAME:<is_vintage>|<canonical_sub_category>|<normalized_name>` (never unscoped global Name!)
    """
    user = session.query(UserModel).filter_by(username=username).first()
    if not user:
        logger.warning(f"User {username} not found. Using empty collection.")
        return {}

    acquired_product_ids = {
        item.product_id
        for item in session.query(CollectionItemModel)
        .filter_by(owner_id=user.id, acquired=True)
        .all()
    }

    q = session.query(ProductModel)
    if is_vintage is True:
        q = q.filter(ProductModel.is_vintage == True)
    elif is_vintage is False:
        q = q.filter(ProductModel.is_vintage.is_not(True))

    status_map: dict[str, str] = {}
    for p in q.all():
        status = "Sí" if p.id in acquired_product_ids else "No"
        era = bool(p.is_vintage)
        canon_sub = normalize_sub_category(p.sub_category, is_vintage=era)
        norm_nm = normalize_name_key(p.name)

        fid = clean_figure_id_str(p.figure_id)
        if fid:
            status_map[f"ID:{fid}"] = status
            status_map[fid] = status

        if norm_nm:
            status_map[f"SUB_NAME:{era}|{canon_sub}|{norm_nm}"] = status

    return status_map


def sync_excel_from_db(
    excel_path: str,
    status_map: dict,
    *,
    is_vintage: bool = False,
    create_backup: bool = False,
) -> int:
    """
    Updates the 'Adquirido' column in an existing Excel file based on `status_map`.
    Any row not explicitly marked `'Sí'` in `status_map` is reset to `'No'` (preventing cross-user
    and deleted-item zombie leaks), and name fallback is strictly scoped by sub-line (`sub_category`).
    """
    logger.info(f"🔄 Starting Scoped Reverse Sync for: {excel_path}")

    if create_backup:
        backup_path = excel_path.replace(
            ".xlsx", f"_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        )
        shutil.copy2(excel_path, backup_path)
        logger.info(f"🛡️ Backup created: {backup_path}")

    wb = load_workbook(excel_path)
    changes_count = 0
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            canon_sub = normalize_sub_category(sheet_name, is_vintage=is_vintage)

            headers = [
                str(ws.cell(row=2, column=c).value).strip()
                if ws.cell(row=2, column=c).value
                else f"Col{c}"
                for c in range(1, ws.max_column + 1)
            ]
            if "Adquirido" not in headers or "Name" not in headers:
                continue

            idx_adquirido = headers.index("Adquirido") + 1
            idx_name = headers.index("Name") + 1
            idx_figure_id = headers.index("Figure ID") + 1 if "Figure ID" in headers else None
            idx_img_url = headers.index("Image URL") + 1 if "Image URL" in headers else None
            idx_img_path = headers.index("Image Path") + 1 if "Image Path" in headers else None
            idx_dlink = headers.index("Detail Link") + 1 if "Detail Link" in headers else None

            for r in range(3, ws.max_row + 1):
                raw_name = ws.cell(row=r, column=idx_name).value
                if not raw_name or not str(raw_name).strip():
                    continue

                fid, _ = resolve_canonical_af411_id(
                    figure_id=ws.cell(row=r, column=idx_figure_id).value if idx_figure_id else None,
                    image_url=ws.cell(row=r, column=idx_img_url).value if idx_img_url else None,
                    image_path=ws.cell(row=r, column=idx_img_path).value if idx_img_path else None,
                    detail_link=ws.cell(row=r, column=idx_dlink).value if idx_dlink else None,
                )
                norm_nm = normalize_name_key(str(raw_name))
                scoped_key = f"SUB_NAME:{bool(is_vintage)}|{canon_sub}|{norm_nm}"

                if fid and f"ID:{fid}" in status_map:
                    new_status = status_map[f"ID:{fid}"]
                elif fid and fid in status_map:
                    new_status = status_map[fid]
                elif scoped_key in status_map:
                    new_status = status_map[scoped_key]
                else:
                    new_status = "No"

                current_status = ws.cell(row=r, column=idx_adquirido).value
                if current_status != new_status:
                    ws.cell(row=r, column=idx_adquirido).value = new_status
                    changes_count += 1

        if changes_count > 0:
            wb.save(excel_path)
            logger.info(f"✅ Success: Updated {changes_count} status entries in {excel_path}")
        else:
            logger.info("ℹ️ No changes needed. Excel is already in sync with Database.")
        return changes_count
    finally:
        wb.close()


def materialize_master_excel_from_db(
    session,
    excel_path: str | Path,
    *,
    username: str = "David",
    is_vintage: bool = False,
) -> Path:
    """
    Canonical `Supabase -> Excel` regeneration used by CI (`scrapers.yml`) and Nexus:
    rebuilds `lista_MOTU.xlsx` directly from Supabase `products` + `username`'s `collection_items`.
    """
    target_path = Path(excel_path)
    return CatalogExcelService.export_excel_from_db(
        session,
        target_path,
        username=username,
        is_vintage=is_vintage,
        reference_excel_path=target_path if target_path.exists() else None,
    )


if __name__ == "__main__":
    from src.infrastructure.database_cloud import SessionCloud

    project_root = Path(__file__).resolve().parent.parent
    excel_path = project_root / "data" / "MOTU" / "lista_MOTU.xlsx"

    with SessionCloud() as db:
        materialize_master_excel_from_db(db, excel_path, username="David", is_vintage=False)
