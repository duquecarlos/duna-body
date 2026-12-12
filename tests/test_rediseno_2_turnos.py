"""BODY-REDISENO-2-TURNOS (ORCH-CARLOS-DELEGATES-TIER-1-1): the REDISENO-2 mock's new blocks on
/shifts -- the painted hero's own existence-checked fallback, the figure card's state sentence,
the next-14-days strip (turnos_costo.costo_proximos), "nights like last night"
(noche_rasgos.comparar) and the Hogar line (household-gated, level-only). Invented demo data only,
no real health figures.
"""
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import config, db, household, noche_rasgos, patron_turnos, turnos_costo, web
from body import i18n
from body.i18n import T
from body.rutas import comun, turnos

CONST = {"sleep_minutes": 420.0, "resting_hr": 55.0, "hrv_last_night": 60.0, "stress_avg": 25.0,
         "body_battery_wake": 75.0}

_NEW_KEYS_M = ("shifts.figura.estable", "shifts.figura.estable_one",
               "shifts.noches.count_todas", "shifts.noches.count_todas_one")


class NewKeysExistInBothLanguagesTest(unittest.TestCase):
    """BODY-REDISENO-2-TURNOS-M: the four strings this merge slice adds (the reworded `estable`
    sentence, the new `count_todas` count) exist in both es.json and en.json."""

    def test_every_new_key_is_present_in_es_and_en(self):
        for key in _NEW_KEYS_M:
            with self.subTest(key=key):
                self.assertIn(key, i18n._table("es"))
                self.assertIn(key, i18n._table("en"))


def _insert_shift(conn, person_id: int, day: str, kind: str = "night") -> None:
    conn.execute("INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, ?, 'manual')",
                 (person_id, day, kind))


def _fill_range(conn, person_id: int, start: date, end: date, values: dict[str, float]) -> None:
    d = start
    while d <= end:
        for m, v in values.items():
            db.set_metric(conn, d.isoformat(), m, v, "garmin", person_id)
        d += timedelta(1)


class _WebCase(unittest.TestCase):
    client = TestClient(web.app, follow_redirects=False)

    def setUp(self):
        self.orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "r2t.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        db.set_trabaja_turnos(self.conn, True, 1)


class HeroImageFallbackTest(_WebCase):
    """Ruling B: the painted hero band renders only once body/static/escenas/turnos.webp actually
    exists, checked once at import -- the fallback is today's plain title row, both tested by
    patching the cached boolean rather than writing a real file into the repository.
    BODY-GIRO-MASCARAS-LADOS-1: the hero has landed (escenas/turnos.webp copied in by this slice),
    so `_HERO_TURNOS` now reads true at import -- both branches below stay exercised through the
    SAME patch this file already used for the not-there-yet case."""

    def test_the_file_exists_so_the_cached_flag_is_true(self):
        self.assertTrue(turnos._HERO_TURNOS, "escenas/turnos.webp landed with this slice")
        self.conn.commit()
        with mock.patch.object(turnos, "_HERO_TURNOS", False):
            page = self.client.get("/shifts").text
        self.assertIn('<div class="top">', page)
        self.assertNotIn("turnos-hero", page)

    def test_renders_the_image_band_when_the_file_exists(self):
        self.conn.commit()
        with mock.patch.object(turnos, "_HERO_TURNOS", True):
            page = self.client.get("/shifts").text
        self.assertIn('<div class="turnos-hero">', page)
        self.assertIn("escenas/turnos.webp", page)
        self.assertNotIn('<div class="top">', page)


