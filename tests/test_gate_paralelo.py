"""scripts/gate_paralelo.py's own tests (BODY-GATE-RAPIDO-1): everything here runs against a
synthetic tests tree in a temp folder, invented modules only -- never the real suite."""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "gate_paralelo.py"


def _write(path: Path, contenido: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contenido, encoding="utf-8")


def _build_tree(root: Path) -> None:
    _write(root / "tests" / "__init__.py", "")
    _write(root / "tests" / "test_ok_a.py", (
        "import unittest\n"
        "class OkATest(unittest.TestCase):\n"
        "    def test_uno(self):\n"
        "        self.assertTrue(True)\n"
        "    def test_dos(self):\n"
        "        self.assertTrue(True)\n"
    ))
    _write(root / "tests" / "test_ok_b.py", (
        "import unittest\n"
        "class OkBTest(unittest.TestCase):\n"
        "    def test_uno(self):\n"
        "        self.assertTrue(True)\n"
        "    def test_dos(self):\n"
        "        self.assertTrue(True)\n"
        "    def test_tres(self):\n"
        "        self.assertTrue(True)\n"
    ))
    _write(root / "tests" / "test_rojo.py", (
        "import unittest\n"
        "class RojoTest(unittest.TestCase):\n"
        "    def test_pasa(self):\n"
        "        self.assertTrue(True)\n"
        "    def test_falla(self):\n"
        "        self.assertEqual(1, 2, 'invented mismatch')\n"
    ))
    _write(root / "tests" / "test_importa_mal.py", (
        "import nonexistent_zz_module_for_this_test\n"
    ))
    _write(root / "tests" / "test_crashea.py", (
        "import os, unittest\n"
        "class CrasheaTest(unittest.TestCase):\n"
        "    def test_uno(self):\n"
        "        self.assertTrue(True)\n"
        "    def test_dos_crashea_el_proceso(self):\n"
        "        os._exit(1)\n"
    ))


def _run_cli(root: Path, args: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(root), capture_output=True, text=True, timeout=timeout,
    )


def _snapshot(root: Path) -> set:
    entradas = set()
    for p in root.rglob("*"):
        if "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        if p.is_file():
            entradas.add((str(p.relative_to(root)), p.stat().st_mtime_ns, p.stat().st_size))
    return entradas


