"""python -m unittest tests.test_alexa   (needs: pip install cryptography certifi)"""
import base64
import datetime
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mg_alexa as a                                                                    # noqa: E402
from cryptography.hazmat.primitives import hashes                                       # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa                      # noqa: E402

SKILL = "amzn1.ask.skill.11111111-2222-3333-4444-555555555555"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
URL = "https://s3.amazonaws.com/echo.api/test.pem"


def T(title, year, typ="movie"):
    return {"id": f"{title}{year}", "title": title, "year": str(year), "type": typ}


LIB = [T("Alien", 1979), T("Aliens", 1986), T("The Thing", 1982), T("The Thing", 2011), T("Rocky", 1976), T("Rocky II", 1979),
       T("Rocky III", 1982), T("The Lord of the Rings: The Fellowship of the Ring", 2001), T("The Lord of the Rings: The Two Towers", 2002),
       T("The Lord of the Rings: The Return of the King", 2003), T("1917", 2019), T("WALL·E", 2008), T("Amélie", 2001),
       T("Fast & Furious", 2009), T("The Office", "2005–2013", "series"), T("Fargo", 1996), T("Fargo", "2014–2024", "series"),
       T("It", 2017), T("101 Dalmatians", 1961), T("Friends", "1994–2004", "series")]


class Host:
    def __init__(self):
        self.log, self.last, self.st, self.q, self.cur = [], None, {"vlc": False}, False, None
        self.seasons = [{"season": 0, "episodes": [{"path": "sp", "episode": 1}]},
                        {"season": 1, "episodes": [{"path": "101", "episode": 1}, {"path": "102", "episode": 2, "episode2": 3}]},
                        {"season": 2, "episodes": [{"path": "201", "episode": 1}]}]

    def items(self): return LIB
    def play_movie(self, i): self.log.append(("movie", i["title"], i["year"]))
    def episodes(self, i): return self.seasons, self.last, None
    def play_episode(self, i, e): self.log.append(("ep", i["title"], e["path"]))
    def current(self): return self.cur
    def queued(self, by): return self.q

    def vlc(self, c, v=None):
        if c != "status":
            self.log.append((c, v))
        return self.st


def req(name, new=True, attrs=None, **slots):
    return {"session": {"new": new, "attributes": attrs or {}},
            "request": {"type": "IntentRequest", "intent": {"name": name, "slots": {k: {"name": k, "value": str(v)} for k, v in slots.items()}}}}


class Titles(unittest.TestCase):
    def ok(self, said, *want, **k):
        self.assertEqual([i["title"] + str(i["year"])[:4] for i in a.find(LIB, said, **k)], list(want), said)

    def test_find(self):
        self.ok("alien", "Alien1979"); self.ok("aliens", "Aliens1986")
        self.ok("the thing", "The Thing1982", "The Thing2011"); self.ok("the thing 1982", "The Thing1982")
        self.ok("the thing", "The Thing2011", year=2011)
        self.ok("rocky", "Rocky1976"); self.ok("rocky two", "Rocky II1979"); self.ok("rocky 3", "Rocky III1982")
        self.ok("wall e", "WALL·E2008"); self.ok("amelie", "Amélie2001"); self.ok("fast and furious", "Fast & Furious2009")
        self.ok("nineteen seventeen", "19172019"); self.ok("one hundred and one dalmatians", "101 Dalmatians1961")
        self.ok("the two towers", "The Lord of the Rings: The Two Towers2002")
        self.ok("fargo", "Fargo2014", kind="series"); self.ok("the ofice", "The Office2005")
        self.assertEqual(len(a.find(LIB, "lord of the rings")), 3)
        for no in ("titanic", "italian job", "the king", "rocky four"):
            self.ok(no)


