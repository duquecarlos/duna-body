"""BODY-CARDIO-TIPOS-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): a team-sport session counts toward
horizonte's own weekly sesiones_cardio target, the same as a run or a ride -- the 23 Nov audit's
own idea (Carlos's basketball games are his main cardio, and they counted zero). Invented demo
data only -- no figure of any real person.
"""
import unittest

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import db, horizonte
from tests.test_horizonte import HOY, _ContadorConexion, _activity, _conn, _horizonte


class SesionesDeEquipoCuentanComoCardioTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.horizon = _horizonte(self.conn)
        db.crear_meta_semanal(self.conn, 1, self.horizon, "2026-11-02", "sesiones_cardio", "al_menos", 1)

    def test_basketball_typed_session_counts(self):
        _activity(self.conn, 1, "b1", "2026-11-03", type="basketball", duration_s=50 * 60)
        s = horizonte.semana(self.conn, self.horizon, 1, "2026-11-02", hoy=HOY)
        linea = s["lineas"][0]
        self.assertEqual(linea["real"], 1)
        self.assertEqual(linea["estado"], "cumple")

    def test_other_typed_session_named_baloncesto_3x3_counts(self):
        _activity(self.conn, 1, "b2", "2026-11-03", type="other", name="Baloncesto 3x3", duration_s=45 * 60)
        s = horizonte.semana(self.conn, self.horizon, 1, "2026-11-02", hoy=HOY)
        self.assertEqual(s["lineas"][0]["real"], 1)

    def test_session_under_the_floor_does_not_count(self):
        _activity(self.conn, 1, "b3", "2026-11-03", type="basketball", duration_s=10 * 60)
        s = horizonte.semana(self.conn, self.horizon, 1, "2026-11-02", hoy=HOY)
        self.assertEqual(s["lineas"][0]["real"], 0)

    def test_a_linked_manual_basketball_pair_counts_once(self):
        _activity(self.conn, 1, "w1", "2026-11-03", type="other", source="garmin", duration_s=50 * 60,
                  vinculo_manual="m1")
        _activity(self.conn, 1, "m1", "2026-11-03", type="basketball", source="manual", duration_s=50 * 60)
        s = horizonte.semana(self.conn, self.horizon, 1, "2026-11-02", hoy=HOY)
        self.assertEqual(s["lineas"][0]["real"], 1)

    def test_strength_session_still_counts_as_strength_only(self):
        db.crear_meta_semanal(self.conn, 1, self.horizon, "2026-11-02", "sesiones_fuerza", "al_menos", 1)
        _activity(self.conn, 1, "f1", "2026-11-03", type="strength_training", duration_s=50 * 60)
        s = horizonte.semana(self.conn, self.horizon, 1, "2026-11-02", hoy=HOY)
        por_medida = {l["medida"]: l for l in s["lineas"]}
        self.assertEqual(por_medida["sesiones_fuerza"]["real"], 1)
        self.assertEqual(por_medida["sesiones_cardio"]["real"], 0)

    def test_soccer_typed_session_counts(self):
        _activity(self.conn, 1, "s1", "2026-11-03", type="soccer", duration_s=50 * 60)
        s = horizonte.semana(self.conn, self.horizon, 1, "2026-11-02", hoy=HOY)
        self.assertEqual(s["lineas"][0]["real"], 1)

    def test_statement_count_does_not_grow_with_a_basketball_session(self):
        contador_sin = _ContadorConexion(self.conn)
        horizonte.semana(contador_sin, self.horizon, 1, "2026-11-02", hoy=HOY)
        _activity(self.conn, 1, "b4", "2026-11-03", type="basketball", duration_s=50 * 60)
        contador_con = _ContadorConexion(self.conn)
        horizonte.semana(contador_con, self.horizon, 1, "2026-11-02", hoy=HOY)
        self.assertEqual(contador_sin.llamadas, contador_con.llamadas)


if __name__ == "__main__":
    unittest.main()
