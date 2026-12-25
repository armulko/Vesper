// static/js/lorebooks.js
// Список лорбуков + полностраничный редактор (список entries слева, форма
// справа) + подключение лорбуков к персонажу.

let _lorebooksCache = [];
// Editor state: { id, name, is_shared, scan_depth, entries, selected,
// baseline, saving }. null when nothing is open.
let _lbDraft = null;
let _lbOpenToken = 0;

const _lbEl = id => document.getElementById(id);

async function _lbRequest(path, method = 'GET', body) {
    const options = { method };
    if (body !== undefined) {
        options.headers = { 'Content-Type': 'application/json' };
        options.body = JSON.stringify(body);
    }
    const r = await fetch(`${BASE_URL}${path}`, options);
    const data = await r.json();
    if (!r.ok || data.success === false) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
}

function _lbError(prefix, error) {
    showCustomAlert(escapeHtml(`${prefix}: ${error.message || error}`));
}

async function fetchLorebooks() {
    return _lbRequest('/get_lorebooks');
}

// ── List ───────────────────────────────────────────────────────────
async function loadLorebookList() {
    const container = _lbEl('lorebookList');
    if (!container) return;
    container.innerHTML = '<div class="grid-full-center"><div class="loader-spinner"></div></div>';
    try {
        _lorebooksCache = await fetchLorebooks();
        renderLorebookCards();
    } catch (e) {
        console.error('Error loading lorebooks:', e);
        container.innerHTML = '<div class="empty-state">Failed to load</div>';
    }
}

function renderLorebookCards() {
    const container = _lbEl('lorebookList');
    if (!container) return;
    const total = _lorebooksCache.length;
    _lbEl('lorebookStats').textContent = _plural(total, 'book', 'books');

    const query = _lbEl('lorebookSearch').value.trim().toLowerCase();
    const books = _lorebooksCache.filter(lb =>
        !query || [lb.name, ...lb.keywords].some(t => String(t).toLowerCase().includes(query)));
    if (!books.length) {
        container.innerHTML = `<div class="empty-state">${total ? 'Nothing found' : 'No lorebooks yet'}</div>`;
        return;
    }
    container.innerHTML = books.map(lb => {
        const id = Number(lb.id);
        const name = escapeHtml(lb.name);
        const sample = lb.keywords.length
            ? `<span class="chat-list-item-last">${escapeHtml(lb.keywords.slice(0, 8).join(', '))}</span>`
            : '<span class="chat-list-item-last empty">No keywords yet</span>';
        const meta = `${_plural(Number(lb.entry_count), 'entry', 'entries')} · ${_plural(Number(lb.character_count), 'character', 'characters')}`;
        return `
        <div class="chat-list-item" data-lorebook-id="${id}">
            <button type="button" class="chat-list-open" onclick="openLorebookEditor(${id})">
                <span class="chat-list-item-main">
                    <span class="chat-list-item-titlerow">
                        <span class="chat-list-item-title">${name}</span>
                        ${lb.is_shared ? '<span class="chat-list-pill">shared</span>' : ''}
                    </span>
                    ${sample}
                    <span class="chat-list-item-meta">${meta}</span>
                </span>
            </button>
            <span class="chat-list-item-actions">
                <button type="button" class="chat-list-action" title="Rename" aria-label="Rename lorebook ${name}" onclick="startRenameLorebook(${id})">
                    <img src="/static/icons/edit.svg" alt="">
                </button>
                <button type="button" class="chat-list-action danger" title="Delete" aria-label="Delete lorebook ${name}" onclick="deleteLorebook(${id})">
                    <img src="/static/icons/trash.svg" alt="">
                </button>
            </span>
        </div>`;
    }).join('');
}

function startRenameLorebook(id) {
    const row = document.querySelector(`#lorebookList [data-lorebook-id="${Number(id)}"]`);
    const openBtn = row && row.querySelector('.chat-list-open');
    const book = _lorebooksCache.find(l => l.id === id);
    if (!openBtn || !book || row.querySelector('.chat-list-rename')) return;

    const wrap = document.createElement('div');
    wrap.className = 'chat-list-rename';
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'chat-list-rename-input';
    input.setAttribute('aria-label', 'Lorebook name');
    input.value = book.name;
    input.maxLength = 200;
    wrap.appendChild(input);
    openBtn.hidden = true;
    row.insertBefore(wrap, openBtn);
    input.focus();
    input.select();

    let done = false;
    const finish = async save => {
        if (done) return;
        done = true;
        const name = input.value.trim();
        if (save && name && name !== book.name) {
            try {
                await _lbRequest(`/rename_lorebook/${id}`, 'PUT', { name });
                book.name = name;
            } catch (e) {
                _lbError('Rename failed', e);
            }
        }
        renderLorebookCards();
    };
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
}

