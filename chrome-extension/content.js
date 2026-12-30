/**
 * Oráculo de Nueva Eternia - Scanner Multitienda Pasivo
 * Lee únicamente el DOM ya renderizado en la pestaña abierta del navegador
 * (Wallapop, Vinted, eBay.es, SmythsToys y Fantasía Personajes) sin peticiones automáticas.
 */

const DEFAULT_SERVER_URL = 'http://localhost:8000';
const SEND_CHUNK_SIZE = 150;
const accumulatedProducts = new Map();

function getCurrentRouteKey() {
    return `${window.location.origin}${window.location.pathname}${window.location.search}`;
}

let _lastRouteKey = getCurrentRouteKey();

function resetAccumulatorIfRouteChanged() {
    const currentKey = getCurrentRouteKey();
    if (currentKey !== _lastRouteKey) {
        _lastRouteKey = currentKey;
        accumulatedProducts.clear();
    }
}

function harvestAndAccumulateProducts() {
    resetAccumulatorIfRouteChanged();
    const visibleProducts = extractProducts();
    visibleProducts.forEach((item) => {
        if (!item || !item.url) return;
        const prev = accumulatedProducts.get(item.url);
        if (!prev) {
            accumulatedProducts.set(item.url, item);
        } else {
            accumulatedProducts.set(item.url, {
                ...prev,
                ...item,
                title: item.title && item.title.length >= (prev.title || '').length ? item.title : prev.title,
                imageUrl: item.imageUrl || prev.imageUrl || null
            });
        }
    });
    return Array.from(accumulatedProducts.values());
}

function detectStore(hostname) {
    const host = (hostname || '').toLowerCase();
    if (host.includes('wallapop.')) return 'Wallapop';
    if (host.includes('vinted.')) return 'Vinted';
    if (host.includes('ebay.')) return 'Ebay.es';
    if (host.includes('smythstoys.')) return 'SmythsToys';
    if (host.includes('fantasiapersonajes.')) return 'Fantasia Personajes';
    return null;
}

function parsePrice(rawText) {
    if (rawText === null || rawText === undefined) return 0;
    const cleaned = String(rawText).replace(/[^\d.,]/g, '').trim();
    if (!cleaned) return 0;

    let normalized = cleaned;
    const lastComma = cleaned.lastIndexOf(',');
    const lastDot = cleaned.lastIndexOf('.');

    if (lastComma !== -1 && lastDot !== -1) {
        if (lastComma > lastDot) {
            normalized = cleaned.replace(/\./g, '').replace(',', '.');
        } else {
            normalized = cleaned.replace(/,/g, '');
        }
    } else if (lastComma !== -1) {
        normalized = cleaned.replace(',', '.');
    } else if (lastDot !== -1) {
        const parts = cleaned.split('.');
        if (parts.length > 2) {
            const last = parts[parts.length - 1];
            normalized = last.length <= 2 ? `${parts.slice(0, -1).join('')}.${last}` : parts.join('');
        }
    }

    const val = parseFloat(normalized);
    return Number.isFinite(val) && val > 0 ? Math.round(val * 100) / 100 : 0;
}

function normalizeAbsoluteUrl(rawUrl, origin) {
    if (!rawUrl) return '';
    let url = String(rawUrl).split('?')[0].split('#')[0].trim();
    if (url.startsWith('/')) {
        url = `${origin}${url}`;
    }
    if (url.endsWith('/')) {
        url = url.slice(0, -1);
    }
    return url;
}

function extractWallapop(seenUrls) {
    const products = [];
    const itemLinks = document.querySelectorAll('a[href*="/item/"]');
    itemLinks.forEach(link => {
        try {
            const card = link.closest('[class*="ItemCard"]') || link.closest('article') || link.parentElement;
            if (!card) return;

            const url = normalizeAbsoluteUrl(link.href, window.location.origin);
            if (!url || !url.includes('/item/') || seenUrls.has(url)) return;

            const titleEl = card.querySelector('[class*="ItemCard__title"], [class*="ItemCard__info"], [class*="Title"], p');
            const title = titleEl ? titleEl.textContent.trim() : 'Producto Wallapop';

            const priceEl = card.querySelector('[class*="ItemCard__price"], [class*="Price"], span[class*="price"]');
            const price = priceEl ? parsePrice(priceEl.textContent) : 0;
            if (!title || price <= 0) return;

            const imgEl = card.querySelector('img');
            const imageUrl = imgEl ? (imgEl.src || imgEl.getAttribute('data-src')) : null;

            seenUrls.add(url);
            products.push({
                title,
                price,
                url,
                imageUrl: imageUrl || null,
                shop_name: 'Wallapop',
                is_available: true
            });
        } catch (e) {
            console.error('[Oráculo] Error extrayendo Wallapop:', e);
        }
    });
    return products;
}

