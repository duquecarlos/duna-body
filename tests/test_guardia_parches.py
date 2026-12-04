"""BODY-WEB-ESTRUCTURA-1: a test must patch the module that OWNS and READS a name. Patching a
module that only re-imported it (`from .other import X`) silently does nothing at request time,
because the re-importing module's own binding still points at the original object -- exactly the
bug this slice's "no re-export shim, reach shared names as comun.X" rule exists to prevent.

This guard scans every tests/test_*.py module's `patch`/`patch.object` calls that target a body
module's attribute (resolved the same way unittest.mock itself resolves a dotted patch target: the
longest importable module prefix, then getattr for whatever is left) and fails the moment one names
an owner that (a) does not define the attribute at its own top level, or (b) is re-imported by name
into another body/ module, which would make a patch on the real owner miss that module's own copy
of the binding. It also asserts body.web is never imported by a module under body/rutas/ -- the
module boundary this slice's whole move exists to keep one-directional.
"""
from __future__ import annotations

import ast
import functools
import importlib
import importlib.util
import inspect
import re
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._rutas import modulos_con_rutas

REPO_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = REPO_ROOT / "tests"
BODY_DIR = REPO_ROOT / "body"

# Pre-existing re-imports under body/ that would make an outside patch on the name's real owner
# miss (rule (b)), found by the live scan below and unrelated to this slice's move -- allow-listed
# here, one line each, rather than refactored in this slice. Each key is (owner module, name);
# the live scan found none as of BODY-WEB-ESTRUCTURA-1, so this starts empty.
_ALLOWED_REIMPORTS: dict[tuple[str, str], set[str]] = {}


def _iter_test_files():
    return sorted(TESTS_DIR.glob("test_*.py"))


def _iter_body_files():
    return sorted(BODY_DIR.rglob("*.py"))


def _module_name_for(path: Path, root: Path = REPO_ROOT) -> tuple[str, bool]:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    is_init = parts[-1] == "__init__"
    if is_init:
        parts = parts[:-1]
    return ".".join(parts), is_init


def _is_patch_call(node: ast.Call) -> tuple[bool, bool]:
    """(is_patch_object, is_patch_string) for a Call node -- matches `patch(...)`,
    `mock.patch(...)`, `patch.object(...)` and `mock.patch.object(...)` by the called name alone,
    so it is immune to however the module got imported."""
    f = node.func
    if isinstance(f, ast.Attribute) and f.attr == "object":
        inner = f.value
        if (isinstance(inner, ast.Name) and inner.id == "patch") or (
            isinstance(inner, ast.Attribute) and inner.attr == "patch"
        ):
            return True, False
        return False, False
    if isinstance(f, ast.Name) and f.id == "patch":
        return False, True
    if isinstance(f, ast.Attribute) and f.attr == "patch":
        return False, True
    return False, False


def _import_bindings(tree: ast.Module) -> dict[str, str]:
    """Local name -> dotted path, for every name this test file imports from the `body` package
    (direct or aliased) -- the only base names this guard's `patch.object` resolution is in scope
    for (rule's own wording: "<name> resolves to an imported body module")."""
    bindings: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and (
            node.module == "body" or node.module.startswith("body.")
        ):
            for alias in node.names:
                bindings[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "body" or alias.name.startswith("body."):
                    bindings[alias.asname or alias.name.split(".")[0]] = alias.asname or "body"
    return bindings


def _resolve_dotted(path: str):
    """The same resolution unittest.mock itself uses for a string patch target: the longest
    importable module prefix, then plain getattr for whatever is left."""
    parts = path.split(".")
    for i in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:i]))
        except ImportError:
            continue
        for p in parts[i:]:
            obj = getattr(obj, p)
        return obj
    raise ImportError(path)


