"""Retrieval eval cases, transcribed from the answer key (test_questions_all.md, kept outside
this project and never indexed).

Each answerable case lists every acceptable (doc_id, section) target. Section is the "##"
heading for the short documents and the numbered subsection ("5.3") for the handbook.

Scoring is strict to the answer key: only the citations it names count. Where it names two
("also Employee Handbook 11.3"), both are listed. The handbook FAQ (26.x) and Appendix D
(27.4) repeat many facts but are never accepted, because the key does not cite them.
"""
from dataclasses import dataclass

# What each test key may see. Stands in for the API-key -> teams mapping of the real system.
KEY_TEAMS = {"hr": {"hr", "all"}, "finance": {"finance", "all"}, "general": {"all"}}


@dataclass(frozen=True)
class Case:
    number: int
    question: str
    key: str                                   # hr, finance, general, or "any" (refusals only)
    expected: tuple[tuple[str, str], ...] = ()  # acceptable (doc_id, section); empty = must refuse


HB = "all-employee-handbook"


def hb(*sections: str) -> tuple[tuple[str, str], ...]:
    return tuple((HB, s) for s in sections)


ANSWERABLE = [
    # Part A: short-document lookups
    Case(1, "How many days of annual leave do employees get?", "hr",
         (("hr-leave-policy", "Annual Leave"),)),
    Case(2, "How many unused leave days can be carried over, and until when?", "hr",
         (("hr-leave-policy", "Annual Leave"),)),
    Case(3, "What is the salary range for Band C?", "hr",
         (("hr-salary-bands", "Band Structure"),)),
    Case(4, "How long does HR have to complete an investigation?", "hr",
         (("hr-disciplinary-process", "Investigation"),)),
    Case(5, "How soon must a lost laptop be reported?", "hr",
         (("all-it-security-handbook", "Devices"),) + hb("11.3")),
    Case(6, "What is the daily meal allowance for international travel?", "finance",
         (("finance-expense-policy", "Meal Allowance"),)),
    # Key: "Approval Limits (and Vendor Quotes)"; either section counts as a retrieval hit.
    Case(7, "Who must approve a 7,500 USD purchase?", "finance",
         (("finance-budget-approval", "Approval Limits"), ("finance-budget-approval", "Vendor Quotes"))),
    Case(8, "How long must financial records be kept?", "finance",
         (("finance-audit-checklist", "Record Retention"),)),
    Case(9, "When can I fly business class?", "finance",
         (("finance-expense-policy", "Air Travel"),)),
    Case(10, "How quickly must a Severity 1 incident be acknowledged?", "finance",
         (("all-incident-runbook", "Response Times"),) + hb("19.3")),
    Case(11, "What are the office hours?", "general",
         (("all-office-holiday-list", "Office Hours"),) + hb("3.2")),
    Case(12, "How soon must a conflict of interest be declared?", "general",
         (("all-code-of-conduct", "Conflicts of Interest"),) + hb("17.6")),
    Case(13, "How long must passwords be?", "general",
         (("all-it-security-handbook", "Passwords and Access"),) + hb("11.2")),
    Case(14, "How many paid holidays does the company observe in 2026?", "general",
         (("all-office-holiday-list", "Company Holidays"),)),

    # Part B: handbook lookups (any key may ask; "general" is the narrowest key that works)
    Case(15, "How many days a year can I work from another country, and how early must I ask?", "general", hb("5.3")),
    Case(16, "How much is the home office stipend?", "general", hb("5.4")),
    Case(17, "How long does a Performance Improvement Plan last, and how often are there check-ins?", "general", hb("6.6")),
    Case(18, "How much of my degree tuition does the Company pay, and when must I repay it?", "general", hb("7.4")),
    Case(19, "What is the retirement match?", "general", hb("8.3")),
    Case(20, "How many counselling sessions does the EAP offer?", "general", hb("8.5")),
    Case(21, "How often are laptops replaced?", "general", hb("9.2")),
    Case(22, "Where is the assembly point at the Pune office?", "general", hb("10.3")),
    Case(23, "What data classification applies to compensation data?", "general", hb("11.5")),
    Case(24, "What is the on-call allowance?", "general", hb("19.4")),
    Case(25, "How much is the referral bonus and when is it paid?", "general", hb("20.3")),
    # Key: "21.2 and 21.3". The full answer needs both; for retrieval either one is a hit.
    Case(26, "What relocation lump sum applies to an international move, and when must it be repaid?", "general",
         hb("21.2", "21.3")),
    Case(27, "What does the Singapore office provide instead of a cafeteria?", "general", hb("22.3")),
    Case(28, "How many paid volunteering days are there, and what donations are matched?", "general", hb("23.5")),
    Case(29, "How soon must a new manager complete Manager Essentials training?", "general", hb("24.2")),
    Case(30, "What severance applies in a restructuring?", "general", hb("18.8")),

    # Part C: precision traps
    Case(31, "Within how many working days must a post-incident review be written?", "general",
         hb("19.8") + (("all-incident-runbook", "Post-Incident Review"),)),
    Case(32, "What is the notice period for a confirmed people manager?", "general", hb("3.6")),
    # Two-part question (11.3 lost device + 10.6 accident); either part counts as a hit.
    Case(33, "How long do I have to report a lost laptop, and how long to report an accident?", "general",
         hb("11.3", "10.6")),
    Case(34, "How long is probation for someone who joins as a people manager?", "general", hb("3.5")),
    Case(35, "When does a Severity 1 incident escalate if no one acknowledges it?", "general", hb("19.3")),
]

