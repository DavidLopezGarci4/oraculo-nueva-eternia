"""
Canonical `Supabase -> Excel` Generator and Fortress Reverse-Sync Service.

Materializes multi-sheet ActionFigure411-compatible Excel workbooks (17 columns) directly from
Supabase (`ProductModel` + per-user `CollectionItemModel`), guaranteeing:
- 1 row per `ProductModel` in its canonical `sub_category` sheet (0 duplicate `Figure ID`s,
  0 intra-subline duplicate `Name`s, while preserving legitimate identical character names across
  different sub-lines).
- 100% catalog parity with Supabase (including newly added figures and custom `ORIG-*`/`VINT-*`).
- Strict per-user `Adquirido` isolation (`"Sí"` iff `acquired=True` for that `user_id`, `"No"` otherwise).
- Clean text `UPC` formatting (no `.0`, preserving leading zeros) and clickable web `Imagen` links.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd
import xlsxwriter
from loguru import logger
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from src.application.services.catalog_consolidation_service import (
    clean_barcode_string,
    clean_figure_id_str,
    normalize_name_key,
    normalize_sub_category,
    resolve_canonical_af411_id,
)
from src.domain.models import CollectionItemModel, ProductAliasModel, ProductModel, UserModel


EXCEL_COLUMNS: List[str] = [
    "Adquirido",
    "Name",
    "Wave",
    "Year",
    "Retail",
    "Popularity",
    "Momentum",
    "ASIN",
    "UPC",
    "US MSRP",
    "Imagen",
    "Image Path",
    "Image URL",
    "Detail Link",
    "Avg",
    "Currency",
    "Figure ID",
]

PERSONAL_EXCEL_COLUMNS: List[str] = [
    "Deseado",
    "Precio Compra (EUR)",
    "Fecha Compra",
    "Estado",
    "Grading",
    "Notas",
]

UNACQUIRED_EXCEL_COLUMNS: List[str] = [
    "Name",
    "Wave",
    "Year",
    "Detail Link",
]

UNACQUIRED_SHEET_NAME: str = "Origins_No_Adquiridos"

# Canonical ordered Modern tabs: sub_category -> (sheet_name <= 31 chars, Row 1 banner title)
MODERN_CANONICAL_SHEETS: List[Tuple[str, str, str]] = [
    ("Origins", "Origins_Action_Figures_Checklis", "Origins Action Figures Checklist"),
    ("Origins Deluxe", "Origins_Deluxe_Checklist", "Origins Deluxe Checklist"),
    ("Origins Exclusives", "Origins_Exclusives_Checklist", "Origins Exclusives Checklist"),
    ("Beasts, Vehicles and Playsets", "Origins_Beasts_Vehicles_and_Pla", "Origins Beasts, Vehicles and Playsets Checklist"),
    ("Stranger Things Crossover", "Stranger_Things_Crossover_Check", "Stranger Things Crossover Checklist"),
    ("Turtles of Grayskull", "Turtles_of_Grayskull_Checklist", "Turtles of Grayskull Checklist"),
    ("Thundercats Crossover", "Thundercats_Crossover_Checklist", "Thundercats Crossover Checklist"),
    ("Transformers Collaboration", "Transformers_Collaboration_Chec", "Transformers Collaboration Checklist"),
    ("Masters of the WWE Universe Action Figures", "Masters_of_the_WWE_Universe_Act", "Masters of the WWE Universe Action Figures Checklist"),
    ("Masters of the WWE Universe Ring", "Masters_of_the_WWE_Universe_Rin", "Masters of the WWE Universe Rings Checklist"),
]

VINTAGE_CANONICAL_SHEETS: List[Tuple[str, str, str]] = [
    ("Masters of the Universe Vintage", "Masters_of_the_Universe_Vintage", "Masters of the Universe Vintage Checklist"),
    ("Vintage Original Vehicles and Playsets", "Vintage_Original_Vehicles_and_P", "Vintage Original Vehicles and Playsets Checklist"),
    ("Princess Of Power", "Princess_Of_Power_Checklist", "Princess Of Power Checklist"),
]


def _sanitize_sheet_name(title: str, used: Set[str]) -> str:
    t = title.replace("/", "-").replace("\\", "-").replace(":", "-")
    t = t.replace("?", "").replace("*", "").replace("[", "(").replace("]", ")")
    t = re.sub(r"[^A-Za-z0-9 \-_]", "", t)
    base = re.sub(r"\s+", "_", t.strip())[:31] or "Sheet"
    cand = base
    if cand.lower() not in used:
        used.add(cand.lower())
        return cand
    counter = 2
    while True:
        suffix = f"_{counter}"
        cand = f"{base[: 31 - len(suffix)]}{suffix}"
        if cand.lower() not in used:
            used.add(cand.lower())
            return cand
        counter += 1
        if counter > 99:
            h = hashlib.sha1(title.encode("utf-8"), usedforsecurity=False).hexdigest()[:4]
            base = f"{base[:26]}_{h}"
            counter = 2


def _portable_image_path(raw_path: Any, *, is_vintage: bool) -> str:
    if raw_path is None:
        return ""
    if isinstance(raw_path, float) and math.isnan(raw_path):
        return ""
    s = str(raw_path).strip().replace("\\", "/")
    if not s or s.lower() in ("nan", "none"):
        return ""
    marker = "data/motu/"
    idx = s.lower().find(marker)
    if idx != -1:
        return s[idx:].lstrip("/")
    fname = os.path.basename(s)
    if not fname:
        return ""
    subdir = "vintage_images" if is_vintage else "images"
    return f"data/MOTU/{subdir}/{fname}"


def _read_template_metadata(reference_excel_path: Optional[Path], *, is_vintage: bool) -> Dict[str, Dict[str, Any]]:
    """
    Loads optional display hints (row order index, original `$14.99` Retail string, original USD Avg,
    AF411 Image URL/Path, Detail Link) from an existing workbook, deduplicated by Canonical AF411 ID.
    Top-most valid values win over stale bottom duplicate rows.
    """
    meta_by_fid: Dict[str, Dict[str, Any]] = {}
    if not reference_excel_path or not reference_excel_path.exists():
        return meta_by_fid

    try:
        wb = load_workbook(reference_excel_path, data_only=True)
    except Exception as exc:
        logger.warning(f"⚠️ Could not read reference Excel metadata from {reference_excel_path}: {exc}")
        return meta_by_fid

    order_counter = 0
    try:
        for ws in wb.worksheets:
            headers = [
                str(ws.cell(row=2, column=c).value).strip() if ws.cell(row=2, column=c).value is not None else ""
                for c in range(1, ws.max_column + 1)
            ]
            if "Name" not in headers:
                continue
            col_idx = {h: i + 1 for i, h in enumerate(headers) if h}

            def _cell(r_idx: int, col_name: str) -> Any:
                c = col_idx.get(col_name)
                return ws.cell(row=r_idx, column=c).value if c else None

            for r in range(3, ws.max_row + 1):
                nm = _cell(r, "Name")
                if nm is None or not str(nm).strip():
                    continue
                order_counter += 1
                img_url = _cell(r, "Image URL")
                img_path = _cell(r, "Image Path")
                dlink = _cell(r, "Detail Link")
                fid, _ = resolve_canonical_af411_id(
                    figure_id=_cell(r, "Figure ID"),
                    image_url=img_url,
                    image_path=img_path,
                    detail_link=dlink,
                )
                if not fid:
                    continue

                avg_val = 0.0
                raw_avg = _cell(r, "Avg")
                if raw_avg is not None and str(raw_avg).strip() not in ("", "nan", "None"):
                    try:
                        avg_val = float(str(raw_avg).replace("$", "").replace("€", "").replace(",", "").strip())
                    except Exception:
                        avg_val = 0.0

                us_msrp_val = 0.0
                raw_msrp = _cell(r, "US MSRP")
                if raw_msrp is not None and str(raw_msrp).strip() not in ("", "nan", "None"):
                    try:
                        us_msrp_val = float(str(raw_msrp).replace("$", "").replace("€", "").replace(",", "").strip())
                    except Exception:
                        us_msrp_val = 0.0

                retail_str = str(_cell(r, "Retail") or "").strip()
                wave_raw = _cell(r, "Wave")
                wave_str = (
                    str(int(wave_raw))
                    if isinstance(wave_raw, float) and not math.isnan(wave_raw) and wave_raw.is_integer()
                    else (str(wave_raw).strip() if wave_raw is not None and str(wave_raw).strip().lower() != "nan" else "")
                )
                year_val: Any = ""
                raw_year = _cell(r, "Year")
                if raw_year is not None and str(raw_year).strip().lower() not in ("", "nan", "none"):
                    try:
                        parsed_year = int(float(str(raw_year).strip()))
                        if parsed_year > 0:
                            year_val = parsed_year
                    except Exception:
                        year_val = str(raw_year).strip()
                curr_str = str(_cell(r, "Currency") or "USD").strip().upper() or "USD"
                clean_img_url = str(img_url).strip() if img_url and str(img_url).strip().lower() != "nan" else ""
                clean_dlink = str(dlink).strip() if dlink and str(dlink).strip().lower() != "nan" else ""
                clean_img_path = _portable_image_path(img_path, is_vintage=is_vintage)

                if fid not in meta_by_fid:
                    meta_by_fid[fid] = {
                        "order": order_counter,
                        "retail_str": retail_str,
                        "us_msrp": us_msrp_val,
                        "avg": avg_val,
                        "currency": curr_str,
                        "wave": wave_str,
                        "year": year_val,
                        "image_url": clean_img_url,
                        "image_path": clean_img_path,
                        "detail_link": clean_dlink,
                    }
                else:
                    existing = meta_by_fid[fid]
                    if not existing["wave"] and wave_str:
                        existing["wave"] = wave_str
                    if not existing.get("year") and year_val:
                        existing["year"] = year_val
                    if existing["avg"] <= 0 and avg_val > 0:
                        existing["avg"] = avg_val
                        existing["currency"] = curr_str
                    if existing["us_msrp"] <= 0 and us_msrp_val > 0:
                        existing["us_msrp"] = us_msrp_val
                    if not existing["retail_str"] and retail_str:
                        existing["retail_str"] = retail_str
                    if not existing["image_url"] and clean_img_url:
                        existing["image_url"] = clean_img_url
                    if not existing["image_path"] and clean_img_path:
                        existing["image_path"] = clean_img_path
                    if not existing["detail_link"] and clean_dlink:
                        existing["detail_link"] = clean_dlink
    finally:
        wb.close()

    return meta_by_fid


def _pick_best_af411_alias(urls: List[str], sub_category: str) -> str:
    if not urls:
        return ""
    af_urls = [u for u in urls if u and "actionfigure411.com" in u.lower()]
    if not af_urls:
        return ""
    sub_low = (sub_category or "").lower()
    if "deluxe" in sub_low:
        for u in af_urls:
            if "deluxe" in u.lower():
                return u
    elif "exclusive" in sub_low:
        for u in af_urls:
            if "exclusive" in u.lower():
                return u
    elif "beasts" in sub_low:
        for u in af_urls:
            if "beasts" in u.lower() or "vehicles" in u.lower():
                return u
    return af_urls[-1]


def _parse_retail_sort_amount(prod: ProductModel, t_meta: Dict[str, Any]) -> Optional[float]:
    """Resolves a positive numeric retail amount for sorting (DB retail_price -> template Retail -> template US MSRP)."""
    if prod.retail_price is not None:
        try:
            val = float(prod.retail_price)
            if math.isfinite(val) and val > 0:
                return val
        except (TypeError, ValueError):
            pass

    raw_retail = t_meta.get("retail_str")
    if raw_retail:
        cleaned = str(raw_retail).replace("$", "").replace("€", "").replace(",", "").strip()
        if cleaned:
            try:
                val = float(cleaned)
                if math.isfinite(val) and val > 0:
                    return val
            except (TypeError, ValueError):
                pass

    raw_msrp = t_meta.get("us_msrp")
    if raw_msrp is not None:
        try:
            val = float(raw_msrp)
            if math.isfinite(val) and val > 0:
                return val
        except (TypeError, ValueError):
            pass

    return None


def _unacquired_sort_key(
    display_name: str,
    year_val: Any,
    retail_amount: Optional[float],
    wave_val: str,
    detail_link: str,
    prod_id: int,
) -> Tuple[Any, ...]:
    """Deterministic sort key: Name (asc), Year (asc numeric), retail (asc numeric), then stable tie-breakers."""
    clean_name = display_name.strip()
    name_key = (clean_name.casefold(), clean_name)

    year_key: Tuple[int, int, str]
    if isinstance(year_val, int) and not isinstance(year_val, bool) and year_val > 0:
        year_key = (0, year_val, "")
    else:
        raw_y = str(year_val or "").strip()
        if not raw_y or raw_y.lower() in ("nan", "none"):
            year_key = (2, 0, "")
        else:
            try:
                parsed_y = int(float(raw_y))
                year_key = (0, parsed_y, "") if parsed_y > 0 else (2, 0, "")
            except (TypeError, ValueError):
                year_key = (1, 0, raw_y.casefold())

    if retail_amount is not None and math.isfinite(retail_amount) and retail_amount > 0:
        retail_key = (0, round(retail_amount, 4))
    else:
        retail_key = (1, float("inf"))

    return (name_key, year_key, retail_key, wave_val.casefold(), detail_link.casefold(), prod_id)


class CatalogExcelService:
    """Builds canonical, duplicate-free user and master Excel files directly from Supabase."""

    @staticmethod
    def _resolve_sheet_catalog(is_vintage: bool) -> Tuple[Dict[str, Tuple[str, str]], List[str]]:
        base_defs = VINTAGE_CANONICAL_SHEETS if is_vintage else MODERN_CANONICAL_SHEETS
        mapping: Dict[str, Tuple[str, str]] = {}
        order: List[str] = []
        for sub_cat, sheet_name, banner in base_defs:
            mapping[sub_cat] = (sheet_name, banner)
            order.append(sub_cat)
        return mapping, order

    @classmethod
    def export_excel_from_db(
        cls,
        db: Session,
        output_path: str | Path,
        *,
        user_id: Optional[int] = None,
        username: Optional[str] = None,
        is_vintage: bool = False,
        include_personal: bool = False,
        reference_excel_path: Optional[str | Path] = None,
    ) -> Path:
        """
        Generates a complete, formatted multi-sheet Excel workbook directly from `db`:
        - Every product in `products` (matching `is_vintage`) appears ONCE in its canonical sub-line sheet.
        - `Adquirido` is `"Sí"` strictly for items owned (`acquired=True`) by the target user, `"No"` otherwise.
        - When `include_personal=True`, appends per-user Fortaleza columns (`PERSONAL_EXCEL_COLUMNS`).
        """
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        target_user: Optional[UserModel] = None
        if user_id is not None:
            target_user = db.query(UserModel).filter(UserModel.id == user_id).first()
        elif username:
            target_user = db.query(UserModel).filter(UserModel.username == username).first()

        items_by_pid: Dict[int, CollectionItemModel] = {}
        if target_user is not None:
            items_by_pid = {
                it.product_id: it
                for it in db.query(CollectionItemModel)
                .filter(CollectionItemModel.owner_id == target_user.id)
                .all()
            }
        acquired_pids: Set[int] = {pid for pid, it in items_by_pid.items() if it.acquired}
        active_columns = EXCEL_COLUMNS + PERSONAL_EXCEL_COLUMNS if include_personal else EXCEL_COLUMNS

        q_prods = db.query(ProductModel)
        if is_vintage:
            q_prods = q_prods.filter(ProductModel.is_vintage == True)
        else:
            q_prods = q_prods.filter(ProductModel.is_vintage.is_not(True))
        products: List[ProductModel] = q_prods.order_by(ProductModel.id.asc()).all()

        prod_ids = [p.id for p in products]
        aliases_by_pid: Dict[int, List[str]] = defaultdict(list)
        if prod_ids:
            for pid, src_url in (
                db.query(ProductAliasModel.product_id, ProductAliasModel.source_url)
                .filter(ProductAliasModel.product_id.in_(prod_ids))
                .order_by(ProductAliasModel.id.asc())
                .all()
            ):
                if src_url:
                    aliases_by_pid[pid].append(src_url)

        ref_path = Path(reference_excel_path) if reference_excel_path else None
        template_meta = _read_template_metadata(ref_path, is_vintage=is_vintage)

        sheet_mapping, canonical_sub_order = cls._resolve_sheet_catalog(is_vintage)
        used_sheet_names: Set[str] = {sn.lower() for _, (sn, _) in sheet_mapping.items()}

        rows_by_sub: Dict[str, List[Tuple[int, Dict[str, Any]]]] = defaultdict(list)
        seen_fids: Set[str] = set()
        seen_subline_names: Dict[str, Set[str]] = defaultdict(set)

        for prod in products:
            canon_sub = normalize_sub_category(prod.sub_category, is_vintage=is_vintage)
            if canon_sub not in sheet_mapping:
                banner = canon_sub if canon_sub.lower().endswith("checklist") else f"{canon_sub} Checklist"
                sn = _sanitize_sheet_name(banner, used_sheet_names)
                sheet_mapping[canon_sub] = (sn, banner)
                canonical_sub_order.append(canon_sub)

            fid = clean_figure_id_str(prod.figure_id) or f"{'VINT' if is_vintage else 'ORIG'}-DB{prod.id}"
            if fid in seen_fids:
                continue
            seen_fids.add(fid)

            t_meta = template_meta.get(fid, {})
            display_name = (prod.name or "").strip()
            norm_nm = normalize_name_key(display_name)
            if norm_nm in seen_subline_names[canon_sub]:
                # Defensive guard: never allow duplicate Name within the same sub-line sheet
                display_name = f"{display_name} [#{fid}]"
                norm_nm = normalize_name_key(display_name)
            seen_subline_names[canon_sub].add(norm_nm)

            wave_val = (prod.variant_name or "").strip()
            if wave_val.lower() in ("nan", "none"):
                wave_val = ""
            if not wave_val and t_meta.get("wave"):
                wave_val = t_meta["wave"]

            retail_float = float(prod.retail_price or 0.0)
            retail_display: Any = t_meta.get("retail_str") or (f"${retail_float:.2f}" if retail_float > 0 else "")
            us_msrp = float(t_meta.get("us_msrp") or retail_float or 0.0)

            # Round-trip-safe Avg + Currency (prevents 0.92x compounding on USD<->EUR!)
            db_avg_us_eur = float(prod.avg_p2p_price_us or 0.0)
            t_avg = float(t_meta.get("avg") or 0.0)
            t_curr = str(t_meta.get("currency") or "USD").upper()
            if t_avg > 0 and t_curr == "USD" and (
                db_avg_us_eur <= 0 or abs(round(t_avg * 0.92, 2) - round(db_avg_us_eur, 2)) <= 0.05
            ):
                avg_cell = round(t_avg, 2)
                curr_cell = "USD"
            elif db_avg_us_eur > 0:
                avg_cell = round(db_avg_us_eur, 2)
                curr_cell = "EUR"
            else:
                avg_cell = 0.0
                curr_cell = "USD"

            img_url = (prod.image_url or "").strip() or t_meta.get("image_url", "")
            img_path = t_meta.get("image_path", "")
            if not img_path and img_url:
                parsed_name = os.path.basename(img_url.split("?")[0])
                if parsed_name:
                    img_path = _portable_image_path(parsed_name, is_vintage=is_vintage)

            detail_link = (
                _pick_best_af411_alias(aliases_by_pid.get(prod.id, []), canon_sub)
                or t_meta.get("detail_link", "")
            )

            clean_upc = clean_barcode_string(prod.upc) or ""
            clean_asin = clean_barcode_string(prod.asin) or ""
            fid_cell: Any = int(fid) if fid.isdigit() else fid

            row_dict: Dict[str, Any] = {
                "Adquirido": "Sí" if prod.id in acquired_pids else "No",
                "Name": display_name,
                "Wave": wave_val,
                "Year": int(prod.release_year) if prod.release_year else t_meta.get("year", ""),
                "Retail": retail_display,
                "Popularity": int(prod.popularity_score or 0),
                "Momentum": round(float(prod.market_momentum or 1.0), 2),
                "ASIN": clean_asin,
                "UPC": clean_upc,
                "US MSRP": round(us_msrp, 2) if us_msrp > 0 else 0.0,
                "Imagen": "Ver Imagen" if (img_url or img_path) else "",
                "Image Path": img_path,
                "Image URL": img_url,
                "Detail Link": detail_link,
                "Avg": avg_cell,
                "Currency": curr_cell,
                "Figure ID": fid_cell,
            }
            if include_personal:
                col_item = items_by_pid.get(prod.id)
                is_owned = bool(col_item and col_item.acquired)
                is_wished = bool(col_item and not col_item.acquired)
                purchase_val: Any = (
                    round(float(col_item.purchase_price), 2)
                    if (col_item is not None and col_item.purchase_price is not None and float(col_item.purchase_price) > 0)
                    else ""
                )
                fecha_val = (
                    col_item.acquired_at.strftime("%Y-%m-%d")
                    if (is_owned and col_item and col_item.acquired_at)
                    else ""
                )
                estado_val = (col_item.condition or "MOC").strip() if (is_owned and col_item) else ""
                grading_val: Any = (
                    round(float(col_item.grading), 1)
                    if (is_owned and col_item and col_item.grading is not None)
                    else (10.0 if is_owned else "")
                )
                notas_val = (col_item.notes or "").strip() if (col_item is not None and col_item.notes) else ""
                row_dict.update({
                    "Deseado": "Sí" if is_wished else "No",
                    "Precio Compra (EUR)": purchase_val,
                    "Fecha Compra": fecha_val,
                    "Estado": estado_val,
                    "Grading": grading_val,
                    "Notas": notas_val,
                })
            sort_order = int(t_meta.get("order") or (100_000 + prod.id))
            rows_by_sub[canon_sub].append((sort_order, row_dict))

        banner_bg = "#FFD700" if is_vintage else "#ADD8E6"
        with pd.ExcelWriter(out_path, engine="xlsxwriter") as writer:
            wb = writer.book
            title_fmt = wb.add_format({"bg_color": banner_bg, "bold": True})
            fmt_green = wb.add_format({"bg_color": "#C6EFCE", "font_color": "#006100"})
            fmt_red = wb.add_format({"bg_color": "#FFC7CE", "font_color": "#9C0006"})

            for sub_cat in canonical_sub_order:
                if sub_cat not in rows_by_sub and is_vintage and len(rows_by_sub) > 0:
                    # For Vintage, only emit tabs that actually hold items (unless all empty)
                    continue
                sheet_name, banner_title = sheet_mapping[sub_cat]
                ordered_rows = [
                    r for _, r in sorted(rows_by_sub.get(sub_cat, []), key=lambda item: (item[0], str(item[1]["Name"])))
                ]
                df = pd.DataFrame(ordered_rows, columns=active_columns) if ordered_rows else pd.DataFrame(columns=active_columns)

                ws = wb.add_worksheet(sheet_name)
                writer.sheets[sheet_name] = ws
                ws.merge_range(0, 0, 0, len(active_columns) - 1, banner_title, title_fmt)
                df.to_excel(writer, sheet_name=sheet_name, startrow=1, startcol=0, index=False)

                df_rows = len(ordered_rows)
                if df_rows == 0:
                    continue

                adq_col = active_columns.index("Adquirido")
                upc_col = active_columns.index("UPC")
                img_col = active_columns.index("Imagen")
                data_start = 2
                data_end = 1 + df_rows

                ws.data_validation(
                    data_start,
                    adq_col,
                    data_end,
                    adq_col,
                    {"validate": "list", "source": ["Sí", "No"]},
                )
                col_letter = xlsxwriter.utility.xl_col_to_name(adq_col)
                data_range = f"{col_letter}{data_start + 1}:{col_letter}{data_end + 1}"
                ws.conditional_format(
                    data_range,
                    {"type": "cell", "criteria": "==", "value": '"Sí"', "format": fmt_green},
                )
                ws.conditional_format(
                    data_range,
                    {"type": "cell", "criteria": "==", "value": '"No"', "format": fmt_red},
                )

                for i, rdict in enumerate(ordered_rows):
                    # Force UPC as text cell so leading zeros and integer formatting never break
                    ws.write_string(data_start + i, upc_col, str(rdict.get("UPC") or ""))
                    link_url = str(rdict.get("Image URL") or "").strip()
                    if link_url.startswith(("http://", "https://")):
                        ws.write_url(data_start + i, img_col, link_url, string="Ver Imagen")

        logger.info(
            f"📊 Canonical Excel materialized at {out_path} "
            f"(user={target_user.username if target_user else 'None'}, vintage={is_vintage}, "
            f"products={len(products)}, owned_marked={sum(1 for p in products if p.id in acquired_pids)})"
        )
        return out_path

    @classmethod
    def export_unacquired_origins_excel_from_db(
        cls,
        db: Session,
        output_path: str | Path,
        *,
        user_id: Optional[int] = None,
        username: Optional[str] = None,
        reference_excel_path: Optional[str | Path] = None,
    ) -> Path:
        """
        Generates a single-sheet Excel workbook (`UNACQUIRED_SHEET_NAME`) listing ONLY Origins
        (modern, `is_vintage != True`) products NOT currently owned (`acquired=True`) by the
        target user.

        Columns are strictly `UNACQUIRED_EXCEL_COLUMNS` (`Name`, `Wave`, `Year`, `Detail Link`),
        ordered globally by `Name`, `Year`, and `retail` (ascending numeric), in that order.
        """
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        target_user: Optional[UserModel] = None
        if user_id is not None:
            target_user = db.query(UserModel).filter(UserModel.id == user_id).first()
        elif username:
            target_user = db.query(UserModel).filter(UserModel.username == username).first()

        acquired_pids: Set[int] = set()
        if target_user is not None:
            acquired_pids = {
                pid
                for (pid,) in db.query(CollectionItemModel.product_id)
                .filter(
                    CollectionItemModel.owner_id == target_user.id,
                    CollectionItemModel.acquired == True,  # noqa: E712
                )
                .all()
            }

        products: List[ProductModel] = (
            db.query(ProductModel)
            .filter(ProductModel.is_vintage.is_not(True))
            .order_by(ProductModel.id.asc())
            .all()
        )

        # Deduplicate canonical figure IDs identically to export_excel_from_db, then keep only unacquired
        unacquired_candidates: List[Tuple[ProductModel, str, str]] = []
        seen_fids: Set[str] = set()
        for prod in products:
            fid = clean_figure_id_str(prod.figure_id) or f"ORIG-DB{prod.id}"
            if fid in seen_fids:
                continue
            seen_fids.add(fid)
            if prod.id in acquired_pids:
                continue
            canon_sub = normalize_sub_category(prod.sub_category, is_vintage=False)
            unacquired_candidates.append((prod, fid, canon_sub))

        unacquired_ids = [prod.id for prod, _, _ in unacquired_candidates]
        aliases_by_pid: Dict[int, List[str]] = defaultdict(list)
        if unacquired_ids:
            for pid, src_url in (
                db.query(ProductAliasModel.product_id, ProductAliasModel.source_url)
                .filter(ProductAliasModel.product_id.in_(unacquired_ids))
                .order_by(ProductAliasModel.id.asc())
                .all()
            ):
                if src_url:
                    aliases_by_pid[pid].append(src_url)

        ref_path = Path(reference_excel_path) if reference_excel_path else None
        template_meta = _read_template_metadata(ref_path, is_vintage=False)

        collected_rows: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
        seen_subline_names: Dict[str, Set[str]] = defaultdict(set)

        for prod, fid, canon_sub in unacquired_candidates:
            t_meta = template_meta.get(fid, {})
            display_name = (prod.name or "").strip()
            norm_nm = normalize_name_key(display_name)
            if norm_nm in seen_subline_names[canon_sub]:
                display_name = f"{display_name} [#{fid}]"
                norm_nm = normalize_name_key(display_name)
            seen_subline_names[canon_sub].add(norm_nm)

            wave_val = (prod.variant_name or "").strip()
            if wave_val.lower() in ("nan", "none"):
                wave_val = ""
            if not wave_val and t_meta.get("wave"):
                wave_val = t_meta["wave"]

            year_val: Any = int(prod.release_year) if prod.release_year else t_meta.get("year", "")

            detail_link = (
                _pick_best_af411_alias(aliases_by_pid.get(prod.id, []), canon_sub)
                or t_meta.get("detail_link", "")
            )

            retail_amount = _parse_retail_sort_amount(prod, t_meta)
            sort_key = _unacquired_sort_key(
                display_name=display_name,
                year_val=year_val,
                retail_amount=retail_amount,
                wave_val=wave_val,
                detail_link=detail_link,
                prod_id=prod.id,
            )

            row_dict: Dict[str, Any] = {
                "Name": display_name,
                "Wave": wave_val,
                "Year": year_val,
                "Detail Link": detail_link,
            }
            collected_rows.append((sort_key, row_dict))

        ordered_rows = [r for _, r in sorted(collected_rows, key=lambda item: item[0])]

        with pd.ExcelWriter(out_path, engine="xlsxwriter") as writer:
            wb = writer.book
            title_fmt = wb.add_format({"bg_color": "#ADD8E6", "bold": True})
            link_fmt = wb.add_format({"font_color": "#0563C1", "underline": 1})

            df = (
                pd.DataFrame(ordered_rows, columns=UNACQUIRED_EXCEL_COLUMNS)
                if ordered_rows
                else pd.DataFrame(columns=UNACQUIRED_EXCEL_COLUMNS)
            )

            ws = wb.add_worksheet(UNACQUIRED_SHEET_NAME)
            writer.sheets[UNACQUIRED_SHEET_NAME] = ws
            ws.merge_range(
                0,
                0,
                0,
                len(UNACQUIRED_EXCEL_COLUMNS) - 1,
                "Origins — Artículos No Adquiridos",
                title_fmt,
            )
            df.to_excel(writer, sheet_name=UNACQUIRED_SHEET_NAME, startrow=1, startcol=0, index=False)
            ws.freeze_panes(2, 0)

            name_width = max((len(str(r.get("Name") or "")) for r in ordered_rows), default=20)
            wave_width = max((len(str(r.get("Wave") or "")) for r in ordered_rows), default=10)
            link_width = max((len(str(r.get("Detail Link") or "")) for r in ordered_rows), default=44)
            ws.set_column(0, 0, min(max(name_width + 4, 24), 52))
            ws.set_column(1, 1, min(max(wave_width + 4, 14), 28))
            ws.set_column(2, 2, 10)
            ws.set_column(3, 3, min(max(link_width + 4, 48), 95))

            detail_col = UNACQUIRED_EXCEL_COLUMNS.index("Detail Link")
            data_start = 2
            for i, rdict in enumerate(ordered_rows):
                detail_url = str(rdict.get("Detail Link") or "").strip()
                if detail_url.startswith(("http://", "https://")) and len(detail_url) <= 2079:
                    ws.write_url(data_start + i, detail_col, detail_url, link_fmt, string=detail_url)

        logger.info(
            f"📊 Unacquired Origins Excel materialized at {out_path} "
            f"(user={target_user.username if target_user else 'None'}, "
            f"unacquired={len(unacquired_candidates)}, total_origins={len(seen_fids)})"
        )
        return out_path
