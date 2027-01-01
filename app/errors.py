class AppError(Exception):
    """A problem we can explain to the visitor in plain words."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
