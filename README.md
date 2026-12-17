# FacturasVentas-SIS

## Compilar la aplicacion

```powershell
pyinstaller --clean --noconfirm --workpath build_release --distpath dist_release main.spec
```

El ejecutable se genera como `dist_release\main.exe`.

## Crear el instalador NSIS

Instala NSIS y ejecuta:

```powershell
makensis installer.nsi
```

El instalador se genera como `dist_release\FacturasVentas-SIS-Setup.exe` y registra la aplicacion instalada como `main.exe`.
## Comparar documentos

En Facturas Sa/Cre/Proc, pulse **Comparar PDF / Excel** en el panel superior derecho.
Use la vista actual (respeta fechas y búsqueda), toda la tabla, o cargue un archivo
base. Cargue el segundo PDF/Excel y pulse Comparar documentos. Se compara solo
Documento / Nro. Documento / Proforma, no comprobantes, pólizas ni importes.
Los resultados muestran documentos únicos y cantidades por fuente; las cuotas
CC-CS/PF-.../n se comparan por el documento base, como en el importador original.
El lector PDF admite liquidaciones textuales con columnas Nro. Documento y Doc. Legal;
no admite PDF escaneado ni otros diseños no reconocidos. Excel: XLSX/XLSM.
No se modifica la tabla principal ni la base de datos. La conciliación consulta la fecha de emisión en BD mediante SELECT.

Los comprobantes de cada fuente se muestran en columnas independientes y se incluyen
en la exportación. La búsqueda acepta documento o comprobante. Si un documento
tiene varios comprobantes distintos, se muestran separados por |. La coincidencia
sigue determinada exclusivamente por el documento.

## Estado de pago en conciliación

La columna Estado de pago usa el dato explícito de los Excel de facturación o liquidación.
Si ambos informan estados diferentes, muestra ambos. Si ninguno informa el estado,
busca el documento en toda la tabla principal y señala ese origen como referencia.
Sin información muestra Sin dato, nunca Pendiente por defecto. El origen se exporta
junto al estado y la coincidencia sigue siendo exclusivamente por documento.
