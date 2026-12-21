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
async function openChatList(characterId) {
    _chatListCharacterId = characterId;

    const characters = await fetchCharacters();
    const character = characters.find(c => c.id === characterId);
    const titleEl = document.getElementById('chatListTitle');
    if (titleEl) titleEl.textContent = character ? `${character.name} — chats` : 'Chats';

    switchView('chatList');
    await renderChatList();
}

let _chatListCache = [];

async function renderChatList() {
    const container = document.getElementById('chatListContainer');
    if (!container || !_chatListCharacterId) return;

    container.innerHTML = '<div class="grid-full-center"><div class="loader-spinner"></div></div>';
    try {
        const chats = await fetchCharacterChats(_chatListCharacterId);
        _chatListCache = chats;
        if (!chats.length) {
            container.innerHTML = '<div class="empty-state">No chats yet — start one</div>';
            return;
        }
        const characterId = Number(_chatListCharacterId);
        container.innerHTML = chats.map(chat => {
            const id = Number(chat.id);
            return `
            <div class="chat-list-item" data-chat-id="${id}" onclick="loadCharacter(${characterId}, 'chat', ${id})">
                <div class="chat-list-item-main">
                    <div class="chat-list-item-title">${escapeHtml(chat.title || 'Untitled chat')}</div>
                    <div class="chat-list-item-sub">with ${escapeHtml(chat.persona_name)}</div>
                </div>
                <div class="chat-list-item-actions">
                    <button class="action-btn" title="Rename" onclick="event.stopPropagation(); startRenameChat(${id})">
                        <img src="/static/icons/edit.svg" alt="rename">
                    </button>
                    <button class="action-btn" title="Change persona" onclick="event.stopPropagation(); openChangeChatPersona(${id})">
                        <img src="/static/icons/personas.svg" alt="change persona">
                    </button>
                    <button class="action-btn delete-btn" title="Delete" onclick="event.stopPropagation(); deleteChat(${id})">
                        <img src="/static/icons/trash.svg" alt="delete">
                    </button>
                </div>
            </div>`;
        }).join('');
    } catch (e) {
        console.error('Error loading chat list:', e);
        container.innerHTML = '<div class="empty-state">Failed to load chats</div>';
    }
}

// ── Rename (inline) ─────────────────────────────────────────────────
function startRenameChat(chatId) {
    const row = document.querySelector(`#chatListContainer .chat-list-item[data-chat-id="${Number(chatId)}"]`);
    const titleEl = row && row.querySelector('.chat-list-item-title');
    if (!titleEl || titleEl.querySelector('input')) return;
    const chat = _chatListCache.find(c => Number(c.id) === Number(chatId));
    const original = (chat && chat.title) || '';

    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'chat-list-rename-input';
    input.value = original;
    input.maxLength = 200;
    titleEl.textContent = '';
    titleEl.appendChild(input);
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
    input.addEventListener('click', e => e.stopPropagation());
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
}

// ── Change persona of an existing chat ─────────────────────────────
async function openChangeChatPersona(chatId) {
    const chat = _chatListCache.find(c => Number(c.id) === Number(chatId));
    if (!chat) return;
    try {
        const [personas, connected] = await Promise.all([
            fetchPersonas(),
            fetchCharacterPersonas(_chatListCharacterId)
        ]);
        openEntityPickerModal({
            kind: 'persona',
            title: 'Change persona',
            text: 'Pick the persona this chat should use:',
            items: personas,
            connectedIds: connected.map(p => p.id),
            selectedId: chat.persona_id,
            emptyText: 'No personas yet',
            onPick: persona => {
                if (Number(persona.id) === Number(chat.persona_id)) return;
                fetch(`${BASE_URL}/chat/${Number(chatId)}/persona`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ persona_id: persona.id })
                }).then(r => r.json()).then(data => {
                    if (data.success) {
                        if (currentChatId === Number(chatId)) currentPersona = persona;
                        renderChatList();
                    } else {
                        showCustomAlert('Could not change persona: ' + (data.error || 'unknown error'));
                    }
                }).catch(e => showCustomAlert('Error: ' + e));
            }
        });
    } catch (e) {
        showCustomAlert('Error: ' + e);
    }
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
        const r = await fetch(`${BASE_URL}/create_chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ character_id: characterId, persona_id: persona.id, title: 'New chat' })
        });
        const data = await r.json();
        closeNewChatPicker();
        if (data.success) {
            loadCharacter(characterId, 'chat', data.chat_id);
        } else {
            showCustomAlert('Could not create chat: ' + (data.error || 'unknown error'));
        }
    } catch (e) {
        showCustomAlert('Error: ' + e);
    }
}
