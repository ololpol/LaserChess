"use strict";

/* Tiles and custom types in the board editor's model, the creator's model, and the wording of tile functions. */
const test = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { loadPageScripts, plain, PIECE_TYPES } = require("./load-page-scripts");

const { PieceArt, EditorModel, CreatorModel, Tiles } = loadPageScripts(
  ["pieces.js", "tiles.js", "creator-model.js", "editor-model.js"],
  ["PieceArt", "EditorModel", "CreatorModel", "Tiles"],
);

const OPEN = { one_player: false, functions: [] };
const OWNED = { one_player: true, functions: [] };

function editor(pieces = [], spaces = [], symmetric = false) {
  const model = EditorModel.create();
  model.load({
    width: 5,
    height: 5,
    players: ["red", "blue"],
    piece_types: PIECE_TYPES,
    royal_piece_types: ["king"],
    tile_types: { open: OPEN, owned: OWNED },
    pieces: pieces.map(([owner, kind, x, y], index) => ({ id: `p${index}`, owner, kind, x, y, orientation: 0 })),
    spaces,
  }, null);
  model.symmetryWanted = symmetric;
  return model;
}

const open = (x, y) => ({ x, y, tile: "open" });
const owned = (owner, x, y) => ({ x, y, tile: "owned", allowed_owners: [owner] });
const sorted = (list) => [...plain(list)].sort((a, b) => a.y - b.y || a.x - b.x);
const sameSpaces = (model, expected) => assert.deepEqual(sorted(model.setup.spaces), sorted(expected));

/** What the real engine says about setups and definitions. */
function python(code, input) {
  const root = path.join(__dirname, "..", "..");
  return JSON.parse(execFileSync("python3", ["-c", code], { cwd: root, input: JSON.stringify(input), encoding: "utf8" }));
}

// -------------------------------------------------------------------- placing

test("placing a tile toggles it, and the type decides who may enter", () => {
  const model = editor();
  model.placeTile("open", "red", 1, 1);
  model.placeTile("owned", "blue", 2, 1);
  sameSpaces(model, [open(1, 1), owned("blue", 2, 1)]);
  model.placeTile("owned", "red", 2, 1); // the other side's: changes hands
  sameSpaces(model, [open(1, 1), owned("red", 2, 1)]);
  model.placeTile("owned", "red", 2, 1);
  model.placeTile("open", "blue", 1, 1);
  sameSpaces(model, []);
});

test("a tile replaces the restriction or tile that was there", () => {
  const model = editor([], [{ x: 1, y: 1, allowed_owners: ["red"], tile: "restricted" }, owned("red", 2, 2)]);
  model.placeTile("open", "red", 1, 1);
  model.placeTile("open", "red", 2, 2);
  sameSpaces(model, [open(1, 1), open(2, 2)]);
});

test("a one-player tile cannot go under the other side's piece", () => {
  const model = editor([["blue", "king", 1, 1]]);
  assert.match(model.placeTile("owned", "red", 1, 1).error, /blue king/);
  assert.ok(model.placeTile("owned", "blue", 1, 1).changed);
  assert.ok(model.placeTile("open", "red", 1, 1).changed);
});

test("symmetric placing gives the opposite square to the opponent", () => {
  const model = editor([], [], true);
  model.placeTile("owned", "red", 1, 0);
  sameSpaces(model, [owned("red", 1, 0), owned("blue", 3, 4)]);
  assert.match(model.placeTile("owned", "red", 2, 2).error, /centre/);
  assert.ok(model.placeTile("open", "red", 2, 2).changed);
  model.undo();
  model.placeTile("owned", "blue", 3, 4);
  sameSpaces(model, []);
});

// -------------------------------------------------------- the restricted tile

test("the restricted tile is the engine's, and exists only while it is used", () => {
  const builtIn = python(`
import json
from laserchess.tiles import BUILT_IN_TILES
print(json.dumps(BUILT_IN_TILES))`, null);
  assert.deepEqual(builtIn, Object.fromEntries(plain(Tiles.BUILT_IN).map((tile) => [tile.name, tile.definition])));
  const model = editor();
  const before = plain(model.setup);
  model.placeTile("restricted", "red", 1, 1);
  assert.deepEqual(plain(model.setup.tile_types.restricted), builtIn.restricted);
  model.placeTile("restricted", "red", 1, 1);
  assert.deepEqual(plain(model.setup), before);
});

