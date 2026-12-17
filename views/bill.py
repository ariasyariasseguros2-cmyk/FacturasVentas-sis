import os
import re
import traceback
from typing import List, Dict, Any, Optional, Tuple
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import date, datetime

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from utils.validacion_bd import (
    validar_filas_contra_bd,
    COLOR_VERDE,
    COLOR_AMARILLO,
    COLOR_ROJO,
    COLOR_MORADO,
)


TWO_PLACES = Decimal("0.01")
IGV_PORCENTAJE = Decimal("0.18")
MONEDA = "S/."


def _to_decimal(val: Any) -> Decimal:
    if val is None:
        return Decimal("0")
    if isinstance(val, Decimal):
        return val
    try:
        s = str(val).strip()
        if not s:
            return Decimal("0")
        s = s.replace("S/", "").replace("S/.", "").replace("$", "")
        s = s.replace(",", "").replace("%", "").strip()
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        if not m:
            return Decimal("0")
        return Decimal(m.group(0)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, Exception):
        return Decimal("0")


def _round2(v: Decimal) -> Decimal:
    if not isinstance(v, Decimal):
        v = _to_decimal(v)
    return v.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


# ============================================================
#   EXTRACCIÓN DE DATOS DE PDF SANITAS / LIQUIDACIÓN
# ============================================================

_FECHA_RE = re.compile(r"\b(\d{1,2})[\/\-\.](\d{1,2})[\/\-\.](\d{2,4})\b")
_NRO_DOC_RE = re.compile(r"\b((?:[A-Z0-9]{1,6}-){1,4}[A-Z0-9\-\/]{3,})\b")
_CODIGO_SUNAT_RE = re.compile(r"\b(F\d{3}-[A-Z0-9\-]{5,})\b")
_RUC_RE = re.compile(r"\b(20\d{9}|10\d{7}|[0-9]{11})\b")
_DNI_RE = re.compile(r"\b(\d{8})\b")
_PORCENTAJE_RE = re.compile(r"\(\s*([0-9]{1,3}(?:\.\d{1,2})?)\s*(?:[^\)]*?)\s*%\s*\)")
_MONTO_RE_F = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d{3})*\.\d{2})(?!\d)")

_HEADER_TOKENS = (
    "liquidaci", "nro. documento", "nro de documento", "fecha inicio",
    "tipo de documento", "monto doc", "comision", "doc. legal",
    "broker", "identificacion", "cliente",
)


def extraer_tablas_sanitas(pdf_path: str) -> List[Dict[str, Any]]:
    try:
        import pdfplumber
    except Exception:
        raise RuntimeError("Se requiere la librería 'pdfplumber' para extraer datos del PDF.")

    filas: List[Dict[str, Any]] = []
    with pdfplumber.open(pdf_path) as pdf:
        from views.bill_protecta_pdf import es_protecta, extraer_protecta
        if es_protecta(pdf):
            return extraer_protecta(pdf)
        for page_idx, page in enumerate(pdf.pages):
            page_filas: List[Dict[str, Any]] = []
            extraido = False

            rows_text = _extraer_por_coordenadas(page)
            if rows_text and len(rows_text) >= 3:
                page_filas.extend(rows_text)
                extraido = True

            if not extraido:
                estrategias = [
                    {
                        "vertical_strategy": "lines",
                        "horizontal_strategy": "text",
                        "join_tolerance": 5,
                        "edge_min_length": 2,
                        "snap_tolerance": 8,
                        "snap_x_tolerance": 8,
                        "snap_y_tolerance": 6,
                        "min_words_vertical": 1,
                        "min_words_horizontal": 1,
                        "intersection_tolerance": 6,
                    },
                    {
                        "vertical_strategy": "lines",
                        "horizontal_strategy": "text",
                        "join_tolerance": 8,
                        "edge_min_length": 1,
                        "snap_tolerance": 12,
                        "snap_x_tolerance": 10,
                        "snap_y_tolerance": 10,
                        "min_words_vertical": 1,
                        "min_words_horizontal": 1,
                        "intersection_tolerance": 10,
                    },
                    {
                        "vertical_strategy": "lines_strict",
                        "horizontal_strategy": "text",
                        "join_tolerance": 5,
                        "edge_min_length": 1,
                        "snap_tolerance": 8,
                        "min_words_vertical": 1,
                        "min_words_horizontal": 1,
                    },
                    {
                        "vertical_strategy": "text",
                        "horizontal_strategy": "text",
                        "intersection_tolerance": 12,
                        "snap_tolerance": 8,
                        "min_words_vertical": 1,
                        "min_words_horizontal": 1,
                    },
                    {
                        "vertical_strategy": "lines",
                        "horizontal_strategy": "lines",
                        "join_tolerance": 4,
                        "edge_min_length": 2,
                        "snap_tolerance": 6,
                        "min_words_vertical": 1,
                        "min_words_horizontal": 1,
                    },
                ]

                for settings in estrategias:
                    try:
                        t = page.extract_table(table_settings=settings)
                    except Exception:
                        t = None
                    if not t:
                        continue

                    if len(t) < 4:
                        continue
                    if t and t[0] and len(t[0]) > 14:
                        continue

                    rows_page = _procesar_tabla_con_encabezado(t)
                    if rows_page:
                        page_filas.extend(rows_page)
                        extraido = True
                        break

                    rows_page = []
                    for row in t:
                        if row is None:
                            continue
                        cells = ["" if c is None else str(c).replace("\n", " ").strip() for c in row]
                        if len([c for c in cells if c]) < 3:
                            continue
                        if _es_encabezado(cells):
                            continue
                        if _es_total(cells):
                            continue
                        parsed = parsear_fila_por_patrones(cells)
                        if parsed:
                            rows_page.append(parsed)
                    if rows_page:
                        page_filas.extend(rows_page)
                        extraido = True
                        break

            filas.extend(page_filas)
    return filas


# ============================================================
#   MÉTODO RECOMENDADO: mapear columnas POR ENCABEZADO REAL
#   (detectado en la 1ª fila del extract_table con bordes)
# ============================================================

_CAMPO_POR_PALABRAS_CLAVE = [
    ("fecha",          ["fecha inicio", "fecha", "fec ini"]),
    ("tipo_doc",       ["tipo de documento", "tipo documento", "tipo doc", "tipo"]),
    ("nro_documento",  ["nro. documento", "nro de documento", "nro documento", "n° documento", "documento", "nro doc"]),
    ("doc_legal",      ["doc. legal", "doc legal", "codigo legal", "doc leg"]),
    ("monto_doc",      ["monto doc. s/imp.", "monto doc s/imp", "monto doc", "monto s/imp", "monto documento"]),
    ("monto_comision", ["monto comision broker", "monto comision", "comision broker", "comisión", "comision"]),
    ("porcentaje_comision", ["porcentaje comision", "porcentaje", "% comision", "comision %"]),
    ("identificacion", ["nro de identificacion", "nro identificacion", "identificacion", "n° identificación", "ruc/dni", "ruc", "dni"]),
    ("cliente",        ["cliente", "razon social", "razón social", "nombre", "asegurado"]),
]


def _detectar_columnas_por_encabezado(fila_encabezado) -> Optional[Dict[str, int]]:
    if not fila_encabezado:
        return None
    norm_cells = []
    for i, c in enumerate(fila_encabezado):
        s = "" if c is None else str(c).replace("\n", " ").strip().lower()
        s = re.sub(r"\s{2,}", " ", s)
        norm_cells.append(s)
    if not any(any(k in s for k in ["fecha", "nro", "monto", "cliente", "doc"]) for s in norm_cells):
        return None
    mapa: Dict[str, int] = {}
    for idx, s in enumerate(norm_cells):
        matched = None
        for campo, palabras in _CAMPO_POR_PALABRAS_CLAVE:
            for palabra in palabras:
                if palabra in s:
                    matched = campo
                    break
            if matched:
                break
        if matched and matched not in mapa:
            mapa[matched] = idx
    # Mínimos campos requeridos para considerar el encabezado válido: fecha + (monto o comision) + nro_doc o doc_legal
    checks = [
        "fecha" in mapa,
        ("monto_doc" in mapa or "monto_comision" in mapa),
        ("nro_documento" in mapa or "doc_legal" in mapa or "identificacion" in mapa),
    ]
    if sum(checks) >= 3:
        return mapa
    return None


def _procesar_tabla_con_encabezado(tabla) -> List[Dict[str, Any]]:
    if not tabla:
        return []
    filas = list(tabla)
    # Buscar la primera fila que sea encabezado (en algunas páginas está en fila 1)
    header_row_idx = None
    mapa = None
    for start in range(min(4, len(filas))):
        mapa = _detectar_columnas_por_encabezado(filas[start])
        if mapa is not None:
            header_row_idx = start
            break
    if mapa is None or header_row_idx is None:
        return []

    out: List[Dict[str, Any]] = []
    acumulada: Optional[Dict[str, Any]] = None
    pre_acum: Optional[Dict[str, Any]] = None

    def _mergear_en(destino: Dict[str, Any], origen: Dict[str, Any]):
        for k in ("tipo_doc", "cliente"):
            ext = str(origen.get(k, "")).strip()
            if not ext:
                continue
            cur = str(destino.get(k, "")).strip()
            sep = ""
            if cur and not cur.endswith((" ", "-", "/")) and not ext.startswith((" ", "-", "/")):
                sep = " "
            destino[k] = re.sub(r"\s{2,}", " ", (cur + sep + ext).strip())

    def _backup_final(acum: Dict[str, Any]):
        md_s = f"{_round2(_to_decimal(acum.get('monto_doc'))):.2f}"
        mc_s = f"{_round2(_to_decimal(acum.get('monto_comision'))):.2f}"
        pct_s = f"{_round2(_to_decimal(acum.get('porcentaje_comision'))):.2f} %"
        texto = " ".join([
            str(acum.get("fecha", "")),
            str(acum.get("tipo_doc", "")),
            str(acum.get("nro_documento", "")),
            str(acum.get("doc_legal", "")),
            md_s,
            mc_s + " (" + pct_s + ")",
            "RUC - " + str(acum.get("identificacion", "")),
            str(acum.get("cliente", "")),
        ])
        b = parsear_fila_por_patrones([texto])
        if b:
            for k in ("tipo_doc", "doc_legal", "cliente", "nro_documento", "identificacion"):
                actual = str(acum.get(k, "")).strip()
                if actual == "" or actual == "0":
                    relleno = str(b.get(k, "")).strip()
                    if relleno and relleno != "0":
                        acum[k] = relleno

    def _commit(acum: Optional[Dict[str, Any]]):
        if acum is None:
            return
        md = _to_decimal(acum.get("monto_doc"))
        mc = _to_decimal(acum.get("monto_comision"))
        pct_raw = acum.get("porcentaje_comision", "")
        pct_val = Decimal("0")
        if isinstance(pct_raw, Decimal):
            pct_val = pct_raw
        else:
            pm = _PORCENTAJE_RE.search(str(pct_raw))
            if pm:
                pct_val = _to_decimal(pm.group(1))
            else:
                pct_val = _to_decimal(str(pct_raw).replace("%", ""))
        acum["monto_doc"] = _round2(md)
        acum["monto_comision"] = _round2(mc)
        acum["porcentaje_comision"] = _round2(pct_val)

        if acum["monto_comision"] == 0 and acum["monto_doc"] > 0:
            pct_def = acum["porcentaje_comision"] if acum["porcentaje_comision"] > 0 else Decimal("23.00")
            acum["monto_comision"] = _round2(acum["monto_doc"] * pct_def / Decimal("100"))
            if acum["porcentaje_comision"] == 0:
                acum["porcentaje_comision"] = Decimal("23.00")

        for k in ("identificacion",):
            v = str(acum.get(k, "")).strip()
            if v:
                for pref in ("RUC", "DNI", "R.U.C.", "D.N.I.", "-", "—"):
                    if v.upper().startswith(pref):
                        v = v[len(pref):].lstrip(" .-:")
                        break
                m = re.search(r"(20\d{9}|10\d{7}|\d{11}|\d{8})", v)
                if m:
                    v = m.group(1)
            acum[k] = v.strip()

        for k in ("fecha", "tipo_doc", "nro_documento", "doc_legal", "cliente"):
            acum[k] = re.sub(r"\s{2,}", " ", str(acum.get(k, "")).strip())

        _backup_final(acum)

        for k in ("fecha", "tipo_doc", "nro_documento", "doc_legal", "cliente", "identificacion"):
            acum[k] = re.sub(r"\s{2,}", " ", str(acum.get(k, "")).strip())

        if acum["monto_doc"] == 0 and acum["monto_comision"] == 0:
            return
        if not acum["nro_documento"] and not acum["doc_legal"] and not acum["cliente"]:
            return
        out.append(acum)

    for row in filas[header_row_idx + 1:]:
        if row is None:
            continue
        cells = ["" if c is None else str(c).replace("\n", " ").strip() for c in row]
        if all(not c for c in cells):
            continue
        if _es_encabezado(cells) or _es_total(cells):
            continue
        if re.search(r"p[aá]gina\s+\d+\s+(de|/)\s+\d+", " ".join(cells).lower()):
            continue

        nueva: Dict[str, Any] = {
            "fecha": "", "tipo_doc": "", "nro_documento": "", "doc_legal": "",
            "monto_doc": Decimal("0"), "monto_comision": Decimal("0"),
            "porcentaje_comision": Decimal("0"), "identificacion": "", "cliente": "",
        }
        pct_desde_celda = Decimal("0")
        for campo, idx in mapa.items():
            if 0 <= idx < len(cells):
                valor = cells[idx]
                if campo == "monto_comision":
                    pm = _PORCENTAJE_RE.search(str(valor))
                    if pm:
                        pct_desde_celda = _to_decimal(pm.group(1))
                        valor_limpio = _PORCENTAJE_RE.sub("", str(valor)).strip()
                        valor = valor_limpio if valor_limpio else valor
                nueva[campo] = valor
        if pct_desde_celda > 0 and (
            nueva["porcentaje_comision"] == 0 or _to_decimal(nueva["porcentaje_comision"]) == 0
        ):
            nueva["porcentaje_comision"] = pct_desde_celda

        # === FIX 3: mezclar con parser por patrones para rellenar VACÍOS ===
        backup = parsear_fila_por_patrones(cells)
        if backup:
            for k in ("tipo_doc", "doc_legal", "cliente", "nro_documento", "identificacion"):
                actual = str(nueva.get(k, "")).strip()
                if actual == "" or actual == "0":
                    relleno = str(backup.get(k, "")).strip()
                    if relleno and relleno != "0":
                        nueva[k] = relleno
            # Si aún no hay porcentaje pero backup sí lo tiene
            if _to_decimal(nueva.get("porcentaje_comision")) == 0 and _to_decimal(backup.get("porcentaje_comision")) > 0:
                nueva["porcentaje_comision"] = backup["porcentaje_comision"]

        tiene_fecha = bool(str(nueva.get("fecha", "")).strip())
        tiene_monto = (
            _to_decimal(nueva.get("monto_doc")) > 0
            or _to_decimal(nueva.get("monto_comision")) > 0
        )
        tiene_campos_clave = tiene_fecha or tiene_monto
        tiene_solo_texto = (
            not tiene_campos_clave
            and (
                str(nueva.get("tipo_doc", "")).strip()
                or str(nueva.get("cliente", "")).strip()
                or str(nueva.get("nro_documento", "")).strip()
                or str(nueva.get("doc_legal", "")).strip()
                or str(nueva.get("identificacion", "")).strip()
            )
        )

        if tiene_solo_texto:
            if pre_acum is not None:
                _mergear_en(pre_acum, nueva)
                # También mergear campos numéricos/documentos (nro_doc/doc_legal/id)
                for k in ("nro_documento", "doc_legal", "identificacion"):
                    if not str(pre_acum.get(k, "")).strip() and str(nueva.get(k, "")).strip():
                        pre_acum[k] = str(nueva[k]).strip()
            elif acumulada is not None:
                _mergear_en(acumulada, nueva)
                for k in ("nro_documento", "doc_legal", "identificacion"):
                    if not str(acumulada.get(k, "")).strip() and str(nueva.get(k, "")).strip():
                        acumulada[k] = str(nueva[k]).strip()
            else:
                pre_acum = nueva
            continue

        if tiene_campos_clave and pre_acum is not None:
            _mergear_en(nueva, pre_acum)
            for k in ("nro_documento", "doc_legal", "identificacion"):
                if not str(nueva.get(k, "")).strip() and str(pre_acum.get(k, "")).strip():
                    nueva[k] = str(pre_acum[k]).strip()
            pre_acum = None

        if (
            acumulada is not None
            and not tiene_campos_clave
            and (str(nueva.get("tipo_doc", "")).strip() or str(nueva.get("cliente", "")).strip() or str(nueva.get("nro_documento", "")).strip())
        ):
            _mergear_en(acumulada, nueva)
            for k in ("nro_documento", "doc_legal", "identificacion"):
                if not str(acumulada.get(k, "")).strip() and str(nueva.get(k, "")).strip():
                    acumulada[k] = str(nueva[k]).strip()
            continue

        _commit(acumulada)
        acumulada = nueva
    _commit(pre_acum)
    _commit(acumulada)
    return out


