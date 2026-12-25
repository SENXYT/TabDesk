"""Erkennt, welche Angaben ein Programm braucht, ohne es auszuführen.

Ein Feld:
  id, label, help, flag ("--input" oder None), type (file, files, folder, save,
  text, number, choice, switch), choices, default, required, accept, multiple
  ("once": --f a b, "each": --f a --f b), command (Unterbefehl oder None)
"""

from __future__ import annotations

import ast
import re
import warnings

# Alte Schreibweisen in fremdem Quelltext sollen das Protokoll nicht füllen.
warnings.filterwarnings("ignore", category=SyntaxWarning)

ACCEPT = {
    "image": ["jpg", "jpeg", "png", "webp", "gif", "bmp", "tif", "tiff"], "photo": ["jpg", "jpeg", "png", "webp"],
    "video": ["mp4", "mkv", "webm", "mov", "avi", "m4v"], "audio": ["mp3", "wav", "ogg", "m4a", "flac", "opus", "aac"],
    "pdf": ["pdf"], "csv": ["csv"], "json": ["json"], "excel": ["xlsx", "xls"], "xlsx": ["xlsx"], "markdown": ["md"], "zip": ["zip"], "epub": ["epub"],
}
_WORDS = {
    "folder": {"dir", "directory", "folder", "ordner", "verzeichnis"},
    "out": {"output", "out", "outfile", "dest", "destination", "save", "export", "ausgabe", "ziel"},
    "file": {"file", "files", "filename", "path", "paths", "input", "infile", "image", "images", "video", "audio", "pdf", "csv", "datei", "src", "source", "document", "photo", "img"},
}
MAX_FIELDS = 80


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-zäöü]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower().replace("_", " ")))


def guess_type(name: str, help_: str, default: object = None) -> str:
    """Rät aus Name und Beschreibung, ob ein Text ein Dateipfad ist."""
    words, more = _tokens(name), _tokens(help_)
    if any(w.endswith("dir") for w in words) or words & _WORDS["folder"]:
        return "folder"
    path_like = bool(more & (_WORDS["file"] - {"input", "source", "src"} | _WORDS["folder"]))
    if words & _WORDS["out"]:
        return "folder" if more & _WORDS["folder"] and not more & {"file", "datei"} else "save"
    if words & (_WORDS["file"] - {"input", "source", "src"}):
        return "file"
    if words & {"input", "source", "src"}:
        if more & {"text", "string", "url"} and not path_like:
            return "text"
        return "folder" if more & _WORDS["folder"] and not more & {"file", "files"} else "file"
    if re.search(r"\b(path to|pfad (zu|zur|zum)|datei\b)", help_.lower()):
        return "folder" if more & _WORDS["folder"] and "file" not in more else "file"
    return "text"


def guess_accept(name: str, help_: str) -> list[str]:
    words = {w[:-1] if w.endswith("s") else w for w in _tokens(name) | _tokens(help_)}
    found: list[str] = []
    for word, extensions in ACCEPT.items():
        if word in words or (word == "image" and "img" in words):
            found += [e for e in extensions if e not in found]
    return found


def make_field(name: str, flag: str | None, *, type_: str = "", help_: str = "", choices=None, default=None,
               required=False, multiple=None, command=None) -> dict:
    help_ = re.sub(r"\s+", " ", re.sub(r"%\((\w+)\)s|%%", "", help_ or "")).strip()
    if choices:
        type_ = "choice"
    type_ = type_ or guess_type(name, help_, default)
    if multiple and type_ == "file":
        type_ = "files"
    if not isinstance(default, (str, int, float)) or isinstance(default, bool):
        default = None
    label = name.replace("_", " ").replace("-", " ").strip()
    return {
        "id": (f"{command}." if command else "") + (flag or name), "label": label[:1].upper() + label[1:], "help": help_[:300], "flag": flag,
        "type": type_, "choices": [str(c) for c in choices][:200] if choices else [], "default": None if default is None else str(default),
        "required": bool(required), "accept": guess_accept(name, help_) if type_ in ("file", "files") else [],
        "multiple": multiple, "command": command,
    }


