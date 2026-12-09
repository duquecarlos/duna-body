"""BODY-ENTRENO-EN-VIVO-1-M2: the reader gap BODY-ENTRENO-EN-VIVO-1 itself left open (its own
ledger entry's "Open follow-ups"), closed here -- every reader this slice newly filtered with
`estado_sesion = 'completa'`, proven against one demo person who has one FINISHED session (DIA)
and one `en_curso` (live) session (DIA2), the live one's own set carrying a deliberately
implausible 999 kg weight so any leak is caught immediately rather than by a figure close enough
to pass unnoticed. Also: every session-editing assistant tool refuses the live one, and another
person's live session never appears. Invented demo data only.
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import (ayuno_entreno, cobertura, config, contexto_dia, db, entreno_historial, entreno_sesion,
                   garmin_adapter, goals, identity, intradia_horario, musculo_detalle, recuperacion,
                   reentrada, registro_cobertura, sistemas, web)
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas
from body.rutas import hoy as rutas_hoy

UTC = timezone.utc
DIA = "2026-12-07"   # the finished session's own day
DIA2 = "2026-12-08"  # the live session's own day


def _conn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(conn)
    conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra')")
    conn.commit()
    return conn


def _watch_set(exercise="press", category="pecho", reps=10.0, weight_value=50.0, start_local=None):
    return garmin_adapter.ExerciseSet(set_type="active", category=category, exercise=exercise, reps=reps,
                                       weight_value=weight_value, weight_unit="kg", duration_s=30.0,
                                       start_local=start_local or f"{DIA}T07:00:30")


def _sembrar_finalizada(conn, person_id=1, source_id="g1", day=DIA, start_local=None):
    """A finished watch session this person already logged -- every reader's own 'real' session."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, avg_hr, "
        "max_hr, calories, source) VALUES (?, ?, ?, ?, 'strength_training', NULL, 1800.0, 120.0, 140.0, "
        "300.0, 'garmin')",
        (person_id, source_id, day, start_local or f"{day}T07:00:00"),
    )
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_watch_set(start_local=start_local)])
    conn.commit()
    return source_id


def _sembrar_en_vivo(conn, person_id=1, day=DIA2, t0=None, tipo="strength_training",
                      category="pecho", exercise="press", reps=10.0, weight_kg=999.0):
    """The live (`en_curso`) session, left behind by the REAL writers (`empezar_sesion_en_vivo`/
    `registrar_serie_en_vivo`), never a hand-rolled row -- so every test below exercises the exact
    shape those writers produce."""
    t0 = t0 or datetime.fromisoformat(f"{day}T13:00:00").replace(tzinfo=UTC)
    sesion = db.empezar_sesion_en_vivo(conn, person_id, t0, tipo=tipo, nombre="En vivo")
    db.registrar_serie_en_vivo(conn, person_id, sesion["source_id"], t0 + timedelta(minutes=5),
                                category=category, exercise=exercise, reps=reps, weight_kg=weight_kg)
    conn.commit()
    return sesion["source_id"]


