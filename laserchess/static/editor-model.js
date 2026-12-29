"use strict";

/*
 * The board being edited: a setup document with undo and redo. Nothing here
 * touches the page. Every edit works on a fresh copy, so a snapshot is never
 * changed after it has been stored.
 *
 * With symmetric editing on, an edit is repeated for the opponent rotated 180
 * degrees about the middle of the board, as one undo step. A piece's partner is
 * the opponent's piece of the same kind on the opposite square, and a restricted
 * square's partner is the opposite square restricted to the opponent.
 *
 * A restricted square is a space whose `allowed_owners` lists one player: only
 * that player's pieces may enter it.
 */
const EditorModel = (() => {
  const STEPS = [[0, -1], [1, 0], [0, 1], [-1, 0]];
  const UNDO_LIMIT = 500;
  const UNPAIRED = "Only that piece changed: it had no matching piece on the opposite square.";
  const UNPAIRED_SQUARE = "Only that square changed: the opposite square was not restricted to the other side.";

  const clone = (value) => JSON.parse(JSON.stringify(value));

  const spaceIn = (spaces, x, y) => spaces.find((space) => space.x === x && space.y === y);

  /** The one player a space is restricted to, or null. */
  const reservedFor = (space) => (space?.allowed_owners?.length === 1 ? space.allowed_owners[0] : null);

  /** Restrict square (x, y) of `spaces` to `owners`, or lift its restriction if `owners` is null. */
  function setOwners(spaces, x, y, owners) {
    let space = spaceIn(spaces, x, y);
    if (owners) {
      if (!space) spaces.push(space = { x, y });
      space.allowed_owners = [...owners];
    } else if (space) {
      delete space.allowed_owners;
      // A space with nothing special left about it is an ordinary square.
      if (Object.keys(space).every((key) => key === "x" || key === "y")) spaces.splice(spaces.indexOf(space), 1);
    }
  }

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

    /**
     * Why `owner` cannot have a piece on this square, or "" if it can. `leaving` lists ids that make room;
     * `spaces` are the special spaces to check against, if not the board's own.
     */
    function obstacle(owner, x, y, leaving = [], spaces = setup.spaces) {
      if (x < 0 || y < 0 || x >= setup.width || y >= setup.height) return "That is off the board.";
      const occupant = pieceAt(x, y);
      if (occupant && !leaving.includes(occupant.id)) return `Square (${x}, ${y}) is already taken.`;
      const space = spaceIn(spaces, x, y);
      if (space?.blocks_movement) return `Square (${x}, ${y}) is blocked.`;
      if (space?.allowed_owners && !space.allowed_owners.includes(owner)) {
        return `Only ${space.allowed_owners.join(" or ")} may use square (${x}, ${y}).`;
      }
      return "";
    }

    function pairObstacle(owner, x, y, leaving = [], spaces = setup.spaces) {
      const error = obstacle(owner, x, y, leaving, spaces);
      if (error) return error;
      const other = oppositeSquare(x, y);
      if (other.x === x && other.y === y) return "The centre square has no opposite, so a symmetric pair cannot use it.";
      const otherError = obstacle(otherPlayer(owner), other.x, other.y, leaving, spaces);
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

    /**
     * The pairs of pieces that trade places when `id` is dragged onto `targetId`. With symmetric editing,
     * their partners trade too if both have one; a piece swapped with its own partner needs nothing more.
     */
    function pieceSwaps(id, targetId) {
      const [piece, target] = [find(id), find(targetId)];
      const swaps = [[piece, target]];
      const [twin, targetTwin] = [partner(piece), partner(target)];
      if (twin && targetTwin && twin.id !== target.id) swaps.push([twin, targetTwin]);
      return swaps;
    }

    const swapsWithOwnPartner = (id, targetId) => partner(find(id))?.id === targetId;

    /** Why `id` and `targetId` cannot trade places, or "" if they can. */
    function swapProblem(id, targetId) {
      if (id === targetId) return "";
      const swaps = pieceSwaps(id, targetId);
      const leaving = swaps.flat().map((piece) => piece.id);
      for (const [index, [first, second]] of swaps.entries()) {
        const prefix = index ? "The opposite pieces cannot swap. " : "";
        const error = obstacle(first.owner, second.x, second.y, leaving) || obstacle(second.owner, first.x, first.y, leaving);
        if (error) return prefix + error;
      }
      return "";
    }

    /** Whether swapping `id` with `targetId` also swaps the pieces on the opposite squares. */
    const swapPairs = (id, targetId) => pieceSwaps(id, targetId).length === 2;

    /** Trade the places of two pieces, and with symmetric editing those of their partners. */
    function swap(id, targetId) {
      if (id === targetId) return {};
      const error = swapProblem(id, targetId);
      if (error) return { error };
      const swaps = pieceSwaps(id, targetId);
      const paired = swaps.length === 2 || swapsWithOwnPartner(id, targetId);
      const note = symmetric() && !paired
        ? "Only those two pieces changed: they did not both have matching pieces on the opposite squares."
        : "";
      const next = clone(setup);
      const inNext = (piece) => next.pieces.find((item) => item.id === piece.id);
      const [first, second] = swaps[0].map(inNext);
      [first.x, first.y, second.x, second.y] = [second.x, second.y, first.x, first.y];
      if (swaps.length === 2) {
        // The partners become the exact images of the swapped pieces, as when moving a pair.
        Object.assign(inNext(swaps[1][0]), image(first));
        Object.assign(inNext(swaps[1][1]), image(second));
      }
      commit(next);
      return { id, note };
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

    /** Why square (x, y) cannot be restricted to `owner`, or "" if it can. */
    function restrictionObstacle(owner, x, y) {
      return ownersObstacle([owner], x, y);
    }

    /** Why square (x, y) cannot become one only `owners` may enter, or "" if it can. */
    function ownersObstacle(owners, x, y) {
      if (spaceIn(setup.spaces, x, y)?.blocks_movement) return `Square (${x}, ${y}) is blocked, so no piece can enter it anyway.`;
      const occupant = pieceAt(x, y);
      if (occupant && !owners.includes(occupant.owner)) {
        return `The ${occupant.owner} ${occupant.kind.replaceAll("_", " ")} on (${x}, ${y}) would be on a square only ${owners.join(" or ")} may enter.`;
      }
      return "";
    }

    function restrictionProblem(owner, x, y) {
      const error = restrictionObstacle(owner, x, y);
      if (error || !symmetric()) return error;
      const other = oppositeSquare(x, y);
      if (other.x === x && other.y === y) return "The centre square has no opposite, so it cannot be restricted to one side symmetrically.";
      const otherError = restrictionObstacle(otherPlayer(owner), other.x, other.y);
      return otherError && `The opposite square cannot be restricted. ${otherError}`;
    }

    /** Whether clicking (x, y) with the restricted-square tool for `owner` would lift a restriction. */
    const liftsRestriction = (owner, x, y) => reservedFor(spaceIn(setup.spaces, x, y)) === owner;

    /** Why the restricted-square tool for `owner` cannot be used on (x, y), or "" if it can. */
    const restrictProblem = (owner, x, y) => (liftsRestriction(owner, x, y) ? "" : restrictionProblem(owner, x, y));

    /**
     * Restrict square (x, y) to `owner`, or lift the restriction if it already is one.
     * With symmetric editing, the opposite square is restricted to (or freed from) the opponent.
     */
    function restrict(owner, x, y) {
      const next = clone(setup);
      const other = oppositeSquare(x, y);
      if (liftsRestriction(owner, x, y)) {
        setOwners(next.spaces, x, y, null);
        let note = "";
        if (symmetric()) {
          const paired = (other.x !== x || other.y !== y)
            && reservedFor(spaceIn(setup.spaces, other.x, other.y)) === otherPlayer(owner);
          if (paired) setOwners(next.spaces, other.x, other.y, null);
          else note = UNPAIRED_SQUARE;
        }
        commit(next);
        return { changed: true, note };
      }
      const error = restrictionProblem(owner, x, y);
      if (error) return { error };
      setOwners(next.spaces, x, y, [owner]);
      if (symmetric()) setOwners(next.spaces, other.x, other.y, [otherPlayer(owner)]);
      commit(next);
      return { changed: true };
    }

    /** The opposite square restricted to the opponent, which symmetric editing moves along with (x, y). */
    function restrictionPartner(x, y) {
      const owner = reservedFor(spaceIn(setup.spaces, x, y));
      if (!symmetric() || !owner) return null;
      const other = oppositeSquare(x, y);
      if (other.x === x && other.y === y) return null;
      return reservedFor(spaceIn(setup.spaces, other.x, other.y)) === otherPlayer(owner) ? other : null;
    }

    const ownersAt = (square) => spaceIn(setup.spaces, square.x, square.y)?.allowed_owners ?? null;
    const sameSquare = (a, b) => a.x === b.x && a.y === b.y;

    /**
     * The pairs of squares whose restrictions trade places when (x, y)'s is dragged to (toX, toY):
     * moving onto an open square is trading with nothing. With symmetric editing the paired
     * square trades with the opposite of the target, unless the target is the pair itself.
     */
    function restrictionSwaps(x, y, toX, toY) {
      const to = { x: toX, y: toY };
      const swaps = [[{ x, y }, to]];
      const partner = restrictionPartner(x, y);
      if (partner && !sameSquare(partner, to)) swaps.push([partner, oppositeSquare(toX, toY)]);
      return swaps;
    }

    /** Why the restriction on (x, y) cannot move to, or swap with, (toX, toY), or "" if it can. */
    function moveRestrictionProblem(x, y, toX, toY) {
      if (!reservedFor(spaceIn(setup.spaces, x, y))) return `Square (${x}, ${y}) is not restricted to one side.`;
      if (x === toX && y === toY) return "";
      if (toX < 0 || toY < 0 || toX >= setup.width || toY >= setup.height) return "That is off the board.";
      const swaps = restrictionSwaps(x, y, toX, toY);
      if (swaps.length === 2 && sameSquare(swaps[1][1], swaps[0][1])) {
        return "The centre square has no opposite, so a symmetric pair cannot use it.";
      }
      for (const [index, [from, to]] of swaps.entries()) {
        const prefix = index ? "The opposite square cannot move there. " : "";
        // Each square takes the other's restriction; pieces stay where they are.
        for (const [here, there] of [[to, from], [from, to]]) {
          const owners = ownersAt(there);
          const error = owners && ownersObstacle(owners, here.x, here.y);
          if (error) return prefix + error;
        }
      }
      return "";
    }

    /**
     * Move the restriction on (x, y) to (toX, toY), or swap it with the restriction there.
     * Pieces stay where they are. With symmetric editing, the opposite squares change to match.
     */
    function moveRestriction(x, y, toX, toY) {
      if (x === toX && y === toY) return {};
      const error = moveRestrictionProblem(x, y, toX, toY);
      if (error) return { error };
      const swaps = restrictionSwaps(x, y, toX, toY);
      const note = symmetric() && !restrictionPartner(x, y) ? UNPAIRED_SQUARE : "";
      const next = clone(setup);
      for (const [from, to] of swaps) {
        const [fromOwners, toOwners] = [ownersAt(from), ownersAt(to)];
        setOwners(next.spaces, from.x, from.y, toOwners);
        setOwners(next.spaces, to.x, to.y, fromOwners);
      }
      commit(next);
      return { changed: true, note };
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

    /**
     * Whether the special spaces allow a symmetric game: `restricted` for who may enter them,
     * `other` for everything else (blocked squares and beam routes).
     */
    function spacesMatch() {
      const owners = (space, flip) => {
        const allowed = space?.allowed_owners ?? setup.players;
        return JSON.stringify((flip ? allowed.map(otherPlayer) : [...allowed]).sort());
      };
      const rest = (space, flip) => {
        const route = space?.ray_map ?? null;
        return JSON.stringify([
          Boolean(space?.blocks_movement),
          route && [0, 1, 2, 3].map((direction) => {
            const out = route[flip ? (direction + 2) % 4 : direction];
            return flip && out !== null ? (out + 2) % 4 : out;
          }),
        ]);
      };
      const matches = (describe) => setup.spaces.every((space) => {
        const other = oppositeSquare(space.x, space.y);
        return describe(space, false) === describe(spaceIn(setup.spaces, other.x, other.y), true);
      });
      return { restricted: matches(owners), other: matches(rest) };
    }

    /** The players that have restricted squares. */
    const reservingPlayers = () => setup.players.filter((player) => setup.spaces.some((space) => reservedFor(space) === player));

    /**
     * Replace the opponent's pieces and restricted squares with the rotated copy of `owner`'s.
     * Other special spaces, and squares open to both players, are left as they are.
     */
    function mirrorFrom(owner) {
      const opponent = otherPlayer(owner);
      const images = new Map(); // the squares that become the opponent's
      for (const space of setup.spaces.filter((item) => reservedFor(item) === owner)) {
        const other = oppositeSquare(space.x, space.y);
        const where = `(${space.x}, ${space.y})`;
        const target = spaceIn(setup.spaces, other.x, other.y);
        if (other.x === space.x && other.y === space.y) {
          return { error: `Cannot copy the ${owner} square at ${where}: the centre square has no opposite.` };
        }
        if (reservedFor(target) === owner) {
          return { error: `Cannot copy the ${owner} squares at ${where} and (${other.x}, ${other.y}): each is the other's opposite.` };
        }
        if (target?.blocks_movement) {
          return { error: `Cannot copy the ${owner} square at ${where}: its opposite square is blocked.` };
        }
        images.set(`${other.x},${other.y}`, other);
      }
      // Changed in place, so copying an already symmetric board leaves it exactly as it was.
      const spaces = clone(setup.spaces);
      for (const space of setup.spaces) {
        if (reservedFor(space) === opponent && !images.has(`${space.x},${space.y}`)) setOwners(spaces, space.x, space.y, null);
      }
      for (const { x, y } of images.values()) setOwners(spaces, x, y, [opponent]);
      const kept = setup.pieces.filter((piece) => piece.owner === owner);
      const replaced = setup.pieces.filter((piece) => piece.owner === opponent).map((piece) => piece.id);
      for (const piece of kept) {
        const error = pairObstacle(owner, piece.x, piece.y, [piece.id, ...replaced], spaces);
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
      commit({ ...clone(setup), pieces: clone(pieces), spaces });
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
      restrict, restrictProblem, liftsRestriction, reservingPlayers,
      restrictionPartner, moveRestriction, moveRestrictionProblem, swap, swapProblem, swapPairs,
      renameSource, forgetSource,
    };
  }

  return { create, normalize, reservedFor };
})();
