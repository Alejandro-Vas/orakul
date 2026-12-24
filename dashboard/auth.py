"""Авторизация дашборда: проверка пароля, сессионный доступ, защита от перебора."""
import hmac
import time

from fastapi import Request

_LOGIN_WINDOW_SECONDS = 300
_LOGIN_MAX_FAILURES = 5

_failures: dict[str, list[float]] = {}


def check_password(password: str, expected: str) -> bool:
    """Сравнение введённого пароля с ожидаемым в constant-time."""
    return hmac.compare_digest(password, expected)


def is_authed(request: Request) -> bool:
    """Есть ли у запроса активная админ-сессия."""
    return request.session.get("user") == "admin"


def login_blocked(ip: str) -> bool:
    """Заблокирован ли IP после серии неудачных попыток входа."""
    now = time.time()
    attempts = [ts for ts in _failures.get(ip, []) if now - ts < _LOGIN_WINDOW_SECONDS]
    _failures[ip] = attempts
    return len(attempts) >= _LOGIN_MAX_FAILURES


def note_login_failure(ip: str) -> None:
    """Зафиксировать неудачную попытку входа с этого IP."""
    _failures.setdefault(ip, []).append(time.time())


def reset_login_failures(ip: str) -> None:
    """Сбросить счётчик неудачных попыток для IP."""
    _failures.pop(ip, None)