class LectoresIgnoranLaSesionEnVivoTest(unittest.TestCase):
    """One finished session (DIA) and one live session (DIA2), same person -- every reader this
    slice newly filtered counts/shows only the finished one."""

    def setUp(self):
        self.conn = conn = _conn(self)
        self.finalizada = _sembrar_finalizada(conn)
        self.en_vivo = _sembrar_en_vivo(conn)

    def test_hoy_actividades_hoy_ignores_the_live_day(self):
        from datetime import date
        self.assertEqual(len(rutas_hoy._actividades_hoy(self.conn, 1, date.fromisoformat(DIA))), 1)
        self.assertEqual(rutas_hoy._actividades_hoy(self.conn, 1, date.fromisoformat(DIA2)), [])

    def test_hoy_entrenado_hoy_categorias_ignores_the_live_day(self):
        from datetime import date
        self.assertEqual(rutas_hoy._entrenado_hoy_categorias(self.conn, 1, date.fromisoformat(DIA2)), [])
        categorias = rutas_hoy._entrenado_hoy_categorias(self.conn, 1, date.fromisoformat(DIA))
        self.assertIn("pecho", categorias)

    def test_hoy_checkin_hoy_candidatas_ignores_the_live_one(self):
        candidatas = rutas_hoy._checkin_hoy_candidatas(self.conn, 1)
        self.assertEqual([c["source_id"] for c in candidatas], [self.finalizada])

    def test_entreno_sesion_actividad_404s_the_live_one_200s_the_finished_one(self):
        self.assertIsNone(entreno_sesion.actividad(self.conn, 1, DIA2, self.en_vivo))
        self.assertIsNotNone(entreno_sesion.actividad(self.conn, 1, DIA, self.finalizada))

    def test_entreno_historial_ultima_vez_picks_the_finished_day_not_the_later_live_one(self):
        out = entreno_historial.ultima_vez(self.conn, 1, "press")
        self.assertEqual(out["source_id"], self.finalizada)
        self.assertEqual(out["day"], DIA)

    def test_entreno_sesion_sesiones_anteriores_never_candidates_the_live_one(self):
        a = dict(self.conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = ?", (self.finalizada,)
        ).fetchone())
        candidatas = entreno_sesion.sesiones_anteriores(self.conn, 1, a, "avg_hr")
        self.assertNotIn(self.en_vivo, [c["source_id"] for c in candidatas] if candidatas else [])

    def test_cobertura_actividades_con_detalle_counts_only_the_finished_one(self):
        filas = cobertura._actividades_con_detalle(self.conn, 1, "America/Bogota")
        self.assertEqual([f[0]["source_id"] for f in filas], [self.finalizada])

    def test_registro_cobertura_cubiertos_entreno_the_live_day_is_not_covered(self):
        cubiertos = registro_cobertura._cubiertos_entreno(self.conn, 1, DIA, DIA2)
        self.assertEqual(cubiertos, {DIA})

    def test_contexto_dia_actividad_por_dia_counts_only_the_finished_day(self):
        out = contexto_dia._actividad_por_dia(self.conn, 1, DIA, DIA2)
        self.assertEqual(out.get(DIA, {}).get("actividades"), 1)
        self.assertNotIn(DIA2, out)

    def test_contexto_dia_recuperacion_por_dia_sums_only_the_finished_sessions_row(self):
        # Direct rows (never through recalcular, which already refuses the live one -- see
        # RecalcularTest below): proves the JOIN's own filter, the thing this function added.
        self.conn.execute(
            "INSERT INTO recuperacion_actividad (person_id, activity_source, activity_source_id, "
            "modelo_version, minutos, motivo, computed_at) VALUES (1, 'garmin', ?, ?, 30.0, NULL, "
            "'2026-12-07T00:00:00+00:00')", (self.finalizada, recuperacion.VERSION))
        self.conn.execute(
            "INSERT INTO recuperacion_actividad (person_id, activity_source, activity_source_id, "
            "modelo_version, minutos, motivo, computed_at) VALUES (1, 'manual', ?, ?, 9999.0, NULL, "
            "'2026-12-08T00:00:00+00:00')", (self.en_vivo, recuperacion.VERSION))
        self.conn.commit()
        out = contexto_dia._recuperacion_por_dia(self.conn, 1, DIA, DIA2)
        self.assertEqual(out, {DIA: 30.0})

    def test_intradia_horario_horas_actividad_por_dia_ignores_a_live_row_even_with_a_duration(self):
        # Forced inconsistent state (a real live session never carries duration_s) -- a direct,
        # SQL-level proof of the WHERE clause this slice added, belt-and-suspenders over the
        # natural "duration_s IS NOT NULL" exclusion every real live row already gets.
        self.conn.execute("UPDATE activity SET duration_s = 1800.0 WHERE source_id = ?", (self.en_vivo,))
        self.conn.commit()
        out = intradia_horario.horas_actividad_por_dia(self.conn, 1, {})
        self.assertIn(DIA, out)
        self.assertNotIn(DIA2, out)

    def test_reentrada_tras_carga_sees_an_empty_yesterday_when_only_the_live_one_is_there(self):
        from datetime import date
        self.assertIsNone(reentrada._tras_carga(self.conn, 1, date.fromisoformat("2026-12-09")))

    def test_reentrada_duracion_top_tercil_ignores_a_forced_live_row(self):
        # Frees the partial-unique-index slot setUp's own live session holds, so the forced
        # `en_curso` row below (person 1, same as every other row this query reads) can exist.
        db.descartar_sesion_en_vivo(self.conn, 1, self.en_vivo)
        for i, dur in enumerate((600.0, 1200.0, 1800.0)):
            self.conn.execute(
                "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
                "source) VALUES (1, ?, ?, ?, 'running', NULL, ?, 'garmin')",
                (f"r{i}", f"2026-11-{10 + i:02d}", f"2026-11-{10 + i:02d}T07:00:00", dur))
        # Forced inconsistent state, same reasoning as the intradia test above.
        self.conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
            "source, estado_sesion) VALUES (1, 'rv', '2026-11-20', '2026-11-20T07:00:00', 'running', "
            "NULL, 99999.0, 'manual', 'en_curso')")
        self.conn.commit()
        sin_forzada = reentrada._duracion_top_tercil(self.conn, 1, {"type": "running", "duration_s": 1800.0})
        self.assertTrue(sin_forzada)  # 1800 is the top of {600, 1200, 1800} -- never pulled down by 99999

    def test_sistemas_leer_actividades_counts_only_the_finished_one(self):
        datos = sistemas.leer(self.conn, 1, DIA2)
        self.assertEqual([a["source_id"] for a in datos.actividades], [self.finalizada])

    def test_recuperacion_recalcular_never_estimates_against_the_live_session(self):
        out = recuperacion.recalcular(self.conn, 1)
        self.assertEqual(out["nuevas"], 1)
        filas = self.conn.execute(
            "SELECT activity_source_id FROM recuperacion_actividad WHERE person_id = 1"
        ).fetchall()
        self.assertEqual([f["activity_source_id"] for f in filas], [self.finalizada])

    def test_musculo_detalle_ultima_vez_por_categoria_reads_the_finished_day_not_the_live_one(self):
        out = musculo_detalle._ultima_vez_por_categoria(self.conn, 1)
        self.assertEqual(out["pecho"], DIA)

    def test_musculo_detalle_volumen_excludes_the_999kg_live_set(self):
        from datetime import date
        volumen = musculo_detalle._volumen(self.conn, 1, "pecho", date.fromisoformat(DIA2), 7)
        self.assertAlmostEqual(volumen["ventana"], 50.0 * 10.0)  # the finished set alone, never +999*10

    def test_musculo_detalle_recuperacion_never_reads_the_lives_own_end_time(self):
        from datetime import date, datetime as dt, time
        # Forced inconsistent state (a real live session never carries duration_s): proves this
        # reader's own filter, not the natural "duration_s IS NULL" exclusion every real live row
        # already gets.
        self.conn.execute("UPDATE activity SET duration_s = 1800.0 WHERE source_id = ?", (self.en_vivo,))
        self.conn.commit()
        out = musculo_detalle._recuperacion(self.conn, 1, "pecho", DIA2, date.fromisoformat("2026-12-09"))
        # Invisible to this reader -> falls back to the day's own 23:59 end, never the live set's
        # own (much earlier) end time.
        esperado = dt.combine(date.fromisoformat(DIA2), time(23, 59)) + timedelta(hours=48)
        self.assertEqual(out["desde"], esperado.isoformat())

    def test_agente_leer_entreno_shows_only_the_finished_session(self):
        out = herramientas.ejecutar(self.conn, 1, "leer_entreno", {"day": DIA}, "completo")
        self.assertEqual(len(out["sesiones"]), 1)
        out_vacio = herramientas.ejecutar(self.conn, 1, "leer_entreno", {"day": DIA2}, "completo")
        self.assertEqual(out_vacio["sesiones"], [])

    def test_agente_comparar_entreno_refuses_a_day_with_only_a_live_session(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "comparar_entreno", {"fecha": DIA2}, "completo")

    def test_another_persons_live_session_never_appears_for_this_person(self):
        from datetime import date
        _sembrar_en_vivo(self.conn, person_id=2, day=DIA2)
        self.assertEqual(rutas_hoy._actividades_hoy(self.conn, 1, date.fromisoformat(DIA2)), [])
        self.assertEqual(db.load_day(self.conn, DIA2, 2)["activities"], [])


