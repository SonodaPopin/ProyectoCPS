"""Calibra el umbral de alarma de la línea base RLS a la misma tasa de falsas alarmas que el gemelo.

    python calibrar_rls.py                       # 1 h sin drift, semilla 2
    python calibrar_rls.py --umbrales 0.1 0.2 0.3

El gemelo fija su umbral para una tasa de falsas alarmas dada (alfa, KPI3 <= 1/h).
Para comparar en igualdad de condiciones, RLS debe operar con esa misma tasa:
se barre `umbral_desvio` sobre una hora sin drift y se elige el menor umbral que
cumple KPI3. Se usa la semilla 2, distinta de la hora sin drift de experimentos.py
(semilla 1), para no calibrar y evaluar con los mismos datos.
"""
import argparse
import contextlib
import io
import os

import analisis
import simulacion_offline
from cps import config


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--umbrales", type=float, nargs="+", default=[0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.80])
    ap.add_argument("--semilla", type=int, default=2)
    ap.add_argument("--duracion", type=float, default=3600.0)
    ap.add_argument("--logdir", default="logs/calibracion_rls")
    args = ap.parse_args()

    meta = config.METAS_KPI["KPI3_falsas_alarmas"][2]
    original = config.RLS["umbral_desvio"]
    elegido = None
    print(f"{'umbral':>7} {'falsas/h':>9}")
    try:
        for u in sorted(args.umbrales):
            config.RLS["umbral_desvio"] = u
            carpeta = os.path.join(args.logdir, f"umbral_{u:.2f}")
            simulacion_offline.correr("sin_drift", args.semilla, args.duracion, carpeta, verbose=False, metodo="rls")
            with contextlib.redirect_stdout(io.StringIO()):
                n_fa = analisis.analizar(carpeta, figuras=False)["resumen"]["falsas_alarmas"]
            far = n_fa / (args.duracion / 3600)  # duración nominal: la registrada es 1 Ts más corta y 1 FA daría 1,00001/h
            print(f"{u:7.2f} {far:9.2f}")
            if elegido is None and far <= meta:
                elegido = u
    finally:
        config.RLS["umbral_desvio"] = original
    print(f"\nMenor umbral con <= {meta} falsa alarma/h: {elegido}" if elegido else "\nNingun umbral cumple la meta")


if __name__ == "__main__":
    main()
