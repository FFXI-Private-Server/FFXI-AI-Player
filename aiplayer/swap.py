"""New logic for AI players who are in the game, without logging them out.

`keeper.py refresh` asks each program to do this. The changed files are loaded on the side and checked; nothing has happened
if that fails. Then everyone holds still for a moment while the functions of the live classes are replaced. What they know, who
they are with and what they were told stays, because the objects stay. If they stumble over the new logic, the old comes back.

What this can't change: the loop in Player.run and what a login sets up. A new attribute therefore needs a default in its class.
"""
import ast
import functools
import json
import logging
import sys
import threading
import time
import types
from pathlib import Path

log = logging.getLogger("swap")
HERE = Path(__file__).resolve().parent
PACKAGE = __package__
WATCHED = 10                # seconds to see how they do with the new logic
TOO_MANY = 2                # that many mishaps in this time, and the old logic comes back


class Refused(Exception):
    """The new files don't fit into the running program."""


class Pause:
    """Lets everyone finish what they are doing right now, and nobody start something new."""

    def __init__(self):
        self.change, self.busy, self.held = threading.Condition(), 0, False

    def __enter__(self):
        with self.change:
            while self.held:
                self.change.wait(5)
            self.busy += 1

    def __exit__(self, *_):
        with self.change:
            self.busy -= 1
            self.change.notify_all()

    def hold(self, seconds=5.0):
        with self.change:
            self.held = True
            if self.change.wait_for(lambda: not self.busy, seconds):
                return True
            self.held = False
            self.change.notify_all()
            return False

    def go_on(self):
        with self.change:
            self.held = False
            self.change.notify_all()


PAUSE = Pause()
one_at_a_time = threading.Lock()


def read(folder=HERE):
    return {p.stem: p.read_text() for p in sorted(folder.glob("*.py")) if p.stem not in ("__init__", "swap")}


loaded = read()             # what this program runs


# ---- loading on the side ----

def imports(tree):
    """[(module, name, name here)] of what comes from this package at the top of a file. The module is None for `from . import x`."""
    return [(node.module, a.name, a.asname or a.name) for node in tree.body if isinstance(node, ast.ImportFrom) and node.level == 1 for a in node.names]


def in_order(trees):
    """The files so that each comes after those it takes from."""
    found = []

    def visit(name, above=()):
        if name in found or name in above or name not in trees:
            return
        for module, what, _ in imports(trees[name]):
            visit(module or what, (*above, name))
        found.append(name)
    for name in trees:
        visit(name)
    return found


def load_aside(sources, package):
    """{file: its new module}, not connected to anything that runs."""
    trees = {name: ast.parse(text, f"{name}.py") for name, text in sources.items()}
    aside = f"_new_{package}_{time.monotonic_ns()}"
    top = types.ModuleType(aside)
    top.__path__ = []
    sys.modules[aside] = top
    try:
        for key, module in [(k, m) for k, m in sys.modules.items() if k.startswith(package + ".") and m]:
            name = key[len(package) + 1:]
            if name not in sources and "." not in name:
                sys.modules[f"{aside}.{name}"] = module
                setattr(top, name, module)
        fresh = {}
        for name in in_order(trees):
            module = types.ModuleType(f"{package}.{name}")
            module.__package__, module.__file__ = aside, str(HERE / f"{name}.py")
            del module.__spec__
            exec(compile(trees[name], module.__file__, "exec"), module.__dict__)
            sys.modules[f"{aside}.{name}"] = fresh[name] = module
            setattr(top, name, module)
        return fresh
    finally:
        for key in [k for k in sys.modules if k == aside or k.startswith(aside + ".")]:
            del sys.modules[key]


# ---- comparing ----

def pieces(tree):
    """{name: how it is written} for everything a file defines at its top, and the names that loose lines there use."""
    found, loose = {}, []
    for node in tree.body:
        names = [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else [
            n.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []) for n in ast.walk(t) if isinstance(n, ast.Name)]
        for name in names:
            found[name] = found.get(name, ()) + (node,)
        if not names and not isinstance(node, (ast.Import, ast.ImportFrom, ast.Expr)) or isinstance(node, ast.Expr) and not isinstance(node.value, ast.Constant):
            loose.append(node)
    return found, loose


