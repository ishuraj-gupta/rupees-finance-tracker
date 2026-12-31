// Centralized SaaS Dashboard State, Request Deduplication, CSRF & Retry
let charts = {};
let allTransactions = [];
let currentUser = {};
let currentFilter = 'all';
let activeView = 'overview';
let notificationTimer = null;

const inFlightGets = new Map();
const responseCache = new Map();
const CACHE_TTL_MS = 10000;
let activeRefreshPromise = null;

async function trySilentTokenRefresh() {
    if (activeRefreshPromise) return activeRefreshPromise;
    activeRefreshPromise = (async () => {
        try {
            const res = await fetch('/api/auth/refresh', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRF-Token': getCsrfToken(),
                },
                body: '{}',
                credentials: 'same-origin',
            });
            if (!res.ok) return false;
            const data = await res.json().catch(() => ({}));
            if (data.csrf_token && currentUser) {
                currentUser.csrf_token = data.csrf_token;
            }
            return !!data.success;
        } catch {
            return false;
        } finally {
            activeRefreshPromise = null;
        }
    })();
    return activeRefreshPromise;
}

const VIEW_TITLES = {
    overview: 'Overview',
    transactions: 'Transactions',
    analytics: 'Analytics',
    budgets: 'Budgets',
    'ai-planner': 'AI Budget Planner',
    reports: 'Financial Reports',
    calculators: 'Loan Calculators',
    currency: 'Currency Converter',
    automation: 'Automation',
    'savings-goals': 'Savings Goals',
    'iou-ledger': 'Lending & Borrowing',
    subscription: 'Subscription & Billing',
    settings: 'Settings',
};

const VIEW_ROUTES = {
    overview: '/dashboard',
    transactions: '/transactions',
    analytics: '/analytics',
    budgets: '/budgets',
    'ai-planner': '/ai-budget-planner',
    reports: '/reports',
    calculators: '/calculators',
    currency: '/currency-converter',
    automation: '/automation',
    'savings-goals': '/savings-goals',
    'iou-ledger': '/iou-ledger',
    subscription: '/subscription',
    settings: '/settings',
};

let currentWorkspace = (typeof localStorage !== 'undefined' && localStorage.getItem('rf_workspace') === 'business') ? 'business' : 'personal';

function getCsrfToken() {
    if (currentUser && currentUser.csrf_token) return currentUser.csrf_token;
    const meta = document.querySelector('meta[name="csrf-token"]')?.content || '';
    if (meta) return meta;
    const m = document.cookie.match(/(?:^|;\s*)rf_csrf_token=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
}

async function apiFetch(url, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const headers = new Headers(options.headers || {});
    if (String(url).startsWith('/api/') && !headers.has('X-Workspace')) {
        headers.set('X-Workspace', currentWorkspace);
    }
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
        headers.set('X-CSRF-Token', getCsrfToken());
        if (!headers.has('Content-Type') && options.body && typeof options.body === 'string') {
            headers.set('Content-Type', 'application/json');
        }
    }

    if (method === 'GET' && !options.skipDedupe) {
        if (inFlightGets.has(url)) {
            return inFlightGets.get(url);
        }
    }

    const exec = async (attempt = 0, refreshed = false) => {
        try {
            const res = await fetch(url, { ...options, method, headers, credentials: 'same-origin' });
            if (res.status === 401 && !options.allowUnauthorized) {
                if (!refreshed && url !== '/api/auth/refresh') {
                    const okRefresh = await trySilentTokenRefresh();
                    if (okRefresh) {
                        if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
                            headers.set('X-CSRF-Token', getCsrfToken());
                        }
                        return exec(attempt, true);
                    }
                }
                window.location.href = '/login';
                throw new Error('unauthorized');
            }
            if (method === 'GET' && res.status >= 500 && attempt < 1) {
                await new Promise(r => setTimeout(r, 350));
                return exec(attempt + 1, refreshed);
            }
            const data = await res.json().catch(() => ({}));
            if (method === 'GET' && res.ok) {
                responseCache.set(url, { ts: Date.now(), data });
            }
            return { ok: res.ok, status: res.status, data };
        } catch (err) {
            if (method === 'GET' && err.message !== 'unauthorized' && attempt < 1) {
                await new Promise(r => setTimeout(r, 350));
                return exec(attempt + 1, refreshed);
            }
            throw err;
        } finally {
            if (method === 'GET') inFlightGets.delete(url);
        }
    };

    const promise = exec(0);
    if (method === 'GET' && !options.skipDedupe) {
        inFlightGets.set(url, promise);
    }
    return promise;
}

function escapeHtml(text) {
    return String(text == null ? '' : text)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function formatRupees(amount) {
    const num = Number(amount) || 0;
    const abs = Math.abs(num);
    const sign = num < 0 ? '-' : '';
    if (abs >= 10000000) return sign + '₹' + (abs / 10000000).toFixed(2) + ' Cr';
    if (abs >= 100000) return sign + '₹' + (abs / 100000).toFixed(2) + ' L';
    if (abs >= 1000) return sign + '₹' + abs.toLocaleString('en-IN', { maximumFractionDigits: 2 });
    return sign + '₹' + abs.toFixed(2);
}

function getLocalTodayISO() {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

function formatLocalDateLabel(dateStr) {
    if (!dateStr) return '-';
    const parts = String(dateStr).slice(0, 10).split('-').map(Number);
    if (parts.length !== 3 || parts.some(Number.isNaN)) return escapeHtml(dateStr);
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: '2-digit' });
}

function refreshIcons() {
    if (window.lucide) window.lucide.createIcons();
}

function closeNavMenus() {
    document.querySelectorAll('.glass-dropdown-menu.open').forEach(menu => menu.classList.remove('open'));
    document.querySelectorAll('[aria-expanded="true"]').forEach(btn => btn.setAttribute('aria-expanded', 'false'));
}

function toggleNavDropdown(menuId, triggerBtn) {
    const menu = document.getElementById(menuId);
    if (!menu) return;
    const willOpen = !menu.classList.contains('open');
    closeNavMenus();
    toggleMobileNav(false);
    if (willOpen) {
        menu.classList.add('open');
        if (triggerBtn) triggerBtn.setAttribute('aria-expanded', 'true');
        window.RupeesMotion?.positionOriginMenu(menu, triggerBtn);
    }
}

function toggleMobileNav(forceState) {
    const drawer = document.getElementById('mobileGlassDrawer');
    const toggleBtn = document.getElementById('mobileMenuToggle');
    if (!drawer) return;
    const open = typeof forceState === 'boolean' ? forceState : !drawer.classList.contains('open');
    if (open) {
        closeNavMenus();
        toggleMobileBottomSheet(false);
    }
    drawer.classList.toggle('open', open);
    if (toggleBtn) toggleBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
}

function toggleMobileBottomSheet(forceState) {
    const sheet = document.getElementById('mobileBottomSheet');
    const backdrop = document.getElementById('mobileSheetBackdrop');
    const moreBtn = document.getElementById('mobileMoreBtn');
    if (!sheet) return;
    const open = typeof forceState === 'boolean' ? forceState : !sheet.classList.contains('open');
    if (open) {
        closeNavMenus();
        toggleMobileNav(false);
    }
    sheet.classList.toggle('open', open);
    if (backdrop) backdrop.classList.toggle('open', open);
    if (moreBtn) {
        moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
        moreBtn.classList.toggle('active', open);
    }
}

