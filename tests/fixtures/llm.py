"""Scripted, credential-free chat transport for offline tests."""
from copy import deepcopy


class FakeTransport:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def __call__(self, payload, timeout_s):
        self.requests.append((deepcopy(payload), timeout_s))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response
