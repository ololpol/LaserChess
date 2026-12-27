"use strict";

/*
 * Who is logged in, and the log in / create account form in the top bar.
 * Other scripts read Account.name() once Account.ready has settled, and send
 * Account.headers() with their requests.
 *
 * Each tab has its own login, so two tabs can play each other as two accounts.
 * The token is kept in sessionStorage, which survives reloads but is not shared
 * between tabs. A new tab starts with the latest login in this browser
 * (localStorage) and keeps it even if another tab logs in as someone else later.
 */
const Account = (() => {
  const KEY = "laserchess-login";
  let current = null;

  function storage(kind) {
    try {
      return window[kind]; // may be unavailable, e.g. with storage blocked
    } catch {
      return null;
    }
  }
  const tab = storage("sessionStorage");
  const browser = storage("localStorage");
  let token = tab?.getItem(KEY) || null;

  function remember(value) {
    token = value;
    if (value) {
      tab?.setItem(KEY, value);
      browser?.setItem(KEY, value);
      return;
    }
    const mine = tab?.getItem(KEY);
    tab?.removeItem(KEY);
    // Other tabs keep their logins; new tabs just stop picking up this one.
    if (mine && browser?.getItem(KEY) === mine) browser.removeItem(KEY);
  }

  const headers = (value = token) => (value ? { Authorization: `Bearer ${value}` } : {});

  async function call(path, body, login = token) {
    let response;
    try {
      response = await fetch(path, {
        method: body ? "POST" : "GET",
        headers: { "Content-Type": "application/json", ...headers(login) },
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new Error("Cannot reach the game server.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `Request failed (${response.status}).`);
    return payload;
  }

  /** Who this tab is logged in as. A new tab gets its own login from the browser's latest one. */
  async function start() {
    if (token) {
      const data = await call("/account");
      if (!data.account) remember(null); // expired
      return data.account;
    }
    const latest = browser?.getItem(KEY);
    if (!latest) return null;
    try {
      const reply = await call("/account/new-tab", {}, latest);
      token = reply.token;
      tab?.setItem(KEY, token); // this tab's own, so logging out here leaves the other tabs logged in
      return reply.account;
    } catch {
      if (browser.getItem(KEY) === latest) browser.removeItem(KEY); // that login has ended
      return null;
    }
  }

  // A server started before accounts existed answers 404: carry on logged out.
  const ready = start().then((account) => { current = account; }, () => {});

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function buildDialog() {
    const dialog = element("dialog", "new-game-dialog account-dialog");
    dialog.setAttribute("aria-labelledby", "account-title");
    const form = element("form");
    form.method = "dialog";
    const heading = element("div", "dialog-heading");
    const titles = element("div");
    const eyebrow = element("div", "eyebrow", "PLAYER ACCOUNT");
    const title = element("h2", "", "Log in");
    title.id = "account-title";
    titles.append(eyebrow, title);
    const close = element("button", "icon-button", "✕");
    close.type = "button";
    close.setAttribute("aria-label", "Close");
    close.addEventListener("click", () => dialog.close());
    heading.append(titles, close);

    const field = (label, type, autocomplete) => {
      const wrapper = element("label", "field account-field");
      const input = element("input");
      input.type = type;
      input.required = true;
      input.autocomplete = autocomplete;
      input.spellcheck = false;
      wrapper.append(element("span", "panel-label", label), input);
      return [wrapper, input];
    };
    const [nameField, name] = field("NAME", "text", "username");
    name.pattern = "[A-Za-z0-9_\\-]{3,30}";
    name.title = "3 to 30 letters, digits, - or _";
    const [passwordField, password] = field("PASSWORD", "password", "current-password");
    password.minLength = 8;
    const note = element("p", "muted", "Games you play as your account against engines or other players count on the leaderboard.");
    const error = element("p", "dialog-error");
    error.setAttribute("role", "alert");
    error.hidden = true;

    const actions = element("div", "dialog-actions");
    const register = element("button", "button button-outline", "Create account");
    register.type = "button";
    const login = element("button", "button button-primary", "Log in");
    login.type = "submit";
    actions.append(register, login);
    form.append(heading, nameField, passwordField, note, error, actions);
    dialog.append(form);

    async function submit(action) {
      if (!form.reportValidity()) return;
      error.hidden = true;
      login.disabled = register.disabled = true;
      try {
        const reply = await call(`/account/${action}`, { name: name.value.trim(), password: password.value });
        const previous = token;
        remember(reply.token);
        // Switching accounts: end this tab's previous login.
        if (previous) await call("/account/logout", {}, previous).catch(() => {});
        // Every page shows who may do what, so start afresh as the new account.
        window.location.reload();
      } catch (failure) {
        error.textContent = failure.message;
        error.hidden = false;
        login.disabled = register.disabled = false;
      }
    }
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      submit("login");
    });
    register.addEventListener("click", () => {
      password.autocomplete = "new-password";
      submit("register");
    });
    document.body.append(dialog);
    return { dialog, name, password };
  }

  function loginButton(text) {
    const open = element("button", "button button-outline", text);
    open.type = "button";
    let parts = null;
    open.addEventListener("click", () => {
      parts ??= buildDialog();
      parts.dialog.showModal();
      parts.name.focus();
    });
    return open;
  }

  function renderBar(bar) {
    if (current) {
      const who = element("span", "account-name", current.name);
      who.title = "Logged in in this tab. Other tabs can log in as other accounts.";
      const logout = element("button", "button button-outline", "Log out");
      logout.type = "button";
      logout.addEventListener("click", async () => {
        await call("/account/logout", {}).catch(() => {});
        remember(null);
        window.location.reload();
      });
      const change = loginButton("Switch");
      change.title = "Log in as another account in this tab";
      bar.replaceChildren(who, change, logout);
      return;
    }
    bar.replaceChildren(loginButton("Log in"));
  }

  ready.then(() => {
    const topbar = document.querySelector(".topbar");
    if (!topbar) return;
    const bar = element("div", "account-bar");
    topbar.append(bar);
    renderBar(bar);
  });

  return {
    ready,
    /** Headers that identify this tab's login, to add to requests. */
    headers,
    /** The logged-in account's name, or null. */
    name: () => current?.name ?? null,
    /** Whether `name` is the logged-in account; names ignore capitals. */
    isMe: (name) => Boolean(name && current && name.toLowerCase() === current.name.toLowerCase()),
  };
})();
