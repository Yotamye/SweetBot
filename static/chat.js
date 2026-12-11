"use strict";

const chat = { messages: [], photos: [], pendingPhotos: null, request: null, id: null, threads: [] };
const chatInput = $("chat-message");
const chatSend = $("chat-send");
const chatStatus = $("chat-status");
const chatMessages = $("chat-messages");
const threadPicker = $("chat-threads");

function setChatStatus(message, failed = false) {
  setLocalized(chatStatus, message);
  chatStatus.classList.toggle("form-error", failed);
}

function renderChatControls() {
  $("new-chat").disabled = Boolean(chat.request || chat.pendingPhotos);
  threadPicker.disabled = Boolean(chat.request || chat.pendingPhotos || !chat.threads.length);
  $("chat-attachment").hidden = !chat.photos.length;
  $("chat-save-draft").disabled = Boolean(chat.pendingPhotos);
  setLocalized($("chat-save-draft"), chat.photos.length > 1 ? "Save first photo to Meals" : "Save photo to Meals");
  for (const id of ["chat-photo", "chat-camera"]) $(id).disabled = Boolean(chat.pendingPhotos);
  chatSend.disabled = Boolean(chat.request || chat.pendingPhotos) ||
    (!chatInput.value.trim() && !chat.photos.length);
}

function renderChatPreviews() {
  const previews = $("chat-previews");
  previews.replaceChildren(...chat.photos.map((photo, index) => {
    const item = make("li", "agent-preview");
    const remove = make("button", "text-button", t("Remove"));
    remove.type = "button";
    remove.setAttribute("aria-label", t("Remove meal photo {number}", { number: index + 1 }));
    remove.onclick = () => {
      URL.revokeObjectURL(photo.url);
      chat.photos.splice(index, 1);
      if (!chat.pendingPhotos) setChatStatus("");
      renderChatPreviews();
      renderChatControls();
      (previews.querySelectorAll("button")[index] || previews.lastElementChild?.querySelector("button") || $("chat-photo")).focus();
    };
    item.append(chatPhotoPreview(photo, index), remove);
    return item;
  }));
}

function chatPhotoPreview(photo, index) {
  const image = make("img", "chat-photo");
  image.src = photo.url;
  image.alt = t("Meal photo {number}", { number: index + 1 });
  return image;
}

async function saveChatMeal(photo, items) {
  try {
    if (photo.file) {
      openSuggestedMeal(photo.file, photo.capturedAt, items);
      return;
    }
    const response = await fetch(photo.url);
    if (!response.ok) throw new Error();
    openSuggestedMeal(await response.blob(), photo.capturedAt, items);
  } catch {
    setChatStatus("SweetBot server storage is unavailable.", true);
  }
}

function renderChatThreads() {
  threadPicker.replaceChildren(...chat.threads.map(({ id, title }) => {
    const option = make("option", "", title || t("Untitled conversation"));
    option.value = id;
    return option;
  }));
  if (chat.id) threadPicker.value = chat.id;
}

async function loadChat(id = "") {
  const data = await apiRequest("/api/conversations" + (id ? "/" + id : ""));
  applyConversation(data);
}

function applyConversation({ id, messages, threads }) {
  for (const message of chat.messages) {
    for (const photo of message.photos || []) if (photo.file) URL.revokeObjectURL(photo.url);
  }
  chat.id = id;
  chat.messages = messages;
  chat.threads = threads;
  renderChatThreads();
  renderChat(true);
}

function renderChat(scroll = false) {
  const items = chat.messages.map((message) => {
    const card = make("article", `chat-message ${message.role}`);
    card.append(make("strong", "", message.role === "user" ? t("You") : "SweetBot"));
    if (message.text) {
      const text = make("p", "chat-text", message.text);
      text.dir = "auto";
      card.append(text);
    }
    if (message.photos?.length) {
      const previews = make("div", "chat-photo-grid");
      previews.append(...message.photos.map(chatPhotoPreview));
      card.append(previews);
      const save = make("button", "text-button", t(message.photos.length > 1
        ? "Save first photo to Meals" : "Save photo to Meals"));
      save.type = "button";
      save.onclick = () => saveChatMeal(message.photos[0], message.items);
      card.append(save);
    }
    return card;
  });
  $("chat-empty").hidden = Boolean(items.length);
  chatMessages.replaceChildren($("chat-empty"), ...items);
  if (scroll) chatMessages.scrollTop = chatMessages.scrollHeight;
  renderChatPreviews();
  renderChatControls();
}