def _resolve_expr(expr: ast.expr, bindings: dict[str, str]):
    """Resolves a `patch.object(<expr>, ...)` first argument -- an attribute chain such as
    `web.agente_cliente` -- to the real runtime object it names, using `bindings` only for the
    leftmost name. None if that base name is not one of this file's own body-package imports."""
    chain: list[str] = []
    node = expr
    while isinstance(node, ast.Attribute):
        chain.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    base = bindings.get(node.id)
    if base is None:
        return None
    try:
        obj = _resolve_dotted(base)
    except (ImportError, AttributeError):
        return None
    for attr in reversed(chain):
        obj = getattr(obj, attr, None)
        if obj is None:
            return None
    return obj


def _resolve_patch_string(value: str):
    """Owner object and attribute name for a `patch("a.b.c")` string target, body.* only."""
    parts = value.split(".")
    if not parts or parts[0] != "body":
        return None, None
    for i in range(len(parts) - 1, 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:i]))
        except ImportError:
            continue
        owner = obj
        for p in parts[i:-1]:
            owner = getattr(owner, p, None)
            if owner is None:
                break
        else:
            return owner, parts[-1]
    return None, None


def _is_shim_alias_assign(node: ast.Assign) -> bool:
    """True for a top-level `X = comun.Y` / `X = fechas.Z` -- a bare re-binding of another
    module's attribute under a second name. Ruling BODY-WEB-ESTRUCTURA-PLAN-1 rule 3 forbids this
    shape (BODY-WEB-ESTRUCTURA-3): the next mover re-binds again, and a patch on one binding
    misses the other."""
    return (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name))


@functools.lru_cache(maxsize=None)
def _parsed_body_tree(path_str) -> ast.Module | None:
    """One ast.parse per body-tree source file, cached for the lifetime of the test run
    (BODY-GUARDIA-PARCHES-RAPIDA-1): both `_defined_at_top_level` and the re-import index below
    read a module's tree repeatedly across hundreds of patch targets, and re-parsing the same
    unchanged source every time was the O(targets x files) cost this slice exists to remove."""
    try:
        src = Path(path_str).read_text(encoding="utf-8")
    except (TypeError, OSError):
        return None
    try:
        return ast.parse(src)
    except SyntaxError:
        return None


@functools.lru_cache(maxsize=None)
def _defined_at_top_level(module, name: str, strict: bool = False) -> bool:
    """def, class, assignment or import binding at the module's own top level -- read from its
    source (not runtime getattr, which would also find a name only inherited or re-exported).

    strict=True (BODY-WEB-ESTRUCTURA-3) additionally rejects a shim-alias assignment
    (`_is_shim_alias_assign`): a name only ever bound that way is not really defined at this
    module's own top level, it is borrowed from whatever module the alias's value names.

    Cached per (module, name, strict) -- BODY-GUARDIA-PARCHES-RAPIDA-1 -- since hundreds of
    patch targets share the same handful of owner modules."""
    module_file = getattr(module, "__file__", None)
    tree = _parsed_body_tree(module_file)
    if tree is None:
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
        if isinstance(node, ast.Assign):
            if strict and _is_shim_alias_assign(node):
                continue
            if any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return True
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any((alias.asname or alias.name.split(".")[-1]) == name for alias in node.names):
                return True
    return False


def _package_of(mod_name: str, is_init: bool) -> str:
    if is_init:
        return mod_name
    return mod_name.rsplit(".", 1)[0] if "." in mod_name else mod_name


def _resolve_relative_module(importing_module: str, is_init: bool, node: ast.ImportFrom) -> str | None:
    if node.level == 0:
        return node.module
    dotted = "." * node.level + (node.module or "")
    try:
        return importlib.util.resolve_name(dotted, _package_of(importing_module, is_init))
    except ImportError:
        return None


def _reimporters_of_lento(owner_module_name: str, name: str) -> list[str]:
    """The original, uncached per-target scan: every module under body/ (other than the owner
    itself) that does `from <owner> import name`, directly or through a relative import -- a
    patch on the real owner would miss a route call written through one of these modules' own
    copied binding. Kept ONLY as the equivalence oracle for
    ReimportIndexEquivalenceTest (BODY-GUARDIA-PARCHES-RAPIDA-1); `_reimporters_of` below is what
    the guard test actually calls."""
    offenders = []
    for path in _iter_body_files():
        mod_name, is_init = _module_name_for(path)
        if mod_name == owner_module_name:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if _resolve_relative_module(mod_name, is_init, node) != owner_module_name:
                continue
            if any(alias.name == name for alias in node.names):
                offenders.append(mod_name)
    return offenders


