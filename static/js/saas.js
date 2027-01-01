// SaaS Modules: Analytics, Reports, AI Budget Planner, Automation (AA), Subscription, Settings

let currentAnalyticsPeriod = 'monthly';

function syncAnalyticsTabAccessibility() {
    const tabsEl = document.getElementById('analyticsPeriodTabs');
    if (!tabsEl) return;
    tabsEl.querySelectorAll('.tab-btn').forEach(b => {
        const active = b.dataset.period === currentAnalyticsPeriod;
        b.classList.toggle('active', active);
        b.setAttribute('aria-selected', active ? 'true' : 'false');
        b.setAttribute('tabindex', active ? '0' : '-1');
    });
    requestAnimationFrame(() => {
        window.RupeesMotion?.syncTabPill?.(tabsEl, '.tab-btn.active');
    });
}

function handleAnalyticsTabKeydown(event) {
    const tabsEl = document.getElementById('analyticsPeriodTabs');
    if (!tabsEl) return;
    const btns = Array.from(tabsEl.querySelectorAll('.tab-btn'));
    const idx = btns.indexOf(event.currentTarget);
    if (idx === -1) return;

    let nextIdx = -1;
    if (event.key === 'ArrowRight') nextIdx = (idx + 1) % btns.length;
    else if (event.key === 'ArrowLeft') nextIdx = (idx - 1 + btns.length) % btns.length;
    else if (event.key === 'Home') nextIdx = 0;
    else if (event.key === 'End') nextIdx = btns.length - 1;
    if (nextIdx === -1) return;

    event.preventDefault();
    const nextBtn = btns[nextIdx];
    nextBtn.focus();
    setAnalyticsPeriod(nextBtn.dataset.period, nextBtn);
}

function setAnalyticsPeriod(period, btnEl) {
    currentAnalyticsPeriod = period || 'monthly';
    syncAnalyticsTabAccessibility();
    const customBar = document.getElementById('analyticsCustomRangeBar');
    if (customBar) {
        customBar.style.display = currentAnalyticsPeriod === 'custom' ? 'flex' : 'none';
    }
    if (currentAnalyticsPeriod === 'custom') {
        const startInput = document.getElementById('analyticsStartDate');
        const endInput = document.getElementById('analyticsEndDate');
        const futureChecked = !!document.getElementById('analyticsFutureToggle')?.checked;
        if (startInput && !startInput.value) {
            const d = new Date();
            d.setDate(d.getDate() - 30);
            startInput.value = d.toISOString().slice(0, 10);
        }
        if (endInput && !endInput.value) {
            const d = new Date();
            if (futureChecked) d.setDate(d.getDate() + 30);
            endInput.value = d.toISOString().slice(0, 10);
        }
    }
    loadAnalyticsView();
}

function applyCustomAnalyticsRange() {
    currentAnalyticsPeriod = 'custom';
    const endVal = document.getElementById('analyticsEndDate')?.value || '';
    const todayStr = new Date().toISOString().slice(0, 10);
    const futureToggle = document.getElementById('analyticsFutureToggle');
    if (futureToggle && endVal) {
        futureToggle.checked = endVal > todayStr;
    }
    loadAnalyticsView();
}