// Удаление: бэкенд сознательно не проверяет подключения (см.
// routes/lorebooks.py) — предупреждаем здесь.
async function deleteLorebook(id) {
    let message = 'Delete this lorebook and all its entries?';
    try {
        const characters = await _lbRequest(`/lorebook/${id}/characters`);
        if (characters.length) {
            message = `This lorebook is connected to ${_plural(characters.length, 'character', 'characters')}. Deleting it removes it from all of them. Continue?`;
        } else if (_lorebooksCache.find(l => l.id === id)?.is_shared) {
            message = 'This lorebook is marked shared but not connected to any character right now. Delete it?';
        }
    } catch (e) {
        console.error('Error loading lorebook connections:', e);
    }
    showConfirm(message, async () => {
        try {
            await _lbRequest(`/delete_lorebook/${id}`, 'DELETE');
            loadLorebookList();
        } catch (e) {
            _lbError('Delete failed', e);
        }
    });
}

// ── Editor ─────────────────────────────────────────────────────────
function _lbNewEntry(entry = {}) {
    return {
        keys: [...(entry.keys || [])],
        secondary_keys: [...(entry.secondary_keys || [])],
        content: entry.content || '',
        enabled: entry.enabled === undefined ? true : !!entry.enabled,
        priority: entry.priority ?? 100,
        case_sensitive: !!entry.case_sensitive,
        position: entry.position || 'after_char',
        token_budget: entry.token_budget ?? null,
        constant: !!entry.constant,
    };
}

function _lbPayload(draft) {
    return {
        name: draft.name.trim(),
        is_shared: !!draft.is_shared,
        scan_depth: draft.scan_depth,
        entries: draft.entries.map(e => ({
            ...e, secondary_keys: e.secondary_keys.length ? e.secondary_keys : null,
        })),
    };
}

async function openLorebookEditor(id = null) {
    const token = ++_lbOpenToken;
    let book = { name: '', is_shared: false, scan_depth: 4, entries: [] };
    if (id) {
        try {
            book = await _lbRequest(`/lorebook/${id}`);
        } catch (e) {
            _lbError('Failed to load lorebook', e);
            return;
        }
        // The user moved on (or clicked another book) while this was loading.
        if (token !== _lbOpenToken || currentView !== 'lorebooks') return;
    }
    _lbDraft = {
        id, name: book.name, is_shared: !!book.is_shared, scan_depth: book.scan_depth,
        entries: book.entries.map(_lbNewEntry), selected: null, saving: false,
    };
    _lbDraft.selected = _lbDraft.entries[0] || null;
    _lbDraft.baseline = JSON.stringify(_lbPayload(_lbDraft));

    _lbEl('lorebookName').value = _lbDraft.name;
    _lbEl('lorebookShared').checked = _lbDraft.is_shared;
    _lbEl('lorebookScanDepth').value = _lbDraft.scan_depth;
    _lbEl('lorebookEntrySearch').value = '';
    _lbEl('lorebookSaveBtn').disabled = false;
    _lbRenderEntryList();
    _lbRenderForm();
    _lbUpdateStatus();
    switchView('lorebookEditor');
}

function _lbHasUnsavedChanges() {
    if (!_lbDraft) return false;
    // A keyword typed but not yet turned into a chip counts too.
    const pending = _lbDraft.selected
        && (_lbEl('lorebookKeyInput').value.trim() || _lbEl('lorebookSecondaryInput').value.trim());
    return !!pending || JSON.stringify(_lbPayload(_lbDraft)) !== _lbDraft.baseline;
}

// Called by switchView. true = safe to leave now; false = asked the user,
// `proceed` runs if they agree to discard.
function confirmLeaveLorebookEditor(proceed) {
    if (!_lbHasUnsavedChanges()) return true;
    showConfirm('Discard unsaved changes to this lorebook?', () => {
        _lbDraft = null;
        proceed();
    });
    return false;
}