function navigateView(event, viewName, routePath) {
    if (event && (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button === 1)) {
        return true;
    }
    if (event) event.preventDefault();
    closeNavMenus();
    toggleMobileNav(false);
    toggleMobileBottomSheet(false);
    showView(viewName, true);
    const targetRoute = routePath || VIEW_ROUTES[viewName] || '/dashboard';
    if (window.location.pathname !== targetRoute) {
        history.pushState({ view: viewName }, '', targetRoute);
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
    return false;
}

function updateNotificationsMenu() {
    const list = document.getElementById('notifList');
    const dot = document.getElementById('notifDot');
    if (!list) return;
    const items = [];
    if (typeof currentEntitlements !== 'undefined' && currentEntitlements) {
        if (currentEntitlements.subscription_notice) {
            items.push({ title: 'Subscription Notice', body: currentEntitlements.subscription_notice });
        } else if (!currentEntitlements.is_admin && currentEntitlements.plan_id === 'free') {
            items.push({ title: 'Free Plan Active', body: 'Upgrade to Pro ($6/mo) to unlock AI Daily, Weekly & Monthly budgeting.' });
        }
    }
    if (dot) dot.classList.toggle('hidden', items.length === 0);
    if (items.length === 0) {
        list.innerHTML = `<div class="notif-empty">You're all caught up. No pending alerts.</div>`;
        return;
    }
    list.innerHTML = items.map(it => `<div class="notif-item"><strong>${escapeHtml(it.title)}</strong><span>${escapeHtml(it.body)}</span></div>`).join('');
}

document.addEventListener('click', event => {
    const insideNav = event.target.closest('.fnav-dropdown');
    const insideDrawer = event.target.closest('#mobileGlassDrawer');
    const insideSheet = event.target.closest('#mobileBottomSheet');
    const isToggle = event.target.closest('#mobileMenuToggle');
    const isMore = event.target.closest('#mobileMoreBtn');
    if (!insideNav) closeNavMenus();
    if (!insideDrawer && !isToggle) toggleMobileNav(false);
    if (!insideSheet && !isMore) toggleMobileBottomSheet(false);
});

document.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
        closeNavMenus();
        toggleMobileNav(false);
        toggleMobileBottomSheet(false);
        if (typeof closeSavingsEntryModal === 'function') closeSavingsEntryModal();
        if (typeof closeIouRepayModal === 'function') closeIouRepayModal();
    }
});

window.addEventListener('popstate', () => {
    const path = window.location.pathname;
    const matched = Object.entries(VIEW_ROUTES).find(([, route]) => route === path);
    const viewName = matched ? matched[0] : (typeof INITIAL_VIEW !== 'undefined' ? INITIAL_VIEW : 'overview');
    showView(viewName, true);
});

async function init() {
    const dateInput = document.getElementById('date');
    if (dateInput && !dateInput.value) dateInput.value = getLocalTodayISO();

    const budgetMonthInput = document.getElementById('budgetMonth');
    if (budgetMonthInput && !budgetMonthInput.value) budgetMonthInput.value = getLocalTodayISO().slice(0, 7);

    const aiMonthInput = document.getElementById('aiMonthYear');
    if (aiMonthInput && !aiMonthInput.value) aiMonthInput.value = getLocalTodayISO().slice(0, 7);

    await checkAuth();
    updateCategories();
    loadActiveAnnouncements();

    const hashView = (window.location.hash || '').replace('#', '').trim();
    const startView = hashView && VIEW_TITLES[hashView] ? hashView : (typeof INITIAL_VIEW !== 'undefined' ? INITIAL_VIEW : 'overview');
    showView(startView, true);

    await loadAllData();

    if (typeof Chart !== 'undefined') {
        Chart.defaults.font.family = "'Inter', -apple-system, BlinkMacSystemFont, sans-serif";
        Chart.defaults.color = '#64748B';
        Chart.defaults.plugins.tooltip.callbacks.label = function(context) {
            const label = context.dataset.label ? `${context.dataset.label}: ` : (context.label ? `${context.label}: ` : '');
            const value = (typeof context.parsed === 'object' && context.parsed !== null)
                ? context.parsed.y
                : context.parsed;
            return label + formatRupees(value);
        };
    }
    refreshIcons();
}

async function checkAuth() {
    try {
        const res = await apiFetch('/api/auth/me', { skipDedupe: true });
        if (!res.ok) {
            window.location.href = '/login';
            return;
        }
        const userData = res.data;
        currentUser = userData;
        if (userData.entitlements) currentEntitlements = userData.entitlements;

        const metaTag = document.querySelector('meta[name="csrf-token"]');
        if (metaTag && userData.csrf_token) metaTag.content = userData.csrf_token;

        document.getElementById('userName').textContent = userData.username;
        const pName = document.getElementById('profileMenuName');
        if (pName) pName.textContent = userData.username;
        const mSummary = document.getElementById('mobileUserSummary');
        if (mSummary) mSummary.textContent = `${userData.username} · ${userData.email || ''}`;
        document.getElementById('userEmail').textContent = userData.email || '';
        document.getElementById('userAvatar').textContent = (userData.username || 'U').charAt(0).toUpperCase();
        updateNotificationsMenu();

        // Populate settings inputs if present
        const su = document.getElementById('settingsUsername');
        const se = document.getElementById('settingsEmail');
        const si = document.getElementById('settingsIncome');
        const sg = document.getElementById('settingsGoal');
        if (su) su.value = userData.username || '';
        if (se) se.value = userData.email || '';
        if (si && userData.default_monthly_income != null) si.value = userData.default_monthly_income;
        if (sg) sg.value = userData.financial_goal || '';

        const delLabel = document.getElementById('deleteAccountConfirmLabel');
        const delInput = document.getElementById('deleteAccountPassword');
        if (delLabel && delInput && userData.auth_provider === 'google') {
            delLabel.textContent = 'Type DELETE to confirm permanent deletion';
            delInput.type = 'text';
            delInput.placeholder = 'DELETE';
        }
        if (typeof loadActiveSessions === 'function') loadActiveSessions();

        const aiInc = document.getElementById('aiIncome');
        if (aiInc && !aiInc.value && userData.default_monthly_income) {
            aiInc.value = userData.default_monthly_income;
        }
    } catch (error) {
        if (error.message !== 'unauthorized') window.location.href = '/login';
    }
}

async function logout() {
    try {
        await apiFetch('/api/logout', { method: 'POST', allowUnauthorized: true });
    } finally {
        clearOfflineSnapshotOnLogout();
        window.location.href = '/login';
    }
}

function showView(viewName, skipHash = false) {
    if (!document.getElementById(viewName + 'View')) viewName = 'overview';
    activeView = viewName;

    document.querySelectorAll('.saas-view').forEach(v => v.classList.remove('active'));
    document.querySelectorAll('.fnav-link[data-view], .glass-menu-item[data-view], .mobile-nav-item[data-view], .dock-item[data-view]').forEach(el => {
        el.classList.toggle('active', el.dataset.view === viewName);
    });
    const toolsBtn = document.getElementById('toolsDropdownBtn');
    if (toolsBtn) {
        toolsBtn.classList.toggle('active', ['reports', 'calculators', 'currency', 'savings-goals', 'iou-ledger'].includes(viewName));
    }
    window.RupeesMotion?.syncTabPill(document.querySelector('.fnav-center'), '.fnav-link.active');

    const target = document.getElementById(viewName + 'View');
    if (target) target.classList.add('active');

    document.title = `${VIEW_TITLES[viewName] || 'Overview'} — Rupees Finance Tracker`;

    if (!skipHash && VIEW_ROUTES[viewName] && window.location.pathname !== VIEW_ROUTES[viewName]) {
        history.replaceState({ view: viewName }, '', VIEW_ROUTES[viewName]);
    }

    closeNavMenus();
    toggleMobileNav(false);

    if (viewName === 'overview') {
        if (charts.monthly) charts.monthly.resize();
        if (charts.category) charts.category.resize();
    } else if (viewName === 'transactions') {
        renderFullTransactions();
    } else if (viewName === 'analytics' && typeof loadAnalyticsView === 'function') {
        loadAnalyticsView();
    } else if (viewName === 'currency' && typeof loadExchangeRates === 'function') {
        loadExchangeRates();
    } else if (viewName === 'budgets' && typeof loadBudgetProgress === 'function') {
        loadBudgetProgress();
    } else if (viewName === 'ai-planner' && typeof loadAIBudgetHistory === 'function') {
        loadAIBudgetHistory();
    } else if (viewName === 'reports' && typeof loadReportsView === 'function') {
        loadReportsView();
    } else if (viewName === 'automation' && typeof loadAutomationOverview === 'function') {
        loadAutomationOverview();
    } else if (viewName === 'savings-goals' && typeof loadSavingsGoalsView === 'function') {
        loadSavingsGoalsView();
    } else if (viewName === 'iou-ledger' && typeof loadIouLedgerView === 'function') {
        loadIouLedgerView();
    } else if (viewName === 'subscription' && typeof loadSubscriptionView === 'function') {
        loadSubscriptionView();
    }
    refreshIcons();
}

