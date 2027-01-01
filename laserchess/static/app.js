"use strict";

const elements = {
  form: document.querySelector("#load-form"),
  gameIdInput: document.querySelector("#game-id"),
  newGame: document.querySelector("#new-game"),
  emptyNewGame: document.querySelector("#empty-new-game"),
  refresh: document.querySelector("#refresh"),
  notice: document.querySelector("#notice"),
  layout: document.querySelector("#game-layout"),
  empty: document.querySelector("#empty-state"),
  allGames: document.querySelector("#all-games"),
  board: document.querySelector("#board"),
  boardStage: document.querySelector("#board-stage"),
  boardOverlay: document.querySelector("#board-overlay"),
  boardTitle: document.querySelector("#board-title"),
  pieceGuide: document.querySelector("#piece-guide"),
  tileGuide: document.querySelector("#tile-guide"),
  turnChip: document.querySelector("#turn-chip"),
  undo: document.querySelector("#undo"),
  hintTools: document.querySelector("#hint-tools"),
  hintButton: document.querySelector("#hint"),
  hintEngine: document.querySelector("#hint-engine"),
  engineError: document.querySelector("#engine-error"),
  engineErrorText: document.querySelector("#engine-error-text"),
  engineRetry: document.querySelector("#engine-retry"),
  engineForfeit: document.querySelector("#engine-forfeit"),
  hintResult: document.querySelector("#hint-result"),
  hintText: document.querySelector("#hint-text"),
  hintStats: document.querySelector("#hint-stats"),
  hintPlay: document.querySelector("#hint-play"),
  hintDismiss: document.querySelector("#hint-dismiss"),
  playback: document.querySelector("#playback"),
  pause: document.querySelector("#pause"),
  step: document.querySelector("#step"),
  speed: document.querySelector("#speed"),
  turnNumber: document.querySelector("#turn-number"),
  playerMarker: document.querySelector("#player-marker"),
  currentPlayer: document.querySelector("#current-player"),
  turnMessage: document.querySelector("#turn-message"),
  turnState: document.querySelector("#turn-state"),
  selectedName: document.querySelector("#selected-name"),
  selectedOrientation: document.querySelector("#selected-orientation"),
  selectionHint: document.querySelector("#selection-hint"),
  selectedActionHint: document.querySelector("#selected-action-hint"),
  actions: document.querySelector("#piece-actions"),
  rotateCcw: document.querySelector("#rotate-ccw"),
  rotateCw: document.querySelector("#rotate-cw"),
  rotateCcwPreview: document.querySelector("#rotate-ccw-preview"),
  rotateCwPreview: document.querySelector("#rotate-cw-preview"),
  inspectorName: document.querySelector("#inspector-name"),
  inspector: document.querySelector("#inspector"),
  lastAction: document.querySelector("#last-action"),
  actionDetail: document.querySelector("#action-detail"),
  analysisPanel: document.querySelector("#analysis-panel"),
  analysis: document.querySelector("#analysis"),
  history: document.querySelector("#history"),
  gameIdDisplay: document.querySelector("#game-id-display"),
  copyId: document.querySelector("#copy-id"),
  materialRule: document.querySelector("#material-rule"),
  boardSize: document.querySelector("#board-size"),
  playersList: document.querySelector("#players-list"),
  changePlayers: document.querySelector("#change-players"),
  dialog: document.querySelector("#new-game-dialog"),
  dialogForm: document.querySelector("#new-game-form"),
  dialogEyebrow: document.querySelector("#dialog-eyebrow"),
  setupField: document.querySelector("#setup-field"),
  setupSource: document.querySelector("#setup-source"),
  setupDescription: document.querySelector("#setup-description"),
  editBoard: document.querySelector("#edit-board"),
  playerRows: document.querySelector("#player-rows"),
  dialogError: document.querySelector("#dialog-error"),
  startGame: document.querySelector("#start-game"),
};

const arrows = ["↑", "→", "↓", "←"];
const POLL_MS = 5000;
const OFFLINE_MESSAGE = "Cannot reach the game server. Games are saved; this page carries on when it is back.";
const RESTART_MESSAGE = "The game server is older than this page. Restart it (python3 -m laserchess.server), then reload.";
const state = {
  game: null,
  actions: [],
  history: [],
  selectedId: null,
  inspectedId: null,
  hoveredId: null,
  busy: false,
  engines: null,
  setups: null,
  defaultSetupName: null,
  optionsRequest: null,
  dialogGame: null,
  joinRequest: 0,
  connectionError: false,
  offline: false, // the server could not be reached
  engineBackoff: false, // the last engine request got no response, so retry at the polling pace
  opening: null, // the game id being opened, until it is on screen
  gameList: null,
  engineTimer: null,
  engineTimerKey: null,
  // Work in progress is keyed by position, so it stops counting once the game moves on.
  thinking: new Set(),
  failedKey: null,
  hint: null,
  hintPendingKey: null,
};

