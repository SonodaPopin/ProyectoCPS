"""Identificación y validación del modelo de la planta con datos independientes.

    python validar_modelo.py
    python validar_modelo.py --semilla-val 5 --duracion-val 300

1. Identificación: el gemelo hace su calibración inicial (20 s de escalones de
   voltaje aleatorios) con la semilla de identificación, igual que en operación.
2. Validación: con OTRA semilla (otra secuencia de voltajes y otro ruido) se
   simula el modelo identificado en lazo abierto desde la primera medición y se
   compara con lo medido. Se informa RMSE, RMSE/sigma (≈ 1 si el error es sólo
   ruido de sensor), RMSE contra el estado real sin ruido (error del modelo
   puro) y el ajuste NRMSE en %.
3. Alcance: el mismo modelo se valida con datos posteriores a un cambio
   J x1.6 (escenario demo, t > 62 s). Muestra dónde deja de servir el modelo
   fijo y por qué hace falta recalibrar.

Deja validacion.json y validacion.png en --salida.
"""
import argparse
import json
import os

import numpy as np

from cps import config
from cps.gemelo_core import GemeloDigital
from cps.modelo import a_dict, a_vector, simular
from cps.planta_sim import PlantaSimulada


def datos(escenario, semilla, duracion):
    """Corre la planta y devuelve t, u, Y (medido) y X (estado real sin ruido)."""
    planta = PlantaSimulada(escenario, semilla)
    filas = []
    for _ in range(int(round(duracion / config.TS))):
        med, _ = planta.paso()
        filas.append((med["t"], med["u"], med["i"], med["w"], *planta.x_real))
    d = np.array(filas)
    return d[:, 0], d[:, 1], d[:, 2:4], d[:, 4:6]


def identificar(semilla):
    """Calibración inicial del gemelo, la misma que hace en operación. Devuelve (p, sigma, t_ventana)."""
    planta = PlantaSimulada("sin_drift", semilla)
    gemelo = GemeloDigital(config.PARAMS_NOMINALES, config.TS, config.GEMELO)
    for _ in range(int(120 / config.TS)):
        for ev in gemelo.procesar(planta.paso()[0])[1]:
            if ev["tipo"] == "calibracion_inicial":
                return gemelo.p.copy(), gemelo.sigma.copy(), ev["t_ventana"]
    raise RuntimeError("el gemelo no terminó su calibración inicial")


