import React, { useState, useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, TrendingUp, TrendingDown, DollarSign, Award, Sparkles, Calendar } from 'lucide-react';
import axios from 'axios';

interface HistoricalPoint {
    date: string;
    index_value: number;
    volume?: number;
}

interface WaveBreakdown {
    category: string;
    figures_count: number;
    avg_msrp: number;
    avg_market: number;
    revaluation_pct: number;
    period_change_pct?: number;
    period_change_eur?: number;
    period_high?: number;
    period_low?: number;
    historical_series?: HistoricalPoint[];
}

interface PortfolioMetrics {
    total_items_in_collection: number;
    total_invested_eur: number;
    total_market_value_eur: number;
    net_unrealized_profit_eur: number;
    roi_percentage: number;
    bargains_detected_count: number;
    overpaid_count: number;
    total_bargain_savings_eur: number;
    alpha_percentage: number;
}

interface MarketIndexData {
    current_index_value: number;
    base_msrp_value: number;
    trend_pct: number;
    period_change_eur?: number;
    period_high?: number;
    period_low?: number;
    data_span_days?: number;
    available_periods?: string[];
    trend_direction: 'bullish' | 'bearish' | 'stable';
    status_label: string;
    period: string;
    historical_series: HistoricalPoint[];
    waves_breakdown: WaveBreakdown[];
    portfolio_metrics?: PortfolioMetrics | null;
}

interface EterniaMarketIndexWidgetProps {
    isIncognito?: boolean;
}