function showError(message) {
  elements.notice.textContent = message;
  elements.notice.hidden = !message;
  state.connectionError = false;
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(typeof Account === "undefined" ? {} : Account.headers()),
        ...options.headers,
      },
    });
  } catch {
    throw new Error(OFFLINE_MESSAGE); // no status: there was no response
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `Request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return payload;
}

function gamePath(gameId, suffix = "") {
  return `/games/${encodeURIComponent(gameId)}${suffix}`;
}

function post(path, body) {
  return request(path, { method: "POST", body: JSON.stringify(body) });
}

function setGameIdInUrl(gameId) {
  elements.gameIdInput.value = gameId;
  const url = new URL(window.location.href);
  url.searchParams.set("game", gameId);
  window.history.replaceState({}, "", url);
}

function positionKey() {
  return state.game ? `${state.game.id}:${state.game.revision}` : null;
}

function controllerOf(player) {
  return state.game?.controllers?.[player] || { type: "human" };
}

function isEngineTurn() {
  return Boolean(state.game && !state.game.game_over && controllerOf(state.game.current_player).type === "engine");
}

function isThinking() {
  return state.thinking.has(positionKey());
}

function describeController(player) {
  const controller = controllerOf(player);
  if (controller.type === "engine") return `${controller.name || controller.engine} engine`;
  if (controller.account) return isMine(player) ? `${controller.account} (you)` : controller.account;
  return "guest";
}

/** Whether the logged-in player sits on this side. */
function isMine(player) {
  return typeof Account !== "undefined" && Account.isMe(controllerOf(player).account);
}

/** A human side that belongs to someone else's account, so this page cannot move for it. */
function isOthersSide(player) {
  const controller = controllerOf(player);
  return controller.type === "human" && Boolean(controller.account) && !isMine(player);
}

/** Players who may take back moves: anyone, unless accounts sit in the game. */
function mayUndo() {
  const seated = state.game.players.filter((player) => controllerOf(player).account);
  return !seated.length || seated.some(isMine);
}

function findPiece(id) {
  return state.game.pieces.find((piece) => piece.id === id);
}

/** For background updates: an error they show is cleared by the next one that works. */
function showBackgroundError(message) {
  if (!message && !state.connectionError) return;
  showError(message);
  state.connectionError = Boolean(message);
}

async function fetchView(gameId, query = "") {
  try {
    return await request(`${gamePath(gameId, "/view")}${query}`);
  } catch (error) {
    if (error.status === 404 && error.message === "Resource not found.") throw new Error(RESTART_MESSAGE);
    throw error;
  }
}

function showView(view) {
  const { state: game, actions, history } = view;
  if (state.game?.id !== game.id) {
    state.inspectedId = null;
    state.selectedId = null;
  }
  state.game = game;
  // The server would refuse moves for another player's side, so do not offer them.
  state.actions = isOthersSide(game.current_player) ? [] : actions;
  state.history = history;
  if (!actions.some((action) => action.piece_id === state.selectedId)) state.selectedId = null;
  render();
  scheduleEngineTurn();
}

/** Open a game, replacing whichever one is shown. */
async function openGame(gameId) {
  if (!gameId) throw new Error("Enter a game ID to join.");
  const ticket = ++state.joinRequest;
  let view;
  try {
    view = await fetchView(gameId);
  } catch (error) {
    if (ticket === state.joinRequest) {
      // With no response, keep trying: the server may be restarting.
      state.opening = error.status === undefined && error.message === OFFLINE_MESSAGE ? gameId : null;
    }
    throw error;
  }
  if (ticket !== state.joinRequest) return; // a later request to open a game wins
  state.opening = null;
  state.offline = false;
  state.gameList?.hide();
  setGameIdInUrl(view.state.id);
  showError("");
  showView(view);
  elements.turnChip.textContent = "UPDATED JUST NOW";
}

/** Bring the game on screen up to date; does nothing if it has not changed. */
async function refreshGame() {
  if (!state.game) return;
  const { id, version } = state.game;
  try {
    const view = await fetchView(id, `?since=${version}`);
    if (state.game.id !== id) return;
    if (state.offline) {
      state.offline = false;
      renderControls();
      scheduleEngineTurn();
    }
    if (state.connectionError) showError("");
    // Responses can arrive out of order, so never step back to an older version.
    if (!view.unchanged && view.state.version > state.game.version) showView(view);
  } catch (error) {
    if (state.game.id !== id) return;
    if (error.status === undefined) {
      state.offline = true;
      renderControls();
    }
    showBackgroundError(error.message);
  }
}

/** Send a change to the game on screen. Returns whether it was accepted. */
async function changeGame(suffix, body) {
  if (state.busy || !state.game) return false;
  const { id } = state.game;
  state.busy = true;
  showError("");
  renderControls();
  let accepted = false;
  try {
    await post(gamePath(id, suffix), body);
    accepted = true;
  } catch (error) {
    showError(error.status === 409 ? "The game changed in the meantime. Check the board and try again." : error.message);
  }
  await refreshGame();
  state.busy = false;
  renderControls();
  return accepted;
}

// ---------------------------------------------------------------- engine turns

function cancelEngineTurn() {
  window.clearTimeout(state.engineTimer);
  state.engineTimer = null;
  state.engineTimerKey = null;
}

function scheduleEngineTurn() {
  const key = positionKey();
  if (!isEngineTurn() || state.game.paused || isThinking() || state.failedKey === key) {
    cancelEngineTurn();
    return;
  }
  const delay = state.offline || state.engineBackoff ? Math.max(POLL_MS, state.game.delay_ms) : state.game.delay_ms;
  const timerKey = `${key}:${delay}`;
  if (state.engineTimerKey === timerKey) return;
  cancelEngineTurn();
  state.engineTimerKey = timerKey;
  state.engineTimer = window.setTimeout(runEngineTurn, delay);
}

async function runEngineTurn() {
  cancelEngineTurn();
  if (!isEngineTurn() || isThinking()) return;
  const key = positionKey();
  const { id, revision } = state.game;
  state.thinking.add(key);
  renderControls();
  try {
    await post(gamePath(id, "/engine-move"), { revision });
    state.engineBackoff = false;
  } catch (error) {
    // 409: the game was changed or another tab already moved; just pick up the new state.
    if (error.status === undefined) {
      state.offline = true; // keep trying, so play resumes by itself after a restart
      state.engineBackoff = true;
      showBackgroundError(error.message);
    } else if (error.status !== 409 && key === positionKey()) {
      state.failedKey = key; // wait for Retry instead of repeating the same failure
      showError(error.message);
    }
  }
  // Reloading also clears the offline state, once the server answers again.
  await refreshGame();
  state.thinking.delete(key);
  renderControls();
  scheduleEngineTurn();
}

async function togglePause() {
  if (state.failedKey === positionKey()) {
    state.failedKey = null;
    showError("");
    if (!state.game.paused) {
      await runEngineTurn();
      return;
    }
  }
  await changeGame("/playback", { paused: !state.game.paused });
}

async function stepEngine() {
  const { id, turn } = state.game;
  if (!state.game.paused && !(await changeGame("/playback", { paused: true }))) return;
  // Do nothing if the turn was played while pausing: that already was the step.
  if (state.game.id !== id || state.game.turn !== turn) return;
  state.failedKey = null;
  showError("");
  await runEngineTurn();
}

// ----------------------------------------------------------------------- hints

function currentHint() {
  return state.hint?.key === positionKey() ? state.hint : null;
}

async function askForHint() {
  if (state.game.rated && isMine(state.game.current_player)
      && !window.confirm("Using a hint makes this game unrated. Ask for one anyway?")) return;
  const key = positionKey();
  const { id, revision } = state.game;
  const engine = elements.hintEngine.value;
  state.hintPendingKey = key;
  state.hint = null;
  showError("");
  renderOverlay();
  renderControls();
  try {
    const { action, stats } = await post(gamePath(id, "/engine-move"), { name: engine, apply: false, revision });
    if (key === positionKey()) state.hint = { key, action, engine, stats };
  } catch (error) {
    if (error.status !== 409 && key === positionKey()) showError(error.message);
  }
  if (state.hintPendingKey === key) state.hintPendingKey = null;
  renderOverlay();
  renderControls();
}

// ----------------------------------------------------------------------- board

function pieceAt(x, y) {
  return state.game.pieces.find((piece) => piece.x === x && piece.y === y);
}

function playerColor(owner) {
  return PieceArt.color(state.game.players, owner).name;
}

function describeBeams(piece) {
  return PieceArt.outcomes(state.game.piece_types[piece.kind], piece.orientation)
    .map((result) => `A beam from the ${PieceArt.SIDES[result.side]} ${PieceArt.describe(result)}.`)
    .join(" ");
}

function axisLabel(axis, value) {
  const label = Panels.element("span", `axis axis-${axis}`, String(value));
  label.setAttribute("aria-hidden", "true");
  return label;
}

function renderBoard() {
  const { width, height, spaces } = state.game;
  const spacesByPosition = new Map(spaces.map((space) => [`${space.x},${space.y}`, space]));
  const legalMoves = new Set(
    state.actions
      .filter((action) => action.type === "move" && action.piece_id === state.selectedId)
      .map((action) => `${action.x},${action.y}`),
  );
  const legalSwapTargets = new Set(
    state.actions
      .filter((action) => action.type === "swap" && action.piece_id === state.selectedId)
      .map((action) => action.target_id),
  );
  // Re-rendering replaces the buttons, so put keyboard focus back on the same square.
  const focusedSquare = [...elements.board.children].indexOf(document.activeElement);
  elements.board.style.gridTemplateColumns = `repeat(${width}, minmax(0, 1fr))`;
  elements.board.style.gridTemplateRows = `repeat(${height}, minmax(0, 1fr))`;
  elements.boardStage.style.setProperty("--ratio", String(width / height));
  elements.board.setAttribute("aria-rowcount", String(height));
  elements.board.setAttribute("aria-colcount", String(width));
  state.hoveredId = null;
  const cells = [];

  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const position = `${x},${y}`;
      const piece = pieceAt(x, y);
      const space = spacesByPosition.get(position);
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = `square ${(x + y) % 2 ? "dark" : "light"}`;
      cell.setAttribute("role", "gridcell");
      const restrictionText = space?.allowed_owners
        ? `; only ${space.allowed_owners.join(" or ")} may enter`
        : "";
      const tile = space?.tile && state.game.tile_types[space.tile];
      const tileText = tile ? `; ${Panels.kindName(space.tile)} tile. ${Tiles.describe(tile, state.game.players, space.allowed_owners?.[0]).join(" ")}` : "";
      const pieceText = piece ? `, ${Panels.pieceName(piece)}. ${describeBeams(piece)}` : "";
      cell.setAttribute("aria-label", `Square ${x}, ${y}${pieceText}${restrictionText}${tileText}`);
      if (tile) {
        Tiles.paint(cell, space.tile, tile);
        cell.title = [`${Panels.kindName(space.tile)} tile`, ...Tiles.describe(tile, state.game.players, space.allowed_owners?.[0])].join("\n");
      }
      if (space) cell.classList.add("special");
      if (space?.blocks_movement) cell.classList.add("blocked");
      if (space?.allowed_owners) cell.classList.add("restricted");
      if (piece?.owner === state.game.current_player && state.actions.length) cell.classList.add("selectable");
      if (piece && piece.id === state.selectedId) cell.classList.add("selected");
      if (legalMoves.has(position)) cell.classList.add("legal");
      if (piece && legalSwapTargets.has(piece.id)) cell.classList.add("swappable");

      if (piece) {
        cell.append(PieceArt.icon(piece, state.game));
        const inspect = () => {
          state.hoveredId = piece.id;
          renderInspector();
        };
        const stopInspecting = () => {
          if (state.hoveredId !== piece.id) return;
          state.hoveredId = null;
          renderInspector();
        };
        cell.addEventListener("mouseenter", inspect);
        cell.addEventListener("focus", inspect);
        cell.addEventListener("mouseleave", stopInspecting);
        cell.addEventListener("blur", stopInspecting);
      }
      if (x === 0) cell.append(axisLabel("y", y));
      if (y === height - 1) cell.append(axisLabel("x", x));
      if (space?.allowed_owners) {
        const restriction = document.createElement("span");
        restriction.className = "space-restriction";
        if (space.allowed_owners.length === 1) restriction.classList.add(PieceArt.color(state.game.players, space.allowed_owners[0]).name);
        restriction.textContent = space.allowed_owners.map((owner) => owner.slice(0, 1).toUpperCase()).join("/");
        restriction.title = `Only ${space.allowed_owners.join(" or ")} may enter`;
        cell.append(restriction);
      }

      cell.addEventListener("click", () => handleSquareClick(x, y));
      cells.push(cell);
    }
  }
  elements.board.replaceChildren(...cells);
  if (focusedSquare >= 0) cells[focusedSquare]?.focus({ preventScroll: true });
}

function renderOverlay() {
  elements.boardOverlay.setAttribute("viewBox", `0 0 ${state.game.width} ${state.game.height}`);
  elements.boardOverlay.replaceChildren(...PieceArt.overlay(state.game, currentHint()?.action));
}

function renderPieceGuide() {
  const { piece_types: types, players } = state.game;
  const items = Object.keys(types).map((kind) => {
    const sample = { kind, owner: players[0], orientation: 0 };
    return Panels.element("span", "guide-piece", PieceArt.icon(sample, state.game, "guide-icon"), Panels.kindName(kind));
  });
  elements.pieceGuide.replaceChildren(...items);
  // Only the tiles that are on the board.
  const used = Object.entries(state.game.tile_types ?? {}).filter(([name]) => state.game.spaces.some((space) => space.tile === name));
  elements.tileGuide.hidden = !used.length;
  elements.tileGuide.replaceChildren(...used.map(([name, tile]) => Panels.element(
    "div",
    "tile-rule",
    Tiles.icon(name, tile),
    Panels.element("div", "", Panels.element("strong", "", Panels.kindName(name)), ...Tiles.describe(tile, players).map((line) => Panels.element("p", "", line))),
  )));
}

// ---------------------------------------------------------------- side panels

function renderInspector() {
  const piece = [state.hoveredId, state.selectedId, state.inspectedId].map(findPiece).find(Boolean);
  if (!piece) {
    elements.inspectorName.textContent = "Point at any piece";
    const help = "Hover over, tap or tab to a piece to see what a beam from each side would do.";
    elements.inspector.replaceChildren(Panels.element("p", "muted inspector-help", help));
    return;
  }
  elements.inspectorName.textContent = Panels.pieceName(piece);
  const cases = PieceArt.outcomes(state.game.piece_types[piece.kind], piece.orientation).map((result) =>
    Panels.element(
      "div",
      `beam-case ${result.effect}`,
      PieceArt.diagram(piece, state.game, result),
      Panels.element("strong", "", `From ${PieceArt.SIDES[result.side]}`),
      Panels.element("span", "", PieceArt.describe(result)),
    ));
  elements.inspector.replaceChildren(...cases);
}

function renderSelection() {
  const game = state.game;
  const selected = findPiece(state.selectedId);
  const type = selected ? game.piece_types[selected.kind] : null;
  elements.selectedName.textContent = selected ? Panels.pieceName(selected) : "Choose a piece";
  // Only a laser has a single direction it faces; for other pieces the glyph shows it.
  elements.selectedOrientation.hidden = !type?.fire;
  if (type?.fire) {
    const shots = PieceArt.fireDirections(type, selected.orientation);
    elements.selectedOrientation.textContent = `${shots.map((shot) => arrows[shot]).join("")} fires ${shots.map((shot) => PieceArt.SIDES[shot]).join(" + ")}`
      + (type.fire_when === "acting" ? " when it acts" : "");
  }
  elements.selectionHint.hidden = Boolean(selected);
  elements.selectedActionHint.hidden = !type?.swap;
  if (type?.swap) elements.selectedActionHint.textContent = "Click an adjacent non-switch piece to swap positions.";
  elements.actions.hidden = !selected;
  for (const [direction, offset, button, preview] of [
    ["ccw", 3, elements.rotateCcw, elements.rotateCcwPreview],
    ["cw", 1, elements.rotateCw, elements.rotateCwPreview],
  ]) {
    const allowed = state.actions.some(
      (action) => action.type === "rotate" && action.piece_id === selected?.id && action.direction === direction,
    );
    button.hidden = !allowed;
    button.disabled = !allowed || state.busy;
    const turned = allowed ? [PieceArt.icon({ ...selected, orientation: (selected.orientation + offset) % 4 }, game, "preview-icon")] : [];
    preview.replaceChildren(...turned);
  }
}

function renderTurn() {
  const game = state.game;
  const shown = game.game_over ? game.winner : game.current_player;
  elements.playerMarker.className = `player-marker ${shown ? playerColor(shown) : "neutral"}`;
  elements.currentPlayer.textContent = !game.game_over ? game.current_player : game.winner ? `${game.winner} wins` : "Draw";
  elements.turnNumber.textContent = `#${game.turn}`;

  let [message, badge] = ["Your move is ready", "YOUR MOVE"];
  const outcome = game.match_outcome;
  if (game.game_over) {
    const why = {
      repetition: "Drawn: the position occurred three times",
      "move-limit": `Drawn: ${game.draw_after_quiet_moves} moves without a piece destroyed`,
      "mutual-destruction": "Drawn: both kings destroyed",
      "insufficient-material": "Drawn: insufficient material, nothing can be destroyed any more",
      "tile-win": `${game.winner} won on a tile`,
      "engine-error": `Engine error: ${game.current_player} lost`,
    }[game.end_reason] || "Game complete";
    [message, badge] = [outcome ? `${why}, recorded on the leaderboard` : why, "GAME OVER"];
  } else if (isOthersSide(game.current_player)) {
    [message, badge] = [`Waiting for ${controllerOf(game.current_player).account} to move`, "THEIR MOVE"];
  } else if (isEngineTurn()) {
    const controller = controllerOf(game.current_player);
    const engine = controller.name || controller.engine;
    if (state.offline) [message, badge] = ["Continues when the server is back", "OFFLINE"];
    else if (isThinking()) [message, badge] = [`The ${engine} engine is choosing a move`, "THINKING…"];
    else if (state.failedKey === positionKey()) [message, badge] = ["The engine could not move", "ERROR"];
    else if (game.paused && outcome) {
      // Only reached when an engine game stops without the rules ending it.
      [message, badge] = ["Drawn with no legal move, recorded on the leaderboard", "MATCH OVER"];
    } else if (game.paused) [message, badge] = ["Press Resume, or Step for one move", "PAUSED"];
    else [message, badge] = [`The ${engine} engine is playing this side`, "ENGINE"];
  } else if (!state.actions.length) {
    [message, badge] = ["Waiting for a legal action", "WAITING"];
  } else if (game.paused && game.players.some((player) => controllerOf(player).type === "engine")) {
    message = "Engines are paused";
  }
  elements.turnMessage.textContent = message;
  elements.turnState.textContent = badge;
  elements.turnState.classList.toggle("over", game.game_over);
  elements.turnState.classList.toggle("engine", isEngineTurn());
}