async function loadAnalyticsView() {
    syncAnalyticsTabAccessibility();
    const errBox = document.getElementById('analyticsErrorBox');
    if (errBox) {
        errBox.style.display = 'none';
        errBox.textContent = '';
        errBox.className = 'inline-alert warning';
    }

    const futureToggle = document.getElementById('analyticsFutureToggle');
    let futureChecked = !!futureToggle?.checked;
    const todayStr = new Date().toISOString().slice(0, 10);

    if (currentAnalyticsPeriod === 'custom') {
        const endInput = document.getElementById('analyticsEndDate');
        if (endInput && !futureChecked && endInput.value && endInput.value > todayStr) {
            endInput.value = todayStr;
        }
    }

    const params = new URLSearchParams({
        period: currentAnalyticsPeriod,
        include_future: futureChecked ? '1' : '0',
    });

    if (currentAnalyticsPeriod === 'custom') {
        const sVal = document.getElementById('analyticsStartDate')?.value || '';
        const eVal = document.getElementById('analyticsEndDate')?.value || '';
        if (!sVal || !eVal) {
            if (errBox) {
                errBox.textContent = 'Select both From and To dates to view your custom range.';
                errBox.style.display = 'block';
            }
            return;
        }
        params.set('start_date', sVal);
        params.set('end_date', eVal);
        if (eVal > todayStr && futureToggle) {
            futureChecked = true;
            futureToggle.checked = true;
        }
    }

    const chartWrap = document.getElementById('dailyChart')?.closest('.chart-container');
    chartWrap?.classList.add('is-loading');
    let ok = false, data = {};
    try {
        ({ ok, data } = await apiFetch('/api/daily?' + params.toString()));
    } finally {
        chartWrap?.classList.remove('is-loading');
    }
    if (!ok) {
        if (errBox) {
            errBox.textContent = data?.error || 'Unable to load analytics for this range.';
            errBox.style.display = 'block';
        }
        return;
    }

    const titleEl = document.getElementById('analyticsChartTitle');
    if (titleEl) {
        const labelsMap = {
            weekly: 'Weekly Balance (₹)',
            monthly: 'Monthly Balance (₹)',
            yearly: 'Yearly Balance (₹)',
            custom: `Custom Balance (${data.start_date || ''} → ${data.end_date || ''})`,
        };
        const showFutureSuffix = futureChecked && data.has_future;
        titleEl.textContent = (labelsMap[currentAnalyticsPeriod] || 'Balance (₹)') + (showFutureSuffix ? ' + Future Projection' : '');
    }

    if (errBox) {
        if (data.has_future && data.projection_status === 'insufficient_data') {
            errBox.className = 'inline-alert info';
            errBox.textContent = 'Future projection: insufficient data (add at least 2 recorded transactions to compute a trend).';
            errBox.style.display = 'block';
        } else if (!data.has_transactions) {
            errBox.className = 'inline-alert info';
            errBox.textContent = 'No transactions recorded yet — add income or expenses to see your running balance trend.';
            errBox.style.display = 'block';
        }
    }

    const chartMode = document.getElementById('analyticsChartMode')?.value || 'balance';
    const balances = data.balances || [];
    const projected = Array.isArray(data.projected_balances) ? data.projected_balances : [];
    const hasComputedProjection = chartMode === 'balance' && futureChecked && data.has_future && data.projection_status === 'computed' && projected.length > 0;

    let chartType = 'line';
    let datasets = [];
    let allNums = [];
    if (chartMode === 'cashflow') {
        chartType = 'bar';
        const dInc = data.daily_income || [];
        const dExp = data.daily_expense || [];
        datasets = [
            { label: 'Income (₹)', data: dInc, backgroundColor: '#10B981', borderRadius: 4 },
            { label: 'Expenses (₹)', data: dExp, backgroundColor: '#EF4444', borderRadius: 4 },
        ];
        allNums = dInc.concat(dExp).filter(v => typeof v === 'number' && Number.isFinite(v));
    } else {
        datasets = [{
            label: 'Running Balance (₹)',
            data: balances,
            borderColor: '#000078',
            backgroundColor: 'rgba(29, 78, 216, 0.08)',
            borderWidth: 2.2,
            pointRadius: balances.length > 45 ? 0 : 2,
            pointHoverRadius: 5,
            fill: true,
            tension: 0.25,
        }];
        if (hasComputedProjection) {
            datasets.push({
                label: 'Projected Future Balance (₹)',
                data: projected,
                borderColor: '#0F766E',
                backgroundColor: 'rgba(15, 118, 110, 0.06)',
                borderWidth: 2.2,
                borderDash: [6, 4],
                pointRadius: 0,
                pointHoverRadius: 5,
                fill: false,
                tension: 0.25,
                spanGaps: false,
            });
        }
        allNums = balances.concat(hasComputedProjection ? projected : []).filter(v => typeof v === 'number' && Number.isFinite(v));
    }
    const minVal = allNums.length ? Math.min(...allNums) : 0;
    const maxVal = allNums.length ? Math.max(...allNums) : 0;
    const isFlatZero = allNums.length > 0 && minVal === 0 && maxVal === 0;

    const yScale = {
        grid: { color: '#F1F5F9' },
        grace: '10%',
        ticks: {
            maxTicksLimit: 6,
            color: '#64748B',
            font: { size: 11 },
            padding: 8,
            callback: v => formatRupees(v),
        },
    };
    if (isFlatZero) {
        yScale.min = 0;
        yScale.suggestedMax = 1000;
    } else if (minVal >= 0) {
        yScale.beginAtZero = true;
    }

    const canvas = document.getElementById('dailyChart');
    const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (canvas && typeof Chart !== 'undefined') {
        if (charts.daily) charts.daily.destroy();
        charts.daily = new Chart(canvas.getContext('2d'), {
            type: chartType,
            data: {
                labels: data.dates || [],
                datasets,
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: { duration: reducedMotion ? 0 : 240, easing: 'easeOutQuart' },
                interaction: { mode: 'index', intersect: false },
                layout: { padding: { top: 8, right: 16, bottom: 4, left: 4 } },
                plugins: {
                    legend: {
                        display: true,
                        position: 'top',
                        align: 'end',
                        labels: { usePointStyle: true, boxWidth: 8, padding: 16, font: { size: 12 } },
                    },
                    tooltip: {
                        callbacks: {
                            label: ctx => `${ctx.dataset.label}: ${formatRupees(ctx.parsed.y)}`,
                        },
                    },
                },
                scales: {
                    x: {
                        grid: { display: false },
                        ticks: {
                            autoSkip: true,
                            maxTicksLimit: 8,
                            maxRotation: 0,
                            minRotation: 0,
                            padding: 8,
                            color: '#64748B',
                            font: { size: 11 },
                        },
                    },
                    y: yScale,
                },
            },
        });
    }

    const summaryEl = document.getElementById('analyticsSummaryCards');
    if (summaryEl && data.summary) {
        const s = data.summary;
        const endLabel = hasComputedProjection ? 'Projected End Balance' : 'Ending Balance';
        const endVal = hasComputedProjection ? s.projected_end_balance : s.ending_balance;
        summaryEl.innerHTML = `
            <div class="kpi-card">
                <div class="kpi-label">Period Income</div>
                <div class="kpi-value tabular-nums text-success">${formatRupees(s.period_income)}</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">Period Expenses</div>
                <div class="kpi-value tabular-nums text-danger">${formatRupees(s.period_expense)}</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">Net Change</div>
                <div class="kpi-value tabular-nums ${s.net_change >= 0 ? 'text-success' : 'text-danger'}">${formatRupees(s.net_change)}</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">Avg Daily Spend</div>
                <div class="kpi-value tabular-nums">${formatRupees(s.avg_daily_spend || 0)}</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-label">${endLabel}</div>
                <div class="kpi-value tabular-nums">${formatRupees(endVal)}</div>
            </div>`;
        window.RupeesMotion?.revealContent(summaryEl);
    }

    const catBox = document.getElementById('analyticsCategoryBreakdown');
    if (catBox) {
        const cats = data.category_breakdown || [];
        if (!cats.length) {
            catBox.innerHTML = '';
        } else {
            catBox.innerHTML = `<section class="card"><div class="card-header"><h2 class="card-title">Top Spending Categories (Selected Period)</h2></div>` +
                cats.map(c => `
                    <div class="progress-item">
                        <div class="progress-item-top"><span>${escapeHtml(c.category)}</span><span class="tabular-nums">${formatRupees(c.amount)} (${c.pct}%)</span></div>
                        <div class="progress-track" style="margin-top:4px;"><div class="progress-fill" style="width:${Math.min(100, c.pct)}%;"></div></div>
                    </div>`).join('') + `</section>`;
            window.RupeesMotion?.revealContent(catBox);
        }
    }
}

