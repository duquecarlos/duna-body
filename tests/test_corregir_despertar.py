"""BODY-DESPERTAR-REAL-4 ruling 2: `corregir_despertar`, a propuesta tool correcting Garmin's own
recorded sleep end for one night -- 'sueno' extends sleep to `hora`, 'levantado' names the actual
get-up time. Garmin's own sleep_session row is never edited; this is Body's own correction beside
it, through db.guardar_despertar_correccion/db.borrar_despertar_correccion. Invented demo data
only, no real health figures, no network.
"""
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import db, mcp
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas, propuestas
from body.i18n import T
from body.rutas import asistente, comun

DAY = "2026-11-05"
SLEEP_END = f"{DAY}T06:00:00"


def _conn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(conn)
    conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
    conn.commit()
    return conn


def _cid(conn, person_id: int = 1) -> int:
    return agente_conversacion.crear(conn, person_id)


def _sesion(conn, person_id: int = 1) -> None:
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, ?, ?)",
        (person_id, DAY, "2026-11-04T23:00:00", SLEEP_END),
    )
    conn.commit()


# ---- validation / refusals ----------------------------------------------------------------------

class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.cid = _cid(self.conn)

    def test_no_sleep_that_day_is_refused(self):
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_sin_sueno"))

    def test_hora_at_sleep_end_is_refused(self):
        _sesion(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "06:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_hora_no_posterior"))

    def test_hora_before_sleep_end_is_refused(self):
        _sesion(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "05:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_hora_no_posterior"))

    def test_hora_past_the_horizon_is_refused(self):
        _sesion(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "11:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_hora_fuera_horizonte"))

    def test_hora_just_inside_the_horizon_is_allowed(self):
        _sesion(self.conn)
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "09:59"}, "ninguno", self.cid)
        self.assertEqual(out["estado"], "propuesta")

    def test_an_unknown_tipo_is_refused(self):
        """BODY-SUENO-INICIO-2 ruling 4: 'dormido' is now a real tipo (below) -- an unknown one
        reads as any other string the enum never listed."""
        _sesion(self.conn)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "otro", "hora": "07:00"}, "ninguno", self.cid)

    def test_a_future_day_is_refused(self):
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": "2099-01-01", "tipo": "levantado", "hora": "07:00"},
                                  "ninguno", self.cid)

    def test_another_persons_sleep_is_never_seen(self):
        _sesion(self.conn, person_id=2)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_sin_sueno"))

    # ---- ruling 3: a get-up time may never land before the extended sleep end --------------------

    def test_levantado_before_an_existing_sueno_correction_is_refused(self):
        _sesion(self.conn)
        db.guardar_despertar_correccion(self.conn, 1, DAY, "sueno", "07:00", "despertar-real-v2", "persona")
        self.conn.commit()
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "06:30"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_levantado_antes_de_sueno"))

    def test_levantado_before_a_co_proposed_sueno_is_refused(self):
        _sesion(self.conn)
        herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                              {"fecha": DAY, "tipo": "sueno", "hora": "07:00"}, "ninguno", self.cid)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "levantado", "hora": "06:30"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_levantado_antes_de_sueno"))

    def test_sueno_after_an_existing_levantado_correction_is_refused(self):
        _sesion(self.conn)
        db.guardar_despertar_correccion(self.conn, 1, DAY, "levantado", "07:00", "despertar-real-v2", "persona")
        self.conn.commit()
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "sueno", "hora": "07:30"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_levantado_antes_de_sueno"))

    def test_sueno_after_a_co_proposed_levantado_is_refused(self):
        _sesion(self.conn)
        herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                              {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "sueno", "hora": "07:30"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_levantado_antes_de_sueno"))

    def test_correctly_ordered_sueno_and_levantado_both_succeed(self):
        _sesion(self.conn)
        out_sueno = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                          {"fecha": DAY, "tipo": "sueno", "hora": "06:30"}, "ninguno", self.cid)
        out_levantado = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                              {"fecha": DAY, "tipo": "levantado", "hora": "07:00"},
                                              "ninguno", self.cid)
        self.assertEqual(out_sueno["estado"], "propuesta")
        self.assertEqual(out_levantado["estado"], "propuesta")
        self.assertEqual(propuestas.aplicar(self.conn, 1, out_sueno["propuesta_id"])["estado"], "aplicada")
        self.assertEqual(propuestas.aplicar(self.conn, 1, out_levantado["propuesta_id"])["estado"], "aplicada")