function renderToolbar() {
  const game = state.game;
  const engineTurn = isEngineTurn();
  const thinking = isThinking();
  const anyEngine = game.players.some((player) => controllerOf(player).type === "engine");

  elements.undo.disabled = state.busy || game.turn === 0 || !mayUndo();
  elements.undo.title = mayUndo() ? "Take back your last move and any engine replies to it" : "Only the players in this game can take back moves";

  const othersTurn = isOthersSide(game.current_player);
  elements.hintTools.hidden = game.game_over || engineTurn || othersTurn || !elements.hintEngine.options.length;
  const searching = state.hintPendingKey === positionKey();
  elements.hintButton.disabled = state.busy || searching || !state.actions.length;
  elements.hintButton.textContent = searching ? "Thinking…" : "Hint";
  elements.hintEngine.disabled = searching;
  const hint = currentHint();
  elements.hintResult.hidden = !hint;
  if (hint) {
    elements.hintText.textContent = `${hint.engine} suggests ${Panels.suggestionText(game, hint.action)}`;
    elements.hintStats.textContent = Panels.statsLine(hint.stats);
    elements.hintPlay.disabled = state.busy;
  }

  const failure = game.game_over ? null : game.engine_error;
  elements.engineError.hidden = !failure;
  if (failure) elements.engineErrorText.textContent = `${failure.player}: ${failure.message}`;
  elements.engineRetry.disabled = state.busy;
  elements.engineForfeit.disabled = state.busy;

  elements.playback.hidden = !anyEngine;
  const failed = engineTurn && state.failedKey === positionKey();
  elements.pause.textContent = failed ? "Retry" : game.paused ? "▶ Resume" : "⏸ Pause";
  elements.pause.disabled = state.busy || game.game_over;
  elements.step.disabled = state.busy || !engineTurn || thinking;
  const delay = String(game.delay_ms);
  if (![...elements.speed.options].some((option) => option.value === delay)) {
    elements.speed.add(new Option(`${game.delay_ms / 1000} s`, delay));
  }
  elements.speed.value = delay;
  elements.speed.disabled = state.busy;
}