class Talk(unittest.TestCase):
    def setUp(self):
        self.h = Host(); self.v = a.Voice(self.h)

    def go(self, *x, late=False, **k): return self.v.handle(req(*x, **k), late)

    def test_movie(self):
        r = self.go("PlayIntent", title="alien")
        self.assertEqual(self.h.log, [("movie", "Alien", "1979")]); self.assertTrue(r["response"]["shouldEndSession"])

    def test_which(self):
        r = self.go("PlayIntent", title="the thing")
        self.assertIn("1982", a.speech_of(r)); self.assertFalse(r["response"]["shouldEndSession"]); self.assertEqual(self.h.log, [])
        for ans in (dict(name="ChooseIntent", ordinal=2), dict(name="ChooseIntent", year=2011), dict(name="PlayIntent", title="the thing 2011")):
            self.h.log.clear(); n = ans.pop("name")
            self.go(n, new=False, attrs=r["sessionAttributes"], **ans); self.assertEqual(self.h.log, [("movie", "The Thing", "2011")])
        self.h.log.clear(); self.go("PlayIntent", title="the thing", late=True); self.assertEqual(len(self.h.log), 1)

    def test_show(self):
        for last, want in ((None, "101"), ("101", "102"), ("102", "201"), (r"\\other\x\102", "201"), ("gone", "101")):
            self.h.log.clear(); self.h.last = last
            self.go("PlayIntent", title="the office"); self.assertEqual(self.h.log, [("ep", "The Office", want)])
        self.h.log.clear(); self.h.last = "201"
        self.assertIn("last episode", a.speech_of(self.go("PlayIntent", title="the office"))); self.assertEqual(self.h.log, [])
        self.assertEqual(a.speech_of(self.go("PlayEpisodeIntent", title="friends", season=1, episode=3)), "Playing Friends, season 1 episode 2.")
        self.assertIn("couldn't find season 9", a.speech_of(self.go("PlayEpisodeIntent", title="friends", season=9, episode=1)))

    def test_control(self):
        self.assertIn("Nothing", a.speech_of(self.go("AMAZON.PauseIntent")))
        self.h.st = {"vlc": True, "state": "paused"}; self.go("AMAZON.PauseIntent"); self.assertEqual(self.h.log, [])
        self.go("AMAZON.ResumeIntent"); self.go("SkipIntent", time="PT5M"); self.go("BackIntent"); self.go("AMAZON.StopIntent")
        self.assertEqual(self.h.log, [("play", None), ("seek", "+300"), ("seek", "-30"), ("close", None)])
        self.h.log.clear(); self.go("AMAZON.StopIntent", new=False); self.assertEqual(self.h.log, [])
        self.h.cur = (LIB[14], "101"); self.go("AMAZON.NextIntent"); self.assertEqual(self.h.log, [("ep", "The Office", "102")])
        self.h.q = True; self.h.log.clear(); self.go("AMAZON.NextIntent"); self.assertEqual(self.h.log, [("next", None)])

    def test_model(self):
        m = a.skill_model([i["title"] for i in LIB])["interactionModel"]["languageModel"]
        vals = [v["name"]["value"].lower() for v in m["types"][0]["values"]]; self.assertEqual(len(vals), len(set(vals)))
        seen = [s for i in m["intents"] for s in i["samples"]]; self.assertEqual(len(seen), len(set(seen)))
        import re
        for i in m["intents"]:
            used = {x for s in i["samples"] for x in re.findall(r"{(\w+)}", s)}
            self.assertEqual(used, {s["name"] for s in i.get("slots", [])}, i["name"])


class Signed(unittest.TestCase):
    def body(self, age=0, skill=SKILL):
        t = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return json.dumps({"context": {"System": {"application": {"applicationId": skill}}}, "request": {"timestamp": t}}).encode()

    def check(self, body, url=URL, key=KEY, skill=SKILL, signed=None):
        a._CERTS.clear()
        sig = base64.b64encode(key.sign(signed or body, padding.PKCS1v15(), hashes.SHA256())).decode()
        return a.verify_request({"SignatureCertChainUrl": url, "Signature-256": sig}, body, skill,
                                fetch=lambda u: b"", key_for=lambda p: KEY.public_key())

    def test_good(self): self.check(self.body())

    def test_bad(self):
        b, other = self.body(), rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for k in (dict(body=self.body(200)), dict(body=self.body(-200)), dict(body=self.body(skill="x")), dict(body=b, skill=""), dict(body=b, key=other),
                  dict(body=b, signed=b + b" "), dict(body=b"[]"), dict(body=b, url="http://s3.amazonaws.com/echo.api/a.pem"),
                  dict(body=b, url="https://s3.amazonaws.com/echo.api/../evil/a.pem"), dict(body=b, url="https://evil.com/echo.api/a.pem"),
                  dict(body=b, url="https://s3.amazonaws.com:444/echo.api/a.pem"), dict(body=b, url="https://s3.amazonaws.com@evil.com/echo.api/a.pem")):
            with self.assertRaises(a.Rejected, msg=str(k)[:90]):
                self.check(**k)
        with self.assertRaises(a.Rejected):
            a.verify_request({}, b, SKILL)


if __name__ == "__main__":
    unittest.main()
