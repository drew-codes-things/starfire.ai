from __future__ import annotations

import re

from chat_stream import _sse_line
from pc_session import event_of

NOTHING_HAPPENED_NOTE = "\n\n(This model only chats here: it has no tools, so nothing was sent, saved, changed or bought.)"
DEEDS = (r"sent|e-?mailed|messaged|replied|saved|stored|added|created|made|scheduled|booked|reserved|ordered|bought|purchased|"
         r"paid|deleted|removed|updated|changed|edited|moved|set|turned|switched|opened|started|stopped|run|ran|executed|"
         r"installed|uploaded|downloaded|posted|cancelled|canceled|noted|remembered|reminded|searched|looked up")
CLAIMS_A_DEED = re.compile(rf"\bI(?:['\u2019]ve| have)?(?: (?:just|now|already|successfully|also))* (?:{DEEDS})\b", re.IGNORECASE)


def claims_a_deed(text: str) -> bool:
    return CLAIMS_A_DEED.search(text) is not None


async def honest_about_deeds(chunks):
    written = []
    try:
        async for chunk in chunks:
            event = event_of(chunk)
            written.append(event.get("delta") or "")
            if event.get("done") and claims_a_deed("".join(written)):
                yield _sse_line({"delta": NOTHING_HAPPENED_NOTE})
            yield chunk
    finally:
        await chunks.aclose()