async function autoFillAiFromStats() {
    const { ok, data } = await apiFetch('/api/stats');
    if (!ok || !data?.averages) {
        showNotification('Could not load transaction averages.', 'error');
        return;
    }
    const inc = Math.round(Number(data.averages.monthly_income || 0));
    const exp = Math.round(Number(data.averages.monthly_expense || 0));
    if (inc > 0) document.getElementById('aiIncome').value = inc;
    if (exp > 0) {
        document.getElementById('aiFixed').value = Math.round(exp * 0.6);
        document.getElementById('aiVariable').value = Math.round(exp * 0.4);
    }
    showNotification(inc > 0 || exp > 0 ? 'Filled from your recorded monthly averages.' : 'No transaction history yet; enter amounts manually.');
}

let lastReportsSummary = null;

function sanitizeCsvCell(val) {
    const str = String(val ?? '');
    const safe = /^[=+\-@\t\r]/.test(str) ? "'" + str : str;
    return `"${safe.replace(/"/g, '""')}"`;
}

function downloadReportsCsv() {
    const monthly = lastReportsSummary?.monthly_series;
    const months = monthly?.raw_months || [];
    if (!months.length) {
        showNotification('No monthly report data to export.', 'warning');
        return;
    }
    const lines = ['Month,Income (INR),Expenses (INR),Net Savings (INR)'];
    months.forEach((m, idx) => {
        lines.push([
            sanitizeCsvCell(m),
            sanitizeCsvCell(Number(monthly.income?.[idx] || 0).toFixed(2)),
            sanitizeCsvCell(Number(monthly.expense?.[idx] || 0).toFixed(2)),
            sanitizeCsvCell(Number(monthly.savings?.[idx] || 0).toFixed(2)),
        ].join(','));
    });
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `rupees-cashflow-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
}

async function loadReportsView() {
    const container = document.getElementById('reportsContent');
    if (!container) return;
    if (!container.innerHTML.trim()) {
        container.innerHTML = `<section class="card"><div class="skeleton-table"><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line"></div></div></section>`;
    }
    const fyEl = document.getElementById('reportsFySelect');
    const selectedFy = fyEl?.value || 'all';
    const qs = selectedFy && selectedFy !== 'all' ? `?fy=${encodeURIComponent(selectedFy)}` : '';
    const { ok, data } = await apiFetch('/api/reports/summary' + qs);
    if (!ok) {
        container.innerHTML = `<section class="card"><div class="inline-alert warning">Unable to load financial reports.</div></section>`;
        return;
    }
    if (fyEl && Array.isArray(data.available_fys)) {
        fyEl.innerHTML = '<option value="all">All Time</option>' +
            data.available_fys.map(f => `<option value="${escapeHtml(f)}">FY ${escapeHtml(f)}</option>`).join('');
        fyEl.value = data.selected_fy || 'all';
    }
    lastReportsSummary = data;

    const monthly = data.monthly_series || { raw_months: [], income: [], expense: [], savings: [] };
    let monthRows = '';
    (monthly.raw_months || []).forEach((m, idx) => {
        monthRows += `
            <tr>
                <td class="tabular-nums">${escapeHtml(m)}</td>
                <td class="col-right tabular-nums text-success">₹${Number(monthly.income[idx] || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
                <td class="col-right tabular-nums text-danger">₹${Number(monthly.expense[idx] || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
                <td class="col-right tabular-nums">₹${Number(monthly.savings[idx] || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
            </tr>`;
    });

    const gstRows = (data.gst_breakdown || []).map(g => `
        <tr>
            <td>${escapeHtml(g.category)}</td>
            <td class="col-right tabular-nums">₹${Number(g.gst_amount).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
        </tr>`).join('');

    container.innerHTML = `
        <div class="two-col-split">
            <section class="card">
                <div class="card-header"><h2 class="card-title">Monthly Cash Flow Statement</h2></div>
                ${monthRows ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Month</th><th class="col-right">Income</th><th class="col-right">Expenses</th><th class="col-right">Net Savings</th></tr></thead><tbody>${monthRows}</tbody></table></div>` : `<div class="empty-state"><p>No monthly data recorded yet.</p></div>`}
            </section>
            <section class="card">
                <div class="card-header"><h2 class="card-title">Estimated GST by Category</h2></div>
                ${gstRows ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Category</th><th class="col-right">Estimated GST</th></tr></thead><tbody>${gstRows}</tbody></table></div>` : `<div class="empty-state"><p>No GST-eligible expenses recorded yet.</p></div>`}
            </section>
        </div>`;
    window.RupeesMotion?.revealContent(container);
}

