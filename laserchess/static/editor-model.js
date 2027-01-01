"use strict";

/*
 * The board being edited: a setup document with undo and redo. Nothing here
 * touches the page. Every edit works on a fresh copy, so a snapshot is never
 * changed after it has been stored.
 *
 * With symmetric editing on, an edit is repeated for the opponent rotated 180
 * degrees about the middle of the board, as one undo step. A piece's partner is
 * the opponent's piece of the same kind on the opposite square, and a tile's partner is
 * the same tile on the opposite square, for the opponent if it belongs to one player.
 *
 * A tile is a space with a `tile`, the name of one of the setup's `tile_types`. The type
 * says whether it is open to both players or belongs to one, who is then the only one in
 * its `allowed_owners`. A square that merely has one owner is the built-in restricted tile.
 *
 * The model also knows a catalogue of types the board does not have. They can be placed like
 * the board's own, and are only copied into the setup by doing so, or by asking for it.
 */
const EditorModel = (() => {
  const STEPS = [[0, -1], [1, 0], [0, 1], [-1, 0]];
  const UNDO_LIMIT = 500;
  const UNPAIRED = "Only that piece changed: it had no matching piece on the opposite square.";
  const UNPAIRED_SQUARE = "Only that square changed: the opposite square was not a matching tile.";

  const RESTRICTED = Tiles.BUILT_IN.find((tile) => tile.name === "restricted");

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
      dropIfOrdinary(spaces, space);
    }
  }

  /** Make square (x, y) of `spaces` a `tile`, or no tile if it is null. Its owners are set separately. */
  function setTile(spaces, x, y, tile) {
    let space = spaceIn(spaces, x, y);
    if (tile) {
      if (!space) spaces.push(space = { x, y });
      space.tile = tile;
    } else if (space) {
      delete space.tile;
      dropIfOrdinary(spaces, space);
    }
  }

  function dropIfOrdinary(spaces, space) {
    // A space with nothing special left about it is an ordinary square.
    if (Object.keys(space).every((key) => key === "x" || key === "y")) spaces.splice(spaces.indexOf(space), 1);
  }

  /** Whether a space can be dragged: it is restricted to one side, or a tile. */
  const isMovable = (space) => Boolean(reservedFor(space) || space?.tile);

  /** Fill in what the server would default, so every piece can be drawn and referred to. */
  function normalize(setup) {
    const result = clone(setup);
    result.royal_piece_types ??= [];
    result.pieces ??= [];
    result.spaces ??= [];
    nameRestricted(result);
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

  /** Make squares that merely have one owner restricted tiles, as the engine does. */
  function nameRestricted(setup) {
    const own = setup.tile_types?.[RESTRICTED.name];
    if (own && (!own.one_player || own.functions?.length)) return; // the board uses the name for something else
    for (const space of setup.spaces.filter((item) => reservedFor(item) && !item.tile)) {
      space.tile = RESTRICTED.name;
      setup.tile_types = { [RESTRICTED.name]: clone(RESTRICTED.definition), ...setup.tile_types };
    }
  }

  /** Forget the restricted tile when no square is one: it is always on offer, so nothing is lost. */
  function dropUnusedRestricted(setup) {
    const own = setup.tile_types?.[RESTRICTED.name];
    if (!own || own.functions?.length || setup.spaces.some((space) => space.tile === RESTRICTED.name)) return;
    delete setup.tile_types[RESTRICTED.name];
    if (!Object.keys(setup.tile_types).length) delete setup.tile_types;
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
    let catalogue = { pieces: [], tiles: [] }; // lists of {name, definition, royal}

    const inCatalogue = (kind, name) => catalogue[kind].find((part) => part.name === name);
    const tilePart = (name) => RESTRICTED.name === name ? RESTRICTED : inCatalogue("tiles", name);
    /** The rules of a type, the board's own version if it has one. Undefined if it is not known. */
    const pieceType = (name) => setup.piece_types[name] ?? inCatalogue("pieces", name)?.definition;
    const tileType = (name) => setup.tile_types?.[name] ?? tilePart(name)?.definition;

    function commit(nextSetup, nextSource = source) {
      dropUnusedRestricted(nextSetup);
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
      const type = pieceType(kind);
      if (!type.fire) return orientation;
      for (let turns = 0; turns < 4; turns += 1) {
        const candidate = (orientation + turns * step + 4 * turns) % 4;
        // As in the engine, one beam that starts on the board is enough.
        if (PieceArt.fireDirections(type, candidate).some((direction) => facesBoard(x, y, direction))) return candidate;
      }
      return orientation;
    }

    function add(owner, kind, x, y, orientation = 0) {
      const error = addProblem(owner, x, y);
      if (error) return { error };
      const next = clone(setup);
      if (!Object.hasOwn(next.piece_types, kind)) putPieceType(next, kind, inCatalogue("pieces", kind));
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

    const tileAt = (x, y) => spaceIn(setup.spaces, x, y)?.tile ?? null;

    /** Why square (x, y) cannot become one only `owners` may enter, or "" if it can. */
    function ownersObstacle(owners, x, y) {
      if (spaceIn(setup.spaces, x, y)?.blocks_movement) return `Square (${x}, ${y}) is blocked, so no piece can enter it anyway.`;
      const occupant = pieceAt(x, y);
      if (occupant && !owners.includes(occupant.owner)) {
        return `The ${occupant.owner} ${occupant.kind.replaceAll("_", " ")} on (${x}, ${y}) would be on a square only ${owners.join(" or ")} may enter.`;
      }
      return "";
    }

    /**
     * The opposite square if it is what (x, y) is, restricted to the opponent or the same tile,
     * which symmetric editing moves along with (x, y).
     */
    function restrictionPartner(x, y) {
      const space = spaceIn(setup.spaces, x, y);
      const other = oppositeSquare(x, y);
      if (!symmetric() || !isMovable(space) || sameSquare(other, { x, y })) return null;
      const mate = spaceIn(setup.spaces, other.x, other.y);
      const owner = reservedFor(space);
      const matches = (mate?.tile ?? null) === (space.tile ?? null) && reservedFor(mate) === (owner && otherPlayer(owner));
      return matches ? other : null;
    }

    // ------------------------------------------------------------------- tiles

    /** Whether clicking (x, y) with the tool for this tile, as `owner`, would remove a tile. */
    function liftsTile(name, owner, x, y) {
      return tileAt(x, y) === name && (!tileType(name).one_player || reservedFor(spaceIn(setup.spaces, x, y)) === owner);
    }

    function tileObstacle(name, owner, x, y) {
      const missing = missingPieces(tileType(name)).find((kind) => !inCatalogue("pieces", kind));
      if (missing) return `This tile turns pieces into a ${missing.replaceAll("_", " ")}, which is not on this board or in your library.`;
      return ownersObstacle(tileType(name).one_player ? [owner] : setup.players, x, y);
    }

    /** Why the tool for this tile cannot be used on (x, y), or "" if it can. */
    function tileProblem(name, owner, x, y) {
      if (liftsTile(name, owner, x, y)) return "";
      const error = tileObstacle(name, owner, x, y);
      if (error || !symmetric()) return error;
      const other = oppositeSquare(x, y);
      if (sameSquare(other, { x, y })) {
        return tileType(name).one_player ? "The centre square has no opposite, so it cannot be a tile of one side symmetrically." : "";
      }
      const otherError = tileObstacle(name, otherPlayer(owner), other.x, other.y);
      return otherError && `The opposite square cannot be this tile. ${otherError}`;
    }

    /**
     * Make square (x, y) this tile, or an ordinary square if it already is one. A tile for one player
     * becomes `owner`'s. With symmetric editing, the opposite square becomes the opponent's.
     */
    function placeTile(name, owner, x, y) {
      const next = clone(setup);
      const other = oppositeSquare(x, y);
      const centre = sameSquare(other, { x, y });
      const oneSided = tileType(name).one_player;
      const lift = (square) => {
        if (oneSided) setOwners(next.spaces, square.x, square.y, null);
        setTile(next.spaces, square.x, square.y, null);
      };
      const place = (square, side) => {
        setTile(next.spaces, square.x, square.y, name);
        setOwners(next.spaces, square.x, square.y, oneSided ? [side] : null);
      };
      if (liftsTile(name, owner, x, y)) {
        lift({ x, y });
        let note = "";
        if (symmetric() && !centre) {
          if (liftsTile(name, otherPlayer(owner), other.x, other.y)) lift(other);
          else note = UNPAIRED_SQUARE;
        }
        commit(next);
        return { changed: true, note };
      }
      const error = tileProblem(name, owner, x, y);
      if (error) return { error };
      const note = Object.hasOwn(next.tile_types ?? {}, name) ? "" : putTileType(next, tilePart(name));
      place({ x, y }, owner);
      if (symmetric() && !centre) place(other, otherPlayer(owner));
      commit(next);
      return { changed: true, note };
    }

    const countTiles = (name) => setup.spaces.filter((space) => space.tile === name).length;

    // -------------------------------------------------------- piece and tile types

    function putPieceType(next, name, { definition, royal }) {
      next.piece_types[name] = clone(definition);
      next.royal_piece_types = next.royal_piece_types.filter((kind) => kind !== name);
      if (royal) next.royal_piece_types.push(name);
    }

    /** The piece types a tile turns pieces into that the board does not have. */
    function missingPieces(definition) {
      return CreatorModel.neededPieces(definition).filter((kind) => !Object.hasOwn(setup.piece_types, kind));
    }

    /** Returns a note about the pieces that had to come along from the catalogue. */
    function putTileType(next, { name, definition }) {
      const added = missingPieces(definition).map((kind) => inCatalogue("pieces", kind)).filter(Boolean);
      for (const piece of added) putPieceType(next, piece.name, piece);
      next.tile_types = { ...next.tile_types, [name]: clone(definition) };
      const names = added.map((piece) => piece.name.replaceAll("_", " ")).join(" and ");
      return names && `Also added the ${names}, which this tile turns pieces into.`;
    }

    /** Add a piece type to the board, or replace its rules. `part` is from the library: {name, definition, royal}. */
    function includePiece(part) {
      const next = clone(setup);
      putPieceType(next, part.name, part);
      commit(next);
      return { changed: true };
    }

    /**
     * Add a tile type to the board, or replace its rules. If tiles on the board change from open to everyone
     * to one player's, each goes to whoever stands on it, else opposite its pair, else to `owner`.
     */
    function includeTile(part, owner) {
      const next = clone(setup);
      const note = putTileType(next, part);
      for (const space of next.spaces.filter((item) => item.tile === part.name)) {
        if (!part.definition.one_player) {
          delete space.allowed_owners;
        } else if (!reservedFor(space)) {
          const other = oppositeSquare(space.x, space.y);
          const mate = spaceIn(next.spaces, other.x, other.y);
          const mateOwner = canMirror() && mate !== space && mate?.tile === part.name ? reservedFor(mate) : null;
          space.allowed_owners = [pieceAt(space.x, space.y)?.owner ?? (mateOwner ? otherPlayer(mateOwner) : owner)];
        }
      }
      commit(next);
      return { changed: true, note };
    }

    /** Why a piece type cannot be taken off the board's list, or "" if it can. */
    function excludePieceProblem(name) {
      if (setup.pieces.some((piece) => piece.kind === name)) return "It is on the board.";
      const user = Object.entries(setup.tile_types ?? {}).find(([, tile]) =>
        (tile.functions ?? []).some((item) => item.do.some((effect) => effect.into === name)));
      return user ? `The ${user[0].replaceAll("_", " ")} tile turns pieces into it.` : "";
    }

    function excludePiece(name) {
      const error = excludePieceProblem(name);
      if (error) return { error };
      const next = clone(setup);
      delete next.piece_types[name];
      next.royal_piece_types = next.royal_piece_types.filter((kind) => kind !== name);
      commit(next);
      return { changed: true };
    }

    function excludeTile(name) {
      if (countTiles(name)) return { error: "It is on the board." };
      const next = clone(setup);
      delete next.tile_types[name];
      if (!Object.keys(next.tile_types).length) delete next.tile_types;
      commit(next);
      return { changed: true };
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

    /** Why the restriction or tile on (x, y) cannot move to, or swap with, (toX, toY), or "" if it can. */
    function moveRestrictionProblem(x, y, toX, toY) {
      if (!isMovable(spaceIn(setup.spaces, x, y))) return `Square (${x}, ${y}) is not a tile.`;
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
          const owners = ownersAt(there) ?? (tileAt(there.x, there.y) ? setup.players : null);
          const error = owners && ownersObstacle(owners, here.x, here.y);
          if (error) return prefix + error;
        }
      }
      return "";
    }

    /**
     * Move the restriction or tile on (x, y) to (toX, toY), or swap it with the one there.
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
        const [fromTile, toTile] = [tileAt(from.x, from.y), tileAt(to.x, to.y)];
        setTile(next.spaces, from.x, from.y, toTile);
        setTile(next.spaces, to.x, to.y, fromTile);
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
     * `tiles` for which tiles they are, `other` for everything else (blocked squares and beam routes).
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
      return { restricted: matches(owners), tiles: matches((space) => space?.tile ?? null), other: matches(rest) };
    }

    /** The players that have restricted squares. */
    const reservingPlayers = () => setup.players.filter((player) => setup.spaces.some((space) => reservedFor(space) === player));

    /**
     * Replace the opponent's pieces and restricted squares with the rotated copy of `owner`'s.
     * A restricted square that is a tile is copied with it. Other special spaces, and squares
     * and tiles open to both players, are left as they are unless a copy replaces them.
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
        images.set(`${other.x},${other.y}`, { ...other, tile: space.tile ?? null });
      }
      // Changed in place, so copying an already symmetric board leaves it exactly as it was.
      const spaces = clone(setup.spaces);
      for (const space of setup.spaces) {
        if (reservedFor(space) === opponent && !images.has(`${space.x},${space.y}`)) {
          setOwners(spaces, space.x, space.y, null);
          setTile(spaces, space.x, space.y, null);
        }
      }
      for (const { x, y, tile } of images.values()) {
        setOwners(spaces, x, y, [opponent]);
        setTile(spaces, x, y, tile);
      }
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

    /** Whether the game is drawn once nothing on the board can decide it any more. On unless the setup says otherwise. */
    const materialDraw = () => setup.insufficient_material_draw !== false;

    function setMaterialDraw(enabled) {
      if (enabled === materialDraw()) return {};
      const next = clone(setup);
      if (enabled) delete next.insufficient_material_draw;
      else next.insufficient_material_draw = false;
      commit(next);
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
      set catalogue(value) { catalogue = value; },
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
      materialDraw, setMaterialDraw, reservingPlayers, pieceType, tileType,
      restrictionPartner, moveRestriction, moveRestrictionProblem, swap, swapProblem, swapPairs,
      placeTile, tileProblem, liftsTile, countTiles,
      includePiece, includeTile, excludePiece, excludePieceProblem, excludeTile,
      renameSource, forgetSource,
    };
  }

  return { create, normalize, reservedFor, isMovable };
})();