function _lbUpdateStatus() {
    if (!_lbDraft) return;
    const state = _lbDraft.saving ? 'Saving…'
        : _lbHasUnsavedChanges() ? 'Unsaved changes'
        : _lbDraft.id ? 'Saved' : 'Not saved yet';
    _lbEl('lorebookStatus').textContent =
        `${_plural(_lbDraft.entries.length, 'entry', 'entries')} · ${state}`;
}

function _lbRenderEntryList() {
    if (!_lbDraft) return;
    const list = _lbEl('lorebookEntryList');
    const query = _lbEl('lorebookEntrySearch').value.trim().toLowerCase();
    list.innerHTML = '';
    _lbDraft.entries.forEach(entry => {
        const haystack = [...entry.keys, ...entry.secondary_keys, entry.content].join('\n').toLowerCase();
        if (query && !haystack.includes(query)) return;
        const row = document.createElement('button');
        row.type = 'button';
        row.className = 'lorebook-entry';
        row.classList.toggle('selected', entry === _lbDraft.selected);
        row.classList.toggle('disabled', !entry.enabled);
        row.setAttribute('aria-pressed', entry === _lbDraft.selected);
        row.innerHTML = `
            <span class="chat-list-item-title">${escapeHtml(entry.keys.join(', ') || 'No keywords')}</span>
            <span class="chat-list-item-last">${escapeHtml(entry.content || 'Empty')}</span>
            ${entry.enabled ? '' : '<span class="chat-list-item-meta">disabled</span>'}`;
        row.addEventListener('click', () => _lbSelectEntry(entry));
        list.appendChild(row);
    });
    if (!list.children.length) {
        list.innerHTML = `<div class="empty-state">${_lbDraft.entries.length ? 'Nothing found' : 'No entries yet'}</div>`;
    }
}

