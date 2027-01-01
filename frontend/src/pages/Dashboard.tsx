import React from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
    Zap,
    Euro,
    RotateCcw,
    ShoppingBag,
    Trash2,
    Link,
    ShoppingCart,
    Target,
    Award,
    X,
    Layers,
    Shield,
    Download,
    RefreshCw,
    Check,
    AlertCircle
} from 'lucide-react';
import { useCart } from '../context/CartContext';
import OracleCart from '../components/cart/OracleCart';
import { getDashboardStats, getTopDeals, getDashboardHistory, revertDashboardAction, getHallOfFame } from '../api/dashboard';
import { unlinkOffer, relinkOffer, exportCollectionExcel, exportCollectionExcelVintage, exportUnacquiredOriginsExcel, type Hero, isUserAdmin } from '../api/admin';
import PowerSwordLoader from '../components/ui/PowerSwordLoader';
import axios from 'axios';
import { formatDistanceToNow } from 'date-fns';
import { es } from 'date-fns/locale';
import { parseUtcDate } from '../utils/dateUtils';
import masterRoleImg from '../assets/role-master.webp';
import guardianRoleImg from '../assets/role-guardian.webp';
import { MOTUImage } from '../components/ui/MOTUImage';
import OpportunityHeatMatrix, { type HeatFilterType, getDealDiscount } from '../components/dashboard/OpportunityHeatMatrix';
import EterniaMarketIndexWidget from '../components/dashboard/EterniaMarketIndexWidget';
import CollectionItemDetailModal from '../components/CollectionItemDetailModal';
import type { Product } from '../api/collection';

interface DashboardProps {
    user: Hero | null;
    isIncognito?: boolean;
}

const COLORS = {
    MOC: '#10b981',   // Emerald
    New: '#0ea5e9',   // Cyan
    Loose: '#a8a29e'  // Slate Gray
};