// ==========================================================================
// Pro AI Budget Planner
// ==========================================================================

async function generateAIBudget(event) {
    event.preventDefault();
    const btn = document.getElementById('aiGenerateBtn');
    const resultDiv = document.getElementById('aiBudgetResult');
    if (btn) {
        if (window.RupeesMotion?.setButtonProgressState) {
            window.RupeesMotion.setButtonProgressState(btn, 'loading', 'Generating plan...');
        } else {
            btn.disabled = true;
            btn.textContent = 'Generating plan...';
        }
    }
    if (resultDiv) {
        resultDiv.innerHTML = `<section class="card"><div class="skeleton-table"><div class="skeleton skeleton-row"></div><div class="skeleton skeleton-row"></div><div class="skeleton skeleton-row"></div></div></section>`;
    }

    let aiOutcome = 'error';
    try {
        const payload = {
            period_type: document.getElementById('aiPeriod').value,
            month_year: document.getElementById('aiMonthYear').value,
            monthly_income: parseFloat(document.getElementById('aiIncome').value),
            fixed_expenses: parseFloat(document.getElementById('aiFixed').value || 0),
            variable_expenses: parseFloat(document.getElementById('aiVariable').value || 0),
            savings_target: parseFloat(document.getElementById('aiSavingsTarget').value || 20),
            financial_goals: document.getElementById('aiGoals').value.trim(),
        };

        const { ok, data } = await apiFetch('/api/ai/budget/generate', {
            method: 'POST',
            body: JSON.stringify(payload),
        });

        if (ok && data.success) {
            aiOutcome = 'success';
            renderAIBudgetPlan(data);
            window.RupeesMotion?.revealContent(resultDiv);
            await loadAIBudgetHistory();
            showNotification('AI budget plan generated.');
        } else {
            resultDiv.innerHTML = `<section class="card"><div class="inline-alert warning"><strong>${escapeHtml(data.code || 'AI Error')}:</strong> ${escapeHtml(data.error || 'Could not generate AI budget.')}</div></section>`;
        }
    } finally {
        if (btn) {
            if (window.RupeesMotion?.setButtonProgressState) {
                const stateLabel = aiOutcome === 'success'
                    ? '<i data-lucide="check" class="icon-xs"></i> Plan Ready'
                    : '<i data-lucide="alert-circle" class="icon-xs"></i> Retry';
                window.RupeesMotion.setButtonProgressState(btn, aiOutcome, stateLabel);
                setTimeout(() => {
                    window.RupeesMotion?.setButtonProgressState(btn, 'idle', '<i data-lucide="sparkles" class="icon-xs"></i> Generate AI Budget');
                    refreshIcons();
                }, 1400);
            } else {
                btn.disabled = false;
                btn.innerHTML = '<i data-lucide="sparkles" class="icon-xs"></i> Generate AI Budget';
                refreshIcons();
            }
        }
    }
}

