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

El instalador se genera como `installer_release\FacturasVentas-SIS-Setup-1.0.2.exe`.

## Versión y arranque del login

- La versión local se lee de `version.json`, incluido dentro del EXE por `main.spec`.
  No se lee de la web para determinar la versión instalada. En el ZIP actual, la versión es 1.0.2,
  igual que en `installer.nsi`.
- Si ejecuta `python main.py`, el programa no busca actualizaciones ni muestra avisos de instalación.
- En el EXE se comprueba en segundo plano y se reutiliza durante cinco minutos la confirmación
  de que no hay una versión superior. Si hay una actualización en caché se vuelve a confirmar.
  Los campos del login están disponibles desde el arranque. Si se pulsa Iniciar sesión demasiado
  pronto, la autenticación espera a que termine la comprobación de la conexión y la versión.
- Si el servidor ofrece una nueva versión, se respeta `force_update`: con false se puede posponer.
  Cuando no hay versión superior o el servidor de versiones no responde, se permite el acceso
  si la base de datos está disponible. No se elimina la autenticación.

### Generar y distribuir la versión
1. Defina la misma versión en `version.json` y en `installer.nsi`.
2. Ejecute `python -m unittest discover -s tests -v` para comprobar la coherencia.
3. Compile desde este proyecto con el comando PyInstaller de arriba. Genere el instalador con NSIS
   (cree antes la carpeta `installer_release` si no existe). Cierre la aplicación instalada y
   ejecute el instalador una vez para reemplazar el EXE antiguo.
4. Si va a publicar una versión nueva para otros usuarios, primero suba el ZIP que contiene el
   nuevo `main.exe` a la URL del parche. Calcule el SHA256 real y el tamaño del ZIP y actualice el
   manifiesto remoto después; no publique simplemente el manifiesto de este código fuente.
   Para distribuir cambios sobre un EXE que ya tiene 1.0.2, use un número superior en la próxima
   publicación. No cambie la versión local a una que no haya sido compilada.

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

## Liquidación Protecta Security

Cargar PDF reconoce el formato textual DETALLE DE LOTE DE COMISIONES. Documento
se identifica por Nro. Factura (también se muestra como Comprobante); Póliza es
un campo independiente, pues puede repetirse. Importe Original conserva la Prima
del PDF, no una base sin IGV. La fecha de filtro es Fecha Emisión. El estado del
lote se muestra literalmente y no acredita el pago de la prima por el cliente.
Se omiten subtotales mensuales, se conservan notas de crédito negativas y tasas
originales. El recálculo fijo al 23% se deshabilita en este formato. Los totales
se suman del detalle; se avisa si difieren de la cabecera. El lector de conciliación
admite este PDF y usa la factura como identificador (el Excel a comparar debe usar
ese mismo identificador). Las consultas BD existentes no se cambiaron ni se
verificaron con producción.
