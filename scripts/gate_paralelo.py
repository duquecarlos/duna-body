"""Parallel runner for body-app's gate (BODY-GATE-RAPIDO-1): the SAME whole suite the serial
gate (`python -m unittest discover tests -t .`) runs, split across concurrent subprocesses so
it keeps every test and loses most of its wall-clock. Standard library only.

Usage (from the repository root):

    .venv/Scripts/python.exe scripts/gate_paralelo.py --grupo k/G [--procesos N]
    .venv/Scripts/python.exe scripts/gate_paralelo.py --grupo k/G --plan [--procesos N]
    .venv/Scripts/python.exe scripts/gate_paralelo.py --modulos a,b,c [--procesos N]
    .venv/Scripts/python.exe scripts/gate_paralelo.py --relacionados [--base <ref>]
    .venv/Scripts/python.exe scripts/gate_paralelo.py --estado

Each `--grupo k/G` call runs group k of G (1-indexed) in one foreground call: every module in
that group runs as its own `sys.executable -m unittest tests.<modulo>` subprocess (a module is
never split), up to `--procesos` of them at once. The whole gate is groups 1..G, each its own
foreground call; summing every group's printed "corridas" over all G calls and comparing that
sum to any one call's printed "esperado" is how the whole suite is reconciled against the same
count the serial gate uses.

`--relacionados` is Body's application of Main's gate-changed-only-v1 contract
(ORCH-GATE-CHANGED-ONLY-1, BODY-GATE-CAMBIADOS-1): while a slice iterates, it selects and runs
only the test modules related to what changed since `--base` (default: `git merge-base main
HEAD`), never the whole suite. A changed source file with no related test is printed as "SIN
TEST RELACIONADO" and the call exits 4 even when every selected module is green.

`--grupo k/G` records one green line per group in the git COMMON dir's `body-gate-verde.jsonl`
(shared by every worktree) when that group is green on a clean tree; a later `--grupo k/G` call
on the same clean tree whose discover count has not moved prints "YA VERDE" and exits 0 without
running (`--forzar` runs it anyway). `--estado` reports, for the current clean tree, whether
every one of some G groups is recorded green (a full green gate on this tree).
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from statistics import median

# The host is Ubuntu 24.04.4, whose `python3` is 3.12 (deploy/host/README.md ~270). On 6 Dec 2026
# Trends was down on the host while this gate was green: the gate ran on this PC's 3.13, which
# silently disagreed with 3.12 on a `statistics.quantiles` call (BODY-GATE-PYTHON-SERVIDOR-1). A
# green gate must be measured on the server's own Python, so this is checked, not advisory.
PYTHON_SERVIDOR = (3, 12)

DEFAULT_PROCESSES = 6

TESTS_DIRNAME = "tests"
TIEMPOS_PATH = Path(TESTS_DIRNAME) / "_tiempos_gate.json"

# SOLO: modules that may never run beside another process, one reason each. Found empty by the
# static audit in BODY-GATE-RAPIDO-1 (every test module keeps its state inside the per-process
# BODY_HOME tests/_isolate.py already builds; no fixed port is ever bound, no lock or path
# outside that home is shared) and confirmed by two green whole-suite runs of this runner
# (ruling 4). A module earns a place here only if it is red beside others and the reason is a
# real shared resource this runner may not fix by editing the test.
SOLO: list[str] = []


def _tests_dir() -> Path:
    return Path(TESTS_DIRNAME)


def discover_modules() -> list[str]:
    return sorted(p.stem for p in _tests_dir().glob("test_*.py"))


def discover_total_count() -> int:
    suite = unittest.defaultTestLoader.discover(TESTS_DIRNAME, top_level_dir=".")
    return suite.countTestCases()


def module_expected_count(modulo: str) -> int:
    suite = unittest.defaultTestLoader.loadTestsFromName(f"{TESTS_DIRNAME}.{modulo}")
    return suite.countTestCases()


def load_tiempos(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}


def weight_for(modulo: str, tiempos: dict) -> float:
    if modulo in tiempos:
        return tiempos[modulo]
    known = list(tiempos.values())
    return median(known) if known else 1.0


def lpt_pack(items: list[tuple[str, float]], bins: int) -> list[list[str]]:
    """Longest-first onto the least-loaded bin; deterministic for a fixed input order."""
    buckets: list[list[str]] = [[] for _ in range(bins)]
    loads = [0.0] * bins
    ordenado = sorted(items, key=lambda kv: (-kv[1], kv[0]))
    for nombre, peso in ordenado:
        destino = min(range(bins), key=lambda i: (loads[i], i))
        buckets[destino].append(nombre)
        loads[destino] += peso
    return buckets


def build_groups(modulos: list[str], tiempos: dict, n_grupos: int) -> list[list[str]]:
    items = [(m, weight_for(m, tiempos)) for m in modulos]
    return lpt_pack(items, n_grupos)


def group_wall_estimate(modulos_grupo: list[str], tiempos: dict, n_procesos: int) -> float:
    paralelos = [m for m in modulos_grupo if m not in SOLO]
    solos = [m for m in modulos_grupo if m in SOLO]
    makespan = 0.0
    if paralelos:
        items = [(m, weight_for(m, tiempos)) for m in paralelos]
        bins = lpt_pack(items, min(n_procesos, len(paralelos)))
        pesos = {m: weight_for(m, tiempos) for m in paralelos}
        makespan = max(sum(pesos[m] for m in b) for b in bins)
    serial = sum(weight_for(m, tiempos) for m in solos)
    return makespan + serial


_RAN_RE = re.compile(r"Ran (\d+) tests? in [\d.]+s")
_FAIL_HEADER_RE = re.compile(r"^(FAIL|ERROR): (.+)$")


def _parse_resultado(salida: str) -> tuple[int, bool, list[str]]:
    m = _RAN_RE.search(salida)
    tests_run = int(m.group(1)) if m else 0
    ok = "OK" in salida.splitlines()[-1:] or re.search(r"^OK\b", salida, re.MULTILINE) is not None
    fallas: list[str] = []
    lineas = salida.splitlines()
    i = 0
    while i < len(lineas):
        header = _FAIL_HEADER_RE.match(lineas[i])
        if header:
            tipo, id_test = header.group(1), header.group(2)
            # unittest prints a "----" separator right after the header too, so the real
            # traceback body sits BETWEEN that opening separator and the next one.
            j = i + 1
            if j < len(lineas) and lineas[j].startswith("---------"):
                j += 1
            ultima = ""
            while j < len(lineas) and not lineas[j].startswith("---------"):
                if lineas[j].strip():
                    ultima = lineas[j]
                j += 1
            fallas.append(f"{tipo}: {id_test} -- {ultima.strip()}")
            i = j
        else:
            i += 1
    return tests_run, ok and not fallas, fallas


def run_modulo(modulo: str) -> dict:
    inicio = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", f"{TESTS_DIRNAME}.{modulo}"],
        capture_output=True, text=True,
    )
    segundos = time.perf_counter() - inicio
    salida = proc.stdout + proc.stderr
    tests_run, ok, fallas = _parse_resultado(salida)
    if proc.returncode != 0:
        ok = False
    return {
        "modulo": modulo, "ok": ok, "tests": tests_run, "segundos": segundos,
        "fallas": fallas, "returncode": proc.returncode,
    }


def run_pool(modulos: list[str], n_procesos: int) -> list[dict]:
    if not modulos:
        return []
    from concurrent.futures import ThreadPoolExecutor, as_completed
    resultados = []
    with ThreadPoolExecutor(max_workers=max(1, n_procesos)) as ex:
        futuros = {ex.submit(run_modulo, m): m for m in modulos}
        for fut in as_completed(futuros):
            r = fut.result()
            _print_linea_modulo(r)
            resultados.append(r)
    return resultados


def run_serial(modulos: list[str]) -> list[dict]:
    resultados = []
    for m in modulos:
        r = run_modulo(m)
        _print_linea_modulo(r)
        resultados.append(r)
    return resultados


def _print_linea_modulo(r: dict) -> None:
    estado = "ok" if r["ok"] else "ROJO"
    print(f"[{estado}] {r['modulo']}  {r['tests']} tests  {r['segundos']:.2f}s", flush=True)


def _run_module_set(modulos: list[str], n_procesos: int) -> list[dict]:
    paralelos = [m for m in modulos if m not in SOLO]
    solos = [m for m in modulos if m in SOLO]
    resultados = run_pool(paralelos, n_procesos)
    resultados += run_serial(solos)
    return resultados


def _reconciliar_y_reportar(modulos: list[str], resultados: list[dict], wall: float) -> int:
    por_modulo = {r["modulo"]: r for r in resultados}
    esperado_total = 0
    corridas_total = 0
    descuadres: list[tuple[str, int, int]] = []
    faltantes: list[str] = []

    for m in modulos:
        esperado_m = module_expected_count(m)
        esperado_total += esperado_m
        r = por_modulo.get(m)
        if r is None:
            faltantes.append(m)
            continue
        corridas_total += r["tests"]
        if r["tests"] != esperado_m:
            descuadres.append((m, esperado_m, r["tests"]))

    print(f"esperado={esperado_total} corridas={corridas_total} modulos={len(modulos)} wall-clock={wall:.2f}s")

    rojos = [r for r in resultados if not r["ok"]]
    ok = not faltantes and not descuadres and not rojos

    if faltantes:
        print(f"modulos que nunca reportaron: {', '.join(faltantes)}")
    for m, esperado_m, corridas_m in descuadres:
        print(f"descuadre en {m}: esperado {esperado_m}, corrieron {corridas_m}")
    if rojos:
        for r in rojos:
            for falla in r["fallas"]:
                print(f"  {r['modulo']}: {falla}")
            if not r["fallas"]:
                print(f"  {r['modulo']}: returncode={r['returncode']} (sin fallas parseadas)")
    return 0 if ok else 1


def _merge_tiempos_salida(path: Path, resultados: list[dict]) -> None:
    existentes = {}
    if path.exists():
        try:
            existentes_raw = json.loads(path.read_text(encoding="utf-8"))
            existentes = {k: v for k, v in existentes_raw.items()}
        except (OSError, ValueError):
            existentes = {}
    else:
        existentes = {}
    for r in resultados:
        existentes[r["modulo"]] = round(r["segundos"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existentes, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# -- gate-changed-only-v1 (BODY-GATE-CAMBIADOS-1): selection, the green record, --estado -------

REGISTRO_VERDE_NOMBRE = "body-gate-verde.jsonl"


def _git(args: list[str]) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True)
    return proc.stdout.strip()


def git_merge_base(a: str, b: str) -> str:
    return _git(["merge-base", a, b])


def git_status_porcelain() -> str:
    return _git(["status", "--porcelain"])


def git_tree_sha(ref: str = "HEAD") -> str:
    return _git(["rev-parse", f"{ref}^{{tree}}"])


def git_common_dir() -> Path:
    salida = _git(["rev-parse", "--git-common-dir"])
    ruta = Path(salida)
    return ruta if ruta.is_absolute() else Path(os.getcwd()) / ruta


def git_diff_names(base: str) -> list[str]:
    salida = _git(["diff", "--name-only", f"{base}...HEAD"])
    return [l for l in salida.splitlines() if l.strip()]


def git_uncommitted_modified() -> list[str]:
    salida = _git(["diff", "--name-only", "HEAD"])
    return [l for l in salida.splitlines() if l.strip()]


def git_untracked() -> list[str]:
    salida = _git(["ls-files", "--others", "--exclude-standard"])
    return [l for l in salida.splitlines() if l.strip()]


def changed_files(base: str) -> list[str]:
    vistos = set(git_diff_names(base)) | set(git_uncommitted_modified()) | set(git_untracked())
    return sorted(v.replace("\\", "/") for v in vistos if v.strip())


def _registro_path() -> Path:
    return git_common_dir() / REGISTRO_VERDE_NOMBRE


def leer_registros_verdes(ruta: Path) -> list[dict]:
    if not ruta.exists():
        return []
    registros = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if not linea.strip():
            continue
        try:
            registros.append(json.loads(linea))
        except ValueError:
            continue
    return registros


def append_registro_verde(ruta: Path, registro: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a", encoding="utf-8") as f:
        f.write(json.dumps(registro, sort_keys=True) + "\n")


def _importes_de(texto: str) -> set[str]:
    """Dotted names a test module imports directly: `import a.b`, `from a.b import c`
    (adds both `a.b` and `a.b.c`) and `from a import b` (adds `a.b`) -- never the transitive
    closure, by construction: only names the AST of this one file names."""
    try:
        arbol = ast.parse(texto)
    except SyntaxError:
        return set()
    dotted: set[str] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                dotted.add(alias.name)
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.module:
                dotted.add(nodo.module)
                for alias in nodo.names:
                    dotted.add(f"{nodo.module}.{alias.name}")
    return dotted


def _modulos_por_stem(stem: str, universo: set[str]) -> set[str]:
    prefijo = f"test_{stem}"
    return {m for m in universo if m.startswith(prefijo)}


def cargar_fuentes_de_tests(universo: list[str]) -> tuple[dict[str, str], dict[str, set[str]]]:
    fuentes: dict[str, str] = {}
    importes: dict[str, set[str]] = {}
    for m in universo:
        ruta = _tests_dir() / f"{m}.py"
        try:
            texto = ruta.read_text(encoding="utf-8")
        except OSError:
            texto = ""
        fuentes[m] = texto
        importes[m] = _importes_de(texto)
    return fuentes, importes


# A non-python path outside body/, tests/ and scripts/ that still uses the basename rule
# (ruling 1): docs/DESIGN.md is a design-rules file Main's contract calls out by name.
RUTAS_IGNORADAS_SALVO_BASENAME = {"docs/DESIGN.md"}


def classify_path(
    path_str: str,
    universo: set[str],
    fuentes: dict[str, str],
    importes: dict[str, set[str]],
) -> tuple[str, set[str]]:
    """Returns (kind, selected modules). kind is one of:
    "seleccionado" (selected modules is non-empty), "ignorado" (outside body/tests/scripts,
    not a called-out exception), "no_test" (a changed tests/ file that is not a test module --
    not an orphan), "huerfano" (a source file whose selection came up empty -- an orphan)."""
    ruta = PurePosixPath(path_str)
    primero = ruta.parts[0] if ruta.parts else ""
    if primero not in ("body", "tests", "scripts") and path_str not in RUTAS_IGNORADAS_SALVO_BASENAME:
        return "ignorado", set()

    if primero == "tests":
        if len(ruta.parts) == 2 and ruta.name.startswith("test_") and ruta.suffix == ".py":
            stem = ruta.stem
            if stem in universo:
                return "seleccionado", {stem}
        return "no_test", set()

    seleccion: set[str] = set()
    if ruta.suffix == ".py" and primero in ("body", "scripts"):
        if primero == "body":
            dotted = ".".join(ruta.with_suffix("").parts)
            for stem, imp in importes.items():
                if dotted in imp:
                    seleccion.add(stem)
        seleccion |= _modulos_por_stem(ruta.stem, universo)
    else:
        basename = ruta.name
        seleccion |= {stem for stem, texto in fuentes.items() if basename and basename in texto}
        if len(ruta.parts) >= 2 and ruta.parts[0] == "body" and ruta.parts[1] == "i18n":
            if "test_i18n_paridad" in universo:
                seleccion.add("test_i18n_paridad")

    if seleccion:
        return "seleccionado", seleccion
    return "huerfano", set()


def ejecutar_relacionados(args: argparse.Namespace, todos: list[str]) -> int:
    base = args.base or git_merge_base("main", "HEAD")
    cambios = changed_files(base)
    universo = set(todos)
    fuentes, importes = cargar_fuentes_de_tests(todos)

    print(f"relacionados base={base}")
    print(f"cambios: {len(cambios)}")
    seleccionados: set[str] = set()
    huerfanos: list[str] = []
    for c in cambios:
        kind, sel = classify_path(c, universo, fuentes, importes)
        if kind == "seleccionado":
            print(f"  {c} -> {', '.join(sorted(sel))}")
            seleccionados |= sel
        elif kind == "ignorado":
            print(f"  {c} -> (ignorado)")
        elif kind == "no_test":
            print(f"  {c} -> (no selecciona)")
        else:
            print(f"  {c} -> (sin test relacionado)")
            huerfanos.append(c)

    modulos = sorted(seleccionados)
    print(f"seleccionados: {len(modulos)} modulos")
    if modulos:
        print("  " + ", ".join(modulos))

    inicio = time.perf_counter()
    resultados = _run_module_set(modulos, args.procesos)
    wall = time.perf_counter() - inicio
    codigo = _reconciliar_y_reportar(modulos, resultados, wall)

    if huerfanos:
        for h in huerfanos:
            print(f"SIN TEST RELACIONADO: {h}")
        return 4
    return codigo


def _familias_verdes(tree: str, registros: list[dict]) -> dict[tuple, set[int]]:
    familias: dict[tuple, set[int]] = {}
    for r in registros:
        if r.get("tree") != tree:
            continue
        m = re.match(r"^(\d+)/(\d+)$", str(r.get("grupo", "")))
        if not m:
            continue
        k, g = int(m.group(1)), int(m.group(2))
        clave = (r.get("discover"), g)
        familias.setdefault(clave, set()).add(k)
    return familias


def ejecutar_estado(args: argparse.Namespace) -> int:
    tree = git_tree_sha()
    registros = leer_registros_verdes(_registro_path())
    familias = _familias_verdes(tree, registros)
    if not familias:
        print(f"{tree}: sin grupos verdes registrados")
        return 1
    completo = False
    for (discover, g), ks in sorted(familias.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1])):
        faltan = sorted(set(range(1, g + 1)) - ks)
        if not faltan:
            print(f"{tree} discover={discover} G={g}: {len(ks)}/{g} grupos verdes (COMPLETO)")
            completo = True
        else:
            texto_faltan = ",".join(str(x) for x in faltan)
            print(f"{tree} discover={discover} G={g}: {len(ks)}/{g} grupos verdes (faltan {texto_faltan})")
    return 0 if completo else 1


def _parse_grupo_arg(valor: str) -> tuple[int, int]:
    m = re.match(r"^(\d+)/(\d+)$", valor)
    if not m:
        raise argparse.ArgumentTypeError("--grupo must be 'k/G', e.g. 1/5")
    k, g = int(m.group(1)), int(m.group(2))
    if g < 1 or k < 1 or k > g:
        raise argparse.ArgumentTypeError("--grupo needs 1 <= k <= G")
    return k, g


def _ensure_cwd_on_path() -> None:
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)


def main(argv: list[str] | None = None) -> int:
    _ensure_cwd_on_path()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--procesos", type=int, default=DEFAULT_PROCESSES)
    parser.add_argument("--grupo", type=_parse_grupo_arg, default=None)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--modulos", type=str, default=None)
    parser.add_argument("--tiempos-salida", type=str, default=None)
    parser.add_argument("--relacionados", action="store_true")
    parser.add_argument("--base", type=str, default=None)
    parser.add_argument("--forzar", action="store_true")
    parser.add_argument("--estado", action="store_true")
    args = parser.parse_args(argv)

    limite = max(1, (os.cpu_count() or 2) - 2)
    if args.procesos > limite:
        print(f"--procesos {args.procesos} is over the cap of {limite} (cpu_count - 2)")
        return 2
    if args.procesos < 1:
        print("--procesos must be at least 1")
        return 2

    modos = sum([bool(args.modulos), bool(args.grupo), args.relacionados, args.estado])
    if modos > 1:
        print("--modulos, --grupo, --relacionados and --estado are mutually exclusive")
        return 2
    if modos == 0:
        print("pass --grupo k/G (the gate), --modulos a,b,c, --relacionados or --estado")
        return 2
    if args.base is not None and not args.relacionados:
        print("--base only applies to --relacionados")
        return 2
    if args.forzar and not args.grupo:
        print("--forzar only applies to --grupo")
        return 2

    todos = discover_modules()
    tiempos = load_tiempos(TIEMPOS_PATH)

    if args.plan:
        if not args.grupo:
            print("--plan needs --grupo k/G to read G from (k itself is ignored)")
            return 2
        _, g = args.grupo
        grupos = build_groups(todos, tiempos, g)
        for i, grupo in enumerate(grupos, start=1):
            est = group_wall_estimate(grupo, tiempos, args.procesos)
            print(f"grupo {i}/{g}: {len(grupo)} modulos, estimado {est:.1f}s")
            print("  " + ", ".join(sorted(grupo)))
        return 0

    if args.estado:
        return ejecutar_estado(args)

    if args.grupo and not args.forzar:
        k, g = args.grupo
        if not git_status_porcelain():
            tree = git_tree_sha()
            discover_total = discover_total_count()
            coincidencias = [
                r for r in leer_registros_verdes(_registro_path())
                if r.get("tree") == tree and r.get("grupo") == f"{k}/{g}"
                and r.get("discover") == discover_total
            ]
            if coincidencias:
                print(f"YA VERDE en {tree} ({coincidencias[-1].get('en')})")
                return 0

    if sys.version_info[:2] != PYTHON_SERVIDOR:
        tiene = ".".join(str(n) for n in sys.version_info[:2])
        necesita = ".".join(str(n) for n in PYTHON_SERVIDOR)
        print(
            f"refusing to run tests on Python {tiene}: the gate needs {necesita}, the "
            f"server's own version (deploy/host/README.md), or a green run says nothing "
            f"about the server"
        )
        return 2

    if args.relacionados:
        return ejecutar_relacionados(args, todos)

    if args.modulos:
        pedidos = [m[len(f"{TESTS_DIRNAME}."):] if m.startswith(f"{TESTS_DIRNAME}.") else m
                   for m in (s.strip() for s in args.modulos.split(",")) if m]
        desconocidos = [m for m in pedidos if m not in todos]
        if desconocidos:
            print(f"unknown module(s): {', '.join(desconocidos)}")
            return 2
        modulos = pedidos

        inicio = time.perf_counter()
        resultados = _run_module_set(modulos, args.procesos)
        wall = time.perf_counter() - inicio
        codigo = _reconciliar_y_reportar(modulos, resultados, wall)
    else:
        k, g = args.grupo
        grupos = build_groups(todos, tiempos, g)
        modulos = grupos[k - 1]
        print(f"grupo {k}/{g}: {len(modulos)} modulos")
        print("  " + ", ".join(sorted(modulos)))

        arbol_antes = git_status_porcelain()
        inicio = time.perf_counter()
        resultados = _run_module_set(modulos, args.procesos)
        wall = time.perf_counter() - inicio
        arbol_despues = git_status_porcelain()

        codigo = _reconciliar_y_reportar(modulos, resultados, wall)

        if codigo == 0 and not arbol_antes and not arbol_despues:
            registro = {
                "tree": git_tree_sha(),
                "grupo": f"{k}/{g}",
                "modulos": len(modulos),
                "tests": sum(r["tests"] for r in resultados),
                "discover": discover_total_count(),
                "python": ".".join(str(n) for n in sys.version_info[:2]),
                "en": datetime.now(timezone.utc).isoformat(),
            }
            append_registro_verde(_registro_path(), registro)
            print(f"registrado verde: {registro['tree']} {k}/{g}")
        elif codigo == 0:
            print("arbol sucio: verde no registrado")

    if args.tiempos_salida:
        _merge_tiempos_salida(Path(args.tiempos_salida), resultados)

    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
