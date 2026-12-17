"""Conciliación por documento con consulta informativa de fecha de emisión BD."""
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import tkinter as tk
import threading
import queue
from tkinter import ttk, filedialog, messagebox


@dataclass(frozen=True)
class Documento:
    numero: str
    origen: str = ""
    comprobante: str = ""
    estado_pago: str = ""
    importe_original: Decimal | None = None


def clave_documento(valor):
    if valor is None:
        return ""
    s = unicodedata.normalize('NFKC', str(valor)).strip().upper()
    s = re.sub(r'\s+', '', s).translate(str.maketrans('‐‑‒–—−', '------'))
    # Misma convención que el importador de cuotas del tablero.
    if s.startswith('CC-') and re.search(r'\d', s):
        s = s[3:]
    if re.match(r'^(?:CS|PF)-[A-Z0-9-]+/\d+$', s):
        s = re.sub(r'/\d+$', '', s)
    if s in ('', '-', 'NONE', 'N/A', 'NAN') or not re.search(r'\d', s):
        return ''
    return s


def _encabezado(valor):
    s = unicodedata.normalize('NFKD', str(valor or '').lower())
    return re.sub(r'[^a-z0-9]', '', ''.join(c for c in s if not unicodedata.combining(c)))


ENCABEZADOS = {'documento', 'nrodocumento', 'nrodoc', 'nrodeldocumento',
               'nrodedocumento', 'numerodocumento', 'numerodedocumento',
               'ndocumento', 'ndedocumento', 'nodocumento', 'proforma', 'nroproforma', 'numeroproforma'}


ENCABEZADOS_COMPROBANTE = (
    'comprobante', 'nrocomprobante', 'numerocomprobante', 'nrodecomprobante', 'numerodecomprobante', 'nrodoclegal',
    'numerodoclegal', 'doclegal', 'documentolegal', 'nrodocumentolegal',
    'nrocomprobantedepago', 'numerocomprobantedepago', 'comprobantedepago',
    'nrodelcomprobante', 'numerodelcomprobante', 'nrorecibo', 'numerorecibo', 'recibo',
    'nrodefactura', 'nrofactura', 'numerofactura', 'factura')


def texto_comprobante(valor):
    if valor is None:
        return ''
    s = str(valor).strip()
    return '' if s.upper() in ('', '-', 'NONE', 'N/A', 'NAN') else s



