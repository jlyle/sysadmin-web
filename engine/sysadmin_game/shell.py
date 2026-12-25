"""A tiny simulated bash. Every command returns a list of output lines."""

import fnmatch
import hashlib
import re
import shlex

from .state import BINARY_MARK, NOTES_PATH, TEMP_LIMIT, txt

COMMANDS = [
    "help", "ls", "cd", "pwd", "cat", "grep", "head", "tail", "wc", "rm", "cp", "mv", "chmod", "echo", "sha256sum", "find", "sed",
    "passwd", "usermod", "firewall-cmd", "getenforce", "setenforce", "sestatus",
    "ps", "top", "kill", "pkill", "killall", "reply", "df", "systemctl", "journalctl", "crontab", "power", "status",
    "mail", "notes", "who", "whoami", "date", "uptime", "history", "clear",
    "endday", "hint", "tess", "theme", "story", "reset", "exit", "?",
]

KEYS = [
    ("Tab", "complete a command, file or service (twice lists the options)"),
    ("Up / Down", "scroll through earlier commands"),
    ("Ctrl-R", "search earlier commands as you type"),
    ("Ctrl-A / Ctrl-E", "jump to the start / end of the line"),
    ("Ctrl-W", "delete the last word"),
    ("Ctrl-U", "clear the line"),
    ("Ctrl-L", "clear the screen"),
    ("Ctrl-C", "cancel what you're typing"),
    ("Ctrl-D", "save and quit (same as exit)"),
]

QUICK = [
    ("status", "today's objective, load, fuel"),
    ("power", "what's using the generator"),
    ("mail", "messages"),
    ("notes", "clues you've found"),
    ("hint", "stuck? ask for help"),
    ("endday", "end the day"),
    ("help", "every command"),
]

HELP = [
    ("ls [-a] [-l] [dir]", "list files (-a shows hidden ones)"),
    ("cd <dir>, pwd", "move around the filesystem"),
    ("cat <file>", "print a file"),
    ("grep [-i -n -v -c -r] <text> [file]", "find lines containing text"),
    ("head / tail [-n N] <file>", "first / last lines of a file"),
    ("wc -l <file>", "count lines"),
    ("rm [-r] <path>", "delete a file"),
    ("cp / mv <from> <to>", "copy or move a file"),
    ("chmod <mode> <file>", "change permissions, e.g. chmod 644 file"),
    ("sha256sum <file>", "fingerprint a file, to check it's the one you expect"),
    ("find <dir> -name <pattern>", "search for files by name, e.g. find / -name '*.conf'"),
    ("sed -i 's/old/new/' <file>", "replace text inside a file"),
    ("passwd -l <user>, passwd -S <user>", "lock an account; show its status"),
    ("firewall-cmd --list-all", "open ports; --remove-port=N/tcp closes one"),
    ("getenforce, setenforce 1, sestatus", "SELinux mode"),
    ("cmd > file, cmd >> file", "write (or add) a command's output to a file"),
    ("ps, top", "running processes, with each one's parent (PPID); top shows power use"),
    ("kill <pid>", "stop a process"),
    ("pkill <name>", "stop every process whose command matches name"),
    ("df", "disk usage"),
    ("systemctl list|status|start|stop|restart <svc>", "manage services"),
    ("journalctl -u <svc> [-n N]", "read a service's log"),
    ("crontab -l", "show scheduled jobs"),
    ("power, status", "power budget and fuel; today's objective"),
    ("mail [n]", "read messages"),
    ("reply <answer>", "answer when someone asks you to decide"),
    ("notes", "clues you've found"),
    ("who", "the people counting on you"),
    ("history, clear", "shell stuff"),
    ("hint (or tess)", "ask for help: a nudge first, then more"),
    ("endday", "end the day and survive the night"),
    ("theme green|amber|plain", "colors"),
    ("story", "this game's story number"),
    ("reset --yes [--seed N]", "start a new story (or replay story N)"),
    ("exit", "save and go back to the title screen"),
    ("? [command]", "keyboard menu, or help for one command"),
    ("cmd | grep x", "pipes work with grep, head, tail and wc"),
]

SUBCOMMANDS = ["list", "status", "start", "stop", "restart", "enable", "disable"]


class ExitGame(Exception):
    pass


def L(text, style=""):
    return (text, style) if style else text


def err(text):
    return [L(text, "err")]


