"""BODY-FUERZA-DESCANSOS-1: body/fuerza_descansos.py's pure model -- rest slots read from
`workout_set` (never recomputed with a second formula), and the zone-based comparison against
the person's own earlier strength sessions sharing the SAME dominant body zone
(anatomia.grupos_de_categorias), never a different sport type and never a population norm.
Invented fixtures only, never a real figure.

BODY-FUERZA-DESCANSOS-2 ruling 1: a session with at least one stored, non-excluded 'rest' row
keeps reading it (unchanged from -1, `origen` "registrado" added to each entry); a session with
NONE derives its rest list from `entreno_sesion.series_de_sets`'s own `rest_after_s` gap, the SAME
number the set list's own "Rest: ..." line prints (`origen` "calculado") -- so the two can never
disagree, including the degenerate case where that gap is exactly 0.0 seconds (a corrected rest
slot sitting back-to-back with the active set after it): `series_de_sets` reports that gap too
(only a NEGATIVE one is dropped to None), so the block reports it too, honestly.
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import config, db, entreno_sesion, fuerza_descansos, garmin_adapter


def _reset_db(tc: unittest.TestCase, name: str) -> "db.sqlite3.Connection":
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    db.local_person_id(conn)
    return conn


def _activity(conn, person_id: int, source_id: str, day: str, start_local: str, duration_s: float,
              type_: str = "strength_training") -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
        "distance_m, avg_hr, max_hr, calories, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL, NULL, NULL, 'garmin')",
        (person_id, source_id, day, start_local, type_, duration_s),
    )
    conn.commit()


def _active(category: str | None, exercise: str | None, reps: float | None, weight_value: float | None,
            start_local: str, duration_s: float | None = 60.0) -> garmin_adapter.ExerciseSet:
    return garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise=exercise, reps=reps, weight_value=weight_value,
        weight_unit="kg" if weight_value is not None else None, duration_s=duration_s, start_local=start_local,
    )


def _rest(duration_s: float | None, start_local: str | None) -> garmin_adapter.ExerciseSet:
    return garmin_adapter.ExerciseSet(set_type="rest", duration_s=duration_s, start_local=start_local)


def _hr_payload(muestras: list[tuple[str, float]]) -> dict:
    """The same heartRateValues shape tests/test_entreno_sesion.py's CurvaTest already writes
    through db.guardar_intradia -- America/Bogota is UTC-5 year round, demo.py's own convention."""
    out = []
    for t_local, v in muestras:
        ms = int((datetime.fromisoformat(t_local) + timedelta(hours=5)).replace(tzinfo=timezone.utc)
                  .timestamp() * 1000)
        out.append([ms, v])
    return {"heartRateValues": out}


def _sesion_fuerza(conn, person_id: int, source_id: str, day: str, categoria: str, rest_s: float,
                    reps: float = 8.0, weight: float = 50.0, start_hour: str = "18:00:30") -> None:
    """Two active sets of the one categoria, one rest of `rest_s` between them -- enough for every
    comparable figure (ruling 1) without needing a stored HR series (caida_mediana_ppm stays None,
    gated out of every assertion that does not need it)."""
    t0 = datetime.fromisoformat(f"{day}T{start_hour}")
    fin1 = t0 + timedelta(seconds=60.0)
    inicio2 = fin1 + timedelta(seconds=rest_s)
    fin2 = inicio2 + timedelta(seconds=60.0)
    _activity(conn, person_id, source_id, day, t0.isoformat(), (fin2 - t0).total_seconds())
    sets = [
        _active(categoria, "ejercicio", reps, weight, t0.isoformat()),
        _rest(rest_s, fin1.isoformat()),
        _active(categoria, "ejercicio", reps, weight, inicio2.isoformat()),
    ]
    db.save_exercise_sets(conn, person_id, "garmin", source_id, sets)