class FiguraEstadoTest(unittest.TestCase):
    """Ruling 2: the figure card's own state sentence -- five honest states, never a sixth guess,
    and the ≈N tile is gone (no isolated big digit anywhere in its own markup)."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def test_night_shift_today_reads_en_turno(self):
        conn = self._conn("fig_en_turno.db")
        today = date(2026, 6, 10)
        _insert_shift(conn, 1, today.isoformat(), kind="night")
        conn.commit()
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen, hoy_info)
        self.assertEqual(ctx["estado"], "en_turno")

    def test_inside_the_recovery_window_reads_recuperando(self):
        conn = self._conn("fig_recuperando.db")
        today = date(2026, 6, 10)
        _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
        for back in (100, 70, 40):
            start = today - timedelta(back)
            for i in range(3):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
            for i in range(1, 4):
                day = start + timedelta(2 + i)
                for m, v in CONST.items():
                    db.set_metric(conn, day.isoformat(), m, v, "garmin", 1)
        # the most recent block ended yesterday -- today sits inside its own recovery window,
        # never a night shift itself.
        start = today - timedelta(2)
        for i in range(2):
            _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
        conn.commit()
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen, hoy_info)
        self.assertEqual(ctx["estado"], "recuperando")
        self.assertIn("chip", ctx)
        self.assertEqual(ctx["chip"], T("es")("shifts.figura.chip.recuperando"))

    def test_recuperando_carries_both_the_hrv_pct_line_and_the_sentence(self):
        """BODY-REDISENO-2-TURNOS-M fix 1: only `recuperando` carries `hrv_pct` -- this is the one
        state where today's own HRV-vs-usual percent and the "still recovering" sentence are both
        about the SAME live state, so the two lines never contradict each other."""
        conn = self._conn("fig_recuperando_hrvpct.db")
        today = date(2026, 6, 10)
        _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
        for back in (100, 70, 40):
            start = today - timedelta(back)
            for i in range(3):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
            for i in range(1, 4):
                day = start + timedelta(2 + i)
                for m, v in CONST.items():
                    db.set_metric(conn, day.isoformat(), m, v, "garmin", 1)
        start = today - timedelta(2)
        for i in range(2):
            _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
        db.set_metric(conn, today.isoformat(), "hrv_last_night", 50.0, "garmin", 1)
        conn.commit()
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen, hoy_info)
        self.assertEqual(ctx["estado"], "recuperando")
        self.assertIsNotNone(ctx["hrv_pct"])

    def test_no_turnos_at_all_reads_sin_datos(self):
        conn = self._conn("fig_sin_datos.db")
        today = date(2026, 6, 10)
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen, hoy_info)
        self.assertEqual(ctx["estado"], "sin_datos")
        self.assertIsNone(ctx["hrv_pct"])

    def test_estable_carries_no_hrv_pct_and_the_new_stable_sentence(self):
        """BODY-REDISENO-2-TURNOS-M fix 1: `estable` never shows today's own HRV percent (that
        line is `recuperando`-only), and its sentence claims nothing about today -- es and en."""
        conn = self._conn("fig_estable.db")
        today = date(2026, 6, 10)
        _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
        for back in (100, 70):
            start = today - timedelta(back)
            for i in range(3):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
            for i in range(1, 4):
                day = start + timedelta(2 + i)
                for m, v in CONST.items():
                    db.set_metric(conn, day.isoformat(), m, v, "garmin", 1)
        conn.commit()
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        self.assertIsNotNone(resumen["dias_recuperacion"])
        for lang in ("es", "en"):
            t = T(lang)
            ctx = turnos._figura_estado_ctx(t, conn, 1, today, resumen, hoy_info)
            self.assertEqual(ctx["estado"], "estable")
            self.assertIsNone(ctx["hrv_pct"])
            dias = resumen["dias_recuperacion"]
            key = "shifts.figura.estable_one" if dias == 1 else "shifts.figura.estable"
            esperado = t(key, dias=dias)
            self.assertEqual(ctx["frase"], esperado)
            self.assertNotIn("%", ctx["frase"])

    def test_no_approx_tile_anywhere_on_the_rendered_page(self):
        """The isolated '<span class="approx big">' tile ruling 2 retires never reappears, in
        either hero card or figure card, on the real page."""
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "fig_notile.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        db.set_trabaja_turnos(conn, True, 1)
        today = date(2026, 6, 10)
        _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
        for back in (100, 40):
            start = today - timedelta(back)
            for i in range(3):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
        conn.commit()
        client = TestClient(web.app, follow_redirects=False)
        with mock.patch.object(comun, "_today_local", return_value=today):
            page = client.get("/shifts").text
        self.assertNotIn('class="approx big"', page)

    def test_the_rendered_page_shows_hrv_pct_only_while_recovering_es_and_en(self):
        """BODY-REDISENO-2-TURNOS-M fix 1, on the real page: `estable` carries the new stable
        sentence and no `shifts.figura.hrv_pct` line; `recuperando` carries both -- es and en."""
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        today = date(2026, 6, 10)

        def _seed_estable(conn):
            _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
            for back in (100, 70):
                start = today - timedelta(back)
                for i in range(3):
                    _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
                for i in range(1, 4):
                    day = start + timedelta(2 + i)
                    for m, v in CONST.items():
                        db.set_metric(conn, day.isoformat(), m, v, "garmin", 1)

        def _seed_recuperando(conn):
            _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
            for back in (100, 70, 40):
                start = today - timedelta(back)
                for i in range(3):
                    _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
                for i in range(1, 4):
                    day = start + timedelta(2 + i)
                    for m, v in CONST.items():
                        db.set_metric(conn, day.isoformat(), m, v, "garmin", 1)
            start = today - timedelta(2)
            for i in range(2):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
            db.set_metric(conn, today.isoformat(), "hrv_last_night", 50.0, "garmin", 1)

        for lang in ("es", "en"):
            for estado, seed in (("estable", _seed_estable), ("recuperando", _seed_recuperando)):
                with self.subTest(lang=lang, estado=estado):
                    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / f"fig_page_{lang}_{estado}.db"
                    conn = db.connect()
                    db.init(conn)
                    db.set_trabaja_turnos(conn, True, 1)
                    db.set_language(conn, lang, 1)
                    seed(conn)
                    conn.commit()
                    client = TestClient(web.app, follow_redirects=False)
                    with mock.patch.object(comun, "_today_local", return_value=today):
                        page = client.get("/shifts").text
                    conn.close()
                    t = T(lang)
                    hrv_pct_fragment = i18n._table(lang)["shifts.figura.hrv_pct"].split("{pct}")[0]
                    if estado == "estable":
                        self.assertNotIn(hrv_pct_fragment, page)
                        self.assertIn(t("shifts.figura.chip.estable"), page)
                    else:
                        self.assertIn(hrv_pct_fragment, page)
                        self.assertIn(t("shifts.figura.chip.recuperando"), page)


class CostoProximosTest(unittest.TestCase):
    """Ruling 4: the next-14-days strip -- absent with no pattern and no future confirmed shift,
    present from a saved pattern, each day's own band from perfil_por_dia's historical offsets,
    and the lone-heaviest-day sentence."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def _seed_historia(self, conn, today: date) -> None:
        _fill_range(conn, 1, today - timedelta(140), today, CONST)
        for back in (100, 70, 40, 20):
            start = today - timedelta(back)
            for i in range(2):
                day = start + timedelta(i)
                _insert_shift(conn, 1, day.isoformat())
                db.set_metric(conn, day.isoformat(), "hrv_last_night", 40.0, "garmin", 1)
            for i in range(1, 5):
                day = start + timedelta(1 + i)
                db.set_metric(conn, day.isoformat(), "hrv_last_night", 48.0, "garmin", 1)

    def test_absent_with_no_pattern_and_no_future_shifts(self):
        conn = self._conn("prox_ausente.db")
        today = date(2026, 6, 10)
        self._seed_historia(conn, today)
        conn.commit()
        self.assertIsNone(turnos._proximos_ctx(T("es"), conn, 1, today))

    def test_present_from_a_saved_pattern_with_letters_and_bands(self):
        conn = self._conn("prox_patron.db")
        today = date(2026, 6, 10)
        self._seed_historia(conn, today)
        cycle = ([{"kind": "night", "start": "22:00", "end": "06:00"}] * 2
                 + [{"kind": "off", "start": None, "end": None}] * 5)
        patron_turnos.guardar(conn, 1, today.isoformat(), cycle, 8)
        conn.commit()
        ctx = turnos._proximos_ctx(T("es"), conn, 1, today)
        self.assertIsNotNone(ctx)
        self.assertEqual(len(ctx["filas"]), 14)
        self.assertEqual(ctx["filas"][0]["kind"], "night")
        self.assertEqual(ctx["filas"][0]["letra"], T("es")("shift.kind.letra.night"))
        self.assertIn(ctx["filas"][0]["banda"], ("bajo", "leve", "medio", "alto"))

    def test_heaviest_names_the_lone_top_band_day(self):
        conn = self._conn("prox_heaviest.db")
        today = date(2026, 6, 10)
        # One single, short night (noche_1 == noche_ultima -> the worst historical offset) stands
        # alone against a flat, no-impact pattern otherwise -- the single clearest "alto" day.
        _fill_range(conn, 1, today - timedelta(140), today, CONST)
        for back in (100, 70, 40, 20):
            day = today - timedelta(back)
            _insert_shift(conn, 1, day.isoformat())
            db.set_metric(conn, day.isoformat(), "hrv_last_night", 20.0, "garmin", 1)
            for i in range(1, 5):
                d = day + timedelta(i)
                db.set_metric(conn, d.isoformat(), "hrv_last_night", 58.0, "garmin", 1)
        cycle = [{"kind": "night", "start": "22:00", "end": "06:00"}] + \
            [{"kind": "off", "start": None, "end": None}] * 13
        patron_turnos.guardar(conn, 1, today.isoformat(), cycle, 8)
        conn.commit()
        ctx = turnos._proximos_ctx(T("es"), conn, 1, today)
        self.assertIsNotNone(ctx)
        self.assertIsNotNone(ctx["heaviest"])
        self.assertIn(str(today.day), ctx["heaviest"])