def importe_decimal(valor):
    """Conserva cero y negativos; una celda vacía o inválida no es cero."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float, Decimal)):
        texto = str(valor)
    else:
        texto = re.sub(r'(?i)S/\.?|PEN|\s', '', str(valor)).replace('−', '-')
        if texto.startswith('(') and texto.endswith(')'):
            texto = '-' + texto[1:-1]
        if ',' in texto and '.' in texto:
            if texto.rfind(',') > texto.rfind('.'):
                texto = texto.replace('.', '').replace(',', '.')
            else:
                texto = texto.replace(',', '')
        elif ',' in texto:
            if re.fullmatch(r'-?\d{1,3}(,\d{3})+', texto):
                texto = texto.replace(',', '')
            else:
                texto = texto.replace(',', '.')
        if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', texto):
            return None
    try:
        valor = Decimal(texto)
        return valor if valor.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def importes_por_documento(registros):
    grupos = {}
    for d in registros:
        k = clave_documento(d.numero)
        if k:
            grupos.setdefault(k, []).append(importe_decimal(d.importe_original))
    return grupos


def importe_celda(importes):
    # Una fila normal se exporta como número. No sumar automáticamente cuotas o duplicados.
    if not importes or all(v is None for v in importes):
        return None
    if len(importes) == 1:
        return importes[0]
    return ' | '.join(f'{v:.2f}' if v is not None else 'Sin dato' for v in importes)


def importe_visible(valor):
    if valor is None:
        return '—'
    if isinstance(valor, Decimal):
        return 'S/. ' + f'{valor:,.2f}'.translate(str.maketrans(',.', '.,'))
    return valor

def leer_excel(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    registros = []
    try:
        for ws in wb.worksheets:
            ws.reset_dimensions()  # Algunos estados de cuenta declaran A1 incorrectamente.
            indice = None
            indice_comp = None
            indice_pago = None
            indice_importe = None
            for n, fila in enumerate(ws.iter_rows(values_only=True), 1):
                if indice is None:
                    if n > 60:
                        break
                    candidatos = [i for i, v in enumerate(fila) if _encabezado(v) in ENCABEZADOS]
                    if len(candidatos) > 1:
                        raise ValueError(f'La hoja {ws.title} tiene más de una columna Documento/Proforma. Deje una sola para comparar.')
                    if candidatos:
                        indice = candidatos[0]
                        encabezados = [_encabezado(v) for v in fila]
                        # Preferir Comprobante/Doc. Legal a Factura o Recibo si coexisten.
                        indice_comp = next((encabezados.index(h) for h in ENCABEZADOS_COMPROBANTE if h in encabezados), None)
                        indice_pago = next((encabezados.index(h) for h in ("estadopago", "estadodepago", "estatuspago", "estatusdepago") if h in encabezados), None)
                        indice_importe = next((encabezados.index(h) for h in ('importeoriginal', 'montooriginal', 'importeoriginalpen', 'importeoriginalsoles') if h in encabezados), None)
                    continue
                valor = fila[indice] if indice < len(fila) else None
                if clave_documento(valor):
                    comp = fila[indice_comp] if indice_comp is not None and indice_comp < len(fila) else None
                    pago = fila[indice_pago] if indice_pago is not None and indice_pago < len(fila) else None
                    importe = fila[indice_importe] if indice_importe is not None and indice_importe < len(fila) else None
                    registros.append(Documento(str(valor).strip(), f'{ws.title}, fila {n}', texto_comprobante(comp), texto_comprobante(pago), importe_decimal(importe)))
    finally:
        wb.close()
    if not registros:
        raise ValueError('No se encontraron documentos en Excel. Se necesita una columna Documento, Nro. Documento o Proforma; no se usa Comprobante ni Póliza.')
    return registros


def leer_pdf(path):
    """Lee Nro. Documento y su Doc. Legal, incluso en filas partidas y notas de crédito."""
    import pdfplumber
    registros = []
    with pdfplumber.open(path) as pdf:
        from views.bill_protecta_pdf import es_protecta, extraer_protecta
        if es_protecta(pdf):
            return [Documento(r['documento'], f'Protecta · Página {r["_pagina"]} · {r["fecha_emision"]}', r['comprobante'], r['estado_pago'], r['importe_original']) for r in extraer_protecta(pdf)]
        for page in pdf.pages:
            words = page.extract_words(x_tolerance=3, y_tolerance=2)
            # El formato de liquidación Sanitas/Crecer usa encabezados repetidos.
            doc = next((w for w in words if _encabezado(w['text']) in {'nrodocumento', 'numerodocumento'}), None)
            # Algunos motores separan Nro. y Documento en dos palabras.
            if doc is None:
                for w in words:
                    if _encabezado(w['text']) not in {'nro', 'numero', 'n'}:
                        continue
                    if any(_encabezado(v['text']) == 'documento' and abs(v['top']-w['top']) < 3 and 0 <= v['x0']-w['x1'] < 15 for v in words):
                        doc = w
                        break
            if doc is None:
                raise ValueError(f'Página {page.page_number}: no se detectó la columna Nro. Documento. PDF no compatible o escaneado.')
            legal = next((w for w in words if _encabezado(w['text']) in {'doc', 'doclegal'} and w['x0'] > doc['x0'] and abs(w['top']-doc['top']) < 12), None)
            if legal is None:
                raise ValueError(f'Página {page.page_number}: no se pudo separar Nro. Documento de Doc. Legal.')
            left, right = doc['x0'] - 15, legal['x0'] - 10
            monto = next((w for w in words if _encabezado(w['text']) in {'montodoc', 'monto', 'montodocumento'} and w['x0'] > legal['x0'] and abs(w['top']-legal['top']) < 4), None)
            legal_right = monto['x0'] - 5 if monto else legal['x0'] + 38
            fechas = [w for w in words if w['top'] > doc['top']+10 and w['x0'] < left and re.fullmatch(r'\d{1,2}/\d{1,2}/\d{4}', w['text'])]
            if not fechas:
                raise ValueError(f'Página {page.page_number}: no se detectaron filas de detalle.')
            for f in fechas:
                parts = [w for w in words if left <= w['x0'] < right and abs(w['top']-f['top']) <= 8.5]
                parts.sort(key=lambda w: (round(w['top'], 1), w['x0']))
                numero = ''.join(w['text'] for w in parts)
                if not clave_documento(numero) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9\-/]*', numero):
                    raise ValueError(f'Página {page.page_number}, fecha {f["text"]}: documento no reconocido. No se realizará una comparación incompleta.')
                partes_legal = [w for w in words if right <= w['x0'] < legal_right and abs(w['top']-f['top']) <= 8.5]
                partes_legal.sort(key=lambda w: (round(w['top'], 1), w['x0']))
                comp = texto_comprobante(''.join(w['text'] for w in partes_legal))
                registros.append(Documento(numero, f'Página {page.page_number} · {f["text"]}', comp))
    if not registros:
        raise ValueError('No se encontraron documentos en el PDF.')
    return registros


def leer_archivo(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.pdf':
        return leer_pdf(path)
    if ext in ('.xlsx', '.xlsm'):
        return leer_excel(path)
    raise ValueError('Seleccione PDF, XLSX o XLSM.')


def agrupar_estados_pago(registros):
    grupos = {}
    for d in registros:
        k = clave_documento(d.numero)
        estado = texto_comprobante(d.estado_pago)
        if k and estado:
            grupos.setdefault(k, {})[estado.casefold()] = estado
    return grupos


def estado_pago_documento(k, facturacion, liquidacion, referencia):
    """No deduce un pago por aparecer en una liquidación ni por existir en BD."""
    a, b, ref = (g.get(k, {}) for g in (facturacion, liquidacion, referencia))
    if a and b:
        if a.keys() == b.keys():
            return ' | '.join(a.values()), 'Facturación y liquidación'
        return ('Fact.: ' + ' | '.join(a.values()) + ' / Liq.: ' + ' | '.join(b.values()),
                'Facturación y liquidación (difieren)')
    if a:
        return ' | '.join(a.values()), 'Facturación'
    if b:
        return ' | '.join(b.values()), 'Liquidación'
    if ref:
        return ' | '.join(ref.values()), 'Tabla principal (referencia)'
    return 'Sin dato', ''


def comparar(base, otro, referencia=()):
    """base = facturación; otro = liquidación. Compara exclusivamente el documento."""
    a = Counter(clave_documento(d.numero) for d in base if clave_documento(d.numero))
    b = Counter(clave_documento(d.numero) for d in otro if clave_documento(d.numero))
    # Una fila por documento normalizado. Las repeticiones quedan visibles como cantidades.
    primero_a = {clave_documento(d.numero): d for d in reversed(base) if clave_documento(d.numero)}
    primero_b = {clave_documento(d.numero): d for d in reversed(otro) if clave_documento(d.numero)}
    def comprobantes(registros):
        grupos = {}
        for d in registros:
            k = clave_documento(d.numero)
            comp = texto_comprobante(d.comprobante)
            if k and comp:
                grupos.setdefault(k, {})[comp] = None
        return {k: ' | '.join(v) for k, v in grupos.items()}
    comp_a, comp_b = comprobantes(base), comprobantes(otro)
    pagos = tuple(agrupar_estados_pago(g) for g in (base, otro, referencia))
    importes_a, importes_b = importes_por_documento(base), importes_por_documento(otro)
    salida = []
    for k in sorted(a.keys() | b.keys()):
        x, y = primero_a.get(k), primero_b.get(k)
        estado = 'EXISTE EN AMBOS' if x and y else 'SOLO EN FACTURACIÓN' if x else 'SOLO EN LIQUIDACIÓN'
        salida.append((x.numero if x else '', comp_a.get(k, ''), y.numero if y else '', comp_b.get(k, ''),
                       a[k], b[k], estado, x.origen if x else '', y.origen if y else '')
                      + estado_pago_documento(k, *pagos)
                      + (importe_celda(importes_a.get(k)), importe_celda(importes_b.get(k))))
    return salida


def tipo_archivo(path):
    """Identifica nombres de reportes; no adivina si ambos términos aparecen."""
    nombre = _encabezado(os.path.splitext(os.path.basename(path))[0])
    fact, liq = 'facturacion' in nombre, 'liquidacion' in nombre
    return True if fact and not liq else False if liq and not fact else None


def consultar_emision_bd(documentos, fabrica_bd=None):
    """Solo SELECT; busca las mismas referencias que Validar BD, cifradas y planas.
    Devuelve todas las fechas distintas; un error nunca se considera inexistencia.
    """
    from utils.validacion_bd import SIS_KEY
    if fabrica_bd is None:
        from utils.conexion_bd import ConexionBD
        fabrica_bd = ConexionBD
    claves = sorted({clave_documento(d) for d in documentos} - {''})
    if not claves:
        return {}
    bd = fabrica_bd()
    encontrados = {}
    try:
        if not bd.conectar():
            raise RuntimeError('No se pudo conectar a la BD.')
        for inicio in range(0, len(claves), 1000):
            lote = claves[inicio:inicio+1000]
            ramas, params = [], []
            for col, tablas in [('p.recibo', 'polizas p'), ('p.poliza', 'polizas p'),
                                ('p.nro', 'polizas p'), ('c.cupon', 'cuotas c LEFT JOIN polizas p ON p.idPoliza=c.poliza_id')]:
                for expr in (f'CAST(AES_DECRYPT(FROM_BASE64({col}), %s) AS CHAR CHARACTER SET utf8mb4)', col):
                    # Misma normalización de CC- y sufijos /n aplicada por clave_documento.
                    normal = f"UPPER(REPLACE(TRIM(CONVERT({expr} USING utf8mb4) COLLATE utf8mb4_unicode_ci), ' ', ''))"
                    ramas.append(f'SELECT {normal} AS val, p.fecha_emision AS fecha FROM {tablas}')
                    if '%s' in expr:
                        params.append(SIS_KEY)
            union = ' UNION ALL '.join(ramas)
            marcas = ','.join(['%s']*len(lote))
            sql = f"""SELECT DISTINCT val, fecha FROM (
                SELECT CASE WHEN v REGEXP '^(CS|PF)-[A-Z0-9-]+/[0-9]+$'
                    THEN SUBSTRING_INDEX(v, '/', 1) ELSE v END AS clave, val, fecha
                FROM (SELECT CASE WHEN LEFT(val,3)='CC-' THEN SUBSTRING(val,4) ELSE val END AS v, val, fecha
                      FROM ({union}) raw_docs) normal_docs
                ) candidatos WHERE BINARY clave IN ({marcas})"""
            filas = bd.ejecutar_consulta(sql, tuple(params)+tuple(lote))
            if filas is None:
                raise RuntimeError('No se pudo consultar fecha_emision en la BD.')
            for fila in filas:
                k = clave_documento(fila.get('val'))
                if k not in lote:
                    continue
                fechas = encontrados.setdefault(k, set())
                fecha = fila.get('fecha')
                if fecha:
                    if hasattr(fecha, 'strftime'):
                        fecha = fecha.strftime('%d/%m/%Y')
                    else:
                        from datetime import date
                        try: fecha = date.fromisoformat(str(fecha)[:10]).strftime('%d/%m/%Y')
                        except ValueError: fecha = str(fecha)
                    fechas.add(fecha)
        return {k: (' | '.join(sorted(encontrados[k])) or 'Sin fecha registrada',
                    'EXISTE EN BD') if k in encontrados else ('', 'NO ENCONTRADO EN BD') for k in claves}
    finally:
        bd.desconectar()


def seleccionar_resultados(resultados, estado='Todos', prefijo='Todos', buscar=''):
    q = re.sub(r'[^A-Z0-9]', '', buscar.upper())
    return [r for r in resultados if (estado == 'Todos' or r[6] == estado)
            and (prefijo == 'Todos' or clave_documento(r[0] or r[2]).startswith(prefijo+'-'))
            and (not q or any(q in re.sub(r'[^A-Z0-9]', '', d.upper()) for d in r[:4]))]


class VentanaComparacion(tk.Toplevel):
    def __init__(self, master, visibles, todos):
        super().__init__(master)
        self.title('Comparar documentos — Facturación / Liquidación')
        self.geometry(f'{min(1320, self.winfo_screenwidth()-40)}x{min(700, self.winfo_screenheight()-100)}')
        self.minsize(700, 480)
        self.configure(bg='#f1f5f9')
        self.transient(master.winfo_toplevel())
        self._visibles, self._todos = visibles, todos
        self.base, self.otro, self.resultados = [], [], []
        self._comparados = False
        self._generacion = 0
        self._datos_bd = {}
        self._estado_bd = tk.StringVar(value="BD: pendiente")
        self._prefijo = tk.StringVar(value="Todos")
        self._base_nombre = tk.StringVar(value='Seleccione la facturación')
        self._otro_nombre = tk.StringVar(value='Seleccione la liquidación')
        self._resumen = tk.StringVar(value='Seleccione las dos fuentes y pulse Comparar.')
        self._filtro = tk.StringVar(value='Todos')
        self._buscar = tk.StringVar()
        marco = ttk.Frame(self, padding=14)
        marco.pack(fill='both', expand=True)
        ttk.Label(marco, text='Conciliación por documento', font=('Segoe UI', 17, 'bold')).pack(anchor='w')
        ttk.Label(marco, text='Compara por documento. Importes, fecha BD y pago son informativos. Los importes corresponden a cada fuente (Excel o tabla); En Protecta, Documento = Nro. Factura e Importe Original = Prima; otros PDF directos no contienen Importe Original. El pago puede provenir de la tabla principal.', wraplength=900).pack(anchor='w', pady=(2, 10))
        fuentes = ttk.LabelFrame(marco, text='1. Fuentes de comparación', padding=8)
        fuentes.pack(fill='x')
        for titulo, var, acciones in [
            ('1. Facturación', self._base_nombre, [('Vista filtrada', lambda: self._usar_tabla(False, True)), ('Toda la tabla', lambda: self._usar_tabla(True, True)), ('Cargar archivo', lambda: self._cargar(True))]),
            ('2. Liquidación', self._otro_nombre, [('Vista filtrada', lambda: self._usar_tabla(False, False)), ('Toda la tabla', lambda: self._usar_tabla(True, False)), ('Cargar archivo', lambda: self._cargar(False))])]:
            linea = ttk.Frame(fuentes)
            linea.pack(fill='x', pady=4)
            ttk.Label(linea, text=titulo, width=20).pack(side='left')
            for texto, cmd in acciones:
                ttk.Button(linea, text=texto, command=cmd).pack(side='right', padx=2)
            ttk.Label(linea, textvariable=var, wraplength=320).pack(side='left', fill='x', expand=True)
        ttk.Label(fuentes, text=f'Tabla principal: {len(visibles)} visibles de {len(todos)} filas con documento. Para evitar omisiones, use Toda la tabla o cargue el archivo original.', wraplength=900).pack(anchor='w', pady=(5, 0))
        acciones = ttk.Frame(marco)
        acciones.pack(fill='x', pady=10)
        tk.Button(acciones, text='Comparar documentos', bg='#0f766e', fg='white', font=('Segoe UI', 10, 'bold'), relief='flat', padx=12, pady=6, command=self._ejecutar).pack(side='left')
        ttk.Button(acciones, text='Exportar resultado', command=self._exportar).pack(side='left', padx=8)
        ttk.Button(acciones, text='Intercambiar fuentes', command=self._intercambiar).pack(side='left')
        ttk.Button(acciones, text='Consultar BD', command=self._consultar_bd).pack(side='left', padx=6)
        ttk.Button(acciones, text='Cerrar', command=self.destroy).pack(side='right')
        ttk.Label(marco, textvariable=self._estado_bd).pack(anchor='w')
        ttk.Label(marco, textvariable=self._resumen, font=('Segoe UI', 10, 'bold'), wraplength=950).pack(anchor='w', pady=(0, 8))
        filtros = ttk.Frame(marco)
        filtros.pack(fill='x', pady=(0, 8))
        ttk.Label(filtros, text='Mostrar:').pack(side='left')
        cb = ttk.Combobox(filtros, textvariable=self._filtro, state='readonly', values=['Todos', 'EXISTE EN AMBOS', 'SOLO EN FACTURACIÓN', 'SOLO EN LIQUIDACIÓN'], width=26)
        cb.pack(side='left', padx=6)
        cb.bind('<<ComboboxSelected>>', lambda e: self._mostrar())
        ttk.Label(filtros, text='Tipo:').pack(side='left', padx=(5, 2))
        pref = ttk.Combobox(filtros, textvariable=self._prefijo, state='readonly', values=['Todos','CS-SCTR','PF-SCTR'], width=12)
        pref.pack(side='left')
        pref.bind('<<ComboboxSelected>>', lambda e: self._mostrar())
        ttk.Label(filtros, text='Buscar documento / comprobante:').pack(side='left', padx=(10, 4))
        ttk.Entry(filtros, textvariable=self._buscar, width=26).pack(side='left')
        self._buscar.trace_add('write', lambda *_: self._mostrar())
        tabla = ttk.Frame(marco)
        tabla.pack(fill='both', expand=True)
        cols = ('base','compbase','otro','compotro','nbase','notro','estado','origenbase','origenotro','fecha_bd','estado_bd','pago','origen_pago','importe_fact','importe_liq')
        self.tree = ttk.Treeview(tabla, columns=cols, show='headings', displaycolumns=('base','compbase','otro','compotro','importe_fact','importe_liq','estado','pago','fecha_bd','estado_bd','origen_pago','nbase','notro','origenbase','origenotro'))
        for c, label, ancho in zip(cols, ('Documento facturación','Comprobante facturación','Documento liquidación','Comprobante liquidación','Cant. fact.','Cant. liq.','Resultado','Origen facturación','Origen liquidación','Fecha emisión BD','Estado BD','Estado de pago','Origen estado de pago','Importe original fact.','Importe original liq.'), (155,125,155,125,65,65,145,150,150,145,160,180,230,140,140)):
            self.tree.heading(c, text=label)
            self.tree.column(c, width=ancho, minwidth=65, stretch=False, anchor='e' if c in ('importe_fact', 'importe_liq') else 'w')
        self.tree.tag_configure('EXISTE EN AMBOS', background='#dcfce7', foreground='#166534')
        self.tree.tag_configure('SOLO EN FACTURACIÓN', background='#fee2e2', foreground='#991b1b')
        self.tree.tag_configure('SOLO EN LIQUIDACIÓN', background='#fef3c7', foreground='#92400e')
        sy = ttk.Scrollbar(tabla, orient='vertical', command=self.tree.yview)
        sx = ttk.Scrollbar(tabla, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        tabla.grid_rowconfigure(0, weight=1); tabla.grid_columnconfigure(0, weight=1)
        self.tree.grid(row=0,column=0,sticky='nsew'); sy.grid(row=0,column=1,sticky='ns'); sx.grid(row=1,column=0,sticky='ew')
        # No se presupone qué representa la tabla principal. El usuario asigna cada fuente.

    def _invalidar(self):
        self._generacion += 1
        self._datos_bd = {}
        self._estado_bd.set("BD: pendiente")
        self.resultados = []
        self._comparados = False
        self._resumen.set('Fuentes actualizadas. Pulse Comparar documentos.')
        self._mostrar()

    def _usar_tabla(self, todo, es_base):
        datos = self._todos if todo else self._visibles
        if not datos:
            messagebox.showwarning('Sin documentos', 'No hay documentos en esa vista. Cargue un archivo con la columna Documento o Proforma.', parent=self)
            return
        etiqueta = f'Toda la tabla: {len(datos)} filas' if todo else f'Vista filtrada: {len(datos)} de {len(self._todos)} filas'
        if not todo and len(datos) < len(self._todos):
            if not messagebox.askyesno('Vista filtrada', f'La vista excluye {len(self._todos)-len(datos)} documentos. ¿Comparar únicamente los visibles?', parent=self):
                return
        if es_base:
            self.base = list(datos); self._base_nombre.set(etiqueta)
        else:
            self.otro = list(datos); self._otro_nombre.set(etiqueta)
        self._invalidar()

    def _intercambiar(self):
        if not messagebox.askyesno('Intercambiar fuentes', '¿Intercambiar facturación y liquidación? Verifique los nombres de los archivos.', parent=self):
            return
        self.base, self.otro = self.otro, self.base
        a, b = self._base_nombre.get(), self._otro_nombre.get()
        self._base_nombre.set(b if self.base else 'Seleccione la facturación')
        self._otro_nombre.set(a if self.otro else 'Seleccione la liquidación')
        self._invalidar()

    def _cargar(self, es_base):
        path = filedialog.askopenfilename(parent=self, title='Seleccione la facturación' if es_base else 'Seleccione la liquidación', filetypes=[('PDF o Excel','*.pdf *.xlsx *.xlsm'),('PDF','*.pdf'),('Excel','*.xlsx *.xlsm')])
        if not path:
            return
        try:
            self.configure(cursor='watch'); self.update_idletasks()
            datos = leer_archivo(path)
        except Exception as e:
            messagebox.showerror('No se pudo leer el archivo', str(e), parent=self)
            return
        finally:
            self.configure(cursor='')
        detectado = tipo_archivo(path)
        if detectado is not None and detectado != es_base:
            destino = 'Facturación' if detectado else 'Liquidación'
            messagebox.showinfo('Fuente identificada', f'El archivo corresponde a {destino}. Se colocará en esa sección.', parent=self)
            es_base = detectado
        if es_base:
            self.base = datos; self._base_nombre.set(f'{os.path.basename(path)} ({len(datos)} filas)')
        else:
            self.otro = datos; self._otro_nombre.set(f'{os.path.basename(path)} ({len(datos)} filas)')
        self._invalidar()

    def _ejecutar(self):
        if not self.base or not self.otro:
            messagebox.showwarning('Faltan archivos', 'Seleccione la facturación y la liquidación.', parent=self)
            return
        # Si se intercambiaron por error, no calcular con roles invertidos.
        if tipo_archivo(self._base_nombre.get().split(' (')[0]) is False or tipo_archivo(self._otro_nombre.get().split(' (')[0]) is True:
            messagebox.showwarning('Fuentes invertidas', 'Facturación debe contener el reporte de facturación y Liquidación el de liquidación. Intercambie las fuentes o cargue el archivo correcto.', parent=self)
            return
        self._generacion += 1
        self._datos_bd = {}
        self.resultados = comparar(self.base, self.otro, self._todos)
        self._comparados = True
        self._mostrar()
        self._consultar_bd()

    def _consultar_bd(self):
        if not self._comparados:
            messagebox.showinfo('Consultar BD', 'Primero compare los documentos.', parent=self)
            return
        self._generacion += 1
        token = self._generacion
        self._datos_bd = {}
        self._estado_bd.set('BD: consultando fechas de emisión...')
        self._mostrar()
        docs = [r[0] or r[2] for r in self.resultados]
        cola = queue.Queue()
        def trabajo():
            try: cola.put((True, consultar_emision_bd(docs)))
            except Exception: cola.put((False, {}))
        def comprobar():
            if token != self._generacion or not self.winfo_exists():
                return
            try: ok, datos = cola.get_nowait()
            except queue.Empty:
                self.after(120, comprobar)
                return
            self._datos_bd = datos if ok else {clave_documento(d): ('', 'ERROR DE CONSULTA BD') for d in docs}
            self._estado_bd.set('BD: consulta completada' if ok else 'BD: no disponible o error de consulta. Puede reintentar con Consultar BD.')
            self._mostrar()
        threading.Thread(target=trabajo, daemon=True).start()
        self.after(120, comprobar)

    def _seleccion(self):
        filas = seleccionar_resultados(self.resultados, self._filtro.get(), self._prefijo.get(), self._buscar.get())
        return [r[:9] + self._datos_bd.get(clave_documento(r[0] or r[2]), ('', 'PENDIENTE BD')) + r[9:] for r in filas]

    def _mostrar(self):
        self.tree.delete(*self.tree.get_children())
        filas = self._seleccion()
        for r in filas:
            self.tree.insert('', 'end', values=r[:13] + tuple(importe_visible(v) for v in r[13:15]), tags=(r[6],))
        if self._comparados:
            c = Counter(r[6] for r in filas)
            self._resumen.set(f'Visibles: {len(filas)} de {len(self.resultados)}   |   Existen en ambos: {c["EXISTE EN AMBOS"]}   |   Solo en liquidación: {c["SOLO EN LIQUIDACIÓN"]}   |   Solo en facturación: {c["SOLO EN FACTURACIÓN"]}')

    def _exportar(self):
        if not self._comparados:
            messagebox.showinfo('Exportar', 'Primero realice la comparación.', parent=self); return
        path = filedialog.asksaveasfilename(parent=self, defaultextension='.xlsx', initialfile='comparacion_documentos.xlsx', filetypes=[('Excel','*.xlsx')])
        if not path:
            return
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill
            wb = Workbook(); ws = wb.active; ws.title = 'Comparación'
            ws.append(['Documento facturación','Comprobante facturación','Documento liquidación','Comprobante liquidación','Importe original facturación','Importe original liquidación','Cantidad facturación','Cantidad liquidación','Resultado','Estado de pago','Origen estado de pago','Fecha emisión BD','Estado BD','Origen facturación','Origen liquidación'])
            for cell in ws[1]:
                cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='0F766E')
            colores = {'EXISTE EN AMBOS':'DCFCE7','SOLO EN FACTURACIÓN':'FEE2E2','SOLO EN LIQUIDACIÓN':'FEF3C7'}
            for r in self._seleccion():
                ws.append(r[:4]+r[13:15]+r[4:7]+r[11:13]+r[9:11]+r[7:9])
                for col in (5, 6):
                    cell = ws.cell(ws.max_row, col)
                    if cell.data_type == 'n':
                        cell.number_format = '"S/. "#,##0.00;[Red]-"S/. "#,##0.00' 
                for cell in ws[ws.max_row]:
                    if cell.data_type == 'f': cell.data_type = 's'
                    cell.fill = PatternFill('solid', fgColor=colores[r[6]])
            for col, width in zip('ABCDEFGHIJKLMNO', (28,28,28,28,28,28,18,22,28,35,40,24,26,32,32)):
                ws.column_dimensions[col].width = width
            ws.freeze_panes = 'A2'; ws.auto_filter.ref = ws.dimensions
            fuentes = wb.create_sheet('Fuentes')
            fuentes.append(['Fuente', 'Archivo o selección', 'Filas'])
            fuentes.append(['Facturación', self._base_nombre.get(), len(self.base)])
            fuentes.append(['Liquidación', self._otro_nombre.get(), len(self.otro)])
            fuentes.append(['Alcance', 'Comparación por documento; fecha y existencia BD informativas, no valida importes.'])
            fuentes.append(['Importe original', 'Cada columna muestra el importe original de su fuente. Vacío = sin dato (no cero). Si hay varias filas se muestran sus importes separados, sin sumarlos. PDF directo: sin campo Importe Original; use el Excel exportado.'])
            fuentes.append(['Estado de pago', 'Datos explícitos de los dos archivos; si faltan, de la tabla principal por documento. Sin dato no significa pendiente.'])
            fuentes.append(['Filtro de resultados', self._filtro.get()])
            fuentes.append(['Tipo de documento', self._prefijo.get()])
            fuentes.append(['Consulta BD', self._estado_bd.get()])
            fuentes.column_dimensions['A'].width = 25
            fuentes.column_dimensions['B'].width = 90
            fuentes.column_dimensions['C'].width = 15
            wb.save(path)
        except Exception as e:
            messagebox.showerror('Error al exportar', str(e), parent=self); return
        messagebox.showinfo('Exportado', 'Se guardaron los resultados visibles.', parent=self)
