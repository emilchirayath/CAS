"""Per-connection response gate. Automatic safety audio travels separately."""
import re
import time


class WakeGate:
    call = re.compile(
        r"^[\W_]*(?:(?:hey|hi|hello|ok(?:ay)?)[\W_]+)?"
        r"(?:cass?[.\s-]*(?:ie|ee|i)|cassy|kassie|kassy|cass?|c[.\s-]+a[.\s-]+s)\b", re.I
    )

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.until = 0
        self.reset()

    def reset(self):
        self.prefix = ""
        self.active = False
        self.started = None
        self.pending = []

    def hear(self, fragment, finished=False):
        now = self.clock()
        if self.started is None and fragment.strip():
            self.started = now
            self.active = now < self.until
        self.prefix = (self.prefix + fragment)[:128]
        # A partial "cas" can still become "castle" or "casual".
        match = self.call.match(self.prefix)
        if match and (finished or match.end() < len(self.prefix)):
            self.active = True
        return self.active

    def allow_response(self):
        return self.hear("", finished=True)

    def finish(self, interrupted=False):
        if self.active and not interrupted:
            self.until = self.clock() + 8
        self.reset()
