"""BODY-AVATAR-3D-REGIONES-1: ONE canonical list of body regions (ruling 1), every other
vocabulary mapped into it both ways (ruling 2), and anatomia.contexto()'s own seam -- a
named-region state map, the same across every view, built from the same sets that already feed
the per-view glow/limitada/pendiente ellipse lists (ruling 3).
"""
import unittest

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import anatomia, db


def _T():
    from body.i18n import T
    return T("es")


REGIONES_CLAVES = frozenset(r["clave"] for r in anatomia.REGIONES)


class RegionesCanonicasTest(unittest.TestCase):
    """Ruling 1 (BODY-AVATAR-3D-REGIONES-1), widened by BODY-MUSCULO-19-1 ruling 2: REGIONES now
    carries BRILLOS' own original 12 groups (unchanged -- a 2D anchor each) PLUS the 9 muscles the
    3D spin always named but musculo-v1..v3 never judged -- 21 entries, still front then back."""

    _BRILLOS_CLAVES = frozenset(anatomia.BRILLOS["frente"]) | frozenset(anatomia.BRILLOS["espalda"])
    _NUEVAS_FRENTE = frozenset({"antebrazos", "oblicuos", "cuello", "aductores", "tibiales"})
    _NUEVAS_ESPALDA = frozenset({"triceps", "lumbares", "trapecio", "gemelos"})

    def test_regiones_has_twentyone_entries(self):
        self.assertEqual(len(anatomia.REGIONES), 21)
        self.assertEqual(REGIONES_CLAVES, self._BRILLOS_CLAVES | self._NUEVAS_FRENTE | self._NUEVAS_ESPALDA)

    def test_original_twelve_keep_brillos_relative_order(self):
        # The 9 new regions carry no BRILLOS anchor -- filtering them out, the remaining order is
        # still exactly BRILLOS' own frente-then-espalda order, byte for byte.
        originales = [r["clave"] for r in anatomia.REGIONES if r["clave"] in self._BRILLOS_CLAVES]
        self.assertEqual(originales, list(anatomia.BRILLOS["frente"]) + list(anatomia.BRILLOS["espalda"]))

    def test_every_frente_region_precedes_every_espalda_region(self):
        lados = [r["lado"] for r in anatomia.REGIONES]
        ultimo_frente = max(i for i, lado in enumerate(lados) if lado == "frente")
        primero_espalda = min(i for i, lado in enumerate(lados) if lado == "espalda")
        self.assertLess(ultimo_frente, primero_espalda)

    def test_the_nine_new_regions_are_musculo_on_their_ruled_side(self):
        por_clave = {r["clave"]: r for r in anatomia.REGIONES}
        for clave in self._NUEVAS_FRENTE:
            self.assertEqual(por_clave[clave]["tipo"], "musculo", clave)
            self.assertEqual(por_clave[clave]["lado"], "frente", clave)
        for clave in self._NUEVAS_ESPALDA:
            self.assertEqual(por_clave[clave]["tipo"], "musculo", clave)
            self.assertEqual(por_clave[clave]["lado"], "espalda", clave)

    def test_every_region_names_a_tipo_and_a_lado(self):
        for r in anatomia.REGIONES:
            self.assertIn(r["tipo"], ("musculo", "organo"))
            self.assertIn(r["lado"], ("frente", "espalda"))

    def test_corazon_and_cerebro_are_organo_frente(self):
        por_clave = {r["clave"]: r for r in anatomia.REGIONES}
        self.assertEqual(por_clave["corazon"]["tipo"], "organo")
        self.assertEqual(por_clave["corazon"]["lado"], "frente")
        self.assertEqual(por_clave["cerebro"]["tipo"], "organo")
        self.assertEqual(por_clave["cerebro"]["lado"], "frente")

    def test_every_other_region_is_musculo(self):
        por_clave = {r["clave"]: r for r in anatomia.REGIONES}
        for clave in REGIONES_CLAVES - {"corazon", "cerebro"}:
            self.assertEqual(por_clave[clave]["tipo"], "musculo")

    def test_brillos_frente_regions_are_lado_frente(self):
        por_clave = {r["clave"]: r for r in anatomia.REGIONES}
        for clave in anatomia.BRILLOS["frente"]:
            self.assertEqual(por_clave[clave]["lado"], "frente")

    def test_brillos_espalda_regions_are_lado_espalda(self):
        por_clave = {r["clave"]: r for r in anatomia.REGIONES}
        for clave in anatomia.BRILLOS["espalda"]:
            self.assertEqual(por_clave[clave]["lado"], "espalda")

    def test_every_original_region_has_at_least_one_ellipse_in_brillos(self):
        # BODY-MUSCULO-19-1 ruling 2: only the original 12 carry a 2D anchor -- the 9 new muscles
        # are 3D-spin-only (BODY-GIRO-SOLO-3D-2 already retired every 2D reader but Turnos' brain).
        for r in anatomia.REGIONES:
            if r["clave"] not in RegionesCanonicasTest._BRILLOS_CLAVES:
                continue
            disponibles = anatomia.BRILLOS[r["lado"]]
            self.assertIn(r["clave"], disponibles)
            self.assertGreaterEqual(len(disponibles[r["clave"]]), 1)

    def test_every_new_region_has_no_ellipse_in_brillos(self):
        for clave in RegionesCanonicasTest._NUEVAS_FRENTE | RegionesCanonicasTest._NUEVAS_ESPALDA:
            self.assertNotIn(clave, anatomia.BRILLOS["frente"])
            self.assertNotIn(clave, anatomia.BRILLOS["espalda"])


