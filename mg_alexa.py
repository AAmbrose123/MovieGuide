"""Alexa for Movie Guide: "Alexa, ask Movie Guide to play ...".

Everything here is about the conversation with Alexa: checking a request really comes from Amazon, working out which
title was meant, building the skill to paste into Amazon's developer console, and what Alexa says back.
Playing, VLC and the library itself stay in movie_guide.py (handed in as `host`)."""
import base64
import datetime
import difflib
import json
import posixpath
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import warnings

INVOCATION = "movie guide"
MAX_AGE = 150                     # seconds; Amazon's own limit for how old a request may be


# ---------------------------------------------------------------- is this really Amazon?
class Rejected(Exception):
    pass


_CERTS, _CERT_LOCK = {}, threading.Lock()


def crypto_ready():
    try:
        import certifi                                      # noqa: F401
        from cryptography.x509 import verification          # noqa: F401
        return True
    except Exception:
        return False


def check_cert_url(url):
    """Amazon only ever publishes its signing certificate in one place."""
    try:
        u = urllib.parse.urlparse(url or "")
        ok = (u.scheme.lower() == "https" and (u.hostname or "").lower() == "s3.amazonaws.com" and u.port in (None, 443)
              and not u.username and not u.password and posixpath.normpath(u.path).startswith("/echo.api/"))
    except ValueError:
        ok = False
    if not ok:
        raise Rejected("signing certificate isn't at Amazon's address")
    return "https://s3.amazonaws.com" + posixpath.normpath(u.path)