class PersonaConSoloUnaSesionEnVivoTest(unittest.TestCase):
    """Person 2 has a live session and NOTHING finished -- a different shape than the mixed-day
    fixture above, exercising the "no coverage at all" branch of two more readers."""

    def setUp(self):
        self.conn = conn = _conn(self)
        self.en_vivo = _sembrar_en_vivo(conn, person_id=2)

    def test_registro_cobertura_nunca_entreno_is_still_true(self):
        self.assertTrue(registro_cobertura._nunca_entreno(self.conn, 2))

    def test_ayuno_entreno_comparar_tendencias_is_none(self):
        self.assertIsNone(ayuno_entreno.comparar_tendencias(self.conn, 2, None, None))


class EntrenoSesionRouteTest(unittest.TestCase):
    """The per-session page: `entreno_sesion.actividad` returning None for an `en_curso` source_id
    404s the GET route and both its POST siblings (no copy key for 'in progress' exists on this
    page, ORCH-CARLOS-DELEGATES-TIER-1-1's own fallback)."""

    client = TestClient(web.app, follow_redirects=False)

    def setUp(self):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "sesion.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        db.local_person_id(self.conn)
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.finalizada = _sembrar_finalizada(self.conn)
        self.en_vivo = _sembrar_en_vivo(self.conn)

    def test_get_404s_for_the_live_session(self):
        r = self.client.get(f"/day/{DIA2}/entreno/{self.en_vivo}")
        self.assertEqual(r.status_code, 404)

    def test_get_200s_for_the_finished_session(self):
        r = self.client.get(f"/day/{DIA}/entreno/{self.finalizada}")
        self.assertEqual(r.status_code, 200)

    def test_checkin_post_404s_for_the_live_session(self):
        r = self.client.post(f"/day/{DIA2}/entreno/{self.en_vivo}/checkin", data={})
        self.assertEqual(r.status_code, 404)

    def test_dolor_post_404s_for_the_live_session(self):
        r = self.client.post(f"/day/{DIA2}/entreno/{self.en_vivo}/dolor", data={"n": "0"})
        self.assertEqual(r.status_code, 404)


