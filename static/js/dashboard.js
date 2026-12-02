// Dashboard state
let charts = {};
let allTransactions = [];
let currentUser = {};
let currentFilter = 'all';
let notificationTimer = null;

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text == null ? '' : String(text);
    return div.innerHTML;
}

function formatRupees(amount) {
    const num = Number(amount) || 0;
    const abs = Math.abs(num);
    const sign = num < 0 ? '-' : '';
    if (abs >= 10000000) {
        return sign + '₹' + (abs / 10000000).toFixed(2) + ' Cr';
    } else if (abs >= 100000) {
        return sign + '₹' + (abs / 100000).toFixed(2) + ' L';
    } else if (abs >= 1000) {
        return sign + '₹' + abs.toLocaleString('en-IN', { maximumFractionDigits: 2 });
    }
    return sign + '₹' + abs.toFixed(2);
}

function getLocalTodayISO() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
}

function formatLocalDateLabel(dateStr) {
    if (!dateStr) return '-';
    const parts = String(dateStr).slice(0, 10).split('-').map(Number);
    if (parts.length !== 3 || parts.some(Number.isNaN)) return escapeHtml(dateStr);
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: '2-digit' });
}

async function init() {
    const dateInput = document.getElementById('date');
    if (dateInput && !dateInput.value) {
        dateInput.value = getLocalTodayISO();
    }

    const budgetMonthInput = document.getElementById('budgetMonth');
    if (budgetMonthInput && !budgetMonthInput.value) {
        budgetMonthInput.value = getLocalTodayISO().slice(0, 7);
    }

    await checkAuth();
    updateCategories();
    await loadAllData();
    if (typeof loadExchangeRates === 'function') {
        loadExchangeRates();
    }

    setInterval(loadAllData, 30000);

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
}

async function checkAuth() {
    try {
        const response = await fetch('/api/user');
        if (response.status === 401) {
            window.location.href = '/login';
            return;
        }
        const userData = await response.json();
        currentUser = userData;
        document.getElementById('userName').textContent = userData.username;
        document.getElementById('userEmail').textContent = userData.email || '';
        document.getElementById('userAvatar').textContent = (userData.username || 'U').charAt(0).toUpperCase();
    } catch (error) {
        window.location.href = '/login';
    }
}

async function logout() {
    try {
        await fetch('/api/logout', { method: 'POST' });
        window.location.href = '/login';
    } catch (error) {
        showNotification('Unable to sign out right now.', 'error');
    }
}

function showFeature(featureName) {
    document.querySelectorAll('.feature-content').forEach(section => {
        section.classList.remove('active');
    });
    document.querySelectorAll('.nav-tab').forEach(tab => {
        const isActive = tab.dataset.feature === featureName;
        tab.classList.toggle('active', isActive);
        tab.setAttribute('aria-selected', isActive ? 'true' : 'false');
    });

    const target = document.getElementById(featureName + 'Feature');
    if (target) {
        target.classList.add('active');
    }

    if (featureName === 'currency' && typeof loadExchangeRates === 'function') {
        loadExchangeRates();
    } else if (featureName === 'budget' && typeof loadBudgetProgress === 'function') {
        loadBudgetProgress();
    } else if (featureName === 'main') {
        if (charts.monthly) charts.monthly.resize();
        if (charts.category) charts.category.resize();
    }
}

function updateCategories() {
    const type = document.getElementById('type').value;
    const categorySelect = document.getElementById('category');
    categorySelect.innerHTML = '';
    (categories[type] || []).forEach(cat => {
        const option = document.createElement('option');
        option.value = cat;
        option.textContent = cat;
        categorySelect.appendChild(option);
    });
}

