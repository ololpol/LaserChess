"use strict";

/* Names, formatting and ordering for the leaderboard. Nothing here touches the page. */
const LeaderboardModel = (() => {
  const REASONS = {
    "royal-captured": "King captured",
    "mutual-destruction": "Both kings destroyed",
    repetition: "Repetition",
    "move-limit": "No capture limit",
    "insufficient-material": "Insufficient material",
    "tile-win": "Won on a tile",
    "engine-error": "Engine error",
    "max-turns": "Turn limit",
    "no-actions": "No legal move",
  };
  const SOURCES = { web: "Web games", tournament: "Tournaments", api: "API" };
  const NOTHING = "–";

  // Key order does not matter: the server may list parameters in another order than the defaults.
  function stable(value) {
    return JSON.stringify(value, (key, item) =>
      item && typeof item === "object" && !Array.isArray(item)
        ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1)))
        : item);
  }

  const same = (a, b) => stable(a) === stable(b);

  function show(value) {
    if (value !== null && typeof value === "object") return JSON.stringify(value);
    return String(value);
  }

  /** Parameters that differ from the evaluator's current defaults. */
  function changedParameters(row, data) {
    const params = row.options.evaluator_params;
    if (!params || typeof params !== "object") return [];
    const known = data.evaluator_defaults;
    const defaults = Object.hasOwn(known, row.options.evaluator) ? known[row.options.evaluator] : null;
    return Object.entries(params).filter(([key, value]) => !defaults || !same(defaults[key], value));
  }

  /** The settings worth showing beside an engine's name. */
  function settings(row, data) {
    const { options } = row;
    const defaults = Object.hasOwn(data.defaults, row.engine) ? data.defaults[row.engine] : {};
    const parts = [];
    for (const [key, value] of Object.entries(options)) {
      if (key === "evaluator" || key === "evaluator_params") continue;
      if (key === "depth") parts.push(`depth ${show(value)}`);
      else if (key === "time_limit") parts.push(`${show(value)} s`);
      else if (!same(defaults[key], value)) parts.push(`${key} ${show(value)}`);
    }
    for (const [key, value] of changedParameters(row, data)) parts.push(`${key} ${show(value)}`);
    return parts;
  }

  /** A Map from id to {title, detail} for every engine, where no two read the same. */
  function names(data) {
    const result = new Map();
    const seen = new Map();
    for (const row of data.engines) {
      if (row.account) {
        result.set(row.id, { title: row.account, detail: "player" });
        continue;
      }
      const evaluator = row.options.evaluator;
      const kind = evaluator ? `${row.engine} · ${evaluator}` : row.engine;
      const parts = settings(row, data);
      const title = row.name || row.label || kind;
      if (title !== kind) parts.unshift(kind);
      const name = { title, detail: parts.join(" · ") };
      result.set(row.id, name);
      const key = JSON.stringify(name);
      seen.set(key, [...(seen.get(key) || []), row]);
    }
    // The same settings with different code: tell them apart by the code's fingerprint.
    for (const rows of seen.values()) {
      if (rows.length < 2) continue;
      for (const row of rows) {
        const name = result.get(row.id);
        const code = `code ${row.version || row.id.slice(0, 8)}`;
        name.detail = name.detail ? `${name.detail} · ${code}` : code;
      }
    }
    return result;
  }

  function percent(value, digits = 0) {
    return value === null || value === undefined ? NOTHING : `${(value * 100).toFixed(digits)}%`;
  }

  function count(value) {
    if (value === null || value === undefined) return NOTHING;
    if (value >= 1e6) return `${(value / 1e6).toFixed(1)}M`;
    if (value >= 1e4) return `${(value / 1e3).toFixed(0)}K`;
    if (value >= 1e3) return `${(value / 1e3).toFixed(1)}K`;
    return String(Math.round(value));
  }

  function seconds(value) {
    if (value === null || value === undefined) return NOTHING;
    if (value < 0.001) return "<1 ms";
    if (value < 1) return `${Math.round(value * 1000)} ms`;
    return `${value.toFixed(2)} s`;
  }

  function decimal(value) {
    return value === null || value === undefined ? NOTHING : value.toFixed(1);
  }

  function ago(then, now) {
    const elapsed = Math.max(0, now - then);
    if (elapsed < 60) return "just now";
    if (elapsed < 3600) return `${Math.floor(elapsed / 60)} min ago`;
    if (elapsed < 86400) return `${Math.floor(elapsed / 3600)} h ago`;
    return `${Math.floor(elapsed / 86400)} d ago`;
  }

  function reason(value) {
    return Object.hasOwn(REASONS, value) ? REASONS[value] : value;
  }

  function source(value) {
    return Object.hasOwn(SOURCES, value) ? SOURCES[value] : value;
  }

  function scoreOf(wins, draws, losses) {
    const games = wins + draws + losses;
    return games ? (wins + draws / 2) / games : null;
  }

  /** Which of five steps from losing (-2) through even (0) to winning (2) a score is. */
  function band(score) {
    if (score < 0.35) return -2;
    if (score < 0.45) return -1;
    if (score <= 0.55) return 0;
    if (score <= 0.65) return 1;
    return 2;
  }

  /** Engines without a value in the sorted column always go last. */
  function sorted(rows, key, descending, titles) {
    const value = (row) => {
      if (key === "name") return titles.get(row.id).title.toLowerCase();
      if (key === "games") return row.games || null;
      if (key === "wins") return row.games ? row.wins / row.games : null;
      return row[key] ?? null;
    };
    return rows
      .map((row, index) => ({ row, index, value: value(row) }))
      .sort((a, b) => {
        if (a.value === null || b.value === null) return (a.value === null) - (b.value === null) || a.index - b.index;
        if (a.value === b.value) return a.index - b.index;
        return (a.value < b.value ? -1 : 1) * (descending ? -1 : 1);
      })
      .map((entry) => entry.row);
  }

  return { NOTHING, names, changedParameters, show, percent, count, seconds, decimal, ago, reason, source, scoreOf, band, sorted };
})();