export const EterniaMarketIndexWidget: React.FC<EterniaMarketIndexWidgetProps> = ({ isIncognito = false }) => {
    const [period, setPeriod] = useState<string>('3M');
    const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
    const activeUserId = localStorage.getItem('active_user_id') || '2';
    const { data = null, isLoading: loading } = useQuery<MarketIndexData>({
        queryKey: ['market-index', period, activeUserId],
        queryFn: async () => {
            const token = localStorage.getItem('access_token');
            const res = await axios.get(`/api/analytics/market-index?period=${period}&user_id=${activeUserId}`, {
                headers: token ? { Authorization: `Bearer ${token}` } : {}
            });
            return res.data;
        },
        staleTime: 1000 * 60 * 5,
        placeholderData: (prev) => prev,
    });
    const [hoverPoint, setHoverPoint] = useState<HistoricalPoint | null>(null);
    const [hoverIndex, setHoverIndex] = useState<number | null>(null);
    const [svgSize, setSvgSize] = useState<{ width: number; height: number }>({ width: 960, height: 184 });
    const chartBoxRef = useRef<HTMLDivElement | null>(null);
    const svgRef = useRef<SVGSVGElement | null>(null);

    useEffect(() => {
        setHoverIndex(null);
        setHoverPoint(null);
    }, [period, selectedCategory]);

    // Sincronizar el viewBox del SVG con el tamaño real en píxeles de su contenedor para aprovechar el 100% de la caja
    useEffect(() => {
        const el = svgRef.current || chartBoxRef.current;
        if (!el) return;

        const updateDimensions = () => {
            const target = svgRef.current || chartBoxRef.current;
            if (!target) return;
            const rect = target.getBoundingClientRect();
            if (rect.width > 0 && rect.height > 0) {
                setSvgSize({
                    width: Math.max(280, Math.round(rect.width)),
                    height: Math.max(140, Math.round(rect.height)),
                });
            }
        };

        updateDimensions();
        const observer = new ResizeObserver(() => updateDimensions());
        observer.observe(el);
        window.addEventListener('resize', updateDimensions);
        return () => {
            observer.disconnect();
            window.removeEventListener('resize', updateDimensions);
        };
    }, [data, loading]);

    if (loading && !data) {
        return (
            <div className="bg-slate-900/60 border border-slate-800/80 rounded-2xl p-5 mb-6 animate-pulse">
                <div className="flex items-center justify-between mb-4">
                    <div className="h-6 bg-slate-800 rounded w-48"></div>
                    <div className="h-8 bg-slate-800 rounded w-36"></div>
                </div>
                <div className="h-44 bg-slate-950/60 rounded-xl mb-4"></div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                    <div className="h-16 bg-slate-800/40 rounded-xl"></div>
                    <div className="h-16 bg-slate-800/40 rounded-xl"></div>
                    <div className="h-16 bg-slate-800/40 rounded-xl"></div>
                    <div className="h-16 bg-slate-800/40 rounded-xl"></div>
                </div>
            </div>
        );
    }

    if (!data) return null;

    const activeWave = selectedCategory
        ? (data.waves_breakdown.find((w) => w.category === selectedCategory) || null)
        : null;

    // Dimensiones dinámicas de la gráfica SVG (Global o Categoría seleccionada)
    const series = (activeWave && activeWave.historical_series && activeWave.historical_series.length > 0)
        ? activeWave.historical_series
        : (data.historical_series || []);
    const activeIndexValue = activeWave ? activeWave.avg_market : data.current_index_value;
    const activeBaseMsrp = activeWave ? activeWave.avg_msrp : data.base_msrp_value;
    const activeTrendPct = activeWave ? (activeWave.period_change_pct ?? data.trend_pct) : data.trend_pct;
    const activeDirection = activeTrendPct >= 4.0 ? 'bullish' : activeTrendPct <= -4.0 ? 'bearish' : 'stable';

    const isBullish = activeDirection === 'bullish';
    const isBearish = activeDirection === 'bearish';

    const trendColor = isBullish ? 'text-emerald-400' : isBearish ? 'text-rose-400' : 'text-cyan-400';
    const badgeBg = isBullish ? 'bg-emerald-500/15 border-emerald-500/30' : isBearish ? 'bg-rose-500/15 border-rose-500/30' : 'bg-cyan-500/15 border-cyan-500/30';

    const values = series.map((s) => s.index_value);
    const rawMin = values.length > 0 ? Math.min(...values) : activeBaseMsrp * 0.9;
    const rawMax = values.length > 0 ? Math.max(...values) : activeBaseMsrp * 1.1;
    const spread = Math.max(0.6, rawMax - rawMin);
    const minVal = Math.max(0, rawMin - spread * 0.12);
    const maxVal = rawMax + spread * 0.12;
    const range = Math.max(0.1, maxVal - minVal);

    const svgWidth = svgSize.width;
    const svgHeight = svgSize.height;
    const padX = 10;
    const padTop = 12;
    const padBottom = 22;
    const chartW = Math.max(10, svgWidth - padX * 2);
    const chartH = Math.max(10, svgHeight - padTop - padBottom);

    const points = series.map((s, idx) => {
        const x = padX + (idx / Math.max(1, series.length - 1)) * chartW;
        const y = padTop + chartH - ((s.index_value - minVal) / range) * chartH;
        return { x, y, data: s };
    });

    const pathD = points.length > 0 ? `M ${points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' L ')}` : '';
    const areaD = points.length > 0
        ? `${pathD} L ${(padX + chartW).toFixed(1)},${(padTop + chartH).toFixed(1)} L ${padX.toFixed(1)},${(padTop + chartH).toFixed(1)} Z`
        : '';

    // Manejo de interacción de cursor / toque alineado 1:1 con el ancho real del SVG
    const handleMouseMove = (e: React.MouseEvent<SVGSVGElement> | React.TouchEvent<SVGSVGElement>) => {
        if (!svgRef.current || points.length === 0) return;
        const rect = svgRef.current.getBoundingClientRect();
        const clientX = 'touches' in e ? e.touches[0].clientX : e.clientX;
        const relX = ((clientX - rect.left) / Math.max(1, rect.width)) * svgWidth;

        let closestIdx = 0;
        let minDiff = Infinity;
        points.forEach((p, idx) => {
            const diff = Math.abs(p.x - relX);
            if (diff < minDiff) {
                minDiff = diff;
                closestIdx = idx;
            }
        });

        setHoverIndex(closestIdx);
        setHoverPoint(points[closestIdx].data);
    };

    const handleMouseLeave = () => {
        setHoverIndex(null);
        setHoverPoint(null);
    };

    // Etiquetas del eje X adaptadas al ancho y al periodo activo
    const formatAxisDate = (isoDate: string) => {
        const parts = isoDate.split('-');
        if (parts.length !== 3) return isoDate;
        if (period === '1A' || period === 'ALL') {
            return `${parts[2]}/${parts[1]}/${parts[0].slice(2)}`;
        }
        return `${parts[2]}/${parts[1]}`;
    };

    const dateLabels: Array<{ label: string; x: number }> = [];
    if (points.length >= 2) {
        const tickCount = svgWidth >= 640 ? Math.min(6, points.length) : Math.min(4, points.length);
        const usedIndices = new Set<number>();
        for (let t = 0; t < tickCount; t++) {
            const idx = Math.round((t / Math.max(1, tickCount - 1)) * (points.length - 1));
            if (!usedIndices.has(idx) && points[idx]) {
                usedIndices.add(idx);
                dateLabels.push({
                    label: formatAxisDate(points[idx].data.date),
                    x: points[idx].x,
                });
            }
        }
    }

    const periodOptions = data.available_periods && data.available_periods.length > 0
        ? data.available_periods
        : ['1M', '3M', '6M', '1A', 'ALL'];

    const periodLabelsMap: Record<string, string> = {
        '1M': 'últimos 30 días (resolución diaria)',
        '3M': 'últimos 90 días (resolución 3d)',
        '6M': 'últimos 6 meses (ventana granular)',
        '1A': 'últimos 12 meses (híbrido mensual + diario)',
        'ALL': 'histórico completo consolidado',
    };

    const port = data.portfolio_metrics;
    const periodHigh = activeWave ? (activeWave.period_high ?? rawMax) : (data.period_high ?? rawMax);
    const periodLow = activeWave ? (activeWave.period_low ?? rawMin) : (data.period_low ?? rawMin);

    return (
        <div className={`bg-gradient-to-br from-slate-900/90 via-slate-950 to-black border border-slate-800/80 rounded-2xl md:rounded-3xl p-4 sm:p-6 mb-6 shadow-2xl backdrop-blur-md tabular-nums ${isIncognito ? 'mode-incognito' : ''}`}>
            {/* Header del Widget */}
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-5">
                <div className="flex items-center gap-3">
                    <div className="p-2.5 bg-cyan-500/10 border border-cyan-500/30 rounded-xl text-cyan-400 shadow-[0_0_15px_rgba(6,182,212,0.2)]">
                        <Activity className="h-6 w-6" />
                    </div>
                    <div>
                        <div className="flex items-center gap-2 flex-wrap">
                            <h3 className="text-base sm:text-lg font-black text-white tracking-wide uppercase font-cinzel">
                                Índice Bursátil MOTU (EMI){activeWave ? ` · ${activeWave.category}` : ''}
                            </h3>
                            <span className={`text-xs px-2.5 py-0.5 rounded-full border font-mono font-bold flex items-center gap-1 ${badgeBg} ${trendColor}`}>
                                {isBullish ? <TrendingUp className="h-3.5 w-3.5" /> : isBearish ? <TrendingDown className="h-3.5 w-3.5" /> : null}
                                {activeTrendPct >= 0 ? '+' : ''}{activeTrendPct}% ({period})
                            </span>
                        </div>
                        <p className="text-xs text-slate-400 font-medium">
                            Cotización ponderada (fotos trimestrales + EMA reciente) · {activeWave ? `${activeWave.figures_count} figuras en ${activeWave.category}` : (periodLabelsMap[period] || period)}
                        </p>
                    </div>
                </div>

                {/* Selector de Período Temporal */}
                <div className="flex items-center gap-1 bg-slate-950/90 p-1.5 rounded-xl border border-slate-800/90 self-start sm:self-auto shadow-inner">
                    {periodOptions.map((p) => (
                        <button
                            key={p}
                            onClick={() => setPeriod(p)}
                            className={`px-3 py-1.5 text-xs font-bold rounded-lg transition-all ${
                                period === p
                                    ? 'bg-cyan-500/25 text-cyan-300 border border-cyan-500/50 shadow-[0_0_10px_rgba(6,182,212,0.3)]'
                                    : 'text-slate-400 hover:text-slate-200'
                            }`}
                        >
                            {p}
                        </button>
                    ))}
                </div>
            </div>

            {/* KPIs Financieros Clave (Fila Superior) */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-4">
                {/* KPI 1: Cotización Actual EMI + Rango del Periodo */}
                <div className="bg-slate-950/70 border border-slate-800/80 rounded-xl p-3.5 flex items-center justify-between">
                    <div>
                        <span className="text-[10px] font-black uppercase tracking-widest text-slate-400 block mb-0.5">
                            {activeWave ? `Media ${activeWave.category} (${period})` : `Cotización Media Actual (${period})`}
                        </span>
                        <div className="flex items-baseline gap-2">
                            <span className="text-xl font-black text-white blur-incognito">{activeIndexValue.toFixed(2)} €</span>
                            <span className="text-[11px] font-bold text-slate-500 line-through blur-incognito">PVP {activeBaseMsrp.toFixed(2)}€</span>
                        </div>
                        <div className="text-[10px] text-slate-500 font-mono mt-0.5 blur-incognito">
                            Mín {periodLow.toFixed(2)}€ · Máx {periodHigh.toFixed(2)}€
                        </div>
                    </div>
                    <div className={`px-2 py-1 rounded-lg text-xs font-mono font-bold blur-incognito ${trendColor} ${badgeBg}`}>
                        {activeTrendPct >= 0 ? '+' : ''}{activeTrendPct}%
                    </div>
                </div>

                {/* KPI 2: Plusvalía Neta de la Colección */}
                {port && (
                    <div className="bg-slate-950/70 border border-slate-800/80 rounded-xl p-3.5 flex items-center justify-between">
                        <div>
                            <span className="text-[10px] font-black uppercase tracking-widest text-emerald-400/80 block mb-0.5 flex items-center gap-1">
                                <DollarSign className="h-3 w-3" /> Tu Plusvalía Neta
                            </span>
                            <div className="flex items-baseline gap-2">
                                <span className="text-xl font-black text-emerald-400 blur-incognito">
                                    {port.net_unrealized_profit_eur >= 0 ? '+' : ''}{port.net_unrealized_profit_eur.toLocaleString('es-ES')} €
                                </span>
                                <span className="text-[11px] font-bold text-emerald-500/80 font-mono blur-incognito">
                                    (+{port.roi_percentage}%)
                                </span>
                            </div>
                        </div>
                        <span className="text-[9px] font-bold text-slate-400 text-right">
                            <span className="blur-incognito">{port.total_items_in_collection}</span> figuras
                        </span>
                    </div>
                )}

                {/* KPI 3: Alpha / Gangas Conseguidas */}
                {port && (
                    <div className="bg-slate-950/70 border border-slate-800/80 rounded-xl p-3.5 flex items-center justify-between">
                        <div>
                            <span className="text-[10px] font-black uppercase tracking-widest text-amber-400/80 block mb-0.5 flex items-center gap-1">
                                <Sparkles className="h-3 w-3" /> Gangas / Ahorro
                            </span>
                            <div className="flex items-baseline gap-2">
                                <span className="text-xl font-black text-amber-400 blur-incognito">
                                    {port.total_bargain_savings_eur.toLocaleString('es-ES')} €
                                </span>
                                <span className="text-[11px] font-bold text-amber-300 font-mono">
                                    (<span className="blur-incognito">{port.bargains_detected_count}</span> gangas)
                                </span>
                            </div>
                        </div>
                        <div className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-[10px] font-bold text-amber-300 font-mono blur-incognito">
                            Alpha +{port.alpha_percentage}%
                        </div>
                    </div>
                )}
            </div>

            {/* Gráfico Vectorial Full-Box de Alta Precisión */}
            <div
                ref={chartBoxRef}
                className="relative w-full bg-slate-950/90 rounded-2xl border border-slate-800/90 overflow-hidden mb-5 px-2 py-2 sm:px-3 sm:py-2.5 select-none"
            >
                <svg
                    ref={svgRef}
                    viewBox={`0 0 ${svgWidth} ${svgHeight}`}
                    className="w-full h-40 sm:h-48 block overflow-visible cursor-crosshair"
                    onMouseMove={handleMouseMove}
                    onTouchMove={handleMouseMove}
                    onMouseLeave={handleMouseLeave}
                    onTouchEnd={handleMouseLeave}
                >
                    <defs>
                        <linearGradient id="emiAreaGradient" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#06b6d4" stopOpacity="0.45" />
                            <stop offset="65%" stopColor="#06b6d4" stopOpacity="0.14" />
                            <stop offset="100%" stopColor="#06b6d4" stopOpacity="0.0" />
                        </linearGradient>
                        <filter id="glowEffect" x="-10%" y="-20%" width="120%" height="140%">
                            <feGaussianBlur stdDeviation="2.5" result="blur" />
                            <feMerge>
                                <feMergeNode in="blur" />
                                <feMergeNode in="SourceGraphic" />
                            </feMerge>
                        </filter>
                    </defs>

                    {/* Líneas Guía Horizontales + Referencias de Escala */}
                    <line x1={padX} y1={padTop} x2={padX + chartW} y2={padTop} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                    <line x1={padX} y1={padTop + chartH * 0.5} x2={padX + chartW} y2={padTop + chartH * 0.5} stroke="rgba(255,255,255,0.06)" strokeDasharray="3 3" />
                    <line x1={padX} y1={padTop + chartH} x2={padX + chartW} y2={padTop + chartH} stroke="rgba(255,255,255,0.12)" />

                    {/* Área con Gradiente Cyan de extremo a extremo */}
                    {areaD && <path d={areaD} fill="url(#emiAreaGradient)" />}

                    {/* Línea de Cotización Principal */}
                    {pathD && (
                        <path
                            d={pathD}
                            fill="none"
                            stroke="#00f3ff"
                            strokeWidth="2.8"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            filter="url(#glowEffect)"
                        />
                    )}

                    {/* Cursor Vertical Interactivo al Pasar el Ratón o Tocar */}
                    {hoverIndex !== null && points[hoverIndex] && (
                        <>
                            <line
                                x1={points[hoverIndex].x}
                                y1={padTop}
                                x2={points[hoverIndex].x}
                                y2={padTop + chartH}
                                stroke="#22d3ee"
                                strokeWidth="1.2"
                                strokeDasharray="4 3"
                            />
                            <circle
                                cx={points[hoverIndex].x}
                                cy={points[hoverIndex].y}
                                r="5.5"
                                fill="#ffffff"
                                stroke="#00f3ff"
                                strokeWidth="2.5"
                                filter="url(#glowEffect)"
                            />
                        </>
                    )}

                    {/* Eje X: Etiquetas de Fechas Distribuidas en Todo el Ancho */}
                    {dateLabels.map((dl, idx) => (
                        <text
                            key={idx}
                            x={dl.x}
                            y={svgHeight - 5}
                            textAnchor={idx === 0 ? 'start' : idx === dateLabels.length - 1 ? 'end' : 'middle'}
                            className="text-[10px] font-bold fill-slate-500"
                        >
                            {dl.label}
                        </text>
                    ))}
                </svg>

                {/* Tooltip HUD Flotante Interactivo */}
                {hoverPoint && (
                    <div className="absolute top-3 left-4 bg-slate-900/95 border border-cyan-400/40 rounded-xl p-2.5 shadow-2xl backdrop-blur-md pointer-events-none animate-in fade-in duration-150 z-20">
                        <div className="flex items-center gap-1.5 text-[10px] font-bold text-cyan-300 mb-0.5">
                            <Calendar className="h-3 w-3" />
                            <span>{hoverPoint.date}</span>
                        </div>
                        <div className="text-sm font-black text-white blur-incognito">
                            {hoverPoint.index_value.toFixed(2)} €
                        </div>
                        {hoverPoint.volume !== undefined && (
                            <div className="text-[9px] text-slate-400 font-medium">
                                {hoverPoint.volume} cotizaciones procesadas
                            </div>
                        )}
                    </div>
                )}
            </div>

            {/* Desglose Cuantitativo por Waves (Carrusel Horizontal Interactivo: Global + Categoría) */}
            <div className="space-y-2">
                <div className="flex items-center justify-between text-[11px] font-black uppercase tracking-widest text-slate-400 gap-2 flex-wrap">
                    <span className="flex items-center gap-1.5">
                        <Award className="h-3.5 w-3.5 text-cyan-400" />
                        Desglose de Cotización por Subcategorías &amp; Waves
                    </span>
                    <span className="text-[9px] text-slate-500">Pulsa una categoría para ver su curva ({period})</span>
                </div>

                <div className="flex items-stretch gap-2.5 overflow-x-auto pb-2 custom-scrollbar">
                    <button
                        type="button"
                        onClick={() => setSelectedCategory(null)}
                        className={`flex-shrink-0 text-left rounded-xl p-3 min-w-[140px] min-h-[44px] border transition-all cursor-pointer ${
                            !activeWave
                                ? 'bg-cyan-500/15 border-cyan-400/60 shadow-[0_0_14px_rgba(6,182,212,0.2)]'
                                : 'bg-slate-950/80 border-slate-800/80 hover:border-cyan-500/30'
                        }`}
                    >
                        <div className="text-[11px] font-black text-cyan-300 truncate mb-1">
                            Global (Catálogo)
                        </div>
                        <div className="flex items-baseline justify-between gap-1 mb-1">
                            <span className="font-black text-white text-sm blur-incognito">{data.current_index_value.toFixed(2)} €</span>
                            <span className="text-[10px] font-bold text-slate-500 blur-incognito">PVP {data.base_msrp_value.toFixed(2)}€</span>
                        </div>
                        <div className="text-[10px] font-mono text-slate-400 blur-incognito">
                            Var. {period}: {data.trend_pct >= 0 ? '+' : ''}{data.trend_pct}%
                        </div>
                    </button>

                    {data.waves_breakdown.map((w) => {
                        const isPos = w.revaluation_pct >= 0;
                        const isSelected = activeWave?.category === w.category;
                        const hasPeriodDelta = w.period_change_pct !== undefined && Math.abs(w.period_change_pct) > 0.05;
                        return (
                            <button
                                key={w.category}
                                type="button"
                                onClick={() => setSelectedCategory(isSelected ? null : w.category)}
                                className={`flex-shrink-0 text-left rounded-xl p-3 min-w-[155px] sm:min-w-[175px] min-h-[44px] border transition-all cursor-pointer ${
                                    isSelected
                                        ? 'bg-cyan-500/15 border-cyan-400/60 shadow-[0_0_14px_rgba(6,182,212,0.2)]'
                                        : 'bg-slate-950/80 border-slate-800/80 hover:border-cyan-500/30'
                                }`}
                            >
                                <div className="text-[11px] font-black text-slate-200 truncate mb-1" title={w.category}>
                                    {w.category}
                                </div>
                                <div className="flex items-baseline justify-between gap-1 mb-1">
                                    <span className="font-black text-white text-sm blur-incognito">{w.avg_market.toFixed(2)} €</span>
                                    <span className="text-[10px] font-bold text-slate-500 blur-incognito">PVP {w.avg_msrp.toFixed(2)}€</span>
                                </div>
                                <div className="flex items-center justify-between gap-1">
                                    <span className={`text-[10px] font-black font-mono blur-incognito ${isPos ? 'text-emerald-400' : 'text-rose-400'}`}>
                                        {isPos ? '+' : ''}{w.revaluation_pct}% vs salida
                                    </span>
                                    <span className="text-[9px] text-slate-500 font-bold">
                                        {w.figures_count} figs
                                    </span>
                                </div>
                                {hasPeriodDelta && (
                                    <div className="mt-1 pt-1 border-t border-slate-800/60 flex items-center justify-between text-[9px] font-mono">
                                        <span className="text-slate-500">Var. {period}:</span>
                                        <span className={`font-bold blur-incognito ${(w.period_change_pct || 0) >= 0 ? 'text-cyan-400' : 'text-rose-400'}`}>
                                            {(w.period_change_pct || 0) >= 0 ? '+' : ''}{w.period_change_pct}%
                                        </span>
                                    </div>
                                )}
                            </button>
                        );
                    })}
                </div>
            </div>
        </div>
    );
};

export default EterniaMarketIndexWidget;