class NochesLikeLastNightTest(unittest.TestCase):
    """BODY-REDISENO-2-TURNOS-M fix 2: the wake-day night (`today_local`, never `ayer`) ranked
    against the SAME recovery state the figure card reads -- the after-night-block group while
    that window is open, the person's own recent nights at large otherwise. Absent below the
    chosen ranking's own floor, present with enough history."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def test_absent_with_no_data_at_all(self):
        conn = self._conn("noches_vacio.db")
        today = date(2026, 6, 10)
        defs = comun._defs(conn)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        self.assertIsNone(turnos._noches_like_ctx(T("es"), conn, 1, today, defs, hoy_info))

    def test_reads_the_wake_day_night_not_yesterday(self):
        """Seeds a very different hrv_last_night on today vs. yesterday and asserts the block
        reflects TODAY's own value -- the exact bug this fix corrects (the old code read `ayer`,
        the night before the one `noche_rasgos.comparar`'s own `fecha` contract calls last night)."""
        conn = self._conn("noches_dia_vigilia.db")
        today = date(2026, 6, 10)
        ayer = today - timedelta(1)
        for back in range(3, 40):
            d = today - timedelta(back)
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 60.0, "garmin", 1)
        # Yesterday (the OLD, wrong choice of night) reads as the single HIGHEST night in range.
        db.set_metric(conn, ayer.isoformat(), "hrv_last_night", 95.0, "garmin", 1)
        # Today (the wake day -- this fix's own choice) reads as the single LOWEST night.
        db.set_metric(conn, today.isoformat(), "hrv_last_night", 10.0, "garmin", 1)
        conn.commit()
        defs = comun._defs(conn)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        self.assertIsNone(hoy_info["hoy"])
        self.assertIsNone(hoy_info["recuperacion"])
        ctx = turnos._noches_like_ctx(T("es"), conn, 1, today, defs, hoy_info)
        self.assertIsNotNone(ctx)
        fila = next(f for f in ctx["filas"] if f["label"] == T("es")("metric.hrv_last_night"))
        self.assertEqual(fila["texto"], T("es")("shifts.noches.texto.bajo"))

    def test_outside_recovery_uses_count_todas_and_ranks_against_recent_nights(self):
        """No night shift today and no open recovery window -> the ranking is `comparar`'s own
        non-group entry (every recent night with the trait), never a second ranking, and the count
        line uses `shifts.noches.count_todas`."""
        conn = self._conn("noches_sin_grupo.db")
        today = date(2026, 6, 10)
        for back in range(3, 40):
            d = today - timedelta(back)
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 60.0, "garmin", 1)
            db.set_metric(conn, d.isoformat(), "sleep_hr_avg", 62.0, "garmin", 1)
            db.set_metric(conn, d.isoformat(), "sleep_score", 70.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "hrv_last_night", 58.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "sleep_hr_avg", 60.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "sleep_score", 68.0, "garmin", 1)
        conn.commit()
        defs = comun._defs(conn)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        self.assertIsNone(hoy_info["hoy"])
        self.assertIsNone(hoy_info["recuperacion"])
        ctx = turnos._noches_like_ctx(T("es"), conn, 1, today, defs, hoy_info)
        self.assertIsNotNone(ctx)
        cmp = noche_rasgos.comparar(conn, 1, today.isoformat())
        n = cmp["rasgos"]["hrv_last_night"]["n"]
        self.assertEqual(ctx["count"], T("es")(turnos._singular_key("shifts.noches.count_todas", n), n=n))

    def test_inside_recovery_uses_the_after_night_block_group(self):
        """A night shift today -> `hoy_info["hoy"]["kind"] == "night"` -> the SAME recovery state
        the figure card reads, so the ranking is the grouped `tras_turno_noche` comparison, and the
        count line uses `shifts.noches.count`, never `count_todas`."""
        conn = self._conn("noches_grupo.db")
        today = date(2026, 6, 10)
        for back in (30, 60, 90, 120, 150, 180):
            inicio = today - timedelta(back)
            for i in range(2):
                d = inicio + timedelta(i)
                _insert_shift(conn, 1, d.isoformat())
                db.set_metric(conn, d.isoformat(), "hrv_last_night", 55.0, "garmin", 1)
                db.set_metric(conn, d.isoformat(), "sleep_hr_avg", 62.0, "garmin", 1)
                db.set_metric(conn, d.isoformat(), "sleep_score", 70.0, "garmin", 1)
        _insert_shift(conn, 1, today.isoformat(), kind="night")
        db.set_metric(conn, today.isoformat(), "hrv_last_night", 58.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "sleep_hr_avg", 60.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "sleep_score", 68.0, "garmin", 1)
        conn.commit()
        defs = comun._defs(conn)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        self.assertEqual(hoy_info["hoy"]["kind"], "night")
        ctx = turnos._noches_like_ctx(T("es"), conn, 1, today, defs, hoy_info)
        self.assertIsNotNone(ctx)
        self.assertTrue(ctx["filas"])
        cmp = noche_rasgos.comparar(conn, 1, today.isoformat(), grupo={"tras_turno_noche": True})
        n_grupo = cmp["rasgos"]["hrv_last_night"]["grupo"]["n_grupo"]
        self.assertEqual(ctx["count"],
                         T("es")(turnos._singular_key("shifts.noches.count", n_grupo), n=n_grupo))

    def test_whole_number_metric_renders_with_no_decimal_point(self):
        """BODY-REDISENO-2-TURNOS-M fix 3: a non-minutes value prints at its OWN metric's
        precision (`comun._decimales`) -- hrv_last_night/sleep_hr_avg/sleep_score all default to 0
        decimals (none is in `db.DECIMALES_MEDIDA`), never a hardcoded one decimal place."""
        conn = self._conn("noches_precision.db")
        today = date(2026, 6, 10)
        for back in range(3, 40):
            d = today - timedelta(back)
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 60.0, "garmin", 1)
            db.set_metric(conn, d.isoformat(), "sleep_hr_avg", 62.0, "garmin", 1)
            db.set_metric(conn, d.isoformat(), "sleep_score", 70.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "hrv_last_night", 64.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "sleep_hr_avg", 53.0, "garmin", 1)
        db.set_metric(conn, today.isoformat(), "sleep_score", 89.0, "garmin", 1)
        conn.commit()
        defs = comun._defs(conn)
        hoy_info = turnos_costo.turno_de_hoy(conn, 1, today)
        ctx = turnos._noches_like_ctx(T("es"), conn, 1, today, defs, hoy_info)
        self.assertIsNotNone(ctx)
        self.assertEqual(comun._decimales("hrv_last_night"), 0)
        for fila in ctx["filas"]:
            self.assertNotIn(",", fila["valor"])
            self.assertNotIn(".", fila["valor"])