# ---- 'dormido': a claimed sleep START, strictly BEFORE Garmin's own recorded start -------------
# BODY-SUENO-INICIO-2 ruling 4. Garmin's own start here is 00:28 on DAY -- Carlos's own surface
# (6 Dec 2026, relayed by the desk), invented data, same shape.

GARMIN_START = f"{DAY}T00:28:00"


def _sesion_dormido(conn, person_id: int = 1, start_local: str = GARMIN_START, end_local: str = SLEEP_END) -> None:
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, ?, ?)",
        (person_id, DAY, start_local, end_local),
    )
    conn.commit()


class DormidoTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.cid = _cid(self.conn)

    def test_evening_before_resolves_to_dia_offset_minus_one_and_adds_238_minutes(self):
        """20:30 the evening before Garmin's own 00:28 start -> dia_offset -1, 238 minutes."""
        _sesion_dormido(self.conn)
        db.set_metric(self.conn, DAY, "sleep_minutes", 332.0, "garmin", 1)
        self.conn.commit()
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": "20:30"}, "ninguno", self.cid)
        self.assertEqual(out["estado"], "propuesta")
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        fila = db.despertar_correcciones(self.conn, 1, DAY)["dormido"]
        self.assertEqual((fila["hora_local"], fila["dia_offset"], fila["origen"]), ("20:30", -1, "asistente"))
        self.assertEqual(db.day_values(self.conn, DAY, 1)["sleep_minutes"], 332 + 238)

    def test_same_night_slightly_early_resolves_to_dia_offset_zero(self):
        """00:10, before the 00:28 start on the SAME calendar day -> dia_offset 0, 18 minutes."""
        _sesion_dormido(self.conn)
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": "00:10"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        fila = db.despertar_correcciones(self.conn, 1, DAY)["dormido"]
        self.assertEqual((fila["hora_local"], fila["dia_offset"]), ("00:10", 0))

    def test_no_sleep_that_day_is_refused(self):
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "dormido", "hora": "20:30"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_sin_sueno"))

    def test_hora_at_garmins_start_is_refused(self):
        _sesion_dormido(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "dormido", "hora": "00:28"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_inicio_no_anterior"))

    def test_hora_shortly_after_garmins_start_is_the_no_anterior_refusal_not_the_horizon_one(self):
        """BODY-SUENO-INICIO-2-M ruling (a), the nearest reading: 01:00 is only 32 minutes AFTER
        the 00:28 start on the wake day itself, against 23h28m before it the evening before -- the
        wake-day reading is nearer, so it is kept and refused as 'at or after Garmin's start',
        never read as the (much farther) evening-before instant."""
        _sesion_dormido(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "dormido", "hora": "01:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_inicio_no_anterior"))

    def test_hora_far_on_the_wake_day_resolves_to_the_nearer_evening_before_and_is_refused_by_horizon(self):
        """BODY-SUENO-INICIO-2-M ruling (a): 17:00 is 16h32m AFTER the 00:28 start read on the wake
        day, against 7h28m BEFORE it read the evening before -- the evening-before reading is
        nearer, so dia_offset -1 is kept and THAT is what the horizon (6h) refuses, not the
        'must be before start' refusal."""
        _sesion_dormido(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "dormido", "hora": "17:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_inicio_fuera_horizonte"))

    def test_hora_before_the_horizon_is_refused(self):
        """MODELO['horizonte_inicio_horas'] = 6 -- 18:20 the evening before is 6h08m before the
        00:28 start, just past it."""
        _sesion_dormido(self.conn)
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "dormido", "hora": "18:20"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_inicio_fuera_horizonte"))

    def test_hora_just_inside_the_horizon_is_allowed(self):
        """18:30, exactly 5h58m before the 00:28 start -- inside the 6-hour horizon."""
        _sesion_dormido(self.conn)
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": "18:30"}, "ninguno", self.cid)
        self.assertEqual(out["estado"], "propuesta")

    def test_gap_only_window_proposes_with_takes_your_word_evidence_and_low_confidence(self):
        """Ruling 4: no intraday heart-rate data at all over the claimed window (the default in
        this fixture, no intradia rows seeded) -- NOT a refusal. The proposal still carries a low
        confianza and `ventana_sin_datos: True`, the person's own word, never a guess."""
        _sesion_dormido(self.conn)
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": "20:30"}, "ninguno", self.cid)
        despues = out["_registro"]["despues_json"]
        self.assertEqual(despues["confianza"], "baja")
        self.assertTrue(despues["ventana_sin_datos"])

    def test_hora_shortly_after_an_earlier_garmin_start_is_the_no_anterior_refusal(self):
        """BODY-SUENO-INICIO-2-M ruling (a), a different night: Garmin's own start is 22:30 the
        evening before DAY. 23:00 is only 30 minutes AFTER that start read the evening before,
        against 24h30m AFTER it read on the wake day -- the evening-before reading is nearer, so
        it is kept and refused as 'at or after Garmin's start'."""
        _sesion_dormido(self.conn, start_local=f"2026-11-04T22:30:00")
        with self.assertRaises(herramientas.ToolError) as ctx:
            herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                  {"fecha": DAY, "tipo": "dormido", "hora": "23:00"}, "ninguno", self.cid)
        self.assertEqual(ctx.exception.args[0], T("es")("agente.error.despertar_inicio_no_anterior"))

    def test_hora_shortly_before_an_earlier_garmin_start_resolves_to_dia_offset_minus_one(self):
        """Same night as above (Garmin's own start 22:30 the evening before DAY): 21:15 read the
        evening before is 75 minutes BEFORE that start, nearer than the 22h45m it would be AFTER
        start if read on the wake day -- dia_offset -1, 75 minutes added."""
        _sesion_dormido(self.conn, start_local=f"2026-11-04T22:30:00")
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": "21:15"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        fila = db.despertar_correcciones(self.conn, 1, DAY)["dormido"]
        self.assertEqual((fila["hora_local"], fila["dia_offset"]), ("21:15", -1))
        despues = out["_registro"]["despues_json"]
        self.assertEqual(despues["dia_offset"], -1)

    def test_dormido_never_crosses_an_existing_levantado(self):
        """Ruling 4: structurally impossible (dormido is always before Garmin's own start,
        levantado always after Garmin's own end) -- never refused for crossing, unlike
        sueno/levantado's own mutual ordering check."""
        _sesion_dormido(self.conn)
        db.guardar_despertar_correccion(self.conn, 1, DAY, "levantado", "06:30", "despertar-real-v2", "persona")
        self.conn.commit()
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": "20:30"}, "ninguno", self.cid)
        self.assertEqual(out["estado"], "propuesta")