def _build_reimport_index_from(files, root: Path) -> dict[tuple[str, str], list[str]]:
    """One pass over FILES (each ast.parse'd through the shared `_parsed_body_tree` cache),
    building (owner_module_name, imported_name) -> [importer module names] for every
    `from <owner> import name` found, directly or through a relative import -- the same
    resolution `_reimporters_of_lento` does per target, done once for every target at once
    (BODY-GUARDIA-PARCHES-RAPIDA-1). ROOT is the package root FILES's module names are computed
    against, so this same function serves both the real body/ tree and a synthetic temp package
    in the equivalence test below."""
    index: dict[tuple[str, str], list[str]] = {}
    for path in files:
        mod_name, is_init = _module_name_for(path, root)
        tree = _parsed_body_tree(str(path))
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            resolved = _resolve_relative_module(mod_name, is_init, node)
            if resolved is None or resolved == mod_name:
                continue
            for imported_name in {alias.name for alias in node.names}:
                index.setdefault((resolved, imported_name), []).append(mod_name)
    return index


@functools.lru_cache(maxsize=None)
def _build_reimport_index() -> dict[tuple[str, str], list[str]]:
    return _build_reimport_index_from(_iter_body_files(), REPO_ROOT)


def _reimporters_of(owner_module_name: str, name: str) -> list[str]:
    """Every module under body/ (other than the owner itself) that does
    `from <owner> import name`, directly or through a relative import -- a patch on the real
    owner would miss a route call written through one of these modules' own copied binding.
    A lookup in the module-level index built once per test run (BODY-GUARDIA-PARCHES-RAPIDA-1),
    instead of `_reimporters_of_lento`'s re-parse of every body/ file per target."""
    return _build_reimport_index().get((owner_module_name, name), [])


def _scan_patch_targets():
    """(test_file, lineno, owner_module_name, attr) for every patch target in tests/ that
    resolves to a body module's attribute."""
    targets = []
    for path in _iter_test_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bindings = _import_bindings(tree)
        rel = str(path.relative_to(REPO_ROOT))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_obj, is_str = _is_patch_call(node)
            if is_obj:
                if len(node.args) < 2:
                    continue
                attr_node = node.args[1]
                if not (isinstance(attr_node, ast.Constant) and isinstance(attr_node.value, str)):
                    continue
                owner = _resolve_expr(node.args[0], bindings)
                attr = attr_node.value
            elif is_str:
                if not node.args:
                    continue
                arg0 = node.args[0]
                if not (isinstance(arg0, ast.Constant) and isinstance(arg0.value, str)):
                    continue
                owner, attr = _resolve_patch_string(arg0.value)
            else:
                continue
            if owner is None or not inspect.ismodule(owner):
                continue
            if not (owner.__name__ == "body" or owner.__name__.startswith("body.")):
                continue
            targets.append((rel, node.lineno, owner.__name__, attr))
    return targets


