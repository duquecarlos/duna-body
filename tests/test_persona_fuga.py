"""BODY-PERSONA-FUGA-1: a black-box guard over BODY-SEGURIDAD-CENSO-1's one recorded unknown --
internal row-level filtering inside body/history.py, body/readiness.py, body/turnos_costo.py,
body/compartir.py and body/household.py was read as a pattern, not line by line. Two invented
people (A, B), every person-owned table seeded with a DISTINCTIVE marker, every GET route and
device-key API rendered as one of them, and every assistant read tool called as one of them: no
marker that belongs to the OTHER person may ever appear -- except what BODY-HOGAR-MIEMBRO-1 /
BODY-HOGAR-COMPARTIR-1 deliberately share, and only once A and B are linked and B has shared it.

Tests only (approval-reason, ORCH-CARLOS-DELEGATES-TIER-1-1): a leak found here is reported, never
patched in this module.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

import httpx
from fastapi.testclient import TestClient

from body import (
    compartir, config, cuenta, db, despensa_llave, dispositivo, enlaces, fechas, garmin_cuenta, goals,
    household, identity, llave_asistente, noche_inusual, patron_turnos, practicas, privacidad,
    productos as productos_mod, readiness, recuperacion, shift_import, vida_export, web,
)
from body.agente import ajustes as agente_ajustes
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas as agente_herramientas
from body.agente import propuestas as agente_propuestas
from body.i18n import T
from tests._rutas import rutas_planas

PERSON_A = 1   # db.local_person_id's answer in local mode
PERSON_B = 2

TODAY = date(2026, 11, 12)
N_DAYS = 20
DAYS = [(TODAY - timedelta(N_DAYS - 1 - i)).isoformat() for i in range(N_DAYS)]  # oldest .. TODAY

# Figures far outside each other's -- the spec's own examples (a resting HR of 187, a step count of
# 98765, a sleep of 17h43) plus enough of the other TODAY_CARDS/PATTERN_KEYS metrics to exercise
# Hoy, Dia, Tendencias and Historial without inventing a crash (readiness.compute tolerates missing
# parts; these constant series simply never clear MIN_PARTS, so the readiness score stays honestly
# None -- never a reason by itself to skip a figure).
METRICS_A = {"resting_hr": 55, "hrv_last_night": 48, "sleep_minutes": 430, "body_battery_wake": 62,
             "stress_avg": 27, "steps": 9000}
METRICS_B = {"resting_hr": 187, "hrv_last_night": 5, "sleep_minutes": 1063, "body_battery_wake": 2,
             "stress_avg": 95, "steps": 98765}

_T_ES = T("es")


def _fig_text(key: str, value: float) -> str:
    """The exact rendered form comun._value/_fig_unit produce for this value, in Spanish (the
    default language every seeded person keeps) -- minutes for the one _is_minutes key this test
    seeds, a plain number otherwise."""
    if key == "sleep_minutes":
        return _T_ES.minutes(value)
    return _T_ES.num(value)


# Only these two are searched for as leak markers: steps/sleep_minutes render with a thousands
# separator or an "h"/"min" split ("98.765", "17 h 43") that never occurs by coincidence elsewhere
# on a page or in an export (the raw JSON export carries the SAME figure as a plain unformatted
# number, e.g. 98765.0 -- no literal "98.765" substring either way). resting_hr was tried here too
# and dropped: MEASURED to self-collide -- with A's resting_hr=55, a sweep of B's own
# /privacidad/exportar failed on '55' matching "...T18:31:55+00:00", the SECONDS field of the
# export's own timestamp, nothing to do with A. Any one- or two-digit figure is a hostage to every
# hour/minute/second/day field a page prints, so this guard never searches for one (hrv_last_night/
# body_battery_wake/stress_avg are seeded for baseline/Tendencias/Historial realism only, same
# reason).
_FIGURE_KEYS = ("steps", "sleep_minutes")
FIGS_A = {k: _fig_text(k, METRICS_A[k]) for k in _FIGURE_KEYS}
FIGS_B = {k: _fig_text(k, METRICS_B[k]) for k in _FIGURE_KEYS}

ENLACE_REF = {"A": "123456789012", "B": "987654321098"}

# BODY-AGENTE-ADJUNTOS-1: a tiny invented PNG (1x1), never a real photo -- only its storage and
# ownership-checked re-serving are under test here, never its actual pixel content.
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUAIacCr8kAAAAASUVORK5CYII="
)

client = TestClient(web.app, follow_redirects=False)

# ---- table census: every table with a literal person_id column, per body/privacidad.py, plus the
# three tables owned through another id (habit via goal_id, goal_enlace via goal_id,
# shift_batch_item via batch_id) -- the full inventory BODY-SEGURIDAD-CENSO-1 named.
_REACHED_THROUGH_TABLES = {"habit", "goal_enlace", "shift_batch_item", "set_pregunta_item"}
# need an active household to exist at all (BODY-COMIDA-COMPARTIDA-1: consentimiento_comida_compartida
# and comida_compartida_porcion are both reached only through one -- compartir.activar_recibir_comidas
# and comida_compartida.compartir_comida both raise ValueError with none, same as compartir.compartir).
_HOUSEHOLD_ONLY_TABLES = {"hogar_miembro", "figura_compartida", "consentimiento_comida_compartida",
                          "comida_compartida_porcion"}


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "fuga.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    conn.execute("INSERT INTO person (id, display_name) VALUES (?, 'B')", (PERSON_B,))
    conn.commit()
    return conn


def _as(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


def _fake_introspect(key: str) -> httpx.Response:
    """BODY-MCP-HTTP-1: stands in for Cuenta's own /oauth/introspect -- no network, ever. Answers
    only the two fake keys _seed_person mints (`zzllave-a` / `zzllave-b`), each resolving to that
    same tag's own `person.cuenta_sub` (`sub-zza` / `sub-zzb`) -- escritura, so the sweep below can
    exercise the full tool list exactly like the existing device-key door's own sweep does."""
    if key in ("zzllave-a", "zzllave-b"):
        tag_lower = key.rsplit("-", 1)[-1]
        return httpx.Response(200, json={
            "active": True, "producto": "body", "persona_id": f"sub-zz{tag_lower}",
            "permiso": "escritura", "llave_id": f"zzllave-id-{tag_lower}",
        })
    return httpx.Response(200, json={"active": False})


