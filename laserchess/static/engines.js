"use strict";

/* Create and remove saved engines, through GET/POST /engines and DELETE /engines/<name>. */
(() => {
  const byId = (id) => document.querySelector(`#${id}`);
  const elements = {
    notice: byId("notice"),
    form: byId("create-form"),
    name: byId("engine-name"),
    type: byId("engine-type"),
    description: byId("type-description"),
    options: byId("type-options"),
    create: byId("create"),
    saved: byId("saved-body"),
  };
  let types = [];
  let evaluators = [];
  let pieceTypes = [];
  let params = null; // the evaluator parameter editor, when the chosen type has one

  function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
  }

  function showError(message) {
    elements.notice.textContent = message;
    elements.notice.hidden = !message;
  }

  async function request(path, options = {}) {
    let response;
    try {
      response = await fetch(path, { ...options, headers: { "Content-Type": "application/json" } });
    } catch {
      throw new Error("Cannot reach the game server.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `Request failed (${response.status}).`);
    return payload;
  }

  function optionInput(name, defaultValue, choices) {
    let input;
    if (choices?.length) {
      input = document.createElement("select");
      input.dataset.kind = "json";
      for (const choice of choices) input.add(new Option(String(choice), JSON.stringify(choice)));
      input.value = JSON.stringify(defaultValue);
    } else {
      input = document.createElement("input");
      if (typeof defaultValue === "boolean") {
        input.type = "checkbox";
        input.checked = defaultValue;
      } else if (typeof defaultValue === "number") {
        input.type = "number";
        input.step = "any";
        input.value = String(defaultValue);
      } else {
        input.type = "text";
        if (defaultValue === null) input.placeholder = "default";
        else if (typeof defaultValue === "object") {
          input.dataset.kind = "json";
          input.value = JSON.stringify(defaultValue);
        } else input.value = defaultValue;
      }
    }
    input.dataset.option = name;
    const wide = defaultValue !== null && typeof defaultValue === "object";
    return element("label", input.type === "checkbox" ? "checkbox" : wide ? "wide" : "", name, input);
  }

  function numberInput(value, label) {
    const input = document.createElement("input");
    input.type = "number";
    input.step = "any";
    input.required = true;
    input.value = String(value);
    input.setAttribute("aria-label", label);
    return input;
  }

  function removeButton(label, onClick) {
    const button = element("button", "button button-outline", "Remove");
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.addEventListener("click", onClick);
    return button;
  }

  /** A value per piece type, each picked from the types used on any board. */
  function pieceEditor() {
    const rows = element("div", "piece-values");
    const add = document.createElement("select");
    add.setAttribute("aria-label", "Add a piece type");
    const refresh = () => {
      const used = new Set([...rows.children].map((row) => row.dataset.piece));
      const free = pieceTypes.filter((name) => !used.has(name));
      add.replaceChildren(new Option("Add a piece type…", ""), ...free.map((name) => new Option(name, name)));
      add.hidden = !free.length;
    };
    add.addEventListener("change", () => {
      const piece = add.value;
      if (!piece) return;
      const input = numberInput(1, `Value of ${piece}`);
      const row = element("div", "piece-value", element("span", "", piece), input);
      row.dataset.piece = piece;
      row.append(removeButton(`Remove ${piece}`, () => {
        row.remove();
        refresh();
      }));
      rows.append(row);
      refresh();
      input.focus();
    });
    refresh();
    return {
      node: element("div", "", rows, add),
      read: () => Object.fromEntries(
        [...rows.children].map((row) => [row.dataset.piece, Number(row.querySelector("input").value)]),
      ),
    };
  }

  /** One evaluator parameter: its value, starting at the default, and what it does. */
  function paramRow(evaluator, name, onRemove) {
    const fallback = evaluator.params[name];
    let editor;
    if (name === "piece_values") editor = pieceEditor();
    else if (typeof fallback === "number") {
      const input = numberInput(fallback, name);
      editor = { node: input, read: () => Number(input.value) };
    } else {
      // A parameter of a custom evaluator that is not a number.
      const input = document.createElement("input");
      input.type = "text";
      input.value = JSON.stringify(fallback);
      input.setAttribute("aria-label", name);
      input.title = "JSON";
      editor = {
        node: input,
        read: () => {
          try {
            return JSON.parse(input.value);
          } catch {
            throw new Error(`Parameter "${name}" must be valid JSON.`);
          }
        },
      };
    }
    const help = Object.hasOwn(evaluator.param_help, name) ? evaluator.param_help[name] : "";
    const isNumber = typeof fallback === "number";
    const node = element(
      "div",
      "param-row",
      element("strong", "", name),
      editor.node,
      removeButton(`Remove ${name}`, onRemove),
      element("p", "engine-description", [help, isNumber ? `Default: ${fallback}.` : ""].filter(Boolean).join(" ")),
    );
    return { node, read: editor.read };
  }

  /** Parameters are added from a dropdown; any not added keep the evaluator's default. */
  function paramsEditor() {
    const rows = new Map();
    let evaluator = null;
    const about = element("p", "engine-description");
    const list = element("div", "param-list");
    const add = document.createElement("select");
    add.setAttribute("aria-label", "Add an evaluator parameter");
    const note = element("p", "engine-description");
    const node = element("fieldset", "params-editor", element("legend", "", "Evaluator parameters"), about, list, add, note);

    function refresh() {
      const names = Object.keys(evaluator.params);
      const free = names.filter((name) => !rows.has(name));
      add.replaceChildren(new Option("Add a parameter…", ""), ...free.map((name) => new Option(name, name)));
      add.hidden = !free.length;
      note.textContent = !names.length
        ? "This evaluator has no parameters."
        : free.length ? "Parameters you do not add keep their default." : "";
    }

    function create(name) {
      return paramRow(evaluator, name, () => {
        rows.get(name).node.remove();
        rows.delete(name);
        refresh();
      });
    }

    add.addEventListener("change", () => {
      if (!add.value) return;
      const row = create(add.value);
      rows.set(add.value, row);
      list.append(row.node);
      refresh();
    });

    return {
      node,
      /** Switch evaluator, keeping the added parameters that the new one also has. */
      show(name) {
        evaluator = evaluators.find((item) => item.name === name);
        about.textContent = evaluator.description.split("\n\n")[0]; // the rest is for programmers
        const previous = [...rows];
        rows.clear();
        list.replaceChildren();
        for (const [key, old] of previous) {
          if (!Object.hasOwn(evaluator.params, key)) continue;
          // Rebuilt so that the default shown is this evaluator's; the typed value stays.
          let row = old;
          if (key !== "piece_values") {
            row = create(key);
            row.node.querySelector("input").value = old.node.querySelector("input").value;
          }
          rows.set(key, row);
          list.append(row.node);
        }
        refresh();
      },
      read: () => Object.fromEntries([...rows].map(([name, row]) => [name, row.read()])),
    };
  }

  function readOptions() {
    const options = {};
    for (const input of elements.options.querySelectorAll("[data-option]")) {
      const name = input.dataset.option;
      const raw = input.value.trim();
      if (input.type === "checkbox") options[name] = input.checked;
      else if (raw === "") continue;
      else if (input.type === "number") options[name] = Number(raw);
      else {
        try {
          options[name] = JSON.parse(raw);
        } catch {
          if (input.dataset.kind === "json") throw new Error(`Option "${name}" must be valid JSON.`);
          options[name] = raw;
        }
      }
    }
    if (params) options.evaluator_params = params.read();
    return options;
  }

  function renderType() {
    const type = types.find((item) => item.name === elements.type.value);
    elements.description.textContent = type.description;
    params = "evaluator_params" in type.options && "evaluator" in type.options ? paramsEditor() : null;
    const inputs = Object.entries(type.options)
      .filter(([name]) => !(params && name === "evaluator_params"))
      .map(([name, value]) => optionInput(name, value, type.choices?.[name]));
    elements.options.replaceChildren(...inputs);
    if (!params) return;
    elements.options.append(params.node);
    const select = elements.options.querySelector('[data-option="evaluator"]');
    const show = () => params.show(JSON.parse(select.value));
    select.addEventListener("change", show);
    show();
  }

  function savedRow(engine) {
    const remove = element("button", "button button-outline danger", "Delete");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Delete the engine "${engine.name}"? It leaves the leaderboard; its matches stay stored.`)) return;
      try {
        await request(`/engines/${encodeURIComponent(engine.name)}`, { method: "DELETE", body: "{}" });
        showError("");
        await load();
      } catch (error) {
        showError(error.message);
      }
    });
    const settings = engine.error ? `Cannot be used: ${engine.error}` : SetupForm.describeEngine(engine);
    return element("tr", "", element("td", "", engine.name), element("td", "", settings), element("td", "number", remove));
  }

  async function load() {
    const data = await request("/engines");
    types = data.engines;
    evaluators = data.evaluators;
    const { setups } = await request("/setups");
    pieceTypes = [...new Set(setups.flatMap((board) => Object.keys(board.setup.piece_types || {})))].sort();
    const chosen = elements.type.value;
    elements.type.replaceChildren(...types.map((type) => new Option(type.name, type.name)));
    if (chosen) elements.type.value = chosen;
    else renderType();
    const rows = data.saved.map(savedRow);
    if (!rows.length) {
      const cell = element("td", "lb-note", "No engines yet.");
      cell.colSpan = 3;
      rows.push(element("tr", "", cell));
    }
    elements.saved.replaceChildren(...rows);
  }

  elements.type.addEventListener("change", renderType);
  elements.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    elements.create.disabled = true;
    try {
      const body = { name: elements.name.value.trim(), engine: elements.type.value, options: readOptions() };
      await request("/engines", { method: "POST", body: JSON.stringify(body) });
      elements.name.value = "";
      showError("");
      await load();
    } catch (error) {
      showError(error.message);
    } finally {
      elements.create.disabled = false;
    }
  });
  load().catch((error) => showError(error.message));
})();
