"use strict";

/* Form parts shared by the game page and the board editor: choosing a board and who plays each side. */
const SetupForm = (() => {
  // A side that stays as it is: the game's engine is not (or no longer) a saved one, or another player sits there.
  const KEEP = "__keep__";
  // The logged-in player's own account.
  const ME = "__me__";
  const me = () => (typeof Account === "undefined" ? null : Account.name());

  const stable = (value) =>
    JSON.stringify(value, (key, item) =>
      item && typeof item === "object" && !Array.isArray(item)
        ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1)))
        : item);

  /** The engine's type and settings in one line. */
  function describeEngine(engine) {
    const settings = Object.entries(engine.options)
      .filter(([, value]) => value !== null && !(typeof value === "object" && !Object.keys(value).length))
      .map(([name, value]) => `${name} ${typeof value === "object" ? JSON.stringify(value) : value}`);
    return [engine.engine, ...settings].join(" · ");
  }

  /**
   * One row per player. `engines` are the saved engines. `current` (a game's
   * controllers) pre-fills the form; otherwise choices already made are kept.
   */
  function render(container, players, engines, current) {
    const usable = engines.filter((engine) => !engine.error);
    const myName = me();
    const previous = new Map(
      [...container.querySelectorAll(".player-row")].map((row) => [row.dataset.player, row.querySelector("select").value]),
    );
    const rows = players.map((player, index) => {
      const row = document.createElement("div");
      row.className = "player-row";
      row.dataset.player = player;
      const main = document.createElement("div");
      main.className = "player-row-main";
      const name = document.createElement("span");
      name.className = "player-row-name";
      const marker = document.createElement("span");
      marker.className = `player-marker ${PieceArt.color(players, player).name}`;
      name.append(marker, player);
      const select = document.createElement("select");
      select.setAttribute("aria-label", `Who plays ${player}`);
      if (myName) select.add(new Option(`You (${myName}) · rated`, ME));
      select.add(new Option(myName ? "Guest player · unrated" : "Human player", "human"));
      for (const engine of usable) select.add(new Option(`Engine: ${engine.name}`, engine.name));
      const controller = current?.[player];
      let choice = controller && "human";
      if (controller?.account) {
        if (myName && Account.isMe(controller.account)) {
          choice = ME;
        } else {
          select.add(new Option(`Keep ${controller.account}`, KEEP));
          choice = KEEP;
        }
      } else if (controller?.type === "engine") {
        const saved = usable.find((engine) => engine.name === controller.name);
        if (saved && saved.engine === controller.engine && stable(saved.options) === stable(controller.options)) {
          choice = saved.name;
        } else {
          select.add(new Option(`Keep the current engine (${controller.name || controller.engine})`, KEEP));
          choice = KEEP;
        }
      }
      // Default to human vs. the first engine so a fresh form is a game against the computer.
      const before = previous.get(player);
      const person = myName ? ME : "human";
      const fallback = index === 0 || !usable.length ? person : usable[0].name;
      const known = before === "human" || (before === ME && myName) || usable.some((engine) => engine.name === before);
      select.value = choice ?? (known ? before : fallback);
      const details = document.createElement("div");
      details.className = "engine-details";
      const describe = () => {
        const engine = usable.find((item) => item.name === select.value);
        const text = document.createElement("p");
        text.className = "engine-description";
        text.textContent = engine ? describeEngine(engine) : "";
        details.replaceChildren(...(engine ? [text] : []));
      };
      select.addEventListener("change", describe);
      main.append(name, select);
      row.append(main, details);
      describe();
      return row;
    });
    const note = document.createElement("p");
    note.className = "engine-description";
    note.textContent = myName
      ? "Games between your account and engines or other logged-in players count on the leaderboard."
      : "Log in (top right) to play as your account and have your games rated.";
    const link = document.createElement("a");
    link.className = "edit-board";
    link.href = "/engine-builder";
    link.textContent = usable.length ? "Create or remove engines →" : "No engines yet. Create one →";
    container.replaceChildren(...rows, note, link);
  }

  /** Sides that keep their current engine are left out. */
  function readControllers(container) {
    const controllers = {};
    for (const row of container.querySelectorAll(".player-row")) {
      const choice = row.querySelector("select").value;
      if (choice === KEEP) continue;
      if (choice === ME) controllers[row.dataset.player] = { type: "human", account: me() };
      else controllers[row.dataset.player] = choice === "human" ? { type: "human" } : { type: "engine", name: choice };
    }
    return controllers;
  }

  /** List the user's saved boards and the built-in ones in separate groups. */
  function fillBoards(select, boards, defaultName) {
    const groups = [
      ["Your boards", boards.filter((board) => board.saved)],
      ["Built-in boards", boards.filter((board) => !board.saved)],
    ].filter(([, members]) => members.length).map(([title, members]) => {
      const group = document.createElement("optgroup");
      group.label = title;
      for (const board of members) {
        const suffix = board.name === defaultName ? " (default)" : "";
        group.append(new Option(`${board.name} · ${board.width}×${board.height}${suffix}`, board.name));
      }
      return group;
    });
    select.replaceChildren(...groups);
  }

  return { render, readControllers, fillBoards, describeEngine };
})();