def _seed_person(conn, person_id: int, tag: str) -> dict:
    """Every person-owned table this app has, except hogar_miembro / figura_compartida (need an
    ACTIVE household to exist at all -- compartir.compartir raises ValueError otherwise; seeded
    separately once A and B are linked). Returns every id/key a sweep needs, plus the markers used."""
    m = METRICS_A if tag == "A" else METRICS_B
    # BODY-ENTRENO-VISTA-SESION-1: tag-specific (never the other person's string, unlike the
    # fixture's other ids, which are only ever checked through a person-scoped dependency anyway)
    # -- /day/{day}/entreno/{source_id} resolves `source_id` alone off the URL, so a genuine
    # cross-person 404 check (ruling 1) needs A's and B's own activity to carry DIFFERENT ids.
    act_id = f"act-{tag.lower()}"
    for day in DAYS:
        for key, value in m.items():
            db.set_metric(conn, day, key, value, "garmin", person_id)
    readiness.recompute_all(conn, person_id)  # the normal recompute, not a hand-built row

    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
        "distance_m, avg_hr, max_hr, calories, source) VALUES (?, ?, ?, ?, NULL, ?, 1800, "
        "5000, 130, 150, 300, 'garmin')",
        (person_id, act_id, DAYS[-1], f"{DAYS[-1]}T07:00:00", f"ZZ{tag}-ACTIVIDAD"),
    )
    # BODY-RECUPERACION-1-B: recuperacion_actividad is person-owned (FK through the activity row
    # just inserted) and has its first census row here -- no marker needed, the census only checks
    # export/delete-all coverage, and motivo is CHECK-constrained to a fixed reason-code set.
    conn.execute(
        "INSERT INTO recuperacion_actividad (person_id, activity_source, activity_source_id, "
        "modelo_version, minutos, motivo, computed_at) VALUES (?, 'garmin', ?, ?, 12, NULL, ?)",
        (person_id, act_id, recuperacion.MODELO["version"], f"{DAYS[-1]}T07:30:00+00:00"),
    )
    # BODY-TURNO-FC-1: turno_fc is person-owned (its own person_id column, same shape as
    # recuperacion_actividad above) and has its first census row here -- no marker needed, the
    # census only checks export/delete-all coverage, and motivo is CHECK-constrained to a fixed
    # reason-code set.
    conn.execute(
        "INSERT INTO turno_fc (person_id, day, kind, modelo_version, fc_mediana, estres_mediana, "
        "bajo_usual_pct, referencia_fc, cobertura, motivo, computed_at) VALUES "
        "(?, ?, 'night', ?, 60.0, 20.0, 70, 65.0, 0.9, NULL, ?)",
        (person_id, DAYS[-2], "turno-fc-v1", f"{DAYS[-1]}T07:30:00+00:00"),
    )
    conn.execute(
        "INSERT INTO workout_set (person_id, activity_source, activity_source_id, set_order, "
        "set_type, person_exercise, created_at, updated_at) VALUES (?, 'garmin', ?, 1, "
        "'active', ?, ?, ?)",
        (person_id, act_id, f"ZZ{tag}-SERIE", f"{DAYS[-1]}T07:05:00+00:00", f"{DAYS[-1]}T07:05:00+00:00"),
    )
    # BODY-ENTRENO-DETALLE-1-B: activity_detail is person-owned (same (person_id, activity_source,
    # activity_source_id) naming as workout_set above, plus `kind`) -- no marker needed, the census
    # only checks export/delete-all coverage.
    conn.execute(
        "INSERT INTO activity_detail (person_id, activity_source, activity_source_id, kind, "
        "fetched_at, payload) VALUES (?, 'garmin', ?, 'detalle', ?, '{}')",
        (person_id, act_id, f"{DAYS[-1]}T07:05:00+00:00"),
    )
    # BODY-PLAN-FASES-5: entreno_dolor is person-owned (its own person_id column, same (person_id,
    # sets_source, sets_source_id) naming as workout_set/activity_detail above, plus `ejercicio`) --
    # no marker needed, the census only checks export/delete-all coverage.
    db.registrar_dolor_entreno(conn, person_id, DAYS[-1], "garmin", act_id, [
        {"ejercicio": f"ZZ{tag}-EJERCICIO", "zona": "hombro", "dolor_durante": 3, "dolor_despues": 2,
         "movimiento": None},
    ])
    # BODY-ENTRENO-EN-VIVO-1 ruling 6: an `en_curso` session, A only -- person-owned the same way
    # as every row above (its own person_id column), so the generic export/delete-all sweep already
    # covers it; no marker needed, same reasoning recuperacion_actividad above gives. Seeded for A
    # alone (never B) so UnlinkedSweepTest/LinkedSharingSweepTest's own cross-person 404/leak checks
    # exercise a session that is still half-done -- exactly the state ruling 5's readers refuse to
    # show -- without a second person's own open session colliding with the partial unique index.
    if tag == "A":
        db.empezar_sesion_en_vivo(conn, person_id, datetime.fromisoformat(f"{DAYS[-1]}T15:00:00+00:00"),
                                   tipo="strength_training", nombre=f"ZZ{tag}-ENVIVO (not a rendered marker)")
    # ORCH-CARLOS-DELEGATES-TIER-1-1 (BODY-PARTIDO-2): set_pregunta/set_pregunta_item/
    # set_pregunta_respuesta are person-owned -- set_pregunta_item reached through
    # set_pregunta_id, not its own person_id column (same census treatment as habit via
    # goal_id). No marker needed, the census only checks export/delete-all coverage.
    db.guardar_set_pregunta(conn, person_id, "other", f"zz{tag.lower()}-deporte", [
        {"clave": "sensacion", "tipo_pregunta": "escala", "texto": "checkin_sesion.pregunta.sensacion",
         "opciones": None},
    ])
    db.registrar_respuestas_sesion(conn, person_id, "garmin", act_id, {"sensacion": "4"})
    # ORCH-CARLOS-DELEGATES-TIER-1-1: fuente_importacion is person-owned (its own person_id column)
    # and has its first census row here -- no marker needed, the census only checks export/
    # delete-all coverage, and ultimo_error/ultimo_error_at are both NULL on a successful import.
    conn.execute(
        "INSERT INTO fuente_importacion (person_id, fuente, primer_dia, ultimo_dia, computed_at, "
        "dias, importado_at) VALUES (?, 'personal:commute-diario.csv', ?, ?, ?, 1, ?)",
        (person_id, DAYS[-1], DAYS[-1], f"{DAYS[-1]}T06:00:00+00:00", f"{DAYS[-1]}T07:30:00+00:00"),
    )
    sleep_start, sleep_end = (("23:01", "06:13") if tag == "A" else ("23:07", "07:19"))
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, ?, ?)",
        (person_id, DAYS[-1], f"{DAYS[-2]}T{sleep_start}:00", f"{DAYS[-1]}T{sleep_end}:00"),
    )
    # BODY-DESPERTAR-REAL-4 ruling 1: despertar_correccion is person-owned (its own person_id
    # column, same census treatment as sleep_session above) -- no marker needed, the census only
    # checks export/delete-all coverage, and tipo/origen are both CHECK-constrained enums.
    db.guardar_despertar_correccion(conn, person_id, DAYS[-1], "levantado",
                                     "06:45" if tag == "A" else "07:50", "despertar-real-v2", "asistente")
    # BODY-SUENO-LLEGADA-1.W ruling 2: llegada_sueno is person-owned (its own person_id column,
    # same census treatment as despertar_correccion above) -- no marker needed, the census only
    # checks export/delete-all coverage.
    db.registrar_llegada_sueno(conn, person_id, DAYS[-1], f"{DAYS[-1]}T06:00", None, "diaria")
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, code, start_local, end_local, source) "
        "VALUES (?, ?, 'night', ?, ?, ?, 'manual')",
        (person_id, DAYS[-2], f"ZZ{tag}-TURNO", f"{DAYS[-2]}T22:00:00", f"{DAYS[-1]}T06:00:00"),
    )

    received = f"2026-10-{20 if tag == 'A' else 25}T12:00:00-05:00"
    conn.execute(
        "INSERT INTO shift_batch (person_id, file_name, received, extracted_at, status, day_count, "
        "created_at, kind) VALUES (?, ?, ?, ?, 'proposed', 1, ?, 'import')",
        (person_id, f"turnos-{tag.lower()}.json", received, received, received),
    )
    batch_id = conn.execute(
        "SELECT id FROM shift_batch WHERE person_id = ? AND file_name = ?",
        (person_id, f"turnos-{tag.lower()}.json"),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO shift_batch_item (batch_id, day, kind, code, start_local, end_local) "
        "VALUES (?, ?, 'night', ?, ?, ?)",
        (batch_id, DAYS[-1], f"ZZ{tag}-LOTE", f"{DAYS[-1]}T22:00:00", f"{DAYS[-1]}T23:00:00"),
    )

    patron_turnos.guardar(conn, person_id, DAYS[0], [{"kind": "night", "start": "22:00", "end": "06:00"}],
                          horizon_weeks=8 if tag == "A" else 26)

    gid = goals.propose(conn, person_id, f"ZZ{tag}-META-PRIVADA", DAYS[0], kind="metric", metric_key="resting_hr",
                        direction="lower", target_value=(50.0 if tag == "A" else 150.0),
                        baseline_value=float(m["resting_hr"]), deadline="2027-06-01")
    goals.activate(conn, gid)
    hid = goals.add_habit(conn, gid, f"ZZ{tag}-HABITO", {"per": "day", "times": 1})
    goals.check_habit(conn, hid, person_id, DAYS[-1], True, f"ZZ{tag}-NOTA", hoy=TODAY)
    # BODY-TENDENCIAS-RACHA-GRAFICO-1: racha_piso is person-owned (its own person_id column, same
    # census treatment as turno_fc/recuperacion_actividad above) -- no marker needed, it only
    # stores a habit id, and this one is a DAILY habit so it never resolves to a floor or appears
    # in the picker (both require cadence per='week'); the census only checks export/delete-all
    # coverage.
    db.set_racha_piso(conn, person_id, hid)
    monday = fechas.lunes_de(TODAY - timedelta(7))
    goals.weekly_check(conn, gid, person_id, monday.isoformat())
    enlaces.enlazar(conn, gid, "lugares", ENLACE_REF[tag])

    gid_proposed = goals.propose(conn, person_id, f"ZZ{tag}-META-PROPUESTA", DAYS[0], kind="milestone",
                                 deadline="2027-01-01")
    gid_archived = goals.propose(conn, person_id, f"ZZ{tag}-META-ARCHIVADA", DAYS[0], kind="milestone",
                                 deadline="2027-01-01")
    goals.activate(conn, gid_archived)
    goals.pause(conn, gid_archived)

    conn.execute(
        "INSERT INTO plan (person_id, goal_id, day, title, status) VALUES (?, ?, ?, ?, 'proposed')",
        (person_id, gid, DAYS[-1], f"ZZ{tag}-PLAN"),
    )

    # BODY-PLAN-ESQUEMA-1-R (ORCH-CARLOS-DELEGATES-TIER-1-1): the plan's own parts, one row each,
    # under gid_proposed as the horizon (a milestone goal from this fixture's own goals, never a
    # second container of its own) -- so the table census below covers all four and a future
    # reader's leak sweep has real cross-person rows to find. BODY-PLAN-PANTALLA-1 gave goal detail
    # a plan section that reads horizonte_regla.texto, horizonte_semana.titulo,
    # horizonte_meta_semanal.nota and horizonte_checkpoint.titulo for its own viewer; their markers
    # (REGLA, SEMANA, META-SEMANAL, CHECKPOINT) are now promoted into _markers_of's active list
    # below (BODY-PLAN-PANTALLA-1-R, closing the BODY-PLAN-PANTALLA-FUGA-1 follow-up). The
    # checkpoint's own criterios DOES need the real shape (horizonte.checkpoints, not this fixture,
    # owns it) now that something reads it: a bare string crashed that read with a TypeError, where
    # a plain criterion dict does not.
    horizonte_week = fechas.lunes_de(TODAY).isoformat()
    db.crear_regla_horizonte(conn, person_id, gid_proposed, "siempre", None, f"ZZ{tag}-REGLA")
    db.crear_semana_horizonte(conn, person_id, gid_proposed, horizonte_week, titulo=f"ZZ{tag}-SEMANA")
    db.crear_meta_semanal(conn, person_id, gid_proposed, horizonte_week, "resting_hr", "al_menos",
                           50.0, nota=f"ZZ{tag}-META-SEMANAL")
    db.crear_checkpoint_horizonte(
        conn, person_id, gid_proposed, DAYS[-1], f"ZZ{tag}-CHECKPOINT",
        [{"medida": "resting_hr", "sentido": "al_menos", "valor": 50.0, "ventana": "semana"}])
    # BODY-PLAN-FASES-2 ruling 1: horizonte_fase joins the four siblings above, same reasoning --
    # its own titulo marker (FASE) is promoted into _markers_of's active list below (goal detail's
    # plan section shows every phase's own titulo).
    db.crear_fase_horizonte(conn, person_id, gid_proposed, f"ZZ{tag}-FASE", horizonte_week,
                             (date.fromisoformat(horizonte_week) + timedelta(6)).isoformat())
    # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1: horizonte_meta_musculo joins the five siblings above,
    # same reasoning -- it carries no free-text column (just a region key and a number), so there is
    # no marker to promote into _markers_of below.
    db.escribir_meta_musculo(conn, person_id, gid_proposed, "pecho", 10.0)

    # Wave 9 (BODY-EXPERIMENTOS-ESQUEMA-1): experimento, experimento_registro and moment are all
    # directly person-keyed (each carries its own person_id column), so they are seeded here like
    # every other such table -- no household needed, nothing "reached through" another id.
    # BODY-EXPERIMENTOS-PANTALLA-1 gave this one a screen (Metas' section and /experiments/{id}):
    # its titulo and its one registro's nota now render there, so both move into _markers_of's
    # active marker list below. moment stays excluded -- no screen, API or assistant tool reads it.
    eid = db.crear_experimento(
        conn, person_id, f"ZZ{tag}-EXPERIMENTO", ["resting_hr"], {"tipo": "dia"},
        {"turno_en": None, "turno_fuera": None, "excluir_tras_noche": False},
    )
    mid = db.crear_momento(conn, person_id, f"{DAYS[-1]}T07:00:00-05:00", "manual", f"ZZ{tag}-MOMENTO")
    db.registrar_dia_experimento(conn, eid, person_id, DAYS[-1], True, f"ZZ{tag}-REGISTRO", mid)

    # BODY-PROTEINA-1: ingesta is person-keyed and, through leer_dia, has its FIRST reader this
    # slice -- so, unlike moment (no reader yet), its marker belongs in the tool sweep below, not in
    # the route-only active list (no screen renders it yet).
    db.registrar_ingesta(conn, person_id, DAYS[-1], "protein_g", 30.0, False, f"ZZ{tag}-INGESTA")

    # BODY-NUTRIENTE-OBJETIVO-1: nutrient_target is person-owned (its own person_id column, same
    # census treatment as turno_fc/recuperacion_actividad above) -- no marker needed, it carries no
    # free-text field (metric_key/kind/sentido are fixed vocabularies, amount a plain number), so the
    # census only checks export/delete-all coverage.
    db.set_nutrient_target(conn, person_id, "caffeine_mg", DAYS[0], "absolute",
                            200.0 if tag == "A" else 300.0, "como_maximo")

    # BODY-HISTORIA-VIDA-1: practica is person-owned (its own person_id column, same census
    # treatment as turno_fc/recuperacion_actividad above). BODY-HISTORIA-VIDA-2 gave it its first
    # readers -- /history's "Tus prácticas" section, /history/practica/{practica_id} and the
    # leer_practicas tool all render `titulo` -- so its marker moved into _markers_of's active
    # list below (BODY-HISTORIA-VIDA-2-R2 ruling 4).
    practica_id = practicas.crear(conn, person_id, f"ZZ{tag}-PRACTICA", "actividad", {"tipos": ["running"]})

    # BODY-COMIDA-1: comida is person-keyed and has its FIRST reader this slice -- Día's own
    # "Comidas" section (body/rutas/hoy.py's _comidas_dia_ctx) renders its descripcion directly, so
    # its marker belongs in _markers_of's active list below, not the tool-only list ingesta used
    # when it had no screen yet.
    db.crear_comida(conn, person_id, DAYS[-1], [{"metric_key": "kcal", "amount": 500.0, "estimado": True}],
                     descripcion=f"ZZ{tag}-COMIDA")

    # BODY-COMIDA-PRODUCTO-1: producto is person-keyed (ruling 1 CORRECTED) and has the picker
    # (/comida/productos) as its FIRST reader, which renders the product's own name -- its marker
    # belongs in _markers_of's active list below, the same treatment comida's descripcion got.
    productos_mod.crear_producto_manual(conn, person_id, f"ZZ{tag}-PRODUCTO")

    # BODY-HOGAR-ESCRIBE-1-W: momento_comida is person-owned (its own person_id column, same census
    # treatment as turno_fc/recuperacion_actividad above) -- no marker needed, the census only
    # checks export/delete-all coverage, and its columns carry no free text.
    conn.execute(
        "INSERT INTO momento_comida (person_id, clave, desde_hora, hasta_hora, esperado, orden) "
        "VALUES (?, 'desayuno', 5, 11, 1, 1)", (person_id,),
    )

    # BODY-PERIODO-1: period is person-keyed and, through leer_dia's new `periodos` list, has its
    # FIRST reader this slice -- same treatment as ingesta above, not the route-only active list
    # (the screens that will show it are a separate, later slice).
    db.crear_periodo(conn, person_id, "malestar", DAYS[-1], DAYS[-1], f"ZZ{tag}-PERIODO")

    # BODY-CHECKIN-1: checkin is person-keyed and has Día's own "Cómo te sentiste" section
    # (ruling 5) as its FIRST reader -- the note's marker belongs in _markers_of's active list,
    # like COMIDA's descripcion above. Unlike comida, the note must NEVER reach a read tool
    # (ruling 4, the strictest privacy level) -- checked directly, as an ABSENCE, in
    # _sweep_tools_as below, never through the generic foreign-marker loop (which only checks
    # OTHER people's markers, never the viewer's own).
    db.crear_checkin(conn, person_id, DAYS[-1], "despertar", mood=4, energy=3, stress_felt=2,
                      nota=f"ZZ{tag}-CHECKIN-NOTA")

    agente_ajustes.set_nivel_datos(conn, person_id, "completo")
    privacidad.record_consent(conn, person_id)

    conv_id = agente_conversacion.crear(conn, person_id, titulo=f"ZZ{tag}-CONVERSACION")
    # BODY-AGENTE-ADJUNTOS-1: the same message also carries an attached image, so this fixture
    # exercises /asistente/adjunto/{mensaje_id}/{n}'s own ownership check alongside everything else
    # this conversation already covers.
    agente_conversacion.agregar_mensaje(conn, conv_id, person_id, "usuario",
                                        [{"tipo": "texto", "texto": f"ZZ{tag}-MENSAJE"},
                                         {"tipo": "imagen", "media_type": "image/png", "datos_b64": _TINY_PNG_B64}])
    adjunto_mensaje_id = conn.execute(
        "SELECT id FROM mensaje_agente WHERE conversacion_id = ? ORDER BY id DESC LIMIT 1", (conv_id,)
    ).fetchone()["id"]
    propuesta = agente_propuestas.crear(conn, person_id, conv_id, "proponer_idioma", {"lang": "en"},
                                        antes={"lang": "es"})

    # BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1: escritura_externa is person-owned (its own person_id
    # column, same census treatment as momento_comida above) -- no marker needed, the census only
    # checks export/delete-all coverage; ref/herramienta are the writer's own opaque key and a tool
    # name, never free text about the person.
    db.registrar_escritura_externa(conn, person_id, "hogar", f"zz-{tag.lower()}-ref", "registrar_comida",
                                    propuesta["id"])

    device_key = dispositivo.crear(conn, person_id, f"ZZ{tag}-DISPOSITIVO",
                                    {"turnos:subir", "vida:leer", "hogar:leer"})
    device_key_mcp = dispositivo.crear(conn, person_id, f"ZZ{tag}-DISPOSITIVO-MCP", {"asistente:mcp"})
    device_key_hogar_escribir = dispositivo.crear(conn, person_id, f"ZZ{tag}-DISPOSITIVO-HOGAR-ESCRIBIR",
                                                   {"hogar:escribir"})
    garmin_cuenta.guardar(conn, person_id, f"FAKE-TEST-TOKEN-ZZ{tag}-NOT-REAL")
    # BODY-DESPENSA-LLAVE-1: despensa_llave is person-owned (its own person_id column, same census
    # treatment as garmin_cuenta above) -- no marker needed, the census only checks export/
    # delete-all coverage, and estado/guardada_en carry nothing a screen or export could leak
    # between A and B beyond the generic row-count check (the key itself is never exported).
    despensa_llave.guardar(conn, person_id, f"llave-de-prueba-zz{tag.lower()}-not-real")
    # BODY-DESPENSA-TUMBA-1: despensa_tumba is person-owned (its own person_id column, same census
    # treatment as despensa_llave above) -- no marker needed, the census only checks export/
    # delete-all coverage, and origen_id/dia carry nothing about what was eaten.
    conn.execute(
        "INSERT INTO despensa_tumba (person_id, origen_id, dia, creada_en) VALUES (?, ?, ?, ?)",
        (person_id, f"zz-tumba-{tag.lower()}-not-real", DAYS[-1], f"{DAYS[-1]}T12:00:00+00:00"),
    )
    cuenta.create_session(conn, person_id, f"sid-zz{tag.lower()}")
    # BODY-MCP-HTTP-1: /mcp authenticates through Cuenta introspection, never body/dispositivo.py --
    # cuenta_sub links this person to the fake assistant key _fake_introspect (below) answers for.
    conn.execute("UPDATE person SET cuenta_sub = ? WHERE id = ?", (f"sub-zz{tag.lower()}", person_id))

    now = f"{DAYS[-1]}T12:00:00+00:00"
    conn.execute(
        "INSERT INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
        "VALUES (?, ?, 'user_summary', 'garmin', ?, '{}')",
        (person_id, DAYS[-1], now),
    )
    conn.execute(
        "INSERT INTO uso_agente (person_id, creado_en, proveedor, modelo, entrada, salida, rondas, "
        "es_pregunta, superficie) VALUES (?, ?, 'demo', 'demo', 10, 10, 1, 1, 'asistente')",
        (person_id, now),
    )
    conn.execute(
        "INSERT INTO tope_agente (person_id, diario_micro_usd, conteo_diario) VALUES (?, 100000, 50)",
        (person_id,),
    )
    # BODY-MCP-LOCAL-1: uso_herramienta_externa is person-owned (its own person_id column, same
    # census treatment as uso_agente above) -- no marker needed, the census only checks export/
    # delete-all coverage, and its own columns (tool name, UTC time, caller id) carry nothing a
    # screen or export could leak between A and B beyond the generic row-count check.
    db.registrar_uso_herramienta_externa(conn, person_id, "leer_hoy", "mcp-local")
    # BODY-HISTORIA-VIDA-LUGARES-1: viaje_lugares/lugares_sync are both person-owned (their own
    # person_id column, same census treatment as uso_herramienta_externa above) -- no marker
    # needed, the census only checks export/delete-all coverage; ref is Lugares' own opaque trip
    # id, never a place name.
    conn.execute(
        "INSERT INTO viaje_lugares (person_id, ref, starts_at, ends_at, fetched_at) VALUES "
        "(?, ?, ?, ?, ?)",
        (person_id, f"zz-{tag.lower()}-viaje", DAYS[-3], DAYS[-1], f"{DAYS[-1]}T07:30:00+00:00"),
    )
    conn.execute(
        "INSERT INTO lugares_sync (person_id, intento_at, ok_at, motivo) VALUES (?, ?, ?, NULL)",
        (person_id, f"{DAYS[-1]}T07:30:00+00:00", f"{DAYS[-1]}T07:30:00+00:00"),
    )
    # BODY-MINUTO-ANALISIS-6-ALTITUD (ORCH-CARLOS-DELEGATES-TIER-1-1): altitud_estancia is
    # person-owned (its own person_id column, same census treatment as viaje_lugares above) -- no
    # marker needed, the census only checks export/delete-all coverage, and its columns (an
    # altitude, two dates) carry nothing a screen or export could leak between A and B beyond the
    # generic row-count check.
    db.crear_altitud_estancia(conn, person_id, True, DAYS[0], 800 + person_id, "manual")
    conn.commit()

    return {
        "gid": gid, "hid": hid, "gid_proposed": gid_proposed, "gid_archived": gid_archived,
        "conv_id": conv_id, "adjunto_mensaje_id": adjunto_mensaje_id, "batch_id": batch_id, "device_id": conn.execute(
            "SELECT id FROM dispositivo WHERE person_id = ?", (person_id,)).fetchone()["id"],
        "device_key": device_key, "device_key_mcp": device_key_mcp,
        "device_key_hogar_escribir": device_key_hogar_escribir, "propuesta_id": propuesta["id"], "eid": eid,
        "act_id": act_id, "llave_asistente": f"zzllave-{tag.lower()}", "practica_id": practica_id,
    }


