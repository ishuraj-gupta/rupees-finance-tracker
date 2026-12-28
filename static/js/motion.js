/* ==========================================================================
   Rupees Finance Tracker — Lightweight Motion & Micro-Interaction Controller
   Zero dependencies, progressive enhancement, respects prefers-reduced-motion
   ========================================================================== */

(function () {
    'use strict';

    const reducedMotionQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    const finePointerQuery = window.matchMedia ? window.matchMedia('(pointer: fine)') : null;

    function prefersReducedMotion() {
        return Boolean(reducedMotionQuery && reducedMotionQuery.matches);
    }

    function isFinePointer() {
        return Boolean(finePointerQuery && finePointerQuery.matches);
    }

    /* ----------------------------------------------------------------------
       1. Tab Pill Glide
       ---------------------------------------------------------------------- */
    function ensureTabPill(container) {
        if (!container) return null;
        container.classList.add('rf-pill-group');
        let pill = container.querySelector(':scope > .rf-tab-pill');
        if (!pill) {
            pill = document.createElement('span');
            pill.className = 'rf-tab-pill';
            pill.setAttribute('aria-hidden', 'true');
            container.prepend(pill);
        }
        return pill;
    }

    function syncTabPill(container, activeSelector) {
        if (!container) return;
        const active = container.querySelector(activeSelector || '.active');
        const pill = ensureTabPill(container);
        if (!pill || !active || active.offsetWidth === 0 || active.offsetHeight === 0) {
            container.classList.remove('rf-pill-ready');
            return;
        }
        const cRect = container.getBoundingClientRect();
        const aRect = active.getBoundingClientRect();
        const left = aRect.left - cRect.left;
        const top = aRect.top - cRect.top;

        if (!container.classList.contains('rf-pill-ready') || prefersReducedMotion()) {
            const prevTransition = pill.style.transition;
            pill.style.transition = 'none';
            pill.style.width = `${aRect.width}px`;
            pill.style.height = `${aRect.height}px`;
            pill.style.transform = `translate3d(${left}px, ${top}px, 0)`;
            pill.getBoundingClientRect();
            pill.style.transition = prevTransition;
            container.classList.add('rf-pill-ready');
            return;
        }

        // Asymmetric edge glide: leading edge leads briefly via timing difference in CSS
        pill.style.width = `${aRect.width}px`;
        pill.style.height = `${aRect.height}px`;
        pill.style.transform = `translate3d(${left}px, ${top}px, 0)`;
        container.classList.add('rf-pill-ready');
    }

    function initTabPills() {
        const refreshAll = () => {
            document.querySelectorAll('.segmented-tabs').forEach(el => syncTabPill(el, '.tab-btn.active'));
            document.querySelectorAll('.fnav-center').forEach(el => syncTabPill(el, '.fnav-link.active'));
        };
        refreshAll();
        let resizeTimer = null;
        window.addEventListener('resize', () => {
            clearTimeout(resizeTimer);
            resizeTimer = setTimeout(refreshAll, 80);
        });
    }

    /* ----------------------------------------------------------------------
       2. Magnetic Buttons (Desktop Pointer-Fine Only)
       ---------------------------------------------------------------------- */
    function initMagneticButtons() {
        if (!isFinePointer() || prefersReducedMotion()) return;
        const MAX_SHIFT = 4;
        const LABEL_SHIFT = 1.5;

        document.querySelectorAll('[data-magnetic]').forEach(btn => {
            if (btn.dataset.magneticInit === '1') return;
            btn.dataset.magneticInit = '1';

            let label = btn.querySelector('.rf-mag-label');
            if (!label && btn.children.length === 0 && btn.textContent.trim()) {
                const span = document.createElement('span');
                span.className = 'rf-mag-label';
                span.textContent = btn.textContent;
                btn.textContent = '';
                btn.appendChild(span);
                label = span;
            }

            const reset = () => {
                btn.classList.remove('is-magnet-active');
                btn.style.transform = '';
                if (label) label.style.transform = '';
            };

            btn.addEventListener('pointermove', ev => {
                if (ev.pointerType !== 'mouse' || btn.disabled || prefersReducedMotion()) return;
                const rect = btn.getBoundingClientRect();
                if (!rect.width || !rect.height) return;
                const dx = ((ev.clientX - rect.left) / rect.width - 0.5) * 2;
                const dy = ((ev.clientY - rect.top) / rect.height - 0.5) * 2;
                const bx = Math.max(-1, Math.min(1, dx)) * MAX_SHIFT;
                const by = Math.max(-1, Math.min(1, dy)) * MAX_SHIFT;
                btn.classList.add('is-magnet-active');
                btn.style.transform = `translate3d(${bx.toFixed(2)}px, ${by.toFixed(2)}px, 0)`;
                if (label) {
                    const lx = Math.max(-1, Math.min(1, dx)) * LABEL_SHIFT;
                    const ly = Math.max(-1, Math.min(1, dy)) * LABEL_SHIFT;
                    label.style.transform = `translate3d(${lx.toFixed(2)}px, ${ly.toFixed(2)}px, 0)`;
                }
            });

            btn.addEventListener('pointerleave', reset);
            btn.addEventListener('pointercancel', reset);
            btn.addEventListener('blur', reset);
        });
    }

    /* ----------------------------------------------------------------------
       3. Hold-to-Confirm (Destructive Actions)
       ---------------------------------------------------------------------- */
    function initHoldToConfirm() {
        document.querySelectorAll('[data-hold-confirm]').forEach(btn => {
            if (btn.dataset.holdInit === '1') return;
            btn.dataset.holdInit = '1';

            const durationMs = Math.max(400, Number(btn.dataset.holdConfirm) || 1200);
            const actionName = btn.dataset.holdAction || '';
            let progress = 0;
            let rafId = null;
            let holding = false;
            let lastTs = 0;
            let completed = false;

            const setProgress = val => {
                progress = Math.max(0, Math.min(1, val));
                btn.style.setProperty('--hold-progress', progress.toFixed(3));
            };

            const tick = ts => {
                if (!lastTs) lastTs = ts;
                const dt = ts - lastTs;
                lastTs = ts;

                if (holding) {
                    setProgress(progress + dt / durationMs);
                    if (progress >= 1) {
                        holding = false;
                        completed = true;
                        btn.classList.remove('is-holding');
                        btn.classList.add('is-complete');
                        rafId = null;
                        setTimeout(() => {
                            btn.classList.remove('is-complete');
                            setProgress(0);
                            completed = false;
                        }, 180);
                        if (actionName && typeof window[actionName] === 'function') {
                            window[actionName]();
                        }
                        return;
                    }
                    rafId = requestAnimationFrame(tick);
                } else if (progress > 0) {
                    setProgress(progress - dt / 260);
                    if (progress > 0) {
                        rafId = requestAnimationFrame(tick);
                    } else {
                        rafId = null;
                    }
                } else {
                    rafId = null;
                }
            };

            const startHold = ev => {
                if (btn.disabled || completed) return;
                if (ev.type === 'pointerdown' && ev.button !== 0 && ev.pointerType === 'mouse') return;
                holding = true;
                lastTs = 0;
                btn.classList.add('is-holding');
                if (!rafId) rafId = requestAnimationFrame(tick);
            };

            const cancelHold = () => {
                if (!holding) return;
                holding = false;
                lastTs = 0;
                btn.classList.remove('is-holding');
                if (!rafId && progress > 0) rafId = requestAnimationFrame(tick);
            };

            btn.addEventListener('pointerdown', startHold);
            btn.addEventListener('pointerup', cancelHold);
            btn.addEventListener('pointerleave', cancelHold);
            btn.addEventListener('pointercancel', cancelHold);

            btn.addEventListener('keydown', ev => {
                if ((ev.key === ' ' || ev.key === 'Enter') && !ev.repeat) {
                    ev.preventDefault();
                    startHold(ev);
                }
            });
            btn.addEventListener('keyup', ev => {
                if (ev.key === ' ' || ev.key === 'Enter') {
                    cancelHold();
                }
            });
            btn.addEventListener('blur', cancelHold);
            btn.addEventListener('click', ev => {
                // Prevent accidental single click from triggering destructive deletion
                ev.preventDefault();
            });
        });
    }

    /* ----------------------------------------------------------------------
       4. Toggle Squash (Directional Stretch on Change)
       ---------------------------------------------------------------------- */
    function initSquashToggles() {
        document.querySelectorAll('.rf-toggle-input').forEach(input => {
            if (input.dataset.squashInit === '1') return;
            input.dataset.squashInit = '1';
            const wrap = input.closest('.rf-toggle');
            if (!wrap) return;

            input.addEventListener('change', () => {
                if (prefersReducedMotion()) return;
                wrap.classList.remove('squash-right', 'squash-left');
                void wrap.offsetWidth;
                wrap.classList.add(input.checked ? 'squash-right' : 'squash-left');
                setTimeout(() => {
                    wrap.classList.remove('squash-right', 'squash-left');
                }, 280);
            });
        });
    }

    /* ----------------------------------------------------------------------
       5. Origin-Aware Menu Positioning & Viewport Clamp
       ---------------------------------------------------------------------- */
    function positionOriginMenu(menuEl, triggerEl) {
        if (!menuEl) return;
        menuEl.style.marginLeft = '';
        if (menuEl.classList.contains('align-right')) {
            menuEl.style.transformOrigin = 'top right';
        } else {
            menuEl.style.transformOrigin = 'top left';
        }

        // Clamp horizontal shift if menu extends beyond viewport edges
        requestAnimationFrame(() => {
            const rect = menuEl.getBoundingClientRect();
            const vw = window.innerWidth || document.documentElement.clientWidth;
            const pad = 12;
            if (rect.right > vw - pad) {
                const shift = vw - pad - rect.right;
                menuEl.style.marginLeft = `${shift}px`;
            } else if (rect.left < pad) {
                const shift = pad - rect.left;
                menuEl.style.marginLeft = `${shift}px`;
            }
            if (triggerEl) {
                const tRect = triggerEl.getBoundingClientRect();
                const mRect = menuEl.getBoundingClientRect();
                const originX = Math.max(8, Math.min(mRect.width - 8, (tRect.left + tRect.width / 2) - mRect.left));
                if (!Number.isNaN(originX) && mRect.width > 0) {
                    menuEl.style.transformOrigin = `${originX.toFixed(0)}px top`;
                }
            }
        });
    }

    /* ----------------------------------------------------------------------
       6. Expandable Search (Icon -> Field, Never Loses Entered Text)
       ---------------------------------------------------------------------- */
    function initExpandableSearch() {
        document.querySelectorAll('.rf-search-expand').forEach(wrap => {
            if (wrap.dataset.searchInit === '1') return;
            wrap.dataset.searchInit = '1';

            const toggle = wrap.querySelector('.rf-search-toggle');
            const input = wrap.querySelector('input');
            if (!toggle || !input) return;

            const sync = () => {
                if (input.value.trim().length > 0) {
                    wrap.classList.add('expanded');
                }
            };

            toggle.addEventListener('click', () => {
                const willExpand = !wrap.classList.contains('expanded');
                if (willExpand) {
                    wrap.classList.add('expanded');
                    toggle.setAttribute('aria-expanded', 'true');
                    setTimeout(() => input.focus(), 40);
                } else if (input.value.trim().length === 0) {
                    wrap.classList.remove('expanded');
                    toggle.setAttribute('aria-expanded', 'false');
                } else {
                    input.focus();
                }
            });

            input.addEventListener('keydown', ev => {
                if (ev.key === 'Escape') {
                    if (input.value.trim().length === 0) {
                        wrap.classList.remove('expanded');
                        toggle.setAttribute('aria-expanded', 'false');
                        toggle.focus();
                    }
                }
            });

            input.addEventListener('blur', () => {
                setTimeout(() => {
                    if (!wrap.contains(document.activeElement) && input.value.trim().length === 0) {
                        wrap.classList.remove('expanded');
                        toggle.setAttribute('aria-expanded', 'false');
                    }
                }, 120);
            });

            sync();
        });
    }

    /* ----------------------------------------------------------------------
       7. Skeleton Handoff (Content Reveal)
       ---------------------------------------------------------------------- */
    function revealContent(el) {
        if (!el || prefersReducedMotion()) return;
        el.classList.remove('rf-reveal');
        void el.offsetWidth;
        el.classList.add('rf-reveal');
    }

    /* ----------------------------------------------------------------------
       8. Button-to-Progress State Helper
       ---------------------------------------------------------------------- */
    function setButtonProgressState(btn, state, labelHtml) {
        if (!btn) return;
        btn.classList.add('rf-btn-progress');
        btn.classList.remove('is-loading', 'is-success', 'is-error');
        if (state === 'loading') {
            btn.classList.add('is-loading');
            btn.disabled = true;
            btn.setAttribute('aria-busy', 'true');
        } else if (state === 'success') {
            btn.classList.add('is-success');
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
        } else if (state === 'error') {
            btn.classList.add('is-error');
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
        } else {
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
        }
        if (typeof labelHtml === 'string') {
            btn.innerHTML = labelHtml;
            if (window.lucide) window.lucide.createIcons();
        }
    }

    function initAll() {
        initTabPills();
        initMagneticButtons();
        initHoldToConfirm();
        initSquashToggles();
        initExpandableSearch();
    }

    window.RupeesMotion = {
        prefersReducedMotion,
        syncTabPill,
        positionOriginMenu,
        revealContent,
        setButtonProgressState,
        initAll,
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAll);
    } else {
        initAll();
    }
})();
