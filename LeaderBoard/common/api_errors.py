from rest_framework.exceptions import APIException


class DomainError(APIException):
    status_code = 409
    default_code = 'conflict'

    def __init__(self, code, message, status_code=409, details=None):
        self.status_code = status_code
        self.domain_details = details
        super().__init__(detail=message, code=code)


def fail(code, message, status_code=409, details=None):
    raise DomainError(code, message, status_code=status_code, details=details)
