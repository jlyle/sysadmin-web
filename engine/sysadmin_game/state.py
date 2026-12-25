"""Game state: virtual filesystem, services, fuel, trust, story flags and the day cycle.

Output lines everywhere are either a plain str or a (text, style) tuple, where style is
one of: dim, sys, hi, warn, err, char.
"""

import copy
import datetime
import hashlib
import json
import os
import random
from importlib import resources

FUEL_PER_KWH = 0.3
GENSET_CAPACITY_KW = 10.0
TEMP_LIMIT = 35.0
HOME = "/root"
NOTES_PATH = "/root/notes"
BINARY_MARK = "@@BINARY@@"
BLACKOUT_DATE = datetime.date(2026, 11, 20)
ACT1_DAYS = 10
ACT2_DAYS = 22
ACT3_DAYS = 30
GRID_KW = 40.0  # after a day 30 'restore', the vault runs on grid power
ENDING_ORDER = ["uptime", "root_cause", "air_gap", "graceful_shutdown"]
NEVER = {"type": "never"}  # a check that is never true: a service locked for the day


def _deep_merge(base, extra):
    """Merge dict `extra` into dict `base` in place. Lists and values are replaced."""
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)


def _data_dir():
    return resources.files("sysadmin_game").joinpath("data")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _read_data(name):
    return json.loads(_data_dir().joinpath(name).read_text(encoding="utf-8"))


def default_save_path():
    root = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(root, "sysadmin", "save.json")


def txt(line):
    return line[0] if isinstance(line, tuple) else str(line)


def _join(v):
    if isinstance(v, list):
        return "\n".join(str(x) for x in v)
    return str(v)


