"use strict";

async function apiRequest(path, { method = "GET", data, ...options } = {}) {
  const response = await fetch(path, {
    method, ...options,
    ...(data !== undefined ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) } : {}),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && !["/api/login", "/api/session"].includes(path)) location.reload();
    throw new Error(result.error || "SweetBot server storage is unavailable.");
  }
  return result;
}

const appSession = apiRequest("/api/session").then((user) => {
  applyLanguage(user.language);
  document.dispatchEvent(new Event("sweetbot-language-change"));
  document.querySelector("#sign-in").hidden = true;
  document.querySelector("#sign-out").hidden = false;
  document.querySelector("#account-name").textContent = user.name;
  return user;
}).catch((error) => {
  setLocalized(document.querySelector("#sign-in-status"), error.message);
  document.querySelector("#sign-in").hidden = false;
  document.querySelector("main").hidden = true;
  document.querySelector(".sidebar nav").hidden = true;
  return null;
});

async function uploadDirect(file, type, signal) {
  const target = await apiRequest("/api/uploads", {
    method: "POST", data: { type, size: file.size }, signal,
  });
  const response = await fetch(target.url, {
    method: "PUT", headers: target.headers, body: file, signal, credentials: "omit", redirect: "error",
  }).catch((error) => {
    if (signal?.aborted) throw error;
    throw new Error("The upload failed. Please try again.");
  });
  if (!response.ok) throw new Error("The upload failed. Please try again.");
  return target.id;
}

document.querySelector("#sign-in-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    await apiRequest("/api/login", { method: "POST", data: { account: form.elements.account.value, password: form.elements.password.value } });
    location.reload();
  } catch (error) {
    setLocalized(document.querySelector("#sign-in-status"), error.message);
  } finally {
    form.elements.password.value = "";
    button.disabled = false;
  }
};

const registerForm = document.querySelector("#register-form");
const registerStatus = document.querySelector("#register-status");

function registrationError(message) {
  setLocalized(registerStatus, message);
  registerStatus.hidden = !message;
}

document.querySelector("#show-registration").onclick = () => {
  if (!registerForm.elements.timezone.value) {
    registerForm.elements.timezone.value = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  }
  document.querySelector("#sign-in").hidden = true;
  document.querySelector("#register").hidden = false;
  registerForm.elements.account.focus();
};

document.querySelector("#show-sign-in").onclick = () => {
  registerForm.reset();
  registrationError("");
  document.querySelector("#register").hidden = true;
  document.querySelector("#sign-in").hidden = false;
  document.querySelector("#sign-in-form [name=account]").focus();
};

registerForm.onsubmit = async (event) => {
  event.preventDefault();
  const { account, password, confirmation, timezone } = registerForm.elements;
  if (password.value !== confirmation.value) {
    registrationError("The passwords do not match.");
    confirmation.focus();
    return;
  }
  const button = registerForm.querySelector("button[type=submit]");
  const back = document.querySelector("#show-sign-in");
  button.disabled = back.disabled = true;
  registrationError("");
  try {
    await apiRequest("/api/register", {
      method: "POST",
      data: { account: account.value, password: password.value, timezone: timezone.value.trim(), language: activeLanguage() },
    });
    location.reload();
  } catch (error) {
    registrationError(error.message);
  } finally {
    button.disabled = back.disabled = false;
  }
};

document.querySelector("#sign-out").onclick = async () => {
  try {
    await apiRequest("/api/logout", { method: "POST" });
    location.reload();
  } catch (error) {
    notice(error.message, true);
  }
};

document.addEventListener("sweetbot-language-picked", async () => {
  if (await appSession) {
    try {
      await apiRequest("/api/language", { method: "POST", data: { language: activeLanguage() } });
    } catch (error) {
      notice(error.message, true);
    }
  }
});
