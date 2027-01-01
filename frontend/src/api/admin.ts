import { apiClient as adminAxios } from './client';

// La autenticación (JWT + huella de dispositivo) la aplica el interceptor central en './client'.
// La API key de administración ya NO se incluye en el bundle del navegador.

export interface ScraperStatus {
    spider_name: string;
    status: string;
    start_time: string | null;
    end_time: string | null;
}

export interface ScraperLog {
    id: number;
    spider_name: string;
    status: string;
    start_time: string;
    end_time: string | null;
    items_found: number;
    new_items?: number;
    trigger_type: string;
    error_message: string | null;
}

export const getScrapersStatus = async (): Promise<ScraperStatus[]> => {
    const response = await adminAxios.get('/scrapers/status');
    return response.data;
};

export const getScrapersLogs = async (): Promise<ScraperLog[]> => {
    const response = await adminAxios.get('/scrapers/logs');
    return response.data;
};

export const runScraper = async (spiderName: string = 'all'): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/scrapers/run', {
        spider_name: spiderName,
        trigger_type: 'manual_ui'
    });
    return response.data;
};

export const updateProduct = async (productId: number, data: any): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.put(`/products/${productId}`, data);
    return response.data;
};

export const deleteProduct = async (productId: number): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.delete(`/products/${productId}`);
    return response.data;
};

export const getDuplicates = async (): Promise<any[]> => {
    const response = await adminAxios.get('/admin/duplicates');
    return response.data;
};

export const mergeProducts = async (sourceId: number, targetId: number): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/products/merge', {
        source_id: sourceId,
        target_id: targetId
    });
    return response.data;
};

export interface TemporaryProduct {
    id: number;
    name: string;
    figure_id: string;
    sub_category: string | null;
    image_url: string | null;
    is_vintage: boolean;
    offer_count: number;
    collection_count: number;
}

export const getTemporaryProducts = async (): Promise<TemporaryProduct[]> => {
    const response = await adminAxios.get('/admin/temporary-products');
    return response.data;
};

export const syncNexus = async (): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/admin/nexus/sync');
    return response.data;
};

export const syncNexusVintage = async (): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/admin/nexus/sync/vintage');
    return response.data;
};


export const updateUserLocation = async (userId: number, location: string): Promise<{ status: string; location: string }> => {
    const response = await adminAxios.post(`/users/${userId}/location`, null, {
        params: { location }
    });
    return response.data;
};

export const getUserSettings = async (userId: number): Promise<any> => {
    const response = await adminAxios.get(`/users/${userId}`);
    return response.data;
};

export const updateUserImagePaths = async (userId: number, pcPath: string | null, mobilePath: string | null): Promise<any> => {
    const response = await adminAxios.post(`/users/${userId}/image-paths`, {
        pc_path: pcPath,
        mobile_path: mobilePath
    });
    return response.data;
};

export const unlinkOffer = async (offerId: number): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post(`/offers/${offerId}/unlink`);
    return response.data;
};

export const relinkOffer = async (offerId: number, targetProductId: number): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post(`/offers/${offerId}/relink`, {
        target_product_id: targetProductId
    });
    return response.data;
};
export interface Hero {
    id: number;
    username: string;
    email: string;
    role: string;
    is_active: boolean;
    collection_size: number;
    location: string;
    is_public_showcase?: boolean;
}

export const isUserAdmin = (user?: Hero | null): boolean => {
    if (!user) return false;
    const role = (user.role || '').trim().toLowerCase();
    const isSovereignSession = typeof window !== 'undefined' && window.localStorage?.getItem('is_sovereign') === 'true';
    return role === 'admin' || isSovereignSession;
};

const triggerBlobDownload = (blob: Blob, filename: string): void => {
    const url = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    try {
        link.href = url;
        link.setAttribute('download', filename);
        document.body.appendChild(link);
        link.click();
    } finally {
        link.remove();
        window.URL.revokeObjectURL(url);
    }
};

const sanitizeExportSlug = (raw?: string, fallback: string = 'Coleccion'): string => {
    const cleaned = (raw || '').trim().replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '');
    return cleaned || fallback;
};

const formatExportDateTag = (): string => {
    const now = new Date();
    const yyyy = now.getFullYear();
    const mm = String(now.getMonth() + 1).padStart(2, '0');
    const dd = String(now.getDate()).padStart(2, '0');
    return `${yyyy}${mm}${dd}`;
};