async function chooseChatPhotos(input) {
  const files = [...input.files];
  input.value = "";
  if (!files.length || chat.pendingPhotos) return;
  if (chat.photos.length + files.length > MAX_MEAL_PHOTOS) {
    setChatStatus("You can attach up to 5 photos per message.", true);
    return;
  }
  const pending = prepareMealPhotos(files);
  chat.pendingPhotos = pending;
  setChatStatus("Opening photos…");
  renderChatControls();
  try {
    const photos = await pending;
    if (chat.pendingPhotos !== pending) {
      for (const photo of photos) URL.revokeObjectURL(photo.url);
      return;
    }
    chat.photos.push(...photos);
    renderChatPreviews();
    setChatStatus(() => t("{count} of 5 photos added.", { count: chat.photos.length }));
  } catch (error) {
    if (chat.pendingPhotos === pending) setChatStatus(error.message, true);
  } finally {
    if (chat.pendingPhotos === pending) {
      chat.pendingPhotos = null;
      renderChatControls();
    }
  }
}

$("chat-form").onsubmit = async (event) => {
  event.preventDefault();
  if (chatSend.disabled) return;
  const request = new AbortController();
  chat.request = request;
  const message = { role: "user", text: chatInput.value.trim(), photos: chat.photos };
  chat.messages.push(message);
  chat.photos = [];
  chatInput.value = "";
  renderChat(true);
  setChatStatus("Waiting for SweetBot…");
  const timeout = setTimeout(() => request.abort(), 55000);
  try {
    const body = { text: message.text, conversation: chat.id };
    if (message.photos.length) body.images = await Promise.all(message.photos.map(({ upload }) => encodeMealPhoto(upload)));
    if (chat.request !== request) return;
    const response = await fetch("/api/agent/chat", {
      method: "POST", signal: request.signal,
      headers: { "Content-Type": "application/json", "X-SweetBot-Language": activeLanguage() },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => null);
    if (chat.request !== request) return;
    if (!response.ok) {
      if (result?.conversation) await loadChat(result.conversation);
      setChatStatus(result?.error || "The chat service couldn’t respond. Check the SweetBot server.", true);
      return;
    }
    if (!result?.reply) {
      setChatStatus("OpenAI returned an unreadable response.", true);
      return;
    }
    await loadChat(result.conversation);
    const saved = chat.messages.at(-2);
    if (saved?.role === "user") saved.items = result.items;
    setChatStatus("");
    renderChat(true);
  } catch {
    if (chat.request === request) {
      setChatStatus(request.signal.aborted ? "The browser stopped waiting for the chat reply."
        : "The chat service couldn’t respond. Check the SweetBot server.", true);
    }
  } finally {
    clearTimeout(timeout);
    if (chat.request === request) {
      chat.request = null;
      renderChatControls();
    }
  }
};

chatInput.addEventListener("input", renderChatControls);
for (const id of ["chat-photo", "chat-camera"]) $(id).onchange = () => chooseChatPhotos($(id));
$("chat-save-draft").onclick = () => {
  if (chat.photos.length) saveChatMeal(chat.photos[0]);
};
$("new-chat").onclick = async () => {
  try {
    const data = await apiRequest("/api/conversations", { method: "POST", data: {} });
    for (const photo of chat.photos) URL.revokeObjectURL(photo.url);
    chat.photos = [];
    chatInput.value = "";
    setChatStatus("");
    applyConversation(data);
    chatInput.focus();
  } catch (error) {
    setChatStatus(error.message, true);
  }
};

threadPicker.onchange = async () => {
  try {
    await loadChat(threadPicker.value);
  } catch (error) {
    renderChatThreads();
    setChatStatus(error.message, true);
  }
};
document.addEventListener("sweetbot-language-change", () => { renderChatThreads(); renderChat(); });
appSession.then((user) => user && loadChat()).catch((error) => setChatStatus(error.message, true));
renderChatControls();