def _markers_of(tag: str) -> list[str]:
    """Every TEXT marker this person's seed planted that some screen, API or export can actually
    show -- searched for literally, in every sweep response. shift_batch_item's own `code` column
    (seeded as ZZ<tag>-LOTE, for the table census below) is deliberately NOT in this list: no
    screen, API or export reads that column today (turnos.py's preview/shifts.html show only
    counts and kept-days; privacidad.export_person's shift_batches is a plain `SELECT * FROM
    shift_batch`, never joined to its items) -- a marker that renders nowhere would make the
    "appears for its own owner" half of this guard vacuous, not a real check. Wave 9's own
    ZZ<tag>-MOMENTO is excluded for the same reason: no screen, API or assistant tool renders
    `moment`'s own stored TEXT. BODY-NOCHE-INUSUAL-1 gave `moment` its first ROUTE reader (the
    dismiss POST, checked separately below), but that one only checks/writes a fixed `kind` and
    `ts_local`, never a stored marker, so the exclusion still holds. ZZ<tag>-EXPERIMENTO (the
    experiment's own titulo) and ZZ<tag>-REGISTRO (its one registro's nota) moved INTO this active
    list with BODY-EXPERIMENTOS-PANTALLA-1, which gave `experimento`/`experimento_registro` their
    first reader -- Metas' section and /experiments/{id} render both. REGLA (horizonte_regla.texto),
    SEMANA (horizonte_semana.titulo), META-SEMANAL (horizonte_meta_semanal.nota) and CHECKPOINT
    (horizonte_checkpoint.titulo) move in with BODY-PLAN-PANTALLA-1-R, which gave goal detail's own
    plan section its first reader for all four (closing BODY-PLAN-PANTALLA-FUGA-1). FASE
    (horizonte_fase.titulo) joins them with BODY-PLAN-FASES-2, which gave the plan screen its own
    phases block (ruling 4) -- every phase's own titulo renders there."""
    return [f"ZZ{tag}-{suffix}" for suffix in
            ("ACTIVIDAD", "SERIE", "TURNO", "META-PRIVADA", "HABITO", "NOTA", "META-PROPUESTA",
             "META-ARCHIVADA", "PLAN", "CONVERSACION", "MENSAJE", "DISPOSITIVO", "DISPOSITIVO-MCP",
             "EXPERIMENTO", "REGISTRO", "COMIDA", "CHECKIN-NOTA", "REGLA", "SEMANA", "META-SEMANAL",
             "CHECKPOINT", "PRACTICA", "FASE", "PRODUCTO")] + [ENLACE_REF[tag]]


