"use strict";

/* The board editor page: turns clicks, drags and keys into EditorModel edits. */
(() => {
  const byId = (id) => document.querySelector(`#${id}`);
  const elements = {
    notice: byId("notice"),
    layout: byId("editor-layout"),
    source: byId("board-source"),
    sourceDescription: byId("source-description"),
    edited: byId("edited"),
    reset: byId("reset"),
    start: byId("start"),
    saveBoard: byId("save-board"),
    deleteBoard: byId("delete-board"),
    symmetry: byId("symmetry"),
    symmetryPanel: byId("symmetry-panel"),
    symmetryStatus: byId("symmetry-status"),
    symmetryFixes: byId("symmetry-fixes"),
    legendPair: byId("legend-pair"),
    undo: byId("undo"),
    redo: byId("redo"),
    clear: byId("clear"),
    showBeams: byId("show-beams"),
    materialDraw: byId("material-draw"),
    hint: byId("editor-hint"),
    stage: byId("board-stage"),
    board: byId("board"),
    overlay: byId("board-overlay"),
    owners: byId("palette-owners"),
    palette: byId("palette"),
    pieceLibrary: byId("piece-library"),
    tilePalette: byId("tile-palette"),
    tileHelp: byId("tile-help"),
    tileLibrary: byId("tile-library"),
    selectedName: byId("selected-name"),
    pieceTools: byId("piece-tools"),
    turnLeft: byId("turn-left"),
    turnRight: byId("turn-right"),
    turnLeftPreview: byId("turn-left-preview"),
    turnRightPreview: byId("turn-right-preview"),
    remove: byId("remove"),
    inspector: byId("inspector"),
    checkSummary: byId("check-summary"),
    checkList: byId("check-list"),
    advanced: byId("advanced"),
    json: byId("setup-json"),
    jsonError: byId("json-error"),
    applyJson: byId("apply-json"),
    dialog: byId("start-dialog"),
    dialogForm: byId("start-form"),
    playerRows: byId("player-rows"),
    dialogError: byId("dialog-error"),
    startConfirm: byId("start-confirm"),
    dragGhost: byId("drag-ghost"),
  };

  const DRAFT_KEY = "laserchess.board-draft";
  const DRAG_THRESHOLD_PX = 5;

  const model = EditorModel.create();
  let library = null;
  const state = {
    setups: [],
    engines: [],
    defaultName: null,
    owner: null, // the side the palette adds pieces for
    brush: null, // {kind, orientation} while placing pieces
    tileTool: null, // the tile that clicks place or remove
    parts: { pieces: [], tiles: [] }, // the library of custom pieces and tiles
    selectedId: null,
    message: null, // {text, tone} in place of the hint
    loadedRevisions: Object.create(null), // the version of each saved board that these edits started from
    setupsRequest: 0,
    savingSupported: true,
    check: null, // the server's report on the board as it is now
    checkRequest: 0,
    drag: null,
    suppressClick: false,
    jsonEdited: false,
  };

  async function request(path, body, method = "POST") {
    const options = body === undefined
      ? {}
      : {
        method,
        // The login, so a side can be played as "You".
        headers: { "Content-Type": "application/json", ...(typeof Account === "undefined" ? {} : Account.headers()) },
        body: JSON.stringify(body),
      };
    const response = await fetch(path, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `Request failed (${response.status}).`);
      Object.assign(error, { status: response.status, payload });
      throw error;
    }
    return payload;
  }

  function showError(message) {
    elements.notice.textContent = message;
    elements.notice.hidden = !message;
  }

  function showText(element, message) {
    element.textContent = message;
    element.hidden = !message;
  }

  function namedSetup(name) {
    return state.setups.find((entry) => entry.name === name);
  }

  /** The setup in the form PieceArt draws: with the engine's defaults filled in. */
  function artContext() {
    const { players } = model.setup;
    // With the library's pieces the board lacks, so those can be looked at and dragged too.
    const extra = state.parts.pieces.filter((part) => !Object.hasOwn(model.setup.piece_types, part.name));
    const types = { ...model.setup.piece_types, ...Object.fromEntries(extra.map((part) => [part.name, part.definition])) };
    const royals = [...model.setup.royal_piece_types, ...extra.filter((part) => part.royal).map((part) => part.name)];
    // As in the engine, a laser's front (the face it fires from) is protected unless the type says otherwise.
    const hits = (type) => type.destroy_on_hit ?? (type.fire ? [true, true, false, true] : true);
    const resolved = Object.entries(types).map(([name, type]) => [name, { ...type, destroy_on_hit: hits(type) }]);
    return { players, royal_piece_types: royals, piece_types: Object.fromEntries(resolved) };
  }

  // -------------------------------------------------------------------- draft

  // Keeps the board through a reload, or a trip to the game and back.
  function saveDraft() {
    try {
      window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify({
        setup: model.setup,
        source: model.source,
        symmetric: model.symmetryWanted,
        revisions: state.loadedRevisions,
      }));
    } catch {
      // Storage can be unavailable; the editor works without it.
    }
  }

  function readDraft() {
    try {
      return JSON.parse(window.sessionStorage.getItem(DRAFT_KEY));
    } catch {
      return null;
    }
  }

  // ------------------------------------------------------------------- checks

  async function checkBoard() {
    const ticket = ++state.checkRequest;
    state.check = null;
    renderCheck();
    try {
      const report = await request("/setups/check", { setup: model.setup });
      if (ticket !== state.checkRequest) return; // the board has changed since
      state.check = report;
    } catch (error) {
      if (ticket !== state.checkRequest) return;
      state.check = { valid: false, problems: [`Could not check the board: ${error.message}`], warnings: [], beams: [] };
    }
    renderCheck();
    renderOverlay();
  }

  /** Stop placing a type that neither the board nor the library has any more. */
  function dropUnknownTools() {
    if (state.brush && !model.pieceType(state.brush.kind)) state.brush = null;
    if (state.tileTool && !model.tileType(state.tileTool)) state.tileTool = null;
  }

  /** Call after every change to the setup. */
  function boardChanged() {
    const { players, pieces } = model.setup;
    if (!players.includes(state.owner)) state.owner = players[0];
    dropUnknownTools();
    if (!pieces.some((piece) => piece.id === state.selectedId)) state.selectedId = null;
    saveDraft();
    checkBoard();
    render();
  }

  /** Show the outcome of a model edit. Returns whether it changed the board. */
  function applyEdit(result) {
    state.message = result.error
      ? { text: result.error, tone: "error" }
      : result.note ? { text: result.note, tone: "note" } : null;
    const changed = Boolean(result.id || result.changed);
    if (changed) boardChanged();
    else renderHint();
    return changed;
  }

  // ------------------------------------------------------------------ editing

  /** Choose what clicks do: at most one of a selected piece, a piece to place, or a tile to place. */
  function useTool({ selectedId = null, brush = null, tileTool = null } = {}) {
    Object.assign(state, { selectedId, brush, tileTool, message: null });
  }

  function select(id) {
    useTool({ selectedId: id });
    render();
  }

  function clickSquare(x, y) {
    if (state.tileTool) {
      applyEdit(model.placeTile(state.tileTool, state.owner, x, y));
      return;
    }
    const piece = model.pieceAt(x, y);
    if (piece) {
      select(piece.id === state.selectedId ? null : piece.id);
    } else if (state.brush) {
      applyEdit(model.add(state.owner, state.brush.kind, x, y, state.brush.orientation));
    } else if (state.selectedId !== null) {
      applyEdit(model.move(state.selectedId, x, y));
    }
  }

  function turn(step) {
    if (state.brush) {
      state.brush.orientation = (state.brush.orientation + step + 4) % 4;
      render();
    } else if (state.selectedId !== null) {
      applyEdit(model.rotate(state.selectedId, step));
    }
  }

  function removeSelected() {
    if (state.selectedId !== null) applyEdit(model.remove(state.selectedId));
  }

  function travelHistory(move) {
    if (!move()) return;
    state.message = null;
    boardChanged();
  }

  function loadNamed(name) {
    const entry = namedSetup(name);
    state.loadedRevisions[name] = entry.revision;
    model.load(entry.setup, name);
    useTool();
    state.jsonEdited = false;
    showText(elements.jsonError, "");
    boardChanged();
  }

  async function applyJson() {
    showText(elements.jsonError, "");
    let setup;
    try {
      setup = JSON.parse(elements.json.value);
    } catch (error) {
      showText(elements.jsonError, `Not valid JSON: ${error.message}`);
      return;
    }
    elements.applyJson.disabled = true;
    try {
      const report = await request("/setups/check", { setup });
      // Problems such as a missing king can be fixed on the board, so only invalid setups are refused.
      if (!report.valid) {
        showText(elements.jsonError, report.problems.join(" "));
        return;
      }
      state.jsonEdited = false;
      // A different shape or rule set is no longer a variation of the named board.
      const named = namedSetup(model.source)?.setup;
      const sameGame = named && ["width", "height", "players", "piece_types"]
        .every((key) => JSON.stringify(named[key]) === JSON.stringify(setup[key]));
      model.load(setup, sameGame ? model.source : null);
      boardChanged();
    } catch (error) {
      showText(elements.jsonError, error.message);
    } finally {
      elements.applyJson.disabled = false;
    }
  }

  // ---------------------------------------------------------------- rendering

  function renderHint() {
    let text = "Drag pieces or tiles to move them, or onto another to swap. Click a piece to turn or remove it.";
    if (state.tileTool) {
      const name = Panels.kindName(state.tileTool);
      const side = model.tileType(state.tileTool).one_player ? `${state.owner} ` : "";
      text = `Click squares to make them ${side}${name} tiles, or click one to remove it. Drag a tile to move it, even from under a piece. Esc when done.`;
      if (model.symmetric) text += " The opposite square is done for the other side.";
    } else if (state.brush) {
      text = `Click empty squares to place a ${state.owner} ${Panels.kindName(state.brush.kind)}. Esc when done.`;
    } else if (state.selectedId !== null) {
      text = `${Panels.pieceName(model.find(state.selectedId))} selected: click an empty square to move it there.`;
    }
    if (model.symmetric && state.brush) text = `Click empty squares to place a symmetric pair of ${Panels.kindName(state.brush.kind)} pieces. Esc when done.`;
    elements.hint.textContent = state.message?.text || text;
    elements.hint.classList.toggle("error", state.message?.tone === "error");
    elements.hint.classList.toggle("note", state.message?.tone === "note");
  }

  /** The corner label of a square only `owners` may enter. */
  function restrictionTag(owners) {
    const tag = Panels.element("span", "space-restriction", owners.map((owner) => owner[0].toUpperCase()).join("/"));
    if (owners.length === 1) tag.classList.add(PieceArt.color(model.setup.players, owners[0]).name);
    tag.title = `Only ${owners.join(" or ")} may enter`;
    return tag;
  }

  function renderBoard(art) {
    const { width, height, spaces } = model.setup;
    const focused = [...elements.board.children].indexOf(document.activeElement);
    elements.board.style.gridTemplateColumns = `repeat(${width}, minmax(0, 1fr))`;
    elements.board.style.gridTemplateRows = `repeat(${height}, minmax(0, 1fr))`;
    elements.stage.style.setProperty("--ratio", String(width / height));
    elements.board.setAttribute("aria-rowcount", String(height));
    elements.board.setAttribute("aria-colcount", String(width));
    elements.board.classList.toggle("can-place", Boolean(state.brush));
    const marking = Boolean(state.tileTool);
    elements.board.classList.toggle("can-mark", marking);
    const occupants = new Map(model.setup.pieces.map((piece) => [`${piece.x},${piece.y}`, piece]));
    const spaceAt = new Map(spaces.map((space) => [`${space.x},${space.y}`, space]));
    const selected = state.selectedId === null ? null : model.find(state.selectedId);
    const pairedId = selected ? model.partner(selected)?.id : undefined;
    const cells = [];
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const piece = occupants.get(`${x},${y}`);
        const space = spaceAt.get(`${x},${y}`);
        const cell = Panels.element("button", `square ${(x + y) % 2 ? "dark" : "light"}`);
        cell.type = "button";
        cell.setAttribute("role", "gridcell");
        const restriction = space?.allowed_owners ? `, only ${space.allowed_owners.join(" or ")} may enter` : "";
        const content = piece ? `, ${Panels.pieceName(piece)}` : space?.blocks_movement ? ", blocked" : "";
        cell.setAttribute("aria-label", `Square ${x}, ${y}${content}${space?.tile ? `, ${Panels.kindName(space.tile)} tile` : ""}${restriction}`);
        if (space) cell.classList.add("special");
        if (space?.tile) {
          const tile = model.setup.tile_types[space.tile];
          Tiles.paint(cell, space.tile, tile);
          cell.title = [`${Panels.kindName(space.tile)} tile`, ...Tiles.describe(tile, model.setup.players, space.allowed_owners?.[0])].join("\n");
        }
        if (space?.blocks_movement) cell.classList.add("blocked");
        // A tile is dragged if no piece is on it, or first of all while placing tiles.
        const dragsSquare = EditorModel.isMovable(space) && (!piece || marking);
        if (dragsSquare) {
          cell.classList.add("movable-square");
          cell.addEventListener("pointerdown", (event) => beginDrag(event, {
            restriction: { owner: EditorModel.reservedFor(space), tile: space.tile, x, y }, source: cell,
          }));
        }
        if (piece) {
          cell.classList.add("has-piece");
          if (piece.id === state.selectedId) cell.classList.add("selected");
          if (piece.id === pairedId) cell.classList.add("paired");
          cell.append(PieceArt.icon(piece, art));
          if (!dragsSquare) cell.addEventListener("pointerdown", (event) => beginDrag(event, { id: piece.id, piece, source: cell }));
        } else if (state.brush && model.addProblem(state.owner, x, y)) {
          cell.classList.add("unavailable");
        }
        if (marking && model.tileProblem(state.tileTool, state.owner, x, y)) cell.classList.add("unavailable");
        const pairs = model.symmetric && !cell.classList.contains("unavailable") && (marking || (state.brush && !piece));
        if (pairs) {
          // Show where the second piece of the pair, or the paired square, would be.
          const other = model.oppositeSquare(x, y);
          const otherCell = () => elements.board.children[other.y * width + other.x];
          cell.addEventListener("mouseenter", () => otherCell()?.classList.add("paired"));
          cell.addEventListener("mouseleave", () => otherCell()?.classList.remove("paired"));
        }
        if (x === 0) cell.append(Panels.element("span", "axis axis-y", String(y)));
        if (y === height - 1) cell.append(Panels.element("span", "axis axis-x", String(x)));
        if (space?.allowed_owners) cell.append(restrictionTag(space.allowed_owners));
        cell.addEventListener("click", (event) => {
          // A drag ends in a click on some browsers; keyboard clicks have detail 0.
          if (state.suppressClick && event.detail !== 0) return;
          clickSquare(x, y);
        });
        cells.push(cell);
      }
    }
    elements.board.replaceChildren(...cells);
    if (focused >= 0) cells[focused]?.focus({ preventScroll: true });
  }

  function renderOverlay() {
    elements.overlay.setAttribute("viewBox", `0 0 ${model.setup.width} ${model.setup.height}`);
    const lasers = elements.showBeams.checked ? state.check?.beams : null;
    elements.overlay.replaceChildren(...(lasers?.length ? [PieceArt.beams(lasers)] : []));
  }

  function replaceKeepingFocus(container, children) {
    const focused = [...container.children].indexOf(document.activeElement);
    container.replaceChildren(...children);
    if (focused >= 0) children[focused]?.focus({ preventScroll: true });
  }

  function renderPalette(art) {
    const { players, piece_types: types, pieces } = model.setup;
    const owners = players.map((player) => {
      const marker = Panels.element("span", `player-marker ${PieceArt.color(players, player).name}`);
      const button = Panels.element("button", "button owner-choice", marker, player);
      button.type = "button";
      button.setAttribute("aria-pressed", String(player === state.owner));
      button.addEventListener("click", () => {
        state.owner = player;
        state.message = null;
        render();
      });
      return button;
    });
    replaceKeepingFocus(elements.owners, owners);

    const unplaced = state.parts.pieces.map((part) => part.name).filter((name) => !Object.hasOwn(types, name));
    const items = [...Object.keys(types), ...unplaced].map((kind) => {
      const active = state.brush?.kind === kind;
      const sample = { kind, owner: state.owner, orientation: active ? state.brush.orientation : 0 };
      const count = pieces.filter((piece) => piece.kind === kind && piece.owner === state.owner).length;
      const button = Panels.element(
        "button",
        `palette-piece${unplaced.includes(kind) ? " from-library" : ""}`,
        PieceArt.icon(sample, art, "palette-icon"),
        Panels.element("span", "palette-name", Panels.kindName(kind)),
        Panels.element("span", "palette-count", unplaced.includes(kind) ? "library" : `${count} on board`),
      );
      button.type = "button";
      button.setAttribute("aria-pressed", String(active));
      button.addEventListener("click", (event) => {
        if (state.suppressClick && event.detail !== 0) return;
        useTool({ brush: active ? null : { kind, orientation: 0 } });
        render();
      });
      button.addEventListener("pointerdown", (event) => beginDrag(event, { piece: sample, source: button }));
      return button;
    });
    replaceKeepingFocus(elements.palette, items);
    renderTilePalette();
    renderLibraryNotes();
  }

  function renderTilePalette() {
    const types = model.setup.tile_types ?? {};
    const builtIn = Tiles.BUILT_IN.map((part) => part.name);
    const library = state.parts.tiles.map((part) => part.name);
    // The built-in tiles come first, whether or not the board has any yet.
    const names = [...new Set([...builtIn, ...Object.keys(types), ...library])];
    const items = names.map((name) => {
      const active = state.tileTool === name;
      const tile = model.tileType(name);
      const unplaced = !Object.hasOwn(types, name) && !builtIn.includes(name);
      const button = Panels.element(
        "button", `palette-piece${unplaced ? " from-library" : ""}`, Tiles.icon(name, tile),
        Panels.element("span", "palette-name", Panels.kindName(name)),
        Panels.element("span", "palette-count", unplaced ? "library" : `${model.countTiles(name)} on board`),
      );
      button.type = "button";
      button.setAttribute("aria-pressed", String(active));
      button.addEventListener("click", (event) => {
        if (state.suppressClick && event.detail !== 0) return;
        useTool({ tileTool: active ? null : name });
        render();
      });
      button.addEventListener("pointerdown", (event) => beginDrag(event, {
        restriction: { owner: tile.one_player ? state.owner : null, tile: name }, source: button,
      }));
      return button;
    });
    replaceKeepingFocus(elements.tilePalette, items);
    const lines = state.tileTool
      ? Tiles.describe(model.tileType(state.tileTool), model.setup.players)
      : ["Drag a tile onto the board, or click it to read what it does and then click squares. A tile for one player goes to the side chosen above."];
    elements.tileHelp.replaceChildren(...lines.map((line) => Panels.element("p", "", line)));
  }

  /**
   * Offer to add the library type being looked at without placing it, to update types that have
   * changed in the library, and to drop custom ones this board does not use.
   */
  function renderLibraryNotes() {
    const { setup } = model;
    const row = (text, label, act) => {
      const button = Panels.element("button", "button button-action", label);
      button.type = "button";
      button.addEventListener("click", act);
      return Panels.element("li", "", Panels.element("span", "", text), button);
    };
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    const offer = (part, add) => row(`${Panels.kindName(part.name)} is not part of this board. Placing it adds it.`, "Add to board", () => applyEdit(add(part)));
    const offeredPiece = state.parts.pieces.find((part) => part.name === state.brush?.kind && !Object.hasOwn(setup.piece_types, part.name));
    const offeredTile = state.parts.tiles.find((part) => part.name === state.tileTool && !Object.hasOwn(setup.tile_types ?? {}, part.name));
    const includeTile = (part) => model.includeTile(part, state.owner);
    const pieceRows = state.parts.pieces.filter((part) => Object.hasOwn(setup.piece_types, part.name)).flatMap((part) => {
      const name = Panels.kindName(part.name);
      const current = same(setup.piece_types[part.name], part.definition)
        && setup.royal_piece_types.includes(part.name) === part.royal;
      return [
        ...(current ? [] : [row(`${name} differs from your library.`, "Update", () => applyEdit(model.includePiece(part)))]),
        ...(model.excludePieceProblem(part.name) ? [] : [row(`${name} is not used.`, "Remove", () => applyEdit(model.excludePiece(part.name)))]),
      ];
    });
    const tileTypes = setup.tile_types ?? {};
    const tileRows = [
      ...state.parts.tiles
        .filter((part) => Object.hasOwn(tileTypes, part.name) && !same(tileTypes[part.name], part.definition))
        .map((part) => row(`${Panels.kindName(part.name)} differs from your library.`, "Update", () => applyEdit(includeTile(part)))),
      ...Object.keys(tileTypes).filter((name) => !model.countTiles(name))
        .map((name) => row(`${Panels.kindName(name)} is not used.`, "Remove", () => applyEdit(model.excludeTile(name)))),
    ];
    elements.pieceLibrary.replaceChildren(...(offeredPiece ? [offer(offeredPiece, model.includePiece)] : []), ...pieceRows);
    elements.tileLibrary.replaceChildren(...(offeredTile ? [offer(offeredTile, includeTile)] : []), ...tileRows);
  }

  function renderSelection(art) {
    const selected = state.selectedId === null ? null : model.find(state.selectedId);
    const piece = selected || (state.brush && { ...state.brush, owner: state.owner });
    elements.pieceTools.hidden = !piece;
    elements.inspector.hidden = !piece;
    if (!piece) {
      elements.selectedName.textContent = "Nothing selected";
      return;
    }
    elements.selectedName.textContent = selected
      ? `${Panels.pieceName(selected)} at (${selected.x}, ${selected.y})`
      : `Placing: ${Panels.pieceName(piece)}`;
    elements.remove.hidden = !selected;

    const type = art.piece_types[piece.kind];
    const looks = [0, 1, 2, 3].map((orientation) => JSON.stringify(PieceArt.outcomes(type, orientation)));
    const turnable = Boolean(type.fire) || looks.some((look) => look !== looks[0]);
    for (const [step, button, preview] of [
      [-1, elements.turnLeft, elements.turnLeftPreview],
      [1, elements.turnRight, elements.turnRightPreview],
    ]) {
      button.hidden = !turnable;
      const orientation = selected ? model.turned(selected, step) : (piece.orientation + step + 4) % 4;
      button.disabled = orientation === piece.orientation;
      preview.replaceChildren(PieceArt.icon({ ...piece, orientation }, art, "preview-icon"));
    }
    const cases = PieceArt.outcomes(type, piece.orientation).map((result) =>
      Panels.element(
        "div",
        `beam-case ${result.effect}`,
        PieceArt.diagram(piece, art, result),
        Panels.element("strong", "", `From ${PieceArt.SIDES[result.side]}`),
        Panels.element("span", "", PieceArt.describe(result)),
      ));
    elements.inspector.replaceChildren(...cases);
  }

  function renderSource() {
    const entry = namedSetup(model.source);
    SetupForm.fillBoards(elements.source, state.setups, state.defaultName);
    if (!entry) {
      const custom = new Option("Custom board", "");
      custom.disabled = true;
      elements.source.append(custom);
    }
    elements.source.value = entry ? entry.name : "";
    elements.deleteBoard.hidden = !entry?.saved;
    const edited = Boolean(entry) && JSON.stringify(EditorModel.normalize(entry.setup)) !== JSON.stringify(model.setup);
    elements.edited.hidden = !edited;
    elements.reset.disabled = !edited;
    // The self-play results in the descriptions only describe the unedited boards.
    elements.sourceDescription.textContent = !entry
      ? "A custom board."
      : edited
        ? `${entry.saved ? "Unsaved changes to" : "Your variation of"} ${entry.name}.`
        : entry.description || "A board you saved.";
  }

  function renderSymmetry() {
    elements.symmetry.disabled = !model.canMirror;
    elements.symmetry.checked = model.symmetric;
    elements.symmetryPanel.hidden = !model.symmetric;
    elements.legendPair.hidden = !model.symmetric;
    if (!model.symmetric) return;
    const unmatched = model.unmatched().length;
    const spaces = model.spacesMatch();
    const faults = [];
    if (unmatched) faults.push(`${unmatched} piece${unmatched === 1 ? " has" : "s have"} no exact match. Only matched pieces are edited as pairs.`);
    if (!spaces.restricted || !spaces.tiles) faults.push("The tiles are not symmetric.");
    if (!spaces.other) faults.push("The blocked or beam-turning squares are not symmetric; change them in the setup JSON.");
    elements.symmetryStatus.textContent = faults.join(" ") || "The board is symmetric.";
    elements.symmetryStatus.className = `check-summary ${faults.length ? "warn" : "ok"}`;
    const { players, pieces } = model.setup;
    const reserving = model.reservingPlayers();
    const sources = unmatched || !spaces.restricted
      ? players.filter((player) => reserving.includes(player) || pieces.some((piece) => piece.owner === player))
      : [];
    const fixes = sources.map((player) => {
      const other = players.find((name) => name !== player);
      const button = Panels.element("button", "button button-action", `Copy ${player} to ${other}`);
      button.type = "button";
      button.title = `Replace all of ${other}'s pieces and one-player tiles with ${player}'s, rotated 180° (can be undone)`;
      button.addEventListener("click", () => applyEdit(model.mirrorFrom(player)));
      return button;
    });
    elements.symmetryFixes.replaceChildren(...fixes);
  }

  function renderCheck() {
    const report = state.check;
    const problems = report?.problems || [];
    const warnings = report?.warnings || [];
    const unplayable = !report?.valid || problems.length > 0;
    elements.start.disabled = unplayable;
    elements.saveBoard.disabled = unplayable || !state.savingSupported;
    elements.saveBoard.title = state.savingSupported ? "" : "Restart the game server to enable saving.";
    let [text, tone] = ["Ready to play.", "ok"];
    if (!report) [text, tone] = ["Checking…", ""];
    else if (problems.length) [text, tone] = ["Fix this before starting or saving:", "bad"];
    else if (warnings.length) [text, tone] = ["Playable, but check this:", "warn"];
    elements.checkSummary.textContent = text;
    elements.checkSummary.className = `check-summary ${tone}`;
    elements.checkList.replaceChildren(
      ...problems.map((message) => Panels.element("li", "problem", message)),
      ...warnings.map((message) => Panels.element("li", "warning", message)),
    );
  }

  function render() {
    const art = artContext();
    elements.layout.hidden = false;
    renderBoard(art);
    renderOverlay();
    renderPalette(art);
    renderSelection(art);
    renderSource();
    renderSymmetry();
    renderHint();
    elements.materialDraw.checked = model.materialDraw();
    elements.undo.disabled = !model.canUndo;
    elements.redo.disabled = !model.canRedo;
    elements.clear.disabled = !model.setup.pieces.length;
    // Never overwrite JSON that is still being written.
    if (!state.jsonEdited) elements.json.value = JSON.stringify(model.setup, null, 2);
  }

  // ----------------------------------------------------------------- dragging

  // Pointer events rather than HTML drag and drop, which does not work with touch.
  // A drag carries a piece from the board (`id` and `piece`) or the palette (`piece`), or a
  // tile from the board (`restriction` with `tile`, `owner`, `x`, `y`) or the palette (without a square).
  function beginDrag(event, item) {
    state.suppressClick = false;
    if (event.button !== 0 || !event.isPrimary || state.drag) return;
    state.drag = { ...item, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, active: false, marked: [] };
  }

  function squareUnder(event) {
    const box = elements.board.getBoundingClientRect();
    const { width, height } = model.setup;
    const x = Math.floor(((event.clientX - box.left) / box.width) * width);
    const y = Math.floor(((event.clientY - box.top) / box.height) * height);
    return x >= 0 && y >= 0 && x < width && y < height ? { x, y } : null;
  }

  function dragMove(event) {
    const drag = state.drag;
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (!drag.active) {
      if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < DRAG_THRESHOLD_PX) return;
      drag.active = true;
      const size = `${elements.board.getBoundingClientRect().width / model.setup.width}px`;
      elements.dragGhost.style.width = size;
      elements.dragGhost.style.height = size;
      elements.dragGhost.replaceChildren(drag.restriction
        ? squareGhost(drag.restriction)
        : PieceArt.icon(drag.piece, artContext(), "ghost-icon"));
      elements.dragGhost.hidden = false;
      if (drag.id !== undefined) drag.source.classList.add("drag-source");
      if (drag.restriction?.x !== undefined) drag.source.classList.add("square-drag-source");
      document.body.classList.add("dragging");
    }
    event.preventDefault();
    elements.dragGhost.style.left = `${event.clientX}px`;
    elements.dragGhost.style.top = `${event.clientY}px`;
    clearDropMarks(drag);
    const square = squareUnder(event);
    if (!square) return;
    const blocked = dropProblem(drag, square);
    const squares = [square];
    if (dropPairs(drag, square)) squares.push(model.oppositeSquare(square.x, square.y));
    drag.marked = squares.map(({ x, y }) => elements.board.children[y * model.setup.width + x]);
    for (const cell of drag.marked) cell.classList.add(blocked ? "drop-bad" : "drop-ok");
  }

  function squareGhost({ owner, tile }) {
    const ghost = Panels.element("div", "square-ghost");
    if (tile) Tiles.paint(ghost, tile, model.tileType(tile));
    if (owner) ghost.append(restrictionTag([owner]));
    return ghost;
  }

  /** The other piece a board piece being dragged would swap places with on `square`, if any. */
  function swapTarget(drag, { x, y }) {
    if (drag.id === undefined) return null;
    const target = model.pieceAt(x, y);
    return target && target.id !== drag.id ? target : null;
  }

  // A piece dropped on another piece, or a tile dropped on another
  // tile, trades places with it. Palette items can only go on free squares.

  /** Why `drag` cannot be dropped on `square`, or "" if it can. */
  function dropProblem(drag, square) {
    const { x, y } = square;
    const { restriction } = drag;
    if (restriction?.x !== undefined) return model.moveRestrictionProblem(restriction.x, restriction.y, x, y);
    if (restriction) return model.tileProblem(restriction.tile, state.owner, x, y);
    if (drag.id === undefined) return model.addProblem(drag.piece.owner, x, y);
    const target = swapTarget(drag, square);
    return target ? model.swapProblem(drag.id, target.id) : model.moveProblem(drag.id, x, y);
  }

  /** Whether dropping `drag` on `square` also changes the opposite square. */
  function dropPairs(drag, square) {
    const { restriction } = drag;
    if (restriction?.x !== undefined) return Boolean(model.restrictionPartner(restriction.x, restriction.y));
    if (restriction) return model.symmetric;
    if (drag.id === undefined) return model.symmetric;
    const target = swapTarget(drag, square);
    return target ? model.swapPairs(drag.id, target.id) : Boolean(model.partner(drag.piece));
  }

  function drop(drag, square) {
    const { x, y } = square;
    const { restriction } = drag;
    if (restriction?.x !== undefined) return model.moveRestriction(restriction.x, restriction.y, x, y);
    // Dropping on a square that already is this tile changes nothing, unlike clicking it.
    if (restriction) return model.liftsTile(restriction.tile, state.owner, x, y) ? {} : model.placeTile(restriction.tile, state.owner, x, y);
    const { kind, owner, orientation } = drag.piece;
    if (drag.id === undefined) return model.add(owner, kind, x, y, orientation);
    const target = swapTarget(drag, square);
    return target ? model.swap(drag.id, target.id) : model.move(drag.id, x, y);
  }

  function clearDropMarks(drag) {
    for (const cell of drag.marked) cell.classList.remove("drop-ok", "drop-bad");
    drag.marked = [];
  }

  function cancelDrag() {
    const drag = state.drag;
    if (!drag) return;
    state.drag = null;
    clearDropMarks(drag);
    drag.source.classList.remove("drag-source", "square-drag-source");
    document.body.classList.remove("dragging");
    elements.dragGhost.hidden = true;
  }

  function dragEnd(event) {
    const drag = state.drag;
    if (!drag || event.pointerId !== drag.pointerId) return;
    cancelDrag();
    if (!drag.active) return; // it was a click
    state.suppressClick = true;
    window.setTimeout(() => { state.suppressClick = false; }, 0);
    const square = squareUnder(event);
    if (!square) return; // dropping outside the board never deletes
    const result = drop(drag, square);
    if (result.id) {
      state.selectedId = result.id;
      state.brush = null;
    }
    applyEdit(result);
  }

  // ----------------------------------------------------------------- keyboard

  function handleKey(event) {
    if (state.drag) {
      if (event.key === "Escape") cancelDrag();
      return;
    }
    if (elements.dialog.open || library.isOpen() || !model.setup) return;
    const target = event.target;
    if (["TEXTAREA", "SELECT"].includes(target?.tagName) || (target?.tagName === "INPUT" && target.type !== "checkbox")) return;
    const key = event.key.toLowerCase();
    const command = event.ctrlKey || event.metaKey;
    if (command && key === "z") travelHistory(event.shiftKey ? model.redo : model.undo);
    else if (command && key === "y") travelHistory(model.redo);
    else if (command || event.altKey) return;
    else if (key === "r") turn(event.shiftKey ? -1 : 1);
    else if (key === "delete" || key === "backspace") removeSelected();
    else if (key === "escape") select(null);
    else return;
    event.preventDefault();
  }

  // ----------------------------------------------------------------- starting

  function hasUnappliedJson(doing) {
    if (!state.jsonEdited) return false;
    elements.advanced.open = true;
    showText(elements.jsonError, `Apply these JSON changes, or close this section to discard them, before ${doing}.`);
    return true;
  }

  function openStartDialog() {
    if (hasUnappliedJson("starting")) return;
    showText(elements.dialogError, "");
    SetupForm.render(elements.playerRows, model.setup.players, state.engines);
    elements.dialog.showModal();
  }

  async function startGame(event) {
    event.preventDefault();
    showText(elements.dialogError, "");
    elements.startConfirm.disabled = true;
    try {
      const controllers = SetupForm.readControllers(elements.playerRows);
      let label = "Custom board";
      if (namedSetup(model.source)) label = elements.edited.hidden ? model.source : `${model.source} (edited)`;
      const game = await request("/games", { setup: model.setup, controllers, board_name: label });
      elements.dialog.close();
      window.location.assign(`/?game=${encodeURIComponent(game.id)}`);
    } catch (error) {
      showText(elements.dialogError, error.message);
    } finally {
      elements.startConfirm.disabled = false;
    }
  }

  // ------------------------------------------------------------- saved boards

  function openSaveDialog() {
    if (hasUnappliedJson("saving")) return;
    showError("");
    const entry = namedSetup(model.source);
    library.open({
      setup: model.setup,
      source: model.source,
      saved: entry?.saved ? entry : null,
      revision: state.loadedRevisions[model.source],
    });
  }

  function boardSaved(board, savedFrom) {
    state.setupsRequest += 1; // a list requested before this save is out of date
    state.setups = [...state.setups.filter((entry) => entry.name !== board.name), board]
      .sort((a, b) => Number(a.saved) - Number(b.saved) || (a.saved ? (a.name < b.name ? -1 : 1) : 0));
    state.loadedRevisions[board.name] = board.revision;
    // Unless another board was loaded meanwhile, this board now goes by the saved name.
    if (model.source === savedFrom) model.renameSource(board.name);
    state.message = { text: `Saved "${board.name}". It is now in the New game list.`, tone: "note" };
    saveDraft();
    render();
  }

  function boardDeleted(name) {
    state.setupsRequest += 1;
    state.setups = state.setups.filter((entry) => !(entry.saved && entry.name === name));
    delete state.loadedRevisions[name];
    model.forgetSource(name);
    state.message = { text: `Deleted "${name}". Save again to keep this board.`, tone: "note" };
    saveDraft();
    render();
  }

  async function deleteBoard() {
    const name = model.source;
    showError("");
    try {
      await library.remove(name, state.loadedRevisions[name] ?? namedSetup(name).revision);
    } catch (error) {
      showError(`Could not delete the board: ${error.message}`);
    }
  }

  /** The library of custom pieces and tiles; a server from before there was one has none. */
  async function loadParts() {
    try {
      const { pieces, tiles, built_in_pieces: builtIn, built_in_royal: royal } = await request("/parts");
      state.parts = { pieces, tiles };
      const builtInPieces = Object.entries(builtIn).map(([name, definition]) => ({ name, definition, royal: royal.includes(name) }));
      model.catalogue = { pieces: [...pieces, ...builtInPieces], tiles };
    } catch (error) {
      if (error.status !== 404) throw error;
    }
  }

  /** Pick up pieces and tiles made on the creator page in another tab. */
  async function refreshParts() {
    const before = JSON.stringify(state.parts);
    try {
      await loadParts();
      if (JSON.stringify(state.parts) === before) return;
      dropUnknownTools();
      if (!state.drag) render();
    } catch {
      // Not urgent; the palette keeps what it had.
    }
  }

  /** Pick up boards saved or deleted in another tab. */
  async function refreshBoards() {
    const ticket = ++state.setupsRequest;
    try {
      const { setups } = await request("/setups");
      if (ticket !== state.setupsRequest || JSON.stringify(setups) === JSON.stringify(state.setups)) return;
      state.setups = setups;
      if (!state.drag) render();
    } catch {
      // Not urgent: saving reports any conflict itself.
    }
  }

  // ------------------------------------------------------------------- set-up

  function connectEvents() {
    elements.source.addEventListener("change", () => loadNamed(elements.source.value));
    elements.reset.addEventListener("click", () => loadNamed(model.source));
    elements.undo.addEventListener("click", () => travelHistory(model.undo));
    elements.redo.addEventListener("click", () => travelHistory(model.redo));
    elements.clear.addEventListener("click", () => {
      model.clear();
      state.message = null;
      boardChanged();
    });
    elements.symmetry.addEventListener("change", () => {
      model.symmetryWanted = elements.symmetry.checked;
      state.message = null;
      saveDraft();
      render();
    });
    elements.saveBoard.addEventListener("click", openSaveDialog);
    elements.deleteBoard.addEventListener("click", deleteBoard);
    window.addEventListener("focus", refreshBoards);
    window.addEventListener("focus", refreshParts);
    elements.showBeams.addEventListener("change", renderOverlay);
    elements.materialDraw.addEventListener("change", () => applyEdit(model.setMaterialDraw(elements.materialDraw.checked)));
    elements.turnLeft.addEventListener("click", () => turn(-1));
    elements.turnRight.addEventListener("click", () => turn(1));
    elements.remove.addEventListener("click", removeSelected);
    elements.json.addEventListener("input", () => { state.jsonEdited = true; });
    elements.applyJson.addEventListener("click", applyJson);
    elements.advanced.addEventListener("toggle", () => {
      if (elements.advanced.open) return;
      state.jsonEdited = false;
      showText(elements.jsonError, "");
      render();
    });
    elements.start.addEventListener("click", openStartDialog);
    elements.dialogForm.addEventListener("submit", startGame);
    for (const button of elements.dialog.querySelectorAll("[data-close]")) {
      button.addEventListener("click", () => elements.dialog.close());
    }
    document.addEventListener("keydown", handleKey);
    window.addEventListener("pointermove", dragMove);
    window.addEventListener("pointerup", dragEnd);
    window.addEventListener("pointercancel", cancelDrag);
    window.addEventListener("blur", cancelDrag);
  }

  async function init() {
    if (typeof BoardLibrary === "undefined") {
      showError("The game server is older than this page. Restart it (python3 -m laserchess.server), then reload.");
      return;
    }
    library = BoardLibrary.create({ request, onSaved: boardSaved, onDeleted: boardDeleted });
    try {
      const [engineData, setupData] = await Promise.all([request("/engines"), request("/setups"), loadParts()]);
      state.engines = engineData.saved;
      state.setups = setupData.setups;
      state.defaultName = setupData.default;
      state.savingSupported = setupData.setups.some((entry) => entry.saved !== undefined);

      const draft = readDraft();
      if (draft?.setup) {
        const report = await request("/setups/check", { setup: draft.setup });
        if (report.valid) {
          model.load(draft.setup, namedSetup(draft.source) ? draft.source : null);
          model.symmetryWanted = draft.symmetric === true;
          Object.assign(state.loadedRevisions, draft.revisions);
        }
      }
      const url = new URL(window.location.href);
      const asked = url.searchParams.get("setup");
      if (asked && namedSetup(asked)) {
        state.loadedRevisions[asked] = namedSetup(asked).revision;
        model.load(namedSetup(asked).setup, asked); // undo returns to the draft
      }
      else if (asked) showError(`There is no board called "${asked}".`);
      if (asked) {
        // Forget the parameter, so coming back here shows the edits instead of starting over.
        url.searchParams.delete("setup");
        window.history.replaceState({}, "", url);
      }
      if (!model.setup) model.load(namedSetup(state.defaultName).setup, state.defaultName);
    } catch (error) {
      showError(`Could not load the board editor: ${error.message}`);
      return;
    }
    connectEvents();
    boardChanged();
  }

  init();
})();
