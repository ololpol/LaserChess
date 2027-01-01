"use strict";

/* The board editor's model (laserchess/static/editor-model.js): restricted squares, swaps and symmetry. */
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadPageScripts, plain, PIECE_TYPES } = require("./load-page-scripts");

const { EditorModel } = loadPageScripts(["pieces.js", "tiles.js", "creator-model.js", "editor-model.js"], ["PieceArt", "EditorModel"]);

/** A 5x5 red/blue board. Restricted tiles are written the old way, with just their owner, which loading converts. `pieces` are [owner, kind, x, y] or [owner, kind, x, y, orientation]; ids are p0, p1, ... */
function board(pieces = [], spaces = [], { width = 5, height = 5 } = {}) {
  return {
    width,
    height,
    players: ["red", "blue"],
    piece_types: PIECE_TYPES,
    royal_piece_types: ["king"],
    pieces: pieces.map(([owner, kind, x, y, orientation = 0], index) => ({ id: `p${index}`, owner, kind, x, y, orientation })),
    spaces: spaces.map(({ tile, ...space }) => space),
  };
}

const only = (owner, x, y, extra = {}) => ({ x, y, allowed_owners: [owner], tile: "restricted", ...extra });

function editor(setup, { symmetric = false } = {}) {
  const model = EditorModel.create();
  model.load(setup, null);
  model.symmetryWanted = symmetric;
  return model;
}

const spaces = (model) => plain(model.setup.spaces);
const positions = (model) => plain(model.setup.pieces.map(({ id, x, y }) => [id, x, y]));
const bySquare = (list) => [...list].sort((a, b) => a.y - b.y || a.x - b.x);
/** Compare lists of spaces in any order. */
const sameSpaces = (actual, expected) => assert.deepEqual(bySquare(plain(actual)), bySquare(expected));

// ------------------------------------------------------------- restricting

test("restricting a square toggles it", () => {
  const model = editor(board());
  assert.deepEqual(plain(model.placeTile("restricted", "red", 1, 1)), { changed: true, note: "" });
  assert.deepEqual(spaces(model), [only("red", 1, 1)]);
  model.placeTile("restricted", "red", 1, 1);
  assert.deepEqual(spaces(model), []);
});

test("restricting for another side switches the owner", () => {
  const model = editor(board([], [only("blue", 1, 1)]));
  model.placeTile("restricted", "red", 1, 1);
  assert.deepEqual(spaces(model), [only("red", 1, 1)]);
});

test("other space properties are kept", () => {
  const routed = { x: 1, y: 1, ray_map: [1, null, null, null] };
  const model = editor(board([], [routed]));
  model.placeTile("restricted", "red", 1, 1);
  assert.deepEqual(spaces(model), [{ ...routed, allowed_owners: ["red"], tile: "restricted" }]);
  model.placeTile("restricted", "red", 1, 1);
  assert.deepEqual(spaces(model), [routed]);
});

test("cannot restrict under the other side's piece or a blocked square", () => {
  const blocked = { x: 0, y: 0, blocks_movement: true };
  const model = editor(board([["blue", "king", 1, 1], ["red", "king", 3, 3]], [blocked]));
  assert.match(model.placeTile("restricted", "red", 1, 1).error, /blue king on \(1, 1\)/);
  assert.ok(model.tileProblem("restricted", "red", 1, 1));
  assert.deepEqual(plain(model.placeTile("restricted", "red", 3, 3)), { changed: true, note: "" });
  assert.match(model.placeTile("restricted", "red", 0, 0).error, /blocked/);
  assert.deepEqual(spaces(model), [blocked, only("red", 3, 3)]);
});

test("pieces cannot be added or moved onto the other side's square", () => {
  const model = editor(board([["blue", "king", 0, 0]]));
  model.placeTile("restricted", "red", 1, 1);
  assert.match(model.add("blue", "mirror", 1, 1).error, /Only red/);
  assert.match(model.move("p0", 1, 1).error, /Only red/);
});

test("a symmetric change is one undo step", () => {
  const model = editor(board(), { symmetric: true });
  model.placeTile("restricted", "red", 1, 1);
  model.undo();
  assert.deepEqual(spaces(model), []);
});

