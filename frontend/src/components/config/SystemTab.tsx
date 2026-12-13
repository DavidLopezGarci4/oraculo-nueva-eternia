import { motion } from 'framer-motion';
import {
    Database, Lock, AlertCircle, Target, Globe, Repeat, ChevronDown,
    CheckCircle2, RefreshCw, Download, Package, Sparkles, Settings, ShieldAlert,
    FileSpreadsheet, Trash2, Zap, Copy, Check, X, ShieldCheck, Bell, ExternalLink
} from 'lucide-react';
import { useState, useEffect, useRef, lazy, Suspense } from 'react';
import { downloadImagesZip, getSSLStatus, renewSSLCertificate, getTelegramConfig, saveTelegramConfig, type SSLStatus, type Hero } from '../../api/admin';
import { useModalA11y } from '../../hooks/useModalA11y';

const AppArchitectureGraph = lazy(() => import('./AppArchitectureGraph'));

interface ImageDownloadFailure {
    id: number;
    name: string;
    image_url?: string;
    reason: string;
}

interface DownloadStatus {
    active: boolean;
    total: number;
    current: number;
    errors: number;
    last_error: string | null;
    pass?: number;
    maxPasses?: number;
    failedItems?: ImageDownloadFailure[];
}

interface SystemTabProps {
    user?: Hero | null;
    isAdmin: boolean;
    userSettings: any;
    savingSettings: boolean;
    showShowcaseGuide: boolean;
    setShowShowcaseGuide: (v: boolean) => void;
    handleToggleShowcase: () => void;
    handleCopyShowcaseLink: () => void;
    handleUpdateLocation: (loc: string) => void;
    downloadStatus: DownloadStatus;
    cachedImagesCount: number;
    handleTriggerDownload: (forceRefresh?: boolean) => void;
    handleCancelDownload: () => void;
    setLocalImagesEnabled: (v: boolean) => void;
    fetchData: () => void;
    forceRender: number;
    setForceRender: (updater: (prev: number) => number) => void;
    setShowModernCalibrator: (v: boolean) => void;
    setShowCalibrator: (v: boolean) => void;
    syncingExcel: boolean;
    handleSyncExcel: () => void;
    exportingExcelKey?: string | null;
    includePersonalExcel?: boolean;
    setIncludePersonalExcel?: (v: boolean) => void;
    handleDownloadPersonalExcel?: (isVintage?: boolean) => void;
    runningMaintenance: boolean;
    handleRunMaintenance: () => void;
    setResetStep: (n: number) => void;
    onOpenAbout?: () => void;
    onOpenTechStack?: () => void;
}

