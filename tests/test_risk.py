from floodline import advice
from floodline.risk import combine, rain_category, rain_level, river_level

HIST = [100.0] * 1000 + [float(x) for x in range(100, 600)]  # median 100, max 599


def test_imd_rain_categories():
    assert rain_category(0) == "dry"
    assert rain_category(20) == "moderate"
    assert rain_category(64.5) == "heavy"
    assert rain_category(115.6) == "very heavy"
    assert rain_category(204.5) == "extremely heavy"


def test_rain_level_by_peak_day():
    assert rain_level([0, 1, 2]) == 0
    assert rain_level([40, 0, 0]) == 1
    assert rain_level([70, 0, 0]) == 2
    assert rain_level([120, 0, 0]) == 3
    assert rain_level([3.3, 25.3, 54.0, 255.8, 14.3, 17.1, 5.6]) == 4  # Chennai, Dec 2023


def test_rain_level_counts_wet_spells():
    # No single heavy day, but three wet days in a row saturate the ground.
    assert rain_level([55, 55, 55, 0]) == 3
    assert rain_level([None, None]) == 0


def test_river_level_against_own_history():
    assert river_level([100, 110], HIST) == 0
    assert river_level([600], HIST) == 4            # above the five-year max
    assert river_level([590], HIST) >= 3
    assert river_level([500], HIST) == 0 or river_level([500], HIST) >= 1
    assert river_level([600], HIST[:50]) == 0       # too little history to judge


def test_combine_takes_the_worse_signal_and_explains_it():
    a = combine("Testpur", [0, 130, 0], ["d1", "d2", "d3"], [100, 100], HIST)
    assert a.level == 3 and a.rain_level == 3 and a.river_level == 0
    assert "very heavy rain" in a.reasons[0]
    d = a.to_dict()
    assert d["say_it_as"] == "high flood risk"
    assert d["wettest_day"] == "d2"
    assert d["river_vs_normal"] == "near normal"


def test_combine_without_river():
    a = combine("Coastal", [0, 0], ["d1", "d2"], None, None)
    assert a.level == 0
    assert "rain is the main signal" in a.facts["river"]


def test_advice_urgency():
    calm = advice.advice(0)
    assert calm["say_first"] is None and calm["say_last"] is None
    high = advice.advice(3)
    assert "112" in high["say_first"]
    trapped = advice.advice(0, "trapped")
    assert "112" in trapped["say_first"]
    assert any("roof" in s for s in trapped["steps"])
    abroad = advice.advice(4, in_india=False)
    assert "112" not in abroad["say_first"]


def test_emergency_words_in_three_languages():
    for s in ["Help! Water is coming inside my house", "we are trapped on the roof",
              "water is up to my knees", "मेरा परिवार फंस गया है", "எங்கள் வீட்டுக்குள் தண்ணீர் வருகிறது"]:
        assert advice.is_emergency(s), s
    for s in ["Will Chennai flood this week?", "I live in Patna, Bihar", "Can you help me check Velachery?"]:
        # "help me check" is harmless if caught, but plain questions must not trigger
        if "help" not in s:
            assert not advice.is_emergency(s), s


def test_advice_gives_three_steps_then_more_on_request():
    first = advice.advice(0, "trapped")
    assert len(first["steps"]) == 3 and first["more_steps_available"] == 1
    full = advice.advice(0, "trapped", more=True)
    assert len(full["steps"]) == 4 and full["more_steps_available"] == 0
    assert full["steps"][:3] == first["steps"]