test("a board that uses the name restricted for something else keeps it", () => {
  const definition = { one_player: false, functions: [] };
  const spaces = [{ x: 0, y: 0, allowed_owners: ["red"] }];
  const setup = { width: 2, height: 1, players: ["red", "blue"], piece_types: {}, tile_types: { restricted: definition }, spaces };
  const normal = plain(EditorModel.normalize(setup));
  assert.deepEqual([normal.spaces, normal.tile_types], [spaces, { restricted: definition }]);
});

// ------------------------------------------------------------------- dragging

test("dragging moves and swaps whole tiles", () => {
  const model = editor([], [open(0, 0), owned("red", 1, 0)]);
  model.moveRestriction(0, 0, 3, 3);
  sameSpaces(model, [open(3, 3), owned("red", 1, 0)]);
  model.moveRestriction(3, 3, 1, 0);
  sameSpaces(model, [owned("red", 3, 3), open(1, 0)]);
});

test("symmetric dragging moves the opposite tile too", () => {
  const model = editor([], [open(0, 0), open(4, 4), owned("red", 1, 0), owned("blue", 3, 4)], true);
  model.moveRestriction(0, 0, 0, 1);
  model.moveRestriction(1, 0, 2, 0);
  sameSpaces(model, [open(0, 1), open(4, 3), owned("red", 2, 0), owned("blue", 2, 4)]);
  assert.deepEqual(plain(model.spacesMatch()), { restricted: true, tiles: true, other: true });
});

test("copying one side to the other copies its tiles", () => {
  const model = editor([["red", "king", 0, 4]], [owned("red", 1, 4), owned("blue", 2, 0), open(3, 0)]);
  assert.equal(model.spacesMatch().tiles, false);
  assert.ok(model.mirrorFrom("red").changed);
  sameSpaces(model, [owned("red", 1, 4), owned("blue", 3, 0)]);
});

// ---------------------------------------------------------------------- types

test("adding, updating and removing a piece type", () => {
  const model = editor();
  const part = { name: "ghost", definition: { moves: [] }, royal: true };
  model.includePiece(part);
  assert.deepEqual(plain(model.setup.royal_piece_types), ["king", "ghost"]);
  model.add("red", "ghost", 0, 0);
  assert.match(model.excludePiece("ghost").error, /on the board/);
  model.includePiece({ ...part, definition: { moves: [[0, 1]] }, royal: false });
  assert.deepEqual(plain(model.setup.piece_types.ghost), { moves: [[0, 1]] });
  assert.deepEqual(plain(model.setup.royal_piece_types), ["king"]);
  model.remove("red-ghost");
  assert.ok(model.excludePiece("ghost").changed);
  assert.equal(model.setup.piece_types.ghost, undefined);
});

const GHOST = { name: "ghost", definition: { moves: [] }, royal: true };
const GRAVE = { name: "grave", definition: { functions: [{ on: "enter", if: {}, do: [{ effect: "transform", into: "ghost" }] }] } };

test("library types join the board when placed, in one undo step", () => {
  const model = editor([], [], true);
  const before = plain(model.setup);
  model.catalogue = { pieces: [GHOST], tiles: [GRAVE] };
  assert.deepEqual(plain(model.pieceType("ghost")), GHOST.definition);
  assert.equal(model.addProblem("red", "ghost", 0, 0), "");
  assert.equal(model.tileProblem("grave", "red", 0, 0), "");
  assert.deepEqual(plain(model.setup), before, "looking changes nothing");
  assert.equal(model.canUndo, false);

  model.add("red", "ghost", 0, 0);
  assert.deepEqual(plain(model.setup.piece_types.ghost), GHOST.definition);
  assert.deepEqual(plain(model.setup.royal_piece_types), ["king", "ghost"]);
  assert.equal(model.setup.pieces.length, 2);
  model.undo();
  assert.deepEqual(plain(model.setup), before);

  assert.match(model.placeTile("grave", "red", 1, 1).note, /ghost/);
  assert.deepEqual(plain(model.setup.tile_types.grave), GRAVE.definition);
  assert.match(model.excludePiece("ghost").error, /grave tile/);
  model.undo();
  assert.deepEqual(plain(model.setup), before);
});

