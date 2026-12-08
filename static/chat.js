"use strict";

const chat = { messages: [], photo: null, request: null };
const chatInput = $("chat-message");
const chatSend = $("chat-send");
const chatStatus = $("chat-status");
const chatMessages = $("chat-messages");

function setChatStatus(message, failed = false) {
  setLocalized(chatStatus, message);
  chatStatus.classList.toggle("form-error", failed);
}

function renderChatControls() {
  const photo = chat.photo;
  $("new-chat").disabled = !chat.messages.length && !photo && !chatInput.value;
  $("chat-attachment").hidden = !photo?.upload;
  if (photo?.upload) {
    if ($("chat-preview").src !== photo.url) $("chat-preview").src = photo.url;
  } else {
    $("chat-preview").removeAttribute("src");
  }
  chatSend.disabled = Boolean(chat.request || (photo && !photo.upload)) ||
    (!chatInput.value.trim() && !photo?.upload);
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
    if (message.photo) {
      const photo = make("img", "chat-photo");
      photo.src = message.photo.url;
      photo.alt = t("Selected meal photo");
      card.append(photo);
      const save = make("button", "text-button", t("Save photo to Meals"));
      save.type = "button";
      save.onclick = () => openSuggestedMeal(message.photo.file, message.photo.capturedAt, message.items);
      card.append(save);
    }
    return card;
  });
  $("chat-empty").hidden = Boolean(items.length);
  chatMessages.replaceChildren($("chat-empty"), ...items);
  if (scroll) chatMessages.scrollTop = chatMessages.scrollHeight;
  renderChatControls();
}

function discardChatPhoto() {
  if (chat.photo) URL.revokeObjectURL(chat.photo.url);
  chat.photo = null;
}

async function chooseChatPhoto(input) {
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  discardChatPhoto();
  const photo = { file, url: URL.createObjectURL(file) };
  chat.photo = photo;
  setChatStatus("Opening photo…");
  renderChatControls();
  try {
    const prepared = await prepareAgentPhoto(file, photo.url);
    if (chat.photo !== photo) return;
    Object.assign(photo, prepared);
    setChatStatus("Photo attached");
  } catch (error) {
    if (chat.photo !== photo) return;
    discardChatPhoto();
    setChatStatus(error.message, true);
  }
  renderChatControls();
}

function encodeChatPhoto(photo) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(photo.upload);
  });
}

$("chat-form").onsubmit = async (event) => {
  event.preventDefault();
  if (chatSend.disabled) return;
  const request = new AbortController();
  chat.request = request;
  const history = chat.messages.map(({ role, text, photo }) => ({
    role, content: text || (photo ? "[Food photo shared]" : ""),
  })).filter(({ content }) => content).slice(-12);
  const message = { role: "user", text: chatInput.value.trim(), photo: chat.photo };
  chat.messages.push(message);
  chat.photo = null;
  chatInput.value = "";
  renderChat(true);
  setChatStatus("Waiting for SweetBot…");
  const timeout = setTimeout(() => request.abort(), 55000);
  try {
    const body = { text: message.text, history };
    if (message.photo) body.image = await encodeChatPhoto(message.photo);
    if (chat.request !== request) return;
    const response = await fetch("/api/agent/chat", {
      method: "POST", signal: request.signal,
      headers: { "Content-Type": "application/json", "X-SweetBot-Language": activeLanguage() },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => null);
    if (chat.request !== request) return;
    if (!response.ok) {
      setChatStatus(result?.error || "The chat service couldn’t respond. Check the SweetBot server.", true);
      return;
    }
    if (!result?.reply) {
      setChatStatus("OpenAI returned an unreadable response.", true);
      return;
    }
    message.items = result.items;
    chat.messages.push({ role: "assistant", text: result.reply });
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
for (const id of ["chat-photo", "chat-camera"]) $(id).onchange = () => chooseChatPhoto($(id));
$("chat-remove-photo").onclick = () => {
  discardChatPhoto();
  setChatStatus("");
  renderChatControls();
};
$("chat-save-draft").onclick = () => {
  if (chat.photo?.upload) openSuggestedMeal(chat.photo.file, chat.photo.capturedAt);
};
$("new-chat").onclick = () => {
  if (!window.confirm(t("Start a new chat and clear this conversation?"))) return;
  chat.request?.abort();
  chat.request = null;
  for (const message of chat.messages) {
    if (message.photo) URL.revokeObjectURL(message.photo.url);
  }
  chat.messages = [];
  discardChatPhoto();
  chatInput.value = "";
  setChatStatus("");
  renderChat();
  chatInput.focus();
};
document.addEventListener("sweetbot-language-change", () => renderChat());
renderChatControls();