def _es_encabezado(cells) -> bool:
    joined = " ".join(cells).lower()
    return any(k in joined for k in _HEADER_TOKENS)


def _es_total(cells) -> bool:
    joined = " ".join(cells).lower()
    if "totales" in joined or "total sin impuestos" in joined or "total igv" in joined or "total a cobrar" in joined:
        return True
    return False


def _extraer_por_coordenadas(page) -> List[Dict[str, Any]]:
    palabras = page.extract_words(keep_blank_chars=False, x_tolerance=2, y_tolerance=3)
    if not palabras:
        return []

    def _y(p):
        return (p["top"] + p["bottom"]) / 2

    palabras_ordenadas = sorted(palabras, key=lambda p: (_y(p), p["x0"]))

    filas_agrupadas: List[List[Any]] = []
    tol_y = 10.0
    for p in palabras_ordenadas:
        yp = _y(p)
        puesta = False
        for fila in filas_agrupadas:
            if abs(fila[0] - yp) <= tol_y:
                fila[1].append(p)
                puesta = True
                break
        if not puesta:
            filas_agrupadas.append([yp, [p]])

    grupos_texto = []
    for y_ref, palabras_fila in filas_agrupadas:
        if not palabras_fila:
            continue
        palabras_fila.sort(key=lambda p: (p["x0"], p["top"]))
        raw_ts = [p["text"].strip() for p in palabras_fila if p["text"].strip()]

        # === PEGADO INTELIGENTE DE TOKENS VERTICALES (misma X, 2 líneas) ===
        merged: List[str] = []
        i = 0
        while i < len(raw_ts):
            t = raw_ts[i]
            if i + 1 < len(raw_ts):
                nxt = raw_ts[i + 1]
                glued = None
                # 1) "CC-PF-SCTR-" + "003507623/1" o "F002-" + "02301677" (termina -, empieza dígito)
                #    PERO NO pegar guion-suelto "-" con dígitos (es "RUC - 20604865655")
                if (
                    t.endswith("-")
                    and len(t.rstrip("-")) >= 2
                    and re.match(r"^[A-Z0-9]", nxt)
                    and not nxt.startswith("-")
                    and not (len(t) == 1 and t == "-" and re.match(r"^\d{8,}", nxt))
                ):
                    glued = t + nxt
                # 2) "(23.00" + "%)"  →  "(23.00 %)"
                if glued is None and t.startswith("(") and re.match(r"\d", t.lstrip("(")) and (nxt == "%)" or nxt == "%"):
                    glued = t + " " + nxt
                if glued is not None:
                    merged.append(glued)
                    i += 2
                    continue
            merged.append(t)
            i += 1
        tokens = merged

        texto = " ".join(tokens).strip()
        if not texto:
            continue
        low = texto.lower()

        if _es_encabezado(tokens) or _es_total(tokens):
            continue
        if re.search(r"p[aá]gina\s+\d+\s+(de|/)\s+\d+", low):
            continue
        if low.startswith("liquidaci"):
            continue
        if re.match(r"^(broker|liquidaci[oó]n (n[uú]mero|fecha)|fecha y hora)", low):
            continue
        if low.startswith("broker:") or low.startswith("fecha y hora"):
            continue
        if re.match(r"^(calle|urb\.?|av(enida)?\.?|jir[oó]n|jr\.?) ", low):
            continue
        if low.startswith("calle ") or low.startswith("urb. ") or low.startswith("av. "):
            continue
        if not re.search(r"[A-Za-z]", texto):
            continue
        if re.fullmatch(r"[\d\s\.\,\:\-]+", texto):
            continue

        grupos_texto.append((y_ref, texto, tokens))

    salidas: List[Dict[str, Any]] = []
    ultima_con_fecha: Optional[Tuple[float, Dict[str, Any]]] = None

    for y_ref, texto, tokens in grupos_texto:
        tiene_fecha_here = bool(_FECHA_RE.search(texto))
        tiene_monto_here = bool(_MONTO_RE_F.search(texto) or _PORCENTAJE_RE.search(texto))

        if not tiene_fecha_here and not tiene_monto_here:
            es_garbage = True
            if len(tokens) >= 3:
                if any(k in texto for k in ("SCTR", "VIDA", "Salud", "SANITAS", "Sanitas", "CUOTA", "Cuota", "F002", "Boleta", "Factura", "CC-", "PF-")):
                    es_garbage = False
            if es_garbage:
                continue

        if not tiene_fecha_here and ultima_con_fecha is not None and abs(y_ref - ultima_con_fecha[0]) <= 22.0:
            raw_prev = ultima_con_fecha[1].get("_raw", texto)
            merged = raw_prev + " " + texto
            parsed = parsear_fila_por_patrones([merged])
            if parsed is not None:
                parsed["_raw"] = merged
                salidas[-1] = parsed
                ultima_con_fecha = (y_ref, parsed)
                continue

        parsed = parsear_fila_por_patrones([texto])
        if parsed is None:
            continue
        parsed["_raw"] = texto
        salidas.append(parsed)
        if tiene_fecha_here:
            ultima_con_fecha = (y_ref, parsed)

    clean: List[Dict[str, Any]] = []
    for s in salidas:
        s.pop("_raw", None)
        clean.append(s)
    return clean


# ============================================================
#   NUEVO PARSER POR PATRONES (REGEX) — ORDEN INDEPENDIENTE
# ============================================================

