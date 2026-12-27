"use strict";

/* The saved games on the home page. */
const GameList = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";

  function svg(tag, attributes) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    return node;
  }

  function age(seconds) {
    if (seconds < 60) return "just now";
    for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]]) {
      const count = Math.floor(seconds / size);
      if (count >= 1) return `${count} ${unit}${count === 1 ? "" : "s"} ago`;
    }
    return "";
  }

  /** A small picture of the position, which is easier to recognise than an id. */
  function thumbnail({ width, height, players, pieces }) {
    const picture = svg("svg", { viewBox: `0 0 ${width} ${height}`, class: "game-thumb", "aria-hidden": "true" });
    picture.append(svg("rect", { width, height, fill: "#51634b" }));
    for (const [x, y, owner] of pieces) {
      const color = PieceArt.color(players, players[owner]).line;
      picture.append(svg("rect", { x: x + 0.14, y: y + 0.14, width: 0.72, height: 0.72, rx: 0.15, fill: color }));
    }
    return picture;
  }

  function status(game) {
    if (game.game_over) return game.winner ? `${game.winner} won` : "Draw";
    const engines = Object.values(game.controllers).some((controller) => controller.type === "engine");
    return `${game.current_player} to move${game.paused && engines ? " · paused" : ""}`;
  }

  function create({ request, showError }) {
    const byId = (id) => document.querySelector(`#${id}`);
    const section = byId("games-panel");
    const active = byId("active-games");
    const none = byId("no-active-games");
    const finishedSection = byId("finished-games-section");
    const finished = byId("finished-games");
    const finishedTitle = byId("finished-games-title");
    const empty = byId("empty-state");

    let games = null;
    let shown = null; // what is on the page, to leave it alone while nothing changes
    let loading = 0;
    let visible = true;

    function row(game, now) {
      const label = game.unreadable ? "unreadable game" : `game on ${game.board}`;
      const remove = Panels.element("button", "icon-button game-delete", "✕");
      remove.type = "button";
      remove.title = "Delete this game";
      remove.setAttribute("aria-label", `Delete ${label}`);
      remove.addEventListener("click", () => deleteGame(game));
      if (game.unreadable) {
        const body = Panels.element("div", "game-link", `A saved game that cannot be read (${game.id})`);
        return Panels.element("li", "game-item", body, remove);
      }

      const sides = Panels.element("span", "game-sides");
      for (const player of game.players) {
        const controller = game.controllers[player];
        const role = controller.type === "engine" ? controller.name || controller.engine : controller.account || "human";
        const marker = Panels.element("span", `player-marker ${PieceArt.color(game.players, player).name}`);
        sides.append(Panels.element("span", "game-side", marker, `${player}: ${role}`));
      }
      const when = age(Math.max(0, now - game.updated));
      const moves = `${game.turn} move${game.turn === 1 ? "" : "s"}`;
      const details = Panels.element(
        "span",
        "game-details",
        Panels.element("strong", "game-board", game.board),
        sides,
        Panels.element("span", "game-meta", `${status(game)} · ${moves} · ${when}`),
      );
      const action = Panels.element("span", "game-resume", game.game_over ? "View →" : "Resume →");
      const link = Panels.element("a", "game-link", thumbnail(game), details, action);
      link.setAttribute("href", `/?game=${encodeURIComponent(game.id)}`);
      link.title = `Game ${game.id}`;
      return Panels.element("li", "game-item", link, remove);
    }

    function render(now) {
      // Ages change each minute, so include the minute in what counts as a change.
      const signature = JSON.stringify([games, Math.floor(now / 60)]);
      if (signature !== shown) {
        shown = signature;
        const ongoing = games.filter((game) => !game.game_over);
        const over = games.filter((game) => game.game_over);
        // Replacing the rows would otherwise drop keyboard focus on every update.
        const controls = () => [...section.querySelectorAll("a"), ...section.querySelectorAll(".game-delete")];
        const focused = document.activeElement;
        const focusKey = controls().includes(focused)
          ? focused.getAttribute("href") || focused.getAttribute("aria-label")
          : null;
        active.replaceChildren(...ongoing.map((game) => row(game, now)));
        finished.replaceChildren(...over.map((game) => row(game, now)));
        none.hidden = ongoing.length > 0;
        finishedSection.hidden = !over.length;
        finishedTitle.textContent = `Finished games (${over.length})`;
        if (focusKey) {
          controls().find((node) => (node.getAttribute("href") || node.getAttribute("aria-label")) === focusKey)
            ?.focus({ preventScroll: true });
        }
      }
      section.hidden = !visible || !games.length;
      empty.hidden = !visible || games.length > 0;
    }

    async function refresh() {
      if (!visible) return;
      const ticket = ++loading;
      try {
        const listing = await request("/games");
        if (ticket !== loading || !visible) return;
        games = listing.games;
        render(listing.now);
      } catch (error) {
        // A server from before games were saved has no list; the rest of the page still works.
        if (error.status === 404) return;
        if (ticket === loading && visible) showError(error.message, true);
        return;
      }
      showError("", true);
    }

    async function deleteGame(game) {
      const what = game.unreadable ? "this unreadable game" : `this game on ${game.board} (${game.turn} moves)`;
      if (!window.confirm(`Delete ${what}? This cannot be undone.`)) return;
      try {
        await request(`/games/${encodeURIComponent(game.id)}`, { method: "DELETE", body: "{}" });
      } catch (error) {
        if (error.status !== 404) {
          showError(error.message);
          return;
        }
      }
      await refresh();
    }

    function hide() {
      visible = false;
      section.hidden = true;
      empty.hidden = true;
    }

    return { refresh, hide };
  }

  return { create };
})();
