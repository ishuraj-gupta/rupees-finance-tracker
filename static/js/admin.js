/* Private Owner-Only Admin Control Center Client (zero mock data; every call hits /api/admin/*) */
(function () {
    let activeSec = 'overview';
    let admCharts = {};

    const TITLES = {
        overview: 'Overview',
        users: 'Users & Support Access',
        subscriptions: 'Subscriptions',
        plans: 'Pricing & Plans',
        promos: 'Promo Codes',
        payments: 'Payments & Refunds',
        campaigns: 'Advertisements & Announcements',
        analytics: 'Platform Analytics',
        security: 'Security & Monitoring',
        audit: 'Immutable Audit Logs',
        reports: 'Business Reports & Exports',
        retention: 'Data Retention & Privacy',
        settings: 'Owner Settings',
    };

    function csrf() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        const m = document.cookie.match(/(?:^|;\s*)rf_csrf_token=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function esc(v) {
        return String(v == null ? '' : v)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function toast(msg, type = 'success') {
        const el = document.getElementById('admToast');
        if (!el) return;
        el.textContent = msg;
        el.className = `adm-toast show ${type}`;
        clearTimeout(el._t);
        el._t = setTimeout(() => { el.className = 'adm-toast'; }, 3500);
    }

    function rangeQuery() {
        const r = document.getElementById('admDateRange')?.value || '30d';
        const s = document.getElementById('admStartDate')?.value || '';
        const e = document.getElementById('admEndDate')?.value || '';
        let q = `range=${encodeURIComponent(r)}`;
        if (r === 'custom' && s) q += `&start=${encodeURIComponent(s)}`;
        if (r === 'custom' && e) q += `&end=${encodeURIComponent(e)}`;
        return q;
    }

    async function api(url, opts = {}) {
        const method = (opts.method || 'GET').toUpperCase();
        const headers = new Headers(opts.headers || {});
        if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
            headers.set('X-CSRF-Token', csrf());
            if (opts.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
        }
        const res = await fetch(url, { ...opts, method, headers, credentials: 'same-origin' });
        if (res.status === 401) { window.location.href = '/login'; throw new Error('unauthorized'); }
        const data = await res.json().catch(() => ({}));
        if (res.status === 403 && data.code === 'REAUTH_REQUIRED') {
            toast('Please reauthenticate to perform this sensitive action.', 'error');
            openReauthModal();
        }
        return { ok: res.ok, status: res.status, data };
    }

    function destroyCharts() {
        Object.values(admCharts).forEach(c => { try { c.destroy(); } catch {} });
        admCharts = {};
    }

    function openModal(title, html) {
        document.getElementById('admModalTitle').textContent = title;
        document.getElementById('admModalBody').innerHTML = html;
        document.getElementById('admModal').classList.add('open');
    }
    window.closeAdmModal = () => document.getElementById('admModal').classList.remove('open');

    function openReauthModal() {
        openModal('Reauthenticate Owner Session', `
            <p class="adm-note" style="margin-bottom:10px;">Confirm your owner password (and TOTP code if MFA is enabled) to unlock sensitive operations for 15 minutes.</p>
            <div class="field-group" style="margin-bottom:10px;">
                <label for="reauthPw">Owner Password</label>
                <input type="password" id="reauthPw" placeholder="Enter your password">
            </div>
            <div class="field-group" style="margin-bottom:10px;">
                <label for="reauthTotp">TOTP / Recovery Code (if MFA enabled)</label>
                <input type="text" id="reauthTotp" placeholder="6-digit code or XXXX-XXXX" autocomplete="one-time-code">
            </div>
            <button type="button" class="btn btn-primary btn-full" onclick="submitAdmReauth()">Verify &amp; Continue</button>
        `);
    }
    window.submitAdmReauth = async () => {
        const pw = document.getElementById('reauthPw')?.value || '';
        const totp = document.getElementById('reauthTotp')?.value.trim() || '';
        const { ok, data } = await api('/api/auth/reauthenticate', { method: 'POST', body: JSON.stringify({ password: pw, totp_code: totp }) });
        if (ok && data.success) {
            closeAdmModal();
            toast('Owner reauthentication confirmed for 15 minutes.');
        } else {
            toast(data.error || 'Reauthentication failed.', 'error');
        }
    };

    window.adminLogout = async () => {
        await api('/api/logout', { method: 'POST' });
        window.location.href = '/login';
    };

    window.toggleAdmSidebar = (force) => {
        const sb = document.getElementById('admSidebar');
        const bd = document.getElementById('admBackdrop');
        if (!sb) return;
        const open = typeof force === 'boolean' ? force : !sb.classList.contains('open');
        sb.classList.toggle('open', open);
        if (bd) bd.classList.toggle('open', open);
    };

    window.onAdmRangeChange = () => {
        const r = document.getElementById('admDateRange').value;
        document.getElementById('admStartDate').style.display = r === 'custom' ? 'inline-block' : 'none';
        document.getElementById('admEndDate').style.display = r === 'custom' ? 'inline-block' : 'none';
        refreshAdminSection();
    };

    async function loadOverview(box) {
        const { ok, data } = await api(`/api/admin/overview?${rangeQuery()}`);
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error || 'Failed to load overview.')}</p></div>`; return; }
        const u = data.users, s = data.subscriptions, f = data.financial, h = data.system_health;
        box.innerHTML = `
            <div class="adm-kpis">
                <div class="adm-kpi"><div class="adm-kpi-label">Total Users</div><div class="adm-kpi-val">${u.total}</div><div class="adm-kpi-sub">${u.verified} verified · ${u.suspended} suspended · ${u.never_logged_in} never logged in</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">New Sign-ups</div><div class="adm-kpi-val">${u.new_month}</div><div class="adm-kpi-sub">Today: ${u.new_today} · 7d: ${u.new_week} · 30d: ${u.new_month}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Active Users (DAU/WAU/MAU)</div><div class="adm-kpi-val">${u.dau} / ${u.wau} / ${u.mau}</div><div class="adm-kpi-sub">${u.active_sessions} active sessions</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Active Paid Subs</div><div class="adm-kpi-val">${s.active_paid}</div><div class="adm-kpi-sub">Free: ${s.free} · Pro: ${s.pro} · Premium: ${s.premium}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Net Revenue (INR)</div><div class="adm-kpi-val">₹${Number(f.net_revenue_inr).toLocaleString('en-IN')}</div><div class="adm-kpi-sub">Gross ₹${f.gross_revenue_inr} · Refunds ₹${f.refunds_inr}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Net Revenue (USD)</div><div class="adm-kpi-val">$${Number(f.net_revenue_usd).toLocaleString('en-US')}</div><div class="adm-kpi-sub">Gross $${f.gross_revenue_usd} · Refunds $${f.refunds_usd}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Payments (Verified / Fail / Pend)</div><div class="adm-kpi-val">${f.verified_payments} / ${f.failed_payments} / ${f.pending_payments}</div><div class="adm-kpi-sub">${f.refunded_payments} refunded · pending/failed excluded</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">System Health</div><div class="adm-kpi-val">${esc(h.database)}</div><div class="adm-kpi-sub">RZP: ${h.razorpay_configured ? 'On' : 'Unconfigured'} · Stripe: ${h.stripe_configured ? 'On' : 'Unconfigured'}</div></div>
            </div>
            <div class="adm-grid-2">
                <div class="adm-card"><h2>User Growth</h2><div class="adm-chart-box"><canvas id="admGrowthChart"></canvas></div></div>
                <div class="adm-card"><h2>Plan Distribution</h2><div class="adm-chart-box"><canvas id="admPlanChart"></canvas></div></div>
            </div>
        `;
        if (typeof Chart !== 'undefined') {
            const gSeries = data.charts.user_growth || [];
            admCharts.growth = new Chart(document.getElementById('admGrowthChart'), {
                type: 'line',
                data: { labels: gSeries.map(x => x.date), datasets: [{ label: 'New Users', data: gSeries.map(x => x.count), borderColor: '#1D4ED8', backgroundColor: 'rgba(29,78,216,0.1)', fill: true, tension: 0.3 }] },
                options: { responsive: true, maintainAspectRatio: false },
            });
            admCharts.plan = new Chart(document.getElementById('admPlanChart'), {
                type: 'doughnut',
                data: { labels: ['Free', 'Pro', 'Premium'], datasets: [{ data: [s.free, s.pro, s.premium], backgroundColor: ['#64748B', '#F49437', '#000078'] }] },
                options: { responsive: true, maintainAspectRatio: false },
            });
        }
    }

    async function loadUsers(box, search = '') {
        const [{ ok, data }, supRes, grantRes] = await Promise.all([
            api(`/api/admin/users?q=${encodeURIComponent(search)}&limit=100`),
            api('/api/admin/support-access'),
            api('/api/admin/access-grants'),
        ]);
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        const grants = (supRes.ok && supRes.data.grants) || [];
        const adminEmails = (grantRes.ok && grantRes.data.admin_emails) || [];
        const freeEmails = (grantRes.ok && grantRes.data.free_premium_emails) || [];
        const isPrimaryOwner = !!(grantRes.ok && grantRes.data.is_primary_owner);
        box.innerHTML = `
            <div class="adm-grid-2" style="margin-bottom:16px;">
                ${isPrimaryOwner ? `
                <div class="adm-card">
                    <h2>Make Admin by Email</h2>
                    <p class="adm-note" style="margin-bottom:10px;">Enter any email address to grant Admin Panel access (takes effect immediately or upon signup).</p>
                    <div class="adm-filters" style="margin-bottom:10px;">
                        <input type="email" id="admGrantAdminEmail" placeholder="colleague@gmail.com">
                        <button type="button" class="btn btn-primary btn-sm" onclick="window._admGrantEmailAccess('admin')">Make Admin</button>
                    </div>
                    <div class="adm-table-wrap"><table class="adm-table">
                        <thead><tr><th>Admin Email</th><th>Action</th></tr></thead>
                        <tbody>
                            ${adminEmails.map(g => `<tr><td>${esc(g.email)}</td><td><button class="btn btn-danger-outline btn-xs" onclick="window._admRevokeEmailAccess('admin','${esc(g.email)}')">Revoke</button></td></tr>`).join('') || '<tr><td colspan="2">No delegated admins.</td></tr>'}
                        </tbody>
                    </table></div>
                </div>` : ''}
                <div class="adm-card">
                    <h2>Free All-Subscriptions by Email</h2>
                    <p class="adm-note" style="margin-bottom:10px;">Enter any email address so that user gets all Pro &amp; Premium subscriptions completely free.</p>
                    <div class="adm-filters" style="margin-bottom:10px;">
                        <input type="email" id="admGrantFreeEmail" placeholder="user@gmail.com">
                        <button type="button" class="btn btn-primary btn-sm" onclick="window._admGrantEmailAccess('free_premium')">Grant Free All-Access</button>
                    </div>
                    <div class="adm-table-wrap"><table class="adm-table">
                        <thead><tr><th>Email (Free Premium)</th><th>Action</th></tr></thead>
                        <tbody>
                            ${freeEmails.map(g => `<tr><td>${esc(g.email)}</td><td><button class="btn btn-danger-outline btn-xs" onclick="window._admRevokeEmailAccess('free_premium','${esc(g.email)}')">Revoke</button></td></tr>`).join('') || '<tr><td colspan="2">No free all-access grants.</td></tr>'}
                        </tbody>
                    </table></div>
                </div>
            </div>
            <div class="adm-card">
                <h2>User Management (${data.total})</h2>
                <p class="adm-note" style="margin-bottom:10px;">Private customer transactions, budgets, and goals are hidden by default. Use controlled Exceptional Support Access only for documented investigations.</p>
                <div class="adm-filters">
                    <input type="text" id="admUserSearch" placeholder="Search email, username or ID" value="${esc(search)}">
                    <button type="button" class="btn btn-primary btn-sm" onclick="window._admSearchUsers()">Search</button>
                </div>
                <div class="adm-table-wrap"><table class="adm-table">
                    <thead><tr><th>ID</th><th>User</th><th>Email</th><th>Plan</th><th>Status</th><th>Verified</th><th>Last Login</th><th>Actions</th></tr></thead>
                    <tbody>
                        ${(data.users || []).map(u => `<tr>
                            <td><code>${esc(u.public_id)}</code></td>
                            <td>${esc(u.username)}</td>
                            <td>${esc(u.email)}</td>
                            <td>${esc(u.plan_id)}</td>
                            <td><span class="adm-badge ${u.is_active ? 'ok' : 'bad'}">${u.is_active ? 'Active' : 'Suspended'}</span></td>
                            <td>${u.email_verified ? 'Yes' : 'No'}</td>
                            <td>${u.last_login ? esc(u.last_login.slice(0, 16).replace('T', ' ')) : 'Never'}</td>
                            <td><div class="adm-actions">
                                ${u.is_active
                                    ? `<button class="btn btn-danger-outline btn-xs" onclick="window._admUserAction('${esc(u.public_id)}','suspend')">Suspend</button>`
                                    : `<button class="btn btn-secondary btn-xs" onclick="window._admUserAction('${esc(u.public_id)}','reactivate')">Reactivate</button>`}
                                <button class="btn btn-secondary btn-xs" onclick="window._admUserAction('${esc(u.public_id)}','revoke-sessions')">Revoke</button>
                                <button class="btn btn-secondary btn-xs" onclick="window._admSupportModal('${esc(u.public_id)}')">Support Access</button>
                            </div></td>
                        </tr>`).join('') || '<tr><td colspan="8">No users found.</td></tr>'}
                    </tbody>
                </table></div>
            </div>
            <div class="adm-card">
                <h2>Exceptional Support Access Grants</h2>
                <div class="adm-table-wrap"><table class="adm-table">
                    <thead><tr><th>Grant ID</th><th>Target User</th><th>Scope</th><th>Reason</th><th>Status</th><th>Expires</th><th>Actions</th></tr></thead>
                    <tbody>
                        ${grants.map(g => `<tr>
                            <td><code>${esc(g.grant_uid)}</code></td>
                            <td><code>${esc(g.target_public_id)}</code></td>
                            <td>${esc(g.scope)}</td>
                            <td>${esc(g.reason)}</td>
                            <td><span class="adm-badge ${g.status === 'active' ? 'ok' : 'warn'}">${esc(g.status)}</span></td>
                            <td>${g.expires_at ? esc(g.expires_at.slice(0, 16).replace('T', ' ')) : '—'}</td>
                            <td>
                                ${g.status === 'active'
                                    ? `<button class="btn btn-secondary btn-xs" onclick="window._admReadSupport('${esc(g.grant_uid)}')">Read Records</button>
                                       <button class="btn btn-danger-outline btn-xs" onclick="window._admCloseSupport('${esc(g.grant_uid)}')">Close</button>`
                                    : '—'}
                            </td>
                        </tr>`).join('') || '<tr><td colspan="7">No support access grants created.</td></tr>'}
                    </tbody>
                </table></div>
            </div>`;
    }
    window._admReadSupport = async (uid) => {
        const { ok, data } = await api(`/api/admin/support-access/${encodeURIComponent(uid)}/records`);
        if (ok && data.success) {
            openModal(`Read-Only Support Records (${uid})`, `<pre style="white-space:pre-wrap;font-size:0.76rem;background:#F8FAFC;padding:12px;border-radius:8px;overflow:auto;max-height:360px;">${esc(JSON.stringify(data.records, null, 2))}</pre>`);
        } else {
            toast(data.error || 'Could not read grant records.', 'error');
        }
    };
    window._admCloseSupport = async (uid) => {
        const { ok, data } = await api(`/api/admin/support-access/${encodeURIComponent(uid)}/close`, { method: 'POST', body: JSON.stringify({ note: 'Closed from control center' }) });
        if (ok) { toast('Support access grant closed.'); refreshAdminSection(); }
        else toast(data.error || 'Failed to close grant.', 'error');
    };
    window._admSearchUsers = () => loadUsers(document.getElementById('admContent'), document.getElementById('admUserSearch').value);
    window._admGrantEmailAccess = async (grantType) => {
        const inputId = grantType === 'admin' ? 'admGrantAdminEmail' : 'admGrantFreeEmail';
        const email = (document.getElementById(inputId)?.value || '').trim();
        if (!email) { toast('Enter an email address first.', 'error'); return; }
        const { ok, data } = await api('/api/admin/access-grants', {
            method: 'POST',
            body: JSON.stringify({ email, grant_type: grantType }),
        });
        if (ok) {
            toast(grantType === 'admin' ? `${email} granted Admin access.` : `${email} granted Free All-Access (Premium).`);
            refreshAdminSection();
        } else {
            toast(data.error || 'Could not grant access.', 'error');
        }
    };
    window._admRevokeEmailAccess = async (grantType, email) => {
        const { ok, data } = await api('/api/admin/access-grants/revoke', {
            method: 'POST',
            body: JSON.stringify({ email, grant_type: grantType }),
        });
        if (ok) {
            toast(`Revoked ${grantType} access for ${email}.`);
            refreshAdminSection();
        } else {
            toast(data.error || 'Could not revoke access.', 'error');
        }
    };
    window._admUserAction = async (pid, action) => {
        const reason = prompt(`Document reason to ${action} user ${pid}:`);
        if (!reason) return;
        const { ok, data } = await api(`/api/admin/users/${encodeURIComponent(pid)}/${action}`, { method: 'POST', body: JSON.stringify({ reason }) });
        if (ok) { toast(`Action "${action}" completed.`); refreshAdminSection(); }
        else toast(data.error || 'Action failed.', 'error');
    };
    window._admSupportModal = (pid) => {
        openModal('Exceptional Support Access (Max 30 Min)', `
            <p class="adm-note" style="margin-bottom:10px;">Read-only, audited, time-limited access to account metadata/billing (never private transactions).</p>
            <div class="field-group" style="margin-bottom:8px;"><label>Scope</label><select id="supScope"><option value="account_summary">Account Summary</option><option value="subscription_billing">Subscription &amp; Billing</option></select></div>
            <div class="field-group" style="margin-bottom:8px;"><label>Duration (minutes, max 30)</label><input type="number" id="supMins" value="15" min="1" max="30"></div>
            <div class="field-group" style="margin-bottom:10px;"><label>Documented Reason (min 10 chars)</label><input type="text" id="supReason" placeholder="e.g. Investigating billing webhook mismatch"></div>
            <button type="button" class="btn btn-primary btn-full" onclick="window._admGrantSupport('${esc(pid)}')">Confirm &amp; Grant Read-Only Access</button>
        `);
    };
    window._admGrantSupport = async (pid) => {
        const { ok, data } = await api('/api/admin/support-access', {
            method: 'POST',
            body: JSON.stringify({
                target_public_id: pid,
                scope: document.getElementById('supScope').value,
                duration_minutes: Number(document.getElementById('supMins').value || 15),
                reason: document.getElementById('supReason').value,
                confirm: true,
            }),
        });
        if (ok) {
            toast(`Support grant ${data.grant.grant_uid} created (expires in ${document.getElementById('supMins').value}m).`);
            closeAdmModal();
        } else toast(data.error || 'Grant failed.', 'error');
    };

    async function loadSubscriptions(box) {
        const { ok, data } = await api('/api/admin/subscriptions');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `<div class="adm-card"><h2>Subscription Ledger</h2><div class="adm-table-wrap"><table class="adm-table">
            <thead><tr><th>Sub ID</th><th>User ID</th><th>Plan</th><th>Status</th><th>Provider</th><th>Renewal</th></tr></thead>
            <tbody>${(data.subscriptions || []).map(s => `<tr>
                <td><code>${esc(s.subscription_id)}</code></td><td><code>${esc(s.user_public_id)}</code></td>
                <td>${esc(s.plan_id)}</td><td>${esc(s.status)}</td><td>${esc(s.payment_provider)}</td>
                <td>${s.renewal_date ? esc(s.renewal_date.slice(0, 10)) : '—'}</td></tr>`).join('') || '<tr><td colspan="6">No subscriptions found.</td></tr>'}
            </tbody></table></div></div>`;
    }

    async function loadPlans(box) {
        const [pRes, hRes] = await Promise.all([api('/api/admin/plans'), api('/api/admin/plans/history')]);
        if (!pRes.ok) { box.innerHTML = `<div class="adm-card"><p>${esc(pRes.data.error)}</p></div>`; return; }
        box.innerHTML = `
            <div class="adm-card"><h2>Pricing &amp; Plans Management</h2>
                <p class="adm-note" style="margin-bottom:10px;">Price changes affect new purchases only and never silently alter existing active subscribers.</p>
                <div class="adm-table-wrap"><table class="adm-table">
                    <thead><tr><th>Plan</th><th>USD/mo</th><th>INR/mo</th><th>Active Subs</th><th>Purchase Status</th><th>Edit</th></tr></thead>
                    <tbody>${(pRes.data.plans || []).map(p => `<tr>
                        <td><strong>${esc(p.name)}</strong> (<code>${esc(p.id)}</code>)</td>
                        <td>$${p.price_usd}</td><td>₹${p.price_inr}</td><td>${p.active_subscribers}</td>
                        <td><span class="adm-badge ${p.is_active ? 'ok' : 'bad'}">${p.is_active ? 'Enabled' : 'Disabled'}</span></td>
                        <td><button class="btn btn-secondary btn-xs" onclick="window._admEditPlan('${esc(p.id)}', ${p.price_usd}, ${p.price_inr_paise}, ${p.is_active})">Update</button></td>
                    </tr>`).join('')}</tbody>
                </table></div>
            </div>
            <div class="adm-card"><h2>Price Change History</h2><div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>Plan</th><th>Old → New (USD)</th><th>Old → New (INR)</th><th>Reason</th><th>By</th><th>When</th></tr></thead>
                <tbody>${(hRes.data.history || []).map(h => `<tr>
                    <td>${esc(h.plan_id)}</td><td>$${h.previous_price_usd} → $${h.new_price_usd}</td>
                    <td>₹${h.previous_price_inr} → ₹${h.new_price_inr}</td><td>${esc(h.reason)}</td>
                    <td>${esc(h.changed_by_email)}</td><td>${h.created_at ? esc(h.created_at.slice(0, 16).replace('T', ' ')) : ''}</td>
                </tr>`).join('') || '<tr><td colspan="6">No price changes recorded yet.</td></tr>'}</tbody>
            </table></div></div>`;
    }
    window._admEditPlan = (id, usd, paise, active) => {
        openModal(`Confirm Price / Plan Update: ${id}`, `
            <div class="field-group" style="margin-bottom:8px;"><label>New USD Price</label><input type="number" id="plUsd" value="${usd}" min="0"></div>
            <div class="field-group" style="margin-bottom:8px;"><label>New INR Price (paise, e.g. 49900 = ₹499)</label><input type="number" id="plInr" value="${paise}" min="0"></div>
            <div class="field-group" style="margin-bottom:8px;"><label><input type="checkbox" id="plActive" ${active ? 'checked' : ''}> Enable for new purchases</label></div>
            <div class="field-group" style="margin-bottom:10px;"><label>Reason for change (required)</label><input type="text" id="plReason" placeholder="e.g. Q1 pricing adjustment"></div>
            <button type="button" class="btn btn-primary btn-full" onclick="window._admSavePlan('${esc(id)}')">Confirm &amp; Save Plan Update</button>
        `);
    };
    window._admSavePlan = async (id) => {
        const { ok, data } = await api(`/api/admin/plans/${encodeURIComponent(id)}`, {
            method: 'PUT',
            body: JSON.stringify({
                price_usd: Number(document.getElementById('plUsd').value),
                price_inr_paise: Number(document.getElementById('plInr').value),
                is_active: document.getElementById('plActive').checked,
                reason: document.getElementById('plReason').value,
                confirm: true,
            }),
        });
        if (ok) { toast('Plan updated and audited.'); closeAdmModal(); refreshAdminSection(); }
        else toast(data.error || 'Update failed.', 'error');
    };

    async function loadPromos(box) {
        const { ok, data } = await api('/api/admin/promos');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `
            <div class="adm-card"><h2>Create Promo Code</h2>
                <div class="adm-form-grid">
                    <div class="adm-field"><label for="prCode">Code</label><input id="prCode" placeholder="e.g. SAVE20"></div>
                    <div class="adm-field"><label for="prType">Type</label><select id="prType"><option value="percent">Percent (%)</option><option value="fixed">Fixed (minor units)</option></select></div>
                    <div class="adm-field"><label for="prVal">Value</label><input id="prVal" type="number" placeholder="20"></div>
                    <div class="adm-field"><label for="prMax">Max Uses</label><input id="prMax" type="number" value="1" min="1" placeholder="1 (one-time)"></div>
                    <div class="adm-field"><label for="prExp">Expires</label><input id="prExp" type="date"></div>
                    <button class="btn btn-primary btn-sm" onclick="window._admCreatePromo()">Create Promo</button>
                </div>
            </div>
            <div class="adm-card"><h2>Promo Codes</h2><div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>Code</th><th>Discount</th><th>Plans</th><th>Uses</th><th>Status</th><th>Expires</th><th>Action</th></tr></thead>
                <tbody>${(data.promos || []).map(p => `<tr>
                    <td><code>${esc(p.code)}</code></td><td>${p.discount_type === 'percent' ? esc(p.discount_value) + '%' : esc(p.discount_value) + ' ' + esc(p.currency)}</td>
                    <td>${esc((p.applicable_plans || []).join(', '))}</td>
                    <td>${p.total_redemptions}${p.max_redemptions != null ? ' / ' + p.max_redemptions : ''}</td>
                    <td><span class="adm-badge ${p.status === 'active' ? 'ok' : 'warn'}">${esc(p.status)}</span></td>
                    <td>${p.expires_at ? esc(p.expires_at.slice(0, 10)) : 'Never'}</td>
                    <td><button class="btn btn-secondary btn-xs" onclick="window._admTogglePromo(${p.id})">${p.is_active ? 'Deactivate' : 'Activate'}</button></td>
                </tr>`).join('') || '<tr><td colspan="7">No promo codes created yet.</td></tr>'}</tbody>
            </table></div></div>`;
    }
    window._admCreatePromo = async () => {
        const exp = document.getElementById('prExp').value;
        const { ok, data } = await api('/api/admin/promos', {
            method: 'POST',
            body: JSON.stringify({
                code: document.getElementById('prCode').value,
                discount_type: document.getElementById('prType').value,
                discount_value: Number(document.getElementById('prVal').value || 0),
                max_redemptions: Math.max(1, Number(document.getElementById('prMax').value || 1)),
                one_time_use: true,
                expires_at: exp ? `${exp}T23:59:59Z` : null,
            }),
        });
        if (ok) { toast('Promo code created.'); refreshAdminSection(); }
        else toast(data.error || 'Create failed.', 'error');
    };
    window._admTogglePromo = async (id) => {
        const { ok, data } = await api(`/api/admin/promos/${id}/toggle`, { method: 'POST' });
        if (ok) { toast('Promo status toggled.'); refreshAdminSection(); }
        else toast(data.error || 'Failed.', 'error');
    };

    async function loadPayments(box) {
        const { ok, data } = await api('/api/admin/payments');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `<div class="adm-card"><h2>Payment Ledger</h2><div class="adm-table-wrap"><table class="adm-table">
            <thead><tr><th>Payment UID</th><th>Invoice</th><th>Plan</th><th>Amount</th><th>Refunded</th><th>Status</th><th>Provider</th><th>Action</th></tr></thead>
            <tbody>${(data.payments || []).map(p => `<tr>
                <td><code>${esc(p.payment_uid)}</code></td><td>${esc(p.invoice_number)}</td><td>${esc(p.plan_id)}</td>
                <td>${esc(p.currency)} ${p.amount}</td><td>${esc(p.currency)} ${p.refunded}</td>
                <td><span class="adm-badge ${p.status === 'verified' ? 'ok' : (p.status === 'failed' ? 'bad' : 'warn')}">${esc(p.status)}</span></td>
                <td>${esc(p.provider)}</td>
                <td>${(p.status === 'verified' || p.status === 'partially_refunded') ? `<button class="btn btn-danger-outline btn-xs" onclick="window._admRefund('${esc(p.payment_uid)}')">Refund</button>` : '—'}</td>
            </tr>`).join('') || '<tr><td colspan="8">No payment records found.</td></tr>'}</tbody>
        </table></div></div>`;
    }
    window._admRefund = async (uid) => {
        const reason = prompt(`Document reason to initiate real provider refund for ${uid}:`);
        if (!reason) return;
        const { ok, data } = await api(`/api/admin/payments/${encodeURIComponent(uid)}/refund`, { method: 'POST', body: JSON.stringify({ confirm: true, reason }) });
        if (ok) { toast('Refund initiated via provider API.'); refreshAdminSection(); }
        else toast(data.error || 'Refund failed.', 'error');
    };

    async function loadCampaigns(box) {
        const { ok, data } = await api('/api/admin/campaigns');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `
            <div class="adm-card"><h2>Create Announcement / Banner</h2>
                <div class="adm-form-grid">
                    <div class="adm-field"><label for="cmTitle">Title</label><input id="cmTitle" placeholder="Banner title"></div>
                    <div class="adm-field"><label for="cmBody">Message</label><input id="cmBody" placeholder="Message body"></div>
                    <div class="adm-field"><label for="cmTarget">Target Segment</label><select id="cmTarget"><option value="all">All Users</option><option value="free">Free Users</option><option value="pro">Pro Users</option><option value="premium">Premium Users</option><option value="new_users">New Users</option></select></div>
                    <div class="adm-field"><label for="cmCtaLabel">CTA Label</label><input id="cmCtaLabel" placeholder="Optional"></div>
                    <div class="adm-field"><label for="cmCtaUrl">CTA URL</label><input id="cmCtaUrl" placeholder="https:// or /"></div>
                    <button class="btn btn-primary btn-sm" onclick="window._admCreateCampaign()">Save Draft</button>
                </div>
            </div>
            <div class="adm-card"><h2>Campaigns</h2><div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>Title</th><th>Target</th><th>Status</th><th>Impressions</th><th>Clicks</th><th>CTR</th><th>Actions</th></tr></thead>
                <tbody>${(data.campaigns || []).map(c => `<tr>
                    <td>${esc(c.title)}</td><td>${esc(c.target_segment)}</td><td><span class="adm-badge info">${esc(c.status)}</span></td>
                    <td>${c.impressions}</td><td>${c.clicks}</td><td>${c.ctr_pct}%</td>
                    <td>
                        <button class="btn btn-secondary btn-xs" onclick="window._admSetCmpStatus('${esc(c.campaign_uid)}','${c.status === 'published' ? 'unpublished' : 'published'}')">${c.status === 'published' ? 'Unpublish' : 'Publish'}</button>
                        <button class="btn btn-danger-outline btn-xs" onclick="window._admDelCmp('${esc(c.campaign_uid)}')">Delete</button>
                    </td>
                </tr>`).join('') || '<tr><td colspan="7">No campaigns created yet.</td></tr>'}</tbody>
            </table></div></div>`;
    }
    window._admCreateCampaign = async () => {
        const { ok, data } = await api('/api/admin/campaigns', {
            method: 'POST',
            body: JSON.stringify({
                title: document.getElementById('cmTitle').value,
                body: document.getElementById('cmBody').value,
                target_segment: document.getElementById('cmTarget').value,
                cta_label: document.getElementById('cmCtaLabel').value,
                cta_url: document.getElementById('cmCtaUrl').value,
            }),
        });
        if (ok) { toast('Campaign draft created.'); refreshAdminSection(); }
        else toast(data.error || 'Failed.', 'error');
    };
    window._admSetCmpStatus = async (uid, st) => {
        const { ok } = await api(`/api/admin/campaigns/${encodeURIComponent(uid)}/status`, { method: 'POST', body: JSON.stringify({ status: st }) });
        if (ok) { toast(`Campaign ${st}.`); refreshAdminSection(); }
    };
    window._admDelCmp = async (uid) => {
        if (!confirm('Delete this campaign?')) return;
        const { ok } = await api(`/api/admin/campaigns/${encodeURIComponent(uid)}`, { method: 'DELETE' });
        if (ok) { toast('Campaign deleted.'); refreshAdminSection(); }
    };

    async function loadAnalytics(box) {
        const { ok, data } = await api(`/api/admin/analytics?${rangeQuery()}`);
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `
            <div class="adm-kpis">
                <div class="adm-kpi"><div class="adm-kpi-label">Conversion Rate</div><div class="adm-kpi-val">${data.kpis.conversion_rate_pct}%</div><div class="adm-kpi-sub">${esc(data.formulas.conversion_rate_pct)}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Churn Rate</div><div class="adm-kpi-val">${data.kpis.churn_rate_pct}%</div><div class="adm-kpi-sub">${esc(data.formulas.churn_rate_pct)}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">API Errors (range)</div><div class="adm-kpi-val">${data.kpis.api_errors_in_range}</div><div class="adm-kpi-sub">Privacy-minimized telemetry</div></div>
            </div>
            <div class="adm-card"><h2>Feature / Section Usage</h2><div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>Section</th><th>Events</th><th>Avg Latency (ms)</th></tr></thead>
                <tbody>${(data.section_usage || []).map(r => `<tr><td>${esc(r.section)}</td><td>${r.events}</td><td>${r.avg_ms}</td></tr>`).join('') || '<tr><td colspan="3">No raw telemetry events recorded in this period.</td></tr>'}</tbody>
            </table></div></div>`;
    }

    async function loadSecurity(box) {
        const { ok, data } = await api('/api/admin/security');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        const c = data.counts;
        box.innerHTML = `
            <div class="adm-kpis">
                <div class="adm-kpi"><div class="adm-kpi-label">Auth Failures (7d)</div><div class="adm-kpi-val">${c.auth_failures_7d}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Lockouts (7d)</div><div class="adm-kpi-val">${c.account_lockouts_7d}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">OTP Failures (7d)</div><div class="adm-kpi-val">${c.otp_failures_7d}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Webhook Fails (7d)</div><div class="adm-kpi-val">${c.webhook_failures_7d}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Uptime</div><div class="adm-kpi-val">${Math.floor(data.uptime_seconds / 60)}m</div><div class="adm-kpi-sub">DB: ${esc(data.database)}</div></div>
            </div>
            <div class="adm-card"><h2>Recent Security Events</h2><div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>Time</th><th>Action</th><th>Resource</th><th>IP</th><th>Correlation ID</th></tr></thead>
                <tbody>${(data.events || []).map(e => `<tr><td>${e.created_at ? esc(e.created_at.slice(0, 19).replace('T', ' ')) : ''}</td><td>${esc(e.action)}</td><td>${esc(e.resource_type)}</td><td>${esc(e.ip_address || '—')}</td><td><code>${esc(e.request_id || '—')}</code></td></tr>`).join('') || '<tr><td colspan="5">No recent security failures recorded.</td></tr>'}</tbody>
            </table></div></div>`;
    }

    async function loadAudit(box) {
        const { ok, data } = await api('/api/admin/audit-logs?limit=150');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `<div class="adm-card"><h2>Immutable Admin &amp; Security Audit Logs</h2>
            <p class="adm-note" style="margin-bottom:8px;">Read-only. Access to this view is itself audited. PUT/PATCH/DELETE return HTTP 405.</p>
            <div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Resource</th><th>Reason</th><th>Request ID</th></tr></thead>
                <tbody>${(data.logs || []).map(l => `<tr>
                    <td>${l.created_at ? esc(l.created_at.slice(0, 19).replace('T', ' ')) : ''}</td>
                    <td>${esc(l.actor_email || 'system/anonymized')}</td><td><code>${esc(l.action)}</code></td>
                    <td>${esc(l.resource_type)}:${esc(l.resource_id)}</td><td>${esc(l.reason || '—')}</td><td><code>${esc(l.request_id || '—')}</code></td>
                </tr>`).join('')}</tbody>
            </table></div></div>`;
    }

    async function loadReports(box) {
        const { ok, data } = await api('/api/admin/exports');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `
            <div class="adm-card"><h2>Generate Private Export (24h Auto-Expiry)</h2>
                <div class="adm-form-grid">
                    <div class="adm-field"><label for="expType">Report</label><select id="expType"><option value="users">Users Summary</option><option value="subscriptions">Subscriptions</option><option value="revenue">Revenue</option><option value="payments">Payments</option><option value="promos">Promo Codes</option><option value="campaigns">Campaigns</option><option value="analytics">Analytics</option><option value="audit">Audit Logs</option></select></div>
                    <div class="adm-field"><label for="expFmt">Format</label><select id="expFmt"><option value="csv">CSV</option><option value="pdf">PDF</option></select></div>
                    <button class="btn btn-primary btn-sm" onclick="window._admCreateExport()">Generate Export</button>
                </div>
            </div>
            <div class="adm-card"><h2>Available Temporary Exports</h2><div class="adm-table-wrap"><table class="adm-table">
                <thead><tr><th>Report</th><th>Format</th><th>Rows</th><th>Expires</th><th>Action</th></tr></thead>
                <tbody>${(data.exports || []).map(e => `<tr>
                    <td>${esc(e.report_type)}</td><td>${esc(e.file_format.toUpperCase())}</td><td>${e.row_count}</td>
                    <td>${e.expires_at ? esc(e.expires_at.slice(0, 16).replace('T', ' ')) : ''}</td>
                    <td><a class="btn btn-secondary btn-xs" href="${esc(e.download_url)}">Download</a></td>
                </tr>`).join('') || '<tr><td colspan="5">No active temporary exports.</td></tr>'}</tbody>
            </table></div></div>`;
    }
    window._admCreateExport = async () => {
        const { ok, data } = await api('/api/admin/exports', {
            method: 'POST',
            body: JSON.stringify({ report_type: document.getElementById('expType').value, file_format: document.getElementById('expFmt').value }),
        });
        if (ok) { toast('Private export generated (expires in 24h).'); refreshAdminSection(); }
        else toast(data.error || 'Failed.', 'error');
    };

    async function loadRetention(box) {
        const [rRes, hRes, bRes] = await Promise.all([
            api('/api/admin/retention'),
            api('/api/admin/retention/legal-holds'),
            api('/api/admin/retention/backups'),
        ]);
        if (!rRes.ok) { box.innerHTML = `<div class="adm-card"><p>${esc(rRes.data.error)}</p></div>`; return; }
        const r = rRes.data;
        const backups = (bRes.ok && bRes.data.backups) || [];
        box.innerHTML = `
            <div class="adm-kpis">
                <div class="adm-kpi"><div class="adm-kpi-label">Active Legal Holds</div><div class="adm-kpi-val">${r.legal_holds_count}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Active Exports / Expired</div><div class="adm-kpi-val">${r.exports_status.active} / ${r.exports_status.awaiting_deletion}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Active Backups / Expired</div><div class="adm-kpi-val">${r.backups_status.active} / ${r.backups_status.expired_or_deleted}</div></div>
                <div class="adm-kpi"><div class="adm-kpi-label">Anonymized Tax Records</div><div class="adm-kpi-val">${r.retained_accounting_records_count}</div></div>
            </div>
            <div class="adm-card">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
                    <h2 style="margin:0;">Data Retention Policies</h2>
                    <button class="btn btn-primary btn-sm" onclick="window._admRunCleanup()">Run Cleanup Now</button>
                </div>
                <div class="adm-table-wrap"><table class="adm-table">
                    <thead><tr><th>Category</th><th>Retention (Days)</th><th>Floor</th><th>Mode</th><th>Awaiting</th><th>Held</th><th>Action</th></tr></thead>
                    <tbody>${(r.policies || []).map(p => `<tr>
                        <td><strong>${esc(p.label)}</strong><div class="adm-note">${esc(p.description)}</div></td>
                        <td>${p.retention_days != null ? p.retention_days : 'Indefinite / Policy'}</td>
                        <td>${p.is_statutory_floor ? 'Statutory' : '—'}</td><td>${esc(p.handling_mode)}</td>
                        <td>${p.awaiting_deletion}</td><td>${p.protected_by_hold}</td>
                        <td><button class="btn btn-secondary btn-xs" onclick="window._admEditPolicy('${esc(p.category)}', ${p.retention_days != null ? p.retention_days : 'null'}, ${p.min_retention_days != null ? p.min_retention_days : 'null'})">Edit</button></td>
                    </tr>`).join('')}</tbody>
                </table></div>
            </div>
            <div class="adm-card"><h2>Legal Holds</h2>
                <div class="adm-form-grid" style="margin-bottom:12px;">
                    <div class="adm-field"><label for="lhCat">Category</label><input id="lhCat" placeholder="e.g. raw_analytics_events"></div>
                    <div class="adm-field"><label for="lhReason">Reason</label><input id="lhReason" placeholder="Documented legal/dispute reason"></div>
                    <button class="btn btn-secondary btn-sm" onclick="window._admAddHold()">Create Legal Hold</button>
                </div>
                <div class="adm-table-wrap"><table class="adm-table">
                    <thead><tr><th>ID</th><th>Category</th><th>Reason</th><th>Status</th><th>Action</th></tr></thead>
                    <tbody>${(hRes.data.legal_holds || []).map(h => `<tr>
                        <td><code>${esc(h.hold_uid)}</code></td><td>${esc(h.category)}</td><td>${esc(h.reason)}</td><td>${esc(h.status)}</td>
                        <td>${h.status === 'active' ? `<button class="btn btn-secondary btn-xs" onclick="window._admReleaseHold('${esc(h.hold_uid)}')">Release</button>` : '—'}</td>
                    </tr>`).join('') || '<tr><td colspan="5">No legal holds active.</td></tr>'}</tbody>
                </table></div>
            </div>
            <div class="adm-card">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
                    <h2 style="margin:0;">Backup Records</h2>
                    <button class="btn btn-secondary btn-sm" onclick="window._admRecordBackup()">Record Backup</button>
                </div>
                <div class="adm-table-wrap"><table class="adm-table">
                    <thead><tr><th>Backup ID</th><th>Location</th><th>Encrypted</th><th>Status</th><th>Created</th><th>Expires</th></tr></thead>
                    <tbody>${backups.map(b => `<tr>
                        <td><code>${esc(b.backup_uid)}</code></td><td>${esc(b.storage_location)}</td><td>${b.encrypted ? 'Yes' : 'No'}</td>
                        <td>${esc(b.status)}</td><td>${b.created_at ? esc(b.created_at.slice(0, 10)) : '—'}</td><td>${b.expires_at ? esc(b.expires_at.slice(0, 10)) : '—'}</td>
                    </tr>`).join('') || '<tr><td colspan="6">No backup metadata recorded yet.</td></tr>'}</tbody>
                </table></div>
            </div>`;
    }
    window._admEditPolicy = (cat, curDays, minDays) => {
        openModal(`Edit Retention Policy: ${cat}`, `
            <p class="adm-note" style="margin-bottom:8px;">Minimum statutory/policy floor: ${minDays != null ? minDays + ' days' : 'none'}.</p>
            <div class="field-group" style="margin-bottom:8px;"><label>Retention Days</label><input type="number" id="polDays" value="${curDays != null ? curDays : ''}" min="${minDays || 1}"></div>
            <div class="field-group" style="margin-bottom:10px;"><label>Reason</label><input type="text" id="polReason" placeholder="e.g. Updated legal guidance"></div>
            <button type="button" class="btn btn-primary btn-full" onclick="window._admSavePolicy('${esc(cat)}')">Confirm &amp; Update Policy</button>
        `);
    };
    window._admSavePolicy = async (cat) => {
        const raw = document.getElementById('polDays').value.trim();
        const { ok, data } = await api(`/api/admin/retention/policies/${encodeURIComponent(cat)}`, {
            method: 'PUT',
            body: JSON.stringify({ retention_days: raw ? Number(raw) : null, reason: document.getElementById('polReason').value, confirm: true }),
        });
        if (ok) { toast('Retention policy updated.'); closeAdmModal(); refreshAdminSection(); }
        else toast(data.error || 'Update failed.', 'error');
    };
    window._admRecordBackup = async () => {
        const loc = prompt('Backup storage location label (e.g. render_postgres_daily):', 'managed_provider');
        if (!loc) return;
        const { ok, data } = await api('/api/admin/retention/backups', {
            method: 'POST',
            body: JSON.stringify({ storage_location: loc, encrypted: true }),
        });
        if (ok) { toast(`Backup recorded (${data.backup_uid}).`); refreshAdminSection(); }
        else toast(data.error || 'Failed to record backup.', 'error');
    };
    window._admRunCleanup = async () => {
        if (!confirm('Execute idempotent retention cleanup now (respects legal holds & statutory floors)?')) return;
        const { ok, data } = await api('/api/admin/retention/cleanup', { method: 'POST', body: JSON.stringify({ confirm: true }) });
        if (ok) { toast(`Cleanup ${data.status}.`); refreshAdminSection(); }
        else toast(data.error || 'Cleanup failed.', 'error');
    };
    window._admAddHold = async () => {
        const { ok, data } = await api('/api/admin/retention/legal-holds', {
            method: 'POST',
            body: JSON.stringify({ category: document.getElementById('lhCat').value, reason: document.getElementById('lhReason').value }),
        });
        if (ok) { toast('Legal hold created.'); refreshAdminSection(); }
        else toast(data.error || 'Failed.', 'error');
    };
    window._admReleaseHold = async (uid) => {
        const { ok } = await api(`/api/admin/retention/legal-holds/${encodeURIComponent(uid)}/release`, { method: 'POST' });
        if (ok) { toast('Legal hold released.'); refreshAdminSection(); }
    };

    async function loadSettings(box) {
        const { ok, data } = await api('/api/admin/settings');
        if (!ok) { box.innerHTML = `<div class="adm-card"><p>${esc(data.error)}</p></div>`; return; }
        box.innerHTML = `
            <div class="adm-card"><h2>Owner Account Security</h2>
                <p class="adm-note">Owner Email: <strong>${esc(data.owner.email)}</strong> · Immutable ID Pinned: <strong>${data.owner.owner_uid_pinned ? 'Yes' : 'Not yet pinned (set OWNER_USER_ID env)'}</strong> · TOTP MFA: <strong>${data.owner.mfa_enabled ? 'Enabled' : 'Disabled'}</strong></p>
                <div style="margin-top:10px;"><a href="/settings" class="btn btn-secondary btn-sm">Manage MFA &amp; Active Sessions</a></div>
            </div>
            <div class="adm-card"><h2>Control Center Preferences</h2>
                <div class="adm-form-grid">
                    <div class="adm-field"><label for="stRange">Default Date Range</label><select id="stRange"><option value="today" ${data.preferences.default_date_range === 'today' ? 'selected' : ''}>Today</option><option value="7d" ${data.preferences.default_date_range === '7d' ? 'selected' : ''}>7d</option><option value="30d" ${data.preferences.default_date_range === '30d' ? 'selected' : ''}>30d</option><option value="90d" ${data.preferences.default_date_range === '90d' ? 'selected' : ''}>90d</option><option value="year" ${data.preferences.default_date_range === 'year' ? 'selected' : ''}>This Year</option></select></div>
                    <div class="adm-field"><label for="stFmt">Default Export Format</label><select id="stFmt"><option value="csv" ${data.preferences.export_format === 'csv' ? 'selected' : ''}>CSV</option><option value="pdf" ${data.preferences.export_format === 'pdf' ? 'selected' : ''}>PDF</option></select></div>
                    <button class="btn btn-primary btn-sm" onclick="window._admSaveSettings()">Save Preferences</button>
                </div>
            </div>`;
    }
    window._admSaveSettings = async () => {
        const { ok } = await api('/api/admin/settings', {
            method: 'PUT',
            body: JSON.stringify({ default_date_range: document.getElementById('stRange').value, export_format: document.getElementById('stFmt').value }),
        });
        if (ok) toast('Preferences saved.');
    };

    const LOADERS = {
        overview: loadOverview, users: loadUsers, subscriptions: loadSubscriptions, plans: loadPlans,
        promos: loadPromos, payments: loadPayments, campaigns: loadCampaigns, analytics: loadAnalytics,
        security: loadSecurity, audit: loadAudit, reports: loadReports, retention: loadRetention, settings: loadSettings,
    };

    window.refreshAdminSection = async () => {
        destroyCharts();
        const box = document.getElementById('admContent');
        box.innerHTML = '<div class="adm-card"><p>Loading...</p></div>';
        const fn = LOADERS[activeSec] || loadOverview;
        try { await fn(box); } catch (e) { if (e.message !== 'unauthorized') box.innerHTML = '<div class="adm-card"><p>Error loading section.</p></div>'; }
    };

    document.querySelectorAll('.adm-nav-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            activeSec = btn.dataset.sec;
            document.querySelectorAll('.adm-nav-btn').forEach(b => b.classList.toggle('active', b === btn));
            document.getElementById('admPageTitle').textContent = TITLES[activeSec] || 'Overview';
            window.toggleAdmSidebar(false);
            refreshAdminSection();
        });
    });

    window.addEventListener('DOMContentLoaded', () => refreshAdminSection());
})();