def parsear_fila_por_patrones(celdas) -> Optional[Dict[str, Any]]:
    """
    Pega todas las celdas/tokens en un solo string y extrae cada campo con REGEX.
    Ventaja: no importa en qué columna X se haya imprimido, reconoce el PATRÓN.
    """
    out: Dict[str, Any] = {
        "fecha": "",
        "tipo_doc": "",
        "nro_documento": "",
        "doc_legal": "",
        "monto_doc": Decimal("0"),
        "monto_comision": Decimal("0"),
        "porcentaje_comision": Decimal("0"),
        "identificacion": "",
        "cliente": "",
    }

    raw_tokens: List[str] = []
    for c in celdas:
        if c is None:
            continue
        s = str(c).replace("\n", " ").replace("·", " ").strip()
        if not s:
            continue
        raw_tokens.extend(s.split())
    texto_global = " ".join(raw_tokens)
    if not texto_global.strip():
        return None

    # 1) FECHA
    fm = _FECHA_RE.search(texto_global)
    if fm:
        d, mo, a = fm.group(1), fm.group(2), fm.group(3)
        if len(a) == 2:
            a = "20" + a
        out["fecha"] = f"{int(d):02d}/{int(mo):02d}/{a}"
    else:
        return None

    # 2) PORCENTAJE (23.00 %)
    pm = _PORCENTAJE_RE.search(texto_global)
    if pm:
        try:
            out["porcentaje_comision"] = _round2(Decimal(pm.group(1)))
        except Exception:
            pass

    # 3) MONTOS — todos los números 99.99 (incluyendo miles 1.234.56)
    montos_todos: List[Decimal] = []
    spans_montos: List[Tuple[int, int, Decimal]] = []
    for m in _MONTO_RE_F.finditer(texto_global):
        try:
            v = _to_decimal(m.group(1))
            montos_todos.append(v)
            spans_montos.append((m.start(), m.end(), v))
        except Exception:
            pass
    montos_unicos = list(dict.fromkeys(montos_todos))
    # ordenamos los montos únicos de mayor a menor (monto doc > comisión)
    montos_desc = sorted(montos_unicos, reverse=True)

    # 4) Determinar Monto Doc y Comisión (usando porcentaje si está)
    md = Decimal("0")
    mc = Decimal("0")
    if out["porcentaje_comision"] > 0 and montos_unicos:
        pct = out["porcentaje_comision"] / Decimal("100")
        candidatos_md = []
        for v_md in montos_unicos:
            mc_esp = _round2(v_md * pct)
            coincide = False
            for v2 in montos_unicos:
                if abs(float(v2 - mc_esp)) < 0.011:
                    coincide = True
                    break
            if coincide:
                candidatos_md.append((v_md, mc_esp))
        if candidatos_md:
            candidatos_md.sort(key=lambda x: x[0], reverse=True)
            md, mc = candidatos_md[0]

    if md == 0 and mc == 0 and len(montos_desc) >= 2:
        # Heurística: monto doc = mayor, comisión = segundo mayor (80% de los casos)
        #   PERO: si el 2º/3º no es pareja del mayor con 23%, probar todas las parejas
        pares = []
        for i in range(len(montos_desc)):
            for j in range(len(montos_desc)):
                if i == j:
                    continue
                v_md, v_mc = montos_desc[i], montos_desc[j]
                if out["porcentaje_comision"] > 0:
                    esp = _round2(v_md * out["porcentaje_comision"] / Decimal("100"))
                    if abs(float(v_mc - esp)) < 0.02:
                        pares.append((abs(float(v_mc - esp)), v_md, v_mc))
                if v_mc <= v_md * Decimal("0.7") and v_mc > 0:
                    diff = abs(float(v_md * Decimal("0.23") - v_mc))
                    pares.append((diff, v_md, v_mc))
        if pares:
            pares.sort(key=lambda x: x[0])
            _, md, mc = pares[0]

    if md == 0 and mc == 0 and len(montos_desc) >= 2:
        md, mc = montos_desc[0], montos_desc[1]
    if md == 0 and len(montos_desc) >= 1:
        md = montos_desc[0]

    # Regla final SANITAS: si hay Monto Doc pero NO se halló Comisión, se asume 23%.
    if mc == 0 and md > 0:
        pct_def = out["porcentaje_comision"] if out["porcentaje_comision"] > 0 else Decimal("23.00")
        mc = _round2(md * pct_def / Decimal("100"))
        if out["porcentaje_comision"] == 0:
            out["porcentaje_comision"] = Decimal("23.00")

    out["monto_doc"] = _round2(md)
    out["monto_comision"] = _round2(mc)

    # 5) NRO DOCUMENTO principal — puede ser 2, 3 o 4 segmentos:
    #    CC-PF-SCTR-003507623/1, PF-SCTR-003780149, F002-02471469
    nros_doc: List[str] = []
    for m in _NRO_DOC_RE.finditer(texto_global):
        n = m.group(1).strip("-")
        if re.fullmatch(r"F\d{3}-[A-Z0-9\-]{3,}", n):
            continue  # es doc legal (Sunat), no documento de póliza
        nros_doc.append(n)

    # Quitar duplicados preservando orden
    seen = set()
    nros_doc_unique = []
    for n in nros_doc:
        if n not in seen:
            seen.add(n)
            nros_doc_unique.append(n)
    nros_doc = nros_doc_unique

    # Prioridad: el que tenga más segmentos (CC-PF-SCTR > PF-SCTR > SCTR-...)
    nros_doc.sort(key=lambda n: (-n.count("-"), n))

    if nros_doc:
        out["nro_documento"] = nros_doc[0]
        # Si hay más de 1 documento póliza, unir con /
        if len(nros_doc) > 1 and not out["doc_legal"]:
            if not any(d in ("SCTR", "VIDA", "SALUD") for d in nros_doc[1:3]):
                # nros_doc[1:] podría ser doc legal? es Fxxx-?
                pass

    # 6) DOC LEGAL (F002-XXXXX / B001-XXXXX / 001-...-XXXX) — separado
    codigos_sunat: List[str] = []
    for m in _CODIGO_SUNAT_RE.finditer(texto_global):
        c = m.group(1).strip("-")
        if c == out["nro_documento"]:
            continue
        # Además no debe ser un documento SCTR/Póliza
        if any(k in c for k in ("SCTR", "VIDA", "SALUD", "CC-")):
            # lo registramos como póliza, no como doc legal
            if not out["nro_documento"]:
                out["nro_documento"] = c
            continue
        codigos_sunat.append(c)
    # Quitar duplicados preservando orden
    seen = set()
    cods_uniq = []
    for c in codigos_sunat:
        if c not in seen:
            seen.add(c)
            cods_uniq.append(c)
    if cods_uniq and not out["doc_legal"]:
        out["doc_legal"] = cods_uniq[0]

    # === NORMALIZACIÓN NRO DOCUMENTO: quitar prefijo "CC-" y sufijo "/N" ===
    #   CC-PF-SCTR-003507623/1  →  PF-SCTR-003507623
    if out["nro_documento"]:
        nd = out["nro_documento"]
        if nd.upper().startswith("CC-"):
            nd = nd[3:]
        nd = re.sub(r"\/\d+\s*$", "", nd)
        out["nro_documento"] = nd.strip("-")

    # 7) IDENTIFICACIÓN RUC / DNI — 11 dígitos (RUC 20xx / 10xx) o 8 dígitos
    rucs: List[str] = []
    for m in _RUC_RE.finditer(texto_global):
        r = m.group(1)
        if len(r) == 11 and r[:2] in ("20", "10", "17", "15", "18"):
            rucs.append(r)
        if len(r) == 8:
            rucs.append(r)
    # Quitar montos o códigos F002 que colaron
    rucs2 = []
    for r in rucs:
        if any(r in cod for cod in (out["nro_documento"], out["doc_legal"])):
            continue
        rucs2.append(r)
    rucs2 = list(dict.fromkeys(rucs2))
    if rucs2:
        out["identificacion"] = rucs2[0]

    # 8) TIPO DE DOCUMENTO — tokens que empiecen con "Cuota", "Proforma", "Factura",
    #    "Boleta", "Sanitas", "Perú S.A.", etc. NO incluya RUC, doc legal ni montos
    usado = set()
    usado.add(out["fecha"])
    usado.add(out["nro_documento"])
    usado.add(out["doc_legal"])
    usado.add(out["identificacion"])
    for _, _, v in spans_montos:
        usado.add(f"{v:.2f}")
        usado.add(f"{v:,.2f}")
    usado_low = {x.lower() for x in usado if x}
    tipo_tokens: List[str] = []
    for tok in raw_tokens:
        if not tok:
            continue
        low = tok.lower().strip(".,-()")
        if any(low == u for u in usado_low):
            continue
        if any(u in low for u in usado_low if u):
            continue
        if _MONTO_RE_F.fullmatch(tok.replace(",", "")):
            continue
        if re.fullmatch(r"[0-9\(\)\.\% ]+", low):
            continue
        if _FECHA_RE.fullmatch(tok):
            continue
        if low.startswith("ruc") or low == "dni" or low == "nro":
            continue
        if any(k in low for k in (
            "cuota", "proforma", "factura", "boleta", "sanitas", "nota de",
            "liquidaci", "eps", "sctrvida", "sctr", "vida", "salud", "perú",
            "peru", "s.a.", "s.a",
        )):
            tipo_tokens.append(tok)
        if tok in ("Sanitas", "Perú", "Peru", "CUOTA", "Cuota", "SCTR", "VIDA", "SALUD", "EPS"):
            if tok not in tipo_tokens:
                tipo_tokens.append(tok)
    # Limitar a 10 tokens para incluir "Sanitas Perú S.A." completo sin mezclar cliente
    out["tipo_doc"] = " ".join(tipo_tokens[:10]).strip(" .,-–—/:;()")

    # 9) CLIENTE — Algoritmo robusto basado en tokens (no en _quitar frágil)
    #    Construimos un SET de "bloqueados" = todo lo que NO es cliente.
    blocked: set = set()
    for b in (out["fecha"], out["nro_documento"], out["doc_legal"], out["identificacion"]):
        if b:
            blocked.add(b)
            blocked.add(b.strip("-"))
    for _, _, v in spans_montos:
        blocked.add(f"{v:.2f}")
        blocked.add(f"{v:,.2f}")
        blocked.add(str(v))
    for tok in tipo_tokens:
        blocked.add(tok)
        blocked.add(tok.strip(".,-()"))
    blocked_low = {x.lower() for x in blocked if x}

    # Buscamos el índice donde TERMINA el bloque "RUC - XXXXXXXXXX" (cliente empieza DESPUÉS)
    idx_ruc_end = -1
    for i, tok in enumerate(raw_tokens):
        low = tok.lower().strip(".,-():;")
        if low in ("ruc", "dni") and idx_ruc_end == -1:
            if i + 2 < len(raw_tokens):
                idx_ruc_end = i + 2
            continue

    cliente_tokens: List[str] = []
    for i, tok in enumerate(raw_tokens):
        if not tok:
            continue
        # Antes del fin de RUC: skippeamos
        if idx_ruc_end > 0 and i <= idx_ruc_end:
            continue
        t_strip = tok.strip(".,-–—/:;()%")
        t_low = t_strip.lower()
        if not t_strip:
            continue
        # Filtros básicos
        if not re.search(r"[A-Za-zÑñÁÉÍÓÚáéíóú0-9&]", t_strip):
            continue
        if re.fullmatch(r"[0-9\(\)\.\%\, ]+", t_strip):
            continue
        if _FECHA_RE.fullmatch(t_strip):
            continue
        if _MONTO_RE_F.fullmatch(t_strip.replace(",", "")):
            continue
        if t_low in blocked_low or t_strip in blocked:
            continue
        if any(t_low == u for u in blocked_low):
            continue
        if any(u and u in t_low for u in blocked_low if len(u) >= 3):
            continue
        if t_low in ("ruc", "dni", "nro", "s/", "$"):
            continue
        # Stop words: cortamos cuando aparecen y hay suficientes tokens
        if t_low in ("calle", "urbanizacion", "urb", "avenida", "av",
                     "jiron", "jr.", "lima", "perú", "peru") and len(cliente_tokens) >= 3:
            break
        cliente_tokens.append(tok)

    raw_cli = " ".join(cliente_tokens).strip(" .,-–—/:;()%")

    # === LIMPIEZA FINAL DE RUC/DOCUMENTOS ID PEGADOS ===
    for doc_val in (out["identificacion"], out["nro_documento"], out["doc_legal"]):
        if not doc_val:
            continue
        raw_cli = re.sub(r"[\s\-\–\—\(\)\%\.\,]+" + re.escape(doc_val) + r"[\s\-\–\—\(\)\%\.\,]+", " ", raw_cli)
        raw_cli = re.sub(re.escape(doc_val), " ", raw_cli)

    # === LIMPIEZA TOTAL: 1er carácter VÁLIDO hasta el último válido ===
    m_first = re.search(r"[A-Za-z0-9ÑñÁÉÍÓÚáéíóú&]", raw_cli)
    if m_first:
        raw_cli = raw_cli[m_first.start():]
    m_last = re.search(r"[A-Za-z0-9ÑñÁÉÍÓÚáéíóú&]", raw_cli[::-1])
    if m_last:
        raw_cli = raw_cli[:len(raw_cli) - m_last.start()]
    raw_cli = re.sub(r"\s{2,}", " ", raw_cli).strip()
    out["cliente"] = raw_cli

    # Si el cliente se quedó demasiado corto: intentar unir desde las celdas últimas del raw_tokens
    if len(out["cliente"].split()) < 2 and len(raw_tokens) >= 6:
        usado_set_low = set(x.lower() for x in usado if x)
        extra = []
        for tok in raw_tokens:
            if tok.lower() in usado_set_low:
                continue
            low = tok.lower().strip(".,()")
            if _MONTO_RE_F.fullmatch(tok.replace(",", "")):
                continue
            if _FECHA_RE.fullmatch(tok):
                continue
            if low in ("ruc", "dni", "nro"):
                continue
            extra.append(tok)
        # cliente son los últimos tokens
        if len(extra) >= 2:
            prop = " ".join(extra[max(0, len(extra) - 8):]).strip()
            if prop and not out["cliente"]:
                out["cliente"] = prop

    # Validaciones mínimas: debe haber monto doc o comisión o algún doc identificador
    if out["monto_doc"] == 0 and out["monto_comision"] == 0:
        return None
    if not out["nro_documento"] and not out["doc_legal"] and not out["cliente"]:
        return None
    return out


# ============================================================
#   COMPONENTE TKINTER
# ============================================================

# Campos de fecha con mascara y calendario nativo (sin dependencias externas).
def _fecha_con_barras(digitos):
    return '/'.join(digitos[i:j] for i, j in ((0, 2), (2, 4), (4, 8)) if digitos[i:j]) + ('/' if len(digitos) in (2, 4) else '')


class _EntradaFecha(ttk.Entry):
    def __init__(self, master, variable, **kwargs):
        super().__init__(master, textvariable=variable, **kwargs)
        self.variable = variable
        self.bind('<KeyPress>', self._tecla)
        self.bind('<<Paste>>', self._pegar)
        self.bind('<FocusOut>', self._normalizar)

    def _normalizar(self, _event=None):
        texto = self.get()
        try:
            valor = datetime.strptime(texto, '%d/%m/%Y').date()
        except ValueError:
            return
        self.variable.set(valor.strftime('%d/%m/%Y'))

    def _posiciones(self):
        texto = self.get()
        inicio = self.index('sel.first') if self.selection_present() else self.index('insert')
        fin = self.index('sel.last') if self.selection_present() else inicio
        return (''.join(c for c in texto if c in '0123456789'),
                sum(c in '0123456789' for c in texto[:inicio]),
                sum(c in '0123456789' for c in texto[:fin]))

    def _escribir(self, digitos, cursor):
        texto = _fecha_con_barras(digitos)
        self.variable.set(texto)
        posicion = 0
        n = 0
        while posicion < len(texto) and (n < cursor or texto[posicion] == '/'):
            n += texto[posicion] != '/'
            posicion += 1
        self.selection_clear()
        self.icursor(posicion)

    def _tecla(self, event):
        if event.state & 0x4 or event.state & 0x8:  # atajos Ctrl/Alt
            return
        tecla, char = event.keysym, event.char
        if tecla in ('BackSpace', 'Delete'):
            digitos, a, b = self._posiciones()
            if a == b:
                if tecla == 'BackSpace':
                    a = max(0, a - 1)
                else:
                    b = min(len(digitos), b + 1)
            self._escribir(digitos[:a] + digitos[b:], a)
            return 'break'
        if char and char in '0123456789':
            digitos, a, b = self._posiciones()
            nuevo = digitos[:a] + char + digitos[b:]
            if len(nuevo) <= 8:
                self._escribir(nuevo, a + 1)
            return 'break'
        if char and char.isprintable():
            return 'break'  # las barras se generan solas

    def _pegar(self, _event=None):
        try:
            texto = self.clipboard_get().strip()
        except tk.TclError:
            return 'break'
        for formato in ('%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d'):
            try:
                fecha = datetime.strptime(texto, formato)
                self._escribir(fecha.strftime('%d%m%Y'), 8)
                return 'break'
            except ValueError:
                pass
        if re.fullmatch(r'[0-9]{1,8}', texto):
            digitos, a, b = self._posiciones()
            nuevo = digitos[:a] + texto + digitos[b:]
            if len(nuevo) <= 8:
                self._escribir(nuevo, a + len(texto))
        return 'break'


