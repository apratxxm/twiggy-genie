class ServiceError(Exception):
    """A refusal with a stable code. REST turns it into JSON, MCP into a tool error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status = status