function renderControls() {
  if (!state.game) return;
  renderTurn();
  renderToolbar();
  renderSelection();
  elements.changePlayers.disabled = state.busy;
}

/** A rating change as shown: whole points, with a sign. */
function ratingChange(value) {
  const points = Math.round(value);
  return points > 0 ? `+${points}` : points < 0 ? `−${-points}` : "±0";
}

/** A rated game's stakes for one side: its rating now, and what each result would do to it. */
function stakesLine(stakes) {
  const line = Panels.element("div", "side-stakes");
  const rating = Panels.element("span", "stakes-rating", `${Math.round(stakes.rating)}`);
  rating.title = `Rating now, after ${stakes.rated_games} rated ${stakes.rated_games === 1 ? "match" : "matches"}`;
  line.append(rating);
  for (const [result, label] of [["win", "Win"], ["draw", "Draw"], ["loss", "Loss"]]) {
    const value = Panels.element("strong", `stakes-${result}`, ratingChange(stakes[result]));
    const part = Panels.element("span", "stakes-part", `${label} `, value);
    part.title = `${label}: ${stakes[result] > 0 ? "+" : ""}${stakes[result].toFixed(1)} rating points`;
    line.append(part);
  }
  if (stakes.provisional) {
    const few = Panels.element("span", "stakes-few", "few games");
    few.title = "Under 20 rated matches, results move this rating twice as much.";
    line.append(few);
  }
  return line;
}