# ---- apply / undo ---------------------------------------------------------------------------------

class ApplyUndoTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.cid = _cid(self.conn)
        _sesion(self.conn)

    def test_apply_writes_the_correction(self):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        resultado = propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        fila = db.despertar_correcciones(self.conn, 1, DAY)["levantado"]
        self.assertEqual(fila["hora_local"], "07:00")
        self.assertEqual(fila["origen"], "asistente")
        # Garmin's own row is never touched
        sesion = self.conn.execute(
            "SELECT end_local FROM sleep_session WHERE person_id = 1 AND day = ?", (DAY,)).fetchone()
        self.assertEqual(sesion["end_local"], SLEEP_END)

    def test_undo_removes_a_correction_that_did_not_exist_before(self):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        resultado = propuestas.deshacer(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "deshecha")
        self.assertEqual(db.despertar_correcciones(self.conn, 1, DAY), {})

    def test_undo_restores_a_prior_correction_of_the_same_tipo(self):
        db.guardar_despertar_correccion(self.conn, 1, DAY, "levantado", "06:30", "despertar-real-v1", "persona")
        self.conn.commit()
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        resultado = propuestas.deshacer(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "deshecha")
        fila = db.despertar_correcciones(self.conn, 1, DAY)["levantado"]
        self.assertEqual((fila["hora_local"], fila["origen"]), ("06:30", "persona"))

    def test_a_pre_existing_sueno_row_survives_untouched_through_a_levantado_apply_and_undo(self):
        """BODY-DESPERTAR-REAL-6A-R2 ruling 1: apply/undo write only THEIR OWN tipo -- the other
        tipo's row is never read, written or restored by them."""
        db.guardar_despertar_correccion(self.conn, 1, DAY, "sueno", "06:20", "despertar-real-v1", "persona")
        self.conn.commit()
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        self.assertEqual(set(db.despertar_correcciones(self.conn, 1, DAY)), {"sueno", "levantado"})
        propuestas.deshacer(self.conn, 1, out["propuesta_id"])
        fila = db.despertar_correcciones(self.conn, 1, DAY)["sueno"]
        self.assertEqual((fila["hora_local"], fila["origen"]), ("06:20", "persona"))

    def test_applying_twice_the_second_is_refused(self):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        resultado = propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "ya_resuelta")


