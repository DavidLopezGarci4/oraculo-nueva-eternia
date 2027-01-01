from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import openpyxl
import pandas as pd
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from scripts.phase0_migration import migrate_excel_to_db
from src.application.services.catalog_consolidation_service import (
    CatalogDiscrepancyAuditor,
    clean_barcode_string,
    consolidate_all_duplicate_offers,
    merge_products_atomic,
    resolve_canonical_af411_id,
)
from src.application.services.catalog_excel_service import (
    EXCEL_COLUMNS,
    PERSONAL_EXCEL_COLUMNS,
    UNACQUIRED_EXCEL_COLUMNS,
    UNACQUIRED_SHEET_NAME,
    CatalogExcelService,
)
from src.application.services.excel_manager import ExcelManager
from src.application.services.guardian_service import GuardianService
from src.domain.models import (
    Base,
    CollectionItemModel,
    KaizenInsightModel,
    OfferModel,
    PriceHistoryModel,
    ProductAliasModel,
    ProductModel,
    ProductMonthlyStatsModel,
    UserModel,
)
from src.infrastructure.collectors.personal_collection import combine_sections


def _make_fk_sqlite_session():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)


def test_triple_af411_id_extraction_and_swapped_missing_upc_asin_dedup():
    # Rescues ID from AF411 image URL even when figure_id is empty or provisional ORIG-*
    cid1, disc1 = resolve_canonical_af411_id(
        figure_id="ORIG-9999",
        image_url="https://www.actionfigure411.com/masters-of-the-universe/images/panthor-version-2-13005.jpg",
    )
    assert cid1 == "13005"
    assert disc1 is False

    # Detects and corrects checkbox discrepancy using verified AF411 image/detail ID
    cid2, disc2 = resolve_canonical_af411_id(
        figure_id="99999",
        image_url="https://www.actionfigure411.com/masters-of-the-universe/images/man-at-arms-movie-13977.jpg",
        detail_link="https://www.actionfigure411.com/masters-of-the-universe/origins/man-at-arms-movie-13977.php",
    )
    assert cid2 == "13977"
    assert disc2 is True

    assert clean_barcode_string(887961875355.0) == "887961875355"
    assert clean_barcode_string("887961875355.0") == "887961875355"
    assert clean_barcode_string("88796187535") == "088796187535"  # Restores stripped leading 0 on 11-digit UPC-A

    # Old workbook had #13977 in Action Figures with wrong swapped UPC, #13225 in Action Figures with valid ASIN,
    # and cross-subline He-Man #2393 in Action Figures + He-Man #11290 in Thundercats.
    sections_old = [
        (
            "Origins Action Figures Checklist",
            pd.DataFrame([
                {
                    "Adquirido": "Sí",
                    "Name": "He-Man",
                    "Wave": "1",
                    "Year": "2020",
                    "UPC": "887961875348.0",
                    "ASIN": "B0896X4M9T",
                    "Avg": 16.02,
                    "Currency": "USD",
                    "Image URL": "https://www.actionfigure411.com/masters-of-the-universe/images/he-man-2393.jpg",
                    "Figure ID": "2393",
                },
                {
                    "Adquirido": "Sí",
                    "Name": "Man-At-Arms (Movie)",
                    "Wave": "",
                    "Year": "2026",
                    "UPC": "194735350827",
                    "ASIN": "",
                    "Avg": 0.0,
                    "Currency": "USD",
                    "Image URL": "https://www.actionfigure411.com/masters-of-the-universe/images/man-at-arms-movie-13977.jpg",
                    "Figure ID": "13977",
                },
                {
                    "Adquirido": "Sí",
                    "Name": "Roboto (200x - Cartoon Collection - Deluxe)",
                    "Wave": "30",
                    "Year": "2026",
                    "UPC": "194735333349",
                    "ASIN": "B0FJ25MN3Z",
                    "Avg": 29.50,
                    "Currency": "USD",
                    "Image URL": "https://www.actionfigure411.com/masters-of-the-universe/images/roboto-13225.jpg",
                    "Figure ID": "13225",
                },
            ]),
        ),
        ("Origins Deluxe Checklist", pd.DataFrame()),
        ("Origins Exclusives Checklist", pd.DataFrame()),
        ("Thundercats Crossover Checklist", pd.DataFrame()),
    ]

    # Fresh AF411 scrape moved #13977 to Exclusives (fixing UPC), moved #13225 to Deluxe (renaming & skipping detail ASIN/Avg),
    # and keeps He-Man in both Origins (#2393) and Thundercats (#11290)
    sections_new = [
        (
            "Origins Action Figures Checklist",
            pd.DataFrame([
                {
                    "Adquirido": "No",
                    "Name": "He-Man",
                    "Wave": "1",
                    "Year": "2020",
                    "UPC": "",
                    "ASIN": "",
                    "Avg": 0.0,
                    "Currency": "USD",
                    "Detail Link": "https://www.actionfigure411.com/masters-of-the-universe/origins/he-man-2393.php",
                    "Figure ID": "2393",
                }
            ]),
        ),
        (
            "Origins Deluxe Checklist",
            pd.DataFrame([
                {
                    "Adquirido": "No",
                    "Name": "Roboto (200x - Cartoon Collection)",
                    "Wave": "32",
                    "Year": "2026",
                    "UPC": "",
                    "ASIN": "",
                    "Avg": 0.0,
                    "Currency": "USD",
                    "Detail Link": "https://www.actionfigure411.com/masters-of-the-universe/origins-deluxe/roboto-13225.php",
                    "Figure ID": "",  # Rescued from Detail Link!
                }
            ]),
        ),
        (
            "Origins Exclusives Checklist",
            pd.DataFrame([
                {
                    "Adquirido": "No",
                    "Name": "Man-At-Arms (Movie)",
                    "Wave": "Target",
                    "Year": "2026",
                    "UPC": "194735350858",
                    "ASIN": "B0H6GPWTKG",
                    "Avg": 31.0,
                    "Currency": "USD",
                    "Detail Link": "https://www.actionfigure411.com/masters-of-the-universe/origins-exclusives/man-at-arms-movie-13977.php",
                    "Figure ID": "13977",
                }
            ]),
        ),
        (
            "Thundercats Crossover Checklist",
            pd.DataFrame([
                {
                    "Adquirido": "No",
                    "Name": "He-Man",
                    "Wave": "2",
                    "Year": "2025",
                    "UPC": "",
                    "ASIN": "B0DPQH7LYT",
                    "Avg": 23.0,
                    "Currency": "USD",
                    "Detail Link": "https://www.actionfigure411.com/masters-of-the-universe/thundercats/he-man-11290.php",
                    "Figure ID": "11290",
                }
            ]),
        ),
    ]

    merged = dict(combine_sections(sections_new, sections_old))

    # 1. Action Figures now ONLY has He-Man (#2393); #13977 and #13225 vanished from Action Figures!
    af_df = merged["Origins Action Figures Checklist"]
    assert list(af_df["Figure ID"]) == ["2393"]
    assert af_df.iloc[0]["UPC"] == "887961875348"

    # 2. Deluxe has Roboto (#13225) with updated Name & Wave, AND preserved ASIN + Avg from old row!
    dx_df = merged["Origins Deluxe Checklist"]
    assert list(dx_df["Figure ID"]) == ["13225"]
    assert dx_df.iloc[0]["Name"] == "Roboto (200x - Cartoon Collection)"
    assert dx_df.iloc[0]["ASIN"] == "B0FJ25MN3Z"
    assert float(dx_df.iloc[0]["Avg"]) == 29.50

    # 3. Exclusives has Man-At-Arms (#13977) with corrected UPC
    ex_df = merged["Origins Exclusives Checklist"]
    assert list(ex_df["Figure ID"]) == ["13977"]
    assert ex_df.iloc[0]["UPC"] == "194735350858"
    assert ex_df.iloc[0]["ASIN"] == "B0H6GPWTKG"

    # 4. Cross-subline He-Man in Thundercats keeps clean Name 'He-Man' without artificial suffixes
    tc_df = merged["Thundercats Crossover Checklist"]
    assert list(tc_df["Figure ID"]) == ["11290"]
    assert tc_df.iloc[0]["Name"] == "He-Man"


