#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Scraper MOTU Origins -> Excel multi-hoja con hipervínculos a imágenes locales.
Ejecución directa en PyCharm o terminal.

- Rutas relativas al directorio del script:
    ./MOTU/              (Excel y datos)
    ./MOTU/images/       (descarga de imágenes)
- HTTP robusto: User-Agent realista (override por env MOTU_UA), reintentos, timeouts, pausas.
- Scraping tolerante a cambios menores.
- Mantiene el estado "Adquirido" desde un Excel previo si existe.
- Valida y colorea "Sí"/"No" en Excel, e inserta hipervínculos a imágenes locales.
- Nombres de hoja únicos (case-insensitive) con sufijos si hay colisiones.

Dependencias:
    pip install requests beautifulsoup4 pandas openpyxl xlsxwriter
"""

import os
import re
import time
import hashlib
import logging
import urllib.parse
from pathlib import Path
from typing import List, Tuple, Optional, Set

import requests
from requests.adapters import HTTPAdapter, Retry
from bs4 import BeautifulSoup
import pandas as pd
import xlsxwriter
from openpyxl import load_workbook

# =========================
# Configuración y constantes
# =========================

CHECKLIST_URL = "https://www.actionfigure411.com/masters-of-the-universe/origins-checklist.php"
SITE_BASE = "https://www.actionfigure411.com/"
DESIRED_ORDER = [
    "Adquirido", "Name", "Wave", "Year", "Retail",
    "Popularity", "Momentum", "ASIN", "UPC", "US MSRP",
    "Imagen", "Image Path", "Image URL", "Detail Link",
    "Avg", "Currency", "Figure ID",
]

from src.application.services.catalog_consolidation_service import (
    clean_barcode_string,
    clean_figure_id_str,
    normalize_name_key,
    resolve_canonical_af411_id,
)


def _normalize_portable_image_path(raw_path, default_subdir: str = "images") -> str:
    if raw_path is None or (isinstance(raw_path, float) and pd.isna(raw_path)):
        return ""
    s = str(raw_path).strip().replace("\\", "/")
    if not s or s.lower() in ("nan", "none"):
        return ""
    marker = "data/motu/"
    idx = s.lower().find(marker)
    if idx != -1:
        return s[idx:].lstrip("/")
    fname = os.path.basename(s)
    return f"data/MOTU/{default_subdir}/{fname}" if fname else ""

REQUEST_TIMEOUT = 60.0     # segundos por petición (Aumentado para GitHub Actions)
POLITE_SLEEP = 1.0         # pausa entre peticiones (cortesía)
MAX_RETRIES = 5            # reintentos para 429/5xx (Aumentado para entornos inestables)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

# =========================
# Utilidades de ruta
# =========================

def get_project_paths() -> Tuple[Path, Path, Path]:
    """
    Devuelve (project_root, excel_path, images_dir).
    project_root = carpeta de datos en data/MOTU
    """
    # src/infrastructure/collectors/personal_collection.py
    script_dir = Path(__file__).resolve().parent
    # Go up: collectors -> infrastructure -> src -> project root
    project_base = script_dir.parent.parent.parent
    
    project_root = project_base / "data" / "MOTU"
    images_dir = project_root / "images"
    excel_path = project_root / "lista_MOTU.xlsx"
    
    project_root.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)
    return project_root, excel_path, images_dir

# =========================
# Sesión HTTP robusta
# =========================

def build_session() -> requests.Session:
    """
    Sesión HTTP robusta:
    - User-Agent realista tipo Chrome por defecto.
    - Permite override vía variable de entorno MOTU_UA.
    - Cabeceras de navegador comunes.
    - Reintentos con backoff para 429/5xx y respeto de Retry-After.
    """
    default_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
    user_agent = os.getenv("MOTU_UA", default_ua)

    s = requests.Session()
    s.headers.update({
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "Connection": "keep-alive",
        "Referer": SITE_BASE,
    })

    retries = Retry(
        total=MAX_RETRIES,
        connect=3,
        read=3,
        backoff_factor=0.8,  # 0.8, 1.6, 3.2, 6.4 ...
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "HEAD", "OPTIONS"],
        raise_on_status=False,
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retries, pool_connections=20, pool_maxsize=20)
    s.mount("https://", adapter)
    s.mount("http://", adapter)

    return s

def polite_pause():
    """Pausa entre peticiones para no saturar el servidor."""
    time.sleep(POLITE_SLEEP)

def safe_get(session: requests.Session, url: str, **kwargs) -> Optional[requests.Response]:
    """GET con timeout y captura de errores; devuelve Response o None."""
    try:
        resp = session.get(url, timeout=REQUEST_TIMEOUT, **kwargs)
        if not resp.ok:
            logging.warning("GET no OK %s -> %s", url, resp.status_code)
            return None
        return resp
    except requests.RequestException as exc:
        logging.warning("Error de red en GET %s: %s", url, exc)
        return None

# =========================
# Scraping helpers
# =========================

def urljoin(base: str, href: str) -> str:
    return urllib.parse.urljoin(base, href)

def clean_numeric(text: str) -> Tuple[float, str]:
    """
    Sanitiza strings de precios ($14.99, 14.99€, etc.) a (float, currency).
    Maneja comas americanas y puntuación final.
    """
    if not text: return 0.0, "EUR"
    
    currency = "EUR"
    if "$" in text:
        currency = "USD"
    elif "€" in text or "EUR" in text.upper():
        currency = "EUR"
    
    # Buscamos el grupo de dígitos, comas y puntos
    match = re.search(r"([\d,\.]+)", text)
    if not match: return 0.0, currency
    
    val = match.group(1)
    # 1. Quitar comas (separador de miles US)
    val = val.replace(",", "")
    # 2. Quitar puntos finales (puntuación de frase)
    val = val.rstrip(".")
    
    try:
        return float(val), currency
    except ValueError:
        return 0.0, currency

def find_sections(soup: BeautifulSoup) -> List[Tuple[str, BeautifulSoup]]:
    """
    Encuentra secciones: (título, tabla) en la página índice.
    Selector robusto: busca h2, con o sin strong, y valida keywords.
    Soporta MÚLTIPLES tablas por sección (si están divididas).
    Retorna una lista plana de (titulo, tabla) donde el título se repite si hay varias tablas.
    """
    sections: List[Tuple[str, BeautifulSoup]] = []
    
    # Palabras clave para validar si un H2 es una sección válida de muñecos
    VALID_KEYWORDS = ["checklist", "origins", "masterverse", "wwe", "turtles", "crossover"]
    
    all_h2s = list(soup.find_all("h2"))
    
    def _is_valid_header(tag) -> Tuple[bool, str]:
        """Devuelve (True, Titulo) si es un header principal, o (False, None)."""
        txt = tag.get_text(strip=True)
        # 1. Strong tag
        s_tag = tag.find("strong")
        if s_tag:
            return True, s_tag.get_text(strip=True)
        # 2. Keywords
        if any(k in txt.lower() for k in VALID_KEYWORDS):
            return True, txt
        return False, None
    
    # Identificar indices de headers válidos
    valid_indices = []
    for i, h2 in enumerate(all_h2s):
        is_valid, title = _is_valid_header(h2)
        if is_valid:
            valid_indices.append((i, h2, title))
            
    # Procesar intervalos
    for idx_in_valid, (h2_idx, h2_node, title) in enumerate(valid_indices):
        # Determinar el nodo límite (el siguiente header válido)
        limit_node = None
        if idx_in_valid + 1 < len(valid_indices):
            limit_node = valid_indices[idx_in_valid + 1][1]
            
        # Buscar TODAS las tablas siguientes que estén antes del límite
        # find_all_next devuelve en orden de aparición en el documento
        candidate_tables = h2_node.find_all_next("table")
        
        tables_found_for_section = 0
        for tbl in candidate_tables:
            # Check si nos pasamos del límite
            if limit_node:
                # Comprobar posición: si tbl aparece DESPUÉS de limit_node en el source.
                # sourceline es aproximado, mejor usar lógica de 'sourceline' o comparar orden.
                # Una forma robusta en BS4 es ver si limit_node está en los 'previous_elements' de tbl? Lento.
                # Mejor: si limit_node aparece ANTES que tbl en el árbol parseado.
                # BS4 no da comparación directa > < de nodos fácilmente sin indexar.
                # Truco: usar .index(limit_node) es lento globalmente.
                pass
                
                # Check simplificado: string parsing index (hacky pero rápido)
                # O mejor: stop when we see a table that is inside or after the limit section.
                # Si 'tbl' está después de 'limit_node', paramos.
                # Asumimos que find_all_next itera en orden del documento.
                # Si encontramos limit_node en los parents de tbl? No.
                
                # Vamos a usar una heurística de posición basada en el orden de 'all_next'.
                # Iterar generator con cuidado.
                pass 
        
        # Estrategia de iteración manual (más segura que find_all_next masivo)
        curr = h2_node.next_element
        while curr:
            if curr == limit_node:
                break
            
            if curr.name == "table":
                sections.append((title, curr))
                tables_found_for_section += 1
                
            curr = curr.next_element
            
    return sections

def clean_headers(table: BeautifulSoup) -> List[str]:
    """Lee <th> y rellena vacíos como Unnamed_i."""
    headers = []
    for i, th in enumerate(table.find_all("th")):
        text = (th.get_text() or "").strip()
        headers.append(text if text else f"Unnamed_{i}")
    return headers

def extract_detail_link(name_cell: BeautifulSoup) -> Optional[str]:
    """
    Intenta obtener un enlace de detalle asociado a la fila.
    1) <a> dentro del primer <td>
    2) Enlace en un sibling cercano (<h3> o similar)
    """
    if not name_cell:
        return None
    a0 = name_cell.find("a", href=True)
    if a0:
        return a0["href"]
    sib = name_cell.next_sibling
    if sib and getattr(sib, "find", None):
        a1 = sib.find("a", href=True)
        if a1:
            return a1["href"]
    return None

def extract_image_url(detail_html: str, base: str) -> Optional[str]:
    """Localiza un <a data-fancybox ... href='...'> y devuelve URL absoluta."""
    dsoup = BeautifulSoup(detail_html, "html.parser")
    a_img = dsoup.select_one("a[data-fancybox][href]")
    if not a_img:
        return None
    href = a_img.get("href")
    if not href:
        return None
    return urljoin(base, href)

def extract_deep_intelligence(detail_html: str) -> dict:
    """
    Extracts high-value identifiers and market sentiment from a product detail page.
    Returns {upc, asin, collectors, msrp, momentum}
    """
    dsoup = BeautifulSoup(detail_html, "html.parser")
    intelligence = {
        "upc": "",
        "asin": "",
        "collectors": 0,
        "msrp": 0.0,
        "momentum": 1.0,
        "avg": 0.0,
        "currency": "USD"
    }
    
    # 1. Physical Identifiers (UPC, ASIN)
    desc_text = dsoup.get_text()
    upc_match = re.search(r"UPC:\s*(\d+)", desc_text)
    if upc_match: intelligence["upc"] = upc_match.group(1)
    
    asin_match = re.search(r"ASIN:\s*([A-Z0-9]+)", desc_text)
    if asin_match: intelligence["asin"] = asin_match.group(1)
    
    # 2. Collector Count (Popularity)
    coll_match = re.search(r"(\d+)\s+collectors\s+having\s+it", desc_text)
    if coll_match: 
        try:
            intelligence["collectors"] = int(coll_match.group(1))
        except (ValueError, IndexError):
            pass
    
    # 3. MSRP & Trends
    msrp_match = re.search(r"retail\s+price\s+of\s+([\$€\d,\.]+)", desc_text, re.I)
    if msrp_match: 
        val, curr = clean_numeric(msrp_match.group(1))
        intelligence["msrp"] = val
        intelligence["currency"] = curr
    
    avg_match = re.search(r"average\s+selling\s+price\s+of\s+([\$€\d,\.]+)", desc_text, re.I)
    if avg_match:
        val, curr = clean_numeric(avg_match.group(1))
        intelligence["avg"] = val
        intelligence["currency"] = curr # Overwrites if AVG has currency, usually same

        # Calculate Momentum (Sentiment trend)
        if intelligence["msrp"] > 0:
            intelligence["momentum"] = round(intelligence["avg"] / intelligence["msrp"], 2)

    return intelligence

def download_image(session: requests.Session, url: str, dest_path: Path) -> bool:
    """Descarga binaria con streaming, la convierte a WebP y la guarda en dest_path."""
    try:
        if dest_path.exists():
            return True
            
        temp_path = dest_path.with_suffix(".tmp_download")
        resp = session.get(url, stream=True, timeout=REQUEST_TIMEOUT)
        if not resp.ok:
            logging.warning("No se pudo descargar imagen %s -> %s", url, resp.status_code)
            return False
            
        with temp_path.open("wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
                    
        # Convert to WebP using Pillow
        from PIL import Image
        try:
            with Image.open(temp_path) as img:
                has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
                if has_alpha:
                    rgba = img.convert('RGBA')
                    background = Image.new('RGB', rgba.size, (255, 255, 255))
                    background.paste(rgba, mask=rgba.split()[3])
                    img = background
                elif img.mode != 'RGB':
                    img = img.convert('RGB')
                
                img.save(dest_path, "WEBP", quality=85)
            
            # Clean up temp file
            if temp_path.exists():
                os.remove(temp_path)
            return True
        except Exception as e:
            logging.error("Fallo al convertir la imagen descargada a WebP: %s", e)
            if temp_path.exists():
                os.remove(temp_path)
            return False
            
    except requests.RequestException as exc:
        logging.warning("Error descargando imagen %s: %s", url, exc)
        return False

def process_table(
    table: BeautifulSoup,
    session: requests.Session,
    images_dir: Path,
    fast_mode: bool = False,
    existing_keys: Set[str] = None
) -> pd.DataFrame:
    """
    Procesa una tabla HTML y retorna un DataFrame.
    fast_mode: Si es True, salta la descarga de detalles e imágenes.
    existing_keys: Conjunto de claves (Name|Year) que ya existen. Si está, se salta el detalle.
    """
    if existing_keys is None:
        existing_keys = set()
        
    headers = clean_headers(table)
    # AÑADIDO: 'Popularity', 'Momentum', 'ASIN', 'UPC', 'US MSRP'
    out_cols = [
        "Adquirido"
    ] + headers + [
        "Popularity", "Momentum", "ASIN", "UPC", "Avg", "US MSRP", "Currency",
        "Detail Link", "Image URL", "Image Path", "Imagen", "Figure ID"
    ]
    rows = []

    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if not tds:
            continue

        # Normaliza nº de celdas
        # Sanitizar smart quotes y espacios
        cells = []
        for td in tds:
            txt = (td.get_text() or "").strip()
            # Replace smart quotes
            txt = txt.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
            cells.append(txt)
            
        if len(cells) < len(headers):
            cells += [""] * (len(headers) - len(cells))
        else:
            cells = cells[:len(headers)]

        # --- Extracción Triple de Figure ID (checkbox + Detail Link + Image) ---
        figure_id = ""
        input_box = tr.find("input", {"type": "checkbox"})
        if input_box and input_box.has_attr("figureid"):
            figure_id = input_box["figureid"]

        # Determine the name cell:
        # ActionFigure411 checklists often have a Checkbox in the first column (tds[0]).
        # If tds[0] contains a checkbox, the name is in tds[1].
        is_checkbox_col = tds[0].find("input", {"type": "checkbox"}) is not None
        name_cell = tds[1] if is_checkbox_col and len(tds) > 1 else tds[0]

        detail_link = extract_detail_link(name_cell)
        detail_url_abs = urljoin(CHECKLIST_URL, detail_link) if detail_link else ""

        canonical_fid, _ = resolve_canonical_af411_id(
            figure_id=figure_id,
            detail_link=detail_url_abs or detail_link,
        )
        figure_id = canonical_fid or clean_figure_id_str(figure_id) or ""

        # Construir clave actual para check incremental (priorizando ID canónico de AF411)
        name_val = cells[0] if len(cells) > 0 else ""
        year_val = cells[2] if len(cells) > 2 else ""
        current_key = f"ID:{figure_id}" if figure_id else f"{name_val}|{year_val}"

        is_existing = (
            (f"ID:{figure_id}" in existing_keys)
            or (not figure_id and f"{name_val}|{year_val}" in existing_keys)
        )
        should_skip_detail = fast_mode or is_existing

        row_data = ["No"] + cells

        image_url = None
        image_path_str = None
        
        # Intelligence Fields
        popularity = 0
        momentum = 1.0
        asin = ""
        upc = ""
        avg_market = 0.0
        us_msrp = 0.0
        currency = "USD"

        # En modo AUDIT (smoke test), forzamos el primer item
        is_audit_sample = fast_mode and len(rows) == 0 and not is_existing

        # Solo procesar detalles si NO debemos saltar
        if detail_link and (not fast_mode or is_audit_sample) and not is_existing:
            detail_url = urljoin(CHECKLIST_URL, detail_link)
            dresp = safe_get(session, detail_url)
            if dresp is not None:
                html_text = dresp.text
                
                # Image
                img_url = extract_image_url(html_text, SITE_BASE)
                if img_url:
                    image_url = img_url
                    rescued_fid, _ = resolve_canonical_af411_id(
                        figure_id=figure_id,
                        image_url=image_url,
                        detail_link=detail_url,
                    )
                    if rescued_fid:
                        figure_id = rescued_fid
                    original_name = Path(urllib.parse.urlparse(img_url).path).name
                    # Force file extension to WebP locally
                    image_name = f"{Path(original_name).stem}.webp"
                    image_path = images_dir / image_name
                    if download_image(session, img_url, image_path):
                        image_path_str = _normalize_portable_image_path(str(image_path), "images")

                # Intelligence
                intel = extract_deep_intelligence(html_text)
                popularity = intel["collectors"]
                momentum = intel["momentum"]
                asin = clean_barcode_string(intel["asin"]) or ""
                upc = clean_barcode_string(intel["upc"]) or ""
                avg_market = intel["avg"]
                us_msrp = intel["msrp"]
                currency = intel["currency"]

                polite_pause()
        elif is_existing and not fast_mode:
             # Si existe completo, se fusionan sus metadatos en combine_sections
             pass

        full_detail_link = urljoin(CHECKLIST_URL, detail_link) if detail_link else ""
        row_data += [popularity, momentum, asin, upc, avg_market, us_msrp, currency, full_detail_link, image_url, image_path_str, "", figure_id]
        rows.append(row_data)

    # --- DEDUPLICAR COLUMNAS (Fix AssertionError: 10) ---
    def _dedupe_cols(cols):
        res = []
        counts = {}
        for c in cols:
            if not c: c = "Unnamed"
            n = counts.get(c, 0)
            res.append(c if n == 0 else f"{c}_{n}")
            counts[c] = n + 1
        return res
    
    unique_cols = _dedupe_cols(out_cols)
    df = pd.DataFrame(rows, columns=unique_cols)

    # Elimina todas las columnas Unnamed_* si quedaron
    unnamed = [c for c in df.columns if c.startswith("Unnamed_")]
    if unnamed:
        df = df.drop(columns=unnamed)

    return df

# =========================
# Excel: lectura y fusión
# =========================

def sanitize_sheet_base(title: str) -> str:
    """
    Limpia el título para usar como base de nombre de hoja:
    - Sustituye caracteres inválidos.
    - Mantiene letras/números/espacios/guiones bajos.
    - Colapsa espacios a guiones bajos.
    - Recorta a 31 chars (luego se ajusta con sufijos si hay colisión).
    """
    # Reemplazos básicos
    t = title.replace("/", "-").replace("\\", "-").replace(":", "-")
    t = t.replace("?", "").replace("*", "").replace("[", "(").replace("]", ")")
    # Solo letras/números/espacios/guiones/guion_bajo
    t = re.sub(r"[^A-Za-z0-9 \-_]", "", t)
    # Colapsa espacios a "_"
    t = re.sub(r"\s+", "_", t.strip())
    if not t:
        t = "Sheet"
    return t[:31]  # base inicial (luego puede acortarse para sufijos)

def unique_sheet_name(title: str, used: Set[str]) -> str:
    """Genera un nombre de hoja único (case-insensitive) de <=31 caracteres."""
    base = sanitize_sheet_base(title)
    name = base
    norm = name.lower()
    if norm not in used:
        used.add(norm)
        return name

    # Añade sufijos incrementales
    counter = 2
    while True:
        suffix = f"_{counter}"
        maxlen = 31 - len(suffix)
        candidate = (base[:maxlen] if maxlen > 0 else base[:31]) + suffix
        norm_c = candidate.lower()
        if norm_c not in used:
            used.add(norm_c)
            return candidate
        counter += 1
        # Seguridad
        if counter > 99:
            h = hashlib.sha1(title.encode("utf-8"), usedforsecurity=False).hexdigest()[:4]
            base2 = (base[:31 - 5]) + "_" + h
            base = base2
            counter = 2

def read_existing_excel(file_path: Path) -> List[Tuple[str, pd.DataFrame]]:
    """Lee el Excel existente."""
    if not file_path.exists():
        logging.info("No existe Excel previo, se creará uno nuevo.")
        return []

    wb = load_workbook(file_path)
    sections_data_old: List[Tuple[str, pd.DataFrame]] = []

    for ws in wb.worksheets:
        title = ws.cell(row=1, column=1).value
        if not title:
            continue

        headers = []
        col = 1
        while True:
            val = ws.cell(row=2, column=col).value
            if val is None:
                break
            headers.append(val)
            col += 1

        data_rows = []
        r = 3
        max_row = ws.max_row
        while r <= max_row:
            row_values = [ws.cell(row=r, column=c).value for c in range(1, len(headers) + 1)]
            if all(x is None for x in row_values):
                break
            data_rows.append(row_values)
            r += 1

        df_section = pd.DataFrame(data_rows, columns=headers)
        sections_data_old.append((title, df_section))

    logging.info("Excel previo leído con éxito.")
    return sections_data_old

def make_key(df: pd.DataFrame) -> pd.DataFrame:
    """Crea una clave compuesta estable para el merge."""
    df = df.copy()
    candidates = [c for c in ["Name", "Wave", "Year"] if c in df.columns]
    if not candidates:
        df["__key__"] = df.index.astype(str)
        return df

    def _join_row(row):
        return "|".join([str(row[c]).strip() if pd.notna(row[c]) else "" for c in candidates])

    df["__key__"] = df.apply(_join_row, axis=1)
    return df

def _is_non_empty(val) -> bool:
    if val is None:
        return False
    if isinstance(val, float) and pd.isna(val):
        return False
    s = str(val).strip()
    return bool(s) and s.lower() not in ("nan", "none", "null")


def _safe_float(val) -> float:
    if not _is_non_empty(val):
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    v, _ = clean_numeric(str(val))
    return v


def _coalesce_duplicate_row_dict(primary: dict, fallback: dict, *, live_wins_identity: bool) -> dict:
    """
    Merges two row dicts representing the same physical figure (matched by Canonical AF411 ID
    or intra-subline Name).
    - When `live_wins_identity=True`, `primary` is the fresh live AF411 row (so its Name, Wave,
      Year, Retail, Detail Link win whenever non-empty), while missing intelligence/asset fields
      (UPC, ASIN, Avg, US MSRP, Popularity, Image URL/Path, Adquirido) coalesce from `fallback`.
    """
    merged = dict(fallback)
    identity_cols = ("Name", "Wave", "Year", "Retail", "Detail Link")
    for col in identity_cols:
        p_val = primary.get(col)
        f_val = fallback.get(col)
        if live_wins_identity:
            merged[col] = p_val if _is_non_empty(p_val) else (f_val if _is_non_empty(f_val) else "")
        else:
            merged[col] = p_val if _is_non_empty(p_val) else (f_val if _is_non_empty(f_val) else "")

    # Barcodes: clean string without '.0'; prefer fresh non-empty (fixes AF411 UPC swaps like #13977),
    # otherwise preserve existing non-empty value.
    for code_col in ("UPC", "ASIN"):
        p_code = clean_barcode_string(primary.get(code_col))
        f_code = clean_barcode_string(fallback.get(code_col))
        merged[code_col] = p_code or f_code or ""

    # Numeric market intelligence: never overwrite a positive benchmark with 0.0
    for num_col in ("Avg", "US MSRP", "Popularity"):
        p_num = _safe_float(primary.get(num_col))
        f_num = _safe_float(fallback.get(num_col))
        if num_col == "Popularity":
            merged[num_col] = int(p_num) if p_num > 0 else int(f_num)
        else:
            merged[num_col] = p_num if p_num > 0 else f_num

    p_mom = _safe_float(primary.get("Momentum"))
    f_mom = _safe_float(fallback.get("Momentum"))
    merged["Momentum"] = p_mom if (p_mom > 0 and p_mom != 1.0) else (f_mom if f_mom > 0 else 1.0)

    p_curr = str(primary.get("Currency") or "").strip()
    f_curr = str(fallback.get("Currency") or "").strip()
    if _safe_float(primary.get("Avg")) > 0 and p_curr:
        merged["Currency"] = p_curr
    else:
        merged["Currency"] = f_curr or p_curr or "USD"

    for asset_col in ("Image URL", "Image Path"):
        p_asset = primary.get(asset_col)
        f_asset = fallback.get(asset_col)
        chosen = p_asset if _is_non_empty(p_asset) else (f_asset if _is_non_empty(f_asset) else "")
        if asset_col == "Image Path":
            chosen = _normalize_portable_image_path(chosen, "images")
        merged[asset_col] = chosen

    # Adquirido: preserve 'Sí' if either had 'Sí' (authoritative user sync runs from Supabase)
    p_adq = str(primary.get("Adquirido") or "").strip()
    f_adq = str(fallback.get("Adquirido") or "").strip()
    is_yes = p_adq.upper().startswith("S") or f_adq.upper().startswith("S")
    merged["Adquirido"] = "Sí" if is_yes else "No"
    merged["Imagen"] = "Ver Imagen" if (_is_non_empty(merged.get("Image URL")) or _is_non_empty(merged.get("Image Path"))) else ""

    cid, _ = resolve_canonical_af411_id(
        figure_id=primary.get("Figure ID") or fallback.get("Figure ID"),
        image_url=merged.get("Image URL"),
        image_path=merged.get("Image Path"),
        detail_link=merged.get("Detail Link"),
    )
    merged["Figure ID"] = cid or clean_figure_id_str(primary.get("Figure ID")) or clean_figure_id_str(fallback.get("Figure ID")) or ""
    return merged


def combine_sections(
    sections_new: List[Tuple[str, pd.DataFrame]],
    sections_old: List[Tuple[str, pd.DataFrame]]
) -> List[Tuple[str, pd.DataFrame]]:
    """
    Fusión canónica global entre todas las pestañas de ActionFigure411:
    1. Agrupa globalmente por `Canonical AF411 ID` (extraído de `Figure ID`, `Image URL`,
       `Image Path` y `Detail Link`), eliminando filas fantasma cuando ActionFigure411
       cambia `Wave`, renombra una figura o la mueve de *Action Figures* a *Deluxe*/*Exclusives*.
    2. Garantiza 0 duplicados de `Name` dentro de una misma pestaña/sub-línea, respetando
       nombres legítimos iguales en sub-líneas distintas (`Origins` vs `Turtles of Grayskull`, etc.).
    3. Preserva metadatos válidos (`UPC`, `ASIN`, `Avg`, `Image URL`, `Adquirido`) mediante coalescencia.
    """
    all_cols: List[str] = list(DESIRED_ORDER)
    for _, df_any in list(sections_new) + list(sections_old):
        for c in df_any.columns:
            if c not in all_cols and not str(c).startswith("Unnamed"):
                all_cols.append(c)

    # 1. Indexar globalmente el Excel previo por ID canónico (coalesciendo duplicados previos)
    global_old_by_id: dict[str, dict] = {}
    old_custom_by_sheet: dict[str, List[dict]] = {}

    for old_title, df_old in sections_old:
        if df_old is None or df_old.empty:
            continue
        for _, row in df_old.iterrows():
            rdict = {c: row[c] if c in df_old.columns else "" for c in all_cols}
            name_str = str(rdict.get("Name") or "").strip()
            if not _is_non_empty(name_str):
                continue
            cid, _ = resolve_canonical_af411_id(
                figure_id=rdict.get("Figure ID"),
                image_url=rdict.get("Image URL"),
                image_path=rdict.get("Image Path"),
                detail_link=rdict.get("Detail Link"),
            )
            rdict["Figure ID"] = cid or ""
            rdict["UPC"] = clean_barcode_string(rdict.get("UPC")) or ""
            rdict["ASIN"] = clean_barcode_string(rdict.get("ASIN")) or ""
            rdict["Image Path"] = _normalize_portable_image_path(rdict.get("Image Path"), "images")

            if cid and not cid.upper().startswith(("ORIG-", "VINT-")):
                if cid in global_old_by_id:
                    # Top-most valid old row takes priority over stale bottom duplicates
                    global_old_by_id[cid] = _coalesce_duplicate_row_dict(
                        global_old_by_id[cid], rdict, live_wins_identity=True
                    )
                else:
                    global_old_by_id[cid] = rdict
            else:
                old_custom_by_sheet.setdefault(old_title, []).append(rdict)

    # 2. Pre-detectar la última pestaña canónica donde aparece cada ID en el scrape vivo
    # (por si AF411 listara temporalmente un ID en dos tablas de la misma página, gana la más específica)
    canonical_target_sheet: dict[str, str] = {}
    for title, df_new in sections_new:
        if df_new is None or df_new.empty:
            continue
        for _, row in df_new.iterrows():
            cid, _ = resolve_canonical_af411_id(
                figure_id=row.get("Figure ID"),
                image_url=row.get("Image URL"),
                image_path=row.get("Image Path"),
                detail_link=row.get("Detail Link"),
            )
            if cid:
                # Specific sub-tabs (Deluxe / Exclusives / Beasts) beat generic Action Figures if listed twice
                if cid not in canonical_target_sheet or "action figures" in canonical_target_sheet[cid].lower():
                    canonical_target_sheet[cid] = title

    emitted_ids: Set[str] = set()
    result: List[Tuple[str, pd.DataFrame]] = []

    for title, df_new in sections_new:
        sheet_rows_by_key: dict[str, dict] = {}
        sheet_name_to_key: dict[str, str] = {}

        if df_new is not None and not df_new.empty:
            for _, row in df_new.iterrows():
                rdict = {c: row[c] if c in df_new.columns else "" for c in all_cols}
                name_str = str(rdict.get("Name") or "").strip()
                if not _is_non_empty(name_str):
                    continue

                cid, _ = resolve_canonical_af411_id(
                    figure_id=rdict.get("Figure ID"),
                    image_url=rdict.get("Image URL"),
                    image_path=rdict.get("Image Path"),
                    detail_link=rdict.get("Detail Link"),
                )
                if cid and canonical_target_sheet.get(cid) not in (None, title):
                    continue

                if cid and cid in global_old_by_id:
                    rdict = _coalesce_duplicate_row_dict(
                        rdict, global_old_by_id[cid], live_wins_identity=True
                    )
                else:
                    rdict = _coalesce_duplicate_row_dict(rdict, {}, live_wins_identity=True)

                norm_nm = normalize_name_key(rdict.get("Name"))
                row_key = f"ID:{cid}" if cid else f"NAME:{norm_nm}"

                # Intra-subline Name uniqueness & ID deduplication
                existing_key = None
                if row_key in sheet_rows_by_key:
                    existing_key = row_key
                elif norm_nm in sheet_name_to_key:
                    cand_key = sheet_name_to_key[norm_nm]
                    cand_cid = sheet_rows_by_key[cand_key].get("Figure ID") or ""
                    if not cid or not cand_cid or cid == cand_cid:
                        existing_key = cand_key

                if existing_key:
                    sheet_rows_by_key[existing_key] = _coalesce_duplicate_row_dict(
                        sheet_rows_by_key[existing_key], rdict, live_wins_identity=True
                    )
                else:
                    if cid and cid in emitted_ids:
                        continue
                    sheet_rows_by_key[row_key] = rdict
                    sheet_name_to_key[norm_nm] = row_key
                    if cid:
                        emitted_ids.add(cid)

        # Preservar ítems custom de Supabase (`ORIG-*`) que vivían en esta pestaña sin duplicar Name
        for custom_row in old_custom_by_sheet.get(title, []):
            c_fid = str(custom_row.get("Figure ID") or "").strip()
            norm_nm = normalize_name_key(custom_row.get("Name"))
            if not norm_nm or norm_nm in sheet_name_to_key:
                continue
            if c_fid and c_fid in emitted_ids:
                continue
            rk = f"ID:{c_fid}" if c_fid else f"NAME:{norm_nm}"
            sheet_rows_by_key[rk] = _coalesce_duplicate_row_dict(custom_row, {}, live_wins_identity=True)
            sheet_name_to_key[norm_nm] = rk
            if c_fid:
                emitted_ids.add(c_fid)

        final_rows = list(sheet_rows_by_key.values())
        df_final = pd.DataFrame(final_rows, columns=all_cols) if final_rows else pd.DataFrame(columns=all_cols)
        existing_in_desired = [c for c in DESIRED_ORDER if c in df_final.columns]
        remaining_cols = [c for c in df_final.columns if c not in existing_in_desired]
        df_final = df_final.reindex(columns=existing_in_desired + remaining_cols)
        result.append((title, df_final))

    return result

# =========================
# Excel: escritura
# =========================

def write_excel_with_links(
    excel_path: Path,
    sections: List[Tuple[str, pd.DataFrame]]
) -> None:
    """Escribe Excel final."""
    with pd.ExcelWriter(excel_path, engine="xlsxwriter") as writer:
        wb = writer.book
        title_fmt = wb.add_format({"bg_color": "#ADD8E6", "bold": True})
        fmt_green = wb.add_format({"bg_color": "#C6EFCE", "font_color": "#006100"})
        fmt_red = wb.add_format({"bg_color": "#FFC7CE", "font_color": "#9C0006"})

        used_names: Set[str] = set()

        for title, df in sections:
            sheet_name = unique_sheet_name(title, used_names)
            ws = wb.add_worksheet(sheet_name)
            writer.sheets[sheet_name] = ws

            num_cols = max(1, df.shape[1])
            ws.merge_range(0, 0, 0, num_cols - 1, title, title_fmt)

            df.to_excel(writer, sheet_name=sheet_name, startrow=1, startcol=0, index=False)

            df_rows = df.shape[0]
            if df_rows == 0:
                continue

            if "Adquirido" in df.columns:
                col_idx = df.columns.get_loc("Adquirido")
                data_start = 2
                data_end = 1 + df_rows

                ws.data_validation(
                    data_start, col_idx, data_end, col_idx,
                    {"validate": "list", "source": ["Sí", "No"]}
                )

                col_letter = xlsxwriter.utility.xl_col_to_name(col_idx)
                data_range = f"{col_letter}{data_start+1}:{col_letter}{data_end+1}"

                ws.conditional_format(data_range, {
                    "type": "cell", "criteria": "==", "value": '"Sí"', "format": fmt_green
                })
                ws.conditional_format(data_range, {
                    "type": "cell", "criteria": "==", "value": '"No"', "format": fmt_red
                })

            if "UPC" in df.columns:
                upc_col = df.columns.get_loc("UPC")
                data_start = 2
                for i in range(df_rows):
                    clean_u = clean_barcode_string(df.iat[i, upc_col]) or ""
                    ws.write_string(data_start + i, upc_col, clean_u)

            if "Imagen" in df.columns:
                imagen_col = df.columns.get_loc("Imagen")
                url_col = df.columns.get_loc("Image URL") if "Image URL" in df.columns else None
                path_col = df.columns.get_loc("Image Path") if "Image Path" in df.columns else None
                data_start = 2
                for i in range(df_rows):
                    img_url = str(df.iat[i, url_col]).strip() if url_col is not None and _is_non_empty(df.iat[i, url_col]) else ""
                    img_path = str(df.iat[i, path_col]).strip() if path_col is not None and _is_non_empty(df.iat[i, path_col]) else ""
                    if img_url.startswith(("http://", "https://")):
                        ws.write_url(data_start + i, imagen_col, img_url, string="Ver Imagen")
                    elif img_path:
                        p = Path(img_path)
                        if p.exists():
                            ws.write_url(data_start + i, imagen_col, "file:///" + p.resolve().as_posix(), string="Ver Imagen")

# =========================
# Reporting
# =========================

def generate_text_report(sections: List[Tuple[str, pd.DataFrame]], path: Path):
    """Genera un reporte de auditoría en texto."""
    total_items = 0
    with path.open("w", encoding="utf-8") as f:
        f.write("=== ACTIONFIGURE411 SCRAPING AUDIT REPORT ===\n")
        f.write(f"Generated at: {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
        
        for title, df in sections:
            count = len(df)
            total_items += count
            f.write(f"SECTION: {title}\n")
            f.write(f"  Rows Found: {count}\n")
            if count > 0 and "Name" in df.columns:
                names = df["Name"].tolist()
                ids = df["Figure ID"].tolist() if "Figure ID" in df.columns else ["?"] * len(names)
                
                # Intelligence fields if present
                has_intel = "Popularity" in df.columns
                
                for i, (n, fid) in enumerate(zip(names, ids)):
                    line = f"    - [{fid}] {n}"
                    if has_intel:
                        pop = df.iloc[i].get("Popularity", 0)
                        mom = df.iloc[i].get("Momentum", 1.0)
                        asin = df.iloc[i].get("ASIN", "")
                        upc = df.iloc[i].get("UPC", "")
                        if pop or mom != 1.0 or asin or upc:
                            line += f" | Pop: {pop} | Mom: {mom}x | ASIN: {asin} | UPC: {upc}"
                    f.write(line + "\n")
            f.write("-" * 40 + "\n")
            
        f.write(f"\nTOTAL ITEMS FOUND: {total_items}\n")
        
    logging.info(f"Audit report written to {path}")

# =========================
# Pipeline principal
# =========================

def main(audit_mode: bool = False) -> None:
    """
    Main entry point for scraping and updating the MOTU Catalog.
    Can be called directly from CLI or as a library (NexusService).
    """
    start_time = time.time()
    project_root, excel_path, images_dir = get_project_paths()
    
    session = build_session()
    
    # 1. Leer Excel PREVIO para incrementalidad basada en ID canónico completo
    existing_keys = set()
    if not audit_mode:
        logging.info("Leyendo Excel existente para modo incremental...")
        sections_old_preload = read_existing_excel(excel_path)
        for _, df_old in sections_old_preload:
            if df_old is None or df_old.empty:
                continue
            for _, row in df_old.iterrows():
                cid, _ = resolve_canonical_af411_id(
                    figure_id=row.get("Figure ID"),
                    image_url=row.get("Image URL"),
                    image_path=row.get("Image Path"),
                    detail_link=row.get("Detail Link"),
                )
                has_img = _is_non_empty(row.get("Image URL")) or _is_non_empty(row.get("Image Path"))
                has_intel = (
                    bool(clean_barcode_string(row.get("UPC")))
                    or bool(clean_barcode_string(row.get("ASIN")))
                    or (_safe_float(row.get("Avg")) > 0)
                )
                # Solo omitimos visita de ficha si ya tiene ID canónico, imagen y metadatos básicos
                if cid and has_img and has_intel:
                    existing_keys.add(f"ID:{cid}")
        if len(existing_keys) > 0:
            logging.info("Se encontraron %d figuras completas por ID canónico. Se omitirá su re-descarga (Modo Incremental).", len(existing_keys))
        else:
            logging.info("No se encontraron figuras previas completas. Se realizará descarga completa del catálogo.")

    logging.info("Descargando página índice...")
    resp = safe_get(session, CHECKLIST_URL)
    if resp is None:
        logging.error("No se pudo acceder a la página índice.")
        return
    soup = BeautifulSoup(resp.text, "html.parser")

    logging.info("Buscando secciones...")
    sections_html = find_sections(soup)
    logging.info("Secciones encontradas: %d", len(sections_html))

    # Procesar tablas
    sections_new: List[Tuple[str, pd.DataFrame]] = []
    for i, (title, tbl) in enumerate(sections_html):
        # In audit mode, we only fetch details for the FIRST item of the FIRST section as a "SMOKE TEST"
        # unless user wants more. This improves visibility without a full slow scan.
        is_smoke_test = audit_mode and i == 0
        logging.info("Procesando sección: %s (AuditMode=%s, SmokeTest=%s)", title, audit_mode, is_smoke_test)
        
        # If smoke test, we tell process_table to fetch at least ONE detail even in fast mode
        df = process_table(tbl, session, images_dir, fast_mode=(audit_mode and not is_smoke_test), existing_keys=existing_keys)
        sections_new.append((title, df))
        if not audit_mode or is_smoke_test:
            polite_pause()

    if audit_mode:
        # Generate Report Only
        report_path = project_root.parent / "logs" / "scraping_report.txt"
        report_path.parent.mkdir(exist_ok=True)
        generate_text_report(sections_new, report_path)
        print(f"Report generated at: {report_path.absolute()}")
        return

    # Normal Flow: Merge and Write Excel
    try:
        # Re-leemos el Excel para merge robusto
        sections_old = read_existing_excel(excel_path)
        sections_final = combine_sections(sections_new, sections_old)
        write_excel_with_links(excel_path, sections_final)
    except Exception as e:
        import traceback
        logging.error(f"❌ Error during Excel Merge/Write: {e}\n{traceback.format_exc()}")
        raise

    elapsed = time.time() - start_time
    logging.info("Extracción completada en %s", time.strftime("%H:%M:%S", time.gmtime(elapsed)))
    logging.info("Resultado guardado en: %s", excel_path)

def get_scraped_data() -> List[Tuple[str, pd.DataFrame]]:
    """Clean Architecture Entrypoint (Returns Data instead of writing to File)"""
    project_root, excel_path, images_dir = get_project_paths()
    session = build_session()
    
    resp = safe_get(session, CHECKLIST_URL)
    if resp is None: return []
        
    soup = BeautifulSoup(resp.text, "html.parser")
    sections_html = find_sections(soup)
    
    sections_data = []
    for title, tbl in sections_html:
        df = process_table(tbl, session, images_dir, fast_mode=False)
        sections_data.append((title, df))
        polite_pause()
        
    return sections_data

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="ActionFigures411 Scraper & Updater")
    parser.add_argument("--report", action="store_true", help="Run in audit mode (no downloads, generates report)")
    # Use parse_known_args to avoid crashing when called with other flags in multi-script environments
    args, unknown = parser.parse_known_args()
    
    main(audit_mode=args.report)