/** Fase AAA-4a: extraido de Config.tsx (pestaña "system" / "Ajustes"). */
export default function SystemTab({
    user,
    isAdmin,
    userSettings,
    savingSettings,
    showShowcaseGuide,
    setShowShowcaseGuide,
    handleToggleShowcase,
    handleCopyShowcaseLink,
    handleUpdateLocation,
    downloadStatus,
    cachedImagesCount,
    handleTriggerDownload,
    handleCancelDownload,
    setLocalImagesEnabled,
    fetchData,
    forceRender,
    setForceRender,
    setShowModernCalibrator,
    setShowCalibrator,
    syncingExcel,
    handleSyncExcel,
    exportingExcelKey,
    includePersonalExcel,
    setIncludePersonalExcel,
    handleDownloadPersonalExcel,
    runningMaintenance,
    handleRunMaintenance,
    setResetStep,
    onOpenAbout,
    onOpenTechStack,
}: SystemTabProps) {
    const [showErrorLogModal, setShowErrorLogModal] = useState(false);
    const [showTechStack, setShowTechStack] = useState(false);
    const [copiedLog, setCopiedLog] = useState(false);
    const [sslStatus, setSslStatus] = useState<SSLStatus | null>(null);
    const [loadingSSL, setLoadingSSL] = useState(false);
    const [renewingSSL, setRenewingSSL] = useState(false);
    const [showSSLModal, setShowSSLModal] = useState(false);
    const [copiedSSLLog, setCopiedSSLLog] = useState(false);
    const [sslModalData, setSslModalData] = useState<{
        status: 'success' | 'error' | 'running' | 'info';
        title: string;
        message: string;
        details: string;
        timestamp?: string;
    } | null>(null);
    const sslPollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
    const uiTimersRef = useRef<number[]>([]);
    const isMountedRef = useRef(true);
    const errorLogModalRef = useRef<HTMLDivElement>(null);
    const sslModalRef = useRef<HTMLDivElement>(null);

    useModalA11y(
        Boolean(showErrorLogModal && downloadStatus.failedItems && downloadStatus.failedItems.length > 0),
        () => setShowErrorLogModal(false),
        errorLogModalRef
    );
    useModalA11y(
        Boolean(showSSLModal && sslModalData),
        () => setShowSSLModal(false),
        sslModalRef
    );

    useEffect(() => {
        isMountedRef.current = true;
        return () => {
            isMountedRef.current = false;
            if (sslPollIntervalRef.current) {
                clearInterval(sslPollIntervalRef.current);
                sslPollIntervalRef.current = null;
            }
            uiTimersRef.current.forEach((id) => window.clearTimeout(id));
            uiTimersRef.current = [];
        };
    }, []);

    const [lastExcelSync, setLastExcelSync] = useState<string | null>(() => localStorage.getItem('motu_last_excel_sync'));
    const [lastFinopsMaintenance, setLastFinopsMaintenance] = useState<string | null>(() => localStorage.getItem('motu_last_finops_maintenance'));
    const [cacheStorageSize, setCacheStorageSize] = useState<string | null>(null);

    useEffect(() => {
        const calculateStorage = async () => {
            if (typeof navigator !== 'undefined' && 'storage' in navigator && 'estimate' in navigator.storage) {
                try {
                    const { usage } = await navigator.storage.estimate();
                    if (usage !== undefined) {
                        const mb = (usage / (1024 * 1024)).toFixed(1);
                        setCacheStorageSize(`${mb} MB`);
                    }
                } catch (e) {
                    console.warn('Could not estimate cache storage:', e);
                }
            }
        };
        calculateStorage();
    }, [cachedImagesCount]);

    const formatLastRun = (isoStr: string | null) => {
        if (!isoStr) return 'Sin registros recientes';
        try {
            const d = new Date(isoStr);
            return d.toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
        } catch {
            return 'Fecha no disponible';
        }
    };

    const handleSyncExcelWithTelemetry = () => {
        handleSyncExcel();
        const now = new Date().toISOString();
        localStorage.setItem('motu_last_excel_sync', now);
        setLastExcelSync(now);
    };

    const handleRunMaintenanceWithTelemetry = () => {
        handleRunMaintenance();
        const now = new Date().toISOString();
        localStorage.setItem('motu_last_finops_maintenance', now);
        setLastFinopsMaintenance(now);
    };

    const loadSSL = async () => {
        if (!isAdmin) return;
        setLoadingSSL(true);
        try {
            const data = await getSSLStatus();
            setSslStatus(data);
        } catch (err) {
            console.error('Error fetching SSL status:', err);
        } finally {
            setLoadingSSL(false);
        }
    };

    useEffect(() => {
        loadSSL();
    }, [isAdmin]);

    const [telegramOnlyMissing, setTelegramOnlyMissing] = useState(true);
    const [loadingTelegramConfig, setLoadingTelegramConfig] = useState(false);
    const [updatingTelegramConfig, setUpdatingTelegramConfig] = useState(false);

    useEffect(() => {
        if (!isAdmin) return;
        const loadTelegram = async () => {
            try {
                setLoadingTelegramConfig(true);
                const data = await getTelegramConfig();
                setTelegramOnlyMissing(data.only_missing ?? true);
            } catch (err) {
                console.error('Error cargando config de Telegram:', err);
            } finally {
                setLoadingTelegramConfig(false);
            }
        };
        loadTelegram();
    }, [isAdmin]);

    const handleToggleTelegramOnlyMissing = async () => {
        try {
            setUpdatingTelegramConfig(true);
            const nextVal = !telegramOnlyMissing;
            setTelegramOnlyMissing(nextVal);
            await saveTelegramConfig(nextVal);
        } catch (err) {
            console.error('Error guardando config de Telegram:', err);
            setTelegramOnlyMissing(!telegramOnlyMissing);
        } finally {
            setUpdatingTelegramConfig(false);
        }
    };

    const handleRenewSSL = async () => {
        if (!confirm('🔒 RENOVACIÓN DE CERTIFICADOS SSL (Let\'s Encrypt)\n\nEsta acción invocará el proceso de renovación forzada del certificado SSL para oraculo-eternia.duckdns.org y recargará Nginx de forma segura.\n\n¿Deseas proceder con la renovación forzada?')) return;
        
        setRenewingSSL(true);
        setSslModalData({
            status: 'running',
            title: 'Ejecutando Renovación SSL',
            message: 'Invocando script de renovación forzada contra Let\'s Encrypt y recarga segura de Nginx...',
            details: '[INICIANDO] Contactando con el backend del Oráculo...\n[INFO] Ejecutando Certbot con --force-renewal en segundo plano...',
            timestamp: new Date().toISOString()
        });
        setShowSSLModal(true);

        const startTime = Date.now();
        try {
            if (sslPollIntervalRef.current) {
                clearInterval(sslPollIntervalRef.current);
                sslPollIntervalRef.current = null;
            }
            const res = await renewSSLCertificate(true);
            if (!isMountedRef.current) return;
            let attempts = 0;
            sslPollIntervalRef.current = setInterval(async () => {
                if (!isMountedRef.current) {
                    if (sslPollIntervalRef.current) {
                        clearInterval(sslPollIntervalRef.current);
                        sslPollIntervalRef.current = null;
                    }
                    return;
                }
                attempts++;
                try {
                    const fresh = await getSSLStatus();
                    if (!isMountedRef.current) return;
                    setSslStatus(fresh);
                    
                    const lastResult = fresh.last_renewal_result;
                    const isNewResult = lastResult?.timestamp 
                        ? new Date(lastResult.timestamp).getTime() >= startTime - 3000 
                        : false;

                    if (isNewResult || (!fresh.is_renewing && attempts >= 10) || attempts >= 35) {
                        if (sslPollIntervalRef.current) {
                            clearInterval(sslPollIntervalRef.current);
                            sslPollIntervalRef.current = null;
                        }
                        setRenewingSSL(false);
                        
                        if (lastResult && (isNewResult || attempts >= 10)) {
                            setSslModalData({
                                status: lastResult.status === 'success' ? 'success' : 'error',
                                title: lastResult.status === 'success' ? 'Certificado SSL Renovado con Éxito' : 'Fallo en la Renovación SSL',
                                message: lastResult.message,
                                details: lastResult.details || 'Sin detalles adicionales de consola.',
                                timestamp: lastResult.timestamp || new Date().toISOString()
                            });
                        } else {
                            setSslModalData({
                                status: 'success',
                                title: 'Proceso de Renovación Disparado',
                                message: res.message,
                                details: `Respuesta del Servidor:\n${JSON.stringify(res, null, 2)}`,
                                timestamp: new Date().toISOString()
                            });
                        }
                    }
                } catch (pollErr) {
                    if (attempts >= 35) {
                        if (sslPollIntervalRef.current) {
                            clearInterval(sslPollIntervalRef.current);
                            sslPollIntervalRef.current = null;
                        }
                        if (isMountedRef.current) {
                            setRenewingSSL(false);
                        }
                    }
                }
            }, 2500);
        } catch (error: any) {
            setRenewingSSL(false);
            console.error('Error renewing SSL:', error);
            const detail = error.response?.data?.detail || error.message || 'Fallo en la comunicación con el servidor.';
            setSslModalData({
                status: 'error',
                title: 'Error al Iniciar Renovación SSL',
                message: 'No se pudo completar la solicitud de renovación.',
                details: typeof detail === 'object' ? JSON.stringify(detail, null, 2) : String(detail),
                timestamp: new Date().toISOString()
            });
        }
    };

    const handleOpenSSLModal = () => {
        const last = sslStatus?.last_renewal_result;
        if (last) {
            setSslModalData({
                status: last.status === 'success' ? 'success' : 'error',
                title: last.status === 'success' ? 'Registro de Última Renovación (Éxito)' : 'Registro de Última Renovación (Error)',
                message: last.message,
                details: last.details || 'Sin detalles registrados.',
                timestamp: last.timestamp
            });
        } else {
            setSslModalData({
                status: 'info',
                title: 'Diagnóstico de Certificados SSL',
                message: sslStatus?.details || 'Estado del certificado inspeccionado.',
                details: `Dominio: ${sslStatus?.domain || 'oraculo-eternia.duckdns.org'}\nEmisor: ${sslStatus?.issuer || "Let's Encrypt"}\nEstado: ${sslStatus?.status || 'UNKNOWN'}\nDías Restantes: ${sslStatus?.days_remaining ?? 'N/D'}\nValidez: ${sslStatus?.is_valid ? 'Válido' : 'Caducado'}\nVálido Desde: ${sslStatus?.valid_from || 'N/D'}\nVálido Hasta: ${sslStatus?.valid_until || 'N/D'}\nPróxima Renovación Recomendada: ${sslStatus?.next_renewal_recommended || 'N/D'}\nFuente de Inspección: ${sslStatus?.source || 'N/D'}`,
                timestamp: new Date().toISOString()
            });
        }
        setShowSSLModal(true);
    };

    const handleCopySSLLog = () => {
        if (!sslModalData) return;
        const textToCopy = `=== INFORME SSL ORÁCULO DE ETERNIA ===\nFecha: ${sslModalData.timestamp || new Date().toISOString()}\nEstado: ${sslModalData.status.toUpperCase()}\nTítulo: ${sslModalData.title}\nMensaje: ${sslModalData.message}\n\nDETALLES / LOGS:\n${sslModalData.details}\n======================================`;
        navigator.clipboard.writeText(textToCopy);
        setCopiedSSLLog(true);
        const timerId = window.setTimeout(() => {
            if (isMountedRef.current) setCopiedSSLLog(false);
        }, 2500);
        uiTimersRef.current.push(timerId);
    };

    const handleCopyErrorLog = () => {
        if (!downloadStatus.failedItems) return;
        const logText = downloadStatus.failedItems.map(item =>
            `[ID ${item.id}] ${item.name} | URL: ${item.image_url || 'N/A'} | Motivo: ${item.reason}`
        ).join('\n');
        navigator.clipboard.writeText(logText);
        setCopiedLog(true);
        const timerId = window.setTimeout(() => {
            if (isMountedRef.current) setCopiedLog(false);
        }, 2500);
        uiTimersRef.current.push(timerId);
    };

    return (
        <motion.div
            key="system"
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10 }}
            className="space-y-6"
        >
            {isAdmin && (
                <div className="flex justify-between items-center mb-6">
                    <div>
                        <h2 className="text-2xl font-bold flex items-center gap-2">
                            <Database className="w-6 h-6 text-blue-400" />
                            Cámara de Reliquias de Eternia
                        </h2>
                        <p className="text-white/70 text-sm">Resguardo y sincronización de tu legado físico.</p>
                    </div>
                    <div className="px-3 py-1 rounded-full bg-blue-900/30 text-blue-400 text-xs font-mono border border-blue-800/50">
                        SHIELD LAYER 2
                    </div>
                </div>
            )}
            {/* SECCIÓN 1: PREFERENCIAS DE COLECCIÓN & ENTORNO */}
            <div className="space-y-4">
                <div className="flex items-center gap-2 px-1">
                    <span className="h-1.5 w-1.5 rounded-full bg-cyan-400"></span>
                    <h3 className="text-xs font-black uppercase tracking-[0.2em] text-white/60">
                        Preferencias de Colección & Entorno
                    </h3>
                </div>

                <div className={`grid grid-cols-1 md:grid-cols-2 ${isAdmin ? 'lg:grid-cols-3' : 'lg:grid-cols-2'} gap-6`}>
                    {/* Telegram Push Smart Filter (Admin Global Server Switch) */}
                    {isAdmin && (
                    <div className="glass border border-cyan-500/30 p-6 rounded-3xl space-y-4 bg-cyan-500/[0.03] relative flex flex-col justify-between">
                        <div className="space-y-4">
                            <div className="flex items-center justify-between">
                                <div className="flex items-center gap-3 text-cyan-400 font-bold uppercase tracking-widest text-xs">
                                    <Bell className="h-4 w-4" />
                                    Alertas Push de Telegram
                                </div>
                                <span className="text-[9px] font-mono px-2 py-0.5 rounded-full bg-cyan-500/10 border border-cyan-500/20 text-cyan-300">
                                    FILTRO INTELIGENTE
                                </span>
                            </div>

                            <p className="text-[10px] text-white/65 font-medium leading-relaxed">
                                Controla qué oportunidades y compras obligatorias se despachan a tu móvil por Telegram.
                            </p>

                            <div className="p-4 bg-black/40 border border-white/5 rounded-2xl space-y-3">
                                <div className="flex items-center justify-between gap-3">
                                    <div className="space-y-0.5">
                                        <span className="text-xs text-white font-bold block">Solo Figuras NO Poseídas</span>
                                        <span className="text-[10px] text-white/40 block leading-tight">
                                            {telegramOnlyMissing 
                                                ? 'Silencia ofertas de figuras ya aseguradas en tu Fortaleza.'
                                                : 'Recibes alertas de todas las ofertas destacadas del mercado.'}
                                        </span>
                                    </div>
                                    <button
                                        onClick={handleToggleTelegramOnlyMissing}
                                        disabled={updatingTelegramConfig || loadingTelegramConfig}
                                        className={`w-12 h-6 rounded-full transition-all duration-300 relative shrink-0 cursor-pointer ${
                                            telegramOnlyMissing ? 'bg-cyan-500 shadow-[0_0_12px_rgba(6,182,212,0.4)]' : 'bg-white/10'
                                        }`}
                                        title={telegramOnlyMissing ? 'Desactivar filtro' : 'Activar filtro'}
                                    >
                                        <div className={`h-4 w-4 rounded-full bg-white transition-all duration-300 absolute top-1 ${
                                            telegramOnlyMissing ? 'left-7' : 'left-1'
                                        }`} />
                                    </button>
                                </div>
                            </div>
                        </div>

                        <div className="text-[9px] text-cyan-400/80 font-bold uppercase tracking-wider flex items-center gap-1.5 pt-2 border-t border-white/5">
                            <Check className="h-3 w-3" />
                            <span>Sincronizado con el bot /alertas de Telegram</span>
                        </div>
                    </div>
                    )}

                    {/* Compartir Santuario (Public Showcase) */}
                    <div className="glass border border-brand-primary/30 p-6 rounded-3xl space-y-4 bg-brand-primary/5 flex flex-col justify-between">
                        <div className="space-y-4">
                            <div className="flex items-center gap-3 text-brand-primary font-bold uppercase tracking-widest text-xs mb-2">
                                <Globe className="h-4 w-4" />
                                Compartir Santuario (Público)
                            </div>
                            <p className="text-[10px] text-white/65 font-bold uppercase leading-tight">
                                Permite que cualquier persona vea tu colección de figuras sin necesidad de registrarse. Se ocultarán todos tus datos financieros.
                            </p>

                            <div className="flex items-center justify-between p-3 bg-white/5 rounded-xl">
                                <span id="public-showcase-label" className="text-xs text-white/70">Santuario Público</span>
                                <button
                                    onClick={handleToggleShowcase}
                                    role="switch"
                                    aria-checked={!!userSettings?.is_public_showcase}
                                    aria-labelledby="public-showcase-label"
                                    className={`relative h-5 w-10 rounded-full transition-all cursor-pointer ${userSettings?.is_public_showcase ? 'bg-brand-primary' : 'bg-white/10'}`}
                                >
                                    <div className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${userSettings?.is_public_showcase ? 'right-0.5' : 'left-0.5'}`} />
                                </button>
                            </div>

                            {userSettings?.is_public_showcase && (
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                    <button
                                        onClick={handleCopyShowcaseLink}
                                        className="w-full bg-brand-primary/10 hover:bg-brand-primary text-brand-primary hover:text-white border border-brand-primary/25 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 cursor-pointer"
                                    >
                                        <Repeat className="h-3 w-3 animate-pulse text-brand-primary" />
                                        Copiar Enlace
                                    </button>
                                    <a
                                        href={`/santuario/${userSettings.username}`}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="w-full bg-white/5 hover:bg-white/10 text-white/80 hover:text-white border border-white/10 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 cursor-pointer"
                                        title="Abrir en pestaña nueva para verificar la vista externa"
                                    >
                                        <ExternalLink className="h-3 w-3 text-brand-primary" />
                                        Ver Santuario
                                    </a>
                                </div>
                            )}
                        </div>

                        {/* Collapsible Showcase Guide Section */}
                        <div className="w-full border-t border-white/5 pt-3">
                            <button
                                type="button"
                                onClick={() => setShowShowcaseGuide(!showShowcaseGuide)}
                                className="w-full flex items-center justify-between px-3 py-2 bg-white/5 hover:bg-white/10 rounded-xl transition-all border border-white/5 group"
                            >
                                <span className="text-[9px] font-black text-white/80 uppercase tracking-widest flex items-center gap-1.5">
                                    📋 ¿Cómo funciona el Santuario Público?
                                </span>
                                <ChevronDown className={`h-3 w-3 text-white/50 group-hover:text-white transition-transform duration-300 ${showShowcaseGuide ? 'rotate-180' : ''}`} />
                            </button>

                            {showShowcaseGuide && (
                                <div className="mt-2 p-3 bg-white/[0.02] border border-white/5 rounded-xl text-[9px] text-white/60 space-y-2.5 leading-relaxed">
                                    <div>
                                        <h4 className="font-black text-white uppercase tracking-wider mb-1">1. Enlace Compartible</h4>
                                        <p className="text-[8px] leading-normal text-white/70">
                                            Cualquier persona a la que le envíes el link podrá ver tu colección en tiempo real, sin necesidad de tener cuenta ni registrarse.
                                        </p>
                                    </div>
                                    <div>
                                        <h4 className="font-black text-white uppercase tracking-wider mb-1">2. Privacidad de Datos</h4>
                                        <p className="text-[8px] leading-normal text-amber-500 font-bold">
                                            Se ocultan automáticamente tu inversión personal, precios de adquisición y ROI privado (mostrando únicamente la cotización media pública de mercado).
                                        </p>
                                    </div>
                                    <div>
                                        <h4 className="font-black text-white uppercase tracking-wider mb-1">3. Control de Acceso</h4>
                                        <p className="text-[8px] leading-normal text-white/70">
                                            Si desactivas el interruptor, el enlace dejará de ser accesible de inmediato para todo el mundo, mostrando una advertencia de acceso restringido.
                                        </p>
                                    </div>
                                </div>
                            )}
                        </div>
                    </div>

                    {/* Geographical Location (Oráculo Logístico) */}
                    <div className="glass border border-brand-primary/30 p-6 rounded-3xl space-y-4 bg-brand-primary/5 flex flex-col justify-between">
                        <div className="space-y-4">
                            <div className="flex items-center gap-3 text-brand-primary font-bold uppercase tracking-widest text-xs mb-2">
                                <Target className="h-4 w-4" />
                                Ubicación Geográfica (Oráculo)
                            </div>
                            <p className="text-[10px] text-white/65 font-bold uppercase leading-tight">
                                Define tu contexto territorial para que el Oráculo calcule envíos, aduanas e IVA de importación automáticamente.
                            </p>

                            <div className="grid grid-cols-2 gap-2">
                                {[
                                    { code: 'ES', label: 'España 🇪🇸' },
                                    { code: 'DE', label: 'Alemania 🇩🇪' },
                                    { code: 'IT', label: 'Italia 🇮🇹' },
                                    { code: 'FR', label: 'Francia 🇫🇷' },
                                    { code: 'US', label: 'USA 🇺🇸' }
                                ].map((country) => (
                                    <button
                                        key={country.code}
                                        onClick={() => handleUpdateLocation(country.code)}
                                        disabled={savingSettings}
                                        className={`flex items-center justify-between px-4 py-3 rounded-2xl border transition-all cursor-pointer ${userSettings?.location === country.code
                                            ? 'bg-brand-primary border-brand-primary text-white shadow-lg shadow-brand-primary/20'
                                            : 'bg-white/5 border-white/10 text-white/50 hover:bg-white/10 hover:text-white'
                                            }`}
                                    >
                                        <span className="text-xs font-bold">{country.label}</span>
                                        {userSettings?.location === country.code && (
                                            <CheckCircle2 className="h-4 w-4" />
                                        )}
                                    </button>
                                ))}
                            </div>
                        </div>
                        {savingSettings && (
                            <div className="flex items-center gap-2 text-[8px] font-black text-brand-primary uppercase animate-pulse justify-center pt-2">
                                <RefreshCw className="h-3 w-3 animate-spin" />
                                Sincronizando con el Núcleo...
                            </div>
                        )}
                    </div>
                </div>
            </div>

            {/* SECCIÓN 2: RENDIMIENTO & ALMACENAMIENTO */}
            <div className="space-y-4">
                <div className="flex items-center gap-2 px-1">
                    <span className="h-1.5 w-1.5 rounded-full bg-brand-primary"></span>
                    <h3 className="text-xs font-black uppercase tracking-[0.2em] text-white/60">
                        {isAdmin ? 'Rendimiento, Caché & Servidor' : 'Rendimiento & Caché Local'}
                    </h3>
                </div>

                <div className={`grid grid-cols-1 md:grid-cols-2 ${isAdmin ? 'lg:grid-cols-3' : 'lg:grid-cols-2'} gap-6`}>
                    {/* Local Image Cache */}
                    <div className="glass border border-brand-primary/30 p-6 rounded-3xl space-y-4 bg-brand-primary/5">
                        <div className="flex items-center gap-3 text-brand-primary font-bold uppercase tracking-widest text-xs mb-2">
                            <Download className="h-4 w-4" />
                            Caché de Imágenes Local
                        </div>
                        <div className="space-y-4">
                            <p className="text-[10px] text-white/65 font-bold uppercase leading-tight">
                                Permite almacenar y cargar las imágenes de tus figuras directamente desde el almacenamiento interno del navegador para navegación instantánea y modo offline.
                            </p>
                            {/* Origen de Imágenes Selection */}
                            <div className="space-y-2 p-3 bg-white/5 rounded-xl border border-white/5">
                                <div className="flex items-center justify-between">
                                    <span className="text-xs text-white/70 flex items-center gap-1.5">
                                        <Globe className="h-3.5 w-3.5" />
                                        Origen de Imágenes
                                    </span>
                                </div>
                                <div className="grid grid-cols-2 gap-1 pt-1">
                                    {(['supabase', 'local_cache'] as const).map((src) => {
                                        const isActive = (localStorage.getItem('image_source') || 'supabase') === src;
                                        const label = src === 'supabase' ? 'Nube' : 'Caché';
                                        return (
                                            <button
                                                key={src}
                                                onClick={() => {
                                                    localStorage.setItem('image_source', src);
                                                    localStorage.setItem('use_local_images', src !== 'supabase' ? 'true' : 'false');
                                                    setLocalImagesEnabled(src !== 'supabase');
                                                    window.dispatchEvent(new Event('storage'));
                                                    fetchData();
                                                }}
                                                className={`py-1.5 rounded-lg text-[9px] font-black uppercase tracking-wider transition-all cursor-pointer ${
                                                    isActive
                                                        ? 'bg-brand-primary text-white shadow-lg'
                                                        : 'bg-white/5 hover:bg-white/10 text-white/60 hover:text-white'
                                                }`}
                                            >
                                                {label}
                                            </button>
                                        );
                                    })}
                                </div>
                            </div>

                            {/* Download Controls */}
                            <div className="space-y-2 pt-2 border-t border-white/5">
                                {downloadStatus.active ? (
                                    <div className="space-y-2">
                                        <div className="flex justify-between text-[10px] font-black uppercase text-white/60">
                                            <span>
                                                Descargando a caché...
                                                {downloadStatus.pass && downloadStatus.pass > 1 && (
                                                    <span className="text-amber-400 font-bold ml-1">
                                                        (Pase {downloadStatus.pass}/{downloadStatus.maxPasses} - Reintentando {downloadStatus.errors} fallidas)
                                                    </span>
                                                )}
                                            </span>
                                            <span>{downloadStatus.current} / {downloadStatus.total}</span>
                                        </div>
                                        <div className="h-1.5 w-full bg-white/5 rounded-full overflow-hidden">
                                            <div
                                                className="h-full bg-brand-primary transition-all duration-300"
                                                style={{ width: `${downloadStatus.total > 0 ? (downloadStatus.current / downloadStatus.total) * 100 : 0}%` }}
                                            />
                                        </div>
                                        {downloadStatus.errors > 0 && (
                                            <p className="text-[8px] text-red-400 font-bold uppercase">
                                                Errores en proceso: {downloadStatus.errors}
                                            </p>
                                        )}
                                        <button
                                            onClick={handleCancelDownload}
                                            className="w-full bg-red-500/10 hover:bg-red-500 text-red-500 hover:text-white border border-red-500/20 py-2 rounded-xl text-[9px] font-black uppercase tracking-widest transition-all cursor-pointer"
                                        >
                                            Cancelar Descarga
                                        </button>
                                    </div>
                                ) : (
                                    <div className="space-y-2">
                                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                            <button
                                                onClick={() => handleTriggerDownload(false)}
                                                className="w-full bg-brand-primary/15 hover:bg-brand-primary text-brand-primary hover:text-white border border-brand-primary/30 py-2.5 rounded-xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-1.5 cursor-pointer"
                                                title="Descarga únicamente las imágenes que aún no existen en la caché local"
                                            >
                                                <Download className="h-3 w-3" />
                                                Descargar Faltantes
                                            </button>
                                            <button
                                                onClick={() => handleTriggerDownload(true)}
                                                className="w-full bg-amber-500/15 hover:bg-amber-500 text-amber-400 hover:text-black border border-amber-500/30 py-2.5 rounded-xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-1.5 cursor-pointer"
                                                title="Borra la caché local antigua e importa de nuevo todas las imágenes desde el servidor con reintentos automáticos"
                                            >
                                                <RefreshCw className="h-3 w-3" />
                                                Actualizar Caché
                                            </button>
                                        </div>

                                        {downloadStatus.failedItems && downloadStatus.failedItems.length > 0 && (
                                            <button
                                                onClick={() => setShowErrorLogModal(true)}
                                                className="w-full bg-red-500/15 hover:bg-red-500 text-red-400 hover:text-white border border-red-500/30 py-2.5 rounded-xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 cursor-pointer"
                                            >
                                                <AlertCircle className="h-3.5 w-3.5" />
                                                Ver Informe de Errores ({downloadStatus.failedItems.length} falladas)
                                            </button>
                                        )}

                                        {isAdmin && (
                                            <button
                                                onClick={() => downloadImagesZip()}
                                                className="w-full bg-emerald-500/15 hover:bg-emerald-500 text-emerald-400 hover:text-white border border-emerald-500/30 py-2.5 rounded-xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 cursor-pointer"
                                            >
                                                <Package className="h-3 w-3" />
                                                Descargar ZIP de imágenes WebP
                                            </button>
                                        )}
                                        <div className="text-[9px] font-bold text-white/40 uppercase text-center mt-1">
                                            Imágenes en la caché del navegador: <span className="text-brand-primary">{cachedImagesCount}</span>
                                            {cacheStorageSize && (
                                                <span className="text-white/60 ml-1">({cacheStorageSize})</span>
                                            )}
                                        </div>
                                        <div className="mt-3 p-3 rounded-2xl bg-white/[0.01] border border-white/[0.03] space-y-2">
                                            <span className="text-[8px] font-black uppercase tracking-widest text-white/40 block">Jerarquía de Resolución Resiliente:</span>
                                            <div className="space-y-1 text-[8px] uppercase font-bold text-white/50">
                                                <div className="flex items-center gap-1.5">
                                                    <span className="h-1.5 w-1.5 rounded-full bg-brand-primary shrink-0"></span>
                                                    <span>1. Supabase CDN (Nube / Principal por defecto)</span>
                                                </div>
                                                <div className="flex items-center gap-1.5">
                                                    <span className="h-1.5 w-1.5 rounded-full bg-amber-500 shrink-0"></span>
                                                    <span>2. Caché del Navegador (Caché local si está activa)</span>
                                                </div>
                                                <div className="flex items-center gap-1.5">
                                                    <span className="h-1.5 w-1.5 rounded-full bg-green-500 shrink-0"></span>
                                                    <span>3. Servidor de Estáticos local (Bypass automático/Offline)</span>
                                                </div>
                                            </div>
                                        </div>
                                    </div>
                                )}
                            </div>
                        </div>
                    </div>

                    {/* Rendimiento e Inteligencia Visual */}
                    <div className="glass border border-white/10 p-6 rounded-3xl space-y-4 bg-white/5 flex flex-col justify-between" data-render={forceRender}>
                        <div className="space-y-4">
                            <div className="flex items-center gap-3 text-brand-secondary font-bold uppercase tracking-widest text-xs mb-2">
                                <Sparkles className="h-4 w-4" />
                                Rendimiento y Efectos Visuales
                            </div>
                            <p className="text-[10px] text-white/65 font-bold uppercase leading-tight">
                                Activa o desactiva las animaciones avanzadas y efectos 3D de las tarjetas de figuras para optimizar el rendimiento en dispositivos móviles.
                            </p>
                            <div className="flex items-center justify-between p-3 bg-white/5 rounded-xl border border-white/5">
                                <span className="text-xs text-white/70">
                                    Efectos Hover 3D e Iluminación Neón
                                </span>
                                <button
                                    type="button"
                                    onClick={() => {
                                        const current = localStorage.getItem('motu_premium_effects') !== 'false';
                                        localStorage.setItem('motu_premium_effects', current ? 'false' : 'true');
                                        window.dispatchEvent(new Event('storage'));
                                        setForceRender(prev => prev + 1);
                                    }}
                                    className={`px-4 py-1.5 rounded-lg text-[9px] font-black uppercase tracking-wider transition-all cursor-pointer ${
                                        localStorage.getItem('motu_premium_effects') !== 'false'
                                            ? 'bg-brand-secondary text-white shadow-lg'
                                            : 'bg-white/5 text-white/60 hover:text-white'
                                    }`}
                                >
                                    {localStorage.getItem('motu_premium_effects') !== 'false' ? 'Activados' : 'Clásicos'}
                                </button>
                            </div>
                        </div>
                        {onOpenAbout && (
                            <div className="pt-3 border-t border-white/5">
                                <button
                                    type="button"
                                    onClick={onOpenAbout}
                                    className="w-full px-3.5 py-2.5 rounded-xl bg-white/5 hover:bg-brand-primary/15 border border-white/10 hover:border-brand-primary/35 text-[9px] font-black uppercase tracking-widest text-white/75 hover:text-white transition-all flex items-center justify-between cursor-pointer"
                                >
                                    <span className="flex items-center gap-1.5">
                                        <Sparkles className="h-3.5 w-3.5 text-amber-400" />
                                        Acerca de &amp; Novedades
                                    </span>
                                    <span className="font-mono text-brand-primary">v{__APP_VERSION__}</span>
                                </button>
                            </div>
                        )}
                    </div>

                    {/* Parámetros Activos del Servidor (.env) */}
                    {isAdmin && (
                    <div className="glass border border-white/10 p-6 rounded-3xl space-y-4 bg-white/[0.02] relative flex flex-col justify-between">
                        <div className="space-y-4">
                            <div className="flex items-center justify-between">
                                <div className="flex items-center gap-3 text-white/80 font-bold uppercase tracking-widest text-xs">
                                    <Lock className="h-4 w-4 text-amber-400" />
                                    Parámetros del Servidor (.env)
                                </div>
                                <span className="text-[9px] font-mono px-2 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/20 text-amber-400">
                                    NÚCLEO ACTIVO
                                </span>
                            </div>

                            <p className="text-[10px] text-white/60 font-medium leading-relaxed">
                                Variables globales de scraping, umbrales financieros y centinela fijadas en la infraestructura del servidor.
                            </p>

                            <div className="grid grid-cols-2 gap-2 pt-1 text-[10px]">
                                <div className="p-3 bg-black/40 border border-white/5 rounded-2xl flex flex-col justify-between">
                                    <span className="text-white/40 uppercase font-black text-[8px]">ROI Grial Mínimo</span>
                                    <span className="font-mono font-bold text-yellow-400 text-xs mt-1">≥ 50%</span>
                                </div>
                                <div className="p-3 bg-black/40 border border-white/5 rounded-2xl flex flex-col justify-between">
                                    <span className="text-white/40 uppercase font-black text-[8px]">Umbral Grial</span>
                                    <span className="font-mono font-bold text-yellow-400 text-xs mt-1">≥ 150 €</span>
                                </div>
                                <div className="p-3 bg-black/40 border border-white/5 rounded-2xl flex flex-col justify-between">
                                    <span className="text-white/40 uppercase font-black text-[8px]">Delay Scrapers</span>
                                    <span className="font-mono font-bold text-blue-400 text-xs mt-1">10 seg (Auto)</span>
                                </div>
                                <div className="p-3 bg-black/40 border border-white/5 rounded-2xl flex flex-col justify-between">
                                    <span className="text-white/40 uppercase font-black text-[8px]">Modo Sigilo</span>
                                    <span className="font-mono font-bold text-emerald-400 text-xs mt-1 flex items-center gap-1">
                                        <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                                        Playwright Stealth
                                    </span>
                                </div>
                                <div className="col-span-2 p-3 bg-black/40 border border-white/5 rounded-2xl flex items-center justify-between">
                                    <div className="space-y-0.5">
                                        <span className="text-white/40 uppercase font-black text-[8px] block">Vigilancia Sentinel</span>
                                        <span className="text-[10px] text-white/70 font-medium">Umbral caída de precio</span>
                                    </div>
                                    <span className="font-mono font-bold text-orange-400 text-xs">15%</span>
                                </div>
                            </div>
                        </div>
                    </div>
                    )}
                </div>
            </div>

            {/* SECCIÓN 3: INFRAESTRUCTURA & BÓVEDA (SHIELD LAYER 2) */}
            {isAdmin && (
                <div className="space-y-4">
                    <div className="flex items-center justify-between px-1">
                        <div className="flex items-center gap-2">
                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400"></span>
                            <h3 className="text-xs font-black uppercase tracking-[0.2em] text-white/60">
                                Infraestructura & Bóveda Digital (Shield Layer 2)
                            </h3>
                        </div>
                        <span className="text-[8px] font-mono px-2 py-0.5 rounded-full bg-blue-900/30 text-blue-400 border border-blue-800/50">
                            ADMIN EXCLUSIVE
                        </span>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
                        {/* --- SHIELD ARCHITECTURE: SSL CERTIFICATES --- */}
                        <div className={`glass border p-6 rounded-3xl group transition-all flex flex-col justify-between ${
                            sslStatus?.status === 'EXPIRED'
                                ? 'border-red-500/50 bg-red-500/5 shadow-lg shadow-red-500/10'
                                : sslStatus?.status === 'EXPIRING_SOON'
                                ? 'border-amber-500/40 bg-amber-500/5'
                                : 'border-white/10 hover:bg-white/5'
                        }`}>
                            <div className="space-y-4">
                                <div className="flex items-start justify-between">
                                    <div className="flex items-center gap-4">
                                        <div className={`p-3 rounded-lg transition-all ${
                                            sslStatus?.status === 'EXPIRED'
                                                ? 'bg-red-500/20 text-red-400'
                                                : sslStatus?.status === 'EXPIRING_SOON'
                                                ? 'bg-amber-500/20 text-amber-400'
                                                : 'bg-emerald-500/10 group-hover:bg-emerald-500/20 text-emerald-400'
                                        }`}>
                                            <ShieldCheck className="h-5 w-5" />
                                        </div>
                                        <div>
                                            <h4 className="text-white font-bold text-sm">Let's Encrypt / HTTPS</h4>
                                            <p className="text-[10px] text-white/60 font-mono">{sslStatus?.domain || 'oraculo-eternia.duckdns.org'}</p>
                                        </div>
                                    </div>
                                    <div className="flex flex-col items-end">
                                        {sslStatus?.status === 'ACTIVE' && (
                                            <span className="text-[8px] font-black text-emerald-400 uppercase tracking-widest bg-emerald-500/10 px-2 py-0.5 rounded border border-emerald-500/20 flex items-center gap-1">
                                                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                                                Válido ({sslStatus.days_remaining}d)
                                            </span>
                                        )}
                                        {sslStatus?.status === 'EXPIRING_SOON' && (
                                            <span className="text-[8px] font-black text-amber-400 uppercase tracking-widest bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/20 flex items-center gap-1">
                                                <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-ping"></span>
                                                Renovar ({sslStatus.days_remaining}d)
                                            </span>
                                        )}
                                        {sslStatus?.status === 'EXPIRED' && (
                                            <span className="text-[8px] font-black text-red-400 uppercase tracking-widest bg-red-500/20 px-2 py-0.5 rounded border border-red-500/30 flex items-center gap-1">
                                                <span className="h-1.5 w-1.5 rounded-full bg-red-500 animate-ping"></span>
                                                CADUCADO ({Math.abs(sslStatus.days_remaining)}d)
                                            </span>
                                        )}
                                        {(!sslStatus || sslStatus.status === 'UNKNOWN') && (
                                            <span className="text-[8px] font-black text-white/40 uppercase tracking-widest bg-white/5 px-2 py-0.5 rounded">
                                                {loadingSSL ? 'Verificando...' : 'Diagnóstico'}
                                            </span>
                                        )}
                                    </div>
                                </div>

                                {sslStatus?.status === 'EXPIRED' && (
                                    <div className="mb-4 p-3 bg-red-500/10 border border-red-500/30 rounded-2xl flex items-start gap-2.5">
                                        <AlertCircle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" />
                                        <p className="text-[10px] text-red-300 font-bold uppercase leading-relaxed">
                                            Certificado caducado. La web puede mostrar advertencias de seguridad en el navegador. Pulsa Forzar Renovación para actualizar.
                                        </p>
                                    </div>
                                )}

                                <div className="space-y-2 p-3 rounded-2xl bg-white/[0.02] border border-white/5 text-[10px]">
                                    <div className="flex justify-between items-center text-white/70">
                                        <span className="text-white/40 uppercase font-black text-[8px]">Última Renovación:</span>
                                        <span className="font-mono text-white/90">
                                            {sslStatus?.valid_from ? new Date(sslStatus.valid_from).toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit', year: 'numeric' }) : 'N/D'}
                                        </span>
                                    </div>
                                    <div className="flex justify-between items-center text-white/70">
                                        <span className="text-white/40 uppercase font-black text-[8px]">Límite de Expiración:</span>
                                        <span className={`font-mono font-bold ${sslStatus?.status === 'EXPIRED' ? 'text-red-400' : 'text-white/90'}`}>
                                            {sslStatus?.valid_until ? new Date(sslStatus.valid_until).toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit', year: 'numeric' }) : 'N/D'}
                                        </span>
                                    </div>
                                    <div className="flex justify-between items-center text-white/70 pt-1 border-t border-white/5">
                                        <span className="text-white/40 uppercase font-black text-[8px]" title="La aplicación intenta renovar automáticamente 1-2 semanas antes de expirar">Próxima Renovación Estimada:</span>
                                        <span className="font-mono text-amber-400 font-bold">
                                            {sslStatus?.next_renewal_recommended ? new Date(sslStatus.next_renewal_recommended).toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit', year: 'numeric' }) : 'N/D'}
                                        </span>
                                    </div>
                                    <div className="flex justify-between items-center text-white/70">
                                        <span className="text-white/40 uppercase font-black text-[8px]">Emisor:</span>
                                        <span className="text-[9px] text-white/60 truncate max-w-[180px]">{sslStatus?.issuer || "Let's Encrypt"}</span>
                                    </div>
                                </div>
                            </div>

                            <div className="space-y-2 pt-3">
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                    <button
                                        onClick={handleRenewSSL}
                                        disabled={renewingSSL}
                                        className={`w-full bg-emerald-500/15 hover:bg-emerald-500 text-emerald-400 hover:text-white border border-emerald-500/30 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 shadow-lg shadow-emerald-500/0 hover:shadow-emerald-500/20 cursor-pointer ${renewingSSL ? 'opacity-50 cursor-not-allowed' : ''}`}
                                    >
                                        <RefreshCw className={`h-3 w-3 ${renewingSSL ? 'animate-spin' : ''}`} />
                                        {renewingSSL ? 'Renovando...' : '🔄 Forzar Renovación'}
                                    </button>
                                    <button
                                        onClick={loadSSL}
                                        disabled={loadingSSL}
                                        className="w-full bg-white/5 hover:bg-white/10 text-white/80 hover:text-white border border-white/10 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-1.5 cursor-pointer"
                                        title="Consulta en tiempo real la validez del certificado en disco y el socket TLS"
                                    >
                                        <ShieldCheck className={`h-3 w-3 ${loadingSSL ? 'animate-spin' : ''}`} />
                                        {loadingSSL ? 'Chequeando...' : '🔍 En Vivo'}
                                    </button>
                                </div>

                                <button
                                    onClick={handleOpenSSLModal}
                                    className="w-full bg-blue-500/10 hover:bg-blue-500/20 text-blue-400 border border-blue-500/20 px-3 py-2 rounded-xl text-[8px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-1.5 cursor-pointer"
                                    title="Ver informe técnico de la última comprobación o renovación"
                                >
                                    <Copy className="h-3 w-3" />
                                    📋 Ver Registro y Diagnóstico SSL
                                </button>
                            </div>
                        </div>

                        {/* --- DATABASE MAINTENANCE: FINOPS --- */}
                        <div className="glass border border-white/10 p-6 rounded-3xl group hover:bg-white/5 transition-all flex flex-col justify-between">
                            <div className="space-y-4">
                                <div className="flex items-start justify-between">
                                    <div className="flex items-center gap-4">
                                        <div className="bg-brand-primary/10 p-3 rounded-lg group-hover:bg-brand-primary/20 transition-all">
                                            <Database className="h-5 w-5 text-brand-primary" />
                                        </div>
                                        <div>
                                            <h4 className="text-white font-bold text-sm">Purificación FinOps</h4>
                                            <p className="text-[10px] text-white/60 font-mono">Optimización de Supabase</p>
                                        </div>
                                    </div>
                                    <div className="flex flex-col items-end">
                                        <span className="text-[8px] font-black text-brand-primary uppercase tracking-widest bg-brand-primary/10 px-2 py-0.5 rounded">FinOps Layer 1</span>
                                    </div>
                                </div>
                                <p className="text-[11px] text-white/50 leading-relaxed">
                                    Compacta el historial de precios en resúmenes mensuales y purga registros y logs redundantes de la nube.
                                </p>
                                <div className="p-3 rounded-2xl bg-white/[0.02] border border-white/5 text-[9px] text-white/60 space-y-1">
                                    <div className="text-white/40 uppercase font-black text-[8px]">Última purificación:</div>
                                    <div className="font-mono text-brand-primary font-bold">{formatLastRun(lastFinopsMaintenance)}</div>
                                </div>
                            </div>
                            <div className="pt-4">
                                <button
                                    onClick={handleRunMaintenanceWithTelemetry}
                                    disabled={runningMaintenance}
                                    className={`w-full bg-brand-primary/10 hover:bg-brand-primary text-brand-primary hover:text-white border border-brand-primary/20 px-4 py-2.5 rounded-2xl text-[10px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 shadow-lg shadow-brand-primary/0 hover:shadow-brand-primary/20 cursor-pointer ${runningMaintenance ? 'opacity-50 cursor-not-allowed' : ''}`}
                                >
                                    <RefreshCw className={`h-3 w-3 ${runningMaintenance ? 'animate-spin' : ''}`} />
                                    {runningMaintenance ? 'Purificando...' : '🧹 Limpieza y Compactación'}
                                </button>
                            </div>
                        </div>

                        {/* --- SHIELD ARCHITECTURE: EXCEL BRIDGE --- */}
                        <div className="glass border border-white/10 p-6 rounded-3xl group hover:bg-white/5 transition-all flex flex-col justify-between">
                            <div className="space-y-4">
                                <div className="flex items-start justify-between">
                                    <div className="flex items-center gap-4">
                                        <div className="bg-green-500/10 p-3 rounded-lg group-hover:bg-green-500/20 transition-all">
                                            <FileSpreadsheet className="h-5 w-5 text-green-400" />
                                        </div>
                                        <div>
                                            <h4 className="text-white font-bold text-sm">Excel Bridge</h4>
                                            <p className="text-[10px] text-white/60 font-mono">Sincronización {user?.username || 'David'} MOTU</p>
                                        </div>
                                    </div>
                                    <div className="flex flex-col items-end">
                                        <span className="text-[8px] font-black text-green-400 uppercase tracking-widest bg-green-500/10 px-2 py-0.5 rounded">Shield Layer 2</span>
                                    </div>
                                </div>
                                <p className="text-[11px] text-white/50 leading-relaxed">
                                    Descarga tu lista Excel canónica directamente desde Supabase (sin duplicados) o sincroniza el archivo maestro local del servidor.
                                </p>
                                <div className="p-3 rounded-2xl bg-white/[0.02] border border-white/5 text-[9px] text-white/60 space-y-1">
                                    <div className="text-white/40 uppercase font-black text-[8px]">Última sincronización:</div>
                                    <div className="font-mono text-green-400 font-bold">{formatLastRun(lastExcelSync)}</div>
                                </div>
                            </div>
                            <div className="pt-4 space-y-2">
                                {handleDownloadPersonalExcel && (
                                    <div className="space-y-2">
                                        {setIncludePersonalExcel && (
                                            <label
                                                className="flex items-start gap-2 px-3 py-2 rounded-xl bg-white/[0.03] border border-white/10 hover:border-white/20 text-[10px] text-white/75 hover:text-white cursor-pointer select-none transition-colors"
                                                title="Añade columnas de tu Fortaleza (Deseado, Precio Compra (EUR), Fecha Compra, Estado, Grading y Notas) al Excel descargado"
                                            >
                                                <input
                                                    type="checkbox"
                                                    checked={Boolean(includePersonalExcel)}
                                                    onChange={(e) => setIncludePersonalExcel(e.target.checked)}
                                                    className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded border-white/20 bg-black/40 accent-brand-primary cursor-pointer"
                                                />
                                                <span className="leading-snug">
                                                    Incluir columnas personales (precio y fecha de compra, estado, grading, notas)
                                                </span>
                                            </label>
                                        )}
                                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                            <button
                                                type="button"
                                                onClick={() => handleDownloadPersonalExcel(false)}
                                                disabled={Boolean(exportingExcelKey)}
                                                title={`Descargar lista Excel Origins de ${user?.username || 'David'}`}
                                                className={`w-full bg-emerald-500/15 hover:bg-emerald-500 text-emerald-300 hover:text-white border border-emerald-500/30 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-wider transition-all flex items-center justify-center gap-1.5 cursor-pointer ${exportingExcelKey ? 'opacity-50 cursor-wait' : ''}`}
                                            >
                                                {exportingExcelKey === `modern-${user?.id ?? 2}` ? (
                                                    <RefreshCw className="h-3 w-3 animate-spin" />
                                                ) : (
                                                    <Download className="h-3 w-3" />
                                                )}
                                                <span>Excel Origins</span>
                                            </button>
                                            <button
                                                type="button"
                                                onClick={() => handleDownloadPersonalExcel(true)}
                                                disabled={Boolean(exportingExcelKey)}
                                                title={`Descargar lista Excel Vintage de ${user?.username || 'David'}`}
                                                className={`group w-full bg-amber-500/15 hover:bg-amber-500 text-amber-300 hover:text-black border border-amber-500/30 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-wider transition-all flex items-center justify-center gap-1.5 cursor-pointer ${exportingExcelKey ? 'opacity-50 cursor-wait' : ''}`}
                                            >
                                                {exportingExcelKey === `vintage-${user?.id ?? 2}` ? (
                                                    <RefreshCw className="h-3 w-3 animate-spin" />
                                                ) : (
                                                    <Download className="h-3 w-3 text-amber-400 group-hover:text-black transition-colors" />
                                                )}
                                                <span>Excel Vintage</span>
                                            </button>
                                        </div>
                                    </div>
                                )}
                                <button
                                    onClick={handleSyncExcelWithTelemetry}
                                    disabled={syncingExcel}
                                    className={`w-full bg-green-500/10 hover:bg-green-500 text-green-400 hover:text-white border border-green-500/20 px-4 py-2.5 rounded-2xl text-[10px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 shadow-lg shadow-green-500/0 hover:shadow-green-500/20 cursor-pointer ${syncingExcel ? 'opacity-50 cursor-not-allowed' : ''}`}
                                >
                                    <RefreshCw className={`h-3 w-3 ${syncingExcel ? 'animate-spin' : ''}`} />
                                    {syncingExcel ? 'Sincronizando...' : '📊 Sincronizar Excel Servidor'}
                                </button>
                            </div>
                        </div>

                        {/* --- CALIBRACIÓN DE ANIMACIONES Y PANTALLA DE CARGA --- */}
                        <div className="glass border border-purple-500/20 p-6 rounded-3xl space-y-4 bg-purple-500/[0.02] flex flex-col justify-between">
                            <div className="space-y-4">
                                <div className="flex items-center justify-between">
                                    <div className="flex items-center gap-3 text-purple-400 font-bold uppercase tracking-widest text-xs">
                                        <Zap className="h-4 w-4" />
                                        Calibrador de Animaciones
                                    </div>
                                    <span className="text-[9px] font-mono px-2 py-0.5 rounded-full bg-purple-500/10 border border-purple-500/20 text-purple-300">
                                        PANTALLA DE CARGA
                                    </span>
                                </div>
                                <p className="text-[10px] text-white/65 font-bold uppercase leading-tight">
                                    Calibra la posición exacta de los haces de luz sobre el báculo de Skeletor o la espada de He-Man en el loader de inicio.
                                </p>
                            </div>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-2">
                                <button
                                    onClick={() => setShowModernCalibrator(true)}
                                    className="bg-purple-500/10 hover:bg-purple-500 text-purple-400 hover:text-black border border-purple-500/25 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 cursor-pointer shadow-lg shadow-purple-500/0 hover:shadow-purple-500/20"
                                >
                                    <Settings className="h-3.5 w-3.5" />
                                    Báculo Skeletor
                                </button>
                                <button
                                    onClick={() => setShowCalibrator(true)}
                                    className="bg-amber-500/10 hover:bg-amber-500 text-amber-400 hover:text-black border border-amber-500/25 px-3 py-2.5 rounded-2xl text-[9px] font-black uppercase tracking-widest transition-all flex items-center justify-center gap-2 cursor-pointer shadow-lg shadow-amber-500/0 hover:shadow-amber-500/20"
                                >
                                    <Settings className="h-3.5 w-3.5" />
                                    Espada Vintage
                                </button>
                            </div>
                        </div>

                        {/* --- PURIFICATION (ADMIN POWER / DANGER ZONE) --- */}
                        <div className="glass border border-red-500/30 p-6 rounded-3xl space-y-4 bg-red-500/5 flex flex-col justify-between">
                            <div className="space-y-4">
                                <div className="flex items-center gap-3 text-red-500 font-bold uppercase tracking-widest text-xs mb-2">
                                    <ShieldAlert className="h-4 w-4" />
                                    Purificación del Abismo
                                </div>
                                <p className="text-[10px] text-white/65 font-bold uppercase leading-tight">
                                    Desvincula masivamente todos los items automatizados por SmartMatch. <span className="text-red-400">Acción irreversible que requiere doble autorización.</span>
                                </p>
                            </div>

                            <button
                                onClick={() => setResetStep(1)}
                                className="w-full bg-red-500/10 hover:bg-red-500/20 text-red-500 border border-red-500/30 py-4 rounded-2xl font-black uppercase tracking-widest text-xs transition-all flex items-center justify-center gap-2 cursor-pointer"
                            >
                                <Trash2 className="h-4 w-4" />
                                PUERTA DE PURIFICACIÓN
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* --- ARQUITECTURA TECNORED v2.0 & SALUD DEL SISTEMA (ADMIN EXCLUSIVE) --- */}
            {isAdmin && (
                <>
                    <div className="glass border border-cyan-500/25 p-6 rounded-3xl flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 bg-cyan-500/[0.02]">
                        <div className="space-y-1.5">
                            <div className="flex items-center gap-2.5 text-cyan-400 font-black uppercase tracking-widest text-xs">
                                <Globe className="h-4 w-4" />
                                <span>Grafo Topológico TecnoRed v2.0 & Salud en Vivo</span>
                                <span className="text-[9px] font-mono px-2 py-0.5 rounded-full bg-cyan-500/10 border border-cyan-500/25 text-cyan-300">
                                    CANVAS 2D · 60 FPS
                                </span>
                            </div>
                            <p className="text-[10px] text-white/65 font-bold uppercase leading-relaxed max-w-2xl">
                                Explora las 9 tecnologías nucleares del Oráculo (React 19, FastAPI, Supabase, Motor REA/CDP, SmartMatcher), sus protocolos e interconexiones y las rutas de flujo paso a paso.
                            </p>
                        </div>
                        <button
                            onClick={() => (onOpenTechStack ? onOpenTechStack() : setShowTechStack(true))}
                            className="shrink-0 bg-cyan-500/15 hover:bg-cyan-500 text-cyan-300 hover:text-black border border-cyan-500/35 px-4 py-3 rounded-2xl text-[10px] font-black uppercase tracking-widest transition-all flex items-center gap-2 cursor-pointer shadow-lg shadow-cyan-500/0 hover:shadow-cyan-500/25"
                        >
                            <Sparkles className="h-4 w-4" />
                            Abrir Mapa TecnoRed
                        </button>
                    </div>

                    {showTechStack && (
                        <Suspense fallback={null}>
                            <AppArchitectureGraph onClose={() => setShowTechStack(false)} />
                        </Suspense>
                    )}
                </>
            )}

            {/* Error Log Modal */}
            {showErrorLogModal && downloadStatus.failedItems && downloadStatus.failedItems.length > 0 && (
                <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-md animate-fade-in">
                    <div
                        ref={errorLogModalRef}
                        role="dialog"
                        aria-modal="true"
                        aria-label="Informe de Errores de Descarga"
                        tabIndex={-1}
                        className="bg-[#12141a] border border-white/10 rounded-3xl p-6 max-w-2xl w-full max-h-[85vh] flex flex-col space-y-4 shadow-2xl outline-none"
                    >
                        <div className="flex justify-between items-center pb-3 border-b border-white/10">
                            <div className="flex items-center gap-2 text-red-400 font-black uppercase text-sm">
                                <AlertCircle className="h-5 w-5" />
                                <span>Informe de Errores de Descarga ({downloadStatus.failedItems.length} Imágenes)</span>
                            </div>
                            <button
                                onClick={() => setShowErrorLogModal(false)}
                                aria-label="Cerrar informe de errores"
                                className="p-1 rounded-xl bg-white/5 hover:bg-white/10 text-white/60 hover:text-white transition-all"
                            >
                                <X className="h-5 w-5" />
                            </button>
                        </div>

                        <p className="text-[10px] text-white/60 font-bold uppercase leading-relaxed">
                            Las siguientes reliquias no se pudieron guardar en la caché local tras 3 pases de reintento. Puedes copiar este registro o pulsar <span className="text-amber-400">Reintentar Fallidos</span>.
                        </p>

                        <div className="flex-1 overflow-y-auto space-y-2 pr-1 custom-scrollbar">
                            {downloadStatus.failedItems.map((item) => (
                                <div key={item.id} className="p-3 bg-white/[0.02] border border-white/5 rounded-2xl flex flex-col sm:flex-row justify-between items-start sm:items-center gap-2">
                                    <div className="space-y-0.5">
                                        <div className="flex items-center gap-2">
                                            <span className="px-2 py-0.5 rounded-md bg-white/10 text-[9px] font-mono font-bold text-brand-primary">ID #{item.id}</span>
                                            <span className="text-[11px] font-bold text-white uppercase">{item.name}</span>
                                        </div>
                                        <div className="text-[9px] text-red-400 font-mono flex items-center gap-1">
                                            <span>Motivo:</span>
                                            <span className="truncate max-w-md">{item.reason}</span>
                                        </div>
                                    </div>
                                </div>
                            ))}
                        </div>

                        <div className="pt-3 border-t border-white/10 flex flex-col sm:flex-row gap-2 justify-end">
                            <button
                                onClick={handleCopyErrorLog}
                                className="px-4 py-2.5 rounded-xl bg-white/5 hover:bg-white/10 text-white border border-white/10 text-[10px] font-black uppercase tracking-wider flex items-center justify-center gap-2 transition-all"
                            >
                                {copiedLog ? <Check className="h-4 w-4 text-emerald-400" /> : <Copy className="h-4 w-4" />}
                                {copiedLog ? '¡Copiado!' : 'Copiar Log de Errores'}
                            </button>
                            <button
                                onClick={() => {
                                    setShowErrorLogModal(false);
                                    handleTriggerDownload(true);
                                }}
                                className="px-4 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-400 text-black font-black uppercase text-[10px] tracking-wider flex items-center justify-center gap-2 transition-all cursor-pointer"
                            >
                                <RefreshCw className="h-4 w-4" />
                                Reintentar Fallidos ({downloadStatus.failedItems.length})
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* SSL Diagnosis & Renewal Log Modal */}
            {showSSLModal && sslModalData && (
                <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-md animate-fade-in">
                    <div
                        ref={sslModalRef}
                        role="dialog"
                        aria-modal="true"
                        aria-label="Diagnóstico de Certificados SSL"
                        tabIndex={-1}
                        className={`bg-[#12141a] border rounded-3xl p-6 max-w-2xl w-full max-h-[85vh] flex flex-col space-y-4 shadow-2xl outline-none ${
                        sslModalData.status === 'error'
                            ? 'border-red-500/40 shadow-red-500/10'
                            : sslModalData.status === 'success'
                            ? 'border-emerald-500/40 shadow-emerald-500/10'
                            : 'border-white/15'
                    }`}>
                        <div className="flex justify-between items-center pb-3 border-b border-white/10">
                            <div className="flex items-center gap-2.5">
                                {sslModalData.status === 'error' ? (
                                    <AlertCircle className="h-5 w-5 text-red-400" />
                                ) : sslModalData.status === 'success' ? (
                                    <ShieldCheck className="h-5 w-5 text-emerald-400" />
                                ) : sslModalData.status === 'running' ? (
                                    <RefreshCw className="h-5 w-5 text-amber-400 animate-spin" />
                                ) : (
                                    <ShieldAlert className="h-5 w-5 text-blue-400" />
                                )}
                                <span className={`font-black uppercase text-sm ${
                                    sslModalData.status === 'error' ? 'text-red-400' : sslModalData.status === 'success' ? 'text-emerald-400' : 'text-white'
                                }`}>
                                    {sslModalData.title}
                                </span>
                            </div>
                            <button
                                onClick={() => setShowSSLModal(false)}
                                className="p-1 rounded-xl bg-white/5 hover:bg-white/10 text-white/60 hover:text-white transition-all"
                            >
                                <X className="h-5 w-5" />
                            </button>
                        </div>

                        <div className="flex items-center justify-between text-[10px] text-white/60 font-mono">
                            <span>Estado: <b className="uppercase">{sslModalData.status}</b></span>
                            <span>{sslModalData.timestamp ? new Date(sslModalData.timestamp).toLocaleString('es-ES') : ''}</span>
                        </div>

                        <p className="text-xs text-white/80 leading-relaxed font-medium">
                            {sslModalData.message}
                        </p>

                        <div className="flex-1 min-h-[160px] max-h-[300px] overflow-y-auto bg-black/70 border border-white/10 rounded-2xl p-4 custom-scrollbar">
                            <div className="flex justify-between items-center mb-2 pb-1 border-b border-white/5 text-[9px] text-white/40 uppercase font-black tracking-wider">
                                <span>Salida de Consola / Terminal</span>
                                <span>UTF-8 Monospace</span>
                            </div>
                            <pre className="text-[11px] font-mono text-emerald-300/90 whitespace-pre-wrap select-text leading-relaxed">
                                {sslModalData.details}
                            </pre>
                        </div>

                        <div className="pt-3 border-t border-white/10 flex flex-col sm:flex-row gap-2 justify-end">
                            <button
                                onClick={handleCopySSLLog}
                                className="px-4 py-2.5 rounded-xl bg-white/10 hover:bg-white/20 text-white border border-white/15 text-[10px] font-black uppercase tracking-wider flex items-center justify-center gap-2 transition-all cursor-pointer"
                                title="Copia el informe y logs para pegarlo en el chat de soporte"
                            >
                                {copiedSSLLog ? <Check className="h-4 w-4 text-emerald-400" /> : <Copy className="h-4 w-4" />}
                                {copiedSSLLog ? '¡Copiado al Portapapeles!' : '📋 Copiar Detalles para Soporte'}
                            </button>
                            {sslModalData.status === 'error' && (
                                <button
                                    onClick={() => {
                                        handleRenewSSL();
                                    }}
                                    className="px-4 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-400 text-black font-black uppercase text-[10px] tracking-wider flex items-center justify-center gap-2 transition-all cursor-pointer"
                                >
                                    <RefreshCw className="h-4 w-4" />
                                    Reintentar Renovación
                                </button>
                            )}
                            <button
                                onClick={() => setShowSSLModal(false)}
                                className="px-4 py-2.5 rounded-xl bg-white/5 hover:bg-white/10 text-white/70 hover:text-white text-[10px] font-black uppercase tracking-wider transition-all cursor-pointer"
                            >
                                Cerrar
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </motion.div>
    );
}