def test_atomic_product_merge_preserves_user_collections_prices_monthly_stats_and_dedups_offers():
    SessionLocal = _make_fk_sqlite_session()
    now = datetime(2026, 12, 12, 10, 0, 0)

    with SessionLocal() as db:
        david = UserModel(id=2, username="David", email="d@e.com", hashed_password="pw", role="admin")
        loan = UserModel(id=5, username="Lo-An", email="l@e.com", hashed_password="pw", role="viewer")
        db.add_all([david, loan])

        source = ProductModel(
            name="Bad to the Bone (Temp)",
            figure_id="ORIG-500",
            sub_category="Beasts, Vehicles and Playsets",
            upc="887961111111.0",
            asin="B0TEMP0001",
            avg_p2p_price_us=45.0,
            is_vintage=False,
        )
        target = ProductModel(
            name="Bad to the Bone",
            figure_id="15000",
            sub_category="Beasts, Vehicles and Playsets",
            upc=None,
            asin=None,
            avg_p2p_price_us=0.0,
            is_vintage=False,
        )
        db.add_all([source, target])
        db.flush()

        # User collection items with manual prices, grading, condition & custom notes
        db.add_all([
            CollectionItemModel(
                product_id=source.id,
                owner_id=david.id,
                acquired=True,
                condition="Loose",
                grading=8.5,
                purchase_price=38.50,
                notes="Comprado en feria coleccionismo",
                acquired_at=now - timedelta(days=30),
            ),
            CollectionItemModel(
                product_id=source.id,
                owner_id=loan.id,
                acquired=True,
                condition="MOC",
                grading=9.5,
                purchase_price=29.99,
                notes="Regalo",
                acquired_at=now - timedelta(days=20),
            ),
            # Target already had a wishlist entry (acquired=False, price=0) for Lo-An
            CollectionItemModel(
                product_id=target.id,
                owner_id=loan.id,
                acquired=False,
                condition="MOC",
                grading=10.0,
                purchase_price=0.0,
                notes=None,
                acquired_at=now - timedelta(days=5),
            ),
        ])

        # Duplicate Tradeinn offers across source and target (with trailing slash / query param)
        o1 = OfferModel(
            product_id=source.id,
            shop_name="Tradeinn (Techinn)",
            price=22.99,
            min_price=22.99,
            max_price=22.99,
            url="https://www.tradeinn.com/techinn/es/bad-to-the-bone/142000/p/",
            is_available=True,
            source_type="Retail",
            first_seen_at=now - timedelta(days=15),
            last_seen=now - timedelta(days=10),
        )
        o2 = OfferModel(
            product_id=target.id,
            shop_name="Tradeinn (Techinn)",
            price=13.99,
            min_price=13.99,
            max_price=13.99,
            url="https://www.tradeinn.com/techinn/es/bad-to-the-bone/142000/p?utm_source=feed",
            is_available=True,
            source_type="Retail",
            first_seen_at=now - timedelta(days=5),
            last_seen=now,
        )
        o3_p2p = OfferModel(
            product_id=source.id,
            shop_name="Vinted",
            price=35.00,
            min_price=35.00,
            max_price=35.00,
            url="https://www.vinted.es/items/999888",
            is_available=True,
            source_type="Peer-to-Peer",
            first_seen_at=now - timedelta(days=3),
            last_seen=now,
        )
        db.add_all([o1, o2, o3_p2p])
        db.flush()

        db.add_all([
            PriceHistoryModel(offer_id=o1.id, price=22.99, recorded_at=now - timedelta(days=15)),
            PriceHistoryModel(offer_id=o2.id, price=13.99, recorded_at=now - timedelta(days=1)),
            PriceHistoryModel(offer_id=o3_p2p.id, price=35.00, recorded_at=now - timedelta(days=3)),
        ])

        # ProductMonthlyStats (>6M history) with PRAGMA foreign_keys=ON (ON DELETE CASCADE active!)
        db.add_all([
            ProductMonthlyStatsModel(
                product_id=source.id,
                year=2025,
                month=3,
                source_type="Peer-to-Peer",
                avg_price=40.0,
                median_price=40.0,
                min_price=36.0,
                max_price=44.0,
                std_dev_price=2.0,
                p25_price=38.0,
                p75_price=42.0,
                offers_count=4,
            ),
            ProductMonthlyStatsModel(
                product_id=source.id,
                year=2025,
                month=4,
                source_type="Retail",
                avg_price=20.0,
                median_price=20.0,
                min_price=18.0,
                max_price=22.0,
                std_dev_price=1.0,
                p25_price=19.0,
                p75_price=21.0,
                offers_count=2,
            ),
            ProductMonthlyStatsModel(
                product_id=target.id,
                year=2025,
                month=4,
                source_type="Retail",
                avg_price=14.0,
                median_price=14.0,
                min_price=14.0,
                max_price=14.0,
                std_dev_price=0.0,
                p25_price=14.0,
                p75_price=14.0,
                offers_count=1,
            ),
        ])
        db.commit()

        target_id = target.id
        merge_products_atomic(db, source.id, target_id, commit=True)

        refreshed = db.query(ProductModel).filter_by(id=target_id).first()
        assert refreshed is not None
        assert refreshed.upc == "887961111111"
        assert refreshed.asin == "B0TEMP0001"
        assert refreshed.avg_p2p_price_us == 45.0
        # 100% EU P2P (35.0) sin peso estadounidense
        assert refreshed.avg_market_price == 35.0

        # Offers: duplicate Tradeinn URL collapsed into 1 row + 1 Vinted row = 2 offers total
        final_offers = db.query(OfferModel).filter_by(product_id=target_id).all()
        assert len(final_offers) == 2
        tradeinn_off = next(o for o in final_offers if "tradeinn" in o.url)
        assert tradeinn_off.price == 13.99
        assert tradeinn_off.min_price == 13.99
        assert tradeinn_off.max_price == 22.99
        thist = db.query(PriceHistoryModel).filter_by(offer_id=tradeinn_off.id).all()
        assert sorted(h.price for h in thist) == [13.99, 22.99]

        # Monthly stats: ZERO rows lost to ON DELETE CASCADE! Both 2025-03 and weighted 2025-04 exist
        mstats = (
            db.query(ProductMonthlyStatsModel)
            .filter_by(product_id=target_id)
            .order_by(ProductMonthlyStatsModel.month.asc())
            .all()
        )
        assert len(mstats) == 2
        assert mstats[0].month == 3 and mstats[0].offers_count == 4
        assert mstats[1].month == 4 and mstats[1].offers_count == 3
        assert mstats[1].min_price == 14.0 and mstats[1].max_price == 22.0
        assert mstats[1].avg_price == 18.0  # (20*2 + 14*1) / 3

        # User collection items & manual prices 100% preserved!
        d_col = db.query(CollectionItemModel).filter_by(product_id=target_id, owner_id=david.id).one()
        assert d_col.acquired is True
        assert d_col.purchase_price == 38.50
        assert d_col.condition == "Loose"
        assert d_col.grading == 8.5
        assert d_col.notes == "Comprado en feria coleccionismo"

        l_col = db.query(CollectionItemModel).filter_by(product_id=target_id, owner_id=loan.id).one()
        assert l_col.acquired is True  # Upgraded from wish without losing owned state!
        assert l_col.purchase_price == 29.99
        assert l_col.grading == 9.5
        assert l_col.notes == "Regalo"


