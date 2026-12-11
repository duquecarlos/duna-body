"""BODY-RONDA-A-SUENO-GRAFICO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1, BODY-RONDA-2026-12-11 item 7b):
body/sueno_grafico.py's own hypnogram builder (ruling 1/2/4), and Día's own integration of it plus
ruling 3's legend/readout wrap around the existing despertar curve. Invented demo data only, no
real health figures, no network.
"""
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, garmin_adapter, graficos_eje, identity, sueno_grafico, web
from body.i18n import T
from tests.test_despertar_pantalla import _propuesta_id, _seed_sueno_alta, _web_conn as _web_conn_despertar
from tests.test_despertar_real import DAY, END_LOCAL, START_LOCAL, _sesion

ZONA_OFFSET_H = 5  # America/Bogota is UTC-5 year round (tests/test_noche_rasgos.py's own convention)


def _web_conn(case: unittest.TestCase, name: str):
    orig = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    case.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    web.app.dependency_overrides[identity.current_person_id] = lambda: 1
    return conn


def _ms(local_iso: str) -> int:
    local = datetime.fromisoformat(local_iso)
    utc = local + timedelta(hours=ZONA_OFFSET_H)
    return int(utc.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _guardar_etapas(conn, person_id: int, day: str, etapas: list[tuple[str, int]]) -> None:
    payload = {"sleepLevels": [{"startGMT": _ms(ts), "activityLevel": c} for ts, c in etapas]}
    conn.execute(
        "INSERT OR REPLACE INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
        "VALUES (?, ?, 'sleep', ?, '2026-01-01T00:00:00+00:00', ?)",
        (person_id, day, garmin_adapter.SOURCE, json.dumps(payload)),
    )
    conn.commit()


def _totales_etapas(conn, person_id: int, day: str, *, profundo=120.0, ligero=180.0, rem=90.0,
                     despierto=30.0) -> None:
    for key, value in (("sleep_deep_min", profundo), ("sleep_light_min", ligero),
                       ("sleep_rem_min", rem), ("sleep_awake_min", despierto)):
        db.set_metric(conn, day, key, value, "garmin", person_id)


_T_ES, _T_EN = T("es"), T("en")

# A hand-laid-out 7h night (22:00 -> 05:00), one stage per hour: profundo, ligero, rem, then
# despierto for the last two hours -- the LAST point's own span running to `fin_datos` (the
# function's own point-to-next-point convention).
_INICIO = datetime(2026, 11, 10, 22, 0)
_FIN = datetime(2026, 11, 11, 5, 0)
_ETAPAS_NOCHE = [
    ("2026-11-10T22:00:00", 0), ("2026-11-10T23:00:00", 1),
    ("2026-11-11T01:00:00", 2), ("2026-11-11T02:00:00", 3),
]


class HipnogramaSvgUnitTest(unittest.TestCase):
    """body/sueno_grafico.hipnograma_svg, with no database at all."""

    def test_sin_puntos_no_dibuja_nada(self):
        svg, puntos = sueno_grafico.hipnograma_svg(_T_ES, [], _INICIO, _FIN, _FIN, [])
        self.assertIsNone(svg)
        self.assertEqual(puntos, [])

    def test_eje_invertido_no_dibuja_nada(self):
        svg, _ = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, _FIN, _INICIO, _FIN, [])
        self.assertIsNone(svg)

    def test_una_noche_dibuja_las_cuatro_etapas_en_orden(self):
        svg, puntos = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, _INICIO, _FIN, _FIN, [])
        self.assertIsNotNone(svg)
        for cls in ("c-night", "c-night-light", "c-body", "c-amber"):
            self.assertEqual(svg.count(f'class="{cls}"'), 1, f"expected exactly one {cls} band")
        self.assertEqual(len(puntos), 4, "one tap-readout point per drawn stage segment")
        self.assertIn('role="img"', svg)
        self.assertIn("aria-label=", svg)
        self.assertIn('viewBox="0 0 320', svg)
        # Fix (a): whole-hour ticks strictly inside the 7h window (22:00-05:00, so >4h -> every 2h)
        # -- 23:00, 01:00, 03:00, never the window's own edges.
        self.assertEqual(svg.count('class="tick"'), 3, "3 whole-hour ticks, no marks here")
        self.assertIn(">23:00<", svg)
        self.assertIn(">01:00<", svg)
        self.assertIn(">03:00<", svg)
        self.assertNotIn(">22:00<", svg)
        self.assertNotIn(">05:00<", svg)

    def test_etapa_desconocida_se_omite_sin_romper_el_resto(self):
        etapas = _ETAPAS_NOCHE + [("2026-11-11T03:00:00", 9)]  # 9 is not a known Garmin stage code
        svg, puntos = sueno_grafico.hipnograma_svg(_T_ES, etapas, _INICIO, _FIN, _FIN, [])
        self.assertIsNotNone(svg)
        self.assertEqual(len(puntos), 4, "the unknown-code segment contributes no readout point")

    def test_corte_al_final_de_los_datos_nunca_dibuja_mas_alla_de_fin_datos(self):
        """A 'sueno' correction extends the AXIS (`fin_eje`) past the array's own real end
        (`fin_datos`) -- the last known stage never stretches to fill that extra time (ruling 4's
        own honest gap)."""
        fin_eje_corregido = _FIN + timedelta(minutes=40)
        svg, puntos = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, _INICIO, fin_eje_corregido, _FIN, [])
        self.assertIsNotNone(svg)
        # The despierto band's own x2 (its right edge) must land at fin_datos's own fraction of the
        # WIDER axis (300/460 of the width), strictly short of the right edge (width itself).
        despierto_rect = re.search(r'<rect x="([\d.]+)" y="[\d.]+" width="([\d.]+)" height="[\d.]+" '
                                     r'class="c-amber"/>', svg)
        self.assertIsNotNone(despierto_rect)
        x1, w = float(despierto_rect.group(1)), float(despierto_rect.group(2))
        self.assertLess(x1 + w, 320.0 - 1e-6, "the awake band must stop before the axis's own right edge")

    def test_corte_al_inicio_cuando_el_eje_empieza_antes_de_los_datos(self):
        """A 'dormido' correction extends the axis BACKWARD past the array's own first point --
        the first known stage never stretches left to fill that gap either."""
        inicio_eje_corregido = _INICIO - timedelta(minutes=30)
        svg, _ = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, inicio_eje_corregido, _FIN, _FIN, [])
        self.assertIsNotNone(svg)
        profundo_rect = re.search(r'<rect x="([\d.]+)" y="[\d.]+" width="[\d.]+" height="[\d.]+" '
                                    r'class="c-night"/>', svg)
        self.assertIsNotNone(profundo_rect)
        self.assertGreater(float(profundo_rect.group(1)), 0.0, "the deep band must start after x=0")

    def test_marcas_dibujan_lineas_punteadas_con_su_propia_hora(self):
        marcas = [(_FIN, "stroke-muted"), (_FIN + timedelta(minutes=20), "stroke-body")]
        svg, _ = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, _INICIO, _FIN + timedelta(minutes=20),
                                               _FIN, marcas)
        self.assertEqual(svg.count('stroke-dasharray="2 3"'), 2)
        self.assertIn("05:00", svg)
        self.assertIn("05:20", svg)

    def test_tick_que_colisiona_con_una_marca_se_omite(self):
        """Fix (a): a whole-hour tick that would land on top of a correction mark's own label is
        dropped -- the mark wins. Window 22:00-04:00 (6h, >4h -> every 2h) would normally tick at
        23:00/01:00/03:00; a mark placed exactly at 01:00 drops that one tick, leaving 23:00 and
        03:00 plus the mark's own single "01:00" label -- never two overlapping copies of it."""
        fin = _INICIO + timedelta(hours=6)
        marcas = [(_INICIO + timedelta(hours=3), "stroke-body")]  # 01:00
        svg, _ = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, _INICIO, fin, fin, marcas)
        self.assertEqual(svg.count('class="tick"'), 3, "2 ticks (23:00, 03:00) + the mark's own label")
        self.assertEqual(svg.count("01:00"), 1, "the dropped tick must not double up the mark's own label")
        self.assertIn("23:00", svg)
        self.assertIn("03:00", svg)

    def test_ningun_texto_se_recorta_en_los_bordes_del_svg(self):
        """Fix (b): every <text> this function draws stays inside 0..width, clamped by half its
        own label width -- on a window whose only whole-hour ticks sit within one label-width of
        BOTH edges (21:59-23:01: 22:00 and 23:00), and on a mark sitting exactly at the axis's own
        end (never at x=0 or x=width=320)."""
        label_w = graficos_eje.label_px("00:00")
        inicio = datetime(2026, 11, 10, 21, 59)
        fin = datetime(2026, 11, 10, 23, 1)
        etapas = [("2026-11-10T21:59:00", 0), ("2026-11-10T22:30:00", 1)]
        svg, _ = sueno_grafico.hipnograma_svg(_T_ES, etapas, inicio, fin, fin, [])
        xs = [float(v) for v in re.findall(r'<text x="([-\d.]+)"', svg)]
        self.assertEqual(len(xs), 2, "both whole-hour ticks (22:00, 23:00) must still draw")
        for v in xs:
            self.assertGreaterEqual(v, label_w / 2 - 1e-6)
            self.assertLessEqual(v, 320 - label_w / 2 + 1e-6)

        inicio2, fin2 = datetime(2026, 11, 10, 22, 0), datetime(2026, 11, 10, 23, 0)
        etapas2 = [("2026-11-10T22:00:00", 0)]
        svg2, _ = sueno_grafico.hipnograma_svg(_T_ES, etapas2, inicio2, fin2, fin2, [(fin2, "stroke-body")])
        x_marca = float(re.search(r'<text x="([-\d.]+)" y="[-\d.]+" text-anchor="middle" class="tick">23:00',
                                   svg2).group(1))
        self.assertLessEqual(x_marca, 320 - label_w / 2 + 1e-6, "the end-of-axis mark's label must not clip")

    def test_dos_marcas_cercanas_caen_en_filas_distintas(self):
        """The same row-collision rule body/rutas/hoy.py's own despertar curve already applies
        (BODY-DIA-MARCAS-SOLAPE-1), proven here at this module's own level."""
        marcas = [(_FIN, "stroke-muted"), (_FIN + timedelta(minutes=5), "stroke-body")]
        svg, _ = sueno_grafico.hipnograma_svg(_T_ES, _ETAPAS_NOCHE, _INICIO, _FIN + timedelta(minutes=30),
                                               _FIN, marcas)
        # Document order: this module's own whole-hour axis ticks first, then one text per mark --
        # the last `len(marcas)` <text> elements are always the marks' own labels. The window here
        # is 22:00-05:30 (>4h, every 2h): 23:00/01:00/03:00 would normally tick, plus a 4th at
        # 05:00 -- dropped by fix (a) since it collides with the first mark, itself at 05:00.
        ys_all = [float(y) for y in re.findall(r'<text x="[-\d.]+" y="([-\d.]+)" text-anchor="middle" '
                                                r'class="tick">', svg)]
        self.assertEqual(len(ys_all), 3 + len(marcas))
        ys = ys_all[-len(marcas):]
        self.assertNotEqual(ys[0], ys[1], "two marks 5 minutes apart must not print on top of each other")