def levenshtein(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


class Shell:
    def __init__(self, gs):
        self.gs = gs
        self.history = []

    # ------------------------------------------------------------ entry point

    def run(self, line):
        """Run one command line. Returns {"lines": [...], "clear": bool}."""
        res = {"lines": [], "clear": False}
        line = line.strip()
        if not line:
            return res
        self.history.append(line)
        gs = self.gs
        if gs.game_over and not (line.startswith("reset") or line in ("exit", "quit", "logout")):
            res["lines"] = [L("The generator is silent. Type 'reset --yes' to start a new story.", "warn")]
            return res

        redirect = None
        if ">" in line:
            body, _, target = line.rpartition(">")
            append = body.endswith(">")
            body = body[:-1] if append else body
            target = target.strip()
            if not target or " " in target:
                res["lines"] = err("bash: syntax error near `>'")
                return res
            redirect, line = (target, append), body

        out, piped = [], False
        for seg in line.split("|"):
            try:
                argv = shlex.split(seg)
            except ValueError as e:
                res["lines"] = err("bash: %s" % e)
                return res
            if not argv:
                res["lines"] = err("bash: syntax error near unexpected token `|'")
                return res
            out = self.dispatch(argv, out, piped, res)
            piped = True

        if redirect:
            errors = [l for l in out if isinstance(l, tuple) and l[1] == "err"]
            kept = [txt(l) for l in out if not (isinstance(l, tuple) and l[1] == "err")]
            out = errors + self._write_file(redirect[0], kept, redirect[1])
        if line.split() and line.split()[0] not in ("hint", "tess"):  # a hint never solves anything by itself
            out += gs.scan_for_clues(out)
        out += gs.run_watchdogs()
        out += gs.check_incident()
        res["lines"] = out
        return res

    def dispatch(self, argv, stdin, piped, res):
        cmd, args = argv[0], argv[1:]
        gs = self.gs
        simple = {
            "help": self._help, "ls": self._ls, "cd": self._cd, "rm": self._rm,
            "find": self._find, "sed": self._sed, "passwd": self._passwd, "usermod": self._usermod,
            "firewall-cmd": self._firewall, "getenforce": self._getenforce, "setenforce": self._setenforce,
            "sestatus": self._sestatus,
            "cp": self._cp, "mv": self._mv, "chmod": self._chmod, "sha256sum": self._sha256sum, "pkill": self._pkill, "killall": self._pkill,
            "kill": self._kill, "systemctl": self._systemctl, "journalctl": self._journalctl,
            "crontab": self._crontab, "mail": self._mail, "theme": self._theme,
        }
        if cmd in simple:
            return simple[cmd](args)
        if cmd in ("cat", "grep", "wc"):
            return getattr(self, "_" + cmd)(args, stdin, piped)
        if cmd in ("head", "tail"):
            return self._head_tail(args, stdin, piped, cmd == "head")
        if cmd in ("hint", "tess"):
            return gs.hint()
        if cmd == "reply":
            return gs.decide(args[0].lower().strip(".,;:!?\"'") if args else "")
        if cmd == "?":
            return self._keys(args)
        if cmd == "pwd":
            return [gs.cwd]
        if cmd == "echo":
            return [" ".join(args)]
        if cmd == "ps":
            return self._ps()
        if cmd == "top":
            return self._top()
        if cmd == "df":
            return self._df()
        if cmd == "power":
            return self._power()
        if cmd == "status":
            return self._status()
        if cmd == "notes":
            return self._cat([NOTES_PATH], [], False)
        if cmd == "who":
            return [L("root     tty1    the vault", "sys"), ""] + gs.trust_report()
        if cmd == "whoami":
            return ["root"]
        if cmd == "date":
            return ["%s, day %d of the blackout. Clocks are a formality now." % (gs.story.get("date", "").strip(), gs.day)]
        if cmd == "uptime":
            return ["up %d days, load: %.1f kW, users: 1 (you)" % (gs.day, gs.power_load())]
        if cmd == "history":
            return ["%4d  %s" % (i + 1, h) for i, h in enumerate(self.history)]
        if cmd == "clear":
            res["clear"] = True
            return []
        if cmd == "endday":
            return gs.end_day()
        if cmd == "story":
            seed = gs.story.get("seed", "?")
            return [L("Story #%s in %s. Replay it with: reset --yes --seed %s" % (seed, gs.story.get("town", ""), seed), "dim")]
        if cmd == "reset":
            return self._reset(args, res)
        if cmd in ("exit", "quit", "logout"):
            raise ExitGame()
        if cmd == "sudo":
            if not args:
                return [L("You're already root. That's the problem.", "dim")]
            return self.dispatch(args, stdin, piped, res)
        if cmd == "man":
            return [L("No manual entry. The internet is down. Try 'help'.", "dim")]
        if cmd in ("ping", "ssh", "curl", "wget"):
            return err("%s: connect: Network is unreachable" % cmd)
        if cmd in ("vi", "vim", "nano", "emacs"):
            return [L("Editors are disabled to save power. (Really.)", "dim")]
        if cmd in ("shutdown", "reboot", "poweroff"):
            return [L("Not tonight. People are counting on these racks.", "warn")]
        return self._not_found(cmd)

    # ------------------------------------------------------------ commands

    def _help(self, args):
        out = [L("Commands:", "sys")]
        for usage, what in HELP:
            out.append(L("  %-44s %s" % (usage, what), ""))
        return out

    def _keys(self, args):
        if args:
            name = args[0]
            hits = [(u, w) for u, w in HELP if u.split()[0].rstrip(",") == name or (" " + name + " ") in (" " + u.replace(",", " ") + " ")]
            if not hits:
                return err("?: no help for '%s'. Type ? for the keyboard menu or help for every command." % name)
            return [L("  %-44s %s" % (u, w), "") for u, w in hits]
        out = [L("KEYBOARD", "sys")]
        out += ["  %-17s %s" % k for k in KEYS]
        out += ["", L("QUICK COMMANDS", "sys")]
        out += ["  %-17s %s" % q for q in QUICK]
        out += ["", L("? <command> explains one command, for example: ? grep", "dim")]
        return out

    def _ls(self, args):
        gs = self.gs
        flags = "".join(a[1:] for a in args if a.startswith("-"))
        show_all, long = "a" in flags, "l" in flags
        targets = [a for a in args if not a.startswith("-")] or [""]
        out = []
        for t in targets:
            path = gs.resolve(t)
            if gs.is_file(path):
                out.append(self._ls_entry(path.rsplit("/", 1)[-1], path, False, long))
                continue
            if not gs.is_dir(path):
                out.append(L("ls: cannot access '%s': No such file or directory" % t, "err"))
                continue
            if len(targets) > 1:
                out.append(L(path + ":", "sys"))
            entries = [(n, d) for n, d in gs.list_dir(path) if show_all or not n.startswith(".")]
            if long:
                for name, is_dir in entries:
                    full = ("/" if path == "/" else path + "/") + name
                    out.append(self._ls_entry(name, full, is_dir, True))
            elif entries:
                out.append("  ".join(n + "/" if d else n for n, d in entries))
        return out

    def _ls_entry(self, name, full, is_dir, long):
        if not long:
            return L(name + "/", "hi") if is_dir else name
        if is_dir:
            return L("drwxr-xr-x root root      -  %s/" % name, "hi")
        size = len(self.gs.files.get(full, ""))
        size_s = str(size) if size < 1024 else "%.1fK" % (size / 1024)
        if full == "/var/lib/clinic/logs/debug.log":
            size_s = "7.9G"
        return "%s root root %6s  %s" % (self._mode_string(self.gs.file_mode(full)), size_s, name)

    @staticmethod
    def _mode_string(mode):
        bits = ""
        for digit in mode:
            n = int(digit)
            bits += ("r" if n & 4 else "-") + ("w" if n & 2 else "-") + ("x" if n & 1 else "-")
        return "-" + bits

    def _cd(self, args):
        gs = self.gs
        target = args[0] if args else "~"
        path = gs.resolve(target)
        if gs.is_file(path):
            return err("bash: cd: %s: Not a directory" % target)
        if not gs.is_dir(path):
            return err("bash: cd: %s: No such file or directory" % target)
        gs.cwd = path
        return []

    def _read_file(self, arg, cmd):
        gs = self.gs
        path = gs.resolve(arg)
        if gs.is_dir(path) and not gs.is_file(path):
            return L("%s: %s: Is a directory" % (cmd, arg), "err")
        if not gs.is_file(path):
            return L("%s: %s: No such file or directory" % (cmd, arg), "err")
        content = gs.files[path]
        if content.startswith(BINARY_MARK):
            return L("%s: %s: binary file (try something else)" % (cmd, arg), "dim")
        return content.split("\n")

    def _cat(self, args, stdin, piped):
        if not args:
            return stdin if piped else err("cat: missing file operand")
        out = []
        for a in args:
            r = self._read_file(a, "cat")
            out += r if isinstance(r, list) else [r]
        return out

    def _grep(self, args, stdin, piped):
        gs = self.gs
        flags, rest = "", []
        for a in args:
            if a.startswith("-") and len(a) > 1 and not rest:
                flags += a[1:]
            else:
                rest.append(a)
        ignore, number, invert, count = ("i" in flags), ("n" in flags), ("v" in flags), ("c" in flags)
        recursive = "r" in flags or "R" in flags
        if not rest:
            return err("usage: grep [-i -n -v -c -r] <text> [file...]")
        pattern = rest[0]
        needle = pattern.lower() if ignore else pattern
        sources, out = [], []
        if len(rest) == 1:
            if piped:
                sources.append(("", [txt(l) for l in stdin]))
            elif recursive:
                rest.append(".")
            else:
                return err("grep: no file given (try: grep %s <file>)" % pattern)
        for arg in rest[1:]:
            path = gs.resolve(arg)
            if gs.is_dir(path) and not gs.is_file(path):
                if not recursive:
                    out.append(L("grep: %s: Is a directory" % arg, "err"))
                    continue
                prefix = "/" if path == "/" else path + "/"
                for k in sorted(gs.files):
                    if k.startswith(prefix):
                        sources.append((k, gs.files[k].split("\n")))
            elif gs.is_file(path):
                sources.append((arg, gs.files[path].split("\n")))
            else:
                out.append(L("grep: %s: No such file or directory" % arg, "err"))
        label = len(sources) > 1 or recursive
        for name, lines in sources:
            if lines and lines[0].startswith(BINARY_MARK):
                continue
            hits = 0
            for n, s in enumerate(lines, 1):
                hay = s.lower() if ignore else s
                if (needle in hay) != invert:
                    hits += 1
                    if not count:
                        pre = (name + ":" if label and name else "") + (str(n) + ":" if number else "")
                        out.append(pre + s)
            if count:
                out.append((name + ":" if label and name else "") + str(hits))
        return out

    def _head_tail(self, args, stdin, piped, head):
        cmd = "head" if head else "tail"
        n, target, i = 10, "", 0
        while i < len(args):
            a = args[i]
            if a == "-n" and i + 1 < len(args) and args[i + 1].isdigit():
                n = int(args[i + 1])
                i += 1
            elif a.startswith("-") and a[1:].isdigit():
                n = int(a[1:])
            elif a != "-f":
                target = a
            i += 1
        if not target:
            if not piped:
                return err("%s: missing file operand" % cmd)
            lines = stdin
        else:
            r = self._read_file(target, cmd)
            if not isinstance(r, list):
                return [r]
            lines = r
        return lines[:n] if head else lines[max(0, len(lines) - n):]

    def _wc(self, args, stdin, piped):
        files = [a for a in args if not a.startswith("-")]
        if not files:
            return [str(len(stdin))] if piped else err("wc: missing file operand")
        out = []
        for f in files:
            r = self._read_file(f, "wc")
            out.append("%d %s" % (len(r), f) if isinstance(r, list) else r)
        return out

    def _rm(self, args):
        gs = self.gs
        flags = "".join(a[1:] for a in args if a.startswith("-"))
        recursive = "r" in flags or "R" in flags
        targets = [a for a in args if not a.startswith("-")]
        if not targets:
            return err("rm: missing operand")
        out = []
        for t in targets:
            path = gs.resolve(t)
            if path == "/" or (path.count("/") == 1 and gs.is_dir(path)):
                out.append(L("rm: refusing to remove '%s'. Even at the end of the world, no." % t, "warn"))
            elif path == NOTES_PATH:
                out.append(L("rm: your notes are the only thing keeping you sane. Not deleting.", "warn"))
            elif gs.is_file(path):
                del gs.files[path]
            elif gs.is_dir(path):
                if not recursive:
                    out.append(L("rm: cannot remove '%s': Is a directory" % t, "err"))
                    continue
                prefix = path + "/"
                for k in [k for k in gs.files if k.startswith(prefix) and k != NOTES_PATH]:
                    del gs.files[k]
                gs.dirs = [d for d in gs.dirs if d != path and not d.startswith(prefix)]
            else:
                out.append(L("rm: cannot remove '%s': No such file or directory" % t, "err"))
        return out

    def _write_file(self, target, lines, append):
        gs = self.gs
        path = gs.resolve(target)
        parent = path.rsplit("/", 1)[0] or "/"
        if gs.is_dir(path):
            return err("bash: %s: Is a directory" % target)
        if not gs.is_dir(parent):
            return err("bash: %s: No such file or directory" % target)
        text = "\n".join(lines)
        if append and gs.files.get(path):
            text = gs.files[path] + "\n" + text
        gs.files[path] = text
        return []

    def _copy(self, args, cmd, move):
        gs = self.gs
        paths = [a for a in args if not a.startswith("-")]
        if len(paths) != 2:
            return err("usage: %s <from> <to>" % cmd)
        src, dst = gs.resolve(paths[0]), gs.resolve(paths[1])
        if not gs.is_file(src):
            what = "Is a directory (only files can be copied here)" if gs.is_dir(src) else "No such file or directory"
            return err("%s: cannot stat '%s': %s" % (cmd, paths[0], what))
        if gs.is_dir(dst):
            dst = ("/" if dst == "/" else dst + "/") + src.rsplit("/", 1)[-1]
        parent = dst.rsplit("/", 1)[0] or "/"
        if not gs.is_dir(parent):
            return err("%s: cannot create '%s': No such file or directory" % (cmd, paths[1]))
        if move and src == "/root/notes":
            return [L("mv: your notes stay where they are.", "warn")]
        gs.files[dst] = gs.files[src]
        if src in gs.modes:
            gs.modes[dst] = gs.modes[src]
        else:
            gs.modes.pop(dst, None)
        if move and dst != src:
            del gs.files[src]
            gs.modes.pop(src, None)
        return []

    def _find(self, args):
        gs = self.gs
        start, name, kind, i = ".", None, None, 0
        if args and not args[0].startswith("-"):
            start, i = args[0], 1
        while i < len(args):
            if args[i] == "-name" and i + 1 < len(args):
                name = args[i + 1]
                i += 1
            elif args[i] == "-type" and i + 1 < len(args):
                kind = args[i + 1]
                i += 1
            elif args[i] == "-iname" and i + 1 < len(args):
                name = args[i + 1].lower()
                i += 1
            i += 1
        root = gs.resolve(start)
        if not gs.is_dir(root) and not gs.is_file(root):
            return err("find: '%s': No such file or directory" % start)
        prefix = "" if root == "/" else root
        paths = set()
        for f in gs.files:
            if f == root or f.startswith(prefix + "/"):
                paths.add((f, "f"))
                parts = f.split("/")
                for k in range(2, len(parts)):
                    d = "/".join(parts[:k])
                    if d.startswith(prefix + "/") or d == root:
                        paths.add((d, "d"))
        for d in gs.dirs:
            if d == root or d.startswith(prefix + "/"):
                paths.add((d, "d"))
        if gs.is_dir(root):
            paths.add((root, "d"))
        out = []
        for path, k in sorted(paths):
            base = path.rsplit("/", 1)[-1] or "/"
            if kind and kind != k:
                continue
            if name and not fnmatch.fnmatch(base.lower() if "-iname" in args else base, name):
                continue
            shown = path if start.startswith("/") else "." + path[len(gs.cwd.rstrip("/")):] if path != gs.cwd else "."
            out.append(shown)
        return out

    def _sed(self, args):
        gs = self.gs
        if "-i" not in args:
            return err("sed: only in-place edits are supported here: sed -i 's/old/new/' <file>")
        rest = [a for a in args if a != "-i"]
        if len(rest) != 2:
            return err("usage: sed -i 's/old/new/[g]' <file>")
        expr, target = rest
        m = re.match(r"^s(.)(.*?)\1(.*?)\1(g?)$", expr)
        if not m:
            return err("sed: -e expression #1: unknown command (use s/old/new/ or s/old/new/g)")
        _, old, new, glob = m.groups()
        path = gs.resolve(target)
        if not gs.is_file(path):
            return err("sed: can't read %s: No such file or directory" % target)
        try:
            pattern = re.compile(old)
        except re.error as e:
            return err("sed: bad pattern: %s" % e)
        lines = gs.files[path].split("\n")
        new_py = new.replace("&", "\\g<0>")  # sed's & is "the whole match"; \1 works as-is
        lines = [pattern.sub(new_py, l, count=0 if glob else 1) for l in lines]
        gs.files[path] = "\n".join(lines)
        return []

    def _users(self):
        return [l.split(":")[0] for l in self.gs.files.get("/etc/passwd", "").split("\n") if ":" in l]

    def _passwd(self, args):
        gs = self.gs
        flags = [a for a in args if a.startswith("-")]
        users = [a for a in args if not a.startswith("-")]
        if not users:
            return err("usage: passwd -l <user> (lock), passwd -u <user> (unlock), passwd -S <user> (status)")
        user = users[0]
        if user not in self._users():
            return err("passwd: user '%s' does not exist" % user)
        if "-S" in flags:
            state = "LK (locked)" if user in gs.locked else "PS (password set)"
            return ["%s %s" % (user, state)]
        if "-l" in flags:
            if user == "root":
                return [L("Locking root would lock you out of your own server. Not today.", "warn")]
            if user not in gs.locked:
                gs.locked.append(user)
            return ["Locking password for user %s." % user, "passwd: Success"]
        if "-u" in flags:
            if user in gs.locked:
                gs.locked.remove(user)
            return ["Unlocking password for user %s." % user, "passwd: Success"]
        return [L("Nobody here needs a new password today. Did you mean passwd -l %s?" % user, "dim")]

    def _usermod(self, args):
        if "-L" in args:
            return self._passwd(["-l"] + [a for a in args if not a.startswith("-")])
        if "-U" in args:
            return self._passwd(["-u"] + [a for a in args if not a.startswith("-")])
        return err("usermod: only -L (lock) and -U (unlock) are supported here")

    def _firewall(self, args):
        fw = self.gs.firewall
        if not args or "--list-all" in args:
            return [L("public (active)", "sys"), "  target: default", "  interfaces: eth0 eth1",
                    "  services: " + " ".join(fw.get("services", [])),
                    "  ports: " + " ".join(fw.get("ports", [])),
                    "  forward: yes", "  masquerade: no"]
        if "--list-ports" in args:
            return [" ".join(fw.get("ports", []))]
        if "--state" in args:
            return ["running"]
        out = []
        for a in args:
            if a.startswith("--remove-port="):
                port = a.split("=", 1)[1]
                if port in fw.get("ports", []):
                    fw["ports"].remove(port)
                    out.append("success")
                else:
                    out.append(L("Warning: NOT_ENABLED: %s" % port, "warn"))
            elif a.startswith("--add-port="):
                port = a.split("=", 1)[1]
                if port not in fw.setdefault("ports", []):
                    fw["ports"].append(port)
                out.append("success")
            elif a.startswith("--remove-service="):
                svc = a.split("=", 1)[1]
                if svc == "ssh":
                    out.append(L("Removing ssh would cut off remote help. Leave it.", "warn"))
                elif svc in fw.get("services", []):
                    fw["services"].remove(svc)
                    out.append("success")
            elif a == "--reload":
                out.append("success")
        if "--permanent" in args and out:
            out.append(L("(saved permanently)", "dim"))
        return out or err("usage: firewall-cmd --list-all | --remove-port=PORT/tcp [--permanent] | --reload")

    def _getenforce(self, args):
        return [self.gs.selinux]

    def _setenforce(self, args):
        if not args or args[0] not in ("0", "1", "Enforcing", "Permissive", "enforcing", "permissive"):
            return err("usage: setenforce [ Enforcing | Permissive | 1 | 0 ]")
        self.gs.selinux = "Enforcing" if args[0] in ("1", "Enforcing", "enforcing") else "Permissive"
        return []

    def _sestatus(self, args):
        cfg = self.gs.files.get("/etc/selinux/config", "")
        m = re.search(r"^SELINUX=(\w+)", cfg, re.M)
        return ["SELinux status:                 enabled",
                "Loaded policy name:             targeted",
                "Current mode:                   %s" % self.gs.selinux.lower(),
                "Mode from config file:          %s" % (m.group(1) if m else "enforcing")]

    def _sha256sum(self, args):
        gs = self.gs
        files = [a for a in args if not a.startswith("-")]
        if not files:
            return err("usage: sha256sum <file>...")
        out = []
        for f in files:
            path = gs.resolve(f)
            if not gs.is_file(path):
                what = "Is a directory" if gs.is_dir(path) else "No such file or directory"
                out.append(L("sha256sum: %s: %s" % (f, what), "err"))
                continue
            out.append("%s  %s" % (hashlib.sha256(gs.files[path].encode()).hexdigest(), f))
        return out

    def _cp(self, args):
        return self._copy(args, "cp", move=False)

    def _mv(self, args):
        return self._copy(args, "mv", move=True)

    def _chmod(self, args):
        gs = self.gs
        if len(args) != 2:
            return err("usage: chmod <mode> <file>   (for example: chmod 644 /etc/app.conf)")
        mode, target = args
        if not (len(mode) == 3 and all(c in "01234567" for c in mode)):
            return err("chmod: use a three-digit mode such as 644 or 600 (letters like u+x aren't supported here)")
        path = gs.resolve(target)
        if not gs.is_file(path):
            return err("chmod: cannot access '%s': No such file or directory" % target)
        if mode == "644":
            gs.modes.pop(path, None)
        else:
            gs.modes[path] = mode
        return []

    def _pkill(self, args):
        gs = self.gs
        names = [a for a in args if not a.startswith("-")]
        if not names:
            return err("usage: pkill <name>")
        name = names[0]
        hits = [p for p in gs.live_processes() if name in p.get("cmd", "")]
        if not hits:
            svc = next((n for n, v in gs.services.items() if name in n and v.get("state") == "running"), None)
            if svc:
                return [L("That matches %s. Use: systemctl stop %s" % (svc, svc), "warn")]
            return []  # real pkill is silent when nothing matches
        hit_pids = {int(p["pid"]) for p in hits}
        hits.sort(key=lambda p: int(p.get("ppid", 0) or 0) in hit_pids)  # parents before children
        respawned = []
        for p in hits:
            if int(p["pid"]) in gs.killed:
                continue
            new = gs.kill_pid(int(p["pid"]))
            if new:
                respawned.append(new)
        out = [L("killed %d process%s" % (len(hits), "" if len(hits) == 1 else "es"), "dim")]
        for new in respawned:
            out.append(L("...and something started it again as pid %d." % new, "warn"))
        return out

    def _all_processes(self):
        gs = self.gs
        procs = []
        for name, svc in gs.services.items():
            if svc.get("state") == "running":
                kw = float(svc.get("kw", 0))
                procs.append({"pid": int(svc.get("pid", 0)), "ppid": 1, "user": svc.get("user", "root"),
                              "cpu": 2.0 + kw * 4, "kw": kw, "cmd": "/usr/sbin/" + name})
        for p in gs.live_processes():
            procs.append({"pid": int(p["pid"]), "ppid": int(p.get("ppid", 1) or 1),
                          "user": p.get("user", "root"), "cpu": float(p.get("cpu", 0)),
                          "kw": float(p.get("kw", 0)), "cmd": p.get("cmd", "?")})
        return sorted(procs, key=lambda p: p["pid"])

    def _ps(self):
        out = [L("  PID  PPID USER        %CPU COMMAND", "sys"), "    1     0 root         0.1 /sbin/init"]
        out += ["%5d %5d %-10s %5.1f %s" % (p["pid"], p["ppid"], p["user"], p["cpu"], p["cmd"])
                for p in self._all_processes()]
        return out

    def _top(self):
        gs = self.gs
        out = [L("load %.1f / %.1f kW   temp %d C   fuel %d L" % (gs.power_load(), gs.capacity(), gs.temperature(), gs.fuel), "sys"),
               L("  PID USER        %CPU    kW COMMAND", "sys")]
        for p in sorted(self._all_processes(), key=lambda p: -p["cpu"]):
            line = "%5d %-10s %5.1f %5.1f %s" % (p["pid"], p["user"], p["cpu"], p["kw"], p["cmd"])
            out.append(L(line, "warn") if p["cpu"] > 100 else line)
        return out

    def _kill(self, args):
        gs = self.gs
        pids = [a for a in args if not a.startswith("-")]
        if not pids:
            return err("kill: usage: kill <pid>")
        out = []
        for s in pids:
            if not s.isdigit():
                out.append(L("bash: kill: %s: arguments must be process IDs" % s, "err"))
                continue
            pid = int(s)
            if any(int(p["pid"]) == pid for p in gs.live_processes()):
                new = gs.kill_pid(pid)
                if new:
                    out.append(L("Process %d died... and came right back as pid %d. Something is restarting it."
                                 % (pid, new), "warn"))
                continue
            svc = next((n for n, v in gs.services.items() if int(v.get("pid", -1)) == pid and v.get("state") == "running"), None)
            if svc:
                out.append(L("That's %s. Use: systemctl stop %s" % (svc, svc), "warn"))
            elif pid == 1:
                out.append(L("Killing init. Bold. No.", "warn"))
            else:
                out.append(L("bash: kill: (%d) - No such process" % pid, "err"))
        return out

    def _df(self):
        gs = self.gs
        out = [L("Filesystem      Size  Use%  Mounted on", "sys")]
        for d in gs.base.get("df", []):
            pct = int(d.get("used_pct", 0))
            if d.get("full_if") and gs.is_file(d["full_if"]):
                pct = 100
            line = "%-14s %5s  %3d%%  %s" % (d["fs"], d["size"], pct, d["mount"])
            out.append(L(line, "err") if pct >= 95 else line)
        return out

    @staticmethod
    def _state_label(state):
        return {"running": "active (running)", "failed": "failed"}.get(state, "inactive (dead)")

    def _load_line(self):
        gs = self.gs
        return L("load now %.1f / %.1f kW" % (gs.power_load(), gs.capacity()), "dim")

    def _systemctl(self, args):
        gs = self.gs
        sub = args[0] if args else "list"
        if sub in ("list", "list-units"):
            out = [L("UNIT              STATE              kW  OWNER", "sys")]
            for n in sorted(gs.services):
                svc = gs.services[n]
                st = svc.get("state", "")
                line = "%-17s %-17s %4.1f  %s" % (n, self._state_label(st), float(svc.get("kw", 0)), svc.get("owner", "-"))
                out.append(L(line, "err") if st == "failed" else (line if st == "running" else L(line, "dim")))
            out.append(L("load %.1f / %.1f kW" % (gs.power_load(), gs.capacity()), "sys"))
            return out
        if len(args) < 2:
            return err("systemctl %s: which service? (systemctl list shows them)" % sub)
        name = args[1][:-8] if args[1].endswith(".service") else args[1]
        if name not in gs.services:
            return err("Unit %s.service could not be found." % name)
        svc = gs.services[name]
        if sub == "status":
            st = svc.get("state", "")
            out = [L("* %s.service - %s" % (name, svc.get("desc", "")), "sys"),
                   L("     Active: " + self._state_label(st), "err" if st == "failed" else ""),
                   "      Power: %.1f kW" % float(svc.get("kw", 0)),
                   "      Owner: %s" % svc.get("owner", "-"),
                   "        PID: %d" % int(svc.get("pid", 0))]
            out += [L(l, "dim") for l in gs.journal.get(name, [])[-3:]]
            return out
        if sub in ("start", "restart", "enable"):
            if gs.service_blocked(name):
                svc["state"] = "failed"
                return [L("Job for %s.service failed because the control process exited with error code." % name, "err"),
                        L('See "journalctl -u %s" for details.' % name, "err")]
            svc["state"] = "running"
            return [self._load_line()]
        if sub in ("stop", "disable", "mask"):
            svc["state"] = "stopped"
            out = [self._load_line()]
            if name == "genset":
                out.append(L("You just stopped the generator. Everything is on UPS.", "warn"))
            elif name == "cooling":
                out.append(L("The room is already getting warmer.", "warn"))
            return out
        return err("Unknown command verb %s. Try: list, status, start, stop, restart" % sub)

    def _journalctl(self, args):
        gs = self.gs
        unit, n, i = "", 20, 0
        while i < len(args):
            a = args[i]
            if a == "-u" and i + 1 < len(args):
                unit = args[i + 1]
                i += 1
            elif a.startswith("-u") and len(a) > 2:
                unit = a[2:]
            elif a == "-n" and i + 1 < len(args) and args[i + 1].isdigit():
                n = int(args[i + 1])
                i += 1
            i += 1
        unit = unit[:-8] if unit.endswith(".service") else unit
        if not unit:
            r = self._read_file("/var/log/syslog", "journalctl")
            return r[-n:] if isinstance(r, list) else [r]
        if unit not in gs.services:
            return err("-- No entries for %s (journalctl -u <service>; systemctl list shows them) --" % unit)
        entries = gs.journal.get(unit, [])
        return list(entries[-n:]) if entries else [L("-- No entries --", "dim")]

    def _crontab(self, args):
        if "-e" in args:
            return [L("crontab: editing is disabled. You have bigger problems.", "dim")]
        path = "/var/spool/cron/root"
        if self.gs.is_file(path):
            return self.gs.files[path].split("\n") + [L("(system-wide jobs live in /etc/cron.d)", "dim")]
        return [L("no crontab for root", "dim")]

    def _power(self):
        gs = self.gs
        out = [L("SERVICE           kW  STATE", "sys")]
        for n in sorted(gs.services):
            svc = gs.services[n]
            if float(svc.get("kw", 0)) <= 0:
                continue
            on = svc.get("state") == "running"
            line = "%-16s %4.1f  %s" % (n, float(svc["kw"]), "ON" if on else "off")
            out.append(line if on else L(line, "dim"))
        for p in gs.live_processes():
            if float(p.get("kw", 0)) > 0:
                name = p.get("cmd", "?").split(" ")[0].rsplit("/", 1)[-1]
                out.append(L("%-16s %4.1f  ?? (pid %d)" % (name, float(p["kw"]), int(p["pid"])), "warn"))
        cur, cap = gs.power_load(), gs.capacity()
        out.append(L("-" * 29, "dim"))
        if cap <= 0:
            out.append(L("TOTAL %.1f kW on UPS. Generator is OFF." % cur, "err"))
        else:
            out.append(L("TOTAL %.1f / %.1f kW" % (cur, cap), "err" if cur > cap else "sys"))
        out.append("Fuel %d L, about %.1f days at this load" % (gs.fuel, gs.fuel_days_left()))
        temp = gs.temperature()
        out.append(L("Room temp %d C (cooling fails above %d C)" % (temp, TEMP_LIMIT), "warn" if temp > TEMP_LIMIT else ""))
        return out

    def _status(self):
        gs = self.gs
        out = [L("Day %d of %d in %s   (story #%s)" % (gs.day, gs.last_day(), gs.story.get("town", ""), gs.story.get("seed", "?")), "sys")]
        inc = gs.current_incident()
        if gs.act_complete:
            out.append(L("The story is over: %s ending. 'reset --yes' starts a new story."
                         % gs.ending.replace("_", " ").title(), "hi"))
        elif inc and not gs.incident_solved:
            out.append(L("Objective: " + inc.get("title", ""), "warn"))
        else:
            out.append(L("Today's problem is handled. Get the load under %.0f kW and type endday." % gs.capacity(), "hi"))
        if gs.day_data.get("capacity_kw") and not gs.act_complete:
            out.append(L("The generator can only give %.0f kW today." % float(gs.day_data["capacity_kw"]), "warn"))
        cur, cap = gs.power_load(), gs.capacity()
        out.append("Load %.1f / %.1f kW   Temp %d C   Fuel %d L   Unread mail %d"
                   % (cur, cap, gs.temperature(), gs.fuel, gs.unread_count()))
        return out

    def _mail(self, args):
        box = self.gs.mail
        if not box:
            return [L("No mail. Enjoy the silence.", "dim")]
        if not args:
            out = [L("  #  DAY  FROM               SUBJECT", "sys")]
            for i, m in enumerate(box):
                unread = not m.get("read")
                line = "%s%2d  %3d  %-18s %s" % ("*" if unread else " ", i + 1, int(m.get("day", 0)),
                                                 m.get("from", "")[:18], m.get("subject", ""))
                out.append(L(line, "hi") if unread else line)
            out.append(L("Read one with: mail <#>", "dim"))
            return out
        s = args[0]
        if not s.isdigit() or not 1 <= int(s) <= len(box):
            return err("mail: no message %s" % s)
        msg = box[int(s) - 1]
        msg["read"] = True
        return [L("From: " + msg.get("from", ""), "char"), L("Subject: " + msg.get("subject", ""), "char"), ""] \
            + msg.get("body", "").split("\n")

    def _theme(self, args):
        if not args or args[0] not in ("green", "amber", "plain"):
            return err("usage: theme green|amber|plain")
        self.gs.theme = args[0]
        return []

    def _reset(self, args, res):
        gs = self.gs
        if "--yes" not in args:
            return [L("This wipes your save and starts a brand-new story. Type: reset --yes", "warn"),
                    L("To replay a story: reset --yes --seed <number>", "dim")]
        seed = None
        if "--seed" in args:
            i = args.index("--seed")
            if i + 1 < len(args) and args[i + 1].isdigit():
                seed = int(args[i + 1])
        gs.delete_save()
        gs.new_game(seed)
        self.history.clear()
        res["clear"] = True
        return [L("New story #%s: %s." % (gs.story["seed"], gs.story["town"]), "sys")] + gs.day_intro(True)

    def _not_found(self, cmd):
        best = min(COMMANDS, key=lambda c: levenshtein(cmd, c))
        if levenshtein(cmd, best) <= 2:
            return err("bash: %s: command not found. Did you mean '%s'?" % (cmd, best))
        return err("bash: %s: command not found (type 'help')" % cmd)

    # ------------------------------------------------------------ tab completion

    def completions(self, line, text):
        """Candidates for the word being typed (`text`), given the whole line so far."""
        gs = self.gs
        words = line.split()
        if line.endswith(" ") or not words:
            words.append("")
        idx = len(words) - 1
        if idx == 0:
            return [c + " " for c in COMMANDS if c.startswith(text)]
        if words[0] == "systemctl" and idx == 1:
            return [c + " " for c in SUBCOMMANDS if c.startswith(text)]
        if (words[0] == "systemctl" and idx >= 2) or words[idx - 1] == "-u":
            return [s + " " for s in sorted(gs.services) if s.startswith(text)]
        slash = text.rfind("/")
        dir_part, base = text[: slash + 1], text[slash + 1:]
        dir_path = gs.resolve(dir_part) if dir_part else gs.cwd
        if not gs.is_dir(dir_path):
            return []
        out = []
        for name, is_dir in gs.list_dir(dir_path):
            if name.startswith(base) and (base.startswith(".") or not name.startswith(".")):
                out.append(dir_part + name + ("/" if is_dir else " "))
        return out
