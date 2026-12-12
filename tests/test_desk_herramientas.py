"""BODY-DESK-HERRAMIENTAS-1: the Personal desk's own door onto Body, through the hosted MCP door
(POST /api/asistente/mcp/llamar) instead of three separate PC tasks -- `importar_turnos`,
`leer_semana_vida` and `leer_dia_vida`. Invented demo data only, no real health figures, no
network.
"""
import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, cuenta, db, desplazamiento_import as di, dispositivo, fechas, mcp, vida_dia, \
    vida_export, web
from body.agente import ajustes as agente_ajustes
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas

FIXTURES = Path(__file__).parent / "fixtures"


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "desk_herramientas.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
    conn.commit()
    return conn


class _HostedTestCase(unittest.TestCase):
    """Same shape as tests/test_mcp_remoto.py's own _HostedTestCase: person 1 ("Me", from
    db.init) and person 2 ("B"), hosted mode on so device-key routes are reachable."""

    def setUp(self):
        self.conn = _reset_db(self)
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        self.client = TestClient(web.app, follow_redirects=False)


def _cid(conn, person_id: int = 1) -> int:
    return agente_conversacion.crear(conn, person_id)


def _turnos_a() -> dict:
    return json.loads((FIXTURES / "turnos-demo-a.json").read_text())


def _shift_batch_row(conn, person_id: int) -> dict:
    row = conn.execute(
        "SELECT file_name, received, extracted_at, source_person, source_timezone, status, day_count, kind "
        "FROM shift_batch WHERE person_id = ?", (person_id,)
    ).fetchone()
    return dict(row)


def _shift_batch_items(conn, batch_id: int) -> list:
    return [dict(r) for r in conn.execute(
        "SELECT day, kind, code, start_local, end_local, holiday, sunday, note "
        "FROM shift_batch_item WHERE batch_id = ? ORDER BY day", (batch_id,))]


# ---- importar_turnos: parity with POST /api/turnos, no propuesta_agente row --------------------

class ImportarTurnosTest(_HostedTestCase):
    def setUp(self):
        super().setUp()
        self.key_turnos = dispositivo.crear(self.conn, 1, "PC de Carlos", {"turnos:subir"})

    def test_creates_the_same_batch_api_turnos_creates(self):
        contenido = _turnos_a()
        body = json.dumps(contenido).encode()
        r = self.client.post("/api/turnos", content=body,
                              headers={"X-Body-Archivo": "turnos-demo-a.json",
                                       "Authorization": f"Bearer {self.key_turnos}"})
        self.assertEqual(r.status_code, 200)
        batch_id_ruta = r.json()["lote"]

        out = herramientas.ejecutar(self.conn, 2, "importar_turnos",
                                     {"nombre_archivo": "turnos-demo-a.json", "contenido": contenido},
                                     "resumen", _cid(self.conn, 2))
        self.assertTrue(out["nuevo"])

        self.assertEqual(_shift_batch_row(self.conn, 1), _shift_batch_row(self.conn, 2))
        self.assertEqual(_shift_batch_items(self.conn, batch_id_ruta), _shift_batch_items(self.conn, out["batch_id"]))
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 0,
            "importar_turnos must never create a propuesta_agente row",
        )

    def test_resending_the_same_file_is_not_new(self):
        contenido = _turnos_a()
        cid = _cid(self.conn, 1)
        out1 = herramientas.ejecutar(self.conn, 1, "importar_turnos",
                                      {"nombre_archivo": "turnos-demo-a.json", "contenido": contenido},
                                      "resumen", cid)
        out2 = herramientas.ejecutar(self.conn, 1, "importar_turnos",
                                      {"nombre_archivo": "turnos-demo-a.json", "contenido": contenido},
                                      "resumen", cid)
        self.assertTrue(out1["nuevo"])
        self.assertFalse(out2["nuevo"])
        self.assertEqual(out1["batch_id"], out2["batch_id"])

    def test_wrong_file_name_is_refused_before_anything_is_written(self):
        cid = _cid(self.conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "importar_turnos",
                                   {"nombre_archivo": "codigos.json", "contenido": _turnos_a()},
                                   "resumen", cid)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM shift_batch").fetchone()[0], 0)

    def test_oversized_content_is_refused_before_anything_is_written(self):
        contenido = {**_turnos_a(), "padding": "x" * (260 * 1024)}
        cid = _cid(self.conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "importar_turnos",
                                   {"nombre_archivo": "turnos-demo-a.json", "contenido": contenido},
                                   "resumen", cid)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM shift_batch").fetchone()[0], 0)


# ---- importar_desplazamiento: the desk's own two-call path through the remote door -------------