def _figures_of(tag: str) -> dict:
    return FIGS_A if tag == "A" else FIGS_B


# ---- every GET route this app has, from tests/_rutas.rutas_planas -- a new one that appears here
# and is not in EXPECTED_GET_PATHS fails _assert_route_set_unchanged below instead of silently
# going unswept.
EXPECTED_GET_PATHS = sorted([
    "/", "/admin/usage/daily",  # BODY-AGENTE-USO-ADMIN-1: bearer-guarded, outside identity entirely
    "/how/{day}", "/day/{day}", "/day/{day}/entreno/{source_id}", "/goals", "/goals/new",
    "/goals/{goal_id}",
    "/experiments/{experiment_id}",
    "/settings", "/ajustes/asistente", "/ajustes/dispositivos", "/api/vida/semana",
    "/api/asistente/mcp/herramientas", "/api/hogar/manana", "/api/hogar/serie", "/api/hogar/turnos",
    "/api/hogar/herramientas",
    "/healthz", "/ayuda", "/garmin", "/garmin/estado-vivo", "/history",
    "/history/practica/{practica_id}",  # BODY-HISTORIA-VIDA-2
    "/privacidad/consentimiento", "/privacidad", "/privacidad/exportar",
    "/sw.js", "/login", "/login/cuenta/start", "/login/cuenta/callback",
    "/trends", "/shifts", "/shifts/como", "/shifts/patron",
    "/asistente/conversacion/{conversacion_id}",
    "/asistente/adjunto/{mensaje_id}/{n}",  # BODY-AGENTE-ADJUNTOS-1
    "/asistente/conversaciones", "/asistente/conversaciones/{conversacion_id}", "/asistente/cuota",
    # BODY-ASISTENTE-ASPECTO-LOTES-1: Historial list/read and the monthly counter
    "/comida/productos", "/comida/productos/agregar",  # BODY-COMIDA-PRODUCTO-1 ruling 4
    "/cuerpo/musculo/{region}",  # BODY-MUSCULO-DETALLE-1: the figure's own tap-opened fragment
    "/entreno/calendario", "/entreno/calendario/dia/{day}",  # BODY-HISTORIA-ENTRENO-CALENDARIO-1
])

