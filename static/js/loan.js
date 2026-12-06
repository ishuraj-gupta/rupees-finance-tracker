function applyLoanPreset(principal, rate, tenureYears) {
    const pEl = document.getElementById('loanAmount');
    const rEl = document.getElementById('interestRate');
    const tEl = document.getElementById('loanTenure');
    if (pEl) pEl.value = principal;
    if (rEl) rEl.value = rate;
    if (tEl) tEl.value = tenureYears;
    calculateEMI();
}

async function calculateEMI() {
    const principal = parseFloat(document.getElementById('loanAmount').value);
    const interestRate = parseFloat(document.getElementById('interestRate').value);
    const tenureYears = parseInt(document.getElementById('loanTenure').value, 10);

    if (!principal || principal <= 0 || Number.isNaN(interestRate) || interestRate < 0 || !tenureYears || tenureYears <= 0) {
        showNotification('Enter valid loan amount, interest rate, and tenure.', 'error');
        return;
    }

    const { ok, data } = await apiFetch('/api/loan/calculate-emi', {
        method: 'POST',
        body: JSON.stringify({ principal, annual_rate: interestRate, tenure_years: tenureYears })
    });
    if (ok && data.success) {
        displayEMIResults(data.details);
        showNotification('EMI calculated.');
    } else {
        showNotification(data.error || 'Could not calculate EMI.', 'error');
    }
}

function displayEMIResults(details) {
    const fmt = v => Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const fmtInt = v => Number(v).toLocaleString('en-IN');
    const isHigh = details.affordability_ratio > 40;
    const adviceText = isHigh
        ? 'Interest burden is high relative to principal amortization. Consider a shorter tenure or higher down payment.'
        : 'EMI amortization ratio is within reasonable limits.';

    document.getElementById('emiResult').innerHTML = `
        <div class="loan-kpi-grid">
            <div class="loan-kpi-card"><div class="loan-kpi-label">Monthly EMI</div><div class="loan-kpi-value" style="color: var(--brand-primary);">₹${fmt(details.emi)}</div></div>
            <div class="loan-kpi-card"><div class="loan-kpi-label">Total Interest</div><div class="loan-kpi-value" style="color: var(--color-danger);">₹${fmt(details.total_interest)}</div></div>
            <div class="loan-kpi-card"><div class="loan-kpi-label">Total Payable</div><div class="loan-kpi-value">₹${fmt(details.total_payment)}</div></div>
            <div class="loan-kpi-card"><div class="loan-kpi-label">Annual Tax Benefit</div><div class="loan-kpi-value" style="color: var(--color-success);">₹${fmt(details.tax_benefits.total_benefit)}</div></div>
        </div>
        <div class="two-col-split">
            <div class="loan-details-box">
                <h4>Loan Summary</h4>
                <div class="loan-details-grid">
                    <span style="color: var(--text-secondary);">Principal Amount</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmtInt(details.principal)}</span>
                    <span style="color: var(--text-secondary);">Interest % of Principal</span><span class="tabular-nums" style="font-weight: 600; color: var(--color-danger); text-align: right;">${details.interest_percentage}%</span>
                    <span style="color: var(--text-secondary);">EMI / Monthly Principal Ratio</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">${details.affordability_ratio}%</span>
                </div>
            </div>
            <div class="loan-details-box">
                <h4>Yearly Tax Deduction Estimates</h4>
                <div class="loan-details-grid">
                    <span style="color: var(--text-secondary);">Section 24 (Interest)</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmt(details.tax_benefits.section_24)}</span>
                    <span style="color: var(--text-secondary);">Section 80C (Principal)</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmt(details.tax_benefits.section_80c)}</span>
                    <span style="color: var(--text-secondary);">Combined Yearly Benefit</span><span class="tabular-nums" style="font-weight: 600; color: var(--color-success); text-align: right;">₹${fmt(details.tax_benefits.total_benefit)}</span>
                </div>
            </div>
        </div>
        <div class="inline-alert ${isHigh ? 'warning' : 'ok'}">${adviceText}</div>`;
}