class GameState:
    def __init__(self, save_path=None):
        self.save_path = save_path or default_save_path()
        self.raw_base = _read_data("base.json")
        self.pools = _read_data("story.json")
        self.base = {}
        self.day_data = {}
        self.story = {}
        self.schedule = []
        self.day = 1
        self.fuel = 0.0
        self.cwd = HOME
        self.services = {}
        self.files = {}
        self.dirs = []
        self.processes = []
        self.killed = []
        self.blockers = {}
        self.journal = {}
        self.flags = {}
        self.trust = {}
        self.mail = []
        self.notes = []
        self.incident_solved = False
        self.act_complete = False
        self.game_over = False
        self.theme = "green"
        self.modes = {}       # path -> octal permission string, for files that aren't 644
        self.ending = ""      # which of the four endings this game reached
        self.locked = []      # accounts locked with passwd -l
        self.firewall = {"services": ["ssh"], "ports": []}
        self.selinux = "Enforcing"
        self.decision = ""    # what you answered today, if the day asked you something
        self.hint_level = 0   # hints given for today's problem
        self.hints_used = 0   # hints given all game

    # ------------------------------------------------------------ new / load / save

    def new_game(self, seed=None):
        self.story = self._generate_story(seed)
        self.schedule = self.story["schedule"]
        self.base = self._fill(self.raw_base)
        self.day = 1
        self.fuel = float(self.base.get("start_fuel", 700))
        self.cwd = HOME
        self.services = copy.deepcopy(self.base["services"])
        self.files = {p: _join(c) for p, c in self.base["files"].items()}
        self.dirs = list(self.base.get("dirs", []))
        self.journal = copy.deepcopy(self.base.get("journal", {}))
        self.flags = {}
        self.trust = {k: 0 for k in self.base.get("characters", {})}
        self.mail = []
        self.notes = []
        self.hints_used = 0
        self.modes = {}
        self.ending = ""
        self.locked = []
        self.firewall = {"services": ["ssh"], "ports": []}
        self.selinux = "Enforcing"
        self.act_complete = False
        self.game_over = False
        self._sync_notes_file()
        self.apply_day()
        self.save()

    def last_day(self):
        return len(self.schedule)

    def _load_day_data(self):
        self.story["date"] = self._date_label(self.day)
        idx = max(0, min(self.day - 1, len(self.schedule) - 1))
        incident = self.schedule[idx]
        data = self._fill(_read_data("incidents/%s.json" % incident))
        for variant in data.pop("variants", []):
            if self.flags.get(variant.get("flag")):
                _deep_merge(data, variant.get("merge", {}))
        self.day_data = data

    def apply_day(self):
        self._load_day_data()
        d = self.day_data
        for path, content in d.get("files", {}).items():
            self.files[path] = _join(content)
        for path in d.get("remove_files", []):
            self.files.pop(path, None)
        for svc, spec in d.get("add_services", {}).items():
            self.services.setdefault(svc, copy.deepcopy(spec))
        for svc, st in d.get("set_services", {}).items():
            if svc in self.services:
                self.services[svc]["state"] = st
        self.processes = copy.deepcopy(d.get("processes", []))
        self.killed = []
        self.blockers = dict(d.get("blockers", {}))
        for svc, lines in d.get("journal", {}).items():
            self.journal.setdefault(svc, []).extend(lines)
        for m in d.get("mail", []):
            entry = dict(m)
            entry.update(day=self.day, read=False, body=_join(entry.get("body", "")))
            self.mail.append(entry)
        self.fuel += float(d.get("fuel_delivery", 0) or 0)
        for f in d.get("set_flags", []):
            self.flags[f] = True
        self.modes.update(d.get("modes", {}))
        if "firewall" in d:
            self.firewall = copy.deepcopy(d["firewall"])
        if "selinux" in d:
            self.selinux = d["selinux"]
        self.incident_solved = False
        self.hint_level = 0
        self.decision = ""

    def save(self):
        state = {k: getattr(self, k) for k in (
            "day", "fuel", "cwd", "services", "files", "dirs", "processes", "killed",
            "blockers", "journal", "flags", "trust", "mail", "notes", "incident_solved",
            "act_complete", "game_over", "theme", "story", "hint_level", "hints_used", "modes", "decision",
            "ending", "locked", "firewall", "selinux")}
        os.makedirs(os.path.dirname(self.save_path), exist_ok=True)
        tmp = self.save_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, self.save_path)

    def load(self):
        s = _read_json(self.save_path)
        if not isinstance(s, dict) or not isinstance(s.get("story"), dict):
            return False
        for k, v in s.items():
            setattr(self, k, v)
        self.killed = [int(p) for p in self.killed]
        self.schedule = self.story.get("schedule", [])
        self.base = self._fill(self.raw_base)
        self._add_act2_keys(self.story)
        self._add_act3_keys(self.story)
        seed = self.story.get("seed", "0")
        upgraded = False
        if len(self.schedule) <= ACT1_DAYS:  # a save from before Act 2 existed
            self.schedule += self._act2_schedule(seed, self._unused(self.schedule))
            upgraded = True
        if len(self.schedule) <= ACT2_DAYS:  # a save from before Act 3 existed
            self.schedule += self._act3_schedule(seed, self._unused(self.schedule))
            upgraded = True
        if len(self.schedule) <= ACT3_DAYS:  # a save from before Act 4 existed
            self.schedule += self._act4_schedule(seed, self._unused(self.schedule))
            upgraded = True
        if upgraded:
            self.story["schedule"] = self.schedule
            self.story["last_day"] = str(len(self.schedule))
            self.base = self._fill(self.raw_base)
            if self.act_complete and not self.game_over:
                self.act_complete = False
                self.day += 1
                self.apply_day()
                self.flags["upgraded_save"] = True
                return True
        self._load_day_data()
        return True

    def _unused(self, schedule):
        """Problems this story hasn't shown yet."""
        pools = (list(self.pools["optional_incidents"]) + list(self.pools.get("act2_incidents", []))
                 + list(self.pools.get("act3_incidents", [])))
        return [i for i in pools if i not in schedule]

    def delete_save(self):
        try:
            os.remove(self.save_path)
        except OSError:
            pass

    # ------------------------------------------------------------ power & heat

    def is_running(self, svc):
        return self.services.get(svc, {}).get("state") == "running"

    def kill_pid(self, pid):
        """Kill a rogue process. Its children die with it. A 'respawn' process whose parent
        is still alive comes straight back under a new pid. Returns the new pid, or None."""
        procs = {int(p["pid"]): p for p in self.live_processes()}
        if pid not in procs:
            return None
        p = procs[pid]
        parent = int(p.get("ppid", 0) or 0)
        self.killed.append(pid)
        for child in self.live_processes():
            if int(child.get("ppid", 0) or 0) == pid:
                self.killed.append(int(child["pid"]))
        if p.get("respawn") and parent in procs and parent not in self.killed:
            new = dict(p)
            new["pid"] = max(int(x["pid"]) for x in self.processes) + 7
            self.processes.append(new)
            return new["pid"]
        return None

    def live_processes(self):
        return [p for p in self.processes if int(p.get("pid", 0)) not in self.killed]

    def power_load(self):
        total = sum(float(s.get("kw", 0)) for s in self.services.values() if s.get("state") == "running")
        total += sum(float(p.get("kw", 0)) for p in self.live_processes())
        return total

    def on_grid(self):
        """After a day 30 'restore' the regional grid powers the vault: no generator limit, no diesel."""
        return self.day > ACT3_DAYS and bool(self.flags.get("final_restore"))

    def capacity(self):
        if self.on_grid():
            return GRID_KW
        if not self.is_running("genset"):
            return 0.0
        return float(self.day_data.get("capacity_kw", GENSET_CAPACITY_KW))

    def service_blocked(self, name):
        """True if something stops this service from starting today."""
        b = self.blockers.get(name)
        if not b:
            return False
        if isinstance(b, str):  # a file that must not exist (a stale lock, a full log)
            return self.is_file(b)
        return not self._check(b)

    def file_mode(self, path):
        return self.modes.get(path, "644")

    def temperature(self):
        load = self.power_load()
        return 21.0 + load * (1.2 if self.is_running("cooling") else 2.0)

    def fuel_days_left(self):
        burn = self.power_load() * 24 * FUEL_PER_KWH
        return 99.0 if burn <= 0 else self.fuel / burn

    # ------------------------------------------------------------ filesystem

    def resolve(self, p):
        if p == "":
            return self.cwd
        if p == "~" or p.startswith("~/"):
            p = HOME + p[1:]
        if not p.startswith("/"):
            p = self.cwd.rstrip("/") + "/" + p
        parts = []
        for part in p.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        return "/" + "/".join(parts)

    def is_file(self, path):
        return path in self.files

    def is_dir(self, path):
        if path == "/" or path in self.dirs:
            return True
        prefix = path + "/"
        return any(f.startswith(prefix) for f in self.files) or any(d.startswith(prefix) for d in self.dirs)

    def list_dir(self, path):
        """[(name, is_dir), ...] sorted by name."""
        prefix = "/" if path == "/" else path + "/"
        names = {}
        for f in list(self.files) + list(self.dirs):
            if f.startswith(prefix) and f != path:
                rest = f[len(prefix):]
                if "/" in rest:
                    names[rest.split("/", 1)[0]] = True
                else:
                    names.setdefault(rest, f in self.dirs)
        return sorted(names.items())

    # ------------------------------------------------------------ notes & clues

    def add_note(self, text):
        if text and text not in self.notes:
            self.notes.append(text)
            self._sync_notes_file()

    def _sync_notes_file(self):
        lines = ["# ~/notes - things worth remembering"]
        lines += ["%d. %s" % (i + 1, n) for i, n in enumerate(self.notes)]
        self.files[NOTES_PATH] = "\n".join(lines)

    def scan_for_clues(self, lines):
        out = []
        for clue in self.day_data.get("clues", []):
            flag, needle = clue.get("flag", ""), clue.get("match", "")
            if not flag or not needle or self.flags.get(flag):
                continue
            if any(needle in txt(l) for l in lines):
                self.flags[flag] = True
                note = clue.get("note", "")
                self.add_note(note)
                if note:
                    out.append(("[notes] saved: " + note, "hi"))
        return out

    # ------------------------------------------------------------ incidents

    def run_watchdogs(self):
        """Cron-style watchdogs: while their file exists, they restart a stopped service."""
        out = []
        for wd in self.day_data.get("watchdogs", []):
            svc, path = wd.get("service"), wd.get("while_file")
            if svc in self.services and path in self.files and not self.is_running(svc):
                self.services[svc]["state"] = "running"
                out.append(("CRON: %s started again by %s" % (svc, path), "warn"))
        return out

    def current_incident(self):
        return self.day_data.get("incident", {})

    def check_incident(self):
        inc = self.current_incident()
        if not inc or self.incident_solved or self.act_complete:
            return []
        if not self._check(inc.get("check", {})):
            return []
        self.incident_solved = True
        self._apply_effects(inc.get("reward", {}))
        out = ["", ("[RESOLVED] " + inc.get("title", ""), "hi")]
        out += [(t, "char") for t in inc.get("solved", [])]
        return out

    def hint(self):
        """Tess's hint system. Before you meet her, the old runbook gives the first two hints free.
        After, Tess gives one free hint a day, and each extra one costs a point of her trust."""
        met = bool(self.flags.get("met_tess"))
        inc = self.current_incident()
        if self.act_complete:
            return [("tess (radio): you made it through act 1. 'reset --yes' for a new story.", "char")]
        if not inc or self.incident_solved:
            if self.power_load() > self.capacity():
                tip = "today's problem is done. you're over %.0f kW though. 'power' shows what's on, 'systemctl stop' something." % self.capacity()
            else:
                tip = "nothing's on fire. type endday and get some sleep."
            return [(("tess (radio): " if met else "[runbook] ") + tip, "char" if met else "hi")]

        hints = self.day_data.get("hints", [])
        if not hints:
            return [("No hints for this one. Try 'status', 'mail' and 'notes'.", "dim")]
        level = self.hint_level

        if not met:
            if level >= 2:
                return [("[runbook] The runbook stops here. If only you had someone to ask.", "dim"),
                        ("[runbook] " + hints[1], "hi")]
            self.hint_level += 1
            self.hints_used += 1
            return [("[runbook] page %d: %s" % (level + 1, hints[level]), "hi")]

        out = [("tess@{}:~$ ./hint.sh".format(self.story.get("tess_place", "library").split()[0]), "dim")]
        trust = int(self.trust.get("tess", 0))
        if level >= len(hints):
            return out + [("tess (radio): that's everything i've got. it's literally the command:", "char"),
                          ("  " + hints[-1], "hi")]
        if level >= 1 and trust <= -2:
            return out + [("tess (radio): maybe try reading the logs yourself for once?", "char"),
                          ("  " + hints[0], "hi")]
        if level >= 1:
            self.trust["tess"] = trust - 1
            out.append(("tess (radio): " + ("ok, one more." if level == 1 else "fine. here's the whole thing."), "char"))
        else:
            out.append(("tess (radio): ok, here's a nudge.", "char"))
        out.append(("  " + hints[level], "hi"))
        if level >= 1:
            out.append(("(Tess's trust -1. Today's first hint is free; the rest cost.)", "dim"))
        elif len(hints) > 1:
            out.append(("(Type 'hint' again for more. Extra hints cost a little of Tess's trust.)", "dim"))
        self.hint_level += 1
        self.hints_used += 1
        return out

    def decide(self, answer):
        """Answer today's question ('reply <option>'). Returns lines to print."""
        d = self.day_data.get("decision")
        if not d:
            return [("Nobody is waiting on an answer from you right now.", "dim")]
        options = d.get("options", {})
        if self.decision:
            return [("You already answered: %s. No taking it back." % self.decision, "dim")]
        if answer not in options:
            out = [(d.get("prompt", "Your answer?"), "warn")]
            out += [("  reply %-8s %s" % (k, v.get("label", "")), "") for k, v in options.items()]
            return out
        opt = options[answer]
        missing = [r.get("why", "something isn't ready") for r in opt.get("requires", [])
                   if not self._check(r.get("check", {}))]
        if missing:
            return [("You can't do that yet:", "err")] + [("  - " + m, "warn") for m in missing]
        self.decision = answer
        self._apply_effects(opt)
        return [("", "")] + [(t, "char") for t in opt.get("text", [])]

    def _check(self, c):
        kind = c.get("type")
        if kind == "service_running":
            return self.is_running(c.get("service", ""))
        if kind == "file_removed":
            return c.get("path") not in self.files
        if kind == "process_killed":
            return int(c.get("pid", -1)) in self.killed
        if kind == "flag":
            return bool(self.flags.get(c.get("flag", "")))
        if kind == "all":
            return all(self._check(x) for x in c.get("checks", []))
        if kind == "any":
            return any(self._check(x) for x in c.get("checks", []))
        if kind == "not":
            return not self._check(c.get("check", {}))
        if kind == "file_exists":
            return c.get("path") in self.files
        if kind == "file_contains":
            return c.get("text", "") in self.files.get(c.get("path"), "")
        if kind == "file_mode":
            return c.get("path") in self.files and self.file_mode(c["path"]) == c.get("mode")
        if kind == "processes_killed":  # every rogue process today is gone
            return bool(self.processes) and not self.live_processes()
        if kind == "users_locked":
            return all(u in self.locked for u in c.get("users", []))
        if kind == "ports_closed":
            return not any(p in self.firewall.get("ports", []) for p in c.get("ports", []))
        if kind == "selinux":
            return self.selinux == c.get("mode", "Enforcing")
        if kind == "never":
            return False
        if kind == "decided":
            return bool(self.decision)
        return False

    def _apply_effects(self, e):
        for who, delta in e.get("trust", {}).items():
            self.trust[who] = int(self.trust.get(who, 0)) + int(delta)
        self.fuel = max(0.0, self.fuel + float(e.get("fuel", 0)))
        for f in e.get("flags", []):
            self.flags[f] = True
        for k, v in e.get("set", {}).items():
            self.flags[k] = v
        for path, content in e.get("files", {}).items():
            self.files[path] = _join(content)
        for path in e.get("remove_files", []):
            self.files.pop(path, None)
        for svc, st in e.get("set_services", {}).items():
            if svc in self.services:
                self.services[svc]["state"] = st
        for svc, check in e.get("blockers", {}).items():
            self.blockers[svc] = NEVER if check == "locked" else check
        for svc, lines in e.get("journal", {}).items():
            self.journal.setdefault(svc, []).extend(lines)
        if "note" in e:
            self.add_note(e["note"])

    # ------------------------------------------------------------ day cycle

    def unread_count(self):
        return sum(1 for m in self.mail if not m.get("read"))

    def day_intro(self, fresh=True):
        out = ["", ("=== DAY %d: %s ===" % (self.day, self.day_data.get("title", "").upper()), "sys")]
        if fresh:
            out += self.day_data.get("intro", [])
        inc = self.current_incident()
        if inc and not self.incident_solved:
            out.append(("Objective: " + inc.get("title", ""), "warn"))
            if self.day == 1:
                out.append(("Stuck? Type 'hint'.", "dim"))
        n = self.unread_count()
        if n:
            out.append(("You have %d unread message%s. Type 'mail'." % (n, "" if n == 1 else "s"), "warn"))
        return out

    def end_day(self):
        if self.act_complete:
            return [("The story is over (%s ending). Type 'reset --yes' for a new story."
                     % self.ending.replace("_", " ").title(), "warn")]
        if not self.is_running("genset") and not self.on_grid():
            return [("You're running on UPS. Nothing survives the night like that. Start the generator first.", "err")]
        load, cap = self.power_load(), self.capacity()
        if load > cap:
            return [("Load is %.1f kW and the generator trips above %.1f kW. Shed load first (systemctl stop, kill)."
                     % (load, cap), "err")]
        if self.day_data.get("decision") and not self.decision:
            return [("Someone is waiting on an answer from you. Check 'mail', then 'reply'.", "err")]

        out = ["", ("=== NIGHT %d ===" % self.day, "sys")]

        inc = self.current_incident()
        if inc and not self.incident_solved:
            failed = inc.get("failed", {})
            out.append(("[FAILED] " + inc.get("title", ""), "err"))
            out += [(t, "warn") for t in failed.get("text", [])]
            self._apply_effects(failed)

        temp = self.temperature()
        if temp > TEMP_LIMIT:
            victim = self._hottest_service()
            if victim:
                self.services[victim]["state"] = "failed"
                self.journal.setdefault(victim, []).append(
                    "kernel: thermal shutdown: %s halted at %d C" % (victim, temp))
                out.append(("The vault hit %d C overnight. %s crashed from the heat." % (temp, victim), "warn"))

        for key, ch in self.base.get("characters", {}).items():
            req = ch.get("requires_flag", "")
            if req and not self.flags.get(req):
                continue
            missing = [s for s in ch.get("wants", []) if not self.is_running(s)]
            if missing:
                self.trust[key] = int(self.trust.get(key, 0)) - 1
                out.append(("%s: %s" % (ch["name"], ch.get("unhappy", "%s was down.") % ", ".join(missing)), "char"))

        burn = 0.0 if self.on_grid() else self.power_load() * 24 * FUEL_PER_KWH
        self.fuel = max(0.0, self.fuel - burn)
        if self.on_grid():
            out.append(("Grid power all night. The generator sleeps. %d L of diesel in reserve." % self.fuel, "dim"))
        else:
            out.append(("The generator burned %d L of diesel. %d L left." % (burn, self.fuel), "dim"))
        if self.fuel <= 0:
            self.game_over = True
            out.append("")
            out += [(t, "warn") for t in self.base.get("ending_out_of_fuel", [])]
            self.save()
            return out

        self.day += 1
        if self.day == ACT3_DAYS + 1 and not self.ending:
            self.ending = self.pick_ending()
            out.append("")
            out += [(t, "sys") for t in self.base.get("endings", {}).get(self.ending, [])]
            out.append("")
            out.append(("You reached ending %d of 4: %s." % (ENDING_ORDER.index(self.ending) + 1,
                                                             self.ending.replace("_", " ").title()), "hi"))
        if self.day > self.last_day():
            self.day = self.last_day()
            self.act_complete = True
            out.append("")
            out += [(t, "sys") for t in self.base.get("epilogues", {}).get(self.ending, [])]
            out += [(t, "sys") for t in self.base.get("epilogue_" + (self.flags.get("handoff") or "retire"), [])]
            out.append("")
            out.append(("THE END. Ending: %s." % self.ending.replace("_", " ").title(), "hi"))
            out += self.trust_report()
            out.append(("Days: %d. Fuel left: %d L. Hints used: %d."
                        % (self.last_day(), self.fuel, self.hints_used), "dim"))
            out.append(("Every new story is different, and other choices lead to other endings. "
                        "'reset --yes' to play again.", "dim"))
            self.save()
            return out
        for boundary, key in ((ACT1_DAYS + 1, "act1_end"), (ACT2_DAYS + 1, "act2_end"), (ACT3_DAYS + 1, "act3_end")):
            if self.day == boundary:
                out.append("")
                out += [(t, "sys") for t in self.base.get(key, [])]
                out += self.trust_report()
        self.apply_day()
        self.save()
        out += self.day_intro(True)
        return out

    def trust_report(self):
        out = []
        for key, ch in self.base.get("characters", {}).items():
            req = ch.get("requires_flag", "")
            if req and not self.flags.get(req):
                continue
            t = int(self.trust.get(key, 0))
            bar = ""
            for i in range(-3, 4):
                if i == 0:
                    bar += "|"
                elif (i < 0 and t <= i) or (i > 0 and t >= i):
                    bar += "#"
                else:
                    bar += "."
            out.append(("%-14s [%s] %+d  %s" % (ch["name"], bar, t, ch.get("role", "")), "char"))
        return out

    def _hottest_service(self):
        running = [(float(s.get("kw", 0)), n) for n, s in self.services.items()
                   if s.get("state") == "running" and n not in ("genset", "cooling", "sshd")]
        return max(running)[1] if running else ""

    # ------------------------------------------------------------ random stories

    def _generate_story(self, seed=None):
        """Roll a new story from data/story.json. The same seed gives the same story."""
        if seed is None:
            seed = random.SystemRandom().randint(10000, 99999)
        rng = random.Random(seed)
        p = self.pools
        s = {"seed": str(seed)}
        s["town"] = rng.choice(p["towns"])
        vendor = rng.choice(p["vendors"])
        s["vendor"] = vendor
        s["vendor_slug"] = vendor.lower().replace(" ", "")
        s["binary"] = rng.choice(p["binaries"])
        s["rogue_user"] = rng.choice(p["rogue_users"])

        c = rng.choice(p["culprits"])
        s.update(culprit_name=c["name"], culprit_user=c["user"], culprit_sig=c["sig"],
                 culprit_title=c["title"], culprit_plan=c["plan"])

        entity = rng.choice(p["entities"])
        msg = rng.choice(p["entity_messages"])
        s.update(entity=entity, entity_cap=entity.capitalize(),
                 entity_lines=msg["lines"] + ["  -" + entity[0].upper()],
                 entity_key=msg["key"], entity_summary=msg["summary"])

        hour, minute = rng.randint(1, 3), rng.randint(0, 59)
        s.update(blackout_time="%02d:%02d" % (hour, minute), cron_hour=str(hour), cron_min=str(minute))

        place = rng.choice(p["attack_places"])
        s.update(attack_place=place["place"], attack_subnet=place["subnet"],
                 attack_ip="%s.%d" % (place["subnet"], rng.randint(10, 250)))
        s["tess_place"] = rng.choice([x["place"] for x in p["attack_places"] if x["place"] != place["place"]])

        s["fuel_source"] = rng.choice(p["fuel_sources"])
        s["fuel_amount"] = str(rng.randint(15, 25) * 10)

        med = rng.choice(p["meds"])
        s.update(med_item=med["item"], med_label=med["label"], med_unit=med["unit"],
                 med_need=med["need"], med_qty=str(rng.randint(12, 48)))

        s["runaway_pid"] = str(rng.randint(3000, 8999))
        s["runaway_kw"] = rng.choice(["2.5", "3.0", "3.5"])

        optional = list(p["optional_incidents"])
        rng.shuffle(optional)
        middle = optional[: int(p.get("optional_count", 6))]
        for req in p.get("required_middle", []):
            middle.insert(rng.randint(0, len(middle)), req)
        if "visitor" in middle:
            for later in p.get("after_visitor", []):
                if later in middle:
                    li, vi = middle.index(later), middle.index("visitor")
                    if li < vi:
                        middle[li], middle[vi] = middle[vi], middle[li]
        act1 = ["genset"] + middle + ["cron", "entity"]
        leftovers = [i for i in p["optional_incidents"] if i not in act1]
        act2 = self._act2_schedule(str(seed), leftovers)
        act3 = self._act3_schedule(str(seed), self._unused(act1 + act2))
        s["schedule"] = act1 + act2 + act3 + self._act4_schedule(str(seed), self._unused(act1 + act2 + act3))
        self._add_act2_keys(s)
        self._add_act3_keys(s)
        s["last_day"] = str(len(s["schedule"]))
        return s

    @staticmethod
    def _add_act2_keys(s):
        """Story values Act 2 needs. Also fills them into saves made before Act 2 existed."""
        rng = random.Random("%s-act2-keys" % s.get("seed", "0"))
        s.setdefault("culprit_name_first", s.get("culprit_name", "").split(" ")[0])
        s.setdefault("entity_initial", s.get("entity", "?")[:1].upper())
        s.setdefault("entity_upper", s.get("entity", "").upper())
        s.setdefault("attack_place_slug", s.get("attack_place", "").replace(" ", "-"))
        base = rng.randint(2000, 2900)
        for i in range(1, 7):
            s.setdefault("swarm_pid%d" % i, str(base + i * 3))
        s.setdefault("intruder_pid1", str(rng.randint(9100, 9150)))
        s.setdefault("intruder_pid2", str(rng.randint(9200, 9900)))

    def pick_ending(self):
        """Which of the four endings the day 30 choice, the field kit and trust add up to."""
        f = self.flags
        if f.get("final_shutdown"):
            return "graceful_shutdown"
        if f.get("final_airgap"):
            return "air_gap"
        # Reconnected. Whether it's a clean win depends on the people you let down.
        grudge = min(int(self.trust.get("lou", 0)), int(self.trust.get("sethi", 0)))
        if f.get("exposed_culprit") and grudge > -4:
            return "uptime"
        return "root_cause"

    @staticmethod
    def _add_act3_keys(s):
        """Story values Act 3 needs (also filled into older saves)."""
        rng = random.Random("%s-act3-keys" % s.get("seed", "0"))
        if "abort_token" not in s:
            def token():
                return "-".join("%04X" % rng.randint(0, 0xFFFF) for _ in range(4))
            real, decoy = token(), token()
            s["abort_token"] = real
            s["abort_token_sha"] = hashlib.sha256(real.encode()).hexdigest()
            s["token_a"], s["token_b"] = (real, decoy) if rng.random() < 0.5 else (decoy, real)
            s["decoy_token"] = decoy
        s.setdefault("real_token_file", "token-a.txt" if s["token_a"] == s["abort_token"] else "token-b.txt")
        s.setdefault("respawn_parent", str(rng.randint(4100, 4400)))
        s.setdefault("respawn_child", str(rng.randint(4500, 4900)))
        s.setdefault("entity_pid", str(rng.randint(1300, 1399)))

    def _act4_schedule(self, seed, leftovers):
        """Days 31-36: hardening the vault after the ending, with one unused problem in the middle."""
        rng = random.Random("%s-act4" % seed)
        pool = list(leftovers) or ["respawn"]
        rng.shuffle(pool)
        picks = iter(pool[:1])
        return [next(picks) if slot == "*" else slot for slot in self.pools["act4_layout"]]

    def _act3_schedule(self, seed, leftovers):
        """Days 23-30: the endgame, with three problems drawn between the story days."""
        rng = random.Random("%s-act3" % seed)
        pool = list(dict.fromkeys(list(self.pools["act3_incidents"]) + list(leftovers)))
        rng.shuffle(pool)
        picks = iter(pool[:3])
        return [next(picks) if slot == "*" else slot for slot in self.pools["act3_layout"]]

    def _act2_schedule(self, seed, leftovers):
        """Days 11-22: fixed story beats with six problems drawn between them."""
        rng = random.Random("%s-act2" % seed)
        pool = list(dict.fromkeys(list(self.pools["act2_incidents"]) + list(leftovers)))
        rng.shuffle(pool)
        picks = iter(pool[:6])
        return [next(picks) if slot == "*" else slot for slot in self.pools["act2_layout"]]

    @staticmethod
    def _date_label(n):
        d = BLACKOUT_DATE + datetime.timedelta(days=n - 1)
        return "%s %2d" % (d.strftime("%b"), d.day)

    def _fill(self, v):
        """Replace {{key}} with this game's story values. Exactly "{{key}}" becomes the raw value."""
        if isinstance(v, str):
            if v.startswith("{{") and v.endswith("}}") and v.count("{{") == 1 and v[2:-2] in self.story:
                return copy.deepcopy(self.story[v[2:-2]])
            if "{{" not in v:
                return v
            for key, val in self.story.items():
                if isinstance(val, str):
                    v = v.replace("{{" + key + "}}", val)
            return v
        if isinstance(v, list):
            return [self._fill(x) for x in v]
        if isinstance(v, dict):
            return {self._fill(k): self._fill(x) for k, x in v.items()}
        return v