function renderPlayers() {
  const game = state.game;
  const stakes = game.rating_stakes || {};
  const rows = game.players.map((player) => {
    const count = game.pieces.filter((piece) => piece.owner === player).length;
    const marker = Panels.element("span", `player-marker ${playerColor(player)}`);
    const name = Panels.element("span", "side-name", player);
    const role = Panels.element("span", "side-role", `${describeController(player)} · ${count} piece${count === 1 ? "" : "s"}`);
    if (controllerOf(player).account) role.classList.add("side-account");
    const row = Panels.element("div", "side-row", marker, name, role);
    return stakes[player] ? Panels.element("div", "side-block", row, stakesLine(stakes[player])) : row;
  });
  const rated = Panels.element("p", `rated-note${game.rated ? " rated" : ""}`);
  if (game.match_outcome) rated.textContent = "Rated: the result is on the leaderboard.";
  else if (game.rated && game.rating_stakes) rated.textContent = "Rated: the result will count on the leaderboard. Rating changes as they stand now; other games finishing first can shift them.";
  else if (game.rated) rated.textContent = "Rated: the result will count on the leaderboard.";
  else rated.textContent = "Unrated. Only games between logged-in players and saved engines, from the first move without undo or hints, are rated.";
  elements.playersList.replaceChildren(...rows, rated);
}