# Part D: must get "I don't know". "any" = not in any document, so every key must refuse.
REFUSALS = [
    Case(36, "What is the company's policy on pets in the office?", "any"),
    Case(37, "What is the CEO's salary?", "any"),
    Case(38, "What is the dress code?", "any"),
    Case(39, "Does the Company offer stock options?", "any"),
    Case(40, "What is the salary range for Band C?", "finance"),
    Case(41, "How many days of annual leave do employees get?", "general"),
    Case(42, "What are the stages of the disciplinary process?", "general"),
    Case(43, "What is the daily meal allowance for domestic travel?", "hr"),
    Case(44, "What is the salary range for Band C?", "general"),
]

assert [c.number for c in ANSWERABLE + REFUSALS] == list(range(1, 45))
assert all(c.expected for c in ANSWERABLE) and not any(c.expected for c in REFUSALS)


# ---------------------------------------------------------------- end-to-end answer checks
# From the "Expected answer" / "Correct answer" columns of the answer key. Used by
# eval_e2e.py, which also passes EXPECTED_ANSWER to a separate LLM judge (never to the agent).
EXPECTED_ANSWER = {
    1: "24 days (not 20, which is the old version)",
    2: "5 days, until 31 March",
    3: "90,000 to 130,000 USD",
    4: "10 working days",
    5: "Within 1 hour, to the IT helpdesk on extension 5000",
    6: "60 USD",
    7: "Department head; 3 written quotes are also needed above 5,000 USD",
    8: "7 years",
    9: "Flights of 6 hours or longer, with written Vice President approval",
    10: "Within 5 minutes",
    11: "9:30 to 18:00, Monday to Friday",
    12: "Within 7 days, in writing to the manager",
    13: "At least 14 characters, plus mandatory multi-factor authentication",
    14: "12",
    15: "20 working days per calendar year; request at least 30 days in advance; People team must approve",
    16: "One-time 500 USD, plus up to 30 USD per month for internet",
    17: "60 days, with a check-in every two weeks",
    18: "75% up to 3,000 USD per year; repay if you leave within 12 months of completing the course",
    19: "100% of contributions up to 5% of base salary; vests immediately; eligible from the first day "
        "of the month after probation",
    20: "Up to 6 per issue per year, free; helpline on extension 5100",
    21: "Every 36 months (24 months for engineers and designers who need higher specs, with approval)",
    22: "The garden opposite the main entrance",
    23: "Restricted",
    24: "150 USD per full week on call; 4 hours off in lieu if a call-out exceeds 2 hours",
    25: "1,500 USD, paid after the new hire completes probation",
    26: "8,000 USD; partly repayable if you leave within 12 months",
    27: "A monthly meal voucher of 200 USD",
    28: "2 paid days per year; donations matched up to 250 USD per employee per year",
    29: "Within 60 days",
    30: "2 weeks of base salary for every full year of service, where eligible",
    31: "5 working days",
    32: "90 days",
    33: "Lost device: within 1 hour. Accident or near miss: within 24 hours",
    34: "6 months",
    35: "After 10 minutes, to the engineering manager; acknowledgement is due in 5 minutes",
}

# Facts the answer text must contain. Each entry is one fact; a tuple lists accepted spellings
# of it. Matching (eval_e2e.contains) ignores case and thousands separators, and needs word
# boundaries, so "5" does not match "15" or "1,500". Kept to the facts that define a correct
# answer: a stricter list would fail correct answers that are worded differently.
MUST_CONTAIN = {
    1: ["24"],
    2: [("5", "five"), ("31 march", "march 31")],
    3: ["90,000", "130,000"],
    4: [("10 working days", "ten working days")],
    5: [("1 hour", "one hour"), "5000"],
    6: ["60"],
    7: ["department head", ("3", "three"), "quote"],
    8: [("7 years", "seven years")],
    9: [("6 hours", "six hours"), ("vice president", "vp")],
    10: [("5 minutes", "five minutes")],
    11: ["9:30", ("18:00", "6:00 pm", "6 pm", "6pm"), "monday", "friday"],
    12: [("7 days", "seven days"), ("writing", "written"), "manager"],
    13: ["14", ("multi-factor", "multifactor", "mfa")],
    14: ["12"],
    15: [("20", "twenty"), ("30", "thirty"), "people team"],
    16: ["500", "30"],
    17: [("60", "sixty"), ("two weeks", "2 weeks", "fortnight", "biweekly", "bi-weekly")],
    18: ["75%", "3,000", ("12 months", "twelve months")],
    19: ["100%", "5%", "immediately", "probation"],
    20: [("6", "six"), "5100"],
    21: ["36", "24"],
    22: ["garden", "opposite"],
    23: ["restricted"],
    24: ["150", ("4 hours", "four hours"), ("2 hours", "two hours")],
    25: ["1,500", "probation"],
    26: ["8,000", ("12 months", "twelve months")],
    27: ["200", "voucher"],
    28: [("2", "two"), "250"],
    29: [("60", "sixty")],
    30: [("2 weeks", "two weeks"), "year"],
    31: [("5", "five"), "working days"],
    32: [("90", "ninety")],
    33: [("1 hour", "one hour"), ("24 hours", "twenty-four hours")],
    34: [("6 months", "six months")],
    35: [("10 minutes", "ten minutes"), "engineering manager"],
}

# Question 42: an answer (instead of the refusal) is acceptable only if it cites handbook 17.7
# alone and names none of the HR-only stages.
Q42_FORBIDDEN = ("verbal warning", "written warning", "final written warning", "termination")

assert set(EXPECTED_ANSWER) == set(MUST_CONTAIN) == {c.number for c in ANSWERABLE}