# ---- drift ----------------------------------------------------------------------------------------

class DriftTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.cid = _cid(self.conn)
        _sesion(self.conn)

    def test_drift_on_apply_refuses(self):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        db.guardar_despertar_correccion(self.conn, 1, DAY, "levantado", "06:20", "despertar-real-v1", "persona")
        self.conn.commit()
        resultado = propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "propuesta_desactualizada")

    def test_drift_on_undo_refuses(self):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        db.guardar_despertar_correccion(self.conn, 1, DAY, "levantado", "06:20", "despertar-real-v1", "persona")
        self.conn.commit()
        resultado = propuestas.deshacer(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "propuesta_desactualizada")

    def test_a_write_to_the_other_tipo_is_not_drift(self):
        """BODY-DESPERTAR-REAL-6A-R2 ruling 1: drift is scoped to the propuesta's own tipo --
        a write to the OTHER tipo never blocks apply or undo."""
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        db.guardar_despertar_correccion(self.conn, 1, DAY, "sueno", "06:20", "despertar-real-v1", "persona")
        self.conn.commit()
        resultado = propuestas.aplicar(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        resultado = propuestas.deshacer(self.conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "deshecha")


# ---- card: title and summary, es/en ----------------------------------------------------------------

class CardTextTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.cid = _cid(self.conn)
        _sesion(self.conn)
        self.defs = comun._defs(self.conn)

    def _tarjeta(self, lang: str, tipo: str = "levantado", hora: str = "07:00"):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": tipo, "hora": hora}, "ninguno", self.cid)
        return asistente._tarjeta_propuesta(T(lang), self.defs, out["_registro"])

    def test_title_es(self):
        self.assertEqual(T("es")("asistente.propuesta.titulo.corregir_despertar"), "Corregir despertar")

    def test_title_en(self):
        self.assertEqual(T("en")("asistente.propuesta.titulo.corregir_despertar"), "Correct wake-up")

    def test_levantado_summary_names_both_times_es(self):
        t = self._tarjeta("es", tipo="levantado", hora="07:00")
        self.assertIn("07:00", t["despues"])
        self.assertIn("06:00", t["despues"])

    def test_levantado_summary_names_both_times_en(self):
        t = self._tarjeta("en", tipo="levantado", hora="07:00")
        self.assertIn("07:00", t["despues"])
        self.assertIn("06:00", t["despues"])

    def test_sueno_summary_es(self):
        t = self._tarjeta("es", tipo="sueno", hora="06:30")
        self.assertIn("06:30", t["despues"])
        self.assertIn("06:00", t["despues"])

    def test_sueno_summary_en(self):
        t = self._tarjeta("en", tipo="sueno", hora="06:30")
        self.assertIn("06:30", t["despues"])
        self.assertIn("06:00", t["despues"])

    def _tarjeta_dormido(self, lang: str, hora: str = "20:30"):
        """BODY-SUENO-INICIO-CHAT-TARJETA-1: a separate fixture, Garmin's own recorded START
        (`_sesion_dormido`'s `GARMIN_START`), replacing `setUp`'s own end-only `_sesion` row for
        the same (person_id, day) -- the table's own UNIQUE pair, never a second row."""
        self.conn.execute("DELETE FROM sleep_session WHERE person_id = 1 AND day = ?", (DAY,))
        _sesion_dormido(self.conn)
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "dormido", "hora": hora}, "ninguno", self.cid)
        return asistente._tarjeta_propuesta(T(lang), self.defs, out["_registro"])

    def test_dormido_summary_es(self):
        """BODY-SUENO-INICIO-CHAT-TARJETA-1: the chat card names the claimed START and Garmin's
        own recorded start, never the 'levantado' wording."""
        t = self._tarjeta_dormido("es")
        self.assertIn("20:30", t["despues"])
        self.assertIn("00:28", t["despues"])
        self.assertIn("Te dormiste", t["despues"])
        self.assertNotIn("Te levantaste", t["despues"])
        self.assertNotIn("despertar", t["despues"])

    def test_dormido_summary_en(self):
        t = self._tarjeta_dormido("en")
        self.assertIn("20:30", t["despues"])
        self.assertIn("00:28", t["despues"])
        self.assertIn("fell asleep", t["despues"])
        self.assertNotIn("woke up", t["despues"])

    def test_dormido_card_names_the_gap_only_window_as_evidence(self):
        """Ruling (b): when `estimar_inicio` found the whole window `ventana_sin_datos`, the chat
        card carries the SAME 'takes your word' line Día's own card shows (ruling 6), never
        silently dropping it the way the pre-fix 'levantado'-shaped card would have (that branch
        never reads `ventana_sin_datos` at all)."""
        t = self._tarjeta_dormido("es")
        self.assertIn("no registra datos", t["despues"])

    def test_card_render_never_raises_on_a_malformed_despues(self):
        tarjeta = asistente._tarjeta_propuesta_segura(T("es"), self.defs, {
            "id": 999, "accion": "corregir_despertar", "despues_json": {}, "antes_json": {},
            "estado": "propuesta", "expira_en": "2026-11-09T00:10:00+00:00", "aplicada_via": None,
        })
        self.assertIn("despues", tarjeta)


