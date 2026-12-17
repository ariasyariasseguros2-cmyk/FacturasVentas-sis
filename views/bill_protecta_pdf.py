"""Liquidaciones textuales Protecta: detalle de lote de comisiones."""
import re
import unicodedata
from datetime import datetime
from decimal import Decimal


def _norm(text):
    text = unicodedata.normalize('NFKD', str(text or '').upper())
    return re.sub(r'[^A-Z0-9]', '', ''.join(c for c in text if not unicodedata.combining(c)))


_HEADER = ['RAMO', 'POLIZA', 'CONTRATANTE', 'FECHAEMISION', 'ESTADO', 'NROFACTURA', 'PRIMA', 'COMISION', 'COMISION', 'IGV', 'TOTAL']


def es_protecta(pdf):
    text = _norm(pdf.pages[0].extract_text() or '') if pdf.pages else ''
    return 'DETALLEDELOTEDECOMISIONES' in text and all(x in text for x in ('POLIZA', 'NROFACTURA', 'PRIMA', 'FECHAEMISION'))


def _decimal(text):
    text = re.sub(r'\s+', '', str(text or '')).replace('S/', '').replace('%', '').replace('−', '-')
    if ',' in text:
        text = text.replace('.', '').replace(',', '.')
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', text):
        raise ValueError(f'Importe Protecta inválido: {text!r}')
    return Decimal(text).quantize(Decimal('0.01'))


def extraer_protecta(pdf):
    """Devuelve filas sin subtotales. Conserva facturas, NC e importes firmados."""
    rows = []
    tiene_header = False
    for page in pdf.pages:
        count = 0
        for table in page.extract_tables():
            for raw in table:
                if len(raw) != 11:
                    continue
                r = [' '.join(str(c or '').split()) for c in raw]
                if [_norm(c) for c in r] == _HEADER:
                    tiene_header = True
                    continue
                if not tiene_header or not any(r) or _norm(r[0]).startswith('TOTAL'):
                    continue
                if not re.fullmatch(r'\d+', r[1]) or not re.fullmatch(r'[A-Z0-9]{2,8}-\d+', r[5], flags=re.I):
                    # Ignore unrelated tables; a dated row with a missing field is an error.
                    if re.fullmatch(r'\d{1,2}/\d{1,2}/\d{4}', r[3]):
                        raise ValueError(f'Protecta, página {page.page_number}: póliza o factura no reconocida.')
                    continue
                fecha = datetime.strptime(r[3], '%d/%m/%Y').strftime('%d/%m/%Y')
                prima, pct, comision, igv, total = [_decimal(r[i]) for i in range(6, 11)]
                factura = r[5].upper()
                rows.append(dict(compania='PROTECTA SECURITY', ramo=r[0], contrato=r[1], poliza=r[1],
                                 contratante=r[2], fecha_emision=fecha, fecha=fecha, inicio_vigencia='',
                                 documento=factura, nro_documento=factura, comprobante=factura, doc_legal=factura,
                                 documento_validacion=r[1], nro_documento_validacion=r[1],
                                 estado_lote=r[4], estado_pago="", importe_original=prima, monto_doc=prima,
                                 porcentaje_comision=pct, monto_comision=comision, igv_protecta=igv,
                                 total_protecta=total, _formato_pdf='protecta', _pagina=page.page_number))
                count += 1
        if not count:
            raise ValueError(f'Protecta, página {page.page_number}: no se detectaron filas de detalle; no se importará parcialmente.')
    if not rows:
        raise ValueError('No se encontraron filas Protecta.')
    cabecera = pdf.pages[0].extract_text() or ''
    diferencias = []
    for label, campo in [('Monto Neto', 'monto_comision'), ('IGV %', 'igv_protecta'), ('Monto Total', 'total_protecta')]:
        m = re.search(re.escape(label) + r'\s*:\s*([\d.,]+)', cabecera, re.I)
        if m:
            esperado = _decimal(m.group(1))
            suma = sum((r[campo] for r in rows), Decimal('0'))
            if suma != esperado:
                diferencias.append(f'{label}: detalle S/ {suma:.2f}; cabecera S/ {esperado:.2f}')
    if diferencias:
        rows[0]['_aviso_totales'] = '\n'.join(diferencias)
    return rows