async function refreshActiveView() {
    await checkAuth();
    await loadAllData();
    showView(activeView, true);
    showNotification('Workspace refreshed.');
}

function updateCategories() {
    const type = document.getElementById('type').value;
    const categorySelect = document.getElementById('category');
    categorySelect.innerHTML = '';
    (categories[type] || []).forEach(cat => {
        const opt = document.createElement('option');
        opt.value = cat;
        opt.textContent = cat;
        categorySelect.appendChild(opt);
    });
}

function showNotification(message, type = 'success', duration = 3200) {
    const notification = document.getElementById('notification');
    const text = document.getElementById('notification-text');
    if (!notification || !text) return;
    text.textContent = message;
    notification.className = `notification ${type} show`;
    if (notificationTimer) clearTimeout(notificationTimer);
    notificationTimer = setTimeout(() => notification.classList.remove('show'), duration);
}

const LEGACY_OFFLINE_CACHE_KEY = 'rf_offline_snapshot_v1';
const LEGACY_PENDING_TX_KEY = 'rf_pending_transactions_v1';
const BIOMETRIC_PREF_KEY = 'rf_android_biometric_lock';

function getActiveStorageUserId() {
    return (currentUser && (currentUser.id || currentUser.user_id)) ? String(currentUser.id || currentUser.user_id) : '';
}

function getOfflineCacheKey() {
    const uid = getActiveStorageUserId();
    return uid ? `rf_offline_snapshot_v2_${uid}` : '';
}

function getPendingTxKey() {
    const uid = getActiveStorageUserId();
    return uid ? `rf_pending_transactions_v2_${uid}` : '';
}

function clearOfflineSnapshotOnLogout() {
    try {
        // Remove legacy shared keys, active user's pending queue, and any cached read snapshots
        // so shared devices never expose financial records across accounts.
        localStorage.removeItem(LEGACY_OFFLINE_CACHE_KEY);
        localStorage.removeItem(LEGACY_PENDING_TX_KEY);
        const key = getOfflineCacheKey();
        if (key) localStorage.removeItem(key);
        const pendingKey = getPendingTxKey();
        if (pendingKey) localStorage.removeItem(pendingKey);
        const toRemove = [];
        for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i);
            if (k && k.startsWith('rf_offline_snapshot_v2_')) toRemove.push(k);
        }
        toRemove.forEach(k => localStorage.removeItem(k));
        sessionStorage.removeItem('rf_biometric_unlocked');
    } catch {}
}

function createClientRequestId() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
        return window.crypto.randomUUID();
    }
    return 'rf_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 10);
}

function getPendingTransactions() {
    const key = getPendingTxKey();
    if (!key) return [];
    try {
        const items = JSON.parse(localStorage.getItem(key) || '[]');
        const uid = getActiveStorageUserId();
        return Array.isArray(items) ? items.filter(it => !it.owner_user_id || it.owner_user_id === uid) : [];
    } catch { return []; }
}

function savePendingTransactions(items) {
    const key = getPendingTxKey();
    if (!key) return;
    const uid = getActiveStorageUserId();
    try {
        const scoped = (items || []).map(it => ({ ...it, owner_user_id: uid }));
        localStorage.setItem(key, JSON.stringify(scoped));
    } catch {}
}

function updateOfflineBanner(isOffline, messageOverride = '') {
    const banner = document.getElementById('offlineStatusBanner');
    const textEl = document.getElementById('offlineStatusText');
    if (!banner || !textEl) return;
    const pendingCount = getPendingTransactions().length;
    if (!isOffline && pendingCount === 0) {
        banner.style.display = 'none';
        return;
    }
    if (messageOverride) {
        textEl.textContent = messageOverride;
    } else if (isOffline) {
        let lastSync = 'previously saved';
        try {
            const cacheKey = getOfflineCacheKey();
            const snap = cacheKey ? JSON.parse(localStorage.getItem(cacheKey) || '{}') : {};
            if (snap.syncedAt) lastSync = new Date(snap.syncedAt).toLocaleString('en-IN');
        } catch {}
        textEl.textContent = `Offline — Showing cached data (${lastSync})${pendingCount ? ` · ${pendingCount} pending sync` : ''}`;
    } else if (pendingCount > 0) {
        textEl.textContent = `${pendingCount} offline transaction(s) pending synchronization.`;
    }
    banner.style.display = 'block';
}

let _flushingPendingTx = false;

async function flushPendingTransactions() {
    if (!navigator.onLine || _flushingPendingTx) return;
    const uid = getActiveStorageUserId();
    if (!uid) return;
    const pending = getPendingTransactions();
    if (!pending.length) return;
    _flushingPendingTx = true;
    try {
        const remaining = [];
        let droppedCount = 0;
        for (const item of pending) {
            if (item.owner_user_id && item.owner_user_id !== uid) continue;
            try {
                const { owner_user_id, pending_sync, ...payload } = item;
                const { ok, status, data } = await apiFetch('/api/transaction', {
                    method: 'POST',
                    body: JSON.stringify(payload),
                });
                if (ok && data && data.success) {
                    continue;
                }
                if (status >= 400 && status < 500 && status !== 408 && status !== 429) {
                    droppedCount += 1;
                    continue;
                }
                remaining.push(item);
            } catch {
                remaining.push(item);
            }
        }
        savePendingTransactions(remaining);
        if (droppedCount > 0) {
            showNotification(`${droppedCount} invalid offline entry(s) could not be saved and were removed from the queue.`, 'warning');
        }
        if (remaining.length + droppedCount < pending.length) {
            showNotification(`Synchronized ${pending.length - remaining.length - droppedCount} offline entry(s).`);
            await loadAllData();
        }
        updateOfflineBanner(!navigator.onLine);
    } finally {
        _flushingPendingTx = false;
    }
}

async function retryConnectivitySync() {
    updateOfflineBanner(!navigator.onLine);
    await flushPendingTransactions();
    await loadAllData();
}

async function addTransaction() {
    const amountInput = document.getElementById('amount');
    const amount = parseFloat(amountInput.value);
    const type = document.getElementById('type').value;
    const category = document.getElementById('category').value;
    const date = document.getElementById('date').value;
    const description = document.getElementById('description').value.trim();

    if (!amount || amount <= 0) {
        showNotification('Enter a valid amount in ₹.', 'error');
        amountInput.focus();
        return;
    }
    if (!date) {
        showNotification('Select a transaction date.', 'error');
        return;
    }

    const payload = { type, amount, category, date, description, client_request_id: createClientRequestId() };

    if (!navigator.onLine) {
        const pending = getPendingTransactions();
        pending.push({ ...payload, pending_sync: true });
        savePendingTransactions(pending);
        amountInput.value = '';
        document.getElementById('description').value = '';
        updateOfflineBanner(true);
        showNotification('Offline: saved to pending sync queue (not yet confirmed on server).', 'warning');
        return;
    }

    const btn = document.getElementById('addTxBtn');
    if (btn) btn.disabled = true;
    try {
        const { ok, data } = await apiFetch('/api/transaction', {
            method: 'POST',
            body: JSON.stringify(payload)
        });
        if (ok && data.success) {
            amountInput.value = '';
            document.getElementById('description').value = '';
            showNotification(`Added ${type} of ₹${amount.toLocaleString('en-IN', { minimumFractionDigits: 2 })}.`);
            await loadAllData();
        } else {
            showNotification(data.error || 'Could not save transaction.', 'error');
        }
    } catch {
        const pending = getPendingTransactions();
        pending.push({ ...payload, pending_sync: true });
        savePendingTransactions(pending);
        updateOfflineBanner(true);
        showNotification('Network unavailable: queued transaction cleanly for idempotent retry.', 'warning');
    } finally {
        if (btn) btn.disabled = false;
    }
}

