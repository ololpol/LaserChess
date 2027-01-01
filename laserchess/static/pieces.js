"use strict";

/*
 * Draws pieces, beams and move highlights as SVG, from the rules of each piece type.
 *
 * The engine indexes ray_map and destroy_on_hit by the direction the beam is
 * TRAVELLING in (0 = north, clockwise), relative to the piece. A beam travelling
 * north hits the piece's south face, so a face is always opposite to its index.
 */
const PieceArt = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const STEPS = [[0, -1], [1, 0], [0, 1], [-1, 0]];
  const SIDES = ["top", "right", "bottom", "left"];
  const COLORS = [
    { name: "red", fill: "#b84f42", line: "#ffad9c" },
    { name: "blue", fill: "#3f6da3", line: "#a9cbf5" },
    { name: "violet", fill: "#7a559f", line: "#d4b5f2" },
    { name: "teal", fill: "#2b7e78", line: "#93ded6" },
    { name: "neutral", fill: "#746e5d", line: "#d0c8ac" },
  ];
  const INK = "#151a14";
  const MIRROR = "#d8fbff";
  const DANGER = "#ffc233";
  const SHIELD = "#eef1f4";
  const BEAM = "#fff36b";
  const HINT = "#ff6fdc";

  const opposite = (direction) => (direction + 2) % 4;

  function svg(tag, attributes = {}, children = []) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    node.append(...children);
    return node;
  }

  function color(players, owner) {
    return COLORS[Math.max(0, players.indexOf(owner)) % COLORS.length];
  }

  /** What happens to a beam entering through `side` (board directions). */
  function outcome(definition, orientation, side) {
    const travel = opposite(side);
    const local = (travel - orientation + 4) % 4;
    const destroyed = Array.isArray(definition.destroy_on_hit)
      ? definition.destroy_on_hit[local]
      : definition.destroy_on_hit;
    // Destruction always wins over the ray map, as in Game._trace.
    if (destroyed) return { side, travel, effect: "destroy", exits: [] };
    const output = definition.ray_map?.[local] ?? null;
    if (output === null) return { side, travel, effect: "block", exits: [] };
    const exits = [].concat(output).map((exit) => (exit + orientation) % 4);
    return { side, travel, effect: "redirect", exits };
  }

  /** The board directions a firing piece shoots in, the one it faces first. */
  function fireDirections(definition, orientation) {
    return (definition.fire_directions ?? [0]).map((direction) => (direction + orientation) % 4);
  }

  function outcomes(definition, orientation) {
    return [0, 1, 2, 3].map((side) => outcome(definition, orientation, side));
  }

  function describe(result) {
    if (result.effect === "destroy") return "destroys it";
    if (result.effect === "block") return "is blocked";
    const exits = result.exits.map((exit) => SIDES[exit]).join(" + ");
    return result.exits.length > 1 ? `splits to ${exits}` : `exits ${exits}`;
  }

  /**
   * How to draw the redirecting part of a piece: one diagonal mirror when that is
   * exactly what the rules amount to, otherwise an arrow for every route.
   */
  function optics(results) {
    const redirects = results.filter((result) => result.effect === "redirect");
    if (!redirects.length) return null;
    const diagonals = {
      "/": [1, 0, 3, 2],
      "\\": [3, 2, 1, 0],
    };
    for (const [shape, turn] of Object.entries(diagonals)) {
      const reflects = redirects.every(({ travel, exits }) => exits.length === 1 && exits[0] === turn[travel]);
      const splits = redirects.every(
        ({ travel, exits }) => exits.length === 2 && exits.includes(travel) && exits.includes(turn[travel]),
      );
      if (reflects || splits) return { shape, split: splits };
    }
    return { shape: "routes", redirects };
  }

  function arrow(from, to, stroke, width, dashes = "") {
    const dx = to[0] - from[0];
    const dy = to[1] - from[1];
    const length = Math.hypot(dx, dy);
    if (!length) return svg("g");
    const [ux, uy] = [dx / length, dy / length];
    const head = Math.min(width * 3, length);
    const base = [to[0] - ux * head, to[1] - uy * head];
    const half = head * 0.6;
    const shaft = { x1: from[0], y1: from[1], x2: base[0], y2: base[1], stroke, "stroke-width": width };
    if (dashes) shaft["stroke-dasharray"] = dashes;
    return svg("g", {}, [
      svg("line", shaft),
      svg("polygon", {
        points: `${to[0]},${to[1]} ${base[0] - uy * half},${base[1] + ux * half} ${base[0] + uy * half},${base[1] - ux * half}`,
        fill: stroke,
      }),
    ]);
  }

  /** The contents of one piece in a 100 x 100 box. `ghost` (true or "inset") draws it as an outline. */
  function glyph(piece, game, ghost = false) {
    const definition = game.piece_types[piece.kind];
    const palette = color(game.players, piece.owner);
    const results = outcomes(definition, piece.orientation);
    const surface = optics(results);
    const tint = (fill) => (ghost ? palette.line : fill);
    const nodes = [];

    const body = {
      x: 4, y: 4, width: 92, height: 92, rx: 15,
      fill: ghost ? INK : palette.fill,
      stroke: palette.line,
      "stroke-width": ghost ? 5 : 3,
    };
    if (ghost) {
      // An inset sits on another piece, so it needs a solid background to be legible.
      body["fill-opacity"] = ghost === "inset" ? 0.92 : 0.4;
      body["stroke-dasharray"] = "10 7";
    }
    nodes.push(svg("rect", body));

    for (const { side, effect } of results) {
      if (effect === "redirect") continue;
      // Both marks are drawn on the top edge and turned into place.
      const mark = effect === "destroy"
        ? svg("path", { d: "M22 6 H78 L71 16 L64 6 L57 16 L50 6 L43 16 L36 6 L29 16 Z", fill: tint(DANGER) })
        : svg("rect", { x: 17, y: 4, width: 66, height: 13, rx: 4, fill: tint(SHIELD), stroke: INK, "stroke-width": 2 });
      mark.setAttribute("transform", `rotate(${side * 90} 50 50)`);
      nodes.push(mark);
    }

    if (surface?.shape === "routes") {
      for (const { side, exits } of surface.redirects) {
        for (const exit of exits) {
          const entry = [50 + STEPS[side][0] * 36, 50 + STEPS[side][1] * 36];
          const end = [50 + STEPS[exit][0] * 40, 50 + STEPS[exit][1] * 40];
          nodes.push(svg("line", { x1: entry[0], y1: entry[1], x2: 50, y2: 50, stroke: tint(MIRROR), "stroke-width": 5 }));
          nodes.push(arrow([50, 50], end, tint(MIRROR), 6));
        }
      }
    } else if (surface) {
      const rising = surface.shape === "/";
      const line = { x1: 23, y1: rising ? 77 : 23, x2: 77, y2: rising ? 23 : 77, "stroke-linecap": "round" };
      if (!ghost) nodes.push(svg("line", { ...line, stroke: INK, "stroke-width": 17 }));
      const face = { ...line, stroke: tint(MIRROR), "stroke-width": 10 };
      if (surface.split) Object.assign(face, { "stroke-dasharray": "12 9", "stroke-linecap": "butt" });
      nodes.push(svg("line", face));
    }

    const written = (text, x, y, size, fill) => {
      const node = svg("text", { x, y, "text-anchor": "middle", "font-size": size, "font-weight": 700, fill: tint(fill) });
      node.textContent = text;
      return node;
    };
    const shots = definition.fire ? fireDirections(definition, piece.orientation) : [];
    // A laser that only fires when it acts itself has a dashed ring.
    const ring = { stroke: tint(BEAM), "stroke-width": 4, ...(definition.fire_when === "acting" ? { "stroke-dasharray": "7 5" } : {}) };
    let symbolPlaced = false;
    if (shots.length > 1 || (shots.length && shots[0] !== piece.orientation)) {
      for (const direction of shots) {
        nodes.push(svg("path", { d: "M50 12 L65 34 H56 V50 H44 V34 H35 Z", fill: tint(BEAM), transform: `rotate(${direction * 90} 50 50)` }));
      }
      nodes.push(svg("circle", { cx: 50, cy: 50, r: 16, fill: INK, ...ring }));
      if (definition.symbol) nodes.push(written(definition.symbol, 50, 58, definition.symbol.length > 1 ? 16 : 22, "#ffffff"));
      symbolPlaced = true;
    } else if (definition.fire) {
      nodes.push(svg("g", { transform: `rotate(${piece.orientation * 90} 50 50)` }, [
        svg("circle", { cx: 50, cy: 59, r: 19, fill: ghost ? "none" : INK, ...ring }),
        svg("path", { d: "M50 14 L68 42 H56 V59 H44 V42 H32 Z", fill: tint(BEAM) }),
      ]));
    } else if (definition.swap) {
      nodes.push(
        svg("circle", { cx: 50, cy: 50, r: 19, fill: INK, stroke: tint(MIRROR), "stroke-width": 2 }),
        arrow([37, 44], [63, 44], tint(MIRROR), 4),
        arrow([63, 56], [37, 56], tint(MIRROR), 4),
      );
    } else if (game.royal_piece_types.includes(piece.kind)) {
      nodes.push(svg("path", {
        d: "M25 70 L21 33 L38 47 L50 25 L62 47 L79 33 L75 70 Z",
        fill: tint("#fff4cf"), stroke: INK, "stroke-width": 3, "stroke-linejoin": "round",
      }));
    } else if (!surface) {
      if (results.some((result) => result.effect === "block")) {
        nodes.push(svg("path", {
          d: "M50 27 L71 35 V51 Q71 69 50 77 Q29 69 29 51 V35 Z",
          fill: tint(SHIELD), stroke: INK, "stroke-width": 3,
        }));
      } else {
        nodes.push(written(definition.symbol || piece.kind.slice(0, 1).toUpperCase(), 50, 65, 42, "#ffffff"));
        symbolPlaced = true;
      }
    }
    if (definition.symbol && !symbolPlaced) {
      nodes.push(
        svg("circle", { cx: 79, cy: 79, r: 15, fill: INK, stroke: palette.line, "stroke-width": 2 }),
        written(definition.symbol, 79, 86, definition.symbol.length > 1 ? 14 : 20, "#ffffff"),
      );
    }
    return nodes;
  }

  function icon(piece, game, className = "piece") {
    return svg("svg", { viewBox: "0 0 100 100", class: className, "aria-hidden": "true", focusable: "false" }, glyph(piece, game));
  }

  /** A piece with one incoming beam and everything that comes out of it. */
  function diagram(piece, game, result) {
    const { side, effect, exits } = result;
    const at = (direction, distance) => [50 + STEPS[direction][0] * distance, 50 + STEPS[direction][1] * distance];
    const nodes = [...glyph(piece, game)];
    // An exit through the entry side sits beside the incoming arrow instead of hiding it.
    nodes.push(arrow(at(side, 92), at(side, 49), BEAM, 9));
    for (const exit of exits) {
      const shift = exit === side ? 22 : 0;
      const [sx, sy] = STEPS[(exit + 1) % 4];
      const move = ([x, y]) => [x + sx * shift, y + sy * shift];
      nodes.push(arrow(move(at(exit, 50)), move(at(exit, 92)), "#6ff0ff", 9));
    }
    if (effect === "destroy") {
      const cross = "M22 22 L78 78 M78 22 L22 78";
      nodes.push(
        svg("path", { d: cross, stroke: INK, "stroke-width": 18, fill: "none" }),
        svg("path", { d: cross, stroke: "#ff5b45", "stroke-width": 11, fill: "none" }),
      );
    }
    return svg("svg", { viewBox: "-44 -44 188 188", class: "beam-diagram", "aria-hidden": "true" }, nodes);
  }

  // Everything below is in board coordinates, where one square is one unit.

  const center = ({ x, y }) => [x + 0.5, y + 0.5];

  function placedGhost(piece, game, inset = false) {
    const size = inset ? 0.46 : 0.9;
    const margin = inset ? 0.01 : 0.05;
    return svg(
      "g",
      { class: "ghost", transform: `translate(${piece.x + margin} ${piece.y + margin}) scale(${size / 100})` },
      glyph(piece, game, inset ? "inset" : true),
    );
  }

  function highlight({ x, y }, stroke) {
    return svg("rect", { x: x + 0.025, y: y + 0.025, width: 0.95, height: 0.95, rx: 0.14, fill: "none", stroke, "stroke-width": 0.05 });
  }

  /** An outlined arrow between two squares. `shift` moves it sideways, to separate a pair. */
  function travelArrow(from, to, stroke, shift = 0) {
    const [start, end] = [center(from), center(to)];
    const length = Math.hypot(end[0] - start[0], end[1] - start[1]);
    const [ux, uy] = [(end[0] - start[0]) / length, (end[1] - start[1]) / length];
    const at = (along, across) => `${start[0] + ux * along - uy * (across + shift)},${start[1] + uy * along + ux * (across + shift)}`;
    const [tail, tip] = [length * 0.22, length * 0.78];
    const neck = tip - 0.22;
    const points = [at(tail, -0.04), at(neck, -0.04), at(neck, -0.13), at(tip, 0), at(neck, 0.13), at(neck, 0.04), at(tail, 0.04)];
    return svg("polygon", { class: "move-arrow", points: points.join(" "), fill: stroke, stroke: INK, "stroke-width": 0.025, "stroke-linejoin": "round" });
  }

  function turnArrow(piece, clockwise, stroke) {
    // A clockwise arc over the top right, mirrored for anticlockwise.
    const flip = clockwise ? "" : " translate(100 0) scale(-1 1)";
    return svg("g", { class: "turn-arrow", transform: `translate(${piece.x} ${piece.y}) scale(0.01)${flip}` }, [
      svg("path", { d: "M50 5 A45 45 0 0 1 94 43", fill: "none", stroke: INK, "stroke-width": 12 }),
      svg("path", { d: "M50 5 A45 45 0 0 1 94 43", fill: "none", stroke, "stroke-width": 6 }),
      svg("polygon", { points: "94,63 81,39 100,38", fill: stroke, stroke: INK, "stroke-width": 2 }),
    ]);
  }

  function beamPoints(laser, beam) {
    // In a preview, a branch begins where it splits off rather than at the laser.
    const points = [center(beam.start || laser.origin), ...beam.path.map(center)];
    const [dx, dy] = STEPS[beam.direction];
    const last = points[points.length - 1];
    if (beam.stop_reason === "edge") {
      points.push([last[0] + dx * 0.5, last[1] + dy * 0.5]);
    } else if (beam.stop_reason === "piece" || beam.stop_reason === "space") {
      const end = beam.path[beam.path.length - 1];
      const destroyed = laser.removed.some((piece) => piece.x === end.x && piece.y === end.y);
      // A blocked beam stops at the face it hit; a destroying one reaches the centre.
      if (!destroyed) points[points.length - 1] = [last[0] - dx * 0.38, last[1] - dy * 0.38];
    }
    return points;
  }

  function beams(lasers) {
    const casings = [];
    const cores = [];
    for (const laser of lasers) {
      for (const beam of laser.paths || []) {
        const points = beamPoints(laser, beam);
        const line = { points: points.map((point) => point.join(",")).join(" "), fill: "none", "stroke-linejoin": "round" };
        casings.push(svg("polyline", { ...line, stroke: INK, "stroke-width": 0.11, "stroke-opacity": 0.4 }));
        cores.push(svg("polyline", { ...line, class: "beam", stroke: BEAM, "stroke-width": 0.055 }));
      }
    }
    // All casings first, so one branch of a split does not darken another.
    return svg("g", { class: "beams" }, [...casings, ...cores]);
  }

  function previousMove(game) {
    const last = game.last_action;
    if (!last?.before) return [];
    const nodes = [beams(last.lasers)];
    const tileEvents = last.tiles ?? [];
    const removed = [
      ...last.lasers.flatMap((laser) => laser.removed),
      ...tileEvents.filter((event) => event.effect === "destroy").map((event) => event.before),
    ];
    const taken = (square) => [...game.pieces, ...removed].some((piece) => piece.x === square.x && piece.y === square.y);

    last.before.forEach((was, index) => {
      // A swap moves each piece to where the other one was.
      const now = last.type === "move" ? last : last.type === "swap" ? last.before[1 - index] : was;
      nodes.push(highlight(now, "#ffffff"));
      if (last.type === "rotate") {
        nodes.push(turnArrow(was, (was.orientation + 1) % 4 === last.orientation, "#ffffff"));
      } else {
        nodes.push(travelArrow(was, now, "#ffffff", last.type === "swap" ? 0.15 : 0));
      }
      // Shrink the outline into the corner when something stands on that square now.
      nodes.push(placedGhost(was, game, taken(was)));
    });
    for (const { tile, effect, before, after } of tileEvents) {
      if (!before || effect === "destroy") continue;
      const tint = game.tile_types?.[tile]?.color || "#ffffff";
      nodes.push(highlight(after, tint));
      if (effect === "move") nodes.push(travelArrow(before, after, tint));
    }
    for (const piece of removed) {
      const cross = `M${piece.x + 0.16} ${piece.y + 0.16} l0.68 0.68 M${piece.x + 0.84} ${piece.y + 0.16} l-0.68 0.68`;
      nodes.push(
        placedGhost(piece, game),
        svg("path", { class: "destroyed", d: cross, fill: "none", stroke: "#ff5b45", "stroke-width": 0.07, "stroke-linecap": "round" }),
      );
    }
    return nodes;
  }

  function suggestion(game, action) {
    const piece = game.pieces.find((item) => item.id === action.piece_id);
    if (!piece) return [];
    const nodes = [highlight(piece, HINT)];
    if (action.type === "rotate") {
      nodes.push(turnArrow(piece, action.direction === "cw", HINT));
      return nodes;
    }
    const to = action.type === "move" ? action : game.pieces.find((item) => item.id === action.target_id);
    if (to) nodes.push(highlight(to, HINT), travelArrow(piece, to, HINT));
    return nodes;
  }

  function overlay(game, hint) {
    const previous = svg("g", { class: "previous-move", opacity: hint ? 0.3 : 1 }, previousMove(game));
    return hint ? [previous, svg("g", { class: "hint-move" }, suggestion(game, hint))] : [previous];
  }

  return { SIDES, color, fireDirections, outcomes, describe, icon, diagram, beams, overlay };
})();