class FilasColisionUnitTest(unittest.TestCase):
    """body/sueno_grafico._filas_colision, the pure row-placement helper."""

    def test_sin_colision_misma_fila(self):
        filas, n = sueno_grafico._filas_colision([10.0, 300.0], 20.0, 4.0)
        self.assertEqual(filas, [0, 0])
        self.assertEqual(n, 1)

    def test_colision_dos_filas(self):
        filas, n = sueno_grafico._filas_colision([100.0, 108.0], 20.0, 4.0)
        self.assertEqual(n, 2)
        self.assertNotEqual(filas[0], filas[1])

    def test_tres_marcas_pegadas_tres_filas(self):
        filas, n = sueno_grafico._filas_colision([100.0, 106.0, 112.0], 20.0, 4.0)
        self.assertEqual(n, 3)
        self.assertEqual(len(set(filas)), 3)


class DiaHipnogramaIntegrationTest(unittest.TestCase):
    """Ruling 1/2/4 through `/day/{day}`: real stage data draws the hypnogram; missing stage data
    (at either granularity) reads honestly instead of an empty frame."""

    DIA_WAKE = "2026-11-11"

    def _sesion_y_etapas(self, conn) -> None:
        _sesion(conn, 1, self.DIA_WAKE, START_LOCAL, END_LOCAL)
        _guardar_etapas(conn, 1, self.DIA_WAKE, _ETAPAS_NOCHE)
        db.set_metric(conn, self.DIA_WAKE, "sleep_minutes", 420.0, "garmin", 1)
        _totales_etapas(conn, 1, self.DIA_WAKE)
        conn.commit()

    def test_con_datos_de_etapas_dibuja_el_hipnograma(self):
        conn = _web_conn(self, "hipno_con_datos.db")
        self._sesion_y_etapas(conn)
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{self.DIA_WAKE}").text
        self.assertIn("Etapas del sueño desde las 22:00 hasta las 05:00", page)
        self.assertIn('class="chart-svg"', page)
        self.assertIn("data-points=", page)
        self.assertNotIn(self._SIN_ETAPAS_ES, page)
        # the legend (stage totals) stays, same as before this slice.
        self.assertIn("legend", page)

    _SIN_ETAPAS_ES = "Sin datos de etapas esta noche."
    _SIN_ETAPAS_EN = "No stage data for this night."

    def test_sin_arreglo_por_minuto_pero_con_totales_muestra_aviso_y_conserva_la_leyenda(self):
        conn = _web_conn(self, "hipno_sin_array.db")
        _sesion(conn, 1, self.DIA_WAKE, START_LOCAL, END_LOCAL)
        db.set_metric(conn, self.DIA_WAKE, "sleep_minutes", 420.0, "garmin", 1)
        _totales_etapas(conn, 1, self.DIA_WAKE)
        conn.commit()
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{self.DIA_WAKE}").text
        self.assertIn(self._SIN_ETAPAS_ES, page)
        self.assertNotIn("Etapas del sueño desde las", page)
        # the legend keeps showing the four stage totals -- they ARE stored, only the per-minute
        # time-ordered array is missing.
        self.assertIn("legend", page)

    def test_sin_totales_de_etapa_muestra_solo_el_aviso(self):
        conn = _web_conn(self, "hipno_sin_totales.db")
        db.set_metric(conn, self.DIA_WAKE, "sleep_minutes", 420.0, "garmin", 1)
        conn.commit()
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{self.DIA_WAKE}").text
        self.assertIn(self._SIN_ETAPAS_ES, page)

    def test_en_ingles(self):
        conn = _web_conn(self, "hipno_en.db")
        db.set_language(conn, "en", 1)
        self._sesion_y_etapas(conn)
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{self.DIA_WAKE}").text
        self.assertIn("Sleep stages from 22:00 to 05:00", page)

    def test_en_ingles_sin_datos(self):
        conn = _web_conn(self, "hipno_en_sin.db")
        db.set_language(conn, "en", 1)
        db.set_metric(conn, self.DIA_WAKE, "sleep_minutes", 420.0, "garmin", 1)
        conn.commit()
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{self.DIA_WAKE}").text
        self.assertIn(self._SIN_ETAPAS_EN, page)