class HogarLineaTest(unittest.TestCase):
    """Ruling 7: only the level Body already offers Hogar (a shift's own day and kind) -- never a
    figure, and only when this person has a household and a night block within the next 7 days."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def test_absent_without_a_household(self):
        conn = self._conn("hogar_sin_hogar.db")
        today = date(2026, 6, 10)
        _insert_shift(conn, 1, (today + timedelta(3)).isoformat())
        conn.commit()
        self.assertIsNone(turnos._hogar_linea_ctx(T("es"), conn, 1, today))

    def test_absent_without_a_block_ahead(self):
        conn = self._conn("hogar_sin_bloque.db")
        today = date(2026, 6, 10)
        conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (1, 'h1', ?)",
            (today.isoformat(),),
        )
        conn.commit()
        self.assertIsNone(turnos._hogar_linea_ctx(T("es"), conn, 1, today))

    def test_present_with_a_household_and_a_block_ahead_never_carries_a_figure(self):
        conn = self._conn("hogar_presente.db")
        today = date(2026, 6, 10)
        conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (1, 'h1', ?)",
            (today.isoformat(),),
        )
        inicio = today + timedelta(3)
        _insert_shift(conn, 1, inicio.isoformat())
        _insert_shift(conn, 1, (inicio + timedelta(1)).isoformat())
        conn.commit()
        self.assertIsNotNone(household.household_of(conn, 1))
        ctx = turnos._hogar_linea_ctx(T("es"), conn, 1, today)
        self.assertIsNotNone(ctx)
        # Only the shift's own calendar dates -- never a health figure (no decimal, no unit word).
        self.assertNotIn(".", ctx["linea"].rstrip("."))
        for metric_word in ("ms", "bpm", "lpm", "pts"):
            self.assertNotIn(metric_word, ctx["linea"])


class PerfilChartFigureTest(unittest.TestCase):
    """Ruling 3: the cost chart is _perfil_svg wrapped through profile.chart_figure (charts.js
    tap/drag) -- the svg stays byte-identical, data-points carries one point per offset drawn."""

    def _perfil(self) -> dict:
        return {
            "metric": "hrv_last_night", "motivo": None, "centro": 60.0,
            "banda": {"bajo": -14.2, "alto": 12.3},
            "offsets": [
                {"offset": "antes", "media": 2.0, "n": 3},
                {"offset": "noche_1", "media": -18.0, "n": 3},
                {"offset": "noche_ultima", "media": -24.0, "n": 3},
                {"offset": "post_1", "media": -16.0, "n": 3},
            ],
            "mas_bajo": "noche_ultima", "vuelta": None, "noches_tipicas": 2, "n_bloques": 3,
        }

    def test_chart_figure_wraps_the_byte_identical_svg_with_one_point_per_offset(self):
        t = T("es")
        perfil = self._perfil()
        caption = turnos._perfil_caption(t, perfil)
        bare_svg = turnos._perfil_svg(t, perfil, caption, "ms")
        defs = {"hrv_last_night": {"key": "hrv_last_night", "unit": "ms", "kind": "number"}}
        ctx = turnos._perfil_hrv_ctx(t, perfil, defs)
        self.assertIn(bare_svg, ctx["svg"])
        self.assertIn('data-points="', ctx["svg"])
        self.assertIn('<figure class="chart"', ctx["svg"])

    def test_points_x_fractions_are_ordered_and_within_0_1(self):
        t = T("es")
        perfil = self._perfil()
        points = turnos._perfil_points(t, perfil, "ms")
        self.assertEqual(len(points), len(perfil["offsets"]))
        xs = [p["x"] for p in points]
        self.assertEqual(xs, sorted(xs))
        for x in xs:
            self.assertGreaterEqual(x, 0.0)
            self.assertLessEqual(x, 1.0)


class PerfilYLabelsCollisionTest(unittest.TestCase):
    """BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 1: at most three y labels, zero always kept and read
    as words, a close candidate dropped rather than drawn on top of it."""

    def test_zero_reads_as_tu_normal_in_both_languages(self):
        for lang, word in (("es", "tu normal"), ("en", "your normal")):
            t = T(lang)
            labels = turnos._perfil_y_labels(t, "ms", -20.0, 10.0, lambda v: 100.0 - v)
            self.assertEqual(t("shifts.perfil.normal"), word)
            self.assertIn(word, [l["text"] for l in labels])

    def test_three_well_spaced_ticks_are_all_kept(self):
        t = T("es")
        # y spacing of 50 per unit keeps every candidate far apart.
        labels = turnos._perfil_y_labels(t, "ms", -20.0, 10.0, lambda v: 100.0 - v * 5.0)
        self.assertEqual(len(labels), 3)

    def test_a_close_high_tick_is_dropped_not_drawn_on_the_zero_label(self):
        """The census defect: '+10 ms' sitting on top of '0' -- a y-scale that puts tick_alto's own
        y within _PERFIL_Y_LABEL_GAP of zero's drops the high tick, keeping zero and the low one."""
        t = T("es")

        def y(v: float) -> float:
            # zero at y=50; tick_alto=10 maps to y=40, inside the collision gap (diff 10 < gap 13);
            # tick_bajo=-20 maps to y=70, clearly apart (diff 20 >= gap).
            return 50.0 - v

        labels = turnos._perfil_y_labels(t, "ms", -20.0, 10.0, y)
        texts = [l["text"] for l in labels]
        self.assertIn(t("shifts.perfil.normal"), texts)
        self.assertEqual(len(labels), 2)
        self.assertTrue(any("20" in x for x in texts))

    def test_never_two_labels_closer_than_the_gap(self):
        t = T("es")
        for tick_bajo, tick_alto in ((-5.0, 3.0), (-40.0, 0.5), (-0.5, 60.0)):
            def y(v: float, _b=tick_bajo, _a=tick_alto) -> float:
                return 60.0 - v
            labels = turnos._perfil_y_labels(t, "ms", tick_bajo, tick_alto, y)
            ys = sorted(l["y"] for l in labels)
            for a, b in zip(ys, ys[1:]):
                self.assertGreaterEqual(b - a, turnos._PERFIL_Y_LABEL_GAP - 1e-6)


