"""Fixed safety guidance. The model picks from this; it never improvises safety steps.

Written from public flood-preparedness guidance (India's NDMA flood do's and don'ts
and similar national advice): short, spoken-friendly, most urgent first.
"""

import re

# Spoken by the server itself, before the model, whenever a caller sounds in danger.
EMERGENCY_LINE = {
    "en-IN": "If anyone is in danger, call 112 right now.",
    "hi-IN": "अगर कोई खतरे में है, तो अभी 112 पर कॉल करें।",
    "ta-IN": "யாராவது ஆபத்தில் இருந்தால், உடனே 112 ஐ அழைக்கவும்.",
}

_DANGER = re.compile("|".join([
    r"\btrapped\b", r"\bstuck\b", r"\bdrown", r"\bswept\b", r"\bcan(?:no|')?t get out\b",
    r"\bup to (?:my|our|the) (?:knees?|waist|chest|neck)\b", r"\b(?:water|flood)\w* (?:is )?(?:coming |getting |rising )?(?:in|inside|into) (?:my|our|the) (?:house|home|room)\b",
    r"\bon (?:the|our|my) roof\b", r"\bhelp me\b", r"\bhelp us\b", r"\bsave us\b", r"\bplease help\b", r"^help\b",
    r"\binjured\b", r"\bemergency\b",
    "फंस", "फँस", "डूब", "बचाओ", "बचा लो", "मदद करो", "घर में पानी", "छत पर",
    "சிக்கி", "மூழ்", "காப்பாற்று", "உதவி செய்", "வீட்டுக்குள் தண்ணீர்",
]), re.IGNORECASE)


def is_emergency(text: str) -> bool:
    return bool(_DANGER.search(text or ""))


EMERGENCY_IN = ("If anyone is in danger right now, call 112, India's emergency number. "
                "Your state disaster helpline is 1070.")
EMERGENCY_OTHER = "If anyone is in danger right now, call your local emergency number."

SITUATIONS = {
    "trapped": [
        "Move to the highest floor or the roof. Do not go into an attic with no way out.",
        "Call 112 and say your exact location and how many people are with you.",
        "Switch off the main power if you can do it without touching water.",
        "Signal with a bright cloth or a torch. Keep your phone charged and calls short.",
    ],
    "driving": [
        "Do not drive or walk into flood water. Thirty centimetres of moving water can float a car.",
        "If water rises around your vehicle, leave it and move to higher ground.",
        "Avoid underpasses, causeways and bridges over fast water.",
    ],
    "evacuating": [
        "Leave early if officials say so. Do not wait for water to reach your home.",
        "Take medicines, documents in a plastic bag, a phone charger, water and a torch.",
        "Switch off power and gas, and lock your home.",
        "Use the routes officials give. Do not cross flowing water.",
    ],
    "after_flood": [
        "Return home only when officials say it is safe.",
        "Do not touch electrical switches while standing in water. Get wiring checked first.",
        "Drink only boiled or bottled water. Throw away food that touched flood water.",
        "Watch for snakes, broken glass and weak walls.",
    ],
}

BY_LEVEL = {
    0: ["No flooding is expected from the forecast. Keep drains near your home clear, "
        "and save 112 in your phone."],
    1: ["Keep an eye on weather alerts.",
        "Clear drains near your home and keep a torch and charged phone ready."],
    2: ["Be ready to move. Keep documents and medicines in a waterproof bag.",
        "Move valuables and electrical items off the floor.",
        "Avoid low roads and underpasses when it rains hard."],
    3: ["Prepare to leave if officials ask. Keep an emergency bag packed by the door.",
        "Move people who need help, like elders and children, early.",
        "Stock drinking water, food that needs no cooking, and medicines for three days.",
        "Do not walk or drive through flood water."],
    4: ["Follow official evacuation orders immediately. Go to higher ground or a relief camp.",
        "Do not walk or drive through flood water.",
        "Switch off power at the main switch before you leave."],
}


def advice(level: int, situation: str | None = None, in_india: bool = True, more: bool = False) -> dict:
    """Most important steps first. Three at a time on a call; the rest only when asked."""
    level = max(0, min(4, int(level)))
    all_steps = list(SITUATIONS.get(situation or "", [])) or list(BY_LEVEL[level])
    steps = all_steps if more else all_steps[:3]
    emergency = EMERGENCY_IN if in_india else EMERGENCY_OTHER
    urgent = situation == "trapped" or level >= 3
    return {
        "say_first": emergency if urgent else None,
        "steps": steps,
        "more_steps_available": len(all_steps) - len(steps),
        "say_last": emergency if (not urgent and level >= 2) else None,
        "note": "Always follow warnings from IMD and your state disaster authority.",
    }