function openEditModal(id) {
    const tx = allTransactions.find(t => Number(t.id) === Number(id));
    if (!tx) return;
    document.getElementById('editTxId').value = tx.id;
    document.getElementById('editTxType').value = tx.type;
    populateEditCategories(tx.category);
    document.getElementById('editTxAmount').value = tx.amount;
    document.getElementById('editTxDate').value = tx.date;
    document.getElementById('editTxDesc').value = tx.description || '';
    document.getElementById('editTxModal').classList.add('open');
}

function populateEditCategories(selectedCategory = null) {
    const type = document.getElementById('editTxType').value;
    const sel = document.getElementById('editTxCategory');
    sel.innerHTML = '';
    (categories[type] || []).forEach(cat => {
        const opt = document.createElement('option');
        opt.value = cat;
        opt.textContent = cat;
        if (selectedCategory && cat === selectedCategory) opt.selected = true;
        sel.appendChild(opt);
    });
}

function closeEditModal() {
    document.getElementById('editTxModal').classList.remove('open');
}

async function saveTransactionEdit(event) {
    event.preventDefault();
    const id = document.getElementById('editTxId').value;
    const btn = document.getElementById('saveEditTxBtn');
    btn.disabled = true;
    try {
        const payload = {
            type: document.getElementById('editTxType').value,
            amount: parseFloat(document.getElementById('editTxAmount').value),
            category: document.getElementById('editTxCategory').value,
            date: document.getElementById('editTxDate').value,
            description: document.getElementById('editTxDesc').value.trim(),
        };
        const { ok, data } = await apiFetch(`/api/transaction/${id}`, {
            method: 'PUT',
            body: JSON.stringify(payload),
        });
        if (ok && data.success) {
            closeEditModal();
            showNotification('Transaction updated.');
            await loadAllData();
        } else {
            showNotification(data.error || 'Update failed.', 'error');
        }
    } finally {
        btn.disabled = false;
    }
}

async function deleteTransaction(id) {
    if (!confirm('Delete this transaction?')) return;
    const { ok, data } = await apiFetch(`/api/transaction/${id}`, { method: 'DELETE' });
    if (ok && data.success) {
        showNotification('Transaction deleted.');
        await loadAllData();
    } else {
        showNotification(data.error || 'Could not delete transaction.', 'error');
    }
}

async function loadAllData() {
    try {
        const [txRes, statsRes, monthlyRes] = await Promise.all([
            apiFetch('/api/transactions'),
            apiFetch('/api/stats'),
            apiFetch('/api/monthly'),
        ]);
        allTransactions = txRes.data.transactions || [];
        try {
            // Remove any legacy un-namespaced snapshot so cross-account cache leakage cannot occur.
            localStorage.removeItem(LEGACY_OFFLINE_CACHE_KEY);
            const cacheKey = getOfflineCacheKey();
            if (cacheKey) {
                localStorage.setItem(cacheKey, JSON.stringify({
                    owner_user_id: getActiveStorageUserId(),
                    syncedAt: new Date().toISOString(),
                    transactions: allTransactions,
                    stats: statsRes.data,
                    monthly: monthlyRes.data,
                }));
            }
        } catch {}
        updateOfflineBanner(false);
        updateStats(statsRes.data);
        updateCharts(statsRes.data, monthlyRes.data);
        filterTransactions(currentFilter);
        if (activeView === 'transactions') renderFullTransactions();
        loadOverviewGoalIouStrip();
        loadRecurringRules();
    } catch (error) {
        if (error.message !== 'unauthorized') {
            try {
                const cacheKey = getOfflineCacheKey();
                const uid = getActiveStorageUserId();
                const snap = cacheKey ? JSON.parse(localStorage.getItem(cacheKey) || 'null') : null;
                if (snap && snap.stats && (!snap.owner_user_id || snap.owner_user_id === uid)) {
                    allTransactions = snap.transactions || [];
                    updateStats(snap.stats);
                    updateCharts(snap.stats, snap.monthly || {});
                    filterTransactions(currentFilter);
                    updateOfflineBanner(true);
                    return;
                }
            } catch {}
            showNotification('Unable to load financial data.', 'error');
        }
    }
}

window.addEventListener('online', () => {
    updateOfflineBanner(false);
    flushPendingTransactions();
});
window.addEventListener('offline', () => updateOfflineBanner(true));

async function promptBiometricUnlock() {
    const overlay = document.getElementById('biometricLockOverlay');
    const plugin = window.Capacitor?.Plugins?.RupeesNative;
    if (!plugin?.authenticateBiometric) {
        if (overlay) overlay.style.display = 'none';
        return;
    }
    try {
        const res = await plugin.authenticateBiometric({
            title: 'Unlock Rupees Finance',
            subtitle: 'Confirm your identity to access your private financial workspace',
        });
        if (res && res.authenticated && overlay) {
            overlay.style.display = 'none';
            sessionStorage.setItem('rf_biometric_unlocked', '1');
        }
    } catch {
        showNotification('Biometric verification cancelled or failed.', 'error');
    }
}

async function initAndroidEnhancements() {
    const nativePlugin = window.Capacitor?.Plugins?.RupeesNative;
    if (!window.Capacitor?.isNativePlatform?.() || !nativePlugin) return;
    document.body.classList.add('is-android-app');
    const shareBtn = document.getElementById('shareReportBtn');
    if (shareBtn) shareBtn.style.display = 'inline-flex';
    const bioRow = document.getElementById('biometricSettingRow');
    const bioToggle = document.getElementById('biometricLockToggle');
    try {
        const bioAvail = await nativePlugin.isBiometricAvailable();
        if (bioAvail && bioAvail.available && bioRow) {
            bioRow.style.display = 'block';
            const enabled = localStorage.getItem(BIOMETRIC_PREF_KEY) === '1';
            if (bioToggle) bioToggle.checked = enabled;
            if (enabled && sessionStorage.getItem('rf_biometric_unlocked') !== '1') {
                const overlay = document.getElementById('biometricLockOverlay');
                if (overlay) overlay.style.display = 'flex';
                promptBiometricUnlock();
            }
        }
    } catch {}
}

window.addEventListener('DOMContentLoaded', () => {
    initAndroidEnhancements();
    updateOfflineBanner(!navigator.onLine);
});

function updateStats(stats) {
    if (!stats || !stats.totals) return;
    document.getElementById('total-income').textContent = formatRupees(stats.totals.income);
    document.getElementById('total-expense').textContent = formatRupees(stats.totals.expense);
    document.getElementById('total-savings').textContent = formatRupees(stats.totals.savings);
    document.getElementById('fy-savings').textContent = formatRupees(stats.financial_year.savings);
    document.getElementById('monthly-income').textContent = 'Monthly avg: ' + formatRupees(stats.averages.monthly_income);
    document.getElementById('monthly-expense').textContent = 'Monthly avg: ' + formatRupees(stats.averages.monthly_expense);
    document.getElementById('savings-rate').textContent = 'Savings rate: ' + stats.metrics.savings_rate + '%';

    const fyText = 'FY ' + (stats.financial_year.year || '');
    document.getElementById('fy-year').textContent = fyText;
    const headerFy = document.getElementById('headerFyBadge');
    if (headerFy && stats.financial_year.year) headerFy.textContent = `${fyText} · INR`;

    const deltas = stats.mom_deltas || {};
    const setDelta = (id, pct, invertGood) => {
        const el = document.getElementById(id);
        if (!el) return;
        if (pct == null || Number.isNaN(Number(pct))) {
            el.style.display = 'none';
            return;
        }
        const n = Number(pct);
        const arrow = n >= 0 ? '↑' : '↓';
        const isGood = invertGood ? n <= 0 : n >= 0;
        el.className = `mom-delta ${isGood ? 'is-good' : 'is-bad'}`;
        el.textContent = `${arrow} ${Math.abs(n).toFixed(1)}% MoM`;
        el.style.display = 'inline-block';
    };
    setDelta('mom-income', deltas.income_pct, false);
    setDelta('mom-expense', deltas.expense_pct, true);
    setDelta('mom-savings', deltas.savings_pct, false);

    document.getElementById('emergency-fund').textContent = Number(stats.metrics.emergency_fund_months).toFixed(1);
    document.getElementById('savings-ratio').textContent = Math.max(0, stats.metrics.savings_ratio * 100).toFixed(0) + '%';
    document.getElementById('gst-paid').textContent = formatRupees(stats.totals.gst_paid);
    document.getElementById('transaction-count').textContent = stats.transaction_counts.total;

    document.getElementById('emergency-fund-bar').style.width = Math.max(0, Math.min(100, stats.metrics.emergency_fund_months * 10)) + '%';
    document.getElementById('savings-ratio-bar').style.width = Math.max(0, Math.min(100, stats.metrics.savings_ratio * 100)) + '%';
    window.RupeesMotion?.revealContent(document.getElementById('kpiGrid'));
}