test("a failed placement adds nothing", () => {
  const model = editor([["red", "king", 0, 0]]);
  model.catalogue = { pieces: [GHOST], tiles: [] };
  assert.ok(model.add("red", "ghost", 0, 0).error);
  assert.equal(model.setup.piece_types.ghost, undefined);
  model.catalogue = { pieces: [], tiles: [GRAVE] };
  assert.match(model.placeTile("grave", "red", 1, 1).error, /ghost, which is not/);
});

test("a type can be added without placing it", () => {
  const model = editor();
  model.catalogue = { pieces: [GHOST], tiles: [GRAVE] };
  assert.match(model.includeTile(GRAVE, "red").note, /ghost/);
  assert.equal(model.setup.spaces.length, 0);
  model.excludeTile("grave");
  assert.ok(model.excludePiece("ghost").changed);
});

test("changing who may enter updates the tiles already on the board", () => {
  const model = editor([["blue", "king", 2, 0]], [open(1, 1), open(3, 3), open(2, 0), open(0, 0)]);
  model.includeTile({ name: "open", definition: OWNED }, "red");
  const owners = Object.fromEntries(plain(model.setup.spaces).map(({ x, y, allowed_owners: [owner] }) => [`${x},${y}`, owner]));
  assert.deepEqual(owners, { "1,1": "red", "3,3": "blue", "2,0": "blue", "0,0": "red" });
  model.includeTile({ name: "open", definition: OPEN }, "red");
  sameSpaces(model, [open(1, 1), open(3, 3), open(2, 0), open(0, 0)]);
});

test("a laser with several beams may face off the board with some of them", () => {
  const model = editor();
  model.includePiece({ name: "twin", definition: { fire: true, fire_directions: [0, 2] }, royal: false });
  model.add("red", "twin", 1, 0, 0);
  assert.equal(model.find("red-twin").orientation, 0);
  model.add("red", "laser", 2, 0, 0);
  assert.equal(model.find("red-laser").orientation, 1);
});

test("the insufficient material draw can be turned off and on", () => {
  const model = editor();
  const before = plain(model.setup);
  assert.equal(model.materialDraw(), true);
  assert.deepEqual(plain(model.setMaterialDraw(true)), {});
  model.setMaterialDraw(false);
  assert.equal(model.setup.insufficient_material_draw, false);
  assert.equal(model.materialDraw(), false);
  model.undo();
  assert.equal(model.materialDraw(), true);
  model.redo();
  model.setMaterialDraw(true);
  assert.deepEqual(plain(model.setup), before);
});

// -------------------------------------------------------------------- creator

test("names become what the server accepts", () => {
  assert.equal(CreatorModel.toName("  Café Piece #2! "), "cafe_piece_2");
  assert.equal(CreatorModel.toName("??"), "");
});

test("built-in pieces survive a trip through the form", () => {
  for (const [name, definition] of Object.entries(PIECE_TYPES)) {
    const again = CreatorModel.formToPiece(CreatorModel.pieceToForm(definition));
    const filled = { ...definition, destroy_on_hit: definition.destroy_on_hit ?? [true, true, false, true] };
    for (const orientation of [0, 1, 2, 3]) {
      const behaviour = (type) => plain(PieceArt.outcomes(type, orientation)).map((side) => ({ ...side, exits: side.exits.sort() }));
      assert.deepEqual(behaviour(again), behaviour(filled), name);
    }
    assert.equal(Boolean(again.fire), Boolean(definition.fire));
    assert.deepEqual(plain(CreatorModel.formToPiece(CreatorModel.pieceToForm(again))), plain(again));
  }
});

