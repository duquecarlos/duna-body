"""BODY-AVATAR-3D-REGIONES-1: ONE canonical list of body regions (ruling 1), every other
vocabulary mapped into it both ways (ruling 2).
BODY-GIRO-SISTEMAS-1 ruling 5: REGIONES is muscle only now -- the 2 organ entries (corazon,
cerebro) and every 2D reader that anchored them (anatomia.contexto()/regiones_estado(), BRILLOS,
VISTA_GRUPOS) are gone, since the 3D spin is the only body figure left anywhere in the app.
"""
import unittest

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import anatomia, db


REGIONES_CLAVES = frozenset(r["clave"] for r in anatomia.REGIONES)


class RegionesCanonicasTest(unittest.TestCase):
    """Ruling 1 (BODY-AVATAR-3D-REGIONES-1), widened BODY-MUSCULO-19-1 ruling 2, closed by
    BODY-GIRO-SISTEMAS-1 ruling 5: 19 muscle entries, front then back, no organ left."""

    def test_regiones_has_nineteen_muscle_entries(self):
        self.assertEqual(len(anatomia.REGIONES), 19)
        for r in anatomia.REGIONES:
            self.assertEqual(r["tipo"], "musculo", r["clave"])

    def test_every_region_names_a_lado(self):
        for r in anatomia.REGIONES:
            self.assertIn(r["lado"], ("frente", "espalda"))

    def test_every_frente_region_precedes_every_espalda_region(self):
        lados = [r["lado"] for r in anatomia.REGIONES]
        ultimo_frente = max(i for i, lado in enumerate(lados) if lado == "frente")
        primero_espalda = min(i for i, lado in enumerate(lados) if lado == "espalda")
        self.assertLess(ultimo_frente, primero_espalda)

    def test_no_organ_entries_remain(self):
        self.assertNotIn("corazon", REGIONES_CLAVES)
        self.assertNotIn("cerebro", REGIONES_CLAVES)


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


class ZonaRegionesTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 1: ZONA_REGIONES is an injury-zone table, separate from (and
    deliberately wider than) EJERCICIO_REGIONES -- every CATEGORIA_ENUM word is either a
    ZONA_REGIONES key or one of the named words with no muscle (ZONA_SIN_MUSCULO)."""

    def test_every_categoria_enum_word_is_mapped_or_named_as_muscleless(self):
        for categoria in anatomia.CATEGORIA_ENUM:
            self.assertTrue(
                categoria in anatomia.ZONA_REGIONES or categoria in anatomia.ZONA_SIN_MUSCULO,
                categoria)

    def test_no_word_is_both(self):
        self.assertEqual(set(anatomia.ZONA_REGIONES) & anatomia.ZONA_SIN_MUSCULO, set())

    def test_every_table_value_names_only_real_regions(self):
        for zona, regiones in anatomia.ZONA_REGIONES.items():
            for region in regiones:
                self.assertIn(region, REGIONES_CLAVES, f"{zona!r} names unknown region {region!r}")

    def test_pierna_is_wider_than_the_exercise_table(self):
        # EJERCICIO_REGIONES' own "pierna" (an exercise categoria) only loads cuadriceps/isquios --
        # ZONA_REGIONES' own "pierna" (an injury zone) is deliberately wider.
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["pierna"], frozenset({"cuadriceps", "isquios"}))
        self.assertEqual(set(anatomia.ZONA_REGIONES["pierna"]),
                          {"cuadriceps", "isquios", "gluteos", "aductores", "tibiales", "gemelos"})


class LesionRegionesTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 1: anatomia.lesion_regiones, the ZONA_REGIONES-based union, in
    REGIONES' own order, or None."""

    def test_no_zonas_gives_null(self):
        self.assertIsNone(anatomia.lesion_regiones([]))

    def test_a_muscleless_zona_gives_null(self):
        self.assertIsNone(anatomia.lesion_regiones(["otro"]))
        self.assertIsNone(anatomia.lesion_regiones(["cardio"]))

    def test_pierna_maps_to_six_regions_in_regiones_order(self):
        self.assertEqual(
            anatomia.lesion_regiones(["pierna"]),
            [r["clave"] for r in anatomia.REGIONES
             if r["clave"] in {"cuadriceps", "isquios", "gluteos", "aductores", "tibiales", "gemelos"}])

    def test_hombro_includes_the_rear_delt(self):
        self.assertEqual(anatomia.lesion_regiones(["hombro"]), ["hombros", "deltoides_post"])

    def test_unknown_zona_contributes_nothing(self):
        self.assertEqual(anatomia.lesion_regiones(["hombro", "no_existe"]),
                          anatomia.lesion_regiones(["hombro"]))


class EstiramientosTest(unittest.TestCase):
    """BODY-MUSCULO-DETALLE-1 ruling 2, version "estiramientos-v1": every one of REGIONES' 19
    muscle keys has at least one stretch, 1-3 each, plain stable keys."""

    def test_every_muscle_region_has_at_least_one_stretch(self):
        for clave in REGIONES_CLAVES:
            self.assertIn(clave, anatomia.ESTIRAMIENTOS, clave)
            self.assertGreaterEqual(len(anatomia.ESTIRAMIENTOS[clave]), 1, clave)
            self.assertLessEqual(len(anatomia.ESTIRAMIENTOS[clave]), 3, clave)

    def test_no_region_key_outside_regiones(self):
        for clave in anatomia.ESTIRAMIENTOS:
            self.assertIn(clave, REGIONES_CLAVES, clave)

    def test_every_key_is_unique_within_its_own_region(self):
        for clave, estiramientos in anatomia.ESTIRAMIENTOS.items():
            self.assertEqual(len(estiramientos), len(set(estiramientos)), clave)


if __name__ == "__main__":
    unittest.main()
