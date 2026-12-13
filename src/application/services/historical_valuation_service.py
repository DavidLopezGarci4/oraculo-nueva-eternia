"""
Motor cuantitativo de valoración histórica ponderada y fotos trimestrales ("Quarterly Weighted Snapshots").

Responsabilidades:
1. Codificar y decodificar fotos trimestrales dentro de `ProductMonthlyStatsModel`
   (`source_type = "Quarterly-Weighted"`, `month = 101..104` para T1..T4) sin requerir DDL adicional.
2. Deduplicar historial dentro de cada trimestre por oferta (`1 oferta única = 1 voto` usando su
   mediana trimestral) y filtrar valores atípicos con Tukey IQR (`len >= 4`).
3. Preservar de forma inmutable las fotos trimestrales cerradas tras la purga FinOps (> 180 días)
   para que ninguna figura escasa que pierda sus ofertas activas vuelva a depreciarse hasta su
   PVP original (`retail_price`).
4. Calcular el Precio Medio Ponderado Histórico (`avg_market_price`), la Guía de Compra
   Recomendada (`p25_price`) y el `market_momentum` trimestral para valoración en O(1).
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.core.url_utils import normalize_url

QUARTERLY_SOURCE_TYPE = "Quarterly-Weighted"
QUARTERLY_MONTH_OFFSET = 100  # 101=T1, 102=T2, 103=T3, 104=T4


def ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Devuelve `dt` en UTC aware o `None`."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def quarter_from_month(month: int) -> int:
    """Convierte mes `1..12` en trimestre `1..4`."""
    m = max(1, min(12, int(month)))
    return ((m - 1) // 3) + 1


def encode_quarter_month(quarter: int) -> int:
    """Codifica un trimestre `1..4` como `101..104` en `ProductMonthlyStatsModel.month`."""
    q = max(1, min(4, int(quarter)))
    return QUARTERLY_MONTH_OFFSET + q


def decode_quarter_month(month_val: Optional[int]) -> Optional[int]:
    """Devuelve `1..4` si `month_val` representa una foto trimestral (`101..104`), si no `None`."""
    if month_val is None:
        return None
    val = int(month_val)
    if 101 <= val <= 104:
        return val - QUARTERLY_MONTH_OFFSET
    return None


def is_quarterly_stat_row(stat_row: Any) -> bool:
    """Detecta si un registro `ProductMonthlyStatsModel` es una foto trimestral."""
    src = getattr(stat_row, "source_type", None)
    mo = getattr(stat_row, "month", None)
    return src == QUARTERLY_SOURCE_TYPE or decode_quarter_month(mo) is not None


def quarter_end_datetime(year: int, quarter: int) -> datetime:
    """Fecha representativa de cierre de trimestre en UTC."""
    end_days = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}
    q = max(1, min(4, int(quarter)))
    month, day = end_days[q]
    return datetime(int(year), month, day, 23, 59, 59, tzinfo=timezone.utc)


def quarter_label(year: int, quarter: int) -> str:
    """Etiqueta legible en español: `YYYY-T1` .. `YYYY-T4`."""
    return f"{int(year)}-T{max(1, min(4, int(quarter)))}"


def quarters_between(later_yq: Tuple[int, int], earlier_yq: Tuple[int, int]) -> int:
    """Número entero de trimestres entre `(year, quarter)` más reciente y anterior."""
    return max(0, (later_yq[0] - earlier_yq[0]) * 4 + (later_yq[1] - earlier_yq[1]))


def iter_quarters_inclusive(
    start_yq: Tuple[int, int],
    end_yq: Tuple[int, int],
    *,
    max_quarters: int = 40,
) -> List[Tuple[int, int]]:
    """
    Genera la secuencia continua `(year, quarter)` desde `start_yq` hasta `end_yq` inclusive,
    limitada a `max_quarters` trimestres para blindaje frente a fechas anómalas.
    """
    if start_yq > end_yq:
        return []
    span = (end_yq[0] - start_yq[0]) * 4 + (end_yq[1] - start_yq[1]) + 1
    if span > max_quarters:
        # Recortar desde atrás para conservar siempre la ventana reciente de `max_quarters`
        start_linear = (end_yq[0] * 4 + (end_yq[1] - 1)) - (max_quarters - 1)
        start_yq = (start_linear // 4, (start_linear % 4) + 1)

    res: List[Tuple[int, int]] = []
    yr, q = start_yq
    while (yr, q) <= end_yq:
        res.append((yr, q))
        if q == 4:
            yr += 1
            q = 1
        else:
            q += 1
    return res


def tukey_filter_weighted(
    samples: Sequence[Tuple[float, float]],
    *,
    min_floor: float = 4.0,
) -> List[Tuple[float, float]]:
    """
    Aplica filtro Tukey IQR (1.5 * IQR) sobre pares `(price, weight)` cuando `len >= 4`.
    Si todas las muestras quedaran excluidas, conserva las muestras positivas originales.
    """
    valid = [(float(p), max(1e-6, float(w))) for p, w in samples if p is not None and float(p) > 0]
    if len(valid) < 4:
        return valid

    sorted_prices = sorted(p for p, _ in valid)
    n = len(sorted_prices)
    q1 = sorted_prices[n // 4]
    q3 = sorted_prices[(3 * n) // 4]
    iqr = q3 - q1

    low_bound = max(min_floor, q1 - 1.5 * iqr)
    high_bound = q3 + 1.5 * iqr
    filtered = [(p, w) for p, w in valid if low_bound <= p <= high_bound]
    if filtered:
        return filtered

    # Si las precios válidos son legítimamente inferiores a `min_floor`, reintenta sin suelo fijo
    relaxed_low = max(0.01, q1 - 1.5 * iqr)
    relaxed = [(p, w) for p, w in valid if relaxed_low <= p <= high_bound]
    return relaxed if relaxed else valid


def weighted_mean(samples: Sequence[Tuple[float, float]]) -> float:
    """Media ponderada segura para pares `(price, weight)`."""
    valid = [(float(p), max(1e-6, float(w))) for p, w in samples if p is not None and float(p) > 0]
    if not valid:
        return 0.0
    total_w = sum(w for _, w in valid)
    if total_w <= 0:
        return float(statistics.mean(p for p, _ in valid))
    return sum(p * w for p, w in valid) / total_w


def weighted_quantile(samples: Sequence[Tuple[float, float]], q: float) -> float:
    """
    Calcula el cuantil ponderado `q in [0, 1]` por interpolación de punto medio acumulado.
    Con pesos iguales coincide con la mediana/percentiles empíricos continuos.
    """
    valid = sorted(
        ((float(p), max(1e-6, float(w))) for p, w in samples if p is not None and float(p) > 0),
        key=lambda item: item[0],
    )
    if not valid:
        return 0.0
    if len(valid) == 1:
        return valid[0][0]

    q_clamped = max(0.0, min(1.0, float(q)))
    total_w = sum(w for _, w in valid)
    if total_w <= 0:
        idx = min(len(valid) - 1, max(0, int(round(q_clamped * (len(valid) - 1)))))
        return valid[idx][0]

    cdf: List[Tuple[float, float]] = []
    cum = 0.0
    for price, w in valid:
        mid = (cum + w * 0.5) / total_w
        cdf.append((mid, price))
        cum += w

    if q_clamped <= cdf[0][0]:
        return cdf[0][1]
    if q_clamped >= cdf[-1][0]:
        return cdf[-1][1]

    for idx in range(len(cdf) - 1):
        m0, p0 = cdf[idx]
        m1, p1 = cdf[idx + 1]
        if m0 <= q_clamped <= m1:
            span = m1 - m0
            if span <= 0:
                return p1
            ratio = (q_clamped - m0) / span
            return p0 + ratio * (p1 - p0)
    return cdf[-1][1]


def _channel_weight(source_type: Optional[str], is_sold: bool = False) -> float:
    """Ponderación de fiabilidad por canal y señal de venta real."""
    if source_type == "Peer-to-Peer":
        return 1.35 if is_sold else 1.0
    return 0.90


def _offer_dedup_key(offer: Any) -> str:
    """Clave única por oferta para evitar duplicados de URL normalizada."""
    url = getattr(offer, "url", None) or ""
    norm = normalize_url(url)
    if norm:
        return norm
    shop = getattr(offer, "shop_name", None) or "Shop"
    oid = getattr(offer, "id", None)
    return f"{shop}:{oid}" if oid is not None else f"{shop}:{id(offer)}"


def deduplicate_offers(offers: Iterable[Any]) -> List[Any]:
    """
    Deduplica una colección de `OfferModel` por URL normalizada, priorizando ofertas
    activas o más recientes cuando hubiera colisiones legacy.
    """
    best_by_key: Dict[str, Any] = {}
    for o in offers:
        price = getattr(o, "price", None)
        if not price or float(price) <= 0:
            continue
        key = _offer_dedup_key(o)
        prev = best_by_key.get(key)
        if prev is None:
            best_by_key[key] = o
            continue
        prev_avail = bool(getattr(prev, "is_available", False))
        curr_avail = bool(getattr(o, "is_available", False))
        if curr_avail and not prev_avail:
            best_by_key[key] = o
            continue
        if curr_avail == prev_avail:
            prev_dt = ensure_utc(getattr(prev, "last_seen", None) or getattr(prev, "first_seen_at", None))
            curr_dt = ensure_utc(getattr(o, "last_seen", None) or getattr(o, "first_seen_at", None))
            if curr_dt and (prev_dt is None or curr_dt > prev_dt):
                best_by_key[key] = o
    return list(best_by_key.values())


def compute_quarterly_snapshots_for_product(
    raw_history_rows: Sequence[Tuple[Optional[int], float, Optional[datetime], Optional[str], bool]],
    offers: Sequence[Any],
    existing_stats: Sequence[Any],
    *,
    now: Optional[datetime] = None,
) -> Dict[Tuple[int, int], Dict[str, Any]]:
    """
    Calcula las fotos trimestrales `(year, quarter) -> metrics_dict` de un producto.

    - Deduplica `PriceHistoryModel` por `(year, quarter, offer_id)` (`1 oferta = 1 voto`),
      tomando la mediana de esa oferta dentro del trimestre.
    - Complementa con `OfferModel` cuyas ofertas no tengan filas de historial en su trimestre.
    - Reconstruye trimestres pasados ya purgados usando `ProductMonthlyStatsModel` (`month 1..12`)
      y respeta la inmutabilidad de fotos `"Quarterly-Weighted"` con muestras reales (`offers_count > 0`)
      ya selladas en trimestres pasados tras una purga FinOps.
    - Arrastra la última foto válida (`offers_count = 0`, `is_carried_forward = True`) en cualquier
      trimestre intermedio o actual sin ventas para no desvirtuar series ni caer a 0 EUR.
    """
    now_utc = ensure_utc(now) or datetime.now(timezone.utc)
    current_yq = (now_utc.year, quarter_from_month(now_utc.month))

    # Separar fotos trimestrales ya guardadas y estadísticas mensuales históricas
    sealed_quarterly: Dict[Tuple[int, int], Any] = {}
    monthly_by_quarter: Dict[Tuple[int, int], List[Any]] = defaultdict(list)

    for st in existing_stats:
        if not getattr(st, "year", None) or not getattr(st, "month", None):
            continue
        q_dec = decode_quarter_month(st.month)
        if q_dec is not None:
            sealed_quarterly[(int(st.year), q_dec)] = st
        elif 1 <= int(st.month) <= 12:
            if float(getattr(st, "avg_price", 0.0) or 0.0) > 0:
                q_num = quarter_from_month(int(st.month))
                monthly_by_quarter[(int(st.year), q_num)].append(st)

    # Paso A: Agrupar historial granular por (year, quarter, offer_id) -> mediana por oferta
    per_offer_quarter: Dict[Tuple[int, int, str], Dict[str, Any]] = {}
    for offer_id, price_val, rec_at, source_type, is_sold in raw_history_rows:
        if rec_at is None or price_val is None or float(price_val) <= 0:
            continue
        dt_utc = ensure_utc(rec_at)
        if dt_utc is None:
            continue
        yq = (dt_utc.year, quarter_from_month(dt_utc.month))
        oid_key = f"id:{offer_id}" if offer_id is not None else f"anon:{dt_utc.isoformat()}"
        bucket_key = (yq[0], yq[1], oid_key)
        entry = per_offer_quarter.get(bucket_key)
        if entry is None:
            per_offer_quarter[bucket_key] = {
                "prices": [float(price_val)],
                "source_type": source_type or "Retail",
                "is_sold": bool(is_sold),
            }
        else:
            entry["prices"].append(float(price_val))
            if is_sold:
                entry["is_sold"] = True

    quarter_samples: Dict[Tuple[int, int], List[Tuple[float, float]]] = defaultdict(list)
    seen_offer_ids_by_q: Dict[Tuple[int, int], set[str]] = defaultdict(set)

    for (yr, q_num, oid_key), entry in per_offer_quarter.items():
        med_p = float(statistics.median(entry["prices"]))
        weight = _channel_weight(entry["source_type"], entry["is_sold"])
        quarter_samples[(yr, q_num)].append((med_p, weight))
        seen_offer_ids_by_q[(yr, q_num)].add(oid_key)

    # Paso B: Complementar con ofertas cuyas observaciones no estén reflejadas en price_history del trimestre
    deduped_offers = deduplicate_offers(offers)
    for o in deduped_offers:
        o_price = getattr(o, "price", None)
        if not o_price or float(o_price) <= 0:
            continue
        ref_dt = ensure_utc(getattr(o, "last_seen", None) or getattr(o, "first_seen_at", None))
        if ref_dt is None:
            continue
        yq = (ref_dt.year, quarter_from_month(ref_dt.month))
        oid = getattr(o, "id", None)
        oid_key = f"id:{oid}" if oid is not None else _offer_dedup_key(o)
        if oid_key in seen_offer_ids_by_q[yq]:
            continue
        seen_offer_ids_by_q[yq].add(oid_key)
        weight = _channel_weight(getattr(o, "source_type", "Retail"), bool(getattr(o, "is_sold", False)))
        quarter_samples[yq].append((float(o_price), weight))

    all_yqs = sorted(set(quarter_samples.keys()) | set(monthly_by_quarter.keys()) | set(sealed_quarterly.keys()))
    observed_snapshots: Dict[Tuple[int, int], Dict[str, Any]] = {}

    for yq in all_yqs:
        raw_votes = quarter_samples.get(yq, [])
        existing_sealed = sealed_quarterly.get(yq)
        monthly_rows = monthly_by_quarter.get(yq, [])
        existing_sealed_cnt = int(existing_sealed.offers_count or 0) if existing_sealed is not None else 0

        # Inmutabilidad para trimestres cerrados con muestras reales si la purga eliminó filas crudas
        if (
            existing_sealed is not None
            and yq < current_yq
            and existing_sealed_cnt > 0
            and len(raw_votes) < existing_sealed_cnt
            and float(existing_sealed.avg_price or 0.0) > 0
        ):
            observed_snapshots[yq] = {
                "year": yq[0],
                "quarter": yq[1],
                "label": quarter_label(yq[0], yq[1]),
                "date": quarter_end_datetime(yq[0], yq[1]).date().isoformat(),
                "avg_price": round(float(existing_sealed.avg_price or 0.0), 2),
                "median_price": round(float(existing_sealed.median_price or existing_sealed.avg_price or 0.0), 2),
                "p25_price": round(float(existing_sealed.p25_price or existing_sealed.avg_price or 0.0), 2),
                "p75_price": round(float(existing_sealed.p75_price or existing_sealed.avg_price or 0.0), 2),
                "min_price": round(float(existing_sealed.min_price or 0.0), 2),
                "max_price": round(float(existing_sealed.max_price or 0.0), 2),
                "std_dev_price": round(float(existing_sealed.std_dev_price or 0.0), 4),
                "offers_count": existing_sealed_cnt,
                "from_sealed": True,
                "is_carried_forward": False,
            }
            continue

        if raw_votes:
            filtered = tukey_filter_weighted(raw_votes)
            raw_prices = [p for p, _ in raw_votes]
            filtered_prices = [p for p, _ in filtered]
            avg_p = weighted_mean(filtered)
            med_p = weighted_quantile(filtered, 0.50)
            p25_p = weighted_quantile(filtered, 0.25)
            p75_p = weighted_quantile(filtered, 0.75)
            std_dev = statistics.stdev(filtered_prices) if len(filtered_prices) >= 2 else 0.0
            observed_snapshots[yq] = {
                "year": yq[0],
                "quarter": yq[1],
                "label": quarter_label(yq[0], yq[1]),
                "date": quarter_end_datetime(yq[0], yq[1]).date().isoformat(),
                "avg_price": round(avg_p, 2),
                "median_price": round(med_p, 2),
                "p25_price": round(p25_p, 2),
                "p75_price": round(p75_p, 2),
                "min_price": round(min(raw_prices), 2),
                "max_price": round(max(raw_prices), 2),
                "std_dev_price": round(std_dev, 4),
                "offers_count": len(filtered),
                "from_sealed": False,
                "is_carried_forward": False,
            }
        elif monthly_rows:
            # Reconstrucción a partir de estadísticas mensuales 1..12 (datos > 6M ya purgados)
            m_samples: List[Tuple[float, float]] = []
            m_p25_samples: List[Tuple[float, float]] = []
            m_p75_samples: List[Tuple[float, float]] = []
            mins: List[float] = []
            maxs: List[float] = []
            total_cnt = 0

            for mr in monthly_rows:
                rep_p = float(getattr(mr, "median_price", None) or getattr(mr, "avg_price", 0.0) or 0.0)
                if rep_p <= 0:
                    continue
                cnt = max(1, int(getattr(mr, "offers_count", 1) or 1))
                w = float(cnt) * _channel_weight(getattr(mr, "source_type", "Retail"))
                m_samples.append((rep_p, w))
                p25_val = float(getattr(mr, "p25_price", None) or rep_p)
                p75_val = float(getattr(mr, "p75_price", None) or rep_p)
                if p25_val > 0:
                    m_p25_samples.append((p25_val, w))
                if p75_val > 0:
                    m_p75_samples.append((p75_val, w))
                if getattr(mr, "min_price", None) and float(mr.min_price) > 0:
                    mins.append(float(mr.min_price))
                if getattr(mr, "max_price", None) and float(mr.max_price) > 0:
                    maxs.append(float(mr.max_price))
                total_cnt += cnt

            if m_samples:
                avg_p = weighted_mean(m_samples)
                med_p = weighted_quantile(m_samples, 0.50)
                p25_p = weighted_mean(m_p25_samples) if m_p25_samples else med_p
                p75_p = weighted_mean(m_p75_samples) if m_p75_samples else med_p
                observed_snapshots[yq] = {
                    "year": yq[0],
                    "quarter": yq[1],
                    "label": quarter_label(yq[0], yq[1]),
                    "date": quarter_end_datetime(yq[0], yq[1]).date().isoformat(),
                    "avg_price": round(avg_p, 2),
                    "median_price": round(med_p, 2),
                    "p25_price": round(p25_p, 2),
                    "p75_price": round(p75_p, 2),
                    "min_price": round(min(mins) if mins else avg_p, 2),
                    "max_price": round(max(maxs) if maxs else avg_p, 2),
                    "std_dev_price": 0.0,
                    "offers_count": max(1, total_cnt),
                    "from_sealed": False,
                    "is_carried_forward": False,
                }
        elif existing_sealed is not None and existing_sealed_cnt > 0 and float(existing_sealed.avg_price or 0.0) > 0:
            observed_snapshots[yq] = {
                "year": yq[0],
                "quarter": yq[1],
                "label": quarter_label(yq[0], yq[1]),
                "date": quarter_end_datetime(yq[0], yq[1]).date().isoformat(),
                "avg_price": round(float(existing_sealed.avg_price or 0.0), 2),
                "median_price": round(float(existing_sealed.median_price or existing_sealed.avg_price or 0.0), 2),
                "p25_price": round(float(existing_sealed.p25_price or existing_sealed.avg_price or 0.0), 2),
                "p75_price": round(float(existing_sealed.p75_price or existing_sealed.avg_price or 0.0), 2),
                "min_price": round(float(existing_sealed.min_price or 0.0), 2),
                "max_price": round(float(existing_sealed.max_price or 0.0), 2),
                "std_dev_price": round(float(existing_sealed.std_dev_price or 0.0), 4),
                "offers_count": existing_sealed_cnt,
                "from_sealed": True,
                "is_carried_forward": False,
            }

    if not observed_snapshots:
        return {}

    # Arrastrar última foto válida (carry-forward, offers_count=0) en trimestres vacíos hasta hoy
    first_yq = min(observed_snapshots.keys())
    last_yq = max(max(observed_snapshots.keys()), current_yq)
    snapshots: Dict[Tuple[int, int], Dict[str, Any]] = {}
    last_valid_snap: Optional[Dict[str, Any]] = None

    for yq in iter_quarters_inclusive(first_yq, last_yq):
        obs = observed_snapshots.get(yq)
        if obs is not None and float(obs.get("avg_price") or 0.0) > 0:
            snapshots[yq] = obs
            last_valid_snap = obs
        elif last_valid_snap is not None:
            snapshots[yq] = {
                "year": yq[0],
                "quarter": yq[1],
                "label": quarter_label(yq[0], yq[1]),
                "date": quarter_end_datetime(yq[0], yq[1]).date().isoformat(),
                "avg_price": last_valid_snap["avg_price"],
                "median_price": last_valid_snap["median_price"],
                "p25_price": last_valid_snap["p25_price"],
                "p75_price": last_valid_snap["p75_price"],
                "min_price": last_valid_snap["min_price"],
                "max_price": last_valid_snap["max_price"],
                "std_dev_price": 0.0,
                "offers_count": 0,
                "from_sealed": False,
                "is_carried_forward": True,
            }

    return snapshots


def compute_product_historical_metrics(
    product: Any,
    offers: Sequence[Any],
    existing_stats: Sequence[Any],
    *,
    raw_history_rows: Optional[Sequence[Tuple[Optional[int], float, Optional[datetime], Optional[str], bool]]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Calcula las métricas persistentes de mercado 100% europeo de una figura integrando:
    - Ofertas activas/vendidas recientes en Europa (deduplicadas, ponderadas por recencia e IQR).
    - Fotos trimestrales reales `"Quarterly-Weighted"` (y mensuales heredadas), usando las
      fotos arrastradas (`offers_count == 0`) solo para continuidad temporal de gráficas sin
      diluir el cálculo ponderado.
    - Descarte total (0%) de `avg_p2p_price_us` en valoración y Guía de Compra P25.
    """
    now_utc = ensure_utc(now) or datetime.now(timezone.utc)
    current_yq = (now_utc.year, quarter_from_month(now_utc.month))
    deduped_offers = deduplicate_offers(offers)

    quarterly_snapshots = compute_quarterly_snapshots_for_product(
        raw_history_rows or [],
        deduped_offers,
        existing_stats,
        now=now_utc,
    )

    real_quarterly_rows = [
        st for st in existing_stats
        if is_quarterly_stat_row(st) and int(getattr(st, "offers_count", 0) or 0) > 0
    ]
    has_quarterly_sealed = len(real_quarterly_rows) > 0

    # Memoria histórica ponderada calculada ÚNICAMENTE sobre trimestres con observaciones reales (offers_count > 0)
    sorted_yqs = sorted(quarterly_snapshots.keys())
    real_yqs = [
        yq for yq in sorted_yqs
        if not quarterly_snapshots[yq].get("is_carried_forward")
        and int(quarterly_snapshots[yq].get("offers_count") or 0) > 0
        and float(quarterly_snapshots[yq].get("avg_price") or 0.0) > 0
    ]
    latest_real_yq = real_yqs[-1] if real_yqs else current_yq

    q_avg_samples: List[Tuple[float, float]] = []
    q_p25_samples: List[Tuple[float, float]] = []
    for yq in real_yqs:
        snap = quarterly_snapshots[yq]
        snap_avg = float(snap.get("avg_price") or 0.0)
        q_age = quarters_between(latest_real_yq, yq)
        w_q = (0.5 ** (q_age / 2.0)) * max(1.0, math.log2(1.0 + max(1, int(snap.get("offers_count") or 1))))
        q_avg_samples.append((snap_avg, w_q))
        snap_p25 = float(snap.get("p25_price") or snap_avg)
        if snap_p25 > 0:
            q_p25_samples.append((snap_p25, w_q))

    hist_quarterly_avg = weighted_mean(q_avg_samples)
    hist_quarterly_p25 = weighted_mean(q_p25_samples) if q_p25_samples else hist_quarterly_avg

    # Métricas por canal (100% EU)
    retail_vals = [
        float(o.price)
        for o in deduped_offers
        if getattr(o, "source_type", None) == "Retail" and getattr(o, "is_available", False) and float(o.price) > 0
    ]
    retail_avg = round(sum(retail_vals) / len(retail_vals), 2) if retail_vals else 0.0

    sold_p2p = [
        o for o in deduped_offers
        if getattr(o, "source_type", None) == "Peer-to-Peer" and getattr(o, "is_sold", False) and float(o.price) > 0
    ]
    active_p2p = [
        o for o in deduped_offers
        if getattr(o, "source_type", None) == "Peer-to-Peer" and getattr(o, "is_available", False) and float(o.price) > 0
    ]
    eu_p2p_offers = sold_p2p if sold_p2p else active_p2p
    eu_p2p_vals = sorted(float(o.price) for o in eu_p2p_offers)
    eu_avg = round(sum(eu_p2p_vals) / len(eu_p2p_vals), 2) if eu_p2p_vals else 0.0
    eu_p25 = round(eu_p2p_vals[int(len(eu_p2p_vals) * 0.25)], 2) if eu_p2p_vals else 0.0

    # Muestras activas ponderadas (todas las ofertas vivas o P2P vendidas recientes)
    decay_lambda = math.log(2.0) / 90.0
    active_samples: List[Tuple[float, float]] = []
    active_offers_count = 0
    for o in deduped_offers:
        is_avail = bool(getattr(o, "is_available", False))
        is_sold = bool(getattr(o, "is_sold", False))
        if is_avail:
            active_offers_count += 1
        if not is_avail and not is_sold:
            continue
        o_dt = ensure_utc(getattr(o, "last_seen", None) or getattr(o, "first_seen_at", None)) or now_utc
        age_days = max(0.0, (now_utc - o_dt).total_seconds() / 86400.0)
        if not is_avail and age_days > 180.0:
            continue
        avail_boost = 1.35 if is_sold else 1.15
        w = math.exp(-decay_lambda * age_days) * avail_boost
        active_samples.append((float(o.price), w))

    if active_samples:
        active_samples = tukey_filter_weighted(active_samples)
        if len(active_samples) < 4 and hist_quarterly_avg > 0:
            non_broken = [(p, w) for p, w in active_samples if p >= 0.45 * hist_quarterly_avg]
            if non_broken:
                active_samples = non_broken

    active_weighted_avg = weighted_mean(active_samples)
    active_p25 = weighted_quantile(active_samples, 0.25) if active_samples else 0.0

    us_avg = float(getattr(product, "avg_p2p_price_us", 0.0) or 0.0)
    prev_avg_market = float(getattr(product, "avg_market_price", 0.0) or 0.0)
    prev_p25 = float(getattr(product, "p25_price", 0.0) or 0.0)

    has_prior_closed_quarter = any(yq < current_yq for yq in real_yqs)
    valuation_source = "launch_msrp"
    recommended_p25 = 0.0

    if active_weighted_avg > 0 and hist_quarterly_avg > 0 and has_quarterly_sealed and has_prior_closed_quarter:
        # Pulso activo combinado con memoria histórica real europea (60% activo + 40% histórico)
        weighted_avg = 0.60 * active_weighted_avg + 0.40 * hist_quarterly_avg
        recommended_p25 = 0.60 * (active_p25 or active_weighted_avg) + 0.40 * hist_quarterly_p25
        valuation_source = "historical_blend"
    elif active_weighted_avg > 0:
        # Solo mercado vivo europeo (si hay P2P activo conserva su referencia P2P; si no, media Retail)
        if eu_avg > 0:
            weighted_avg = eu_avg
            recommended_p25 = eu_p25 if eu_p25 > 0 else active_p25
        else:
            weighted_avg = active_weighted_avg
            recommended_p25 = active_p25 if active_p25 > 0 else round(active_weighted_avg * 0.88, 2)
        valuation_source = "active_market"
    elif hist_quarterly_avg > 0:
        # 0 ofertas activas hoy -> 100% memoria histórica ponderada europea (nunca baja al PVP ni se contamina con EE. UU.)
        weighted_avg = hist_quarterly_avg
        recommended_p25 = hist_quarterly_p25 if hist_quarterly_p25 > 0 else round(hist_quarterly_avg * 0.88, 2)
        valuation_source = "historical_memory"
    elif prev_avg_market > 0 and not (us_avg > 0 and abs(prev_avg_market - us_avg) < 0.05):
        # Conservar valoración previa solo si NO es una copia heredada del precio americano (AF411 US)
        weighted_avg = prev_avg_market
        recommended_p25 = prev_p25 if prev_p25 > 0 else round(prev_avg_market * 0.88, 2)
        valuation_source = "historical_memory"
    else:
        # Sin mercado europeo ni histórico previo -> limpiar posibles restos US antiguos para usar PVP salida
        weighted_avg = 0.0
        recommended_p25 = 0.0
        valuation_source = "launch_msrp"

    gap = ((eu_avg - us_avg) / us_avg * 100.0) if (eu_avg > 0 and us_avg > 0) else 0.0

    # Momentum dinámico comparado entre últimos puntos reales o respecto al trimestre previo
    momentum = 1.0
    final_fmv = round(weighted_avg, 2)
    closed_yqs = [yq for yq in sorted_yqs if yq < current_yq and quarterly_snapshots[yq]["avg_price"] > 0]
    baseline_yq = closed_yqs[-1] if closed_yqs else (sorted_yqs[0] if len(sorted_yqs) >= 2 else None)
    if baseline_yq is not None and final_fmv > 0:
        base_q_price = float(quarterly_snapshots[baseline_yq]["avg_price"])
        if base_q_price > 0:
            momentum = round(max(0.5, min(2.5, final_fmv / base_q_price)), 3)

    if recommended_p25 > final_fmv > 0:
        recommended_p25 = round(final_fmv * 0.92, 2)

    persisted_p2p_eu = eu_avg if eu_avg > 0 else (
        round(hist_quarterly_avg, 2) if (active_offers_count == 0 and hist_quarterly_avg > 0) else 0.0
    )

    return {
        "avg_retail_price": retail_avg,
        "avg_p2p_price_eu": persisted_p2p_eu,
        "avg_p2p_price": persisted_p2p_eu,
        "avg_market_price": final_fmv,
        "p25_price": round(recommended_p25, 2) if recommended_p25 > 0 else (0.0 if valuation_source == "launch_msrp" else round(prev_p25, 2)),
        "p25_p2p_price": eu_p25 if eu_p25 > 0 else (round(recommended_p25, 2) if recommended_p25 > 0 else 0.0),
        "market_gap": round(gap, 2),
        "market_momentum": momentum,
        "valuation_source": valuation_source,
        "active_offers_count": active_offers_count,
        "quarterly_snapshots": quarterly_snapshots,
        "hist_quarterly_avg": round(hist_quarterly_avg, 2),
        "hist_quarterly_p25": round(hist_quarterly_p25, 2),
    }


def apply_computed_metrics_to_product(product: Any, metrics: Dict[str, Any]) -> None:
    """Aplica de forma segura las métricas calculadas sobre una instancia de `ProductModel`."""
    product.avg_retail_price = metrics["avg_retail_price"]
    product.avg_p2p_price_eu = metrics["avg_p2p_price_eu"]
    product.avg_p2p_price = metrics["avg_p2p_price"]
    product.market_gap = metrics["market_gap"]
    if metrics["valuation_source"] == "launch_msrp":
        product.avg_market_price = 0.0
        product.p25_price = 0.0
        product.p25_p2p_price = 0.0
    else:
        if metrics["avg_market_price"] > 0 or not (getattr(product, "avg_market_price", 0.0) or 0.0) > 0:
            product.avg_market_price = metrics["avg_market_price"]
        if metrics["p25_price"] > 0:
            product.p25_price = metrics["p25_price"]
        if metrics["p25_p2p_price"] > 0:
            product.p25_p2p_price = metrics["p25_p2p_price"]
    product.market_momentum = metrics["market_momentum"]
    product.market_momentum = metrics["market_momentum"]