class ImportarDesplazamientoDeskPathTest(_HostedTestCase):
    def setUp(self):
        super().setUp()
        self.key_mcp = dispositivo.crear(self.conn, 1, "PC de Carlos", {"asistente:mcp"})
        self.key_despl = dispositivo.crear(self.conn, 2, "PC de Carlos (B)", {"desplazamiento:subir"})

    @staticmethod
    def _csv() -> str:
        header = ",".join(di.HEADER)
        return f"{header}\n2026-02-20,20,1,5,0,2026-02-20T06:00:00+00:00\n"

    def test_two_call_remote_path_matches_api_desplazamiento(self):
        texto = self._csv()
        r_ruta = self.client.post("/api/desplazamiento", content=texto.encode(),
                                   headers={"Authorization": f"Bearer {self.key_despl}"})
        self.assertEqual(r_ruta.status_code, 200)

        db.set_aplicar_mcp(self.conn, 1, True)
        self.conn.commit()
        r1 = self.client.post("/api/asistente/mcp/llamar", headers={"Authorization": f"Bearer {self.key_mcp}"},
                               json={"nombre": "importar_desplazamiento", "argumentos": {"contenido": texto}})
        self.assertEqual(r1.status_code, 200)
        propuesta_id = r1.json()["salida"]["propuesta_id"]
        r2 = self.client.post("/api/asistente/mcp/llamar", headers={"Authorization": f"Bearer {self.key_mcp}"},
                               json={"nombre": mcp.NOMBRE_APLICAR, "argumentos": {"propuesta_id": propuesta_id}})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["salida"]["estado"], "aplicada")

        por_ruta = {k: v for (_, k), v in di.valores_commute(self.conn, 2, "2026-02-20", "2026-02-20").items()}
        por_mcp = {k: v for (_, k), v in di.valores_commute(self.conn, 1, "2026-02-20", "2026-02-20").items()}
        self.assertEqual(por_ruta, por_mcp)
        self.assertTrue(por_ruta)


# ---- leer_semana_vida / leer_dia_vida: the SAME vida-v1 sections, unchanged ---------------------

class LeerSemanaVidaTest(_HostedTestCase):
    def test_matches_week_section_for_a_given_monday(self):
        monday = fechas.lunes_de(date(2026, 6, 17))
        out = herramientas.ejecutar(self.conn, 1, "leer_semana_vida", {"semana": monday.isoformat()}, "completo")
        self.assertEqual(out, vida_export.week_section(self.conn, monday, 1))

    def test_default_is_the_current_week(self):
        person = db.person(self.conn, 1)
        monday = vida_export.current_week_monday(hoy=fechas.hoy_local(person))
        out = herramientas.ejecutar(self.conn, 1, "leer_semana_vida", {}, "completo")
        self.assertEqual(out, vida_export.week_section(self.conn, monday, 1))

    def test_a_non_monday_is_refused(self):
        monday = fechas.lunes_de(date(2026, 6, 17))
        tuesday = (monday + timedelta(days=1)).isoformat()
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "leer_semana_vida", {"semana": tuesday}, "completo")


class LeerDiaVidaTest(_HostedTestCase):
    def setUp(self):
        super().setUp()
        self.conn.execute(
            "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (1, ?, ?, ?)",
            ("2026-05-01", "2026-04-30T23:10:00", "2026-05-01T06:40:00"),
        )
        self.conn.commit()

    def test_matches_day_section_and_carries_wake_as_ends_at(self):
        out = herramientas.ejecutar(self.conn, 1, "leer_dia_vida", {"dia": "2026-05-01"}, "completo")
        self.assertEqual(out, vida_dia.day_section(self.conn, "2026-05-01", 1))
        evento = next(e for e in out["events"] if e["kind"] == "body.sleep")
        self.assertEqual(evento["ends_at"], "2026-05-01T06:40:00")

    def test_default_is_today_in_the_persons_zone(self):
        hoy = fechas.hoy_local(db.person(self.conn, 1)).isoformat()
        out = herramientas.ejecutar(self.conn, 1, "leer_dia_vida", {}, "completo")
        self.assertEqual(out, vida_dia.day_section(self.conn, hoy, 1))


# ---- the three tools on the remote door: listed, callable, refused below their own nivel -------

class RemoteDoorCensusTest(_HostedTestCase):
    def setUp(self):
        super().setUp()
        self.key = dispositivo.crear(self.conn, 1, "PC de Carlos", {"asistente:mcp"})

    def _llamar(self, nombre: str, argumentos: dict):
        return self.client.post("/api/asistente/mcp/llamar", headers={"Authorization": f"Bearer {self.key}"},
                                 json={"nombre": nombre, "argumentos": argumentos})

    def test_the_three_tools_are_listed(self):
        r = self.client.get("/api/asistente/mcp/herramientas", headers={"Authorization": f"Bearer {self.key}"})
        nombres = {h["name"] for h in r.json()["herramientas"]}
        self.assertTrue({"importar_turnos", "leer_semana_vida", "leer_dia_vida"} <= nombres)

    def test_importar_turnos_callable_then_refused_below_resumen(self):
        r = self._llamar("importar_turnos", {"nombre_archivo": "turnos-demo-a.json", "contenido": _turnos_a()})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("error", r.json())

        agente_ajustes.set_nivel_datos(self.conn, 1, "ninguno")
        self.conn.commit()
        r2 = self._llamar("importar_turnos", {"nombre_archivo": "turnos-demo-a.json", "contenido": _turnos_a()})
        self.assertEqual(r2.json()["error"], "herramienta_rechazada")

    def test_leer_semana_vida_callable_then_refused_below_completo(self):
        r = self._llamar("leer_semana_vida", {})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("error", r.json())

        agente_ajustes.set_nivel_datos(self.conn, 1, "resumen")
        self.conn.commit()
        r2 = self._llamar("leer_semana_vida", {})
        self.assertEqual(r2.json()["error"], "herramienta_rechazada")

    def test_leer_dia_vida_callable_then_refused_below_completo(self):
        r = self._llamar("leer_dia_vida", {})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("error", r.json())

        agente_ajustes.set_nivel_datos(self.conn, 1, "resumen")
        self.conn.commit()
        r2 = self._llamar("leer_dia_vida", {})
        self.assertEqual(r2.json()["error"], "herramienta_rechazada")
