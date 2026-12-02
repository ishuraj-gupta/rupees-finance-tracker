async function getBudgetSuggestions() {
    const monthlyIncome = parseFloat(document.getElementById('monthlyIncome').value);
    const savingsTarget = parseInt(document.getElementById('savingsTarget').value, 10);
    const monthYear = document.getElementById('budgetMonth').value || getLocalTodayISO().slice(0, 7);

    if (!monthlyIncome || monthlyIncome <= 0) {
        showNotification('Enter a valid monthly income.', 'error');
        return;
    }

    try {
        const response = await fetch('/api/budget/suggestions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ income: monthlyIncome, savings_target: savingsTarget })
        });
        const data = await response.json();

        if (response.ok && data.success) {
            const safeMonth = escapeHtml(monthYear);
            let html = '<section class="card">';
            html += `<div class="card-header"><h2 class="card-title">Recommended Plan · ₹${monthlyIncome.toLocaleString('en-IN')} (${savingsTarget}% Savings)</h2></div>`;

            let totalBudget = 0;
            for (const [categoryGroup, suggestions] of Object.entries(data.suggestions)) {
                const groupTotal = Object.values(suggestions).reduce((a, b) => a + b, 0);
                const groupPct = (groupTotal / monthlyIncome * 100).toFixed(1);
                totalBudget += groupTotal;
                html += `
                    <div class="budget-group">
                        <div class="budget-group-header">
                            <span>${escapeHtml(categoryGroup)} (${groupPct}%)</span>
                            <span class="tabular-nums">₹${groupTotal.toLocaleString('en-IN', { minimumFractionDigits: 2 })}</span>
                        </div>`;

                for (const [category, amount] of Object.entries(suggestions)) {
                    const percentage = (amount / monthlyIncome * 100).toFixed(1);
                    html += `
                        <div class="budget-row">
                            <div>
                                <div class="budget-row-title">${escapeHtml(category)}</div>
                                <div class="budget-row-sub">${percentage}% of income</div>
                            </div>
                            <div class="budget-row-amount">₹${Number(amount).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</div>
                        </div>`;
                }
                html += `</div>`;
            }

            html += `
                <div class="budget-total-bar">
                    <div>
                        <div class="budget-row-sub">Total Allocated</div>
                        <div class="kpi-value" style="font-size: 1.15rem;">₹${totalBudget.toLocaleString('en-IN', { minimumFractionDigits: 2 })}</div>
                    </div>
                    <button type="button" class="btn btn-primary" onclick="applyBudget('${safeMonth}')">
                        Apply for ${safeMonth}
                    </button>
                </div>
            </section>`;

            document.getElementById('budgetSuggestions').innerHTML = html;
            showNotification('Budget allocation generated.');
        } else {
            showNotification(data.error || 'Could not generate budget plan.', 'error');
        }
    } catch (error) {
        showNotification('Error generating budget plan.', 'error');
    }
}

async function applyBudget(monthYear) {
    const monthlyIncome = parseFloat(document.getElementById('monthlyIncome').value);
    const savingsTarget = parseInt(document.getElementById('savingsTarget').value, 10);

    try {
        const response = await fetch('/api/budget/suggestions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ income: monthlyIncome, savings_target: savingsTarget })
        });
        const data = await response.json();

        if (response.ok && data.success) {
            const categoryBudgets = {};
            for (const suggestions of Object.values(data.suggestions)) {
                Object.assign(categoryBudgets, suggestions);
            }

            const saveResponse = await fetch('/api/budget/create', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ month_year: monthYear, category_budgets: categoryBudgets })
            });
            const saveData = await saveResponse.json();

            if (saveResponse.ok && saveData.success) {
                showNotification(`Budget saved for ${monthYear}.`);
                await loadBudgetProgress();
            } else {
                showNotification(saveData.error || 'Failed to save budget.', 'error');
            }
        }
    } catch (error) {
        showNotification('Error saving budget.', 'error');
    }
}

async function loadBudgetProgress() {
    const monthInput = document.getElementById('budgetMonth');
    const selectedMonth = (monthInput && monthInput.value) ? monthInput.value : getLocalTodayISO().slice(0, 7);
    const container = document.getElementById('budgetProgress');
    if (!container) return;

    try {
        const response = await fetch(`/api/budget/progress/${encodeURIComponent(selectedMonth)}`);
        if (response.ok) {
            const data = await response.json();
            if (data.success && data.progress) {
                displayBudgetProgress(data.progress);
            } else {
                container.innerHTML = `
                    <section class="card">
                        <div class="empty-state">
                            <i class="fas fa-chart-pie" aria-hidden="true"></i>
                            <h3>No budget saved for ${escapeHtml(selectedMonth)}</h3>
                            <p>Generate an allocation plan and click Apply to track spending for this month.</p>
                        </div>
                    </section>`;
            }
        }
    } catch (error) {
        console.error('Error loading budget progress:', error);
    }
}

function displayBudgetProgress(progress) {
    const container = document.getElementById('budgetProgress');
    if (!container) return;

    const overallBarPct = Math.max(0, Math.min(100, progress.total_percentage));
    const overallTextPct = Number(progress.total_percentage).toFixed(1);
    const overallColor = progress.total_actual <= progress.total_budget ? 'var(--color-success)' : 'var(--color-danger)';

    let html = '<section class="card">';
    html += `<div class="card-header"><h2 class="card-title">Monthly Progress · ${escapeHtml(progress.month)}</h2></div>`;
    html += `
        <div class="progress-item" style="margin-bottom: 22px;">
            <div class="progress-item-top">
                <span>Overall Utilization</span>
                <span class="tabular-nums" style="color: ${overallColor}; font-weight: 600;">${overallTextPct}%</span>
            </div>
            <div class="progress-track" style="height: 8px; margin-top: 6px;">
                <div class="progress-fill" style="background: ${overallColor}; width: ${overallBarPct}%;"></div>
            </div>
            <div class="progress-item-meta">
                <span>Spent: ₹${Number(progress.total_actual).toLocaleString('en-IN')}</span>
                <span>Budget: ₹${Number(progress.total_budget).toLocaleString('en-IN')}</span>
                <span>Remaining: ₹${Number(progress.total_remaining).toLocaleString('en-IN')}</span>
            </div>
        </div>`;

    html += `<div class="budget-group-header" style="margin-bottom: 12px;"><span>Category Breakdown</span></div>`;
    const categories = Object.entries(progress.category_progress || {});
    categories.sort((a, b) => b[1].actual - a[1].actual);

    categories.slice(0, 6).forEach(([category, data]) => {
        const barWidth = Math.max(0, Math.min(100, data.percentage));
        const pctLabel = Number(data.percentage).toFixed(1);
        const color = data.overspent ? 'var(--color-danger)' : 'var(--brand-primary)';
        html += `
            <div class="progress-item">
                <div class="progress-item-top">
                    <span>${escapeHtml(category)}</span>
                    <span class="tabular-nums" style="color: ${color}; font-weight: 600;">${pctLabel}%</span>
                </div>
                <div class="progress-track" style="margin-top: 4px;">
                    <div class="progress-fill" style="background: ${color}; width: ${barWidth}%;"></div>
                </div>
                <div class="progress-item-meta">
                    <span>Spent: ₹${Number(data.actual).toLocaleString('en-IN')}</span>
                    <span>Budget: ₹${Number(data.budget).toLocaleString('en-IN')}</span>
                    <span>Remaining: ₹${Number(data.remaining).toLocaleString('en-IN')}</span>
                </div>
            </div>`;
    });

    html += '</section>';
    container.innerHTML = html;
}
