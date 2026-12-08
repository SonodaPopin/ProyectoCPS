"""Línea base: mínimos cuadrados recursivos (RLS) con factor de olvido.

Es la alternativa con que se compara el gemelo (Tabla 1 del informe). En vez de
detectar el cambio y recién entonces reestimar, RLS ajusta el modelo en cada
muestra. Como se miden los dos estados, el modelo discreto exacto

    i[k+1] = a11 i[k] + a12 w[k] + g1 u[k]
    w[k+1] = a21 i[k] + a22 w[k] + g2 u[k]

es lineal en sus 6 coeficientes y ambas ecuaciones comparten el regresor
[i, w, u], así que basta una sola matriz de covarianza P. De (Phi, Gam) se
vuelve a los parámetros físicos con A = log(Phi)/Ts y B = (Phi - I)^-1 A Gam.

RLS no entrega una alarma. Para medirlo con los mismos KPI se le agrega la
regla más simple sobre sus parámetros:
- drift_detectado: algún parámetro se aleja más de `umbral_desvio` del valor
  de referencia durante `persistencia` muestras seguidas;
- recalibrado: después de una alarma, los parámetros se estabilizan (variación
  relativa < `tolerancia_estable` en `ventana_estable` muestras); ese valor
  pasa a ser la nueva referencia.

La clase tiene la misma interfaz que GemeloDigital (procesar, parametros), por
eso simulacion_offline.py y analisis.py la evalúan sin cambios.
"""
import math
from collections import deque

import numpy as np

from .gemelo_core import validar_medicion
from .modelo import a_dict, a_vector, discretizar


def a_fisicos(theta, ts):
    """Coeficientes RLS (3x2) -> vector físico [R, L, K, J, b], o None si no tienen sentido físico."""
    Phi, Gam = theta[:2, :].T, theta[2, :]
    try:
        # logaritmo matricial por autovalores (2x2: mucho más rápido que scipy.linalg.logm)
        lam, V = np.linalg.eig(Phi)
        A = V @ np.diag(np.log(lam.astype(complex))) @ np.linalg.inv(V) / ts
        if np.max(np.abs(A.imag)) > 1e-6:
            return None
        A = A.real
        B = np.linalg.solve(Phi - np.eye(2), A @ Gam)
    except (np.linalg.LinAlgError, ValueError):
        return None
    L = 1.0 / B[0]
    R, K = -A[0, 0] * L, -A[0, 1] * L
    J = K / A[1, 0]
    b = -A[1, 1] * J
    p = np.array([R, L, K, J, b])
    return p if np.all(np.isfinite(p)) and np.all(p > 0) else None


class GemeloRLS:
    """Gemelo de línea base: RLS con factor de olvido + regla de desvío de parámetros."""

    def __init__(self, params_nominales, ts, cfg, limites_medicion):
        self.ts, self.cfg, self.limites = ts, cfg, limites_medicion
        self.lam = cfg["lambda"]
        self.p = a_vector(params_nominales)
        Phi, Gam = discretizar(self.p, ts)
        self.theta = np.vstack([Phi.T, Gam])  # columna 0: ecuación de i; columna 1: de w
        self.P = np.eye(3) * cfg["p0"]
        self.p_ref = None
        self.hist = deque(maxlen=cfg["ventana_estable"])
        self.modo = "CALIBRACION_INICIAL"
        self.reg_prev = None   # regresor [i, w, u] de la muestra anterior
        self.k_prev = None
        self.k_inicio = None
        self.persist, self.k_exceso = 0, None
        self.x_hat = np.full(2, math.nan)
        self.n_recalibraciones = 0
        self.memoria_s = ts / (1.0 - self.lam)  # largo efectivo de la memoria de RLS

    def procesar(self, med):
        if validar_medicion(med, self.ts, self.limites):
            return None, []
        k, t = int(med["k"]), float(med["t"])
        reg = np.array([float(med["i"]), float(med["w"]), float(med["u"])])
        if self.k_prev is not None and k == self.k_prev:
            return None, []
        if self.k_inicio is None:
            self.k_inicio = k
        if self.reg_prev is not None and k == self.k_prev + 1:
            self._actualizar(reg[:2])
        self.reg_prev, self.k_prev = reg, k

        eventos = []
        if self.modo == "CALIBRACION_INICIAL":
            if k - self.k_inicio + 1 >= self.cfg["n_calib_inicial"]:
                eventos.append(self._ajuste("calibracion_inicial", k, t))
        elif self.modo == "MONITOREO":
            eventos += self._monitorear(k, t)
        elif self.modo == "RECALIBRANDO" and self._estable():
            self.n_recalibraciones += 1
            eventos.append(self._ajuste("recalibrado", k, t))
        return self.salida(k, t), eventos

    def salida(self, k, t):
        return {"k": k, "t": t, "i_hat": float(self.x_hat[0]), "w_hat": float(self.x_hat[1]),
                "q": math.nan, "DI": math.nan, "cusum": math.nan, "modo": self.modo}

    def parametros(self):
        return {"params": a_dict(self.p), "n_recalibraciones": self.n_recalibraciones, "modo": self.modo}

    # ------------------------------------------------------------ internos
    def _actualizar(self, y):
        phi = self.reg_prev
        self.x_hat = phi @ self.theta  # predicción a un paso, antes de corregir
        Pphi = self.P @ phi
        g = Pphi / (self.lam + phi @ Pphi)
        self.theta += np.outer(g, y - self.x_hat)
        P = (self.P - np.outer(g, Pphi)) / self.lam
        P = 0.5 * (P + P.T)  # sin esto P pierde simetría y deja de ser definida positiva
        tr = np.trace(P)
        if tr > self.cfg["traza_max"]:  # anti-windup: con V constante P crece como 1/lambda^k
            P *= self.cfg["traza_max"] / tr
        self.P = P
        p = a_fisicos(self.theta, self.ts)
        if p is not None:
            self.p = p
        self.hist.append(self.p.copy())

    def _monitorear(self, k, t):
        desvio = np.max(np.abs(self.p / self.p_ref - 1.0))
        if desvio <= self.cfg["umbral_desvio"]:
            self.persist, self.k_exceso = 0, None
            return []
        if self.persist == 0:
            self.k_exceso = k
        self.persist += 1
        if self.persist < self.cfg["persistencia"]:
            return []
        self.modo = "RECALIBRANDO"
        self.hist.clear()
        t_est = t - (k - self.k_exceso) * self.ts
        self.persist = 0
        return [{"tipo": "drift_detectado", "k": k, "t": t, "disparado_por": "RLS",
                 "desvio_max": float(desvio), "k_cambio_estimado": self.k_exceso, "t_cambio_estimado": t_est}]

    def _estable(self):
        if len(self.hist) < self.hist.maxlen:
            return False
        H = np.array(self.hist)
        return np.max((H.max(0) - H.min(0)) / H.mean(0)) < self.cfg["tolerancia_estable"]

    def _ajuste(self, tipo, k, t):
        self.p_ref = self.p.copy()
        self.modo = "MONITOREO"
        self.persist = 0
        return {"tipo": tipo, "k": k, "t": t, "params": a_dict(self.p),
                "t_ventana": [max(0.0, t - self.memoria_s), t], "n_recalibraciones": self.n_recalibraciones}
