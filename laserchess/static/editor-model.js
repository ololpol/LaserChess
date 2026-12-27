"use strict";

/*
 * The board being edited: a setup document with undo and redo. Nothing here
 * touches the page. Every edit works on a fresh copy, so a snapshot is never
 * changed after it has been stored.
 *
 * With symmetric editing on, an edit is repeated for the opponent rotated 180
 * degrees about the middle of the board, as one undo step. A piece's partner is
 * the opponent's piece of the same kind on the opposite square.
 */
const EditorModel = (() => {
  const STEPS = [[0, -1], [1, 0], [0, 1], [-1, 0]];
  const UNDO_LIMIT = 500;
  const UNPAIRED = "Only that piece changed: it had no matching piece on the opposite square.";

  const clone = (value) => JSON.parse(JSON.stringify(value));

  /** Fill in what the server would default, so every piece can be drawn and referred to. */
  function normalize(setup) {
    const result = clone(setup);
    result.royal_piece_types ??= [];
    result.pieces ??= [];
    result.spaces ??= [];
    const ids = new Set(result.pieces.map((piece) => piece.id));
    for (const piece of result.pieces) {
      piece.orientation ??= 0;
      if (piece.id === undefined) {
        piece.id = freeId(ids, piece.owner, piece.kind);
        ids.add(piece.id);
      }
    }
    return result;
  }

  function freeId(taken, owner, kind) {
    const stem = `${owner}-${kind.replaceAll("_", "-")}`;
    if (!taken.has(stem)) return stem;
    let number = 2;
    while (taken.has(`${stem}-${number}`)) number += 1;
    return `${stem}-${number}`;
  }

  function create() {
    let setup = null;
    let source = null; // the named board this started from
    let past = [];
    let future = [];
    let symmetryWanted = false;

    function commit(nextSetup, nextSource = source) {
      if (setup) {
        past.push({ setup, source });
        if (past.length > UNDO_LIMIT) past.shift();
      }
      future = [];
      setup = nextSetup;
      source = nextSource;
    }

    function travel(from, to) {
      if (!from.length) return false;
      to.push({ setup, source });
      ({ setup, source } = from.pop());
      return true;
    }

    const find = (id) => setup.pieces.find((piece) => piece.id === id);
    const pieceAt = (x, y) => setup.pieces.find((piece) => piece.x === x && piece.y === y);

    const canMirror = () => setup.players.length === 2;
    const symmetric = () => symmetryWanted && canMirror();
    const otherPlayer = (owner) => setup.players[1 - setup.players.indexOf(owner)];
    const oppositeSquare = (x, y) => ({ x: setup.width - 1 - x, y: setup.height - 1 - y });

    /** Where and how the opponent's copy of `piece` stands. */
    function image(piece) {
      return {
        kind: piece.kind,
        owner: otherPlayer(piece.owner),
        ...oppositeSquare(piece.x, piece.y),
        orientation: (piece.orientation + 2) % 4,
      };
    }

    function matchOf(piece) {
      const wanted = image(piece);
      const found = pieceAt(wanted.x, wanted.y);
      return found?.kind === wanted.kind && found.owner === wanted.owner ? found : null;
    }

    const partner = (piece) => (symmetric() ? matchOf(piece) : null);

    /** Why `owner` cannot have a piece on this square, or "" if it can. `leaving` lists ids that make room. */
    function obstacle(owner, x, y, leaving = []) {
      if (x < 0 || y < 0 || x >= setup.width || y >= setup.height) return "That is off the board.";
      const occupant = pieceAt(x, y);
      if (occupant && !leaving.includes(occupant.id)) return `Square (${x}, ${y}) is already taken.`;
      const space = setup.spaces.find((item) => item.x === x && item.y === y);
      if (space?.blocks_movement) return `Square (${x}, ${y}) is blocked.`;
      if (space?.allowed_owners && !space.allowed_owners.includes(owner)) {
        return `Only ${space.allowed_owners.join(" or ")} may use square (${x}, ${y}).`;
      }
      return "";
    }

    function pairObstacle(owner, x, y, leaving = []) {
      const error = obstacle(owner, x, y, leaving);
      if (error) return error;
      const other = oppositeSquare(x, y);
      if (other.x === x && other.y === y) return "The centre square has no opposite, so a symmetric pair cannot use it.";
      const otherError = obstacle(otherPlayer(owner), other.x, other.y, leaving);
      return otherError && `The opposite piece does not fit. ${otherError}`;
    }

    function addProblem(owner, x, y) {
      return symmetric() ? pairObstacle(owner, x, y) : obstacle(owner, x, y);
    }

    function moveProblem(id, x, y) {
      const piece = find(id);
      if (piece.x === x && piece.y === y) return "";
      const twin = partner(piece);
      return twin ? pairObstacle(piece.owner, x, y, [id, twin.id]) : obstacle(piece.owner, x, y, [id]);
    }

    function facesBoard(x, y, orientation) {
      const [dx, dy] = STEPS[orientation];
      return x + dx >= 0 && y + dy >= 0 && x + dx < setup.width && y + dy < setup.height;
    }

    /** The first usable direction from `orientation`; lasers skip those facing off the board. */
    function usableOrientation(kind, x, y, orientation, step = 1) {
      if (!setup.piece_types[kind].fire) return orientation;
      for (let turns = 0; turns < 4; turns += 1) {
        const candidate = (orientation + turns * step + 4 * turns) % 4;
        if (facesBoard(x, y, candidate)) return candidate;
      }
      return orientation;
    }

    function add(owner, kind, x, y, orientation = 0) {
      const error = addProblem(owner, x, y);
      if (error) return { error };
      const next = clone(setup);
      const taken = new Set(next.pieces.map((piece) => piece.id));
      const piece = { id: freeId(taken, owner, kind), kind, owner, x, y, orientation: usableOrientation(kind, x, y, orientation) };
      next.pieces.push(piece);
      if (symmetric()) {
        const copy = image(piece);
        taken.add(piece.id);
        next.pieces.push({ id: freeId(taken, copy.owner, kind), ...copy });
      }
      commit(next);
      return { id: piece.id };
    }

    /** Change one piece, and make its partner the exact image of the result. */
    function change(id, values) {
      const piece = find(id);
      const twin = partner(piece);
      const note = symmetric() && !twin ? UNPAIRED : "";
      const next = clone(setup);
      const changed = Object.assign(next.pieces.find((item) => item.id === id), values);
      if (twin) Object.assign(next.pieces.find((item) => item.id === twin.id), image(changed));
      commit(next);
      return { id, note };
    }

    function move(id, x, y) {
      const piece = find(id);
      if (piece.x === x && piece.y === y) return {};
      const error = moveProblem(id, x, y);
      return error ? { error } : change(id, { x, y });
    }

    /** Where a piece would face after turning by `step` (1 clockwise, -1 anticlockwise). */
    function turned(piece, step) {
      return usableOrientation(piece.kind, piece.x, piece.y, (piece.orientation + step + 4) % 4, step);
    }

    function rotate(id, step) {
      const piece = find(id);
      const orientation = turned(piece, step);
      return orientation === piece.orientation ? {} : change(id, { orientation });
    }

    function remove(id) {
      const piece = find(id);
      const twin = partner(piece);
      const note = symmetric() && !twin ? UNPAIRED : "";
      const next = clone(setup);
      next.pieces = next.pieces.filter((item) => item.id !== id && item.id !== twin?.id);
      commit(next);
      return { id, note };
    }

    /** The pieces that keep the board from being symmetric. */
    function unmatched() {
      return setup.pieces.filter((piece) => {
        const twin = matchOf(piece);
        return !twin || !facesAlike(piece.kind, twin.orientation, image(piece).orientation);
      });
    }

    // Orientations that treat every beam alike are equal, e.g. any for a king, or 0 and 2 for a double mirror.
    function facesAlike(kind, first, second) {
      if (first === second) return true;
      const type = setup.piece_types[kind];
      if (type.fire) return false;
      const resolved = { ...type, destroy_on_hit: type.destroy_on_hit ?? true };
      const behaviour = (orientation) => JSON.stringify(
        PieceArt.outcomes(resolved, orientation).map(({ effect, exits }) => [effect, [...exits].sort()]),
      );
      return behaviour(first) === behaviour(second);
    }

    /** Whether the special spaces allow a symmetric game. */
    function spacesMatch() {
      const describe = (space, flip) => {
        const route = space?.ray_map ?? null;
        const owners = space?.allowed_owners ?? setup.players;
        return JSON.stringify([
          Boolean(space?.blocks_movement),
          route && [0, 1, 2, 3].map((direction) => {
            const out = route[flip ? (direction + 2) % 4 : direction];
            return flip && out !== null ? (out + 2) % 4 : out;
          }),
          (flip ? owners.map(otherPlayer) : [...owners]).sort(),
        ]);
      };
      const at = (x, y) => setup.spaces.find((space) => space.x === x && space.y === y);
      return setup.spaces.every((space) => {
        const other = oppositeSquare(space.x, space.y);
        return describe(space, false) === describe(at(other.x, other.y), true);
      });
    }

    /** Replace the opponent's pieces with the rotated copy of `owner`'s. */
    function mirrorFrom(owner) {
      const opponent = otherPlayer(owner);
      const kept = setup.pieces.filter((piece) => piece.owner === owner);
      const replaced = setup.pieces.filter((piece) => piece.owner === opponent).map((piece) => piece.id);
      for (const piece of kept) {
        const error = pairObstacle(owner, piece.x, piece.y, [piece.id, ...replaced]);
        if (error) return { error: `Cannot copy the ${owner} ${piece.kind.replaceAll("_", " ")} at (${piece.x}, ${piece.y}). ${error}` };
      }
      const taken = new Set(kept.map((piece) => piece.id));
      const copies = kept.map((piece) => {
        const copy = image(piece);
        // Keep the built-in naming, where red-mirror-2 faces blue-mirror-2.
        const named = piece.id.startsWith(`${owner}-`) ? `${opponent}${piece.id.slice(owner.length)}` : null;
        const id = named && !taken.has(named) ? named : freeId(taken, opponent, piece.kind);
        taken.add(id);
        return { id, ...copy };
      });
      // Lasers fire in list order, so list the first player's pieces first whichever side was copied.
      const pieces = owner === setup.players[0] ? [...kept, ...copies] : [...copies, ...kept];
      commit({ ...clone(setup), pieces: clone(pieces) });
      return { changed: true };
    }

    function clear() {
      if (setup.pieces.length) commit({ ...clone(setup), pieces: [] });
    }

    function load(nextSetup, nextSource) {
      const next = normalize(nextSetup);
      if (setup && nextSource === source && JSON.stringify(next) === JSON.stringify(setup)) return;
      commit(next, nextSource);
    }

    /** The board is now saved as `name`: so are the edits that led to it and follow from it. */
    function renameSource(name) {
      const previous = source;
      for (const stack of [past, future]) {
        for (let index = stack.length - 1; index >= 0 && stack[index].source === previous; index -= 1) {
          stack[index] = { ...stack[index], source: name };
        }
      }
      source = name;
    }

    /** The saved board `name` is gone, so nothing is a variation of it any more. */
    function forgetSource(name) {
      for (const stack of [past, future]) {
        stack.forEach((entry, index) => {
          if (entry.source === name) stack[index] = { ...entry, source: null };
        });
      }
      if (source === name) source = null;
    }

    return {
      get setup() { return setup; },
      get source() { return source; },
      get canUndo() { return past.length > 0; },
      get canRedo() { return future.length > 0; },
      get symmetryWanted() { return symmetryWanted; },
      set symmetryWanted(value) { symmetryWanted = Boolean(value); },
      get canMirror() { return canMirror(); },
      get symmetric() { return symmetric(); },
      undo: () => travel(past, future),
      redo: () => travel(future, past),
      find, pieceAt, oppositeSquare, partner, addProblem, moveProblem, turned,
      add, move, rotate, remove, clear, load, unmatched, spacesMatch, mirrorFrom,
      renameSource, forgetSource,
    };
  }

  return { create, normalize };
})();