function _lbSelectEntry(entry) {
    _lbCommitPendingKeys();
    _lbDraft.selected = entry;
    _lbRenderEntryList();
    _lbRenderForm();
    // Stacked layout: the form sits below the list, bring it into view.
    const form = _lbEl('lorebookForm');
    const list = _lbEl('lorebookEntryList');
    if (form.getBoundingClientRect().top >= list.getBoundingClientRect().bottom) {
        form.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
}

function _lbRenderForm() {
    const entry = _lbDraft.selected;
    _lbEl('lorebookForm').hidden = !entry;
    _lbEl('lorebookNoEntry').hidden = !!entry;
    _lbEl('lorebookKeyInput').value = '';
    _lbEl('lorebookSecondaryInput').value = '';
    if (!entry) return;
    _lbEl('lorebookEntryEnabled').checked = entry.enabled;
    _lbEl('lorebookEntryContent').value = entry.content;
    _lbEl('lorebookEntryPriority').value = entry.priority;
    _lbEl('lorebookEntryBudget').value = entry.token_budget ?? '';
    _lbEl('lorebookEntryPosition').value = entry.position;
    _lbEl('lorebookEntryCase').checked = entry.case_sensitive;
    _lbEl('lorebookEntryConstant').checked = entry.constant;
    _lbEl('lorebookAdvanced').open = false;
    _lbRenderChips('lorebookKeys', 'keys');
    _lbRenderChips('lorebookSecondaryKeys', 'secondary_keys');
}

function _lbRenderChips(boxId, field) {
    const box = _lbEl(boxId);
    const input = box.querySelector('input');
    box.querySelectorAll('.lorebook-chip').forEach(chip => chip.remove());
    _lbDraft.selected[field].forEach((key, index) => {
        const chip = document.createElement('span');
        chip.className = 'lorebook-chip';
        const text = document.createElement('span');
        text.textContent = key;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.textContent = '×';
        remove.setAttribute('aria-label', `Remove keyword ${key}`);
        remove.addEventListener('click', () => {
            _lbDraft.selected[field].splice(index, 1);
            _lbRenderChips(boxId, field);
            _lbRenderEntryList();
            _lbUpdateStatus();
        });
        chip.append(text, remove);
        box.insertBefore(chip, input);
    });
}

// Turns the typed text into chips. Commas separate keywords, except inside
// a /regex/ key (e.g. /a{1,3}/), which is taken whole.
function _lbAddKeys(boxId, field) {
    const input = _lbEl(boxId).querySelector('input');
    const raw = input.value.trim();
    if (!raw || !_lbDraft || !_lbDraft.selected) return;
    const keys = _lbDraft.selected[field];
    (raw.startsWith('/') ? [raw] : raw.split(',')).forEach(part => {
        const key = part.trim();
        if (key && !keys.includes(key)) keys.push(key);
    });
    input.value = '';
    _lbRenderChips(boxId, field);
    _lbRenderEntryList();
    _lbUpdateStatus();
}

function _lbCommitPendingKeys() {
    _lbAddKeys('lorebookKeys', 'keys');
    _lbAddKeys('lorebookSecondaryKeys', 'secondary_keys');
}

function addLorebookEntry() {
    if (!_lbDraft) return;
    _lbCommitPendingKeys();
    const entry = _lbNewEntry();
    _lbDraft.entries.unshift(entry);
    _lbEl('lorebookEntrySearch').value = '';
    _lbSelectEntry(entry);
    _lbUpdateStatus();
    _lbEl('lorebookKeyInput').focus({ preventScroll: true });
}

function deleteLorebookEntry() {
    const draft = _lbDraft;
    const entry = draft && draft.selected;
    if (!entry) return;
    showConfirm('Delete this entry? It is removed for good when you save.', () => {
        const index = draft.entries.indexOf(entry);
        draft.entries.splice(index, 1);
        draft.selected = draft.entries[Math.min(index, draft.entries.length - 1)] || null;
        _lbRenderEntryList();
        _lbRenderForm();
        _lbUpdateStatus();
    });
}

async function saveLorebook() {
    const draft = _lbDraft;
    if (!draft || draft.saving) return;
    _lbCommitPendingKeys();
    if (!draft.name.trim()) {
        showCustomAlert('Enter a lorebook name');
        return;
    }
    const payload = _lbPayload(draft);
    const sent = JSON.stringify(payload);
    draft.saving = true;
    _lbEl('lorebookSaveBtn').disabled = true;
    _lbUpdateStatus();
    try {
        const data = draft.id
            ? await _lbRequest(`/update_lorebook/${draft.id}`, 'PUT', payload)
            : await _lbRequest('/save_lorebook', 'POST', payload);
        draft.id = draft.id || data.id;
        // Edits made while the request was in flight stay "unsaved".
        draft.baseline = sent;
    } catch (e) {
        _lbError('Save failed', e);
    }
    draft.saving = false;
    if (_lbDraft === draft) {
        _lbEl('lorebookSaveBtn').disabled = false;
        _lbUpdateStatus();
    }
}

function _lbInitEditor() {
    _lbEl('lorebookSearch').addEventListener('input', renderLorebookCards);
    _lbEl('lorebookEntrySearch').addEventListener('input', _lbRenderEntryList);

    // id → how the control writes into the draft / selected entry
    const toInt = (value, fallback) => Number.isNaN(parseInt(value, 10)) ? fallback : parseInt(value, 10);
    const bookFields = {
        lorebookName: el => { _lbDraft.name = el.value; },
        lorebookShared: el => { _lbDraft.is_shared = el.checked; },
        lorebookScanDepth: el => { _lbDraft.scan_depth = toInt(el.value, 4); },
    };
    const entryFields = {
        lorebookEntryEnabled: (e, el) => { e.enabled = el.checked; },
        lorebookEntryContent: (e, el) => { e.content = el.value; },
        lorebookEntryPriority: (e, el) => { e.priority = toInt(el.value, 100); },
        lorebookEntryBudget: (e, el) => { e.token_budget = toInt(el.value, null); },
        lorebookEntryPosition: (e, el) => { e.position = el.value; },
        lorebookEntryCase: (e, el) => { e.case_sensitive = el.checked; },
        lorebookEntryConstant: (e, el) => { e.constant = el.checked; },
    };
    Object.entries(bookFields).forEach(([id, apply]) => {
        _lbEl(id).addEventListener('input', ev => {
            if (!_lbDraft) return;
            apply(ev.target);
            _lbUpdateStatus();
        });
    });
    Object.entries(entryFields).forEach(([id, apply]) => {
        _lbEl(id).addEventListener('input', ev => {
            if (!_lbDraft || !_lbDraft.selected) return;
            apply(_lbDraft.selected, ev.target);
            _lbRenderEntryList();
            _lbUpdateStatus();
        });
    });

    [['lorebookKeys', 'keys'], ['lorebookSecondaryKeys', 'secondary_keys']].forEach(([boxId, field]) => {
        const input = _lbEl(boxId).querySelector('input');
        input.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.preventDefault(); _lbAddKeys(boxId, field); }
        });
        input.addEventListener('input', () => {
            const value = input.value;
            if (value.endsWith(',') && !value.startsWith('/')) _lbAddKeys(boxId, field);
            else _lbUpdateStatus();
        });
        input.addEventListener('blur', () => _lbAddKeys(boxId, field));
    });

    _lbEl('lorebookEditorView').addEventListener('keydown', e => {
        if ((e.ctrlKey || e.metaKey) && e.code === 'KeyS') { e.preventDefault(); saveLorebook(); }
    });
    window.addEventListener('beforeunload', e => {
        if (_lbHasUnsavedChanges()) { e.preventDefault(); e.returnValue = ''; }
    });
}