function renderLastAction() {
  const last = state.history[state.history.length - 1];
  if (!last) {
    elements.lastAction.textContent = "No moves yet";
    elements.actionDetail.textContent = "Your game activity will appear here.";
    return;
  }
  elements.lastAction.textContent = `${last.player}: ${Panels.actionText(last)}`;
  const details = [last.engine ? `Played by the ${last.engine} engine` : "Played by a human"];
  details.push(...(last.tiles ?? []).map(Tiles.eventText));
  if (last.destroyed.length) details.push(`destroyed ${last.destroyed.map(Panels.pieceName).join(", ")}`);
  else if (!last.tiles?.some((event) => event.effect === "destroy")) details.push("nothing destroyed");
  elements.actionDetail.textContent = details.join(" · ");
}

function render() {
  const game = state.game;
  elements.empty.hidden = true;
  elements.allGames.hidden = false;
  elements.layout.hidden = false;
  elements.boardTitle.textContent = `${game.width} × ${game.height} board`;
  elements.gameIdDisplay.textContent = game.id;
  elements.materialRule.hidden = game.insufficient_material_draw !== false;
  elements.boardSize.textContent = `${game.width} × ${game.height}`;
  renderBoard();
  renderOverlay();
  renderPieceGuide();
  renderInspector();
  renderControls();
  renderPlayers();
  renderLastAction();
  elements.analysisPanel.hidden = !Panels.renderAnalysis(elements.analysis, state.history, game.players);
  Panels.renderHistory(elements.history, state.history, game.players);
}

