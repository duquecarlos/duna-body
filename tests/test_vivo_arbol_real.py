"""Guards BODY-VIVO-TEST-ARBOL-1: no test may move the tree that is running the tests.

The regression this slice fixes: `vivo.main()` calls `refrescar(arbol_vivo())` before it looks at
the task name, and `arbol_vivo()` is the tree the running process lives in. A test that calls
`vivo.main(...)` or `vivo.refrescar(...)` without patching `vivo.arbol_vivo` or `vivo.refrescar`
reaches the REAL tree -- harmless in the repository's main working tree (`refrescar` refuses there,
`sin_cambio:no_es_arbol_vivo`), but in a clean linked worktree (every lane-2 worker's tree) it runs
`git checkout --detach main` on the worktree running the tests.

Two checks:
1. Run the census's module (`tests.test_vivo`, the only one found calling `vivo.main`/
   `vivo.refrescar` directly) in-process, then assert the running tree's HEAD and branch/detached
   state are exactly what they were before.
2. Statically scan every test module's source for a `vivo.main(` call that is not inside a `with`
   patching `vivo.arbol_vivo` or `vivo.refrescar`, and is not one of the two argv shapes `main()`
   itself never refreshes for (`--tareas`, empty argv) -- a new unpatched call fails with its
   file:line instead of silently reaching the real tree the next time it runs.
"""
import ast
import io
import subprocess
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import vivo

_TIMEOUT_GIT = 10

_RAIZ = Path(__file__).resolve().parents[1]
_TESTS_DIR = Path(__file__).resolve().parent

# The census (BODY-VIVO-TEST-ARBOL-1): every module in tests/ whose source calls `vivo.main(` or
# `vivo.refrescar(` directly. Grepping tests/ for `vivo.main(`, `vivo.refrescar(`, `body.vivo` run
# via subprocess/runpy, found only this one; the other files `touches` names for this slice
# (test_env_local_1.py, test_momentos_pull.py, test_pc_cliente.py, test_shift_import.py,
# test_installer.py, test_errores_texto.py) only assert PowerShell-script TEXT mentioning
# "body.vivo", never call it.
_MODULOS_CENSADOS = ("tests.test_vivo",)


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(_RAIZ), *args], capture_output=True, text=True, timeout=_TIMEOUT_GIT
    )


def _estado_arbol() -> tuple[str, int, str]:
    """(HEAD sha, symbolic-ref returncode, symbolic-ref stdout) -- the two facts a `checkout
    --detach` changes: the commit AND whether HEAD is attached to a branch."""
    sha = _git("rev-parse", "HEAD").stdout.strip()
    rama = _git("symbolic-ref", "-q", "HEAD")
    return sha, rama.returncode, rama.stdout.strip()


def _nombres_patchados(items: list[ast.withitem]) -> set[str]:
    """Which of {'arbol_vivo', 'refrescar'} this `with`'s `patch.object(vivo, "...")` items touch."""
    nombres: set[str] = set()
    for item in items:
        llamada = item.context_expr
        if not isinstance(llamada, ast.Call):
            continue
        func = llamada.func
        es_patch_object = (
            isinstance(func, ast.Attribute) and func.attr == "object"
            and isinstance(func.value, ast.Name) and func.value.id == "patch"
        )
        if not es_patch_object or len(llamada.args) < 2:
            continue
        objetivo, atributo = llamada.args[0], llamada.args[1]
        if (
            isinstance(objetivo, ast.Name) and objetivo.id == "vivo"
            and isinstance(atributo, ast.Constant) and isinstance(atributo.value, str)
        ):
            nombres.add(atributo.value)
    return nombres


def _argv_exento(nodo_llamada: ast.Call) -> bool:
    """True for the two argv shapes `main()` itself never refreshes for -- read `main()`: empty
    argv and `["--tareas"]` both return before `arbol_vivo()`/`refrescar()` are ever called."""
    if not nodo_llamada.args:
        return False
    primero = nodo_llamada.args[0]
    if not isinstance(primero, ast.List):
        return False
    if len(primero.elts) != sum(1 for elt in primero.elts if isinstance(elt, ast.Constant)):
        return False
    valores = [elt.value for elt in primero.elts]
    return valores == [] or valores == ["--tareas"]


class _VisitanteLlamadasAVivoMain(ast.NodeVisitor):
    def __init__(self, ruta: Path):
        self.ruta = ruta
        self.sin_proteger: list[str] = []
        self._pila_patchado: list[set[str]] = []

    def visit_With(self, nodo: ast.With) -> None:
        self._pila_patchado.append(_nombres_patchados(nodo.items))
        self.generic_visit(nodo)
        self._pila_patchado.pop()

    def visit_Call(self, nodo: ast.Call) -> None:
        func = nodo.func
        es_vivo_main = (
            isinstance(func, ast.Attribute) and func.attr == "main"
            and isinstance(func.value, ast.Name) and func.value.id == "vivo"
        )
        if es_vivo_main:
            protegido = _argv_exento(nodo) or any(
                {"arbol_vivo", "refrescar"} & capa for capa in self._pila_patchado
            )
            if not protegido:
                self.sin_proteger.append(f"{self.ruta}:{nodo.lineno}")
        self.generic_visit(nodo)


class ElArbolQueCorreLosTestsNoSeMueveTest(unittest.TestCase):
    def test_correr_los_modulos_censados_no_mueve_el_arbol_propio(self):
        antes = _estado_arbol()

        suite = unittest.defaultTestLoader.loadTestsFromNames(_MODULOS_CENSADOS)
        resultado = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)

        despues = _estado_arbol()
        self.assertEqual(
            antes, despues,
            "running the census's test modules moved the tree running the tests "
            f"(antes={antes!r}, despues={despues!r})",
        )
        self.assertTrue(
            resultado.wasSuccessful(),
            f"{len(resultado.failures)} failure(s), {len(resultado.errors)} error(s) in "
            f"{_MODULOS_CENSADOS}",
        )


class NingunaLlamadaAVivoMainSinProtegerTest(unittest.TestCase):
    """Static census: a new `vivo.main(...)` call in tests/ that is not inside a `with` patching
    `vivo.arbol_vivo`/`vivo.refrescar`, and whose argv is not `[]`/`["--tareas"]`, is the exact
    shape that moved BODY-TEST-DEMO-RAPIDO-1's worktree -- fail it with file:line, not later."""

    def test_todo_vivo_main_esta_patchado_o_usa_un_argv_que_nunca_refresca(self) -> None:
        sin_proteger: list[str] = []
        for ruta in sorted(_TESTS_DIR.glob("test_*.py")):
            arbol = ast.parse(ruta.read_text(encoding="utf-8"), filename=str(ruta))
            visitante = _VisitanteLlamadasAVivoMain(ruta.relative_to(_RAIZ))
            visitante.visit(arbol)
            sin_proteger.extend(visitante.sin_proteger)

        self.assertEqual(
            sin_proteger, [],
            "vivo.main(...) call(s) that can reach the real tree (unpatched arbol_vivo/refrescar, "
            f"and not an exempt argv): {sin_proteger}",
        )


if __name__ == "__main__":
    unittest.main()