class PatchTargetGuardTest(unittest.TestCase):
    def test_every_body_patch_targets_the_owning_module(self):
        targets = _scan_patch_targets()
        self.assertGreater(len(targets), 0, "no body-module patch target found -- the scan is broken")

        not_defined = []
        reimported = []
        for test_file, lineno, owner_name, attr in targets:
            owner_mod = importlib.import_module(owner_name)
            if not _defined_at_top_level(owner_mod, attr):
                not_defined.append(f"{test_file}:{lineno} patches {owner_name}.{attr}, but {attr} is not "
                                   f"defined at {owner_name}'s own top level")
            offenders = [m for m in _reimporters_of(owner_name, attr)
                        if m not in _ALLOWED_REIMPORTS.get((owner_name, attr), set())]
            if offenders:
                reimported.append(f"{test_file}:{lineno} patches {owner_name}.{attr}, but "
                                  f"{', '.join(sorted(offenders))} re-import {attr} by name -- a call "
                                  f"through that module's own binding would miss this patch")

        offenders_text = "\n".join(not_defined + reimported)
        self.assertEqual(not_defined, [], f"stale patch target(s):\n{offenders_text}")
        self.assertEqual(reimported, [], f"patch target(s) with a re-importing module:\n{offenders_text}")

    def test_no_test_module_reads_dot_routes_directly(self):
        """BODY-WEB-ESTRUCTURA-1-M: every test that needs the app's real route set reads it
        through tests/_rutas.py's rutas_planas() -- the one place that knows FastAPI 0.162 wraps
        an included router in a non-flattened `_IncludedRouter`. A test file that instead reads
        some object's `.routes` itself would carry its own, independently stale copy of that
        knowledge (as tests/test_web_entry.py, tests/test_agente_registro.py,
        tests/test_asistente_panel.py and tests/test_tutoriales_catalogo.py each did before this
        slice). The one allowed `.routes` read anywhere in a test file is the argument passed
        straight into a `rutas_planas(...)` call, e.g. `rutas_planas(web.app.routes)`."""
        offenders = []
        for path in _iter_test_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            allowed: set[tuple[int, int]] = set()
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                if name != "rutas_planas":
                    continue
                for arg in node.args:
                    for sub in ast.walk(arg):
                        if isinstance(sub, ast.Attribute) and sub.attr == "routes":
                            allowed.add((sub.lineno, sub.col_offset))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Attribute) and node.attr == "routes"
                        and (node.lineno, node.col_offset) not in allowed):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
        self.assertEqual(offenders, [], f"test module(s) reading `.routes` directly: {offenders}")

    def test_rutas_modules_never_import_web(self):
        offenders = []
        for path in sorted((BODY_DIR / "rutas").glob("*.py")):
            mod_name, is_init = _module_name_for(path)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "body.web":
                            offenders.append(mod_name)
                elif isinstance(node, ast.ImportFrom):
                    resolved = _resolve_relative_module(mod_name, is_init, node)
                    if resolved == "body.web":
                        offenders.append(mod_name)
                    elif resolved == "body" and any(a.name == "web" for a in node.names):
                        offenders.append(mod_name)
        self.assertEqual(offenders, [], f"body/rutas/ module(s) importing body.web: {offenders}")


class NoShimAliasGuardTest(unittest.TestCase):
    """BODY-WEB-ESTRUCTURA-3: no top-level assignment in body/web.py or body/rutas/*.py re-binds
    another body module's attribute under a new name. Four such shims survived in body/web.py
    until this slice -- `_static_hash`, `STATIC_HASH`, `static_url` (ESTRUCTURA-1-M) and
    `_short_date` (ESTRUCTURA-2), each `X = comun.Y` -- because the guard that should have caught
    them did not exist."""

    def test_no_top_level_name_aliases_another_body_modules_attribute(self):
        offenders = []
        for path, tree in modulos_con_rutas():
            for node in tree.body:
                if isinstance(node, ast.Assign) and _is_shim_alias_assign(node):
                    target = node.targets[0].id
                    owner = node.value.value.id
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} "
                                      f"{target} = {owner}.{node.value.attr}")
        self.assertEqual(offenders, [], f"shim alias assignment(s): {offenders}")


def _is_module_attr_target(node: ast.Assign) -> bool:
    """True for a top-level `comun.X = ...` / `fechas.Y = ...`: a bare assignment whose TARGET is
    an attribute of another name -- the reverse of `_is_shim_alias_assign`, whose VALUE is the
    attribute. BODY-WEB-ESTRUCTURA-7: body/web.py filled `comun._GRUPOS_EXTRA` this way, right
    after defining its own `TREND_GROUPS`, so that `comun._es_extra_metric` could read it without
    the constant actually moving -- the exact shape ruling BODY-WEB-ESTRUCTURA-1-M forbids
    ("never configure comun's state from web.py at import time"), because the `_RUTA_ACTUAL`
    comparison it was modeled on does not hold: comun owns that contextvar itself and web.py's own
    middleware only sets and resets it per request, it never fills a comun-owned list once at
    import time the way this assignment did."""
    return (len(node.targets) == 1 and isinstance(node.targets[0], ast.Attribute)
            and isinstance(node.targets[0].value, ast.Name))


