/**
 * Accessible, zero-trust OTP Verification Card component.
 * Displays masked target, 6-digit numeric input, live 10-min expiry countdown,
 * 60-second resend cooldown timer, and inline error/remaining-attempts feedback.
 */
(function (global) {
    'use strict';

    function formatDuration(sec) {
        const s = Math.max(0, Math.floor(sec));
        const m = Math.floor(s / 60);
        const rem = s % 60;
        return `${m}:${String(rem).padStart(2, '0')}`;
    }

    function createOtpVerificationCard(container, opts) {
        if (!container) return null;
        let state = {
            challengeId: opts.challengeId || '',
            flowToken: opts.flowToken || '',
            maskedTarget: opts.maskedTarget || '',
            expiresRemaining: Number(opts.expiresIn || 600),
            cooldownRemaining: Number(opts.resendCooldown || 60),
            busy: false,
            timerId: null,
        };

        container.innerHTML = `
            <div class="otp-card" role="region" aria-label="One-Time Password verification" style="border:1px solid var(--border-subtle,#E2E8F0);border-radius:10px;padding:16px;background:var(--bg-canvas,#F8FAFC);">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px;">
                    <strong style="font-size:0.9rem;color:var(--text-primary,#0F172A);">Verify your code</strong>
                    <span class="otp-expiry-timer" style="font-size:0.78rem;color:var(--text-muted,#64748B);">Expires in ${formatDuration(state.expiresRemaining)}</span>
                </div>
                <p class="otp-masked-target" style="font-size:0.82rem;color:var(--text-secondary,#475569);margin-bottom:12px;">
                    Code sent to <strong></strong>
                </p>
                <div class="otp-error-msg" role="alert" style="display:none;margin-bottom:10px;padding:8px 10px;border-radius:6px;background:#FEF2F2;border:1px solid #FECACA;color:#B91C1C;font-size:0.8rem;"></div>
                <div class="otp-row" style="margin-bottom:12px;">
                    <input type="text" class="otp-code-input" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="6-digit code" aria-label="6-digit verification code" required>
                    <button type="button" class="btn btn-secondary btn-sm otp-resend-btn" disabled>Resend (${state.cooldownRemaining}s)</button>
                </div>
                <button type="button" class="btn btn-primary btn-full otp-verify-btn">Verify &amp; Continue</button>
            </div>
        `;

        const targetStrong = container.querySelector('.otp-masked-target strong');
        const expiryEl = container.querySelector('.otp-expiry-timer');
        const errEl = container.querySelector('.otp-error-msg');
        const inputEl = container.querySelector('.otp-code-input');
        const resendBtn = container.querySelector('.otp-resend-btn');
        const verifyBtn = container.querySelector('.otp-verify-btn');
        if (targetStrong) targetStrong.textContent = state.maskedTarget;

        function showError(msg) {
            if (!errEl) return;
            errEl.textContent = msg || '';
            errEl.style.display = msg ? 'block' : 'none';
        }

        function syncTimers() {
            if (expiryEl) {
                expiryEl.textContent = state.expiresRemaining > 0
                    ? `Expires in ${formatDuration(state.expiresRemaining)}`
                    : 'Code expired';
            }
            if (resendBtn) {
                if (state.cooldownRemaining > 0) {
                    resendBtn.disabled = true;
                    resendBtn.textContent = `Resend (${state.cooldownRemaining}s)`;
                } else {
                    resendBtn.disabled = state.busy;
                    resendBtn.textContent = 'Resend code';
                }
            }
        }

        state.timerId = setInterval(() => {
            if (state.expiresRemaining > 0) state.expiresRemaining -= 1;
            if (state.cooldownRemaining > 0) state.cooldownRemaining -= 1;
            syncTimers();
        }, 1000);
        syncTimers();

        inputEl.addEventListener('input', () => {
            inputEl.value = inputEl.value.replace(/\D/g, '').slice(0, 6);
        });

        verifyBtn.addEventListener('click', async () => {
            if (state.busy) return;
            const otp = inputEl.value.trim();
            if (!/^\d{6}$/.test(otp)) {
                showError('Enter the 6-digit verification code.');
                inputEl.focus();
                return;
            }
            showError('');
            state.busy = true;
            verifyBtn.disabled = true;
            verifyBtn.textContent = 'Verifying...';
            try {
                await opts.onVerify({
                    challengeId: state.challengeId,
                    flowToken: state.flowToken,
                    otp,
                    showError,
                });
            } finally {
                state.busy = false;
                verifyBtn.disabled = false;
                verifyBtn.textContent = 'Verify & Continue';
                syncTimers();
            }
        });

        resendBtn.addEventListener('click', async () => {
            if (state.busy || state.cooldownRemaining > 0) return;
            showError('');
            state.busy = true;
            resendBtn.disabled = true;
            try {
                const res = await fetch('/api/auth/otp/resend', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ flow_token: state.flowToken }),
                });
                const data = await res.json().catch(() => ({}));
                if (res.ok && data.success) {
                    state.challengeId = data.challenge_id || state.challengeId;
                    state.flowToken = data.flow_token || state.flowToken;
                    state.expiresRemaining = Number(data.expires_in || 600);
                    state.cooldownRemaining = Number(data.resend_cooldown || 60);
                    inputEl.value = '';
                } else {
                    if (data.retry_after) state.cooldownRemaining = Number(data.retry_after);
                    showError(data.error || 'Could not resend code.');
                }
            } catch {
                showError('Network error while resending code.');
            } finally {
                state.busy = false;
                syncTimers();
            }
        });

        return {
            destroy() {
                if (state.timerId) clearInterval(state.timerId);
            },
            showError,
        };
    }

    global.RupeesOtpCard = { create: createOtpVerificationCard };
})(window);
