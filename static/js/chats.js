// static/js/chats.js
// Список чатов персонажа + создание нового чата (выбор персоны).
// Новый файл — этой сущности не было в старой архитектуре (один чат на
// персонажа, без промежуточного экрана).

let _chatListCharacterId = null;

async function fetchCharacterChats(characterId) {
    const r = await fetch(`${BASE_URL}/character/${characterId}/chats`);
    return r.json();
}

// Вызывается вместо прямого loadCharacter() при клике на карточку
// персонажа в списке — теперь ведёт на список чатов, не сразу в чат.
// opts.offerPersonaId: если ни один чат не использует эту персону —
// сверху показывается предложение создать такой чат.
let _chatListOfferPersonaId = null;

async function openChatList(characterId, opts) {
    _chatListCharacterId = characterId;
    _chatListOfferPersonaId = opts && opts.offerPersonaId != null ? Number(opts.offerPersonaId) : null;
    switchView('chatList');
    await renderChatList();
}

let _chatListCache = [];

function _formatChatDate(value) {
    if (!value) return '';
    // SQLite datetime('now') is UTC "YYYY-MM-DD HH:MM:SS"
    const d = new Date(String(value).replace(' ', 'T') + 'Z');
    if (isNaN(d.getTime())) return '';
    return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

function _plural(n, one, many) {
    return `${n} ${n === 1 ? one : many}`;
}

function _renderChatListOffer(chats, personas) {
    const offer = document.getElementById('chatListOffer');
    if (!offer) return;
    const pid = _chatListOfferPersonaId;
    const persona = pid != null ? personas.find(p => Number(p.id) === pid) : null;
    if (!persona || chats.some(c => Number(c.persona_id) === pid)) {
        offer.classList.add('hidden');
        offer.innerHTML = '';
        return;
    }
    offer.innerHTML = `
        <span class="chat-list-offer-text">No chat with <strong>${escapeHtml(persona.name)}</strong> yet.</span>
        <button type="button" class="chat-list-new-btn" onclick="createChatForPersona(${Number(_chatListCharacterId)}, ${pid})">Create chat</button>`;
    offer.classList.remove('hidden');
}

async function renderChatList() {
    const container = document.getElementById('chatListContainer');
    if (!container || !_chatListCharacterId) return;

    container.innerHTML = '<div class="grid-full-center"><div class="loader-spinner"></div></div>';
    try {
        const characterId = Number(_chatListCharacterId);
        const [chats, characters, personas, connected] = await Promise.all([
            fetchCharacterChats(characterId),
            fetchCharacters(),
            fetchPersonas(),
            fetchCharacterPersonas(characterId)
        ]);
        _chatListCache = chats;

        const character = characters.find(c => Number(c.id) === characterId);
        const titleEl = document.getElementById('chatListTitle');
        if (titleEl) titleEl.textContent = character ? character.name : 'Chats';
        const avatarEl = document.getElementById('chatListAvatar');
        if (avatarEl) avatarEl.innerHTML = character ? characterAvatarImg(character) : '';
        const statsEl = document.getElementById('chatListStats');
        if (statsEl) {
            statsEl.textContent =
                `${_plural(chats.length, 'chat', 'chats')} · ${connected.length} ${connected.length === 1 ? 'persona' : 'personas'} connected`;
        }
        _renderChatListOffer(chats, personas);

        if (!chats.length) {
            container.innerHTML = '<div class="empty-state">No chats yet — start one</div>';
            return;
        }
        const personaById = new Map(personas.map(p => [Number(p.id), p]));
        container.innerHTML = chats.map((chat, index) => {
            const id = Number(chat.id);
            const title = chat.title || 'Untitled chat';
            const persona = personaById.get(Number(chat.persona_id));
            const count = Number(chat.message_count) || 0;
            const last = chat.last_message
                ? `<span class="chat-list-item-last">${escapeHtml(chat.last_message)}</span>`
                : '<span class="chat-list-item-last empty">No messages yet</span>';
            const meta = [`as ${chat.persona_name}`, _plural(count, 'message', 'messages'), _formatChatDate(chat.updated_at)]
                .filter(Boolean).join(' · ');
            return `
            <div class="chat-list-item${index === 0 ? ' latest' : ''}" data-chat-id="${id}">
                <button type="button" class="chat-list-open" onclick="loadCharacter(${characterId}, 'chat', ${id})">
                    <span class="chat-list-item-avatar">${persona ? personaAvatarImg(persona) : ''}</span>
                    <span class="chat-list-item-main">
                        <span class="chat-list-item-titlerow">
                            <span class="chat-list-item-title">${escapeHtml(title)}</span>
                            ${index === 0 ? '<span class="chat-list-pill">last opened</span>' : ''}
                        </span>
                        ${last}
                        <span class="chat-list-item-meta">${escapeHtml(meta)}</span>
                    </span>
                </button>
                <span class="chat-list-item-actions">
                    <button type="button" class="chat-list-action" title="Rename" aria-label="Rename chat ${escapeHtml(title)}" onclick="startRenameChat(${id})">
                        <img src="/static/icons/edit.svg" alt="">
                    </button>
                    <button type="button" class="chat-list-action danger" title="Delete" aria-label="Delete chat ${escapeHtml(title)}" onclick="deleteChat(${id})">
                        <img src="/static/icons/trash.svg" alt="">
                    </button>
                </span>
            </div>`;
        }).join('');
    } catch (e) {
        console.error('Error loading chat list:', e);
        container.innerHTML = '<div class="empty-state">Failed to load chats</div>';
    }
}

// ── Rename (inline) ─────────────────────────────────────────────────
// The open button is hidden and replaced by an input next to the actions —
// an input must not live inside a button.
function startRenameChat(chatId) {
    const row = document.querySelector(`#chatListContainer .chat-list-item[data-chat-id="${Number(chatId)}"]`);
    const openBtn = row && row.querySelector('.chat-list-open');
    if (!openBtn || row.querySelector('.chat-list-rename')) return;
    const chat = _chatListCache.find(c => Number(c.id) === Number(chatId));
    const original = (chat && chat.title) || '';

    const wrap = document.createElement('div');
    wrap.className = 'chat-list-rename';
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'chat-list-rename-input';
    input.setAttribute('aria-label', 'Chat title');
    input.value = original;
    input.maxLength = 200;
    wrap.appendChild(input);
    openBtn.hidden = true;
    row.insertBefore(wrap, openBtn);
    input.focus();
    input.select();

    let finished = false;
    const finish = save => {
        if (finished) return;
        finished = true;
        const title = input.value.trim();
        if (!save || !title || title === original) {
            renderChatList();
            return;
        }
        fetch(`${BASE_URL}/rename_chat/${Number(chatId)}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title })
        }).then(r => r.json()).then(data => {
            if (!data.success) showCustomAlert('Rename error: ' + (data.error || 'unknown error'));
            renderChatList();
        }).catch(e => { showCustomAlert('Error: ' + e); renderChatList(); });
    };
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
}

function deleteChat(chatId) {
    showConfirm('Delete this chat and its entire history?', () => {
        fetch(`${BASE_URL}/delete_chat/${chatId}`, { method: 'DELETE' })
            .then(r => r.json())
            .then(data => {
                if (data.success) {
                    if (currentChatId === chatId) {
                        currentChatId = null;
                        chatHistory = [];
                    }
                    renderChatList();
                } else {
                    showCustomAlert('Delete error');
                }
            }).catch(e => showCustomAlert('Error: ' + e));
    });
}

// ── New chat: persona picker modal ──────────────────────────────────
// Lists ALL personas, connected ones first. Picking an unconnected persona
// connects it to the character, then creates the chat. A new persona can be
// created inline from the modal.

async function openNewChatPicker() {
    if (!_chatListCharacterId) return;
    const modal = document.getElementById('newChatPersonaModal');
    const list = document.getElementById('newChatPersonaList');
    if (!modal || !list) return;

    const form = document.getElementById('newChatPersonaForm');
    if (form) form.classList.add('hidden');

    list.innerHTML = '<div class="loader-spinner"></div>';
    if (typeof _cancelPendingClose === 'function') _cancelPendingClose(modal);
    modal.classList.remove('closing');
    modal.classList.add('active');
    await renderNewChatPersonaList();
}

async function renderNewChatPersonaList() {
    const list = document.getElementById('newChatPersonaList');
    if (!list || !_chatListCharacterId) return;
    try {
        const [personas, connected] = await Promise.all([
            fetchPersonas(),
            fetchCharacterPersonas(_chatListCharacterId)
        ]);
        const connectedIds = connected.map(p => p.id);
        renderEntityPicker(list, {
            kind: 'persona',
            items: personas,
            connectedIds,
            emptyText: 'No personas yet — create one above',
            onPick: persona => pickPersonaForNewChat(persona, connectedIds.includes(persona.id))
        });
    } catch (e) {
        list.innerHTML = '<div class="empty-state-small">Failed to load personas</div>';
    }
}

function toggleNewChatPersonaForm() {
    const form = document.getElementById('newChatPersonaForm');
    if (!form) return;
    form.classList.toggle('hidden');
    if (!form.classList.contains('hidden')) {
        const name = document.getElementById('newChatPersonaName');
        if (name) name.focus();
    }
}

function createPersonaFromChatPicker() {
    const nameEl = document.getElementById('newChatPersonaName');
    const descEl = document.getElementById('newChatPersonaDesc');
    const name = nameEl.value.trim();
    if (!name) { showCustomAlert('Enter the persona name'); return; }
    fetch(`${BASE_URL}/save_persona`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, description: descEl.value.trim() })
    }).then(r => r.json()).then(data => {
        if (!data.success) {
            showCustomAlert('Could not create persona: ' + (data.error || 'unknown error'));
            return;
        }
        nameEl.value = '';
        descEl.value = '';
        document.getElementById('newChatPersonaForm').classList.add('hidden');
        if (typeof loadPersonaList === 'function') loadPersonaList();
        renderNewChatPersonaList();
    }).catch(e => showCustomAlert('Error: ' + e));
}

function closeNewChatPicker() {
    _closeModalAnimated(document.getElementById('newChatPersonaModal'));
}

async function pickPersonaForNewChat(persona, alreadyConnected) {
    if (!_chatListCharacterId) return;
    const characterId = _chatListCharacterId;
    try {
        if (!alreadyConnected) {
            const conn = await connectPersonaToCharacter(persona.id, characterId);
            if (!conn.success) {
                showCustomAlert('Could not connect persona: ' + (conn.error || 'unknown error'));
                return;
            }
        }
        closeNewChatPicker();
        await createChatForPersona(characterId, persona.id);
    } catch (e) {
        showCustomAlert('Error: ' + e);
    }
}

async function createChatForPersona(characterId, personaId) {
    try {
        const r = await fetch(`${BASE_URL}/create_chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ character_id: characterId, persona_id: personaId, title: 'New chat' })
        });
        const data = await r.json();
        if (data.success) {
            loadCharacter(characterId, 'chat', data.chat_id);
        } else {
            showCustomAlert('Could not create chat: ' + (data.error || 'unknown error'));
        }
    } catch (e) {
        showCustomAlert('Error: ' + e);
    }
}