class NoReverseShimGuardTest(unittest.TestCase):
    """BODY-WEB-ESTRUCTURA-7: no top-level assignment in body/web.py or body/rutas/*.py fills a
    slot on another body module from outside it. Three slices in a row (ESTRUCTURA-4 through -6)
    a worker invented a workaround for a test it could not edit instead of stopping BLOCKED, so
    this guard is absolute -- every test module is in this slice's `touches:`, so there is no
    reader a fix cannot move along with the name."""

    def test_no_top_level_assignment_targets_another_body_modules_attribute(self):
        offenders = []
        for path, tree in modulos_con_rutas():
            for node in tree.body:
                if isinstance(node, ast.Assign) and _is_module_attr_target(node):
                    owner = node.targets[0].value.id
                    attr = node.targets[0].attr
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} "
                                      f"{owner}.{attr} = ...")
        self.assertEqual(offenders, [], f"reverse shim assignment(s) (a module filling another "
                          f"module's slot at import time): {offenders}")


# (defining module, function name) -> allowed to keep the pure-forward shape below.
#
# comun._today_local is the one SANCTIONED shim: kept deliberately so the route clock has its own
# patch point (ESTRUCTURA-1's decision), rather than left for the guard below to flag as the
# exact shape it exists to catch.
#
# comun._turnos_on (the same shape, over db.trabaja_turnos_si) was removed in BODY-WEB-ESTRUCTURA-6:
# every caller now reaches db.trabaja_turnos_si directly, so this allow-list holds only the one
# sanctioned wrapper.
_ALLOWED_FUNCTION_SHIMS: set[tuple[str, str]] = {
    ("body.rutas.comun", "_today_local"),
}


def _route_module_import_bindings(mod_name: str, is_init: bool, tree: ast.Module) -> dict[str, str]:
    """Local name -> dotted path, for every top-level import in a body/ source file, resolved the
    same way Python's own import machinery resolves a relative import. Mirrors _import_bindings
    (which does this for a test file) but for a body/ module: `from .rutas import comun`,
    `from .. import goals`, and `from .baselines import baseline` all become absolute dotted
    paths that _resolve_dotted below can walk, whether the name they bind turns out to be a
    module or a plain attribute."""
    bindings: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            resolved = _resolve_relative_module(mod_name, is_init, node)
            if resolved is None:
                continue
            for alias in node.names:
                bindings[alias.asname or alias.name] = f"{resolved}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "body" or alias.name.startswith("body."):
                    bindings[alias.asname or alias.name.split(".")[0]] = alias.asname or alias.name
    return bindings


def _shim_function_target(node) -> tuple[str, str] | None:
    """(local base name, attr) when NODE is a PURE forwarding wrapper: its body -- a leading
    docstring aside -- is a single `return <name>.<attr>(p1, p2, ...)` whose call arguments are
    exactly its own parameters, unchanged and in the same order. Exactly the shape a re-export
    shim takes when it is a def instead of a bare assignment (BODY-WEB-ESTRUCTURA-5: ESTRUCTURA-4
    built `def _defs(conn): return comun._defs(conn)` in body/web.py after the real move, and the
    assignment-alias guard above does not see a def at all).

    The argument check matters: it is what tells this shape apart from a genuine adapter that
    reshapes its input before forwarding, such as body/web.py's `_batch_date(t, received)`,
    whose body calls `comun._short_date(t, datetime.fromisoformat(received).date())` -- a real
    conversion, not a redirect, even though its own body is also one `return module.attr(...)`
    statement. A shim carries no logic of its own; this is the structural test for that."""
    if node.args.vararg or node.args.kwarg or node.args.kwonlyargs or node.args.posonlyargs:
        return None  # none of the real shims take **kwargs/*args; keep the match exact
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        return None
    call = body[0].value
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)):
        return None
    if call.keywords:
        return None
    params = [a.arg for a in node.args.args]
    if len(call.args) != len(params):
        return None
    if not all(isinstance(a, ast.Name) and a.id == p for a, p in zip(call.args, params)):
        return None
    return call.func.value.id, call.func.attr


