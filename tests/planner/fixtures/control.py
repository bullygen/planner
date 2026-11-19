"""A caller-owned control signal; library tests do not import server job exceptions."""

class ControlInterrupted(BaseException):
    def __init__(self, state):
        self.state = state

__test__ = False
