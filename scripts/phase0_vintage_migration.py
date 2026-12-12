#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import pandas as pd
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import logging
from datetime import datetime

logger = logging.getLogger("VintageMigration")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

# Add src to path
root_dir = Path(__file__).parent.parent
sys.path.append(str(root_dir))

from src.core.config import settings
from src.core.image_utils import (
    encode_webp_bytes,
    encode_webp_file,
    find_existing_image_with_sibling,
    has_webp_magic,
    resolve_catalog_image_path,
)
from src.domain.models import (
    Base, ProductModel, ProductAliasModel, CollectionItemModel, UserModel
)

def clean_price(val):
    """Limpia símbolos de moneda y convierte a float."""
    if pd.isna(val): return 0.0
    if isinstance(val, (int, float)): return float(val)
    s = str(val).replace('$', '').replace('€', '').replace(',', '').strip()
    try:
        return float(s)
    except:
        return 0.0

def normalize_us_price(val_usd: float) -> float:
    """
    Normalizes a US Dollar value to Euro for comparison.
    Vintage baseline: 1 USD = 0.92 EUR.
    """
    if not val_usd or val_usd <= 0: return 0.0
    return round(val_usd * 0.92, 2)

def download_missing_image(url: str, local_path: str) -> bool:
    import requests
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code == 200 and r.content:
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            if str(local_path).lower().endswith(".webp") and not (
                len(r.content) >= 12 and r.content[:4] == b"RIFF" and r.content[8:12] == b"WEBP"
            ):
                encode_webp_bytes(r.content, local_path)
            else:
                with open(local_path, "wb") as f:
                    f.write(r.content)
            logger.info(f"⬇️ Downloaded missing image from web: {url} -> {local_path}")
            return True
        else:
            logger.warning(f"⚠️ Failed to download image from web (status {r.status_code}): {url}")
            return False
    except Exception as e:
        logger.warning(f"⚠️ Error downloading image from web {url}: {e}")
        return False

def resolve_local_image_path(image_path_str: str, image_url: str = None) -> str | None:
    project_root = Path(root_dir).resolve()
    local_path = resolve_catalog_image_path(image_path_str, project_root, default_subdir="vintage_images")

    if local_path is not None:
        existing = find_existing_image_with_sibling(local_path)
        if existing is not None:
            return str(existing)

        if image_url and str(image_url).startswith("http") and "supabase.co" not in str(image_url):
            if download_missing_image(str(image_url), str(local_path)):
                return str(local_path)

    return None

def cache_image_locally(src_path: str, product_id: int):
    if os.getenv("GITHUB_ACTIONS") == "true":
        return

    try:
        cache_dir = settings.IMAGE_CACHE_DIR
        os.makedirs(cache_dir, exist_ok=True)
        dest_path = os.path.join(cache_dir, f"{product_id}.webp")

        if not os.path.exists(dest_path) or os.path.getsize(dest_path) == 0 or not has_webp_magic(dest_path):
            encode_webp_file(src_path, dest_path)
            logger.info(f"📸 Cached image locally: {dest_path}")
    except Exception as e:
        logger.warning(f"⚠️ Error caching image {src_path} for product {product_id}: {e}")

