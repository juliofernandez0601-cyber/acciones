"""
Valoración de acciones: PER, PER futuro y PEG con datos de Yahoo Finance.
App web hecha con Streamlit. Herramienta educativa, no es asesoramiento financiero.
"""
import io
import math
import time

import pandas as pd
import streamlit as st
import yfinance as yf

st.set_page_config(page_title="Mis Acciones JJF", page_icon="📈", layout="wide")


# ---------------- datos ----------------
def _num(v):
    try:
        v = float(v)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _crecimiento_5a(t):
    """Crecimiento anual del BPA estimado por analistas a 5 años (%), si existe."""
    try:
        ge = t.growth_estimates
        if ge is None or ge.empty:
            return None
        for k in ("+5y", "LTG"):
            if k in ge.index:
                fila = ge.loc[k]
                for col in ("stockTrend", "stock", t.ticker):
                    if col in fila.index and _num(fila[col]) is not None:
                        return _num(fila[col]) * 100
                v = _num(fila.iloc[0])
                return v * 100 if v is not None else None
    except Exception:
        return None
    return None


def lectura(per, crec, peg, bpa):
    if bpa is not None and bpa <= 0:
        return "Pérdidas: PER y PEG no sirven"
    if per is None:
        return "Faltan datos"
    if crec is not None and crec <= 0:
        return "Sin crecimiento: posible trampa de valor"
    if peg is None:
        return "Sin dato de crecimiento"
    if peg < 1:
        return "Parece barata vs. su crecimiento"
    if peg <= 1.5:
        return "Valoración razonable"
    if peg <= 2:
        return "Algo cara"
    return "Parece cara vs. su crecimiento"


def _bpa_ttm_balance(t):
    """BPA de los últimos 12 meses sumando los 4 últimos trimestres del estado de resultados."""
    for fuente in ("quarterly_income_stmt", "income_stmt"):
        try:
            df = getattr(t, fuente)
            if df is None or df.empty:
                continue
            for fila in ("Diluted EPS", "Basic EPS"):
                if fila in df.index:
                    vals = [v for v in (_num(x) for x in df.loc[fila].tolist()) if v is not None]
                    if fuente == "quarterly_income_stmt" and len(vals) >= 4:
                        return sum(vals[:4])
                    if fuente == "income_stmt" and vals:
                        return vals[0]
        except Exception:
            continue
    return None


def _bpa_estimado(t):
    """BPA estimado por analistas (próximo año, o el actual si no hay)."""
    try:
        ee = t.earnings_estimate
        if ee is not None and not ee.empty and "avg" in ee.columns:
            for k in ("+1y", "0y"):
                if k in ee.index and _num(ee.loc[k, "avg"]) is not None:
                    return _num(ee.loc[k, "avg"])
    except Exception:
        pass
    return None


def _clave_av():
    try:
        return st.secrets.get("ALPHAVANTAGE_KEY", "")
    except Exception:
        return ""


def _clave_fh():
    try:
        return st.secrets.get("FINNHUB_KEY", "")
    except Exception:
        return ""


def finnhub(ticker):
    """Métricas básicas de Finnhub (gratis: 60 consultas por minuto, acciones de EE. UU.)."""
    clave = _clave_fh()
    if not clave:
        return {"error": "Falta la clave de Finnhub (FINNHUB_KEY) en los Secrets de la app."}
    try:
        return _fh_cache(ticker, clave)
    except _Incompleto as e:
        return e.r


@st.cache_data(ttl=21600, show_spinner=False)  # 6 h
def _fh_cache(ticker, clave):
    import requests
    try:
        resp = requests.get("https://finnhub.io/api/v1/stock/metric",
                            params={"symbol": ticker, "metric": "all", "token": clave}, timeout=15)
    except Exception:
        raise _Incompleto({"error": "Finnhub no respondió."})
    if resp.status_code == 401:
        raise _Incompleto({"error": "Finnhub dice que la clave no es válida: revisa FINNHUB_KEY en los Secrets."})
    if resp.status_code == 403:
        raise _Incompleto({"error": f"Finnhub no da acceso a {ticker} con el plan gratis (suele pasar con acciones fuera de EE. UU.). "
                                    f"Respuesta: «{resp.text[:150]}»"})
    if resp.status_code == 429:
        raise _Incompleto({"error": "Demasiadas consultas a Finnhub en un minuto. Espera un momento."})
    try:
        d = resp.json()
    except Exception:
        raise _Incompleto({"error": f"Finnhub respondió con un error ({resp.status_code})."})
    if not (d.get("metric") or {}):
        raise _Incompleto({"error": "Finnhub no tiene datos de este ticker (el plan gratis cubre EE. UU.)."})
    return d


