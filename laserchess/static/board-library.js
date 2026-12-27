"use strict";

/* The editor's dialogs for saving and deleting named boards. */
const BoardLibrary = (() => {
  const MAX_NAME = 48;

  /** "My Board #2" becomes "my-board-2", the form the server accepts. */
  function toName(text) {
    return text
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+/, "")
      .slice(0, MAX_NAME)
      .replace(/-+$/, "");
  }

  function create({ request, onSaved, onDeleted }) {
    const byId = (id) => document.querySelector(`#${id}`);
    const dialog = byId("save-dialog");
    const form = byId("save-form");
    const nameInput = byId("save-name");
    const preview = byId("save-name-preview");
    const description = byId("save-description");
    const errorText = byId("save-error");
    const confirm = byId("save-confirm");

    let board = null; // what is being saved: {setup, source, revision}
    let conflict = null; // {name, revision} of a board the user has been asked about replacing
    let attempt = 0;

    function showError(message) {
      errorText.textContent = message;
      errorText.hidden = !message;
    }

    function renderName() {
      const name = toName(nameInput.value);
      if (conflict?.name !== name) {
        conflict = null;
        showError("");
      }
      let label = "Save board";
      if (conflict) label = "Replace it";
      else if (board.revision && name === board.source) label = "Save changes";
      confirm.textContent = label;
      confirm.disabled = !name;
      preview.textContent = name ? `Saved as "${name}"` : "Use letters or digits.";
    }

    /** `saved` is the saved board being edited, if there is one. */
    function open({ setup, source, saved, revision }) {
      attempt += 1;
      board = { setup, source, revision: saved ? revision : undefined };
      conflict = null;
      nameInput.value = saved ? source : source ? toName(`${source}-variant`) : "";
      description.value = saved ? saved.description : "";
      showError("");
      renderName();
      dialog.showModal();
      nameInput.focus();
    }

    async function submit(event) {
      event.preventDefault();
      const ticket = attempt;
      const saving = board;
      const name = toName(nameInput.value);
      if (!name) return;
      let replace;
      if (conflict?.name === name) replace = conflict.revision;
      else if (name === saving.source) replace = saving.revision;
      confirm.disabled = true;
      showError("");
      try {
        const saved = await request("/setups", { name, description: description.value, setup: saving.setup, replace });
        if (ticket === attempt) dialog.close();
        onSaved(saved, saving.source);
      } catch (error) {
        if (ticket !== attempt) return;
        if (error.status === 409) {
          conflict = { name, revision: error.payload.revision };
          showError(name === saving.source && replace
            ? `"${name}" was changed elsewhere after you opened it. Replace that version with yours?`
            : `You already have a board called "${name}". Replace it?`);
          confirm.textContent = "Replace it";
        } else {
          showError(error.message);
        }
      } finally {
        if (ticket === attempt) confirm.disabled = false;
      }
    }

    async function remove(name, revision) {
      if (!window.confirm(`Delete the saved board "${name}"? The pieces stay in the editor until you load another board.`)) return;
      const path = `/setups/${encodeURIComponent(name)}`;
      try {
        await request(path, { revision }, "DELETE");
      } catch (error) {
        if (error.status === 409) {
          if (!window.confirm(`"${name}" was changed elsewhere after you opened it. Delete that version too?`)) return;
          await request(path, { revision: error.payload.revision }, "DELETE");
        } else if (error.status !== 404) {
          throw error;
        }
      }
      onDeleted(name);
    }

    nameInput.addEventListener("input", renderName);
    form.addEventListener("submit", submit);
    for (const button of dialog.querySelectorAll("[data-close]")) {
      button.addEventListener("click", () => dialog.close());
    }

    return { open, remove, isOpen: () => Boolean(dialog.open) };
  }

  return { create, toName };
})();
