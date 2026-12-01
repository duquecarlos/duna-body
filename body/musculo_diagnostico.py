"""Which training categories Body can place on a muscle, and which it cannot (BODY-MUSCULO-19-1
ruling 4, BODY-MUSCULO-INDIVIDUAL-1-INV): a census over a date range, read-only, for a person
running into a watch exercise category that lights nothing on the figure.

    python -m body.musculo_diagnostico --desde YYYY-MM-DD --hasta YYYY-MM-DD [--person-id N]

Prints, per person, every DISTINCT normalized category found on an active, not-excluded set in
the range, with its own set count and whether it is "mapeada" (anatomia.EJERCICIO_REGIONES names
at least one region for it), "vacia" (named, but on purpose maps to nothing -- cardio/run/warm_up/
total_body/unknown/movilidad/otro) or "sin_mapa" (not a key of the table at all -- the gap this
slice exists to surface). Category names and counts only -- never a weight, a rep count or a set's
own date, and nothing is written."""
from __future__ import annotations

import argparse
import sys
from datetime import date

from . import anatomia, db, garmin_cuenta, musculo


def diagnostico(conn, person_id: int, desde: date, hasta: date) -> list[dict]:
    """Every distinct normalized category this person's own sets carried in [desde, hasta], each
    with its set count and estado ('mapeada', 'vacia' or 'sin_mapa'), sorted by category name for a
    stable report."""
    conteo = musculo._categorias_con_conteo(conn, person_id, desde, hasta)
    out = []
    for categoria, n in conteo.items():
        mapa = anatomia.EJERCICIO_REGIONES.get(categoria)
        if mapa is None:
            estado = "sin_mapa"
        elif mapa:
            estado = "mapeada"
        else:
            estado = "vacia"
        out.append({"categoria": categoria, "sets": n, "estado": estado})
    out.sort(key=lambda r: r["categoria"])
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m body.musculo_diagnostico")
    ap.add_argument("--desde", required=True)
    ap.add_argument("--hasta", required=True)
    ap.add_argument("--person-id", type=int, default=None)
    a = ap.parse_args(argv)
    desde = date.fromisoformat(a.desde)
    hasta = date.fromisoformat(a.hasta)

    conn = db.connect()
    try:
        db.ensure_ready(conn)
        personas = [a.person_id] if a.person_id is not None else garmin_cuenta.every_person_id(conn)
        if not personas:
            print("musculo_diagnostico: sin personas con cuenta de Garmin")
            return 0
        for person_id in personas:
            filas = diagnostico(conn, person_id, desde, hasta)
            print(f"persona {person_id}:")
            if not filas:
                print("  sin sets en el rango")
                continue
            for f in filas:
                print(f"  {f['categoria']}: {f['sets']} series -- {f['estado']}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