class DespertarCurvaLeyendaTest(unittest.TestCase):
    """Ruling 3: the despertar curve keeps `_despertar_curva_svg`'s own exact bytes (that function
    and its row-collision tests sit in tests/test_despertar_pantalla.py, outside this slice's own
    touches) but gains a legend and a tap/drag readout -- wrapped around it, not drawn inside it."""

    def test_la_curva_lleva_leyenda_y_data_points(self):
        conn = _web_conn_despertar(self, "curva_leyenda.db")
        _seed_sueno_alta(conn)
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{DAY}").text
        self.assertIn("Tu pulso", page)
        self.assertIn("legend-line", page)
        self.assertIn("data-points=", page)

    def test_la_curva_en_ingles(self):
        conn = _web_conn_despertar(self, "curva_leyenda_en.db")
        db.set_language(conn, "en", 1)
        _seed_sueno_alta(conn)
        page = TestClient(web.app, follow_redirects=False).get(f"/day/{DAY}").text
        self.assertIn("Your heart rate", page)


class SuenoCorrectionMarksIntegrationTest(unittest.TestCase):
    """Ruling 1: once a 'sueno' correction is applied, the hypnogram's own axis stretches to the
    corrected end -- the correction lives IN the chart, not only in the plain-text line above it."""

    def test_la_correccion_aplicada_mueve_el_eje_del_hipnograma(self):
        conn = _web_conn_despertar(self, "hipno_corregido.db")
        _seed_sueno_alta(conn)  # proposes 'sueno' at 06:30, Garmin's own end 05:00
        _guardar_etapas(conn, 1, DAY, [(f"{START_LOCAL}", 0), (f"{DAY}T01:00:00", 1),
                                        (f"{DAY}T03:00:00", 2), (f"{DAY}T04:00:00", 3)])
        _totales_etapas(conn, 1, DAY)
        conn.commit()
        client = TestClient(web.app, follow_redirects=False)
        client.post(f"/day/{DAY}/despertar/proponer", data={"tipo": "sueno"})
        client.post(f"/day/{DAY}/despertar/propuestas/{_propuesta_id(conn, 'sueno')}/aplicar")

        page = client.get(f"/day/{DAY}").text
        self.assertIn("Etapas del sueño desde las 22:00 hasta las 06:30", page)
        self.assertEqual(page.count('stroke-dasharray="2 3"'), 2 + 2,
                          "2 from the hypnogram's own Garmin/corrected marks, 2 from the despertar curve")