function showNotification(message, type = 'success', duration = 3000) {
    const notification = document.getElementById('notification');
    const text = document.getElementById('notification-text');
    if (!notification || !text) return;

    text.textContent = message;
    notification.className = `notification ${type} show`;
    const icon = notification.querySelector('i');
    if (icon) {
        icon.className = type === 'success'
            ? 'fas fa-check-circle'
            : type === 'error'
                ? 'fas fa-exclamation-circle'
                : 'fas fa-info-circle';
    }

    if (notificationTimer) clearTimeout(notificationTimer);
    notificationTimer = setTimeout(() => notification.classList.remove('show'), duration);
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

    try {
        const response = await fetch('/api/transaction', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ type, amount, category, date, description })
        });
        const data = await response.json();
        if (response.ok && data.success) {
            amountInput.value = '';
            document.getElementById('description').value = '';
            showNotification(`Added ${type} of ₹${amount.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}.`);
            await loadAllData();
        } else {
            showNotification(data.error || 'Could not save transaction.', 'error');
        }
    } catch (error) {
        showNotification('Network error. Please try again.', 'error');
    }
}

async function deleteTransaction(id) {
    if (!confirm('Delete this transaction?')) return;
    try {
        const response = await fetch(`/api/transaction/${id}`, { method: 'DELETE' });
        const data = await response.json();
        if (response.ok && data.success) {
            showNotification('Transaction deleted.');
            await loadAllData();
        } else {
            showNotification(data.error || 'Could not delete transaction.', 'error');
        }
    } catch (error) {
        showNotification('Error deleting transaction.', 'error');
    }
}

async function loadAllData() {
    try {
        const [transactionsRes, statsRes, monthlyRes] = await Promise.all([
            fetch('/api/transactions').then(r => {
                if (r.status === 401) throw new Error('unauthorized');
                return r.json();
            }),
            fetch('/api/stats').then(r => r.json()),
            fetch('/api/monthly').then(r => r.json())
        ]);
        allTransactions = transactionsRes.transactions || [];
        updateStats(statsRes);
        updateCharts(statsRes, monthlyRes);
        filterTransactions(currentFilter);
    } catch (error) {
        if (error.message === 'unauthorized') {
            window.location.href = '/login';
            return;
        }
        showNotification('Unable to refresh dashboard data.', 'error');
    }
}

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
    if (headerFy && stats.financial_year.year) {
        headerFy.textContent = `${fyText} · INR`;
    }

    document.getElementById('emergency-fund').textContent = Number(stats.metrics.emergency_fund_months).toFixed(1);
    document.getElementById('savings-ratio').textContent = Math.max(0, stats.metrics.savings_ratio * 100).toFixed(0) + '%';
    document.getElementById('gst-paid').textContent = formatRupees(stats.totals.gst_paid);
    document.getElementById('transaction-count').textContent = stats.transaction_counts.total;

    document.getElementById('emergency-fund-bar').style.width = Math.max(0, Math.min(100, stats.metrics.emergency_fund_months * 10)) + '%';
    document.getElementById('savings-ratio-bar').style.width = Math.max(0, Math.min(100, stats.metrics.savings_ratio * 100)) + '%';
}

function updateCharts(stats, monthlyData) {
    if (typeof Chart === 'undefined') return;
    updateMonthlyChart(monthlyData);
    updateCategoryChart(stats);
}

function updateMonthlyChart(monthlyData) {
    const canvas = document.getElementById('monthlyChart');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (charts.monthly) charts.monthly.destroy();

    charts.monthly = new Chart(ctx, {
        type: 'bar',
        data: {
            labels: monthlyData.months || [],
            datasets: [
                {
                    label: 'Income',
                    data: monthlyData.income || [],
                    backgroundColor: '#059669',
                    borderRadius: 4,
                    barPercentage: 0.6
                },
                {
                    label: 'Expenses',
                    data: monthlyData.expense || [],
                    backgroundColor: '#DC2626',
                    borderRadius: 4,
                    barPercentage: 0.6
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { position: 'top', align: 'end', labels: { boxWidth: 10, padding: 14, usePointStyle: true } }
            },
            scales: {
                x: { grid: { display: false }, border: { display: false } },
                y: {
                    beginAtZero: true,
                    border: { display: false },
                    grid: { color: '#F1F5F9' },
                    ticks: { callback: value => formatRupees(value) }
                }
            }
        }
    });
}

function updateCategoryChart(stats) {
    const canvas = document.getElementById('categoryChart');
    const emptyOverlay = document.getElementById('categoryChartEmpty');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (charts.category) charts.category.destroy();

    const expenseCategories = (stats && stats.categories && stats.categories.expense) || {};
    const labels = Object.keys(expenseCategories).slice(0, 8);
    const data = labels.map(label => expenseCategories[label]);

    if (emptyOverlay) {
        emptyOverlay.style.display = labels.length === 0 ? 'flex' : 'none';
    }

    charts.category = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: labels,
            datasets: [{
                data: data,
                backgroundColor: [
                    '#1D4ED8', '#059669', '#D97706', '#0D9488',
                    '#6366F1', '#64748B', '#DC2626', '#0284C7'
                ],
                borderWidth: 2,
                borderColor: '#FFFFFF'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { position: 'right', labels: { boxWidth: 10, padding: 14, usePointStyle: true } }
            },
            cutout: '64%'
        }
    });
}

