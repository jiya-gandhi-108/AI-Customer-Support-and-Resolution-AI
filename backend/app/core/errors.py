from fastapi import HTTPException, status


class AppError(HTTPException):
    """HTTP error with a stable machine-readable code. Rendered as {"error": {code, message}}."""

    def __init__(self, status_code: int, code: str, message: str, headers: dict | None = None):
        super().__init__(status_code=status_code, detail={"code": code, "message": message}, headers=headers)


def not_found(entity: str = "Resource") -> AppError:
    # Cross-tenant access also returns 404 so the existence of other tenants' records is not revealed.
    return AppError(status.HTTP_404_NOT_FOUND, "not_found", f"{entity} not found")


def forbidden(message: str = "You do not have permission to do this") -> AppError:
    return AppError(status.HTTP_403_FORBIDDEN, "forbidden", message)


def unauthorized(message: str = "Authentication required") -> AppError:
    return AppError(status.HTTP_401_UNAUTHORIZED, "unauthorized", message, {"WWW-Authenticate": "Bearer"})


def conflict(code: str, message: str) -> AppError:
    return AppError(status.HTTP_409_CONFLICT, code, message)


def bad_request(code: str, message: str) -> AppError:
    return AppError(status.HTTP_400_BAD_REQUEST, code, message)