# Routes that need no identity-scoped id substitution and are safe to call plainly.
PLAIN_GET_ROUTES = [
    "/", "/goals", "/goals/new", "/settings", "/ajustes/asistente", "/ajustes/dispositivos",
    "/healthz", "/ayuda", "/garmin", "/garmin/estado-vivo", "/history",
    "/privacidad/consentimiento", "/privacidad", "/privacidad/exportar",
    "/sw.js", "/login", "/login/cuenta/start", "/login/cuenta/callback",
    "/trends", "/shifts", "/shifts/como", "/shifts/patron",
    "/comida/productos",
    "/entreno/calendario",
]

READ_TOOLS = ["leer_hoy", "leer_dia", "leer_como_calculo", "leer_tendencias", "leer_historia",
              "leer_metas", "leer_meta", "leer_practicas", "leer_turnos", "leer_costo_turnos",
              "leer_ajustes", "leer_tutoriales", "leer_intradia", "leer_noche", "comparar_noche",
              "buscar_noches", "comparar_entreno"]


class _BaseFugaTest(unittest.TestCase):
    """Shared setup: A and B, UNLINKED, each fully seeded (hosted mode on, so the device-key API
    and the dispositivos/garmin screens are reachable -- identity.current_person_id is overridden
    for every other route, so no real Cuenta session is needed for them)."""

    def setUp(self):
        self.conn = _reset_db(self)
        env = {cuenta.ISSUER_ENV: "https://fake-cuenta.test", cuenta.PUBLIC_URL_ENV: "http://127.0.0.1:8770",
               cuenta.CLIENT_SECRET_ENV: "s3cr3t-not-real", garmin_cuenta.KEY_ENV: os.urandom(32).hex()}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher_introspect = mock.patch.object(llave_asistente, "_post_introspect", _fake_introspect)
        patcher_introspect.start()
        self.addCleanup(patcher_introspect.stop)
        llave_asistente.reset_cache()
        self.addCleanup(llave_asistente.reset_cache)
        self.ids = {"A": _seed_person(self.conn, PERSON_A, "A"), "B": _seed_person(self.conn, PERSON_B, "B")}

    def _sweep_routes_as(self, viewer_tag: str, other_tag: str,
                         allowed_figs: frozenset = frozenset()) -> tuple[list[str], int]:
        """GET-sweeps every route in EXPECTED_GET_PATHS as `viewer_tag`; returns (texts, n_swept).
        Raises via assertions the moment a foreign marker or figure appears (unless that exact
        rendered figure string is in `allowed_figs` -- the one case this spec means to allow is a
        figure B deliberately shared, BODY-HOGAR-COMPARTIR-1), or an id-taking route fails to 404
        on the other person's id."""
        viewer_id = PERSON_A if viewer_tag == "A" else PERSON_B
        ids = self.ids[viewer_tag]
        other_ids = self.ids[other_tag]
        foreign_markers = _markers_of(other_tag)
        foreign_figs = [f for f in _figures_of(other_tag).values() if f not in allowed_figs]
        _as(viewer_id)
        texts = []
        n = 0
        for path in PLAIN_GET_ROUTES:
            r = client.get(path)
            n += 1
            # /login/cuenta/callback with no flujo cookie answers 400 (FlowRefused) -- it runs
            # ahead of any identity resolution (no Depends(current_person_id) at all), so it
            # carries no figure or marker of anyone and is included only for route coverage.
            self.assertIn(r.status_code, (200, 303, 400, 404), f"{viewer_tag} GET {path} -> {r.status_code}")
            if r.status_code == 200:
                texts.append(r.text)
        for day in (DAYS[-1], DAYS[-2]):
            r = client.get(f"/how/{day}")
            n += 1
            self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /how/{day}")
            texts.append(r.text)
            r = client.get(f"/day/{day}")
            n += 1
            self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /day/{day}")
            texts.append(r.text)
            r = client.get(f"/entreno/calendario/dia/{day}")
            n += 1
            self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /entreno/calendario/dia/{day}")
            texts.append(r.text)

        # BODY-MUSCULO-DETALLE-1: `region` is a fixed muscle key, not a person-owned id (every
        # person has the same 19 regions), so there is no "other person's region" to 404-check --
        # the same shape as /how/{day} and /day/{day} above. Requested here so the fragment's own
        # text is actually swept for the OTHER person's markers/figures below.
        r = client.get("/cuerpo/musculo/pecho")
        n += 1
        self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /cuerpo/musculo/pecho")
        texts.append(r.text)

        # BODY-ENTRENO-VISTA-SESION-1 ruling 1: own day/source_id renders; the other person's own
        # source_id, and a day this viewer has no activity under at all, both 404.
        r = client.get(f"/day/{DAYS[-1]}/entreno/{ids['act_id']}")
        n += 1
        self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /day/{{day}}/entreno/{{source_id}}")
        texts.append(r.text)
        r = client.get(f"/day/{DAYS[-1]}/entreno/{other_ids['act_id']}")
        n += 1
        self.assertEqual(r.status_code, 404,
                         f"{viewer_tag} GET .../entreno/<{other_tag}'s source_id> did not 404")
        r = client.get(f"/day/{DAYS[-2]}/entreno/{ids['act_id']}")
        n += 1
        self.assertEqual(r.status_code, 404,
                         f"{viewer_tag} GET .../entreno/<own source_id, wrong day> did not 404")

        for key in ("gid", "gid_proposed", "gid_archived"):
            r = client.get(f"/goals/{ids[key]}")
            n += 1
            self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /goals/{{{key}}}")
            texts.append(r.text)
        n += 1
        r = client.get(f"/goals/{other_ids['gid']}")
        self.assertEqual(r.status_code, 404, f"{viewer_tag} GET /goals/<{other_tag}'s id> did not 404")

        r = client.get(f"/experiments/{ids['eid']}")
        n += 1
        self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /experiments/{{eid}}")
        texts.append(r.text)
        n += 1
        r = client.get(f"/experiments/{other_ids['eid']}")
        self.assertEqual(r.status_code, 404, f"{viewer_tag} GET /experiments/<{other_tag}'s id> did not 404")

        # BODY-HISTORIA-VIDA-2-R2 ruling 4: own practica detail renders; the other person's own
        # practica id 404s, same shape as goals/experiments above.
        r = client.get(f"/history/practica/{ids['practica_id']}")
        n += 1
        self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /history/practica/{{practica_id}}")
        texts.append(r.text)
        n += 1
        r = client.get(f"/history/practica/{other_ids['practica_id']}")
        self.assertEqual(r.status_code, 404, f"{viewer_tag} GET /history/practica/<{other_tag}'s id> did not 404")

        r = client.get(f"/asistente/conversacion/{ids['conv_id']}")
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)
        r = client.get(f"/asistente/conversacion/{other_ids['conv_id']}")
        self.assertEqual(r.status_code, 404, f"{viewer_tag} GET /asistente/conversacion/<{other_tag}'s id> did not 404")

        # BODY-AGENTE-ADJUNTOS-1 ruling 3: own attached image serves; the other person's own
        # message id 404s, and so does a bad index on the viewer's own message -- never appended
        # to `texts`, since its body is raw image bytes, not text.
        r = client.get(f"/asistente/adjunto/{ids['adjunto_mensaje_id']}/0")
        n += 1
        self.assertEqual(r.status_code, 200, f"{viewer_tag} GET /asistente/adjunto/{{mensaje_id}}/0")
        self.assertEqual(r.headers.get("content-type"), "image/png")
        r = client.get(f"/asistente/adjunto/{other_ids['adjunto_mensaje_id']}/0")
        n += 1
        self.assertEqual(r.status_code, 404,
                         f"{viewer_tag} GET /asistente/adjunto/<{other_tag}'s mensaje_id>/0 did not 404")
        r = client.get(f"/asistente/adjunto/{ids['adjunto_mensaje_id']}/9")
        n += 1
        self.assertEqual(r.status_code, 404, f"{viewer_tag} GET /asistente/adjunto/<own mensaje_id>/9 did not 404")

        r = client.get("/api/vida/semana", headers={"Authorization": f"Bearer {ids['device_key']}"})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)

        # BODY-SERVICIO-HOGAR-1: Hogar's own device-key routes, swept the same way as vida above.
        r = client.get(f"/api/hogar/manana?dia={DAYS[-1]}",
                        headers={"Authorization": f"Bearer {ids['device_key']}"})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)
        r = client.get(f"/api/hogar/serie?metric_key=resting_hr&desde={DAYS[0]}&hasta={DAYS[-1]}",
                        headers={"Authorization": f"Bearer {ids['device_key']}"})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)

        # BODY-HOGAR-TURNOS-1: the new /turnos route, swept the same way as manana/serie above.
        r = client.get(f"/api/hogar/turnos?desde={DAYS[0]}&hasta={DAYS[-1]}",
                        headers={"Authorization": f"Bearer {ids['device_key']}"})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)

        # BODY-HOGAR-ESCRIBE-2: Hogar's own write-tool listing, swept the same way as manana/serie
        # above -- read-only (it never applies anything), so the sweep stays free of side effects.
        r = client.get("/api/hogar/herramientas",
                        headers={"Authorization": f"Bearer {ids['device_key_hogar_escribir']}"})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)

        # BODY-MCP-REMOTO-SERVIDOR-1: the two new device-key routes, swept the same way
        # /api/vida/semana is above.
        r = client.get("/api/asistente/mcp/herramientas",
                        headers={"Authorization": f"Bearer {ids['device_key_mcp']}"})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)
        r = client.post("/api/asistente/mcp/llamar",
                         headers={"Authorization": f"Bearer {ids['device_key_mcp']}"},
                         json={"nombre": "leer_metas", "argumentos": {}})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)

        # BODY-MCP-HTTP-1: the real MCP endpoint, authenticated by a Cuenta assistant key
        # (_fake_introspect, never a real network call) instead of a device key -- swept the same
        # way as the existing door just above.
        r = client.post("/mcp", headers={"Authorization": f"Bearer {ids['llave_asistente']}"},
                         json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "leer_metas", "arguments": {}}})
        n += 1
        self.assertEqual(r.status_code, 200)
        texts.append(r.text)

        for text in texts:
            for marker in foreign_markers:
                self.assertNotIn(marker, text, f"{viewer_tag} sweep leaked {other_tag}'s marker {marker!r}")
            for fig in foreign_figs:
                self.assertNotIn(fig, text, f"{viewer_tag} sweep leaked {other_tag}'s figure {fig!r}")
        return texts, n

    def _sweep_tools_as(self, viewer_tag: str, other_tag: str) -> int:
        viewer_id = PERSON_A if viewer_tag == "A" else PERSON_B
        ids = self.ids[viewer_tag]
        other_ids = self.ids[other_tag]
        foreign_markers = _markers_of(other_tag)
        n = 0
        for nombre in READ_TOOLS:
            if nombre == "leer_dia" or nombre == "leer_como_calculo":
                params = {"day": DAYS[-1]}
            elif nombre == "leer_meta":
                params = {"goal_id": ids["gid"]}
            elif nombre == "leer_intradia":
                params = {"fecha": DAYS[-1], "desde": "00:00", "hasta": "04:00"}
            elif nombre == "leer_noche" or nombre == "comparar_noche" or nombre == "comparar_entreno":
                params = {"fecha": DAYS[-1]}
            elif nombre == "buscar_noches":
                # BODY-MINUTO-ANALISIS-3: an explicit range over this fixture's own seeded days --
                # never the tool's own "last 365 days" default, which would drift against the
                # real wall clock instead of this fixture's fixed TODAY.
                params = {"desde": DAYS[0], "hasta": DAYS[-1]}
            else:
                params = {}
            out = agente_herramientas.ejecutar(self.conn, viewer_id, nombre, params, "completo")
            n += 1
            text = repr(out)
            for marker in foreign_markers:
                self.assertNotIn(marker, text, f"{viewer_tag} tool {nombre} leaked {other_tag}'s marker {marker!r}")
            # BODY-CHECKIN-1 ruling 4: the note is private by default -- never returned by ANY
            # read tool, not even to its own owner (unlike every other marker here, this is an
            # absence check on the VIEWER's own marker, not just the foreign one).
            self.assertNotIn(f"ZZ{viewer_tag}-CHECKIN-NOTA", text,
                              f"{viewer_tag} tool {nombre} returned their OWN checkin note (ruling 4: private)")
            if nombre == "leer_dia":
                # BODY-PROTEINA-1: leer_dia's new ingesta list -- checked directly (own marker
                # renders, the other person's never does) rather than through the active marker
                # list, since no screen reads it yet (see _seed_person's own comment).
                self.assertIn(f"ZZ{viewer_tag}-INGESTA", text,
                              f"{viewer_tag}'s own ingesta marker never rendered by leer_dia")
                self.assertNotIn(f"ZZ{other_tag}-INGESTA", text,
                                 f"{viewer_tag} tool leer_dia leaked {other_tag}'s ingesta marker")
                # BODY-PERIODO-1: same direct check for leer_dia's new `periodos` list.
                self.assertIn(f"ZZ{viewer_tag}-PERIODO", text,
                              f"{viewer_tag}'s own period marker never rendered by leer_dia")
                self.assertNotIn(f"ZZ{other_tag}-PERIODO", text,
                                 f"{viewer_tag} tool leer_dia leaked {other_tag}'s period marker")
                # BODY-MINUTO-ANALISIS-5-CONTEXTO: leer_dia's new `contexto` is this slice's FIRST
                # reader of `viaje_lugares.ref` -- same promotion as ingesta/periodo above. DAYS[-1]
                # sits inside this person's own seeded trip (DAYS[-3]..DAYS[-1]), so their own
                # lower-case ref must render and the other person's never does.
                own_ref = f"zz-{viewer_tag.lower()}-viaje"
                other_ref = f"zz-{other_tag.lower()}-viaje"
                self.assertIn(own_ref, text, f"{viewer_tag}'s own trip ref never rendered by leer_dia")
                self.assertNotIn(other_ref, text,
                                 f"{viewer_tag} tool leer_dia leaked {other_tag}'s trip ref")
            if nombre == "leer_noche" or nombre == "comparar_noche" or nombre == "buscar_noches":
                # BODY-MINUTO-ANALISIS-5-CONTEXTO / BODY-MINUTO-ANALISIS-2 / BODY-MINUTO-ANALISIS-3:
                # every one of these tools' own `contexto` covers the evening (DAYS[-2]) and the
                # wake day (DAYS[-1]), both inside this person's own seeded trip -- same ref check
                # as leer_dia above.
                own_ref = f"zz-{viewer_tag.lower()}-viaje"
                other_ref = f"zz-{other_tag.lower()}-viaje"
                self.assertIn(own_ref, text, f"{viewer_tag}'s own trip ref never rendered by {nombre}")
                self.assertNotIn(other_ref, text,
                                 f"{viewer_tag} tool {nombre} leaked {other_tag}'s trip ref")
        out_own_meta = agente_herramientas.ejecutar(self.conn, viewer_id, "leer_meta", {"goal_id": ids["gid"]},
                                                    "completo")
        self.assertTrue(out_own_meta["encontrada"])
        out_foreign_meta = agente_herramientas.ejecutar(self.conn, viewer_id, "leer_meta",
                                                         {"goal_id": other_ids["gid"]}, "completo")
        self.assertFalse(out_foreign_meta["encontrada"])

        # BODY-HISTORIA-VIDA-2-R2 ruling 4: leer_practicas with a real practica_id, same
        # own-found/foreign-refused shape as leer_meta just above.
        out_own_practica = agente_herramientas.ejecutar(self.conn, viewer_id, "leer_practicas",
                                                         {"practica_id": ids["practica_id"]}, "completo")
        self.assertTrue(out_own_practica["encontrada"])
        out_foreign_practica = agente_herramientas.ejecutar(self.conn, viewer_id, "leer_practicas",
                                                             {"practica_id": other_ids["practica_id"]}, "completo")
        self.assertFalse(out_foreign_practica["encontrada"])
        return n


