"""Fictional company FAQ (Quarrowind Instruments, invented for this test) + questions.

Every fact uses invented names/numbers so no model can know them without retrieval.
Hindi expected answers are language-neutral (digits, codes) so substring scoring is fair.
"""

from __future__ import annotations

import time

INDEX = "eval-inf-grounding"

FACTS = [
    ("f01", "Quarrowind Instruments accepts returns within 37 days of delivery for any unopened device."),
    ("f02", "The Quarrowind support hotline extension for billing questions is 4419."),
    ("f03", "The flagship Quarrowind thermal camera is model number QW-T812."),
    ("f04", "Quarrowind's warranty on the QW-T812 lasts 29 months from purchase."),
    ("f05", "Quarrowind headquarters is located in the town of Feldmarrow."),
    ("f06", "Standard shipping from Quarrowind takes 6 business days; express shipping takes 2 business days."),
    ("f07", "The Quarrowind loyalty program is called Brightkeel Rewards."),
    ("f08", "Brightkeel Rewards members earn 7 points per dollar spent."),
    ("f09", "Quarrowind's CEO is Ottoline Vashcombe."),
    ("f10", "The QW-T812 battery lasts 13 hours on a single charge."),
    ("f11", "Quarrowind charges a restocking fee of 11 percent on opened devices."),
    ("f12", "Quarrowind's discount code for students is GRADLUMEN26."),
    ("f13", "The Quarrowind repair center processes repairs in 9 business days."),
    ("f14", "Quarrowind's mobile app for configuring devices is called Lumaquill."),
    ("f15", "The QW-T812 is priced at 1,349 dollars."),
]
FACTS_BY_ID = dict(FACTS)

# (id, lang, question, [accepted substrings])  -- case-insensitive match on any
QUESTIONS = [
    ("q01", "en", "How many days do I have to return an unopened Quarrowind device?", ["37"]),
    ("q02", "en", "What is the Quarrowind billing support extension?", ["4419"]),
    ("q03", "en", "What is the model number of Quarrowind's flagship thermal camera?", ["QW-T812", "QWT812"]),
    ("q04", "en", "How long is the warranty on the QW-T812?", ["29 months", "29-month", "twenty-nine"]),
    ("q05", "en", "In which town is Quarrowind headquartered?", ["Feldmarrow"]),
    ("q06", "en", "What is the name of Quarrowind's loyalty program?", ["Brightkeel"]),
    ("q07", "en", "Who is the CEO of Quarrowind?", ["Vashcombe"]),
    ("q08", "en", "What discount code can students use at Quarrowind?", ["GRADLUMEN26"]),
    ("q09", "en", "What is the name of Quarrowind's device configuration app?", ["Lumaquill"]),
    ("q10", "en", "What restocking fee does Quarrowind charge on opened devices?", ["11 percent", "11%", "11 %", "eleven percent"]),
    ("q11", "hi", "Quarrowind का QW-T812 एक बार चार्ज करने पर कितने घंटे चलता है?", ["13"]),
    ("q12", "hi", "Brightkeel Rewards के सदस्यों को हर डॉलर पर कितने पॉइंट मिलते हैं?", ["7"]),
    ("q13", "hi", "Quarrowind का रिपेयर सेंटर मरम्मत में कितने कार्यदिवस लेता है?", ["9", "९"]),
]

INSTRUCTIONS = (
    "You are the Quarrowind Instruments support assistant. Answer in one short sentence "
    "using the company knowledge provided. If you do not know, say you don't know."
)


def score(text: str, expected: list[str]) -> bool:
    t = (text or "").lower()
    return any(e.lower() in t for e in expected)


async def wait_job(mc, job_id: str, timeout_s: float = 300.0, poll_s: float = 0.5) -> dict:
    """Poll get_job_status until COMPLETED/FAILED. Returns status + elapsed."""
    t0 = time.perf_counter()
    polls = 0
    while True:
        st = await mc.get_job_status(job_id)
        polls += 1
        status = getattr(st.status, "value", st.status)
        if str(status).upper() in ("COMPLETED", "FAILED"):
            return {"job_id": job_id, "status": str(status), "error": st.error,
                    "poll_elapsed_ms": (time.perf_counter() - t0) * 1000, "polls": polls}
        if time.perf_counter() - t0 > timeout_s:
            return {"job_id": job_id, "status": f"TIMEOUT({status})", "error": None,
                    "poll_elapsed_ms": (time.perf_counter() - t0) * 1000, "polls": polls}
        await _sleep(poll_s)


async def _sleep(s):
    import asyncio
    await asyncio.sleep(s)


async def ensure_index(mc, log=print) -> dict:
    """Create the grounding index if absent (or if its doc count is wrong). Idempotent."""
    from moss import DocumentInfo

    try:
        info = await mc.get_index(INDEX)
        if info.doc_count == len(FACTS):
            return {"index": INDEX, "created": False, "doc_count": info.doc_count}
        log(f"index {INDEX} has {info.doc_count} docs, expected {len(FACTS)}; recreating")
        await mc.delete_index(INDEX)
    except Exception as e:  # MossError NOT_FOUND
        if "NOT_FOUND" not in str(getattr(e, "code", "")) and "not found" not in str(e).lower():
            raise
    docs = [DocumentInfo(id=i, text=t) for i, t in FACTS]
    t0 = time.perf_counter()
    res = await mc.create_index(INDEX, docs)  # wait=True by default
    return {"index": INDEX, "created": True, "create_ms": (time.perf_counter() - t0) * 1000,
            "job_id": getattr(res, "job_id", None), "doc_count": getattr(res, "doc_count", None)}