def test_phase0_migration_protects_eu_market_price_us_benchmarks_and_user_collections(tmp_path):
    SessionLocal = _make_fk_sqlite_session()

    excel_file = tmp_path / "lista_MOTU.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Origins_Action_Figures_Checklis"
    ws.append(["Origins Action Figures Checklist"])
    ws.append([
        "Adquirido", "Name", "Wave", "Year", "Retail", "Popularity", "Momentum",
        "ASIN", "UPC", "US MSRP", "Imagen", "Image Path", "Image URL", "Detail Link",
        "Avg", "Currency", "Figure ID",
    ])
    # Row 1: Updated valid row for #13222 (Teela 200x), Adquirido="Sí" in stale Excel even though David deleted it in Fortress!
    ws.append([
        "Sí", "Teela (200x - Cartoon Collection)", "32", 2026, "$19.99", 500, 1.1,
        "", 194735333257.0, 19.99, "Ver Imagen", "", "https://actionfigure411.com/images/teela-13222.jpg",
        "https://actionfigure411.com/origins/teela-13222.php", 25.00, "USD", 13222,
    ])
    # Row 2: Stale duplicate phantom row at bottom of sheet with Avg=0 (previously clobbered avg_p2p_price_us to 0.0!)
    ws.append([
        "Sí", "Teela (200x)", "", 2026, "$19.99", 0, 1.0,
        "B0FHKLMW62", 194735333257.0, 19.99, "", "", "",
        "https://actionfigure411.com/origins/teela-13222.php", 0.0, "USD", 13222,
    ])
    wb.save(excel_file)

    with SessionLocal() as db:
        david = UserModel(id=2, username="David", email="d@e.com", hashed_password="pw", role="admin")
        p_kept = ProductModel(name="He-Man", figure_id="2393", sub_category="Origins", is_vintage=False)
        p_teela = ProductModel(
            name="Teela (200x)",
            figure_id="13222",
            sub_category="Origins",
            avg_p2p_price_us=0.0,
            avg_p2p_price_eu=30.0,
            avg_market_price=0.0,
            is_vintage=False,
        )
        db.add_all([david, p_kept, p_teela])
        db.flush()

        # David owns He-Man (#2393) with manual price 42.00, and does NOT own Teela (#13222)
        db.add(
            CollectionItemModel(
                product_id=p_kept.id,
                owner_id=david.id,
                acquired=True,
                purchase_price=42.00,
                condition="MOC",
                grading=9.0,
            )
        )
        # Teela has an active EU P2P offer at 30.00 EUR
        db.add(
            OfferModel(
                product_id=p_teela.id,
                shop_name="Wallapop",
                price=30.0,
                url="https://es.wallapop.com/item/teela-200x",
                is_available=True,
                source_type="Peer-to-Peer",
            )
        )
        db.commit()

        migrate_excel_to_db(str(excel_file), db)

        teela = db.query(ProductModel).filter_by(figure_id="13222").one()
        assert teela.name == "Teela (200x - Cartoon Collection)"
        assert teela.variant_name == "32"
        assert teela.upc == "194735333257"
        assert teela.asin == "B0FHKLMW62"  # Coalesced from old row when top row had empty ASIN!
        assert teela.avg_p2p_price_us == 23.0  # 25.00 USD * 0.92, NOT clobbered to 0.0 by bottom row!
        # 100% EU P2P (30.00 EUR) sin contaminación de EE. UU.
        assert teela.avg_market_price == 30.0

        # Zombie resurrection prevented: Teela was NOT added to David's collection, and He-Man price 42.00 is intact
        david_items = db.query(CollectionItemModel).filter_by(owner_id=david.id).all()
        assert len(david_items) == 1
        assert david_items[0].product_id == p_kept.id
        assert david_items[0].purchase_price == 42.00


def test_canonical_supabase_to_excel_multiuser_isolation_and_vintage_export(tmp_path, monkeypatch):
    SessionLocal = _make_fk_sqlite_session()

    with SessionLocal() as db:
        admin = UserModel(id=1, username="admin", email="a@e.com", hashed_password="pw", role="admin")
        david = UserModel(id=2, username="David", email="d@e.com", hashed_password="pw", role="admin")
        loan = UserModel(id=5, username="Lo-An", email="l@e.com", hashed_password="pw", role="viewer")
        db.add_all([admin, david, loan])

        p_orig_heman = ProductModel(
            name="He-Man",
            figure_id="2393",
            sub_category="Origins",
            upc="887961875348.0",
            image_url="https://demo.supabase.co/he-man-2393.webp",
            is_vintage=False,
        )
        p_tc_heman = ProductModel(
            name="He-Man",
            figure_id="11290",
            sub_category="Thundercats Crossover",
            asin="B0DPQH7LYT",
            image_url="https://demo.supabase.co/he-man-11290.webp",
            is_vintage=False,
        )
        p_custom = ProductModel(
            name="Bad to the Bone",
            figure_id="ORIG-4000",
            sub_category="BEASTS, VEHICLES AND PLAYSETS",
            is_vintage=False,
        )
        p_vint = ProductModel(
            name="King Randor",
            figure_id="3972",
            sub_category="Masters of the Universe Vintage",
            is_vintage=True,
        )
        db.add_all([p_orig_heman, p_tc_heman, p_custom, p_vint])
        db.flush()

        # David owns Origins He-Man + Custom; Lo-An owns ONLY Thundercats He-Man + Vintage King Randor
        db.add_all([
            CollectionItemModel(product_id=p_orig_heman.id, owner_id=david.id, acquired=True, purchase_price=18.0),
            CollectionItemModel(product_id=p_custom.id, owner_id=david.id, acquired=True, purchase_price=95.0),
            CollectionItemModel(product_id=p_tc_heman.id, owner_id=loan.id, acquired=True),
            CollectionItemModel(product_id=p_vint.id, owner_id=loan.id, acquired=True),
        ])
        db.commit()

        david_xlsx = tmp_path / "david.xlsx"
        loan_xlsx = tmp_path / "loan.xlsx"
        loan_vint_xlsx = tmp_path / "loan_vintage.xlsx"

        CatalogExcelService.export_excel_from_db(db, david_xlsx, user_id=david.id, is_vintage=False)
        CatalogExcelService.export_excel_from_db(db, loan_xlsx, user_id=loan.id, is_vintage=False)
        CatalogExcelService.export_excel_from_db(db, loan_vint_xlsx, user_id=loan.id, is_vintage=True)

        # Verify David's Excel: 3 modern rows across their canonical sheets, 2 'Sí', clean UPC string, web hyperlink
        wb_d = openpyxl.load_workbook(david_xlsx)
        ws_orig = wb_d["Origins_Action_Figures_Checklis"]
        assert ws_orig.cell(3, 1).value == "Sí"
        assert ws_orig.cell(3, 2).value == "He-Man"
        assert ws_orig.cell(3, 9).value == "887961875348"  # Text string, no '.0'!
        assert ws_orig.cell(3, 11).hyperlink is not None
        assert "https://demo.supabase.co/he-man-2393.webp" in ws_orig.cell(3, 11).hyperlink.target

        ws_tc = wb_d["Thundercats_Crossover_Checklist"]
        assert ws_tc.cell(3, 1).value == "No"
        assert ws_tc.cell(3, 2).value == "He-Man"  # Same Name allowed across distinct sub-lines!

        ws_beasts = wb_d["Origins_Beasts_Vehicles_and_Pla"]
        assert ws_beasts.cell(3, 1).value == "Sí"
        assert ws_beasts.cell(3, 2).value == "Bad to the Bone"
        wb_d.close()

        # Verify Lo-An's Modern Excel: 0 leaked 'Sí' from David, only Thundercats He-Man is 'Sí'
        wb_l = openpyxl.load_workbook(loan_xlsx)
        assert wb_l["Origins_Action_Figures_Checklis"].cell(3, 1).value == "No"
        assert wb_l["Origins_Beasts_Vehicles_and_Pla"].cell(3, 1).value == "No"
        assert wb_l["Thundercats_Crossover_Checklist"].cell(3, 1).value == "Sí"
        wb_l.close()

        # Verify Lo-An's Vintage Excel works without any disk template!
        wb_lv = openpyxl.load_workbook(loan_vint_xlsx)
        ws_v = wb_lv["Masters_of_the_Universe_Vintage"]
        assert ws_v.cell(3, 1).value == "Sí"
        assert ws_v.cell(3, 2).value == "King Randor"
        wb_lv.close()

        # Verify ExcelManager turns deleted Fortress items back to 'No'
        db.query(CollectionItemModel).filter_by(owner_id=david.id, product_id=p_custom.id).delete()
        db.commit()
        mgr = ExcelManager(str(david_xlsx))
        assert mgr.sync_acquisitions_from_db(david.id, is_vintage=False, db_session=db) is True
        wb_d2 = openpyxl.load_workbook(david_xlsx)
        assert wb_d2["Origins_Beasts_Vehicles_and_Pla"].cell(3, 1).value == "No"
        wb_d2.close()