class UnlinkedSweepTest(_BaseFugaTest):
    """BODY and B are NOT in a household: every GET route, device-key API and read tool, both ways
    -- not one marker of the other may ever appear."""

    def test_sweep_as_a_then_as_b_no_leak_either_way(self):
        texts_a, n_routes_a = self._sweep_routes_as("A", "B")
        n_tools_a = self._sweep_tools_as("A", "B")
        texts_b, n_routes_b = self._sweep_routes_as("B", "A")
        n_tools_b = self._sweep_tools_as("B", "A")

        # Non-vacuous: the sweep actually visited something, and each marker IS rendered somewhere
        # when its own owner looks -- a marker never shown anywhere would prove nothing either way.
        total = n_routes_a + n_tools_a + n_routes_b + n_tools_b
        self.assertGreater(total, 25, "sweep covered too few routes/tools to be a real guard")
        all_text_a = "\n".join(texts_a)
        all_text_b = "\n".join(texts_b)
        for marker in _markers_of("A"):
            self.assertIn(marker, all_text_a, f"A's own marker {marker!r} never rendered anywhere -- fix or drop it")
        for marker in _markers_of("B"):
            self.assertIn(marker, all_text_b, f"B's own marker {marker!r} never rendered anywhere -- fix or drop it")
        for fig in _figures_of("A").values():
            self.assertIn(fig, all_text_a, f"A's own figure {fig!r} never rendered anywhere -- fix or drop it")
        for fig in _figures_of("B").values():
            self.assertIn(fig, all_text_b, f"B's own figure {fig!r} never rendered anywhere -- fix or drop it")