function renderAIBudgetPlan(data) {
    const plan = data.plan || {};
    const fmt = v => Number(v || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const allocRows = Object.entries(plan.category_allocations || {}).map(([cat, amt]) => `
        <div class="budget-row">
            <span class="budget-row-title">${escapeHtml(cat)}</span>
            <span class="budget-row-amount">₹${fmt(amt)}</span>
        </div>`).join('');

    const notes = (plan.missing_data_notes || []).map(n => `<li>${escapeHtml(n)}</li>`).join('');
    const recs = (plan.spending_recommendations || []).concat(plan.improvement_suggestions || [])
        .map(r => `<li>${escapeHtml(r)}</li>`).join('');
    const alerts = (plan.deviation_alerts || []).map(a => `<div class="inline-alert warning">${escapeHtml(a)}</div>`).join('');

    document.getElementById('aiBudgetResult').innerHTML = `
        <section class="card">
            <div class="card-header">
                <h2 class="card-title">AI Plan (${escapeHtml(data.period_type)} · ${escapeHtml(data.month_year)})</h2>
                <button type="button" class="btn btn-primary btn-sm" onclick="applyAIPlan('${escapeHtml(data.plan_uid)}')">Apply to Monthly Budget</button>
            </div>

            <div class="loan-kpi-grid">
                <div class="loan-kpi-card"><div class="loan-kpi-label">Monthly Budget</div><div class="loan-kpi-value">₹${fmt(plan.recommended_monthly_budget)}</div></div>
                <div class="loan-kpi-card"><div class="loan-kpi-label">Weekly Target</div><div class="loan-kpi-value">₹${fmt(plan.weekly_spending_allowance)}</div></div>
                <div class="loan-kpi-card"><div class="loan-kpi-label">Daily Allowance</div><div class="loan-kpi-value">₹${fmt(plan.daily_spending_allowance)}</div></div>
                <div class="loan-kpi-card"><div class="loan-kpi-label">Savings Target</div><div class="loan-kpi-value text-success">₹${fmt(plan.recommended_savings_amount)}</div></div>
            </div>

            ${alerts}

            <div class="two-col-split" style="margin-top: 14px;">
                <div class="loan-details-box">
                    <h4>Category Limits</h4>
                    ${allocRows}
                </div>
                <div class="loan-details-box">
                    <h4>Insights &amp; Data Notes</h4>
                    ${recs ? `<ul style="padding-left: 18px; margin-bottom: 10px; font-size: 0.83rem;">${recs}</ul>` : ''}
                    ${notes ? `<div class="muted-note"><strong>Data notes:</strong><ul style="padding-left: 18px; margin-top: 4px;">${notes}</ul></div>` : ''}
                </div>
            </div>

            <div class="inline-alert info">${escapeHtml(plan.disclaimer || '')}</div>
        </section>`;
}

async function applyAIPlan(planUid) {
    const { ok, data } = await apiFetch(`/api/ai/budget/plans/${encodeURIComponent(planUid)}/apply`, {
        method: 'POST',
        body: JSON.stringify({}),
    });
    if (ok && data.success) {
        showNotification('AI budget applied to monthly tracker.');
        await loadAIBudgetHistory();
    } else {
        showNotification(data.error || 'Could not apply budget.', 'error');
    }
}

async function loadAIBudgetHistory() {
    const container = document.getElementById('aiBudgetHistory');
    if (!container) return;
    const { ok, data } = await apiFetch('/api/ai/budget/plans');
    if (!ok) return;
    const plans = data.plans || [];
    if (!plans.length) {
        container.innerHTML = `<div class="empty-state"><p>No AI budget plans generated yet.</p></div>`;
        return;
    }
    container.innerHTML = `
        <div class="table-scroll">
            <table class="data-table">
                <thead><tr><th>Month</th><th>Period</th><th>Income</th><th>Target</th><th>Status</th><th class="col-right">Action</th></tr></thead>
                <tbody>
                    ${plans.map(p => `
                        <tr>
                            <td class="tabular-nums">${escapeHtml(p.month_year)}</td>
                            <td>${escapeHtml(p.period_type)}</td>
                            <td class="tabular-nums">₹${Number(p.monthly_income).toLocaleString('en-IN')}</td>
                            <td class="tabular-nums">${p.savings_target_percent}%</td>
                            <td>${p.applied_to_budget ? '<span class="status-badge success">Applied</span>' : '<span class="status-badge neutral">Saved</span>'}</td>
                            <td class="col-right"><button type="button" class="btn btn-secondary btn-xs" onclick="applyAIPlan('${escapeHtml(p.plan_uid)}')">Apply</button></td>
                        </tr>`).join('')}
                </tbody>
            </table>
        </div>`;
}

// ==========================================================================
// Premium RBI Account Aggregator Automation
// ==========================================================================

async function loadAutomationOverview() {
    const container = document.getElementById('automationContent');
    if (!container) return;
    const { ok, data } = await apiFetch('/api/automation/overview');
    if (!ok) return;

    const prov = data.provider || {};
    const institutions = (data.supported_institutions || []).map(inst => `
        <option value="${escapeHtml(inst.name)}">${escapeHtml(inst.name)}</option>`).join('');

    const consentRows = (data.consents || []).map(c => `
        <tr>
            <td>${escapeHtml(c.institution_name)}</td>
            <td>${escapeHtml(c.provider)}</td>
            <td><span class="status-badge neutral">${escapeHtml(c.status)}</span></td>
            <td class="col-right">${c.status !== 'REVOKED' ? `<button type="button" class="btn btn-danger-outline btn-xs" onclick="revokeConsent('${escapeHtml(c.consent_uid)}')">Revoke</button>` : '—'}</td>
        </tr>`).join('');

    container.innerHTML = `
        <section class="card">
            <div class="card-header">
                <h2 class="card-title">RBI Account Aggregator Status</h2>
                <span class="status-badge ${prov.credentials_configured ? 'success' : 'neutral'}">${prov.credentials_configured ? 'Connected' : 'Setup Pending'}</span>
            </div>
            <p class="muted-note">${escapeHtml(prov.note || 'Read-only financial data synchronization via licensed RBI Account Aggregators.')}</p>
            ${!prov.credentials_configured ? `<div class="inline-alert info">Live bank sync is currently unavailable. Your banking passwords and OTPs are never requested.</div>` : ''}
        </section>

        <section class="card">
            <div class="card-header">
                <h2 class="card-title">Link Account via RBI Consent</h2>
                <span class="muted-note">Read-only access · Never stores PINs or OTPs</span>
            </div>
            <form onsubmit="requestAAConsent(event)" class="form-grid">
                <div class="field-group">
                    <label for="aaInstitution">Supported Institution</label>
                    <select id="aaInstitution">${institutions}</select>
                </div>
                <div class="field-group">
                    <label for="aaAccountType">Account Type</label>
                    <select id="aaAccountType">
                        <option value="bank">Bank Account</option>
                        <option value="upi">UPI Statement</option>
                        <option value="debit_card">Debit Card</option>
                        <option value="credit_card">Credit Card</option>
                    </select>
                </div>
                <div class="field-group">
                    <label style="display:flex;align-items:center;gap:8px;height:38px;cursor:pointer;">
                        <input type="checkbox" id="aaExplicitConsent" style="width:16px;height:16px;">
                        <span>I grant explicit AA consent</span>
                    </label>
                </div>
                <div class="field-group btn-action-group">
                    <button type="submit" class="btn btn-navy">Initiate AA Consent</button>
                </div>
            </form>
        </section>

        <section class="card">
            <div class="card-header"><h2 class="card-title">Consent Records &amp; Sync Logs</h2></div>
            ${consentRows ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Institution</th><th>Provider</th><th>Status</th><th class="col-right">Action</th></tr></thead><tbody>${consentRows}</tbody></table></div>` : `<div class="empty-state"><p>No AA consent records initiated yet.</p></div>`}
        </section>`;
}

async function requestAAConsent(event) {
    event.preventDefault();
    const { ok, data } = await apiFetch('/api/automation/consents', {
        method: 'POST',
        body: JSON.stringify({
            institution_name: document.getElementById('aaInstitution').value,
            account_type: document.getElementById('aaAccountType').value,
            explicit_consent: document.getElementById('aaExplicitConsent').checked,
        }),
    });
    if (ok && data.success) {
        showNotification('Consent initiated.');
        await loadAutomationOverview();
    } else {
        showNotification(data.error || 'Consent request blocked.', 'error');
    }
}

async function revokeConsent(consentUid) {
    const { ok } = await apiFetch(`/api/automation/consents/${encodeURIComponent(consentUid)}/revoke`, { method: 'POST' });
    if (ok) {
        showNotification('Consent revoked.');
        await loadAutomationOverview();
    }
}

// ==========================================================================
// Subscription & Payment Management
// ==========================================================================

async function loadSubscriptionView() {
    const res = await apiFetch('/api/subscription');
    if (res.ok && res.data.entitlements) {
        currentEntitlements = res.data.entitlements;
        const sub = currentEntitlements.subscription || {};
        const card = document.getElementById('currentSubCard');
        if (card) {
            card.innerHTML = `
                <div class="card-header">
                    <div>
                        <h2 class="card-title">Active Plan: ${escapeHtml(currentEntitlements.plan_id.toUpperCase())}</h2>
                        <span class="muted-note">Status: ${escapeHtml(currentEntitlements.subscription_status)} · Provider: ${escapeHtml(sub.payment_provider || 'none')}</span>
                    </div>
                    ${(!currentEntitlements.is_admin && sub.plan_id !== 'free' && !sub.cancel_at_period_end) ? `<button type="button" class="btn btn-danger-outline btn-sm" onclick="cancelPaidPlan()">Cancel at Period End</button>` : ''}
                </div>`;
        }
    }
    await loadBillingHistory();
}

async function activateFreePlan() {
    const { ok, data } = await apiFetch('/api/subscription/activate-free', { method: 'POST' });
    if (ok && data.success) {
        showNotification('Free plan active.');
        await checkAuth();
        await loadSubscriptionView();
    }
}

async function startCheckout(planId) {
    const playPlugin = window.Capacitor?.Plugins?.RupeesNative;
    if (window.Capacitor?.isNativePlatform?.() && playPlugin?.purchaseSubscription) {
        const feedback = document.getElementById('gatewayFeedback');
        try {
            const productId = planId === 'pro' ? 'rupees_pro_monthly' : 'rupees_premium_monthly';
            const playResult = await playPlugin.purchaseSubscription({ productId });
            const { ok, data } = await apiFetch('/api/subscription/verify-google-play', {
                method: 'POST',
                body: JSON.stringify({
                    product_id: productId,
                    purchase_token: playResult.purchaseToken || '',
                    order_id: playResult.orderId || '',
                }),
            });
            if (ok && data.success) {
                showNotification('Google Play subscription verified!');
                await checkAuth();
                await loadSubscriptionView();
            } else if (feedback) {
                feedback.innerHTML = `<div class="inline-alert warning">${escapeHtml(data.error || 'Verification failed')}</div>`;
            }
        } catch (err) {
            showNotification(err?.message || 'Google Play billing cancelled.', 'error');
        }
        return;
    }

    const provider = document.querySelector('input[name="billingProvider"]:checked')?.value || 'razorpay';
    const promoCode = (document.getElementById('billingPromoCode')?.value || '').trim().toUpperCase();
    const feedback = document.getElementById('gatewayFeedback');
    const { ok, data } = await apiFetch('/api/subscription/checkout', {
        method: 'POST',
        body: JSON.stringify({ plan_id: planId, provider, promo_code: promoCode }),
    });
    if (ok && data.success) {
        if (data.checkout_url) {
            window.location.href = data.checkout_url;
        } else if (feedback) {
            feedback.innerHTML = `<div class="inline-alert ok">Checkout order created (${escapeHtml(data.order_id || data.payment_uid)}). Complete payment via Razorpay checkout handler.</div>`;
        }
    } else {
        if (feedback) {
            feedback.innerHTML = `<div class="inline-alert warning"><strong>${escapeHtml(data.code || 'Payment Setup Needed')}:</strong> ${escapeHtml(data.error || 'Gateway unavailable')}</div>`;
        }
        showNotification(data.error || 'Payment gateway configuration required.', 'error');
    }
}

async function applyBillingPromoCode() {
    const codeInput = document.getElementById('billingPromoCode');
    const feedback = document.getElementById('promoFeedback');
    const btn = document.getElementById('applyPromoBtn');
    const code = (codeInput?.value || '').trim().toUpperCase();
    const provider = document.querySelector('input[name="billingProvider"]:checked')?.value || 'razorpay';
    const currency = provider === 'stripe' ? 'USD' : 'INR';

    if (!code) {
        if (feedback) feedback.innerHTML = `<div class="inline-alert warning">Please enter a promo code first.</div>`;
        return;
    }
    if (btn) { btn.disabled = true; btn.textContent = 'Checking...'; }
    try {
        let matchedPlan = 'pro';
        let res = await apiFetch('/api/subscription/validate-promo', {
            method: 'POST',
            body: JSON.stringify({ code, plan_id: 'pro', currency }),
        });
        if ((!res.ok || !res.data?.success) && res.data?.code === 'PROMO_PLAN_NOT_ELIGIBLE') {
            matchedPlan = 'premium';
            res = await apiFetch('/api/subscription/validate-promo', {
                method: 'POST',
                body: JSON.stringify({ code, plan_id: 'premium', currency }),
            });
        }
        const { ok, data } = res;
        if (ok && data?.success) {
            const sym = currency === 'USD' ? '$' : '₹';
            const saved = (Number(data.discount_cents || 0) / 100).toFixed(2);
            const net = (Number(data.net_amount_cents || 0) / 100).toFixed(2);
            if (feedback) {
                feedback.innerHTML = `<div class="inline-alert ok"><strong>${escapeHtml(data.code)}</strong> applied for ${escapeHtml(matchedPlan.toUpperCase())} — You pay <strong>${sym}${net}</strong> (saved ${sym}${saved}).</div>`;
            }
        } else if (feedback) {
            feedback.innerHTML = `<div class="inline-alert warning">${escapeHtml(data?.error || 'Invalid or expired promo code.')}</div>`;
        }
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Apply'; }
    }
}

async function cancelPaidPlan() {
    if (!confirm('Cancel subscription at the end of the current billing period?')) return;
    const { ok, data } = await apiFetch('/api/subscription/cancel', {
        method: 'POST',
        body: JSON.stringify({ immediate: false }),
    });
    if (ok && data.success) {
        showNotification(data.message);
        await loadSubscriptionView();
    } else {
        showNotification(data?.error || 'Could not cancel subscription.', 'error');
    }
}

async function loadBillingHistory() {
    const container = document.getElementById('billingHistoryContainer');
    if (!container) return;
    const { ok, data } = await apiFetch('/api/subscription/billing-history');
    if (!ok) return;
    const invoices = data.invoices || [];
    if (!invoices.length) {
        container.innerHTML = `<div class="empty-state"><p>No payment invoices recorded yet.</p></div>`;
        return;
    }
    container.innerHTML = `
        <div class="table-scroll">
            <table class="data-table">
                <thead><tr><th>Invoice</th><th>Plan</th><th>Provider</th><th>Status</th><th class="col-right">Amount</th></tr></thead>
                <tbody>
                    ${invoices.map(i => {
                        const st = String(i.status || '').toLowerCase();
                        const badgeClass = st === 'verified' || st === 'paid' ? 'success'
                            : st === 'failed' || st === 'cancelled' ? 'danger'
                            : (st === 'refunded' || st === 'partially_refunded') ? 'brand'
                            : 'neutral';
                        return `
                        <tr>
                            <td class="tabular-nums">${escapeHtml(i.invoice_number)}</td>
                            <td>${escapeHtml(i.plan_id)}</td>
                            <td>${escapeHtml(i.provider)}</td>
                            <td><span class="status-badge ${badgeClass}">${escapeHtml(i.status)}</span></td>
                            <td class="col-right tabular-nums">${escapeHtml(i.currency)} ${Number(i.amount).toFixed(2)}</td>
                        </tr>`;
                    }).join('')}
                </tbody>
            </table>
        </div>`;
}

// ==========================================================================
// Account Settings
// ==========================================================================

async function updateProfileSettings(event) {
    event.preventDefault();
    const btn = document.getElementById('saveProfileBtn');
    btn.disabled = true;
    try {
        const { ok, data } = await apiFetch('/api/profile', {
            method: 'PUT',
            body: JSON.stringify({
                email: document.getElementById('settingsEmail').value.trim(),
                default_monthly_income: document.getElementById('settingsIncome').value,
                financial_goal: document.getElementById('settingsGoal').value.trim(),
            }),
        });
        if (ok && data.success) {
            showNotification('Profile saved.');
            await checkAuth();
        } else {
            showNotification(data.error || 'Could not save profile.', 'error');
        }
    } finally {
        btn.disabled = false;
    }
}

async function updatePasswordSettings(event) {
    event.preventDefault();
    const btn = document.getElementById('changePwBtn');
    btn.disabled = true;
    try {
        const { ok, data } = await apiFetch('/api/profile/password', {
            method: 'POST',
            body: JSON.stringify({
                current_password: document.getElementById('currentPasswordInput').value,
                new_password: document.getElementById('newPasswordInput').value,
            }),
        });
        if (ok && data.success) {
            document.getElementById('currentPasswordInput').value = '';
            document.getElementById('newPasswordInput').value = '';
            showNotification('Password updated.');
        } else {
            showNotification(data.error || 'Password update failed.', 'error');
        }
    } finally {
        btn.disabled = false;
    }
}

function toggleBiometricPreference(enabled) {
    try {
        localStorage.setItem('rf_android_biometric_lock', enabled ? '1' : '0');
        showNotification(enabled ? 'Biometric app lock enabled.' : 'Biometric app lock disabled.');
    } catch {}
}

async function shareSummaryNative() {
    const plugin = window.Capacitor?.Plugins?.RupeesNative;
    const summaryText = `Rupees Finance Summary — Income: ${document.getElementById('total-income')?.textContent || '₹0'}, Expenses: ${document.getElementById('total-expense')?.textContent || '₹0'}, Net Savings: ${document.getElementById('total-savings')?.textContent || '₹0'}.`;
    if (plugin?.shareText) {
        await plugin.shareText({ title: 'Rupees Finance Summary', text: summaryText });
        return;
    }
    if (navigator.share) {
        await navigator.share({ title: 'Rupees Finance Summary', text: summaryText });
        return;
    }
    showNotification('Report summary copied/ready.', 'success');
}

async function logoutAllDevices() {
    if (!confirm('Sign out every active browser and mobile session?')) return;
    const { ok } = await apiFetch('/api/auth/logout-all', { method: 'POST' });
    if (ok) {
        window.location.href = '/login';
    }
}

async function loadActiveSessions() {
    const el = document.getElementById('activeSessionsList');
    if (!el) return;
    const { ok, data } = await apiFetch('/api/auth/sessions');
    if (!ok || !data.sessions) return;
    el.innerHTML = data.sessions.map(s => `
        <div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid var(--border-subtle);font-size:0.78rem;">
            <span>${escapeHtml(s.device_info.slice(0, 48) || 'Web Session')} ${s.current ? '<strong>(Current)</strong>' : ''}</span>
            <span class="muted-note">${escapeHtml(s.ip_address || '')}</span>
        </div>`).join('');
}

async function enrollAdminMfa() {
    const out = document.getElementById('mfaEnrollDetails');
    const { ok, data } = await apiFetch('/api/auth/mfa/totp/enroll', { method: 'POST' });
    if (ok && data.success && out) {
        out.innerHTML = `<div><strong>Authenticator URI:</strong> <code>${escapeHtml(data.otpauth_uri)}</code></div>
            <div style="margin-top:6px;"><strong>Save 8 Single-Use Recovery Codes:</strong> <code>${escapeHtml((data.recovery_codes || []).join(', '))}</code></div>`;
    } else {
        showNotification(data?.error || 'Reauthenticate first to enroll MFA.', 'error');
    }
}

async function verifyAdminMfaEnroll() {
    const code = document.getElementById('mfaEnrollVerifyCode')?.value.trim() || '';
    const { ok, data } = await apiFetch('/api/auth/mfa/totp/verify-enroll', {
        method: 'POST',
        body: JSON.stringify({ code }),
    });
    if (ok && data.success) {
        showNotification('Administrator TOTP MFA enabled.');
    } else {
        showNotification(data?.error || 'Invalid TOTP verification code.', 'error');
    }
}

async function downloadPrivacyExport() {
    const { ok, data } = await apiFetch('/api/privacy/export');
    if (!ok || !data.success) {
        showNotification(data?.error || 'Could not export your data.', 'error');
        return;
    }
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `rupees-finance-privacy-export-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showNotification('Personal data export downloaded.');
}

async function deleteUserAccount(event) {
    event.preventDefault();
    const pw = document.getElementById('deleteAccountPassword')?.value || '';
    if (!pw) {
        showNotification(currentUser?.auth_provider === 'google' ? 'Type DELETE to confirm permanent deletion.' : 'Enter your password to confirm permanent deletion.', 'error');
        return;
    }
    if (!confirm('This will permanently erase your account, transactions, budgets, and plans. Continue?')) return;
    const btn = document.getElementById('deleteAccountBtn');
    if (btn) btn.disabled = true;
    try {
        const { ok, data } = await apiFetch('/api/account/delete', {
            method: 'POST',
            body: JSON.stringify({ password: pw }),
        });
        if (ok && data.success) {
            localStorage.clear();
            sessionStorage.clear();
            window.location.href = '/login';
        } else {
            showNotification(data.error || 'Could not delete account.', 'error');
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}