def test_discrepancy_auditor_merges_provisional_and_flags_ambiguous_near_duplicates():
    SessionLocal = _make_fk_sqlite_session()

    with SessionLocal() as db:
        david = UserModel(id=2, username="David", email="d@e.com", hashed_password="pw", role="admin")
        db.add(david)

        # 1. Provisional ORIG-901 matching official #16001 in same sub-line (even without matching UPC/ASIN)
        prov = ProductModel(name="Shadow Weaver (200x)", figure_id="ORIG-901", sub_category="Origins", is_vintage=False)
        off_prod = ProductModel(
            name="Shadow Weaver (200x)",
            figure_id="16001",
            sub_category="Origins",
            upc="194735999999",
            is_vintage=False,
        )
        # 2. Ambiguous collision: two active official IDs with identical Name in same sub-line & missing codes
        amb1 = ProductModel(name="Mystery Warrior", figure_id="17001", sub_category="Origins Deluxe", is_vintage=False)
        amb2 = ProductModel(name="Mystery Warrior", figure_id="17002", sub_category="Origins Deluxe", is_vintage=False)
        # 3. Legitimate distinct series variants ('Cartoon Collection' vs '200x - Cartoon Collection') -> NOT flagged
        legit1 = ProductModel(name="Stratos (Cartoon Collection)", figure_id="8404", sub_category="Origins", is_vintage=False)
        legit2 = ProductModel(name="Stratos (200x - Cartoon Collection)", figure_id="12171", sub_category="Origins", is_vintage=False)

        db.add_all([prov, off_prod, amb1, amb2, legit1, legit2])
        db.flush()
        db.add(CollectionItemModel(product_id=prov.id, owner_id=david.id, acquired=True, purchase_price=27.50))
        db.commit()

        res = CatalogDiscrepancyAuditor.audit_and_reconcile(db, is_vintage=False, commit=True)
        assert len(res["auto_merged"]) == 1
        assert res["auto_merged"][0]["target_id"] == off_prod.id

        # David's purchase_price moved intact onto #16001
        col = db.query(CollectionItemModel).filter_by(owner_id=david.id, product_id=off_prod.id).one()
        assert col.purchase_price == 27.50

        # Ambiguous intra-subline duplicate flagged in KaizenInsightModel AND SystemConfigModel, legit 200x variant untouched
        insights = db.query(KaizenInsightModel).filter_by(target_type="catalog_duplicate").all()
        assert len(insights) == 1
        assert "Mystery Warrior" in insights[0].description


def test_repository_add_offer_deduplicates_uncommitted_and_slash_variant_urls():
    from src.infrastructure.repositories.product import ProductRepository

    SessionLocal = _make_fk_sqlite_session()
    with SessionLocal() as db:
        prod = ProductModel(name="Spikor (Sketchbook)", figure_id="11413", sub_category="Origins Exclusives", is_vintage=False)
        db.add(prod)
        db.flush()

        repo = ProductRepository(db)
        off1, _ = repo.add_offer(
            prod,
            {
                "shop_name": "Tradeinn (Techinn)",
                "price": 22.99,
                "url": "https://www.tradeinn.com/techinn/es/spikor-sketchbook/142001/p/",
                "is_available": True,
                "source_type": "Retail",
            },
            commit=False,
        )
        # Second offer in same uncommitted batch with query string & price drop must update off1, NOT create a 2nd row!
        off2, _ = repo.add_offer(
            prod,
            {
                "shop_name": "Tradeinn (Techinn)",
                "price": 13.99,
                "url": "https://www.tradeinn.com/techinn/es/spikor-sketchbook/142001/p?utm_medium=affiliate",
                "is_available": True,
                "source_type": "Retail",
            },
            commit=False,
        )
        db.commit()

        assert off1.id == off2.id
        all_offs = db.query(OfferModel).filter_by(product_id=prod.id).all()
        assert len(all_offs) == 1
        assert all_offs[0].price == 13.99
        assert all_offs[0].min_price == 13.99
        assert all_offs[0].max_price == 22.99
        hist = db.query(PriceHistoryModel).filter_by(offer_id=off1.id).all()
        assert sorted(h.price for h in hist) == [13.99, 22.99]


def test_cors_exposes_content_disposition_for_per_user_excel_filenames():
    from fastapi.middleware.cors import CORSMiddleware
    from src.interfaces.api.main import app

    cors_middlewares = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors_middlewares) == 1
    expose_headers = cors_middlewares[0].kwargs.get("expose_headers") or []
    assert "Content-Disposition" in expose_headers