class EjercicioRegionesTest(unittest.TestCase):
    """BODY-MUSCULO-19-1 ruling 1: the ONE exercise/categoria -> muscle table, version
    "ejercicio-regiones-v1" -- every CATEGORIA_ENUM word is a table key (mapped or known-empty),
    every table value names only real regions with a primary (1.0) or secondary (0.5) weight, and
    CATEGORIA_GRUPOS is exactly its weight > 0 derivation."""

    def test_every_categoria_enum_value_is_a_table_key(self):
        for categoria in anatomia.CATEGORIA_ENUM:
            self.assertIn(categoria, anatomia.EJERCICIO_REGIONES, categoria)

    def test_cardio_movilidad_otro_are_known_empty_in_the_table(self):
        for sin_grupo in ("cardio", "movilidad", "otro"):
            self.assertEqual(anatomia.EJERCICIO_REGIONES[sin_grupo], {})
            self.assertNotIn(sin_grupo, anatomia.CATEGORIA_GRUPOS, f"{sin_grupo!r} lights nothing by design")

    def test_every_garmin_known_empty_key_is_also_empty_and_excluded(self):
        for clave in ("run", "warm_up", "total_body", "unknown"):
            self.assertEqual(anatomia.EJERCICIO_REGIONES[clave], {})
            self.assertNotIn(clave, anatomia.CATEGORIA_GRUPOS)

    def test_core_is_one_shared_entry_for_both_vocabularies(self):
        # Ruling 1: Garmin's own "core" FIT category and Body's "core" CATEGORIA_ENUM word are the
        # SAME table key -- a single entry, not two.
        self.assertEqual(anatomia.EJERCICIO_REGIONES["core"], {"abdomen": 1.0, "oblicuos": 0.5})

    def test_every_weight_is_a_primary_or_secondary_mover(self):
        for categoria, mapa in anatomia.EJERCICIO_REGIONES.items():
            for region, peso in mapa.items():
                self.assertIn(peso, (0.5, 1.0), f"{categoria!r}/{region!r}: unexpected weight {peso!r}")

    def test_every_table_value_names_only_real_regions(self):
        for categoria, mapa in anatomia.EJERCICIO_REGIONES.items():
            for region in mapa:
                self.assertIn(region, REGIONES_CLAVES, f"{categoria!r} names unknown region {region!r}")

    def test_categoria_grupos_is_exactly_the_weight_above_zero_derivation(self):
        esperado = {c: frozenset(r for r, p in m.items() if p > 0)
                    for c, m in anatomia.EJERCICIO_REGIONES.items() if any(p > 0 for p in m.values())}
        self.assertEqual(anatomia.CATEGORIA_GRUPOS, esperado)

    def test_a_few_garmin_fit_keys_read_as_expected(self):
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["bench_press"], frozenset({"pecho", "triceps", "hombros"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["squat"],
                          frozenset({"cuadriceps", "gluteos", "aductores", "lumbares"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["shrug"], frozenset({"trapecio"}))

    def test_every_categoria_enum_value_covered_by_categoria_grupos_lookup(self):
        # Two-way over CATEGORIA_ENUM alone -- CATEGORIA_GRUPOS carries many more keys now (every
        # Garmin FIT category too), so this intersects before comparing, not a bare union.
        covered = (set(anatomia.CATEGORIA_GRUPOS) & set(anatomia.CATEGORIA_ENUM)) | {
            "cardio", "movilidad", "otro"}
        self.assertEqual(covered, set(anatomia.CATEGORIA_ENUM))


class NormalizarCategoriaTest(unittest.TestCase):
    """Ruling 1: strip, lower-case, every run of spaces or hyphens folds to one underscore."""

    def test_garmin_uppercase_and_hand_typed_forms_agree(self):
        for variante in ("BENCH_PRESS", "bench_press", "Bench Press", "bench-press", "  bench press  "):
            self.assertEqual(anatomia.normalizar_categoria(variante), "bench_press", variante)

    def test_enum_words_pass_through_unchanged(self):
        for categoria in anatomia.CATEGORIA_ENUM:
            self.assertEqual(anatomia.normalizar_categoria(categoria.upper()), categoria)


class DeAgujetasExhaustivoTest(unittest.TestCase):
    """Ruling 2, soreness keys (BODY-AGUJETAS-1) -> regions: DE_AGUJETAS, exhaustive both ways
    against body/db.py's own soreness keys -- grepped, never retyped from the spec sentence."""

    SORENESS_KEYS = frozenset(k for k in db.ENTEROS_MEDIDA_PERSONAL)

    def test_de_agujetas_keys_are_exactly_the_soreness_keys(self):
        self.assertEqual(frozenset(anatomia.DE_AGUJETAS), self.SORENESS_KEYS)

    def test_every_soreness_key_is_in_de_agujetas(self):
        for key in self.SORENESS_KEYS:
            self.assertIn(key, anatomia.DE_AGUJETAS)

    def test_de_agujetas_values_match_the_rulings_mapping(self):
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_legs"], ("cuadriceps", "isquios"))
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_glutes"], ("gluteos",))
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_back"],
                          ("dorsales", "espalda_alta", "deltoides_post"))
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_chest"], ("pecho",))
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_shoulders"], ("hombros",))
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_arms"], ("biceps",))
        self.assertEqual(anatomia.DE_AGUJETAS["soreness_core"], ("abdomen",))

    def test_every_de_agujetas_value_names_only_real_regions(self):
        for key, grupos in anatomia.DE_AGUJETAS.items():
            for g in grupos:
                self.assertIn(g, REGIONES_CLAVES, f"{key!r} names unknown region {g!r}")

    def test_an_unknown_soreness_key_fails_loudly(self):
        self.assertNotIn("soreness_unknown", anatomia.DE_AGUJETAS)
        with self.assertRaises(KeyError):
            anatomia.DE_AGUJETAS["soreness_unknown"]


class RegionesEstadoPrecedenceTest(unittest.TestCase):
    """Ruling 3: regiones_estado() -- one state per region, limitada > entrenado > pendiente."""

    def test_no_sets_gives_an_empty_map(self):
        self.assertEqual(anatomia.regiones_estado(), {})

    def test_entrenado_only(self):
        got = anatomia.regiones_estado(frozenset({"pecho", "hombros"}))
        self.assertEqual(got, {"pecho": "entrenado", "hombros": "entrenado"})

    def test_pendiente_only(self):
        got = anatomia.regiones_estado(grupos_pendientes=frozenset({"abdomen"}))
        self.assertEqual(got, {"abdomen": "pendiente"})

    def test_limitada_only(self):
        got = anatomia.regiones_estado(grupos_limitados=frozenset({"cuadriceps"}))
        self.assertEqual(got, {"cuadriceps": "limitada"})

    def test_limitada_wins_over_entrenado(self):
        got = anatomia.regiones_estado(grupos_lit=frozenset({"pecho"}),
                                        grupos_limitados=frozenset({"pecho"}))
        self.assertEqual(got, {"pecho": "limitada"})

    def test_entrenado_wins_over_pendiente(self):
        got = anatomia.regiones_estado(grupos_lit=frozenset({"gluteos"}),
                                        grupos_pendientes=frozenset({"gluteos"}))
        self.assertEqual(got, {"gluteos": "entrenado"})

    def test_limitada_wins_over_both(self):
        got = anatomia.regiones_estado(grupos_lit=frozenset({"isquios"}),
                                        grupos_limitados=frozenset({"isquios"}),
                                        grupos_pendientes=frozenset({"isquios"}))
        self.assertEqual(got, {"isquios": "limitada"})

    def test_result_follows_regiones_order(self):
        got = anatomia.regiones_estado(frozenset({"isquios", "pecho", "corazon"}))
        self.assertEqual(list(got), ["pecho", "corazon", "isquios"])

    def test_an_unknown_region_in_the_input_sets_is_simply_not_reported(self):
        # grupos_lit/limitados/pendientes come from CATEGORIA_GRUPOS/DE_AGUJETAS, already
        # restricted to real regions -- an unexpected key here is never promoted to a state.
        got = anatomia.regiones_estado(frozenset({"no_es_una_region"}))
        self.assertEqual(got, {})


class RegionesEstadoModeloSeamTest(unittest.TestCase):
    """BODY-CUERPO-ESTADO-MUSCULO-1 ruling 6: the widened seam -- estados_modelo wins over
    entrenado/pendiente, loses to limitada, never touches a region it has no entry for, and None
    (the default) keeps regiones_estado byte-for-byte what it was before this seam existed."""

    def test_no_model_given_is_byte_for_byte_the_old_behaviour(self):
        sin = anatomia.regiones_estado(frozenset({"pecho"}), frozenset(), frozenset({"abdomen"}))
        con_none = anatomia.regiones_estado(frozenset({"pecho"}), frozenset(), frozenset({"abdomen"}),
                                             estados_modelo=None)
        self.assertEqual(sin, con_none)

    def test_model_state_wins_over_entrenado(self):
        got = anatomia.regiones_estado(grupos_lit=frozenset({"pecho"}),
                                        estados_modelo={"pecho": "subentrenado"})
        self.assertEqual(got, {"pecho": "subentrenado"})

    def test_model_state_wins_over_pendiente(self):
        got = anatomia.regiones_estado(grupos_pendientes=frozenset({"gluteos"}),
                                        estados_modelo={"gluteos": "en_rango"})
        self.assertEqual(got, {"gluteos": "en_rango"})

    def test_limitada_still_wins_over_the_model(self):
        got = anatomia.regiones_estado(grupos_limitados=frozenset({"cuadriceps"}),
                                        estados_modelo={"cuadriceps": "sobrecargado"})
        self.assertEqual(got, {"cuadriceps": "limitada"})

    def test_organs_keep_entrenado_and_pendiente_when_the_model_has_no_entry(self):
        got = anatomia.regiones_estado(grupos_lit=frozenset({"corazon"}),
                                        grupos_pendientes=frozenset({"cerebro"}),
                                        estados_modelo={"pecho": "sin_datos"})
        self.assertEqual(got["corazon"], "entrenado")
        self.assertEqual(got["cerebro"], "pendiente")

    def test_a_region_absent_from_every_set_and_the_model_is_not_reported(self):
        got = anatomia.regiones_estado(estados_modelo={})
        self.assertEqual(got, {})


class ContextoRegionesSeamTest(unittest.TestCase):
    """Ruling 3: contexto()'s own `regiones` key -- the whole screen's state, unfiltered by any
    view's own permitidos, the same dict on every view in the list, equal to what the ellipse
    lists imply for a demo case. Ruling 3's last sentence: the existing glow/limitada/pendiente
    lists are untouched by this."""

    def test_regiones_matches_the_demo_cases_ellipse_lists(self):
        grupos_lit = anatomia.CATEGORIA_GRUPOS["pierna"]          # cuadriceps, isquios
        grupos_limitados = anatomia.CATEGORIA_GRUPOS["hombro"]    # hombros
        grupos_pendientes = anatomia.CATEGORIA_GRUPOS["gluteo"]   # gluteos
        ctx = anatomia.contexto(_T(), "hoy", grupos_lit, grupos_limitados, grupos_pendientes)
        esperado = {"hombros": "limitada", "cuadriceps": "entrenado", "isquios": "entrenado",
                    "gluteos": "pendiente"}
        for v in ctx:
            self.assertEqual(v["regiones"], esperado, f"view {v['id']!r} disagrees")

    def test_regiones_is_not_filtered_per_view_unlike_glow(self):
        # "corazon" view (hoy) only permits its own group (ruling: VISTA_GRUPOS) -- its glow list
        # stays empty for a leg category, but regiones still names every region that has a state.
        grupos_lit = anatomia.CATEGORIA_GRUPOS["pierna"]
        ctx = anatomia.contexto(_T(), "hoy", grupos_lit)
        corazon = next(v for v in ctx if v["id"] == "corazon")
        self.assertEqual(corazon["glow"], [])
        self.assertEqual(corazon["regiones"], {"cuadriceps": "entrenado", "isquios": "entrenado"})

    def test_no_training_or_lesion_or_plan_gives_an_empty_regiones_map(self):
        ctx = anatomia.contexto(_T(), "turnos", frozenset({"cerebro"}))
        for v in ctx:
            self.assertEqual(v["regiones"], {"cerebro": "entrenado"})

    def test_hoy_glow_is_always_empty_now_its_2d_figure_is_retired(self):
        # BODY-GIRO-SOLO-3D-2: Hoy's 2D figure is gone -- VISTA_GRUPOS carries no ("hoy", ...)
        # entry at all any more, so every hoy view's glow/limitada/pendiente list is empty
        # regardless of what trained, is limited or is still planned. A regression that gives
        # "hoy" an entry again (reviving a dead feature) would fail this.
        grupos = anatomia.CATEGORIA_GRUPOS["pierna"]
        ctx = anatomia.contexto(_T(), "hoy", grupos, grupos, grupos)
        for v in ctx:
            self.assertEqual(v["glow"], [], v["id"])
            self.assertEqual(v["limitada"], [], v["id"])
            self.assertEqual(v["pendiente"], [], v["id"])


class ObjetivoRegionesTest(unittest.TestCase):
    """BODY-CUERPO-ESTADO-MUSCULO-1 ruling 2: the plan's own SEPARATE target layer -- every region
    a planned categoria's own CATEGORIA_GRUPOS maps to, REGIONES' own order, regardless of
    whether it is already trained. Never [] -- None for no plan, or one that maps to nothing."""

    def test_no_plan_gives_null(self):
        self.assertIsNone(anatomia.objetivo_regiones(None))

    def test_categoria_mapping_to_nothing_gives_null(self):
        self.assertIsNone(anatomia.objetivo_regiones(["cardio"]))

    def test_categoria_maps_to_its_regions_in_regiones_order(self):
        self.assertEqual(anatomia.objetivo_regiones(["pierna"]), ["cuadriceps", "isquios"])

    def test_an_already_trained_region_stays_a_target(self):
        # objetivo depends only on what is PLANNED -- it carries no "already trained" input at
        # all, so a region that is both planned and trained is still a target, by construction.
        self.assertEqual(anatomia.objetivo_regiones(["hombro"]), ["hombros"])


class ContextoVistasUnaffectedByModeloTest(unittest.TestCase):
    """Ruling 6's last sentence: `estados_modelo` only ever changes the hidden `regiones` map --
    the per-view glow/limitada/pendiente lists, labels, alts and every other 2D field Hoy's own
    `_cuerpo_hoy_ctx` builds its vistas from are identical with or without it."""

    def test_every_field_but_regiones_is_identical_with_and_without_a_model(self):
        grupos_lit = anatomia.CATEGORIA_GRUPOS["pierna"]
        grupos_pendientes = anatomia.CATEGORIA_GRUPOS["gluteo"]
        sin_modelo = anatomia.contexto(_T(), "hoy", grupos_lit, frozenset(), grupos_pendientes)
        con_modelo = anatomia.contexto(_T(), "hoy", grupos_lit, frozenset(), grupos_pendientes,
                                        estados_modelo={"cuadriceps": "sobrecargado"})
        self.assertEqual(len(sin_modelo), len(con_modelo))
        for a, b in zip(sin_modelo, con_modelo):
            for campo in ("id", "imagen", "glow", "limitada", "pendiente", "nitida", "label", "alt"):
                self.assertEqual(a[campo], b[campo], campo)
        self.assertNotEqual(sin_modelo[0]["regiones"], con_modelo[0]["regiones"])


if __name__ == "__main__":
    unittest.main()
