# Laser Chess backend

A dependency-free Python engine and JSON/HTTP API for turn-based laser board games. The engine is intentionally configuration-driven: setups define board dimensions, players, piece types, movement offsets, rotations, laser behavior, and special spaces. The included sample board is a 10x8 example, not a claim that every published Laser Chess ruleset uses the same layout or pieces.

## Run

From this directory, start the server:

```sh
python3 -m laserchess.server
```

By default it listens on `http://127.0.0.1:8000` (or the next free port; the address is printed at startup). Open that address for the board interface. The server uses only the Python standard library, including `sqlite3`.

Stop it with Ctrl+C. Ctrl+Z only suspends it, leaving the port and the saved games locked.

### Engine leaderboard

**Leaderboard** (`/leaderboard`) lists every [saved engine](#saved-engines), with rating, record, score range, game length, time per move, depth and speed. It can be filtered by board, run and source; select an engine for its settings and results against each opponent.

A match counts only when both sides are saved engines, identified by type, options and code. Other matches stay stored, and appear once matching engines are saved. Matches come from three places, all in the [standard format](#submit-a-match-result):

- **Games on the server** where engines control both sides from the first move to the last. A human move, an undo or a change of engine takes the game out of the running. Draws follow the [game's rules](#setup-schema-and-mechanics).
- **Tournaments** (`python3 -m laserchess.tournament`) submit each game as it finishes. Name an experiment with `--run "..."` to filter by it or delete it later, and use `--no-submit` for throwaway runs. While no server can be reached, results wait in `saved_games/pending_matches` and are added when the server starts or the leaderboard is opened.
- **Anything else** that posts to `POST /matches`.

What counts as one engine:

- Its name, its options (except `seed`), the evaluator's resolved parameters and a fingerprint of the engine's and evaluator's code. Changing a default weight or editing an evaluation function therefore starts a new entry, while comments, docstrings and spacing do not.
- The fingerprint follows functions, classes and constants in the same module, but not helpers imported from other modules, nor changes to the game rules. After changing those, start a new run and filter by it, or override `Engine.identity()`.
- The server identifies code as it was when loaded, so restart it after editing an engine.

Ratings are fitted to all results in the current filters at once (Elo scale, a draw is half a win, with a small prior towards 1500), so game order does not matter. Each has a 95% confidence range relative to the average engine shown; it treats games as independent, so for comparing two engines the tournament's paired intervals are the better measure. An engine's games against itself are not rated. Score ranges are 95% Wilson intervals, which are conservative when there are draws. Speeds measured with `--jobs` above 1 are lower than on an idle machine.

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
- **Move** a piece by dragging it, or by clicking it and then an empty square.
- **Turn or remove** the selected piece with the buttons, or with `R` / `Shift+R` and `Delete`. Lasers skip directions that face off the board.
- **Undo and redo** cover every edit, including loading another board and clearing it.
- **Board check** uses the real engine. It blocks starting when the game could not be played (for example a missing king) and warns about likely mistakes, such as a laser that already hits something. The current laser paths are drawn on the board.
- **Symmetric editing** (two-player boards) repeats every add, move, turn and removal for the opponent, rotated 180° about the middle of the board, as one undo step. A piece is paired with the opponent's piece of the same type on the opposite square; a piece without one is edited alone. **Copy red to blue** (or the reverse) makes an uneven board symmetric.
- **Save board** stores the board under a name. It then appears in **New game**, in the editor, in `setup_name` and in the tournament's `--setup`. Saving under the name of another saved board, or over a version changed in another tab, asks first. Built-in boards cannot be replaced. **Delete** removes a saved board.
- **Start game** asks who plays each side, then opens the game.

The board is kept in the browser tab while you reload or visit a game and come back; it is only stored on the server when you use **Save board**. Saved boards are files, `saved_boards/<name>.json` in the project folder, each holding `{"description", "setup"}`; they can be copied, shared and versioned, and need no restart. Board size, players, piece rules and special spaces are edited under **Advanced: setup JSON**, which is also how to copy a board out, for example into `setups.py`. The editor handles boards up to 30x30.

The interface is served from the same origin as the JSON endpoints, so no separate frontend server or CORS configuration is needed.

## HTTP API

All request and response bodies use JSON.

### Create a game

`POST /games`

Send `{}` to use the example setup, or send a custom setup. Optionally add `controllers` to choose who plays each side (unlisted players are human). `name` is a [saved engine](#saved-engines), as used by the web page; scripts may instead send `engine` (a type) and `options`, which saves nothing:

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

- Required: `engines` (exactly two, in turn order), `winner` (`0`, `1`, or `null` for a draw), `reason` (such as `royal-captured`, `mutual-destruction`, `repetition`, `move-limit`, `no-actions`, `engine-error`) and `turns`.
- `board` may include the `setup`, which then identifies the board by rules and layout instead of by name.
- An engine is identified by exactly the `engine`, `options` and `version` sent. From Python, `laserchess.matches.participant(engine)` gives these as the server and tournament do, and `laserchess.match_client.MatchReporter` submits with the offline queue.
- Returns 201 with `{"id", "recorded": true}`, or 200 with `"recorded": false` if that `id` was already recorded, so retries are safe.

`GET /matches` returns the number of matches. `GET /matches/stats` returns the leaderboard (optional `board`, `run`, `source` and `since` parameters). `DELETE /matches` with one of `{"id"}`, `{"run"}` or `{"engine"}` (a leaderboard id) deletes matches.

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

Each pair plays each of `--openings` openings (default 10) twice, once from each side. An opening is `--random-openings` random actions (default 2) from the board's starting position; one is thrown away if it captures a king or lets the first engine capture one at once. Engines get a new seed in every game, replacing any saved one. Openings and engine seeds follow from `--seed`, which is random and printed unless given, so a run can be repeated (time-limited searches may still differ).

The standings show Elo differences with 95% confidence intervals, for each engine against the field and for each pairing, treating an opening's two games as one observation. Choose `--openings` before a run: stopping or extending when the result looks right makes the intervals too narrow. As a rough guide, a pairing of 100 games can show a difference of about 70 Elo, and 400 games about 35.

Draws follow the game's rules; `--quiet-limit N` overrides the board's `draw_after_quiet_moves`. Results go to the [leaderboard](#engine-leaderboard) unless `--no-submit` is given; `--run NAME` labels them and `--server URL` picks the server. Other flags: `--setup NAME_OR_FILE.json` (built-in or saved board, or a file), `--import MODULE_OR_FILE` (to register engines/evaluators), `--seed`, `--json RESULTS.json`. Tournaments support two-player setups.

### Evaluator experiment

`python3 -m laserchess.experiment` compares many alpha-beta engines that differ only in their `standard` evaluator parameters (mobility 0), plus the random and greedy engines. Stage 1 is a round robin of all 28; stage 2 is a longer one between the best six, on new openings. It takes about 5–7 hours with `--jobs 6`.

```sh
python3 -m laserchess.experiment --quick             # seconds: check that it works
python3 -m laserchess.experiment --estimate --jobs 6  # about 20 minutes: predict the full run
python3 -m laserchess.experiment --jobs 6             # the full run
```

The report is written to `experiments/main/report.txt`. Ctrl+C stops the run; the same command carries on where it stopped. See `--help` for the sizes and other options.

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
| `original-8x8` | 8x8 | The first sample board, favours the first player: 13 / 6 / 29 in 48 games. The tests use it with red's mirror turned |

To add a board, add an entry to `SETUPS`; symmetric boards only need red's pieces (see `_symmetric`).

## Setup schema and mechanics

- `width`, `height`: positive integer board dimensions.
- `players`: two or more unique player names. `first_player` is optional and defaults to the first.
- `piece_types`: mapping from arbitrary type names to definitions. `moves` is a list of relative `[dx, dy]` destinations; these are one-step destinations, not ray/path movement. If omitted, pieces can move one square in any of the eight neighboring directions; `[]` makes a piece immobile. `rotate` enables rotation; laser rotations that point off-board are rejected. `fire` marks an automatic laser emitter; all of a player's lasers fire after each successful action in setup order. `swap` enables a Switch action, which trades places with an adjacent piece that is not itself a switch. A `ray_map` has four entries indexed by the direction the incoming beam is travelling in, in the piece's local orientation (so entry 0, a beam travelling north, is a hit on the south face). An entry may be one outgoing direction `0..3`, `null` to stop the ray, or a list of directions to split it into multiple beams. Piece orientation rotates both inputs and outputs. A hit on a piece that is destroyed always stops that beam. `destroy_on_hit` defaults to `true` and may be a boolean or four booleans indexed by local incoming direction; use `false` for a protected face.
- `pieces`: unique `id` (generated if omitted), configured `kind`, configured `owner`, in-bounds `x`, `y`, and optional orientation `0..3`. Pieces may not overlap.
- `spaces`: optional per-cell `blocks_movement`, `ray_map`, `destroy_on_hit`, and `allowed_owners`. A mapped space redirects/absorbs rays; a blocked space stops movement and, without a ray map, stops rays. `allowed_owners` lists which configured player names may enter the space, for both moves and swaps. Spaces are otherwise ordinary traversable squares.
- `draw_after_quiet_moves`: optional positive integer, default 30. The game is drawn after this many actions in a row, counting every player's moves, rotations and swaps, that destroy no piece.
- A game is also drawn when the same position with the same player to move occurs for the third time. Pieces of the same type and owner are interchangeable, as are orientations in which a piece behaves the same (a double mirror, switch or splitter turned 180 degrees). A state reports `end_reason` (`royal-captured`, `mutual-destruction`, `repetition`, `move-limit`, `engine-error` or `null`) and `quiet_moves`.
- `royal_piece_types`: optional list of types whose elimination determines a winner. When all such pieces belonging to one player are gone, the sole remaining player with one wins. If all players lose them at once, the game ends without a winner.

The sample mirror, at orientation 0, reflects between its south and west faces (a beam entering from the south leaves west, one entering from the west leaves south), while a hit on its north or east face destroys it. A Defender has one protected absorbing face and three vulnerable faces. A Double Mirror has no vulnerable faces; a Switch is a Double Mirror that can swap with an adjacent non-switch piece. A Splitter reflects and transmits each beam, producing two outputs. Piece face mappings and vulnerabilities rotate with orientation. Ray tracing stops at the board edge, a blocking space, an absorbing piece/space, a destroyed piece, or a ray state that this shot has already traced (loop). Because of the last rule, splitter branches that converge continue as one. Pieces do not obstruct movement unless they occupy the destination; moves do not capture. These are engine defaults and can be adapted by supplying different setup definitions or extending the engine.

## Test

```sh
python3 -m unittest discover -s tests
```