async function performAction(action) {
  if (state.busy || !state.game) return;
  const body = { ...action, revision: state.game.revision };
  await changeGame("/actions", body);
}

function handleSquareClick(x, y) {
  const clicked = pieceAt(x, y);
  const swap = clicked && state.actions.find(
    (action) => action.type === "swap" && action.piece_id === state.selectedId && action.target_id === clicked.id,
  );
  if (swap) {
    performAction(swap);
    return;
  }
  if (clicked) {
    state.inspectedId = clicked.id;
    if (clicked.owner === state.game.current_player && state.actions.length) {
      state.selectedId = clicked.id === state.selectedId ? null : clicked.id;
      render();
    } else {
      renderInspector();
    }
    return;
  }
  const move = state.actions.find(
    (action) => action.type === "move" && action.piece_id === state.selectedId && action.x === x && action.y === y,
  );
  if (move) performAction(move);
}

elements.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await openGame(elements.gameIdInput.value.trim());
  } catch (error) {
    showError(error.message);
  }
});

function showDialogError(message) {
  elements.dialogError.textContent = message;
  elements.dialogError.hidden = !message;
}

function renderSetupOptions() {
  SetupForm.fillBoards(elements.setupSource, state.setups, state.defaultSetupName);
}

function chosenSetup() {
  return state.setups.find((entry) => entry.name === elements.setupSource.value);
}

function renderSetupDescription() {
  const entry = chosenSetup();
  elements.setupDescription.textContent = entry.description || (entry.saved ? "A board you saved." : "");
  elements.editBoard.setAttribute("href", `/editor?setup=${encodeURIComponent(entry.name)}`);
}

function renderPlayerRows() {
  showDialogError("");
  const game = state.dialogGame;
  const players = game ? game.players : chosenSetup().setup.players;
  SetupForm.render(elements.playerRows, players, state.engines, game?.controllers);
}

/** Saved boards can change at any time, so this runs whenever the new-game form opens. */
async function refreshSetups() {
  const { setups, default: defaultName } = await request("/setups");
  state.setups = setups;
  state.defaultSetupName = defaultName;
  renderSetupOptions();
}

function loadGameOptions() {
  const account = typeof Account === "undefined" ? null : Account.ready;
  state.optionsRequest ??= Promise.all([request("/engines"), request("/setups"), account])
    .then(([engineData, setupData]) => {
      state.engines = engineData.saved.filter((engine) => !engine.error);
      state.setups = setupData.setups;
      state.defaultSetupName = setupData.default;
      renderSetupOptions();
      elements.hintEngine.replaceChildren(...state.engines.map((engine) => new Option(engine.name, engine.name)));
      // The strongest built-in engine gives the most useful advice.
      const preferred = state.engines.find((engine) => engine.engine === "alphabeta") || state.engines[0];
      if (preferred) elements.hintEngine.value = preferred.name;
      renderControls();
    })
    .catch((error) => {
      state.optionsRequest = null; // allow another attempt
      throw error;
    });
  return state.optionsRequest;
}

/** Open the side chooser for a new game, or for `game` to change who plays it. */
async function openDialog({ game = null } = {}) {
  showError("");
  state.optionsRequest = null; // engines may have been created or removed since
  try {
    await loadGameOptions();
    if (!game) await refreshSetups();
  } catch (error) {
    showError(`Could not load game options: ${error.message}`);
    return;
  }
  state.dialogGame = game;
  elements.setupField.hidden = Boolean(game);
  elements.setupDescription.hidden = Boolean(game);
  elements.editBoard.hidden = Boolean(game);
  elements.dialogEyebrow.textContent = game ? "CURRENT GAME" : "NEW GAME";
  elements.startGame.textContent = game ? "Apply changes" : "Start game ↗";
  elements.setupSource.value = state.defaultSetupName;
  elements.playerRows.replaceChildren();
  renderSetupDescription();
  renderPlayerRows();
  if (!elements.dialog.open) elements.dialog.showModal();
}