class DeviceAndPropuestaCrossIdTest(_BaseFugaTest):
    """Two NEW resource types this spec's seed introduces (device keys, assistant proposals): the
    id-taking POST actions on them 404 on the other person's id too, same as goals/habits already
    do (BODY-PERSON-SCOPE-1)."""

    def test_device_revoke_404s_on_the_other_persons_device(self):
        _as(PERSON_A)
        r = client.post(f"/ajustes/dispositivos/{self.ids['B']['device_id']}/revocar")
        # The route itself answers 303 either way (revocar() is a silent no-op on a foreign id --
        # dispositivo.revocar's own WHERE person_id = ? already refuses the row); the row itself is
        # the proof, not the status code.
        self.assertEqual(r.status_code, 303)
        row = self.conn.execute("SELECT revocado_en FROM dispositivo WHERE id = ?",
                                (self.ids["B"]["device_id"],)).fetchone()
        self.assertIsNone(row["revocado_en"], "A's revoke call touched B's device key")

    def test_propuesta_actions_404_on_the_other_persons_propuesta(self):
        _as(PERSON_A)
        for accion in ("aplicar", "descartar", "deshacer"):
            r = client.post(f"/asistente/propuestas/{self.ids['B']['propuesta_id']}/{accion}")
            self.assertEqual(r.status_code, 404, f"A POST .../{accion} on B's propuesta did not 404")
        row = self.conn.execute("SELECT estado FROM propuesta_agente WHERE id = ?",
                                (self.ids["B"]["propuesta_id"],)).fetchone()
        self.assertEqual(row["estado"], "propuesta", "A's action calls touched B's propuesta")

    def test_mcp_aplicar_propuesta_refuses_the_other_persons_id_too(self):
        """BODY-MCP-APLICAR-1: body/mcp.py's own `aplicar_propuesta` tool is the local MCP
        server's equivalent of the web route above -- A, with the setting ON, naming B's own
        propuesta_id, is refused the same way, and B's row is untouched."""
        from body import mcp

        db.set_aplicar_mcp(self.conn, PERSON_A, True)
        self.conn.commit()
        sesion = mcp._Sesion(self.conn, PERSON_A)
        with self.assertRaises(agente_herramientas.ToolError):
            mcp._aplicar_propuesta_mcp(sesion, {"propuesta_id": self.ids["B"]["propuesta_id"]})
        row = self.conn.execute("SELECT estado FROM propuesta_agente WHERE id = ?",
                                (self.ids["B"]["propuesta_id"],)).fetchone()
        self.assertEqual(row["estado"], "propuesta", "A's mcp apply call touched B's propuesta")


class NocheInusualDismissCrossPersonTest(_BaseFugaTest):
    """BODY-NOCHE-INUSUAL-1 ruling 5: the dismiss POST (`/day/{day}/noche-inusual/visto`) takes no
    id at all -- it only ever writes the SIGNED-IN person's own `moment` row -- so A dismissing a
    calendar night can never mark B's own same-dated night as seen, and vice versa."""

    def test_a_dismissing_a_night_leaves_b_unaffected(self):
        day = DAYS[-1]
        _as(PERSON_A)
        r = client.post(f"/day/{day}/noche-inusual/visto")
        self.assertEqual(r.status_code, 303)
        self.assertTrue(noche_inusual.vista(self.conn, PERSON_A, day), "A's own dismissal was not recorded")
        self.assertFalse(noche_inusual.vista(self.conn, PERSON_B, day), "A's dismissal leaked onto B's own night")

    def test_b_dismissing_the_same_calendar_day_leaves_a_unaffected(self):
        day = DAYS[-1]
        _as(PERSON_A)
        client.post(f"/day/{day}/noche-inusual/visto")
        _as(PERSON_B)
        r = client.post(f"/day/{day}/noche-inusual/visto")
        self.assertEqual(r.status_code, 303)
        self.assertTrue(noche_inusual.vista(self.conn, PERSON_B, day), "B's own dismissal was not recorded")
        self.assertTrue(noche_inusual.vista(self.conn, PERSON_A, day), "A's earlier dismissal was undone by B's")


class LinkedSharingSweepTest(_BaseFugaTest):
    """A and B linked into one household; B shares exactly resting_hr, and a milestone goal is
    created shared (BODY-HOGAR-MIEMBRO-1 / BODY-HOGAR-COMPARTIR-1). The shared items may now appear
    on A's pages in their allowed places; every OTHER marker of B's -- private goal, habit,
    activity, device, conversation, the OTHER five figures -- must still never appear anywhere."""

    def setUp(self):
        super().setUp()
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, 'h-fuga', "
            "'2026-01-01T00:00:00+00:00')", (PERSON_A,))
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, 'h-fuga', "
            "'2026-01-01T00:00:00+00:00')", (PERSON_B,))
        self.conn.commit()
        compartir.compartir(self.conn, PERSON_B, "resting_hr")
        hh = household.household_of(self.conn, PERSON_A)
        gid_shared = goals.propose(self.conn, PERSON_B, "ZZB-META-COMPARTIDA", DAYS[0], kind="milestone",
                                   deadline="2027-06-01", hogar_id=hh.id, visibility="household")
        goals.activate(self.conn, gid_shared)
        self.conn.commit()
        self.gid_shared = gid_shared

    def test_shared_figure_and_goal_appear_unshared_markers_still_hidden(self):
        with mock.patch("body.rutas.comun._today_local", return_value=TODAY):
            _as(PERSON_A)
            r_home = client.get("/")
            self.assertEqual(r_home.status_code, 200)
            r_goals = client.get("/goals")
            self.assertEqual(r_goals.status_code, 200)
            r_goal_shared = client.get(f"/goals/{self.gid_shared}")
            self.assertEqual(r_goal_shared.status_code, 200)

        # ALLOWED: B's shared figure and B's shared milestone goal title show on A's pages. The
        # rendered resting_hr figure is computed locally here, not through _FIGURE_KEYS/FIGS_B --
        # this is a presence (assertIn) check on one page's own content, not an absence check
        # across a whole sweep, so the short-number collision risk that keeps resting_hr out of
        # the broad guard (see _FIGURE_KEYS's comment) does not apply to it.
        self.assertIn(_fig_text("resting_hr", METRICS_B["resting_hr"]), r_home.text)
        self.assertIn("ZZB-META-COMPARTIDA", r_goals.text)
        self.assertIn("ZZB-META-COMPARTIDA", r_goal_shared.text)

        # STILL FORBIDDEN: every other marker/figure B owns, private or not shared. FIGS_B/
        # _markers_of carry no overlap with the shared goal or the shared figure, so this needs no
        # allow-list.
        texts, n_routes = self._sweep_routes_as("A", "B")
        self.assertGreater(n_routes, 25)
        combined = r_home.text + r_goals.text + r_goal_shared.text + "\n".join(texts)
        for marker in _markers_of("B"):
            self.assertNotIn(marker, combined, f"linked sweep leaked B's unshared marker {marker!r}")
        for key, fig in FIGS_B.items():
            if key == "resting_hr":
                continue
            self.assertNotIn(fig, combined, f"linked sweep leaked B's unshared figure {fig!r} ({key})")

    def test_b_sees_nothing_of_a_since_a_shared_nothing(self):
        texts, n_routes = self._sweep_routes_as("B", "A")
        self.assertGreater(n_routes, 10)
        combined = "\n".join(texts)
        for marker in _markers_of("A"):
            self.assertNotIn(marker, combined, f"B's sweep leaked A's marker {marker!r} though A shared nothing")
        for fig in FIGS_A.values():
            self.assertNotIn(fig, combined, f"B's sweep leaked A's figure {fig!r} though A shared nothing")