class PerfilBandAndNightCalloutsTest(unittest.TestCase):
    """Ruling 2/3: the band's own name and the night shading's own name are written ON the chart
    (class="chart-callout"), never a legend square -- and the hero card's template no longer draws
    one beside the chart."""

    def _perfil(self) -> dict:
        return {
            "metric": "hrv_last_night", "motivo": None, "centro": 60.0,
            "banda": {"bajo": -14.2, "alto": 12.3},
            "offsets": [
                {"offset": "antes", "media": 2.0, "n": 3},
                {"offset": "noche_1", "media": -18.0, "n": 3},
                {"offset": "noche_ultima", "media": -24.0, "n": 3},
                {"offset": "post_1", "media": -16.0, "n": 3},
            ],
            "mas_bajo": "noche_ultima", "vuelta": None, "noches_tipicas": 2, "n_bloques": 3,
        }

    def test_band_name_and_night_name_are_drawn_as_chart_callouts(self):
        for lang in ("es", "en"):
            t = T(lang)
            perfil = self._perfil()
            caption = turnos._perfil_caption(t, perfil)
            svg = turnos._perfil_svg(t, perfil, caption, "ms")
            self.assertIn(f'class="chart-callout">{t("shifts.perfil.banda")}</text>', svg)
            self.assertIn(f'class="chart-callout">{t("shifts.perfil.noche")}</text>', svg)

    def test_shifts_html_carries_no_legend_squares_for_the_perfil_chart(self):
        src = (Path(__file__).resolve().parent.parent / "body" / "templates" / "shifts.html").read_text(
            encoding="utf-8")
        self.assertNotIn("shifts.perfil.banda", src)
        self.assertNotIn("shifts.perfil.noche", src)