# --- Python-Quelltext lesen (nur lesen, nie ausführen) ------------------------------------


class _Module:
    def __init__(self, tree: ast.Module):
        self.tree = tree
        self.constants: dict[str, object] = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    self.constants[node.targets[0].id] = ast.literal_eval(node.value)
                except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                    pass

    def value(self, node: ast.AST | None, fallback=None):
        if node is None:
            return fallback
        if isinstance(node, ast.Name):
            return self.constants.get(node.id, fallback)
        if isinstance(node, ast.Call) and _name(node.func) in ("list", "sorted", "tuple") and node.args:
            return self.value(node.args[0], fallback)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "keys":
            return self.value(node.func.value, fallback)
        if isinstance(node, ast.JoinedStr):
            return "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            a, b = self.value(node.left), self.value(node.right)
            return a + b if isinstance(a, str) and isinstance(b, str) else fallback
        try:
            return ast.literal_eval(node)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            return fallback


def _name(node: ast.AST) -> str:
    """Letzter Teil eines Namens: argparse.ArgumentParser → ArgumentParser."""
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _key(node: ast.AST) -> str:
    return ast.unparse(node) if isinstance(node, (ast.Name, ast.Attribute)) else ""


def _kwargs(call: ast.Call) -> dict[str, ast.AST]:
    return {k.arg: k.value for k in call.keywords if k.arg}


def _strings(mod: _Module, nodes) -> list[str]:
    return [v for v in (mod.value(n) for n in nodes) if isinstance(v, str)]


def _best_flag(flags: list[str]) -> str:
    return next((f for f in flags if f.startswith("--")), flags[0])


def _items(value) -> list | None:
    return list(value) if isinstance(value, (list, tuple, set, range, dict)) else None


NUMBERS = {"int", "float", "INT", "FLOAT", "IntRange", "FloatRange", "Decimal"}


def from_argparse(mod: _Module) -> list[dict]:
    owners: dict[str, str | None] = {}  # Variable → Unterbefehl
    subs: set[str] = set()
    fields = []
    nodes = sorted((n for n in ast.walk(mod.tree) if isinstance(n, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Call, ast.withitem))
                    and hasattr(n, "lineno")), key=lambda n: (n.lineno, n.col_offset, not isinstance(n, ast.Assign)))
    done = set()
    for node in nodes:
        call = node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Expr)) else node
        if not isinstance(call, ast.Call) or id(call) in done:
            continue
        done.add(id(call))
        target = ""
        if isinstance(node, ast.Assign):
            target = _key(node.targets[0])
        elif isinstance(node, ast.AnnAssign):
            target = _key(node.target)
        what, base = _name(call.func), _key(call.func.value) if isinstance(call.func, ast.Attribute) else ""
        if what == "ArgumentParser" or (what.endswith("ArgumentParser") and target):
            owners[target] = None
        elif what in ("add_argument_group", "add_mutually_exclusive_group") and target:
            owners[target] = owners.get(base)
        elif what == "add_subparsers":
            subs.add(target)
        elif what == "add_parser" and (base in subs or not subs):
            names = _strings(mod, call.args[:1])
            if names and target:
                owners[target] = names[0]
        elif what == "add_option" and not any(f["flag"] is None for f in fields):
            # Kein eigener OptionParser gefunden, z. B. weil das Programm ihn erweitert.
            usage = next((mod.value(k.value) for n in ast.walk(mod.tree) if isinstance(n, ast.Call) for k in n.keywords if k.arg == "usage"), "")
            fields.insert(0, _optparse_plain(usage))
        if what in ("add_argument", "add_option"):
            field = _argparse_field(mod, call, owners.get(base))
            if field:
                fields.append(field)
    return fields


def _optparse_plain(usage: object) -> dict:
    """Das alte optparse nennt freie Angaben nur im Text: „%prog [OPTIONS] URL [URL...]“"""
    words = re.findall(r"[A-Za-z][\w-]+", re.sub(r"%\w+", "", usage if isinstance(usage, str) else ""))
    word = next((w for w in words if w.lower() not in ("options", "option", "usage", "args")), "")
    plain = make_field(word.lower() or "eingabe", None, help_="" if word else "Zum Beispiel ein Link oder ein Text",
                       multiple="once" if "..." in str(usage) or not word else None)
    return {**plain, "label": word if word.isupper() else plain["label"]}