function extractVinted(seenUrls) {
    const products = [];
    const itemLinks = document.querySelectorAll('a[href*="/items/"]');
    itemLinks.forEach(link => {
        try {
            const url = normalizeAbsoluteUrl(link.href, window.location.origin);
            if (!url || !url.includes('/items/') || seenUrls.has(url)) return;

            const card = link.closest('[data-testid*="grid-item"]') || link.closest('[class*="ItemBox"]') || link.parentElement;
            let title = 'Figura Vinted';
            let price = 0;
            let imageUrl = null;

            const imgEl = (card || link).querySelector('img');
            if (imgEl) {
                imageUrl = imgEl.src || imgEl.getAttribute('data-src');
                if (imgEl.alt && imgEl.alt.length > 3) title = imgEl.alt.trim();
            }

            const titleEl = (card || link).querySelector('[class*="title"], h2, [class*="ItemBox_title"]');
            if (titleEl && titleEl.textContent.trim()) {
                title = titleEl.textContent.trim();
            }

            const priceEl = (card || link).querySelector('[data-testid*="price"], [class*="price"], h3, [class*="ItemBox_subtitle"]');
            if (priceEl) {
                price = parsePrice(priceEl.textContent);
            }

            if (title && price > 0) {
                seenUrls.add(url);
                products.push({
                    title,
                    price,
                    url,
                    imageUrl: imageUrl || null,
                    shop_name: 'Vinted',
                    is_available: true
                });
            }
        } catch (e) {
            console.error('[Oráculo] Error extrayendo Vinted:', e);
        }
    });
    return products;
}

function extractEbay(seenUrls) {
    const products = [];
    const items = document.querySelectorAll('li.s-item, li.s-card, .s-item__wrapper, li[data-view="mi:1686"]');

    items.forEach(item => {
        try {
            const anchor = item.querySelector('a.s-item__link, a.s-card__link, a[href*="/itm/"]');
            if (!anchor) return;

            const rawUrl = normalizeAbsoluteUrl(anchor.getAttribute('href') || anchor.href, window.location.origin);
            if (!rawUrl || !rawUrl.includes('/itm/') || /\/itm\/(?:[^/]+\/)?123456$/.test(rawUrl)) return;

            const itmMatch = rawUrl.match(/\/itm\/(?:[^/]+\/)?(\d+)/);
            const canonicalUrl = itmMatch ? `https://www.ebay.es/itm/${itmMatch[1]}` : rawUrl;
            if (seenUrls.has(canonicalUrl)) return;

            const titleEl = item.querySelector('.s-item__title, .s-card__title, [role="heading"]');
            if (!titleEl) return;
            const title = titleEl.textContent
                .replace(/(?:Nuevo anuncio|Se abre en una nueva ventana o pestaña|Se abre en una nueva ventana|o pestaña)/gi, '')
                .replace(/\s+/g, ' ')
                .trim();
            if (!title || title.toLowerCase().includes('shop on ebay')) return;

            const priceEl = item.querySelector('.s-item__price, .s-card__price');
            const price = priceEl ? parsePrice(priceEl.textContent) : 0;
            if (price <= 0) return;

            const imgEl = item.querySelector('.s-item__image-img, .s-card__image-img, img');
            const imageUrl = imgEl ? (imgEl.getAttribute('data-src') || imgEl.src) : null;

            seenUrls.add(canonicalUrl);
            products.push({
                title,
                price,
                url: canonicalUrl,
                imageUrl: imageUrl || null,
                shop_name: 'Ebay.es',
                is_available: true
            });
        } catch (e) {
            console.error('[Oráculo] Error extrayendo eBay:', e);
        }
    });

    // Soporte ficha individual /itm/
    if (products.length === 0 && window.location.pathname.includes('/itm/')) {
        const itmMatch = window.location.pathname.match(/\/itm\/(?:[^/]+\/)?(\d+)/);
        const canonicalUrl = itmMatch ? `https://www.ebay.es/itm/${itmMatch[1]}` : normalizeAbsoluteUrl(window.location.href, window.location.origin);
        const titleEl = document.querySelector('h1.x-item-title__mainTitle, h1');
        const priceEl = document.querySelector('.x-price-primary span, [itemprop="price"]');
        const title = titleEl ? titleEl.textContent.replace(/\s+/g, ' ').trim() : '';
        const price = priceEl ? parsePrice(priceEl.getAttribute('content') || priceEl.textContent) : 0;
        const imgEl = document.querySelector('.ux-image-carousel-item img, img[itemprop="image"]');
        const imageUrl = imgEl ? (imgEl.getAttribute('data-zoom-src') || imgEl.src) : null;
        if (title && price > 0 && canonicalUrl && !seenUrls.has(canonicalUrl)) {
            seenUrls.add(canonicalUrl);
            products.push({
                title,
                price,
                url: canonicalUrl,
                imageUrl: imageUrl || null,
                shop_name: 'Ebay.es',
                is_available: true
            });
        }
    }

    return products;
}