class PerfilVueltaMarkerTest(unittest.TestCase):
    """Ruling 3: the day the line re-enters the band gets a ring and a short on-chart label."""

    def _perfil(self, vuelta: str | None) -> dict:
        return {
            "metric": "hrv_last_night", "motivo": None, "centro": 60.0,
            "banda": {"bajo": -14.2, "alto": 12.3},
            "offsets": [
                {"offset": "antes", "media": 2.0, "n": 3},
                {"offset": "noche_1", "media": -18.0, "n": 3},
                {"offset": "post_1", "media": -16.0, "n": 3},
                {"offset": "post_2", "media": -4.0, "n": 3},
            ],
            "mas_bajo": "noche_1", "vuelta": vuelta, "noches_tipicas": 1, "n_bloques": 3,
        }

    def test_vuelta_offset_draws_a_ring_and_the_de_vuelta_label(self):
        t = T("es")
        perfil = self._perfil("post_2")
        caption = turnos._perfil_caption(t, perfil)
        svg = turnos._perfil_svg(t, perfil, caption, "ms")
        self.assertIn(f'r="{turnos._PERFIL_CALLOUT_R:.1f}" fill="none"', svg)
        self.assertIn(f'class="chart-callout">{t("shifts.perfil.de_vuelta")}</text>', svg)

    def test_no_vuelta_draws_no_ring_or_label(self):
        t = T("es")
        perfil = self._perfil(None)
        caption = turnos._perfil_caption(t, perfil)
        svg = turnos._perfil_svg(t, perfil, caption, "ms")
        self.assertNotIn(f'r="{turnos._PERFIL_CALLOUT_R:.1f}" fill="none"', svg)
        self.assertNotIn(t("shifts.perfil.de_vuelta"), svg)


