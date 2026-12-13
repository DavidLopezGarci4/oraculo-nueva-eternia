import React, { useState, useEffect, lazy, Suspense } from 'react';
import axios from 'axios';
import { Activity, Settings, Users, Package, BookOpen, Sparkles } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { resetSmartMatches, runScrapers, stopScrapers, getScraperLogs, type ScraperExecutionLog, getWallapopIpLogs, downloadWallapopIpLogs, type WallapopIpLog, runWallaManualHtml } from '../api/purgatory';
import PowerSwordLoader from '../components/ui/PowerSwordLoader';
import { getDashboardMatchStats } from '../api/dashboard';
import SystemTab from '../components/config/SystemTab';

const WallapopImporter = lazy(() => import('../components/admin/WallapopImporter'));
const WallapopNexusBridge = lazy(() => import('../components/admin/WallapopNexusBridge'));
const AddUserModal = lazy(() => import('../components/config/AddUserModal'));
const ResetConfirmModal = lazy(() => import('../components/config/ResetConfirmModal'));
const IpLogsModal = lazy(() => import('../components/config/IpLogsModal'));
const VintageCalibratorModal = lazy(() => import('../components/config/VintageCalibratorModal'));
const ModernCalibratorModal = lazy(() => import('../components/config/ModernCalibratorModal'));
const UsersTab = lazy(() => import('../components/config/UsersTab'));
const InventoryTab = lazy(() => import('../components/config/InventoryTab'));
const ScrapersTab = lazy(() => import('../components/config/ScrapersTab'));
const LoreTab = lazy(() => import('../components/config/LoreTab').then(m => ({ default: m.LoreTab })));
const TcgConfigTab = lazy(() => import('../components/config/TcgConfigTab'));
const AboutModal = lazy(() => import('../components/config/AboutModal'));
const AppArchitectureGraph = lazy(() => import('../components/config/AppArchitectureGraph'));

import { clearMOTURAMCache } from '../components/ui/MOTUImage';


import {
    getScrapersStatus,
    syncNexus,
    getUserSettings,
    getHeroes,
    updateHeroRole,
    resetHeroPassword,
    deleteHero,
    syncExcel,
    exportCollectionExcel,
    exportCollectionExcelVintage,
    exportCollectionSqlite,
    updateUserLocation,
    updateUserPublicShowcase,
    getSystemSwordConfigs,
    saveSystemSwordConfigs,
    runSystemMaintenance,
    type ScraperStatus,
    type Hero,
    getTemporaryProducts,
    mergeProducts,
    type TemporaryProduct,
    getDevices,
    authorizeDevice,
    deleteDevice,
    type Device,
    isUserAdmin
} from '../api/admin';

interface ConfigProps {
    user?: Hero | null;
    onUserUpdate?: () => void;
    onIdentityChange?: (targetId: number) => void;
}

