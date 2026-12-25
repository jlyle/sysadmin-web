// Sysadmin at the End of the World - web version.
// The game engine is the Python one from the Linux version, running in the browser with Pyodide.
"use strict";

const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/";
const SAVE_KEY = "sysadmin.save";
const SETTINGS_KEY = "sysadmin.settings";
const LOGO = [
	" ____  _  _  ____   __   ____   _  _  __  __ _ ",
	"/ ___)( \\/ )/ ___) / _\\ (    \\ ( \\/ )(  )(  ( \\ ",
	"\\___ \\ )  / \\___ \\/    \\ ) D ( / \\/ \\ )( /    /",
	"(____/(__/  (____/\\_/\\_/(____/ \\_)(_/(__)\\_)__)",
];

const $ = (id) => document.getElementById(id);
const titleEl = $("title"), termEl = $("term"), outEl = $("out"), lineEl = $("line");
const promptEl = $("prompt"), cmdEl = $("cmd"), statusEl = $("status");

let backend = null;
let settings = loadSettings();
let history = [], histPos = 0, draft = "";
let busy = false, lastTab = null, skipTyping = false;

// ------------------------------------------------------------------ backend

async function pyodideBackend() {
	status("Loading Python… (the first visit downloads about 10 MB)");
	const py = await loadPyodide({ indexURL: PYODIDE_URL });
	status("Loading the story…");
	const zip = await (await fetch("engine.zip", { cache: "no-cache" })).arrayBuffer();
	py.unpackArchive(zip, "zip", { extractDir: "/" });
	py.runPython("import sys; sys.path[:0] = ['/web', '/engine']");
	const api = py.pyimport("bridge").api;
	return { call: async (name, args) => JSON.parse(api(name, JSON.stringify(args || {}))) };
}

// The tests run the same bridge.py in normal Python behind a small HTTP server.
function httpBackend(url) {
	return {
		call: async (name, args) => {
			const r = await fetch(url, { method: "POST", body: JSON.stringify({ name, args: args || {} }) });
			return r.json();
		},
	};
}

async function call(name, args) {
	const res = await backend.call(name, args);
	if (res && res.error) {
		console.error(res.trace || res.error);
		throw new Error(res.error);
	}
	return res;
}

async function syncSave() {
	try {
		const { save } = await call("export_save");
		if (save) localStorage.setItem(SAVE_KEY, save);
		else localStorage.removeItem(SAVE_KEY);
	} catch (e) {
		console.warn("couldn't store the save", e);
	}
}

// ------------------------------------------------------------------ settings

function loadSettings() {
	const s = { theme: "green", text: "typewriter" };
	try { Object.assign(s, JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}")); } catch (e) { /* defaults */ }
	return s;
}

function saveSettings() {
	try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings)); } catch (e) { /* private mode */ }
	applyTheme(settings.theme);
	document.querySelectorAll("[data-setting] button").forEach((b) => {
		b.classList.toggle("on", settings[b.parentElement.dataset.setting] === b.dataset.value);
	});
}

function applyTheme(theme) {
	document.body.className = "theme-" + (["green", "amber", "plain"].includes(theme) ? theme : "green");
}

// ------------------------------------------------------------------ title screen

function status(text) { statusEl.textContent = text || ""; }

function showPanel(name) {
	document.querySelectorAll("#title .panel").forEach((p) => { p.hidden = p.id !== "panel-" + name; });
	const first = $("panel-" + name).querySelector("input, button:not([hidden])");
	if (first) first.focus();
}

async function showTitle() {
	termEl.hidden = true;
	titleEl.hidden = false;
	const { save, version } = await call("info");
	$("version").textContent = "Version " + version + ".";
	$("save-info").textContent = save ? "Saved game: " + save : "";
	document.querySelector('[data-go="continue"]').hidden = !save;
	titleEl.dataset.hasSave = save ? "1" : "";
	status("");
	showPanel("main");
}

async function onTitleAction(go) {
	switch (go) {
	case "continue": return startGame("continue");
	case "new": return titleEl.dataset.hasSave ? showPanel("confirm") : startGame("new");
	case "new-yes": return startGame("new");
	case "replay": return showPanel("replay");
	case "settings": saveSettings(); return showPanel("settings");
	case "keys": return showPanel("keys");
	case "back": return showPanel("main");
	}
}

function fillKeys(keys, quick) {
	const fill = (table, rows) => {
		table.replaceChildren(...rows.map(([k, what]) => {
			const tr = document.createElement("tr");
			tr.append(Object.assign(document.createElement("td"), { textContent: k }),
				Object.assign(document.createElement("td"), { textContent: what }));
			return tr;
		}));
	};
	fill($("keys-table"), keys);
	fill($("quick-table"), quick);
}