def metricas(p, u, Y, X, sigma):
    """Simula p en lazo abierto desde la primera medición y compara con Y (medido) y X (real)."""
    Yhat = simular(p, Y[0], u, config.TS)
    rmse = np.sqrt(np.mean((Y - Yhat) ** 2, axis=0))
    rmse_real = np.sqrt(np.mean((X - Yhat) ** 2, axis=0))
    fit = 100 * (1 - np.linalg.norm(Y - Yhat, axis=0) / np.linalg.norm(Y - Y.mean(0), axis=0))
    m = {}
    for j, n in enumerate(("i", "w")):
        m[n] = {"rmse": float(rmse[j]), "rmse_sobre_sigma": float(rmse[j] / sigma[j]),
                "rmse_vs_estado_real": float(rmse_real[j]), "ajuste_nrmse_pct": float(fit[j])}
    return m, Yhat


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--semilla-id", type=int, default=1)
    ap.add_argument("--semilla-val", type=int, default=2)
    ap.add_argument("--duracion-val", type=float, default=120.0)
    ap.add_argument("--salida", default="docs/evidencia/validacion_modelo")
    args = ap.parse_args()
    assert args.semilla_id != args.semilla_val, "la validación debe usar datos distintos a la identificación"

    p_id, sigma, ventana = identificar(args.semilla_id)
    p_placa = a_vector(config.PARAMS_NOMINALES)
    p_real = a_vector(config.PARAMS_PLANTA_INICIALES)
    t, u, Y, X = datos("sin_drift", args.semilla_val, args.duracion_val)

    casos = {}
    m_id, Yhat_id = metricas(p_id, u, Y, X, sigma)
    m_placa, Yhat_placa = metricas(p_placa, u, Y, X, sigma)
    casos["identificado"] = m_id
    casos["placa (sin identificar)"] = m_placa
    # Alcance: el modelo identificado frente a la planta después de acoplar una carga (J x1.6 en t = 60 s)
    td, ud, Yd, Xd = datos("demo", args.semilla_val, 120.0)
    sel = td >= 62.0
    casos["identificado, tras J x1.6"], _ = metricas(p_id, ud[sel], Yd[sel], Xd[sel], sigma)

    err_param = {n: 100 * (a / r - 1) for n, a, r in zip(a_dict(p_id), p_id, p_real)}
    print(f"Identificacion: semilla {args.semilla_id}, ventana t = {ventana[0]:.2f}-{ventana[1]:.2f} s")
    print("Error de parametros [%]: " + "  ".join(f"{n}={e:+.2f}" for n, e in err_param.items()))
    print(f"sigma estimado: i={sigma[0]:.4f} A (real {config.RUIDO_MEDICION['i']}), "
          f"w={sigma[1]:.4f} rad/s (real {config.RUIDO_MEDICION['w']})")
    print(f"\nValidacion: semilla {args.semilla_val}, {args.duracion_val:.0f} s en lazo abierto\n")
    print(f"{'modelo':<26} {'RMSE i[A]':>9} {'RMSE w':>8} {'/sigma i':>8} {'/sigma w':>8} "
          f"{'vs real i':>9} {'vs real w':>9} {'fit i%':>7} {'fit w%':>7}")
    for nombre, m in casos.items():
        print(f"{nombre:<26} {m['i']['rmse']:9.4f} {m['w']['rmse']:8.4f} {m['i']['rmse_sobre_sigma']:8.2f} "
              f"{m['w']['rmse_sobre_sigma']:8.2f} {m['i']['rmse_vs_estado_real']:9.4f} "
              f"{m['w']['rmse_vs_estado_real']:9.4f} {m['i']['ajuste_nrmse_pct']:7.1f} {m['w']['ajuste_nrmse_pct']:7.1f}")

    os.makedirs(args.salida, exist_ok=True)
    with open(os.path.join(args.salida, "validacion.json"), "w", encoding="utf-8") as f:
        json.dump({"semilla_identificacion": args.semilla_id, "ventana_identificacion_s": ventana,
                   "semilla_validacion": args.semilla_val, "duracion_validacion_s": args.duracion_val,
                   "params_identificados": a_dict(p_id), "params_reales": a_dict(p_real),
                   "error_params_pct": err_param, "sigma_estimado": {"i": float(sigma[0]), "w": float(sigma[1])},
                   "metricas": casos}, f, indent=2, ensure_ascii=False)
    graficar(t, u, Y, Yhat_id, Yhat_placa, sigma, os.path.join(args.salida, "validacion.png"))
    print(f"\n-> {os.path.abspath(args.salida)}")


def graficar(t, u, Y, Yhat_id, Yhat_placa, sigma, ruta, t_ini=20.0, t_fin=40.0):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    s = (t >= t_ini) & (t <= t_fin)
    fig, ax = plt.subplots(4, 1, figsize=(11, 9), sharex=True,
                           gridspec_kw={"height_ratios": [1, 2, 2, 1.3]})
    ax[0].step(t[s], u[s], where="post", color="0.3")
    ax[0].set_ylabel("V [V]")
    for j, (nombre, unidad) in enumerate((("i", "A"), ("ω", "rad/s"))):
        a = ax[j + 1]
        a.plot(t[s], Y[s, j], ".", ms=3, color="0.6", label="planta (medido)")
        a.plot(t[s], Yhat_placa[s, j], "--", color="#ff7f0e", lw=1.2, label="modelo con datos de placa")
        a.plot(t[s], Yhat_id[s, j], color="#1f77b4", lw=1.5, label="modelo identificado")
        a.set_ylabel(f"{nombre} [{unidad}]")
    ax[1].legend(loc="upper right", fontsize=8)
    r = (Y[s] - Yhat_id[s]) / sigma
    ax[3].plot(t[s], r[:, 0], lw=0.8, label="residuo i / σᵢ")
    ax[3].plot(t[s], r[:, 1], lw=0.8, label="residuo ω / σ_ω")
    ax[3].axhspan(-2, 2, color="0.9", zorder=0, label="±2σ")
    ax[3].set_ylabel("residuo [σ]")
    ax[3].set_xlabel("t [s]")
    ax[3].legend(loc="upper right", fontsize=8, ncol=3)
    fig.suptitle("Validación con datos independientes (otra semilla: otra entrada y otro ruido)")
    fig.tight_layout()
    fig.savefig(ruta, dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    main()