function isInsideNavigationChrome(el) {
    let cur = el.parentElement;
    for (let i = 0; i < 8 && cur; i++) {
        const tag = (cur.tagName || '').toLowerCase();
        const cls = (typeof cur.className === 'string' ? cur.className : '').toLowerCase();
        const id = (cur.id || '').toLowerCase();
        if (tag === 'header' || tag === 'nav' || tag === 'footer') return true;
        if (/(?:menu|navigation|header|nav|promo|footer|mega)/.test(cls) || /(?:menu|navigation|header|nav|promo|footer|mega)/.test(id)) {
            return true;
        }
        cur = cur.parentElement;
    }
    return false;
}

function extractSmythsToys(seenUrls) {
    const products = [];
    const links = document.querySelectorAll('a[href*="/p/"]');

    links.forEach(link => {
        try {
            if (isInsideNavigationChrome(link)) return;
            const url = normalizeAbsoluteUrl(link.getAttribute('href') || link.href, window.location.origin);
            if (!url || !url.includes('/p/') || seenUrls.has(url)) return;

            const container =
                link.closest('article, [class*="product"], [class*="card"], [class*="tile"], li, div.rounded-lg') ||
                link.parentElement;
            if (!container) return;

            let title = '';
            const imgEl = container.querySelector('img');
            if (imgEl && imgEl.alt) title = imgEl.alt.trim();
            if (!title || title.length < 5) {
                const heading = container.querySelector('h2, h3, h4, .title, .name');
                if (heading) title = heading.textContent.trim();
            }
            if (!title || title.length < 5) title = link.textContent.trim();
            title = title.replace(/\d+[.,]\d{2}\s*(?:€|EUR|\$)/g, '').replace(/\bexklusiv\b/gi, '').replace(/\s+/g, ' ').trim();
            if (!title || title.length < 5) return;

            let price = 0;
            const priceEl = container.querySelector('.price, [class*="price"], [class*="Price"], [itemprop="price"]');
            if (priceEl) {
                price = parsePrice(priceEl.getAttribute('content') || priceEl.textContent);
            }
            if (price <= 0) {
                const match = container.textContent.match(/(\d+[.,]\d{2})\s*[€$]/);
                if (match) price = parsePrice(match[1]);
            }
            if (price <= 0) return;

            const rawText = (container.textContent || '').toLowerCase();
            const isAvailable = !/(nicht lieferbar|ausverkauft|vorübergehend nicht auf lager|vorbestellung|out of stock)/.test(rawText);
            const imageUrl = imgEl ? (imgEl.getAttribute('data-src') || imgEl.src) : null;

            seenUrls.add(url);
            products.push({
                title,
                price,
                url,
                imageUrl: imageUrl || null,
                shop_name: 'SmythsToys',
                is_available: isAvailable
            });
        } catch (e) {
            console.error('[Oráculo] Error extrayendo SmythsToys:', e);
        }
    });

    // Soporte ficha individual /p/
    if (products.length === 0 && window.location.pathname.includes('/p/')) {
        const url = normalizeAbsoluteUrl(window.location.href, window.location.origin);
        const titleEl = document.querySelector('h1');
        const priceEl = document.querySelector('[itemprop="price"], [class*="price"], .price');
        const title = titleEl ? titleEl.textContent.replace(/\s+/g, ' ').trim() : '';
        const price = priceEl ? parsePrice(priceEl.getAttribute('content') || priceEl.textContent) : 0;
        const imgEl = document.querySelector('main img, [class*="product"] img');
        const imageUrl = imgEl ? (imgEl.getAttribute('data-src') || imgEl.src) : null;
        if (title && price > 0 && url && !seenUrls.has(url)) {
            seenUrls.add(url);
            products.push({
                title,
                price,
                url,
                imageUrl: imageUrl || null,
                shop_name: 'SmythsToys',
                is_available: true
            });
        }
    }

    return products;
}