class DescansosOrdenTest(unittest.TestCase):
    """Ruling 1: rests in order, each with its own stored duration and entreno_sesion.curva's own
    per-rest heart-rate drop -- never a second formula."""

    DAY = "2026-11-12"

    def setUp(self):
        self.conn = _reset_db(self, "orden.db")
        _activity(self.conn, 1, "s1", self.DAY, f"{self.DAY}T18:00:30", 390.0)

    def test_rests_in_order_with_duration_and_drop(self):
        sets = [
            _active("SQUAT", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:00:30"),       # ends 18:01:30
            _rest(120.0, f"{self.DAY}T18:01:30"),
            _active("SQUAT", "sentadilla", 8.0, 55.0, f"{self.DAY}T18:03:30"),       # ends 18:04:30
            _rest(90.0, f"{self.DAY}T18:04:30"),
            _active("SQUAT", "sentadilla", 8.0, 55.0, f"{self.DAY}T18:06:00"),       # ends 18:07:00
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", "s1", sets)
        db.guardar_intradia(self.conn, 1, self.DAY, "intradia_fc", _hr_payload([
            (f"{self.DAY}T18:02", 120.0), (f"{self.DAY}T18:03", 95.0),   # inside rest 1 -> drop 25
            (f"{self.DAY}T18:05", 110.0), (f"{self.DAY}T18:06", 85.0),   # inside rest 2 -> drop 25
        ]))
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, "s1")
        out = fuerza_descansos.descansos(self.conn, 1, a)
        self.assertEqual(out, [
            {"orden": 2, "tras_ejercicio": "sentadilla", "duracion_s": 120.0, "caida_ppm": 25.0,
             "origen": "registrado"},
            {"orden": 4, "tras_ejercicio": "sentadilla", "duracion_s": 90.0, "caida_ppm": 25.0,
             "origen": "registrado"},
        ])


class DescansosExcluidoCorregidoTest(unittest.TestCase):
    """Ruling 1 of -1: a rest slot the person excluded, or corrected into a set, is dropped from
    the REGISTERED list -- -1's own rule, unchanged. BODY-FUERZA-DESCANSOS-2 ruling 1: this
    fixture's only stored 'rest' row is the one excluded/corrected here, so the session now stores
    ZERO non-excluded rest rows -- it falls back to the calculated gap, the SAME one the set
    list's own "Rest: ..." line already prints (`series_de_sets`' own `rest_after_s`), rather than
    disappearing from the block while the list still shows it."""

    DAY = "2026-11-13"
    SOURCE_ID = "s1"

    def setUp(self):
        self.conn = _reset_db(self, "excluido.db")
        _activity(self.conn, 1, self.SOURCE_ID, self.DAY, f"{self.DAY}T18:00:00", 180.0)
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:00:00"),
            _rest(90.0, f"{self.DAY}T18:01:00"),
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:02:30"),
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)

    def test_an_excluded_stored_rest_falls_back_to_the_calculated_gap(self):
        db.set_series_excluida(self.conn, 1, "garmin", self.SOURCE_ID, 2, True)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        # The two active sets' own timestamps still carry a 90s gap between them (the SAME number
        # the excluded row itself had, by this fixture's own construction) -- read back now as
        # "calculado", never silently dropped.
        self.assertEqual(fuerza_descansos.descansos(self.conn, 1, a), [
            {"orden": 1, "tras_ejercicio": "sentadilla", "duracion_s": 90.0, "caida_ppm": None,
             "origen": "calculado"},
        ])

    def test_a_corrected_rest_becomes_a_set_leaving_two_zero_length_gaps(self):
        # db.exercise_sets always reads a corrected slot's own set_type as 'active'
        # (BODY-SERIES-ORDEN-1 ruling 1), whatever the watch's own alternating slot said -- so
        # this session, too, now stores zero non-excluded rest rows. The corrected slot keeps the
        # former rest row's own timing (18:01:00, 90s), landing it back-to-back with the active
        # set on each side -- series_de_sets' own gap for each is 0.0s (not None: only a NEGATIVE
        # gap is dropped), so the calculated path reports both, exactly as the set list would.
        db.correct_exercise_set(self.conn, 1, "garmin", self.SOURCE_ID, 2, exercise="plancha",
                                  category="core", reps=1.0, weight_kg=0.0)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        self.assertEqual(fuerza_descansos.descansos(self.conn, 1, a), [
            {"orden": 1, "tras_ejercicio": "sentadilla", "duracion_s": 0.0, "caida_ppm": None,
             "origen": "calculado"},
            {"orden": 2, "tras_ejercicio": "plancha", "duracion_s": 0.0, "caida_ppm": None,
             "origen": "calculado"},
        ])

    def test_the_excluded_rest_s_gap_still_counts_in_resumen(self):
        db.set_series_excluida(self.conn, 1, "garmin", self.SOURCE_ID, 2, True)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 1)
        self.assertEqual(resumen["origen"], "calculado")