function displayTransactions(transactions) {
    const container = document.getElementById('transactions-container');
    if (!container) return;

    if (!transactions || transactions.length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <i class="fas fa-receipt" aria-hidden="true"></i>
                <h3>No transactions recorded</h3>
                <p>Add an income or expense entry above to populate your ledger.</p>
            </div>`;
        return;
    }

    let rowsHtml = '';
    transactions.forEach(t => {
        const formattedDate = formatLocalDateLabel(t.date);
        const safeDesc = escapeHtml(t.description || '—');
        const safeCategory = escapeHtml(t.category);
        const isIncome = t.type === 'income';
        const formattedAmt = Number(t.amount || 0).toLocaleString('en-IN', {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2
        });

        rowsHtml += `
            <tr>
                <td class="tabular-nums">${formattedDate}</td>
                <td>${safeDesc}</td>
                <td><span class="category-chip">${safeCategory}</span></td>
                <td><span class="type-badge ${isIncome ? 'income' : 'expense'}">${isIncome ? 'Income' : 'Expense'}</span></td>
                <td class="col-right amount-cell ${isIncome ? 'income' : 'expense'}">${isIncome ? '+' : '−'}₹${formattedAmt}</td>
                <td class="col-actions">
                    <button type="button" class="icon-delete-btn" onclick="deleteTransaction(${Number(t.id)})" title="Delete entry" aria-label="Delete transaction">
                        <i class="fas fa-trash-alt" aria-hidden="true"></i>
                    </button>
                </td>
            </tr>`;
    });

    container.innerHTML = `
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
        </div>`;
}

function filterTransactions(filter) {
    currentFilter = filter || 'all';
    let filtered = [...allTransactions];
    const currentMonthPrefix = getLocalTodayISO().slice(0, 7);

    switch (currentFilter) {
        case 'income':
            filtered = filtered.filter(t => t.type === 'income');
            break;
        case 'expense':
            filtered = filtered.filter(t => t.type === 'expense');
            break;
        case 'month':
            filtered = filtered.filter(t => (t.date || '').startsWith(currentMonthPrefix));
            break;
    }

    displayTransactions(filtered.slice(0, 20));
}

async function exportData() {
    try {
        const response = await fetch('/api/export');
        const data = await response.json();
        const dataStr = JSON.stringify(data, null, 2);
        const blob = new Blob([dataStr], { type: 'application/json;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `rupees-finance-${getLocalTodayISO()}.json`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
        showNotification('JSON export downloaded.');
    } catch (error) {
        showNotification('Error exporting data.', 'error');
    }
}

async function clearAllData() {
    if (!confirm('Delete all recorded transactions? This cannot be undone.')) return;
    try {
        const response = await fetch('/api/clear', { method: 'DELETE' });
        const data = await response.json();
        if (response.ok && data.success) {
            showNotification('All transactions cleared.');
            await loadAllData();
        } else {
            showNotification(data.error || 'Could not clear data.', 'error');
        }
    } catch (error) {
        showNotification('Error clearing data.', 'error');
    }
}