def _public_key(pem, now=None):
    """Check the certificate chain (issued for echo-api.amazon.com, in date, by a known authority)."""
    import certifi
    from cryptography import x509
    from cryptography.x509 import verification
    chain = x509.load_pem_x509_certificates(pem)
    roots = []
    with open(certifi.where(), "rb") as f, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for c in re.findall(rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", f.read(), re.S):
            try:
                roots.append(x509.load_pem_x509_certificate(c))
            except ValueError:
                pass                                        # one odd old authority mustn't spoil the rest
    now = now or datetime.datetime.now(datetime.timezone.utc)
    v = verification.PolicyBuilder().store(verification.Store(roots)).time(now) \
        .build_server_verifier(x509.DNSName("echo-api.amazon.com"))
    v.verify(chain[0], chain[1:])
    return chain[0].public_key()


def _fetch(url):
    with urllib.request.urlopen(url, timeout=4) as r:
        return r.read(65536)


def verify_request(headers, body, skill_id, fetch=_fetch, key_for=_public_key):
    """Raise Rejected unless `body` was signed by Amazon just now, for this very skill. Returns the parsed request."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    if not skill_id:
        raise Rejected("no skill ID saved yet")
    url = check_cert_url(headers.get("SignatureCertChainUrl"))
    try:
        sig = base64.b64decode(headers.get("Signature-256") or "", validate=True)
    except ValueError:
        sig = b""
    if not sig:
        raise Rejected("not signed")
    with _CERT_LOCK:
        hit = _CERTS.get(url)
        if not hit or time.time() - hit[0] > 3600:
            try:
                hit = (time.time(), key_for(fetch(url)))
            except Exception as e:
                raise Rejected(f"couldn't check Amazon's certificate ({type(e).__name__})")
            if len(_CERTS) > 8:
                _CERTS.clear()
            _CERTS[url] = hit
    try:
        hit[1].verify(sig, body, padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        raise Rejected("signature doesn't match")
    try:
        d = json.loads(body)
        ts = datetime.datetime.fromisoformat(d["request"]["timestamp"].replace("Z", "+00:00"))
        app_id = (((d.get("context") or {}).get("System") or {}).get("application") or {}).get("applicationId") \
            or d["session"]["application"]["applicationId"]
        age = abs(time.time() - ts.timestamp())
    except Exception:
        raise Rejected("not an Alexa request")
    if age > MAX_AGE:
        raise Rejected("request is too old (is this PC's clock right?)")
    if app_id != skill_id:
        raise Rejected("request is for a different skill - check the skill ID")
    return d


# ---------------------------------------------------------------- which title did they mean?
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
        "seventeen eighteen nineteen".split()
_NUM = {w: str(i) for i, w in enumerate(_ONES)}
_TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "xi": "11", "xii": "12", "xiii": "13"}


def words(s):
    """A title as plain comparable words: no accents or punctuation, numbers as digits, no "the" / "part"."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    s = re.sub(r"['`.]", "", s)
    out = []
    for w in re.findall(r"[a-z0-9]+", s):
        if w == "and":
            continue
        if w == "hundred" and out and out[-1].isdigit() and len(out[-1]) == 1:
            out[-1] += "00"
            continue
        w = _ROMAN.get(w, _NUM.get(w, w))
        w = str(_TENS.get(w, w))
        # "fifty" "1" -> 51, "20" "12" -> 2012, "19" "17" -> 1917
        if w.isdigit() and out and out[-1].isdigit():
            p = out[-1]
            if len(p) == 2 and p[1] == "0" and p != "10" and len(w) == 1 and w != "0":
                out[-1] = str(int(p) + int(w))
                continue
            if len(p) == 3 and p.endswith("00") and len(w) < 3:
                out[-1] = str(int(p) + int(w))
                continue
            if p in ("18", "19", "20") and len(w) == 2:
                out[-1] = p + w
                continue
        out.append(w)
    keep = [w for w in out if w not in ("the", "a", "an", "part")]
    return keep or out


def score(query, title):
    q, t = words(query), words(title)
    if not q or not t:
        return 0.0
    if q == t:
        return 1.0
    qs, ts = "".join(q), "".join(t)
    if qs == ts:
        return 0.99
    r = difflib.SequenceMatcher(None, " ".join(q), " ".join(t)).ratio()
    if len(qs) >= 4 or len(q) > 1:
        if t[:len(q)] == q:                                 # "lord of the rings" -> all three of them
            return max(r, 0.90)
        if len(q) > 1 and all(w in t for w in q):
            return max(r, 0.82)
    # a different number is a different film: "rocky 2" isn't "rocky 3"
    if [w for w in q if w.isdigit()] != [w for w in t if w.isdigit()]:
        r -= 0.18
    return r


GOOD, NEAR = 0.74, 0.03


def find(items, query, kind=None, year=None):
    """The titles that fit best: [] nothing close, one = sure, more = ask."""
    pool = [i for i in items if not kind or i["type"] == kind]
    if year:
        pool = [i for i in pool if str(i.get("year") or "")[:4] == str(year)] or pool
    queries = [q for q in (query if isinstance(query, (list, tuple)) else [query]) if q]
    for q in queries:
        m = re.match(r"^(.*\S)\s+(?:from\s+)?((?:19|20)\d\d)$", q.strip())
        got = _best(pool, q)
        if m and (not got or got[0][0] < 0.99):              # "the thing 1982"
            dated = [(s, i) for s, i in _best(pool, m.group(1)) if str(i.get("year") or "")[:4] == m.group(2)]
            got = dated or got
        if got:
            return [i for _, i in got]
    return []


def _best(pool, q):
    sc = sorted(((score(q, i["title"]), i) for i in pool), key=lambda x: (-x[0], str(x[1].get("year") or "")))
    sc = [x for x in sc if x[0] >= GOOD]
    if sc and sc[0][0] >= 0.99:
        return [x for x in sc if x[0] >= 0.99]
    return [x for x in sc if sc[0][0] - x[0] <= NEAR]


# ---------------------------------------------------------------- which episode?
def flat(seasons):
    """Every episode in watching order; specials only if there's nothing else."""
    reg = [s for s in seasons if s.get("season")]
    return [dict(e, season=s["season"]) for s in (reg or seasons) for e in s["episodes"]]


def pick_episode(seasons, last=None, season=None, episode=None, step=1):
    """-> (episode or None, why): asked | next | first | lost | end | missing | none"""
    eps = flat(seasons)
    if season is not None or episode is not None:
        every = [dict(e, season=s["season"]) for s in seasons for e in s["episodes"]]
        if season is None:
            season = eps[0]["season"] if eps else 1
        in_season = [e for e in every if e["season"] == season]
        if episode is None:
            return (in_season[0], "asked") if in_season else (None, "missing")
        for e in in_season:
            a = e.get("episode")
            if a is not None and a <= episode <= (e.get("episode2") or a):
                return e, "asked"
        return None, "missing"
    if not eps:
        return None, "none"
    if not last:
        return eps[0], "first"
    key = lambda p: re.split(r"[\\/]", str(p))[-1].lower()
    i = next((n for n, e in enumerate(eps) if e["path"] == last), None)
    if i is None:
        i = next((n for n, e in enumerate(eps) if key(e["path"]) == key(last)), None)
    if i is None:
        return eps[0], "lost"
    if not 0 <= i + step < len(eps):
        return None, "end"
    return eps[i + step], "next"


def seconds(iso):
    """Alexa's way of writing a length of time (PT5M, PT1H30M, PT30S) in seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", iso or "")
    return sum(int(v or 0) * k for v, k in zip(m.groups(), (86400, 3600, 60, 1))) if m else 0


# ---------------------------------------------------------------- the skill, to paste into Amazon's console
def slot_titles(titles):
    out, seen = [], set()
    for t in titles:
        v = unicodedata.normalize("NFKC", str(t or "")).replace("&", " and ").replace("’", "'")
        v = re.sub(r"\s+", " ", re.sub(r"[^\w\s'\-]|_", " ", v)).strip(" -'")[:140].strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append({"name": {"value": v}})
    return out[:20000] or [{"name": {"value": "the matrix"}}]


def skill_model(titles, invocation=INVOCATION):
    T, N = "LIBRARY_TITLE", "AMAZON.NUMBER"
    go = ["play", "watch", "start", "put on"]

    def intent(name, samples, **slots):
        return {"name": name, "slots": [{"name": k, "type": v} for k, v in slots.items()], "samples": samples}
    intents = [
        intent("PlayIntent", [f"{g} {{title}}" for g in go] + ["{title}", "continue {title}", "play some {title}",
               "play the next episode of {title}", "play the next {title}"], title=T),
        intent("PlayMovieIntent", [f"{g} the movie {{title}}" for g in go] + ["the movie {title}", "play the film {title}"], title=T),
        intent("PlayShowIntent", [f"{g} the show {{title}}" for g in go] + ["the show {title}", "play the series {title}"], title=T),
        intent("PlayYearIntent", [f"{g} {{title}} from {{year}}" for g in go], title=T, year="AMAZON.FOUR_DIGIT_NUMBER"),
        intent("PlayEpisodeIntent",
               [f"{g} {{title}} season {{season}} episode {{episode}}" for g in go]
               + ["play season {season} episode {episode} of {title}", "play episode {episode} of {title}",
                  "play {title} episode {episode}", "play season {season} of {title}", "play {title} season {season}",
                  "{title} season {season} episode {episode}", "play season {season} episode {episode}"],
               title=T, season=N, episode=N),
        intent("ChooseIntent", ["the {ordinal} one", "the {ordinal}", "{ordinal} one", "number {number}", "the one from {year}",
                                "from {year}", "{year}"],
               ordinal="AMAZON.Ordinal", number=N, year="AMAZON.FOUR_DIGIT_NUMBER"),
        intent("SkipIntent", ["skip ahead {time}", "skip forward {time}", "go forward {time}", "fast forward {time}", "skip {time}",
                              "skip ahead", "fast forward"], time="AMAZON.DURATION"),
        intent("BackIntent", ["go back {time}", "rewind {time}", "skip back {time}", "rewind"], time="AMAZON.DURATION"),
        intent("WhatIntent", ["what's playing", "what is playing", "what is this", "what am i watching"]),
        {"name": "AMAZON.PauseIntent", "samples": ["pause the movie", "pause the show", "pause it"]},
        {"name": "AMAZON.ResumeIntent", "samples": ["unpause", "keep playing", "resume the movie", "resume the show"]},
        {"name": "AMAZON.NextIntent", "samples": ["next episode", "play the next episode", "play the next one"]},
        {"name": "AMAZON.PreviousIntent", "samples": ["previous episode", "play the previous episode", "last episode"]},
        {"name": "AMAZON.StopIntent", "samples": ["stop the movie", "stop the show", "turn it off", "stop playing"]},
        {"name": "AMAZON.CancelIntent", "samples": []}, {"name": "AMAZON.HelpIntent", "samples": []},
        {"name": "AMAZON.FallbackIntent", "samples": []}, {"name": "AMAZON.NavigateHomeIntent", "samples": []}]
    return {"interactionModel": {"languageModel": {"invocationName": invocation, "intents": intents,
                                                   "types": [{"name": T, "values": slot_titles(titles)}]}}}


# ---------------------------------------------------------------- the conversation
def say(text, ask=None, attrs=None):
    """ask = keep listening, and say this if nobody answers."""
    r = {"outputSpeech": {"type": "PlainText", "text": text}, "shouldEndSession": not ask}
    if ask:
        r["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": ask}}
    return {"version": "1.0", "sessionAttributes": attrs or {}, "response": r}


def speech_of(out):
    return (((out or {}).get("response") or {}).get("outputSpeech") or {}).get("text") or ""


def _slot(intent, name):
    """What was said, then the library title Alexa thinks it is."""
    s = (intent.get("slots") or {}).get(name) or {}
    out = [s["value"]] if s.get("value") and s["value"] != "?" else []
    for a in ((s.get("resolutions") or {}).get("resolutionsPerAuthority") or []):
        if (a.get("status") or {}).get("code") == "ER_SUCCESS_MATCH":
            out += [v["value"]["name"] for v in a.get("values") or []][:3]
    return out


def _int(intent, name):
    v = _slot(intent, name)
    m = re.match(r"^\d+", v[0]) if v else None
    return int(m.group()) if m else None


def _name(it, dated):
    return f"{it['title']} from {str(it['year'])[:4]}" if dated and it.get("year") else it["title"]


HELP = "Say play and the name of a movie or show. You can also say pause, resume, stop, next episode, or skip ahead five minutes."
WHAT = "What would you like to watch?"


class Voice:
    """host: items() -> [{id,title,year,type,...}]; play_movie(it); episodes(it) -> (seasons, last path);
    play_episode(it, ep); current() -> (show item, path) or None; queued(by) -> is VLC working
    through a queue with something after / before this; vlc(cmd, val) -> status dict."""

    def __init__(self, host):
        self.host = host

    def handle(self, d, late=False):
        """late: Alexa has already answered (Movie Guide was still opening), so nobody can be asked anything."""
        req, ses = d.get("request") or {}, d.get("session") or {}
        kind = req.get("type")
        if kind == "LaunchRequest":
            return say("Movie Guide here. " + WHAT, WHAT)
        if kind != "IntentRequest":
            return {"version": "1.0", "response": {}}
        it, attrs = req.get("intent") or {}, ses.get("attributes") or {}
        name, talking = it.get("name") or "", not ses.get("new", True)
        if name in ("PlayIntent", "PlayMovieIntent", "PlayShowIntent", "PlayYearIntent", "PlayEpisodeIntent"):
            return self.play(it, attrs, {"PlayMovieIntent": "movie", "PlayShowIntent": "series", "PlayEpisodeIntent": "series"}.get(name), late)
        if name == "ChooseIntent":
            return self.choose(it, attrs, late)
        if name == "AMAZON.HelpIntent":
            return say(HELP, WHAT)
        if name in ("AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent") or (name == "AMAZON.StopIntent" and talking):
            return say("Okay.")
        if name == "AMAZON.FallbackIntent" or not name:
            return say("Sorry, I didn't get that. " + WHAT, HELP, attrs)
        return self.control(name, it)

    # -- playing
    def play(self, it, attrs, kind, late):
        q, year = _slot(it, "title"), _int(it, "year")
        season, episode = _int(it, "season"), _int(it, "episode")
        if not q:
            if season is not None or episode is not None:     # "season 2 episode 3" of what's on now
                cur = self.host.current()
                if cur:
                    return self.start(cur[0], season, episode)
            return say("I didn't catch the title. " + WHAT, WHAT)
        items = self.host.items()
        if attrs.get("ids"):                                  # answering "which one?"
            hits = find([i for i in items if i["id"] in attrs["ids"]], q, None, year)
            if len(hits) == 1:
                return self.start(hits[0], attrs.get("season"), attrs.get("episode"))
        if not items:
            return say("Your Movie Guide library is empty right now.")
        hits = find(items, q, kind, year) or (find(items, q, None, year) if kind else [])
        if not hits:
            return say(f"I couldn't find {q[0]} in your library.")
        if len(hits) > 1 and not late:
            return self.which(hits, season, episode)
        return self.start(hits[0], season, episode)

    @staticmethod
    def which(hits, season, episode):
        top = hits[:3]
        same = len({" ".join(words(i["title"])) for i in top}) < len(top)
        names = []
        for i in top:
            n = _name(i, same)
            if same and len({x["type"] for x in top}) > 1:
                n = ("the show " if i["type"] == "series" else "the movie ") + n
            names.append(n)
        q = "Which one: " + ", ".join(names[:-1]) + ", or " + names[-1] + "?"
        return say((f"I found {len(hits)} of those. " if len(hits) > 3 else "") + q, q + " You can say the first one.",
                   {"ids": [i["id"] for i in top], "season": season, "episode": episode})

    def choose(self, it, attrs, late):
        ids, year = attrs.get("ids") or [], _int(it, "year")
        items = self.host.items()
        if not ids:                                           # no question open: "1917" is a title
            if year:
                return self.play({"slots": {"title": {"value": str(year)}}}, {}, None, late)
            return say(WHAT, WHAT)
        opts = [i for x in ids for i in items if i["id"] == x]
        n = _int(it, "ordinal") or _int(it, "number")
        got = [opts[n - 1]] if n and n <= len(opts) else [i for i in opts if year and str(i.get("year") or "")[:4] == str(year)]
        if len(got) != 1:
            return say("Sorry, which one? Say the first one, or the second one.", "Say the first one, or the second one.", attrs)
        return self.start(got[0], attrs.get("season"), attrs.get("episode"))

    def start(self, it, season=None, episode=None):
        t = it["title"]
        if it["type"] != "series":
            err = self.host.play_movie(it)
            return say(err or f"Playing {t}.")
        seasons, last, err = self.host.episodes(it)
        if err:
            return say(err)
        ep, why = pick_episode(seasons, last, season, episode)
        if why == "missing":
            what = " ".join(x for x in (f"season {season}" if season is not None else "", f"episode {episode}" if episode is not None else "") if x)
            return say(f"I couldn't find {what} of {t}.")
        if why == "none":
            return say(f"I couldn't find any episodes of {t}.")
        if why == "end":
            return say(f"You've played the last episode of {t}. To start again, ask for season 1 episode 1.")
        return self._episode(it, ep, {"first": f"Starting {t},", "lost": f"I lost track of where you were in {t}, so I'm playing"}.get(why, f"Playing {t},"))

    def _episode(self, it, ep, lead):
        err = self.host.play_episode(it, ep)
        n = f" season {ep['season']}" if ep.get("season") else ""
        n += f" episode {ep['episode']}" if ep.get("episode") is not None else ""
        return say(err or f"{lead}{n}.")

    # -- what's on now
    def control(self, name, it):
        h, none = self.host, say("Nothing is playing right now.")
        st = h.vlc("status")
        if not st.get("vlc"):
            if name == "AMAZON.NextIntent":
                return self.step(1, st) or none
            return none
        state = st.get("state")
        if name == "AMAZON.StopIntent":
            h.vlc("close")
            return say("Stopped.")
        if name in ("AMAZON.NextIntent", "AMAZON.PreviousIntent"):
            return self.step(1 if name == "AMAZON.NextIntent" else -1, st) or say("I'm not sure which show that is. Tell me what to play.", WHAT)
        if state not in ("playing", "paused"):
            return none
        if name == "AMAZON.PauseIntent":                      # VLC's pause is a switch: only flip it the right way
            if state == "playing":
                h.vlc("pause")
            return say("Paused.")
        if name == "AMAZON.ResumeIntent":
            if state == "paused":
                h.vlc("play")
            return say("Okay.")
        if name in ("SkipIntent", "BackIntent"):
            n = seconds((_slot(it, "time") or [""])[0]) or 30
            h.vlc("seek", ("+" if name == "SkipIntent" else "-") + str(n))
            return say("Okay.")
        if name == "WhatIntent":
            cur = h.current()
            return say(f"This is {cur[0]['title']}." if cur else f"This is {st.get('title') or 'something I do not recognise'}.")
        return say("Sorry, I can't do that. " + HELP)

    def step(self, by, st):
        if st.get("vlc") and self.host.queued(by):              # a queue is playing: VLC already knows what's next
            self.host.vlc("next" if by > 0 else "prev")
            return say("Okay.")
        cur = self.host.current()
        if not cur or cur[0]["type"] != "series":
            return None
        seasons, _, err = self.host.episodes(cur[0])
        if err:
            return say(err)
        ep, why = pick_episode(seasons, cur[1], step=by)
        if why != "next":
            return say(f"There isn't {'another' if by > 0 else 'an earlier'} episode of {cur[0]['title']}.")
        return self._episode(cur[0], ep, f"Playing {cur[0]['title']},")