async function checkAffordability() {
    const monthlyIncome = parseFloat(document.getElementById('monthlyIncomeLoan').value);
    const existingEMIs = parseFloat(document.getElementById('existingEMIs').value) || 0;
    const loanAmount = parseFloat(document.getElementById('loanAmount').value);
    const tenureYears = parseInt(document.getElementById('loanTenure').value, 10);
    const interestRate = parseFloat(document.getElementById('interestRate').value);

    if (!monthlyIncome || monthlyIncome <= 0) { showNotification('Enter a valid monthly income.', 'error'); return; }
    if (!loanAmount || loanAmount <= 0 || !tenureYears || tenureYears <= 0 || Number.isNaN(interestRate) || interestRate < 0) {
        showNotification('Enter valid loan details in the calculator above.', 'error');
        return;
    }

    const { ok, data } = await apiFetch('/api/loan/affordability', {
        method: 'POST',
        body: JSON.stringify({ monthly_income: monthlyIncome, existing_emis: existingEMIs, loan_amount: loanAmount, tenure_years: tenureYears, interest_rate: interestRate })
    });
    if (ok && data.success) {
        displayAffordabilityResults(data.affordability, data.affordability.proposed_emi);
        showNotification('Affordability check completed.');
    } else {
        showNotification(data.error || 'Error checking affordability.', 'error');
    }
}

function displayAffordabilityResults(affordability, proposedEMI) {
    const fmt = v => Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const ratioColor = affordability.emi_ratio <= 40 ? 'var(--color-success)' : affordability.emi_ratio <= 50 ? 'var(--color-warning)' : 'var(--color-danger)';
    const statusColor = affordability.is_affordable ? 'var(--color-success)' : 'var(--color-danger)';
    const recText = affordability.is_affordable
        ? 'Total EMIs remain within the standard 50% banking threshold. Keeping obligations under 40% is recommended for liquidity.'
        : 'Total EMI obligations exceed 50% of monthly income. Consider extending loan tenure, lowering principal, or increasing your down payment.';

    document.getElementById('affordabilityResult').innerHTML = `
        <div class="two-col-split">
            <div class="loan-details-box">
                <h4>Affordability Assessment</h4>
                <div class="loan-details-grid">
                    <span style="color: var(--text-secondary);">EMI-to-Income Ratio</span><span class="tabular-nums" style="font-weight: 600; color: ${ratioColor}; text-align: right;">${affordability.emi_ratio}% (${escapeHtml(affordability.risk_level)} Risk)</span>
                    <span style="color: var(--text-secondary);">Eligibility Status</span><span style="font-weight: 600; color: ${statusColor}; text-align: right;">${affordability.is_affordable ? 'Affordable' : 'Not Affordable'}</span>
                    <span style="color: var(--text-secondary);">Recommended Max EMI (40%)</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmt(affordability.recommended_max_emi)}</span>
                </div>
            </div>
            <div class="loan-details-box">
                <h4>Monthly Cash Flow Impact</h4>
                <div class="loan-details-grid">
                    <span style="color: var(--text-secondary);">Monthly Income</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${Number(affordability.monthly_income).toLocaleString('en-IN')}</span>
                    <span style="color: var(--text-secondary);">Existing EMIs</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmt(affordability.existing_emis)}</span>
                    <span style="color: var(--text-secondary);">Proposed EMI</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmt(proposedEMI)}</span>
                    <span style="color: var(--text-secondary);">Total Monthly EMIs</span><span class="tabular-nums" style="font-weight: 600; text-align: right;">₹${fmt(affordability.total_emi)}</span>
                </div>
            </div>
        </div>
        <div class="inline-alert ${affordability.is_affordable ? 'ok' : 'warning'}">${recText}</div>`;
}