def _icono_calendario(master):
    img = tk.PhotoImage(master=master, width=16, height=16)
    img.put('#475569', to=(1, 3, 15, 15))
    img.put('#ffffff', to=(2, 7, 14, 14))
    for x in (4, 10):
        img.put('#475569', to=(x, 1, x + 2, 5))
    for y in (8, 11):
        for x in (4, 7, 10):
            img.put('#64748b', to=(x, y, x + 2, y + 2))
    return img


def _abrir_calendario_fecha(entrada, variable):
    import calendar
    meses = ('Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre')
    hoy = date.today()
    try:
        seleccionada = datetime.strptime(variable.get(), '%d/%m/%Y').date()
    except ValueError:
        seleccionada = None
    inicial = seleccionada or hoy
    ventana = tk.Toplevel(entrada)
    ventana.withdraw()
    ventana.title('Seleccionar fecha')
    ventana.transient(entrada.winfo_toplevel())
    ventana.resizable(False, False)
    marco = ttk.Frame(ventana, padding=10)
    marco.pack(fill='both', expand=True)
    cab = ttk.Frame(marco)
    cab.pack(fill='x', pady=(0, 8))
    mes = tk.StringVar(value=meses[inicial.month - 1])
    anio = tk.StringVar(value=str(inicial.year))
    dias = ttk.Frame(marco)
    def cerrar():
        ventana.destroy()
        if entrada.winfo_exists():
            entrada.focus_set()
    def elegir(fecha):
        variable.set(f'{fecha.day:02d}/{fecha.month:02d}/{fecha.year:04d}')
        cerrar()
    def periodo():
        try:
            y = int(anio.get())
            if 1 <= y <= 9999:
                return y, meses.index(mes.get()) + 1
        except ValueError:
            pass
        return None
    def dibujar(_event=None):
        p = periodo()
        if not p:
            return
        y, m = p
        for widget in dias.winfo_children():
            widget.destroy()
        for col, nombre in enumerate(('Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sa', 'Do')):
            ttk.Label(dias, text=nombre, anchor='center').grid(row=0, column=col, sticky='ew', pady=(0, 4))
        for fila, semana in enumerate(calendar.Calendar().monthdayscalendar(y, m), 1):
            for col, dia in enumerate(semana):
                if not dia:
                    continue
                fecha = date(y, m, dia)
                destacado = fecha == seleccionada or fecha == hoy
                tk.Button(dias, text=str(dia), width=3, relief='flat', cursor='hand2',
                          bg='#2563eb' if fecha == seleccionada else '#dbeafe' if destacado else '#ffffff',
                          fg='#ffffff' if fecha == seleccionada else '#1e293b',
                          activebackground='#bfdbfe', command=lambda f=fecha: elegir(f)).grid(row=fila, column=col, padx=1, pady=1)
    def mover(delta):
        p = periodo() or (inicial.year, inicial.month)
        y, m = p
        indice = (y - 1) * 12 + m - 1 + delta
        if 0 <= indice < 9999 * 12:
            y, m = divmod(indice, 12)
            anio.set(str(y + 1))
            mes.set(meses[m])
            dibujar()
    ttk.Button(cab, text='‹', width=3, command=lambda: mover(-1)).pack(side='left')
    combo = ttk.Combobox(cab, textvariable=mes, values=meses, state='readonly', width=12)
    combo.pack(side='left', padx=4)
    combo.bind('<<ComboboxSelected>>', dibujar)
    spin = ttk.Spinbox(cab, from_=1, to=9999, textvariable=anio, width=5, command=dibujar)
    spin.pack(side='left', padx=(0, 4))
    spin.bind('<Return>', dibujar)
    spin.bind('<FocusOut>', dibujar)
    ttk.Button(cab, text='›', width=3, command=lambda: mover(1)).pack(side='left')
    dias.pack(fill='x')
    pie = ttk.Frame(marco)
    pie.pack(fill='x', pady=(8, 0))
    ttk.Button(pie, text='Hoy', command=lambda: elegir(hoy)).pack(side='left')
    ttk.Button(pie, text='Cancelar', command=cerrar).pack(side='right')
    ventana.protocol('WM_DELETE_WINDOW', cerrar)
    ventana.bind('<Escape>', lambda _e: cerrar())
    dibujar()
    ventana.update_idletasks()
    x = max(0, min(entrada.winfo_rootx(), ventana.winfo_screenwidth() - ventana.winfo_reqwidth() - 10))
    y = entrada.winfo_rooty() + entrada.winfo_height() + 3
    if y + ventana.winfo_reqheight() > ventana.winfo_screenheight() - 35:
        y = max(0, entrada.winfo_rooty() - ventana.winfo_reqheight() - 5)
    ventana.geometry(f'+{x}+{y}')
    ventana.deiconify()
    ventana.wait_visibility()
    ventana.grab_set()
    combo.focus_set()
    return ventana


