"""Exceptions visible to macro authors."""


class IotaError(Exception):
    def __init__(self, message: str, *, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


class TransportError(IotaError):
    """No trustworthy HTTP response."""


class InputUnavailableError(IotaError): ...


class InputBusyError(IotaError): ...


class InputReleaseError(IotaError): ...


class ObservationError(IotaError): ...


class InputExecutionError(IotaError):
    def __init__(self, result):
        super().__init__(f"Input {result.status}: {result.sent}/{result.total}", code=result.reason)
        self.result = result