class VidaExportNoLeakTest(_BaseFugaTest):
    """vida_export's week section -- the hosted route (A's own device key) and the module function
    directly -- carries no marker or figure of the other person, unlinked or linked."""

    def _check_both_states(self, viewer_tag: str, other_tag: str):
        viewer_id = PERSON_A if viewer_tag == "A" else PERSON_B
        ids = self.ids[viewer_tag]
        monday = vida_export.current_week_monday(hoy=TODAY)
        data = vida_export.week_section(self.conn, monday, viewer_id)
        text = repr(data)
        _as(viewer_id)
        r = client.get("/api/vida/semana", headers={"Authorization": f"Bearer {ids['device_key']}"})
        self.assertEqual(r.status_code, 200)
        text += r.text
        for marker in _markers_of(other_tag):
            self.assertNotIn(marker, text, f"vida_export leaked {other_tag}'s marker {marker!r} to {viewer_tag}")
        for fig in _figures_of(other_tag).values():
            self.assertNotIn(fig, text, f"vida_export leaked {other_tag}'s figure {fig!r} to {viewer_tag}")

    def test_unlinked(self):
        self._check_both_states("A", "B")
        self._check_both_states("B", "A")

    def test_linked_and_shared(self):
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, 'h-fuga', "
            "'2026-01-01T00:00:00+00:00')", (PERSON_A,))
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, 'h-fuga', "
            "'2026-01-01T00:00:00+00:00')", (PERSON_B,))
        self.conn.commit()
        compartir.compartir(self.conn, PERSON_B, "resting_hr")
        self._check_both_states("A", "B")
        self._check_both_states("B", "A")

    def test_bs_sueno_correction_never_marks_as_week_corrected(self):
        """BODY-DESPERTAR-REAL-6C ruling 1: db.series_origen is person-scoped like every other
        reader -- B's own 'sueno' correction (on top of _seed_person's shared 'levantado' one)
        never reaches A's week_section as a corrected kind or a corrected value."""
        monday = vida_export.current_week_monday(hoy=TODAY)
        db.guardar_despertar_correccion(self.conn, PERSON_B, DAYS[-1], "sueno", "09:00",
                                         "despertar-real-v2", "persona")
        data_a = vida_export.week_section(self.conn, monday, PERSON_A)
        by_key_a = {m["key"]: m for m in data_a["metrics"]}
        self.assertEqual(by_key_a["body.sleep_minutes"]["kind"], "measured")

        data_b = vida_export.week_section(self.conn, monday, PERSON_B)
        by_key_b = {m["key"]: m for m in data_b["metrics"]}
        self.assertEqual(by_key_b["body.sleep_minutes"]["kind"], "corrected")


class TableCensusTest(_BaseFugaTest):
    """Every person-owned table either got a seeded row in _seed_person, or is accounted for here
    with why (compartir.compartir refuses with no active household, and household_of/hogar_miembro
    is the same story, so both are seeded only in the linked-state tests above)."""

    def test_every_person_table_is_seeded_or_explained(self):
        all_person_tables = privacidad.person_tables(self.conn)
        self.assertEqual(
            all_person_tables,
            privacidad.FULLY_HANDLED_TABLES | privacidad.PARTIAL_EXPORT_TABLES | privacidad.NEVER_EXPORTED_TABLES,
            "a table with a person_id column exists that body/privacidad.py does not account for -- "
            "this guard's own table census is stale",
        )
        seeded_in_unlinked_setup = (
            privacidad.FULLY_HANDLED_TABLES | privacidad.PARTIAL_EXPORT_TABLES | privacidad.NEVER_EXPORTED_TABLES
            | _REACHED_THROUGH_TABLES
        ) - _HOUSEHOLD_ONLY_TABLES
        for table in sorted(seeded_in_unlinked_setup):
            count = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            self.assertGreater(count, 0, f"{table} has a person_id column but setUp seeded no row in it")
        # hogar_miembro / figura_compartida: empty here (no household yet), seeded by
        # LinkedSharingSweepTest / VidaExportNoLeakTest.test_linked_and_shared instead.
        for table in sorted(_HOUSEHOLD_ONLY_TABLES):
            count = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            self.assertEqual(count, 0, f"{table} unexpectedly has rows before any household link")


class McpInitializeCarriesNoPersonTest(_BaseFugaTest):
    """BODY-MCP-INICIO-SIN-LLAVE-1 ruling 2's own census, proven here: the unauthenticated
    `initialize` (no call to Cuenta at all, ruling 1) answers server name, version, protocol
    version and capabilities only -- whichever key's Bearer header rides along (A's, B's, or one
    Cuenta would refuse outright), the response never carries a name or language marker belonging
    to anyone."""

    def test_initialize_carries_no_marker_of_either_person(self):
        for key in (self.ids["A"]["llave_asistente"], self.ids["B"]["llave_asistente"], "never-granted"):
            r = client.post("/mcp", headers={"Authorization": f"Bearer {key}"},
                             json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertEqual(r.status_code, 200, f"initialize with key {key!r}")
            for marker in _markers_of("A") + _markers_of("B"):
                self.assertNotIn(marker, r.text, f"initialize with key {key!r} leaked marker {marker!r}")
            resultado = r.json()["result"]
            self.assertNotIn("instructions", resultado)
            self.assertNotIn("title", resultado["serverInfo"])

    def test_initialize_is_identical_regardless_of_key_or_language(self):
        db.set_language(self.conn, "en", PERSON_B)
        self.conn.commit()
        r_a = client.post("/mcp", headers={"Authorization": f"Bearer {self.ids['A']['llave_asistente']}"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        r_b = client.post("/mcp", headers={"Authorization": f"Bearer {self.ids['B']['llave_asistente']}"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(r_a.json(), r_b.json())


class RouteSetUnchangedTest(unittest.TestCase):
    """If a new GET route is added to body/rutas/*.py and not to EXPECTED_GET_PATHS above, this
    fails loudly instead of the sweep silently covering 25 of 26 routes forever."""

    def test_discovered_get_routes_match_the_hand_list(self):
        discovered = sorted({
            r.path for r in rutas_planas(web.app.routes)
            if hasattr(r, "methods") and r.methods and "GET" in r.methods
        })
        self.assertEqual(discovered, EXPECTED_GET_PATHS)


class DespertarRealFugaTest(unittest.TestCase):
    """BODY-DESPERTAR-REAL-3: body/despertar_real.py is a pure module with no assistant tool yet
    (no screen, no tool, no schema -- this slice's own surface), so it is swept here directly
    rather than through READ_TOOLS above. Person A gets a rich, confidently-classified morning;
    person B, on the SAME day, gets a sleep session and nothing else. If `estimar` ever read
    across person_id, B's own result would pick up A's data and show A's rise -- it must not."""

    def test_person_b_never_sees_person_as_rise(self):
        from tests.test_despertar_real import BASE_FC, BASE_MUESTRAS, DAY, END_LOCAL, START_LOCAL, _guardar_fc, _sesion
        from body import despertar_real

        conn = _reset_db(self)
        _sesion(conn, PERSON_A, DAY, START_LOCAL, END_LOCAL)
        _guardar_fc(conn, PERSON_A, DAY, BASE_MUESTRAS
                    + [((datetime.fromisoformat(f"{DAY}T05:00:00") + timedelta(minutes=2 * i)).isoformat(),
                        BASE_FC + 20.0) for i in range(120)])
        _sesion(conn, PERSON_B, DAY, START_LOCAL, END_LOCAL)  # a sleep session, and NOTHING else
        conn.commit()

        resultado_a = despertar_real.estimar(conn, PERSON_A, DAY)
        resultado_b = despertar_real.estimar(conn, PERSON_B, DAY)

        self.assertEqual(resultado_a["segmentos"][0]["tipo"], "levantado")
        self.assertEqual(resultado_b["segmentos"], [])  # no baseline of B's own -- never A's rise
        self.assertEqual(resultado_b["confianza"], "baja")
        self.assertEqual(resultado_b["propuestas"], [])
        self.assertIsNone(resultado_b["primera_levantada"])
        self.assertEqual(resultado_b["evidencia"]["motivo"], "sin_linea_base")


if __name__ == "__main__":
    unittest.main()