test("the engine treats each side as the form says", () => {
  const form = CreatorModel.newPiece(); // every side starts as destroyed
  CreatorModel.setSide(form, 1, "block");
  CreatorModel.setSide(form, 2, "redirect"); // from the bottom straight on to the top...
  CreatorModel.toggleExit(form, 2, 3); // ...and to the left
  CreatorModel.setSide(form, 3, "redirect");
  CreatorModel.toggleExit(form, 3, 1); // the only way out removed: blocks
  assert.equal(form.sides[3].effect, "block");
  const results = python(`
import json, sys
from laserchess.engine import Game
piece = json.load(sys.stdin)
out = []
for x, y, facing in ((2, 0, 2), (4, 2, 3), (2, 4, 0), (0, 2, 1)):  # shots at the top, right, bottom and left
    game = Game({"width": 5, "height": 5, "players": ["red", "blue"], "piece_types": {"gun": {"fire": True}, "x": piece},
                 "pieces": [{"id": "g", "kind": "gun", "owner": "red", "x": x, "y": y, "orientation": facing},
                            {"id": "x", "kind": "x", "owner": "blue", "x": 2, "y": 2}]})
    beam = game.preview_lasers()[0]
    out.append([len(beam["removed"]), sorted(path["direction"] for path in beam["paths"] if path["stop_reason"] == "edge")])
print(json.dumps(out))`, CreatorModel.formToPiece(form));
  assert.deepEqual(results, [[1, []], [0, []], [0, [0, 3]], [0, []]]);
});

test("the last firing direction cannot be removed", () => {
  const form = { ...CreatorModel.newPiece(), fire: true };
  CreatorModel.toggleFireDirection(form, 0);
  assert.deepEqual(plain(form.fireDirections), [0]);
  CreatorModel.toggleFireDirection(form, 2);
  CreatorModel.toggleFireDirection(form, 0);
  assert.deepEqual(plain(CreatorModel.formToPiece(form).fire_directions), [2]);
});

test("conditions that are emptied mean any", () => {
  const item = CreatorModel.newFunction();
  CreatorModel.toggleCondition(item, "players", 1);
  CreatorModel.toggleCondition(item, "players", 0);
  assert.deepEqual(plain(item.if), { players: [0, 1] });
  CreatorModel.toggleCondition(item, "players", 0);
  CreatorModel.toggleCondition(item, "players", 1);
  assert.deepEqual(plain(item.if), {});
});

test("the engine accepts every example and every effect the form can start with", () => {
  const effects = ["turn", "destroy", "switch_side", "transform", "move", "extra_turn", "win"];
  const aimed = { target: "row", whose: "enemy" };
  const tiles = Object.fromEntries(CreatorModel.EXAMPLES.map((example) => [example.name, CreatorModel.tileToForm(example.definition)]));
  tiles.all = { ...CreatorModel.newTile(), functions: [{ on: "leave", if: {}, do: effects.map((kind) => CreatorModel.newEffect(kind, aimed)) }] };
  const names = python(`
import json, sys
from laserchess.engine import Game
from laserchess.setups import PIECE_TYPES
tiles = json.load(sys.stdin)
print(json.dumps(list(Game({"width": 1, "height": 1, "players": ["red", "blue"], "piece_types": PIECE_TYPES, "tile_types": tiles}).tile_types)))`, tiles);
  assert.deepEqual(names, Object.keys(tiles));
});

// -------------------------------------------------------------------- wording

test("functions are described in words", () => {
  const item = {
    on: "enter",
    if: { kinds: ["double_mirror"], orientations: [1], players: [1], rows: [2, 4], columns: [3, 3] },
    do: [{ effect: "turn", by: 1 }, { effect: "destroy", target: "row", whose: "enemy" }, { effect: "move", by: [1, -2], relative_to: "board" }],
  };
  assert.equal(
    Tiles.functionText(item, ["red", "blue"]),
    "When a blue double mirror facing right moves onto it (on tiles in column 3 and rows 2 to 4): turns it a quarter right, "
      + "then destroys every enemy piece in the tile's row, then sends it 1 right and 2 up from the tile.",
  );
  assert.equal(Tiles.functionText({ on: "leave", do: [{ effect: "win" }] }, []), "When a piece moves away: wins the game for its owner.");
});