// ------------------------------------------------------------------ terminal output

function columns() {
	let m = $("measure");
	if (!m) {
		m = Object.assign(document.createElement("span"), { id: "measure", textContent: "M".repeat(20) });
		termEl.append(m);
	}
	const w = m.getBoundingClientRect().width / 20 || 9.6;
	const avail = outEl.clientWidth || window.innerWidth - 24;
	return Math.max(30, Math.min(140, Math.floor(avail / w) - 1));
}

function lineDiv(text, style) {
	const div = document.createElement("div");
	if (style) div.className = "s-" + style;
	div.textContent = text;
	return div;
}

function scrollDown() { termEl.scrollTop = termEl.scrollHeight; }

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function print(lines, typewriter) {
	const typing = typewriter && settings.text !== "instant";
	for (const [text, style] of lines) {
		if (!typing || skipTyping || !text || !(style === "" || style === "sys")) {
			outEl.append(lineDiv(text, style));
			continue;
		}
		const div = lineDiv("", style);
		outEl.append(div);
		let shown = 0;
		const start = performance.now();
		while (shown < text.length && !skipTyping) {
			await sleep(16);
			shown = Math.min(text.length, Math.max(shown + 1, Math.floor((performance.now() - start) / 8)));
			div.textContent = text.slice(0, shown);
			scrollDown();
		}
		div.textContent = text;
	}
	scrollDown();
}

function setPrompt(parts) {
	promptEl.replaceChildren(...parts.map(([text, style]) => {
		const s = document.createElement("span");
		if (style) s.className = "s-" + style;
		s.textContent = text;
		return s;
	}));
}

function echoCommand(text) {
	const div = document.createElement("div");
	div.append(...[...promptEl.childNodes].map((n) => n.cloneNode(true)),
		Object.assign(document.createElement("span"), { className: "s-cmd", textContent: text }));
	outEl.append(div);
}

function setBusy(on) {
	busy = on;
	lineEl.hidden = on;
	if (!on) { skipTyping = false; focusCmd(); scrollDown(); }
}

function focusCmd() {
	if (!termEl.hidden && !busy) cmdEl.focus({ preventScroll: true });
}

function applyState(res) {
	if (res.prompt) setPrompt(res.prompt);
	if (res.theme && res.theme !== settings.theme) { settings.theme = res.theme; saveSettings(); }
}

// ------------------------------------------------------------------ game

async function startGame(mode, seed) {
	titleEl.hidden = true;
	termEl.hidden = false;
	outEl.replaceChildren();
	history = [];
	setBusy(true);
	const res = await call("start", { mode, seed: seed ?? null, theme: settings.theme, width: columns() });
	applyState(res);
	await print(res.lines);
	await print(res.story, res.typewriter);
	await syncSave();
	setBusy(false);
}

async function submit() {
	const text = cmdEl.value;
	cmdEl.value = "";
	lastTab = null;
	echoCommand(text);
	if (text.trim()) {
		const h = text.trimEnd();
		if (history[history.length - 1] !== h) history.push(h);
	}
	histPos = history.length;
	if (!text.trim()) { scrollDown(); return; }
	setBusy(true);
	let res;
	try {
		res = await call("run", { line: text, width: columns() });
	} catch (e) {
		await print([["The vault hiccuped: " + e.message, "err"]]);
		setBusy(false);
		return;
	}
	if (res.clear) outEl.replaceChildren();
	applyState(res);
	await print(res.lines, res.typewriter);
	await syncSave();
	if (res.exit) {
		await sleep(600);
		setBusy(false);
		return showTitle();
	}
	setBusy(false);
}

function commonPrefix(words) {
	let p = words[0];
	for (const w of words) while (!w.startsWith(p)) p = p.slice(0, -1);
	return p;
}

async function complete() {
	const pos = cmdEl.selectionStart;
	const before = cmdEl.value.slice(0, pos), after = cmdEl.value.slice(pos);
	const { start, text, matches } = await call("complete", { line: before });
	if (!matches.length) return;
	const put = (word) => {
		cmdEl.value = before.slice(0, start) + word + after;
		const at = start + word.length;
		cmdEl.setSelectionRange(at, at);
	};
	if (matches.length === 1) { put(matches[0]); lastTab = null; return; }
	const prefix = commonPrefix(matches);
	if (prefix.length > text.length) { put(prefix); lastTab = null; return; }
	if (lastTab === before) { // second Tab: list the options, like bash
		const names = matches.map((m) => m.trimEnd());
		const w = Math.max(...names.map((n) => n.length)) + 2;
		const per = Math.max(1, Math.floor(columns() / w));
		const rows = [];
		for (let i = 0; i < names.length; i += per) {
			rows.push([names.slice(i, i + per).map((n) => n.padEnd(w)).join("").trimEnd(), ""]);
		}
		echoCommand(cmdEl.value);
		await print(rows);
		lastTab = null;
	} else {
		lastTab = before;
	}
}