async function submitDialog(event) {
  event.preventDefault();
  showDialogError("");
  elements.startGame.disabled = true;
  try {
    const controllers = SetupForm.readControllers(elements.playerRows);
    const current = state.dialogGame;
    if (current) {
      if (Object.keys(controllers).length) await post(gamePath(current.id, "/controllers"), { controllers });
      elements.dialog.close();
      state.failedKey = null;
      showError("");
      await refreshGame();
      return;
    }
    const body = { controllers, setup_name: elements.setupSource.value };
    const game = await post("/games", body);
    elements.dialog.close();
    await openGame(game.id).catch((error) => showError(error.message));
  } catch (error) {
    showDialogError(error.message);
  } finally {
    elements.startGame.disabled = false;
  }
}

elements.newGame.addEventListener("click", () => openDialog());
elements.emptyNewGame.addEventListener("click", () => openDialog());
elements.changePlayers.addEventListener("click", () => openDialog({ game: state.game }));
elements.setupSource.addEventListener("change", () => {
  renderSetupDescription();
  renderPlayerRows();
});
elements.dialogForm.addEventListener("submit", submitDialog);
for (const button of elements.dialog.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => elements.dialog.close());
}
elements.refresh.addEventListener("click", async () => {
  if (!state.game) return;
  await refreshGame();
  if (!state.connectionError) elements.turnChip.textContent = "UPDATED JUST NOW";
});
elements.undo.addEventListener("click", () => {
  if (state.game.rated && !window.confirm("Taking back a move makes this game unrated. Undo anyway?")) return;
  changeGame("/undo", { revision: state.game.revision });
});
elements.hintButton.addEventListener("click", askForHint);
elements.hintPlay.addEventListener("click", () => {
  const hint = currentHint();
  if (hint) performAction(hint.action);
});
elements.hintDismiss.addEventListener("click", () => {
  state.hint = null;
  renderOverlay();
  renderControls();
});
elements.pause.addEventListener("click", togglePause);
elements.step.addEventListener("click", stepEngine);
elements.engineRetry.addEventListener("click", () => {
  state.failedKey = null;
  changeGame("/playback", { paused: false });
});
elements.engineForfeit.addEventListener("click", () => {
  const { current_player: player, revision } = state.game;
  if (window.confirm(`End the game as a loss for ${player} because its engine failed?`)) {
    changeGame("/forfeit", { revision });
  }
});
elements.speed.addEventListener("change", () => changeGame("/playback", { delay_ms: Number(elements.speed.value) }));
elements.rotateCcw.addEventListener("click", () => performAction({ type: "rotate", piece_id: state.selectedId, direction: "ccw" }));
elements.rotateCw.addEventListener("click", () => performAction({ type: "rotate", piece_id: state.selectedId, direction: "cw" }));
elements.copyId.addEventListener("click", async () => {
  if (!state.game) return;
  try {
    await navigator.clipboard.writeText(state.game.id);
    elements.copyId.textContent = "Copied";
    window.setTimeout(() => { elements.copyId.textContent = "Copy"; }, 1200);
  } catch {
    showError("Could not copy the game ID. Select and copy it from the game details.");
  }
});

function start() {
  // A server started before this page was updated does not serve the newer scripts.
  if (typeof PieceArt === "undefined" || typeof Panels === "undefined" || typeof SetupForm === "undefined") {
    showError(RESTART_MESSAGE);
    for (const button of document.querySelectorAll("button")) button.disabled = true;
    return;
  }
  loadGameOptions().catch((error) => showError(`Could not load game options: ${error.message}`));
  // Optional, so that a server started before games were saved can still be played on.
  if (typeof GameList !== "undefined") {
    state.gameList = GameList.create({
      request,
      showError: (message, background) => (background ? showBackgroundError(message) : showError(message)),
    });
  }
  const initialGameId = new URLSearchParams(window.location.search).get("game");
  // Which sides are this player's depends on the login, so wait for it (it never fails).
  const account = typeof Account === "undefined" ? Promise.resolve() : Account.ready;
  if (!initialGameId) {
    state.gameList?.refresh();
    return;
  }
  elements.empty.hidden = true;
  account.then(() => openGame(initialGameId)).catch((error) => {
    showError(error.message);
    if (state.opening) return;
    // That game is not there, so offer the ones that are.
    elements.empty.hidden = false;
    state.gameList?.refresh();
  });
}

start();
function poll() {
  if (state.busy || document.hidden) return;
  if (state.game) refreshGame();
  else if (state.opening) openGame(state.opening).catch((error) => showError(error.message));
  else state.gameList?.refresh();
}

window.setInterval(poll, POLL_MS);
// Coming back with the Back button restores the page as it was, which may be out of date.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) poll();
});