def test_guardian_excel_export_endpoints_per_user_fortaleza_and_config_isolation(client, monkeypatch, tmp_path):
    import io
    from openpyxl import load_workbook
    from tests.conftest import API_KEY
    import src.interfaces.api.routers.collection as collection_router_mod
    from src.application.services.guardian_service import GuardianService

    # Route temporary exports to isolated tmp_path so tests leave zero files in data/temp_exports
    orig_modern = GuardianService.export_collection_to_excel
    orig_vintage = GuardianService.export_vintage_collection_to_excel

    def _read_xlsx_rows(raw_bytes: bytes) -> tuple[list[str], list[dict[str, object]]]:
        wb = load_workbook(io.BytesIO(raw_bytes))
        all_headers: list[str] = []
        parsed_rows: list[dict[str, object]] = []
        for sname in wb.sheetnames:
            ws = wb[sname]
            rows = list(ws.iter_rows(values_only=True))
            header_idx = next(
                (i for i, r in enumerate(rows[:5]) if r and "Name" in r and "Figure ID" in r),
                None,
            )
            if header_idx is None:
                continue
            headers = [str(c or "").strip() for c in rows[header_idx]]
            if not all_headers:
                all_headers = headers
            for r in rows[header_idx + 1 :]:
                if not r or not any(r):
                    continue
                parsed_rows.append(dict(zip(headers, r)))
        wb.close()
        return all_headers, parsed_rows

    def _count_owned_in_xlsx_bytes(raw_bytes: bytes) -> tuple[int, set[str]]:
        _, rows = _read_xlsx_rows(raw_bytes)
        owned_fids: set[str] = {
            str(r.get("Figure ID") or "").strip()
            for r in rows
            if str(r.get("Adquirido") or "").strip() == "Sí"
        }
        return len(rows), owned_fids

    # 1. Unauthenticated download is blocked (401)
    unauth = client.get("/api/guardian/export/excel")
    assert unauth.status_code == 401

    # 2. Register two distinct users: hero_alpha & hero_beta (viewer role)
    alpha_acc = {"username": "HeroAlpha", "email": "heroalpha@test.com", "password": "alpha-password-123"}
    beta_acc = {"username": "HeroBeta", "email": "herobeta@test.com", "password": "beta-password-123"}
    for acc in (alpha_acc, beta_acc):
        r = client.post("/api/auth/register", json=acc)
        assert r.status_code == 200, r.text

    alpha_login = client.post("/api/auth/login", json={"email": alpha_acc["email"], "password": alpha_acc["password"]}).json()
    beta_login = client.post("/api/auth/login", json={"email": beta_acc["email"], "password": beta_acc["password"]}).json()
    alpha_id = alpha_login["user"]["id"]
    beta_id = beta_login["user"]["id"]
    beta_headers = {"Authorization": f"Bearer {beta_login['access_token']}"}

    # Promote HeroAlpha to admin (simulating David/admin in Configuración) and seed Modern + Vintage collections
    from src.interfaces.api.deps import create_access_token, invalidate_user_auth_cache

    with collection_router_mod.SessionCloud() as db:
        alpha_user = db.query(UserModel).filter(UserModel.id == alpha_id).one()
        alpha_user.role = "admin"
        mod_a = ProductModel(name="He-Man Alpha", figure_id="91001", sub_category="Origins", is_vintage=False)
        mod_b = ProductModel(name="Skeletor Beta", figure_id="91002", sub_category="Origins", is_vintage=False)
        vint_b = ProductModel(
            name="Battle Cat Vintage",
            figure_id="92001",
            sub_category="Masters of the Universe Vintage",
            is_vintage=True,
        )
        vint_unowned = ProductModel(
            name="Panthor Vintage",
            figure_id="92002",
            sub_category="Masters of the Universe Vintage",
            is_vintage=True,
        )
        db.add_all([mod_a, mod_b, vint_b, vint_unowned])
        db.flush()
        db.add_all([
            CollectionItemModel(
                product_id=mod_a.id,
                owner_id=alpha_id,
                acquired=True,
                purchase_price=25.0,
                condition="MOC",
                grading=9.5,
                notes="Alpha secreto",
                acquired_at=datetime(2026, 4, 1, 10, 0, 0),
            ),
            # HeroBeta wishes mod_a (must NOT leak Alpha's price/notes and must NOT emit acquired_at/condition/grading)
            CollectionItemModel(
                product_id=mod_a.id,
                owner_id=beta_id,
                acquired=False,
                purchase_price=0.0,
                notes="Buscar en oferta",
                acquired_at=datetime(2026, 6, 1, 10, 0, 0),
            ),
            CollectionItemModel(
                product_id=mod_b.id,
                owner_id=beta_id,
                acquired=True,
                purchase_price=30.0,
                condition="Loose",
                grading=8.5,
                notes="Completo con armadura",
                acquired_at=datetime(2026, 5, 14, 12, 0, 0),
            ),
            CollectionItemModel(
                product_id=vint_b.id,
                owner_id=beta_id,
                acquired=True,
                purchase_price=95.0,
                condition="New",
                grading=9.0,
                notes="Caja francesa",
                acquired_at=datetime(2026, 7, 20, 9, 30, 0),
            ),
        ])
        db.commit()

    invalidate_user_auth_cache(alpha_id)
    admin_headers = {"Authorization": f"Bearer {create_access_token(alpha_id, 'admin')}"}

    def _patched_modern(db, uid, include_personal: bool = False):
        user = db.query(UserModel).filter(UserModel.id == uid).first()
        uname = user.username if user else f"user_{uid}"
        ptag = "_Personal" if include_personal else ""
        out = tmp_path / f"Coleccion_{uname}{ptag}_20261212.xlsx"
        CatalogExcelService.export_excel_from_db(
            db,
            out,
            user_id=uid,
            is_vintage=False,
            include_personal=include_personal,
            reference_excel_path=None,
        )
        return str(out)

    def _patched_vintage(db, uid, include_personal: bool = False):
        user = db.query(UserModel).filter(UserModel.id == uid).first()
        uname = user.username if user else f"user_{uid}"
        ptag = "_Personal" if include_personal else ""
        out = tmp_path / f"Coleccion_Vintage_{uname}{ptag}_20261212.xlsx"
        CatalogExcelService.export_excel_from_db(
            db,
            out,
            user_id=uid,
            is_vintage=True,
            include_personal=include_personal,
            reference_excel_path=None,
        )
        return str(out)

    monkeypatch.setattr(GuardianService, "export_collection_to_excel", staticmethod(_patched_modern))
    monkeypatch.setattr(GuardianService, "export_vintage_collection_to_excel", staticmethod(_patched_vintage))

    try:
        # 3. Default export (unchecked) has strictly the 17 canonical AF411 columns
        resp_beta_mod = client.get(f"/api/guardian/export/excel?user_id={alpha_id}", headers=beta_headers)
        assert resp_beta_mod.status_code == 200
        assert "Coleccion_HeroBeta_" in resp_beta_mod.headers.get("content-disposition", "")
        assert "_Personal_" not in resp_beta_mod.headers.get("content-disposition", "")
        beta_default_headers, _ = _read_xlsx_rows(resp_beta_mod.content)
        assert beta_default_headers == EXCEL_COLUMNS
        _, beta_mod_owned = _count_owned_in_xlsx_bytes(resp_beta_mod.content)
        assert beta_mod_owned == {"91002"}

        resp_beta_vint = client.get("/api/guardian/export/excel/vintage", headers=beta_headers)
        assert resp_beta_vint.status_code == 200
        assert "Coleccion_Vintage_HeroBeta_" in resp_beta_vint.headers.get("content-disposition", "")
        beta_vint_headers, _ = _read_xlsx_rows(resp_beta_vint.content)
        assert beta_vint_headers == EXCEL_COLUMNS
        _, beta_vint_owned = _count_owned_in_xlsx_bytes(resp_beta_vint.content)
        assert beta_vint_owned == {"92001"}

        # 4. Enriched export (?include_personal=true) appends PERSONAL_EXCEL_COLUMNS with strict per-user scoping
        resp_beta_mod_pers = client.get(
            f"/api/guardian/export/excel?user_id={alpha_id}&include_personal=true",
            headers=beta_headers,
        )
        assert resp_beta_mod_pers.status_code == 200
        assert "Coleccion_HeroBeta_Personal_" in resp_beta_mod_pers.headers.get("content-disposition", "")
        mod_pers_headers, mod_pers_rows = _read_xlsx_rows(resp_beta_mod_pers.content)
        assert mod_pers_headers == EXCEL_COLUMNS + PERSONAL_EXCEL_COLUMNS
        by_fid_mod = {str(r["Figure ID"]): r for r in mod_pers_rows}
        # Owned item (91002)
        assert by_fid_mod["91002"]["Adquirido"] == "Sí"
        assert by_fid_mod["91002"]["Deseado"] == "No"
        assert float(by_fid_mod["91002"]["Precio Compra (EUR)"]) == 30.0
        assert by_fid_mod["91002"]["Fecha Compra"] == "2026-05-14"
        assert by_fid_mod["91002"]["Estado"] == "Loose"
        assert float(by_fid_mod["91002"]["Grading"]) == 8.5
        assert by_fid_mod["91002"]["Notas"] == "Completo con armadura"
        # Wishlist item (91001) — does not leak Alpha's data and leaves purchase date/condition/grading empty
        assert by_fid_mod["91001"]["Adquirido"] == "No"
        assert by_fid_mod["91001"]["Deseado"] == "Sí"
        assert by_fid_mod["91001"]["Precio Compra (EUR)"] in (None, "")
        assert by_fid_mod["91001"]["Fecha Compra"] in (None, "")
        assert by_fid_mod["91001"]["Estado"] in (None, "")
        assert by_fid_mod["91001"]["Grading"] in (None, "")
        assert by_fid_mod["91001"]["Notas"] == "Buscar en oferta"

        resp_beta_vint_pers = client.get(
            "/api/guardian/export/excel/vintage?include_personal=true",
            headers=beta_headers,
        )
        assert resp_beta_vint_pers.status_code == 200
        assert "Coleccion_Vintage_HeroBeta_Personal_" in resp_beta_vint_pers.headers.get("content-disposition", "")
        vint_pers_headers, vint_pers_rows = _read_xlsx_rows(resp_beta_vint_pers.content)
        assert vint_pers_headers == EXCEL_COLUMNS + PERSONAL_EXCEL_COLUMNS
        by_fid_vint = {str(r["Figure ID"]): r for r in vint_pers_rows}
        assert by_fid_vint["92001"]["Adquirido"] == "Sí"
        assert float(by_fid_vint["92001"]["Precio Compra (EUR)"]) == 95.0
        assert by_fid_vint["92001"]["Fecha Compra"] == "2026-07-20"
        assert by_fid_vint["92001"]["Estado"] == "New"
        assert float(by_fid_vint["92001"]["Grading"]) == 9.0
        assert by_fid_vint["92001"]["Notas"] == "Caja francesa"
        # Unowned vintage item (92002)
        assert by_fid_vint["92002"]["Adquirido"] == "No"
        assert by_fid_vint["92002"]["Deseado"] == "No"
        assert by_fid_vint["92002"]["Precio Compra (EUR)"] in (None, "")
        assert by_fid_vint["92002"]["Fecha Compra"] in (None, "")
        assert by_fid_vint["92002"]["Estado"] in (None, "")
        assert by_fid_vint["92002"]["Grading"] in (None, "")
        assert by_fid_vint["92002"]["Notas"] in (None, "")

        # 5. Admin downloading HeroAlpha's list from Configuración gets HeroAlpha's exact list
        resp_admin_alpha = client.get(f"/api/guardian/export/excel?user_id={alpha_id}", headers=admin_headers)
        assert resp_admin_alpha.status_code == 200
        assert "Coleccion_HeroAlpha_" in resp_admin_alpha.headers.get("content-disposition", "")
        _, alpha_mod_owned = _count_owned_in_xlsx_bytes(resp_admin_alpha.content)
        assert alpha_mod_owned == {"91001"}

        resp_admin_beta_pers = client.get(
            f"/api/guardian/export/excel/vintage?user_id={beta_id}&include_personal=true",
            headers=admin_headers,
        )
        assert resp_admin_beta_pers.status_code == 200
        assert "Coleccion_Vintage_HeroBeta_Personal_" in resp_admin_beta_pers.headers.get("content-disposition", "")
        _, admin_beta_rows = _read_xlsx_rows(resp_admin_beta_pers.content)
        assert next(r for r in admin_beta_rows if str(r["Figure ID"]) == "92001")["Notas"] == "Caja francesa"
    finally:
        monkeypatch.setattr(GuardianService, "export_collection_to_excel", orig_modern)
        monkeypatch.setattr(GuardianService, "export_vintage_collection_to_excel", orig_vintage)