def alpha_vantage(ticker):
    """Ficha de la empresa en Alpha Vantage (gratis: 25 consultas al día).
    Solo se guarda en caché si la respuesta es buena."""
    clave = _clave_av()
    if not clave:
        return {"error": "Falta la clave de Alpha Vantage en los Secrets de la app."}
    try:
        return _av_cache(ticker, clave)
    except _Incompleto as e:
        return e.r


@st.cache_data(ttl=86400, show_spinner=False)  # 24 h: los beneficios cambian poco y el límite es bajo
def _av_cache(ticker, clave):
    import requests
    try:
        d = requests.get("https://www.alphavantage.co/query",
                         params={"function": "OVERVIEW", "symbol": ticker, "apikey": clave},
                         timeout=15).json()
    except Exception:
        raise _Incompleto({"error": "Alpha Vantage no respondió."})
    aviso = d.get("Note") or d.get("Information") or d.get("Error Message")
    if aviso:
        raise _Incompleto({"error": f"Alpha Vantage respondió: «{str(aviso)[:300]}»"})
    if not d or "Symbol" not in d:
        raise _Incompleto({"error": "Alpha Vantage no tiene datos de este ticker (solo cubre bien EE. UU.)."})
    return d


class _Incompleto(Exception):
    """Resultado sin beneficios: no se guarda en caché para reintentar la próxima vez."""
    def __init__(self, r):
        self.r = r


def analizar(ticker):
    try:
        return _analizar(ticker)
    except _Incompleto as e:
        return e.r


@st.cache_data(ttl=900, show_spinner=False)  # guarda 15 min para no saturar a Yahoo
def _analizar(ticker):
    t = yf.Ticker(ticker)
    info = {}
    for intento in range(2):  # Yahoo a veces devuelve la ficha vacía: reintenta una vez
        try:
            info = t.info or {}
        except Exception as e:
            if "Too Many Requests" in str(e) or "Rate" in str(e):
                raise _Incompleto({"ticker": ticker, "error": "Yahoo está limitando las consultas. Espera un minuto y vuelve a intentar."})
            info = {}
        if info.get("trailingEps") is not None or info.get("forwardEps") is not None:
            break
        time.sleep(1)

    precio = _num(info.get("currentPrice")) or _num(info.get("regularMarketPrice"))
    if precio is None:
        try:
            precio = _num(t.fast_info["lastPrice"])
        except Exception:
            pass
    if precio is None:
        raise _Incompleto({"ticker": ticker, "error": "Ticker no encontrado o sin precio."})

    moneda = info.get("currency")
    if not moneda:
        try:
            moneda = t.fast_info["currency"]
        except Exception:
            moneda = ""

    bpa = _num(info.get("trailingEps"))
    bpa_fut = _num(info.get("forwardEps"))
    respaldo = []
    if bpa is None:
        bpa = _bpa_ttm_balance(t)
        if bpa is not None:
            respaldo.append("BPA calculado con los últimos 4 trimestres")
    if bpa_fut is None:
        bpa_fut = _bpa_estimado(t)
        if bpa_fut is not None:
            respaldo.append("BPA estimado tomado del consenso de analistas")
    crec, fuente = _crecimiento_5a(t), "analistas, 5 años"

    nombre = info.get("shortName") or info.get("longName") or ""
    avisos = []

    # Respaldo 2: Finnhub (60 consultas/minuto gratis) para el BPA de 12 meses y el crecimiento histórico
    crec_hist = None
    if bpa is None:
        fh = finnhub(ticker)
        if "error" in fh:
            avisos.append(fh["error"])
        else:
            m = fh.get("metric") or {}
            for k in ("epsTTM", "epsInclExtraItemsTTM", "epsExclExtraItemsTTM",
                      "epsBasicExclExtraItemsTTM", "epsNormalizedAnnual", "epsAnnual"):
                if _num(m.get(k)) is not None:
                    bpa = _num(m.get(k))
                    break
            if bpa is None:
                pe_fh = _num(m.get("peTTM")) or _num(m.get("peBasicExclExtraTTM")) or _num(m.get("peExclExtraTTM"))
                if pe_fh and pe_fh > 0:
                    bpa = precio / pe_fh
            crec_hist = _num(m.get("epsGrowth5Y"))
            if bpa is None:
                avisos.append("Finnhub respondió, pero sin el BPA de esta acción.")
            else:
                respaldo.append("BPA de 12 meses tomado de Finnhub (precio de Yahoo)")

    # Respaldo 3: Alpha Vantage solo para el BPA estimado (en servidores compartidos suele fallar)
    if bpa_fut is None and _clave_av():
        av = alpha_vantage(ticker)
        if "error" not in av:
            precio_av = None
            mc, acc = _num(av.get("MarketCapitalization")), _num(av.get("SharesOutstanding"))
            if mc and acc:
                precio_av = mc / acc
            fpe = _num(av.get("ForwardPE"))
            if fpe and fpe > 0 and precio_av:
                bpa_fut = precio_av / fpe
                respaldo.append("BPA estimado de Alpha Vantage")
            pe_av, peg_av = _num(av.get("PERatio")), _num(av.get("PEGRatio"))
            if crec is None and pe_av and peg_av and peg_av > 0:
                crec, fuente = pe_av / peg_av, "analistas (vía Alpha Vantage)"
            if bpa is None and _num(av.get("EPS")) is not None:
                bpa = _num(av.get("EPS"))
                respaldo.append("BPA de 12 meses de Alpha Vantage")
            nombre = nombre or av.get("Name") or ""

    if crec is None and bpa and bpa > 0 and bpa_fut:
        crec, fuente = (bpa_fut / bpa - 1) * 100, "implícito (BPA actual → estimado)"
    if crec is None and crec_hist is not None:
        crec, fuente = crec_hist, "histórico de los últimos 5 años (Finnhub)"
    if crec is None:
        fuente = "sin dato"

    per = precio / bpa if bpa and bpa > 0 else None
    per_fut = precio / bpa_fut if bpa_fut and bpa_fut > 0 else None
    peg = per / crec if per and crec and crec > 0 else None
    r = {
        "ticker": ticker,
        "nombre": nombre,
        "moneda": moneda,
        "respaldo": respaldo,
        "sector": info.get("sector") or "",
        "precio": precio, "bpa": bpa, "bpa_fut": bpa_fut,
        "per": per, "per_fut": per_fut, "crec": crec, "fuente_crec": fuente,
        "peg": peg, "peg_yahoo": _num(info.get("trailingPegRatio")) or _num(info.get("pegRatio")),
        "lectura": lectura(per, crec, peg, bpa),
    }
    if bpa is None and bpa_fut is None:
        r["lectura"] = "No llegaron los beneficios. " + (" ".join(avisos) or "Pulsa Analizar otra vez en un minuto.")
        raise _Incompleto(r)
    return r