const Dashboard: React.FC<DashboardProps> = ({ user, isIncognito = false }) => {
    const { addToCart } = useCart();
    const isAdmin = isUserAdmin(user);

    const storedUserId = parseInt(localStorage.getItem('active_user_id') || '', 10);
    const activeUserId = user?.id ?? (Number.isFinite(storedUserId) && storedUserId > 0 ? storedUserId : 2);
    const activeUsername = user?.username;
    const [exportingExcelKind, setExportingExcelKind] = React.useState<'unacquired' | 'modern' | 'vintage' | null>(null);
    const [includePersonalColumns, setIncludePersonalColumns] = React.useState<boolean>(false);
    const [exportFeedback, setExportFeedback] = React.useState<{ ok: boolean; message: string } | null>(null);

    const handleExcelExport = async (kind: 'unacquired' | 'modern' | 'vintage') => {
        if (exportingExcelKind) return;
        setExportingExcelKind(kind);
        setExportFeedback(null);
        try {
            const filename =
                kind === 'unacquired'
                    ? await exportUnacquiredOriginsExcel(activeUserId, activeUsername)
                    : kind === 'modern'
                        ? await exportCollectionExcel(activeUserId, activeUsername, includePersonalColumns)
                        : await exportCollectionExcelVintage(activeUserId, activeUsername, includePersonalColumns);
            setExportFeedback({ ok: true, message: `Lista descargada: ${filename}` });
            window.setTimeout(() => {
                setExportFeedback((prev) => (prev?.message.includes(filename) ? null : prev));
            }, 6000);
        } catch (error) {
            console.error('Export error:', error);
            setExportFeedback({ ok: false, message: 'No se pudo generar el archivo. Reintenta en unos segundos.' });
        } finally {
            setExportingExcelKind(null);
        }
    };

    const queryClient = useQueryClient();
    const [selectedRelinkId, setSelectedRelinkId] = React.useState<number | null>(null);
    const [manualSearchTerm, setManualSearchTerm] = React.useState('');
    const [searchResults, setSearchResults] = React.useState<any[]>([]);
    const [showOpportunitiesModal, setShowOpportunitiesModal] = React.useState(false);
    const [selectedHallOfFameItem, setSelectedHallOfFameItem] = React.useState<Product | null>(null);
    const [hoveredCond, setHoveredCond] = React.useState<{ name: string; value: number; estimatedValue: number } | null>(null);

    const handleOpenHallOfFameItem = (item: any) => {
        const prod: Product = {
            id: item.id,
            name: item.name,
            figure_id: item.figure_id || '',
            image_url: item.image_url,
            category: item.category || (item.is_vintage ? 'Vintage' : 'Origins'),
            sub_category: item.sub_category || '',
            retail_price: item.retail_price || 0,
            purchase_price: item.purchase_price || item.invested_value || 0,
            market_value: item.market_value,
            condition: item.condition || 'MOC',
            grading: item.grading || 10.0,
            notes: item.notes || '',
            acquired_at: item.acquired_at || null,
            is_vintage: item.is_vintage ?? false,
        };
        setSelectedHallOfFameItem(prod);
    };

    // Mutations
    const revertMutation = useMutation({
        mutationFn: (id: number) => revertDashboardAction(id),
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ['dashboard-stats'] });
            queryClient.invalidateQueries({ queryKey: ['dashboard-history'] });
            queryClient.invalidateQueries({ queryKey: ['match-stats'] });
            queryClient.invalidateQueries({ queryKey: ['top-deals'] });
            queryClient.invalidateQueries({ queryKey: ['purgatory'] });
            queryClient.invalidateQueries({ queryKey: ['purgatory-count'] });
            queryClient.invalidateQueries({ queryKey: ['products'] });
            queryClient.invalidateQueries({ queryKey: ['vintage-products'] });
            queryClient.invalidateQueries({ queryKey: ['vintage-miscellaneous'] });
            alert(data.message);
        }
    });

    const unlinkMutation = useMutation({
        mutationFn: (id: number) => unlinkOffer(id),
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ['top-deals'] });
            queryClient.invalidateQueries({ queryKey: ['dashboard-history'] });
            alert(data.message);
        }
    });

    const relinkMutation = useMutation({
        mutationFn: ({ offerId, productId }: { offerId: number, productId: number }) => relinkOffer(offerId, productId),
        onSuccess: (data) => {
            queryClient.invalidateQueries({ queryKey: ['top-deals'] });
            queryClient.invalidateQueries({ queryKey: ['dashboard-history'] });
            setSelectedRelinkId(null);
            setManualSearchTerm('');
            alert(data.message);
        }
    });

    // Queries
    const { data: stats, isLoading: isLoadingStats } = useQuery({
        queryKey: ['dashboard-stats', user?.id],
        queryFn: () => getDashboardStats(user?.id || 2),
        refetchInterval: 300000 // 5 min
    });

    const [dealsMode, setDealsMode] = React.useState<'landed' | 'base'>('landed');

    const { data: topDeals } = useQuery({
        queryKey: ['top-deals', user?.id, dealsMode],
        queryFn: () => getTopDeals(user?.id || 2, dealsMode),
        refetchInterval: 600000 // 10 min
    });

    const { data: history } = useQuery({
        queryKey: ['dashboard-history', user?.id],
        queryFn: () => getDashboardHistory(user?.id || 2),
        refetchInterval: 300000 // 5 min
    });

    const { data: hallOfFame } = useQuery({
        queryKey: ['hall-of-fame', user?.id],
        queryFn: () => getHallOfFame(user?.id || 2),
        refetchInterval: 300000 // 5 min
    });

    const [heatFilter, setHeatFilter] = React.useState<HeatFilterType>('ALL');

    const filteredTopDeals = React.useMemo(() => {
        if (!topDeals) return [];
        if (heatFilter === 'HOT') return topDeals.filter((d: any) => getDealDiscount(d) >= 40);
        if (heatFilter === 'WARM') return topDeals.filter((d: any) => getDealDiscount(d) >= 20 && getDealDiscount(d) < 40);
        if (heatFilter === 'COOL') return topDeals.filter((d: any) => getDealDiscount(d) < 20);
        return topDeals;
    }, [topDeals, heatFilter]);

    // Pareto features (Completitud + Arsenal Analytics) pre-computed in GET /api/dashboard/stats
    const groups = stats?.waves_completion || [];
    const conditionData = stats?.condition_breakdown || [];
    const totalConditionCount = conditionData.reduce((acc, curr) => acc + curr.value, 0);

    // Search Logic
    React.useEffect(() => {
        const delayDebounceFn = setTimeout(async () => {
            if (manualSearchTerm.length >= 2) {
                try {
                    const response = await axios.get(`/api/products/search?q=${manualSearchTerm}`);
                    setSearchResults(response.data);
                } catch (error) {
                    console.error("Search failed", error);
                }
            } else {
                setSearchResults([]);
            }
        }, 300);
        return () => clearTimeout(delayDebounceFn);
    }, [manualSearchTerm]);

    if (isLoadingStats) {
        return <PowerSwordLoader variant="fullScreen" text="Sintonizando el Orbe de Grayskull..." />;
    }

    // Pure SVG Donut geometry (radius = 60, circumference = 2 * PI * 60)
    const donutRadius = 60;
    const donutCircumference = 2 * Math.PI * donutRadius;
    let cumulativeFraction = 0;

    return (
        <div className="space-y-2 md:space-y-3 animate-in fade-in slide-in-from-bottom-4 duration-1000">
            {/* Hero Section */}
            <div className="relative overflow-hidden rounded-2xl md:rounded-3xl border border-white/5 bg-black/50 p-4 md:p-6 backdrop-blur-2xl shadow-2xl">
                <div className="absolute inset-0 z-0 opacity-20 pointer-events-none">
                    <img
                        src={!isAdmin ? guardianRoleImg : masterRoleImg}
                        alt=""
                        className="w-full h-full object-cover blur-2xl scale-125"
                    />
                </div>
                <div className="relative flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
                    <div className="flex flex-col gap-1">
                        <div className="flex items-center gap-2 text-brand-primary">
                            <Zap className="h-3 w-3" />
                            <h2 className="text-sm md:text-base font-black uppercase tracking-[0.2em] text-white font-cinzel">
                                Orbe de <span className="text-brand-primary">Grayskull</span>
                            </h2>
                        </div>
                        <p className="max-w-xl text-[11px] md:text-sm text-white/65 font-medium">
                            Bienvenido al Orbe de Grayskull, <span className="text-white font-bold">{user?.username || (isAdmin ? 'Maestro' : 'Guardián')}</span>. La inteligencia de Nueva Eternia converge.
                        </p>
                    </div>

                    <div className="flex flex-col lg:items-end gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                            <button
                                type="button"
                                disabled={exportingExcelKind !== null}
                                onClick={() => handleExcelExport('unacquired')}
                                title={`Descargar Excel de artículos Origins no adquiridos de ${activeUsername || 'tu colección'} (una sola pestaña: Name, Wave, Year y Detail Link, ordenados por Name, Year y Retail)`}
                                className="min-h-[36px] flex items-center gap-2 px-3.5 py-2 rounded-xl border bg-sky-500/15 text-sky-300 border-sky-500/35 hover:bg-sky-600 hover:text-white text-[10px] font-black uppercase tracking-wider transition-all shadow-md cursor-pointer disabled:opacity-60 disabled:cursor-wait"
                            >
                                {exportingExcelKind === 'unacquired' ? (
                                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <Download className="h-3.5 w-3.5" />
                                )}
                                <span>{exportingExcelKind === 'unacquired' ? 'Generando...' : 'Excel No Adquiridos'}</span>
                            </button>

                            <button
                                type="button"
                                disabled={exportingExcelKind !== null}
                                onClick={() => handleExcelExport('modern')}
                                title={`Descargar lista Excel Origins de ${activeUsername || 'tu colección'}`}
                                className="min-h-[36px] flex items-center gap-2 px-3.5 py-2 rounded-xl border bg-emerald-500/15 text-emerald-300 border-emerald-500/35 hover:bg-emerald-500 hover:text-white text-[10px] font-black uppercase tracking-wider transition-all shadow-md cursor-pointer disabled:opacity-60 disabled:cursor-wait"
                            >
                                {exportingExcelKind === 'modern' ? (
                                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <Download className="h-3.5 w-3.5" />
                                )}
                                <span>{exportingExcelKind === 'modern' ? 'Generando...' : 'Excel Origins'}</span>
                            </button>

                            <button
                                type="button"
                                disabled={exportingExcelKind !== null}
                                onClick={() => handleExcelExport('vintage')}
                                title={`Descargar lista Excel Vintage de ${activeUsername || 'tu colección'}`}
                                className="group min-h-[36px] flex items-center gap-2 px-3.5 py-2 rounded-xl border bg-amber-500/15 text-amber-300 border-amber-500/35 hover:bg-amber-500 hover:text-black text-[10px] font-black uppercase tracking-wider transition-all shadow-md cursor-pointer disabled:opacity-60 disabled:cursor-wait"
                            >
                                {exportingExcelKind === 'vintage' ? (
                                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                    <Download className="h-3.5 w-3.5 text-amber-400 group-hover:text-black transition-colors" />
                                )}
                                <span>{exportingExcelKind === 'vintage' ? 'Generando...' : 'Excel Vintage'}</span>
                            </button>
                        </div>

                        <label
                            className="inline-flex items-center gap-2 w-fit px-2.5 py-1.5 rounded-xl bg-white/[0.03] border border-white/10 hover:border-white/20 text-[10px] font-semibold text-white/75 hover:text-white cursor-pointer select-none transition-colors"
                            title="Añade columnas de tu Fortaleza (Deseado, Precio Compra (EUR), Fecha Compra, Estado, Grading y Notas) a Excel Origins y Excel Vintage"
                        >
                            <input
                                type="checkbox"
                                checked={includePersonalColumns}
                                onChange={(e) => setIncludePersonalColumns(e.target.checked)}
                                className="h-3.5 w-3.5 rounded border-white/20 bg-black/40 accent-brand-primary cursor-pointer"
                            />
                            <span>Incluir columnas personales (precio y fecha de compra, estado, grading, notas)</span>
                        </label>

                        {exportFeedback && (
                            <div
                                role="status"
                                className={`inline-flex items-center gap-1.5 w-fit px-2.5 py-1 rounded-lg border text-[10px] font-mono font-bold ${
                                    exportFeedback.ok
                                        ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-300'
                                        : 'bg-red-500/10 border-red-500/25 text-red-300'
                                }`}
                            >
                                {exportFeedback.ok ? (
                                    <Check className="h-3 w-3 shrink-0" />
                                ) : (
                                    <AlertCircle className="h-3 w-3 shrink-0" />
                                )}
                                <span>{exportFeedback.message}</span>
                            </div>
                        )}
                    </div>
                </div>
            </div>

            {/* Metrics Ribbon */}
            <div className="grid grid-cols-3 gap-1.5 md:gap-6">
                <div className="group relative overflow-hidden rounded-xl md:rounded-2xl border border-white/5 bg-black/50 backdrop-blur-md p-2 md:p-5">
                    <div className="relative flex flex-col items-center md:items-start gap-1 md:gap-3">
                        <div className="flex h-7 w-7 md:h-10 md:w-10 items-center justify-center rounded-lg md:rounded-xl bg-brand-primary/10 border border-brand-primary/20 shrink-0">
                            <Zap className="h-3.5 w-3.5 md:h-5 md:w-5 text-brand-primary" />
                        </div>
                        <div className="text-center md:text-left">
                            <p className="text-[6px] xs:text-[8px] md:text-[10px] font-black uppercase tracking-widest text-white/60 mb-0.5 md:mb-1">Vínculos Activos</p>
                            <h3 className="text-xs xs:text-sm md:text-3xl font-black text-white tabular-nums">{stats?.total_products || 0}</h3>
                        </div>
                    </div>
                </div>
                <div className="group relative overflow-hidden rounded-xl md:rounded-2xl border border-white/5 bg-black/50 backdrop-blur-md p-2 md:p-5">
                    <div className="relative flex flex-col items-center md:items-start gap-1 md:gap-3">
                        <div className="flex h-7 w-7 md:h-10 md:w-10 items-center justify-center rounded-lg md:rounded-xl bg-green-500/10 border border-green-500/20 shrink-0">
                            <ShoppingBag className="h-3.5 w-3.5 md:h-5 md:w-5 text-green-500" />
                        </div>
                        <div className="text-center md:text-left">
                            <p className="text-[6px] xs:text-[8px] md:text-[10px] font-black uppercase tracking-widest text-white/60 mb-0.5 md:mb-1">Fortaleza</p>
                            <h3 className="text-xs xs:text-sm md:text-3xl font-black text-white tabular-nums blur-incognito">{stats?.owned_count || 0}</h3>
                        </div>
                    </div>
                </div>
                <div className="group relative overflow-hidden rounded-xl md:rounded-2xl border border-white/5 bg-black/50 backdrop-blur-md p-2 md:p-5">
                    <div className="relative flex flex-col items-center md:items-start gap-1 md:gap-3">
                        <div className="flex h-7 w-7 md:h-10 md:w-10 items-center justify-center rounded-lg md:rounded-xl bg-orange-500/10 border border-orange-500/20 shrink-0">
                            <Euro className="h-3.5 w-3.5 md:h-5 md:w-5 text-orange-500" />
                        </div>
                        <div className="text-center md:text-left">
                            <p className="text-[6px] xs:text-[8px] md:text-[10px] font-black uppercase tracking-widest text-white/60 mb-0.5 md:mb-1">Valor Venta</p>
                            <h3 className="text-xs xs:text-sm md:text-3xl font-black text-white tabular-nums blur-incognito">{(stats?.financial?.market_value || 0).toLocaleString('es-ES')}€</h3>
                        </div>
                    </div>
                </div>
            </div>

            {/* Vintage Metrics Ribbon (Gold/Amber Theme) */}
            {stats && (stats.total_products_vintage > 0 || stats.owned_count_vintage > 0) && (
                <div className="grid grid-cols-3 gap-1.5 md:gap-6 mt-4">
                    {/* Vínculos Activos Vintage */}
                    <div className="group relative overflow-hidden rounded-xl md:rounded-2xl border border-amber-500/15 bg-amber-950/10 backdrop-blur-md p-2 md:p-5 shadow-[0_0_15px_-5px_rgba(245,158,11,0.1)]">
                        <div className="absolute -right-10 -top-10 h-24 w-24 rounded-full bg-amber-500/5 blur-2xl pointer-events-none"></div>
                        <div className="relative flex flex-col items-center md:items-start gap-1 md:gap-3">
                            <div className="flex h-7 w-7 md:h-10 md:w-10 items-center justify-center rounded-lg md:rounded-xl bg-amber-500/10 border border-amber-500/20 shrink-0">
                                <Zap className="h-3.5 w-3.5 md:h-5 md:w-5 text-amber-500 fill-amber-500" />
                            </div>
                            <div className="text-center md:text-left">
                                <p className="text-[6px] xs:text-[8px] md:text-[10px] font-black uppercase tracking-widest text-amber-500/60 mb-0.5 md:mb-1">Vínculos Vintage</p>
                                <h3 className="text-xs xs:text-sm md:text-3xl font-black text-amber-500 tabular-nums">{stats?.total_products_vintage || 0}</h3>
                            </div>
                        </div>
                    </div>
                    {/* Fortaleza Vintage */}
                    {stats.owned_count_vintage > 0 && (
                        <div className="group relative overflow-hidden rounded-xl md:rounded-2xl border border-amber-500/15 bg-amber-950/10 backdrop-blur-md p-2 md:p-5 shadow-[0_0_15px_-5px_rgba(245,158,11,0.1)]">
                            <div className="absolute -right-10 -top-10 h-24 w-24 rounded-full bg-amber-500/5 blur-2xl pointer-events-none"></div>
                            <div className="relative flex flex-col items-center md:items-start gap-1 md:gap-3">
                                <div className="flex h-7 w-7 md:h-10 md:w-10 items-center justify-center rounded-lg md:rounded-xl bg-amber-500/10 border border-amber-500/20 shrink-0">
                                    <ShoppingBag className="h-3.5 w-3.5 md:h-5 md:w-5 text-amber-500" />
                                </div>
                                <div className="text-center md:text-left">
                                    <p className="text-[6px] xs:text-[8px] md:text-[10px] font-black uppercase tracking-widest text-amber-500/60 mb-0.5 md:mb-1">Fortaleza Vintage</p>
                                    <h3 className="text-xs xs:text-sm md:text-3xl font-black text-amber-500 tabular-nums blur-incognito">{stats?.owned_count_vintage || 0}</h3>
                                </div>
                            </div>
                        </div>
                    )}
                    {/* Valor Venta Vintage */}
                    {stats.owned_count_vintage > 0 && (
                        <div className="group relative overflow-hidden rounded-xl md:rounded-2xl border border-amber-500/15 bg-amber-950/10 backdrop-blur-md p-2 md:p-5 shadow-[0_0_15px_-5px_rgba(245,158,11,0.1)]">
                            <div className="absolute -right-10 -top-10 h-24 w-24 rounded-full bg-amber-500/5 blur-2xl pointer-events-none"></div>
                            <div className="relative flex flex-col items-center md:items-start gap-1 md:gap-3">
                                <div className="flex h-7 w-7 md:h-10 md:w-10 items-center justify-center rounded-lg md:rounded-xl bg-amber-500/10 border border-amber-500/20 shrink-0">
                                    <Euro className="h-3.5 w-3.5 md:h-5 md:w-5 text-amber-500" />
                                </div>
                                <div className="text-center md:text-left">
                                    <p className="text-[6px] xs:text-[8px] md:text-[10px] font-black uppercase tracking-widest text-amber-500/60 mb-0.5 md:mb-1">Valor Vintage</p>
                                    <h3 className="text-xs xs:text-sm md:text-3xl font-black text-amber-500 tabular-nums blur-incognito">{(stats?.financial_vintage?.market_value || 0).toLocaleString('es-ES')}€</h3>
                                </div>
                            </div>
                        </div>
                    )}
                </div>
            )}

            {/* Salón de la Fama (Griales) - Renderizado Inline */}
            <div className="space-y-4 pt-2">
                <div className="flex items-center gap-2">
                    <Award className="h-5 w-5 text-brand-primary animate-pulse" />
                    <h4 className="text-xs font-black uppercase tracking-widest text-white/65">Salón de la Fama (Joyas de la Corona)</h4>
                </div>
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    {/* CATEGORÍA ORIGINS (MODERNO) */}
                    <div className="relative overflow-hidden rounded-2xl md:rounded-[2.5rem] border border-brand-primary/10 bg-black/60 backdrop-blur-md p-5 md:p-6 shadow-[0_0_20px_-5px_rgba(0,163,255,0.05)] animate-in fade-in duration-500">
                        <div className="absolute top-0 right-0 h-24 w-24 rounded-full bg-brand-primary/5 blur-2xl pointer-events-none"></div>
                        
                        <div className="flex items-center gap-2 mb-4">
                            <span className="flex h-6 w-6 items-center justify-center rounded bg-brand-primary/10 text-brand-primary">
                                <Zap className="h-3.5 w-3.5 fill-current" />
                            </span>
                            <h4 className="text-white font-black text-xs md:text-sm uppercase tracking-wider">Colección Origins <span className="text-brand-primary text-[10px]">(Moderna)</span></h4>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            {/* Top Valor Origins */}
                            <div className="space-y-2">
                                <h5 className="text-[9px] font-black uppercase tracking-widest text-white/60">Mayores Reliquias (Valor)</h5>
                                <div className="space-y-2">
                                    {hallOfFame?.origins?.top_value?.map((item) => (
                                        <div 
                                            key={item.id} 
                                            onClick={() => handleOpenHallOfFameItem(item)}
                                            role="button"
                                            tabIndex={0}
                                            title="Ver configuración de la reliquia en tu Fortaleza"
                                            className="group flex items-center gap-2.5 rounded-xl bg-white/[0.02] p-2 border border-white/5 hover:border-brand-primary/40 hover:bg-white/[0.06] active:scale-[0.98] transition-all duration-300 cursor-pointer shadow-sm hover:shadow-[0_0_15px_rgba(0,163,255,0.1)]"
                                        >
                                            <div className="h-9 w-9 shrink-0 overflow-hidden rounded-lg bg-black/40">
                                                <MOTUImage productId={item.id} src={item.image_url || undefined} alt="" className="h-full w-full object-cover group-hover:scale-110 transition-transform duration-300" />
                                            </div>
                                            <div className="flex-1 min-w-0">
                                                <h5 className="truncate text-[11px] font-bold text-white/95 group-hover:text-brand-primary transition-colors">{item.name}</h5>
                                                <div className="flex items-center justify-between text-[9px] font-black text-white/60">
                                                    <span>PVP Salida: <span className="blur-incognito">{(item.retail_price && item.retail_price > 0) ? item.retail_price : (item.invested_value || item.purchase_price || 0)}€</span></span>
                                                    <span className="text-white font-black blur-incognito">{item.market_value}€</span>
                                                </div>
                                            </div>
                                        </div>
                                    ))}
                                    {(!hallOfFame?.origins?.top_value || hallOfFame.origins.top_value.length === 0) && (
                                        <div className="py-8 text-center text-white/60 uppercase font-black text-[8px] tracking-widest bg-white/[0.01] rounded-xl border border-white/5">Sin griales en colección</div>
                                    )}
                                </div>
                            </div>

                            {/* Top ROI Origins */}
                            <div className="space-y-2">
                                <h5 className="text-[9px] font-black uppercase tracking-widest text-white/60">Mayor Retorno (ROI)</h5>
                                <div className="space-y-2">
                                    {hallOfFame?.origins?.top_roi?.map((item) => (
                                        <div 
                                            key={item.id} 
                                            onClick={() => handleOpenHallOfFameItem(item)}
                                            role="button"
                                            tabIndex={0}
                                            title="Ver configuración de la reliquia en tu Fortaleza"
                                            className="group flex items-center gap-2.5 rounded-xl bg-white/[0.02] p-2 border border-white/5 hover:border-brand-primary/40 hover:bg-white/[0.06] active:scale-[0.98] transition-all duration-300 cursor-pointer shadow-sm hover:shadow-[0_0_15px_rgba(0,163,255,0.1)]"
                                        >
                                            <div className="h-9 w-9 shrink-0 overflow-hidden rounded-lg bg-black/40">
                                                <MOTUImage productId={item.id} src={item.image_url || undefined} alt="" className="h-full w-full object-cover group-hover:scale-110 transition-transform duration-300" />
                                            </div>
                                            <div className="flex-1 min-w-0">
                                                <h5 className="truncate text-[11px] font-bold text-white/95 group-hover:text-brand-primary transition-colors">{item.name}</h5>
                                                <div className="flex items-center justify-between text-[9px] font-black text-white/60">
                                                    <span>Coste: <span className="blur-incognito">{item.purchase_price || item.invested_value || 0}€</span> <span className="text-green-500 font-black blur-incognito">(+{item.roi_percentage || item.roi || 0}%)</span></span>
                                                    <span className="text-white font-black blur-incognito">{item.market_value}€</span>
                                                </div>
                                            </div>
                                        </div>
                                    ))}
                                    {(!hallOfFame?.origins?.top_roi || hallOfFame.origins.top_roi.length === 0) && (
                                        <div className="py-8 text-center text-white/60 uppercase font-black text-[8px] tracking-widest bg-white/[0.01] rounded-xl border border-white/5">Sin revalorizaciones</div>
                                    )}
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* CATEGORÍA VINTAGE (RETRO) */}
                    <div className="relative overflow-hidden rounded-2xl md:rounded-[2.5rem] border border-amber-500/10 bg-black/60 backdrop-blur-md p-5 md:p-6 shadow-[0_0_20px_-5px_rgba(245,158,11,0.05)] animate-in fade-in duration-500">
                        <div className="absolute top-0 right-0 h-24 w-24 rounded-full bg-amber-500/5 blur-2xl pointer-events-none"></div>
                        
                        <div className="flex items-center gap-2 mb-4">
                            <span className="flex h-6 w-6 items-center justify-center rounded bg-amber-500/10 text-amber-500">
                                <Zap className="h-3.5 w-3.5 fill-amber-500" />
                            </span>
                            <h4 className="text-white font-black text-xs md:text-sm uppercase tracking-wider">Colección Vintage <span className="text-amber-500 text-[10px]">(Retro 80s)</span></h4>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            {/* Top Valor Vintage */}
                            <div className="space-y-2">
                                <h5 className="text-[9px] font-black uppercase tracking-widest text-amber-500/60">Mayores Reliquias (Valor)</h5>
                                <div className="space-y-2">
                                    {hallOfFame?.vintage?.top_value?.map((item) => (
                                        <div 
                                            key={item.id} 
                                            onClick={() => handleOpenHallOfFameItem(item)}
                                            role="button"
                                            tabIndex={0}
                                            title="Ver configuración de la reliquia en tu Fortaleza"
                                            className="group flex items-center gap-2.5 rounded-xl bg-white/[0.02] p-2 border border-white/5 hover:border-amber-500/40 hover:bg-white/[0.06] active:scale-[0.98] transition-all duration-300 cursor-pointer shadow-sm hover:shadow-[0_0_15px_rgba(245,158,11,0.1)]"
                                        >
                                            <div className="h-9 w-9 shrink-0 overflow-hidden rounded-lg bg-black/40">
                                                <MOTUImage productId={item.id} src={item.image_url || undefined} alt="" className="h-full w-full object-cover group-hover:scale-110 transition-transform duration-300" />
                                            </div>
                                            <div className="flex-1 min-w-0">
                                                <h5 className="truncate text-[11px] font-bold text-white/95 group-hover:text-amber-500 transition-colors">{item.name}</h5>
                                                <div className="flex items-center justify-between text-[9px] font-black text-white/60">
                                                    <span>PVP Salida: <span className="blur-incognito">{(item.retail_price && item.retail_price > 0) ? item.retail_price : (item.invested_value || item.purchase_price || 0)}€</span></span>
                                                    <span className="text-amber-500 font-extrabold blur-incognito">{item.market_value}€</span>
                                                </div>
                                            </div>
                                        </div>
                                    ))}
                                    {(!hallOfFame?.vintage?.top_value || hallOfFame.vintage.top_value.length === 0) && (
                                        <div className="py-8 text-center text-white/60 uppercase font-black text-[8px] tracking-widest bg-white/[0.01] rounded-xl border border-white/5">Sin griales en colección</div>
                                    )}
                                </div>
                            </div>

                            {/* Top ROI Vintage */}
                            <div className="space-y-2">
                                <h5 className="text-[9px] font-black uppercase tracking-widest text-amber-500/60">Mayor Retorno (ROI)</h5>
                                <div className="space-y-2">
                                    {hallOfFame?.vintage?.top_roi?.map((item) => (
                                        <div 
                                            key={item.id} 
                                            onClick={() => handleOpenHallOfFameItem(item)}
                                            role="button"
                                            tabIndex={0}
                                            title="Ver configuración de la reliquia en tu Fortaleza"
                                            className="group flex items-center gap-2.5 rounded-xl bg-white/[0.02] p-2 border border-white/5 hover:border-amber-500/40 hover:bg-white/[0.06] active:scale-[0.98] transition-all duration-300 cursor-pointer shadow-sm hover:shadow-[0_0_15px_rgba(245,158,11,0.1)]"
                                        >
                                            <div className="h-9 w-9 shrink-0 overflow-hidden rounded-lg bg-black/40">
                                                <MOTUImage productId={item.id} src={item.image_url || undefined} alt="" className="h-full w-full object-cover group-hover:scale-110 transition-transform duration-300" />
                                            </div>
                                            <div className="flex-1 min-w-0">
                                                <h5 className="truncate text-[11px] font-bold text-white/95 group-hover:text-amber-500 transition-colors">{item.name}</h5>
                                                <div className="flex items-center justify-between text-[9px] font-black text-white/60">
                                                    <span>Coste: <span className="blur-incognito">{item.purchase_price || item.invested_value || 0}€</span> <span className="text-green-500 font-black blur-incognito">(+{item.roi_percentage || item.roi || 0}%)</span></span>
                                                    <span className="text-amber-500 font-extrabold blur-incognito">{(item.market_value)}€</span>
                                                </div>
                                            </div>
                                        </div>
                                    ))}
                                    {(!hallOfFame?.vintage?.top_roi || hallOfFame.vintage.top_roi.length === 0) && (
                                        <div className="py-8 text-center text-white/60 uppercase font-black text-[8px] tracking-widest bg-white/[0.01] rounded-xl border border-white/5">Sin revalorizaciones</div>
                                    )}
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>

            {/* Widget del Índice Bursátil MOTU (EMI) */}
            <div className="mt-6">
                <EterniaMarketIndexWidget isIncognito={isIncognito} />
            </div>

            {/* Pareto features: Completitud and Pure SVG Donut Chart */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 mt-6">
                {/* Arsenal Analytics: Pure SVG Donut Chart */}
                <div className="relative overflow-hidden rounded-2xl md:rounded-[2.5rem] border border-white/5 bg-black/60 backdrop-blur-md p-5 md:p-6 shadow-2xl flex flex-col justify-between">
                    <div className="absolute top-0 right-0 h-24 w-24 rounded-full bg-brand-primary/5 blur-2xl pointer-events-none"></div>
                    <div>
                        <div className="flex items-center gap-2 mb-4">
                            <span className="flex h-6 w-6 items-center justify-center rounded bg-brand-primary/10 text-brand-primary">
                                <Shield className="h-3.5 w-3.5 fill-current" />
                            </span>
                            <h4 className="text-white font-black text-xs md:text-sm uppercase tracking-wider">Estado de la Fortaleza</h4>
                        </div>
                        
                        {conditionData.length === 0 ? (
                            <div className="py-12 text-center text-white/45 uppercase font-bold text-[10px] tracking-widest bg-white/[0.01] rounded-2xl border border-white/5">
                                Registra figuras en tu colección para ver analíticas de conservación
                            </div>
                        ) : (
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 items-center">
                                {/* Lightweight Pure SVG Donut Chart */}
                                <div className="h-44 w-full relative flex items-center justify-center">
                                    <svg viewBox="0 0 160 160" className="w-40 h-40 -rotate-90 overflow-visible">
                                        {conditionData.map((entry) => {
                                            const fraction = totalConditionCount > 0 ? entry.value / totalConditionCount : 0;
                                            const gap = conditionData.length > 1 ? 3 : 0;
                                            const dashLength = Math.max(0, fraction * donutCircumference - gap);
                                            const dashOffset = -cumulativeFraction * donutCircumference;
                                            cumulativeFraction += fraction;
                                            const color = COLORS[entry.name as keyof typeof COLORS] || '#fff';

                                            return (
                                                <circle
                                                    key={`slice-${entry.name}`}
                                                    cx="80"
                                                    cy="80"
                                                    r={donutRadius}
                                                    fill="transparent"
                                                    stroke={color}
                                                    strokeWidth={hoveredCond?.name === entry.name ? 22 : 18}
                                                    strokeDasharray={`${dashLength} ${donutCircumference}`}
                                                    strokeDashoffset={dashOffset}
                                                    className="transition-all duration-200 cursor-pointer"
                                                    onMouseEnter={() => setHoveredCond(entry)}
                                                    onMouseLeave={() => setHoveredCond(null)}
                                                />
                                            );
                                        })}
                                    </svg>
                                    <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
                                        {hoveredCond ? (
                                            <>
                                                <span className="text-[9px] font-black uppercase text-brand-primary tracking-wider leading-none">{hoveredCond.name}</span>
                                                <span className="text-lg font-black text-white blur-incognito">{hoveredCond.value} uds.</span>
                                                <span className="text-[9px] font-bold text-emerald-400 blur-incognito">{hoveredCond.estimatedValue.toFixed(0)}€</span>
                                            </>
                                        ) : (
                                            <>
                                                <span className="text-[9px] font-black uppercase text-white/35 tracking-wider leading-none">Total</span>
                                                <span className="text-xl font-black text-white blur-incognito">
                                                    {totalConditionCount}
                                                </span>
                                            </>
                                        )}
                                    </div>
                                </div>

                                {/* Custom Legend */}
                                <div className="space-y-2">
                                    {conditionData.map((entry) => {
                                        const pct = totalConditionCount > 0 ? (entry.value / totalConditionCount) * 100 : 0;
                                        const color = COLORS[entry.name as keyof typeof COLORS] || '#fff';
                                        
                                        return (
                                            <div key={entry.name} className="flex items-center justify-between p-2.5 rounded-xl bg-white/[0.02] border border-white/5">
                                                <div className="flex items-center gap-2">
                                                    <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color }}></span>
                                                    <span className="text-[10px] font-black uppercase tracking-wider text-white/70">{entry.name}</span>
                                                </div>
                                                <div className="text-right">
                                                    <div className="text-[10px] font-black text-white blur-incognito">{entry.value} uds. ({pct.toFixed(0)}%)</div>
                                                    <div className="text-[9px] font-medium text-emerald-400 blur-incognito">{entry.estimatedValue.toFixed(2)}€</div>
                                                </div>
                                            </div>
                                        );
                                    })}
                                </div>
                            </div>
                        )}
                    </div>
                </div>

                {/* Hordas de Completitud: Wave Progress */}
                <div className="relative overflow-hidden rounded-2xl md:rounded-[2.5rem] border border-white/5 bg-black/60 backdrop-blur-md p-5 md:p-6 shadow-2xl flex flex-col justify-between">
                    <div className="absolute top-0 right-0 h-24 w-24 rounded-full bg-brand-primary/5 blur-2xl pointer-events-none"></div>
                    <div>
                        <div className="flex items-center gap-2 mb-4">
                            <span className="flex h-6 w-6 items-center justify-center rounded bg-brand-primary/10 text-brand-primary">
                                <Layers className="h-3.5 w-3.5 fill-current" />
                            </span>
                            <h4 className="text-white font-black text-xs md:text-sm uppercase tracking-wider">Regimientos del Destino (Completitud)</h4>
                        </div>
                        
                        {groups.length === 0 ? (
                            <div className="py-12 text-center text-white/45 uppercase font-bold text-[10px] tracking-widest bg-white/[0.01] rounded-2xl border border-white/5">
                                Sincronizando catálogo para calcular las hordas...
                            </div>
                        ) : (
                            <div className="space-y-4 max-h-[175px] overflow-y-auto pr-1 custom-scrollbar">
                                {groups.map(group => (
                                    <div key={group.name} className="space-y-1.5">
                                        <div className="flex justify-between items-baseline">
                                            <span className="text-[10px] font-black uppercase tracking-wider text-white/80">
                                                {group.name}
                                            </span>
                                            <span className={`text-[9px] font-black uppercase tracking-widest blur-incognito ${group.isVintage ? 'text-amber-500' : 'text-brand-primary'}`}>
                                                {group.owned} / {group.total} ({group.percentage.toFixed(0)}%)
                                            </span>
                                        </div>
                                        
                                        {/* Progress Bar Container */}
                                        <div className="h-2 w-full bg-white/5 rounded-full overflow-hidden border border-white/[0.03]">
                                            <div 
                                                className={`h-full rounded-full transition-all duration-500 bg-gradient-to-r ${
                                                    group.isVintage
                                                        ? 'from-amber-500 to-amber-300'
                                                        : 'from-brand-primary to-cyan-400'
                                                }`}
                                                style={{ width: `${group.percentage}%` }}
                                            />
                                        </div>

                                        {/* Missing Figures List (Inline Pareto suggestion) */}
                                        {group.missing_count > 0 && group.missing_names.length > 0 && (
                                            <div className="text-[8px] text-white/40 leading-normal font-bold uppercase tracking-wider truncate">
                                                Falta: {group.missing_names.slice(0, 3).join(', ')}
                                                {group.missing_count > 3 && ` y ${group.missing_count - 3} más...`}
                                            </div>
                                        )}
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                </div>
            </div>

            {/* Dashboard Workspace */}
            <div className="space-y-4 md:space-y-6 mt-6">
                {/* Botón Destacado: Radar de Oportunidades */}
                <button
                    onClick={() => setShowOpportunitiesModal(true)}
                    className="w-full flex items-center justify-center gap-3 rounded-2xl border border-brand-primary/20 bg-brand-primary/10 hover:bg-brand-primary/20 p-6 text-brand-primary transition-all duration-300 shadow-lg hover:scale-[1.01] active:scale-[0.99]"
                >
                    <Target className="h-7 w-7 text-brand-primary animate-pulse" />
                    <div className="text-left">
                        <span className="block text-[10px] font-black uppercase tracking-widest text-brand-primary/70">Radar de Capturas y Simulaciones</span>
                        <span className="text-sm font-bold text-white">Radar de Oportunidades</span>
                    </div>
                </button>

                {/* Logistics Console (Only for Admin) - Rendered at the absolute bottom */}
                {isAdmin && (
                    <div className="space-y-4 pt-4 border-t border-white/5">
                        <h4 className="text-xs font-black uppercase tracking-widest text-white/65">Actividad Logística</h4>
                        <div className="rounded-2xl md:rounded-[2.5rem] border border-white/5 bg-black/25 backdrop-blur-md p-4 md:p-6 h-[300px] overflow-y-auto custom-scrollbar">
                            <div className="space-y-2">
                                {history?.map((entry) => (
                                    <div key={entry.id} className="flex flex-col gap-1.5 rounded-xl border border-white/5 bg-white/[0.01] p-3 text-xs">
                                        <div className="flex items-center justify-between gap-4">
                                            <div className="flex items-center gap-2">
                                                <div className={`h-1.5 w-1.5 rounded-full ${
                                                    entry.action_type?.startsWith('DISCARDED') || entry.action_type?.includes('AUTO_DISCARDED')
                                                        ? 'bg-rose-500'
                                                        : entry.action_type?.includes('VINTAGE') || entry.action_type?.includes('MISCELLANEOUS')
                                                        ? 'bg-amber-400'
                                                        : entry.action_type === 'LINKED_MANUAL'
                                                        ? 'bg-brand-primary'
                                                        : 'bg-emerald-400'
                                                }`}></div>
                                                <span className="font-bold text-white/90 truncate max-w-[150px] md:max-w-none">{entry.product_name}</span>
                                            </div>
                                            <button 
                                                onClick={() => {
                                                    if (confirm("⚠️ ¿Estás seguro de que deseas revertir esta acción logística? Esta operación restaurará la oferta al Purgatorio.")) {
                                                        revertMutation.mutate(entry.id);
                                                    }
                                                }} 
                                                className="p-1 rounded bg-white/5 hover:bg-white/10 text-white/65"
                                            >
                                                <RotateCcw className="h-3 w-3" />
                                            </button>
                                        </div>
                                        <div className="flex items-center justify-between text-[8px] font-black text-white/60 uppercase">
                                            <span>{entry.shop_name}</span>
                                            <span>{formatDistanceToNow(parseUtcDate(entry.timestamp), { addSuffix: true, locale: es })}</span>
                                        </div>
                                    </div>
                                ))}
                                {(!history || history.length === 0) && (
                                    <div className="py-20 text-center text-white/60 uppercase font-black text-[10px] tracking-widest">Sin actividad registrada</div>
                                )}
                            </div>
                        </div>
                    </div>
                )}
            </div>

            {/* OVERLAY MODAL: Oportunidades */}
            {showOpportunitiesModal && (
                <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/90 backdrop-blur-xl p-2 md:p-10 animate-in fade-in duration-300">
                    <div className="relative w-full max-w-7xl rounded-[3rem] border border-white/10 bg-gradient-to-br from-white/[0.05] to-transparent overflow-hidden shadow-2xl flex flex-col max-h-[90vh]">
                        {/* Header */}
                        <div className="p-6 border-b border-white/5 flex flex-wrap items-center justify-between gap-4">
                            <div className="flex items-center gap-3">
                                <Target className="h-6 w-6 text-brand-primary" />
                                <h3 className="text-white font-black text-lg uppercase tracking-wider">
                                    {isAdmin ? 'Oportunidades Bajo Seguimiento' : 'Oportunidades de Captura'}
                                </h3>
                            </div>

                            {/* Selector Dual de Modo: Puesto en Casa vs Puro Catálogo */}
                            <div className="flex items-center gap-1 bg-white/5 p-1 rounded-2xl border border-white/10">
                                <button
                                    onClick={() => setDealsMode('landed')}
                                    className={`px-3 py-1.5 rounded-xl text-xs font-bold transition-all ${
                                        dealsMode === 'landed'
                                            ? 'bg-brand-primary text-black shadow-lg font-black'
                                            : 'text-white/60 hover:text-white'
                                    }`}
                                    title="Ordenar considerando gastos de envío hasta tu casa (compras individuales)"
                                >
                                    🚚 Puesto en Casa
                                </button>
                                <button
                                    onClick={() => setDealsMode('base')}
                                    className={`px-3 py-1.5 rounded-xl text-xs font-bold transition-all ${
                                        dealsMode === 'base'
                                            ? 'bg-brand-primary text-black shadow-lg font-black'
                                            : 'text-white/60 hover:text-white'
                                    }`}
                                    title="Ordenar por precio puro de tienda (ideal para pedidos combinados con envío único)"
                                >
                                    🏷️ Puro Catálogo
                                </button>
                            </div>

                            <button 
                                onClick={() => {
                                    setShowOpportunitiesModal(false);
                                    setSelectedRelinkId(null);
                                }} 
                                className="h-10 w-10 flex items-center justify-center rounded-xl bg-white/5 hover:bg-white/10 transition-colors"
                            >
                                <X className="h-5 w-5 text-white/70" />
                            </button>
                        </div>

                        {/* List content */}
                        <div className="flex-1 overflow-y-auto p-4 md:p-6 custom-scrollbar space-y-6">
                            {/* Carrito Ficticio Integrado Verticalmente en la parte superior */}
                            <div className="border-b border-white/10 pb-6 mb-6">
                                <OracleCart />
                            </div>

                            <div className="space-y-4">
                                <h4 className="text-xs font-black uppercase tracking-widest text-brand-primary flex items-center gap-2">
                                    <Target className="h-4 w-4" />
                                    {isAdmin ? 'Oportunidades de Capturas Bajo Seguimiento' : 'Oportunidades de Captura'}
                                </h4>

                                {/* Matriz Térmica / Termómetro de Gangas Responsive */}
                                <OpportunityHeatMatrix
                                    deals={topDeals || []}
                                    activeFilter={heatFilter}
                                    onSelectFilter={setHeatFilter}
                                />

                                {!isAdmin ? (
                                    // Guardian view
                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-white">
                                        {filteredTopDeals?.map((deal) => (
                                            <div key={deal.id} className="border-b border-white/[0.03] last:border-0 hover:bg-white/[0.02] p-4 rounded-2xl transition-all">
                                                <div className="flex items-center gap-3">
                                                    <a href={deal.url} target="_blank" rel="noopener noreferrer" className="relative h-12 w-12 shrink-0 overflow-hidden rounded-xl bg-black/40 border border-white/5">
                                                        {deal.image_url ? (
                                                            <MOTUImage productId={deal.product_id} src={deal.image_url || undefined} alt="" className="h-full w-full object-cover" />
                                                        ) : (
                                                            <div className="flex h-full w-full items-center justify-center bg-brand-primary/5">
                                                                <ShoppingBag className="h-5 w-5 text-brand-primary/20" />
                                                            </div>
                                                        )}
                                                    </a>

                                                    <div className="flex flex-1 items-center justify-between gap-4 overflow-hidden">
                                                        <div className="min-w-0 flex-1 space-y-0.5">
                                                            <a href={deal.url} target="_blank" rel="noopener noreferrer" className="truncate text-sm font-bold text-white/95 hover:text-brand-primary transition-colors block">
                                                                {deal.product_name}
                                                            </a>
                                                            <span className="text-[10px] font-black uppercase tracking-widest text-white/60">{deal.shop_name}</span>
                                                        </div>

                                                        <div className="flex items-center gap-3 shrink-0">
                                                            <div className="text-right blur-incognito">
                                                                {dealsMode === 'base' ? (
                                                                    <>
                                                                        <div className="text-xs font-black text-brand-primary">{deal.price} € <span className="text-[8px] opacity-70">CATÁLOGO</span></div>
                                                                        <div className="text-[10px] font-bold text-white/60">{deal.landing_price} € <span className="text-[8px] opacity-40">LANDED</span></div>
                                                                    </>
                                                                ) : (
                                                                    <>
                                                                        <div className="text-xs font-black text-brand-primary">{deal.landing_price} € <span className="text-[8px] opacity-70">LANDED</span></div>
                                                                        <div className="text-[10px] font-bold text-white/60">{deal.price} € <span className="text-[8px] opacity-40">CATÁLOGO</span></div>
                                                                    </>
                                                                )}
                                                            </div>
                                                            <button
                                                                onClick={() => addToCart({
                                                                    id: deal.id.toString(),
                                                                    product_name: deal.product_name,
                                                                    shop_name: deal.shop_name,
                                                                    price: deal.price,
                                                                    image_url: deal.image_url
                                                                })}
                                                                className="p-2 rounded-xl bg-white/5 hover:bg-brand-primary/20 text-white/70 hover:text-brand-primary transition-all"
                                                                title="Simular en Oracle Cart"
                                                            >
                                                                <ShoppingCart className="h-4 w-4" />
                                                            </button>
                                                        </div>
                                                    </div>
                                                </div>
                                            </div>
                                        ))}
                                        {(!filteredTopDeals || filteredTopDeals.length === 0) && (
                                            <div className="col-span-2 py-20 text-center text-white/60 uppercase font-black text-[10px] tracking-widest">Nada en el radar local</div>
                                        )}
                                    </div>
                                ) : (
                                    // Admin view
                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                        {filteredTopDeals?.map((deal) => (
                                            <div key={deal.id} className="p-4 border border-white/5 bg-white/[0.01] hover:bg-white/[0.02] rounded-2xl transition-all">
                                                <div className="flex items-center justify-between gap-4">
                                                    <div className="flex items-center gap-3 min-w-0">
                                                        <a href={deal.url} target="_blank" rel="noopener noreferrer" className="h-10 w-10 shrink-0 rounded-lg bg-white/5 overflow-hidden block">
                                                            <MOTUImage productId={deal.product_id} src={deal.image_url || undefined} alt="" className="h-full w-full object-cover" />
                                                        </a>
                                                        <div className="min-w-0 flex-1">
                                                            <a href={deal.url} target="_blank" rel="noopener noreferrer" className="truncate text-xs font-bold text-white block hover:text-brand-primary transition-colors">{deal.product_name}</a>
                                                            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-0.5">
                                                                <span className="text-[10px] font-black text-white/60 uppercase">{deal.shop_name}</span>
                                                                <span className="text-white/20">•</span>
                                                                {dealsMode === 'base' ? (
                                                                    <>
                                                                        <span className="text-xs font-black text-brand-primary blur-incognito">{deal.price} € <span className="text-[8px] opacity-70 font-bold">CATÁLOGO</span></span>
                                                                        <span className="text-[10px] font-bold text-white/40 blur-incognito">({deal.landing_price} € landed)</span>
                                                                    </>
                                                                ) : (
                                                                    <>
                                                                        <span className="text-xs font-black text-brand-primary blur-incognito">{deal.landing_price} € <span className="text-[8px] opacity-70 font-bold">LANDED</span></span>
                                                                        <span className="text-[10px] font-bold text-white/40 blur-incognito">({deal.price} € base)</span>
                                                                    </>
                                                                )}
                                                            </div>
                                                        </div>
                                                    </div>
                                                    <div className="flex items-center gap-2">
                                                        <button
                                                            onClick={() => addToCart({
                                                                id: deal.id.toString(),
                                                                product_name: deal.product_name,
                                                                shop_name: deal.shop_name,
                                                                price: deal.price,
                                                                image_url: deal.image_url
                                                            })}
                                                            className="p-2 rounded-lg bg-white/5 text-white/70 hover:bg-brand-primary/20 hover:text-brand-primary transition-all"
                                                            title="Simular en Oracle Cart"
                                                        >
                                                            <ShoppingCart className="h-3.5 w-3.5" />
                                                        </button>
                                                        <button 
                                                            onClick={() => {
                                                                if (confirm("⚠️ ¿Estás seguro de que deseas desvincular esta oferta del seguimiento? Volverá al estado sin procesar en el Purgatorio.")) {
                                                                    unlinkMutation.mutate(deal.id);
                                                                }
                                                            }} 
                                                            className="p-2 rounded-lg bg-red-500/10 text-red-500 hover:bg-red-500 hover:text-white transition-all"
                                                            title="Desvincular"
                                                        >
                                                            <Trash2 className="h-3.5 w-3.5" />
                                                        </button>
                                                        <button 
                                                            onClick={() => setSelectedRelinkId(selectedRelinkId === deal.id ? null : deal.id)} 
                                                            className="p-2 rounded-lg bg-brand-primary/10 text-brand-primary hover:bg-brand-primary hover:text-white transition-all"
                                                            title="Re-vincular"
                                                        >
                                                            <Link className="h-3.5 w-3.5" />
                                                        </button>
                                                    </div>
                                                </div>

                                                {/* Relink Drawer */}
                                                {selectedRelinkId === deal.id && (
                                                    <div className="mt-4 space-y-3 bg-black/40 p-3 rounded-xl border border-white/5 animate-in slide-in-from-top-2">
                                                        <input
                                                            type="text"
                                                            placeholder="Buscar reliquia para vincular..."
                                                            className="w-full rounded-lg bg-white/5 border border-white/10 p-2 text-xs text-white"
                                                            value={manualSearchTerm}
                                                            onChange={(e) => setManualSearchTerm(e.target.value)}
                                                        />
                                                        <div className="max-h-32 overflow-y-auto space-y-1">
                                                            {searchResults?.map((p) => (
                                                                <button 
                                                                    key={p.id} 
                                                                    onClick={() => relinkMutation.mutate({ offerId: deal.id, productId: p.id })} 
                                                                    className="w-full text-left p-2 text-[10px] text-white/70 hover:text-white hover:bg-white/5 rounded transition-colors"
                                                                >
                                                                    {p.name}
                                                                </button>
                                                            ))}
                                                        </div>
                                                    </div>
                                                )}
                                            </div>
                                        ))}
                                        {(!topDeals || topDeals.length === 0) && (
                                            <div className="col-span-2 py-20 text-center text-white/60 uppercase font-black text-[10px] tracking-widest">Nada en el radar local</div>
                                        )}
                                    </div>
                                )}
                            </div>
                        </div>
                    </div>
                </div>
            )}

            {/* Modal de Detalle / Tarjeta de la Reliquia desde el Salón de la Fama */}
            {selectedHallOfFameItem && (
                <CollectionItemDetailModal
                    product={selectedHallOfFameItem}
                    userId={user?.id || 2}
                    isIncognito={isIncognito}
                    onClose={() => {
                        setSelectedHallOfFameItem(null);
                        queryClient.invalidateQueries({ queryKey: ['dashboard-stats'] });
                        queryClient.invalidateQueries({ queryKey: ['hall-of-fame'] });
                    }}
                />
            )}
        </div>
    );
};

export default Dashboard;