def test_excel_sync_endpoint_materializes_modern_and_vintage_from_db(client, monkeypatch, tmp_path):
    import src.interfaces.api.routers.vault as vault_router_mod
    from src.interfaces.api.deps import create_access_token

    # Redirect vault router's project_root to isolated tmp_path so data/MOTU in the repo stays untouched
    fake_vault_file = tmp_path / "src" / "interfaces" / "api" / "routers" / "vault.py"
    fake_vault_file.parent.mkdir(parents=True, exist_ok=True)
    fake_vault_file.write_text("# test anchor", encoding="utf-8")
    monkeypatch.setattr(vault_router_mod, "__file__", str(fake_vault_file))

    with vault_router_mod.SessionCloud() as db:
        hero = db.query(UserModel).filter(UserModel.username == "HeroBeta").first()
        admin = db.query(UserModel).filter(UserModel.username == "HeroAlpha").first()
        assert hero is not None and admin is not None
        hero_id = hero.id
        admin_id = admin.id

    viewer_headers = {"Authorization": f"Bearer {create_access_token(hero_id, 'viewer')}"}
    admin_headers = {"Authorization": f"Bearer {create_access_token(admin_id, 'admin')}"}

    # Viewer cannot invoke server Excel Bridge sync
    forbidden = client.post(f"/api/excel/sync?user_id={hero_id}", headers=viewer_headers)
    assert forbidden.status_code == 403

    # Admin sync without is_vintage materializes BOTH Modern & Vintage 17-column files from DB
    resp = client.post(f"/api/excel/sync?user_id={hero_id}", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert "Nueva Eternia + Vintage" in resp.json()["message"]

    motu_dir = tmp_path / "data" / "MOTU"
    modern_xlsx = motu_dir / "lista_MOTU_HeroBeta.xlsx"
    vintage_xlsx = motu_dir / "lista_vintage_HeroBeta.xlsx"
    assert modern_xlsx.exists()
    assert vintage_xlsx.exists()

    wb_m = openpyxl.load_workbook(modern_xlsx)
    try:
        ws_m = wb_m["Origins_Action_Figures_Checklis"]
        headers_m = [ws_m.cell(2, c).value for c in range(1, ws_m.max_column + 1)]
        assert headers_m == EXCEL_COLUMNS
    finally:
        wb_m.close()

    wb_v = openpyxl.load_workbook(vintage_xlsx)
    try:
        ws_v = wb_v["Masters_of_the_Universe_Vintage"]
        headers_v = [ws_v.cell(2, c).value for c in range(1, ws_v.max_column + 1)]
        assert headers_v == EXCEL_COLUMNS
        rows_v = {
            str(ws_v.cell(r, 17).value): ws_v.cell(r, 1).value
            for r in range(3, ws_v.max_row + 1)
            if ws_v.cell(r, 2).value
        }
        assert rows_v.get("92001") == "Sí"
        assert rows_v.get("92002") == "No"
    finally:
        wb_v.close()


def test_unacquired_origins_excel_excludes_owned_and_vintage_and_formats_columns(tmp_path):
    Session = _make_fk_sqlite_session()
    with Session() as db:
        u1 = UserModel(username="David", email="david@unacq.test", hashed_password="x", role="admin")
        u2 = UserModel(username="CollectorB", email="colb@unacq.test", hashed_password="x", role="viewer")
        db.add_all([u1, u2])
        db.flush()

        # Seed figures across multiple Origins sub-lines in scrambled order to verify
        # single-sheet consolidation and strict sorting by Name -> Year -> numeric Retail
        p_owned = ProductModel(
            name="Beast Man",
            figure_id="2394",
            sub_category="Origins",
            variant_name="1",
            release_year=2020,
            retail_price=14.99,
            is_vintage=False,
        )
        p_wished_sk = ProductModel(
            name="Skeletor",
            figure_id="2397",
            sub_category="Origins",
            variant_name="1",
            release_year=2020,
            retail_price=14.99,
            is_vintage=False,
        )
        p_deluxe_ba = ProductModel(
            name="Battle Armor He-Man",
            figure_id="2419",
            sub_category="Origins Deluxe",
            variant_name="Deluxe 1",
            release_year=None,  # Filled via reference Excel fallback (2021)
            retail_price=0.0,
            is_vintage=False,
        )
        # Identical Name "He-Man" across distinct Origins sub-lines to verify Year & numeric Retail ordering
        p_hm_2021_100 = ProductModel(
            name="He-Man",
            figure_id="2503",
            sub_category="Origins Exclusives",
            variant_name="Exclusive Pack",
            release_year=2021,
            retail_price=100.0,
            is_vintage=False,
        )
        p_hm_2021_19_ref = ProductModel(
            name="He-Man",
            figure_id="2502",
            sub_category="Origins Deluxe",
            variant_name="Deluxe Wave",
            release_year=2021,
            retail_price=0.0,  # Fallback to reference Excel "$19.99"
            is_vintage=False,
        )
        p_hm_2021_no_retail = ProductModel(
            name="He-Man",
            figure_id="2504",
            sub_category="Turtles of Grayskull",
            variant_name="Promo",
            release_year=2021,
            retail_price=None,  # Missing retail must sort AFTER valid retail prices
            is_vintage=False,
        )
        p_hm_2021_14 = ProductModel(
            name="He-Man",
            figure_id="2501",
            sub_category="Origins",
            variant_name="Wave 2",
            release_year=2021,
            retail_price=14.99,
            is_vintage=False,
        )
        p_hm_2020 = ProductModel(
            name="He-Man",
            figure_id="2393",
            sub_category="Stranger Things Crossover",
            variant_name="Wave 1",
            release_year=2020,
            retail_price=24.99,
            is_vintage=False,
        )
        p_hm_no_year = ProductModel(
            name="He-Man",
            figure_id="2505",
            sub_category="Thundercats Crossover",
            variant_name="TBA",
            release_year=None,  # Missing Year must sort AFTER valid Years
            retail_price=14.99,
            is_vintage=False,
        )
        p_vintage = ProductModel(
            name="Vintage Beast Man",
            figure_id="80001",
            sub_category="Masters of the Universe Vintage",
            variant_name="Wave 1",
            release_year=1982,
            retail_price=5.99,
            is_vintage=True,
        )
        all_origins = [
            p_owned,
            p_wished_sk,
            p_deluxe_ba,
            p_hm_2021_100,
            p_hm_2021_19_ref,
            p_hm_2021_no_retail,
            p_hm_2021_14,
            p_hm_2020,
            p_hm_no_year,
        ]
        db.add_all(all_origins + [p_vintage])
        db.flush()

        db.add_all([
            ProductAliasModel(
                product_id=p_wished_sk.id,
                source_url="https://www.actionfigure411.com/masters-of-the-universe/origins/origins-action-figures/skeletor-2397.php",
            ),
            # David owns Beast Man, wishes Skeletor (not owned yet!), does not own the remaining Origins or Vintage
            CollectionItemModel(product_id=p_owned.id, owner_id=u1.id, acquired=True),
            CollectionItemModel(product_id=p_wished_sk.id, owner_id=u1.id, acquired=False),
            # CollectorB owns ALL Origins items (100% complete Origins edge case)
            *[CollectionItemModel(product_id=p.id, owner_id=u2.id, acquired=True) for p in all_origins],
        ])
        db.commit()

        # Reference Excel provides Year & Detail Link fallback for Battle Armor He-Man and Retail "$19.99" for 2502
        ref_excel = tmp_path / "ref_motu.xlsx"
        with pd.ExcelWriter(ref_excel, engine="xlsxwriter") as writer:
            ws = writer.book.add_worksheet("Origins_Deluxe_Checklist")
            writer.sheets["Origins_Deluxe_Checklist"] = ws
            ws.merge_range(0, 0, 0, len(EXCEL_COLUMNS) - 1, "Origins Deluxe Checklist")
            pd.DataFrame(
                [
                    {col: "" for col in EXCEL_COLUMNS}
                    | {
                        "Adquirido": "No",
                        "Name": "Battle Armor He-Man",
                        "Wave": "Deluxe 1",
                        "Year": 2021,
                        "Retail": "$19.99",
                        "Detail Link": "https://www.actionfigure411.com/masters-of-the-universe/origins/origins-deluxe/he-man-battle-armor-deluxe-2419.php",
                        "Figure ID": 2419,
                    },
                    {col: "" for col in EXCEL_COLUMNS}
                    | {
                        "Adquirido": "No",
                        "Name": "He-Man",
                        "Wave": "Deluxe Wave",
                        "Year": 2021,
                        "Retail": "$19.99",
                        "Detail Link": "https://www.actionfigure411.com/masters-of-the-universe/origins/origins-deluxe/he-man-2502.php",
                        "Figure ID": 2502,
                    },
                ],
                columns=EXCEL_COLUMNS,
            ).to_excel(writer, sheet_name="Origins_Deluxe_Checklist", startrow=1, index=False)

        out_u1 = tmp_path / "unacquired_david.xlsx"
        CatalogExcelService.export_unacquired_origins_excel_from_db(
            db, out_u1, user_id=u1.id, reference_excel_path=ref_excel
        )

        wb1 = openpyxl.load_workbook(out_u1, data_only=True)
        try:
            # Strictly 1 single worksheet with exact 4 columns (no Retail column leaked)
            assert wb1.sheetnames == [UNACQUIRED_SHEET_NAME]
            ws = wb1[UNACQUIRED_SHEET_NAME]
            assert [ws.cell(2, c).value for c in range(1, ws.max_column + 1)] == UNACQUIRED_EXCEL_COLUMNS

            rows = [
                {UNACQUIRED_EXCEL_COLUMNS[c - 1]: ws.cell(r, c).value for c in range(1, 5)}
                for r in range(3, ws.max_row + 1)
                if ws.cell(r, 1).value
            ]
            # Beast Man (owned) and Vintage Beast Man (vintage) must be excluded; 8 unacquired Origins rows remain
            assert len(rows) == 8
            assert all(r["Name"] not in ("Beast Man", "Vintage Beast Man") for r in rows)

            # Verify exact global ordering: Name (asc) -> Year (asc numeric, blank last) -> Retail (asc numeric, blank last)
            expected_order = [
                ("Battle Armor He-Man", "Deluxe 1", 2021),
                ("He-Man", "Wave 1", 2020),        # 2020 before 2021
                ("He-Man", "Wave 2", 2021),        # 2021, $14.99
                ("He-Man", "Deluxe Wave", 2021),   # 2021, $19.99 via template fallback (< $100.00 numerically!)
                ("He-Man", "Exclusive Pack", 2021),# 2021, $100.00
                ("He-Man", "Promo", 2021),         # 2021, missing retail last
                ("He-Man", "TBA", None),           # missing Year last
                ("Skeletor", "1", 2020),           # wishlist (acquired=False) included
            ]
            actual_order = [
                (r["Name"], str(r["Wave"]), int(r["Year"]) if r["Year"] not in (None, "") else None)
                for r in rows
            ]
            assert actual_order == expected_order

            # Verify clickable hyperlinks on Detail Link column (row 3 = Battle Armor He-Man, row 10 = Skeletor)
            expected_ba_link = "https://www.actionfigure411.com/masters-of-the-universe/origins/origins-deluxe/he-man-battle-armor-deluxe-2419.php"
            assert rows[0]["Detail Link"] == expected_ba_link
            assert ws.cell(3, 4).hyperlink is not None
            assert ws.cell(3, 4).hyperlink.target == expected_ba_link

            expected_sk_link = "https://www.actionfigure411.com/masters-of-the-universe/origins/origins-action-figures/skeletor-2397.php"
            assert rows[-1]["Detail Link"] == expected_sk_link
            assert ws.cell(3 + len(rows) - 1, 4).hyperlink is not None
            assert ws.cell(3 + len(rows) - 1, 4).hyperlink.target == expected_sk_link
        finally:
            wb1.close()

        # 100%-complete Origins collection still yields 1 valid worksheet with headers and 0 data rows
        out_u2 = tmp_path / "unacquired_complete.xlsx"
        CatalogExcelService.export_unacquired_origins_excel_from_db(
            db, out_u2, user_id=u2.id, reference_excel_path=ref_excel
        )
        wb2 = openpyxl.load_workbook(out_u2, data_only=True)
        try:
            assert wb2.sheetnames == [UNACQUIRED_SHEET_NAME]
            ws_empty = wb2[UNACQUIRED_SHEET_NAME]
            assert [ws_empty.cell(2, c).value for c in range(1, ws_empty.max_column + 1)] == UNACQUIRED_EXCEL_COLUMNS
            data_rows = [ws_empty.cell(r, 1).value for r in range(3, ws_empty.max_row + 1) if ws_empty.cell(r, 1).value]
            assert data_rows == []
        finally:
            wb2.close()


def test_api_guardian_export_unacquired_origins_auth_and_idor(client, monkeypatch, tmp_path):
    import io
    import src.interfaces.api.routers.collection as collection_router_mod
    from src.interfaces.api.deps import create_access_token, invalidate_user_auth_cache

    # 1. Unauthenticated download is blocked (401)
    unauth = client.get("/api/guardian/export/excel/unacquired")
    assert unauth.status_code == 401

    # 2. Register isolated users & seed Modern (Origins) + Vintage items so test is 100% standalone
    alpha_acc = {"username": "UnacqAlpha", "email": "unacqalpha@test.com", "password": "alpha-password-123"}
    beta_acc = {"username": "UnacqBeta", "email": "unacqbeta@test.com", "password": "beta-password-123"}
    for acc in (alpha_acc, beta_acc):
        r = client.post("/api/auth/register", json=acc)
        assert r.status_code in (200, 400), r.text

    alpha_login = client.post("/api/auth/login", json={"email": alpha_acc["email"], "password": alpha_acc["password"]}).json()
    beta_login = client.post("/api/auth/login", json={"email": beta_acc["email"], "password": beta_acc["password"]}).json()
    alpha_id = alpha_login["user"]["id"]
    beta_id = beta_login["user"]["id"]

    with collection_router_mod.SessionCloud() as db:
        alpha_user = db.query(UserModel).filter(UserModel.id == alpha_id).one()
        alpha_user.role = "admin"

        p_alpha_owned = ProductModel(
            name="Unacq He-Man Alpha",
            figure_id="93011",
            sub_category="Origins",
            variant_name="Wave 1",
            release_year=2020,
            is_vintage=False,
        )
        p_beta_owned = ProductModel(
            name="Unacq Skeletor Beta",
            figure_id="93012",
            sub_category="Origins",
            variant_name="Wave 2",
            release_year=2021,
            is_vintage=False,
        )
        p_unacq = ProductModel(
            name="Unacquired Origins Sentinel",
            figure_id="93001",
            sub_category="Origins",
            variant_name="Wave 14",
            release_year=2024,
            is_vintage=False,
        )
        p_vint = ProductModel(
            name="Unacquired Vintage Ghost",
            figure_id="93999",
            sub_category="Masters of the Universe Vintage",
            variant_name="Wave 4",
            release_year=1985,
            is_vintage=True,
        )
        db.add_all([p_alpha_owned, p_beta_owned, p_unacq, p_vint])
        db.flush()
        db.add_all([
            ProductAliasModel(
                product_id=p_unacq.id,
                source_url="https://www.actionfigure411.com/masters-of-the-universe/origins/origins-action-figures/unacquired-sentinel-93001.php",
            ),
            CollectionItemModel(product_id=p_alpha_owned.id, owner_id=alpha_id, acquired=True),
            # UnacqBeta wishes p_alpha_owned (acquired=False => MUST appear as unacquired) and owns p_beta_owned
            CollectionItemModel(product_id=p_alpha_owned.id, owner_id=beta_id, acquired=False),
            CollectionItemModel(product_id=p_beta_owned.id, owner_id=beta_id, acquired=True),
        ])
        db.commit()

    invalidate_user_auth_cache(alpha_id)
    orig_unacq = GuardianService.export_unacquired_origins_to_excel

    def _patched_unacquired(db, uid):
        user = db.query(UserModel).filter(UserModel.id == uid).first()
        uname = user.username if user else f"user_{uid}"
        out = tmp_path / f"No_Adquiridos_Origins_{uname}_20261212.xlsx"
        CatalogExcelService.export_unacquired_origins_excel_from_db(
            db,
            out,
            user_id=uid,
            reference_excel_path=None,
        )
        return str(out)

    monkeypatch.setattr(GuardianService, "export_unacquired_origins_to_excel", staticmethod(_patched_unacquired))

    def _parse_unacquired_bytes(raw: bytes):
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        sheetnames = list(wb.sheetnames)
        headers_seen = None
        rows = []
        try:
            for ws in wb.worksheets:
                headers = [ws.cell(2, c).value for c in range(1, ws.max_column + 1)]
                if headers_seen is None:
                    headers_seen = headers
                for r in range(3, ws.max_row + 1):
                    vals = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
                    if any(v not in (None, "") for v in vals):
                        rows.append(dict(zip(headers, vals)))
        finally:
            wb.close()
        return sheetnames, headers_seen, rows

    beta_headers = {"Authorization": f"Bearer {beta_login['access_token']}"}
    admin_headers = {"Authorization": f"Bearer {create_access_token(alpha_id, 'admin')}"}

    try:
        # 3. Viewer trying to pass user_id=alpha_id is forced strictly to UnacqBeta (IDOR blocked)
        resp_beta = client.get(f"/api/guardian/export/excel/unacquired?user_id={alpha_id}", headers=beta_headers)
        assert resp_beta.status_code == 200
        assert "No_Adquiridos_Origins_UnacqBeta_" in resp_beta.headers.get("content-disposition", "")
        beta_sheets, beta_cols, beta_rows = _parse_unacquired_bytes(resp_beta.content)
        assert beta_sheets == [UNACQUIRED_SHEET_NAME]
        assert beta_cols == UNACQUIRED_EXCEL_COLUMNS
        beta_names = {str(r["Name"]) for r in beta_rows}
        # UnacqBeta owns Unacq Skeletor Beta (93012), wishes Unacq He-Man Alpha (93011), does not own Sentinel (93001)
        assert "Unacq Skeletor Beta" not in beta_names
        assert "Unacq He-Man Alpha" in beta_names
        assert "Unacquired Origins Sentinel" in beta_names
        # Vintage must NEVER appear
        assert "Unacquired Vintage Ghost" not in beta_names
        # Verify rows are sorted alphabetically by Name (primary key)
        beta_name_list = [str(r["Name"]).casefold() for r in beta_rows]
        assert beta_name_list == sorted(beta_name_list)

        sentinel_row = next(r for r in beta_rows if r["Name"] == "Unacquired Origins Sentinel")
        assert sentinel_row["Wave"] == "Wave 14"
        assert int(sentinel_row["Year"]) == 2024
        assert sentinel_row["Detail Link"] == (
            "https://www.actionfigure411.com/masters-of-the-universe/origins/origins-action-figures/unacquired-sentinel-93001.php"
        )

        # 4. Admin can export UnacqAlpha's exact unacquired Origins list in a single sorted sheet
        resp_admin = client.get(f"/api/guardian/export/excel/unacquired?user_id={alpha_id}", headers=admin_headers)
        assert resp_admin.status_code == 200
        assert "No_Adquiridos_Origins_UnacqAlpha_" in resp_admin.headers.get("content-disposition", "")
        admin_sheets, admin_cols, admin_rows = _parse_unacquired_bytes(resp_admin.content)
        assert admin_sheets == [UNACQUIRED_SHEET_NAME]
        assert admin_cols == UNACQUIRED_EXCEL_COLUMNS
        admin_names = {str(r["Name"]) for r in admin_rows}
        # UnacqAlpha owns Unacq He-Man Alpha (93011) and does NOT own Unacq Skeletor Beta (93012)
        assert "Unacq He-Man Alpha" not in admin_names
        assert "Unacq Skeletor Beta" in admin_names
        assert "Unacquired Origins Sentinel" in admin_names
        assert "Unacquired Vintage Ghost" not in admin_names
        admin_name_list = [str(r["Name"]).casefold() for r in admin_rows]
        assert admin_name_list == sorted(admin_name_list)
    finally:
        monkeypatch.setattr(GuardianService, "export_unacquired_origins_to_excel", orig_unacq)



