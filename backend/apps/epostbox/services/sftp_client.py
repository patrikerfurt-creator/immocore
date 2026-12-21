"""Dünne SFTP-Hülle um paramiko für die epostbox.

Der Abgleich (``uebertragung_service``) spricht nur diese Schnittstelle an;
Tests ersetzen sie durch eine Attrappe. Zwei Fehlerklassen werden bewusst
unterschieden, weil davon abhängt, ob ein erneuter Upload gefahrlos ist:

* ``VerbindungsFehler``: vor dem Schreiben der Datei (Verbindung, Login) -
  es kann nichts angekommen sein, ein späterer Versuch ist sicher.
* ``UploadFehler``: während/nach dem Schreiben - die Datei kann bereits bei
  der epostbox liegen und gedruckt werden. Kein automatischer Neuversuch.
"""
import base64
import logging
import posixpath

from django.conf import settings

logger = logging.getLogger(__name__)


class VerbindungsFehler(Exception):
    """Verbindung oder Anmeldung gescheitert - es wurde nichts übertragen."""


class UploadFehler(Exception):
    """Fehler beim Schreiben einer Datei - Übertragung ungewiss."""


class EpostboxSftp:
    """Kontextmanager: ``with EpostboxSftp() as sftp: sftp.hochladen(...)``."""

    def __init__(self):
        self._ssh = None
        self._sftp = None
        self.basis = settings.EPOSTBOX_SFTP_VERZEICHNIS or '/'

    # -- Verbindung ---------------------------------------------------------
    def __enter__(self):
        import paramiko

        try:
            ssh = paramiko.SSHClient()
            hostkey = (settings.EPOSTBOX_SFTP_HOSTKEY or '').strip()
            if hostkey:
                typ, schluessel = hostkey.split()[:2]
                key = paramiko.PKey.from_type_string(typ, base64.b64decode(schluessel))
                ssh.get_host_keys().add(
                    f'[{settings.EPOSTBOX_SFTP_HOST}]:{settings.EPOSTBOX_SFTP_PORT}', typ, key,
                )
                ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
            else:
                logger.warning('epostbox: EPOSTBOX_SFTP_HOSTKEY nicht gesetzt - Hostschlüssel wird nicht geprüft.')
                ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            ssh.connect(
                hostname=settings.EPOSTBOX_SFTP_HOST,
                port=settings.EPOSTBOX_SFTP_PORT,
                username=settings.EPOSTBOX_SFTP_USER,
                password=settings.EPOSTBOX_SFTP_PASSWORD or None,
                key_filename=settings.EPOSTBOX_SFTP_KEY_FILE or None,
                timeout=20, banner_timeout=20, auth_timeout=20,
                allow_agent=False, look_for_keys=False,
            )
            self._ssh = ssh
            self._sftp = ssh.open_sftp()
            self._sftp.get_channel().settimeout(60)
        except Exception as exc:  # noqa: BLE001 - jede Art Verbindungsproblem
            self.__exit__(None, None, None)
            raise VerbindungsFehler(f'{type(exc).__name__}: {exc}') from exc
        return self

    def __exit__(self, *exc):
        for teil in (self._sftp, self._ssh):
            try:
                if teil is not None:
                    teil.close()
            except Exception:  # noqa: BLE001
                pass
        self._sftp = self._ssh = None
        return False

    # -- Operationen ---------------------------------------------------------
    def _pfad(self, name: str) -> str:
        return posixpath.join(self.basis, name)

    def hochladen(self, lokaler_pfad: str, remote_name: str) -> None:
        try:
            self._sftp.put(lokaler_pfad, self._pfad(remote_name), confirm=False)
        except Exception as exc:  # noqa: BLE001
            raise UploadFehler(f'{type(exc).__name__}: {exc}') from exc

    def lese_text(self, name: str):
        """Inhalt einer Textdatei relativ zum Basisordner, ``None`` wenn sie fehlt."""
        try:
            with self._sftp.open(self._pfad(name), 'r') as fh:
                return fh.read().decode('utf-8', errors='replace')
        except FileNotFoundError:
            return None
        except OSError as exc:
            if getattr(exc, 'errno', None) == 2:
                return None
            raise

    def liste(self, ordner: str) -> list:
        """Dateinamen in einem Unterordner, leere Liste wenn er fehlt."""
        try:
            return self._sftp.listdir(self._pfad(ordner))
        except FileNotFoundError:
            return []
        except OSError as exc:
            if getattr(exc, 'errno', None) == 2:
                return []
            raise
