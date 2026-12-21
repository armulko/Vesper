// static/js/entityPicker.js
// Searchable card list with avatars for picking a persona or a character.
// One component, used by: new-chat modal,
// character editor (connect persona), persona editor (connect character).
// All user-provided text goes through escapeHtml (ui.js).

function _entityAvatarHtml(kind, item) {
    return kind === 'character' ? characterAvatarImg(item) : personaAvatarImg(item);
}

// opts: {
//   items:        array of persona/character objects (id, name, description?, has_avatar, default_avatar)
//   kind:         'persona' | 'character'
//   connectedIds: optional array of ids — shown first and badged "Connected"
//   selectedId:   optional id — highlighted as current
//   onPick:       function(item)
//   emptyText:    text for an empty list
// }
function renderEntityPicker(container, opts) {
    if (!container) return;
    const items = opts.items || [];
    const kind = opts.kind === 'character' ? 'character' : 'persona';
    const connected = opts.connectedIds ? new Set(opts.connectedIds.map(Number)) : null;
    const selectedId = opts.selectedId != null ? Number(opts.selectedId) : null;
    const emptyText = opts.emptyText || 'Nothing found';

    container.innerHTML = `
        <div class="entity-picker">
            <input type="text" class="entity-picker-search" autocomplete="off"
                   placeholder="Search ${kind === 'character' ? 'characters' : 'personas'}…">
            <div class="entity-picker-list"></div>
        </div>`;
    const input = container.querySelector('.entity-picker-search');
    const list = container.querySelector('.entity-picker-list');

    function ordered(query) {
        const q = (query || '').trim();
        if (!q) {
            if (!connected) return items.slice();
            return items.filter(i => connected.has(Number(i.id)))
                .concat(items.filter(i => !connected.has(Number(i.id))));
        }
        return items
            .map(item => ({
                item,
                score: _fuzzyScoreLayoutAware(item.name || '', q) * 0.7
                     + _fuzzyScoreLayoutAware(item.description || '', q) * 0.3
            }))
            .filter(x => x.score >= 0.35)
            .sort((a, b) => b.score - a.score)
            .map(x => x.item);
    }

    function draw(query) {
        const shown = ordered(query);
        if (!shown.length) {
            list.innerHTML = `<div class="empty-state-small">${escapeHtml(query && query.trim() ? 'Nothing found' : emptyText)}</div>`;
            return;
        }
        list.innerHTML = shown.map(item => {
            const id = Number(item.id);
            const isConnected = connected && connected.has(id);
            const isSelected = selectedId === id;
            return `
            <button type="button" class="entity-picker-card${isSelected ? ' selected' : ''}" data-id="${id}">
                <span class="entity-picker-avatar">${_entityAvatarHtml(kind, item)}</span>
                <span class="entity-picker-text">
                    <span class="entity-picker-name">${escapeHtml(item.name)}</span>
                    <span class="entity-picker-desc">${escapeHtml((item.description || '').slice(0, 80))}</span>
                </span>
                ${isSelected ? '<span class="entity-picker-badge">Current</span>'
                    : isConnected ? '<span class="entity-picker-badge">Connected</span>' : ''}
            </button>`;
        }).join('');
    }

    list.addEventListener('click', e => {
        const card = e.target.closest('.entity-picker-card');
        if (!card || !list.contains(card)) return;
        const item = items.find(i => Number(i.id) === Number(card.dataset.id));
        if (item && opts.onPick) opts.onPick(item);
    });
    input.addEventListener('input', () => draw(input.value));

    draw('');
}

// ── Generic picker modal (#entityPickerModal) ──────────────────────
// opts: renderEntityPicker opts + {title, text}. Modal closes before onPick runs.
function openEntityPickerModal(opts) {
    const modal = document.getElementById('entityPickerModal');
    const body = document.getElementById('entityPickerBody');
    if (!modal || !body) return;
    document.getElementById('entityPickerTitle').textContent = opts.title || '';
    document.getElementById('entityPickerText').textContent = opts.text || '';
    renderEntityPicker(body, Object.assign({}, opts, {
        onPick: item => {
            closeEntityPickerModal();
            if (opts.onPick) opts.onPick(item);
        }
    }));
    if (typeof _cancelPendingClose === 'function') _cancelPendingClose(modal);
    modal.classList.remove('closing');
    modal.classList.add('active');
    const search = body.querySelector('.entity-picker-search');
    if (search) search.focus();
}