class PerfilShortAxisLabelsTest(unittest.TestCase):
    """Ruling 2: short single-line labels -- antes/before, N1, N{n}, +1..+4 -- that never wrap at
    the normal 4-7 offset count, unlike the old two-word 'día antes'/'noche 1' pair."""

    def _perfil(self) -> dict:
        return {
            "metric": "hrv_last_night", "motivo": None, "centro": 60.0,
            "banda": {"bajo": -14.2, "alto": 12.3},
            "offsets": [
                {"offset": "antes", "media": 2.0, "n": 3},
                {"offset": "noche_1", "media": -18.0, "n": 3},
                {"offset": "noche_ultima", "media": -24.0, "n": 3},
                {"offset": "post_1", "media": -16.0, "n": 3},
                {"offset": "post_2", "media": -10.0, "n": 3},
                {"offset": "post_3", "media": -4.0, "n": 3},
                {"offset": "post_4", "media": -1.0, "n": 3},
            ],
            "mas_bajo": "noche_ultima", "vuelta": "post_4", "noches_tipicas": 2, "n_bloques": 3,
        }

    def test_axis_labels_are_short_and_never_wrap_in_either_language(self):
        for lang, antes_word in (("es", "antes"), ("en", "before")):
            t = T(lang)
            perfil = self._perfil()
            caption = turnos._perfil_caption(t, perfil)
            svg = turnos._perfil_svg(t, perfil, caption, "ms")
            self.assertNotIn("<tspan", svg)
            self.assertIn(f'class="tick">{antes_word}</text>', svg)
            self.assertIn('class="tick">N1</text>', svg)
            self.assertIn('class="tick">N2</text>', svg)
            self.assertIn('class="tick">+4</text>', svg)
            # 7 x-axis labels plus at most 3 y labels (zero always, lowest/highest when kept).
            self.assertGreaterEqual(svg.count('class="tick">'), 7 + 1)
            self.assertLessEqual(svg.count('class="tick">'), 7 + 3)


