"use strict";

/* Wording and rendering for the move log and the engine statistics. */
const Panels = (() => {
  // alphabeta scores a forced result as +/-(1,000,000 - plies until it happens).
  const WIN = 1_000_000;

  function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children);
    return node;
  }

  const kindName = (kind) => kind.replaceAll("_", " ");
  const pieceName = (piece) => `${piece.owner} ${kindName(piece.kind)}`;
  const square = ({ x, y }) => `(${x}, ${y})`;

  function actionText(entry) {
    const [piece, target] = entry.before;
    if (entry.type === "move") return `${kindName(piece.kind)} ${square(piece)} → ${square(entry.to)}`;
    if (entry.type === "swap") return `${kindName(piece.kind)} ${square(piece)} ⇄ ${pieceName(target)} ${square(target)}`;
    return `${kindName(piece.kind)} ${square(piece)} turned ${entry.direction === "cw" ? "right ↻" : "left ↺"}`;
  }

  function suggestionText(game, action) {
    const before = [action.piece_id, action.target_id]
      .map((id) => game.pieces.find((piece) => piece.id === id))
      .filter(Boolean);
    return before.length ? actionText({ ...action, before, to: action }) : "";
  }

  function formatScore(score) {
    if (typeof score !== "number") return String(score);
    if (Math.abs(score) >= WIN / 2) {
      const plies = Math.round(WIN - Math.abs(score));
      return `${score > 0 ? "win" : "loss"} in ${plies} ${plies === 1 ? "turn" : "turns"}`;
    }
    return `${score > 0 ? "+" : ""}${score.toFixed(2)}`;
  }

  function formatCount(count) {
    if (typeof count !== "number") return String(count);
    if (count >= 1e6) return `${(count / 1e6).toFixed(1)}M`;
    if (count >= 1e3) return `${(count / 1e3).toFixed(1)}k`;
    return String(count);
  }

  const statLabel = (name) => (name === "seconds" ? "time" : name);

  function formatStat(name, value) {
    if (name === "score") return formatScore(value);
    if (name === "nodes") return formatCount(value);
    if (name === "seconds") return `${value} s`;
    return value !== null && typeof value === "object" ? JSON.stringify(value) : String(value);
  }

  /** One short line; engines may report any keys they like. */
  function statsLine(stats) {
    if (!stats) return "";
    return Object.entries(stats)
      .filter(([name]) => name !== "evaluator")
      .map(([name, value]) => `${statLabel(name)} ${formatStat(name, value)}`)
      .join(" · ");
  }

  function renderHistory(list, history, players) {
    const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 30;
    const rows = history.map((entry) => {
      const number = element("span", "log-turn", `${entry.turn}.`);
      const marker = element("span", `player-marker ${PieceArt.color(players, entry.player).name}`);
      marker.title = entry.player;
      const body = element("div", "log-body", element("div", "log-action", `${entry.player}: ${actionText(entry)}`));
      for (const event of entry.tiles ?? []) body.append(element("div", "log-tile", `◈ ${Tiles.eventText(event)}`));
      for (const piece of entry.destroyed) {
        body.append(element("div", "log-destroyed", `✕ ${pieceName(piece)} destroyed at ${square(piece)}`));
      }
      if (entry.game_over) body.append(element("div", "log-result", entry.winner ? `${entry.winner} wins` : "Draw"));
      if (entry.engine) {
        body.append(element("div", "log-stats", [entry.engine, statsLine(entry.stats)].filter(Boolean).join(" · ")));
      }
      return element("li", "", number, marker, body);
    });
    if (!rows.length) rows.push(element("li", "log-empty", "No moves yet."));
    list.replaceChildren(...rows);
    if (atEnd) list.scrollTop = list.scrollHeight;
  }

  /** The latest search of each player that has reported statistics. */
  function renderAnalysis(container, history, players) {
    const latest = new Map();
    for (const entry of history) if (entry.stats) latest.set(entry.player, entry);
    const blocks = players.filter((player) => latest.has(player)).map((player) => {
      const { stats, engine, turn } = latest.get(player);
      const marker = element("span", `player-marker ${PieceArt.color(players, player).name}`);
      const values = element("dl", "stats");
      for (const [name, value] of Object.entries(stats)) {
        const cell = element("div", "", element("dt", "", statLabel(name)), element("dd", "", formatStat(name, value)));
        if (name === "score") cell.title = "From this engine's point of view: positive means it thinks it is ahead.";
        if (name === "depth") cell.title = "Turns searched ahead, counting both sides.";
        if (name === "nodes") cell.title = "Positions searched.";
        values.append(cell);
      }
      const title = element("div", "analysis-title", marker, `${player} · ${engine} · turn ${turn}`);
      return element("div", "analysis-side", title, values);
    });
    container.replaceChildren(...blocks);
    return blocks.length > 0;
  }

  return { element, kindName, pieceName, actionText, suggestionText, statsLine, renderHistory, renderAnalysis };
})();