class TableroFacturacion(tk.Frame):
    SANITAS_COLUMNS = (
        ("compania", "Compañía", 150),
        ("ruc", "Ruc", 110),
        ("contratante", "Contratante", 220),
        ("contrato", "Contrato", 120),
        ("fecha_emision", "Fecha Emisión", 105),
        ("documento", "Documento", 170),
        ("inicio_vigencia", "Inicio Vigencia", 105),
        ("fin_vigencia", "Fin Vigencia", 105),
        ("fecha_comprobante", "Fecha Comprobante", 120),
        ("comprobante", "Comprobante", 120),
        ("fecha_vencimiento", "Fecha Vencimiento", 120),
        ("estado_pago", "Estado Pago", 100),
        ("fecha_pago", "Fecha Pago", 100),
        ("cip", "CIP", 80),
        ("importe_original", "Importe Original", 120, "moneda"),
        ("importe_abonado", "Importe Abonado", 120, "moneda"),
        ("saldo", "Saldo", 100, "moneda"),
        ("regla_validacion", "Regla", 170),
    )
    # EPS conserva Producto, Estado y Proforma sin confundirlos con Compañía.
    EPS_COLUMNS = (
        ("producto", "Producto", 150),
        *SANITAS_COLUMNS[1:4],
        ("estado", "Estado", 110),
        SANITAS_COLUMNS[4],
        ("documento", "Proforma", 170),
        *SANITAS_COLUMNS[6:],
    )
    CRECER_COLUMNS = (
        ("correlativo", "CORRELATIVO", 95),
        ("producto", "PRODUCTO", 160),
        ("movimiento", "MOVIMIENTO", 130),
        ("poliza", "PÓLIZA", 150),
        ("contratante", "CONTRATANTE", 240),
        ("fecha_registro", "FECHA DE REGISTRO", 125),
        ("prima_total", "PRIMA TOTAL", 120, "moneda"),
        ("medio_pago", "MEDIO DE PAGO", 130),
        ("nro_comprobante", "NRO DE COMPROBANTE", 150),
        ("codigo_pago", "CÓDIGO DE PAGO", 130),
        ("estado_pago", "ESTADO DE PAGO", 120),
        ("fecha_pago", "FECHA DE PAGO", 110),
        ("usuario", "USUARIO", 220),
        ("regla_validacion", "Regla", 170),
    )
    PROTECTA_COLUMNS = (
        ("compania", "Compañía", 150),
        ("ramo", "Ramo", 75),
        ("contrato", "Póliza", 120),
        ("contratante", "Contratante", 240),
        ("fecha_emision", "Fecha Emisión", 105),
        ("documento", "Documento", 135),
        ("comprobante", "Comprobante", 135),
        ("estado_lote", "Estado lote PDF", 110),
        ("importe_original", "Importe Original", 125, "moneda"),
        ("porcentaje_comision", "% Comisión", 100, "porcentaje"),
        ("monto_comision", "Comisión", 110, "moneda"),
        ("igv_protecta", "IGV", 100, "moneda"),
        ("total_protecta", "Total", 110, "moneda"),
        ("regla_validacion", "Regla", 170),
    )
    COLUMNS = SANITAS_COLUMNS

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self._editor: Optional[Tuple[ttk.Entry, str, int, str]] = None
        # _rows contiene la vista; _all_rows conserva todos los registros cargados.
        self._rows: List[Dict[str, Any]] = []
        self._all_rows: List[Dict[str, Any]] = []
        self._rango_fechas = (None, None)
        self._busqueda_job = None
        self._uid_counter = 0
        self._botones_accion: List[Tuple[tk.Button, str, str]] = []
        self._layout_job = None
        self._tree_height_actual = None
        self.COLUMNS = self.SANITAS_COLUMNS
        self._excel_formato_actual = "sanitas"
        self.configure(bg="#f1f5f9")
        self._construir()
        self.bind("<Configure>", self._programar_layout_responsivo)
        self.bind("<Map>", self._programar_layout_responsivo)

    def _construir(self):
        wrap = tk.Frame(self, bg="#ffffff", highlightbackground="#e2e8f0", highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=2, pady=2)
        inner = tk.Frame(wrap, bg="#ffffff")
        inner.pack(fill="both", expand=True, padx=10, pady=10)

        header = tk.Frame(inner, bg="#ffffff")
        header.pack(fill="x")
        self._crear_encabezado(header)

        filtros = tk.Frame(inner, bg="#ffffff")
        filtros.pack(fill="x", pady=(10, 0))
        self._construir_filtro_fechas(filtros)

        tot_row = tk.Frame(inner, bg="#ffffff")
        tot_row.pack(fill="x", pady=(12, 10))
        self._construir_totales(tot_row)

        ley_row = tk.Frame(inner, bg="#ffffff")
        ley_row.pack(fill="x", pady=(0, 8))
        self._construir_leyenda(ley_row)

        t_frame = tk.Frame(inner, bg="#ffffff")
        t_frame.pack(fill="both", expand=True, pady=(0, 8))
        self._construir_tabla(t_frame)

        self.lbl_estado = tk.Label(inner, text="Listo. Cargue un PDF para empezar →",
                                   bg="#ffffff", fg="#64748b", font=("Segoe UI", 9), anchor="w")
        self.lbl_estado.pack(fill="x")
        self.after(120, self._aplicar_layout_responsivo)

    def _crear_encabezado(self, parent):
        self._header_parent = parent
        parent.grid_columnconfigure(0, weight=1)

        title_box = tk.Frame(parent, bg="#ffffff")
        title_box.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_box,
            text="Gestión de Comisiones — Facturas",
            bg="#ffffff",
            fg="#0f172a",
            font=("Segoe UI", 15, "bold"),
        ).pack(anchor="w")
        self._lbl_subtitulo = tk.Label(
            title_box,
            text="Importe liquidaciones PDF de Sanitas, Crecer o Protecta.",
            bg="#ffffff",
            fg="#64748b",
            font=("Segoe UI", 10),
        )
        self._lbl_subtitulo.pack(anchor="w", pady=(2, 0))

        self._header_btns = tk.Frame(parent, bg="#ffffff")
        self._header_btns.grid(row=0, column=1, sticky="e")

        botones = [
            ("Exportar Excel", "Exportar", "#f97316", self._exportar_excel),
            ("Cargar PDF", "PDF", "#2563eb", self._cargar_pdf),
            ("Cargar Excel", "Excel", "#7c3aed", self._cargar_excel),
            ("Validar BD", "Validar", "#16a34a", self._validar_contra_bd),
            ("Nueva fila", "Nueva fila", "#0ea5e9", self._agregar_fila),
            ("Eliminar fila", "Eliminar", "#ef4444", self._eliminar_fila),
            ("Recalcular comisiones (23%)", "Recalcular (23%)", "#0f766e", self._recalcular_comisiones_23),
            ("Limpiar todo", "Limpiar", "#475569", self._limpiar),
        ]
        self._botones_accion.clear()
        for texto, texto_corto, color, cmd in botones:
            btn = self._mkbtn(self._header_btns, texto, color, cmd)
            self._botones_accion.append((btn, texto, texto_corto))

        self._panel_comparar = tk.Frame(parent, bg="#f0fdfa", highlightbackground="#99f6e4", highlightthickness=1)
        self._panel_comparar.grid(row=1, column=1, sticky="ne", padx=(10, 0), pady=(10, 0))
        tk.Label(self._panel_comparar, text="Conciliación de documentos", bg="#f0fdfa",
                 fg="#115e59", font=("Segoe UI", 10, "bold")).pack(padx=12, pady=(7, 2))
        self._mkbtn(self._panel_comparar, "Comparar PDF / Excel", "#0f766e", self._abrir_comparacion).pack(fill="x", padx=10, pady=(2, 4))
        tk.Label(self._panel_comparar, text="Verificar si el documento existe", bg="#f0fdfa",
                 fg="#475569", font=("Segoe UI", 8)).pack(padx=10, pady=(0, 7))

        parent.bind("<Configure>", self._programar_layout_responsivo)
        self.after_idle(self._aplicar_layout_responsivo)

    def _abrir_comparacion(self):
        from views.comparar_documentos import Documento, clave_documento, VentanaComparacion
        self._finalizar_busqueda_pendiente()
        self._cerrar_editor(commit=True)
        def documentos(filas):
            if self._excel_formato_actual == "crecer":
                # Este formato no tiene Documento; no confundir Póliza con Documento.
                return []
            return [Documento(str(r.get("documento", "")), f"Tabla, fila {i}",
                              str(r.get("comprobante") or r.get("doc_legal") or ""),
                              str(r.get("estado_pago") or ""),
                              r.get("importe_original"))
                    for i, r in enumerate(filas, 1) if clave_documento(r.get("documento"))]
        VentanaComparacion(self, documentos(self._rows), documentos(self._all_rows))

    def _construir_filtro_fechas(self, parent):
        barra = tk.Frame(parent, bg="#f8fafc", highlightbackground="#e2e8f0", highlightthickness=1)
        barra.pack(fill="x")
        controles = tk.Frame(barra, bg="#f8fafc")
        controles.grid(row=0, column=0, sticky="w", padx=8, pady=6)
        self._tipo_fecha_var = tk.StringVar(value="Fecha de emisión")
        self._fecha_desde = tk.StringVar()
        self._fecha_hasta = tk.StringVar()
        self._conteo_filtro = tk.StringVar(value="0 de 0 registros")
        self._selector_fecha = ttk.Combobox(
            controles, textvariable=self._tipo_fecha_var, state="readonly",
            values=("Fecha de emisión", "Inicio de vigencia", "Fecha comprobante", "Fecha de pago"),
            width=19, font=("Segoe UI", 9))
        self._selector_fecha.pack(side="left", padx=(0, 8))
        self._selector_fecha.bind("<<ComboboxSelected>>", self._cambiar_tipo_fecha)
        self._imagen_calendario = _icono_calendario(controles)
        for titulo, variable in (("Desde", self._fecha_desde), ("Hasta", self._fecha_hasta)):
            tk.Label(controles, text=titulo, bg="#f8fafc", fg="#475569",
                     font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
            entrada = _EntradaFecha(controles, variable, width=12, font=("Segoe UI", 9))
            entrada.pack(side="left", padx=(0, 2), ipady=3)
            entrada.bind("<Return>", lambda event: self._filtrar_fechas())
            ttk.Button(controles, image=self._imagen_calendario, takefocus=True,
                       command=lambda e=entrada, v=variable: _abrir_calendario_fecha(e, v)).pack(side="left", padx=(0, 9))
        self._mkbtn(controles, "Filtrar", "#2563eb", self._filtrar_fechas).pack(side="left", padx=(0, 5))
        self._mkbtn(controles, "Ver todos", "#64748b", self._quitar_filtro_fechas).pack(side="left")
        self._barra_filtros = barra
        self._controles_fechas = controles
        barra.grid_columnconfigure(1, weight=1)
        self._busqueda_var = tk.StringVar()
        self._titulo_busqueda = tk.StringVar(value="Documento / Comprobante")
        buscador = tk.Frame(barra, bg="#f8fafc")
        self._controles_busqueda = buscador
        buscador.grid(row=0, column=1, sticky="e", padx=8, pady=6)
        tk.Label(buscador, textvariable=self._titulo_busqueda, bg="#f8fafc", fg="#334155",
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
        self._entrada_busqueda = ttk.Entry(buscador, textvariable=self._busqueda_var,
                                          width=22, font=("Segoe UI", 9))
        self._entrada_busqueda.pack(side="left", ipady=3, padx=(0, 5))
        self._mkbtn(buscador, "Limpiar", "#64748b", self._limpiar_busqueda).pack(side="left")
        self._entrada_busqueda.bind("<Return>", self._buscar_ahora)
        self._entrada_busqueda.bind("<Escape>", lambda event: self._limpiar_busqueda())
        self._busqueda_var.trace_add("write", self._programar_busqueda)
        barra.bind("<Configure>", self._acomodar_buscador)
        info = tk.Frame(barra, bg="#f8fafc")
        info.grid(row=2, column=0, columnspan=2, sticky="ew", padx=8, pady=(0, 5))
        tk.Label(info, text="Formato: DD/MM/AAAA", bg="#f8fafc", fg="#64748b",
                 font=("Segoe UI", 8)).pack(side="left")
        tk.Label(info, textvariable=self._conteo_filtro, bg="#f8fafc", fg="#334155",
                 font=("Segoe UI", 9, "bold")).pack(side="right")

    def _acomodar_buscador(self, event):
        # En pantallas estrechas, el buscador baja a otra fila sin cortarse.
        ancho = self._controles_fechas.winfo_reqwidth() + self._controles_busqueda.winfo_reqwidth() + 36
        compacto = event.width < ancho
        destino = (1, 0, "w", 2) if compacto else (0, 1, "e", 1)
        actual = self._controles_busqueda.grid_info()
        if (actual.get("row"), actual.get("column"), actual.get("sticky"), actual.get("columnspan")) != destino:
            self._controles_busqueda.grid(row=destino[0], column=destino[1], sticky=destino[2], columnspan=destino[3])

    @staticmethod
    def _normalizar_busqueda(valor):
        # Permite buscar con o sin guiones, espacios y barras, sin alterar los datos.
        return re.sub(r"[^A-Z0-9]", "", str(valor or "").upper())

    def _coincide_busqueda(self, row, consulta):
        campos = ("poliza", "nro_comprobante") if self._excel_formato_actual == "crecer" else ("documento", "comprobante")
        return not consulta or any(consulta in self._normalizar_busqueda(row.get(campo)) for campo in campos)

    def _cancelar_busqueda_pendiente(self):
        if self._busqueda_job is not None:
            self.after_cancel(self._busqueda_job)
            self._busqueda_job = None

    def _programar_busqueda(self, *_args):
        self._cancelar_busqueda_pendiente()
        self._busqueda_job = self.after(250, self._buscar_ahora)

    def _buscar_ahora(self, _event=None):
        self._cancelar_busqueda_pendiente()
        self._cerrar_editor(commit=True)
        self._refrescar_vista_fechas()
        consulta = self._busqueda_var.get().strip()
        if consulta and not self._rows:
            mensaje = "No se encontraron documentos o comprobantes con esa búsqueda en el período seleccionado."
        elif consulta:
            mensaje = f"Búsqueda: {len(self._rows)} coincidencia(s)."
        else:
            mensaje = f"Mostrando {len(self._rows)} registros del período seleccionado."
        self.lbl_estado.configure(text=mensaje, fg="#059669" if self._rows else "#b45309")
        return "break"

    def _limpiar_busqueda(self):
        self._busqueda_var.set("")
        self._buscar_ahora()
        self._entrada_busqueda.focus_set()

    def _finalizar_busqueda_pendiente(self):
        if self._busqueda_job is not None:
            self._buscar_ahora()

    @staticmethod
    def _interpretar_fecha(valor):
        if isinstance(valor, datetime):
            return valor.date()
        if isinstance(valor, date):
            return valor
        texto = str(valor or "").strip()
        for formato in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y"):
            try:
                return datetime.strptime(texto, formato).date()
            except ValueError:
                pass
        # Algunas hojas incluyen hora junto a una fecha ISO o DD/MM/AAAA.
        if " " in texto or "T" in texto:
            try:
                return datetime.fromisoformat(texto).date()
            except ValueError:
                try:
                    return datetime.strptime(texto.split()[0], "%d/%m/%Y").date()
                except (ValueError, IndexError):
                    pass
        return None

    def _actualizar_conteo_filtro(self):
        self._conteo_filtro.set(f"{len(self._rows):,} de {len(self._all_rows):,} registros".replace(",", "."))

    def _reiniciar_filtro(self):
        self._rango_fechas = (None, None)
        self._fecha_desde.set("")
        self._fecha_hasta.set("")
        self._busqueda_var.set("")
        self._cancelar_busqueda_pendiente()

    def _filtrar_fechas(self):
        desde_texto, hasta_texto = self._fecha_desde.get().strip(), self._fecha_hasta.get().strip()
        desde = self._interpretar_fecha(desde_texto) if re.fullmatch(r"[0-9]{2}/[0-9]{2}/[0-9]{4}", desde_texto) else None
        hasta = self._interpretar_fecha(hasta_texto) if re.fullmatch(r"[0-9]{2}/[0-9]{2}/[0-9]{4}", hasta_texto) else None
        if (desde_texto and desde is None) or (hasta_texto and hasta is None):
            messagebox.showwarning("Fechas inválidas", "Ingrese fechas válidas en formato DD/MM/AAAA.", parent=self)
            return
        if desde and hasta and desde > hasta:
            messagebox.showwarning("Rango inválido", "La fecha Desde no puede ser posterior a Hasta.", parent=self)
            return
        self._cerrar_editor(commit=True)
        self._rango_fechas = (desde, hasta)
        self._refrescar_vista_fechas()
        self.lbl_estado.configure(text=f"Filtro aplicado: {len(self._rows)} de {len(self._all_rows)} registros.", fg="#059669" if self._rows else "#b45309")

    def _quitar_filtro_fechas(self):
        self._cerrar_editor(commit=True)
        self._reiniciar_filtro()
        self._refrescar_vista_fechas()
        self.lbl_estado.configure(text=f"Mostrando todos los registros: {len(self._rows)}.", fg="#64748b")

    def _campo_fecha_filtro(self):
        return {
            "Fecha de emisión": "fecha_emision",
            "Inicio de vigencia": "inicio_vigencia",
            "Fecha inicio (PDF)": "inicio_vigencia",
            "Fecha comprobante": "fecha_comprobante",
            "Fecha de pago": "fecha_pago",
            "Fecha de registro": "fecha_registro",
        }.get(self._tipo_fecha_var.get(), "fecha_emision")

    def _cambiar_tipo_fecha(self, _event=None):
        # Conserva el rango y actualiza la vista, sin alterar fechas ni registros.
        self._cerrar_editor(commit=True)
        self._refrescar_vista_fechas()
        self.lbl_estado.configure(text=f"Filtro: {self._tipo_fecha_var.get()} | {len(self._rows)} registros.", fg="#64748b")

    def _refrescar_vista_fechas(self):
        self._cancelar_busqueda_pendiente()
        desde, hasta = self._rango_fechas
        campo = self._campo_fecha_filtro()
        consulta = self._normalizar_busqueda(self._busqueda_var.get())
        visibles = []
        for row in self._all_rows:
            if not self._coincide_busqueda(row, consulta):
                continue
            if desde is not None or hasta is not None:
                fecha = self._interpretar_fecha(row.get(campo))
                if fecha is None or (desde and fecha < desde) or (hasta and fecha > hasta):
                    continue
            visibles.append(row)
        if len(visibles) == len(self._rows) and all(a is b for a, b in zip(visibles, self._rows)):
            self._refrescar_leyenda_desde_tags()
            self._actualizar_totales()
            return
        self._rows = visibles
        iids = self.tree.get_children()
        if iids:
            self.tree.delete(*iids)
        for row in self._rows:
            self._uid_counter += 1
            tag = row.get("estado_color", "")
            self.tree.insert("", "end", iid=f"r{self._uid_counter}", values=self._valores_tabla(row), tags=(tag,) if tag else ())
        self._refrescar_leyenda_desde_tags()
        self._actualizar_totales()

    def _mkbtn(self, parent, text, color, cmd):
        return tk.Button(parent, text=text, bg=color, fg="#ffffff",
                         font=("Segoe UI", 9, "bold"), relief="flat", bd=0,
                         cursor="hand2", activebackground="#1e293b", activeforeground="#ffffff",
                         padx=12, pady=7, command=cmd)

    def _programar_layout_responsivo(self, _event=None):
        if self._layout_job is not None:
            try:
                self.after_cancel(self._layout_job)
            except Exception:
                pass
        self._layout_job = self.after(80, self._aplicar_layout_responsivo)

    def _aplicar_layout_responsivo(self):
        self._layout_job = None
        ancho = self.winfo_width()
        alto = self.winfo_height()
        if ancho <= 1 or alto <= 1:
            return

        self._reordenar_encabezado(ancho)
        self._ajustar_altura_tabla(alto)

    def _reordenar_encabezado(self, ancho: int):
        if not hasattr(self, "_header_btns"):
            return

        compacto = ancho < 1360
        apilado = ancho < 1500
        columnas = 4 if ancho >= 1180 else 3

        self._header_btns.grid_forget()
        if apilado:
            self._header_btns.grid(row=1, column=0, sticky="w", pady=(10, 0))
        else:
            self._header_btns.grid(row=0, column=1, sticky="e")
        if ancho < 760:
            self._panel_comparar.grid(row=2, column=0, columnspan=2, sticky="w", padx=0, pady=(6, 0))
        else:
            self._panel_comparar.grid(row=1, column=1, columnspan=1, sticky="ne", padx=(10, 0), pady=(10, 0))

        wraplength = max(320, ancho - 120)
        self._lbl_subtitulo.configure(wraplength=wraplength)

        for btn, texto, texto_corto in self._botones_accion:
            btn.grid_forget()
            btn.configure(
                text=texto_corto if compacto else texto,
                font=("Segoe UI", 8 if compacto else 9, "bold"),
                padx=8 if compacto else 12,
                pady=5 if compacto else 7,
            )

        for idx, (btn, _, _) in enumerate(self._botones_accion):
            fila = idx // columnas if apilado else 0
            columna = idx % columnas if apilado else idx
            btn.grid(row=fila, column=columna, padx=3, pady=3, sticky="ew")

        max_columnas = columnas if apilado else len(self._botones_accion)
        for idx in range(max_columnas):
            self._header_btns.grid_columnconfigure(idx, weight=0)

    def _ajustar_altura_tabla(self, alto: int):
        if not hasattr(self, "tree"):
            return

        filas = max(5, min(18, int((alto - 365) / 28)))
        if filas != self._tree_height_actual:
            self.tree.configure(height=filas)
            self._tree_height_actual = filas

    def _construir_totales(self, parent):
        cards = [
            ("Total Monto Doc. s/imp.", "monto_doc_total", "#2563eb", "#eff6ff"),
            ("Total Comisión Broker", "comision_total", "#0891b2", "#ecfeff"),
            ("Total sin impuestos (Base IGV)", "base_igv", "#475569", "#f8fafc"),
            ("Total IGV (18%)", "igv_total", "#f59e0b", "#fffbeb"),
            ("Total a cobrar", "total_cobrar", "#16a34a", "#f0fdf4"),
        ]
        self._total_vars: Dict[str, tk.StringVar] = {}
        self._total_labels = {}
        for i, (label, key, color, bgcard) in enumerate(cards):
            card = tk.Frame(parent, bg="#e2e8f0")
            card.grid(row=0, column=i, padx=(0 if i == 0 else 6, 0), sticky="nsew")
            parent.grid_columnconfigure(i, weight=1)
            inner = tk.Frame(card, bg=bgcard)
            inner.pack(fill="both", expand=True, padx=1, pady=1)
            pad = tk.Frame(inner, bg=bgcard)
            pad.pack(fill="both", expand=True, padx=12, pady=10)
            self._total_labels[key] = tk.Label(pad, text=label, bg=bgcard, fg="#475569", font=("Segoe UI", 9))
            self._total_labels[key].pack(anchor="w")
            sv = tk.StringVar(value=f"{MONEDA} 0.00")
            self._total_vars[key] = sv
            tk.Label(pad, textvariable=sv, bg=bgcard, fg=color,
                     font=("Segoe UI", 16, "bold")).pack(anchor="w", pady=(4, 0))

    def _construir_leyenda(self, parent):
        wrap = tk.Frame(parent, bg="#f8fafc", highlightbackground="#e2e8f0", highlightthickness=1)
        wrap.pack(fill="x", padx=0, pady=0)
        inner = tk.Frame(wrap, bg="#f8fafc")
        inner.pack(fill="x", padx=10, pady=6)

        tk.Label(
            inner,
            text="Leyenda:",
            bg="#f8fafc", fg="#334155",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        reglas = [
            ("verde", COLOR_VERDE,    "#166534", "Recibo + Factura"),
            ("amarillo", COLOR_AMARILLO, "#92400e", "Solo hay Recibo"),
            ("rojo", COLOR_ROJO,     "#991b1b", "Sin Recibo ni Factura"),
            ("morado", COLOR_MORADO, "#6d28d9", "Anulados"),
        ]
        self._leyenda_vars: Dict[str, tk.StringVar] = {}
        for i, (key, bg, fg, texto) in enumerate(reglas):
            if i > 0:
                tk.Frame(inner, bg="#cbd5e1", width=1, height=18).pack(side="left", padx=10)
            item = tk.Frame(inner, bg="#f8fafc")
            item.pack(side="left", padx=(6 if i == 0 else 0, 0))
            cuadro = tk.Label(item, text="  ", bg=bg, fg=fg,
                              font=("Segoe UI", 9, "bold"),
                              highlightbackground=fg, highlightthickness=1, width=2)
            cuadro.pack(side="left")
            tk.Label(item, text=f" {texto} ", bg="#f8fafc", fg=fg,
                     font=("Segoe UI", 9)).pack(side="left")
            sv = tk.StringVar(value="(0)")
            self._leyenda_vars[key] = sv
            tk.Label(item, textvariable=sv, bg="#f8fafc", fg=fg,
                     font=("Segoe UI", 9, "bold")).pack(side="left")

    def _actualizar_leyenda_conteos(
        self,
        verde: int = 0,
        amarillo: int = 0,
        rojo: int = 0,
        morado: int = 0,
    ):
        if hasattr(self, "_leyenda_vars"):
            self._leyenda_vars["verde"].set(f"({verde})")
            self._leyenda_vars["amarillo"].set(f"({amarillo})")
            self._leyenda_vars["rojo"].set(f"({rojo})")
            self._leyenda_vars["morado"].set(f"({morado})")

    def _refrescar_leyenda_desde_tags(self):
        conteos = {
            "verde": 0,
            "amarillo": 0,
            "rojo": 0,
            "morado": 0,
        }
        for iid in self.tree.get_children():
            tags = self.tree.item(iid, "tags") or ()
            tag = str(tags[0]).strip().lower() if tags else ""
            if tag in conteos:
                conteos[tag] += 1

        self._actualizar_leyenda_conteos(
            conteos["verde"],
            conteos["amarillo"],
            conteos["rojo"],
            conteos["morado"],
        )

    def _texto_regla_validacion(
        self,
        estado_color: str,
        detalle: str = "",
    ) -> str:
        estado = str(estado_color or "").strip().lower()
        if self._excel_formato_actual == "crecer":
            mapping = {
                "verde": "Póliza + Comprobante",
                "amarillo": "Solo hay Póliza",
                "rojo": "Sin Póliza ni Comprobante",
                "morado": "Anulados",
            }
        else:
            mapping = {
                "verde": "Recibo + Factura",
                "amarillo": "Solo hay Recibo",
                "rojo": "Sin Recibo ni Factura",
                "morado": "Anulados",
            }
        if estado in mapping:
            return mapping[estado]
        if detalle:
            return str(detalle).strip()
        return "Pendiente de validar"

    def _es_columna_tipo(self, col_id: str, tipo_objetivo: str) -> bool:
        for item in self.COLUMNS:
            if item[0] == col_id:
                tipo = item[3] if len(item) > 3 else "text"
                return tipo == tipo_objetivo
        return False

    def _aplicar_columnas_treeview(self):
        cols = [c[0] for c in self.COLUMNS]
        self.tree.configure(columns=cols)

        for cid in list(self.tree["displaycolumns"]):
            try:
                self.tree.heading(cid, text="")
                self.tree.column(cid, width=0, stretch=False)
            except Exception:
                pass

        for item in self.COLUMNS:
            cid = item[0]
            text = item[1]
            width = item[2]
            align = item[3] if len(item) > 3 else "w"
            self.tree.heading(cid, text=text)
            anchor = "e" if align in ("moneda", "porcentaje", "e") else "w"
            self.tree.column(
                cid,
                width=width,
                anchor=anchor,
                stretch=False if cid != "contratante" else True,
            )

    def _cambiar_formato_excel(self, formato: str):
        columnas = (
            self.CRECER_COLUMNS
            if formato == "crecer"
            else self.PROTECTA_COLUMNS if formato == "protecta"
            else self.EPS_COLUMNS if formato == "eps"
            else self.SANITAS_COLUMNS
        )
        self._excel_formato_actual = formato
        self.COLUMNS = columnas
        self._lbl_subtitulo.configure(text="Protecta: Documento = Nro. Factura; importe original = Prima. Estado del lote no equivale a pago de prima." if formato == "protecta" else "Importe liquidaciones PDF de Sanitas, Crecer o Protecta.")
        self._total_labels["monto_doc_total"].configure(text="Total Prima (PDF)" if formato == "protecta" else "Total Monto Doc. s/imp.")
        self._cerrar_editor(commit=False)
        self._reiniciar_filtro()
        opciones_fecha = ("Fecha de registro", "Fecha de pago") if formato == "crecer" else ("Fecha de emisión",) if formato == "protecta" else (
            "Fecha de emisión", "Inicio de vigencia", "Fecha comprobante", "Fecha de pago")
        self._selector_fecha.configure(values=opciones_fecha)
        self._tipo_fecha_var.set(opciones_fecha[0])
        self._titulo_busqueda.set("Póliza / Comprobante" if formato == "crecer" else "Proforma / Comprobante" if formato == "eps" else "Documento / Comprobante")

        if hasattr(self, "tree"):
            for iid in list(self.tree.get_children()):
                self.tree.delete(iid)
            self._rows.clear()
            self._all_rows.clear()
            self._aplicar_columnas_treeview()
            self._actualizar_leyenda_conteos(0, 0, 0, 0)
            self._actualizar_totales()

    def _construir_tabla(self, parent):
        tv_frame = tk.Frame(parent, bg="#ffffff")
        tv_frame.pack(fill="both", expand=True)

        cols = [c[0] for c in self.COLUMNS]
        altura_inicial = max(10, min(16, int((self.winfo_toplevel().winfo_screenheight() - 310) / 28)))
        self.tree = ttk.Treeview(
            tv_frame,
            columns=cols,
            show="headings",
            selectmode="browse",
            height=altura_inicial,
        )
        self._tree_height_actual = altura_inicial

        self._aplicar_columnas_treeview()

        scrollbar_y = ttk.Scrollbar(tv_frame, orient="vertical", command=self.tree.yview)
        scrollbar_x = ttk.Scrollbar(tv_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", rowheight=24, font=("Segoe UI", 9), background="#ffffff",
                        fieldbackground="#ffffff", foreground="#0f172a", bordercolor="#e2e8f0")
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"),
                        background="#f8fafc", foreground="#334155", relief="flat",
                        bordercolor="#e2e8f0", padding=4)
        style.map("Treeview", background=[("selected", "#dbeafe")], foreground=[("selected", "#1e3a8a")])

        self.tree.tag_configure("verde", background=COLOR_VERDE, foreground="#166534")
        self.tree.tag_configure("amarillo", background=COLOR_AMARILLO, foreground="#92400e")
        self.tree.tag_configure("rojo", background=COLOR_ROJO, foreground="#991b1b")
        self.tree.tag_configure("morado", background=COLOR_MORADO, foreground="#6d28d9")

        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar_y.grid(row=0, column=1, sticky="ns")
        scrollbar_x.grid(row=1, column=0, sticky="ew")
        tv_frame.grid_rowconfigure(0, weight=1)
        tv_frame.grid_columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Delete>", lambda e: self._eliminar_fila())
        self.tree.bind("<Button-3>", lambda e: "break")

    # --- Acciones
    def _cargar_pdf(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="Seleccionar liquidación PDF (Sanitas / Crecer / Protecta)",
            filetypes=[("Archivos PDF", "*.pdf"), ("Todos los archivos", "*.*")],
        )
        if not path:
            return
        try:
            filas = extraer_tablas_sanitas(path)
        except Exception as e:
            messagebox.showerror("Error al leer PDF",
                                 f"No se pudo leer el PDF.\n\n{str(e)}\n\n{traceback.format_exc(limit=1)}",
                                 parent=self)
            return

        if not filas:
            messagebox.showwarning("Sin datos",
                                   "El PDF se leyó pero no se detectaron filas de detalle.\n"
                                   "Puede agregar filas manualmente con Nueva fila.",
                                   parent=self)
            self._actualizar_totales()
            return

        protecta = filas[0].get("_formato_pdf") == "protecta"
        self._cambiar_formato_excel("protecta" if protecta else "sanitas")
        if not protecta:
            self._selector_fecha.configure(values=("Inicio de vigencia",))
            self._tipo_fecha_var.set("Inicio de vigencia")
        for f in filas:
            self._append_row(f)

        self._actualizar_leyenda_conteos(0, 0, 0, 0)
        self._actualizar_totales()
        self.lbl_estado.configure(
            text=f"Importado: {len(filas)} filas desde {os.path.basename(path)}  |  Total registros: {len(self._rows)}" + (" | Protecta: Documento = Nro. Factura; Prima original; totales de detalle." if protecta else ""),
            fg="#059669")
        if protecta and filas[0].get("_aviso_totales"):
            messagebox.showwarning("Diferencia de totales del PDF", "Se conservaron los importes originales de cada fila.\n\n" + filas[0]["_aviso_totales"], parent=self)

    def _cargar_excel(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="Seleccionar estado de cuenta Excel",
            filetypes=[
                ("Archivos Excel", "*.xlsx *.xlsm"),
                ("Todos los archivos", "*.*"),
            ],
        )
        if not path:
            return

        try:
            from views.bill_sanitas_excel import extraer_estado_cuenta_sanitas
            from views.bill_crecer_excel import extraer_estado_cuenta_crecer

            filas_excel = []
            formato_excel = None
            errores = []

            try:
                filas_excel = extraer_estado_cuenta_sanitas(path)
                formato_excel = filas_excel[0].get("_formato_excel", "sanitas") if filas_excel else "sanitas"
            except Exception as exc_sanitas:
                errores.append(str(exc_sanitas))

            if formato_excel is None:
                try:
                    filas_excel = extraer_estado_cuenta_crecer(path)
                    formato_excel = "crecer"
                except Exception as exc_crecer:
                    errores.append(str(exc_crecer))

            if formato_excel is None:
                raise ValueError("\n\n".join(errores))
        except Exception as exc:
            messagebox.showerror(
                "Error al leer Excel",
                f"No se pudo leer el estado de cuenta.\n\n{exc}",
                parent=self,
            )
            return

        if not filas_excel:
            messagebox.showwarning(
                "Sin datos",
                "El archivo Excel no contiene filas de detalle.",
                parent=self,
            )
            return

        self._cambiar_formato_excel(formato_excel)

        if formato_excel in ("sanitas", "eps"):
            for fila_excel in filas_excel:
                importe_original = _to_decimal(
                    fila_excel.get("importe_original")
                    or fila_excel.get("importe")
                )
                importe_abonado = _to_decimal(
                    fila_excel.get("importe_abonado")
                )
                saldo = _to_decimal(
                    fila_excel.get("saldo")
                )
                self._append_row({
                    "compania": fila_excel.get("compania", ""),
                    "producto": fila_excel.get("producto", ""),
                    "estado": fila_excel.get("estado", ""),
                    "ruc": fila_excel.get("ruc", ""),
                    "contratante": fila_excel.get("contratante", ""),
                    "contrato": fila_excel.get("contrato", ""),
                    "fecha_emision": fila_excel.get("fecha_emision", ""),
                    "documento": fila_excel.get("documento", ""),
                    "inicio_vigencia": fila_excel.get("inicio_vigencia", ""),
                    "fin_vigencia": fila_excel.get("fin_vigencia", ""),
                    "fecha_comprobante": fila_excel.get("fecha_comprobante", ""),
                    "comprobante": fila_excel.get("comprobante", ""),
                    "fecha_vencimiento": fila_excel.get("fecha_vencimiento", ""),
                    "estado_pago": fila_excel.get("estado_pago", ""),
                    "fecha_pago": fila_excel.get("fecha_pago", ""),
                    "cip": fila_excel.get("cip", ""),
                    "importe_original": importe_original,
                    "importe_abonado": importe_abonado,
                    "saldo": saldo,
                    "fecha": (
                        fila_excel.get("inicio_vigencia", "")
                        or fila_excel.get("fecha_emision", "")
                    ),
                    "tipo_doc": fila_excel.get("compania", "") or fila_excel.get("producto", ""),
                    "nro_documento": fila_excel.get("documento", ""),
                    "nro_documento_validacion": (
                        fila_excel.get("documento_validacion", "")
                        or fila_excel.get("documento", "")
                    ),
                    "doc_legal": fila_excel.get("comprobante", ""),
                    "monto_doc": importe_original,
                    "monto_comision": Decimal("0"),
                    "porcentaje_comision": Decimal("0"),
                    "identificacion": fila_excel.get("ruc", ""),
                    "cliente": fila_excel.get("contratante", ""),
                })
        else:
            for fila_excel in filas_excel:
                prima_total = _to_decimal(fila_excel.get("prima_total"))
                self._append_row({
                    "usuario": fila_excel.get("usuario", ""),
                    "correlativo": fila_excel.get("correlativo", ""),
                    "producto": fila_excel.get("producto", ""),
                    "movimiento": fila_excel.get("movimiento", ""),
                    "poliza": fila_excel.get("poliza", ""),
                    "contratante": fila_excel.get("contratante", ""),
                    "fecha_registro": fila_excel.get("fecha_registro", ""),
                    "prima_total": prima_total,
                    "medio_pago": fila_excel.get("medio_pago", ""),
                    "nro_comprobante": fila_excel.get("nro_comprobante", ""),
                    "codigo_pago": fila_excel.get("codigo_pago", ""),
                    "estado_pago": fila_excel.get("estado_pago", ""),
                    "fecha_pago": fila_excel.get("fecha_pago", ""),
                    "fecha": fila_excel.get("fecha_registro", ""),
                    "tipo_doc": fila_excel.get("producto", ""),
                    "nro_documento": fila_excel.get("poliza", ""),
                    "nro_documento_validacion": fila_excel.get("poliza", ""),
                    "doc_legal": (
                        fila_excel.get("nro_comprobante", "")
                        or fila_excel.get("codigo_pago", "")
                    ),
                    "doc_legal_validacion": (
                        fila_excel.get("nro_comprobante", "")
                        or fila_excel.get("codigo_pago", "")
                    ),
                    "monto_doc": prima_total,
                    "monto_comision": Decimal("0"),
                    "porcentaje_comision": Decimal("0"),
                    "cliente": fila_excel.get("contratante", ""),
                })

        self._actualizar_leyenda_conteos(0, 0, 0, 0)
        self._actualizar_totales()
        self.lbl_estado.configure(
            text=(
                f"Importado ({formato_excel.title()}): {len(filas_excel)} filas desde "
                f"{os.path.basename(path)}  |  Total registros: {len(self._rows)}"
            ),
            fg="#059669",
        )

    def _exportar_excel(self):
        self._finalizar_busqueda_pendiente()
        if not self._rows:
            messagebox.showinfo(
                "Exportar Excel",
                "No hay filas para exportar.",
                parent=self,
            )
            return

        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill
        except ImportError:
            messagebox.showerror(
                "Exportar Excel",
                "Se requiere la librería 'openpyxl' para exportar a Excel.",
                parent=self,
            )
            return

        path = filedialog.asksaveasfilename(
            parent=self,
            title="Guardar reporte Excel",
            defaultextension=".xlsx",
            filetypes=[("Archivo Excel", "*.xlsx"), ("Todos los archivos", "*.*")],
            initialfile="reporte_liquidacion_protecta.xlsx" if self._excel_formato_actual == "protecta" else "reporte_facturacion.xlsx",
        )
        if not path:
            return

        headers = [item[1] for item in self.COLUMNS]
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Liquidación" if self._excel_formato_actual == "protecta" else "Facturación"
        worksheet.append(headers)

        for cell in worksheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="2563EB")

        columnas_monetarias = {
            item[0]
            for item in self.COLUMNS
            if len(item) > 3 and item[3] in ("moneda", "porcentaje")
        }

        for row in self._rows:
            valores_excel = []
            for item in self.COLUMNS:
                cid = item[0]
                if cid in columnas_monetarias:
                    valores_excel.append(
                        float(_to_decimal(row.get(cid)))
                    )
                else:
                    valores_excel.append(row.get(cid, ""))
            worksheet.append(valores_excel)

            tag = str(row.get("estado_color") or "").strip().lower()
            if tag == "verde":
                fill = PatternFill("solid", fgColor="DCFCE7")
            elif tag == "amarillo":
                fill = PatternFill("solid", fgColor="FEF3C7")
            elif tag == "rojo":
                fill = PatternFill("solid", fgColor="FEE2E2")
            elif tag == "morado":
                fill = PatternFill("solid", fgColor="EDE9FE")
            else:
                fill = None

            if fill is not None:
                for cell in worksheet[worksheet.max_row]:
                    cell.fill = fill

        for idx, item in enumerate(self.COLUMNS, start=1):
            cid = item[0]
            if cid not in columnas_monetarias:
                continue
            col_letter = worksheet.cell(
                row=1,
                column=idx,
            ).column_letter
            for cell in worksheet[col_letter][1:]:
                cell.number_format = '#,##0.00'
        for column_cells in worksheet.columns:
            column_letter = column_cells[0].column_letter
            worksheet.column_dimensions[column_letter].width = min(
                max(len(str(cell.value or "")) for cell in column_cells) + 2,
                35,
            )
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions

        try:
            workbook.save(path)
        except Exception as exc:
            messagebox.showerror(
                "Error al exportar",
                f"No se pudo guardar el archivo Excel.\n\n{exc}",
                parent=self,
            )
            return

        self.lbl_estado.configure(
            text=f"Exportado: {len(self._rows)} filas a {os.path.basename(path)}",
            fg="#059669",
        )
        messagebox.showinfo(
            "Exportación completada",
            f"Se exportaron {len(self._rows)} filas correctamente.",
            parent=self,
        )

    def _agregar_fila(self):
        # La fila nueva no tiene fecha: mostrar todo para permitir su edición.
        filtro_activo = any(self._rango_fechas) or bool(self._busqueda_var.get().strip())
        if filtro_activo:
            self._quitar_filtro_fechas()
        if self._excel_formato_actual == "crecer":
            fila = {
                "usuario": "",
                "correlativo": "",
                "producto": "",
                "movimiento": "",
                "poliza": "",
                "contratante": "",
                "fecha_registro": "",
                "prima_total": Decimal("0"),
                "medio_pago": "",
                "nro_comprobante": "",
                "codigo_pago": "",
                "estado_pago": "",
                "fecha_pago": "",
                "fecha": "",
                "tipo_doc": "",
                "nro_documento": "",
                "doc_legal": "",
                "monto_doc": Decimal("0"),
                "monto_comision": Decimal("0"),
                "porcentaje_comision": Decimal("0"),
                "cliente": "",
                "regla_validacion": "Pendiente de validar",
            }
        else:
            fila = {
                "compania": "SANITAS PERU S.A. - EPS",
                "ruc": "",
                "contratante": "",
                "contrato": "",
                "fecha_emision": "",
                "documento": "",
                "inicio_vigencia": "",
                "fin_vigencia": "",
                "fecha_comprobante": "",
                "comprobante": "",
                "fecha_vencimiento": "",
                "estado_pago": "",
                "fecha_pago": "",
                "cip": "",
                "importe_original": Decimal("0"),
                "importe_abonado": Decimal("0"),
                "saldo": Decimal("0"),
                "fecha": "",
                "tipo_doc": "SANITAS PERU S.A. - EPS",
                "nro_documento": "",
                "doc_legal": "",
                "monto_doc": Decimal("0"),
                "monto_comision": Decimal("0"),
                "porcentaje_comision": Decimal("23.00"),
                "identificacion": "",
                "cliente": "",
                "regla_validacion": "Pendiente de validar",
            }
        if self._excel_formato_actual == "protecta":
            fila.update(compania="PROTECTA SECURITY", tipo_doc="PROTECTA SECURITY", inicio_vigencia="", porcentaje_comision=Decimal("0"), igv_protecta=Decimal("0"), total_protecta=Decimal("0"))
        if self._excel_formato_actual == "eps":
            fila.update(compania="", tipo_doc="", producto="", estado="")
        self._append_row(fila)
        self._refrescar_leyenda_desde_tags()
        self._actualizar_totales()
        if filtro_activo:
            self.lbl_estado.configure(text="Filtros retirados para editar la nueva fila.", fg="#64748b")

    def _append_row(self, f: Dict[str, Any]):
        self._uid_counter += 1
        uid = f"r{self._uid_counter}"
        data = dict(f)
        data.setdefault("compania", data.get("tipo_doc", ""))
        data.setdefault("ruc", data.get("identificacion", ""))
        data.setdefault("contratante", data.get("cliente", ""))
        data.setdefault("contrato", "")
        data.setdefault("fecha_emision", data.get("fecha", ""))
        data.setdefault("documento", data.get("nro_documento", ""))
        data.setdefault(
            "documento_validacion",
            data.get("nro_documento_validacion", ""),
        )
        data.setdefault("inicio_vigencia", data.get("fecha", ""))
        data.setdefault("fin_vigencia", "")
        data.setdefault("fecha_comprobante", "")
        data.setdefault("comprobante", data.get("doc_legal", ""))
        data.setdefault("fecha_vencimiento", "")
        data.setdefault("estado_pago", "")
        data.setdefault("fecha_pago", "")
        data.setdefault("cip", "")
        data.setdefault("importe_original", data.get("monto_doc", Decimal("0")))
        data.setdefault("importe_abonado", Decimal("0"))
        data.setdefault("saldo", Decimal("0"))
        data.setdefault("estado_color", "")
        data.setdefault("detalle_validacion", "")
        data.setdefault("regla_validacion", "Pendiente de validar")

        data.setdefault("fecha", data.get("inicio_vigencia", ""))
        data.setdefault("tipo_doc", data.get("compania", ""))
        data.setdefault("nro_documento", data.get("documento", ""))
        data.setdefault(
            "nro_documento_validacion",
            data.get("documento_validacion", ""),
        )
        data.setdefault("doc_legal", data.get("comprobante", ""))
        data.setdefault("identificacion", data.get("ruc", ""))
        data.setdefault("cliente", data.get("contratante", ""))
        data.setdefault("usuario", "")
        data.setdefault("correlativo", "")
        data.setdefault("producto", data.get("tipo_doc", ""))
        data.setdefault("movimiento", "")
        data.setdefault("poliza", data.get("nro_documento", ""))
        data.setdefault("fecha_registro", data.get("fecha", ""))
        data.setdefault("prima_total", data.get("monto_doc", Decimal("0")))
        data.setdefault("medio_pago", "")
        data.setdefault("nro_comprobante", data.get("doc_legal", ""))
        data.setdefault("codigo_pago", "")

        data["importe_original"] = _round2(_to_decimal(data.get("importe_original")))
        data["importe_abonado"] = _round2(_to_decimal(data.get("importe_abonado")))
        data["saldo"] = _round2(_to_decimal(data.get("saldo")))
        data["prima_total"] = _round2(_to_decimal(data.get("prima_total")))
        data["monto_doc"] = data["importe_original"]
        if self._excel_formato_actual == "crecer":
            data["monto_doc"] = data["prima_total"]
        data["monto_doc"] = _round2(_to_decimal(data.get("monto_doc")))
        data["monto_comision"] = _round2(_to_decimal(data.get("monto_comision")))
        data["porcentaje_comision"] = _round2(_to_decimal(data.get("porcentaje_comision")))
        self._all_rows.append(data)
        self._rows.append(data)
        self.tree.insert("", "end", iid=uid, values=self._valores_tabla(data))

    def _eliminar_fila(self):
        self._finalizar_busqueda_pendiente()
        sel = self.tree.selection()
        if not sel:
            return
        if not messagebox.askyesno("Eliminar fila", f"¿Seguro que desea eliminar {len(sel)} fila(s)?", parent=self):
            return
        idxs = []
        for iid in sel:
            try:
                idx = self.tree.index(iid)
                idxs.append(idx)
            except Exception:
                pass
            try:
                self.tree.delete(iid)
            except Exception:
                pass
        for idx in sorted(idxs, reverse=True):
            if 0 <= idx < len(self._rows):
                row = self._rows.pop(idx)
                self._all_rows = [r for r in self._all_rows if r is not row]
        self._refrescar_leyenda_desde_tags()
        self._actualizar_totales()

    def _limpiar(self):
        if not self._all_rows:
            return
        if not messagebox.askyesno("Limpiar", "¿Borrar todos los registros cargados, incluidos los ocultos por el filtro?", parent=self):
            return
        for iid in list(self.tree.get_children()):
            self.tree.delete(iid)
        self._rows.clear()
        self._all_rows.clear()
        self._reiniciar_filtro()
        self._actualizar_leyenda_conteos(0, 0, 0, 0)
        self._actualizar_totales()
        self.lbl_estado.configure(text="Tabla limpiada.", fg="#64748b")

    def _recalcular_comisiones_23(self):
        self._finalizar_busqueda_pendiente()
        if self._excel_formato_actual == "protecta":
            messagebox.showinfo("Comisiones Protecta", "Se conservan las tasas e importes del PDF (incluidas notas de crédito). No corresponde aplicar 23% a todas las filas.", parent=self)
            return
        pct = Decimal("23.00")
        for iid, row in zip(self.tree.get_children(), self._rows):
            md = _to_decimal(row.get("monto_doc"))
            if md > 0:
                row["porcentaje_comision"] = pct
                row["monto_comision"] = _round2(md * pct / Decimal("100"))
                self.tree.item(iid, values=self._valores_tabla(row))
        self._refrescar_leyenda_desde_tags()
        self._actualizar_totales()
        self.lbl_estado.configure(text=f"Comisiones recalculadas al 23% sobre Monto Doc. ({len(self._rows)} filas).", fg="#0f766e")

    def _validar_contra_bd(self):
        self._finalizar_busqueda_pendiente()
        if not self._rows:
            messagebox.showinfo(
                "Validar BD",
                "No hay filas en la tabla para validar.\nCargue un PDF primero o agregue filas manualmente.",
                parent=self,
            )
            return

        self.lbl_estado.configure(text="Validando contra base de datos...", fg="#0284c7")
        self.update_idletasks()

        try:
            resultados, cant_existe, cant_no_existe = validar_filas_contra_bd(self._rows)
        except Exception as e:
            messagebox.showerror(
                "Error de validación",
                f"Ocurrió un error al validar contra la BD:\n\n{str(e)}\n\n{traceback.format_exc(limit=2)}",
                parent=self,
            )
            self.lbl_estado.configure(text="Error al validar.", fg="#dc2626")
            return

        iids = self.tree.get_children()
        cant_verde = 0
        cant_amarillo = 0
        cant_rojo = 0
        cant_morado = 0

        for i, res in enumerate(resultados):
            if i >= len(iids):
                break

            tag = str(res.get("estado_color") or "").strip().lower()
            if tag not in ("verde", "amarillo", "rojo", "morado"):
                tag = "rojo"
            self._rows[i]["estado_color"] = tag
            self._rows[i]["detalle_validacion"] = str(
                res.get("detalle") or ""
            ).strip()
            self._rows[i]["regla_validacion"] = self._texto_regla_validacion(
                tag,
                self._rows[i]["detalle_validacion"],
            )
            if tag == "morado":
                cant_morado += 1
            elif tag == "verde":
                cant_verde += 1
            elif tag == "amarillo":
                cant_amarillo += 1
            else:
                tag = "rojo"
                cant_rojo += 1

            self.tree.item(
                iids[i],
                values=self._valores_tabla(self._rows[i]),
                tags=(tag,),
            )

        self._actualizar_leyenda_conteos(
            cant_verde,
            cant_amarillo,
            cant_rojo,
            cant_morado,
        )

        total = len(self._rows)
        detalles_unicos = []
        if cant_verde > 0:
            detalles_unicos.append(f"Verde (R+F): {cant_verde}")
        if cant_amarillo > 0:
            detalles_unicos.append(f"Amarillo (R): {cant_amarillo}")
        if cant_rojo > 0:
            detalles_unicos.append(f"Rojo (---): {cant_rojo}")
        if cant_morado > 0:
            detalles_unicos.append(f"Morado (Anulados): {cant_morado}")
        resumen = "  |  ".join(detalles_unicos)

        if cant_rojo == 0 and cant_amarillo == 0 and cant_morado == 0:
            fg_estado = "#0f766e"
        elif cant_morado > 0:
            fg_estado = "#6d28d9"
        elif cant_rojo > 0:
            fg_estado = "#dc2626"
        else:
            fg_estado = "#b45309"

        self.lbl_estado.configure(
            text=f"Validación completada — {total} filas  |  {resumen}",
            fg=fg_estado,
        )

        if cant_rojo == 0 and cant_amarillo == 0 and cant_morado == 0:
            messagebox.showinfo(
                "Validación exitosa",
                f"Todas las {total} filas tienen RECIBO y FACTURA en la BD.\n"
                "Todas las filas están en VERDE.",
                parent=self,
            )
        else:
            detalles_msg = []
            if cant_verde > 0:
                detalles_msg.append(f"🟢 VERDE (Recibo + Factura): {cant_verde}")
            if cant_amarillo > 0:
                detalles_msg.append(f"🟡 AMARILLO (Solo Recibo): {cant_amarillo}")
            if cant_rojo > 0:
                detalles_msg.append(f"🔴 ROJO (Sin Recibo ni Factura): {cant_rojo}")
            if cant_morado > 0:
                detalles_msg.append(f"🟣 MORADO (Anulados): {cant_morado}")
            messagebox.showwarning(
                "Validación con inconsistencias",
                "Resultado de la validación:\n\n"
                + "\n".join(detalles_msg),
                parent=self,
            )

    # --- Celdas editables
    def _on_double_click(self, event):
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        iid = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not iid or not col:
            return
        try:
            col_index = int(str(col).replace("#", "")) - 1
        except Exception:
            return
        if col_index < 0 or col_index >= len(self.COLUMNS):
            return
        col_id = self.COLUMNS[col_index][0]
        self._cerrar_editor(commit=False)
        x, y, w, h = self.tree.bbox(iid, col)
        try:
            value = self.tree.set(iid, col_id)
        except Exception:
            value = ""
        editor = ttk.Entry(self.tree, font=("Segoe UI", 9))
        editor.insert(0, value)
        editor.focus_set()
        editor.select_range(0, "end")
        editor.configure(
            background="#fef9c3",
            foreground="#0f172a",
            justify="right" if self._es_columna_tipo(col_id, "moneda")
            or self._es_columna_tipo(col_id, "porcentaje")
            else "left"
        )
        editor.place(x=x, y=y, width=w, height=h)
        self._editor = (editor, iid, col_index, col_id)
        editor.bind("<Return>", lambda e: self._cerrar_editor(commit=True))
        editor.bind("<Escape>", lambda e: self._cerrar_editor(commit=False))
        editor.bind("<FocusOut>", lambda e: self._cerrar_editor(commit=True))
        editor.bind("<Tab>", lambda e: (self._cerrar_editor(commit=True), "break"))

    def _cerrar_editor(self, commit: bool):
        if self._editor is None:
            return
        editor, iid, col_index, col_id = self._editor
        self._editor = None
        valor_nuevo = ""
        if commit:
            try:
                valor_nuevo = editor.get().strip()
            except Exception:
                valor_nuevo = ""
        try:
            editor.destroy()
        except Exception:
            pass
        if not commit:
            return
        try:
            index = self.tree.index(iid)
        except Exception:
            return
        if not (0 <= index < len(self._rows)):
            return
        row = self._rows[index]
        if (
            self._es_columna_tipo(col_id, "moneda")
            or self._es_columna_tipo(col_id, "porcentaje")
        ):
            row[col_id] = _round2(_to_decimal(valor_nuevo))
        else:
            row[col_id] = valor_nuevo
        if self._excel_formato_actual == "protecta" and col_id in ("documento", "comprobante"):
            row.update(documento=valor_nuevo, nro_documento=valor_nuevo, comprobante=valor_nuevo, doc_legal=valor_nuevo)
        elif self._excel_formato_actual == "protecta" and col_id == "contrato":
            row.update(poliza=valor_nuevo, documento_validacion=valor_nuevo, nro_documento_validacion=valor_nuevo)
        elif col_id == "documento":
            row["nro_documento"] = row["documento"]
            row["documento_validacion"] = row["documento"]
            row["nro_documento_validacion"] = row["documento"]
            try:
                from views.bill_sanitas_excel import _limpiar_contrato
                limpio = _limpiar_contrato(row["documento"])
                row["documento_validacion"] = limpio
                row["nro_documento_validacion"] = limpio
            except Exception:
                pass
        elif col_id == "poliza":
            row["nro_documento"] = row["poliza"]
            row["nro_documento_validacion"] = row["poliza"]
        elif col_id == "comprobante":
            row["doc_legal"] = row["comprobante"]
        elif col_id == "nro_comprobante":
            row["doc_legal"] = row["nro_comprobante"]
            row["doc_legal_validacion"] = row["nro_comprobante"]
        elif col_id == "ruc":
            row["identificacion"] = row["ruc"]
        elif col_id == "contratante":
            row["cliente"] = row["contratante"]
        elif col_id == "compania":
            row["tipo_doc"] = row["compania"]
        elif col_id == "producto":
            row["tipo_doc"] = row["producto"]
        elif col_id == "fecha_registro":
            row["fecha"] = row["fecha_registro"]
        elif col_id == "inicio_vigencia":
            row["fecha"] = row["inicio_vigencia"]
        elif col_id == "importe_original":
            row["monto_doc"] = row["importe_original"]
        elif col_id == "prima_total":
            row["monto_doc"] = row["prima_total"]
        self.tree.item(iid, values=self._valores_tabla(row))
        if (any(self._rango_fechas) and col_id == self._campo_fecha_filtro()) or (
            self._busqueda_var.get().strip() and col_id in ("documento", "comprobante", "poliza", "nro_comprobante")
        ):
            self._refrescar_vista_fechas()
            return
        self._refrescar_leyenda_desde_tags()
        self._actualizar_totales()

    # --- Helpers
    def _valores_tabla(self, row: Dict[str, Any]) -> Tuple[str, ...]:
        values: List[str] = []
        for item in self.COLUMNS:
            cid = item[0]
            tipo = item[3] if len(item) > 3 else "text"
            raw = row.get(cid, "")
            if tipo == "moneda":
                v = _to_decimal(raw)
                values.append(f"{MONEDA} {self._fmt_money(v)}")
            elif tipo == "porcentaje":
                v = _to_decimal(raw)
                values.append(f"{_round2(v):.2f} %")
            else:
                values.append("" if raw is None else str(raw))
        return tuple(values)

    def _actualizar_totales(self):
        self._actualizar_conteo_filtro()
        monto_doc_total = Decimal("0")
        comision_total = Decimal("0")
        for r in self._rows:
            monto_doc_total += _to_decimal(r.get("monto_doc"))
            comision_total += _to_decimal(r.get("monto_comision"))
        monto_doc_total = _round2(monto_doc_total)
        comision_total = _round2(comision_total)
        base_igv = comision_total
        igv_total = _round2(base_igv * IGV_PORCENTAJE)
        total_cobrar = _round2(base_igv + igv_total)
        if self._excel_formato_actual == "protecta":
            igv_total = _round2(sum((_to_decimal(r.get("igv_protecta")) for r in self._rows), Decimal("0")))
            total_cobrar = _round2(sum((_to_decimal(r.get("total_protecta")) for r in self._rows), Decimal("0")))
        self._total_vars["monto_doc_total"].set(f"{MONEDA} {self._fmt_money(monto_doc_total)}")
        self._total_vars["comision_total"].set(f"{MONEDA} {self._fmt_money(comision_total)}")
        self._total_vars["base_igv"].set(f"{MONEDA} {self._fmt_money(base_igv)}")
        self._total_vars["igv_total"].set(f"{MONEDA} {self._fmt_money(igv_total)}")
        self._total_vars["total_cobrar"].set(f"{MONEDA} {self._fmt_money(total_cobrar)}")

    def _fmt_money(self, v: Decimal) -> str:
        s = f"{_round2(v):,.2f}"
        return s.replace(",", "¤").replace(".", ",").replace("¤", ".")