function onKey(e) {
	if (busy) return;
	const k = e.key;
	if (k !== "Tab") lastTab = null;
	if (k === "Enter") { e.preventDefault(); submit(); return; }
	if (k === "Tab") { e.preventDefault(); complete(); return; }
	if (k === "?" && !cmdEl.value && !e.ctrlKey && !e.altKey && !e.metaKey) {
		e.preventDefault(); // instant keyboard menu on an empty line
		cmdEl.value = "?";
		submit();
		return;
	}
	if (k === "ArrowUp" || k === "ArrowDown") {
		e.preventDefault();
		if (histPos === history.length) draft = cmdEl.value;
		histPos = Math.max(0, Math.min(history.length, histPos + (k === "ArrowUp" ? -1 : 1)));
		cmdEl.value = histPos === history.length ? draft : history[histPos];
		const end = cmdEl.value.length;
		cmdEl.setSelectionRange(end, end);
		return;
	}
	if (k === "Escape" || (e.ctrlKey && k.toLowerCase() === "c" && cmdEl.selectionStart === cmdEl.selectionEnd
		&& window.getSelection().isCollapsed)) {
		e.preventDefault();
		echoCommand(cmdEl.value + "^C");
		cmdEl.value = "";
		histPos = history.length;
		scrollDown();
		return;
	}
	if (e.ctrlKey && k.toLowerCase() === "l") { e.preventDefault(); outEl.replaceChildren(); return; }
	if (e.ctrlKey && k.toLowerCase() === "u") { e.preventDefault(); cmdEl.value = ""; return; }
}

// ------------------------------------------------------------------ wiring

function wire() {
	$("logo").textContent = LOGO.join("\n");
	saveSettings();

	titleEl.addEventListener("click", (e) => {
		const b = e.target.closest("button");
		if (!b || b.disabled) return;
		if (b.dataset.value) {
			settings[b.parentElement.dataset.setting] = b.dataset.value;
			saveSettings();
		} else if (b.dataset.go) {
			onTitleAction(b.dataset.go);
		}
	});
	$("panel-replay").addEventListener("submit", (e) => {
		e.preventDefault();
		const n = parseInt($("seed").value, 10);
		if (Number.isNaN(n) || n < 0) { status("Type a story number, for example 48217."); return; }
		startGame("new", n);
	});
	document.addEventListener("keydown", (e) => {
		if (titleEl.hidden || e.ctrlKey || e.altKey || e.metaKey || !backend) return;
		if (e.target.tagName === "INPUT") {
			if (e.key === "Escape") showPanel("main");
			return;
		}
		if (e.key === "Escape") { showPanel("main"); return; }
		const panel = document.querySelector("#title .panel:not([hidden])");
		const b = panel && panel.querySelector('button[data-key="' + e.key.toLowerCase() + '"]:not([hidden])');
		if (b) { e.preventDefault(); b.click(); return; }
		if (["ArrowDown", "ArrowUp"].includes(e.key) && panel) { // move between buttons
			const list = [...panel.querySelectorAll("button:not([hidden])")];
			const i = list.indexOf(document.activeElement);
			const next = list[(i + (e.key === "ArrowDown" ? 1 : list.length - 1)) % list.length];
			e.preventDefault();
			next.focus();
		}
	});

	cmdEl.addEventListener("keydown", onKey);
	document.addEventListener("keydown", (e) => { if (busy && !termEl.hidden) skipTyping = true; });
	termEl.addEventListener("click", () => {
		if (busy) { skipTyping = true; return; }
		if (window.getSelection().isCollapsed) focusCmd();
	});
}

async function boot() {
	wire();
	document.querySelectorAll("#title button").forEach((b) => { b.disabled = true; });
	try {
		const testApi = window.SYSADMIN_TEST_API || (new URLSearchParams(location.search).has("local") ? "/api" : null);
		backend = testApi ? httpBackend(testApi) : await pyodideBackend();
		let stored = null;
		try { stored = localStorage.getItem(SAVE_KEY); } catch (e) { /* private mode */ }
		await call("import_save", { save: stored });
		const { keys, quick } = await call("keys");
		fillKeys(keys, quick);
	} catch (e) {
		console.error(e);
		status("Couldn't start the game: " + e.message + ". Check your connection and reload the page.");
		return;
	}
	document.querySelectorAll("#title button").forEach((b) => { b.disabled = false; });
	await showTitle();
}

boot();