def used(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def written(nodes):
    return [ast.dump(n) for n in nodes]


def changed_names(old, new, outside=()):
    """The names in a file that are written differently, or use one that is."""
    (before, loose_before), (after, loose_after) = pieces(old), pieces(new)
    changed = set(outside) | {n for n in after if written(after[n]) != written(before.get(n, ()))}
    if written(loose_before) != written(loose_after):
        changed |= {n for node in loose_after for n in used(node)}
    while True:
        more = {n for n, nodes in after.items() if n not in changed and any(used(node) & changed for node in nodes)}
        if not more:
            return changed
        changed |= more


def set_at_login(tree):
    """{class: names of the attributes that only __init__ or a reset gives it}"""
    found = {}
    for c in tree.body:
        if isinstance(c, ast.ClassDef):
            found[c.name] = {t.attr for f in c.body if isinstance(f, ast.FunctionDef) and (f.name == "__init__" or f.name.endswith("_reset"))
                             for t in ast.walk(f) if isinstance(t, ast.Attribute) and isinstance(t.ctx, ast.Store) and isinstance(t.value, ast.Name) and t.value.id == "self"}
    return found


def check(name, old, new, module, fresh):
    """Raises Refused if objects made by the old file couldn't live with the new one."""
    before, after = set_at_login(old), set_at_login(new)
    for title, cls in vars(fresh).items():
        have = vars(module).get(title)
        if not isinstance(cls, type) or cls.__module__ != module.__name__ or not isinstance(have, type):
            continue
        missing = sorted(a for a in after.get(title, set()) - before.get(title, set()) if not hasattr(cls, a))
        if missing:
            raise Refused(f"{name}.py: {title}.{missing[0]} is only set at login; give it a default in the class")
        if vars(cls).get("__slots__") != vars(have).get("__slots__") or list(getattr(cls, "__dataclass_fields__", ())) != list(getattr(have, "__dataclass_fields__", ())):
            raise Refused(f"{name}.py: {title} has other fields")


# ---- replacing ----

class Swap:
    """Moves what a new module defines into the live one."""

    def __init__(self, classes):
        self.classes = classes      # {new class: the live one}

    def rebind(self, value, new, live):
        """The same function, but one that looks things up in the live module."""
        if isinstance(value, types.FunctionType):
            if value.__globals__ is not new:
                return value
            for cell in value.__closure__ or ():
                try:
                    inside = cell.cell_contents
                except ValueError:
                    continue
                cell.cell_contents = self.classes.get(inside, inside) if isinstance(inside, type) else self.rebind(inside, new, live)
            again = types.FunctionType(value.__code__, live, value.__name__, value.__defaults__, value.__closure__)
            again.__kwdefaults__, again.__qualname__, again.__module__, again.__doc__ = value.__kwdefaults__, value.__qualname__, value.__module__, value.__doc__
            again.__dict__.update({k: v for k, v in value.__dict__.items() if k != "__wrapped__"})
            return again
        if isinstance(value, (staticmethod, classmethod)):
            return type(value)(self.rebind(value.__func__, new, live))
        if isinstance(value, property):
            return property(*(self.rebind(f, new, live) for f in (value.fget, value.fset, value.fdel)), value.__doc__)
        if isinstance(value, functools.cached_property):
            again = functools.cached_property(self.rebind(value.func, new, live))
            again.attrname = value.attrname
            return again
        if isinstance(value, functools._lru_cache_wrapper):
            return functools.lru_cache(**value.cache_parameters())(self.rebind(value.__wrapped__, new, live))
        return value

    def put(self, have, value):
        """Changes a live function from the inside if that is possible, so that whoever holds on to it gets the new one too."""
        if isinstance(have, types.FunctionType) and isinstance(value, types.FunctionType) and have.__globals__ is value.__globals__:
            plain = [not f.__closure__ or f.__code__.co_freevars == ("__class__",) for f in (have, value)]
            if all(plain) and have.__code__.co_freevars == value.__code__.co_freevars:
                have.__code__, have.__defaults__, have.__kwdefaults__, have.__doc__ = value.__code__, value.__defaults__, value.__kwdefaults__, value.__doc__
                return have
        return value

    def renew(self, cls, live_cls, new, live, same):
        """Gives the live class what the new one has. `same`: names of methods that are written as before."""
        ours, theirs = vars(live_cls), vars(cls)
        for key in [k for k in ours if k not in theirs and not (k.startswith("__") and k.endswith("__"))]:
            delattr(live_cls, key)
        for key, value in list(theirs.items()):
            if key in ("__dict__", "__weakref__", "__module__", "__qualname__", "__slots__", "__annotations__", "__annotate_func__", "__annotations_cache__", "__annotate__") or isinstance(value, (types.MemberDescriptorType, types.GetSetDescriptorType)):
                continue
            if key in same and isinstance(value, (functools._lru_cache_wrapper, functools.cached_property)):
                continue                    # keeps what it has worked out
            value = self.rebind(value, new, live)
            fixed = self.put(ours.get(key), value)
            if fixed is not ours.get(key) or not isinstance(fixed, types.FunctionType):
                setattr(live_cls, key, fixed)
        bases = tuple(self.classes.get(b, b) for b in cls.__bases__)
        if live_cls is not cls and bases != live_cls.__bases__:
            live_cls.__bases__ = bases

    def module(self, new_module, live_module, old, tree, changed):
        new, live = vars(new_module), vars(live_module)
        given = {here for _, _, here in imports(tree)}
        methods = {}
        for source, side in ((old, 0), (tree, 1)):
            for c in source.body:
                if isinstance(c, ast.ClassDef):
                    methods.setdefault(c.name, ({}, {}))[side].update({f.name: f for f in c.body if isinstance(f, ast.FunctionDef)})
        for name, value in list(new.items()):
            if name.startswith("__") and name.endswith("__") and name != "__doc__" or name in given:
                continue
            if isinstance(value, type) and value.__module__ == live_module.__name__:
                before, after = methods.get(name, ({}, {}))
                same = {k for k in after if k in before and ast.dump(before[k]) == ast.dump(after[k]) and not used(after[k]) & (changed - {name})}
                self.renew(value, self.classes.get(value, value), new, live, same)
                live[name] = self.classes.get(value, value)
            elif isinstance(value, (types.FunctionType, functools._lru_cache_wrapper)):
                if name in changed or name not in live or isinstance(value, types.FunctionType):
                    live[name] = self.put(live.get(name), self.rebind(value, new, live))
            elif name in changed or name not in live:
                live[name] = value          # an unchanged table or lock stays the one everybody uses
        return new, live


def replace(sources, running, package=PACKAGE, pause=PAUSE):
    """Brings the running program to these sources. `running` is what it has, and is brought up to date. Returns the changed files."""
    changed = [n for n, text in sources.items() if text != running.get(n)]
    # Files nobody has imported yet are simply new when somebody does
    changed = [n for n in changed if f"{package}.{n}" in sys.modules or n not in running]
    if not changed:
        return []
    trees = {n: ast.parse(sources[n]) for n in sources}
    olds = {n: ast.parse(running.get(n, "")) for n in changed}
    try:
        fresh = load_aside({n: sources[n] for n in changed}, package)
    except Exception as e:
        raise Refused(f"the new files don't load: {type(e).__name__}: {e}") from e
    names = {}                              # file -> what is different in it
    for n in in_order({n: trees[n] for n in changed}):
        outside = {here for module, what, here in imports(trees[n]) if what in names.get(module, ())}
        names[n] = changed_names(olds[n], trees[n], outside)
    classes = {}
    for n in changed:
        live = sys.modules.get(f"{package}.{n}")
        if live:
            check(n, olds[n], trees[n], live, fresh[n])
            classes |= {c: vars(live)[t] for t, c in vars(fresh[n]).items() if isinstance(c, type) and c.__module__ == live.__name__ and isinstance(vars(live).get(t), type)}
    for new, live in classes.items():
        try:
            type("Try", tuple(classes.get(b, b) for b in new.__bases__), {})
        except TypeError as e:
            raise Refused(f"{live.__name__} can't be built like that: {e}") from e
    if not pause.hold():
        raise Refused("someone is in the middle of something long; try again")
    try:
        swap, stale = Swap(classes), []
        for n in in_order({n: trees[n] for n in changed}):
            live = sys.modules.get(f"{package}.{n}")
            if not live:
                live = types.ModuleType(f"{package}.{n}")
                live.__package__, live.__file__ = package, fresh[n].__file__
                sys.modules[f"{package}.{n}"] = live
                setattr(sys.modules[package], n, live)
            stale.append(swap.module(fresh[n], live, olds[n], trees[n], names[n]))
        # Everyone who took something from a changed file by name takes it again
        for n, tree in trees.items():
            live = sys.modules.get(f"{package}.{n}")
            for module, what, here in imports(tree) if live else ():
                source = sys.modules.get(f"{package}.{module}") if module else None
                if source and what in vars(source):
                    vars(live)[here] = vars(source)[what]
        for new, live in stale:             # for what still looks things up in the new module, like a function in a table
            new.update({k: v for k, v in live.items() if not k.startswith("__")})
        running.update({n: sources[n] for n in changed})
    finally:
        pause.go_on()
    return changed


# ---- in a running program ----

def refresh(players=(), report=None):
    """Takes on the newest files. Writes to `report` how it went, and goes back if the players stumble."""
    def tell(**words):
        if report:
            partial = report.with_suffix(".part")
            partial.write_text(json.dumps(words))
            partial.replace(report)
    if not one_at_a_time.acquire(blocking=False):
        return
    try:
        before, began = dict(loaded), time.monotonic()
        try:
            changed = replace(read(), loaded)
        except Refused as e:
            log.warning("keeps the old logic: %s", e)
            return tell(done=True, ok=False, text=str(e))
        except Exception as e:
            log.exception("could not take on the new logic")
            return tell(done=True, ok=False, text=f"{type(e).__name__}: {e}")
        if not changed:
            return tell(done=True, ok=True, text="has the newest logic already")
        log.info("new logic without logging out: %s", ", ".join(changed))
        tell(done=not players, ok=True, text=", ".join(changed))
        while players and time.monotonic() - began < WATCHED:
            time.sleep(0.5)
            if sum(t > began for p in players for t in p.mishaps) >= TOO_MANY:
                replace(before, loaded)
                log.warning("they stumbled over the new logic, so the old is back")
                return tell(done=True, ok=False, text="stumbled over the new logic; the old is back. The log says why")
        if players:
            tell(done=True, ok=True, text=", ".join(changed))
    except Exception:
        log.exception("could not go back to the old logic")
        tell(done=True, ok=False, text="could not go back to the old logic; see the log")
    finally:
        one_at_a_time.release()