class NoShimFunctionGuardTest(unittest.TestCase):
    """BODY-WEB-ESTRUCTURA-5: no top-level function in body/web.py or body/rutas/*.py exists only
    to forward to another body module's function under the same or a different name. A patch on
    the real owner misses a route written through this module's own wrapper, same failure mode as
    the bare-assignment shim NoShimAliasGuardTest already catches -- this guard catches the def
    shape. The one sanctioned wrapper, comun._today_local over fechas.hoy_local, is allow-listed
    by name."""

    def test_no_top_level_function_only_forwards_to_another_body_modules_function(self):
        offenders = []
        for path, tree in modulos_con_rutas():
            mod_name, is_init = _module_name_for(path)
            bindings = _route_module_import_bindings(mod_name, is_init, tree)
            for node in tree.body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                target = _shim_function_target(node)
                if target is None:
                    continue
                base_name, attr = target
                dotted = bindings.get(base_name)
                if dotted is None:
                    continue
                try:
                    owner = _resolve_dotted(dotted)
                except (ImportError, AttributeError):
                    continue
                if not inspect.ismodule(owner):
                    continue
                if (mod_name, node.name) in _ALLOWED_FUNCTION_SHIMS:
                    continue
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno} "
                                  f"def {node.name}(...): return {base_name}.{attr}(...)")
        self.assertEqual(offenders, [], f"shim function(s): {offenders}")


_DUNDER_RE = re.compile(r"^__.+__$")


def _is_route_module_owner(owner_name: str) -> bool:
    return owner_name == "body.web" or owner_name.startswith("body.rutas")


class RouteModuleAttrReadGuardTest(unittest.TestCase):
    """Extends guard (a) beyond patch targets (BODY-WEB-ESTRUCTURA-3): every `name.ATTR` read
    anywhere in tests/, where `name` resolves to body.web or a body.rutas module, must name an
    attribute truly defined at that module's own top level -- not a module dunder such as
    `__file__`, and not a shim alias (_defined_at_top_level with strict=True). A test reading
    `web.STATIC_HASH` after the shim moved to comun.py would otherwise read a stale module-level
    name that import machinery no longer sets, with no guard to say why."""

    def test_every_route_module_attribute_read_is_truly_defined(self):
        targets = []
        for path in _iter_test_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            bindings = _import_bindings(tree)
            rel = str(path.relative_to(REPO_ROOT))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute):
                    continue
                base = node.value
                if not isinstance(base, ast.Name):
                    continue
                dotted = bindings.get(base.id)
                if dotted is None:
                    continue
                try:
                    owner = _resolve_dotted(dotted)
                except (ImportError, AttributeError):
                    continue
                if not inspect.ismodule(owner):
                    continue
                if not _is_route_module_owner(owner.__name__):
                    continue
                if _DUNDER_RE.match(node.attr):
                    continue
                targets.append((rel, node.lineno, owner.__name__, node.attr))

        self.assertGreater(len(targets), 0, "no body.web/body.rutas attribute read found -- the scan is broken")
        offenders = []
        for rel, lineno, owner_name, attr in targets:
            owner_mod = importlib.import_module(owner_name)
            if not _defined_at_top_level(owner_mod, attr, strict=True):
                offenders.append(f"{rel}:{lineno} reads {owner_name}.{attr}, not defined at its own top level")
        self.assertEqual(offenders, [], f"stale attribute read(s):\n" + "\n".join(offenders))