class DescansosCalculadosTest(unittest.TestCase):
    """BODY-FUERZA-DESCANSOS-2 ruling 1: the calculated fallback, read only when a session stores
    no non-excluded rest row at ALL -- the SAME gap `entreno_sesion.series_de_sets` already
    computes for the set list's own "Rest: ..." line, never a second formula."""

    DAY = "2026-11-16"
    SOURCE_ID = "s1"

    def setUp(self):
        self.conn = _reset_db(self, "calculado.db")

    def _actividad(self, source_id: str, duration_s: float) -> None:
        _activity(self.conn, 1, source_id, self.DAY, f"{self.DAY}T18:00:30", duration_s)

    def test_calculated_only_no_stored_rows_at_all(self):
        self._actividad(self.SOURCE_ID, 210.0)
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:00:30"),  # ends 18:01:30
            _active("pierna", "sentadilla", 8.0, 55.0, f"{self.DAY}T18:03:00"),  # gap 90s
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        self.assertEqual(fuerza_descansos.descansos(self.conn, 1, a), [
            {"orden": 1, "tras_ejercicio": "sentadilla", "duracion_s": 90.0, "caida_ppm": None,
             "origen": "calculado"},
        ])
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 1)
        self.assertEqual(resumen["origen"], "calculado")
        self.assertEqual(resumen["descanso_mediana_s"], 90.0)

    def test_mixed_with_an_excluded_active_set_the_gap_still_counts(self):
        self._actividad(self.SOURCE_ID, 330.0)
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:00:30"),  # set 1, ends 18:01:30
            _active("pierna", "sentadilla", 8.0, 55.0, f"{self.DAY}T18:03:00"),  # set 2 (excluded), ends 18:04:00
            _active("pierna", "sentadilla", 8.0, 60.0, f"{self.DAY}T18:06:00"),  # set 3
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        db.set_series_excluida(self.conn, 1, "garmin", self.SOURCE_ID, 2, True)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        # BODY-FUERZA-DESCANSOS-2 ruling 1: "An excluded set keeps -1's rule (series_de_sets' own
        # inclusion)" -- an excluded ACTIVE set's own gaps still count, exactly as the set list's
        # own "Rest: ..." line still shows them (body/rutas/entreno_sesion.py's `_series_ctx`
        # never filters by `excluded_by_person`).
        self.assertEqual(fuerza_descansos.descansos(self.conn, 1, a), [
            {"orden": 1, "tras_ejercicio": "sentadilla", "duracion_s": 90.0, "caida_ppm": None,
             "origen": "calculado"},
            {"orden": 2, "tras_ejercicio": "sentadilla", "duracion_s": 120.0, "caida_ppm": None,
             "origen": "calculado"},
        ])
        # The excluded set's own reps/weight never count toward volume -- -1's existing rule,
        # untouched (`activos_reales` filters it; `_descansos_calculados_de` does not, same as
        # the registered path never filtered a corrected/excluded active set out of its own key).
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["volumen_kg"], 8.0 * 50.0 + 8.0 * 60.0)

    def test_no_rests_at_all_is_an_honest_gap_not_a_contradiction(self):
        self._actividad(self.SOURCE_ID, 60.0)
        sets = [_active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:00:30")]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        self.assertEqual(fuerza_descansos.descansos(self.conn, 1, a), [])
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 0)
        self.assertIsNone(resumen["origen"])
        # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: this one set IS timed (its own start_local is
        # set), so the honest gap is "sin_pausas" -- a timed session that genuinely took no pause
        # -- never "sin_tiempos".
        self.assertEqual(resumen["motivo_sin_descansos"], "sin_pausas")
        self.assertEqual(resumen["series_con_hora"], 1)


class DescansoSinDuracionTest(unittest.TestCase):
    """Ruling 1: a rest the watch stored no duration for is kept, with an honest None -- never
    dropped from the list."""

    DAY = "2026-11-14"

    def test_kept_with_none_never_dropped(self):
        conn = _reset_db(self, "sin_duracion.db")
        _activity(conn, 1, "s1", self.DAY, f"{self.DAY}T18:00:00", 120.0)
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:00:00"),
            _rest(None, None),
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T18:02:00"),
        ]
        db.save_exercise_sets(conn, 1, "garmin", "s1", sets)
        conn.commit()
        a = entreno_sesion.actividad(conn, 1, self.DAY, "s1")
        out = fuerza_descansos.descansos(conn, 1, a)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["orden"], 2)
        self.assertIsNone(out[0]["duracion_s"])
        self.assertIsNone(out[0]["caida_ppm"])


class ComparacionZonaTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the pool is the person's own EARLIER strength
    sessions sharing the SAME dominant body zone -- a chest-only day never pools with a legs day,
    and the figure's own habitual value needs at least HISTORIAL_MIN qualifying sessions."""

    TODAY = "2026-11-20"

    def setUp(self):
        self.conn = _reset_db(self, "zona.db")
        # The chest-only day: dominant zone "pecho" -- never matches the leg day below.
        _sesion_fuerza(self.conn, 1, "pecho1", "2026-11-01", "BENCH_PRESS", rest_s=200.0)
        # Three earlier leg days (dominant "cuadriceps"), each with its own known rest/volume so
        # the pooled median is a fixed, checkable number.
        for i, (day, rest_s) in enumerate((("2026-11-05", 60.0), ("2026-11-08", 70.0), ("2026-11-11", 80.0))):
            _sesion_fuerza(self.conn, 1, f"pierna{i}", day, "SQUAT", rest_s=rest_s)
        self.conn.commit()

    def _resumen_de_hoy(self, rest_s: float) -> dict:
        _sesion_fuerza(self.conn, 1, "hoy", self.TODAY, "SQUAT", rest_s=rest_s)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.TODAY, "hoy")
        return fuerza_descansos.resumen(self.conn, 1, a)

    def test_the_chest_only_day_never_enters_a_leg_days_pool(self):
        r = self._resumen_de_hoy(rest_s=200.0)
        comp = r["comparacion"]
        self.assertEqual(comp["zona_comparada"], "cuadriceps")
        self.assertEqual(comp["n_sesiones"], 3)  # the three leg days only, never the chest day

    def test_habitual_figures_and_their_three_way_code(self):
        r = self._resumen_de_hoy(rest_s=200.0)
        comp = r["comparacion"]
        # Pool: rest 60/70/80 -> median 70; work:rest 120/60=2.0, 120/70, 120/80=1.5 -> median 120/70;
        # volume 800kg every pool session (8*50 + 8*50) -> median 800.
        self.assertEqual(comp["descanso_mediana_s"]["habitual"], 70.0)
        self.assertEqual(comp["descanso_mediana_s"]["n"], 3)
        self.assertAlmostEqual(comp["ratio_trabajo_descanso"]["habitual"], 120.0 / 70.0)
        self.assertEqual(comp["volumen_kg"]["habitual"], 800.0)
        # Today's own rest (200s) is far above every band -> "mas"; today's own volume (800) matches.
        self.assertEqual(comp["descanso_mediana_s"]["codigo"], "mas")
        self.assertEqual(comp["volumen_kg"]["codigo"], "igual")
        # No stored heart-rate series anywhere in this fixture -- an honest gap, never a guess.
        self.assertIsNone(comp["caida_mediana_ppm"]["habitual"])
        self.assertIsNone(comp["caida_mediana_ppm"]["codigo"])

    def test_under_historial_min_qualifying_sessions_is_an_honest_gap(self):
        # Drop one of the three leg days below HISTORIAL_MIN (3) -- only 2 qualifying sessions
        # left, so every comparable figure reads an honest None, never a guess off 2 sessions.
        self.conn.execute("DELETE FROM workout_set WHERE person_id = 1 AND activity_source_id = 'pierna0'")
        self.conn.execute("DELETE FROM activity WHERE person_id = 1 AND source_id = 'pierna0'")
        self.conn.commit()
        r = self._resumen_de_hoy(rest_s=200.0)
        comp = r["comparacion"]
        self.assertEqual(comp["n_sesiones"], 2)
        for figura in fuerza_descansos._FIGURAS_COMPARABLES:
            self.assertIsNone(comp[figura]["habitual"])
            self.assertIsNone(comp[figura]["codigo"])


