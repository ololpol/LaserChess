# Laser Chess backend

A dependency-free Python engine and JSON/HTTP API for turn-based laser board games. The engine is intentionally configuration-driven: setups define board dimensions, players, piece types, movement offsets, rotations, laser behavior, and special spaces. The included sample board is a 10x8 example, not a claim that every published Laser Chess ruleset uses the same layout or pieces.

## Run

From this directory, start the server:

```sh
python3 -m laserchess.server
```

By default it listens on `http://127.0.0.1:8000` (or the next free port; the address is printed at startup). Open that address for the board interface. The server uses only the Python standard library, including `sqlite3`.

Stop it with Ctrl+C. Ctrl+Z only suspends it, leaving the port and the saved games locked.

### Player accounts

**Log in** (top right of every page) creates an account or logs in to one. Names have 3 to 30 letters, digits, `-` or `_` and ignore capitals; passwords need at least 8 characters. Each browser tab has its own login, so two tabs can be logged in as two accounts, for example to play yourself. A tab stays logged in through reloads; a new tab starts as the latest login in the browser. **Switch** logs the tab in as another account, and **Log out** logs out only that tab. A login lasts 30 days.

- When logged in, **New game** and **Change** offer **You** for a side. That side then belongs to your account: only you can move for it, take moves back, or hand it to someone else. Other people who open the game see *Their move* while it is your turn. To play someone else, start the game and send them its ID; they log in and choose **You** for the other side under **Change**.
- **Guest player** is a side anyone can move for, as before logging in.
- While a rated game is under way, the **Players** panel shows each side's rating and how it would change on a win, draw or loss, by the same rules the leaderboard applies when the result is recorded. They use the ratings as they are at that moment, so other games finishing first can shift them slightly. The game state's `rating_stakes` has the same numbers.
- Accounts are stored with the games, in `saved_games/games.sqlite3`. Passwords are kept as salted scrypt hashes, and a login as a hash of its token. The page keeps the token in the tab's session storage and sends it in an `Authorization` header, not a cookie, because cookies are shared by all tabs.
- The server speaks plain HTTP, so across a network passwords travel unencrypted. Use accounts to tell players apart on a trusted network, not as real security.

### Leaderboard

