import importlib
import json
from pathlib import Path
import re
import sys
import types
import unittest
from unittest.mock import Mock, patch

from utils import updater

# No requiere MySQL ni abre conexión real. Importar solo la lógica de la ventana.
auth_stub = types.ModuleType("controllers.auth_controller")
auth_stub.AuthController = Mock
with patch.dict(sys.modules, {"controllers.auth_controller": auth_stub}):
    login = importlib.import_module("views.login")


class VersionTests(unittest.TestCase):
    def test_version_instalador_y_codigo(self):
        root = Path(__file__).resolve().parents[1]
        manifest = json.loads((root / "version.json").read_text(encoding="utf-8"))
        installer = (root / "installer.nsi").read_text(encoding="utf-8")
        self.assertEqual(updater.APP_VERSION, manifest["version"])
        self.assertEqual(updater.APP_VERSION, re.search(r'!define PRODUCT_VERSION "([^"]+)"', installer).group(1))
        self.assertIn('("version.json", ".")', (root / "main.spec").read_text(encoding="utf-8"))

    def test_comparacion_versiones(self):
        with patch.object(updater, "APP_VERSION", "1.0.2"):
            for v, expected in [("1.0.1", False), ("1.0.2", False), ("v1.0.2", False), ("1.0.3", True)]:
                self.assertEqual(updater._procesar_version_remota({"version": v})["hay_actualizacion"], expected)

    def test_cache_sin_actualizacion(self):
        with patch.object(updater, "_leer_cache_version", return_value={"version": updater.APP_VERSION}), patch.object(updater, "_http_get") as remote:
            self.assertFalse(updater.consultar_version_remota(usar_cache=True)["hay_actualizacion"])
            remote.assert_not_called()

    def test_cache_nueva_version_se_confirma(self):
        with patch.object(updater, "_leer_cache_version", return_value={"version": "99.0.0"}), patch.object(updater, "_http_get", return_value={"ok": True, "data": json.dumps({"version": updater.APP_VERSION}).encode()}), patch.object(updater, "_guardar_cache_version"):
            self.assertFalse(updater.consultar_version_remota(usar_cache=True)["hay_actualizacion"])

    def test_version_invalida(self):
        with patch.object(updater, "_http_get", return_value={"ok": True, "data": b'{"version":"error"}'}), patch.object(updater, "_guardar_cache_version") as cache:
            self.assertFalse(updater.consultar_version_remota()["ok"])
            cache.assert_not_called()


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.w = login.LoginWindow.__new__(login.LoginWindow)
        w = self.w
        w._cerrando = w._actualizacion_verificada = w._actualizacion_en_proceso = False
        w._conectando_bd = w._conexion_verificada = w._conexion_disponible = False
        w._login_pendiente = w._autenticando = w._actualizacion_obligatoria = False
        w.version_remota = "1.0.3"
        w.patch_url = "https://example.invalid/patch.zip"
        w.release_notes = ""
        w.var_estado = Mock()
        w.var_usuario = Mock()
        w.var_usuario.get.return_value = "usuario_prueba"
        w.var_password = Mock()
        w.var_password.get.return_value = "clave_prueba"
        w._habilitar_login = Mock()
        w._verificar_conexion_bd = Mock()

    def test_desarrollo_no_consulta_actualizaciones(self):
        w = self.w
        w._iniciar_verificacion_actualizacion = Mock()
        with patch.object(login, "es_exe", return_value=False):
            w._iniciar_validaciones_inicio()
        self.assertTrue(w._actualizacion_verificada)
        w._iniciar_verificacion_actualizacion.assert_not_called()
        w._verificar_conexion_bd.assert_called_once()

    def test_login_pendiente_se_autentica_una_vez(self):
        w = self.w
        with patch.object(login.threading, "Thread") as thread:
            w._iniciar_login()
            self.assertTrue(w._login_pendiente)
            w._resultado_verificacion_bd(True, None)
            thread.assert_not_called()
            w._actualizacion_completa()
            self.assertTrue(w._autenticando)
            thread.assert_called_once()
            w._iniciar_login()
            thread.assert_called_once()

    def test_actualizacion_opcional_se_puede_posponer(self):
        w = self.w
        w._conexion_disponible = w._conexion_verificada = True
        with patch.object(login, "es_exe", return_value=True), patch.object(login.messagebox, "askyesno", return_value=False):
            w._actualizacion_disponible()
        self.assertTrue(w._actualizacion_verificada)
        self.assertFalse(w._actualizacion_en_proceso)
        w._habilitar_login.assert_called_with(True)

    def test_actualizacion_obligatoria_no_se_puede_posponer(self):
        w = self.w
        w._actualizacion_obligatoria = True
        with patch.object(login, "es_exe", return_value=True), patch.object(login.messagebox, "askyesno", return_value=False):
            w._actualizacion_disponible()
        self.assertFalse(w._actualizacion_verificada)
        w._habilitar_login.assert_called_with(False)

    def test_falla_actualizacion_no_bloquea_login(self):
        w = self.w
        w._conexion_disponible = w._conexion_verificada = True
        w._actualizacion_error("Sin red")
        self.assertTrue(w._actualizacion_verificada)
        w._habilitar_login.assert_called_with(True)

    def test_falla_bd_permite_reintentar_sin_autenticar(self):
        w = self.w
        w._actualizacion_verificada = True
        w._resultado_verificacion_bd(False, "Sin conexión")
        w._habilitar_login.assert_called_with(True)
        with patch.object(login.threading, "Thread") as thread:
            w._iniciar_login()
            thread.assert_not_called()
        self.assertTrue(w._login_pendiente)
        w._verificar_conexion_bd.assert_called_once()


if __name__ == "__main__":
    unittest.main()