class PerfilSlotAggregationTest(unittest.TestCase):
    """Ruling 5: past the floor pitch, interior offsets merge into fewer slots rather than shrink
    -- exercised with a long synthetic post_N run (post_N's own short label is generic, needing no
    i18n key), since the real OFFSETS tuple never carries more than seven entries."""

    def _perfil_largo(self, n_offsets: int) -> dict:
        offsets = [{"offset": "antes", "media": 1.0, "n": 3}]
        for i in range(1, n_offsets - 1):
            offsets.append({"offset": f"post_{i}", "media": float(-i), "n": 3})
        offsets.append({"offset": f"post_{n_offsets - 1}", "media": 0.5, "n": 3})
        return {"metric": "hrv_last_night", "motivo": None, "centro": 60.0,
                "banda": {"bajo": -10.0, "alto": 5.0}, "offsets": offsets,
                "mas_bajo": "post_1", "vuelta": None, "noches_tipicas": 1, "n_bloques": 3}

    def test_many_offsets_aggregate_into_fewer_slots_at_the_fixed_width(self):
        t = T("es")
        perfil = self._perfil_largo(24)
        caption = turnos._perfil_caption(t, perfil)
        slots = turnos._perfil_slots(t, perfil["offsets"], perfil["noches_tipicas"], max_slots=10)
        self.assertLessEqual(len(slots), 10)
        self.assertLess(len(slots), len(perfil["offsets"]))
        # the first and last offsets are never folded into a merged slot.
        self.assertEqual(slots[0]["offsets"], [perfil["offsets"][0]])
        self.assertEqual(slots[-1]["offsets"], [perfil["offsets"][-1]])
        merged = [s for s in slots if len(s["offsets"]) > 1]
        self.assertTrue(merged)
        for s in merged:
            self.assertIn(turnos._PERFIL_SLOT_JOIN, s["label"])

    def test_the_viewbox_stays_the_fixed_width_even_with_many_offsets(self):
        t = T("es")
        perfil = self._perfil_largo(24)
        caption = turnos._perfil_caption(t, perfil)
        svg = turnos._perfil_svg(t, perfil, caption, "ms")
        width = float(re.search(r'viewBox="0 0 ([\d.]+) [\d.]+"', svg).group(1))
        self.assertEqual(width, turnos._PERFIL_WIDTH)

    def test_at_or_under_the_cap_every_offset_keeps_its_own_slot(self):
        t = T("es")
        perfil = self._perfil_largo(5)
        slots = turnos._perfil_slots(t, perfil["offsets"], perfil["noches_tipicas"], max_slots=10)
        self.assertEqual(len(slots), len(perfil["offsets"]))
        self.assertTrue(all(len(s["offsets"]) == 1 for s in slots))


if __name__ == "__main__":
    unittest.main()