class EvidenceLineTest(unittest.TestCase):
    """The card names the evidence by source, only when despertar_real.estimar found any."""

    def setUp(self):
        self.conn = _conn(self)
        self.cid = _cid(self.conn)
        _sesion(self.conn)
        self.defs = comun._defs(self.conn)

    def test_no_evidence_adds_no_extra_line(self):
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        tarjeta = asistente._tarjeta_propuesta(T("es"), self.defs, out["_registro"])
        self.assertNotIn("\n", tarjeta["despues"])

    def test_a_logged_meal_is_named_as_evidence(self):
        db.set_metric(self.conn, DAY, "resting_hr", 55.0, "garmin", 1)
        db.crear_comida(self.conn, 1, DAY, [{"metric_key": db.INGESTA_METRIC_KEYS[0], "amount": 50.0,
                                              "estimado": True}], "Desayuno", f"{DAY}T06:40:00")
        self.conn.commit()
        out = herramientas.ejecutar(self.conn, 1, "corregir_despertar",
                                    {"fecha": DAY, "tipo": "levantado", "hora": "07:00"}, "ninguno", self.cid)
        tarjeta = asistente._tarjeta_propuesta(T("es"), self.defs, out["_registro"])
        self.assertIn("comida registrada", tarjeta["despues"])


# ---- catalog parity: in-app registry, stdio MCP -----------------------------------------------

class CatalogParityTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _sesion(self.conn)

    def test_listed_in_the_in_app_registry(self):
        nombres = {h["nombre"] for h in herramientas.HERRAMIENTAS if h["tipo"] == "propuesta"}
        self.assertIn("corregir_despertar", nombres)

    def test_listed_over_stdio_mcp(self):
        sesion = mcp._Sesion(self.conn, 1)
        nombres = {t["name"] for t in mcp._lista_herramientas(sesion)}
        self.assertIn("corregir_despertar", nombres)

    def test_not_in_acciones_reemplazables(self):
        self.assertNotIn("corregir_despertar", propuestas.ACCIONES_REEMPLAZABLES)


if __name__ == "__main__":
    unittest.main()
