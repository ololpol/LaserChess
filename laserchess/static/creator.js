"use strict";

/* The creator page: forms for a piece or a tile, with a live preview, and the library they are saved to. */
(() => {
  const byId = (id) => document.querySelector(`#${id}`);
  const elements = {
    notice: byId("notice"),
    creator: byId("creator"),
    newPiece: byId("new-piece"),
    newTile: byId("new-tile"),
    pieceList: byId("piece-list"),
    tileList: byId("tile-list"),
    form: byId("creator-form"),
    title: byId("form-title"),
    startFrom: byId("start-from"),
    name: byId("part-name"),
    symbol: byId("part-symbol"),
    color: byId("part-color"),
    colorField: byId("color-field"),
    description: byId("part-description"),
    namePreview: byId("name-preview"),
    body: byId("form-body"),
    error: byId("form-error"),
    status: byId("form-status"),
    remove: byId("delete"),
    save: byId("save"),
    preview: byId("preview"),
  };
  const { element, kindName } = Panels;
  const SIDES = ["Top", "Right", "Bottom", "Left"];
  const ARROWS = ["↑", "→", "↓", "←"];
  // The sides of every built-in board. On a board with other names, conditions go by order.
  const PLAYERS = ["red", "blue"];
  const MAX_FUNCTIONS = 20;
  const MAX_EFFECTS = 10;

  const library = { pieces: [], tiles: [], builtIn: {}, builtInRoyal: [] };
  const state = {
    kind: "pieces", // or "tiles"
    form: null, // a piece form from CreatorModel, or a tile definition
    saved: null, // the library entry being edited
    startedFrom: null, // what "Start from" last filled in, as text
    clean: "", // what the form held when it was last opened or saved
    orientation: 0, // of the previewed piece
    busy: false,
  };

  async function request(path, body, method = "POST") {
    const options = body === undefined
      ? {}
      : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new Error("Cannot reach the game server.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw Object.assign(new Error(payload.error || `Request failed (${response.status}).`), { status: response.status, payload });
    }
    return payload;
  }

  function showText(node, message) {
    node.textContent = message;
    node.hidden = !message;
  }

  const editingPiece = () => state.kind === "pieces";
  const definitionOf = () => (editingPiece() ? CreatorModel.formToPiece(state.form) : state.form);
  const snapshot = () => JSON.stringify([elements.name.value, elements.description.value, state.form]);
  const isDirty = () => state.form !== null && snapshot() !== state.clean;
  const mayLeave = () => !isDirty() || window.confirm("Discard the changes you have not saved?");

  /** Every piece type that a tile's functions can mention. */
  const pieceNames = () => [...Object.keys(library.builtIn), ...library.pieces.map((piece) => piece.name)];

  /** What PieceArt needs to draw pieces of one type. */
  const artFor = (name, definition, royal) => ({ players: PLAYERS, piece_types: { [name]: definition }, royal_piece_types: royal ? [name] : [] });

  // ------------------------------------------------------------------- controls

  /** Buttons and other controls re-render the form after a change, so they carry a key to keep the focus. */
  function keyed(node, key) {
    node.dataset.key = key;
    return node;
  }

  function button(key, className, label, act, attributes = {}) {
    const node = keyed(element("button", className, label), key);
    node.type = "button";
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    node.addEventListener("click", () => {
      act();
      renderForm();
    });
    return node;
  }

  const chip = (key, label, pressed, act, title = "") =>
    button(key, "chip", label, act, { "aria-pressed": pressed, ...(title ? { title } : {}) });

  /** `options` are [value, label] pairs. */
  function select(key, label, options, value, act) {
    const node = keyed(document.createElement("select"), key);
    node.setAttribute("aria-label", label);
    for (const [option, text] of options) node.add(new Option(text, option));
    node.value = value;
    node.addEventListener("change", () => {
      act(node.value);
      renderForm();
    });
    return node;
  }

  function number(key, label, value, low, high, act) {
    const node = keyed(document.createElement("input"), key);
    Object.assign(node, { type: "number", min: low, max: high, step: 1, value });
    node.setAttribute("aria-label", label);
    node.addEventListener("change", () => {
      const typed = Math.round(Number(node.value));
      act(Number.isFinite(typed) ? Math.min(high, Math.max(low, typed)) : value);
      renderForm();
    });
    return node;
  }

  function checkbox(key, label, hint, checked, act) {
    const input = keyed(document.createElement("input"), key);
    input.type = "checkbox";
    input.checked = checked;
    input.addEventListener("change", () => {
      act(input.checked);
      renderForm();
    });
    return element("label", "", input, element("span", "", label, ...(hint ? [element("small", "", hint)] : [])));
  }

  /** A word and its control, kept on one line. */
  const labelled = (word, control) => element("span", "labelled", word, control);
  const row = (label, ...children) => element("div", "option-row", element("span", "", label), ...children);
  const section = (title, hint, ...children) =>
    element("section", "panel", element("h3", "", title), element("p", "muted", hint), ...children);

  // ----------------------------------------------------------------- piece form

  function sidesSection(form) {
    const cards = form.sides.map((side, index) => {
      const card = element(
        "div", "side-card",
        element("strong", "", `${SIDES[index]} side`),
        select(`side-${index}`, `What happens to a beam hitting the ${SIDES[index].toLowerCase()}`, [
          ["destroy", "Destroys the piece"],
          ["block", "Blocks the beam"],
          ["redirect", "Sends the beam on"],
        ], side.effect, (effect) => CreatorModel.setSide(form, index, effect)),
      );
      if (side.effect === "redirect") {
        const exits = SIDES.map((name, exit) => chip(
          `exit-${index}-${exit}`, ARROWS[exit], side.exits.includes(exit),
          () => CreatorModel.toggleExit(form, index, exit), `Leaves through the ${name.toLowerCase()}`,
        ));
        card.append(element("div", "exits", element("span", "", "Leaves going (several split it):"), element("div", "chips", ...exits)));
      }
      return card;
    });
    const art = artFor("piece", definitionOf(), form.royal);
    const drawing = PieceArt.icon({ kind: "piece", owner: PLAYERS[0], orientation: 0 }, art, "sides-piece");
    return section("Sides", "What a laser beam does when it hits each side. The sides turn with the piece.", element("div", "sides", ...cards, drawing));
  }

  function firingSection(form) {
    const children = [
      element("div", "checks", checkbox("fire", "Fires a laser", "", form.fire, (checked) => { form.fire = checked; })),
    ];
    if (form.fire) {
      children.push(
        row("Fires", element("div", "chips", ...SIDES.map((name, direction) => chip(
          `fire-${direction}`, `${ARROWS[direction]} ${name.toLowerCase()}`, form.fireDirections.includes(direction),
          () => CreatorModel.toggleFireDirection(form, direction),
        )))),
        row("When", select("fire-when", "When it fires", [
          ["always", "After every move of its side"],
          ["acting", "Only when it moves, turns or swaps itself"],
        ], form.fireWhen, (value) => { form.fireWhen = value; })),
      );
    }
    return section("Firing", "Lasers fire by themselves at the end of their side's move, in every direction chosen here.", ...children);
  }

  function movementSection(form) {
    const cells = [];
    const reach = CreatorModel.GRID;
    for (let dy = -reach; dy <= reach; dy += 1) {
      for (let dx = -reach; dx <= reach; dx += 1) {
        if (!dx && !dy) {
          cells.push(element("span", "move-centre", PieceArt.icon(
            { kind: "piece", owner: PLAYERS[0], orientation: 0 }, artFor("piece", definitionOf(), form.royal), "",
          )));
          continue;
        }
        cells.push(button(`move-${dx},${dy}`, "move-cell", "", () => CreatorModel.toggleMove(form, dx, dy), {
          "aria-pressed": CreatorModel.hasMove(form, dx, dy),
          "aria-label": `Can move ${dx} across, ${dy} down`,
        }));
      }
    }
    const long = CreatorModel.longMoves(form);
    const grid = element(
      "div", "",
      element("div", "move-grid", ...cells),
      element(
        "div", "chips move-presets",
        button("moves-all", "button button-action", "All around", () => { form.moves = CreatorModel.clone(CreatorModel.ALL_AROUND); }),
        button("moves-none", "button button-action", "Cannot move", () => { form.moves = []; }),
      ),
      ...(long.length ? [element("p", "muted", `Also moves by ${long.map((move) => `(${move.join(", ")})`).join(", ")}.`)] : []),
    );
    const abilities = element(
      "div", "checks",
      checkbox("rotate", "Can be turned", "A quarter turn counts as a move.", form.rotate, (checked) => { form.rotate = checked; }),
      checkbox("swap", "Can swap", "Trades places with a neighbour that cannot swap itself.", form.swap, (checked) => { form.swap = checked; }),
      checkbox("royal", "Royal", "Like the king: a side that has lost all its royal pieces loses.", form.royal, (checked) => { form.royal = checked; }),
    );
    return section(
      "Movement", "The squares it can jump to in one move. These do not turn with the piece, and are the same for both sides.",
      element("div", "movement", grid, abilities),
    );
  }

  // ------------------------------------------------------------------ tile form

  function entrySection(form) {
    const option = (value, label) => button(`entry-${value}`, "", label, () => { form.one_player = value; }, {
      role: "radio", "aria-checked": form.one_player === value,
    });
    const toggle = element("div", "entry-toggle", option(false, "Both players"), option(true, "One player"));
    toggle.setAttribute("role", "radiogroup");
    toggle.setAttribute("aria-label", "Who may enter");
    const note = form.one_player
      ? "Each of these tiles belongs to the side you place it for in the board editor. Only that side's pieces may enter."
      : "Any piece may enter.";
    return section("Who may enter", "Laser beams pass over a tile either way.", toggle, element("p", "muted entry-note", note));
  }

  const TURNS = [
    ["by:1", "a quarter right"], ["by:2", "half way round"], ["by:3", "a quarter left"],
    ...Tiles.FACES.map((face, direction) => [`to:${direction}`, `to face ${face}`]),
  ];

  /** The controls for an effect's own settings. */
  function effectSettings(effect, key) {
    const controls = [];
    if (effect.effect === "turn") {
      const value = effect.to === undefined ? `by:${effect.by}` : `to:${effect.to}`;
      controls.push(select(`${key}-turn`, "How far", TURNS, value, (choice) => {
        const [mode, amount] = choice.split(":");
        delete effect.by;
        delete effect.to;
        effect[mode] = Number(amount);
      }));
    } else if (effect.effect === "transform") {
      const names = [...new Set([...pieceNames(), effect.into])];
      controls.push("into a", select(`${key}-into`, "Into", names.map((name) => [name, kindName(name)]), effect.into, (value) => { effect.into = value; }));
    } else if (effect.effect === "move") {
      const mode = typeof effect.to === "string" ? effect.to : effect.to ? "square" : effect.relative_to === "piece" ? "facing" : "offset";
      controls.push(select(`${key}-mode`, "Where to", [
        ["next_tile", "to the next free tile of this type"],
        ["opposite", "to the opposite square of the board"],
        ["offset", "a distance from the tile"],
        ["facing", "a distance, the way the piece faces"],
        ["square", "to a fixed square"],
      ], mode, (choice) => {
        delete effect.by;
        delete effect.to;
        delete effect.relative_to;
        if (choice === "square") effect.to = [0, 0];
        else if (choice === "offset" || choice === "facing") Object.assign(effect, { by: [0, -2], relative_to: choice === "facing" ? "piece" : "board" });
        else effect.to = choice;
      }));
      if (mode === "square") {
        controls.push(
          labelled("x", number(`${key}-x`, "Column", effect.to[0], 0, 29, (value) => { effect.to = [value, effect.to[1]]; })),
          labelled("y", number(`${key}-y`, "Row", effect.to[1], 0, 29, (value) => { effect.to = [effect.to[0], value]; })),
        );
      } else if (mode === "offset" || mode === "facing") {
        const set = (next) => {
          if (next[0] || next[1]) effect.by = next; // a distance of nothing is not a move
        };
        controls.push(
          labelled(mode === "facing" ? "forward" : "up", number(
            `${key}-dy`, "Squares up or forward; less than 0 is the other way", -effect.by[1] || 0, -29, 29, (value) => set([effect.by[0], -value || 0]),
          )),
          labelled(mode === "facing" ? "to its right" : "right", number(
            `${key}-dx`, "Squares to the right; less than 0 is to the left", effect.by[0], -29, 29, (value) => set([value, effect.by[1]]),
          )),
        );
      }
    }
    if (["turn", "destroy", "switch_side", "transform"].includes(effect.effect)) {
      const target = effect.target ?? "piece";
      // Before "a quarter right", after "destroy".
      controls.unshift(select(`${key}-target`, "Which pieces", [
        ["piece", "the piece"],
        ["adjacent", "pieces next to the tile"],
        ["row", "other pieces in the tile's row"],
        ["column", "other pieces in the tile's column"],
      ], target, (value) => {
        if (value === "piece") {
          delete effect.target;
          delete effect.whose;
        } else {
          Object.assign(effect, { target: value, whose: effect.whose ?? "any" });
        }
      }));
      if (target !== "piece") {
        controls.splice(1, 0, select(`${key}-whose`, "Of which side", [
          ["any", "of both sides"], ["enemy", "of the piece's enemy"], ["own", "of the piece's own side"],
        ], effect.whose, (value) => { effect.whose = value; }));
      }
    }
    return controls;
  }

  const EFFECTS = [
    ["turn", "Turn"], ["move", "Send the piece"], ["transform", "Transform"], ["switch_side", "Change the side of"],
    ["destroy", "Destroy"], ["extra_turn", "Give the player another turn"], ["win", "The piece's owner wins"],
  ];

  function rangeControls(item, name, key) {
    const range = item.if[name];
    const word = name === "rows" ? "row" : "column";
    const controls = [chip(`${key}-any`, range ? `${word}s` : `any ${word}`, Boolean(range), () => {
      CreatorModel.setCondition(item, name, range ? null : [0, 3]);
    }, range ? `Any ${word} again` : `Only on some ${word}s`)];
    if (range) {
      controls.push(
        number(`${key}-first`, `First ${word}`, range[0], 0, 29, (value) => { item.if[name] = [value, Math.max(value, range[1])]; }),
        "to",
        number(`${key}-last`, `Last ${word}`, range[1], 0, 29, (value) => { item.if[name] = [Math.min(value, range[0]), value]; }),
      );
    }
    return controls;
  }

  function functionCard(form, item, index) {
    const key = `function-${index}`;
    const chosen = (name, value) => (item.if[name] ?? []).includes(value);
    const kinds = [...new Set([...pieceNames(), ...(item.if.kinds ?? [])])];
    const effects = item.do.map((effect, position) => {
      const effectKey = `${key}-effect-${position}`;
      return element(
        "div", "effect-row",
        select(effectKey, "Effect", EFFECTS, effect.effect, (value) => { item.do[position] = CreatorModel.newEffect(value, effect); }),
        ...effectSettings(effect, effectKey),
        ...(item.do.length > 1
          ? [button(`${effectKey}-remove`, "icon-button remove-row", "×", () => item.do.splice(position, 1), { "aria-label": "Remove this effect" })]
          : []),
      );
    });
    const anyNote = (name) => (item.if[name] ? [] : [element("span", "muted", "(any)")]);
    return element(
      "div", "function-card",
      element(
        "div", "function-head",
        element("label", "", "When a piece ", select(`${key}-on`, "When", [["enter", "moves onto the tile"], ["leave", "moves away from the tile"]], item.on, (value) => { item.on = value; })),
        button(`${key}-remove`, "icon-button remove-row", "×", () => form.functions.splice(index, 1), { "aria-label": `Remove function ${index + 1}` }),
      ),
      element("h4", "", "ONLY IF"),
      row("Piece is", element("div", "chips", ...kinds.map((kind) => chip(
        `${key}-kind-${kind}`, kindName(kind), chosen("kinds", kind), () => CreatorModel.toggleCondition(item, "kinds", kind),
      ))), ...anyNote("kinds")),
      row("Facing", element("div", "chips", ...Tiles.FACES.map((face, direction) => chip(
        `${key}-facing-${direction}`, `${ARROWS[direction]} ${face}`, chosen("orientations", direction),
        () => CreatorModel.toggleCondition(item, "orientations", direction),
      ))), ...anyNote("orientations")),
      row("Owner is", element("div", "chips", ...PLAYERS.map((player, seat) => chip(
        `${key}-player-${seat}`, player, chosen("players", seat), () => CreatorModel.toggleCondition(item, "players", seat),
        `${player}, or player ${seat + 1} on a board with other names`,
      ))), ...anyNote("players")),
      row("Tile is in", ...rangeControls(item, "columns", `${key}-columns`), ...rangeControls(item, "rows", `${key}-rows`)),
      element("h4", "", "THEN"),
      ...effects,
      ...(item.do.length < MAX_EFFECTS
        ? [button(`${key}-add`, "button button-action add-effect", "＋ Another effect", () => item.do.push(CreatorModel.newEffect("turn")))]
        : []),
      element("p", "function-text", Tiles.functionText(item, PLAYERS)),
    );
  }

  function functionsSection(form) {
    return section(
      "Functions",
      "What happens when a piece moves or swaps onto the tile, or away from it. All functions whose conditions hold run, from top to bottom, before the lasers fire.",
      ...form.functions.map((item, index) => functionCard(form, item, index)),
      ...(form.functions.length < MAX_FUNCTIONS
        ? [button("add-function", "button button-action add-function", "＋ Add a function", () => form.functions.push(CreatorModel.newFunction()))]
        : []),
    );
  }

  // -------------------------------------------------------------------- preview

  function renderPiecePreview() {
    const { form, orientation } = state;
    const definition = definitionOf();
    const art = artFor("piece", definition, form.royal);
    const sample = (owner) => ({ kind: "piece", owner, orientation });
    const turn = (label, step) => {
      const node = element("button", "button button-action", label);
      node.type = "button";
      node.addEventListener("click", () => {
        state.orientation = (state.orientation + step) % 4;
        renderPreview();
      });
      return node;
    };
    const cases = PieceArt.outcomes(definition, orientation).map((result) => element(
      "div", `beam-case ${result.effect}`,
      PieceArt.diagram(sample(PLAYERS[0]), art, result),
      element("strong", "", `From ${PieceArt.SIDES[result.side]}`),
      element("span", "", PieceArt.describe(result)),
    ));
    const facts = [
      form.moves.length ? `Can move to ${form.moves.length} square${form.moves.length === 1 ? "" : "s"}` : "Cannot move",
      form.rotate ? "Can be turned" : "Cannot be turned",
    ];
    if (form.fire) {
      const shots = PieceArt.fireDirections(definition, orientation).map((direction) => PieceArt.SIDES[direction]);
      facts.push(`Fires ${shots.join(" + ")} ${form.fireWhen === "acting" ? "when it acts itself" : "after every move of its side"}`);
    }
    if (form.swap) facts.push("Can swap with a neighbour");
    if (form.royal) facts.push("Royal: losing the last one loses the game");
    elements.preview.replaceChildren(
      element("div", "preview-pieces", ...PLAYERS.map((player) => PieceArt.icon(sample(player), art, "preview-piece"))),
      element("div", "preview-turn", turn("↶ Turn", 3), turn("↷ Turn", 1)),
      element("div", "inspector", ...cases),
      element("ul", "preview-facts", ...facts.map((fact) => element("li", "", fact))),
    );
  }

  function renderPreview() {
    const name = CreatorModel.toName(elements.name.value);
    if (editingPiece()) {
      renderPiecePreview();
    } else {
      elements.preview.replaceChildren(
        Tiles.icon(name || "tile", state.form, "preview-tile"),
        element("ul", "preview-facts", ...Tiles.describe(state.form, PLAYERS).map((line) => element("li", "", line))),
      );
    }
    const label = state.saved && name === state.saved.name ? "Save changes" : state.saved ? "Save as a new one" : "Save";
    elements.save.textContent = label;
    elements.save.disabled = state.busy || !name;
    elements.namePreview.textContent = !name
      ? "Give it a name to save it."
      : name === elements.name.value ? "" : `Saved as "${name}"`;
    elements.status.textContent = isDirty() ? "Not saved yet" : state.saved ? "Saved" : "";
  }

  // ------------------------------------------------------------------ rendering

  function renderForm() {
    const { form } = state;
    const focused = document.activeElement?.dataset?.key;
    elements.body.replaceChildren(...(editingPiece()
      ? [sidesSection(form), firingSection(form), movementSection(form)]
      : [entrySection(form), functionsSection(form)]));
    if (focused) elements.body.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
    renderPreview();
  }

  function renderLibrary() {
    const item = (kind, part, icon) => {
      const node = element("button", "library-item", icon, element("span", "", kindName(part.name)));
      node.type = "button";
      node.title = part.description;
      node.setAttribute("aria-current", String(state.kind === kind && state.saved?.name === part.name));
      node.addEventListener("click", () => { if (mayLeave()) openPart(kind, part); });
      return node;
    };
    const orNote = (items, text) => (items.length ? items : [element("p", "muted", text)]);
    elements.pieceList.replaceChildren(...orNote(library.pieces.map((part) => item("pieces", part, PieceArt.icon(
      { kind: part.name, owner: PLAYERS[0], orientation: 0 }, artFor(part.name, part.definition, part.royal), "",
    ))), "None yet."));
    elements.tileList.replaceChildren(...orNote(library.tiles.map((part) => item("tiles", part, Tiles.icon(part.name, part.definition))), "None yet."));
  }

  function startingPoints() {
    if (!editingPiece()) {
      return [...Tiles.BUILT_IN.map((tile) => ({ ...tile, builtIn: true })), ...CreatorModel.EXAMPLES];
    }
    return Object.entries(library.builtIn).map(([name, definition]) => ({
      name, definition, description: "", royal: library.builtInRoyal.includes(name), builtIn: true,
    }));
  }

  const formFor = (part) => (editingPiece() ? CreatorModel.pieceToForm(part.definition, part.royal) : CreatorModel.tileToForm(part.definition));

  /** Show a part from the library, or a blank new one if `part` is null. */
  function openPart(kind, part = null) {
    state.kind = kind;
    state.saved = part;
    state.startedFrom = null;
    state.orientation = 0;
    state.form = part ? formFor(part) : kind === "pieces" ? CreatorModel.newPiece() : CreatorModel.newTile();
    elements.name.value = part?.name ?? "";
    elements.description.value = part?.description ?? "";
    showText(elements.error, "");
    fillBasics();
    state.clean = snapshot();
    renderLibrary();
    renderForm();
  }

  function fillBasics() {
    const noun = editingPiece() ? "piece" : "tile";
    elements.title.textContent = state.saved ? `Edit ${noun}: ${kindName(state.saved.name)}` : `New ${noun}`;
    elements.symbol.value = state.form.symbol;
    elements.colorField.hidden = editingPiece();
    if (!editingPiece()) elements.color.value = state.form.color;
    elements.startFrom.parentElement.hidden = Boolean(state.saved);
    elements.startFrom.replaceChildren(new Option("blank", ""), ...startingPoints().map((part) => new Option(kindName(part.name), part.name)));
    elements.remove.hidden = !state.saved;
  }

  function useStartingPoint() {
    const chosen = startingPoints().find((part) => part.name === elements.startFrom.value);
    // Replacing untouched settings loses nothing; anything else is worth a question.
    const changed = JSON.stringify(state.form) !== state.startedFrom && isDirty();
    if (changed && !window.confirm("Replace what you have set up so far?")) {
      elements.startFrom.value = "";
      return;
    }
    state.form = chosen ? formFor(chosen) : editingPiece() ? CreatorModel.newPiece() : CreatorModel.newTile();
    state.startedFrom = JSON.stringify(state.form);
    // An example can be saved as it is; a copy of something built in needs a name of its own.
    if (chosen && !chosen.builtIn) {
      elements.name.value = chosen.name;
      elements.description.value = chosen.description;
    }
    const value = elements.startFrom.value;
    fillBasics();
    elements.startFrom.value = value;
    renderForm();
  }

  // --------------------------------------------------------------------- saving

  async function loadLibrary() {
    const parts = await request("/parts");
    Object.assign(library, { pieces: parts.pieces, tiles: parts.tiles, builtIn: parts.built_in_pieces, builtInRoyal: parts.built_in_royal });
  }

  async function save(event) {
    event.preventDefault();
    const name = CreatorModel.toName(elements.name.value);
    if (!name || state.busy) return;
    const body = { name, description: elements.description.value, definition: definitionOf() };
    if (editingPiece()) body.royal = state.form.royal;
    if (state.saved?.name === name) body.replace = state.saved.revision;
    const { kind } = state;
    showText(elements.error, "");
    state.busy = true;
    elements.creator.inert = true; // so that nothing changes between sending the form and showing it as saved
    let saved = null;
    try {
      try {
        saved = await request(`/${kind}`, body);
      } catch (error) {
        if (error.status !== 409) throw error;
        const question = body.replace
          ? `"${kindName(name)}" was changed elsewhere after you opened it. Replace that version with yours?`
          : `You already have a ${kind.slice(0, -1)} called "${kindName(name)}". Replace it?`;
        if (window.confirm(question)) saved = await request(`/${kind}`, { ...body, replace: error.payload.revision });
      }
      if (saved) {
        await loadLibrary();
        openPart(kind, saved);
      }
    } catch (error) {
      showText(elements.error, error.message);
    } finally {
      state.busy = false;
      elements.creator.inert = false;
      renderPreview();
    }
  }

  async function remove() {
    const { kind, saved } = state;
    const users = kind === "pieces" ? library.tiles.filter((tile) => CreatorModel.neededPieces(tile.definition).includes(saved.name)) : [];
    if (users.length) {
      showText(elements.error, `The ${users.map((tile) => kindName(tile.name)).join(" and ")} tile turns pieces into this one. Change or delete that first.`);
      return;
    }
    if (!window.confirm(`Delete "${kindName(saved.name)}" from your library? Boards that use it keep their copy.`)) return;
    const path = `/${kind}/${encodeURIComponent(saved.name)}`;
    try {
      try {
        await request(path, { revision: saved.revision }, "DELETE");
      } catch (error) {
        if (error.status === 409) {
          if (!window.confirm("It was changed elsewhere after you opened it. Delete that version too?")) return;
          await request(path, { revision: error.payload.revision }, "DELETE");
        } else if (error.status !== 404) {
          throw error;
        }
      }
      await loadLibrary();
      openPart(kind);
    } catch (error) {
      showText(elements.error, error.message);
    }
  }

  // --------------------------------------------------------------------- set-up

  function connectEvents() {
    elements.newPiece.addEventListener("click", () => { if (mayLeave()) openPart("pieces"); });
    elements.newTile.addEventListener("click", () => { if (mayLeave()) openPart("tiles"); });
    elements.startFrom.addEventListener("change", useStartingPoint);
    elements.name.addEventListener("input", renderPreview);
    elements.description.addEventListener("input", renderPreview);
    elements.symbol.addEventListener("input", () => {
      state.form.symbol = elements.symbol.value.trim();
      renderForm();
    });
    elements.color.addEventListener("input", () => {
      state.form.color = elements.color.value;
      renderPreview();
    });
    elements.form.addEventListener("submit", save);
    elements.remove.addEventListener("click", remove);
    window.addEventListener("beforeunload", (event) => { if (isDirty()) event.preventDefault(); });
  }

  async function init() {
    try {
      await loadLibrary();
    } catch (error) {
      showText(elements.notice, error.status === 404
        ? "The game server is older than this page. Restart it (python3 -m laserchess.server), then reload."
        : `Could not load your pieces and tiles: ${error.message}`);
      return;
    }
    elements.creator.hidden = false;
    connectEvents();
    openPart("pieces");
  }

  init();
})();
