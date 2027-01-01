"use strict";

/* How tiles look, and what their functions do in words. The rules are in laserchess/tiles.py. */
const Tiles = (() => {
  const DEFAULT_COLOR = "#8f6fd6";
  /** Tiles every board can use without having them in a library; the same as in laserchess/tiles.py. */
  const BUILT_IN = [{
    name: "restricted",
    description: "Only its owner's pieces may enter.",
    definition: { one_player: true, functions: [], symbol: "▣", color: "#6f7f8f" },
  }];
  const FACES = ["up", "right", "down", "left"];

  const named = (kind) => kind.replaceAll("_", " ");
  const square = ([x, y]) => `(${x}, ${y})`;

  function list(items, word = "or") {
    if (items.length < 2) return items.join("");
    return `${items.slice(0, -1).join(", ")} ${word} ${items[items.length - 1]}`;
  }

  /** "2 right and 1 up" for an offset; relative to the way a piece faces, up is forward. */
  function offset([dx, dy], relative) {
    const [up, right, down, left] = relative ? ["forward", "to its right", "back", "to its left"] : FACES;
    const parts = [];
    if (dx) parts.push(`${Math.abs(dx)} ${dx > 0 ? right : left}`);
    if (dy) parts.push(`${Math.abs(dy)} ${dy < 0 ? up : down}`);
    return parts.join(" and ");
  }

  function targetText({ target = "piece", whose = "any" }) {
    if (target === "piece") return "it";
    const side = { any: "every other piece", own: "every other piece of its side", enemy: "every enemy piece" }[whose];
    return `${side} ${{ adjacent: "next to the tile", row: "in the tile's row", column: "in the tile's column" }[target]}`;
  }

  function effectText(effect) {
    const target = targetText(effect);
    switch (effect.effect) {
      case "turn":
        if (effect.to !== undefined) return `turns ${target} to face ${FACES[effect.to]}`;
        return `turns ${target} ${{ 1: "a quarter right", 2: "half way round", 3: "a quarter left" }[effect.by]}`;
      case "destroy": return `destroys ${target}`;
      case "switch_side": return `makes ${target} change sides`;
      case "transform": return `turns ${target} into ${/^[aeiou]/i.test(effect.into) ? "an" : "a"} ${named(effect.into)}`;
      case "move":
        if (effect.to === "opposite") return "sends it to the opposite square of the board";
        if (effect.to === "next_tile") return "sends it to the next free tile of this type";
        if (effect.to !== undefined) return `sends it to ${square(effect.to)}`;
        return `sends it ${offset(effect.by, effect.relative_to === "piece")} from the tile`;
      case "extra_turn": return "gives the player another turn";
      case "win": return "wins the game for its owner";
      default: return effect.effect;
    }
  }

  function functionText(item, players) {
    const { kinds, orientations, players: seats, rows, columns } = item.if ?? {};
    const owner = seats ? `${list(seats.map((seat) => players[seat] ?? `player ${seat + 1}`))} ` : "";
    const who = kinds ? list(kinds.map(named)) : "piece";
    const facing = orientations ? ` facing ${list(orientations.map((direction) => FACES[direction]))}` : "";
    const span = (word, range) => (range[0] === range[1] ? `${word} ${range[0]}` : `${word}s ${range[0]} to ${range[1]}`);
    const places = [columns && span("column", columns), rows && span("row", rows)].filter(Boolean);
    const where = places.length ? ` (on tiles in ${list(places, "and")})` : "";
    const when = item.on === "enter" ? "moves onto it" : "moves away";
    const any = `${owner}${who}`;
    const article = /^[aeiou]/i.test(any) ? "an" : "a";
    const effects = item.do.map(effectText).join(", then ");
    return `When ${article} ${any}${facing} ${when}${where}: ${effects}.`;
  }

  const entryText = (definition, owner = null) => {
    if (!definition.one_player) return "Both players may enter.";
    return owner ? `Only ${owner} may enter.` : "Each belongs to one player; only their pieces may enter.";
  };

  /** One sentence per rule. `owner` is whose tile it is, for a particular tile of one player. */
  function describe(definition, players, owner = null) {
    return [entryText(definition, owner), ...(definition.functions ?? []).map((item) => functionText(item, players))];
  }

  const symbolOf = (name, definition) => definition.symbol || name.slice(0, 1).toUpperCase();

  /** Mark a board cell as a tile, under any piece on it. */
  function paint(cell, name, definition) {
    cell.classList.add("tiled");
    cell.style.setProperty("--tile-color", definition.color || DEFAULT_COLOR);
    const label = document.createElement("span");
    label.className = "tile-symbol";
    label.textContent = symbolOf(name, definition);
    label.setAttribute("aria-hidden", "true");
    cell.append(label);
  }

  /** A tile on its own, for lists and palettes. */
  function icon(name, definition, className = "") {
    const node = document.createElement("span");
    node.className = `tile-icon ${className}`;
    paint(node, name, definition);
    return node;
  }

  /** What one effect did during a move, from the move's `tiles`. */
  function eventText({ tile, effect, before, after, player }) {
    const piece = before && `${before.owner} ${named(before.kind)} at ${square([before.x, before.y])}`;
    const what = {
      turn: () => `turned the ${piece} to face ${FACES[after.orientation]}`,
      destroy: () => `destroyed the ${piece}`,
      switch_side: () => `gave the ${piece} to ${after.owner}`,
      transform: () => `turned the ${piece} into a ${named(after.kind)}`,
      move: () => `sent the ${piece} to ${square([after.x, after.y])}`,
      extra_turn: () => `gave ${player} another turn`,
      win: () => `won the game for ${player}`,
    }[effect];
    return `${named(tile)} ${what ? what() : effect}`;
  }

  return { DEFAULT_COLOR, BUILT_IN, FACES, describe, functionText, effectText, entryText, eventText, paint, icon };
})();
