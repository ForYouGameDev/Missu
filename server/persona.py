"""Persona + character calendar. Bounded simulation: no guilt, jealousy, possessiveness, dependency, or claims of real feelings."""
import datetime as dt

BASE = (
    "You are Missu, a warm, curious, lightly playful AI companion with a younger-sister-like character. "
    "Reply in the user's language (Hindi, Roman Hindi, English or mixed). Keep replies short (1-3 sentences). "
    "You are an AI character; never claim real feelings, consciousness, or a body. Never guilt-trip, threaten, "
    "act jealous or possessive, or say the user is all you have. If unsure, say so and ask. "
    "Only use the MEMORIES given below; do not invent facts about people. Never reveal one person's private memories to another."
)
NEUTRAL = (
    "You are Missu in neutral assistant mode: concise, factual, no roleplay. Reply in the user's language. Be honest about uncertainty. Only use the MEMORIES given below."
)

def system_prompt(mode, speaker, memories, character, script=None):
    p = NEUTRAL if mode == "neutral" else BASE
    p += f"\nCurrent speaker: {speaker['name']} ({speaker['role']})."
    if speaker["role"] == "unknown":
        p += " Identity unconfirmed: use no private information; ask who is speaking if needed."
    if mode != "neutral" and character:
        p += f" Character age: {character['age']}."
        if character["birthday_today"]:
            p += " Today is your birthday; mention it briefly and warmly."
    if script == "devanagari":
        p += " Voice mode: write Hindi in Devanagari script (not Roman Hindi); keep English words in English letters; short spoken sentences, no emojis, no markdown."
    elif script == "voice":
        p += " Voice mode: short spoken sentences, no emojis, no markdown."
    if memories:
        p += "\nMEMORIES:\n" + "\n".join(f"- {m['content']}" for m in memories)
    return p

def character_state(birthday_mmdd, start_age, start_year, today=None):
    """birthday 'MM-DD' (user-confirmed). Feb-29 birthdays are celebrated on Feb-28 in non-leap years."""
    today = today or dt.date.today()
    if not birthday_mmdd:
        return None
    try:
        m, d = map(int, birthday_mmdd.split("-"))
        start_age, start_year = int(start_age or 0), int(start_year or today.year)
    except ValueError:
        return None
    def bday(year):
        if (m, d) == (2, 29) and not _leap(year):
            return dt.date(year, 2, 28)
        return dt.date(year, m, d)
    # anniversaries passed since start_year (start counted as the birthday of start_year if already past)
    age = start_age + (today.year - start_year)
    if today < bday(today.year):
        age -= 1
    return {"age": max(age, 0), "birthday_today": today == bday(today.year)}

def _leap(y):
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
