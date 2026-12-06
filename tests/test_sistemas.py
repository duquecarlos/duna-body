"""BODY-GIRO-SISTEMAS-1: body.sistemas's own pure per-window model -- the honest-gap rule (a
system with too little input returns nivel=None, estado="sin_datos", never a guessed zero) and
each system's own weighting, over `leer`'s one bounded read. Invented demo data only.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._rutas import contar_sql

from body import config, db, sistemas
from body.i18n import T
from body.rutas import comun

DAY = date(2027, 6, 15)


def _mkconn(case: unittest.TestCase):
    orig = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "t.db"
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _activity(conn, person_id, source_id, day, type_, start_local=None):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, 'garmin')",
        (person_id, source_id, day, start_local or f"{day}T07:00:00", type_))
    conn.commit()


def _zonas_payload(minutos: dict[int, float]) -> list[dict]:
    return [{"zoneNumber": n, "secsInZone": m * 60.0, "zoneLowBoundary": 100.0 + 10 * n}
            for n, m in minutos.items()]


def _con_zonas(conn, person_id, source_id, day, minutos: dict[int, float], type_="running"):
    _activity(conn, person_id, source_id, day, type_)
    db.guardar_detalle_actividad(conn, person_id, "garmin", source_id, "zonas", _zonas_payload(minutos))
    conn.commit()


def _fill_metric(conn, person_id, key, day, dias, value):
    """Sets `key` to `value` for every day in [day - dias + 1, day] -- a flat, no-variance series,
    enough for a baseline (sd=0 is deliberately left to the caller to then raise with one outlier
    where a test needs a real z-score)."""
    d = date.fromisoformat(day)
    for i in range(dias):
        db.set_metric(conn, (d - timedelta(i)).isoformat(), key, value, "garmin", person_id)
    conn.commit()


def _fill_referencia(conn, person_id, key, fin: str, dias: int, lo: float, hi: float):
    """BODY-TENDENCIAS-COHERENCIA-1 ruling 1: `dias` days ending on `fin` (inclusive), alternating
    `lo`/`hi` so the range has a real, non-zero spread -- a judged window's own REFERENCE never
    overlaps it, so every test comparing a window to its baseline now seeds one of these,
    non-overlapping and strictly before the window, instead of the flat 30-days-before-today
    baseline sistemas-v2 read."""
    d = date.fromisoformat(fin)
    for i in range(dias):
        valor = lo if i % 2 == 0 else hi
        db.set_metric(conn, (d - timedelta(i)).isoformat(), key, valor, "garmin", person_id)
    conn.commit()


class LeerReadsBoundedTest(unittest.TestCase):
    """`leer` costs the same handful of statements regardless of how many windows or systems the
    caller later asks `calcular`/`calcular_todas_ventanas` for."""

    def test_no_data_anywhere_still_returns_a_datos_with_empty_fields(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        self.assertEqual(datos.day, DAY.isoformat())
        self.assertEqual(datos.actividades, [])
        self.assertEqual(datos.zonas_por_actividad, {})
        self.assertEqual(datos.vo2max_series, {})
        self.assertEqual(datos.marcados, frozenset())

    def test_leers_own_cost_is_unaffected_by_how_many_windows_follow(self):
        # contar_sql only traces a connection opened AFTER it starts (tests/_rutas.py), so each
        # side opens its own fresh connection to the same seeded file.
        conn = _mkconn(self)
        _con_zonas(conn, 1, "a1", DAY.isoformat(), {2: 30.0})
        _fill_metric(conn, 1, "resting_hr", DAY.isoformat(), 90, 55.0)
        conn.commit()
        with contar_sql() as uno:
            c = db.connect()
            sistemas.leer(c, 1, DAY.isoformat())
            c.close()
        with contar_sql() as todos:
            c = db.connect()
            d = sistemas.leer(c, 1, DAY.isoformat())
            sistemas.calcular_todas_ventanas(d, sistemas.CAPAS)
            c.close()
        self.assertEqual(uno["statements"], todos["statements"])
        self.assertGreater(uno["statements"], 0)


class CorazonTest(unittest.TestCase):
    def test_no_activity_no_resting_hr_is_sin_datos(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "corazon", 7)
        self.assertEqual(r, {"clave": "corazon", "nivel": None, "estado": "sin_datos",
                              "zona": None, "resting": None, "motivo": None,
                              "fuente_key": "sistemas.fuente.corazon"})

    def test_zone_2_to_5_minutes_alone_give_a_level_with_no_baseline(self):
        conn = _mkconn(self)
        for i in range(3):
            _con_zonas(conn, 1, f"a{i}", (DAY - timedelta(i)).isoformat(), {2: 50.0, 3: 20.0})
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "corazon", 7)
        self.assertEqual(r["estado"], "con_datos")
        self.assertIsNone(r["resting"])
        self.assertIsNotNone(r["zona"])
        # 3 sessions * 70 min = 210 min over 7 days, vs. the 150 min/week reference: ratio capped at 1.
        self.assertAlmostEqual(r["nivel"], 1.0)

    def test_a_resting_hr_lower_than_baseline_lifts_the_level(self):
        conn = _mkconn(self)
        _fill_referencia(conn, 1, "resting_hr", (DAY - timedelta(7)).isoformat(), 30, 55.0, 65.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "corazon", 7)
        self.assertEqual(r["estado"], "con_datos")
        self.assertIsNone(r["zona"])
        self.assertIsNotNone(r["resting"])
        self.assertGreater(r["nivel"], 0.5)

    def test_a_single_marked_illness_day_still_clears_the_new_seven_day_floor(self):
        # BODY-GIRO-SISTEMAS-VENTANA-1 ruling 1: _floor_ventana(7) == 5, so 6 of 7 valid days
        # (one marked) now reads a level -- this used to be the under-the-old-fixed-7 case.
        conn = _mkconn(self)
        _fill_referencia(conn, 1, "resting_hr", (DAY - timedelta(7)).isoformat(), 30, 55.0, 65.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        db.crear_periodo(conn, 1, "malestar", DAY.isoformat(), DAY.isoformat())
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        self.assertIn(DAY.isoformat(), datos.marcados)
        r = sistemas.calcular(datos, "corazon", 7)
        self.assertIsNotNone(r["resting"])
        self.assertEqual(r["estado"], "con_datos")
        self.assertIsNone(r["motivo"])

    def test_three_marked_days_in_seven_fall_under_the_floor_with_motivo_marcados(self):
        # 7 stored days, 3 marked -- 4 valid, under _floor_ventana(7) == 5. Ruling 2: the window
        # had enough STORED days to clear the floor, so the honest reason is "marcados", never
        # the generic "no watch data" line.
        conn = _mkconn(self)
        _fill_metric(conn, 1, "resting_hr", (DAY - timedelta(1)).isoformat(), 30, 60.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        db.crear_periodo(conn, 1, "lesion", (DAY - timedelta(2)).isoformat(), DAY.isoformat())
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        self.assertEqual(len(datos.marcados & {(DAY - timedelta(i)).isoformat() for i in range(7)}), 3)
        r = sistemas.calcular(datos, "corazon", 7)
        self.assertIsNone(r["resting"])
        self.assertEqual(r["estado"], "sin_datos")
        self.assertEqual(r["motivo"], "marcados")


class PulmonesTest(unittest.TestCase):
    def test_no_vo2max_no_zone2_is_sin_datos(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "pulmones", 30)
        self.assertEqual(r["estado"], "sin_datos")
        self.assertIsNone(r["nivel"])

    def test_vo2max_rising_over_the_window_lifts_the_level_above_estable(self):
        conn = _mkconn(self)
        db.set_metric(conn, (DAY - timedelta(29)).isoformat(), "vo2max", 40.0, "garmin", 1)
        db.set_metric(conn, DAY.isoformat(), "vo2max", 43.0, "garmin", 1)
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "pulmones", 30)
        self.assertEqual(r["estado"], "con_datos")
        self.assertEqual(r["vo2"]["cambio"], 3.0)
        self.assertGreater(r["nivel"], sistemas.MODELO_SISTEMAS["pulmones"]["vo2_estable"])

    def test_a_single_vo2max_point_in_the_window_is_not_enough_for_a_change(self):
        conn = _mkconn(self)
        db.set_metric(conn, DAY.isoformat(), "vo2max", 43.0, "garmin", 1)
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "pulmones", 30)
        self.assertIsNone(r["vo2"])


class EsqueletoTest(unittest.TestCase):
    def test_zero_strength_and_zero_impact_sessions_is_sin_datos(self):
        conn = _mkconn(self)
        _activity(conn, 1, "a1", DAY.isoformat(), "cycling")
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "esqueleto", 7)
        self.assertEqual(r["estado"], "sin_datos")
        self.assertIsNone(r["nivel"])

    def test_one_strength_session_alone_gives_a_level(self):
        conn = _mkconn(self)
        _activity(conn, 1, "a1", DAY.isoformat(), "strength_training")
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "esqueleto", 7)
        self.assertEqual(r["estado"], "con_datos")
        self.assertIsNotNone(r["fuerza"])
        self.assertIsNotNone(r["impacto"])
        self.assertEqual(r["impacto"]["semanal"], 0.0)

    def test_running_counts_as_impact_hiking_too_cycling_never(self):
        conn = _mkconn(self)
        _activity(conn, 1, "a1", DAY.isoformat(), "running")
        _activity(conn, 1, "a2", DAY.isoformat(), "hiking")
        _activity(conn, 1, "a3", DAY.isoformat(), "cycling")
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "esqueleto", 7)
        self.assertEqual(r["impacto"]["semanal"], 2.0)


class NerviosTest(unittest.TestCase):
    def test_no_sleep_no_hrv_no_stress_data_is_sin_datos(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "nervios", 7)
        self.assertEqual(r, {"clave": "nervios", "nivel": None, "estado": "sin_datos",
                              "sueno": None, "hrv": None, "estres": None, "motivo": None,
                              "fuente_key": "sistemas.fuente.nervios"})

    def test_only_one_of_the_three_inputs_still_gives_a_level(self):
        conn = _mkconn(self)
        _fill_referencia(conn, 1, "hrv_last_night", (DAY - timedelta(7)).isoformat(), 30, 55.0, 65.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "hrv_last_night", 70.0, "garmin", 1)
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "nervios", 7)
        self.assertEqual(r["estado"], "con_datos")
        self.assertIsNone(r["sueno"])
        self.assertIsNone(r["estres"])
        self.assertIsNotNone(r["hrv"])
        # Higher HRV than baseline is better (mejor_es_bajo=False): level above centre.
        self.assertGreater(r["nivel"], sistemas._NIVEL01_CENTRO)

    def test_higher_stress_than_baseline_lowers_the_level(self):
        conn = _mkconn(self)
        _fill_referencia(conn, 1, "stress_avg", (DAY - timedelta(7)).isoformat(), 30, 15.0, 25.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "stress_avg", 40.0, "garmin", 1)
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "nervios", 7)
        self.assertEqual(r["estado"], "con_datos")
        self.assertLess(r["nivel"], sistemas._NIVEL01_CENTRO)


class FloorVentanaTest(unittest.TestCase):
    """BODY-GIRO-SISTEMAS-VENTANA-1 ruling 1: the 30/90-day floors are unchanged by construction --
    min(baselines.MIN_DAYS, ceil(0.7*dias)) is still 7 for either, since 0.7 of 30 or 90 already
    exceeds baselines.MIN_DAYS."""

    def test_floors_by_window(self):
        self.assertEqual(sistemas._floor_ventana(7), 5)
        self.assertEqual(sistemas._floor_ventana(30), 7)
        self.assertEqual(sistemas._floor_ventana(90), 7)

    def test_thirty_day_window_reads_at_exactly_seven_valid_days(self):
        conn = _mkconn(self)
        _fill_referencia(conn, 1, "resting_hr", (DAY - timedelta(30)).isoformat(), 30, 55.0, 65.0)
        for i in range(30):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        # Marks DAY-29..DAY-7 (23 days), leaving DAY-6..DAY (7 days) valid -- exactly the
        # unchanged 30-day floor.
        db.crear_periodo(conn, 1, "lesion", (DAY - timedelta(29)).isoformat(), (DAY - timedelta(7)).isoformat())
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "corazon", 30)
        self.assertIsNotNone(r["resting"])
        self.assertIsNone(r["motivo"])

    def test_thirty_day_window_with_one_fewer_valid_day_falls_under_the_unchanged_floor(self):
        conn = _mkconn(self)
        _fill_metric(conn, 1, "resting_hr", (DAY - timedelta(1)).isoformat(), 30, 60.0)
        for i in range(30):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        # Marks DAY-29..DAY-6 (24 days), leaving DAY-5..DAY (6 days) valid -- one under the
        # unchanged 30-day floor of 7, with 30 stored days overall (>= the floor).
        db.crear_periodo(conn, 1, "lesion", (DAY - timedelta(29)).isoformat(), (DAY - timedelta(6)).isoformat())
        conn.commit()
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        r = sistemas.calcular(datos, "corazon", 30)
        self.assertIsNone(r["resting"])
        self.assertEqual(r["motivo"], "marcados")


class ModeloVersionTest(unittest.TestCase):
    def test_version_bumped_for_the_new_floor(self):
        self.assertNotEqual(sistemas.VERSION, "sistemas-v1")
        self.assertEqual(sistemas.MODELO_SISTEMAS["version"], sistemas.VERSION)


class CalcularTodasVentanasTest(unittest.TestCase):
    def test_restricted_to_the_requested_capas_only(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        por_ventana = sistemas.calcular_todas_ventanas(datos, ["nervios"])
        self.assertEqual(set(por_ventana), set(sistemas.VENTANAS))
        for dias in sistemas.VENTANAS:
            self.assertEqual(set(por_ventana[dias]), {"nervios"})

    def test_unknown_capa_raises(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        with self.assertRaises(ValueError):
            sistemas.calcular(datos, "piel", 7)

    def test_unknown_dias_raises(self):
        conn = _mkconn(self)
        datos = sistemas.leer(conn, 1, DAY.isoformat())
        with self.assertRaises(ValueError):
            sistemas.calcular(datos, "corazon", 14)


class ConstruirSistemasTextoTest(unittest.TestCase):
    """BODY-GIRO-SISTEMAS-VENTANA-WIRING-1 ruling 1: `comun.construir_sistemas_texto`'s own
    `lectura` map carries the marked-days reason for a window whose system result says why
    (`motivo == "marcados"`), in both languages -- any other gap (no stored days at all) still
    reads `None` there, for the figure's own fallback line to cover."""

    def test_three_marked_days_in_seven_puts_the_marked_sentence_in_the_seven_day_lectura(self):
        conn = _mkconn(self)
        _fill_metric(conn, 1, "resting_hr", (DAY - timedelta(1)).isoformat(), 30, 60.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        db.crear_periodo(conn, 1, "lesion", (DAY - timedelta(2)).isoformat(), DAY.isoformat())
        conn.commit()
        for lang in ("es", "en"):
            t = T(lang)
            texto = comun.construir_sistemas_texto(t, conn, 1, DAY, ["corazon"])
            self.assertIsNone(texto["nivel"]["7"]["corazon"])
            self.assertEqual(texto["lectura"]["7"]["corazon"], t("sistemas.estado.sin_datos_marcados"))

    def test_no_stored_days_keeps_a_none_lectura_for_the_fixed_fallback_to_cover(self):
        conn = _mkconn(self)
        t = T("es")
        texto = comun.construir_sistemas_texto(t, conn, 1, DAY, ["corazon"])
        self.assertIsNone(texto["nivel"]["7"]["corazon"])
        self.assertIsNone(texto["lectura"]["7"]["corazon"])

    def test_thirty_and_ninety_day_windows_are_unaffected_by_the_seven_day_marked_gap(self):
        # Wide enough (200 days of reference, non-overlapping and before every one of the 7/30/90
        # windows) and mostly-unmarked for the 30- and 90-day windows to clear their own floor and
        # read a real level, never the marked-days line meant for the narrower seven-day gap.
        conn = _mkconn(self)
        _fill_referencia(conn, 1, "resting_hr", (DAY - timedelta(7)).isoformat(), 200, 55.0, 65.0)
        for i in range(7):
            db.set_metric(conn, (DAY - timedelta(i)).isoformat(), "resting_hr", 50.0, "garmin", 1)
        conn.commit()
        db.crear_periodo(conn, 1, "lesion", (DAY - timedelta(2)).isoformat(), DAY.isoformat())
        conn.commit()
        t = T("es")
        texto = comun.construir_sistemas_texto(t, conn, 1, DAY, ["corazon"])
        marcados = t("sistemas.estado.sin_datos_marcados")
        for dias in ("30", "90"):
            self.assertIsNotNone(texto["nivel"][dias]["corazon"])
            self.assertIsInstance(texto["lectura"][dias]["corazon"], str)
            self.assertNotEqual(texto["lectura"][dias]["corazon"], marcados)


class AnclaFrescuraTest(unittest.TestCase):
    """BODY-TENDENCIAS-COHERENCIA-1-M: `construir_sistemas_texto`'s own anchor stays on the
    person's latest day with data only while that day is at most `comun.ANCLA_MAX_ATRASO_DIAS`
    days before `today_local`; older, it anchors on `today_local` itself instead, so a window
    answers with the honest "no data" gap rather than naming stale data "the last 7 days"."""

    def _seed_seven_days_ending(self, conn, ultimo: str):
        _fill_referencia(conn, 1, "resting_hr", (date.fromisoformat(ultimo) - timedelta(7)).isoformat(),
                          30, 55.0, 65.0)
        for i in range(7):
            db.set_metric(conn, (date.fromisoformat(ultimo) - timedelta(i)).isoformat(), "resting_hr",
                           50.0, "garmin", 1)
        conn.commit()

    def test_latest_day_is_today_anchors_on_today(self):
        conn = _mkconn(self)
        self._seed_seven_days_ending(conn, DAY.isoformat())
        texto = comun.construir_sistemas_texto(T("es"), conn, 1, DAY, ["corazon"])
        self.assertIsNotNone(texto["nivel"]["7"]["corazon"])

    def test_two_days_stale_still_anchors_on_the_latest_day(self):
        conn = _mkconn(self)
        self._seed_seven_days_ending(conn, (DAY - timedelta(2)).isoformat())
        texto = comun.construir_sistemas_texto(T("es"), conn, 1, DAY, ["corazon"])
        self.assertIsNotNone(texto["nivel"]["7"]["corazon"])

    def test_three_days_stale_anchors_on_today_instead_of_the_old_data(self):
        conn = _mkconn(self)
        self._seed_seven_days_ending(conn, (DAY - timedelta(3)).isoformat())
        texto = comun.construir_sistemas_texto(T("es"), conn, 1, DAY, ["corazon"])
        self.assertIsNone(texto["nivel"]["7"]["corazon"])
        self.assertIsNone(texto["lectura"]["7"]["corazon"])

    def test_forty_days_stale_leaves_both_seven_and_thirty_day_windows_honest(self):
        conn = _mkconn(self)
        self._seed_seven_days_ending(conn, (DAY - timedelta(40)).isoformat())
        texto = comun.construir_sistemas_texto(T("es"), conn, 1, DAY, ["corazon"])
        self.assertIsNone(texto["nivel"]["7"]["corazon"])
        self.assertIsNone(texto["nivel"]["30"]["corazon"])


if __name__ == "__main__":
    unittest.main()
