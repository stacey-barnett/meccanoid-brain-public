"""Repeat-request guard installed alongside Extended OpenAI Conversation on HA."""

from collections import OrderedDict
import re
import time

ROBOT_SATELLITE = "assist_satellite.barnett_pi5_voice_assist_satellite"
RETRY_REPLY = re.compile(
    r"\b(?:"
    r"(?:did not|didn't|could not|couldn't|don't|do not) (?:quite )?(?:catch|understand|hear|get) (?:that|you|what)"
    r"|(?:say|try) (?:that |it )?again"
    r"|(?:repeat|rephrase) (?:that|it|your request|what you said)"
    r"|one second, i missed that)\b",
    re.I,
)


class RepeatBudget:
    """Keep one automatic retry per consecutive failure streak on the robot only."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.failures = OrderedDict()

    def allow(self, satellite, conversation, text, should_continue):
        if satellite != ROBOT_SATELLITE or not conversation:
            return should_continue
        now = self.clock()
        while self.failures and next(iter(self.failures.values())) <= now:
            self.failures.popitem(last=False)
        failed = RETRY_REPLY.search(text.replace("’", "'"))
        if not failed:
            self.failures.pop(conversation, None)
            return should_continue
        retry_used = conversation in self.failures
        self.failures[conversation] = now + 120
        self.failures.move_to_end(conversation)
        if len(self.failures) > 64:
            self.failures.popitem(last=False)
        return bool(should_continue and not retry_used)


repeat_budget = RepeatBudget()
