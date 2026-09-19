from fastapi.responses import JSONResponse
from typing import Any


def api_response(data: Any = None, status_code: int = 200, message: str = "ok") -> JSONResponse:
    body = {"status": message}
    if data is not None:
        body["data"] = data
    return JSONResponse(status_code=status_code, content=body)