def _load_runner():
    spec = importlib.util.spec_from_file_location("gate_paralelo_bajo_prueba", SCRIPT)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class ReconciliacionVerdeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        _build_tree(self.tmp)

    def test_exit_zero_and_reconciled_count(self):
        r = _run_cli(self.tmp, ["--modulos", "test_ok_a,test_ok_b", "--procesos", "2"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("esperado=5 corridas=5 modulos=2", r.stdout)
        self.assertIn("[ok] test_ok_a", r.stdout)
        self.assertIn("[ok] test_ok_b", r.stdout)


class ReconciliacionRojaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        _build_tree(self.tmp)

    def test_a_failing_test_names_the_module_and_exits_nonzero(self):
        r = _run_cli(self.tmp, ["--modulos", "test_ok_a,test_rojo", "--procesos", "2"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("[ROJO] test_rojo", r.stdout)
        self.assertIn("test_rojo", r.stdout)
        self.assertIn("test_falla", r.stdout)

    def test_an_import_error_names_the_module_and_exits_nonzero(self):
        r = _run_cli(self.tmp, ["--modulos", "test_importa_mal", "--procesos", "1"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("test_importa_mal", r.stdout)

    def test_fewer_tests_than_discovered_is_named_as_a_descuadre(self):
        r = _run_cli(self.tmp, ["--modulos", "test_crashea", "--procesos", "1"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("descuadre en test_crashea", r.stdout)


class PlanNoEjecutaNadaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        _build_tree(self.tmp)

    def test_plan_runs_nothing_and_writes_nothing(self):
        antes = _snapshot(self.tmp)
        r = _run_cli(self.tmp, ["--grupo", "1/2", "--plan", "--procesos", "2"])
        despues = _snapshot(self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("grupo 1/2", r.stdout)
        self.assertIn("grupo 2/2", r.stdout)
        self.assertNotIn("[ok]", r.stdout)
        self.assertNotIn("[ROJO]", r.stdout)
        self.assertEqual(antes, despues, "--plan changed something under the tree it ran")


class RunnerEscribeNadaBajoElArbolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        _build_tree(self.tmp)

    def test_a_normal_run_leaves_the_tree_untouched(self):
        antes = _snapshot(self.tmp)
        salida_tiempos = Path(tempfile.mkdtemp(dir=TMP)) / "tiempos.json"
        r = _run_cli(self.tmp, ["--modulos", "test_ok_a,test_ok_b", "--procesos", "2",
                                "--tiempos-salida", str(salida_tiempos)])
        despues = _snapshot(self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(antes, despues, "the runner wrote something under the tree it ran")
        self.assertTrue(salida_tiempos.exists())


class AgrupacionDeterministaTest(unittest.TestCase):
    """build_groups()/lpt_pack() are pure functions: direct import, no subprocess needed."""

    def setUp(self):
        self.gp = _load_runner()

    def test_same_input_gives_the_same_groups_every_time(self):
        modulos = [f"test_m{i}" for i in range(12)]
        tiempos = {f"test_m{i}": float((i * 7) % 23 + 1) for i in range(12)}
        primera = self.gp.build_groups(modulos, tiempos, 4)
        segunda = self.gp.build_groups(list(reversed(modulos)), dict(tiempos), 4)
        self.assertEqual(primera, segunda)

    def test_longest_first_onto_the_least_loaded_bin(self):
        items = [("grande", 10.0), ("a", 1.0), ("b", 1.0), ("c", 1.0), ("d", 1.0)]
        buckets = self.gp.lpt_pack(items, 2)
        bucket_con_grande = next(b for b in buckets if "grande" in b)
        otro = next(b for b in buckets if b is not bucket_con_grande)
        self.assertEqual(bucket_con_grande, ["grande"])
        self.assertEqual(sorted(otro), ["a", "b", "c", "d"])

    def test_a_module_missing_from_tiempos_weighs_the_median(self):
        tiempos = {"test_a": 10.0, "test_b": 20.0, "test_c": 30.0}
        self.assertEqual(self.gp.weight_for("test_desconocido", tiempos), 20.0)


class SoloCorreSolaDespuesDelPoolTest(unittest.TestCase):
    """A SOLO module must start only after every non-SOLO module in its group has finished."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        _build_tree(self.tmp)
        self.log = Path(tempfile.mkdtemp(dir=TMP)) / "orden.log"
        _write(self.tmp / "tests" / "test_lento_a.py", self._modulo_que_registra("lento_a", 0.4))
        _write(self.tmp / "tests" / "test_lento_b.py", self._modulo_que_registra("lento_b", 0.4))
        _write(self.tmp / "tests" / "test_solo.py", self._modulo_que_registra("solo", 0.0))
        self._orig_cwd = os.getcwd()
        self._orig_env = os.environ.get("GATE_TEST_LOG")
        os.environ["GATE_TEST_LOG"] = str(self.log)

    def tearDown(self):
        os.chdir(self._orig_cwd)
        if self._orig_env is None:
            os.environ.pop("GATE_TEST_LOG", None)
        else:
            os.environ["GATE_TEST_LOG"] = self._orig_env

    @staticmethod
    def _modulo_que_registra(nombre: str, espera: float) -> str:
        return (
            "import os, time, unittest\n"
            f"class Reg{nombre.title()}Test(unittest.TestCase):\n"
            "    def test_marca(self):\n"
            "        ruta = os.environ['GATE_TEST_LOG']\n"
            "        with open(ruta, 'a', encoding='utf-8') as f:\n"
            f"            f.write(f'start {nombre} ' + repr(time.time()) + chr(10))\n"
            f"        time.sleep({espera})\n"
            "        with open(ruta, 'a', encoding='utf-8') as f:\n"
            f"            f.write(f'end {nombre} ' + repr(time.time()) + chr(10))\n"
        )

    def test_solo_module_starts_after_the_pool_finishes(self):
        gp = _load_runner()
        gp.SOLO = ["test_solo"]
        os.chdir(self.tmp)
        try:
            codigo = gp.main(["--modulos", "test_lento_a,test_lento_b,test_solo", "--procesos", "2"])
        finally:
            os.chdir(self._orig_cwd)
        self.assertEqual(codigo, 0)

        eventos = {}
        for linea in self.log.read_text(encoding="utf-8").splitlines():
            etapa, nombre, marca = linea.split(" ", 2)
            eventos.setdefault(nombre, {})[etapa] = float(marca)

        fin_del_pool = max(eventos["lento_a"]["end"], eventos["lento_b"]["end"])
        self.assertGreater(eventos["solo"]["start"], fin_del_pool)


class PythonServidorGuardTest(unittest.TestCase):
    """BODY-GATE-PYTHON-SERVIDOR-1: the gate refuses before running anything when the running
    Python differs from PYTHON_SERVIDOR, and never blocks --plan or a matching version.

    Patching runs the whole script as a fresh subprocess (never an in-process gp.main() call,
    which would collide with this very test file's own `tests` package already in sys.modules)
    with its PYTHON_SERVIDOR constant text-replaced in a throwaway copy -- the real script on
    disk is never touched."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP))
        _build_tree(self.tmp)

    def _run_con_version_parcheada(self, args: list[str], otro: tuple[int, int]):
        original = SCRIPT.read_text(encoding="utf-8")
        marca = "PYTHON_SERVIDOR = (3, 12)"
        self.assertIn(marca, original, "PYTHON_SERVIDOR constant line moved or changed shape")
        parcheado = original.replace(marca, f"PYTHON_SERVIDOR = {otro!r}")
        script_path = self.tmp / "gate_paralelo_parcheado.py"
        script_path.write_text(parcheado, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(script_path), *args],
            cwd=str(self.tmp), capture_output=True, text=True, timeout=60,
        )

    def test_refuses_before_running_anything_when_version_differs(self):
        otro = (sys.version_info.major, sys.version_info.minor + 1)
        r = self._run_con_version_parcheada(["--modulos", "test_ok_a", "--procesos", "1"], otro)
        salida = r.stdout + r.stderr
        self.assertEqual(r.returncode, 2, salida)
        self.assertNotIn("[ok]", salida)
        self.assertNotIn("[ROJO]", salida)
        tiene = f"{sys.version_info.major}.{sys.version_info.minor}"
        necesita = f"{otro[0]}.{otro[1]}"
        self.assertIn(tiene, salida)
        self.assertIn(necesita, salida)

    def test_plan_is_not_blocked_by_a_version_mismatch(self):
        otro = (sys.version_info.major, sys.version_info.minor + 1)
        r = self._run_con_version_parcheada(["--grupo", "1/2", "--plan", "--procesos", "2"], otro)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("grupo 1/2", r.stdout)

    def test_runs_normally_when_the_version_matches(self):
        r = _run_cli(self.tmp, ["--modulos", "test_ok_a", "--procesos", "1"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[ok] test_ok_a", r.stdout)


class ConstanteCoincideConReadmeDelHostTest(unittest.TestCase):
    """A host upgrade that changes deploy/host/README.md's Python sentence must move
    PYTHON_SERVIDOR with it, or this test goes red."""

    def test_readme_version_and_constant_agree(self):
        texto = (ROOT / "deploy" / "host" / "README.md").read_text(encoding="utf-8")
        m = re.search(r"`python3`\s+is\s+(\d+)\.(\d+)", texto)
        self.assertIsNotNone(m, "deploy/host/README.md's python3-version sentence was not found")
        version_readme = (int(m.group(1)), int(m.group(2)))
        gp = _load_runner()
        self.assertEqual(
            version_readme, gp.PYTHON_SERVIDOR,
            "deploy/host/README.md's python3 version and gate_paralelo.PYTHON_SERVIDOR disagree",
        )


if __name__ == "__main__":
    unittest.main()