def _argparse_field(mod: _Module, call: ast.Call, command: str | None) -> dict | None:
    names, kw = _strings(mod, call.args), _kwargs(call)
    if not names:
        return None
    flags = [n for n in names if n.startswith("-")]
    flag = _best_flag(flags) if flags else None
    name = (flag or names[0]).lstrip("-")
    action = mod.value(kw.get("action")) or _name(kw.get("action") or ast.Constant(""))
    if action in ("version", "help") or name in ("help", "version"):
        return None
    if _name(kw.get("help") or ast.Constant("")) in ("SUPPRESS", "SUPPRESS_HELP"):
        return None  # vom Autor absichtlich versteckt
    help_ = mod.value(kw.get("help"), "")
    help_ = help_ if isinstance(help_, str) else ""
    required = bool(mod.value(kw.get("required"), False))
    if action in ("store_true", "store_false", "store_const", "append_const", "count", "BooleanOptionalAction"):
        return make_field(name, flag, type_="switch", help_=help_, command=command)
    nargs = mod.value(kw.get("nargs"))
    multiple = "each" if action in ("append", "extend") and nargs is None else "once" if nargs in ("+", "*") or (isinstance(nargs, int) and nargs > 1) else None
    type_ = ""
    kind = kw.get("type")
    if kind is not None:
        if isinstance(kind, ast.Call) and _name(kind.func) == "FileType":
            mode = (_strings(mod, kind.args[:1]) or ["r"])[0]
            type_ = "save" if "w" in mode or "a" in mode else "file"
        elif _name(kind) in NUMBERS or mod.value(kind) in ("int", "float", "long"):
            type_ = "number"
        elif _name(kind) in ("Path", "PosixPath", "PurePath"):
            type_ = guess_type(name, help_)
            type_ = "file" if type_ == "text" else type_
    if flag is None:
        required = nargs not in ("?", "*") and "default" not in kw
    return make_field(name, flag, type_=type_, help_=help_, choices=_items(mod.value(kw.get("choices"))),
                      default=mod.value(kw.get("default")), required=required, multiple=multiple, command=command)


def _click_type(mod: _Module, node: ast.AST | None, name: str, help_: str) -> tuple[str, list | None]:
    if node is None:
        return "", None
    what = _name(node.func) if isinstance(node, ast.Call) else _name(node)
    kw = _kwargs(node) if isinstance(node, ast.Call) else {}
    if what == "Choice" and isinstance(node, ast.Call):
        return "", _items(mod.value(node.args[0] if node.args else kw.get("choices")))
    if what in NUMBERS:
        return "number", None
    if what == "File" and isinstance(node, ast.Call):
        mode = (_strings(mod, node.args[:1]) or ["r"])[0]
        return ("save" if "w" in mode else "file"), None
    if what == "Path":
        if mod.value(kw.get("file_okay"), True) is False:
            return "folder", None
        guess = guess_type(name, help_)
        if mod.value(kw.get("dir_okay"), True) is False and guess == "folder":
            guess = "file"
        return ("file" if guess == "text" or (guess == "save" and mod.value(kw.get("exists"))) else guess), None
    return "", None