class EscritoresEntrenoRehusanLaSesionEnVivoTest(unittest.TestCase):
    """Ruling 4: a session still `en_curso` is edited only through the session functions -- every
    assistant tool that would otherwise correct, split, merge or discard sets refuses it instead,
    with a clear ToolError, naming no existing session rather than reaching for the live one."""

    def setUp(self):
        self.conn = conn = _conn(self)
        self.cid = agente_conversacion.crear(conn, 1)
        self.en_vivo = _sembrar_en_vivo(conn)

    def test_corregir_entreno_refuses(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "corregir_entreno",
                                  {"dia": DIA2, "orden": 1, "reps": 12}, "ninguno", self.cid)

    def test_registrar_entreno_refuses_rather_than_create_a_second_session_that_day(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "registrar_entreno", {
                "day": DIA2, "series": [{"ejercicio": "curl", "categoria": "pecho", "reps": 10}],
            }, "ninguno", self.cid)

    def test_descartar_series_refuses(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "descartar_series", {"day": DIA2, "series": [1]},
                                  "ninguno", self.cid)

    def test_unir_sesiones_never_unions_with_the_live_session(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "unir_sesiones", {"day": DIA2}, "ninguno", self.cid)

    def test_emparejar_tiempos_reloj_never_resolves_to_the_live_session(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "emparejar_tiempos_reloj", {"dia": DIA2},
                                  "ninguno", self.cid)

    def test_marcar_habito_refuses_the_live_session_as_evidence(self):
        gid = goals.propose(self.conn, 1, "Jugar más deporte", "2026-01-01", kind="milestone",
                            deadline="2026-12-30")
        hid = goals.add_habit(self.conn, gid, "Entrenar", {"per": "week", "times": 1})
        self.conn.commit()
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "marcar_habito", {
                "habit_id": hid, "day": DIA2, "actividad": {"source": "manual", "source_id": self.en_vivo},
            }, "ninguno", self.cid)


if __name__ == "__main__":
    unittest.main()
