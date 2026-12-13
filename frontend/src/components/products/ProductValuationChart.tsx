import React, { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
    TrendingUp,
    TrendingDown,
    Target,
    ShieldCheck,
    Clock,
    AlertCircle,
    Calendar,
} from 'lucide-react';
import {
    getProductValuationHistory,
    type ProductValuationHistory,
    type ValuationHistoryPoint,
} from '../../api/products';

interface ProductValuationChartProps {
    productId: number;
    isVintage?: boolean;
    compact?: boolean;
}

const ProductValuationChart: React.FC<ProductValuationChartProps> = ({
    productId,
    isVintage = false,
    compact = false,
}) => {
    const {
        data,
        isLoading,
        isError,
    } = useQuery<ProductValuationHistory>({
        queryKey: ['product-valuation-history', productId],
        queryFn: () => getProductValuationHistory(productId),
        enabled: !!productId,
        staleTime: 1000 * 60 * 5,
    });

    const [hoverIdx, setHoverIdx] = useState<number | null>(null);
    const [svgSize, setSvgSize] = useState<{ width: number; height: number }>({
        width: compact ? 360 : 680,
        height: compact ? 136 : 168,
    });
    const boxRef = useRef<HTMLDivElement | null>(null);
    const svgRef = useRef<SVGSVGElement | null>(null);

    useEffect(() => {
        setHoverIdx(null);
    }, [productId]);

    useEffect(() => {
        const el = svgRef.current || boxRef.current;
        if (!el) return;

        const updateSize = () => {
            const target = svgRef.current || boxRef.current;
            if (!target) return;
            const rect = target.getBoundingClientRect();
            if (rect.width > 0 && rect.height > 0) {
                setSvgSize({
                    width: Math.max(220, Math.round(rect.width)),
                    height: Math.max(compact ? 116 : 140, Math.round(rect.height)),
                });
            }
        };

        updateSize();
        const observer = new ResizeObserver(() => updateSize());
        observer.observe(el);
        window.addEventListener('resize', updateSize);
        return () => {
            observer.disconnect();
            window.removeEventListener('resize', updateSize);
        };
    }, [data, isLoading, compact]);

    if (isLoading) {
        return (
            <div className="rounded-2xl border border-white/10 bg-slate-950/70 p-4 animate-pulse space-y-3">
                <div className="h-4 w-44 rounded bg-slate-800/80" />
                <div className="grid grid-cols-3 gap-2">
                    <div className="h-14 rounded-xl bg-slate-900/80" />
                    <div className="h-14 rounded-xl bg-slate-900/80" />
                    <div className="h-14 rounded-xl bg-slate-900/80" />
                </div>
                <div className={`${compact ? 'h-28' : 'h-36'} rounded-xl bg-slate-900/60`} />
            </div>
        );
    }

    if (isError || !data) {
        return (
            <div className="rounded-2xl border border-white/10 bg-slate-950/70 p-4 flex items-center gap-2.5 text-xs text-slate-400">
                <AlertCircle className="h-4 w-4 text-slate-500 shrink-0" />
                <span>No se pudo cargar la evolución histórica ponderada de esta figura.</span>
            </div>
        );
    }

    const accentStroke = isVintage ? '#f59e0b' : '#0ea5e9';
    const series: ValuationHistoryPoint[] = data.series || [];
    const hasHistorySeries = series.length > 0;
    const isHistoricalOnly = data.active_offers_count === 0 && data.valuation_source === 'historical_memory';
    const isAppreciating = data.appreciation_vs_msrp_pct >= 0;
    const isQuarterlyUp = data.quarterly_change_pct >= 0;

    // Coordenadas SVG de precisión con escala unificada entre precio ponderado, P25 y PVP salida
    const allPrices: number[] = [];
    series.forEach((pt) => {
        if (pt.weighted_price > 0) allPrices.push(pt.weighted_price);
        if (pt.buy_guide_p25 > 0) allPrices.push(pt.buy_guide_p25);
    });
    if (data.launch_msrp > 0) allPrices.push(data.launch_msrp);
    if (allPrices.length === 0 && data.current_weighted_price > 0) {
        allPrices.push(data.current_weighted_price);
    }

    const rawMin = allPrices.length > 0 ? Math.min(...allPrices) : 10;
    const rawMax = allPrices.length > 0 ? Math.max(...allPrices) : 30;
    const spread = Math.max(2.0, rawMax - rawMin);
    const minVal = Math.max(0, rawMin - spread * 0.16);
    const maxVal = rawMax + spread * 0.16;
    const range = Math.max(0.5, maxVal - minVal);

    const svgWidth = svgSize.width;
    const svgHeight = svgSize.height;
    const padX = 12;
    const padTop = 12;
    const padBottom = 22;
    const chartW = Math.max(10, svgWidth - padX * 2);
    const chartH = Math.max(10, svgHeight - padTop - padBottom);

    const toY = (val: number) => padTop + chartH - ((val - minVal) / range) * chartH;

    const plotPoints = series.map((pt, idx) => {
        const x = series.length === 1
            ? padX + chartW * 0.5
            : padX + (idx / Math.max(1, series.length - 1)) * chartW;
        return {
            x,
            y: toY(pt.weighted_price),
            yP25: toY(pt.buy_guide_p25 > 0 ? pt.buy_guide_p25 : pt.weighted_price),
            point: pt,
        };
    });

    const weightedPath = plotPoints.length >= 2
        ? `M ${plotPoints.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' L ')}`
        : '';
    const areaPath = plotPoints.length >= 2
        ? `${weightedPath} L ${plotPoints[plotPoints.length - 1].x.toFixed(1)},${(padTop + chartH).toFixed(1)} L ${plotPoints[0].x.toFixed(1)},${(padTop + chartH).toFixed(1)} Z`
        : '';
    const p25Path = plotPoints.length >= 2
        ? `M ${plotPoints.map((p) => `${p.x.toFixed(1)},${p.yP25.toFixed(1)}`).join(' L ')}`
        : '';
    const msrpY = data.launch_msrp > 0 ? toY(data.launch_msrp) : null;

    const handleMove = (e: React.MouseEvent<SVGSVGElement> | React.TouchEvent<SVGSVGElement>) => {
        if (!svgRef.current || plotPoints.length === 0) return;
        const rect = svgRef.current.getBoundingClientRect();
        const clientX = 'touches' in e ? e.touches[0].clientX : e.clientX;
        const relX = ((clientX - rect.left) / Math.max(1, rect.width)) * svgWidth;

        let closest = 0;
        let minDist = Infinity;
        plotPoints.forEach((p, idx) => {
            const dist = Math.abs(p.x - relX);
            if (dist < minDist) {
                minDist = dist;
                closest = idx;
            }
        });
        setHoverIdx(closest);
    };

    const hovered = hoverIdx !== null && plotPoints[hoverIdx] ? plotPoints[hoverIdx].point : null;

    return (
        <div
            className={`rounded-2xl border bg-slate-950/75 backdrop-blur-md tabular-nums space-y-3 ${
                compact ? 'p-3' : 'p-4 sm:p-5'
            } ${isVintage ? 'border-amber-500/20' : 'border-white/10'}`}
        >
            {/* Header + Badge de Memoria Histórica / Pulso */}
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                    <Clock className={`h-3.5 w-3.5 shrink-0 ${isVintage ? 'text-amber-400' : 'text-brand-primary'}`} />
                    <span className="text-[10px] font-black uppercase tracking-[0.18em] text-slate-300 truncate">
                        Evolución Ponderada &amp; Fotos Trimestrales
                    </span>
                </div>
                <span
                    className={`text-[9px] font-black uppercase tracking-wider px-2.5 py-0.5 rounded-full border ${
                        isHistoricalOnly
                            ? 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                            : data.active_offers_count > 0
                                ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25'
                                : 'bg-slate-800/70 text-slate-400 border-slate-700'
                    }`}
                >
                    {isHistoricalOnly
                        ? 'Memoria Histórica (0 ofertas hoy)'
                        : data.active_offers_count > 0
                            ? `${data.active_offers_count} oferta${data.active_offers_count === 1 ? '' : 's'} activa${data.active_offers_count === 1 ? '' : 's'}`
                            : data.confidence_label}
                </span>
            </div>

            {/* 3 KPIs Clave: Valor Ponderado | Apreciación | Guía de Compra */}
            <div className={`grid grid-cols-1 ${compact ? 'sm:grid-cols-3 gap-2' : 'sm:grid-cols-3 gap-3'}`}>
                {/* KPI 1: Precio Medio Ponderado */}
                <div className="rounded-xl bg-white/[0.03] border border-white/5 p-2.5 flex flex-col justify-between min-w-0">
                    <span className="text-[9px] font-black uppercase tracking-wider text-slate-400">
                        Valor Medio Ponderado
                    </span>
                    <div className="flex items-baseline gap-1.5 mt-0.5">
                        <span className={`font-black text-white blur-incognito ${compact ? 'text-base' : 'text-lg'}`}>
                            {data.current_weighted_price > 0 ? `${data.current_weighted_price.toFixed(2)} €` : '---'}
                        </span>
                        {data.launch_msrp > 0 && (
                            <span className="text-[10px] font-bold text-slate-500 line-through blur-incognito">
                                PVP {data.launch_msrp.toFixed(2)}€
                            </span>
                        )}
                    </div>
                    <span className="text-[9px] text-slate-500 truncate mt-0.5">
                        {data.historical_quarters_count > 0
                            ? `${data.historical_quarters_count} foto${data.historical_quarters_count === 1 ? '' : 's'} trimestral${data.historical_quarters_count === 1 ? '' : 'es'}`
                            : data.confidence_label}
                    </span>
                </div>

                {/* KPI 2: Apreciación / Depreciación */}
                <div className="rounded-xl bg-white/[0.03] border border-white/5 p-2.5 flex flex-col justify-between min-w-0">
                    <span className="text-[9px] font-black uppercase tracking-wider text-slate-400">
                        Apreciación / Tendencia
                    </span>
                    <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                        {data.launch_msrp > 0 && data.current_weighted_price > 0 ? (
                            <span
                                className={`font-black flex items-center gap-1 blur-incognito ${compact ? 'text-sm' : 'text-base'} ${
                                    isAppreciating ? 'text-emerald-400' : 'text-rose-400'
                                }`}
                            >
                                {isAppreciating ? <TrendingUp className="h-3.5 w-3.5" /> : <TrendingDown className="h-3.5 w-3.5" />}
                                {isAppreciating ? '+' : ''}{data.appreciation_vs_msrp_pct.toFixed(1)}%
                            </span>
                        ) : (
                            <span className="text-sm font-black text-slate-400 blur-incognito">N/D</span>
                        )}
                        {Math.abs(data.quarterly_change_pct) > 0.05 && (
                            <span
                                className={`text-[10px] font-mono font-bold px-1.5 py-0.5 rounded blur-incognito ${
                                    isQuarterlyUp
                                        ? 'bg-emerald-500/15 text-emerald-300'
                                        : 'bg-rose-500/15 text-rose-300'
                                }`}
                            >
                                {isQuarterlyUp ? '+' : ''}{data.quarterly_change_pct.toFixed(1)}% trim.
                            </span>
                        )}
                    </div>
                    <span className="text-[9px] text-slate-500 blur-incognito mt-0.5">
                        {data.launch_msrp > 0 && data.current_weighted_price > 0
                            ? `${data.appreciation_vs_msrp_eur >= 0 ? '+' : ''}${data.appreciation_vs_msrp_eur.toFixed(2)} € vs salida`
                            : 'Sin PVP original de referencia'}
                    </span>
                </div>

                {/* KPI 3: Guía de Compra Recomendada */}
                <div className="rounded-xl bg-emerald-500/[0.06] border border-emerald-500/20 p-2.5 flex flex-col justify-between min-w-0">
                    <span className="text-[9px] font-black uppercase tracking-wider text-emerald-300/90 flex items-center gap-1">
                        <Target className="h-3 w-3 shrink-0" />
                        Guía de Compra (P25)
                    </span>
                    <div className="flex items-baseline gap-1.5 mt-0.5">
                        <span className={`font-black text-emerald-300 blur-incognito ${compact ? 'text-base' : 'text-lg'}`}>
                            {data.recommended_buy_price > 0 ? `${data.recommended_buy_price.toFixed(2)} €` : '---'}
                        </span>
                        {data.fair_ceiling_price > 0 && (
                            <span className="text-[10px] font-mono text-slate-400 blur-incognito">
                                máx {data.fair_ceiling_price.toFixed(2)}€
                            </span>
                        )}
                    </div>
                    <span className="text-[9px] text-emerald-200/60 flex items-center gap-1 truncate mt-0.5">
                        <ShieldCheck className="h-2.5 w-2.5 shrink-0" />
                        Zona ideal si reaparece
                    </span>
                </div>
            </div>

            {/* Gráfico SVG Trimestral + Punto Actual */}
            {!hasHistorySeries ? (
                <div className="rounded-xl border border-dashed border-white/10 bg-black/25 py-6 px-4 text-center text-[11px] text-slate-500">
                    Aún no existen fotos trimestrales registradas para esta figura. Se generará la primera instantánea en la próxima compactación o captura.
                </div>
            ) : (
                <div
                    ref={boxRef}
                    className="relative w-full rounded-xl border border-white/5 bg-black/40 px-2 py-2 select-none overflow-hidden"
                >
                    <svg
                        ref={svgRef}
                        viewBox={`0 0 ${svgWidth} ${svgHeight}`}
                        className={`w-full ${compact ? 'h-32' : 'h-40'} block overflow-visible cursor-crosshair`}
                        onMouseMove={handleMove}
                        onTouchMove={handleMove}
                        onMouseLeave={() => setHoverIdx(null)}
                        onTouchEnd={() => setHoverIdx(null)}
                    >
                        <defs>
                            <linearGradient id={`valGrad-${productId}`} x1="0" y1="0" x2="0" y2="1">
                                <stop offset="0%" stopColor={accentStroke} stopOpacity="0.4" />
                                <stop offset="100%" stopColor={accentStroke} stopOpacity="0.0" />
                            </linearGradient>
                        </defs>

                        {/* Líneas horizontales guía */}
                        <line x1={padX} y1={padTop} x2={padX + chartW} y2={padTop} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                        <line x1={padX} y1={padTop + chartH * 0.5} x2={padX + chartW} y2={padTop + chartH * 0.5} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                        <line x1={padX} y1={padTop + chartH} x2={padX + chartW} y2={padTop + chartH} stroke="rgba(255,255,255,0.12)" />

                        {/* Línea de referencia PVP original si queda dentro del rango */}
                        {msrpY !== null && msrpY >= padTop && msrpY <= padTop + chartH && (
                            <line
                                x1={padX}
                                y1={msrpY}
                                x2={padX + chartW}
                                y2={msrpY}
                                stroke="rgba(148,163,184,0.35)"
                                strokeDasharray="2 4"
                            />
                        )}

                        {areaPath && <path d={areaPath} fill={`url(#valGrad-${productId})`} />}

                        {/* Curva Guía de Compra P25 */}
                        {p25Path && (
                            <path
                                d={p25Path}
                                fill="none"
                                stroke="#10b981"
                                strokeWidth="1.8"
                                strokeDasharray="4 4"
                            />
                        )}

                        {/* Curva Precio Medio Ponderado */}
                        {weightedPath && (
                            <path
                                d={weightedPath}
                                fill="none"
                                stroke={accentStroke}
                                strokeWidth="2.6"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                            />
                        )}

                        {/* Puntos de cada foto trimestral / actual */}
                        {plotPoints.map((pt, idx) => {
                            const isActive = hoverIdx === idx;
                            const isCarried = Boolean(pt.point.is_carried_forward);
                            return (
                                <g key={`${pt.point.period_label}-${idx}`}>
                                    <circle
                                        cx={pt.x}
                                        cy={pt.y}
                                        r={isActive ? 5.5 : 3.8}
                                        fill={
                                            !pt.point.is_quarterly_snapshot
                                                ? '#ffffff'
                                                : isCarried
                                                    ? '#1e293b'
                                                    : '#0f172a'
                                        }
                                        stroke={isCarried ? '#f59e0b' : accentStroke}
                                        strokeWidth={isCarried ? 1.8 : 2.2}
                                        strokeDasharray={isCarried ? '2 2' : undefined}
                                    />
                                    <text
                                        x={pt.x}
                                        y={svgHeight - 5}
                                        textAnchor={
                                            plotPoints.length === 1
                                                ? 'middle'
                                                : idx === 0
                                                    ? 'start'
                                                    : idx === plotPoints.length - 1
                                                        ? 'end'
                                                        : 'middle'
                                        }
                                        className="text-[9px] font-bold fill-slate-500"
                                    >
                                        {pt.point.period_label}
                                    </text>
                                </g>
                            );
                        })}

                        {hoverIdx !== null && plotPoints[hoverIdx] && (
                            <line
                                x1={plotPoints[hoverIdx].x}
                                y1={padTop}
                                x2={plotPoints[hoverIdx].x}
                                y2={padTop + chartH}
                                stroke={accentStroke}
                                strokeWidth="1"
                                strokeDasharray="3 3"
                            />
                        )}
                    </svg>

                    {/* Leyenda discreta inferior derecha */}
                    <div className="flex flex-wrap items-center justify-end gap-3 px-1 pt-1 text-[9px] text-slate-400">
                        <span className="flex items-center gap-1">
                            <span className="inline-block h-1.5 w-3 rounded-full" style={{ backgroundColor: accentStroke }} />
                            Precio ponderado
                        </span>
                        <span className="flex items-center gap-1">
                            <span className="inline-block h-0.5 w-3 border-t-2 border-dashed border-emerald-400" />
                            Guía compra (P25)
                        </span>
                        {data.launch_msrp > 0 && (
                            <span className="flex items-center gap-1">
                                <span className="inline-block h-0.5 w-3 border-t border-dotted border-slate-400" />
                                PVP salida
                            </span>
                        )}
                    </div>

                    {/* Tooltip interactivo */}
                    {hovered && (
                        <div className="absolute top-2.5 left-3 rounded-xl bg-slate-900/95 border border-white/15 px-3 py-2 shadow-xl backdrop-blur-md pointer-events-none z-20 space-y-0.5">
                            <div className="flex items-center gap-1.5 text-[10px] font-black text-slate-300">
                                <Calendar className="h-3 w-3 text-cyan-400" />
                                <span>{hovered.period_label}</span>
                                <span className="text-[9px] font-normal text-slate-500">({hovered.date})</span>
                            </div>
                            <div className="text-xs font-black text-white blur-incognito">
                                Ponderado: {hovered.weighted_price.toFixed(2)} €
                            </div>
                            <div className="text-[10px] font-bold text-emerald-400 blur-incognito">
                                Guía Compra P25: {hovered.buy_guide_p25.toFixed(2)} €
                            </div>
                            <div className="text-[9px] text-slate-400">
                                {hovered.is_carried_forward
                                    ? 'Foto arrastrada (0 ofertas en el trimestre)'
                                    : `${hovered.samples_count} muestra${hovered.samples_count === 1 ? '' : 's'}`}
                            </div>
                        </div>
                    )}
                </div>
            )}
        </div>
    );
};

export default ProductValuationChart;