def from_click(mod: _Module) -> list[dict]:
    functions = [n for n in ast.walk(mod.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    groups, commands, added = set(), [], set()
    for fn in functions:
        for deco in fn.decorator_list:
            func = deco.func if isinstance(deco, ast.Call) else deco
            if _name(func) == "group":
                groups.add(fn.name)
    for call in (n for n in ast.walk(mod.tree) if isinstance(n, ast.Call) and _name(n.func) == "add_command" and n.args):
        added.add(_key(call.args[0]))
    for fn in functions:
        name, is_command = None, fn.name in groups
        for deco in fn.decorator_list:
            func = deco.func if isinstance(deco, ast.Call) else deco
            if _name(func) != "command":
                continue
            is_command = True
            base = _key(func.value) if isinstance(func, ast.Attribute) else ""
            if base in groups or fn.name in added:
                given = _strings(mod, deco.args[:1]) if isinstance(deco, ast.Call) else []
                given += _strings(mod, [_kwargs(deco)["name"]]) if isinstance(deco, ast.Call) and "name" in _kwargs(deco) else []
                name = given[0] if given else fn.name.replace("_", "-")
        if is_command:
            commands.append((fn, name))
    fields = []
    for fn, command in commands:
        for deco in fn.decorator_list:
            if not isinstance(deco, ast.Call) or _name(deco.func) not in ("option", "argument"):
                continue
            names, kw = _strings(mod, deco.args), _kwargs(deco)
            if not names:
                continue
            help_ = mod.value(kw.get("help"), "") or ""
            default = mod.value(kw.get("default"))
            if _name(deco.func) == "argument":
                many = mod.value(kw.get("nargs"))
                type_, choices = _click_type(mod, kw.get("type"), names[0], help_)
                needed = mod.value(kw.get("required"), many != -1 and "default" not in kw)
                fields.append(make_field(names[0], None, type_=type_, choices=choices, default=default, required=needed, multiple="once" if many not in (None, 1) else None, command=command))
                continue
            flags = [n for n in names if n.startswith("-")]
            if not flags:
                continue
            flag, _, off = _best_flag(flags).partition("/")
            name = flag.strip().lstrip("-")
            if off or mod.value(kw.get("is_flag"), False) or mod.value(kw.get("count"), False) or isinstance(default, bool):
                # Ist der Schalter ab Werk an, bietet das Formular das Ausschalten an.
                use = off.strip() if off and default is True else flag.strip()
                fields.append(make_field(use.lstrip("-"), use, type_="switch", help_=help_, command=command))
                continue
            type_, choices = _click_type(mod, kw.get("type"), name, help_)
            if not type_ and type(default) in (int, float):
                type_ = "number"
            multiple = "each" if mod.value(kw.get("multiple"), False) else "once" if (mod.value(kw.get("nargs")) or 1) != 1 else None
            fields.append(make_field(name, flag.strip(), type_=type_, help_=help_, choices=choices, default=default,
                                     required=mod.value(kw.get("required"), False), multiple=multiple, command=command))
    return fields


def from_typer(mod: _Module) -> list[dict]:
    apps, found = set(), []
    for node in ast.walk(mod.tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _name(node.value.func) == "Typer":
            apps.add(_key(node.targets[0]))
    runs = {_key(n.args[0]) for n in ast.walk(mod.tree) if isinstance(n, ast.Call) and _name(n.func) == "run" and n.args
            and isinstance(n.func, ast.Attribute) and _key(n.func.value) == "typer"}
    callback = False
    for fn in (n for n in ast.walk(mod.tree) if isinstance(n, ast.FunctionDef)):
        if fn.name in runs:
            found.append((fn, None))
        for deco in fn.decorator_list:
            func = deco.func if isinstance(deco, ast.Call) else deco
            if isinstance(func, ast.Attribute) and _key(func.value) in apps:
                if func.attr == "command":
                    found.append((fn, (_strings(mod, deco.args[:1]) if isinstance(deco, ast.Call) else [None])[:1] or [None]))
                elif func.attr == "callback":
                    callback = True
    single = len(found) == 1 and not callback
    fields = []
    for fn, given in found:
        command = None if single or given is None else given[0] or fn.name.replace("_", "-")
        args = fn.args
        pairs = list(zip(args.args, [None] * (len(args.args) - len(args.defaults)) + list(args.defaults))) + list(zip(args.kwonlyargs, args.kw_defaults))
        for arg, default in pairs:
            hint, info = arg.annotation, None
            if isinstance(hint, ast.Subscript) and _name(hint.value) == "Annotated" and isinstance(hint.slice, ast.Tuple):
                info = next((e for e in hint.slice.elts[1:] if isinstance(e, ast.Call) and _name(e.func) in ("Option", "Argument")), None)
                hint = hint.slice.elts[0]
            required = default is None
            if isinstance(default, ast.Call) and _name(default.func) in ("Option", "Argument"):
                info, default = default, (default.args[0] if default.args else _kwargs(default).get("default"))
                required = default is None or (isinstance(default, ast.Constant) and default.value is ...)
            text = ast.unparse(hint) if hint else "str"
            if "Context" in text:
                continue
            option = _name(info.func) == "Option" if info else not required
            kw = _kwargs(info) if info else {}
            flags = [s for s in _strings(mod, info.args if info else []) if s.startswith("-")]
            name = arg.arg
            flag = (_best_flag(flags).partition("/")[0] if flags else "--" + name.replace("_", "-")) if option else None
            value, help_ = mod.value(default), mod.value(kw.get("help"), "") or ""
            if re.search(r"\bbool\b", text):
                if value is True and option:
                    flag = "--no-" + flag.lstrip("-")
                fields.append(make_field((flag or name).lstrip("-"), flag, type_="switch", help_=help_, command=command))
                continue
            type_ = "number" if re.search(r"\b(int|float)\b", text) else ""
            if "Path" in text:
                type_ = guess_type(name, help_)
                type_ = "file" if type_ == "text" else type_
            many = re.search(r"\b([Ll]ist|Sequence)\[", text)
            fields.append(make_field(name, flag, type_=type_, help_=help_, default=value, required=required, multiple=("each" if option else "once") if many else None, command=command))
    return fields


def from_python(source: str) -> list[dict]:
    try:
        mod = _Module(ast.parse(source))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    fields = []
    if "add_argument" in source or "add_option" in source:
        fields = from_argparse(mod)
    if not fields and "click" in source:
        fields = from_click(mod)
    if not fields and "typer" in source:
        fields = from_typer(mod)
    return unique(fields)


def unique(fields: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for field in fields:
        seen.setdefault(field["id"], field)
    return list(seen.values())[:MAX_FIELDS]


# --- Einstellungen über Umgebungsvariablen ------------------------------------------------

ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{1,80}")
# Diese gehören TabDesk oder dem System.
ENV_TABOO = re.compile(r"(PATH|HOME|USER|SHELL|TERM|LANG|PWD|VIRTUAL_ENV|LD_.*|LC_.*|TABDESK_.*|PROOT_.*)")
ENV_FILES = (".env.example", ".env.sample", ".env.template", ".env.dist", "env.example", ".env.local.example", "example.env", "sample.env")


def from_env_file(text: str) -> list[dict]:
    """Viele Programme mit eigenem Server erwarten ihre Einstellungen so: NAME=wert"""
    fields, notes = [], []
    for line in text.splitlines():
        line = line.strip()
        match = re.fullmatch(r"(#\s?)?(?:export\s+)?([A-Z][A-Z0-9_]+)\s*=\s*(.*)", line)
        if not match:
            notes = [*notes, line.lstrip("# ").strip()][-2:] if line.startswith("#") else []
            continue
        _, name, value = match.groups()
        quoted = re.match(r"(['\"])(.*?)\1", value)
        value, _, side = (quoted[2], "", value[quoted.end():].lstrip(" #")) if quoted else value.partition(" #")
        value = value.strip()
        if ENV_TABOO.fullmatch(name):
            continue
        if re.search(r"your|change|replace|example\.|xxx|<.*>|\.\.\.|\$\{|placeholder|dein", value, re.I):
            value = ""
        # Der Beispielwert gilt oft nur für Docker. Deshalb zeigen, aber nicht von selbst übergeben.
        example = f"Beispiel: {value[:80]}" if value else ""
        fields.append(make_field(name.lower(), name, type_="text", help_=" ".join(n for n in [*notes, side.strip(), example] if n)))
        notes = []
    return unique(fields)


# --- Hilfetext und README ------------------------------------------------------------------------

_OPTION = re.compile(r"^ {1,8}(-{1,2}[A-Za-z0-9][\w-]*(?:[ =](?:<[^>]+>|\[[^\]]+\]|\{[^}]+\}|[A-Z][\w.|/-]*))*(?:(?:, | )-{1,2}[A-Za-z0-9][\w-]*(?:/--[\w-]+)?(?:[ =](?:<[^>]+>|\[[^\]]+\]|\{[^}]+\}|[A-Z][\w.|/-]*))*)*)(?:\s{2,}(.*))?$")
_POSITIONAL = re.compile(r"^ {2,4}([a-zA-Z][\w-]*)(?:\s{2,}(.*))?$")


def from_help(text: str) -> list[dict]:
    """Liest die Ausgabe von „programm --help“ oder denselben Text aus einem README."""
    fields: list[dict] = []
    section, current = "", None
    for line in text.replace("\t", "    ").splitlines():
        line = re.sub(r"^\s*[│|]\s?|\s*[│|]\s*$", "  ", line).rstrip()  # Rahmen von typer/rich
        head = re.match(r"^\s{0,2}(positional arguments|arguments|options|optional arguments|commands)\s*:?\s*$", line.strip(" ─╭╮").lower())
        if head and not line.startswith("    "):
            section, current = head[1], None
            continue
        match = _OPTION.match(line)
        if match:
            names = re.findall(r"(?<![\w-])-{1,2}[A-Za-z0-9][\w-]*", match[1])
            flag, help_ = _best_flag(names), match[2] or ""
            current = None
            if flag.lstrip("-") in ("help", "version", "h", "install-completion", "show-completion"):
                continue
            value = re.search(r"[ =](<[^>]+>|\[[^\]]+\]|\{[^}]+\}|[A-Z][\w.|/-]*)", match[1])
            choices, type_ = None, "switch"
            if value:
                raw = value[1].strip("<>[]")
                type_ = ""
                if raw.startswith("{") or ("|" in raw and raw != raw.upper()):
                    choices = [c for c in re.split(r"[,|]", raw.strip("{}")) if c]
                elif raw.upper() in ("INTEGER", "FLOAT", "INT", "N", "NUMBER"):
                    type_ = "number"
                elif raw.upper() in ("FILE", "FILENAME"):
                    type_ = guess_type(flag, help_)
                    type_ = "file" if type_ == "text" else type_
                elif raw.upper() in ("DIR", "DIRECTORY", "FOLDER"):
                    type_ = "folder"
            default = re.search(r"\[?default[: =]+([^\])\s;]+)", help_, re.I)
            current = make_field(flag.lstrip("-"), flag, type_=type_, help_=help_, choices=choices, default=default[1] if default and type_ != "switch" else None, required="required" in help_.lower())
            fields.append(current)
            continue
        match = _POSITIONAL.match(line) if section in ("positional arguments", "arguments") else None
        if match and match[1] not in ("usage",):
            current = make_field(match[1].lower(), None, help_=match[2] or "", required="optional" not in (match[2] or "").lower())
            fields.append(current)
        elif current and re.match(r"^\s{10,}\S", line):
            current["help"] = f"{current['help']} {line.strip()}".strip()[:300]
        elif line.strip():
            current = None
    return unique(fields)


def code_blocks(readme: str) -> list[str]:
    return [m[1] for m in re.finditer(r"```[^\n]*\n(.*?)```", readme, re.S)]


def from_readme(readme: str, command: str = "") -> list[dict]:
    for block in code_blocks(readme):
        if re.search(r"^\s*(usage|options|optional arguments)\s*:", block, re.I | re.M):
            fields = from_help(block)
            if fields:
                return fields
    # Notlösung: Beispielaufrufe wie „python x.py --input foto.jpg --fast“
    fields = []
    for block in code_blocks(readme):
        for line in block.splitlines():
            if not command or not re.match(rf"\s*\$?\s*(python3? (-m )?|\./|bash |sh |node )?{re.escape(command)}(\s|$)", line):
                continue
            for flag, value in re.findall(r"(?<!\S)(--[a-z][\w-]*)(?:[ =]([^\s-][^\s]*))?", line):
                fields.append(make_field(flag.lstrip("-"), flag, type_="" if value else "switch"))
    return unique(fields)