def f(v, d=2, suf=""):
    return "—" if v is None else f"{v:,.{d}f}{suf}"


def color(peg):
    if peg is None:
        return "gray"
    return "green" if peg < 1 else "orange" if peg <= 2 else "red"


# ---------------- interfaz ----------------
st.title("¿Barata o cara? PER, PER futuro y PEG")
st.caption("Escribe el ticker o el nombre de la empresa. Varias, separadas por coma: "
           "AAPL, coca cola, microsoft. Los datos vienen de Yahoo Finance.")

with st.form("buscar"):
    c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
    entrada = c1.text_input("Acciones", value="AAPL, coca cola, microsoft",
                            placeholder="Ej.: AAPL, coca cola, nvidia", label_visibility="collapsed")
    enviar = c2.form_submit_button("Analizar", type="primary", width="stretch")


def _partes(texto):
    """Separa por comas. Sin comas y todo en MAYÚSCULAS ('AAPL MSFT'): son varios tickers."""
    out = []
    for p in texto.split(","):
        p = p.strip()
        if not p:
            continue
        if " " in p and p == p.upper() and all(len(w) <= 6 for w in p.split()):
            out += p.split()
        else:
            out.append(p)
    return out[:15]


@st.cache_data(ttl=86400, show_spinner=False)
def buscar(consulta):
    """Convierte nombre o ticker en ticker con el buscador de Yahoo.
    Devuelve (ticker, nombre, tipo, otras coincidencias [(ticker, nombre)])."""
    q = consulta.strip()
    try:
        quotes = yf.Search(q, max_results=8, news_count=0).quotes or []
    except Exception:
        quotes = []
    cand = [(x.get("symbol"), x.get("shortname") or x.get("longname") or "", x.get("quoteType"))
            for x in quotes if x.get("symbol") and x.get("quoteType") in ("EQUITY", "ETF")]
    if not cand:
        return q.upper().replace(" ", ""), "", "", []
    exacto = [c for c in cand if c[0].upper() == q.upper()]
    elegido = exacto[0] if exacto else cand[0]
    return elegido[0], elegido[1], elegido[2], [c[:2] for c in cand if c[0] != elegido[0]][:4]


consultas = _partes(entrada)

