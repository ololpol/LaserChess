"use strict";

/* The leaderboard page, for engines and players' accounts. The numbers come from GET /matches/stats. */
(() => {
  const M = LeaderboardModel;
  const POLL_MS = 10_000;
  const MATRIX_SIZE = 12;
  const byId = (id) => document.querySelector(`#${id}`);
  const elements = {
    notice: byId("notice"),
    content: byId("content"),
    tiles: byId("tiles"),
    start: byId("getting-started"),
    startTitle: byId("start-title"),
    startText: byId("start-text"),
    startCommand: byId("start-command"),
    head: byId("standings-head"),
    body: byId("standings-body"),
    showUnplayed: byId("show-unplayed"),
    matrixCard: byId("matrix-card"),
    matrix: byId("matrix"),
    matrixNote: byId("matrix-note"),
    lower: byId("lower"),
    endings: byId("endings"),
    recent: byId("recent-body"),
    tooltip: byId("tooltip"),
    clearFilters: byId("clear-filters"),
    deleteRun: byId("delete-run"),
    recompute: byId("recompute"),
  };
  const filters = {
    board: { select: byId("filter-board"), all: "All boards" },
    run: { select: byId("filter-run"), all: "All runs" },
    source: { select: byId("filter-source"), all: "All sources" },
  };
  const COLUMNS = [
    { key: "name", text: "Engine / player", className: "engine-cell", ascending: true },
    { key: "rating", text: "Rating", className: "number", title: "Elo rating, updated after every match. Everyone starts at 1500." },
    { key: "games", text: "Games", className: "number" },
    { key: "wins", text: "Win / draw / loss", className: "wdl", title: "Sorts by the share of games won" },
    { key: "score", text: "Score", className: "score", title: "A win is 1 and a draw is ½" },
    { key: "average_turns", text: "Avg. turns", className: "number" },
    { key: "seconds_per_move", text: "Time / move", className: "number", ascending: true },
    { key: "average_depth", text: "Depth", className: "number", title: "Average search depth reached" },
    { key: "nodes_per_second", text: "Nodes / s", className: "number", title: "Lower when games run in parallel" },
  ];

  const state = {
    data: null,
    names: new Map(),
    ranks: new Map(),
    selected: Object.fromEntries(Object.keys(filters).map((key) => [key, ""])),
    sort: { key: "rating", descending: true },
    openId: null,
    request: 0,
    connectionError: false,
  };

  function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
  }

  function showError(message, background = false) {
    elements.notice.textContent = message;
    elements.notice.hidden = !message;
    elements.notice.classList.remove("success");
    state.connectionError = background && Boolean(message);
  }

  function showSuccess(message) {
    showError(message);
    elements.notice.classList.add("success");
  }

  async function request(path, options = {}) {
    let response;
    try {
      response = await fetch(path, { ...options, headers: { "Content-Type": "application/json" } });
    } catch {
      throw new Error("Cannot reach the game server. This page updates when it is back.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `Request failed (${response.status}).`);
    return payload;
  }

  // ---------------------------------------------------------------- tooltips

  function hideTip() {
    elements.tooltip.hidden = true;
  }

  /** A tooltip on hover and keyboard focus. The same values are always in a table too. */
  function addTip(node, value, caption) {
    const showTip = (x, y) => {
      const tip = elements.tooltip;
      tip.replaceChildren(element("strong", "", value), caption);
      tip.hidden = false;
      const box = tip.getBoundingClientRect();
      tip.style.left = `${Math.max(8, Math.min(x + 12, window.innerWidth - box.width - 8))}px`;
      tip.style.top = `${y + 14 + box.height > window.innerHeight ? Math.max(8, y - box.height - 10) : y + 14}px`;
    };
    node.addEventListener("pointermove", (event) => showTip(event.clientX, event.clientY));
    node.addEventListener("pointerleave", hideTip);
    node.addEventListener("focus", () => {
      const box = node.getBoundingClientRect();
      showTip(box.left, box.top + box.height);
    });
    node.addEventListener("blur", hideTip);
  }

  /** A name for places with no room for settings: the rank tells same-named engines apart. */
  function rankedName(id, title = state.names.get(id)?.title ?? id) {
    return state.ranks.has(id) ? `#${state.ranks.get(id)} ${title}` : title;
  }

  // ----------------------------------------------------------------- summary

  function renderFilters() {
    for (const [key, { select, all }] of Object.entries(filters)) {
      const choices = state.data.filters[key].map((item) => ({
        id: item.id,
        text: `${key === "source" ? M.source(item.name) : item.name} (${item.matches})`,
      }));
      const chosen = state.selected[key];
      // Keep a filter from the address bar visible even if nothing matches it now.
      if (chosen && !choices.some((choice) => choice.id === chosen)) choices.push({ id: chosen, text: `${chosen} (0)` });
      const options = [{ id: "", text: all }, ...choices];
      const signature = JSON.stringify(options);
      // Rebuilding would close a menu the user has open.
      if (select.dataset.options !== signature) {
        select.replaceChildren(...options.map((choice) => new Option(choice.text, choice.id)));
        select.dataset.options = signature;
      }
      select.value = chosen;
    }
    elements.clearFilters.hidden = !Object.values(state.selected).some(Boolean);
    elements.deleteRun.hidden = !state.selected.run;
  }

  function tile(label, value, note) {
    return element(
      "div",
      "lb-tile",
      element("div", "lb-tile-label", label),
      element("div", "lb-tile-value", value),
      element("div", "lb-tile-note", note),
    );
  }

  function renderTiles() {
    const { totals, engines } = state.data;
    const [first, draws, second] = totals.first_side;
    const rated = engines.filter((row) => row.rating !== null);
    elements.tiles.replaceChildren(
      tile("Matches", totals.matches.toLocaleString(), totals.matches === totals.all_matches ? "All recorded" : `of ${totals.all_matches.toLocaleString()} recorded`),
      tile("Rated", String(rated.length), rated.length ? `Top: ${state.names.get(rated[0].id).title}` : "None rated yet"),
      tile("Draws", totals.matches ? M.percent(totals.draws / totals.matches) : M.NOTHING, totals.matches ? `${totals.draws} of ${totals.matches} matches` : "Of all matches"),
      tile("First-mover score", M.percent(M.scoreOf(first, draws, second)), totals.matches ? `${first} won moving first, ${second} second` : "50% is an even board"),
    );
  }

  function renderStart() {
    const { totals } = state.data;
    elements.start.hidden = totals.matches > 0;
    const filtered = totals.all_matches > 0;
    elements.startTitle.textContent = filtered ? "No matches fit these filters" : "No matches yet";
    elements.startText.textContent = filtered
      ? "Clear the filters to see every match."
      : "Saved engines and player accounts are listed. Play a game as your account against an engine, set both sides of a game to engines, or run a tournament from the project folder:";
    elements.startCommand.hidden = filtered;
  }

  // --------------------------------------------------------------- standings

  function renderHead() {
    const cells = COLUMNS.map((column) => {
      const active = state.sort.key === column.key;
      const mark = active ? (state.sort.descending ? "↓" : "↑") : "";
      const button = element("button", "sort", column.text, element("span", "", mark));
      button.type = "button";
      button.dataset.focus = `sort:${column.key}`;
      if (column.title) button.title = column.title;
      button.addEventListener("click", () => {
        state.sort = active
          ? { key: column.key, descending: !state.sort.descending }
          : { key: column.key, descending: !column.ascending };
        render();
      });
      const cell = element("th", column.className, button);
      cell.setAttribute("scope", "col");
      if (active) cell.setAttribute("aria-sort", state.sort.descending ? "descending" : "ascending");
      return cell;
    });
    elements.head.replaceChildren(element("tr", "", ...cells));
  }

  function resultsCell(row) {
    const cell = element("td", "wdl");
    if (!row.games) {
      cell.append(row.self_play ? `${row.self_play} against itself` : "Not played");
      return cell;
    }
    const bar = element("div", "wdl-bar");
    bar.setAttribute("role", "img");
    bar.setAttribute("aria-label", `${row.wins} wins, ${row.draws} draws, ${row.losses} losses`);
    for (const [kind, amount, word] of [["win", row.wins, "wins"], ["draw", row.draws, "draws"], ["loss", row.losses, "losses"]]) {
      if (!amount) continue;
      const part = element("span", `wdl-part ${kind}`);
      part.style.flex = `${amount} 1 0`;
      addTip(part, `${amount} ${word}`, `${M.percent(amount / row.games)} of ${row.games} games`);
      bar.append(part);
    }
    cell.append(bar, element("span", "wdl-text", `${row.wins} / ${row.draws} / ${row.losses}`));
    return cell;
  }

  function scoreCell(row) {
    const cell = element("td", "score");
    if (row.score === null) {
      cell.append(M.NOTHING);
      return cell;
    }
    const [low, high] = row.interval;
    const range = element("span", "score-range");
    range.style.left = `${low * 100}%`;
    range.style.width = `${(high - low) * 100}%`;
    const dot = element("span", "score-dot");
    dot.style.left = `${row.score * 100}%`;
    const track = element("div", "score-track", element("span", "score-half"), range, dot);
    addTip(track, M.percent(row.score, 1), `95% range: ${M.percent(low, 1)} to ${M.percent(high, 1)}`);
    cell.append(track, element("span", "score-text", `${M.percent(row.score)} (${M.percent(low)}–${M.percent(high)})`));
    return cell;
  }

  function numberCell(value, className = "number") {
    return element("td", className, value);
  }

  function toggleDetails(id) {
    state.openId = state.openId === id ? null : id;
    render();
  }

  function engineRow(row) {
    const name = state.names.get(row.id);
    const open = row.id === state.openId;
    const text = element("span", "engine-text", element("span", "engine-title", name.title));
    if (name.detail) text.append(element("span", "engine-detail", name.detail));
    const button = element("button", "engine-button", element("span", "engine-rank", String(state.ranks.get(row.id) ?? "")), text);
    button.type = "button";
    button.dataset.focus = `engine:${row.id}`;
    button.setAttribute("aria-expanded", String(open));

    const rating = element("td", "number");
    if (row.rating === null) {
      rating.append(M.NOTHING);
    } else {
      rating.append(element("span", "rating", String(Math.round(row.rating))));
      if (row.provisional) {
        const few = element("span", "few", "few games");
        few.title = `${row.rated_games} rated ${row.rated_games === 1 ? "match" : "matches"}: until 20, each result moves this rating twice as much.`;
        rating.append(few);
      }
    }
    const line = element(
      "tr",
      `engine-row${open ? " open" : ""}${row.games || row.self_play ? "" : " unplayed"}`,
      element("td", "engine-cell", button),
      rating,
      numberCell(row.games ? String(row.games) : M.NOTHING),
      resultsCell(row),
      scoreCell(row),
      numberCell(M.decimal(row.average_turns)),
      numberCell(M.seconds(row.seconds_per_move)),
      numberCell(M.decimal(row.average_depth)),
      numberCell(M.count(row.nodes_per_second)),
    );
    // Covers the button too, as its clicks (and Enter) bubble up to the row.
    line.addEventListener("click", () => toggleDetails(row.id));
    return line;
  }

  function facts(entries) {
    const list = element("dl", "facts");
    for (const [label, value, className] of entries) list.append(element("dt", "", label), element("dd", className || "", value));
    return list;
  }

  /** For a player's account: it has no settings, so show who it is. */
  function playerBlock(row) {
    const block = element("section", "", element("h3", "", "Player"), facts([["account", row.account]]));
    block.append(element("p", "lb-note", "Rated from games on this server played as this account, from the first move to the last without undo or hints."));
    return block;
  }

  function detailsRow(row) {
    const changed = new Set(M.changedParameters(row, state.data).map(([key]) => key));
    const settings = [["engine", row.engine]];
    for (const [key, value] of Object.entries(row.options)) {
      if (key === "evaluator_params" && value && typeof value === "object") {
        for (const [param, setting] of Object.entries(value)) settings.push([param, M.show(setting), changed.has(param) ? "changed" : ""]);
      } else {
        settings.push([key, M.show(value)]);
      }
    }
    settings.push(["code", row.version || "not given"]);
    const aliases = row.labels.filter((label) => label !== (row.name || row.label));
    if (aliases.length) settings.push(["also called", aliases.join(", ")]);
    const settingsBlock = row.account ? playerBlock(row) : element("section", "", element("h3", "", "Settings"), facts(settings));
    if (changed.size && !row.account) settingsBlock.append(element("p", "lb-note", "Green values differ from the evaluator's current defaults."));

    const record = [];
    for (const [label, result] of [["moving first", row.as_first], ["moving second", row.as_second]]) {
      record.push([label, result.some(Boolean) ? `${result.join(" / ")} (${M.percent(M.scoreOf(...result))})` : M.NOTHING]);
    }
    for (const [reason, amount] of Object.entries(row.endings)) record.push([M.reason(reason).toLowerCase(), String(amount)]);
    if (row.self_play) record.push(["against itself", `${row.self_play} (not rated)`]);
    if (row.rating !== null) record.push(["rated matches", `${row.rated_games} (all boards and runs)`]);
    if (row.last_played) record.push(["last played", M.ago(row.last_played, state.data.now)]);
    const recordBlock = element("section", "", element("h3", "", "Record (win / draw / loss)"), facts(record));

    const opponents = state.data.pairs
      .filter((pair) => pair.engine === row.id)
      .sort((a, b) => (state.ranks.get(a.opponent) ?? 0) - (state.ranks.get(b.opponent) ?? 0));
    const versus = element("section", "", element("h3", "", "Against each opponent"));
    if (opponents.length) {
      const lines = opponents.map((pair) => {
        const opponent = element("td", "", rankedName(pair.opponent));
        opponent.title = state.names.get(pair.opponent).detail;
        return element(
          "tr",
          "",
          opponent,
          numberCell(`${pair.wins} / ${pair.draws} / ${pair.losses}`),
          numberCell(M.percent(M.scoreOf(pair.wins, pair.draws, pair.losses))),
        );
      });
      versus.append(element("table", "lb-table", element("tbody", "", ...lines)));
    } else {
      versus.append(element("p", "lb-note", "No rated games yet."));
    }

    const details = element("div", "details", settingsBlock, recordBlock, versus);
    if (row.games || row.self_play) {
      const remove = element("button", "button button-outline danger", `Delete all matches of this ${row.account ? "player" : "engine"}`);
      remove.type = "button";
      remove.dataset.focus = `delete:${row.id}`;
      remove.addEventListener("click", () => deleteMatches(
        { engine: row.id },
        `Delete every match that ${state.names.get(row.id).title} played, on every board and run? Its opponents lose those games too. This cannot be undone.\n\nRatings keep the effect of these matches until you recompute them.`,
      ));
      details.append(element("div", "details-actions", remove));
    }
    const cell = element("td", "", details);
    cell.colSpan = COLUMNS.length;
    return element("tr", "details-row", cell);
  }

  function renderStandings() {
    renderHead();
    let rows = M.sorted(state.data.engines, state.sort.key, state.sort.descending, state.names);
    if (!elements.showUnplayed.checked) rows = rows.filter((row) => row.games || row.self_play);
    const lines = rows.flatMap((row) => (row.id === state.openId ? [engineRow(row), detailsRow(row)] : [engineRow(row)]));
    if (!lines.length) {
      const cell = element("td", "lb-note", "No engines or players have games here.");
      cell.colSpan = COLUMNS.length;
      lines.push(element("tr", "", cell));
    }
    elements.body.replaceChildren(...lines);
  }

  // ------------------------------------------------------------ head to head

  function renderMatrix() {
    const rated = state.data.engines.filter((row) => row.rating !== null);
    elements.matrixCard.hidden = rated.length < 2;
    if (rated.length < 2) return;
    const shown = rated.slice(0, MATRIX_SIZE);
    const open = rated.find((row) => row.id === state.openId);
    if (open && !shown.includes(open)) shown[shown.length - 1] = open;
    elements.matrixNote.textContent = "The row's score against the column; columns are numbered by rank."
      + (rated.length > shown.length ? ` Showing ${shown.length} of ${rated.length}: select an engine to include it.` : "");

    const pairs = new Map(state.data.pairs.map((pair) => [`${pair.engine}|${pair.opponent}`, pair]));
    const heads = shown.map((row) => {
      const head = element("th", "", `#${state.ranks.get(row.id)}`);
      head.setAttribute("scope", "col");
      head.title = state.names.get(row.id).title;
      return head;
    });
    const lines = shown.map((me) => {
      const label = element("th", "", rankedName(me.id), element("small", "matrix-detail", state.names.get(me.id).detail));
      label.setAttribute("scope", "row");
      label.title = `${state.names.get(me.id).title}: ${state.names.get(me.id).detail}`;
      const cells = shown.map((other) => {
        if (me === other) return element("td", "same", "·");
        const pair = pairs.get(`${me.id}|${other.id}`);
        if (!pair) return element("td", "none", M.NOTHING);
        const games = pair.wins + pair.draws + pair.losses;
        const score = M.scoreOf(pair.wins, pair.draws, pair.losses);
        const step = M.band(score);
        const band = step === 0 ? "band-even" : `band-${step > 0 ? "win" : "loss"}-${Math.abs(step)}`;
        const cell = element("td", band, M.percent(score), element("small", "", `${games} game${games === 1 ? "" : "s"}`));
        cell.tabIndex = 0;
        cell.dataset.focus = `pair:${me.id}:${other.id}`;
        addTip(
          cell,
          `${pair.wins} wins, ${pair.draws} draws, ${pair.losses} losses`,
          `${rankedName(me.id)} against ${rankedName(other.id)}`,
        );
        return cell;
      });
      return element("tr", "", label, ...cells);
    });
    elements.matrix.replaceChildren(
      element("thead", "", element("tr", "", element("td", "same"), ...heads)),
      element("tbody", "", ...lines),
    );
  }

  // ------------------------------------------------------- endings and recent

  function renderEndings() {
    const entries = Object.entries(state.data.totals.endings).sort((a, b) => b[1] - a[1]);
    const most = entries[0]?.[1] || 1;
    const rows = entries.map(([reason, amount]) => {
      const bar = element("div", "ending-bar");
      bar.style.width = `${(amount / most) * 100}%`;
      const figure = `${amount} · ${M.percent(amount / state.data.totals.matches)}`;
      const head = element("div", "ending-head", element("span", "", M.reason(reason)), element("span", "ending-count", figure));
      return element("div", "ending", head, bar);
    });
    elements.endings.replaceChildren(...rows);
  }

  function renderRecent() {
    const lines = state.data.recent.map((match) => {
      const players = match.engines.map((side, seat) => {
        const name = state.names.get(side.id);
        const cell = element("td", match.winner === seat ? "winner" : "", rankedName(side.id, name?.title || side.label));
        cell.title = name?.detail || "";
        return cell;
      });
      const result = match.winner === null ? "½ – ½" : match.winner === 0 ? "1 – 0" : "0 – 1";
      const when = element("td", "", M.ago(match.played, state.data.now));
      when.title = `${M.source(match.source)} · ${match.run}`;
      if (match.source === "web" && match.game_id) {
        const link = element("a", "", "view");
        link.setAttribute("href", `/?game=${encodeURIComponent(match.game_id)}`);
        when.append(" · ", link);
      }
      return element(
        "tr",
        "",
        players[0],
        element("td", "result", result),
        players[1],
        element("td", "", M.reason(match.reason)),
        numberCell(String(match.turns)),
        element("td", "", match.board.name),
        when,
      );
    });
    elements.recent.replaceChildren(...lines);
  }

  // -------------------------------------------------------------------- page

  function render() {
    if (!state.data) return;
    hideTip();
    const focusKey = document.activeElement?.dataset?.focus;
    state.names = M.names(state.data);
    state.ranks = new Map(state.data.engines.filter((row) => row.rating !== null).map((row, index) => [row.id, index + 1]));
    renderFilters();
    renderTiles();
    renderStart();
    renderStandings();
    renderMatrix();
    renderEndings();
    renderRecent();
    elements.lower.hidden = !state.data.totals.matches;
    elements.content.hidden = false;
    if (focusKey) {
      // Updates rebuild the tables, so put keyboard focus back.
      [...document.querySelectorAll("[data-focus]")]
        .find((node) => node.dataset.focus === focusKey)
        ?.focus({ preventScroll: true });
    }
  }

  async function load({ changed = false } = {}) {
    const ticket = ++state.request;
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(state.selected)) if (value) query.set(key, value);
    const filterKey = query.toString();
    const current = state.data?.filterKey === filterKey;
    if (!changed && current) query.set("since", state.data.version);
    if (changed) elements.content.classList.add("loading");
    try {
      const data = await request(`/matches/stats?${query.toString()}`);
      if (ticket !== state.request) return;
      if (state.connectionError) showError("");
      if (!data.unchanged) {
        state.data = { ...data, filterKey };
        render();
      }
    } catch (error) {
      if (ticket === state.request) showError(error.message, true);
    }
    if (ticket === state.request) elements.content.classList.remove("loading");
  }

  function setFilter(changes) {
    Object.assign(state.selected, changes);
    const url = new URL(window.location.href);
    for (const [key, value] of Object.entries(state.selected)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    window.history.replaceState({}, "", url);
    load({ changed: true });
  }

  async function deleteMatches(selection, question) {
    if (!window.confirm(question)) return;
    try {
      await request("/matches", { method: "DELETE", body: JSON.stringify(selection) });
    } catch (error) {
      showError(error.message);
      return;
    }
    showError("");
    if ("run" in selection) {
      setFilter({ run: "" });
    } else {
      state.openId = null;
      await load({ changed: true });
    }
  }

  /** Start everyone at 1500 again and replay every stored match in the order played. */
  async function recomputeRatings() {
    const question = "Recompute every rating from the stored matches?\n\n"
      + "Everyone starts again at 1500 and all stored matches are replayed, oldest first. "
      + "Deleted matches then stop counting. This replaces the current ratings.";
    if (!window.confirm(question)) return;
    elements.recompute.disabled = true;
    try {
      const result = await request("/ratings/recompute", { method: "POST", body: "{}" });
      showSuccess(`Ratings recomputed from ${result.matches.toLocaleString()} matches.`);
      await load({ changed: true });
    } catch (error) {
      showError(error.message);
    } finally {
      elements.recompute.disabled = false;
    }
  }

  function init() {
    const asked = new URL(window.location.href).searchParams;
    for (const [key, { select }] of Object.entries(filters)) {
      state.selected[key] = asked.get(key) || "";
      select.addEventListener("change", () => setFilter({ [key]: select.value }));
    }
    elements.clearFilters.addEventListener("click", () => setFilter({ board: "", run: "", source: "" }));
    elements.deleteRun.addEventListener("click", () => deleteMatches(
      { run: state.selected.run },
      `Delete every match in "${state.selected.run}", on every board? This cannot be undone.\n\nRatings keep the effect of these matches until you recompute them.`,
    ));
    elements.recompute.addEventListener("click", recomputeRatings);
    elements.showUnplayed.addEventListener("change", render);
    window.addEventListener("scroll", hideTip, true);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") hideTip();
    });
    window.setInterval(() => {
      if (!document.hidden) load();
    }, POLL_MS);
    load();
  }

  init();
})();