function updateCharts(stats, monthlyData) {
    if (typeof Chart === 'undefined') return;
    const mCanvas = document.getElementById('monthlyChart');
    if (mCanvas) {
        if (charts.monthly) charts.monthly.destroy();
        charts.monthly = new Chart(mCanvas.getContext('2d'), {
            type: 'bar',
            data: {
                labels: monthlyData.months || [],
                datasets: [
                    { label: 'Income', data: monthlyData.income || [], backgroundColor: '#1B9B0C', borderRadius: 4, barPercentage: 0.6 },
                    { label: 'Expenses', data: monthlyData.expense || [], backgroundColor: '#CB1127', borderRadius: 4, barPercentage: 0.6 },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: 'top', align: 'end', labels: { boxWidth: 10, padding: 14, usePointStyle: true } } },
                scales: {
                    x: { grid: { display: false }, border: { display: false } },
                    y: { beginAtZero: true, border: { display: false }, grid: { color: '#F1F5F9' }, ticks: { callback: v => formatRupees(v) } },
                },
            },
        });
    }

    const cCanvas = document.getElementById('categoryChart');
    const emptyOverlay = document.getElementById('categoryChartEmpty');
    if (cCanvas) {
        if (charts.category) charts.category.destroy();
        const expenseCategories = (stats && stats.categories && stats.categories.expense) || {};
        const labels = Object.keys(expenseCategories).slice(0, 8);
        const data = labels.map(l => expenseCategories[l]);
        if (emptyOverlay) emptyOverlay.style.display = labels.length === 0 ? 'flex' : 'none';
        charts.category = new Chart(cCanvas.getContext('2d'), {
            type: 'doughnut',
            data: {
                labels,
                datasets: [{
                    data,
                    backgroundColor: ['#000078', '#F49437', '#1B9B0C', '#CB1127', '#1D4ED8', '#0D9488', '#64748B', '#6366F1'],
                    borderWidth: 2,
                    borderColor: '#FFFFFF',
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: 'right', labels: { boxWidth: 10, padding: 12, usePointStyle: true } } },
                cutout: '64%',
            },
        });
    }
}

function focusAddTransaction() {
    if (typeof showView === 'function') showView('overview');
    const amtEl = document.getElementById('amount');
    if (amtEl) {
        amtEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
        amtEl.focus();
    }
}

async function loadOverviewGoalIouStrip() {
    const strip = document.getElementById('overviewGoalIouStrip');
    if (!strip) return;
    try {
        const [gRes, iRes] = await Promise.all([
            apiFetch('/api/savings/goals'),
            apiFetch('/api/iou/transactions?filter=all'),
        ]);
        const goals = (gRes.ok && gRes.data?.goals) ? gRes.data.goals.filter(g => g.status === 'active') : [];
        const iSummary = (iRes.ok && iRes.data?.summary) ? iRes.data.summary : null;
        const cards = [];
        if (goals.length) {
            const top = goals[0];
            cards.push(`
                <div class="highlight-pill-card">
                    <div>
                        <div class="kpi-label">Top Goal · ${escapeHtml(top.name)}</div>
                        <div style="font-size:0.88rem; font-weight:600; margin-top:2px;">${formatRupees(top.current_amount)} / ${formatRupees(top.target_amount)} (${top.progress_pct}%)</div>
                    </div>
                    <button type="button" class="btn btn-secondary btn-xs" onclick="showView('savings-goals')">Goals →</button>
                </div>`);
        }
        if (iSummary && ((iSummary.pending_verifications || 0) > 0 || (iSummary.overdue_count || 0) > 0 || (iSummary.outstanding_receivables || 0) > 0)) {
            cards.push(`
                <div class="highlight-pill-card">
                    <div>
                        <div class="kpi-label">IOU Ledger</div>
                        <div style="font-size:0.88rem; font-weight:600; margin-top:2px;">${iSummary.pending_verifications || 0} pending · ${iSummary.overdue_count || 0} overdue · ${formatRupees(iSummary.outstanding_receivables || 0)} due</div>
                    </div>
                    <button type="button" class="btn btn-secondary btn-xs" onclick="showView('iou-ledger')">IOUs →</button>
                </div>`);
        }
        if (cards.length) {
            strip.innerHTML = cards.join('');
            strip.style.display = 'grid';
        } else {
            strip.style.display = 'none';
        }
    } catch {}
}

