// Savings Goals & Lending/Borrowing (IOU Ledger) Frontend Module

let currentIouFilter = 'all';
let lastGoalsList = [];
let lastIouItems = [];

// ==========================================================================
// 1. Savings Goals
// ==========================================================================

function toggleSavingsGoalForm(force) {
    const card = document.getElementById('savingsGoalFormCard');
    if (!card) return;
    const show = typeof force === 'boolean' ? force : card.style.display === 'none';
    if (!show) {
        const editEl = document.getElementById('sgEditUid');
        if (editEl) editEl.value = '';
        const titleEl = document.getElementById('sgFormTitle');
        if (titleEl) titleEl.textContent = 'Create Savings Goal';
        const initEl = document.getElementById('sgInitial');
        if (initEl) initEl.disabled = false;
        card.querySelector('form')?.reset();
    }
    card.style.display = show ? 'block' : 'none';
}

function editSavingsGoal(goalUid) {
    const g = lastGoalsList.find(item => item.goal_uid === goalUid);
    if (!g) return;
    toggleSavingsGoalForm(true);
    document.getElementById('sgEditUid').value = g.goal_uid;
    const titleEl = document.getElementById('sgFormTitle');
    if (titleEl) titleEl.textContent = 'Edit Savings Goal';
    document.getElementById('sgName').value = g.name || '';
    document.getElementById('sgTarget').value = Number(g.target_amount || 0);
    const initEl = document.getElementById('sgInitial');
    if (initEl) {
        initEl.value = Number(g.current_amount || 0);
        initEl.disabled = true;
    }
    document.getElementById('sgDate').value = g.target_date || '';
    document.getElementById('sgCategory').value = g.category || 'General';
    document.getElementById('sgPriority').value = g.priority || 'medium';
    document.getElementById('sgDesc').value = g.description || '';
    document.getElementById('sgOverfund').checked = !!g.allow_overfunding;
    document.getElementById('savingsGoalFormCard')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

async function loadSavingsGoalsView() {
    const list = document.getElementById('savingsGoalsList');
    const summaryEl = document.getElementById('savingsSummaryGrid');
    if (!list) return;
    const { ok, data } = await apiFetch('/api/savings/goals');
    if (!ok || !data.success) {
        list.innerHTML = `<div class="inline-alert warning">Unable to load savings goals.</div>`;
        return;
    }
    const s = data.summary || {};
    if (summaryEl) {
        summaryEl.innerHTML = `
            <div class="kpi-card"><div class="kpi-label">Active Goals</div><div class="kpi-value tabular-nums">${s.active_count || 0}</div><div class="kpi-meta">${s.approaching_count || 0} due within 30d</div></div>
            <div class="kpi-card"><div class="kpi-label">Total Target</div><div class="kpi-value tabular-nums">${formatRupees(s.total_target || 0)}</div><div class="kpi-meta">${s.completed_count || 0} completed</div></div>
            <div class="kpi-card"><div class="kpi-label">Saved So Far</div><div class="kpi-value tabular-nums text-success">${formatRupees(s.total_saved || 0)}</div><div class="kpi-meta">${s.overdue_count || 0} overdue</div></div>
            <div class="kpi-card"><div class="kpi-label">Remaining</div><div class="kpi-value tabular-nums">${formatRupees(s.total_remaining || 0)}</div><div class="kpi-meta">${s.paused_count || 0} paused</div></div>
        `;
    }

    const goals = data.goals || [];
    lastGoalsList = goals;
    if (!goals.length) {
        list.innerHTML = `<section class="card" style="grid-column: 1 / -1;"><div class="empty-state"><p>No savings goals yet. Start your first target bucket in seconds.</p><button type="button" class="btn btn-primary btn-sm" style="margin-top:10px;" onclick="toggleSavingsGoalForm(true)">+ Create Savings Goal</button></div></section>`;
        return;
    }

    list.innerHTML = goals.map(g => {
        const pace = g.required_monthly != null
            ? `Pace: ${formatRupees(g.required_monthly)}/mo · ${formatRupees(g.required_weekly)}/wk`
            : (g.effective_status === 'overdue' ? 'Deadline passed — overdue' : (g.effective_status === 'completed' ? 'Target achieved' : 'No deadline set'));
        const statusCls = g.effective_status === 'completed' ? 'is-good' : (g.effective_status === 'overdue' ? 'is-bad' : '');
        const pauseBtn = g.status === 'active'
            ? `<button type="button" class="btn btn-secondary btn-sm" onclick="changeGoalStatus('${g.goal_uid}','paused')">Pause</button>`
            : (g.status === 'paused' ? `<button type="button" class="btn btn-secondary btn-sm" onclick="changeGoalStatus('${g.goal_uid}','active')">Resume</button>` : '');
        return `
        <section class="card">
            <div class="card-header" style="margin-bottom:8px;">
                <div>
                    <h2 class="card-title">${escapeHtml(g.name)}</h2>
                    <div class="muted-note" style="font-size:0.76rem;">${escapeHtml(g.category)} · ${escapeHtml(g.priority.toUpperCase())}</div>
                </div>
                <span class="status-pill ${statusCls}">${escapeHtml(g.effective_status)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:0.84rem; margin-bottom:6px;">
                <span>Saved: <strong class="tabular-nums">${formatRupees(g.current_amount)}</strong></span>
                <span>Target: <strong class="tabular-nums">${formatRupees(g.target_amount)}</strong></span>
            </div>
            <div class="progress-track" style="height:8px; margin-bottom:8px;">
                <div class="progress-fill" style="width:${g.bar_pct}%;"></div>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:0.78rem; color:var(--text-secondary); margin-bottom:10px;">
                <span>${g.progress_pct}% complete</span>
                <span>Remaining: ${formatRupees(g.remaining_amount)}</span>
            </div>
            <div class="muted-note" style="font-size:0.78rem; margin-bottom:12px;">
                ${g.target_date ? `Target: ${escapeHtml(g.target_date)} · ` : ''}${escapeHtml(pace)}
            </div>
            <div style="display:flex; flex-wrap:wrap; gap:6px;">
                ${g.status !== 'cancelled' ? `<button type="button" class="btn btn-primary btn-sm" onclick="openSavingsEntryModal('${g.goal_uid}', '${escapeHtml(g.name)}')">Contribute / History</button>` : ''}
                ${g.status !== 'cancelled' ? `<button type="button" class="btn btn-secondary btn-sm" onclick="editSavingsGoal('${g.goal_uid}')">Edit</button>` : ''}
                ${pauseBtn}
                ${g.status === 'active' || g.status === 'paused' ? `<button type="button" class="btn btn-secondary btn-sm" onclick="changeGoalStatus('${g.goal_uid}','cancelled')">Cancel</button>` : ''}
            </div>
        </section>`;
    }).join('');
    window.RupeesMotion?.revealContent(list);
}

async function submitSavingsGoal(event) {
    event.preventDefault();
    const editUid = document.getElementById('sgEditUid')?.value || '';
    const payload = {
        name: document.getElementById('sgName').value.trim(),
        target_amount: document.getElementById('sgTarget').value,
        target_date: document.getElementById('sgDate').value || null,
        category: document.getElementById('sgCategory').value,
        priority: document.getElementById('sgPriority').value,
        description: document.getElementById('sgDesc').value.trim(),
        allow_overfunding: !!document.getElementById('sgOverfund')?.checked,
        notify_deadline: !!document.getElementById('sgNotifyDeadline')?.checked,
        notify_completion: !!document.getElementById('sgNotifyComplete')?.checked,
        notify_weekly: !!document.getElementById('sgNotifyWeekly')?.checked,
    };
    if (!editUid) {
        payload.initial_amount = document.getElementById('sgInitial').value || 0;
    }
    const endpoint = editUid ? `/api/savings/goals/${editUid}` : '/api/savings/goals';
    const method = editUid ? 'PUT' : 'POST';
    const { ok, data } = await apiFetch(endpoint, { method, body: JSON.stringify(payload) });
    if (!ok) {
        showNotification(data?.error || 'Could not save savings goal.', 'error');
        return;
    }
    event.target.reset();
    toggleSavingsGoalForm(false);
    showNotification(editUid ? 'Savings goal updated.' : 'Savings goal created.');
    loadSavingsGoalsView();
}

async function changeGoalStatus(goalUid, status) {
    const { ok, data } = await apiFetch(`/api/savings/goals/${goalUid}/status`, {
        method: 'POST',
        body: JSON.stringify({ status }),
    });
    if (!ok) {
        showNotification(data?.error || 'Unable to update goal status.', 'error');
        return;
    }
    showNotification(`Goal marked as ${status}.`);
    loadSavingsGoalsView();
}

function toggleSavingsReasonReq() {
    const t = document.getElementById('sgEntryType')?.value;
    const lbl = document.getElementById('sgEntryReasonLabel');
    if (lbl) lbl.textContent = (t === 'withdrawal' || t === 'adjustment') ? 'Reason (Required)' : 'Description (Optional)';
}

async function openSavingsEntryModal(goalUid, goalName) {
    document.getElementById('sgEntryGoalUid').value = goalUid;
    document.getElementById('sgModalTitle').textContent = `${goalName} — Activity`;
    const dateEl = document.getElementById('sgEntryDate');
    if (dateEl && !dateEl.value) dateEl.value = new Date().toISOString().slice(0, 10);
    document.getElementById('savingsEntryModal').classList.add('open');
    const histBox = document.getElementById('sgEntryHistoryBox');
    histBox.innerHTML = '<div class="muted-note">Loading history...</div>';
    const { ok, data } = await apiFetch(`/api/savings/goals/${goalUid}/entries`);
    if (!ok) {
        histBox.innerHTML = '<div class="inline-alert warning">Unable to load history.</div>';
        return;
    }
    const entries = data.entries || [];
    if (!entries.length) {
        histBox.innerHTML = '<div class="muted-note">No entries yet.</div>';
        return;
    }
    histBox.innerHTML = `<table class="data-table"><thead><tr><th>Date</th><th>Type</th><th class="col-right">Amount</th><th>Note</th></tr></thead><tbody>` +
        entries.map(e => `<tr><td class="tabular-nums">${escapeHtml(e.entry_date)}</td><td>${escapeHtml(e.entry_type)}</td><td class="col-right tabular-nums">${formatRupees(e.amount)}</td><td>${escapeHtml(e.reason || e.description || e.payment_source)}</td></tr>`).join('') +
        `</tbody></table>`;
}

function closeSavingsEntryModal() {
    document.getElementById('savingsEntryModal')?.classList.remove('open');
}

async function submitSavingsEntry(event) {
    event.preventDefault();
    const uid = document.getElementById('sgEntryGoalUid').value;
    const payload = {
        entry_type: document.getElementById('sgEntryType').value,
        amount: document.getElementById('sgEntryAmount').value,
        entry_date: document.getElementById('sgEntryDate').value,
        payment_source: document.getElementById('sgEntrySource').value,
        description: document.getElementById('sgEntryReason').value.trim(),
        reason: document.getElementById('sgEntryReason').value.trim(),
    };
    const { ok, data } = await apiFetch(`/api/savings/goals/${uid}/entries`, { method: 'POST', body: JSON.stringify(payload) });
    if (!ok) {
        showNotification(data?.error || 'Could not record entry.', 'error');
        return;
    }
    document.getElementById('sgEntryAmount').value = '';
    document.getElementById('sgEntryReason').value = '';
    showNotification('Goal balance updated.');
    openSavingsEntryModal(uid, data.goal?.name || 'Goal');
    loadSavingsGoalsView();
}

// ==========================================================================
// 2. Lending & Borrowing (IOU Ledger)
// ==========================================================================

function openIouCreateForm(direction) {
    const card = document.getElementById('iouFormCard');
    if (!card) return;
    document.getElementById('iouDirection').value = direction;
    document.getElementById('iouFormTitle').textContent = direction === 'borrowed' ? 'Borrow Money' : 'Lend Money';
    document.getElementById('iouPersonNameLabel').textContent = direction === 'borrowed' ? "Lender's Full Name" : "Recipient's Full Name";
    document.getElementById('iouPersonEmailLabel').textContent = direction === 'borrowed' ? "Lender's Email" : "Recipient's Email";
    const dEl = document.getElementById('iouTxDate');
    if (dEl && !dEl.value) dEl.value = new Date().toISOString().slice(0, 10);
    card.style.display = 'block';
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function closeIouCreateForm() {
    const card = document.getElementById('iouFormCard');
    if (card) card.style.display = 'none';
}

function toggleIouInterestFields() {
    const t = document.getElementById('iouInterestType')?.value || 'none';
    document.querySelectorAll('.iou-int-extra').forEach(el => {
        el.style.display = t === 'none' ? 'none' : 'block';
    });
}

function setIouFilter(filterKey, btn) {
    currentIouFilter = filterKey;
    document.querySelectorAll('#iouFilterBar button').forEach(b => {
        b.className = b.dataset.iouFilter === filterKey ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm';
    });
    loadIouLedgerView();
}

async function loadIouLedgerView() {
    const list = document.getElementById('iouList');
    const summaryEl = document.getElementById('iouSummaryGrid');
    if (!list) return;
    const { ok, data } = await apiFetch(`/api/iou/transactions?filter=${encodeURIComponent(currentIouFilter)}`);
    if (!ok || !data.success) {
        list.innerHTML = `<div class="inline-alert warning">Unable to load IOU ledger.</div>`;
        return;
    }
    const s = data.summary || {};
    if (summaryEl) {
        summaryEl.innerHTML = `
            <div class="kpi-card"><div class="kpi-label">Receivables (Lent)</div><div class="kpi-value tabular-nums text-success">${formatRupees(s.outstanding_receivables || 0)}</div><div class="kpi-meta">Total lent: ${formatRupees(s.total_lent || 0)} · Recovered: ${formatRupees(s.total_recovered || 0)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Payables (Borrowed)</div><div class="kpi-value tabular-nums text-danger">${formatRupees(s.outstanding_payables || 0)}</div><div class="kpi-meta">Total borrowed: ${formatRupees(s.total_borrowed || 0)} · Repaid: ${formatRupees(s.total_repaid || 0)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Action Needed</div><div class="kpi-value tabular-nums">${s.pending_verifications || 0} pending</div><div class="kpi-meta">${s.overdue_count || 0} overdue · ${s.disputed_count || 0} disputed</div></div>
            <div class="kpi-card"><div class="kpi-label">Interest (Earned / Paid)</div><div class="kpi-value tabular-nums">${formatRupees(s.interest_earned || 0)}</div><div class="kpi-meta">Paid: ${formatRupees(s.interest_paid || 0)}</div></div>
        `;
    }

    lastIouItems = data.transactions || [];
    renderIouCards();
}

function renderIouCards() {
    const list = document.getElementById('iouList');
    if (!list) return;
    const q = (document.getElementById('iouSearchInput')?.value || '').trim().toLowerCase();
    const items = q
        ? lastIouItems.filter(it =>
            (it.counterparty_name || '').toLowerCase().includes(q) ||
            (it.counterparty_email || '').toLowerCase().includes(q) ||
            (it.description || '').toLowerCase().includes(q))
        : lastIouItems;
    if (!items.length) {
        list.innerHTML = `<section class="card"><div class="empty-state"><p>${q ? 'No matching IOU entries.' : 'No IOU entries in this filter yet.'}</p>${q ? '' : '<div style="display:flex; gap:8px; justify-content:center; margin-top:10px;"><button type="button" class="btn btn-primary btn-sm" onclick="openIouCreateForm(\'lent\')">+ Lend Money</button><button type="button" class="btn btn-secondary btn-sm" onclick="openIouCreateForm(\'borrowed\')">+ Borrow Money</button></div>'}</div></section>`;
        return;
    }

    const freqOptions = [
        ['none', 'Reminders: Off'],
        ['weekly', 'Weekly'],
        ['monthly', 'Monthly'],
        ['quarterly', 'Quarterly'],
        ['one_time', 'One-time'],
    ];

    list.innerHTML = items.map(it => {
        const dirBadge = it.direction === 'lent' ? 'Lent' : 'Borrowed';
        const statusTxt = it.is_overdue ? 'overdue' : it.status.replace(/_/g, ' ');
        const pillCls = (it.status === 'settled' || it.status === 'verified') && !it.is_overdue
            ? 'is-good'
            : ((it.is_overdue || it.status === 'disputed') ? 'is-bad' : 'is-warn');
        const canRepay = it.status === 'verified' && it.total_outstanding > 0;
        const canSettle = it.status === 'verified' && it.total_outstanding === 0;
        const canResend = it.status === 'pending_verification' || it.status === 'verification_expired';
        const curFreq = it.reminder_enabled ? (it.reminder_frequency || 'monthly') : 'none';
        const freqPicker = canRepay
            ? `<select class="btn btn-secondary btn-sm" style="width:auto; min-width:118px;" aria-label="Reminder frequency" onchange="changeIouReminderFrequency('${it.iou_uid}', this.value)">${freqOptions.map(([val, lbl]) => `<option value="${val}" ${curFreq === val ? 'selected' : ''}>${lbl}</option>`).join('')}</select>`
            : '';
        return `
        <section class="card">
            <div class="card-header" style="flex-wrap:wrap; gap:8px;">
                <div>
                    <h2 class="card-title">${escapeHtml(it.counterparty_name)} <span class="muted-note" style="font-weight:400;">(${escapeHtml(it.counterparty_email)})</span></h2>
                    <div class="muted-note" style="font-size:0.78rem;">${dirBadge} on ${escapeHtml(it.transaction_date)}${it.expected_repayment_date ? ` · Due ${escapeHtml(it.expected_repayment_date)}` : ''}</div>
                </div>
                <span class="status-pill ${pillCls}">${escapeHtml(statusTxt)}</span>
            </div>
            <div class="iou-metrics-row">
                <span>Principal: <strong class="tabular-nums">${formatRupees(it.principal_amount)}</strong></span>
                <span>Repaid: <strong class="tabular-nums">${formatRupees(it.total_principal_repaid)}</strong></span>
                <span>Accrued Int: <strong class="tabular-nums">${formatRupees(it.accrued_interest)}</strong></span>
                <span>Total Outstanding: <strong class="tabular-nums">${formatRupees(it.total_outstanding)}</strong></span>
            </div>
            ${it.description ? `<p class="muted-note" style="font-size:0.8rem; margin-bottom:10px;">${escapeHtml(it.description)}</p>` : ''}
            <div style="display:flex; flex-wrap:wrap; gap:6px; align-items:center;">
                ${canRepay ? `<button type="button" class="btn btn-primary btn-sm" onclick="openIouRepayModal('${it.iou_uid}')">Record Repayment</button>` : ''}
                ${canSettle ? `<button type="button" class="btn btn-primary btn-sm" onclick="initiateIouSettlement('${it.iou_uid}')">Final Settlement</button>` : ''}
                ${canResend ? `<button type="button" class="btn btn-secondary btn-sm" onclick="resendIouVerification('${it.iou_uid}')">Resend Verification</button>` : ''}
                ${canRepay ? `<button type="button" class="btn btn-secondary btn-sm" onclick="iouReminderAction('${it.iou_uid}','send_now')">Send Reminder</button>` : ''}
                ${freqPicker}
                ${it.reminder_enabled && !it.reminder_paused ? `<button type="button" class="btn btn-secondary btn-sm" onclick="iouReminderAction('${it.iou_uid}','pause')">Pause Reminders</button>` : ''}
                ${it.reminder_enabled && it.reminder_paused ? `<button type="button" class="btn btn-secondary btn-sm" onclick="iouReminderAction('${it.iou_uid}','resume')">Resume Reminders</button>` : ''}
                <button type="button" class="btn btn-secondary btn-sm" onclick="openIouRepayModal('${it.iou_uid}', true)">History</button>
            </div>
        </section>`;
    }).join('');
    window.RupeesMotion?.revealContent(list);
}

async function changeIouReminderFrequency(uid, freq) {
    const payload = freq === 'none'
        ? { action: 'disable' }
        : { action: 'update', reminder_frequency: freq };
    const { ok, data } = await apiFetch(`/api/iou/transactions/${uid}/reminders`, {
        method: 'POST',
        body: JSON.stringify(payload),
    });
    showNotification(ok ? 'Reminder schedule updated.' : (data?.error || 'Could not update reminder schedule.'), ok ? 'success' : 'error');
    if (ok) loadIouLedgerView();
}

async function submitIouForm(event) {
    event.preventDefault();
    const intType = document.getElementById('iouInterestType').value;
    const payload = {
        direction: document.getElementById('iouDirection').value,
        counterparty_name: document.getElementById('iouPersonName').value.trim(),
        counterparty_email: document.getElementById('iouPersonEmail').value.trim(),
        principal_amount: document.getElementById('iouPrincipal').value,
        transaction_date: document.getElementById('iouTxDate').value,
        expected_repayment_date: document.getElementById('iouDueDate').value || null,
        reference_no: document.getElementById('iouRef').value.trim(),
        interest_enabled: intType !== 'none',
        interest_type: intType,
        interest_rate: document.getElementById('iouInterestRate').value || 0,
        interest_method: document.getElementById('iouInterestMethod').value,
        allocation_policy: document.getElementById('iouAllocationPolicy').value,
        reminder_frequency: document.getElementById('iouReminderFreq').value,
        reminder_enabled: document.getElementById('iouReminderFreq').value !== 'none',
        description: document.getElementById('iouDesc').value.trim(),
    };
    const { ok, data } = await apiFetch('/api/iou/transactions', { method: 'POST', body: JSON.stringify(payload) });
    if (!ok) {
        showNotification(data?.error || 'Unable to record IOU transaction.', 'error');
        return;
    }
    event.target.reset();
    toggleIouInterestFields();
    closeIouCreateForm();
    showNotification(data.verification_email_sent ? 'Recorded & verification email sent.' : (data.email_notice || 'Recorded as pending verification.'));
    loadIouLedgerView();
}

async function resendIouVerification(uid) {
    const { ok, data } = await apiFetch(`/api/iou/transactions/${uid}/resend-verification`, { method: 'POST', body: '{}' });
    showNotification(ok ? 'Verification email resent.' : (data?.error || 'Could not resend verification.'), ok ? 'success' : 'error');
}

async function iouReminderAction(uid, action) {
    const { ok, data } = await apiFetch(`/api/iou/transactions/${uid}/reminders`, {
        method: 'POST',
        body: JSON.stringify({ action }),
    });
    showNotification(ok ? (data.message || `Reminder ${action} applied.`) : (data?.error || 'Reminder action failed.'), ok ? 'success' : 'error');
    if (ok) loadIouLedgerView();
}

async function initiateIouSettlement(uid) {
    const { ok, data } = await apiFetch(`/api/iou/transactions/${uid}/settle`, { method: 'POST', body: '{}' });
    showNotification(ok ? (data.message || 'Settlement email sent.') : (data?.error || 'Could not initiate settlement.'), ok ? 'success' : 'error');
    if (ok) loadIouLedgerView();
}

async function openIouRepayModal(uid, historyOnly = false) {
    document.getElementById('iouRepayUid').value = uid;
    document.getElementById('iouModalTitle').textContent = historyOnly ? 'IOU Details & Repayment History' : 'Record Repayment';
    const dEl = document.getElementById('iouRepayDate');
    if (dEl && !dEl.value) dEl.value = new Date().toISOString().slice(0, 10);
    document.getElementById('iouRepayModal').classList.add('open');

    const { ok, data } = await apiFetch(`/api/iou/transactions/${uid}`);
    if (!ok || !data.iou) return;
    const it = data.iou;
    document.getElementById('iouInterestBreakdown').innerHTML =
        `Original: <strong>${formatRupees(it.principal_amount)}</strong> · Outstanding Principal: <strong>${formatRupees(it.outstanding_principal)}</strong> · Outstanding Interest: <strong>${formatRupees(it.outstanding_interest)}</strong> · Total Payable: <strong>${formatRupees(it.total_outstanding)}</strong>`;
    const reps = it.repayments || [];
    document.getElementById('iouRepayHistory').innerHTML = reps.length
        ? `<table class="data-table"><thead><tr><th>Date</th><th class="col-right">Amount</th><th>Principal / Int</th><th>Status</th></tr></thead><tbody>` +
          reps.map(r => `<tr><td>${escapeHtml(r.repayment_date)}</td><td class="col-right tabular-nums">${formatRupees(r.amount)}</td><td class="tabular-nums">${formatRupees(r.principal_applied)} / ${formatRupees(r.interest_applied)}</td><td>${escapeHtml(r.acknowledgement_status.replace(/_/g, ' '))}</td></tr>`).join('') +
          `</tbody></table>`
        : '<div class="muted-note">No repayments recorded yet.</div>';
}

function closeIouRepayModal() {
    document.getElementById('iouRepayModal')?.classList.remove('open');
}

async function submitIouRepayment(event) {
    event.preventDefault();
    const uid = document.getElementById('iouRepayUid').value;
    const payload = {
        amount: document.getElementById('iouRepayAmt').value,
        repayment_date: document.getElementById('iouRepayDate').value,
        payment_method: document.getElementById('iouRepayMethod').value,
        reference_no: document.getElementById('iouRepayRef').value.trim(),
        request_confirmation: !!document.getElementById('iouRepayConfirm')?.checked,
    };
    const { ok, data } = await apiFetch(`/api/iou/transactions/${uid}/repayments`, { method: 'POST', body: JSON.stringify(payload) });
    if (!ok) {
        showNotification(data?.error || 'Could not record repayment.', 'error');
        return;
    }
    document.getElementById('iouRepayAmt').value = '';
    showNotification('Repayment recorded.');
    openIouRepayModal(uid);
    loadIouLedgerView();
}