function closeEntityPickerModal() {
    _closeModalAnimated(document.getElementById('entityPickerModal'));
}


// ── Connected cards (editors) ──────────────────────────────────────
// Same card look as the picker: avatar, name, start of description. The card
// is an "open" button plus a sibling "disconnect" button (never nested).
// opts: {kind, items, onOpen(item), onDisconnect(item)}
function renderConnectedCards(container, opts) {
    if (!container) return;
    const kind = opts.kind === 'character' ? 'character' : 'persona';
    const items = opts.items || [];
    container.innerHTML = `<div class="connected-cards">${items.map(item => {
        const name = escapeHtml(item.name);
        return `
        <div class="connected-card" data-id="${Number(item.id)}">
            <button type="button" class="connected-card-open" data-action="open" title="Open chats">
                <span class="entity-picker-avatar">${_entityAvatarHtml(kind, item)}</span>
                <span class="entity-picker-text">
                    <span class="entity-picker-name">${name}</span>
                    <span class="entity-picker-desc">${escapeHtml((item.description || '').slice(0, 80))}</span>
                </span>
            </button>
            <button type="button" class="connected-card-remove" data-action="disconnect"
                    title="Disconnect" aria-label="Disconnect ${name}">×</button>
        </div>`;
    }).join('')}</div>`;
    container.querySelector('.connected-cards').addEventListener('click', e => {
        const btn = e.target.closest('button[data-action]');
        const card = btn && btn.closest('.connected-card');
        if (!card) return;
        const item = items.find(i => Number(i.id) === Number(card.dataset.id));
        if (!item) return;
        if (btn.dataset.action === 'open' && opts.onOpen) opts.onOpen(item);
        else if (btn.dataset.action === 'disconnect' && opts.onDisconnect) opts.onDisconnect(item);
    });
}

// ── Unsaved-edit guard for the editors ─────────────────────────────
// A snapshot of all text fields (+ a freshly picked data: image) is taken
// whenever the form is loaded/reset/saved; the editor is "dirty" when the
// current state differs from it. Programmatic value changes don't matter —
// only the comparison does.
const _EDITOR_ROOTS = {
    character: { root: 'createView', image: () => characterImage },
    persona:   { root: 'createPersonaView', image: () => personaImage }
};
const _editorSnapshots = {};

function _editorState(kind) {
    const cfg = _EDITOR_ROOTS[kind];
    const root = document.getElementById(cfg.root);
    if (!root) return '';
    const values = Array.from(root.querySelectorAll('input:not([type=file]), textarea'))
        .map(el => (el.type === 'checkbox' || el.type === 'radio') ? String(el.checked) : el.value);
    const img = cfg.image();
    return JSON.stringify([values, typeof img === 'string' && img.startsWith('data:') ? img : null]);
}

function markEditorClean(kind) {
    _editorSnapshots[kind] = _editorState(kind);
}

function isEditorDirty(kind) {
    return kind in _editorSnapshots && _editorSnapshots[kind] !== _editorState(kind);
}

function _guardEditorLeave(kind, proceed) {
    if (isEditorDirty(kind)) {
        showConfirm('You have unsaved changes in this editor. Leave without saving them?', proceed);
    } else {
        proceed();
    }
}

// From an editor's connected card: open the character's chat list.
// kind 'character' (clicked a persona): offer to create a chat with it if none exists.
// kind 'persona' (clicked a character): just open that character's list.
function openChatListFromEditor(kind, characterId, personaId) {
    _guardEditorLeave(kind, () => openChatList(characterId, { offerPersonaId: personaId }));
}
