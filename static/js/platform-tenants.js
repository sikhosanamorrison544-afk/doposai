(function () {
    const RETURN_PATH = '/platform/tenants';
    const loginWithNext = () => '/?next=' + encodeURIComponent(RETURN_PATH);

    function escapeHtml(s) {
        if (s == null || s === undefined) return '';
        return String(s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function showGate(message) {
        const gate = document.getElementById('platform-gate');
        const app = document.getElementById('platform-app');
        const msgEl = document.querySelector('.platform-gate-msg');
        const loginA = document.getElementById('platform-gate-login');
        if (msgEl) msgEl.textContent = message;
        if (loginA) loginA.href = loginWithNext();
        if (gate) gate.style.display = 'block';
        if (app) app.style.display = 'none';
    }

    function showApp() {
        const gate = document.getElementById('platform-gate');
        const app = document.getElementById('platform-app');
        if (gate) gate.style.display = 'none';
        if (app) app.style.display = 'block';
    }

    function readSession() {
        const token = localStorage.getItem('pos_token');
        const userStr = localStorage.getItem('pos_user');
        if (!token || !userStr) return { ok: false, reason: 'no_session' };
        try {
            const user = JSON.parse(userStr);
            if (user.role !== 'admin') {
                return { ok: false, reason: 'not_admin' };
            }
            return { ok: true, token, user };
        } catch (e) {
            return { ok: false, reason: 'parse' };
        }
    }

    async function verifyTokenStillValid(token) {
        const res = await fetch('/auth/verify', {
            headers: { Authorization: 'Bearer ' + token },
        });
        return res.ok;
    }

    async function platformFetchJson(url, opts) {
        const token = localStorage.getItem('pos_token');
        const init = Object.assign({ headers: {} }, opts || {});
        init.headers = Object.assign(
            { Accept: 'application/json' },
            init.headers || {},
        );
        if (token) init.headers['Authorization'] = 'Bearer ' + token;
        if (init.body && typeof init.body !== 'string') {
            init.headers['Content-Type'] = 'application/json';
            init.body = JSON.stringify(init.body);
        }
        const res = await fetch(url, init);
        const text = await res.text();
        if (res.status === 401) {
            localStorage.removeItem('pos_token');
            localStorage.removeItem('pos_user');
            window.location.href = loginWithNext();
            throw new Error('Unauthorized');
        }
        if (!res.ok) {
            let msg = text || res.statusText;
            try {
                const j = JSON.parse(text);
                if (typeof j.detail === 'string') msg = j.detail;
            } catch (_) {}
            throw new Error(msg.slice(0, 400));
        }
        return text ? JSON.parse(text) : null;
    }

    function parseAdminUsernames(s) {
        if (!s || s === '—') return [];
        return String(s)
            .split(',')
            .map((u) => u.trim())
            .filter((u) => u && u !== '—');
    }

    function renderPlanCell(r) {
        const plan = (r.effective_plan || r.plan || '—').toString();
        const label = plan.charAt(0).toUpperCase() + plan.slice(1);
        const cycle = r.billing_cycle ? ' · ' + escapeHtml(r.billing_cycle) : '';
        const blocked = r.access_allowed === false ? '<br><span style="font-size:11px;color:#b91c1c;">No access</span>' : '';
        return '<span class="pt-badge pt-badge--other">' + escapeHtml(label) + '</span>' + cycle + blocked;
    }

    function renderEndsCell(r) {
        if (r.subscription_end) {
            return '<span style="font-size:12px;">Paid until<br>' + formatDate(r.subscription_end) + '</span>';
        }
        return formatDate(r.trial_ends_at);
    }

    function renderActionsCell(r) {
        const tid = escapeHtml(String(r.id));
        const hasAdmins = parseAdminUsernames(r.admin_usernames).length > 0;
        const resetBtn = hasAdmins
            ? '<button type="button" class="pt-actions-item pt-actions-item--muted js-reset-pw" data-tenant-id="' +
              tid + '">Reset password</button>'
            : '<button type="button" class="pt-actions-item" disabled title="No admin login">Reset password</button>';
        const suspendLabel = r.is_active ? 'Suspend account' : 'Activate account';
        const suspendCls = r.is_active ? 'pt-actions-item--danger js-toggle-tenant' : 'js-toggle-tenant';
        return (
            '<details class="pt-actions-menu">' +
            '<summary class="pt-actions-trigger">Actions</summary>' +
            '<div class="pt-actions-panel">' +
            '<button type="button" class="pt-actions-item js-view-tenant" data-tenant-id="' +
            tid + '">Open details</button>' +
            '<button type="button" class="pt-actions-item js-edit-profile" data-tenant-id="' +
            tid + '">Edit profile</button>' +
            '<button type="button" class="pt-actions-item js-grant-free" data-tenant-id="' +
            tid + '">Grant Free Access</button>' +
            '<button type="button" class="pt-actions-item js-grant-sub" data-tenant-id="' +
            tid + '">Grant subscription</button>' +
            '<button type="button" class="pt-actions-item pt-actions-item--danger js-revoke-sub" data-tenant-id="' +
            tid + '">Revoke subscription</button>' +
            '<button type="button" class="pt-actions-item ' +
            suspendCls +
            '" data-tenant-id="' +
            tid +
            '">' +
            suspendLabel +
            '</button>' +
            resetBtn +
            '</div></details>'
        );
    }

    // ── Grant subscription modal ─────────────────────────────────────────
    function getGrantModal() {
        return {
            backdrop: document.getElementById('grant-sub-modal-backdrop'),
            business: document.getElementById('grant-sub-modal-business'),
            mode: document.getElementById('grant-sub-mode'),
            plan: document.getElementById('grant-sub-plan'),
            cycle: document.getElementById('grant-sub-cycle'),
            days: document.getElementById('grant-sub-days'),
            daysLabel: document.getElementById('grant-sub-days-label'),
            note: document.getElementById('grant-sub-note'),
            msg: document.getElementById('grant-sub-modal-msg'),
            confirmBtn: document.getElementById('grant-sub-modal-confirm'),
            cancelBtn: document.getElementById('grant-sub-modal-cancel'),
            entitlement: document.getElementById('grant-sub-entitlement'),
        };
    }

    let _lastDetailTenantId = null;

    function activeComplimentaryGrant(sub) {
        const g = sub && sub.complimentary_grant;
        return g && g.active ? g : null;
    }

    function entitlementSummaryLines(sub) {
        if (!sub) return ['No entitlement data loaded.'];
        const lines = [
            'effective_status: ' + (sub.effective_status || '—'),
            'effective_plan: ' + (sub.effective_plan || sub.plan || '—'),
            'entitlement_source: ' + (sub.entitlement_source || '—'),
            'access_allowed: ' + (sub.access_allowed ? 'true' : 'false'),
        ];
        const cg = activeComplimentaryGrant(sub);
        if (cg) {
            lines.push(
                'complimentary_grant: #' +
                    cg.id +
                    ' · plan ' +
                    (cg.plan || '—') +
                    ' · ' +
                    (cg.reason || '—') +
                    (cg.permanent ? ' · permanent' : ''),
            );
        }
        return lines;
    }

    function renderGrantEntitlementPanel(sub, loading) {
        const el = document.getElementById('grant-sub-entitlement');
        if (!el) return;
        if (loading) {
            el.textContent = 'Loading current entitlement…';
            return;
        }
        const lines = entitlementSummaryLines(sub);
        el.innerHTML =
            '<strong>Current entitlement (authoritative)</strong><ul>' +
            lines.map((l) => '<li>' + escapeHtml(l) + '</li>').join('') +
            '</ul>';
    }

    async function fetchTenantSubscription(tenantId) {
        const d = await platformFetchJson('/api/platform/tenants/' + tenantId);
        return d.subscription || {};
    }

    async function refreshGrantModalEntitlement(tenantId) {
        renderGrantEntitlementPanel(null, true);
        try {
            const sub = await fetchTenantSubscription(tenantId);
            const m = getGrantModal();
            if (m.backdrop && m.backdrop.dataset.tenantId === String(tenantId)) {
                renderGrantEntitlementPanel(sub, false);
            }
            return sub;
        } catch (e) {
            const el = document.getElementById('grant-sub-entitlement');
            if (el) {
                el.textContent = 'Could not load entitlement: ' + (e.message || 'error');
            }
            return null;
        }
    }

    function buildGrantConfirmMessage(sub, mode, plan, cycle, days) {
        const lines = [
            'Confirm manual subscription grant (no payment record).',
            '',
            'Current entitlement:',
            ...entitlementSummaryLines(sub || {}),
            '',
            'You are granting:',
            '  grant_mode: ' + mode,
            '  plan: ' + plan,
        ];
        if (mode === 'trial') {
            lines.push('  trial_days: ' + days);
        } else if (mode === 'active') {
            lines.push('  billing_cycle: ' + cycle);
            lines.push('  duration_days: ' + days);
        }
        const cg = activeComplimentaryGrant(sub);
        if (cg) {
            lines.push('');
            lines.push(
                'An active complimentary grant currently takes precedence for effective business access.',
            );
        }
        if (mode === 'active' || mode === 'trial') {
            lines.push('');
            lines.push(
                'This grant replaces the subscription period from now — it does not extend any remaining period.',
            );
            lines.push('Complimentary grants are not modified by this operation.');
        }
        return lines.join('\n');
    }

    function buildRevokeConfirmMessage(sub, businessName) {
        const cg = activeComplimentaryGrant(sub);
        const lines = [
            'Revoke subscription for “' + businessName + '”?',
            '',
            'Subscription record suspension (not the same as effective business access):',
            '',
            'Current entitlement:',
            ...entitlementSummaryLines(sub || {}),
            '',
        ];
        if (cg) {
            lines.push('What will happen:');
            lines.push('• The subscription record will be suspended.');
            lines.push('• The complimentary grant will remain unchanged.');
            lines.push('• Business access may remain enabled through complimentary access.');
            lines.push('• This operation will not revoke the complimentary grant.');
        } else {
            lines.push('What will happen:');
            lines.push('• The subscription record will be suspended.');
            if (sub && sub.access_allowed === true) {
                lines.push(
                    '• With access_allowed=true and no active complimentary grant, business access is expected to be blocked after suspension.',
                );
            } else if (sub && sub.access_allowed === false) {
                lines.push('• Business access is already blocked (access_allowed=false).');
            } else {
                lines.push('• See entitlement_source and access_allowed above for expected access.');
            }
            lines.push('• Complimentary grants are not modified by this action.');
        }
        return lines.join('\n');
    }

    async function refreshTenantDetailIfOpen(tenantId) {
        if (_lastDetailTenantId && String(_lastDetailTenantId) === String(tenantId)) {
            await openTenantDetail(tenantId);
        }
    }

    function setGrantModalMessage(text, kind) {
        const m = getGrantModal();
        if (!m.msg) return;
        m.msg.textContent = text || '';
        m.msg.classList.remove('error', 'success');
        if (kind) m.msg.classList.add(kind);
    }

    function syncGrantDaysField() {
        const m = getGrantModal();
        if (!m.mode || !m.days || !m.daysLabel) return;
        const mode = m.mode.value;
        const isTrial = mode === 'trial';
        const isComp = mode === 'complimentary';
        const reason = document.getElementById('grant-sub-reason');
        const reasonLabel = document.getElementById('grant-sub-reason-label');
        if (reason) reason.style.display = isComp ? '' : 'none';
        if (reasonLabel) reasonLabel.style.display = isComp ? '' : 'none';
        m.daysLabel.textContent = isTrial
            ? 'Trial length (days)'
            : isComp
              ? 'Duration (days; leave 0 for permanent)'
              : 'Duration (days)';
        m.days.max = isTrial ? '365' : '3650';
        if (isTrial) m.days.value = '14';
        else if (isComp) m.days.value = '0';
        else m.days.value = m.cycle && m.cycle.value === 'yearly' ? '365' : '30';
        if (m.cycle) m.cycle.disabled = isTrial || isComp;
    }

    function closeGrantModal() {
        const m = getGrantModal();
        if (!m.backdrop) return;
        m.backdrop.classList.remove('visible');
        setGrantModalMessage('');
    }

    async function openGrantModal(row) {
        const m = getGrantModal();
        if (!m.backdrop) return;
        if (m.business) m.business.textContent = row.business_name || '—';
        if (m.plan) m.plan.value = row.effective_plan || row.plan || 'pro';
        if (m.mode) m.mode.value = (row.billing_status || row.subscription_status) === 'trial' ? 'trial' : 'active';
        syncGrantDaysField();
        if (m.note) m.note.value = '';
        setGrantModalMessage('');
        m.backdrop.classList.add('visible');
        const tenantId = m.backdrop.dataset.tenantId || row.id;
        if (tenantId) {
            await refreshGrantModalEntitlement(tenantId);
        }
        if (m.plan) m.plan.focus();
    }

    async function submitGrantModal() {
        const m = getGrantModal();
        const tenantId = m.backdrop && m.backdrop.dataset.tenantId;
        if (!tenantId) return;
        const mode = m.mode ? m.mode.value : 'active';
        const days = m.days ? parseInt(m.days.value, 10) : 30;
        const note = m.note && m.note.value.trim() ? m.note.value.trim() : null;
        const plan = m.plan ? m.plan.value : 'pro';
        const cycle = m.cycle ? m.cycle.value : 'monthly';
        if (m.confirmBtn) m.confirmBtn.disabled = true;
        setGrantModalMessage('Saving…', '');
        try {
            if (mode === 'complimentary') {
                const reasonEl = document.getElementById('grant-sub-reason');
                const permanent = !days || days <= 0;
                const compRes = await platformFetchJson('/api/platform/complimentary-grants', {
                    method: 'POST',
                    body: {
                        tenant_id: parseInt(tenantId, 10),
                        plan: plan,
                        reason: reasonEl ? reasonEl.value : 'support',
                        note: note,
                        permanent: permanent,
                        duration_days: permanent ? null : days,
                    },
                });
                const cs = (compRes.subscription || {});
                setGrantModalMessage(
                    'Complimentary access granted. effective_status=' +
                        (cs.effective_status || '—') +
                        ', access_allowed=' +
                        (cs.access_allowed ? 'true' : 'false'),
                    'success',
                );
            } else {
                const sub = await refreshGrantModalEntitlement(tenantId);
                const confirmMsg = buildGrantConfirmMessage(sub, mode, plan, cycle, days);
                if (!window.confirm(confirmMsg)) {
                    setGrantModalMessage('');
                    return;
                }
                const grantRes = await platformFetchJson(
                    '/api/platform/tenants/' + tenantId + '/subscription/grant',
                    {
                        method: 'POST',
                        body: {
                            plan: plan,
                            billing_cycle: cycle,
                            grant_mode: mode,
                            trial_days: days || 14,
                            duration_days: days || 30,
                            note: note,
                        },
                    },
                );
                const gs = grantRes.subscription || {};
                setGrantModalMessage(
                    'Subscription granted. effective_status=' +
                        (gs.effective_status || '—') +
                        ', entitlement_source=' +
                        (gs.entitlement_source || '—') +
                        ', access_allowed=' +
                        (gs.access_allowed ? 'true' : 'false'),
                    'success',
                );
            }
            await loadTenants();
            if (typeof loadGrants === 'function') await loadGrants();
            await refreshTenantDetailIfOpen(tenantId);
            closeGrantModal();
        } catch (e) {
            setGrantModalMessage(e.message || 'Grant failed', 'error');
        } finally {
            if (m.confirmBtn) m.confirmBtn.disabled = false;
        }
    }

    async function revokeSubscription(row) {
        const name = row.business_name || 'this business';
        let sub = {};
        try {
            sub = await fetchTenantSubscription(row.id);
        } catch (e) {
            alert(e.message || 'Could not load entitlement before revoke');
            return;
        }
        if (!window.confirm(buildRevokeConfirmMessage(sub, name))) {
            return;
        }
        try {
            const res = await platformFetchJson(
                '/api/platform/tenants/' + row.id + '/subscription/revoke',
                {
                    method: 'POST',
                    body: { reason: 'Revoked from platform tenants page' },
                },
            );
            await loadTenants();
            await refreshTenantDetailIfOpen(row.id);
            const rs = res.subscription || {};
            alert(
                'Subscription record suspended.\n' +
                    'effective_status=' +
                    (rs.effective_status || '—') +
                    '\nentitlement_source=' +
                    (rs.entitlement_source || '—') +
                    '\naccess_allowed=' +
                    (rs.access_allowed ? 'true' : 'false'),
            );
        } catch (e) {
            alert(e.message || 'Revoke failed');
        }
    }

    function wireGrantModal() {
        const m = getGrantModal();
        if (!m.backdrop) return;
        if (m.cancelBtn) m.cancelBtn.addEventListener('click', closeGrantModal);
        if (m.confirmBtn) m.confirmBtn.addEventListener('click', submitGrantModal);
        if (m.mode) m.mode.addEventListener('change', syncGrantDaysField);
        if (m.cycle) m.cycle.addEventListener('change', syncGrantDaysField);
        m.backdrop.addEventListener('click', (e) => {
            if (e.target === m.backdrop) closeGrantModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && m.backdrop.classList.contains('visible')) {
                closeGrantModal();
            }
        });
    }

    let _actionsMenuOutsideListener = false;

    function closeAllActionsMenus(body) {
        body.querySelectorAll('.pt-actions-menu[open]').forEach((menu) => menu.removeAttribute('open'));
    }

    function bindGrantRevokeButtons(root) {
        if (!root) return;
        root.querySelectorAll('button.js-grant-free').forEach((btn) => {
            if (btn.dataset.wiredFreeGrant === '1') return;
            btn.dataset.wiredFreeGrant = '1';
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const bizBody = document.getElementById('platform-tenants-body');
                if (bizBody) closeAllActionsMenus(bizBody);
                const id = btn.getAttribute('data-tenant-id');
                const row = _tenantsById.get(id);
                if (!row) return;
                openFreeAccessModal(row);
            });
        });
        root.querySelectorAll('button.js-grant-sub').forEach((btn) => {
            if (btn.dataset.wiredGrant === '1') return;
            btn.dataset.wiredGrant = '1';
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const bizBody = document.getElementById('platform-tenants-body');
                if (bizBody) closeAllActionsMenus(bizBody);
                const id = btn.getAttribute('data-tenant-id');
                const row = _tenantsById.get(id);
                if (!row) return;
                const m = getGrantModal();
                if (m.backdrop) m.backdrop.dataset.tenantId = id;
                openGrantModal(row);
            });
        });
        root.querySelectorAll('button.js-revoke-sub').forEach((btn) => {
            if (btn.dataset.wiredRevoke === '1') return;
            btn.dataset.wiredRevoke = '1';
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const bizBody = document.getElementById('platform-tenants-body');
                if (bizBody) closeAllActionsMenus(bizBody);
                const id = btn.getAttribute('data-tenant-id');
                const row = _tenantsById.get(id);
                if (row) revokeSubscription(row);
            });
        });
    }

    function wireTenantActionButtons(body) {
        if (!_actionsMenuOutsideListener) {
            _actionsMenuOutsideListener = true;
            document.addEventListener(
                'click',
                (e) => {
                    const tbody = document.getElementById('platform-tenants-body');
                    if (!tbody || e.target.closest('.pt-actions-menu')) return;
                    closeAllActionsMenus(tbody);
                },
                true
            );
        }

        body.querySelectorAll('.pt-actions-menu').forEach((menu) => {
            menu.addEventListener('toggle', () => {
                if (!menu.open) return;
                body.querySelectorAll('.pt-actions-menu[open]').forEach((other) => {
                    if (other !== menu) other.removeAttribute('open');
                });
            });
        });

        bindGrantRevokeButtons(body);
        body.querySelectorAll('button.js-reset-pw').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                closeAllActionsMenus(body);
                const id = btn.getAttribute('data-tenant-id');
                const row = _tenantsById.get(id);
                if (row) openResetModal(row);
            });
        });
        body.querySelectorAll('button.js-view-tenant').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                closeAllActionsMenus(body);
                const id = btn.getAttribute('data-tenant-id');
                if (id) openTenantDetail(id);
            });
        });
        body.querySelectorAll('button.js-edit-profile').forEach((btn) => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                closeAllActionsMenus(body);
                const id = btn.getAttribute('data-tenant-id');
                const row = _tenantsById.get(id);
                if (row) openEditTenantProfile(row);
            });
        });
        body.querySelectorAll('button.js-toggle-tenant').forEach((btn) => {
            btn.addEventListener('click', async (e) => {
                e.stopPropagation();
                closeAllActionsMenus(body);
                const id = btn.getAttribute('data-tenant-id');
                const row = _tenantsById.get(id);
                if (!row) return;
                const activate = !row.is_active;
                const label = activate ? 'Activate' : 'Suspend';
                if (!confirm(label + ' account “' + (row.business_name || id) + '”?')) return;
                try {
                    await platformFetchJson(
                        '/api/platform/tenants/' + id + '/' + (activate ? 'activate' : 'suspend'),
                        { method: 'POST', body: { reason: label + ' from platform console' } },
                    );
                    await loadTenants();
                } catch (err) {
                    alert(err.message || 'Action failed');
                }
            });
        });
    }

    // ── Reset-password modal ──────────────────────────────────────────────
    function getResetModal() {
        return {
            backdrop: document.getElementById('reset-pw-modal-backdrop'),
            business: document.getElementById('reset-pw-modal-business'),
            select: document.getElementById('reset-pw-modal-username'),
            free: document.getElementById('reset-pw-modal-username-free'),
            newpw: document.getElementById('reset-pw-modal-newpw'),
            confirm: document.getElementById('reset-pw-modal-confirm'),
            msg: document.getElementById('reset-pw-modal-msg'),
            confirmBtn: document.getElementById('reset-pw-modal-confirm-btn'),
            cancelBtn: document.getElementById('reset-pw-modal-cancel'),
        };
    }

    function setModalMessage(text, kind) {
        const m = getResetModal();
        if (!m.msg) return;
        m.msg.textContent = text || '';
        m.msg.classList.remove('error', 'success');
        if (kind) m.msg.classList.add(kind);
    }

    function closeResetModal() {
        const m = getResetModal();
        if (!m.backdrop) return;
        m.backdrop.classList.remove('visible');
        if (m.newpw) m.newpw.value = '';
        if (m.confirm) m.confirm.value = '';
        if (m.free) m.free.value = '';
        setModalMessage('');
        if (m.confirmBtn) {
            m.confirmBtn.disabled = false;
            m.confirmBtn.textContent = 'Reset password';
        }
    }

    function openResetModal(row) {
        const m = getResetModal();
        if (!m.backdrop) return;
        const usernames = parseAdminUsernames(row.admin_usernames);
        m.business.textContent =
            row.business_name + (row.email ? ' · ' + row.email : '');

        m.select.innerHTML = '';
        if (usernames.length === 0) {
            const opt = document.createElement('option');
            opt.value = '';
            opt.textContent = '— no admin logins on file —';
            opt.disabled = true;
            opt.selected = true;
            m.select.appendChild(opt);
            m.select.disabled = true;
        } else {
            m.select.disabled = false;
            usernames.forEach((u, idx) => {
                const opt = document.createElement('option');
                opt.value = u;
                opt.textContent = u;
                if (idx === 0) opt.selected = true;
                m.select.appendChild(opt);
            });
        }

        setModalMessage('');
        m.newpw.value = '';
        m.confirm.value = '';
        m.free.value = '';
        m.confirmBtn.disabled = false;
        m.confirmBtn.textContent = 'Reset password';
        m.backdrop.classList.add('visible');
        setTimeout(() => m.newpw && m.newpw.focus(), 0);
    }

    function validateResetForm() {
        const m = getResetModal();
        const free = (m.free.value || '').trim();
        const usernameOrEmail = free || (m.select.value || '').trim();
        if (!usernameOrEmail) {
            return { error: 'Pick an admin login or type a username/email.' };
        }
        const pw = m.newpw.value || '';
        if (pw.length < 8) {
            return { error: 'Password must be at least 8 characters.' };
        }
        if (!/[A-Za-z]/.test(pw) || !/\d/.test(pw)) {
            return { error: 'Password must contain both letters and numbers.' };
        }
        if (pw !== m.confirm.value) {
            return { error: 'Passwords do not match.' };
        }
        // Decide which field to send: emails go to `email`, anything else to `username`.
        const payload = { new_password: pw };
        if (usernameOrEmail.includes('@')) payload.email = usernameOrEmail;
        else payload.username = usernameOrEmail;
        return { payload };
    }

    async function submitResetForm() {
        const m = getResetModal();
        setModalMessage('');
        const v = validateResetForm();
        if (v.error) {
            setModalMessage(v.error, 'error');
            return;
        }
        m.confirmBtn.disabled = true;
        m.confirmBtn.textContent = 'Resetting…';
        try {
            const res = await platformFetchJson(
                '/api/platform/reset-user-password',
                { method: 'POST', body: v.payload },
            );
            const who = res && res.username ? res.username : 'user';
            setModalMessage(
                `Done. ${who}'s password was reset. ` +
                    `${res && res.refresh_tokens_revoked || 0} old session(s) revoked.`,
                'success',
            );
            m.confirmBtn.textContent = 'Done';
            setTimeout(closeResetModal, 1800);
        } catch (e) {
            if (e && e.message === 'Unauthorized') return;
            setModalMessage(e.message || 'Reset failed.', 'error');
            m.confirmBtn.disabled = false;
            m.confirmBtn.textContent = 'Reset password';
        }
    }

    function getEditProfileModal() {
        return {
            backdrop: document.getElementById('edit-tenant-profile-backdrop'),
            business: document.getElementById('edit-tenant-profile-business'),
            name: document.getElementById('edit-tenant-name'),
            ownerName: document.getElementById('edit-tenant-owner-name'),
            phone: document.getElementById('edit-tenant-phone'),
            email: document.getElementById('edit-tenant-email'),
            msg: document.getElementById('edit-tenant-profile-msg'),
            cancelBtn: document.getElementById('edit-tenant-profile-cancel'),
            saveBtn: document.getElementById('edit-tenant-profile-save'),
        };
    }

    function setEditProfileMessage(text, kind) {
        const m = getEditProfileModal();
        if (!m.msg) return;
        m.msg.textContent = text || '';
        m.msg.classList.remove('error', 'success');
        if (kind) m.msg.classList.add(kind);
    }

    function closeEditTenantProfileModal() {
        const m = getEditProfileModal();
        if (m.backdrop) m.backdrop.classList.remove('visible');
        setEditProfileMessage('');
        if (m.saveBtn) {
            m.saveBtn.disabled = false;
            m.saveBtn.textContent = 'Save changes';
        }
    }

    function openEditTenantProfile(row) {
        const m = getEditProfileModal();
        if (!m.backdrop || !row) return;
        if (m.backdrop) m.backdrop.dataset.tenantId = String(row.id);
        if (m.business) m.business.textContent = row.business_name || '—';
        if (m.name) m.name.value = row.business_name || '';
        if (m.ownerName) m.ownerName.value = row.owner_name || '';
        if (m.phone) m.phone.value = row.phone || '';
        if (m.email) m.email.value = row.email || '';
        setEditProfileMessage('');
        m.backdrop.classList.add('visible');
        if (m.name) m.name.focus();
    }

    function validateEditProfileFields() {
        const m = getEditProfileModal();
        const name = ((m.name && m.name.value) || '').trim();
        if (name.length < 2) return 'Business name must be at least 2 characters.';
        if (name.length > 120) return 'Business name is too long.';
        const owner = ((m.ownerName && m.ownerName.value) || '').trim();
        if (owner && owner.length < 2) return 'Owner name must be at least 2 characters when provided.';
        const phone = ((m.phone && m.phone.value) || '').trim();
        if (phone && phone.length < 6) return 'Business phone must be at least 6 characters when provided.';
        if (phone && phone.length > 32) return 'Business phone is too long.';
        const email = ((m.email && m.email.value) || '').trim();
        if (email) {
            const emailErr = validateClientEmail(email, false);
            if (emailErr) return emailErr;
        }
        return '';
    }

    async function submitEditTenantProfile() {
        const m = getEditProfileModal();
        const err = validateEditProfileFields();
        if (err) {
            setEditProfileMessage(err, 'error');
            return;
        }
        const tenantId = m.backdrop && m.backdrop.dataset.tenantId;
        if (!tenantId) {
            setEditProfileMessage('Business not selected.', 'error');
            return;
        }
        const body = {
            name: ((m.name && m.name.value) || '').trim(),
        };
        const owner = ((m.ownerName && m.ownerName.value) || '').trim();
        const phone = ((m.phone && m.phone.value) || '').trim();
        const email = ((m.email && m.email.value) || '').trim();
        body.owner_name = owner || null;
        body.phone = phone || null;
        body.email = email || null;
        if (m.saveBtn) {
            m.saveBtn.disabled = true;
            m.saveBtn.textContent = 'Saving…';
        }
        setEditProfileMessage('Saving…');
        try {
            await platformFetchJson('/api/platform/tenants/' + tenantId, {
                method: 'PATCH',
                body,
            });
            setEditProfileMessage('Business profile updated.', 'success');
            await loadTenants();
            showSection('businesses');
            openTenantDetail(tenantId);
            if (m.saveBtn) m.saveBtn.textContent = 'Saved';
            setTimeout(closeEditTenantProfileModal, 1200);
        } catch (e) {
            if (e && e.message === 'Unauthorized') return;
            setEditProfileMessage(e.message || 'Update failed.', 'error');
            if (m.saveBtn) {
                m.saveBtn.disabled = false;
                m.saveBtn.textContent = 'Save changes';
            }
        }
    }

    function wireEditProfileModal() {
        const m = getEditProfileModal();
        if (!m.backdrop) return;
        if (m.cancelBtn) m.cancelBtn.addEventListener('click', closeEditTenantProfileModal);
        if (m.saveBtn) m.saveBtn.addEventListener('click', submitEditTenantProfile);
        m.backdrop.addEventListener('click', (e) => {
            if (e.target === m.backdrop) closeEditTenantProfileModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && m.backdrop.classList.contains('visible')) {
                closeEditTenantProfileModal();
            }
        });
    }

    function wireResetModal() {
        const m = getResetModal();
        if (!m.backdrop) return;
        if (m.cancelBtn) m.cancelBtn.addEventListener('click', closeResetModal);
        if (m.confirmBtn) m.confirmBtn.addEventListener('click', submitResetForm);
        m.backdrop.addEventListener('click', (e) => {
            if (e.target === m.backdrop) closeResetModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && m.backdrop.classList.contains('visible')) {
                closeResetModal();
            }
        });
    }

    function formatDate(iso) {
        if (!iso) return '—';
        try {
            return new Date(iso).toLocaleDateString(undefined, {
                year: 'numeric',
                month: 'short',
                day: 'numeric',
            });
        } catch (_) {
            return iso;
        }
    }

    function statusBadgeClass(status) {
        const s = (status || '').toLowerCase();
        if (s === 'trial') return 'pt-badge--trial';
        if (s === 'complimentary') return 'pt-badge--complimentary';
        if (s === 'active' || s === 'paid') return 'pt-badge--active';
        if (s === 'suspended') return 'pt-badge--expired';
        if (s.includes('expired') || s === 'canceled') return 'pt-badge--expired';
        return 'pt-badge--other';
    }

    function renderStatusCell(r) {
        const status = escapeHtml(r.subscription_status || '—');
        const badgeCls = statusBadgeClass(r.subscription_status);
        const dotCls = r.is_active ? 'pt-active-dot--yes' : 'pt-active-dot--no';
        const activeLabel = r.is_active ? 'Active' : 'Inactive';
        return (
            '<span class="pt-badge ' + badgeCls + '">' + status + '</span>' +
            '<br><span style="margin-top:4px;display:inline-block;font-size:12px;color:rgba(26,26,26,0.65);">' +
            '<span class="pt-active-dot ' + dotCls + '" aria-hidden="true"></span>' +
            escapeHtml(activeLabel) +
            '</span>'
        );
    }

    function renderBusinessCell(r) {
        const name = escapeHtml(r.business_name);
        if (r.store_display_name && r.store_display_name !== r.business_name) {
            return name + '<span class="platform-subname">' + escapeHtml(r.store_display_name) + '</span>';
        }
        return name;
    }

    function applyOverviewStats(data) {
        const t = (data && data.totals) || {};
        const set = (id, val) => {
            const el = document.getElementById(id);
            if (el) el.textContent = val == null ? '—' : String(val);
        };
        set('stat-total', t.businesses);
        set('stat-users', t.users);
        set('stat-stores', t.stores);
        set('stat-active', t.active_accounts);
        set('stat-suspended', t.suspended_accounts);
        set('stat-trial', t.trial_accounts);
        set('stat-paid', t.paid_subscriptions);
        set('stat-comp', t.complimentary_accounts);
        set('stat-expired', t.expired_subscriptions);

        const regs = document.getElementById('overview-recent-regs');
        if (regs) {
            const list = (data && data.recent_registrations) || [];
            regs.innerHTML = list.length
                ? list
                      .map(
                          (r) =>
                              '<div><strong>' +
                              escapeHtml(r.business_name) +
                              '</strong> · ' +
                              escapeHtml(r.email || '—') +
                              ' · ' +
                              formatDate(r.created_at) +
                              '</div>',
                      )
                      .join('')
                : 'No recent registrations.';
        }
        const billing = document.getElementById('overview-recent-billing');
        if (billing) {
            const list = (data && data.recent_subscription_changes) || [];
            billing.innerHTML = list.length
                ? list
                      .map(
                          (e) =>
                              '<div><strong>' +
                              escapeHtml(e.event_type) +
                              '</strong> · ' +
                              escapeHtml(e.business_name || 'tenant #' + e.tenant_id) +
                              ' · ' +
                              formatDate(e.created_at) +
                              '<br><span style="color:#64748b;">' +
                              escapeHtml(e.description || '') +
                              '</span></div>',
                      )
                      .join('')
                : 'No recent billing events.';
        }
    }

    async function loadOverview() {
        const data = await platformFetchJson('/api/platform/overview');
        applyOverviewStats(data);
    }

    // Most recent /api/platform/tenants response, keyed by tenant id, so the
    // per-row "Reset password" handler can look up the tenant without
    // re-parsing the DOM (and without trusting attributes for sensitive data).
    const _tenantsById = new Map();

    let _allTenants = [];
    // Coalesce concurrent loadTenants() callers (Grants modal + section refresh).
    let _tenantsLoadPromise = null;

    function loadTenants() {
        if (_tenantsLoadPromise) return _tenantsLoadPromise;
        _tenantsLoadPromise = (async () => {
            const errEl = document.getElementById('platform-error');
            const loadingEl = document.getElementById('platform-loading');
            const tableWrap = document.getElementById('platform-table-container');
            const refreshBtn = document.getElementById('platform-refresh-btn');

            if (errEl) errEl.style.display = 'none';
            if (loadingEl) loadingEl.style.display = 'flex';
            if (refreshBtn) refreshBtn.disabled = true;

            try {
                const rows = await platformFetchJson('/api/platform/tenants');
                if (loadingEl) loadingEl.style.display = 'none';
                _allTenants = Array.isArray(rows) ? rows : [];
                _tenantsById.clear();
                _allTenants.forEach((r) => _tenantsById.set(String(r.id), r));
                renderTenantRows(_allTenants);
                renderSubscriptionsTable(_allTenants);
                if (tableWrap) tableWrap.style.display = 'block';
                return true;
            } catch (e) {
                if (loadingEl) loadingEl.style.display = 'none';
                if (e && e.message === 'Unauthorized') return false;
                if (errEl) {
                    errEl.textContent =
                        e.message ||
                        'Could not load businesses. If you are the platform owner, set PLATFORM_OWNER_EMAILS on the server to include your account email.';
                    errEl.style.display = 'block';
                }
                return false;
            } finally {
                if (refreshBtn) refreshBtn.disabled = false;
                _tenantsLoadPromise = null;
            }
        })();
        return _tenantsLoadPromise;
    }

    function renderTenantRows(rows) {
        const body = document.getElementById('platform-tenants-body');
        if (!body) return;
        const q = ((document.getElementById('business-search') || {}).value || '')
            .trim()
            .toLowerCase();
        let filtered = rows;
        if (q) {
            filtered = rows.filter((r) => {
                const hay = [
                    r.business_name,
                    r.owner_name,
                    r.email,
                    r.phone,
                    r.tenant_uid,
                    String(r.id),
                    r.admin_usernames,
                ]
                    .join(' ')
                    .toLowerCase();
                return hay.includes(q);
            });
        }
        if (!filtered.length) {
            body.innerHTML =
                '<tr><td colspan="10"><div class="platform-empty"><strong>No matching businesses</strong></div></td></tr>';
            return;
        }
        body.innerHTML = filtered
            .map((r) => {
                const contact = [r.email, r.phone].filter(Boolean).join(' · ') || '—';
                return (
                    '<tr>' +
                    '<td class="col-business">' +
                    renderBusinessCell(r) +
                    '<div class="platform-subname">ID ' +
                    escapeHtml(String(r.id)) +
                    ' · ' +
                    escapeHtml(r.tenant_uid || '') +
                    '</div></td>' +
                    '<td class="col-owner">' +
                    (escapeHtml(r.owner_name) || '—') +
                    '</td>' +
                    '<td class="col-contact">' +
                    escapeHtml(contact) +
                    '</td>' +
                    '<td>' +
                    renderStatusCell(r) +
                    '</td>' +
                    '<td class="col-plan">' +
                    renderPlanCell(r) +
                    '</td>' +
                    '<td class="col-date">' +
                    renderEndsCell(r) +
                    '</td>' +
                    '<td class="col-num">' +
                    escapeHtml(String(r.user_count)) +
                    '</td>' +
                    '<td class="col-num">' +
                    escapeHtml(String(r.store_count != null ? r.store_count : '—')) +
                    '</td>' +
                    '<td class="col-admins">' +
                    escapeHtml(r.admin_usernames) +
                    '</td>' +
                    '<td class="col-actions">' +
                    renderActionsCell(r) +
                    '</td>' +
                    '</tr>'
                );
            })
            .join('');
        wireTenantActionButtons(body);
    }

    function renderSubscriptionActionsCell(r) {
        const tid = escapeHtml(String(r.id));
        return (
            '<button type="button" class="platform-btn platform-btn--secondary js-grant-free" data-tenant-id="' +
            tid +
            '" style="min-height:32px;padding:0 10px;margin:0 6px 4px 0;background:#0369a1;color:#fff;border:none;">Grant Free Access</button>' +
            '<button type="button" class="platform-btn platform-btn--secondary js-grant-sub" data-tenant-id="' +
            tid +
            '" style="min-height:32px;padding:0 10px;margin:0 6px 4px 0;">Grant subscription</button>' +
            '<button type="button" class="platform-btn platform-btn--secondary js-revoke-sub" data-tenant-id="' +
            tid +
            '" style="min-height:32px;padding:0 10px;color:#b91c1c;">Revoke subscription</button>'
        );
    }

    function renderSubscriptionsTable(rows) {
        const body = document.getElementById('platform-subs-body');
        if (!body) return;
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="8"><div class="platform-empty">No subscriptions</div></td></tr>';
            return;
        }
        body.innerHTML = rows
            .map((r) => {
                return (
                    '<tr>' +
                    '<td>' +
                    escapeHtml(r.business_name) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(r.effective_plan || r.plan || '—') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(r.billing_status || '—') +
                    '</td>' +
                    '<td><span class="pt-badge ' +
                    statusBadgeClass(r.subscription_status) +
                    '">' +
                    escapeHtml(r.subscription_status || '—') +
                    '</span></td>' +
                    '<td>' +
                    escapeHtml(r.entitlement_source || '—') +
                    '</td>' +
                    '<td>' +
                    renderEndsCell(r) +
                    '</td>' +
                    '<td>' +
                    (r.access_allowed === false ? 'Blocked' : 'Allowed') +
                    '</td>' +
                    '<td class="col-actions">' +
                    renderSubscriptionActionsCell(r) +
                    '</td>' +
                    '</tr>'
                );
            })
            .join('');
        bindGrantRevokeButtons(body);
    }

    async function openTenantDetail(tenantId) {
        const panel = document.getElementById('tenant-detail');
        if (!panel) return;
        _lastDetailTenantId = tenantId;
        panel.style.display = 'block';
        panel.innerHTML = '<p class="platform-kv">Loading account details…</p>';
        try {
            const d = await platformFetchJson('/api/platform/tenants/' + tenantId);
            const t = d.tenant || {};
            const sub = d.subscription || {};
            panel.innerHTML =
                '<h3>' +
                escapeHtml(t.business_name || 'Business') +
                '</h3>' +
                '<div class="platform-kv">' +
                '<div><strong>ID:</strong> ' +
                escapeHtml(String(t.id)) +
                ' · <strong>UID:</strong> ' +
                escapeHtml(t.tenant_uid || '') +
                '</div>' +
                '<div><strong>Owner:</strong> ' +
                escapeHtml(t.owner_name || '—') +
                ' · <strong>Email:</strong> ' +
                escapeHtml(t.email || '—') +
                '</div>' +
                '<div><strong>Account:</strong> ' +
                (t.is_active ? 'Active' : 'Suspended') +
                ' · <strong>Effective:</strong> ' +
                escapeHtml(sub.effective_status || '—') +
                ' · <strong>Source:</strong> ' +
                escapeHtml(sub.entitlement_source || '—') +
                '</div>' +
                '<div><strong>Plan:</strong> ' +
                escapeHtml(sub.effective_plan || sub.plan || '—') +
                ' · <strong>Access:</strong> ' +
                (sub.access_allowed ? 'Allowed' : 'Blocked') +
                '</div>' +
                '<div style="margin-top:10px;"><strong>Users (' +
                (d.users || []).length +
                ')</strong><br>' +
                (d.users || [])
                    .map(
                        (u) =>
                            escapeHtml(u.full_name || u.username) +
                            ' &lt;' +
                            escapeHtml(u.email || u.username) +
                            '&gt; · ' +
                            escapeHtml(u.role) +
                            (u.is_active ? '' : ' (inactive)'),
                    )
                    .join('<br>') +
                '</div>' +
                '<div style="margin-top:10px;"><strong>Stores (' +
                (d.stores || []).length +
                ')</strong><br>' +
                ((d.stores || []).length
                    ? (d.stores || [])
                          .map(
                              (s) =>
                                  escapeHtml(s.name) +
                                  (s.address ? ' — ' + escapeHtml(s.address) : '') +
                                  (s.is_active ? '' : ' (inactive)'),
                          )
                          .join('<br>')
                    : 'No stores') +
                '</div>' +
                '<div style="margin-top:10px;"><strong>Complimentary grants</strong><br>' +
                ((d.complimentary_grants || []).length
                    ? (d.complimentary_grants || [])
                          .slice(0, 8)
                          .map(
                              (g) =>
                                  '#' +
                                  g.id +
                                  ' ' +
                                  escapeHtml(g.plan) +
                                  ' · ' +
                                  escapeHtml(g.reason) +
                                  ' · ' +
                                  (g.active ? 'active' : 'inactive') +
                                  (g.permanent ? ' · permanent' : ''),
                          )
                          .join('<br>')
                    : 'None') +
                '</div>' +
                '<div style="margin-top:10px;"><strong>History</strong><br>' +
                ((d.billing_history || []).length
                    ? (d.billing_history || [])
                          .slice(0, 10)
                          .map(
                              (e) =>
                                  formatDate(e.created_at) +
                                  ' · ' +
                                  escapeHtml(e.event_type) +
                                  ' — ' +
                                  escapeHtml(e.description || ''),
                          )
                          .join('<br>')
                    : 'No events') +
                '</div>' +
                '<p style="margin-top:14px;display:flex;flex-wrap:wrap;gap:8px;">' +
                '<button type="button" class="platform-btn platform-btn--secondary js-grant-free-detail" data-tenant-id="' +
                escapeHtml(String(t.id)) +
                '" style="background:#0369a1;color:#fff;border:none;">Grant Free Access</button>' +
                '<button type="button" class="platform-btn platform-btn--secondary js-edit-profile-detail" data-tenant-id="' +
                escapeHtml(String(t.id)) +
                '">Edit business profile</button>' +
                '</p></div>';
            const freeDetailBtn = panel.querySelector('.js-grant-free-detail');
            if (freeDetailBtn) {
                freeDetailBtn.addEventListener('click', () => {
                    const row = _tenantsById.get(String(t.id)) || {
                        id: t.id,
                        business_name: t.business_name,
                        owner_name: t.owner_name,
                        phone: t.phone,
                        email: t.email,
                    };
                    openFreeAccessModal(row);
                });
            }
            const editBtn = panel.querySelector('.js-edit-profile-detail');
            if (editBtn) {
                editBtn.addEventListener('click', () => {
                    const row = _tenantsById.get(String(t.id)) || {
                        id: t.id,
                        business_name: t.business_name,
                        owner_name: t.owner_name,
                        phone: t.phone,
                        email: t.email,
                    };
                    openEditTenantProfile(row);
                });
            }
        } catch (e) {
            panel.innerHTML = '<p class="platform-kv" style="color:#b91c1c;">' + escapeHtml(e.message) + '</p>';
        }
    }

    async function loadUsers() {
        const q = ((document.getElementById('users-search') || {}).value || '').trim();
        const status = ((document.getElementById('users-status') || {}).value || '').trim();
        const params = new URLSearchParams({ page: '1', page_size: '100' });
        if (q) params.set('q', q);
        if (status) params.set('status', status);
        const data = await platformFetchJson('/api/platform/users?' + params.toString());
        const body = document.getElementById('platform-users-body');
        if (!body) return;
        const items = data.items || [];
        if (!items.length) {
            body.innerHTML = '<tr><td colspan="8"><div class="platform-empty">No users found</div></td></tr>';
            return;
        }
        body.innerHTML = items
            .map((u) => {
                const suspendBtn = u.is_active
                    ? '<button type="button" class="platform-btn platform-btn--secondary js-user-suspend" data-id="' +
                      u.id +
                      '" style="min-height:32px;padding:0 10px;">Suspend</button>'
                    : '<button type="button" class="platform-btn platform-btn--secondary js-user-activate" data-id="' +
                      u.id +
                      '" style="min-height:32px;padding:0 10px;">Activate</button>';
                return (
                    '<tr>' +
                    '<td>' +
                    escapeHtml(u.full_name || '—') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(u.email || '—') +
                    '<div class="platform-subname">' +
                    escapeHtml(u.username) +
                    '</div></td>' +
                    '<td>' +
                    escapeHtml(u.business_name || '—') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(u.role) +
                    '</td>' +
                    '<td>' +
                    (u.is_active ? 'Active' : 'Inactive') +
                    '</td>' +
                    '<td>' +
                    formatDate(u.created_at) +
                    '</td>' +
                    '<td>' +
                    formatDate(u.last_login) +
                    '</td>' +
                    '<td>' +
                    suspendBtn +
                    '</td>' +
                    '</tr>'
                );
            })
            .join('');
        body.querySelectorAll('.js-user-suspend').forEach((btn) => {
            btn.addEventListener('click', async () => {
                if (!confirm('Suspend this user?')) return;
                await platformFetchJson('/api/platform/users/' + btn.dataset.id + '/suspend', {
                    method: 'POST',
                    body: { reason: 'Suspended from platform console' },
                });
                await loadUsers();
            });
        });
        body.querySelectorAll('.js-user-activate').forEach((btn) => {
            btn.addEventListener('click', async () => {
                await platformFetchJson('/api/platform/users/' + btn.dataset.id + '/activate', {
                    method: 'POST',
                    body: { reason: 'Activated from platform console' },
                });
                await loadUsers();
            });
        });
    }

    async function loadStores() {
        const q = ((document.getElementById('stores-search') || {}).value || '').trim();
        const params = new URLSearchParams({ page: '1', page_size: '100' });
        if (q) params.set('q', q);
        const data = await platformFetchJson('/api/platform/branches?' + params.toString());
        const body = document.getElementById('platform-stores-body');
        if (!body) return;
        const items = data.items || [];
        if (!items.length) {
            body.innerHTML = '<tr><td colspan="6"><div class="platform-empty">No stores found</div></td></tr>';
            return;
        }
        body.innerHTML = items
            .map(
                (s) =>
                    '<tr>' +
                    '<td>' +
                    escapeHtml(s.name) +
                    (s.code ? '<div class="platform-subname">' + escapeHtml(s.code) + '</div>' : '') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(s.business_name || '—') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(s.address || '—') +
                    '</td>' +
                    '<td>' +
                    (s.is_active ? 'Active' : 'Inactive') +
                    (s.is_default ? ' · Main' : '') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(s.manager_username || '—') +
                    '</td>' +
                    '<td>' +
                    formatDate(s.created_at) +
                    '</td>' +
                    '</tr>',
            )
            .join('');
    }

    async function loadGrants() {
        const activeOnly = !!(document.getElementById('grants-active-only') || {}).checked;
        const params = new URLSearchParams({ page: '1', page_size: '100' });
        if (activeOnly) params.set('active_only', 'true');
        const data = await platformFetchJson('/api/platform/complimentary-grants?' + params.toString());
        const body = document.getElementById('platform-grants-body');
        if (!body) return;
        const items = data.items || [];
        if (!items.length) {
            body.innerHTML = '<tr><td colspan="8"><div class="platform-empty">No complimentary grants</div></td></tr>';
            return;
        }
        body.innerHTML = items
            .map((g) => {
                const actions = g.active
                    ? '<button type="button" class="platform-btn platform-btn--secondary js-extend-grant" data-id="' +
                      g.id +
                      '" style="min-height:32px;padding:0 8px;margin-right:4px;">Extend</button>' +
                      '<button type="button" class="platform-btn platform-btn--secondary js-revoke-grant" data-id="' +
                      g.id +
                      '" style="min-height:32px;padding:0 8px;color:#b91c1c;">Revoke</button>'
                    : '—';
                return (
                    '<tr>' +
                    '<td>' +
                    escapeHtml(g.business_name || 'tenant #' + g.tenant_id) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(g.plan) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(g.reason) +
                    (g.note ? '<div class="platform-subname">' + escapeHtml(g.note) + '</div>' : '') +
                    '</td>' +
                    '<td>' +
                    formatDate(g.starts_at) +
                    '</td>' +
                    '<td>' +
                    (g.permanent ? 'Permanent' : formatDate(g.ends_at)) +
                    '</td>' +
                    '<td>' +
                    (g.active
                        ? '<span class="pt-badge pt-badge--complimentary">Active</span>'
                        : g.revoked_at
                          ? 'Revoked'
                          : 'Expired') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(g.granted_by_username || '—') +
                    '</td>' +
                    '<td>' +
                    actions +
                    '</td>' +
                    '</tr>'
                );
            })
            .join('');
        body.querySelectorAll('.js-revoke-grant').forEach((btn) => {
            btn.addEventListener('click', async () => {
                if (!confirm('Revoke this complimentary grant? Access will stop immediately.')) return;
                await platformFetchJson('/api/platform/complimentary-grants/' + btn.dataset.id + '/revoke', {
                    method: 'POST',
                    body: { reason: 'Revoked from platform console' },
                });
                await loadGrants();
                await loadTenants();
            });
        });
        body.querySelectorAll('.js-extend-grant').forEach((btn) => {
            btn.addEventListener('click', async () => {
                const days = prompt('Extend by how many days? (or type permanent)', '30');
                if (days == null) return;
                const bodyPayload =
                    String(days).toLowerCase() === 'permanent'
                        ? { permanent: true, note: 'Extended to permanent' }
                        : { duration_days: parseInt(days, 10) || 30, note: 'Extended from platform console' };
                await platformFetchJson('/api/platform/complimentary-grants/' + btn.dataset.id + '/extend', {
                    method: 'POST',
                    body: bodyPayload,
                });
                await loadGrants();
            });
        });
    }

    async function loadPayments() {
        const data = await platformFetchJson('/api/platform/payments?page=1&page_size=100');
        const body = document.getElementById('platform-payments-body');
        if (!body) return;
        const items = data.items || [];
        if (!items.length) {
            body.innerHTML = '<tr><td colspan="7"><div class="platform-empty">No payment records</div></td></tr>';
            return;
        }
        body.innerHTML = items
            .map(
                (p) =>
                    '<tr>' +
                    '<td>' +
                    escapeHtml(p.business_name || '—') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(p.payment_reference) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(String(p.amount != null ? p.amount : '—')) +
                    ' ' +
                    escapeHtml(p.currency || '') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(p.status) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(p.plan || '—') +
                    '</td>' +
                    '<td>' +
                    formatDate(p.created_at) +
                    '</td>' +
                    '<td>' +
                    formatDate(p.paid_at) +
                    '</td>' +
                    '</tr>',
            )
            .join('');
    }

    async function loadAudit() {
        const data = await platformFetchJson('/api/platform/audit-logs?page=1&page_size=100');
        const body = document.getElementById('platform-audit-body');
        if (!body) return;
        const items = data.items || [];
        if (!items.length) {
            body.innerHTML = '<tr><td colspan="6"><div class="platform-empty">No platform audit entries yet</div></td></tr>';
            return;
        }
        body.innerHTML = items
            .map(
                (r) =>
                    '<tr>' +
                    '<td>' +
                    formatDate(r.created_at) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(r.username || '—') +
                    '</td>' +
                    '<td>' +
                    escapeHtml(r.action) +
                    '</td>' +
                    '<td>' +
                    escapeHtml(r.entity_type) +
                    (r.entity_id != null ? ' #' + r.entity_id : '') +
                    '</td>' +
                    '<td>' +
                    (r.tenant_id != null ? String(r.tenant_id) : '—') +
                    '</td>' +
                    '<td style="max-width:280px;white-space:normal;font-size:12px;">' +
                    escapeHtml((r.new_value || r.old_value || '').toString().slice(0, 180)) +
                    '</td>' +
                    '</tr>',
            )
            .join('');
    }

    async function loadSettings() {
        const data = await platformFetchJson('/api/platform/settings');
        const el = document.getElementById('platform-settings-body');
        if (!el) return;
        el.innerHTML =
            '<div>' +
            escapeHtml(data.note || '') +
            '</div>' +
            '<div style="margin-top:10px;"><strong>Owner emails configured:</strong> ' +
            (data.platform_owner_emails_configured ? 'yes (' + data.platform_owner_email_count + ')' : 'no') +
            '</div>' +
            '<div><strong>Owner usernames configured:</strong> ' +
            (data.platform_owner_usernames_configured
                ? 'yes (' + data.platform_owner_username_count + ')'
                : 'no') +
            '</div>' +
            '<div><strong>Complimentary reasons:</strong> ' +
            escapeHtml((data.complimentary_reasons || []).join(', ')) +
            '</div>' +
            '<div><strong>Plans:</strong> ' +
            escapeHtml((data.plans || []).join(', ')) +
            '</div>';
    }

    function showSection(name) {
        document.querySelectorAll('.platform-section').forEach((s) => s.classList.remove('active'));
        document.querySelectorAll('.js-platform-nav').forEach((b) => b.classList.remove('active'));
        const section = document.getElementById('section-' + name);
        if (section) section.classList.add('active');
        document.querySelectorAll('.js-platform-nav[data-section="' + name + '"]').forEach((b) => {
            b.classList.add('active');
        });
    }

    async function loadSection(name) {
        showSection(name);
        const loadingEl = document.getElementById('platform-loading');
        if (loadingEl) loadingEl.style.display = 'flex';
        try {
            if (name === 'overview') await loadOverview();
            else if (name === 'businesses' || name === 'subscriptions') await loadTenants();
            else if (name === 'users') await loadUsers();
            else if (name === 'stores') await loadStores();
            else if (name === 'grants') await loadGrants();
            else if (name === 'payments') await loadPayments();
            else if (name === 'audit') await loadAudit();
            else if (name === 'settings') await loadSettings();
        } catch (e) {
            if (e && e.message === 'Unauthorized') return;
            const errEl = document.getElementById('platform-error');
            if (errEl) {
                errEl.textContent = e.message || 'Load failed';
                errEl.style.display = 'block';
            }
        } finally {
            if (loadingEl) loadingEl.style.display = 'none';
        }
    }

    const DEFAULT_TRIAL_DAYS = 14;

    function setOnboardWizardMessage(text, kind) {
        const msg = document.getElementById('onboard-wizard-msg');
        if (!msg) return;
        msg.textContent = text || '';
        msg.classList.remove('error', 'success');
        if (kind) msg.classList.add(kind);
    }

    function validateClientEmail(value, required) {
        const v = (value || '').trim();
        if (!v) return required ? 'Email is required.' : '';
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v)) return 'Enter a valid email address.';
        if (v.length > 320) return 'Email is too long.';
        return '';
    }

    function validateAdminPassword(pw) {
        const v = (pw || '').trim();
        if (v.length < 8) return 'Password must be at least 8 characters.';
        if (v.length > 128) return 'Password must be at most 128 characters.';
        if (!/[A-Za-z]/.test(v) || !/\d/.test(v)) {
            return 'Password must contain both letters and numbers.';
        }
        return '';
    }

    function provisionErrorMessage(status, detail) {
        const d = (detail || '').trim() || 'Request failed.';
        if (status === 400) return d;
        if (status === 401) return 'Session expired. Sign in again.';
        if (status === 403) return 'Platform owner access is required to register businesses.';
        if (status === 429) return 'Too many registration attempts. Wait a few minutes and try again.';
        if (status >= 500) return 'Server error while provisioning. Check the Businesses list before retrying.';
        return d;
    }

    async function postProvisionTenant(body) {
        const token = localStorage.getItem('pos_token');
        let res;
        try {
            res = await fetch('/api/platform/tenants', {
                method: 'POST',
                headers: {
                    Accept: 'application/json',
                    'Content-Type': 'application/json',
                    Authorization: token ? 'Bearer ' + token : '',
                },
                body: JSON.stringify(body),
            });
        } catch (networkErr) {
            const err = new Error(
                'Network error — the request may or may not have completed. Refresh the Businesses list before trying again.',
            );
            err.isNetwork = true;
            throw err;
        }
        const text = await res.text();
        let detail = text;
        try {
            const j = JSON.parse(text);
            if (typeof j.detail === 'string') detail = j.detail;
            else if (Array.isArray(j.detail)) detail = j.detail.map((x) => x.msg || x).join('; ');
        } catch (_) {}
        if (res.status === 401) {
            localStorage.removeItem('pos_token');
            localStorage.removeItem('pos_user');
            window.location.href = loginWithNext();
            throw new Error('Unauthorized');
        }
        if (!res.ok) {
            const err = new Error(provisionErrorMessage(res.status, detail));
            err.httpStatus = res.status;
            throw err;
        }
        return text ? JSON.parse(text) : null;
    }

    function wireOnboardWizard() {
        const backdrop = document.getElementById('onboard-wizard-backdrop');
        const openBtn = document.getElementById('open-onboard-wizard-btn');
        const backBtn = document.getElementById('onboard-wizard-back');
        const nextBtn = document.getElementById('onboard-wizard-next');
        const accessMode = document.getElementById('ob-initial-access');
        const trialPanel = document.getElementById('ob-trial-panel');
        const compPanel = document.getElementById('ob-comp-panel');
        const compDurationMode = document.getElementById('ob-comp-duration-mode');
        const compDaysInput = document.getElementById('ob-comp-duration-days');
        const compDaysLabel = document.getElementById('ob-comp-duration-days-label');
        const confirmCheck = document.getElementById('ob-confirm-check');
        const reviewEl = document.getElementById('ob-review-summary');
        const resultEl = document.getElementById('ob-result-card');

        let currentStep = 1;
        let provisionInFlight = false;
        let lastProvisionTenantId = null;

        function getAdminPasswordInput() {
            return document.getElementById('ob-admin-password');
        }

        function isWizardOpen() {
            return !!(backdrop && backdrop.classList.contains('visible'));
        }

        function clearPasswordFields() {
            const root = document.getElementById('onboard-wizard-backdrop');
            const seen = new Set();
            const candidates = [];
            const primary = getAdminPasswordInput();
            if (primary) candidates.push(primary);
            if (root) {
                root.querySelectorAll('input[type="password"]').forEach((el) => candidates.push(el));
            }
            candidates.forEach((el) => {
                if (!el || seen.has(el)) return;
                seen.add(el);
                el.value = '';
                el.defaultValue = '';
                try {
                    el.setAttribute('value', '');
                } catch (_) {}
            });
        }

        function purgeWizardSecrets() {
            clearWizardFieldValues();
            clearPasswordFields();
        }

        function clearWizardFieldValues() {
            const root = document.getElementById('onboard-wizard-backdrop');
            if (!root) return;
            root.querySelectorAll('input:not([type="checkbox"])').forEach((el) => {
                if (el.type === 'number') {
                    if (el.id === 'ob-trial-days') el.value = String(DEFAULT_TRIAL_DAYS);
                    else if (el.id === 'ob-comp-duration-days') el.value = '90';
                    else el.value = '';
                } else {
                    el.value = '';
                }
            });
            root.querySelectorAll('select').forEach((el) => {
                if (el.id === 'ob-initial-access') el.value = 'trial';
                else if (el.id === 'ob-plan') el.value = 'pro';
                else if (el.id === 'ob-comp-reason') el.value = 'support';
                else if (el.id === 'ob-comp-duration-mode') el.value = 'days';
            });
        }

        function visibleWizardStep() {
            const root = document.getElementById('onboard-wizard-backdrop');
            if (!root) return currentStep;
            const panel = root.querySelector('.onboard-step-panel.is-visible');
            return panel ? parseInt(panel.getAttribute('data-step') || '1', 10) : currentStep;
        }

        function isCancelBackAction() {
            const visibleStep = visibleWizardStep();
            const backLabel = (backBtn && backBtn.textContent) || '';
            return (
                visibleStep === 1 ||
                currentStep === 1 ||
                currentStep === 5 ||
                backLabel === 'Cancel' ||
                backLabel === 'Close'
            );
        }

        function resetWizardForm() {
            currentStep = 1;
            provisionInFlight = false;
            lastProvisionTenantId = null;
            purgeWizardSecrets();
            if (confirmCheck) confirmCheck.checked = false;
            setOnboardWizardMessage('');
            document.querySelectorAll('.onboard-step-panel').forEach((p) => {
                p.classList.remove('is-visible');
            });
            const step1 = document.getElementById('onboard-step-1');
            if (step1) step1.classList.add('is-visible');
            document.querySelectorAll('#onboard-wizard-steps li').forEach((li, idx) => {
                li.classList.toggle('is-active', idx === 0);
                li.classList.remove('is-done');
            });
            if (nextBtn) {
                nextBtn.disabled = false;
                nextBtn.textContent = 'Continue';
                nextBtn.style.display = '';
            }
            if (backBtn) backBtn.textContent = 'Cancel';
            if (accessMode) {
                accessMode.value = 'trial';
                syncAccessPanels();
            }
            const trialDays = document.getElementById('ob-trial-days');
            if (trialDays) trialDays.value = String(DEFAULT_TRIAL_DAYS);
            if (resultEl) resultEl.innerHTML = '';
            showStep(1);
            syncAccessPanels();
            syncCompDurationFields();
        }

        function syncAccessPanels() {
            const trial = !accessMode || accessMode.value === 'trial';
            if (trialPanel) trialPanel.hidden = !trial;
            if (compPanel) compPanel.hidden = trial;
        }

        function syncCompDurationFields() {
            const permanent = compDurationMode && compDurationMode.value === 'permanent';
            if (compDaysInput) compDaysInput.disabled = permanent;
            if (compDaysLabel) compDaysLabel.style.opacity = permanent ? '0.5' : '1';
        }

        function showStep(step) {
            currentStep = step;
            document.querySelectorAll('.onboard-step-panel').forEach((p) => {
                const n = parseInt(p.getAttribute('data-step'), 10);
                p.classList.toggle('is-visible', n === step);
            });
            document.querySelectorAll('#onboard-wizard-steps li').forEach((li) => {
                const n = parseInt(li.getAttribute('data-step-label'), 10);
                li.classList.toggle('is-active', n === step && step <= 4);
                li.classList.toggle('is-done', n < step && step <= 4);
            });
            if (step === 4) renderReview();
            if (step === 5) {
                if (backBtn) backBtn.textContent = 'Close';
                if (nextBtn) nextBtn.style.display = 'none';
            } else {
                if (nextBtn) nextBtn.style.display = '';
            }
            if (step === 1) {
                if (backBtn) backBtn.textContent = 'Cancel';
            } else if (step < 5) {
                if (backBtn) backBtn.textContent = 'Back';
            }
            if (nextBtn) {
                nextBtn.textContent = step === 4 ? 'Register business' : 'Continue';
                nextBtn.disabled = provisionInFlight;
            }
            setOnboardWizardMessage('');
        }

        function readWizardFields() {
            return {
                business_name: ((document.getElementById('ob-business-name') || {}).value || '').trim(),
                business_email: ((document.getElementById('ob-business-email') || {}).value || '').trim(),
                business_phone: ((document.getElementById('ob-business-phone') || {}).value || '').trim(),
                owner_name: ((document.getElementById('ob-owner-name') || {}).value || '').trim(),
                admin_email: ((document.getElementById('ob-admin-email') || {}).value || '').trim(),
                admin_password: (document.getElementById('ob-admin-password') || {}).value || '',
                initial_access: (accessMode || {}).value || 'trial',
                trial_days: parseInt((document.getElementById('ob-trial-days') || {}).value, 10),
                plan: (document.getElementById('ob-plan') || {}).value || 'pro',
                complimentary_reason: (document.getElementById('ob-comp-reason') || {}).value || 'support',
                complimentary_note: ((document.getElementById('ob-comp-note') || {}).value || '').trim(),
                complimentary_permanent:
                    compDurationMode && compDurationMode.value === 'permanent',
                complimentary_duration_days: parseInt((compDaysInput || {}).value, 10),
            };
        }

        function validateStep(step) {
            const f = readWizardFields();
            if (step === 1) {
                if (f.business_name.length < 2) return 'Business name must be at least 2 characters.';
                if (f.business_name.length > 120) return 'Business name must be at most 120 characters.';
                if (f.business_phone.length < 6) return 'Business phone must be at least 6 characters.';
                if (f.business_phone.length > 32) return 'Business phone is too long.';
                const bizEmailErr = validateClientEmail(f.business_email, false);
                if (bizEmailErr) return bizEmailErr;
                return '';
            }
            if (step === 2) {
                if (f.owner_name.length < 2) return 'Administrator name must be at least 2 characters.';
                if (f.owner_name.length > 120) return 'Administrator name is too long.';
                const adminEmailErr = validateClientEmail(f.admin_email, true);
                if (adminEmailErr) return adminEmailErr;
                const pwErr = validateAdminPassword(f.admin_password);
                if (pwErr) return pwErr;
                return '';
            }
            if (step === 3) {
                if (f.initial_access === 'trial') {
                    const td = (document.getElementById('ob-trial-days') || {}).value;
                    if (td !== '' && !Number.isNaN(f.trial_days)) {
                        if (f.trial_days < 1 || f.trial_days > 365) {
                            return 'Trial duration must be between 1 and 365 days.';
                        }
                    }
                } else {
                    if (!f.complimentary_permanent) {
                        if (!f.complimentary_duration_days || f.complimentary_duration_days < 1) {
                            return 'Enter complimentary duration (at least 1 day).';
                        }
                        if (f.complimentary_duration_days > 3650) {
                            return 'Complimentary duration cannot exceed 3650 days.';
                        }
                    }
                }
                return '';
            }
            if (step === 4) {
                if (!confirmCheck || !confirmCheck.checked) {
                    return 'Please confirm provisioning before continuing.';
                }
                return '';
            }
            return '';
        }

        function renderReview() {
            if (!reviewEl) return;
            const f = readWizardFields();
            const contactEmail = f.business_email || f.admin_email;
            let accessHtml;
            if (f.initial_access === 'trial') {
                const td = (document.getElementById('ob-trial-days') || {}).value;
                const daysLabel =
                    td === '' || Number.isNaN(f.trial_days)
                        ? 'Server default (' + DEFAULT_TRIAL_DAYS + ' days)'
                        : f.trial_days + ' days';
                accessHtml =
                    '<dt>Initial access</dt><dd>Trial — ' + escapeHtml(daysLabel) + '</dd>';
            } else {
                const dur = f.complimentary_permanent
                    ? 'Permanent (until revoked)'
                    : f.complimentary_duration_days + ' days';
                accessHtml =
                    '<dt>Initial access</dt><dd>Complimentary — ' +
                    escapeHtml(f.plan) +
                    ' plan</dd>' +
                    '<dt>Reason</dt><dd>' +
                    escapeHtml(f.complimentary_reason) +
                    '</dd>' +
                    (f.complimentary_note
                        ? '<dt>Note</dt><dd>' + escapeHtml(f.complimentary_note) + '</dd>'
                        : '') +
                    '<dt>Duration</dt><dd>' +
                    escapeHtml(dur) +
                    '</dd>';
            }
            reviewEl.innerHTML =
                '<dl>' +
                '<dt>Business</dt><dd>' +
                escapeHtml(f.business_name) +
                '</dd>' +
                '<dt>Contact email</dt><dd>' +
                escapeHtml(contactEmail) +
                '</dd>' +
                '<dt>Phone</dt><dd>' +
                escapeHtml(f.business_phone) +
                '</dd>' +
                '<dt>Administrator</dt><dd>' +
                escapeHtml(f.owner_name) +
                ' · ' +
                escapeHtml(f.admin_email) +
                '</dd>' +
                accessHtml +
                '</dl>';
        }

        function buildProvisionBody() {
            const f = readWizardFields();
            const body = {
                business_name: f.business_name,
                owner_name: f.owner_name,
                business_phone: f.business_phone,
                admin_email: f.admin_email.toLowerCase(),
                admin_password: f.admin_password,
                initial_access: f.initial_access,
            };
            if (f.business_email) {
                body.business_email = f.business_email.toLowerCase();
            }
            if (f.initial_access === 'trial') {
                const td = (document.getElementById('ob-trial-days') || {}).value;
                if (td !== '' && !Number.isNaN(f.trial_days)) {
                    body.trial_days = f.trial_days;
                }
            } else {
                body.plan = f.plan;
                body.complimentary_reason = f.complimentary_reason;
                body.complimentary_permanent = f.complimentary_permanent;
                if (f.complimentary_note) {
                    body.complimentary_note = f.complimentary_note;
                }
                if (!f.complimentary_permanent) {
                    body.complimentary_duration_days = f.complimentary_duration_days;
                }
            }
            return body;
        }

        function renderProvisionResult(data) {
            if (!resultEl || !data) return;
            const t = data.tenant || {};
            const admin = data.admin_user || {};
            const sub = data.subscription || {};
            lastProvisionTenantId = t.id;
            resultEl.innerHTML =
                '<strong>Business registered successfully</strong><br><br>' +
                'Business: <strong>' +
                escapeHtml(t.business_name || '—') +
                '</strong><br>' +
                'Business ID: ' +
                escapeHtml(String(t.id || '—')) +
                ' · UID ' +
                escapeHtml(t.tenant_uid || '—') +
                '<br>Administrator email: ' +
                escapeHtml(admin.email || '—') +
                (admin.username
                    ? '<br>Administrator username: ' + escapeHtml(admin.username)
                    : '') +
                '<br>Entitlement: ' +
                escapeHtml(data.entitlement_mode || '—') +
                '<br>Access status: ' +
                escapeHtml(sub.effective_status || t.subscription_status || '—') +
                (data.complimentary_grant_id
                    ? '<br>Complimentary grant ID: ' + escapeHtml(String(data.complimentary_grant_id))
                    : '') +
                '<p style="margin:12px 0 0;"><button type="button" class="platform-btn platform-btn--secondary" id="ob-open-tenant-detail">Open business details</button></p>';
            const openDetail = document.getElementById('ob-open-tenant-detail');
            if (openDetail) {
                openDetail.addEventListener('click', () => {
                    closeWizard();
                    showSection('businesses');
                    if (lastProvisionTenantId) openTenantDetail(String(lastProvisionTenantId));
                });
            }
        }

        function closeWizard() {
            const warn = document.getElementById('ob-network-warn');
            if (warn) warn.remove();
            purgeWizardSecrets();
            if (backdrop) backdrop.classList.remove('visible');
            resetWizardForm();
            purgeWizardSecrets();
        }

        function openWizard() {
            purgeWizardSecrets();
            resetWizardForm();
            purgeWizardSecrets();
            if (backdrop) backdrop.classList.add('visible');
            const first = document.getElementById('ob-business-name');
            if (first) first.focus();
        }

        async function submitProvision() {
            if (provisionInFlight) return;
            provisionInFlight = true;
            if (nextBtn) nextBtn.disabled = true;
            if (backBtn) backBtn.disabled = true;
            setOnboardWizardMessage('Provisioning…');
            try {
                const data = await postProvisionTenant(buildProvisionBody());
                purgeWizardSecrets();
                await loadTenants();
                renderProvisionResult(data);
                showStep(5);
                setOnboardWizardMessage('');
            } catch (e) {
                if (e && e.message === 'Unauthorized') return;
                const msg = (e && e.message) || 'Provisioning failed.';
                setOnboardWizardMessage(msg, 'error');
                if (e && (e.isNetwork || e.httpStatus >= 500)) {
                    const existing = document.getElementById('ob-network-warn');
                    if (!existing && backdrop) {
                        const warn = document.createElement('div');
                        warn.id = 'ob-network-warn';
                        warn.className = 'onboard-network-warn';
                        warn.textContent =
                            'If you are unsure whether registration completed, refresh the Businesses list and search for this email before submitting again.';
                        const msgEl = document.getElementById('onboard-wizard-msg');
                        if (msgEl && msgEl.parentNode) {
                            msgEl.parentNode.insertBefore(warn, msgEl.nextSibling);
                        }
                    }
                }
            } finally {
                provisionInFlight = false;
                if (nextBtn && currentStep !== 5) nextBtn.disabled = false;
                if (backBtn) backBtn.disabled = false;
            }
        }

        if (accessMode) {
            accessMode.addEventListener('change', syncAccessPanels);
        }
        if (compDurationMode) {
            compDurationMode.addEventListener('change', syncCompDurationFields);
        }
        syncAccessPanels();
        syncCompDurationFields();

        if (openBtn) {
            openBtn.addEventListener('click', openWizard);
        }
        if (backdrop) {
            backdrop.addEventListener('click', (e) => {
                if (e.target === backdrop && !provisionInFlight) closeWizard();
            });
        }
        if (backBtn) {
            backBtn.addEventListener('click', () => {
                if (isCancelBackAction()) {
                    if (!provisionInFlight) closeWizard();
                    return;
                }
                const warn = document.getElementById('ob-network-warn');
                if (warn) warn.remove();
                showStep(currentStep - 1);
            });
        }
        if (nextBtn) {
            nextBtn.addEventListener('click', async () => {
                const err = validateStep(currentStep);
                if (err) {
                    setOnboardWizardMessage(err, 'error');
                    return;
                }
                if (currentStep === 4) {
                    await submitProvision();
                    return;
                }
                const warn = document.getElementById('ob-network-warn');
                if (warn) warn.remove();
                showStep(currentStep + 1);
            });
        }
    }

    function getFreeAccessModal() {
        return {
            backdrop: document.getElementById('free-access-modal-backdrop'),
            businessName: document.getElementById('free-access-business-name'),
            pickerWrap: document.getElementById('free-access-business-picker-wrap'),
            picker: document.getElementById('free-access-business-select'),
            status: document.getElementById('free-access-status'),
            days: document.getElementById('free-access-days'),
            plan: document.getElementById('free-access-plan'),
            reason: document.getElementById('free-access-reason'),
            note: document.getElementById('free-access-note'),
            review: document.getElementById('free-access-review'),
            msg: document.getElementById('free-access-modal-msg'),
            cancelBtn: document.getElementById('free-access-modal-cancel'),
            reviewBtn: document.getElementById('free-access-review-btn'),
            confirmBtn: document.getElementById('free-access-confirm-btn'),
            revokeBtn: document.getElementById('free-access-revoke-btn'),
            kindPermanent: document.getElementById('free-access-kind-permanent'),
            kindTimed: document.getElementById('free-access-kind-timed'),
        };
    }

    function setFreeAccessMessage(text, kind) {
        const m = getFreeAccessModal();
        if (!m.msg) return;
        m.msg.textContent = text || '';
        m.msg.classList.remove('error', 'success');
        if (kind) m.msg.classList.add(kind);
    }

    function freeAccessKind() {
        const timed = document.getElementById('free-access-kind-timed');
        return timed && timed.checked ? 'timed' : 'permanent';
    }

    function syncFreeAccessDaysField() {
        const m = getFreeAccessModal();
        if (!m.days) return;
        const timed = freeAccessKind() === 'timed';
        m.days.disabled = !timed;
        if (timed && (!m.days.value || parseInt(m.days.value, 10) < 1)) {
            m.days.value = '30';
        }
    }

    function resetFreeAccessReview() {
        const m = getFreeAccessModal();
        if (m.review) {
            m.review.style.display = 'none';
            m.review.innerHTML = '';
        }
        if (m.confirmBtn) m.confirmBtn.style.display = 'none';
        if (m.reviewBtn) m.reviewBtn.style.display = '';
    }

    function populateFreeAccessBusinessPicker() {
        const m = getFreeAccessModal();
        if (!m.picker) return;
        const rows = Array.from(_tenantsById.values()).sort((a, b) =>
            String(a.business_name || '').localeCompare(String(b.business_name || '')),
        );
        m.picker.innerHTML =
            '<option value="">Choose a business…</option>' +
            rows
                .map(
                    (r) =>
                        '<option value="' +
                        escapeHtml(String(r.id)) +
                        '">' +
                        escapeHtml(r.business_name || 'Business #' + r.id) +
                        '</option>',
                )
                .join('');
    }

    function freeAccessTenantId() {
        const m = getFreeAccessModal();
        if (m.backdrop && m.backdrop.dataset.tenantId) {
            return m.backdrop.dataset.tenantId;
        }
        if (m.picker && m.picker.value) return m.picker.value;
        return null;
    }

    function renderFreeAccessStatus(sub, loading) {
        const m = getFreeAccessModal();
        if (!m.status) return;
        if (loading) {
            m.status.textContent = 'Loading current access status…';
            if (m.revokeBtn) m.revokeBtn.style.display = 'none';
            return;
        }
        if (!sub) {
            m.status.textContent = 'Could not load access status.';
            if (m.revokeBtn) m.revokeBtn.style.display = 'none';
            return;
        }
        const cg = activeComplimentaryGrant(sub);
        const lines = entitlementSummaryLines(sub);
        if (cg) {
            if (cg.permanent || !cg.ends_at) {
                lines.push('Free access: permanent (until revoked)');
            } else {
                lines.push('Free access expires: ' + formatDate(cg.ends_at));
            }
        } else {
            lines.push('No active complimentary free access.');
        }
        m.status.innerHTML =
            '<strong>Current access status</strong><ul>' +
            lines.map((l) => '<li>' + escapeHtml(l) + '</li>').join('') +
            '</ul>';
        if (m.revokeBtn) {
            m.revokeBtn.style.display = cg ? '' : 'none';
            m.revokeBtn.dataset.grantId = cg ? String(cg.id) : '';
        }
    }

    async function refreshFreeAccessStatus(tenantId) {
        renderFreeAccessStatus(null, true);
        try {
            const sub = await fetchTenantSubscription(tenantId);
            renderFreeAccessStatus(sub, false);
            return sub;
        } catch (e) {
            renderFreeAccessStatus(null, false);
            setFreeAccessMessage(e.message || 'Could not load status', 'error');
            return null;
        }
    }

    function closeFreeAccessModal() {
        const m = getFreeAccessModal();
        if (!m.backdrop) return;
        m.backdrop.classList.remove('visible');
        delete m.backdrop.dataset.tenantId;
        setFreeAccessMessage('');
        resetFreeAccessReview();
    }

    async function openFreeAccessModal(row) {
        const m = getFreeAccessModal();
        if (!m.backdrop) return;
        resetFreeAccessReview();
        setFreeAccessMessage('');
        if (m.kindPermanent) m.kindPermanent.checked = true;
        if (m.kindTimed) m.kindTimed.checked = false;
        if (m.days) m.days.value = '30';
        if (m.plan) m.plan.value = (row && (row.effective_plan || row.plan)) || 'pro';
        if (m.reason) m.reason.value = 'support';
        if (m.note) m.note.value = '';
        syncFreeAccessDaysField();

        if (row && row.id != null) {
            m.backdrop.dataset.tenantId = String(row.id);
            if (m.pickerWrap) m.pickerWrap.style.display = 'none';
            if (m.businessName) m.businessName.textContent = row.business_name || 'Business #' + row.id;
            m.backdrop.classList.add('visible');
            await refreshFreeAccessStatus(row.id);
        } else {
            delete m.backdrop.dataset.tenantId;
            if (m.pickerWrap) m.pickerWrap.style.display = '';
            if (m.picker) {
                m.picker.value = '';
                m.picker.disabled = false;
            }
            if (m.businessName) m.businessName.textContent = 'Select a business';
            renderFreeAccessStatus(null, false);
            if (m.status) {
                m.status.textContent = 'Select a business to view access status.';
            }
            if (m.revokeBtn) m.revokeBtn.style.display = 'none';
            m.backdrop.classList.add('visible');

            // Grants opens this modal without visiting Businesses, so the
            // in-memory tenant cache may be empty — load before populating.
            if (_tenantsById.size === 0) {
                setFreeAccessMessage('Loading businesses…', '');
                if (m.picker) {
                    m.picker.innerHTML = '<option value="">Loading businesses…</option>';
                    m.picker.disabled = true;
                }
                const loaded = await loadTenants();
                if (m.picker) m.picker.disabled = false;
                if (!loaded) {
                    setFreeAccessMessage(
                        'Could not load businesses. Open Businesses or tap Refresh, then try again.',
                        'error',
                    );
                    if (m.picker) {
                        m.picker.innerHTML =
                            '<option value="">Could not load businesses</option>';
                    }
                    return;
                }
                setFreeAccessMessage('');
            }
            populateFreeAccessBusinessPicker();
            if (m.picker) m.picker.value = '';
        }
    }

    function buildFreeAccessReviewHtml(businessName, permanent, days, plan, reason) {
        const duration = permanent
            ? 'Permanent (no expiry — until revoked)'
            : days + ' day' + (days === 1 ? '' : 's') + ' (time-limited)';
        return (
            '<strong>Confirm Grant Free Access</strong>' +
            '<ul>' +
            '<li>Business: <strong>' +
            escapeHtml(businessName || '—') +
            '</strong></li>' +
            '<li>Access: ' +
            escapeHtml(duration) +
            '</li>' +
            '<li>Plan: ' +
            escapeHtml(plan) +
            '</li>' +
            '<li>Reason: ' +
            escapeHtml(reason) +
            '</li>' +
            '<li>No payment record will be created.</li>' +
            '</ul>' +
            '<p style="margin:8px 0 0;font-size:12px;color:rgba(26,26,26,0.7);">Click <strong>Confirm grant</strong> to apply.</p>'
        );
    }

    function reviewFreeAccessGrant() {
        const m = getFreeAccessModal();
        const tenantId = freeAccessTenantId();
        if (!tenantId) {
            setFreeAccessMessage('Select a business first.', 'error');
            return;
        }
        const permanent = freeAccessKind() === 'permanent';
        const days = m.days ? parseInt(m.days.value, 10) : 0;
        if (!permanent && (!days || days < 1 || days > 3650)) {
            setFreeAccessMessage('Enter a valid number of days (1–3650).', 'error');
            return;
        }
        const row = _tenantsById.get(String(tenantId));
        const name =
            (m.businessName && m.businessName.textContent) ||
            (row && row.business_name) ||
            'Business #' + tenantId;
        if (m.review) {
            m.review.style.display = '';
            m.review.innerHTML = buildFreeAccessReviewHtml(
                name,
                permanent,
                days,
                (m.plan && m.plan.value) || 'pro',
                (m.reason && m.reason.value) || 'support',
            );
        }
        if (m.confirmBtn) m.confirmBtn.style.display = '';
        if (m.reviewBtn) m.reviewBtn.style.display = 'none';
        setFreeAccessMessage('Review the grant details, then confirm.', '');
    }

    async function submitFreeAccessGrant() {
        const m = getFreeAccessModal();
        const tenantId = freeAccessTenantId();
        if (!tenantId) {
            setFreeAccessMessage('Select a business first.', 'error');
            return;
        }
        const permanent = freeAccessKind() === 'permanent';
        const days = m.days ? parseInt(m.days.value, 10) : 0;
        if (!permanent && (!days || days < 1 || days > 3650)) {
            setFreeAccessMessage('Enter a valid number of days (1–3650).', 'error');
            return;
        }
        if (m.confirmBtn) m.confirmBtn.disabled = true;
        if (m.reviewBtn) m.reviewBtn.disabled = true;
        setFreeAccessMessage('Granting free access…', '');
        try {
            const res = await platformFetchJson('/api/platform/complimentary-grants', {
                method: 'POST',
                body: {
                    tenant_id: parseInt(tenantId, 10),
                    plan: (m.plan && m.plan.value) || 'pro',
                    reason: (m.reason && m.reason.value) || 'support',
                    note: m.note && m.note.value.trim() ? m.note.value.trim() : null,
                    permanent: permanent,
                    duration_days: permanent ? null : days,
                },
            });
            const grant = res.grant || {};
            const sub = res.subscription || {};
            const accessLine =
                grant.permanent || !grant.ends_at
                    ? 'permanent (until revoked)'
                    : 'expires ' + formatDate(grant.ends_at);
            setFreeAccessMessage(
                'Free access granted. Status: ' +
                    (sub.effective_status || 'complimentary') +
                    ' · Access: ' +
                    accessLine +
                    ' · access_allowed=' +
                    (sub.access_allowed ? 'true' : 'false'),
                'success',
            );
            await loadTenants();
            if (typeof loadGrants === 'function') await loadGrants();
            await refreshTenantDetailIfOpen(tenantId);
            await refreshFreeAccessStatus(tenantId);
            resetFreeAccessReview();
        } catch (e) {
            setFreeAccessMessage(e.message || 'Grant failed', 'error');
        } finally {
            if (m.confirmBtn) m.confirmBtn.disabled = false;
            if (m.reviewBtn) m.reviewBtn.disabled = false;
        }
    }

    async function revokeFreeAccessFromModal() {
        const m = getFreeAccessModal();
        const grantId = m.revokeBtn && m.revokeBtn.dataset.grantId;
        const tenantId = freeAccessTenantId();
        if (!grantId) {
            setFreeAccessMessage('No active free access to revoke.', 'error');
            return;
        }
        if (!confirm('Revoke free access for this business? Access stops immediately.')) return;
        if (m.revokeBtn) m.revokeBtn.disabled = true;
        try {
            const res = await platformFetchJson(
                '/api/platform/complimentary-grants/' + grantId + '/revoke',
                {
                    method: 'POST',
                    body: { reason: 'Revoked from Grant Free Access modal' },
                },
            );
            const sub = res.subscription || {};
            setFreeAccessMessage(
                'Free access revoked. effective_status=' +
                    (sub.effective_status || '—') +
                    ', access_allowed=' +
                    (sub.access_allowed ? 'true' : 'false'),
                'success',
            );
            await loadTenants();
            if (typeof loadGrants === 'function') await loadGrants();
            if (tenantId) {
                await refreshTenantDetailIfOpen(tenantId);
                await refreshFreeAccessStatus(tenantId);
            }
            resetFreeAccessReview();
        } catch (e) {
            setFreeAccessMessage(e.message || 'Revoke failed', 'error');
        } finally {
            if (m.revokeBtn) m.revokeBtn.disabled = false;
        }
    }

    function wireFreeAccessModal() {
        const m = getFreeAccessModal();
        if (!m.backdrop) return;
        if (m.cancelBtn) m.cancelBtn.addEventListener('click', closeFreeAccessModal);
        if (m.reviewBtn) m.reviewBtn.addEventListener('click', reviewFreeAccessGrant);
        if (m.confirmBtn) m.confirmBtn.addEventListener('click', submitFreeAccessGrant);
        if (m.revokeBtn) m.revokeBtn.addEventListener('click', revokeFreeAccessFromModal);
        if (m.kindPermanent) m.kindPermanent.addEventListener('change', () => {
            syncFreeAccessDaysField();
            resetFreeAccessReview();
        });
        if (m.kindTimed) m.kindTimed.addEventListener('change', () => {
            syncFreeAccessDaysField();
            resetFreeAccessReview();
        });
        if (m.days) {
            m.days.addEventListener('input', resetFreeAccessReview);
        }
        if (m.plan) m.plan.addEventListener('change', resetFreeAccessReview);
        if (m.reason) m.reason.addEventListener('change', resetFreeAccessReview);
        if (m.picker) {
            m.picker.addEventListener('change', async () => {
                resetFreeAccessReview();
                const id = m.picker.value;
                if (!id) {
                    delete m.backdrop.dataset.tenantId;
                    if (m.businessName) m.businessName.textContent = 'Select a business';
                    if (m.status) m.status.textContent = 'Select a business to view access status.';
                    if (m.revokeBtn) m.revokeBtn.style.display = 'none';
                    return;
                }
                m.backdrop.dataset.tenantId = id;
                const row = _tenantsById.get(id);
                if (m.businessName) {
                    m.businessName.textContent =
                        (row && row.business_name) || 'Business #' + id;
                }
                await refreshFreeAccessStatus(id);
            });
        }
        m.backdrop.addEventListener('click', (e) => {
            if (e.target === m.backdrop) closeFreeAccessModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && m.backdrop.classList.contains('visible')) {
                closeFreeAccessModal();
            }
        });
        const openBtn = document.getElementById('open-comp-grant-btn');
        if (openBtn) {
            openBtn.addEventListener('click', () => openFreeAccessModal(null));
        }
    }

    window.addEventListener('load', async () => {
        const session = readSession();
        if (!session.ok) {
            if (session.reason === 'not_admin') {
                showGate('This page is only for administrator accounts. Sign in with a store admin login.');
            } else {
                showGate('Sign in as an administrator on this site to view all businesses.');
            }
            return;
        }

        const el = document.getElementById('platform-user-info');
        if (el) el.textContent = `${session.user.username} (${session.user.role})`;

        showApp();

        const stillValid = await verifyTokenStillValid(session.token);
        if (!stillValid) {
            localStorage.removeItem('pos_token');
            localStorage.removeItem('pos_user');
            showGate('Your session expired or is invalid. Sign in again.');
            return;
        }

        wireResetModal();
        wireGrantModal();
        wireFreeAccessModal();
        wireEditProfileModal();
        wireOnboardWizard();

        document.querySelectorAll('.js-platform-nav').forEach((btn) => {
            btn.addEventListener('click', () => loadSection(btn.getAttribute('data-section')));
        });

        const refreshBtn = document.getElementById('platform-refresh-btn');
        if (refreshBtn) {
            refreshBtn.addEventListener('click', () => {
                const active = document.querySelector('.js-platform-nav.active');
                loadSection(active ? active.getAttribute('data-section') : 'overview');
            });
        }

        const bizSearch = document.getElementById('business-search');
        if (bizSearch) {
            bizSearch.addEventListener('input', () => renderTenantRows(_allTenants));
        }
        const usersBtn = document.getElementById('users-search-btn');
        if (usersBtn) usersBtn.addEventListener('click', () => loadUsers());
        const storesBtn = document.getElementById('stores-search-btn');
        if (storesBtn) storesBtn.addEventListener('click', () => loadStores());
        const grantsRefresh = document.getElementById('grants-refresh-btn');
        if (grantsRefresh) grantsRefresh.addEventListener('click', () => loadGrants());
        const grantsActive = document.getElementById('grants-active-only');
        if (grantsActive) grantsActive.addEventListener('change', () => loadGrants());

        await loadSection('overview');
    });
})();