class CodigoBandasTest(unittest.TestCase):
    """Ruling 1's own three-way band classification, pure -- each figure's own band edge."""

    def test_descanso_mediana_s_band_is_15_seconds(self):
        self.assertEqual(fuerza_descansos._codigo("descanso_mediana_s", 65.0, 50.0), "igual")  # +15, not over
        self.assertEqual(fuerza_descansos._codigo("descanso_mediana_s", 66.0, 50.0), "mas")
        self.assertEqual(fuerza_descansos._codigo("descanso_mediana_s", 35.0, 50.0), "igual")  # -15, not under
        self.assertEqual(fuerza_descansos._codigo("descanso_mediana_s", 34.0, 50.0), "menos")

    def test_ratio_trabajo_descanso_band_is_point_1(self):
        self.assertEqual(fuerza_descansos._codigo("ratio_trabajo_descanso", 0.1, 0.0), "igual")   # +0.1, not over
        self.assertEqual(fuerza_descansos._codigo("ratio_trabajo_descanso", 0.11, 0.0), "mas")
        self.assertEqual(fuerza_descansos._codigo("ratio_trabajo_descanso", -0.1, 0.0), "igual")  # -0.1, not under
        self.assertEqual(fuerza_descansos._codigo("ratio_trabajo_descanso", -0.11, 0.0), "menos")

    def test_caida_mediana_ppm_band_is_3_bpm(self):
        self.assertEqual(fuerza_descansos._codigo("caida_mediana_ppm", 23.0, 20.0), "igual")
        self.assertEqual(fuerza_descansos._codigo("caida_mediana_ppm", 24.0, 20.0), "mas")
        self.assertEqual(fuerza_descansos._codigo("caida_mediana_ppm", 17.0, 20.0), "igual")
        self.assertEqual(fuerza_descansos._codigo("caida_mediana_ppm", 16.0, 20.0), "menos")

    def test_volumen_kg_band_is_a_10_percent_share_of_the_habitual(self):
        self.assertEqual(fuerza_descansos._codigo("volumen_kg", 110.0, 100.0), "igual")
        self.assertEqual(fuerza_descansos._codigo("volumen_kg", 111.0, 100.0), "mas")
        self.assertEqual(fuerza_descansos._codigo("volumen_kg", 90.0, 100.0), "igual")
        self.assertEqual(fuerza_descansos._codigo("volumen_kg", 89.0, 100.0), "menos")

    def test_a_zero_habitual_volume_gives_no_code(self):
        self.assertIsNone(fuerza_descansos._codigo("volumen_kg", 50.0, 0.0))

    def test_a_missing_side_gives_no_code(self):
        self.assertIsNone(fuerza_descansos._codigo("descanso_mediana_s", None, 50.0))
        self.assertIsNone(fuerza_descansos._codigo("descanso_mediana_s", 50.0, None))


class MotivoSinDescansosTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: `resumen`'s own `motivo_sin_descansos` -- the real
    2 Dec surface this slice answers (16 corrected rows, all `garmin_start_local` NULL, read as an
    unqualified "no recorded rest intervals"). Invented fixtures only."""

    DAY = "2026-12-02"
    SOURCE_ID = "s1"

    def setUp(self):
        self.conn = _reset_db(self, "motivo.db")
        _activity(self.conn, 1, self.SOURCE_ID, self.DAY, f"{self.DAY}T07:00:00", 600.0)

    def test_sin_tiempos_when_no_active_set_carries_a_watch_start_time(self):
        # Spoken sets Body stored as brand-new rows with no watch timing at all -- exactly
        # `_registrar_entreno`'s own "no active watch slot left" path (body/agente/herramientas.
        # py's `destino = siguiente_orden`): `start_local`/`duration_s` both None.
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, start_local=None, duration_s=None),
            _active("pierna", "sentadilla", 8.0, 55.0, start_local=None, duration_s=None),
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 0)
        self.assertEqual(resumen["motivo_sin_descansos"], "sin_tiempos")
        self.assertEqual(resumen["series_con_hora"], 0)

    def test_sin_pausas_when_every_set_is_timed_but_no_pause_is_found(self):
        # Both sets carry their own start_local (timed), but neither carries a duration_s, so
        # series_de_sets can compute no gap for either (`_fin_local` needs both) -- a genuinely
        # absent pause, never a 0.0s one.
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T07:00:00", duration_s=None),
            _active("pierna", "sentadilla", 8.0, 55.0, f"{self.DAY}T07:05:00", duration_s=None),
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 0)
        self.assertEqual(resumen["motivo_sin_descansos"], "sin_pausas")
        self.assertEqual(resumen["series_con_hora"], 2)

    def test_partial_timing_still_measures_what_it_can(self):
        # Ruling 1: "Partial timing (some sets timed, some not) measures what it can and adds
        # nothing new" -- one timed set, one untimed, no gap to find either way: still
        # "sin_pausas", never a third code.
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T07:00:00", duration_s=60.0),
            _active("pierna", "sentadilla", 8.0, 55.0, start_local=None, duration_s=None),
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 0)
        self.assertEqual(resumen["motivo_sin_descansos"], "sin_pausas")
        self.assertEqual(resumen["series_con_hora"], 1)

    def test_re_pairing_turns_sin_tiempos_into_rests_from_the_gap(self):
        """BODY-SERIES-REEMPAREJAR-1: the exact surface this slice fixes -- two spoken sets stored
        as person-created rows with no watch timing (sin_tiempos, like the test just above), then
        the watch's own timings adopted through db.planear_emparejamiento/aplicar_emparejamiento.
        aplicar_emparejamiento never creates a 'rest' row, so the rest afterward is 'calculado',
        read straight from the now-timed active rows' own gap -- never a second, stored number."""
        db.correct_exercise_set(self.conn, 1, "garmin", self.SOURCE_ID, 1, exercise="sentadilla",
                                 category="pierna", reps=8, weight_kg=50.0)
        db.correct_exercise_set(self.conn, 1, "garmin", self.SOURCE_ID, 2, exercise="sentadilla",
                                 category="pierna", reps=8, weight_kg=55.0)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        antes = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(antes["motivo_sin_descansos"], "sin_tiempos")

        sets_reloj = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T07:00:00"),  # ends 07:01:00
            _active("pierna", "sentadilla", 8.0, 55.0, f"{self.DAY}T07:02:00"),
        ]
        plan = db.planear_emparejamiento(self.conn, 1, "garmin", self.SOURCE_ID, sets_reloj)
        self.assertEqual(plan["estado"], "listo")
        db.aplicar_emparejamiento(self.conn, 1, "garmin", self.SOURCE_ID, plan["pares"])
        self.conn.commit()

        despues = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertIsNone(despues["motivo_sin_descansos"])
        self.assertEqual(despues["n_descansos"], 1)
        self.assertEqual(despues["origen"], "calculado")
        self.assertEqual(despues["series_con_hora"], 2)
        self.assertEqual(despues["descanso_mediana_s"], 60.0)

    def test_motivo_is_none_once_a_rest_is_found(self):
        sets = [
            _active("pierna", "sentadilla", 8.0, 50.0, f"{self.DAY}T07:00:00"),  # ends 07:01:00
            _rest(90.0, f"{self.DAY}T07:01:00"),
            _active("pierna", "sentadilla", 8.0, 55.0, f"{self.DAY}T07:02:30"),
        ]
        db.save_exercise_sets(self.conn, 1, "garmin", self.SOURCE_ID, sets)
        self.conn.commit()
        a = entreno_sesion.actividad(self.conn, 1, self.DAY, self.SOURCE_ID)
        resumen = fuerza_descansos.resumen(self.conn, 1, a)
        self.assertEqual(resumen["n_descansos"], 1)
        self.assertIsNone(resumen["motivo_sin_descansos"])
        self.assertEqual(resumen["series_con_hora"], 2)


class NoFuerzaTest(unittest.TestCase):
    """Honestly empty for any session that is not strength_training -- never even reads the
    sets table."""

    def test_descansos_is_empty_list(self):
        a = {"type": "running", "sets_source": "garmin", "sets_source_id": "r1", "day": "2026-11-01",
             "start_local": None, "duration_s": None}
        self.assertEqual(fuerza_descansos.descansos(None, 1, a), [])

    def test_resumen_is_none(self):
        a = {"type": "running", "sets_source": "garmin", "sets_source_id": "r1", "day": "2026-11-01",
             "start_local": None, "duration_s": None}
        self.assertIsNone(fuerza_descansos.resumen(None, 1, a))

    def test_no_type_at_all_is_also_empty(self):
        a = {"sets_source": "manual", "sets_source_id": "m1", "day": "2026-11-01",
             "start_local": None, "duration_s": None}
        self.assertEqual(fuerza_descansos.descansos(None, 1, a), [])
        self.assertIsNone(fuerza_descansos.resumen(None, 1, a))