test("symmetric editing restricts the opposite square for the opponent", () => {
  const model = editor(board(), { symmetric: true });
  model.placeTile("restricted", "red", 1, 4);
  assert.deepEqual(spaces(model), [only("red", 1, 4), only("blue", 3, 0)]);
  assert.deepEqual(plain(model.spacesMatch()), { restricted: true, tiles: true, other: true });
  model.placeTile("restricted", "red", 1, 4);
  assert.deepEqual(spaces(model), []);
});

test("symmetric editing checks the opposite square", () => {
  const model = editor(board([["red", "king", 3, 0]]), { symmetric: true });
  assert.match(model.placeTile("restricted", "red", 1, 4).error, /opposite square/);
  assert.match(model.placeTile("restricted", "red", 2, 2).error, /centre/);
  assert.deepEqual(spaces(model), []);
});

test("lifting an unpaired square says so", () => {
  const model = editor(board([], [only("red", 1, 4)]), { symmetric: true });
  assert.match(model.placeTile("restricted", "red", 1, 4).note, /Only that square changed/);
  assert.deepEqual(spaces(model), []);
});

// ---------------------------------------------------- moving restrictions

test("moving a restricted square", () => {
  const routed = { x: 0, y: 0, ray_map: [1, null, null, null], allowed_owners: ["red"], tile: "restricted" };
  const model = editor(board([["red", "king", 1, 1]], [routed]));
  assert.deepEqual(plain(model.moveRestriction(0, 0, 1, 1)), { changed: true, note: "" });
  // Only the restriction moves: the beam route stays, and so does the piece.
  assert.deepEqual(spaces(model), [{ x: 0, y: 0, ray_map: [1, null, null, null] }, only("red", 1, 1)]);
  assert.deepEqual(positions(model), [["p0", 1, 1]]);
  model.undo();
  assert.deepEqual(spaces(model), [routed]);
  assert.deepEqual(plain(model.moveRestriction(0, 0, 0, 0)), {});
});

test("moving a restricted square checks the target", () => {
  const model = editor(board(
    [["blue", "king", 1, 1]],
    [only("red", 0, 0), only("blue", 4, 4), { x: 2, y: 2, blocks_movement: true }],
  ));
  assert.match(model.moveRestriction(0, 0, 1, 1).error, /blue king on \(1, 1\)/);
  assert.match(model.moveRestriction(0, 0, 2, 2).error, /blocked/);
  assert.match(model.moveRestrictionProblem(0, 0, 5, 0), /off the board/);
  assert.match(model.moveRestrictionProblem(3, 3, 3, 2), /not a tile/);
  assert.equal(model.setup.spaces.length, 3);
});

test("dropping a restricted square on another swaps them", () => {
  const model = editor(board([], [only("red", 0, 0), only("blue", 4, 4)]));
  assert.deepEqual(plain(model.moveRestriction(0, 0, 4, 4)), { changed: true, note: "" });
  sameSpaces(model.setup.spaces, [only("blue", 0, 0), only("red", 4, 4)]);
  model.undo();
  sameSpaces(model.setup.spaces, [only("red", 0, 0), only("blue", 4, 4)]);
});

test("swapped squares must suit the pieces on them", () => {
  // Blue's square would come to (0, 0), under a red king.
  const model = editor(board([["red", "king", 0, 0]], [only("red", 0, 0), only("blue", 4, 4)]));
  assert.match(model.moveRestriction(0, 0, 4, 4).error, /red king on \(0, 0\) would be on a square only blue may enter/);
  assert.deepEqual(spaces(model), [only("red", 0, 0), only("blue", 4, 4)]);
});

test("symmetric editing moves the paired square", () => {
  const model = editor(board([], [only("red", 1, 4), only("blue", 3, 0)]), { symmetric: true });
  assert.deepEqual(plain(model.restrictionPartner(1, 4)), { x: 3, y: 0 });
  assert.deepEqual(plain(model.moveRestriction(1, 4, 0, 3)), { changed: true, note: "" });
  sameSpaces(model.setup.spaces, [only("red", 0, 3), only("blue", 4, 1)]);
  assert.equal(model.spacesMatch().restricted, true);
});