document.addEventListener('DOMContentLoaded', _lbInitEditor);

// ── Подключение лорбуков к персонажу ────────────────────────────────
// Симметрично connected-personas на характерс-стороне — рендерится в
// новый аккордеон в форме персонажа (см. _forms.html правку ниже).

async function fetchCharacterLorebooks(characterId) {
    const r = await fetch(`${BASE_URL}/character/${characterId}/lorebooks`);
    return r.json();
}

async function renderCharacterConnectedLorebooks(characterId) {
    const container = document.getElementById('characterConnectedLorebooks');
    const select = document.getElementById('connectLorebookSelect');
    if (!container) return;

    if (!characterId) {
        container.innerHTML = '';
        if (select) select.innerHTML = '';
        return;
    }

    container.innerHTML = '<div class="loader-spinner"></div>';
    try {
        const [connected, allLorebooks] = await Promise.all([
            fetchCharacterLorebooks(characterId),
            fetchLorebooks()
        ]);

        if (!connected.length) {
            container.innerHTML = '<div class="empty-state-small">No lorebooks connected yet</div>';
        } else {
            container.innerHTML = connected.map(lb => `
                <div class="connected-chip" data-lorebook-id="${lb.id}">
                    <span>${escapeHtml(lb.name)}</span>
                    <button class="chip-remove-btn" onclick="disconnectCharacterFromLorebook(${characterId}, ${lb.id})">×</button>
                </div>
            `).join('');
        }

        if (select) {
            const connectedIds = new Set(connected.map(lb => lb.id));
            const selectable = allLorebooks.filter(lb => !connectedIds.has(lb.id));
            select.innerHTML = selectable.length
                ? selectable.map(lb => `<option value="${lb.id}">${escapeHtml(lb.name)}${lb.is_shared ? ' (shared)' : ''}</option>`).join('')
                : '<option value="" disabled selected>No more lorebooks to connect</option>';
        }
    } catch (e) {
        console.error('Error loading connected lorebooks:', e);
        container.innerHTML = '';
    }
}

function disconnectCharacterFromLorebook(characterId, lorebookId) {
    fetch(`${BASE_URL}/disconnect_lorebook`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ character_id: characterId, lorebook_id: lorebookId })
    }).then(r => r.json()).then(data => {
        if (data.success) renderCharacterConnectedLorebooks(characterId);
        else showCustomAlert('Disconnect error');
    }).catch(e => showCustomAlert('Error: ' + e));
}

function connectLorebookToCurrentCharacter() {
    if (!editingCharacterId) {
        showCustomAlert('Save the character first, then connect lorebooks to it.');
        return;
    }
    const select = document.getElementById('connectLorebookSelect');
    const lorebookId = select ? parseInt(select.value, 10) : null;
    if (!lorebookId) return;

    fetch(`${BASE_URL}/connect_lorebook`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ character_id: editingCharacterId, lorebook_id: lorebookId })
    }).then(r => r.json()).then(data => {
        if (data.success) renderCharacterConnectedLorebooks(editingCharacterId);
        else showCustomAlert('Connect error');
    }).catch(e => showCustomAlert('Error: ' + e));
}