const resolveDownloadFilename = (headers: Record<string, unknown> | undefined, fallbackFilename: string): string => {
    const rawDisposition = headers?.['content-disposition'] ?? headers?.['Content-Disposition'];
    if (typeof rawDisposition === 'string' && rawDisposition.trim().length > 0) {
        const utf8Match = rawDisposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
        if (utf8Match?.[1]) {
            try {
                const decoded = decodeURIComponent(utf8Match[1].trim().replace(/^["']|["']$/g, ''));
                if (decoded) return decoded;
            } catch {
                // fallback to standard filename match
            }
        }
        const plainMatch = rawDisposition.match(/filename\s*=\s*"?([^";]+)"?/i);
        if (plainMatch?.[1]?.trim()) {
            return plainMatch[1].trim();
        }
    }
    return fallbackFilename;
};

export const updateUserPublicShowcase = async (userId: number, isPublic: boolean): Promise<{ status: string; is_public_showcase: boolean }> => {
    const response = await adminAxios.post(`/users/${userId}/public-showcase`, null, {
        params: { is_public: isPublic }
    });
    return response.data;
};

export const getHeroes = async (): Promise<Hero[]> => {
    const response = await adminAxios.get('/admin/users');
    return response.data;
};

export const updateHeroRole = async (userId: number, role: string): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.patch(`/admin/users/${userId}/role`, { role });
    return response.data;
};

export const resetHeroPassword = async (userId: number): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post(`/admin/users/${userId}/reset-password`);
    return response.data;
};

export const deleteHero = async (userId: number): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.delete(`/admin/users/${userId}`);
    return response.data;
};

// --- SHIELD ARCHITECTURE: VAULT & EXCEL BRIDGE ---

export const downloadVault = async (userId: number = 2): Promise<void> => {
    const response = await adminAxios.get(`/vault/generate?user_id=${userId}`, {
        responseType: 'blob'
    });

    triggerBlobDownload(new Blob([response.data]), `eternia_vault_${userId}_${new Date().getTime()}.db`);
};

export const syncExcel = async (userId: number = 2): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post(`/excel/sync?user_id=${userId}`);
    return response.data;
};

export const downloadImagesZip = async (): Promise<void> => {
    // Fase AAA-1.3: el endpoint ahora exige admin (JWT), así que ya no puede
    // descargarse con un simple window.open() sin cabeceras de auth.
    const response = await adminAxios.get('/vault/download-images/zip', {
        responseType: 'blob'
    });
    triggerBlobDownload(new Blob([response.data], { type: 'application/zip' }), 'motu_images.zip');
};

const EXCEL_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

export const exportCollectionExcel = async (
    userId: number = 2,
    username?: string,
    includePersonal: boolean = false
): Promise<string> => {
    const personalQuery = includePersonal ? '&include_personal=true' : '';
    const response = await adminAxios.get(`/guardian/export/excel?user_id=${userId}${personalQuery}`, {
        responseType: 'blob'
    });
    const personalTag = includePersonal ? '_Personal' : '';
    const fallbackName = `Coleccion_${sanitizeExportSlug(username, `user_${userId}`)}${personalTag}_${formatExportDateTag()}.xlsx`;
    const filename = resolveDownloadFilename(response.headers as Record<string, unknown>, fallbackName);
    triggerBlobDownload(new Blob([response.data], { type: EXCEL_MIME_TYPE }), filename);
    return filename;
};

export const exportUnacquiredOriginsExcel = async (
    userId: number = 2,
    username?: string
): Promise<string> => {
    const response = await adminAxios.get(`/guardian/export/excel/unacquired?user_id=${userId}`, {
        responseType: 'blob'
    });
    const fallbackName = `No_Adquiridos_Origins_${sanitizeExportSlug(username, `user_${userId}`)}_${formatExportDateTag()}.xlsx`;
    const filename = resolveDownloadFilename(response.headers as Record<string, unknown>, fallbackName);
    triggerBlobDownload(new Blob([response.data], { type: EXCEL_MIME_TYPE }), filename);
    return filename;
};

export const exportCollectionExcelVintage = async (
    userId: number = 2,
    username?: string,
    includePersonal: boolean = false
): Promise<string> => {
    const personalQuery = includePersonal ? '&include_personal=true' : '';
    const response = await adminAxios.get(`/guardian/export/excel/vintage?user_id=${userId}${personalQuery}`, {
        responseType: 'blob'
    });
    const personalTag = includePersonal ? '_Personal' : '';
    const fallbackName = `Coleccion_Vintage_${sanitizeExportSlug(username, `user_${userId}`)}${personalTag}_${formatExportDateTag()}.xlsx`;
    const filename = resolveDownloadFilename(response.headers as Record<string, unknown>, fallbackName);
    triggerBlobDownload(new Blob([response.data], { type: EXCEL_MIME_TYPE }), filename);
    return filename;
};