const Config: React.FC<ConfigProps> = ({ user, onUserUpdate, onIdentityChange }) => {
    const consoleRef = React.useRef<HTMLDivElement>(null);
    const [activeTab, setActiveTab] = useState<'system' | 'scrapers' | 'users' | 'wallapop' | 'inventory' | 'lore' | 'tcg'>(() => {
        const saved = localStorage.getItem('motu_config_tab');
        if (saved && ['system', 'scrapers', 'users', 'wallapop', 'inventory', 'lore', 'tcg'].includes(saved)) {
            return saved as any;
        }
        return 'system';
    });

    const handleTabChange = (tab: 'system' | 'scrapers' | 'users' | 'wallapop' | 'inventory' | 'lore' | 'tcg') => {
        setActiveTab(tab);
        localStorage.setItem('motu_config_tab', tab);
    };
    const [statuses, setStatuses] = useState<ScraperStatus[]>([]);
    const [matchStats, setMatchStats] = useState<any[]>([]);
    const [syncingSensores, setSyncingSensores] = useState(false);
    const [heroes, setHeroes] = useState<any[]>([]);
    // const [duplicates, setDuplicates] = useState<any[]>([]);
    const [loading, setLoading] = useState(true);
    // const [mergingId, setMergingId] = useState<number | null>(null);
    const [syncingNexus, setSyncingNexus] = useState(false);
    const [showAddUserModal, setShowAddUserModal] = useState(false);
    const [userSettings, setUserSettings] = useState<any>(null);
    const [savingSettings, setSavingSettings] = useState(false);
    const [resetStep, setResetStep] = useState(0); // 0: idle, 1: first confirm, 2: second confirm
    const [isResetting, setIsResetting] = useState(false);
    const [selectedLog, setSelectedLog] = useState<ScraperExecutionLog | null>(null);
    const [advancedLogs, setAdvancedLogs] = useState<ScraperExecutionLog[]>([]);
    const [logFilter, setLogFilter] = useState<'all' | 'error'>('all');
    const [targetLogId, setTargetLogId] = useState<number | null>(null);
    const [copied, setCopied] = useState(false);
    const [wallaManualLoading, setWallaManualLoading] = useState(false);

    const [showIpLogsModal, setShowIpLogsModal] = useState(false);
    const [ipLogs, setIpLogs] = useState<WallapopIpLog[]>([]);
    const [loadingIpLogs, setLoadingIpLogs] = useState(false);

    const [devices, setDevices] = useState<Device[]>([]);
    const [loadingDevices, setLoadingDevices] = useState(false);

    const [, setLocalImagesEnabled] = useState(() => localStorage.getItem('use_local_images') === 'true');
    const [downloadStatus, setDownloadStatus] = useState({
        active: false,
        total: 0,
        current: 0,
        errors: 0,
        last_error: null as string | null,
        pass: 1,
        maxPasses: 3,
        failedItems: [] as Array<{ id: number; name: string; image_url?: string; reason: string }>
    });
    const [cachedImagesCount, setCachedImagesCount] = useState(0);
    const [syncingExcel, setSyncingExcel] = useState(false);
    const [runningMaintenance, setRunningMaintenance] = useState(false);
    const cancelDownloadRef = React.useRef(false);
    const [forceRender, setForceRender] = useState(0);

    useEffect(() => {
        // Lectura defensiva para TypeScript
        void forceRender;
    }, [forceRender]);

    // Vintage Sword Light Ray Calibrator States
    const [showCalibrator, setShowCalibrator] = useState(false);
    const [calibCoords, setCalibCoords] = useState({
        gX: 79.5,
        gY: 66.5,
        tX: 73.0,
        tY: 20.5
    });

    // He-Man Modern Sword Light Ray Calibrator States (Renamed visually to Skeletor)
    const [showModernCalibrator, setShowModernCalibrator] = useState(false);
    const [modernCoords, setModernCoords] = useState({
        gX: 125.0,
        gY: 175.0,
        tX: 125.0,
        tY: 10.0
    });

    // Nexo de Fusión Divina States
    const [temporaryProducts, setTemporaryProducts] = useState<TemporaryProduct[]>([]);
    const [loadingTemporary, setLoadingTemporary] = useState(false);
    const [showMergePanel, setShowMergePanel] = useState(false);
    const [mergeSource, setMergeSource] = useState<any>(null);
    const [mergeTarget, setMergeTarget] = useState<any>(null);
    const [mergeSearchQuery, setMergeSearchQuery] = useState('');
    const [mergeTargetSuggestions, setMergeTargetSuggestions] = useState<any[]>([]);
    const [searchingTarget, setSearchingTarget] = useState(false);
    const [isFusing, setIsFusing] = useState(false);
    const [freeMergeMode, setFreeMergeMode] = useState(false);
    const [freeMergeSourceQuery, setFreeMergeSourceQuery] = useState('');
    const [freeMergeSourceSuggestions, setFreeMergeSourceSuggestions] = useState<any[]>([]);

    const isAdmin = isUserAdmin(user);
    const [showShowcaseGuide, setShowShowcaseGuide] = useState(false);
    const [showAboutModal, setShowAboutModal] = useState(false);
    const [showTechStack, setShowTechStack] = useState(false);
    const [hasUnreadVersion, setHasUnreadVersion] = useState(
        () => localStorage.getItem('motu_last_seen_version') !== __APP_VERSION__
    );

    const handleOpenAbout = () => {
        localStorage.setItem('motu_last_seen_version', __APP_VERSION__);
        setHasUnreadVersion(false);
        setShowAboutModal(true);
    };

    const handleCardClick = (shop: string) => {
        localStorage.setItem('catalog_shop_filter', shop);
        window.dispatchEvent(new CustomEvent('navigate-to-catalog', { detail: { shop } }));
    };

    useEffect(() => {
        const loadConfigs = async () => {
            let loadedRemote = false;
            if (isAdmin) {
                try {
                    const configs = await getSystemSwordConfigs();
                    if (configs && Object.keys(configs).length > 0) {
                        if (configs.vintage_sword_coords) {
                            setCalibCoords(configs.vintage_sword_coords);
                        }
                        if (configs.skeletor_sword_coords) {
                            setModernCoords(configs.skeletor_sword_coords);
                        }
                        loadedRemote = true;
                    }
                } catch (e) {
                    console.error("Failed to load remote configs", e);
                }
            }

            if (!loadedRemote) {
                const storedVintage = localStorage.getItem('vintage_sword_coords');
                if (storedVintage) {
                    try { setCalibCoords(JSON.parse(storedVintage)); } catch(e){}
                }
                const storedSkeletor = localStorage.getItem('skeletor_sword_coords');
                if (storedSkeletor) {
                    try { setModernCoords(JSON.parse(storedSkeletor)); } catch(e){}
                }
            }
        };
        loadConfigs();
    }, [isAdmin]);

    const handleSaveCalib = async () => {
        localStorage.setItem('vintage_sword_coords', JSON.stringify(calibCoords));
        if (isAdmin) {
            try {
                await saveSystemSwordConfigs({
                    vintage_sword_coords: calibCoords,
                    skeletor_sword_coords: modernCoords
                });
            } catch (e) {
                console.error("Error saving global vintage coords", e);
                alert("Error al guardar en el servidor global. Se guardó localmente.");
            }
        }
        setShowCalibrator(false);
    };

    const handleResetCalib = () => {
        setCalibCoords({
            gX: 79.5,
            gY: 66.5,
            tX: 73.0,
            tY: 20.5
        });
    };

    const handleSaveModernCalib = async () => {
        localStorage.setItem('skeletor_sword_coords', JSON.stringify(modernCoords));
        if (isAdmin) {
            try {
                await saveSystemSwordConfigs({
                    vintage_sword_coords: calibCoords,
                    skeletor_sword_coords: modernCoords
                });
            } catch (e) {
                console.error("Error saving global skeletor coords", e);
                alert("Error al guardar en el servidor global. Se guardó localmente.");
            }
        }
        setShowModernCalibrator(false);
    };

    const handleResetModernCalib = () => {
        setModernCoords({
            gX: 125.0,
            gY: 175.0,
            tX: 125.0,
            tY: 10.0
        });
    };

    const handleOpenIpLogs = async () => {
        setShowIpLogsModal(true);
        setLoadingIpLogs(true);
        try {
            const data = await getWallapopIpLogs();
            setIpLogs(data);
        } catch (error) {
            console.error('Error fetching Wallapop IP logs:', error);
        } finally {
            setLoadingIpLogs(false);
        }
    };

    const handleDownloadIpLogs = async () => {
        try {
            await downloadWallapopIpLogs();
        } catch (error) {
            console.error('Error downloading Wallapop IP logs:', error);
            alert('Error al descargar los logs. Compruebe la conexión.');
        }
    };

    const updateCachedImagesCount = async () => {
        try {
            const cache = await caches.open('motu-image-cache');
            const keys = await cache.keys();
            setCachedImagesCount(keys.length);
        } catch (e) {
            console.error("Error checking cache count", e);
        }
    };
    // Download or update images directly into the browser's Cache API storage with bounded auto-retries
    const handleTriggerDownload = async (forceRefresh: boolean = false) => {
        cancelDownloadRef.current = false;
        let pass = 1;
        const MAX_PASSES = 3;

        try {
            if (forceRefresh) {
                clearMOTURAMCache();
                if (typeof window !== 'undefined' && 'caches' in window) {
                    try {
                        await caches.delete('motu-image-cache');
                    } catch (e) {
                        console.warn("Could not delete motu-image-cache", e);
                    }
                }
            }

            // 1. Fetch both non-vintage and vintage products to get their IDs
            const [modernRes, vintageRes] = await Promise.all([
                axios.get('/api/products'),
                axios.get('/api/products?is_vintage=true')
            ]);
            const allProductsMap = new Map<number, any>();
            [...modernRes.data, ...vintageRes.data].forEach((p: any) => {
                if (p.id) allProductsMap.set(p.id, p);
            });
            const totalProducts = Array.from(allProductsMap.values());
            const totalCount = totalProducts.length;

            const cache = await caches.open('motu-image-cache');

            let itemsToProcess = [...totalProducts];
            let currentFailed: Array<{ id: number; name: string; image_url?: string; reason: string }> = [];

            while (itemsToProcess.length > 0 && pass <= MAX_PASSES) {
                if (cancelDownloadRef.current) break;

                setDownloadStatus({
                    active: true,
                    total: totalCount,
                    current: totalCount - itemsToProcess.length,
                    errors: currentFailed.length,
                    last_error: currentFailed.length > 0 ? currentFailed[currentFailed.length - 1].reason : null,
                    pass,
                    maxPasses: MAX_PASSES,
                    failedItems: currentFailed
                });

                const nextFailed: Array<{ id: number; name: string; image_url?: string; reason: string }> = [];

                for (const p of itemsToProcess) {
                    if (cancelDownloadRef.current) break;

                    const cacheKey = `/api/static/images/${p.id}`;

                    try {
                        // 1. Si no es forzado y es la primera pasada, comprobar primero si ya existe en la caché local
                        if (!forceRefresh && pass === 1) {
                            const existingMatch = (await cache.match(cacheKey)) || (await cache.match(`${cacheKey}.webp`));
                            if (existingMatch) {
                                setDownloadStatus(prev => ({ ...prev, current: prev.current + 1 }));
                                continue;
                            }
                        }

                        // 2. Solicitar la imagen con jerarquía de 3 capas ultra-resiliente
                        let imgBlob: Blob | null = null;
                        const fetchUrl = (forceRefresh && pass === 1) ? `${cacheKey}?t=${Date.now()}` : cacheKey;

                        // Capa A: Petición a la API local
                        try {
                            const imgResponse = await fetch(fetchUrl);
                            if (imgResponse.ok) {
                                imgBlob = await imgResponse.blob();
                            }
                        } catch (e) {
                            // Fallback a Capa B
                        }

                        // Capa B: Petición directa a Supabase CDN por fetch
                        if (!imgBlob && p.image_url && p.image_url.startsWith('http')) {
                            try {
                                const fallbackResp = await fetch(p.image_url, { mode: 'cors' });
                                if (fallbackResp.ok) {
                                    imgBlob = await fallbackResp.blob();
                                }
                            } catch (corsErr) {
                                // Fallback a Capa C
                            }

                            // Capa C: Carga a través de elemento Image HTML y lienzo Canvas (sin restricciones CORS de fetch)
                            if (!imgBlob) {
                                try {
                                    imgBlob = await new Promise<Blob>((resolve, reject) => {
                                        const img = new Image();
                                        img.crossOrigin = 'anonymous';
                                        img.onload = () => {
                                            try {
                                                const canvas = document.createElement('canvas');
                                                canvas.width = img.naturalWidth || img.width || 300;
                                                canvas.height = img.naturalHeight || img.height || 300;
                                                const ctx = canvas.getContext('2d');
                                                if (!ctx) return reject(new Error('Canvas ctx error'));
                                                ctx.drawImage(img, 0, 0);
                                                canvas.toBlob((b) => {
                                                    if (b) resolve(b);
                                                    else reject(new Error('toBlob empty'));
                                                }, 'image/webp', 0.85);
                                            } catch (err) {
                                                reject(err);
                                            }
                                        };
                                        img.onerror = () => reject(new Error(`Error de CORS o URL inaccesible (${p.image_url || 'sin URL'})`));
                                        img.src = p.image_url;
                                    });
                                } catch (canvasErr: any) {
                                    // final error
                                }
                            }
                        }

                        if (imgBlob) {
                            const responseToCache = new Response(imgBlob, {
                                headers: { 'Content-Type': 'image/webp' }
                            });
                            await cache.put(cacheKey, responseToCache);
                        } else {
                            throw new Error(`Imagen no disponible en API local ni en CDN (${p.image_url ? p.image_url.substring(0, 50) + '...' : 'sin URL'})`);
                        }
                    } catch (err: any) {
                        const reason = err.message || String(err);
                        nextFailed.push({
                            id: p.id,
                            name: p.name || `Reliquia #${p.id}`,
                            image_url: p.image_url || '',
                            reason
                        });
                    }

                    setDownloadStatus(prev => ({ ...prev, current: prev.current + 1 }));
                }

                currentFailed = nextFailed;

                if (currentFailed.length === 0 || cancelDownloadRef.current) {
                    break;
                }

                // Preparar pase de reintento recursivo
                pass++;
                if (pass <= MAX_PASSES) {
                    itemsToProcess = totalProducts.filter(p => currentFailed.some(f => f.id === p.id));
                    await new Promise(r => setTimeout(r, 600)); // Pausa sutil entre pases
                }
            }

            const keys = await cache.keys();
            const finalSaved = keys.length;

            setDownloadStatus(prev => ({
                ...prev,
                active: false,
                pass,
                failedItems: currentFailed,
                errors: currentFailed.length
            }));

            await updateCachedImagesCount();

            if (cancelDownloadRef.current) {
                alert("Descarga en el navegador cancelada por el usuario.");
            } else if (currentFailed.length === 0) {
                alert(`¡Descarga 100% exitosa! ${finalSaved} de ${totalCount} imágenes guardadas en la caché local.`);
            } else {
                alert(`Descarga completada. ${finalSaved} de ${totalCount} imágenes guardadas. Fallaron ${currentFailed.length} imágenes tras ${pass - 1} pases de reintento (puedes consultar el informe de errores en Ajustes).`);
            }
        } catch (e: any) {
            console.error("Failed to download images to browser cache", e);
            setDownloadStatus(prev => ({ ...prev, active: false, last_error: e.message || String(e) }));
            alert("Error al iniciar la descarga de imágenes en el navegador: " + (e.message || String(e)));
        } finally {
            setDownloadStatus(prev => ({ ...prev, active: false }));
            updateCachedImagesCount();
        }
    };

    const handleCancelDownload = () => {
        cancelDownloadRef.current = true;
        setDownloadStatus(prev => ({ ...prev, active: false }));
    };

    const queryClient = useQueryClient();

    const storedUserId = parseInt(localStorage.getItem('active_user_id') || '', 10);
    const activeUserId = user?.id ?? (Number.isFinite(storedUserId) && storedUserId > 0 ? storedUserId : 2);
    const [exportingExcelKey, setExportingExcelKey] = useState<string | null>(null);
    const [includePersonalExcel, setIncludePersonalExcel] = useState<boolean>(false);

    useEffect(() => {
        if (user && !isUserAdmin(user) && activeTab !== 'system') {
            setActiveTab('system');
            localStorage.setItem('motu_config_tab', 'system');
        }
    }, [user, activeTab]);

    // Auto-scroll log console to bottom when new logs are added
    useEffect(() => {
        if (consoleRef.current) {
            consoleRef.current.scrollTop = consoleRef.current.scrollHeight;
        }
    }, [selectedLog?.logs]);

    const loadDevices = async () => {
        if (!isAdmin) return;
        setLoadingDevices(true);
        try {
            const data = await getDevices();
            setDevices(data || []);
        } catch (err) {
            console.error("Error cargando dispositivos:", err);
        } finally {
            setLoadingDevices(false);
        }
    };

    const handleAuthorizeDevice = async (deviceId: string) => {
        try {
            await authorizeDevice(deviceId);
            await loadDevices();
        } catch (err) {
            console.error("Error autorizando dispositivo:", err);
            alert("Error al autorizar el dispositivo.");
        }
    };

    const handleDeleteDevice = async (deviceId: string) => {
        try {
            await deleteDevice(deviceId);
            await loadDevices();
        } catch (err) {
            console.error("Error eliminando dispositivo:", err);
            alert("Error al revocar/eliminar el dispositivo.");
        }
    };

    const fetchData = async () => {
        try {
            // Fetch user settings for everyone; restrict admin telemetry & management calls to isAdmin
            const [s, u, al, h, ms, tempProducts, devs] = await Promise.all([
                isAdmin ? getScrapersStatus().catch((e: any) => { console.error("Scrapers error:", e); return []; }) : Promise.resolve([]),
                getUserSettings(activeUserId).catch((e: any) => { console.error("User settings error:", e); return null; }),
                isAdmin ? getScraperLogs().catch((e: any) => { console.error("Logs error:", e); return []; }) : Promise.resolve([]),
                isAdmin ? getHeroes().catch((e: any) => { console.error("Heroes list error:", e); return []; }) : Promise.resolve([]),
                isAdmin ? getDashboardMatchStats(activeUserId).catch((e: any) => { console.error("Match stats error:", e); return []; }) : Promise.resolve([]),
                isAdmin ? getTemporaryProducts().catch((e: any) => { console.error("Temp products error:", e); return []; }) : Promise.resolve([]),
                isAdmin ? getDevices().catch((e: any) => { console.error("Devices error:", e); return []; }) : Promise.resolve([])
            ]);

            setStatuses(s || []);
            if (u) setUserSettings(u);
            setAdvancedLogs(al || []);
            setHeroes(h || []);
            setMatchStats(ms || []);
            setTemporaryProducts(tempProducts || []);
            setDevices(devs || []);

            // update selected log if necessary
            if (al && al.length > 0) {
                const targetId = targetLogId;
                if (targetId) {
                    const matched = al.find((l: any) => l.id === targetId);
                    if (matched) {
                        setSelectedLog(matched);
                        if (matched.status !== 'running') {
                            setTargetLogId(null);
                        }
                    } else {
                        setSelectedLog(al[0]);
                    }
                } else if (selectedLog) {
                    const current = al.find((l: any) => l.id === selectedLog.id);
                    if (current) setSelectedLog(current);
                } else {
                    setSelectedLog(al[0]);
                }
            }
        } catch (error) {
            console.error('Error fetching admin data:', error);
        } finally {
            setLoading(false);
        }
    };

    const handleCopyLogs = () => {
        const textToCopy = [
            selectedLog?.error_message ? `ERROR CRÍTICO DETECTADO:\n${selectedLog.error_message}\n\n=== LOG COMPLETO ===\n` : '',
            selectedLog?.logs || ''
        ].join('');
        
        if (textToCopy) {
            navigator.clipboard.writeText(textToCopy);
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
        }
    };

    useEffect(() => {
        updateCachedImagesCount();
    }, [downloadStatus.active]);

    // Nexo de Fusión Divina Handlers
    const handleConfirmMerge = async () => {
        if (!mergeSource || !mergeTarget) return;
        setIsFusing(true);
        try {
            const res = await mergeProducts(mergeSource.id, mergeTarget.id);
            alert(`🎉 Fusión exitosa: ${res.message}`);
            setShowMergePanel(false);
            setMergeSource(null);
            setMergeTarget(null);
            setMergeSearchQuery('');
            setMergeTargetSuggestions([]);
            fetchData();
        } catch (e: any) {
            const msg = e.response?.data?.detail || e.message || String(e);
            alert(`❌ Error al fusionar reliquias: ${msg}`);
        } finally {
            setIsFusing(false);
        }
    };

    // Debounce for target suggestions search
    useEffect(() => {
        if (mergeSearchQuery.trim().length < 2) {
            setMergeTargetSuggestions([]);
            return;
        }

        const delayDebounce = setTimeout(async () => {
            setSearchingTarget(true);
            try {
                const res = await axios.get(`/api/products/search?q=${mergeSearchQuery}`);
                const filtered = (res.data || []).filter((p: any) => p.id !== mergeSource?.id);
                setMergeTargetSuggestions(filtered);
            } catch (e) {
                console.error("Error searching target product", e);
            } finally {
                setSearchingTarget(false);
            }
        }, 300);

        return () => clearTimeout(delayDebounce);
    }, [mergeSearchQuery, mergeSource]);

    // Debounce for source suggestions search (free merge)
    useEffect(() => {
        if (freeMergeSourceQuery.trim().length < 2) {
            setFreeMergeSourceSuggestions([]);
            return;
        }

        const delayDebounce = setTimeout(async () => {
            try {
                const res = await axios.get(`/api/products/search?q=${freeMergeSourceQuery}`);
                setFreeMergeSourceSuggestions(res.data || []);
            } catch (e) {
                console.error("Error searching source product", e);
            }
        }, 300);

        return () => clearTimeout(delayDebounce);
    }, [freeMergeSourceQuery]);

    const runScrapersMutation = useMutation({
        mutationFn: (scraperName: string) => runScrapers(scraperName, 'manual'),
        onSuccess: (data: any) => {
            queryClient.invalidateQueries({ queryKey: ['scrapers-status'] });
            if (data && data.log_id) {
                setTargetLogId(data.log_id);
            }
            fetchData();
        }
    });

    const stopScrapersMutation = useMutation({
        mutationFn: stopScrapers,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['scrapers-status'] });
            fetchData();
        }
    });

    const runWallaManualHtmlMutation = useMutation({
        mutationFn: runWallaManualHtml,
        onMutate: () => {
            setWallaManualLoading(true);
        },
        onSuccess: (data: any) => {
            alert(`🎉 WallaManual: Sincronización HTML exitosa.\n\n- Ofertas encontradas: ${data.total_found}\n- Ofertas omitidas (ya catalogadas/descartadas): ${data.total_skipped}\n- Ofertas insertadas en Purgatorio: ${data.total_inserted}`);
            queryClient.invalidateQueries({ queryKey: ['scrapers-status'] });
            fetchData();
        },
        onError: (error: any) => {
            const detail = error.response?.data?.detail || error.message || String(error);
            alert(`❌ WallaManual: Error al procesar el HTML.\nDetalle: ${detail}`);
        },
        onSettled: () => {
            setWallaManualLoading(false);
        }
    });

    // Adaptive polling: 5s when scrapers running, 60s when idle (Admin only)
    const hasRunning = statuses.some(s => s.status === 'running');
    useEffect(() => {
        fetchData();
        if (!isAdmin) return;
        const pollMs = hasRunning ? 5000 : 60000;
        const interval = setInterval(fetchData, pollMs);
        return () => clearInterval(interval);
    }, [hasRunning, isAdmin]);

    const handleUpdateLocation = async (loc: string) => {
        setSavingSettings(true);
        try {
            await updateUserLocation(activeUserId, loc);
            setUserSettings({ ...userSettings, location: loc });
        } catch (error) {
            console.error('Error updating location:', error);
        } finally {
            setSavingSettings(false);
        }
    };

    const handleToggleShowcase = async () => {
        if (!userSettings) return;
        const targetState = !userSettings.is_public_showcase;
        try {
            await updateUserPublicShowcase(activeUserId, targetState);
            setUserSettings({ ...userSettings, is_public_showcase: targetState });
        } catch (error) {
            console.error('Error updating public showcase state:', error);
            alert('Error al actualizar el estado del Santuario');
        }
    };

    const handleCopyShowcaseLink = () => {
        if (!userSettings) return;
        const link = `${window.location.origin}/santuario/${userSettings.username}`;
        navigator.clipboard.writeText(link)
            .then(() => alert('📋 Enlace de Santuario copiado al portapapeles!'))
            .catch(() => alert('Fallo al copiar enlace.'));
    };


    /*
    const handleMerge = async (sourceId: number, targetId: number) => {
        setMergingId(sourceId);
        try {
            await mergeProducts(sourceId, targetId);
            fetchData();
        } catch (error) {
            console.error('Error merging products:', error);
        } finally {
            setMergingId(null);
        }
    };
    */

    const handleSyncNexus = async () => {
        setSyncingNexus(true);
        try {
            await syncNexus();
            alert("📡 Nexus: Sincronización maestro iniciada en segundo plano. Las nuevas imágenes y datos se verán reflejados en unos minutos.");
        } catch (error: any) {
            console.error('Error syncing Nexus:', error);
            const detail = error.response?.data?.detail || error.message || "Error de red o servidor";
            alert(`❌ Nexus: Error al iniciar la sincronización.Detalle: ${detail} `);
        } finally {
            setSyncingNexus(false);
        }
    };

    const handleResetSmartMatches = async () => {
        setIsResetting(true);
        try {
            await resetSmartMatches();
            alert("🧹 Purificación completada: El SmartMatch ha sido reiniciado.");
            setResetStep(0);
            fetchData();
        } catch (error) {
            console.error('Error resetting smart matches:', error);
            alert("❌ Error en la purificación.");
        } finally {
            setIsResetting(false);
        }
    };

    const handleUpdateRole = async (userId: number, newRole: string) => {
        try {
            await updateHeroRole(userId, newRole);
            const updatedHeroes = await getHeroes();
            setHeroes(updatedHeroes);

            // If we updated the current active user, refresh global state
            if (userId === activeUserId && onUserUpdate) {
                onUserUpdate();
            }
        } catch (error) {
            console.error('Error updating role:', error);
        }
    };

    const handlePasswordReset = async (heroId: number) => {
        if (!confirm('¿Deseas enviar un protocolo de reseteo a este héroe?')) return;
        try {
            await resetHeroPassword(heroId);
            alert('Protocolo de reseteo iniciado con éxito.');
        } catch (error) {
            console.error('Error in password reset:', error);
            alert('Fallo al iniciar protocolo de reseteo.');
        }
    };

    const handleDeleteHero = async (heroId: number, username: string) => {
        if (!confirm(`🚨 ACCIÓN CRÍTICA: ¿Estás seguro de que deseas eliminar permanentemente a ${username} del Oráculo ? Esta acción es irreversible y borrará toda su colección.`)) return;

        try {
            await deleteHero(heroId);
            fetchData(); // Recargar lista
            alert(`Justicia del Arquitecto: ${username} ha sido purgado.`);
        } catch (error) {
            console.error('Error deleting hero:', error);
            alert('El escudo del héroe resistió el borrado o hubo un fallo de red.');
        }
    };

    const handleSyncExcel = async () => {
        setSyncingExcel(true);
        try {
            const res = await syncExcel(activeUserId);
            alert(`📊 Excel Bridge: ${res.message} `);
        } catch (error: any) {
            console.error('Error syncing excel:', error);
            const detail = error.response?.data?.detail || "Fallo en la conexión local.";
            alert(`❌ Error en Excel Bridge: ${detail} `);
        } finally {
            setSyncingExcel(false);
        }
    };

    const handleRunMaintenance = async () => {
        if (!confirm('🧹 MANTENIMIENTO DEL ORÁCULO:\n\nEsta acción ejecutará la consolidación de precios históricos por mes, y purgará los registros y logs redundantes de la base de datos de producción.\n\n¿Deseas iniciar la incursión de mantenimiento FinOps?')) return;
        
        setRunningMaintenance(true);
        try {
            const res = await runSystemMaintenance();
            alert(`🧹 Purificación FinOps Iniciada:\n\n${res.message}`);
        } catch (error: any) {
            console.error('Error running database maintenance:', error);
            const detail = error.response?.data?.detail 
                || error.message 
                || "Fallo en la comunicación con el servidor.";
            alert(`❌ Error en Mantenimiento: ${detail}`);
        } finally {
            setRunningMaintenance(false);
        }
    };

    const handleExportExcelAdmin = async (
        userId: number,
        username?: string,
        includePersonal: boolean = includePersonalExcel
    ) => {
        if (exportingExcelKey) return;
        const resolvedUsername = username || heroes.find((h) => h.id === userId)?.username || (user?.id === userId ? user.username : undefined);
        setExportingExcelKey(`modern-${userId}`);
        try {
            const filename = await exportCollectionExcel(userId, resolvedUsername, includePersonal);
            alert(`📦 Bóveda Digital: Excel Nueva Eternia descargado (${filename}).`);
        } catch (error) {
            console.error('Error exporting excel:', error);
            alert('❌ Error al exportar Excel Nueva Eternia.');
        } finally {
            setExportingExcelKey(null);
        }
    };

    const handleExportExcelVintageAdmin = async (
        userId: number,
        username?: string,
        includePersonal: boolean = includePersonalExcel
    ) => {
        if (exportingExcelKey) return;
        const resolvedUsername = username || heroes.find((h) => h.id === userId)?.username || (user?.id === userId ? user.username : undefined);
        setExportingExcelKey(`vintage-${userId}`);
        try {
            const filename = await exportCollectionExcelVintage(userId, resolvedUsername, includePersonal);
            alert(`📦 Bóveda Digital: Excel Vintage descargado (${filename}).`);
        } catch (error) {
            console.error('Error exporting vintage excel:', error);
            alert('❌ Error al exportar Excel Vintage.');
        } finally {
            setExportingExcelKey(null);
        }
    };

    const handleExportSqliteAdmin = async (userId: number, username?: string) => {
        try {
            const resolvedUsername = username || heroes.find((h) => h.id === userId)?.username || (user?.id === userId ? user.username : undefined);
            const filename = await exportCollectionSqlite(userId, resolvedUsername);
            alert(`🗄️ Bóveda Digital: SQLite descargado (${filename}).`);
        } catch (error) {
            console.error('Error exporting sqlite:', error);
            alert('❌ Error al exportar SQLite.');
        }
    };


    if (loading && statuses.length === 0) {
        return <PowerSwordLoader variant="fullScreen" text="Invocando archivos del Oráculo..." />;
    }

    return (
        <div className="space-y-8 animate-in fade-in slide-in-from-bottom-4 duration-700 pb-20">
            {/* Header & Tabs */}
            <div className="flex flex-col md:flex-row md:items-end justify-between gap-6">
                <div className="flex flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-3">
                        <h2 className="text-3xl font-bold tracking-tight text-white flex items-center gap-3">
                            <Settings className="h-8 w-8 text-brand-primary" />
                            {isAdmin ? 'Centro de Configuración y Mando' : 'Ajustes de la Colección'}
                        </h2>
                        <button
                            type="button"
                            onClick={handleOpenAbout}
                            title="Ver información de la versión y novedades recientes"
                            className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/5 hover:bg-brand-primary/15 border border-white/15 hover:border-brand-primary/40 text-xs font-mono font-bold text-white/85 hover:text-white transition-all cursor-pointer"
                        >
                            {hasUnreadVersion && (
                                <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
                            )}
                            <span className="text-brand-primary">v{__APP_VERSION__}</span>
                            <span className="text-white/30">·</span>
                            <span className="font-sans text-[11px] font-bold tracking-wide">Novedades</span>
                        </button>
                    </div>
                    <p className="text-white/50">
                        {isAdmin
                            ? 'Ajustes del sistema, scrapers de incursión, catálogo de reliquias, héroes y calibración del Oráculo.'
                            : 'Preferencias personales de tu colección, Santuario Público, ubicación logística y caché local.'}
                    </p>
                </div>

                {isAdmin && (
                    <div className="flex flex-wrap items-center justify-center gap-1 bg-white/5 p-1 rounded-2xl border border-white/10 backdrop-blur-xl w-full md:w-auto shadow-lg">
                        <button
                            onClick={() => handleTabChange('system')}
                            className={`px-4 py-2 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-2 flex-1 sm:flex-initial min-w-[100px] sm:min-w-0 ${activeTab === 'system' ? 'bg-brand-primary text-white shadow-lg shadow-brand-primary/20' : 'text-white/65 hover:text-white'}`}
                        >
                            <Settings className="h-3.5 w-3.5" />
                            Ajustes
                        </button>
                        <button
                            onClick={() => handleTabChange('scrapers')}
                            className={`px-4 py-2 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-2 flex-1 sm:flex-initial min-w-[100px] sm:min-w-0 ${activeTab === 'scrapers' ? 'bg-brand-primary text-white shadow-lg shadow-brand-primary/20' : 'text-white/65 hover:text-white'}`}
                        >
                            <Activity className="h-3.5 w-3.5" />
                            Scrapers
                        </button>
                        <button
                            onClick={() => handleTabChange('inventory')}
                            className={`px-4 py-2 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-2 flex-1 sm:flex-initial min-w-[100px] sm:min-w-0 ${activeTab === 'inventory' ? 'bg-brand-primary text-white shadow-lg shadow-brand-primary/20' : 'text-white/65 hover:text-white'}`}
                        >
                            <Package className="h-3.5 w-3.5" />
                            Inventario
                        </button>
                        <button
                            onClick={() => handleTabChange('users')}
                            className={`px-4 py-2 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-2 flex-1 sm:flex-initial min-w-[100px] sm:min-w-0 ${activeTab === 'users' ? 'bg-brand-primary text-white shadow-lg shadow-brand-primary/20' : 'text-white/65 hover:text-white'}`}
                        >
                            <Users className="h-4 w-4" />
                            Héroes
                        </button>
                        <button
                            onClick={() => handleTabChange('lore')}
                            className={`px-4 py-2 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-2 flex-1 sm:flex-initial min-w-[100px] sm:min-w-0 ${activeTab === 'lore' ? 'bg-amber-500 text-slate-950 shadow-lg shadow-amber-500/20' : 'text-amber-400/80 hover:text-amber-300 hover:bg-amber-500/10'}`}
                        >
                            <BookOpen className="h-4 w-4" />
                            Grimorio Lore
                        </button>
                        <button
                            onClick={() => handleTabChange('tcg')}
                            className={`px-4 py-2 rounded-xl text-xs font-bold transition-all flex items-center justify-center gap-2 flex-1 sm:flex-initial min-w-[100px] sm:min-w-0 ${activeTab === 'tcg' ? 'bg-gradient-to-r from-amber-500 to-amber-600 text-slate-950 shadow-lg shadow-amber-500/25' : 'text-amber-300/80 hover:text-amber-200 hover:bg-amber-500/10'}`}
                        >
                            <Sparkles className="h-4 w-4" />
                            Cromos TCG
                        </button>
                    </div>
                )}
            </div>

            <AnimatePresence mode="wait">
                {activeTab === 'system' || !isAdmin ? (
                    <SystemTab
                        user={user}
                        isAdmin={isAdmin}
                        userSettings={userSettings}
                        savingSettings={savingSettings}
                        showShowcaseGuide={showShowcaseGuide}
                        setShowShowcaseGuide={setShowShowcaseGuide}
                        handleToggleShowcase={handleToggleShowcase}
                        handleCopyShowcaseLink={handleCopyShowcaseLink}
                        handleUpdateLocation={handleUpdateLocation}
                        downloadStatus={downloadStatus}
                        cachedImagesCount={cachedImagesCount}
                        handleTriggerDownload={handleTriggerDownload}
                        handleCancelDownload={handleCancelDownload}
                        setLocalImagesEnabled={setLocalImagesEnabled}
                        fetchData={fetchData}
                        forceRender={forceRender}
                        setForceRender={setForceRender}
                        setShowModernCalibrator={setShowModernCalibrator}
                        setShowCalibrator={setShowCalibrator}
                        syncingExcel={syncingExcel}
                        handleSyncExcel={handleSyncExcel}
                        exportingExcelKey={exportingExcelKey}
                        includePersonalExcel={includePersonalExcel}
                        setIncludePersonalExcel={setIncludePersonalExcel}
                        handleDownloadPersonalExcel={(isVintage) =>
                            isVintage
                                ? handleExportExcelVintageAdmin(activeUserId, user?.username, includePersonalExcel)
                                : handleExportExcelAdmin(activeUserId, user?.username, includePersonalExcel)
                        }
                        runningMaintenance={runningMaintenance}
                        handleRunMaintenance={handleRunMaintenance}
                        setResetStep={setResetStep}
                        onOpenAbout={handleOpenAbout}
                        onOpenTechStack={() => setShowTechStack(true)}
                    />
                ) : activeTab === 'scrapers' ? (
                    <Suspense fallback={<PowerSwordLoader text="Cargando mando de incursión..." />}>
                        <ScrapersTab
                            statuses={statuses}
                            runScrapersMutation={runScrapersMutation}
                            stopScrapersMutation={stopScrapersMutation}
                            runWallaManualHtmlMutation={runWallaManualHtmlMutation}
                            syncingNexus={syncingNexus}
                            handleSyncNexus={handleSyncNexus}
                            handleOpenIpLogs={handleOpenIpLogs}
                            wallaManualLoading={wallaManualLoading}
                            logFilter={logFilter}
                            setLogFilter={setLogFilter}
                            advancedLogs={advancedLogs}
                            selectedLog={selectedLog}
                            setSelectedLog={setSelectedLog}
                            setTargetLogId={setTargetLogId}
                            handleCopyLogs={handleCopyLogs}
                            copied={copied}
                            consoleRef={consoleRef}
                            syncingSensores={syncingSensores}
                            setSyncingSensores={setSyncingSensores}
                            fetchData={fetchData}
                        />
                    </Suspense>
                ) : activeTab === 'inventory' ? (
                    <Suspense fallback={<PowerSwordLoader text="Cargando inventario maestro..." />}>
                        <InventoryTab
                            matchStats={matchStats}
                            isAdmin={isAdmin}
                            handleCardClick={handleCardClick}
                            temporaryProducts={temporaryProducts}
                            setTemporaryProducts={setTemporaryProducts}
                            loadingTemporary={loadingTemporary}
                            setLoadingTemporary={setLoadingTemporary}
                            freeMergeMode={freeMergeMode}
                            setFreeMergeMode={setFreeMergeMode}
                            mergeSource={mergeSource}
                            setMergeSource={setMergeSource}
                            mergeTarget={mergeTarget}
                            setMergeTarget={setMergeTarget}
                            mergeSearchQuery={mergeSearchQuery}
                            setMergeSearchQuery={setMergeSearchQuery}
                            mergeTargetSuggestions={mergeTargetSuggestions}
                            setMergeTargetSuggestions={setMergeTargetSuggestions}
                            searchingTarget={searchingTarget}
                            isFusing={isFusing}
                            freeMergeSourceQuery={freeMergeSourceQuery}
                            setFreeMergeSourceQuery={setFreeMergeSourceQuery}
                            freeMergeSourceSuggestions={freeMergeSourceSuggestions}
                            setFreeMergeSourceSuggestions={setFreeMergeSourceSuggestions}
                            showMergePanel={showMergePanel}
                            setShowMergePanel={setShowMergePanel}
                            handleConfirmMerge={handleConfirmMerge}
                        />
                    </Suspense>
                ) : activeTab === 'users' ? (
                    <Suspense fallback={<PowerSwordLoader text="Cargando registro de héroes..." />}>
                        <UsersTab
                            heroes={heroes}
                            onAddUserClick={() => setShowAddUserModal(true)}
                            onIdentityChange={onIdentityChange}
                            handleUpdateRole={handleUpdateRole}
                            handleExportExcelAdmin={handleExportExcelAdmin}
                            handleExportExcelVintageAdmin={handleExportExcelVintageAdmin}
                            handleExportSqliteAdmin={handleExportSqliteAdmin}
                            exportingExcelKey={exportingExcelKey}
                            includePersonalExcel={includePersonalExcel}
                            setIncludePersonalExcel={setIncludePersonalExcel}
                            handlePasswordReset={handlePasswordReset}
                            handleDeleteHero={handleDeleteHero}
                            devices={devices}
                            loadingDevices={loadingDevices}
                            onAuthorizeDevice={handleAuthorizeDevice}
                            onDeleteDevice={handleDeleteDevice}
                            onRefreshDevices={loadDevices}
                        />
                    </Suspense>
                ) : activeTab === 'wallapop' ? (
                    <Suspense fallback={<PowerSwordLoader text="Cargando puente Wallapop..." />}>
                        <motion.div
                            key="wallapop"
                            initial={{ opacity: 0, y: 10 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, y: -10 }}
                        >
                            <WallapopImporter />
                            <WallapopNexusBridge />
                        </motion.div>
                    </Suspense>
                ) : activeTab === 'lore' ? (
                    <Suspense fallback={<PowerSwordLoader text="Abriendo el Grimorio..." />}>
                        <motion.div
                            key="lore"
                            initial={{ opacity: 0, y: 10 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, y: -10 }}
                        >
                            <LoreTab />
                        </motion.div>
                    </Suspense>
                ) : activeTab === 'tcg' ? (
                    <Suspense fallback={<PowerSwordLoader text="Cargando taller de cromos..." />}>
                        <motion.div
                            key="tcg"
                            initial={{ opacity: 0, y: 10 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, y: -10 }}
                        >
                            <TcgConfigTab />
                        </motion.div>
                    </Suspense>
                ) : null}
            </AnimatePresence>

            {showAddUserModal && (
                <Suspense fallback={null}>
                    <AddUserModal isOpen={showAddUserModal} onClose={() => setShowAddUserModal(false)} />
                </Suspense>
            )}

            {resetStep > 0 && (
                <Suspense fallback={null}>
                    <ResetConfirmModal
                        resetStep={resetStep}
                        isResetting={isResetting}
                        onCancel={() => setResetStep(0)}
                        onAdvance={() => setResetStep(2)}
                        onConfirm={handleResetSmartMatches}
                    />
                </Suspense>
            )}

            {showIpLogsModal && (
                <Suspense fallback={null}>
                    <IpLogsModal
                        isOpen={showIpLogsModal}
                        onClose={() => setShowIpLogsModal(false)}
                        ipLogs={ipLogs}
                        loadingIpLogs={loadingIpLogs}
                        onDownload={handleDownloadIpLogs}
                    />
                </Suspense>
            )}

            {showCalibrator && (
                <Suspense fallback={null}>
                    <VintageCalibratorModal
                        isOpen={showCalibrator}
                        coords={calibCoords}
                        onChange={setCalibCoords}
                        onSave={handleSaveCalib}
                        onReset={handleResetCalib}
                        onClose={() => setShowCalibrator(false)}
                    />
                </Suspense>
            )}

            {showModernCalibrator && (
                <Suspense fallback={null}>
                    <ModernCalibratorModal
                        isOpen={showModernCalibrator}
                        coords={modernCoords}
                        onChange={setModernCoords}
                        onSave={handleSaveModernCalib}
                        onReset={handleResetModernCalib}
                        onClose={() => setShowModernCalibrator(false)}
                    />
                </Suspense>
            )}

            {showAboutModal && (
                <Suspense fallback={null}>
                    <AboutModal
                        isOpen={showAboutModal}
                        isAdmin={isAdmin}
                        onClose={() => setShowAboutModal(false)}
                        onOpenArchitectureGraph={() => {
                            if (isAdmin) setShowTechStack(true);
                        }}
                    />
                </Suspense>
            )}

            {isAdmin && showTechStack && (
                <Suspense fallback={null}>
                    <AppArchitectureGraph onClose={() => setShowTechStack(false)} />
                </Suspense>
            )}
        </div >
    );
};

export default Config;