test("a pair can swap places", () => {
  // Moving red's square onto blue's moves blue's onto red's old square.
  const model = editor(board([], [only("red", 1, 4), only("blue", 3, 0)]), { symmetric: true });
  model.moveRestriction(1, 4, 3, 0);
  sameSpaces(model.setup.spaces, [only("red", 3, 0), only("blue", 1, 4)]);
});

test("a symmetric square swap swaps the opposite squares", () => {
  const model = editor(
    board([], [only("red", 1, 4), only("blue", 3, 0), only("blue", 0, 3), only("red", 4, 1)]),
    { symmetric: true },
  );
  assert.deepEqual(plain(model.moveRestriction(1, 4, 0, 3)), { changed: true, note: "" });
  sameSpaces(model.setup.spaces, [only("blue", 1, 4), only("red", 3, 0), only("red", 0, 3), only("blue", 4, 1)]);
  assert.equal(model.spacesMatch().restricted, true);
});

test("a symmetric move checks the paired target", () => {
  const model = editor(board([["red", "king", 4, 1]], [only("red", 1, 4), only("blue", 3, 0)]), { symmetric: true });
  assert.match(model.moveRestriction(1, 4, 0, 3).error, /The opposite square cannot move there/);
  assert.match(model.moveRestriction(1, 4, 2, 2).error, /centre/);
});

test("moving an unpaired square says so", () => {
  const model = editor(board([], [only("red", 1, 4)]), { symmetric: true });
  assert.match(model.moveRestriction(1, 4, 0, 4).note, /Only that square changed/);
  assert.deepEqual(spaces(model), [only("red", 0, 4)]);
});

// ------------------------------------------------------------ piece swaps

test("dropping a piece on another swaps them", () => {
  const model = editor(board([["red", "king", 0, 4], ["blue", "mirror", 3, 3, 1]]));
  assert.deepEqual(plain(model.swap("p0", "p1")), { id: "p0", note: "" });
  // Orientations are kept.
  assert.deepEqual(plain(model.setup.pieces.map(({ id, x, y, orientation }) => [id, x, y, orientation])), [["p0", 3, 3, 0], ["p1", 0, 4, 1]]);
  model.undo();
  assert.deepEqual(positions(model), [["p0", 0, 4], ["p1", 3, 3]]);
  assert.deepEqual(plain(model.swap("p0", "p0")), {});
});

test("swapped pieces must be allowed on their new squares", () => {
  const model = editor(board([["red", "king", 0, 4], ["blue", "king", 1, 1]], [only("red", 0, 4)]));
  const { error } = model.swap("p0", "p1");
  assert.match(error, /Only red may use square \(0, 4\)/);
  assert.equal(model.swapProblem("p1", "p0"), error);
});

test("a symmetric swap swaps the partners", () => {
  const model = editor(
    board([["red", "king", 0, 4], ["red", "mirror", 1, 3], ["blue", "king", 4, 0, 2], ["blue", "mirror", 3, 1, 2]]),
    { symmetric: true },
  );
  assert.equal(model.swapPairs("p0", "p1"), true);
  assert.equal(model.swap("p0", "p1").note, "");
  assert.deepEqual(positions(model), [["p0", 1, 3], ["p1", 0, 4], ["p2", 3, 1], ["p3", 4, 0]]);
  assert.equal(model.unmatched().length, 0);
});

test("swapping a piece with its own partner", () => {
  const model = editor(board([["red", "king", 0, 4], ["blue", "king", 4, 0, 2]]), { symmetric: true });
  assert.equal(model.swap("p0", "p1").note, "");
  assert.deepEqual(positions(model), [["p0", 4, 0], ["p1", 0, 4]]);
  assert.equal(model.unmatched().length, 0);
});

test("a symmetric swap without partners says so", () => {
  const model = editor(
    board([["red", "king", 0, 4], ["red", "mirror", 1, 3], ["blue", "king", 4, 0, 2]]),
    { symmetric: true },
  );
  assert.match(model.swap("p0", "p1").note, /Only those two pieces changed/);
  assert.deepEqual(positions(model), [["p0", 1, 3], ["p1", 0, 4], ["p2", 4, 0]]);
});