if consultas:
    with st.spinner("Buscando y descargando datos..."):
        resueltos = [(q, *buscar(q)) for q in consultas]
        vistos, res = set(), []
        for q, tk, nom, tipo, otros in resueltos:
            if tk in vistos:
                continue
            vistos.add(tk)
            r = dict(analizar(tk))
            r["busqueda"] = q if q.upper() != tk.upper() else ""
            r["otros"] = otros
            if not r.get("nombre"):
                r["nombre"] = nom
            if "error" not in r and r.get("bpa") is None and r.get("bpa_fut") is None:
                if tipo == "ETF":
                    r["lectura"] = ("Es un ETF (un fondo), no una empresa: no tiene BPA propio, así que "
                                    "PER y PEG no se calculan aquí. Consulta el PER medio del fondo en la web de la gestora.")
                elif "." in tk:
                    r["lectura"] = ("Acción fuera de EE. UU.: el plan gratis de Finnhub no la cubre, "
                                    "por eso faltan los beneficios.")
            elif r.get("per") and r["per"] > 100:
                r["lectura"] = ("PER muy alto: el beneficio de los últimos 12 meses es casi cero, "
                                "así que PER y PEG no son útiles para esta empresa ahora.")
            if "error" not in r and r.get("crec") is None and r.get("per") and r["lectura"] == "Sin dato de crecimiento":
                r["lectura"] = "Sin historial de crecimiento (empresa nueva en bolsa o escindida): no hay PEG."
            res.append(r)
    ok = [r for r in res if "error" not in r]

    for r in res:
        if "error" in r:
            st.error(f"**{r['ticker']}**: {r['error']}"
                     + (f" (buscaste “{r['busqueda']}”)" if r.get("busqueda") else ""))

    for r in ok:
        with st.container(border=True):
            st.markdown(f"### {r['ticker']} · {r['nombre']}")
            if r.get("busqueda"):
                otros = ", ".join(f"{s} ({n})" if n else s for s, n in r["otros"])
                st.caption(f"Resultado para “{r['busqueda']}”."
                           + (f" ¿No era esta? Otras coincidencias: {otros}. Escribe su ticker." if otros else ""))
            st.markdown(f":{color(r['peg'])}[**{r['lectura']}**]")
            m = st.columns(5)
            m[0].metric("Precio", f"{f(r['precio'])} {r['moneda']}")
            m[1].metric("PER", f(r["per"], 1), help="Precio ÷ BPA de los últimos 12 meses")
            delta = None
            if r["per"] and r["per_fut"]:
                delta = f"{(r['per_fut'] / r['per'] - 1) * 100:+.0f}% vs PER"
            m[2].metric("PER futuro", f(r["per_fut"], 1), delta=delta, delta_color="inverse",
                        help="Precio ÷ BPA estimado por analistas")
            m[3].metric("Crecimiento", f(r["crec"], 1, " %"), help=f"Fuente: {r['fuente_crec']}")
            m[4].metric("PEG", f(r["peg"]), help="PER ÷ crecimiento anual (%). <1 barata, 1–1,5 razonable, >2 cara")
            if r.get("respaldo"):
                st.caption("ℹ️ " + " · ".join(r["respaldo"]))
            st.caption(f"BPA últimos 12 meses: {f(r['bpa'])} · BPA estimado: {f(r['bpa_fut'])} · "
                       f"Crecimiento: {r['fuente_crec']} · PEG según Yahoo: {f(r['peg_yahoo'])}")

    if len(ok) > 1:
        st.subheader("Comparativa")
        df = pd.DataFrame(ok).sort_values("peg", na_position="last")
        tabla = df[["ticker", "nombre", "precio", "per", "per_fut", "crec", "peg", "lectura"]].rename(columns={
            "ticker": "Ticker", "nombre": "Nombre", "precio": "Precio", "per": "PER",
            "per_fut": "PER futuro", "crec": "Crec. %", "peg": "PEG", "lectura": "Lectura"})
        st.dataframe(tabla, hide_index=True, width="stretch", column_config={
            "Precio": st.column_config.NumberColumn(format="%.2f"),
            "PER": st.column_config.NumberColumn(format="%.1f"),
            "PER futuro": st.column_config.NumberColumn(format="%.1f"),
            "Crec. %": st.column_config.NumberColumn(format="%.1f"),
            "PEG": st.column_config.NumberColumn(format="%.2f"),
        })
        buf = io.BytesIO()
        tabla.round(2).to_excel(buf, index=False)
        st.download_button("Descargar Excel", buf.getvalue(), "acciones.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

with st.expander("¿Cómo se leen estos ratios?"):
    st.markdown(
        "- **PER**: cuántos años de beneficios actuales pagas por la acción. Compáralo con su sector y su historia.\n"
        "- **PER futuro**: igual, pero con el beneficio estimado. Si es menor que el PER, se espera que el beneficio suba.\n"
        "- **PEG**: PER ajustado al crecimiento. Por debajo de 1 suele leerse como barato, 1–1,5 razonable, por encima de 2 caro.\n"
        "- Con pérdidas o sin crecimiento, estos ratios no sirven; mira otros como precio/ventas."
    )
st.caption("Herramienta educativa, no es asesoramiento financiero. Los datos pueden tener retraso o errores.")
