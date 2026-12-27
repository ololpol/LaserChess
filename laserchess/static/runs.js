"use strict";

/*
 * The Tournaments and Experiments pages: start a run, follow the runs, and look
 * at one (?run=<id>). The data comes from GET /runs/<kind>[/<id>].
 */
(() => {
  const M = LeaderboardModel;
  const kind = document.querySelector("main").dataset.kind;
  const byId = (id) => document.querySelector(`#${id}`);
  const elements = {
    notice: byId("notice"),
    overview: byId("overview"),
    form: byId("new-run"),
    start: byId("start"),
    plan: byId("plan"),
    board: byId("board-select"),
    engines: byId("engine-choices"),
    engineCount: byId("engine-count"),
    runs: byId("runs"),
    empty: byId("list-empty"),
    detail: byId("detail"),
    title: byId("detail-title"),
    summary: byId("detail-summary"),
    progress: byId("detail-progress"),
    settings: byId("detail-settings"),
    standings: byId("detail-standings"),
    recent: byId("detail-recent"),
    reportBox: byId("detail-report-box"),
    report: byId("detail-report"),
    outputBox: byId("detail-output-box"),
    output: byId("detail-output"),
    stop: byId("detail-stop"),
    resume: byId("detail-resume"),
    leaderboard: byId("detail-leaderboard"),
  };
  const STATUS = {
    running: "Running",
    starting: "Starting",
    stopped: "Stopped",
    finished: "Finished",
    failed: "Failed",
  };
  const ACTIVE = new Set(["running", "starting"]);
  const state = { runs: [], options: null, selected: new URL(window.location.href).searchParams.get("run"), timer: null };

  function element(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children.filter((child) => child !== null && child !== undefined));
    return node;
  }

  function showNotice(message, success = false) {
    elements.notice.textContent = message;
    elements.notice.hidden = !message;
    elements.notice.classList.toggle("success", success);
  }

  async function request(path, body) {
    let response;
    try {
      response = await fetch(path, {
        method: body ? "POST" : "GET",
        headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new Error("Cannot reach the game server. This page updates when it is back.");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `Request failed (${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  const runPath = (id = "") => `/runs/${kind}${id ? `/${encodeURIComponent(id)}` : ""}`;
  const pagePath = (id) => `${window.location.pathname}${id ? `?run=${encodeURIComponent(id)}` : ""}`;

  // ------------------------------------------------------------------ the form

  const field = (name) => elements.form.elements.namedItem(name);

  function chosenEngines() {
    return [...elements.form.querySelectorAll("input[name=engine]:checked")].map((box) => box.value);
  }

  function numberOf(name) {
    const input = field(name);
    return input && input.value !== "" ? Number(input.value) : null;
  }

  function comb2(count) {
    return count > 1 ? (count * (count - 1)) / 2 : 0;
  }

  /** How many games the form's settings make, shown before starting. */
  function renderPlan() {
    let text;
    if (kind === "tournament") {
      const count = chosenEngines().length;
      elements.engineCount.textContent = count ? `· ${count} chosen` : "· choose at least two";
      const games = count * (count - 1) * (numberOf("openings") || 0);
      text = count < 2 ? "Choose at least two engines." : `${count} engines · ${games.toLocaleString()} games`;
    } else {
      const options = state.options;
      const entrants = options.fixed_entrants + (numberOf("samples") || 0);
      const first = entrants * (entrants - 1) * (numberOf("openings") || 0);
      const finalists = Math.min(numberOf("finalists") || 0, entrants - 2);
      const final = comb2(finalists) * 2 * (numberOf("final_openings") || 0);
      text = `${entrants} engines · stage 1: ${first.toLocaleString()} games · stage 2: ${final.toLocaleString()} games`;
    }
    elements.plan.textContent = text;
  }

  function fillBoards(setups, defaultName) {
    const choices = [new Option(`Default board (${defaultName})`, "")];
    for (const setup of setups) {
      if (setup.name !== defaultName) choices.push(new Option(`${setup.name} · ${setup.width}×${setup.height}${setup.saved ? " · saved" : ""}`, setup.name));
    }
    elements.board.replaceChildren(...choices);
  }

  function fillEngines(engines) {
    const usable = engines.filter((engine) => !engine.error);
    const checked = new Set(chosenEngines());
    elements.engines.replaceChildren(...usable.map((engine) => {
      const box = element("input");
      box.type = "checkbox";
      box.name = "engine";
      box.value = engine.name;
      box.checked = checked.has(engine.name);
      const label = element("label", "engine-choice", box, element("span", "", engine.name));
      label.title = typeof SetupForm === "undefined" ? engine.engine : SetupForm.describeEngine(engine);
      return label;
    }));
    if (!usable.length) elements.engines.append(element("p", "lb-note", "No saved engines yet. Create some on the Engines page."));
  }

  function applyPreset(preset) {
    for (const [key, value] of Object.entries(preset)) field(key).value = value;
  }

  function toggleQuick() {
    const quick = field("quick").checked;
    applyPreset(quick ? state.options.quick : state.options.full);
    field("name").disabled = quick;
    field("submit").disabled = quick;
    renderPlan();
  }

  async function setUpForm() {
    const { options } = state;
    field("jobs").value = options.jobs;
    field("jobs").max = options.processors;
    if (kind === "tournament") {
      const [engineData, setupData] = await Promise.all([request("/engines"), request("/setups")]);
      fillEngines(engineData.saved);
      fillBoards(setupData.setups, setupData.default);
    } else {
      const setupData = await request("/setups");
      fillBoards(setupData.setups.filter((setup) => !setup.saved), setupData.default);
      applyPreset(options.full);
      field("quick").addEventListener("change", toggleQuick);
    }
    elements.form.addEventListener("input", renderPlan);
    elements.form.addEventListener("submit", startRun);
    renderPlan();
  }

  function formBody() {
    const body = {};
    for (const input of elements.form.querySelectorAll("input, select")) {
      if (!input.name || input.name === "engine" || input.disabled) continue;
      if (input.type === "checkbox") body[input.name] = input.checked;
      else if (input.type === "number") {
        if (input.value !== "") body[input.name] = Number(input.value);
      } else if (input.value.trim() !== "") body[input.name] = input.value.trim();
    }
    if (kind === "tournament") body.engines = chosenEngines();
    return body;
  }

  async function startRun(event) {
    event.preventDefault();
    if (!elements.form.reportValidity()) return;
    const body = formBody();
    if (kind === "tournament" && body.engines.length < 2) {
      showNotice("Choose at least two engines.");
      return;
    }
    elements.start.disabled = true;
    try {
      const started = await request(runPath(), body);
      showNotice(`Started ${started.name}.`, true);
      select(started.id);
    } catch (error) {
      showNotice(error.message);
    } finally {
      elements.start.disabled = false;
    }
  }

  // ------------------------------------------------------------- list of runs

  function badge(status) {
    return element("span", `run-status ${status}`, STATUS[status] || status);
  }

  function progressBar(done, total, label = "") {
    const share = total ? Math.min(1, done / total) : 0;
    const fill = element("span", "run-bar-fill");
    fill.style.width = `${share * 100}%`;
    const bar = element("div", "run-bar", fill);
    bar.setAttribute("role", "progressbar");
    bar.setAttribute("aria-valuemin", "0");
    bar.setAttribute("aria-valuemax", String(total));
    bar.setAttribute("aria-valuenow", String(done));
    if (label) bar.setAttribute("aria-label", label);
    const text = total ? `${done.toLocaleString()} / ${total.toLocaleString()} · ${M.percent(share)}` : `${done.toLocaleString()} games`;
    return element("div", "run-progress", label ? element("span", "run-progress-label", label) : null, bar, element("span", "run-progress-text", text));
  }

  function actionButton(text, className, handler) {
    const button = element("button", `button ${className}`, text);
    button.type = "button";
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      handler(button);
    });
    return button;
  }

  function actionsFor(run) {
    const actions = [];
    if (ACTIVE.has(run.status)) actions.push(actionButton("Stop", "button-outline danger", () => stopRun(run)));
    if (run.can_resume) actions.push(actionButton("Resume", "button-outline", () => resumeRun(run)));
    return actions;
  }

  function engineList(run) {
    const names = run.entrants;
    if (!names.length) return M.NOTHING;
    return names.length <= 4 ? names.join(", ") : `${names.length} engines`;
  }

  function renderList() {
    const now = state.now;
    const rows = state.runs.map((run) => {
      const link = element("a", "run-name", run.name);
      link.href = pagePath(run.id);
      link.addEventListener("click", (event) => {
        event.preventDefault();
        select(run.id);
      });
      const engines = element("td", "", engineList(run));
      engines.title = run.entrants.join(", ");
      return element(
        "tr",
        "",
        element("td", "", link),
        element("td", "", badge(run.status)),
        element("td", "run-progress-cell", progressBar(run.games, run.total)),
        engines,
        element("td", "", run.board || M.NOTHING),
        element("td", "", run.started_at ? M.ago(run.started_at, now) : M.NOTHING),
        element("td", "run-row-actions", ...actionsFor(run)),
      );
    });
    elements.runs.replaceChildren(...rows);
    elements.empty.hidden = rows.length > 0;
  }

  // --------------------------------------------------------------- one run

  function standingsTable(stage) {
    const head = element("tr", "", ...["#", "Engine", "Rating", "Rated", "Games", "Win / draw / loss", "Score"].map((text, index) => {
      const cell = element("th", index >= 2 && index !== 5 ? "number" : "", text);
      cell.setAttribute("scope", "col");
      return cell;
    }));
    const rows = stage.rows.map((row, index) => element(
      "tr",
      "",
      element("td", "number", String(index + 1)),
      element("td", "", row.label),
      element("td", "number", String(Math.round(row.rating))),
      element("td", "number", String(row.rated_games)),
      element("td", "number", String(row.wins + row.draws + row.losses)),
      element("td", "", `${row.wins} / ${row.draws} / ${row.losses}`),
      element("td", "number", M.percent(row.score, 1)),
    ));
    return element(
      "section",
      "run-stage",
      element("h3", "run-subhead", stage.title),
      element("div", "lb-scroll", element("table", "lb-table", element("thead", "", head), element("tbody", "", ...rows))),
    );
  }

  function renderDetail(run) {
    const now = state.now;
    elements.title.textContent = run.name;
    const parts = [STATUS[run.status] || run.status, `${run.games.toLocaleString()} of ${run.total.toLocaleString()} games`];
    if (run.started_at) parts.push(`started ${M.ago(run.started_at, now)}`);
    if (run.last_game_at) parts.push(`last game ${M.ago(run.last_game_at, now)}`);
    if (run.board) parts.push(run.board);
    elements.summary.replaceChildren(badge(run.status), " ", parts.slice(1).join(" · "));
    elements.stop.hidden = !ACTIVE.has(run.status);
    elements.resume.hidden = !run.can_resume;
    elements.leaderboard.hidden = !run.leaderboard_run || run.quick;
    elements.leaderboard.href = `/leaderboard?run=${encodeURIComponent(run.leaderboard_run)}`;

    const bars = run.stages
      ? run.stages.map((stage, index) => progressBar(stage.games, stage.total, `Stage ${index + 1}`))
      : [progressBar(run.games, run.total)];
    elements.progress.replaceChildren(...bars);

    const settings = [["engines", run.entrants.join(", ") || M.NOTHING]];
    for (const [key, value] of Object.entries(run.settings || {})) {
      if (value !== null) settings.push([key.replaceAll("_", " "), String(value)]);
    }
    elements.settings.replaceChildren(...settings.flatMap(([label, value]) => [element("dt", "", label), element("dd", "", value)]));

    elements.standings.replaceChildren(...(run.standings.length
      ? run.standings.map(standingsTable)
      : [element("p", "lb-note", "No games finished yet.")]));

    elements.recent.replaceChildren(...run.recent.map((game) => {
      const result = game.winner === null ? "½ – ½" : game.winner === game.first ? "1 – 0" : "0 – 1";
      const cells = [
        element("td", game.winner === game.first ? "winner" : "", game.first),
        element("td", game.winner === game.second ? "winner" : "", game.second),
        element("td", "result", result),
        element("td", "", M.reason(game.reason)),
        element("td", "number", String(game.turns)),
        element("td", "number", M.seconds(game.seconds)),
        element("td", "", game.finished_at ? M.ago(game.finished_at, now) : M.NOTHING),
      ];
      if (run.stages) cells.unshift(element("td", "number", String(game.stage)));
      const row = element("tr", "", ...cells);
      if (game.error) row.title = game.error;
      return row;
    }));

    elements.reportBox.hidden = !run.report;
    elements.report.textContent = run.report || "";
    elements.outputBox.hidden = !run.output;
    const atEnd = elements.output.scrollHeight - elements.output.scrollTop - elements.output.clientHeight < 30;
    elements.output.textContent = run.output || "";
    if (atEnd) elements.output.scrollTop = elements.output.scrollHeight;
    // Show what went wrong straight away.
    if (run.status === "failed" && run.output) elements.outputBox.open = true;
  }

  // -------------------------------------------------------------- actions

  async function stopRun(run) {
    const keep = kind === "experiment" ? "It keeps the games played so far and can be resumed." : "It keeps the games played so far.";
    if (!window.confirm(`Stop ${run.name}? Games under way are abandoned. ${keep}`)) return;
    try {
      await request(`${runPath(run.id)}/stop`, {});
      showNotice(`Stopping ${run.name}…`, true);
    } catch (error) {
      showNotice(error.message);
    }
    refresh();
  }

  async function resumeRun(run) {
    try {
      await request(`${runPath(run.id)}/resume`, {});
      showNotice(`Resumed ${run.name}.`, true);
    } catch (error) {
      showNotice(error.message);
    }
    refresh();
  }

  function select(id) {
    state.selected = id;
    window.history.pushState({}, "", pagePath(id));
    refresh();
    window.scrollTo({ top: 0 });
  }

  // -------------------------------------------------------------- updates

  async function refresh() {
    window.clearTimeout(state.timer);
    let active = false;
    try {
      if (state.selected) {
        const run = await request(runPath(state.selected));
        state.now = run.now;
        renderDetail(run);
        active = ACTIVE.has(run.status);
      } else {
        const data = await request(runPath());
        state.runs = data.runs;
        state.now = data.now;
        renderList();
        active = data.runs.some((run) => ACTIVE.has(run.status));
      }
      elements.detail.hidden = !state.selected;
      elements.overview.hidden = Boolean(state.selected);
      if (elements.notice.textContent.startsWith("Cannot reach")) showNotice("");
    } catch (error) {
      showNotice(error.message);
      if (error.status === 404 && state.selected) {
        state.selected = null;
        window.history.replaceState({}, "", pagePath(null));
      }
    }
    // Quicker while something is going on.
    state.timer = window.setTimeout(() => {
      if (document.hidden) state.timer = window.setTimeout(refresh, 1000);
      else refresh();
    }, active ? 2000 : 10000);
  }

  async function init() {
    elements.stop.addEventListener("click", () => stopRun({ id: state.selected, name: elements.title.textContent }));
    elements.resume.addEventListener("click", () => resumeRun({ id: state.selected, name: elements.title.textContent }));
    window.addEventListener("popstate", () => {
      state.selected = new URL(window.location.href).searchParams.get("run");
      refresh();
    });
    try {
      const data = await request(runPath());
      state.options = data.options;
      await setUpForm();
    } catch (error) {
      showNotice(`Could not load the form: ${error.message}`);
    }
    refresh();
  }

  init();
})();