**Leaderboard** (`/leaderboard`) lists every [saved engine](#saved-engines) and every player account, with rating, record, score range, game length, time per move, depth and speed. It can be filtered by board, run and source; select an engine or player for its details and results against each opponent.

A match counts only when both sides are saved engines (identified by type, options and code) or player accounts. Players and engines are rated together, so a game between a player and an engine moves both ratings. Other matches stay stored, and appear once matching engines are saved. Matches come from three places, all in the [standard format](#submit-a-match-result):

- **Games on the server** where each side is an engine or a logged-in player, unchanged from the first move to the last. The Players panel says whether a game is rated. A guest move, an undo, a change of player or engine, or a hint asked for by the player on move takes the game out of the running (the page warns before an undo or a hint does). A game with one account on both sides is not rated. Draws follow the [game's rules](#setup-schema-and-mechanics).
- **Tournaments** (`python3 -m laserchess.tournament`) submit each game as it finishes. Name an experiment with `--run "..."` to filter by it or delete it later, and use `--no-submit` for throwaway runs. While no server can be reached, results wait in `saved_games/pending_matches` and are added when the server starts or the leaderboard is opened.
- **Anything else** that posts to `POST /matches`. Only engines can be submitted this way: results for player accounts only come from games on the server.

What counts as one engine:

- Its name, its options (except `seed`), the evaluator's resolved parameters and a fingerprint of the engine's and evaluator's code. Changing a default weight or editing an evaluation function therefore starts a new entry, while comments, docstrings and spacing do not.
- The fingerprint follows functions, classes and constants in the same module, but not helpers imported from other modules, nor changes to the game rules. After changing those, start a new run and filter by it, or override `Engine.identity()`.
- The server identifies code as it was when loaded, so restart it after editing an engine.

Ratings work as in rated chess (`laserchess/elo.py`):

- Everyone starts at 1500. When a match is recorded, each side gains `K × (score − expected)`, where the score is 1, ½ or 0 and the expected score comes from the two ratings (`1 / (1 + 10^((theirs − mine) / 400))`). K is 40 for an engine's or player's first 20 rated matches ("few games" on the leaderboard) and 20 afterwards. So beating a stronger opponent gains more, and the order of matches matters.
- Ratings are stored with the matches and updated in the same transaction. They count every recorded match, on every board and run, including matches against engines that are not saved; the filters only change the records shown.
- Deleting matches does not change ratings. **Recompute ratings** on the leaderboard (or `POST /ratings/recompute`) starts everyone again at 1500 and replays every stored match, oldest first by the time it was played. Matches with exactly the same time are replayed in order of their match id, so recomputing always gives the same ratings. A result that arrives late (for example from the tournament queue) is applied when it arrives, so recomputing can then move ratings slightly.
- An engine's games against itself are not rated. For comparing two engines precisely, the tournament's paired intervals are the better measure. Score ranges are 95% Wilson intervals, which are conservative when there are draws. Speeds measured with `--jobs` above 1 are lower than on an idle machine.

### Saved games

Every game is saved as soon as it is created and after every change (moves, undo, players, pause, speed), so it resumes exactly where it was after a restart or crash. The home page lists games in progress, with finished ones in a collapsed section below.

- Games are kept in `saved_games/games.sqlite3`. To back them up, stop the server and copy the `saved_games` folder.
- Only one server can use that folder at a time. A second one refuses to start and says where the first is running.
- Engines only move while a page shows the game. After a restart an open page carries on by itself.
- A game keeps a copy of its engines' settings, so deleting a saved engine does not affect games already using it. Engines are recreated from those options on restart, so a seeded engine's random sequence starts again. If an engine type no longer exists, the game still opens and the side can be given to another player with **Change**.
- A game is restored by replaying its moves. If a change to the engine code makes that give a different position, the game is reported as unopenable and left unchanged on disk.

## Board interface

The home page lists your saved games to resume or delete, and can create a new game, join one by pasting its game ID, or open the [board editor](#board-editor). **New game** opens a form where you choose the board (any of the named boards, with a short description of each and a link to edit it first) and, for each side, a human player or one of the [saved engines](#saved-engines). Engine turns are played automatically by the page, so you can play against an engine, watch two engines play each other, or play hot-seat with two humans. Each game has a shareable URL containing its ID, and the page checks for changes every five seconds (the refresh button checks immediately).

Select one of the current player's pieces to see its available actions; click a highlighted square to move there, or click a highlighted piece to switch places when using a Switch. The rotate buttons preview the result. All of that player's lasers fire automatically after a successful action.

**Reading the pieces.** A diagonal line is a mirror and a dashed diagonal is a splitter. Amber teeth mark a side where a hit destroys the piece, a white bar marks a side that blocks the beam, and an arrow in a circle is a laser. Piece types that don't amount to a single diagonal show an arrow for each route. Point at, tap or tab to any piece to see what happens to a beam arriving from each of its four sides.

**Previous move.** The board draws the beams of the last action, an arrow for the move or rotation, a dashed outline of each changed piece as it was (shrunk into the corner if the square is occupied), and a crossed-out outline of anything destroyed.

**During a game:**

- **Undo** goes back to the latest turn of a human-controlled side, taking back any engine replies. In a game between engines it takes back one move and pauses.
- **Hint** asks the chosen saved engine for a suggestion and shows it without playing it.
- **Pause**, **Step** (one engine move) and the **speed** menu control engine play. They belong to the game, so every tab showing it follows them.
- **Change**, in the Players panel, changes who controls each side.
- **Engine analysis** shows each engine's latest search statistics, and **Move history** logs every move with the pieces it destroyed.

### Board editor

**Board editor** (`/editor`) builds a custom board without writing JSON:

- **Start from** any of your saved boards or any board in `laserchess/setups.py`. Boards added to `setups.py` appear after a server restart. **Reset board** discards your edits to it.
- **Add** a piece by choosing a side, then dragging a piece type onto the board, or clicking it and then clicking squares.
- **Move** a piece by dragging it, or by clicking it and then an empty square. Dropping it on another piece swaps the two, if each may stand on the other's square.
- **Turn or remove** the selected piece with the buttons, or with `R` / `Shift+R` and `Delete`. Lasers skip directions that face off the board.
- **Place tiles:** drag one from the palette, or click it to read what it does and then click squares. Clicking a square that already is that tile makes it ordinary again. A tile for one player goes to the side chosen above the palettes, and shows that side's initial in its colour. The built-in **restricted** tile does nothing except keep the other side's pieces out. A one-player tile cannot be placed on a blocked square or under the other side's piece.
- **Move a tile** by dragging it. Dragging a tile with a piece on it moves the piece instead, except while placing tiles, when the tile is moved and the piece stays. Dropping it on another tile swaps the two; pieces stay where they are.
- **Undo and redo** cover every edit, including loading another board and clearing it.
- **Draw rules:** turn off **Draw by insufficient material** for a board with ways to win that the rule does not know about.
- **Board check** uses the real engine. It blocks starting when the game could not be played (for example a missing king) and warns about likely mistakes, such as a laser that already hits something. The current laser paths are drawn on the board.
- **Symmetric editing** (two-player boards) repeats every add, move, turn and removal for the opponent, rotated 180° about the middle of the board, as one undo step. A piece is paired with the opponent's piece of the same type on the opposite square; a piece without one is edited alone. Placing, moving or swapping a tile also does so for the opposite square, as the opponent's if it is for one player. Swapping two pieces also swaps their partners if both have one. **Copy red to blue** (or the reverse) makes an uneven board symmetric: blue's pieces and one-player tiles are replaced by red's, rotated. Blocked and beam-turning squares are left as they are.
- **Save board** stores the board under a name. It then appears in **New game**, in the editor, in `setup_name` and in the tournament's `--setup`. Saving under the name of another saved board, or over a version changed in another tab, asks first. Built-in boards cannot be replaced. **Delete** removes a saved board.
- **Start game** asks who plays each side, then opens the game.

- **Use your library:** pieces and tiles from your [library](#pieces-and-tiles) have a dashed border until the board has them. Selecting one only shows what it does; it becomes part of the board (and its JSON) when you place it, or with **Add to board**. If it has since changed in the library, **Update** brings the board's copy up to date, and **Remove** drops one that is no longer used.

The board is kept in the browser tab while you reload or visit a game and come back; it is only stored on the server when you use **Save board**. Saved boards are files, `saved_boards/<name>.json` in the project folder, each holding `{"description", "setup"}`; they can be copied, shared and versioned, and need no restart. Board size, players, piece rules and special spaces are edited under **Advanced: setup JSON**, which is also how to copy a board out, for example into `setups.py`. The editor handles boards up to 30x30.

### Pieces and tiles

**Pieces & tiles** (`/creator`) makes your own pieces and tiles, with a live preview. Start from a blank one, a built-in piece or an example tile.

- **Piece sides:** each of the four sides destroys the piece, blocks the beam, or sends it on in one or more directions (several split it).
- **Piece firing:** whether it fires, in which directions, and whether it fires after every move of its side or only when it moves, turns or swaps itself.
- **Piece movement:** which squares it can move to, and whether it can turn, swap, or is royal.
- **Who may enter a tile:** both players or one player. Each one-player tile belongs to the side you place it for.
- **Tile functions** run when a piece moves (or swaps) onto the tile or away from it. Each can depend on the piece's type, the way it faces, its owner, and the tile's column and row. It can turn, destroy, transform or change the side of the piece, or of the pieces next to the tile or in its row or column; send the piece elsewhere; give another turn; or win the game.

They are saved as `saved_pieces/<name>.json` and `saved_tiles/<name>.json`. A board gets its own copy of what it uses, so changing or deleting one never affects existing boards and games. Functions are chosen from this list rather than written as code, so a board from someone else cannot run anything on your computer, and the engines can search ahead through them. See [tile types](#tile-types) for the exact rules.

The interface is served from the same origin as the JSON endpoints, so no separate frontend server or CORS configuration is needed.

## HTTP API

All request and response bodies use JSON.

### Create a game

`POST /games`

Send `{}` to use the example setup, or send a custom setup. Optionally add `controllers` to choose who plays each side (unlisted players are human). A logged-in request may put its own account on a human side with `{"type": "human", "account": "alice"}`; only that login can then move for the side. `name` is a [saved engine](#saved-engines), as used by the web page; scripts may instead send `engine` (a type) and `options`, which saves nothing:

```json
{"controllers": {"blue": {"type": "engine", "name": "greedy"}}}
```

Instead of `setup`, send `"setup_name"` to use one of the named boards (see [Other named boards](#other-named-boards)), e.g. `{"setup_name": "compact-8x8"}`. The game state includes the resolved `controllers` for every player. `GET /setups` lists the built-in and saved boards as `{"default": name, "setups": [{"name", "description", "width", "height", "saved", "setup"}]}` (saved boards also have a `revision`), and `GET /default-setup` returns the default board.



```json
{
  "setup": {
    "width": 6,
    "height": 4,
    "players": ["white", "black"],
    "first_player": "white",
    "royal_piece_types": ["king"],
    "piece_types": {
      "king": {"destroy_on_hit": true},
      "mirror": {
        "rotate": true,
        "ray_map": [3, 2, null, null],
        "destroy_on_hit": [false, false, true, true]
      },
      "defender": {
        "rotate": true,
        "ray_map": [null, null, null, null],
        "destroy_on_hit": [false, true, true, true]
      },
      "double_mirror": {"rotate": true, "ray_map": [1, 0, 3, 2], "destroy_on_hit": false},
      "switch": {"rotate": true, "swap": true, "ray_map": [1, 0, 3, 2], "destroy_on_hit": false},
      "splitter": {
        "rotate": true,
        "ray_map": [[1, 0], [0, 1], [3, 2], [2, 3]],
        "destroy_on_hit": false
      },
      "laser": {"moves": [], "fire": true, "rotate": true}
    },
    "spaces": [
      {"x": 3, "y": 2, "blocks_movement": true},
      {"x": 4, "y": 2, "allowed_owners": ["white"]}
    ],
    "pieces": [
      {"id": "wk", "kind": "king", "owner": "white", "x": 0, "y": 0},
      {"id": "wl", "kind": "laser", "owner": "white", "x": 0, "y": 3, "orientation": 1},
      {"id": "bk", "kind": "king", "owner": "black", "x": 5, "y": 3},
      {"id": "bm", "kind": "mirror", "owner": "black", "x": 3, "y": 1},
      {"id": "white-switch", "kind": "switch", "owner": "white", "x": 2, "y": 2}
    ]
  }
}
```

The response is the initial game state, including its generated `id`. Coordinates start at `(0, 0)` in the upper-left; `x` increases rightward and `y` downward. Orientation and ray direction values are clockwise: `0=north`, `1=east`, `2=south`, `3=west`.

### Submit a match result

`POST /matches` with `Content-Type: application/json` (and a local host, like saving a board):

```json
{
  "id": "experiment-7-game-12",
  "engines": [
    {
      "engine": "alphabeta",
      "options": {"depth": 6, "time_limit": 0.5, "evaluator": "standard"},
      "version": "optional code version",
      "label": "optional display name",
      "performance": {"moves": 20, "seconds": 9.8, "nodes": 410000, "node_seconds": 9.8, "depth_total": 92, "depth_moves": 20}
    },
    {"engine": "greedy", "options": {}}
  ],
  "winner": 0,
  "reason": "royal-captured",
  "turns": 41,
  "board": {"name": "my board"},
  "source": "my-script",
  "run": "experiment 7",
  "played_at": 1797350000
}
```

- Required: `engines` (exactly two, in turn order), `winner` (`0`, `1`, or `null` for a draw), `reason` (such as `royal-captured`, `mutual-destruction`, `repetition`, `move-limit`, `insufficient-material`, `no-actions`, `engine-error`) and `turns`.
- `board` may include the `setup`, which then identifies the board by rules and layout instead of by name.
- An engine is identified by exactly the `engine`, `options` and `version` sent. From Python, `laserchess.matches.participant(engine)` gives these as the server and tournament do, and `laserchess.match_client.MatchReporter` submits with the offline queue.
- Returns 201 with `{"id", "recorded": true}`, or 200 with `"recorded": false` if that `id` was already recorded, so retries are safe.

In games on the server, a side may also be a player's account: `{"account": "alice"}`. `POST /matches` refuses those.

`GET /matches` returns the number of matches. `GET /matches/stats` returns the leaderboard (optional `board`, `run`, `source` and `since` parameters). `DELETE /matches` with one of `{"id"}`, `{"run"}` or `{"engine"}` (a leaderboard id) deletes matches; ratings are kept. `POST /ratings/recompute` with `{}` (JSON and a local host, like deleting) rebuilds every rating from the stored matches and returns `{"matches", "rated"}`.

### Accounts

- `POST /account/register` or `POST /account/login` with `{"name", "password"}` returns `{"account": {"name"}, "token", "expires_in"}`. Send the token as `Authorization: Bearer <token>` to act as that account. A wrong name or password gives 401 and a taken name 409. Like saving a board, these need `Content-Type: application/json` and a local host.
- `POST /account/new-tab` with `{}` and a valid token returns a separate token for the same account, so it can be logged out on its own.
- `POST /account/logout` with `{}` ends the login whose token is sent.
- `GET /account` returns `{"account": {"name"}}`, or `{"account": null}` when not logged in.

A request acting for a side that belongs to another account (a move, `engine-move` that applies, `undo`, handing the side over in `controllers`) gets 403. The game state's `rated` says whether the game will still count on the leaderboard.

### List or delete games

- `GET /games` returns `{"now", "games"}`, most recently changed first. Each game has `id`, `updated`, `created`, `board`, `width`, `height`, `players`, `controllers` (without options), `turn`, `current_player`, `game_over`, `winner`, `paused` and `pieces` (`[x, y, player index]`). One that cannot be read has only `id`, `updated` and `unreadable`.
- `DELETE /games/{game_id}` with `{}` deletes a game for good. Like deleting a board it requires `Content-Type: application/json` and a local host.

`POST /games` accepts an optional `board_name`, the label shown in the list, and refuses cross-site browser requests.

If a change cannot be saved, the request returns 500 and the change is not made.

### Read state and actions

- `GET /games/{game_id}` returns the current state.
- `GET /games/{game_id}/actions` returns configured actions for the player whose turn it is.

An action is one of:

```json
{"type": "move", "piece_id": "wk", "x": 1, "y": 0}
{"type": "rotate", "piece_id": "bm", "direction": "cw"}
{"type": "rotate", "piece_id": "bm", "direction": "ccw"}
{"type": "swap", "piece_id": "white-switch", "target_id": "bm"}
```

Lasers fire automatically after each successful move, rotation, or swap by their owner. Passing and manual fire actions are not supported. A laser may rotate only to face into the board.

### Check a setup

`POST /setups/check` with `{"setup": {...}}` reports on a setup without creating a game: `{"valid", "problems", "warnings", "beams"}`. `valid` is false if the setup cannot be loaded (or is larger than 30x30), `problems` are reasons not to start it, and `beams` shows what each laser would do now: its `origin`, the pieces it would remove (`removed`) and its `paths`, where each branch lists only the cells after its `start`.

### Save or delete a board

- `POST /setups` with `{"name", "setup", "description"}` saves a board (201). Names are lowercase letters, digits and single hyphens, up to 48 characters. Setups that `POST /setups/check` finds problems with are refused (400). If the name is taken the response is 409 with that board's `revision`; send it as `replace` to overwrite (200).
- `DELETE /setups/{name}` with `{"revision"}` deletes a saved board, or returns 409 if it has changed since that revision.

Because these write files, they require `Content-Type: application/json`, a `Host` of `localhost` or an IP address, and no foreign `Origin` (403 otherwise).

### Custom pieces and tiles

- `GET /parts` returns `{"pieces", "tiles", "built_in_pieces", "built_in_royal"}`. Each saved one has `name`, `description`, `definition` (as under `piece_types` or `tile_types` in a setup) and `revision`; pieces also have `royal`.
- `POST /pieces` or `POST /tiles` with `{"name", "definition", "description"}` (and `royal` for a piece) saves one. Names use lowercase letters, digits and single underscores, up to 32 characters. As with boards, a taken name gives 409 with its `revision`, to send as `replace`.
- `DELETE /pieces/{name}` or `/tiles/{name}` with `{"revision"}` deletes one. Writing needs the same headers as saving a board.

### Apply an action

`POST /games/{game_id}/actions`

The response contains the submitted action, its automatic `lasers` results (beam paths, destroyed piece ids, and stop reasons), and the updated `state`. Splitters return each output in `paths`. Only the current player can act. Invalid setups/actions return a JSON `error` and a 4xx status.

Example using curl:

```sh
curl -sS -X POST http://127.0.0.1:8000/games \
  -H 'Content-Type: application/json' -d '{}'
curl -sS http://127.0.0.1:8000/games/GAME_ID/actions
curl -sS -X POST http://127.0.0.1:8000/games/GAME_ID/actions \
  -H 'Content-Type: application/json' \
  -d '{"type":"rotate","piece_id":"red-laser","direction":"ccw"}'
```

Replace `GAME_ID` with the `id` returned by game creation.

### Control a game

Game states include `controllers`, `paused`, `delay_ms`, `revision` and `version`. `revision` changes whenever pending actions become stale (an action, undo, pause or controller change); `version` also changes with the playback speed. Any of the POST requests on a game accepts an optional `revision` and returns 409 if it is no longer current.

- `GET /games/{game_id}/view` returns `{"state", "actions", "history"}` taken at the same moment. `actions` is empty on an engine's turn. With `?since=VERSION` it returns `{"unchanged": true, "version"}` if nothing has changed.
- `POST /games/{game_id}/undo` with `{}` undoes back to the latest turn of a human-controlled side (or one action if there is none); `{"count": 3}` undoes exactly three actions. If an engine is then to move, the game is paused.
- `POST /games/{game_id}/controllers` with `{"controllers": {"red": {"type": "human"}}}` changes the listed sides. Unlisted sides and unchanged engines are kept.
- `POST /games/{game_id}/playback` with `paused` (boolean) and/or `delay_ms` (0 to 60000). These tell clients how to schedule engine turns; an explicit `engine-move` still works while paused, as a single step.

## Computer engines

Each engine type is a class in its own file in `laserchess/engines/`, inheriting from `Engine` in `base.py`: `random_mover.py`, `greedy.py` and `alphabeta.py`. Every engine works with any setup the `Game` accepts.

### Saved engines

An *engine instance* is a named type plus options, saved as `saved_engines/<name>.json`. The web page, leaderboard and tournaments use these. Create one by running the type's file, whose docstring (also shown by `--help`) describes its parameters:

```sh
python3 laserchess/engines/greedy.py
python3 laserchess/engines/alphabeta.py --name quick --depth 4 --time-limit 0.5 --evaluator material
```

or on the **Engines** page (`/engine-builder`), where alpha-beta evaluator parameters are added one at a time from a list with a description of each, or with `POST /engines`. Names are lowercase letters, digits and hyphens; without one, the type's name is used. A saved engine is never overwritten, and two may not be the same engine to the leaderboard (the seed does not count). Delete one on the Engines page or by removing its file.

### Endpoints

- `GET /engines` returns `{"engines", "evaluators", "saved"}`: the types (`name`, `description`, `options` with defaults, `choices`), the evaluation functions (`name`, `description`, `params` with defaults, `param_help`) and the saved engines (`name`, `engine`, `options`, `created`, `id`, or `error` if unusable).
- `POST /engines` with `{"name", "engine", "options"}` saves an engine (201); `name` and `options` are optional. 409 if the name or the same engine is already saved.
- `DELETE /engines/{name}` with `{}` deletes a saved engine. Like other requests that write files, these two require `Content-Type: application/json` and a local host.
- `POST /games/{game_id}/engine-move` asks an engine to play for the current player. Send `{}` to use the engine configured in the game's `controllers`, or name one explicitly (e.g. for a hint on a human side), by `name` or by `engine` and `options`:

```json
{"name": "quick", "apply": true}
```

With `apply` (default `true`) the action is applied and the response has the same `resolution` and `state` as `POST /games/{game_id}/actions`, plus `engine`, `player` and `action`. With `"apply": false` the engine only suggests an action and the game is unchanged. Unknown engines, bad options, illegal engine output, finished games and unsupported setups return 400. If the game changes while the engine is thinking (an action, undo, pause or controller change), the request returns 409 and nothing is applied.

If an engine fails on its own turn (an error, an illegal action, no answer in time, or it cannot be created), the game is paused and its state has `engine_error` (`{"player", "message"}`). The page then offers **Try again** (`playback` with `"paused": false`) and **End as engine loss** (`POST /games/{game_id}/forfeit` with `{}`), which ends the game with `end_reason` `engine-error`. A search that is given up on keeps using the processor until it finishes by itself.

Humans cannot use `POST /games/{game_id}/actions` on an engine-controlled side's turn; something must call `engine-move` (the web page does this automatically). Engine-controlled sides keep the same engine instance until their controller is changed, and an instance runs one search at a time.

### Writing an engine

```python
# laserchess/engines/first_legal.py
from laserchess.engines.base import Engine

class FirstLegal(Engine):
    name = "first-legal"                # used in requests
    description = "Plays the first legal action."
    options = {"depth": 1}              # optional; defaults also define types

    def supports(self, game):           # optional; reject variants you can't play
        return len(game.players) == 2

    def choose_action(self, game):
        # `game` is a private copy: game.copy(), legal_actions() and
        # apply_action() can be used freely to search ahead.
        return game.legal_actions()[0]
```

Import and `register()` the class at the bottom of `laserchess/engines/__init__.py`. To let the file create instances when run, copy the docstring and the two `__main__` blocks from `greedy.py`. The server calls `Engine.select()`, which checks `supports()`, gives `choose_action()` a copy of the game, and rejects any action that is not in `legal_actions()`. Included engines:

- `random`: a uniformly random legal action. Option: `seed`.
- `greedy`: looks one action ahead, takes any win, and otherwise maximises own pieces minus opposing pieces. Option: `seed`.
- `alphabeta`: minimax search with alpha-beta pruning, iterative deepening, a transposition table, killer/history move ordering and draws scored by the game's rules. With three or more players it assumes every opponent plays against it ("paranoid" search). Options: `depth` (maximum plies, default 6), `time_limit` (seconds per move, default 2), `seed` (choosing between equally scored moves), `evaluator` (name of a registered evaluation function) and `evaluator_params` (object of parameters for that evaluator). `engine-move` responses include `stats` with the depth reached, nodes searched and score.

For fast search, `Game.make_move(action)` / `Game.unmake_move()` apply and revert actions in place (about 25× faster than `copy()` + `apply_action()`). `Game.trace_laser(piece_id)` shows a beam's cells and the pieces it would destroy without changing anything, `Game.actions_for(player)` lists a player's actions regardless of turn, and `Game.state_key()` returns a cheap hashable key for transposition tables and repetition checks (`Game.position_key()` also tells like pieces apart).

### Evaluation functions

Settings are checked when an engine is created: numbers must be finite, `royal_value` and `piece_values` must not be negative, and saving an engine refuses piece types that no built-in or saved board has.

The alpha-beta engine scores positions with an evaluator from `laserchess/engines/evaluation.py`. Evaluators score non-terminal positions from one player's point of view (wins and losses are handled by the search) and should stay well inside ±100,000. Built in:

- `standard`: weighted sum of `material`, `threat_to_move` / `threat_waiting` (pieces that lasers currently hit, for the side to move and the others), `coverage` (beam squares) and `mobility`. Also `royal_value` and `piece_values` (per-type overrides of the values derived from each piece type's abilities).
- `material`: `standard` with only the material term.
- `beam-pressure`: counts pieces and rewards beams that pass close to enemy royal pieces; an example written as a plain function.

There are three ways to try a different evaluation function:

```python
from laserchess.engines import AlphaBetaEngine, Evaluator, register_evaluator

# 1. Re-weight a parameterised evaluator (also possible when creating a saved engine).
AlphaBetaEngine(evaluator="standard", evaluator_params={"mobility": 0, "threat_to_move": 1.2})

# 2. A completely different function, registered by name so the UI/CLI can select it.
@register_evaluator(name="king-hide")
def king_hide(game, player):
    """Prefers positions where own royal pieces are far from enemy beams."""
    ...

# 3. A parameterised class of your own. To describe its parameters on the Engines page,
#    set `Tempo.param_help = {"weight": "..."}` after the class.
@register_evaluator
class Tempo(Evaluator):
    name = "tempo"
    params = {"weight": 0.1}
    def prepare(self, game): ...            # optional per-search precomputation
    def evaluate(self, game, player): ...

# Unregistered functions or instances can also be passed directly from Python:
AlphaBetaEngine(evaluator=king_hide)
```

To make a registered evaluator available in the web UI, import its module at startup (e.g. at the bottom of `laserchess/engines/__init__.py`).

### Tournaments

`python3 -m laserchess.tournament` plays a round-robin between [saved engines](#saved-engines) and prints standings (with an approximate Elo difference), a head-to-head table and how games ended:

```sh
python3 -m laserchess.tournament --openings 50 --jobs 4              # every saved engine
python3 -m laserchess.tournament --engine greedy quick --openings 50  # only these
```

To try your own evaluation function, register it in a file, create an engine that uses it, and give the file to the tournament:

```sh
python3 laserchess/engines/alphabeta.py --import my_evaluators.py --name king-rank --evaluator king-rank
python3 -m laserchess.tournament --import my_evaluators.py --openings 50
```

The server can only use such an engine if the module is also imported at startup.

An engine that raises an error, returns an illegal action or takes longer than `--move-timeout` seconds (default 60, or twice its `time_limit` if more) loses that game by `engine-error`, and the tournament carries on. Time limits on a response need Unix signals, so there are none on Windows. `--json` is rewritten after every game.

Each pair plays each of `--openings` openings (default 10) twice, once from each side. Games are played in rounds (the circle method used for round-robin pairings): in each round every engine plays once as the first mover and once as the second, and engines that sat out a round play first in the next. So at any point of a run, including one stopped early, no engine has played more than one game more than another (two with an odd number of engines, one of which sits out each round), and ratings that change after every game treat them alike. With `--jobs` above 1, games finish slightly out of order, so the counts can briefly differ by a few more. An opening is `--random-openings` random actions (default 2) from the board's starting position; one is thrown away if it captures a king or lets the first engine capture one at once. Engines get a new seed in every game, replacing any saved one. Openings and engine seeds follow from `--seed`, which is random and printed unless given, so a run can be repeated (time-limited searches may still differ).

The standings show Elo differences with 95% confidence intervals, for each engine against the field and for each pairing, treating an opening's two games as one observation. Choose `--openings` before a run: stopping or extending when the result looks right makes the intervals too narrow. As a rough guide, a pairing of 100 games can show a difference of about 70 Elo, and 400 games about 35.

Every tournament is kept in `tournaments/<run name>/`: `config.json` (board, seed, openings, and each engine's exact leaderboard identity), `games.jsonl` (one line per game, in the order they finished, with its match id and finish time) and `report.txt` (the printed standings). `--run NAME` names it; the default is the date and time. A name given with `--run` can only be used once.

Draws follow the game's rules; `--quiet-limit N` overrides the board's `draw_after_quiet_moves`. Results go to the [leaderboard](#leaderboard) unless `--no-submit` is given; `--run NAME` labels them and `--server URL` picks the server. Other flags: `--setup NAME_OR_FILE.json` (built-in or saved board, or a file), `--import MODULE_OR_FILE` (to register engines/evaluators), `--seed`, `--json RESULTS.json`. Tournaments support two-player setups.

### Evaluator experiment

`python3 -m laserchess.experiment` compares many alpha-beta engines that differ only in their `standard` evaluator parameters (mobility 0), plus the random and greedy engines. Stage 1 is a round robin of all 28; stage 2 is a longer one between the best six, on new openings. It takes about 5–7 hours with `--jobs 6`.

```sh
python3 -m laserchess.experiment --quick             # seconds: check that it works
python3 -m laserchess.experiment --estimate --jobs 6  # about 20 minutes: predict the full run
python3 -m laserchess.experiment --jobs 6             # the full run
```

Games are scheduled in rounds as in tournaments, so all engines of a stage have played about as many games at any point. The report is written to `experiments/main/report.txt`, and every game to `experiments/main/games.jsonl`. Its ratings are the [leaderboard's Elo ratings](#leaderboard), replayed in the order the games finished (stage 2 carries on from stage 1, as on the leaderboard), so they match what the leaderboard shows for the experiment's games. The finalists, marked `*`, are chosen by ratings fitted to all of stage 1 at once, which do not depend on the order of the games; and the conclusion compares the final's top scorer with each other finalist, pairing each opening's two games. Ctrl+C stops the run; the same command carries on where it stopped. See `--help` for the sizes and other options.

### Tournaments and experiments in the browser

**Tournaments** (`/tournaments`) and **Experiments** (`/experiments`) start and follow runs without the command line:

- **New tournament**: a name, the board, the saved engines that take part, the number of openings and how many games to play at once; under *More settings* the random opening moves, seed, draw limit and move timeout. **New experiment**: its name (a folder under `experiments/`), board, search depth, stage sizes, seed and games at once; *Quick check* runs a tiny experiment named `quick`. Both show how many games the settings make, and can send results to the leaderboard as games finish.
- The list shows every stored run, including ones started from the command line, with its status (*Starting*, *Running*, *Stopped*, *Finished* or *Failed*) and progress. Select one for its progress per stage, settings, standings (with the leaderboard's Elo ratings, per stage for experiments), latest games, report and, for runs started from the page, the script's output. The page updates every few seconds while something is running.
- **Stop** ends a run and keeps the games it finished; a game under way is left out. **Resume** carries on a stopped experiment where it stopped, with the same settings. Tournaments cannot be resumed.
- Runs are separate processes, so they keep going when the page is closed or the server stops (they are then no longer shown as started from the page, and their output is only in the log). Their output is in `saved_games/run_logs/`.
- The API: `GET /runs/tournament` or `/runs/experiment` lists runs; `GET /runs/<kind>/<id>` is one run; `POST /runs/<kind>` starts one; `POST /runs/<kind>/<id>/stop` and `POST /runs/experiment/<id>/resume`. Like changing saved files, starting and stopping need `Content-Type: application/json` and a local host.

### Uploading stored results

`python3 -m laserchess.upload` sends a kept tournament or experiment to the leaderboard, for example one played with `--no-submit`:

```sh
python3 -m laserchess.upload --list                                       # what is stored
python3 -m laserchess.upload tournament "Tournament 2026-12-27 17:05:03"  # by its run name
python3 -m laserchess.upload experiment main                              # by its --name
```

Uploading twice is harmless: every game has a fixed id, and the leaderboard ignores games it already has (the summary says how many). Games keep the time they finished. Ratings take new games in the order they arrive, so after uploading older games, **Recompute ratings** replays every match in the order played. If no server is running, results are queued until it starts. Games of experiments run before ids were kept get the id they were first sent with; that id includes the project's folder path, so after moving the project, upload such an experiment only if it is not on the leaderboard yet.

## Sample board

`default_setup()` (used by `POST /games` with no `setup`, the UI's "Sample board" and the tournament script) is a 10x8 board where each player has one of every piece type, plus two extra mirrors and a second defender. Blue's layout is red's rotated 180 degrees. Red starts.

It was chosen by experiment. About 80 random point-symmetric layouts were generated. Any where a laser already hit something, or where either side had a forced win within 3 plies, was discarded. The 46 survivors were played in alpha-beta self-play (`standard` and `material` evaluators, random 2-ply openings). The 8 most even went to a second round and the top 3 to a third. The chosen board was the most even throughout.

That selection was made under an earlier, incorrect mirror rule. With the corrected rule the board still passes the screen and stays even: rerunning the same protocol gave 41 first-player wins, 43 second-player wins and 36 draws in 120 games. A check with `standard` against `material` at 0.5 s per move gave 12 first-player wins, 6 second-player wins and 18 draws. These samples are modest: with 84 decisive games, the true first-player share is only known to within roughly ±11 percentage points.

### Other named boards

`laserchess/setups.py` keeps the default board alongside other boards for reference. Get one with `get_setup(name)` (a fresh copy), list them with `list_setups()`, or pass a name to the tournament with `--setup NAME`:

| Name | Size | Notes (first / second player wins / draws in self-play) |
|---|---|---|
| `balanced-10x8` | 10x8 | The default (candidate #122): 41 / 43 / 36 in 120 games |
| `candidate-142` | 10x8 | Round-3 finalist: 24 / 26 / 70 in 120 games |
| `candidate-129` | 10x8 | Round-3 finalist, very drawish: 16 / 11 / 93 in 120 games |
| `candidate-126` | 10x8 | Round 2, decisive: 15 / 16 / 17 in 48 games |
| `compact-8x8` | 8x8 | Best 8x8 layout, drawish: 8 / 7 / 33 in 48 games |
| `guarded-kings-10x8` | 10x8 | The default layout; the empty squares around each king are its owner's only. 7 / 15 / 18 in 40 games* (default: 14 / 17 / 9) |
| `home-ranks-8x8` | 8x8 | `compact-8x8` where each side's back rank is its own. Very drawish: 2 / 2 / 36 in 40 games* (`compact-8x8`: 6 / 5 / 29) |
| `one-way-lanes-10x8` | 10x8 | `candidate-142` with one-way crossings: red-only squares on the left of the middle, blue-only on the right. 14 / 11 / 15 in 40 games* (`candidate-142`: 8 / 11 / 21) |
| `original-8x8` | 8x8 | The first sample board, favours the first player: 13 / 6 / 29 in 48 games. The tests use it with red's mirror turned |

\* Alpha-beta, depth 4, 0.25 s per move, `standard` evaluator, two random opening moves; a smaller and faster test than the other rows, so compare these with the base board's result in the same test.

To add a board, add an entry to `SETUPS`; symmetric boards only need red's pieces (see `_symmetric`), and its `red_only` squares become blue-only squares on the opposite side.

## Setup schema and mechanics

- `width`, `height`: positive integer board dimensions.
- `players`: two or more unique player names. `first_player` is optional and defaults to the first.
- `piece_types`: mapping from arbitrary type names to definitions. `moves` is a list of relative `[dx, dy]` destinations; these are one-step destinations, not ray/path movement. If omitted, pieces can move one square in any of the eight neighboring directions; `[]` makes a piece immobile. `rotate` enables rotation; laser rotations that point off-board are rejected. `fire` marks an automatic laser emitter; all of a player's lasers fire after each successful action in setup order. `fire_directions` lists where it fires relative to the way it faces (default `[0]`, straight ahead), and `fire_when` is `"always"` (the default) or `"acting"`, to fire only after actions in which the piece itself moved, turned or swapped. A laser may turn as long as one of its beams starts on the board. `symbol` is up to two characters drawn on the piece. `swap` enables a Switch action, which trades places with an adjacent piece that is not itself a switch. A `ray_map` has four entries indexed by the direction the incoming beam is travelling in, in the piece's local orientation (so entry 0, a beam travelling north, is a hit on the south face). An entry may be one outgoing direction `0..3`, `null` to stop the ray, or a list of directions to split it into multiple beams. Piece orientation rotates both inputs and outputs. A hit on a piece that is destroyed always stops that beam. `destroy_on_hit` defaults to `true` (for a piece with `fire`, to `[true, true, false, true]`, so a hit on its front, the face it fires from, is absorbed) and may be a boolean or four booleans indexed by local incoming direction; use `false` for a protected face.
- `pieces`: unique `id` (generated if omitted), configured `kind`, configured `owner`, in-bounds `x`, `y`, and optional orientation `0..3`. Pieces may not overlap.
- `spaces`: optional per-cell `blocks_movement`, `ray_map`, `destroy_on_hit`, and `allowed_owners`. A mapped space redirects/absorbs rays; a blocked space stops movement and, without a ray map, stops rays. `allowed_owners` lists which configured player names may enter the space, for both moves and swaps (a swap is refused if either piece would land on a square it may not enter), and other players' pieces may not start on it. Beams pass through it like any empty square. The board shows its owners' initials in the corner. A space with one allowed owner and no `tile` gets the built-in `restricted` tile, so boards from before there were tiles need no change. Spaces are otherwise ordinary traversable squares.
- `tile_types`: optional mapping from names to [tile types](#tile-types). A space has one with `"tile": name`.
- `draw_after_quiet_moves`: optional positive integer, default 30. The game is drawn after this many actions in a row, counting every player's moves, rotations and swaps, that destroy no piece.
- A game is also drawn when the same position with the same player to move occurs for the third time. Pieces of the same type and owner are interchangeable, as are orientations in which a piece behaves the same (a double mirror, switch or splitter turned 180 degrees). The game is drawn at once (`insufficient-material`) by an action after which no piece has `fire` and no tile on the board can still win the game, destroy a piece or make one that fires. A tile counts only if a piece that sets it off exists or can still be made: one that turns defenders into lasers keeps the game going while there is a defender, or a tile that makes defenders out of another piece on the board. Whether a piece can reach a tile or face the right way there is not considered. Set `insufficient_material_draw` to `false` to turn this rule off, for a board that can be decided some other way, such as by a tile that makes a king change sides; a capture of the last royal piece in the same action still wins. A state reports `end_reason` (`royal-captured`, `mutual-destruction`, `repetition`, `move-limit`, `insufficient-material`, `tile-win`, `engine-error` or `null`) and `quiet_moves`.
- `royal_piece_types`: optional list of types whose elimination determines a winner. When all such pieces belonging to one player are gone, the sole remaining player with one wins. If all players lose them at once, the game ends without a winner.

The sample mirror, at orientation 0, reflects between its south and west faces (a beam entering from the south leaves west, one entering from the west leaves south), while a hit on its north or east face destroys it. A Defender has one protected absorbing face and three vulnerable faces, and so does a laser: its front, the face it fires from, absorbs beams. A Double Mirror has no vulnerable faces; a Switch is a Double Mirror that can swap with an adjacent non-switch piece. A Splitter reflects and transmits each beam, producing two outputs. Piece face mappings and vulnerabilities rotate with orientation. Ray tracing stops at the board edge, a blocking space, an absorbing piece/space, a destroyed piece, or a ray state that this shot has already traced (loop). Because of the last rule, splitter branches that converge continue as one. Pieces do not obstruct movement unless they occupy the destination; moves do not capture. These are engine defaults and can be adapted by supplying different setup definitions or extending the engine.

### Tile types

```json
"tile_types": {
  "forge": {
    "one_player": true,
    "symbol": "F",
    "color": "#6d7a86",
    "functions": [
      {
        "on": "enter",
        "if": {"kinds": ["mirror"], "orientations": [0, 2], "players": [0], "rows": [4, 7]},
        "do": [{"effect": "transform", "into": "splitter"}, {"effect": "turn", "by": 1}]
      }
    ]
  }
},
"spaces": [{"x": 4, "y": 5, "tile": "forge", "allowed_owners": ["red"]}]
```

- `one_player`: if true, each space with this tile must name one player in `allowed_owners`; if false, it may not have `allowed_owners`.
- `on`: `"enter"` or `"leave"`.
- `if`: all conditions given must hold. `kinds` and `orientations` are about the piece, `players` lists positions in the setup's `players`, and `columns` and `rows` are the first and last one the tile may be in.
- `do`: effects, in order:

| Effect | Settings |
|---|---|
| `turn` | `by` 1 to 3 quarter turns clockwise, or `to` a direction |
| `destroy` | |
| `switch_side` | The piece goes to the next player |
| `transform` | `into` a piece type |
| `move` | `by` `[dx, dy]` from the tile, with `relative_to` `"board"` or `"piece"` (the way it faces), or `to` `[x, y]`, `"opposite"` (the square rotated 180°) or `"next_tile"` (the next free tile of the type, in reading order) |
| `extra_turn` | The same player moves again |
| `win` | The piece's owner wins at once, before lasers fire |

The first four also take `target`: `"piece"` (the default), or the other pieces `"adjacent"` to the tile or in its `"row"` or `"column"`, of `whose` side: `"any"`, `"own"` or `"enemy"`, as seen by the piece that set the tile off.

Details: functions run after the move and before the lasers fire, so a laser that changes sides does not fire for its old owner. The tile that was left goes first. All conditions are judged on the piece as it came. Turning on a tile, starting the game on one, and being sent onto one by another tile do not set it off. A piece is not moved if the square is taken, off the board or forbidden to it. A piece that changes sides on a one-player tile may stay there. Board directions are the same for both sides: use two functions with `players` to push each side its own way. A resolution's `tiles` lists what each effect did.

## Test

The tests are split by language: `tests/python` for the engine, server and tools, and `tests/javascript` for the web pages' scripts.

```sh
python3 -m unittest discover -s tests/python
node --test "tests/javascript/*.test.js"
```

The JavaScript tests need Node.js 22 or later. `tiles.test.js` also runs `python3`, to compare the creator with the real engine. They load the page scripts from `laserchess/static` into a sandbox, as the browser does; `tests/javascript/load-page-scripts.js` does this for new tests.
