"""Авторизация дашборда: проверка пароля и сессионный доступ."""
import hmac

from fastapi import Request


def check_password(password: str, expected: str) -> bool:
    """Сравнение введённого пароля с ожидаемым в constant-time."""
    return hmac.compare_digest(password, expected)


def is_authed(request: Request) -> bool:
    """Есть ли у запроса активная админ-сессия."""
    return request.session.get("user") == "admin"