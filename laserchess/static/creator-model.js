"use strict";

/*
 * Turns what the creator's forms hold into piece and tile definitions, and back.
 * Nothing here touches the page.
 *
 * A piece form describes each SIDE of a piece facing up (0 = top, clockwise). A
 * definition is indexed by the direction the beam is TRAVELLING in, so a hit on
 * the top belongs at index 2.
 */
const CreatorModel = (() => {
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const opposite = (direction) => (direction + 2) % 4;
  const GRID = 2; // how far the movement grid reaches
  const ALL_AROUND = [[-1, -1], [0, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [0, 1], [1, 1]];

  /** "My Piece #2" becomes "my_piece_2", the form the server accepts. */
  function toName(text) {
    return text
      .normalize("NFKD")
      .replace(/[̀-ͯ]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+/, "")
      .slice(0, 32)
      .replace(/_+$/, "");
  }

  function newPiece() {
    return {
      sides: [0, 1, 2, 3].map(() => ({ effect: "destroy", exits: [] })),
      fire: false,
      fireDirections: [0],
      fireWhen: "always",
      moves: clone(ALL_AROUND),
      rotate: true,
      swap: false,
      royal: false,
      symbol: "",
    };
  }

  function pieceToForm(definition, royal = false) {
    const form = newPiece();
    const fire = definition.fire === true;
    const hits = definition.destroy_on_hit ?? (fire ? [true, true, false, true] : true); // the engine's defaults
    form.sides = [0, 1, 2, 3].map((side) => {
      const index = opposite(side);
      if (Array.isArray(hits) ? hits[index] : hits) return { effect: "destroy", exits: [] };
      const exits = [].concat(definition.ray_map?.[index] ?? []);
      return { effect: exits.length ? "redirect" : "block", exits };
    });
    return {
      ...form,
      fire,
      fireDirections: [...(definition.fire_directions ?? [0])],
      fireWhen: definition.fire_when ?? "always",
      moves: clone(definition.moves ?? ALL_AROUND),
      rotate: definition.rotate === true,
      swap: definition.swap === true,
      royal,
      symbol: definition.symbol ?? "",
    };
  }

  function formToPiece(form) {
    const bySide = (index) => form.sides[opposite(index)];
    const definition = {
      moves: clone(form.moves),
      rotate: form.rotate,
      destroy_on_hit: [0, 1, 2, 3].map((index) => bySide(index).effect === "destroy"),
    };
    if (form.sides.some((side) => side.effect === "redirect")) {
      definition.ray_map = [0, 1, 2, 3].map((index) => {
        const { effect, exits } = bySide(index);
        if (effect !== "redirect" || !exits.length) return null;
        return exits.length === 1 ? exits[0] : [...exits].sort();
      });
    }
    if (form.swap) definition.swap = true;
    if (form.fire) {
      definition.fire = true;
      definition.fire_directions = [...form.fireDirections].sort();
      definition.fire_when = form.fireWhen;
    }
    if (form.symbol) definition.symbol = form.symbol;
    return definition;
  }

  /** Choose what a side does. A redirecting side starts by letting the beam straight through. */
  function setSide(form, side, effect) {
    form.sides[side] = { effect, exits: effect === "redirect" ? [opposite(side)] : [] };
  }

  /** Add or remove one way out for a beam hitting `side`; with none left, the side blocks it. */
  function toggleExit(form, side, exit) {
    const current = form.sides[side];
    const exits = current.exits.includes(exit) ? current.exits.filter((item) => item !== exit) : [...current.exits, exit];
    form.sides[side] = { effect: exits.length ? "redirect" : "block", exits };
  }

  /** A laser always has somewhere to fire, so the last direction cannot be removed. */
  function toggleFireDirection(form, direction) {
    const { fireDirections: chosen } = form;
    if (!chosen.includes(direction)) form.fireDirections = [...chosen, direction].sort();
    else if (chosen.length > 1) form.fireDirections = chosen.filter((item) => item !== direction);
  }

  const hasMove = (form, dx, dy) => form.moves.some((move) => move[0] === dx && move[1] === dy);

  function toggleMove(form, dx, dy) {
    form.moves = hasMove(form, dx, dy)
      ? form.moves.filter((move) => move[0] !== dx || move[1] !== dy)
      : [...form.moves, [dx, dy]];
  }

  /** Moves too long for the grid, which can only come from a definition written by hand. They are kept. */
  const longMoves = (form) => form.moves.filter((move) => Math.max(Math.abs(move[0]), Math.abs(move[1])) > GRID);

  // ---------------------------------------------------------------------- tiles

  function newTile() {
    return { one_player: false, functions: [], symbol: "", color: "#8f6fd6" };
  }

  function tileToForm(definition) {
    const form = { ...newTile(), ...clone(definition) };
    form.functions = form.functions.map((item) => ({ on: item.on, if: item.if ?? {}, do: item.do }));
    return form;
  }

  const newFunction = () => ({ on: "enter", if: {}, do: [newEffect("turn")] });

  /** An effect of this kind with its usual settings; the target is kept when it was changed from another kind. */
  function newEffect(kind, previous = {}) {
    const aimed = {};
    if (previous.target && previous.target !== "piece") Object.assign(aimed, { target: previous.target, whose: previous.whose ?? "any" });
    switch (kind) {
      case "turn": return { effect: kind, by: 1, ...aimed };
      case "transform": return { effect: kind, into: "mirror", ...aimed };
      case "move": return { effect: kind, to: "next_tile" };
      case "destroy":
      case "switch_side": return { effect: kind, ...aimed };
      default: return { effect: kind };
    }
  }

  /** Set a condition; an empty list or null means any, so the condition is dropped. */
  function setCondition(item, name, value) {
    if (value === null || value.length === 0) delete item.if[name];
    else item.if[name] = value;
  }

  function toggleCondition(item, name, value) {
    const chosen = item.if[name] ?? [];
    const next = chosen.includes(value) ? chosen.filter((other) => other !== value) : [...chosen, value];
    setCondition(item, name, typeof value === "number" ? next.sort() : next);
  }

  /** The piece types a tile turns pieces into, which a board with it must have. */
  function neededPieces(definition) {
    const effects = (definition.functions ?? []).flatMap((item) => item.do);
    return [...new Set(effects.filter((effect) => effect.effect === "transform").map((effect) => effect.into))];
  }

  /** Starting points that show what functions can do. */
  const EXAMPLES = [
    {
      name: "portal", description: "Sends a piece on to the next portal.",
      definition: { symbol: "◎", color: "#8a4fbf", functions: [{ on: "enter", if: {}, do: [{ effect: "move", to: "next_tile" }] }] },
    },
    {
      name: "turntable", description: "Turns a piece as it arrives and again as it leaves.",
      definition: {
        symbol: "↻", color: "#c98a2e",
        functions: ["enter", "leave"].map((on) => ({ on, if: {}, do: [{ effect: "turn", by: 1 }] })),
      },
    },
    {
      name: "mine", description: "Destroys anything but a king, and all its neighbours.",
      definition: {
        symbol: "✸", color: "#35333a",
        functions: [{
          on: "enter",
          if: { kinds: ["mirror", "laser", "defender", "double_mirror", "switch", "splitter"] },
          do: [{ effect: "destroy" }, { effect: "destroy", target: "adjacent", whose: "any" }],
        }],
      },
    },
    {
      name: "forge", description: "Turns a mirror into a splitter, and a splitter into a mirror.",
      definition: {
        symbol: "⚒", color: "#6d7a86",
        functions: [["mirror", "splitter"], ["splitter", "mirror"]].map(([from, into]) => ({
          on: "enter", if: { kinds: [from] }, do: [{ effect: "transform", into }],
        })),
      },
    },
    {
      name: "throne", description: "A king that reaches it wins.",
      definition: { symbol: "♛", color: "#b59a2c", functions: [{ on: "enter", if: { kinds: ["king"] }, do: [{ effect: "win" }] }] },
    },
    {
      name: "safe_house", description: "Only its owner may enter, and moves again after leaving.",
      definition: { symbol: "⌂", color: "#3d8b6b", one_player: true, functions: [{ on: "leave", if: {}, do: [{ effect: "extra_turn" }] }] },
    },
  ];

  return {
    GRID, ALL_AROUND, EXAMPLES, clone, toName,
    newPiece, pieceToForm, formToPiece, setSide, toggleExit, toggleFireDirection, hasMove, toggleMove, longMoves,
    newTile, tileToForm, newFunction, newEffect, setCondition, toggleCondition, neededPieces,
  };
})();
