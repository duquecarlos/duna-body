"""Parallel runner for body-app's gate (BODY-GATE-RAPIDO-1): the SAME whole suite the serial
gate (`python -m unittest discover tests -t .`) runs, split across concurrent subprocesses so
it keeps every test and loses most of its wall-clock. Standard library only.

Usage (from the repository root):

    .venv/Scripts/python.exe scripts/gate_paralelo.py --grupo k/G [--procesos N]
    .venv/Scripts/python.exe scripts/gate_paralelo.py --grupo k/G --plan [--procesos N]
    .venv/Scripts/python.exe scripts/gate_paralelo.py --modulos a,b,c [--procesos N]

Each `--grupo k/G` call runs group k of G (1-indexed) in one foreground call: every module in
that group runs as its own `sys.executable -m unittest tests.<modulo>` subprocess (a module is
never split), up to `--procesos` of them at once. The whole gate is groups 1..G, each its own
foreground call; summing every group's printed "corridas" over all G calls and comparing that
sum to any one call's printed "esperado" is how the whole suite is reconciled against the same
count the serial gate uses.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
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
    args = parser.parse_args(argv)

    limite = max(1, (os.cpu_count() or 2) - 2)
    if args.procesos > limite:
        print(f"--procesos {args.procesos} is over the cap of {limite} (cpu_count - 2)")
        return 2
    if args.procesos < 1:
        print("--procesos must be at least 1")
        return 2

    if args.modulos and args.grupo:
        print("--modulos and --grupo are mutually exclusive")
        return 2
    if not args.modulos and not args.grupo:
        print("pass --grupo k/G (the gate) or --modulos a,b,c (re-running a red subset)")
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

    if sys.version_info[:2] != PYTHON_SERVIDOR:
        tiene = ".".join(str(n) for n in sys.version_info[:2])
        necesita = ".".join(str(n) for n in PYTHON_SERVIDOR)
        print(
            f"refusing to run tests on Python {tiene}: the gate needs {necesita}, the "
            f"server's own version (deploy/host/README.md), or a green run says nothing "
            f"about the server"
        )
        return 2

    if args.modulos:
        pedidos = [m[len(f"{TESTS_DIRNAME}."):] if m.startswith(f"{TESTS_DIRNAME}.") else m
                   for m in (s.strip() for s in args.modulos.split(",")) if m]
        desconocidos = [m for m in pedidos if m not in todos]
        if desconocidos:
            print(f"unknown module(s): {', '.join(desconocidos)}")
            return 2
        modulos = pedidos
    else:
        k, g = args.grupo
        grupos = build_groups(todos, tiempos, g)
        modulos = grupos[k - 1]
        print(f"grupo {k}/{g}: {len(modulos)} modulos")
        print("  " + ", ".join(sorted(modulos)))

    inicio = time.perf_counter()
    resultados = _run_module_set(modulos, args.procesos)
    wall = time.perf_counter() - inicio

    codigo = _reconciliar_y_reportar(modulos, resultados, wall)

    if args.tiempos_salida:
        _merge_tiempos_salida(Path(args.tiempos_salida), resultados)

    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