function extractFantasia(seenUrls) {
    const products = [];
    const cards = document.querySelectorAll('article.product-miniature, .product-miniature');

    cards.forEach(card => {
        try {
            const linkEl = card.querySelector('h2.product-title a, h3.product-title a, .product-title a');
            if (!linkEl) return;

            const url = normalizeAbsoluteUrl(linkEl.getAttribute('href') || linkEl.href, window.location.origin);
            const title = linkEl.textContent.replace(/\s+/g, ' ').trim();
            if (!url || !title || seenUrls.has(url)) return;

            const priceEl = card.querySelector('span.product-price, span.price, meta[itemprop="price"]');
            let price = 0;
            if (priceEl) {
                price = parsePrice(priceEl.getAttribute('content') || priceEl.textContent);
            }
            if (price <= 0) return;

            const unavailFlag = card.querySelector('.product-flags .out-of-stock, .product-unavailable, .available-from-date');
            const rawText = (card.textContent || '').toLowerCase();
            const isAvailable = !unavailFlag && !/(agotado|no disponible|sin existencias)/.test(rawText);

            const imgEl = card.querySelector('img');
            const imageUrl = imgEl ? (imgEl.getAttribute('data-src') || imgEl.src) : null;

            seenUrls.add(url);
            products.push({
                title,
                price,
                url,
                imageUrl: imageUrl || null,
                shop_name: 'Fantasia Personajes',
                is_available: isAvailable
            });
        } catch (e) {
            console.error('[Oráculo] Error extrayendo Fantasía Personajes:', e);
        }
    });

    // Soporte ficha individual PrestaShop
    if (products.length === 0) {
        const titleEl = document.querySelector('h1[itemprop="name"], h1.h1');
        const priceEl = document.querySelector('span[itemprop="price"], .current-price span[itemprop="price"], .current-price span');
        const url = normalizeAbsoluteUrl(window.location.href, window.location.origin);
        const title = titleEl ? titleEl.textContent.replace(/\s+/g, ' ').trim() : '';
        const price = priceEl ? parsePrice(priceEl.getAttribute('content') || priceEl.textContent) : 0;
        if (title && price > 0 && url && !seenUrls.has(url)) {
            const unavailFlag = document.querySelector('.product-flags .out-of-stock, .product-unavailable');
            const imgEl = document.querySelector('.product-cover img, img[itemprop="image"]');
            const imageUrl = imgEl ? (imgEl.getAttribute('data-src') || imgEl.src) : null;
            seenUrls.add(url);
            products.push({
                title,
                price,
                url,
                imageUrl: imageUrl || null,
                shop_name: 'Fantasia Personajes',
                is_available: !unavailFlag
            });
        }
    }

    return products;
}

function extractProducts() {
    const store = detectStore(window.location.hostname);
    if (!store) return [];

    const seenUrls = new Set();
    if (store === 'Vinted') return extractVinted(seenUrls);
    if (store === 'Ebay.es') return extractEbay(seenUrls);
    if (store === 'SmythsToys') return extractSmythsToys(seenUrls);
    if (store === 'Fantasia Personajes') return extractFantasia(seenUrls);
    return extractWallapop(seenUrls);
}

function shouldActivateOnPage(store, pathname) {
    if (!store) return false;
    const p = (pathname || '').toLowerCase();
    if (store === 'Wallapop') {
        return p.includes('/search') || p.includes('/app/search') || p.includes('/item/') || p === '/';
    }
    if (store === 'Vinted') {
        return p.includes('/catalog') || p.includes('/items/') || p.includes('/search') || p === '/';
    }
    if (store === 'Ebay.es') {
        return p.includes('/sch/') || p.includes('/b/') || p.includes('/str/') || p.includes('/itm/');
    }
    if (store === 'SmythsToys') {
        return p.includes('/search') || p.includes('/c/') || p.includes('/p/') || p.includes('masters') || p.includes('spielzeug');
    }
    if (store === 'Fantasia Personajes') {
        return p.includes('/busqueda') || p.includes('/buscar') || extractProducts().length > 0;
    }
    return false;
}