def migrate_excel_to_db(excel_path: str, session, *, seed_collection: bool | None = None):
    """
    Core migration logic for Vintage figures (ActionFigure411 -> Supabase / Oracle DB):
    - Triple Canonical AF411 ID resolution + clean barcode strings (no `.0`).
    - Coalesces `avg_p2p_price_us` and recomputes Master Nexus market stats without clobbering EU prices.
    - Protects user `collection_items` against zombie resurrection.
    """
    from sqlalchemy import func
    from src.application.services.catalog_consolidation_service import (
        CatalogDiscrepancyAuditor,
        clean_barcode_string,
        normalize_name_key,
        normalize_sub_category,
        resolve_canonical_af411_id,
        sync_product_market_stats_in_session,
    )

    logger.info(f"📂 Reading Vintage Excel: {excel_path}")

    try:
        with pd.ExcelFile(excel_path) as xl:
            sheet_names = xl.sheet_names

            target_user = session.query(UserModel).filter_by(username="David").first()
            if not target_user:
                target_user = session.query(UserModel).filter_by(username="admin").first()

            if not target_user:
                target_user = UserModel(
                    username="David", email="dace81@gmail.com", hashed_password="pw", role="admin"
                )
                session.add(target_user)
                session.commit()

            if seed_collection is None:
                existing_col_count = (
                    session.query(CollectionItemModel)
                    .join(ProductModel, CollectionItemModel.product_id == ProductModel.id)
                    .filter(
                        CollectionItemModel.owner_id == target_user.id,
                        ProductModel.is_vintage == True,
                    )
                    .count()
                )
                effective_seed_collection = existing_col_count == 0
            else:
                effective_seed_collection = bool(seed_collection)

            total_imported = 0
            total_collected = 0
            stem_to_product_id: dict[str, int] = {}
            seen_canonical_ids: set[str] = set()
            processed_fids_primary: set[str] = set()

            for sheet in sheet_names:
                logger.info(f"📄 Processing Vintage sheet: {sheet}")

                df = pd.read_excel(xl, sheet_name=sheet, header=1)
                df.columns = [str(c).strip() for c in df.columns]

                sub_category = normalize_sub_category(sheet, is_vintage=True)

                required = ["Name", "Figure ID", "Detail Link"]
                if not all(col in df.columns for col in required):
                    logger.warning(f"⚠️ Missing required columns in sheet {sheet}. Skipping.")
                    continue

                for _, row in df.iterrows():
                    image_url_raw = row.get("Image URL")
                    image_url = (
                        str(image_url_raw).strip()
                        if pd.notna(image_url_raw) and str(image_url_raw).strip().lower() not in ("", "nan", "none")
                        else None
                    )
                    image_path = row.get("Image Path")
                    detail_link = (
                        str(row["Detail Link"]).strip()
                        if pd.notna(row["Detail Link"]) and str(row["Detail Link"]).strip().lower() not in ("", "nan", "none")
                        else None
                    )

                    figure_id, _ = resolve_canonical_af411_id(
                        figure_id=row.get("Figure ID"),
                        image_url=image_url,
                        image_path=image_path,
                        detail_link=detail_link,
                    )
                    if not figure_id:
                        continue

                    name = str(row["Name"]).strip() if pd.notna(row["Name"]) else ""
                    if not name or name.lower() == "nan":
                        continue

                    seen_canonical_ids.add(figure_id)
                    is_primary_row = figure_id not in processed_fids_primary

                    product = session.query(ProductModel).filter_by(figure_id=figure_id, is_vintage=True).first()
                    if not product:
                        norm_nm = normalize_name_key(name)
                        candidates = (
                            session.query(ProductModel)
                            .filter(
                                ProductModel.is_vintage == True,
                                ProductModel.sub_category == sub_category,
                                func.lower(ProductModel.name) == norm_nm,
                            )
                            .all()
                        )
                        product = next(
                            (
                                c
                                for c in candidates
                                if not c.figure_id or str(c.figure_id).upper().startswith("VINT-")
                            ),
                            None,
                        )

                    resolved_path = resolve_local_image_path(image_path, image_url)

                    currency_raw = row.get("Currency", "USD")
                    currency = str(currency_raw).strip().upper() if pd.notna(currency_raw) and str(currency_raw).strip() else "USD"
                    avg_raw = clean_price(row.get("Avg"))
                    avg_us = normalize_us_price(avg_raw) if currency == "USD" else avg_raw
                    p25_raw = clean_price(row.get("P25"))
                    p25_norm = normalize_us_price(p25_raw) if currency == "USD" else p25_raw
                    retail_val = clean_price(row.get("Retail")) or clean_price(row.get("US MSRP"))
                    clean_upc = clean_barcode_string(row.get("UPC"))
                    clean_asin = clean_barcode_string(row.get("ASIN"))
                    wave_raw = row.get("Wave")
                    wave_str = (
                        str(int(wave_raw))
                        if isinstance(wave_raw, float) and not pd.isna(wave_raw) and wave_raw.is_integer()
                        else (str(wave_raw).strip() if pd.notna(wave_raw) and str(wave_raw).strip().lower() != "nan" else "")
                    )
                    year_raw = row.get("Year")
                    year_int = None
                    if pd.notna(year_raw):
                        y_str = clean_barcode_string(year_raw)
                        if y_str and y_str.isdigit():
                            year_int = int(y_str)

                    if not product:
                        product = ProductModel(
                            name=name,
                            figure_id=figure_id,
                            image_url=image_url,
                            category="Masters of the Universe",
                            sub_category=sub_category,
                            variant_name=wave_str,
                            retail_price=retail_val,
                            avg_market_price=avg_us,
                            p25_price=p25_norm,
                            p25_p2p_price=p25_norm,
                            avg_p2p_price_us=avg_us,
                            release_year=year_int,
                            popularity_score=int(float(row.get("Popularity", 0))) if pd.notna(row.get("Popularity")) and str(row.get("Popularity")).strip() != "" else 0,
                            market_momentum=float(row.get("Momentum", 1.0)) if pd.notna(row.get("Momentum")) and str(row.get("Momentum")).strip() != "" else 1.0,
                            asin=clean_asin,
                            upc=clean_upc,
                            is_vintage=True,
                        )
                        session.add(product)
                        session.flush()
                        total_imported += 1
                        processed_fids_primary.add(figure_id)
                        if resolved_path:
                            stem_to_product_id[Path(resolved_path).stem] = product.id
                            cache_image_locally(resolved_path, product.id)
                    else:
                        if figure_id and (not product.figure_id or str(product.figure_id).upper().startswith("VINT-")):
                            product.figure_id = figure_id
                        if is_primary_row:
                            product.name = name
                            product.sub_category = sub_category
                            if wave_str:
                                product.variant_name = wave_str
                            processed_fids_primary.add(figure_id)

                        if not product.image_url and image_url:
                            product.image_url = image_url

                        if resolved_path:
                            stem_to_product_id[Path(resolved_path).stem] = product.id
                            cache_image_locally(resolved_path, product.id)

                        if retail_val > 0 and (is_primary_row or not product.retail_price):
                            product.retail_price = retail_val
                        if avg_us > 0 and (is_primary_row or not product.avg_p2p_price_us):
                            product.avg_p2p_price_us = avg_us
                        if p25_norm > 0 and (is_primary_row or not product.p25_p2p_price):
                            product.p25_p2p_price = p25_norm
                            product.p25_price = p25_norm
                        if year_int and (is_primary_row or not product.release_year):
                            product.release_year = year_int

                        if pd.notna(row.get("Popularity")) and str(row.get("Popularity")).strip() != "":
                            pop_val = int(float(row.get("Popularity")))
                            if pop_val > 0 and (is_primary_row or not product.popularity_score):
                                product.popularity_score = pop_val
                        if pd.notna(row.get("Momentum")) and str(row.get("Momentum")).strip() != "":
                            mom_val = float(row.get("Momentum"))
                            if mom_val > 0 and ((is_primary_row and mom_val != 1.0) or not product.market_momentum):
                                product.market_momentum = mom_val

                        existing_clean_upc = clean_barcode_string(product.upc)
                        if clean_upc and (is_primary_row or not existing_clean_upc):
                            product.upc = clean_upc
                        elif existing_clean_upc != product.upc:
                            product.upc = existing_clean_upc

                        existing_clean_asin = clean_barcode_string(product.asin)
                        if clean_asin and (is_primary_row or not existing_clean_asin):
                            product.asin = clean_asin
                        elif existing_clean_asin != product.asin:
                            product.asin = existing_clean_asin

                        product.is_vintage = True
                        sync_product_market_stats_in_session(session, product)

                    # 2. ALIAS LAYER
                    if detail_link:
                        alias = session.query(ProductAliasModel).filter_by(source_url=detail_link).first()
                        if not alias:
                            session.add(
                                ProductAliasModel(
                                    product_id=product.id,
                                    source_url=detail_link,
                                    confirmed=True,
                                )
                            )

                    # 3. COLLECTION SEEDING (ONLY when enabled / empty bootstrap)
                    if effective_seed_collection:
                        adquirido = str(row.get("Adquirido", "No")).strip().upper()
                        is_acquired = adquirido.startswith("S") or adquirido in ["YES", "TRUE", "1", "1.0"]
                        if is_acquired:
                            exists = (
                                session.query(CollectionItemModel)
                                .filter_by(product_id=product.id, owner_id=target_user.id)
                                .first()
                            )
                            if not exists:
                                session.add(
                                    CollectionItemModel(
                                        product_id=product.id,
                                        owner_id=target_user.id,
                                        acquired=True,
                                        condition="MOC" if target_user.username == "David" else "New",
                                        notes=f"Imported from Vintage Checklist ({sheet})",
                                    )
                                )
                                total_collected += 1

                session.commit()

            CatalogDiscrepancyAuditor.audit_and_reconcile(
                session,
                is_vintage=True,
                active_af411_ids=seen_canonical_ids if len(seen_canonical_ids) >= 50 else None,
                commit=True,
            )

            logger.info(
                f"✅ Vintage Migration Summary: {total_imported} vintage products imported, "
                f"{total_collected} collected items seeded (seed_collection={effective_seed_collection})."
            )
            return stem_to_product_id

    except Exception as e:
        logger.error(f"❌ Vintage Migration Error: {e}")
        session.rollback()
        raise

if __name__ == "__main__":
    db_url = settings.DATABASE_URL
    engine = create_engine(db_url)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    
    project_root = Path(__file__).resolve().parent.parent
    excel_path = project_root / "data" / "MOTU" / "lista_vintage.xlsx"
    
    if not excel_path.exists():
        logger.error(f"Excel file not found at {excel_path}")
        sys.exit(1)
        
    migrate_excel_to_db(str(excel_path), session)
    session.close()