function buildTransactionTableHtml(transactions) {
    if (!transactions || transactions.length === 0) {
        return `
            <div class="empty-state">
                <i data-lucide="receipt" class="icon-lg"></i>
                <h3>No transactions recorded</h3>
                <p>Add an income or expense entry to populate your ledger.</p>
                <button type="button" class="btn btn-primary btn-sm" style="margin-top:10px;" onclick="focusAddTransaction()">+ Add your first transaction</button>
            </div>`;
    }

    let rowsHtml = '';
    let mobileCardsHtml = '';
    transactions.forEach(t => {
        const formattedDate = formatLocalDateLabel(t.date);
        const safeDesc = escapeHtml(t.description || '—');
        const safeCategory = escapeHtml(t.category);
        const isIncome = t.type === 'income';
        const formattedAmt = Number(t.amount || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        const actionsHtml = `
            <button type="button" class="icon-edit-btn" onclick="repeatTransaction(${Number(t.id)})" title="Repeat" aria-label="Repeat transaction">
                <i data-lucide="repeat" class="icon-xs"></i>
            </button>
            <button type="button" class="icon-edit-btn" onclick="openEditModal(${Number(t.id)})" title="Edit" aria-label="Edit transaction">
                <i data-lucide="pencil" class="icon-xs"></i>
            </button>
            <button type="button" class="icon-delete-btn" onclick="deleteTransaction(${Number(t.id)})" title="Delete" aria-label="Delete transaction">
                <i data-lucide="trash-2" class="icon-xs"></i>
            </button>`;

        rowsHtml += `
            <tr>
                <td class="tabular-nums">${formattedDate}</td>
                <td>${safeDesc}</td>
                <td><span class="category-chip">${safeCategory}</span></td>
                <td><span class="type-badge ${isIncome ? 'income' : 'expense'}">${isIncome ? 'Income' : 'Expense'}</span></td>
                <td class="col-right amount-cell ${isIncome ? 'income' : 'expense'}">${isIncome ? '+' : '−'}₹${formattedAmt}</td>
                <td class="col-actions">${actionsHtml}</td>
            </tr>`;

        mobileCardsHtml += `
            <div class="tx-mobile-card">
                <div class="tx-mobile-left">
                    <div class="tx-mobile-title">${safeDesc}</div>
                    <div class="tx-mobile-meta"><span class="category-chip">${safeCategory}</span><span class="tabular-nums">${formattedDate}</span></div>
                </div>
                <div class="tx-mobile-right">
                    <div class="tx-mobile-amt tabular-nums ${isIncome ? 'income' : 'expense'}">${isIncome ? '+' : '−'}₹${formattedAmt}</div>
                    <div class="tx-mobile-actions">${actionsHtml}</div>
                </div>
            </div>`;
    });

    return `
        <div class="tx-responsive-wrap">
            <div class="table-scroll">
                <table class="data-table">
                    <thead>
                        <tr>
                            <th>Date</th>
                            <th>Description</th>
                            <th>Category</th>
                            <th>Type</th>
                            <th class="col-right">Amount (₹)</th>
                            <th class="col-actions"><span class="sr-only">Actions</span></th>
                        </tr>
                    </thead>
                    <tbody>${rowsHtml}</tbody>
                </table>
            </div>
            <div class="tx-mobile-list">${mobileCardsHtml}</div>
        </div>`;
}

function filterTransactions(filter) {
    currentFilter = filter || 'all';
    let filtered = [...allTransactions];
    const currentMonthPrefix = getLocalTodayISO().slice(0, 7);
    if (currentFilter === 'income') filtered = filtered.filter(t => t.type === 'income');
    else if (currentFilter === 'expense') filtered = filtered.filter(t => t.type === 'expense');
    else if (currentFilter === 'month') filtered = filtered.filter(t => (t.date || '').startsWith(currentMonthPrefix));

    const container = document.getElementById('transactions-container');
    if (container) {
        container.innerHTML = buildTransactionTableHtml(filtered.slice(0, 15));
        window.RupeesMotion?.revealContent(container);
        refreshIcons();
    }
}

function setQuickTxAmount(val) {
    const amtEl = document.getElementById('amount');
    if (amtEl) {
        amtEl.value = val;
        amtEl.focus();
    }
}

function repeatTransaction(txId) {
    const tx = allTransactions.find(t => Number(t.id) === Number(txId));
    if (!tx) return;
    if (typeof showView === 'function') showView('overview');
    const typeEl = document.getElementById('type');
    if (typeEl) {
        typeEl.value = tx.type === 'income' ? 'income' : 'expense';
        if (typeof updateCategories === 'function') updateCategories();
    }
    const catEl = document.getElementById('category');
    if (catEl && tx.category) catEl.value = tx.category;
    const amtEl = document.getElementById('amount');
    if (amtEl) amtEl.value = Number(tx.amount || 0);
    const descEl = document.getElementById('description');
    if (descEl) descEl.value = tx.description || '';
    const dateEl = document.getElementById('date');
    if (dateEl) dateEl.value = getLocalTodayISO();
    if (amtEl) amtEl.focus();
    showNotification('Transaction copied to Add form.');
}

function renderFullTransactions() {
    const container = document.getElementById('fullTransactionsContainer');
    if (!container) return;
    const catEl = document.getElementById('txCategoryFilter');
    if (catEl) {
        const prev = catEl.value || 'all';
        const cats = Array.from(new Set(allTransactions.map(t => t.category).filter(Boolean))).sort();
        catEl.innerHTML = '<option value="all">All categories</option>' +
            cats.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
        if (cats.includes(prev)) catEl.value = prev;
    }
    const search = (document.getElementById('txSearchInput')?.value || '').trim().toLowerCase();
    const typeFilter = document.getElementById('txTypeFilter')?.value || 'all';
    const catFilter = catEl?.value || 'all';
    const sortOrder = document.getElementById('txSortOrder')?.value || 'newest';
    const fromDate = document.getElementById('txFromDate')?.value || '';
    const toDate = document.getElementById('txToDate')?.value || '';

    let rows = [...allTransactions];
    if (typeFilter !== 'all') rows = rows.filter(t => t.type === typeFilter);
    if (catFilter !== 'all') rows = rows.filter(t => t.category === catFilter);
    if (fromDate) rows = rows.filter(t => (t.date || '') >= fromDate);
    if (toDate) rows = rows.filter(t => (t.date || '') <= toDate);
    if (search) {
        rows = rows.filter(t =>
            (t.description || '').toLowerCase().includes(search) ||
            (t.category || '').toLowerCase().includes(search)
        );
    }
    if (sortOrder === 'amount_desc') rows.sort((a, b) => Number(b.amount) - Number(a.amount));
    else if (sortOrder === 'amount_asc') rows.sort((a, b) => Number(a.amount) - Number(b.amount));

    const summaryEl = document.getElementById('txFilterSummary');
    if (summaryEl) {
        const totalAmt = rows.reduce((acc, t) => acc + Number(t.amount || 0), 0);
        summaryEl.textContent = `${rows.length} transaction${rows.length === 1 ? '' : 's'} · ${formatRupees(totalAmt)} total`;
    }

    container.innerHTML = buildTransactionTableHtml(rows);
    window.RupeesMotion?.revealContent(container);
    refreshIcons();
}

function _getFilteredTransactionsRows() {
    const search = (document.getElementById('txSearchInput')?.value || '').trim().toLowerCase();
    const typeFilter = document.getElementById('txTypeFilter')?.value || 'all';
    const catFilter = document.getElementById('txCategoryFilter')?.value || 'all';
    const fromDate = document.getElementById('txFromDate')?.value || '';
    const toDate = document.getElementById('txToDate')?.value || '';
    let rows = [...allTransactions];
    if (typeFilter !== 'all') rows = rows.filter(t => t.type === typeFilter);
    if (catFilter !== 'all') rows = rows.filter(t => t.category === catFilter);
    if (fromDate) rows = rows.filter(t => (t.date || '') >= fromDate);
    if (toDate) rows = rows.filter(t => (t.date || '') <= toDate);
    if (search) {
        rows = rows.filter(t =>
            (t.description || '').toLowerCase().includes(search) ||
            (t.category || '').toLowerCase().includes(search));
    }
    return rows;
}

function exportFilteredCsv() {
    const rows = _getFilteredTransactionsRows();
    if (!rows.length) {
        showNotification('No matching transactions to export.', 'warning');
        return;
    }
    const safeCell = v => {
        const s = String(v ?? '');
        const clean = /^[=+\-@\t\r]/.test(s) ? "'" + s : s;
        return `"${clean.replace(/"/g, '""')}"`;
    };
    const lines = ['Date,Description,Category,Type,Amount (INR)'];
    rows.forEach(t => {
        lines.push([
            safeCell(t.date || ''),
            safeCell(t.description || ''),
            safeCell(t.category || ''),
            safeCell(t.type || ''),
            safeCell(Number(t.amount || 0).toFixed(2)),
        ].join(','));
    });
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `rupees-transactions-${getLocalTodayISO()}.csv`;
    a.click();
    URL.revokeObjectURL(url);
}

async function loadRecurringRules() {
    const box = document.getElementById('recurringRulesList');
    if (!box) return;
    const startEl = document.getElementById('recStart');
    if (startEl && !startEl.value) startEl.value = getLocalTodayISO();
    const { ok, data } = await apiFetch('/api/transactions/recurring');
    if (!ok || !data?.rules) return;
    const rules = data.rules;
    if (!rules.length) {
        box.textContent = 'No recurring schedules yet. Add monthly salary, rent, or SIPs above to auto-log on due dates.';
        return;
    }
    box.innerHTML = rules.map(r => `
        <div class="tx-mobile-card">
            <div class="tx-mobile-left">
                <div class="tx-mobile-title">${escapeHtml(r.description || r.category)} (${escapeHtml(r.frequency)})</div>
                <div class="tx-mobile-meta"><span class="category-chip">${escapeHtml(r.category)}</span><span>Next: ${escapeHtml(r.next_run_date)}</span><span>${r.is_active ? 'Active' : 'Paused'}</span></div>
            </div>
            <div class="tx-mobile-right">
                <div class="tx-mobile-amt tabular-nums ${r.type === 'income' ? 'income' : 'expense'}">${r.type === 'income' ? '+' : '−'}${formatRupees(r.amount)}</div>
                <div class="tx-mobile-actions">
                    <button type="button" class="btn btn-secondary btn-xs" onclick="toggleRecurringRule('${r.rule_uid}')">${r.is_active ? 'Pause' : 'Resume'}</button>
                    <button type="button" class="btn btn-secondary btn-xs" onclick="deleteRecurringRule('${r.rule_uid}')">Delete</button>
                </div>
            </div>
        </div>`).join('');
}

async function submitRecurringRule(event) {
    event.preventDefault();
    const payload = {
        type: document.getElementById('recType').value,
        amount: document.getElementById('recAmount').value,
        category: document.getElementById('recCategory').value.trim(),
        description: document.getElementById('recDesc').value.trim(),
        frequency: document.getElementById('recFreq').value,
        next_run_date: document.getElementById('recStart').value,
    };
    const { ok, data } = await apiFetch('/api/transactions/recurring', { method: 'POST', body: JSON.stringify(payload) });
    if (!ok) {
        showNotification(data?.error || 'Could not add recurring schedule.', 'error');
        return;
    }
    event.target.reset();
    showNotification('Recurring schedule added.');
    await loadAllData();
}

async function toggleRecurringRule(uid) {
    const { ok } = await apiFetch(`/api/transactions/recurring/${uid}/toggle`, { method: 'POST', body: '{}' });
    if (ok) loadRecurringRules();
}

async function deleteRecurringRule(uid) {
    const { ok } = await apiFetch(`/api/transactions/recurring/${uid}`, { method: 'DELETE' });
    if (ok) {
        showNotification('Recurring schedule removed.');
        loadRecurringRules();
    }
}

let _exportExcelInFlight = false;

async function exportExcel(btn) {
    if (_exportExcelInFlight) return;
    _exportExcelInFlight = true;
    const origHtml = btn ? btn.innerHTML : '';
    let outcome = 'error';
    if (btn) {
        if (window.RupeesMotion?.setButtonProgressState) {
            window.RupeesMotion.setButtonProgressState(btn, 'loading', 'Exporting...');
        } else {
            btn.disabled = true;
            btn.textContent = 'Exporting...';
        }
    }
    try {
        const res = await fetch('/api/export/excel', {
            method: 'GET',
            credentials: 'same-origin',
        });
        if (!res.ok) {
            let msg = 'Error exporting Excel workbook.';
            try {
                const errData = await res.json();
                if (errData && errData.error) msg = errData.error;
            } catch {}
            showNotification(msg, 'error');
            return;
        }
        const blob = await res.blob();
        const disposition = res.headers.get('Content-Disposition') || '';
        const match = disposition.match(/filename="?([^";\n]+)"?/i);
        const filename = match ? match[1] : `Rupees_Finance_Transactions_${getLocalTodayISO()}.xlsx`;

        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
        outcome = 'success';
        showNotification('Excel workbook downloaded.');
    } catch {
        showNotification('Network error exporting Excel file. Please retry.', 'error');
    } finally {
        _exportExcelInFlight = false;
        if (btn) {
            if (window.RupeesMotion?.setButtonProgressState) {
                const stateLabel = outcome === 'success'
                    ? '<i data-lucide="check" class="icon-xs"></i> Downloaded'
                    : '<i data-lucide="alert-circle" class="icon-xs"></i> Retry Export';
                window.RupeesMotion.setButtonProgressState(btn, outcome, stateLabel);
                setTimeout(() => {
                    window.RupeesMotion?.setButtonProgressState(btn, 'idle', origHtml);
                    refreshIcons();
                }, 1400);
            } else {
                btn.disabled = false;
                btn.innerHTML = origHtml;
                refreshIcons();
            }
        }
    }
}