class CNightLightContrastTest(unittest.TestCase):
    """Fix (c): `.c-night-light` (light sleep) reads against `--card` and against `.c-night`'s own
    fill in BOTH themes, and is lighter than deep sleep in the dark theme -- computed (WCAG
    relative luminance) from body.css's/paleta-personal.css's own real token values and the real
    color-mix percentages, never a hardcoded hex (tests/test_paleta_compartida.py forbids a new
    custom property, and this test would drift from the CSS it is meant to pin otherwise)."""

    @staticmethod
    def _lin(c: float) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    @classmethod
    def _lum(cls, rgb: tuple) -> float:
        r, g, b = rgb
        return 0.2126 * cls._lin(r) + 0.7152 * cls._lin(g) + 0.0722 * cls._lin(b)

    @classmethod
    def _contrast(cls, a: tuple, b: tuple) -> float:
        la, lb = cls._lum(a), cls._lum(b)
        lighter, darker = max(la, lb), min(la, lb)
        return (lighter + 0.05) / (darker + 0.05)

    @staticmethod
    def _hexrgb(h: str) -> tuple:
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    @staticmethod
    def _mix(c1: tuple, c2: tuple, p: float) -> tuple:
        return tuple(p * c1[i] + (1 - p) * c2[i] for i in range(3))

    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent.parent
        body_css = (root / "body" / "static" / "body.css").read_text(encoding="utf-8")
        paleta_css = (root / "body" / "static" / "paleta-personal.css").read_text(encoding="utf-8")

        cls.night = cls._hexrgb(re.search(r"--night:\s*(#[0-9A-Fa-f]{6})", body_css).group(1))
        dark_block = re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', body_css).group(1)
        cls.ink2_dark = cls._hexrgb(re.search(r"--ink2:\s*(#[0-9A-Fa-f]{6})", dark_block).group(1))

        paleta_light_block = re.search(r":root\{([^}]*)\}", paleta_css).group(1)
        cls.card_light = cls._hexrgb(re.search(r"--card:\s*(#[0-9A-Fa-f]{6})", paleta_light_block).group(1))
        paleta_dark_block = re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', paleta_css).group(1)
        cls.card_dark = cls._hexrgb(re.search(r"--card:\s*(#[0-9A-Fa-f]{6})", paleta_dark_block).group(1))

        m_light = re.search(r"\.c-night-light\{background:color-mix\(in srgb, var\(--night\) (\d+)%, "
                             r"var\(--card\)\)", body_css)
        cls.light_pct = int(m_light.group(1)) / 100
        m_dark = re.search(r':root\[data-theme="dark"\] \.c-night-light\{background:color-mix\(in srgb, '
                            r"var\(--night\) (\d+)%, var\(--ink2\)\)", body_css)
        cls.dark_pct = int(m_dark.group(1)) / 100

    def test_light_theme_meets_both_floors(self):
        mezcla = self._mix(self.night, self.card_light, self.light_pct)
        self.assertGreaterEqual(self._contrast(mezcla, self.card_light), 3.0)
        self.assertGreaterEqual(self._contrast(mezcla, self.night), 1.5)

    def test_dark_theme_meets_both_floors_and_reads_lighter_than_deep_sleep(self):
        mezcla = self._mix(self.night, self.ink2_dark, self.dark_pct)
        self.assertGreaterEqual(self._contrast(mezcla, self.card_dark), 3.0)
        self.assertGreaterEqual(self._contrast(mezcla, self.night), 1.5)
        self.assertGreater(self._lum(mezcla), self._lum(self.night),
                            "light sleep must read lighter than deep sleep in the dark theme")


if __name__ == "__main__":
    unittest.main()