export const exportCollectionSqlite = async (userId: number = 2, username?: string): Promise<string> => {
    const response = await adminAxios.get(`/guardian/export/sqlite?user_id=${userId}`, {
        responseType: 'blob'
    });
    const fallbackName = `Eternia_Vault_${sanitizeExportSlug(username, `user_${userId}`)}_${formatExportDateTag()}.db`;
    const filename = resolveDownloadFilename(response.headers as Record<string, unknown>, fallbackName);
    triggerBlobDownload(new Blob([response.data], { type: 'application/x-sqlite3' }), filename);
    return filename;
};

export const getPublicShowcase = async (username: string): Promise<any> => {
    const response = await adminAxios.get(`/public/showcase/${username}`);
    return response.data;
};

export const getSystemSwordConfigs = async (): Promise<any> => {
    const response = await adminAxios.get('/system/sword-configs');
    return response.data;
};

export const saveSystemSwordConfigs = async (configs: any): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/system/sword-configs', configs);
    return response.data;
};

export const runSystemMaintenance = async (): Promise<{ status: string; message: string; stats: any }> => {
    const response = await adminAxios.post('/system/maintenance');
    return response.data;
};

export interface Device {
    id: number;
    device_id: string;
    device_name: string;
    is_authorized: boolean;
    created_at: string;
    last_access_at: string | null;
}

export const getDevices = async (): Promise<Device[]> => {
    const response = await adminAxios.get('/admin/devices');
    return response.data;
};

export const authorizeDevice = async (deviceId: string): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post(`/admin/devices/${encodeURIComponent(deviceId)}/authorize`);
    return response.data;
};

export const deleteDevice = async (deviceId: string): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.delete(`/admin/devices/${encodeURIComponent(deviceId)}`);
    return response.data;
};

export interface SSLStatus {
    domain: string;
    issuer: string;
    valid_from: string | null;
    valid_until: string | null;
    days_remaining: number;
    status: 'ACTIVE' | 'EXPIRING_SOON' | 'EXPIRED' | 'UNKNOWN';
    next_renewal_recommended: string | null;
    is_valid: boolean;
    source: string;
    details?: string | null;
    last_renewal_result?: {
        status: string;
        message: string;
        details?: string;
        timestamp?: string;
    } | null;
    is_renewing?: boolean;
}

export const getSSLStatus = async (): Promise<SSLStatus> => {
    const response = await adminAxios.get('/admin/ssl/status');
    return response.data;
};

export const renewSSLCertificate = async (force: boolean = true): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/admin/ssl/renew', { force });
    return response.data;
};

// --- GITHUB ACTIONS QUOTA & EXECUTION LOGS ---

export interface GitHubQuotaBreakdownItem {
    minutes: number;
    runs: number;
}

export interface GitHubQuotaStatus {
    source: string;
    total_quota_minutes: number;
    used_minutes: number;
    remaining_minutes: number;
    percentage_used: number;
    reset_date: string;
    days_until_reset: number;
    total_runs_this_month: number;
    daily_average_minutes: number;
    projected_month_end_minutes: number;
    cadence_status: 'optimal' | 'warning' | 'critical';
    cadence_recommendation: string;
    breakdown: {
        daily_scan: GitHubQuotaBreakdownItem;
        vinted_sentinel: GitHubQuotaBreakdownItem;
        ci_tests: GitHubQuotaBreakdownItem;
        others: GitHubQuotaBreakdownItem;
    };
}

export const getGitHubQuotaStatus = async (): Promise<GitHubQuotaStatus> => {
    const response = await adminAxios.get('/scrapers/quota-status');
    return response.data;
};

export const downloadExecutionLogsCsv = async (): Promise<void> => {
    const response = await adminAxios.get('/scrapers/execution-logs/export', {
        responseType: 'blob'
    });
    const timestamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '_');
    triggerBlobDownload(new Blob([response.data], { type: 'text/csv;charset=utf-8;' }), `oraculo_execution_logs_${timestamp}.csv`);
};

export const getSystemTcgLayouts = async (): Promise<Record<string, any>> => {
    const response = await adminAxios.get('/system/tcg-layouts');
    return response.data;
};

export const saveSystemTcgLayouts = async (layouts: Record<string, any>): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/system/tcg-layouts', layouts);
    return response.data;
};

export const getTelegramConfig = async (): Promise<{ only_missing: boolean }> => {
    const response = await adminAxios.get('/system/telegram-config');
    return response.data;
};

export const saveTelegramConfig = async (only_missing: boolean): Promise<{ status: string; message: string }> => {
    const response = await adminAxios.post('/system/telegram-config', { only_missing });
    return response.data;
};



