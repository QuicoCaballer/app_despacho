"""Cifrado de los tokens de Google antes de guardarlos en la base de datos."""
import os

from cryptography.fernet import Fernet, InvalidToken

from .conf import ConfiguracionIncompleta


def _fernet():
    clave = os.environ.get("GMAIL_ENCRYPTION_KEY")
    if not clave:
        raise ConfiguracionIncompleta(["GMAIL_ENCRYPTION_KEY"])
    try:
        return Fernet(clave.encode())
    except ValueError as e:
        raise ConfiguracionIncompleta(["GMAIL_ENCRYPTION_KEY (con formato inválido)"]) from e


def cifrar(texto):
    return _fernet().encrypt(texto.encode()).decode()


def descifrar(token):
    """Devuelve el texto original; ValueError si la clave no corresponde."""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("No se pueden descifrar las credenciales.") from e