def _is_weekday_call(node) -> bool:
    """True for a bare `<x>.weekday()` call: no args, no keywords."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "weekday"
            and not node.args and not node.keywords)


def _is_weekday_based_offset(node) -> bool:
    """True for `<x>.weekday()` alone, or `<x>.weekday() + <n>` / `<n> + <x>.weekday()` -- the
    "N days before/after this week's Monday" shape body/vida_export.py's old "last full week"
    default used (`today.weekday() + 7`), which the narrower weekday()-only match below used to
    miss entirely (BODY-TIER1-LIMPIEZA-1)."""
    if _is_weekday_call(node):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_weekday_call(node.left) or _is_weekday_call(node.right)
    return False


def _timedelta_weekday_offset(call: ast.Call) -> bool:
    """True for `timedelta(<weekday-based offset>)` or `timedelta(days=<weekday-based offset>)`
    -- both the positional and the `days=` keyword form."""
    if not (isinstance(call.func, ast.Name) and call.func.id == "timedelta"):
        return False
    if len(call.args) == 1 and not call.keywords:
        return _is_weekday_based_offset(call.args[0])
    if not call.args and len(call.keywords) == 1 and call.keywords[0].arg == "days":
        return _is_weekday_based_offset(call.keywords[0].value)
    return False


def _is_week_monday_subtraction(node: ast.BinOp) -> bool:
    """True for `<x> - timedelta(<x>.weekday())`, `<x> - timedelta(<x>.weekday() + <n>)`, and
    their `timedelta(days=...)` keyword forms -- the open-coded "Monday of x's week" (or N days
    off it) shape body/fechas.py's lunes_de() now owns (BODY-CALIDAD-1, widened BODY-TIER1-
    LIMPIEZA-1). Matches on the right operand's shape alone, not on the left operand matching
    EXPR -- the only site that would miss by requiring that equality is body/demo.py's
    `all_days[0] - timedelta(all_days[0].weekday())`, which this is written to catch too."""
    if not isinstance(node.op, ast.Sub):
        return False
    right = node.right
    return isinstance(right, ast.Call) and _timedelta_weekday_offset(right)


class NoOpenCodedWeekMondayGuardTest(unittest.TestCase):
    """BODY-CALIDAD-1: body/fechas.py's lunes_de(d) is the one place "Monday of d's week" is
    computed; no other body/ module re-derives it with `d - timedelta(d.weekday())` or the same
    shape offset by N days (BODY-TIER1-LIMPIEZA-1 widened the match to also catch that offset
    form -- body/vida_export.py no longer needs an allowlist exemption: its own two open-coded
    sites were both replaced by fechas.lunes_de() in that slice)."""

    def test_no_module_open_codes_week_monday_outside_fechas(self):
        offenders = []
        for path in _iter_body_files():
            if path.name == "fechas.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.BinOp) and _is_week_monday_subtraction(node):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
        self.assertEqual(offenders, [], f"open-coded week-Monday subtraction(s) outside fechas.py: {offenders}")


class ReimportIndexEquivalenceTest(unittest.TestCase):
    """BODY-GUARDIA-PARCHES-RAPIDA-1: proves the module-level index `_reimporters_of` now reads
    from returns exactly what the original, uncached per-target scan (`_reimporters_of_lento`)
    returns, so the speed-up changes no assertion or message in PatchTargetGuardTest."""

    def test_index_matches_the_old_per_target_scan_on_a_real_sample(self):
        pairs = sorted({(owner_name, attr) for _, _, owner_name, attr in _scan_patch_targets()})
        sample = pairs[:30]
        self.assertEqual(len(sample), 30, "fewer than 30 distinct (owner, attr) patch targets -- widen the sample")
        for owner_name, attr in sample:
            fast = sorted(_reimporters_of(owner_name, attr))
            slow = sorted(_reimporters_of_lento(owner_name, attr))
            self.assertEqual(fast, slow, f"{owner_name}.{attr}: index={fast!r} != per-target scan={slow!r}")

    def test_index_finds_a_relative_import_in_a_synthetic_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "pkg"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "owner.py").write_text("y = 1\n", encoding="utf-8")
            (pkg / "importer.py").write_text("from .owner import y\n", encoding="utf-8")

            files = [pkg / "__init__.py", pkg / "owner.py", pkg / "importer.py"]
            index = _build_reimport_index_from(files, root)

            self.assertEqual(index.get(("pkg.owner", "y")), ["pkg.importer"])


if __name__ == "__main__":
    unittest.main()