async function exportData() {
    const { ok, data } = await apiFetch('/api/export');
    if (!ok) {
        showNotification('Error exporting data.', 'error');
        return;
    }
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `rupees-finance-${getLocalTodayISO()}.json`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
    showNotification('JSON export downloaded.');
}

async function loadActiveAnnouncements() {
    const box = document.getElementById('activeAnnouncementsBanner');
    if (!box) return;
    try {
        const { ok, data } = await apiFetch('/api/announcements/active', { skipDedupe: true });
        if (!ok || !data || !Array.isArray(data.announcements) || data.announcements.length === 0) {
            box.style.display = 'none';
            box.innerHTML = '';
            return;
        }
        const safeUrl = u => {
            const raw = String(u || '').trim();
            if (!raw) return '';
            if (raw.startsWith('/') && !raw.startsWith('//')) return raw;
            if (raw.startsWith('https://') || raw.startsWith('http://')) return raw;
            return '';
        };
        box.innerHTML = data.announcements.slice(0, 3).map(a => {
            const url = safeUrl(a.cta_url);
            const img = safeUrl(a.image_url);
            const uid = escapeHtml(a.campaign_uid);
            return `
                <div class="inline-alert info" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:8px;">
                    <div style="display:flex;align-items:center;gap:10px;">
                        ${img ? `<img src="${escapeHtml(img)}" alt="" style="width:40px;height:40px;border-radius:6px;object-fit:cover;">` : ''}
                        <div><strong>${escapeHtml(a.title)}</strong>${a.body ? ` <span>${escapeHtml(a.body)}</span>` : ''}</div>
                    </div>
                    ${url && a.cta_label ? `<a href="${escapeHtml(url)}" class="btn btn-primary btn-xs" onclick="trackAnnouncementClick('${uid}')">${escapeHtml(a.cta_label)}</a>` : ''}
                </div>`;
        }).join('');
        box.style.display = 'block';
        data.announcements.slice(0, 3).forEach(a => {
            if (a.campaign_uid) {
                apiFetch(`/api/announcements/${encodeURIComponent(a.campaign_uid)}/event`, {
                    method: 'POST',
                    body: JSON.stringify({ event: 'impression' }),
                }).catch(() => {});
            }
        });
    } catch {
        box.style.display = 'none';
    }
}

function trackAnnouncementClick(uid) {
    if (!uid) return;
    apiFetch(`/api/announcements/${encodeURIComponent(uid)}/event`, {
        method: 'POST',
        body: JSON.stringify({ event: 'click' }),
    }).catch(() => {});
}

async function clearAllData() {
    if (!confirm('Delete all recorded transactions? This cannot be undone.')) return;
    const { ok, data } = await apiFetch('/api/clear', { method: 'DELETE' });
    if (ok && data.success) {
        showNotification('All transactions cleared.');
        await loadAllData();
    } else {
        showNotification(data.error || 'Could not clear data.', 'error');
    }
}

/* ==========================================================================
   Bank / UPI Statement Import (.csv / .xlsx)
   ========================================================================== */
let _importPreviewRows = [];
let _importCategories = { income: [], expense: [] };

function openImportStatementModal() {
    const modal = document.getElementById('importStatementModal');
    const fileInput = document.getElementById('importStatementFile');
    const mappingBox = document.getElementById('importMappingBox');
    const summaryBar = document.getElementById('importSummaryBar');
    const previewWrap = document.getElementById('importPreviewWrap');
    const commitBtn = document.getElementById('commitImportBtn');
    _importPreviewRows = [];
    if (fileInput) fileInput.value = '';
    if (mappingBox) mappingBox.style.display = 'none';
    if (summaryBar) {
        summaryBar.style.display = 'none';
        summaryBar.textContent = '';
    }
    if (previewWrap) previewWrap.style.display = 'none';
    if (commitBtn) {
        commitBtn.disabled = true;
        commitBtn.textContent = 'Import Selected (0)';
    }
    if (modal) {
        modal.classList.add('open');
        if (window.lucide) lucide.createIcons();
    }
}

function closeImportStatementModal() {
    const modal = document.getElementById('importStatementModal');
    if (modal) modal.classList.remove('open');
}

function _populateImportMapper(headers, colMap) {
    const box = document.getElementById('importMappingBox');
    if (!box || !Array.isArray(headers)) return;
    const fill = (id, selected) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.innerHTML = `<option value="">-- Ignore --</option>` + headers.map((h, idx) =>
            `<option value="${idx}" ${selected === idx ? 'selected' : ''}>${escapeHtml(h)}</option>`
        ).join('');
    };
    fill('mapDateCol', colMap?.date);
    fill('mapDescCol', colMap?.description);
    fill('mapDebitCol', colMap?.debit);
    fill('mapCreditCol', colMap?.credit);
    box.style.display = 'block';
}

