"use strict";

/*
 * Loads the editor's page scripts into a sandbox, as the browser would load them with
 * <script> tags, and returns their globals. Values made inside the sandbox come from
 * another realm, so compare them with `plain()` rather than directly.
 */
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "laserchess", "static");

function loadPageScripts(files, globals) {
  const code = files.map((file) => fs.readFileSync(path.join(STATIC, file), "utf8")).join("\n;\n");
  return vm.runInContext(`${code}\n;({ ${globals.join(", ")} });`, vm.createContext({}));
}

/** A copy made of this realm's objects, for deepStrictEqual. */
const plain = (value) => (value === undefined ? value : JSON.parse(JSON.stringify(value)));

/** The piece types of the built-in boards (laserchess/setups.py). */
const PIECE_TYPES = {
  king: { destroy_on_hit: true },
  mirror: { rotate: true, ray_map: [3, 2, null, null], destroy_on_hit: [false, false, true, true] },
  laser: { moves: [], fire: true, rotate: true },
  defender: { rotate: true, ray_map: [null, null, null, null], destroy_on_hit: [false, true, true, true] },
  double_mirror: { rotate: true, ray_map: [1, 0, 3, 2], destroy_on_hit: false },
  switch: { rotate: true, ray_map: [1, 0, 3, 2], destroy_on_hit: false, swap: true },
  splitter: { rotate: true, ray_map: [[1, 0], [0, 1], [3, 2], [2, 3]], destroy_on_hit: false },
};

module.exports = { loadPageScripts, plain, PIECE_TYPES };
