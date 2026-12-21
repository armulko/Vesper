// static/js/entityPicker.js
// Searchable card list with avatars for picking a persona or a character.
// One component, used by: new-chat modal, change-chat-persona modal,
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