async function previewStatementImport(useManualMapping = false) {
    const fileInput = document.getElementById('importStatementFile');
    const file = fileInput?.files?.[0];
    if (!file) {
        showNotification('Please choose a .csv or .xlsx statement file.', 'warning');
        return;
    }
    const btn = document.getElementById('importPreviewBtn');
    const summaryBar = document.getElementById('importSummaryBar');
    if (btn) {
        btn.disabled = true;
        btn.textContent = 'Reading...';
    }
    try {
        const fd = new FormData();
        fd.append('file', file);
        if (useManualMapping) {
            const intOrNull = id => {
                const v = document.getElementById(id)?.value;
                return (v !== '' && v !== undefined) ? Number(v) : null;
            };
            fd.append('column_map', JSON.stringify({
                date: intOrNull('mapDateCol'),
                description: intOrNull('mapDescCol'),
                debit: intOrNull('mapDebitCol'),
                credit: intOrNull('mapCreditCol'),
            }));
        }
        const { ok, data } = await apiFetch('/api/transactions/import/preview', {
            method: 'POST',
            body: fd,
        });
        if (!ok || !data?.success) {
            if (data?.needs_mapping && data?.detected_headers) {
                _populateImportMapper(data.detected_headers, data.column_map);
            }
            if (summaryBar) {
                summaryBar.style.display = 'flex';
                summaryBar.className = 'inline-alert error';
                summaryBar.textContent = data?.error || 'Could not parse this statement file.';
            }
            return;
        }
        document.getElementById('importMappingBox').style.display = 'none';
        _importPreviewRows = (data.rows || []).map((r, idx) => ({
            ...r,
            _idx: idx,
            _selected: !r.is_duplicate,
        }));
        _importCategories = data.categories || { income: [], expense: [] };
        const s = data.summary || {};
        if (summaryBar) {
            summaryBar.style.display = 'flex';
            summaryBar.className = 'inline-alert info';
            summaryBar.textContent = `Found ${s.total || 0} rows: ${s.new || 0} new · ${s.duplicates || 0} already in your ledger (auto-skipped).`;
        }
        renderImportPreviewTable();
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = 'Preview Rows';
        }
    }
}

function renderImportPreviewTable() {
    const wrap = document.getElementById('importPreviewWrap');
    const tbody = document.getElementById('importPreviewBody');
    if (!wrap || !tbody) return;
    tbody.innerHTML = _importPreviewRows.map((r, i) => {
        const cats = (r.type === 'income' ? _importCategories.income : _importCategories.expense) || [];
        const optionsHtml = cats.map(c =>
            `<option value="${escapeHtml(c)}" ${c === r.category ? 'selected' : ''}>${escapeHtml(c)}</option>`
        ).join('');
        const sign = r.type === 'income' ? '+' : '-';
        const amtCls = r.type === 'income' ? 'income' : 'expense';
        const statusHtml = r.is_duplicate
            ? '<span class="status-badge neutral">Duplicate</span>'
            : '<span class="status-badge success">New</span>';
        return `
            <tr style="${r.is_duplicate ? 'opacity: 0.6;' : ''}">
                <td><input type="checkbox" ${r._selected ? 'checked' : ''} onchange="toggleImportRow(${i}, this.checked)"></td>
                <td class="tabular-nums" style="white-space: nowrap;">${escapeHtml(r.date)}</td>
                <td title="${escapeHtml(r.description)}">${escapeHtml(r.description)}</td>
                <td>
                    <select class="filter-select import-cat-select" onchange="updateImportRowCategory(${i}, this.value)">
                        ${optionsHtml}
                    </select>
                </td>
                <td class="col-right amount-cell ${amtCls}">${sign}${formatINR(r.amount)}</td>
                <td>${statusHtml}</td>
            </tr>
        `;
    }).join('');
    wrap.style.display = 'block';
    updateImportSelectionCount();
}

function toggleImportRow(idx, checked) {
    if (_importPreviewRows[idx]) _importPreviewRows[idx]._selected = Boolean(checked);
    updateImportSelectionCount();
}

function toggleAllImportRows(checked) {
    _importPreviewRows.forEach(r => { r._selected = Boolean(checked); });
    renderImportPreviewTable();
}

function updateImportRowCategory(idx, category) {
    if (_importPreviewRows[idx]) _importPreviewRows[idx].category = category;
}

function updateImportSelectionCount() {
    const count = _importPreviewRows.filter(r => r._selected).length;
    const btn = document.getElementById('commitImportBtn');
    if (btn) {
        btn.disabled = count === 0;
        btn.textContent = `Import Selected (${count})`;
    }
}

async function commitStatementImport() {
    const selected = _importPreviewRows.filter(r => r._selected).map(r => ({
        date: r.date,
        description: r.description,
        type: r.type,
        amount: r.amount,
        category: r.category,
        client_request_id: r.client_request_id,
    }));
    if (!selected.length) return;
    const btn = document.getElementById('commitImportBtn');
    if (btn) {
        btn.disabled = true;
        btn.textContent = 'Importing...';
    }
    try {
        const { ok, data } = await apiFetch('/api/transactions/import/commit', {
            method: 'POST',
            body: JSON.stringify({ transactions: selected }),
        });
        if (ok && data?.success) {
            closeImportStatementModal();
            showNotification(`Imported ${data.imported_count} transactions${data.skipped_count ? ` (${data.skipped_count} duplicates skipped)` : ''}.`);
            await loadAllData();
        } else {
            showNotification(data?.error || 'Could not import transactions.', 'error');
            updateImportSelectionCount();
        }
    } catch (_) {
        showNotification('Network error while importing statement.', 'error');
        updateImportSelectionCount();
    }
}

/* ==========================================================================
   Personal / Business Workspace Switcher & GST Profile
   ========================================================================== */
function syncWorkspaceUI() {
    const pBtn = document.getElementById('wsBtnPersonal');
    const bBtn = document.getElementById('wsBtnBusiness');
    const profBtn = document.getElementById('businessProfileBtn');
    if (pBtn) pBtn.classList.toggle('active', currentWorkspace === 'personal');
    if (bBtn) bBtn.classList.toggle('active', currentWorkspace === 'business');
    if (profBtn) profBtn.style.display = currentWorkspace === 'business' ? 'inline-flex' : 'none';
}

async function setWorkspace(ws) {
    const next = ws === 'business' ? 'business' : 'personal';
    if (next === currentWorkspace) return;
    currentWorkspace = next;
    try { localStorage.setItem('rf_workspace', next); } catch (_) {}
    syncWorkspaceUI();
    showNotification(`Switched to ${next === 'business' ? 'Business Books' : 'Personal Finances'}.`);
    await loadAllData();
}

async function openBusinessProfileModal() {
    const modal = document.getElementById('businessProfileModal');
    if (!modal) return;
    const { ok, data } = await apiFetch('/api/business/profile');
    if (ok && data?.success) {
        const stateSel = document.getElementById('bizState');
        if (stateSel) {
            stateSel.innerHTML = `<option value="">-- Select State --</option>` +
                (data.states || []).map(s => `<option value="${escapeHtml(s.code)}">${escapeHtml(s.code)} — ${escapeHtml(s.name)}</option>`).join('');
        }
        const p = data.profile || {};
        const setVal = (id, val) => { const el = document.getElementById(id); if (el) el.value = val || ''; };
        setVal('bizName', p.business_name);
        setVal('bizGstin', p.gstin);
        setVal('bizPan', p.pan);
        setVal('bizState', p.state_code);
        setVal('bizInvoicePrefix', p.invoice_prefix || 'INV-');
        setVal('bizAddress', p.address);
    }
    modal.classList.add('open');
    if (window.lucide) lucide.createIcons();
}

function closeBusinessProfileModal() {
    const modal = document.getElementById('businessProfileModal');
    if (modal) modal.classList.remove('open');
}

async function saveBusinessProfile(e) {
    if (e) e.preventDefault();
    const btn = document.getElementById('saveBizProfileBtn');
    if (btn) { btn.disabled = true; btn.textContent = 'Saving...'; }
    try {
        const payload = {
            business_name: document.getElementById('bizName')?.value.trim(),
            gstin: document.getElementById('bizGstin')?.value.trim().toUpperCase(),
            pan: document.getElementById('bizPan')?.value.trim().toUpperCase(),
            state_code: document.getElementById('bizState')?.value.trim(),
            invoice_prefix: document.getElementById('bizInvoicePrefix')?.value.trim(),
            address: document.getElementById('bizAddress')?.value.trim(),
        };
        const { ok, data } = await apiFetch('/api/business/profile', {
            method: 'PUT',
            body: JSON.stringify(payload),
        });
        if (ok && data?.success) {
            closeBusinessProfileModal();
            showNotification('Business & GST profile saved.');
        } else {
            showNotification(data?.error || 'Could not save business profile.', 'error');
        }
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Save Business Profile'; }
    }
}

document.addEventListener('DOMContentLoaded', syncWorkspaceUI);