// --------------------------------------------------------------- symmetry

test("the symmetry check reports tiles apart from other special squares", () => {
  const model = editor(board([], [only("red", 1, 4), { x: 0, y: 0, blocks_movement: true }]), { symmetric: true });
  assert.deepEqual(plain(model.spacesMatch()), { restricted: false, tiles: false, other: false });
});

test("copying replaces the opponent's restricted squares", () => {
  const blocked = { x: 2, y: 2, blocks_movement: true };
  const model = editor(
    board([["red", "king", 2, 4], ["blue", "king", 0, 0]], [only("red", 1, 4), only("red", 0, 3), only("blue", 4, 4), blocked]),
    { symmetric: true },
  );
  assert.deepEqual(plain(model.mirrorFrom("red")), { changed: true });
  sameSpaces(model.setup.spaces, [only("red", 1, 4), only("red", 0, 3), only("blue", 3, 0), only("blue", 4, 1), blocked]);
  assert.deepEqual(plain(model.spacesMatch()), { restricted: true, tiles: true, other: true });
  assert.equal(model.unmatched().length, 0);
  assert.ok(plain(model.setup.pieces).some((piece) => JSON.stringify(piece)
    === JSON.stringify({ id: "blue-king", kind: "king", owner: "blue", x: 2, y: 0, orientation: 2 })));
});

test("copying works when only the squares differ", () => {
  const model = editor(board([["red", "king", 2, 4], ["blue", "king", 2, 0]], [only("blue", 0, 0)]), { symmetric: true });
  assert.equal(model.unmatched().length, 0);
  assert.deepEqual(plain(model.spacesMatch()), { restricted: false, tiles: false, other: true });
  assert.deepEqual(plain(model.reservingPlayers()), ["blue"]);
  model.mirrorFrom("red");
  assert.deepEqual(spaces(model), []);
});

test("copying checks pieces against the copied squares", () => {
  // Red's square at (1, 4) becomes blue's at (3, 0), where a red piece stands.
  const model = editor(board([["red", "king", 3, 0]], [only("red", 1, 4)]), { symmetric: true });
  assert.match(model.mirrorFrom("red").error, /Only blue may use square \(3, 0\)/);
  assert.deepEqual(spaces(model), [only("red", 1, 4)]);
});

test("copying refuses squares that are each other's opposite", () => {
  const model = editor(board([], [only("red", 1, 4), only("red", 3, 0)]), { symmetric: true });
  assert.match(model.mirrorFrom("red").error, /each is the other's opposite/);
});

test("copying refuses a restricted centre square", () => {
  const model = editor(board([], [only("red", 2, 2)]), { symmetric: true });
  assert.match(model.mirrorFrom("red").error, /centre/);
});

test("copying a symmetric board with restricted squares changes nothing", () => {
  // Laid out as laserchess/setups.py builds guarded-kings-10x8: red's squares first, then blue's.
  const redPieces = [["laser", 0, 7, 0], ["king", 7, 6, 0], ["defender", 6, 6, 2], ["mirror", 3, 7, 1], ["switch", 5, 6, 3]];
  const redOnly = [[7, 5], [8, 5], [8, 6], [6, 7], [7, 7]];
  const [width, height] = [10, 8];
  const setup = board([], [
    ...redOnly.map(([x, y]) => only("red", x, y)),
    ...redOnly.map(([x, y]) => only("blue", width - 1 - x, height - 1 - y)),
  ], { width, height });
  setup.pieces = ["red", "blue"].flatMap((owner) => redPieces.map(([kind, x, y, orientation]) => (owner === "red"
    ? { id: `red-${kind}`, kind, owner, x, y, orientation }
    : { id: `blue-${kind}`, kind, owner, x: width - 1 - x, y: height - 1 - y, orientation: (orientation + 2) % 4 })));
  for (const from of ["red", "blue"]) {
    const model = editor(setup, { symmetric: true });
    const before = JSON.stringify(model.setup);
    assert.deepEqual(plain(model.spacesMatch()), { restricted: true, tiles: true, other: true });
    model.mirrorFrom(from);
    assert.equal(JSON.stringify(model.setup), before, `copying ${from}`);
  }
});