function createOracleButton() {
    if (document.getElementById('oraculo-fab')) return;
    const store = detectStore(window.location.hostname);
    const label = store ? `Enviar ${store}` : 'Enviar al Oráculo';

    const fab = document.createElement('div');
    fab.id = 'oraculo-fab';
    fab.innerHTML = `
        <div class="oraculo-fab-button">
            <span class="oraculo-fab-icon">👁️</span>
            <span class="oraculo-fab-text">${label}</span>
        </div>
        <div class="oraculo-fab-counter" id="oraculo-counter">0</div>
    `;

    fab.addEventListener('click', handleSendToOraculo);
    document.body.appendChild(fab);
    updateCounter();
}

function updateCounter() {
    const products = harvestAndAccumulateProducts();
    const counter = document.getElementById('oraculo-counter');
    if (counter) {
        counter.textContent = products.length;
        counter.style.display = products.length > 0 ? 'flex' : 'none';
    }
}

async function handleSendToOraculo() {
    const products = harvestAndAccumulateProducts();

    if (products.length === 0) {
        showNotification('No se encontraron productos en esta página', 'warning');
        return;
    }

    const config = await chrome.storage.sync.get(['serverUrl', 'apiKey']);
    const serverUrl = (config.serverUrl || DEFAULT_SERVER_URL).replace(/\/+$/, '');

    if (!config.apiKey) {
        showNotification('❌ Configura la Clave de la Extensión en el popup del Oráculo', 'error');
        return;
    }

    try {
        const totalChunks = Math.ceil(products.length / SEND_CHUNK_SIZE);
        let totalImported = 0;
        let totalPriceUpdated = 0;

        for (let i = 0; i < totalChunks; i++) {
            const chunk = products.slice(i * SEND_CHUNK_SIZE, (i + 1) * SEND_CHUNK_SIZE);
            const progressLabel = totalChunks > 1 ? ` (lote ${i + 1}/${totalChunks})` : '';
            showNotification(`Enviando ${products.length} productos${progressLabel}...`, 'info');

            const response = await fetch(`${serverUrl}/api/wallapop/import`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Extension-Key': config.apiKey
                },
                body: JSON.stringify({ products: chunk })
            });

            if (!response.ok) {
                throw new Error(`Error ${response.status}`);
            }

            const result = await response.json();
            totalImported += result.imported || 0;
            totalPriceUpdated += result.price_updated || 0;
        }

        const msg = totalPriceUpdated > 0
            ? `✅ ${totalImported} nuevas al Purgatorio · ${totalPriceUpdated} precios actualizados (${products.length} capturados)`
            : `✅ ${totalImported} productos enviados al Purgatorio (${products.length} capturados)`;
        showNotification(msg, 'success');
    } catch (error) {
        console.error('[Oráculo] Error enviando:', error);
        const textData = products.map(p => `${p.title} | ${p.price} | ${p.url}`).join('\n');

        try {
            await navigator.clipboard.writeText(textData);
            showNotification(`📋 Copiado al portapapeles (${products.length} productos). Pégalo en import_wallapop.bat`, 'info');
        } catch (clipError) {
            showNotification('❌ Error de conexión. Revisa que el Oráculo esté activo.', 'error');
        }
    }
}

function showNotification(message, type = 'info') {
    const existing = document.getElementById('oraculo-notification');
    if (existing) existing.remove();

    const notification = document.createElement('div');
    notification.id = 'oraculo-notification';
    notification.className = `oraculo-notification oraculo-notification--${type}`;
    notification.textContent = message;

    document.body.appendChild(notification);
    setTimeout(() => notification.remove(), 4500);
}

let _debounceTimer = null;
let _scrollThrottleTimer = null;

function ensureButtonAndCounter() {
    const store = detectStore(window.location.hostname);
    if (!store) return;

    resetAccumulatorIfRouteChanged();
    const accumulated = harvestAndAccumulateProducts();

    if (shouldActivateOnPage(store, window.location.pathname) || accumulated.length > 0) {
        createOracleButton();
        const counter = document.getElementById('oraculo-counter');
        if (counter) {
            counter.textContent = accumulated.length;
            counter.style.display = accumulated.length > 0 ? 'flex' : 'none';
        }
    }
}

function init() {
    ensureButtonAndCounter();

    const observer = new MutationObserver(() => {
        if (_debounceTimer) clearTimeout(_debounceTimer);
        _debounceTimer = setTimeout(ensureButtonAndCounter, 350);
    });

    if (document.body) {
        observer.observe(document.body, { childList: true, subtree: true });
    }

    window.addEventListener('scroll', () => {
        if (_scrollThrottleTimer) return;
        _scrollThrottleTimer = setTimeout(() => {
            _scrollThrottleTimer = null;
            ensureButtonAndCounter();
        }, 350);
    }, { passive: true });
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
} else {
    init();
}
