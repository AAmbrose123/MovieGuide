"""
Movie Guide - a visual guide to the movies and shows in your folders.

Shows posters, IMDb / Rotten Tomatoes / Metacritic scores, cast and plot,
using data from OMDb (free API key: https://www.omdbapi.com/apikey.aspx).

Run:   pythonw movie_guide.py      (or double-click "Movie Guide.bat")
Needs: pip install pywebview       (falls back to your web browser without it)
"""

import hashlib
import http.client
import html as html_mod
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import ssl


def _setup_tls():
    """Trust what Windows trusts AND Mozilla's list of certificate authorities (certifi, bundled in the exe).
    Python only sees the root certificates a PC already has saved, and Windows only saves them as they're
    needed, so on some PCs every HTTPS request (updates, IMDb, posters) failed with
    "certificate verify failed: unable to get local issuer certificate"."""
    try:
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx.load_verify_locations(certifi.where())
        except Exception:
            pass
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx)))
    except Exception:
        pass


_setup_tls()


def _is_cert_error(e):
    while e is not None:
        if isinstance(e, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e):
            return True
        e = getattr(e, "reason", None) if not isinstance(e, ssl.SSLError) else None
    return False


def _win_download(url, dest=None, headers=None, timeout=120):
    """Last resort: Windows' own curl.exe, which checks certificates the way Windows itself does
    (and fetches a missing root certificate from Microsoft when it needs one)."""
    curl = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe"
    if os.name != "nt" or not curl.exists():
        raise OSError("no fallback downloader")
    args = [str(curl), "-sSfL", "--max-time", str(int(timeout))]
    for k, v in (headers or {}).items():
        args += ["-H", f"{k}: {v}"]
    args += ["-o", str(dest)] if dest else []
    r = subprocess.run(args + [url], capture_output=True, timeout=timeout + 15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise OSError((r.stderr or b"").decode("utf-8", "replace").strip() or f"curl failed ({r.returncode})")
    return r.stdout
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import mg_alexa

APP_NAME = "Movie Guide"
VERSION = "3.16.0"                       # set automatically by the GitHub build from the release tag
GITHUB_REPO = "AAmbrose123/MovieGuide"  # where updates are published
FROZEN = getattr(sys, "frozen", False)  # True when running as the built MovieGuide.exe
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HERE))   # files packed inside the exe
UI_FILE = BUNDLE / "guide_ui.html"

_base = os.environ.get("APPDATA") or str(Path.home() / ".config")
DATA_DIR = Path(os.environ.get("MOVIEGUIDE_DATA", Path(_base) / "MovieGuide"))
POSTER_DIR = DATA_DIR / "posters"
CUSTOM_POSTER_DIR = HERE / "custom posters"
COVER_EXTS = (".jpg", ".jpeg", ".png", ".webp")
CONFIG_FILE = DATA_DIR / "config.json"
CACHE_FILE = DATA_DIR / "cache.json"

OMDB_URL = os.environ.get("MOVIEGUIDE_OMDB_URL", "https://www.omdbapi.com/")
IMDB_GQL = os.environ.get("MOVIEGUIDE_IMDB_GQL", "https://caching.graphql.imdb.com/")
SUGGEST_URL = os.environ.get("MOVIEGUIDE_SUGGEST_URL", "https://v3.sg.media-imdb.com/suggestion/")
UA = {"User-Agent": "MovieGuide/1.0"}

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg",
             ".ts", ".m2ts", ".webm", ".flv", ".divx", ".iso", ".vob",
             ".asf", ".rm", ".rmvb", ".ogm", ".ogv", ".3gp", ".mts", ".m2v", ".f4v", ".mpe", ".qt",
             ".dv", ".xvid", ".wtv", ".dvr-ms", ".mk3d"}
ARCHIVE_EXT = {".rar", ".zip", ".7z", ".r00", ".r01", ".001", ".tar", ".gz"}
SKIP_WORDS = re.compile(r"(?i)(?<![a-z])(samples?|trailers?|featurettes?|extras\d+|extra\d+|deleted[ ._-]?scenes?|"
                        r"behind[ ._-]the[ ._-]scenes|bloopers?|gag[ ._-]?reel)(?![a-z])")
EXTRA_DIRS = {"extras", "extra", "featurettes", "bonus", "bonus features", "samples", "sample", "trailers",
              "behind the scenes", "deleted scenes", "interviews", "shorts", "other"}
EPISODE_RE = re.compile(r"(?i)(\bS\d{1,2}[ ._-]?E\d{1,3}\b|\b\d{1,2}x\d{2,3}\b)")
SHOW_MARK_RE = re.compile(
    r"(?i)(\bS\d{1,2}(?:[ ._-]?E\d{1,3})?(?:[ ._-]?-?[ ._-]?S?\d{0,2})?\b|\bSeasons?[ ._-]?\d+|"
    r"\bComplete[ ._-]Series\b|\b\d{1,2}x\d{2,3}\b)")
EP_LOOSE_RE = re.compile(
    r"(?i)(^\d{3,4}\s*[-+_.]\s|\s-\s\d{3}\b|-\s?\d{2}\s?-|_\d{2}\.\w{2,4}$|\b(?:ep|episode)[ ._-]?\d{1,3}\b|"
    r"\bE\d{2,3}\b|\b\d{1,2}x\d{2}\b|\bS\d{1,2}[ ._-]?E\d{1,3}\b)")
# things that are NOT movies/shows (for messy folders like Downloads)
GAME_FILE_EXT = {".exe", ".dll", ".pak", ".ucas", ".utoc", ".bik", ".bk2", ".usm", ".big", ".vpk", ".gcf",
                 ".esp", ".esm", ".ba2", ".bsa", ".rpf", ".forge", ".sys", ".msi", ".nsp", ".xci", ".iso_"}
GAME_DIR_NAMES = {"binaries", "_commonredist", "engine", "paks", "redist", "directx", "steamworks shared",
                  "bepinex", "ue4ss", "reshade-shaders", "mods", "plugins", "x64", "x86", "win64", "bin"}
GAME_NAME_RE = re.compile(
    r"(?i)(-(rune|codex|skidrow|empress|tenoke|flt|plaza|cpy|reloaded|prophet|darksiders|razor1911|hoodlum|"
    r"doge|tinyiso|elamigos|gog|p2p|kaos|i_know)\b|(?<![a-z])(fitgirl|dodi|elamigos|repack|trainer|crack(ed)?|"
    r"update|patch|hotfix|mod(s|pack)?|reshade|ue4ss|bepinex|setup|installer|portable|keygen|sdk|"
    r"x64|win64|macos|apk|emulator|texture(s)?|hd textures|gamedrive)(?![a-z])|(?<![a-z])v\d+(\.\d+){1,3}\b|"
    r"\b\d{4}-\d{2}-\d{2}t\d{2}-\d{2}z\b)")
RECORDING_RE = re.compile(
    r"(?i)(^(recording|screen ?recording|capture|clip|replay|obs|nvidia|shadowplay|vid|img|pxl|mvi)[ _-]|"
    r"\d{4}-\d{2}-\d{2}[ _]\d{2}[-.]\d{2}[-.]\d{2}|\bcompressed\b|\bgameplay\b|^\d{8}_\d{6})")
MIN_VIDEO = 40 * 2 ** 20        # in mixed folders, anything smaller is a clip/sample, not an episode or film


def looks_like_game(name):
    """Name says game/software and nothing says movie (no year, no SxxEyy)."""
    plain = re.sub(r"(?i)\d{4}-\d{2}-\d{2}t\d{2}-\d{2}z", "", name)
    has_year = re.search(r"(?<![A-Za-z0-9])(19\d{2}|20\d{2})(?![0-9])", plain)   # not "Razor1911"
    return bool(GAME_NAME_RE.search(name)) and not EPISODE_RE.search(name) and not has_year


SEASON_DIR_RE = re.compile(r"(?i)^(season|series|s)[ ._-]?\d{1,2}\b|^specials$")
JUNK_RE = re.compile(
    r"(?i)\b(2160p|1080p|1080i|720p|576p|480p|4k|uhd|hdr10?\+?|hdr|dv|dolby[ .]?vision|"
    r"blu-?ray|bdrip|brrip|bd|remux|web-?dl|webrip|web|hdtv|hdrip|dvdrip|dvdscr|dvd|"
    r"x26[45]|h[ .]?26[45]|hevc|avc|xvid|divx|10bit|8bit|aac\d?(?:[ .]\d)?|ac3|eac3|"
    r"ddp?\d?(?:[ .]\d)?|dts(?:-hd)?|truehd|atmos|flac|mp3|5[ .]1|7[ .]1|"
    r"proper|repack|extended|unrated|remastered|directors[ .]?cut|imax|"
    r"internal|limited|multi|dubbed|subbed|nf|amzn|dsnp|hmax|atvp|hulu|yts|yify|rarbg|"
    r"complete|criterion)\b")
YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
AMBIG_JUNK = {"limited", "complete", "proper", "internal", "web"}


# --------------------------------------------------------------------------- helpers

def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def item_id(path):
    return hashlib.sha1(os.path.normcase(path).encode("utf-8", "ignore")).hexdigest()[:14]


def parse_name(name, is_file):
    """Turn 'The.Matrix.1999.1080p.BluRay.x264-GRP.mkv' into ('The Matrix', 1999, False)."""
    base = os.path.splitext(name)[0] if is_file else name
    s = re.sub(r"^\s*[\[\{][^\]\}]*[\]\}]\s*", "", base)        # leading [Group] tag
    show = bool(SHOW_MARK_RE.search(s))
    s = s.replace("_", " ")
    s = re.sub(r"(?<=\w)\.(?=\w)", " ", s)                       # dots used as spaces
    s = re.sub(r"(?<=\s)\.|\.(?=\s)", " ", s)

    cut = len(s)
    m = SHOW_MARK_RE.search(s)
    if m and m.start() > 0:
        cut = min(cut, m.start())
    # words like "Limited", "Complete", "Extended" are also real title words ("The Darjeeling Limited"):
    # they only count as release tags when they come after the year
    years = [y.start() for y in YEAR_RE.finditer(s) if y.start() > 0]
    for m in JUNK_RE.finditer(s):
        if m.start() == 0:
            continue
        if m.group(1).lower() in AMBIG_JUNK and any(y > m.start() for y in years):
            continue
        cut = min(cut, m.start())
        break

    max_year = time.localtime().tm_year + 1
    year = None
    paren = re.search(r"[\(\[]((?:19|20)\d{2})[\)\]]", s)
    if paren and int(paren.group(1)) <= max_year and paren.start() > 0:
        year = int(paren.group(1))
        cut = min(cut, paren.start())
    else:
        cands = [y for y in YEAR_RE.finditer(s[:cut + 6])
                 if y.start() > 0 and int(y.group(1)) <= max_year]
        if cands:
            y = cands[-1]
            year = int(y.group(1))
            cut = min(cut, y.start())
        else:   # year after the junk: "I Swear to God [.x264] 2009 Standup Comedy"
            late = [y for y in YEAR_RE.finditer(s) if y.start() > 0 and int(y.group(1)) <= max_year]
            if late:
                year = int(late[0].group(1))

    title = s[:cut]
    title = re.sub(r"[\(\[\{][^\)\]\}]*$", "", title)
    title = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" -._,~")
    if not title:
        title = re.sub(r"[._]+", " ", base).strip()
    return title, year, show


def list_dir(path):
    try:
        with os.scandir(path) as it:
            return list(it)
    except OSError:
        return []


def is_video(entry_name):
    return os.path.splitext(entry_name)[1].lower() in VIDEO_EXT and not SKIP_WORDS.search(entry_name)


def inspect_folder(path, depth=0, acc=None):
    """Collect video files (path, size, name) up to 3 levels deep."""
    acc = acc if acc is not None else {"videos": [], "season_dirs": 0, "game": 0, "archives": 0, "files": 0}
    for e in list_dir(path):
        try:
            if e.is_dir(follow_symlinks=False):
                if e.name.lower() in GAME_DIR_NAMES:
                    acc["game"] += 1
                if SEASON_DIR_RE.search(e.name):
                    acc["season_dirs"] += 1
                if depth < 2 and not SKIP_WORDS.search(e.name) and e.name.lower() not in EXTRA_DIRS:
                    inspect_folder(e.path, depth + 1, acc)
            elif is_video(e.name):
                try:
                    size = e.stat().st_size
                except OSError:
                    size = 0
                acc["videos"].append((e.path, size, e.name))
            elif os.path.splitext(e.name)[1].lower() in GAME_FILE_EXT:
                acc["game"] += 1
            elif os.path.splitext(e.name)[1].lower() in ARCHIVE_EXT or re.search(r"(?i)\.part\d+\.rar$|\.r\d\d$", e.name):
                acc["archives"] += 1
            else:
                acc["files"] += 1
        except OSError:
            continue
    return acc


def scan_folder(folder, kind="auto", skipped=None):
    """kind="tv": every folder is one show and loose files are episodes. "auto": work it out.
    Anything left out is noted in `skipped` with the reason, for the library check."""
    items = []
    skip = (lambda name, why: skipped.append({"name": name, "reason": why})) if skipped is not None else (lambda *a: None)
    for e in list_dir(folder):
        try:
            if e.name.startswith((".", "$")):
                continue
            if e.name.lower() in SYSTEM_DIRS:
                continue
            if e.is_dir(follow_symlinks=False):
                if looks_like_game(e.name):        # "Hades.II-RUNE", "Tacoma-Codex", "...v1.5.0.9-Razor1911"
                    skip(e.name + "\\", "looks like a game or program")
                    continue
                info = inspect_folder(e.path)
                vids = info["videos"]
                if info["game"] >= 2 and not any(EPISODE_RE.search(v[2]) for v in vids) and \
                        max((v[1] for v in vids), default=0) < 600 * 2 ** 20:
                    skip(e.name + "\\", "game or program files (videos are only cut-scenes)")
                    continue                       # game / software folder with cut-scene videos
                if kind == "mixed":
                    small = len(vids)
                    vids = [v for v in vids if v[1] >= MIN_VIDEO and not RECORDING_RE.search(v[2])]
                    info["videos"] = vids
                    if small and not vids:
                        skip(e.name + "\\", "only small clips or recordings")
                        continue
                if not vids:
                    if info["archives"]:
                        skip(e.name + "\\", "still packed (.rar/.zip) - unpack it to add it")
                    elif info["files"] or info["season_dirs"]:
                        skip(e.name + "\\", "no video files inside")
                    else:
                        skip(e.name + "\\", "empty folder")
                    continue
                title, year, show = parse_name(e.name, False)
                eps = sum(1 for v in vids if EPISODE_RE.search(v[2]))
                loose = sum(1 for v in vids if EP_LOOSE_RE.search(v[2]))
                if eps >= 2 or info["season_dirs"] or (show and len(vids) > 1) or kind == "tv" or \
                        (len(vids) >= 3 and loose >= max(3, 0.6 * len(vids))):
                    show = True
                biggest = max(vids, key=lambda v: v[1])
                main = biggest[0]
                play, n = (None, max(eps, len(vids))) if show else (biggest[0], 0)
                size = sum(v[1] for v in vids) if show else biggest[1]
                if not show:
                    top = biggest[1]
                    big = [v for v in vids if v[1] >= max(0.35 * top, 150 * 2 ** 20)]
                    dvd = next((v for v in vids if v[2].upper().endswith((".VOB", ".M2TS")) or
                                "VIDEO_TS" in v[0].upper() or "BDMV" in v[0].upper()), None)
                    parts = any(re.search(r"(?i)\b(cd|dis[ck]|part|pt)[ ._-]?\d", v[2]) for v in big)
                    stems = {re.sub(r"\s*(\d{1,2}|[ivx]{1,4})$", "", tkey(parse_name(v[2], True)[0])) for v in big}
                    if dvd:
                        # a DVD/Blu-ray copy: one movie; "play" opens the disc folder
                        play = os.path.dirname(dvd[0])
                    elif len(big) >= 2 and len(stems) == 1 and not parts:
                        # "Read_Or_Die_1/2/3": numbered episodes of one title
                        show, play, n = True, None, len(big)
                        size = sum(v[1] for v in big)
                    elif len(big) >= 3 and not parts:
                        # a collection folder ("Eddie Izzard - 11 Shows", "Stand UP"): list each video
                        for v in big:
                            t2, y2, _ = parse_name(v[2], True)
                            if not y2:   # the year is often only on the file's own folder
                                y2 = parse_name(os.path.basename(os.path.dirname(v[0])), False)[1]
                            try:
                                added = int(os.stat(v[0]).st_mtime)
                            except OSError:
                                added = 0
                            items.append({"id": item_id(v[0]), "path": v[0], "name": v[2], "title": t2,
                                          "year": y2, "type": "movie", "play": v[0], "eps": 0,
                                          "added": added, "group": e.name, "size": v[1]})
                        continue
            elif is_video(e.name):
                if looks_like_game(e.name):
                    skip(e.name, "looks like a game or program")
                    continue
                if kind == "mixed" and e.name.lower().endswith((".iso", ".img")) and not parse_name(e.name, True)[1]:
                    skip(e.name, "disc image without a movie name - probably software")
                    continue
                if kind == "mixed":
                    try:
                        if e.stat().st_size < MIN_VIDEO:
                            skip(e.name, "small clip")
                            continue
                    except OSError:
                        continue
                    if RECORDING_RE.search(e.name) or looks_like_game(e.name):
                        skip(e.name, "screen/game recording")
                        continue
                title, year, show = parse_name(e.name, True)
                show = show or kind == "tv"
                play, n = e.path, (1 if show else 0)
                try:
                    size = e.stat().st_size
                except OSError:
                    size = 0
            else:
                ext = os.path.splitext(e.name)[1].lower()
                if ext in ARCHIVE_EXT and not re.search(r"(?i)\.part(?!0*1\.)\d+\.rar$", e.name):
                    skip(e.name, "still packed (.rar/.zip) - unpack it to add it")
                elif SKIP_WORDS.search(e.name) and os.path.splitext(e.name)[1].lower() in VIDEO_EXT:
                    skip(e.name, "sample / trailer / extra")
                continue
            try:
                added = int(e.stat().st_mtime)
            except OSError:
                added = 0
            items.append({
                "id": item_id(e.path), "path": e.path, "name": e.name,
                "title": title, "year": year, "type": "series" if show else "movie",
                "play": play, "eps": n, "added": added, "size": size,
                "main": main if e.is_dir(follow_symlinks=False) else e.path,
            })
        except OSError:
            continue
    # One show, one entry: loose episode files ("Show.S01E02.mkv") and single-episode release folders
    # ("Show.S02E01.1080p-GRP\") join their show - its own folder if there is one, otherwise each other.
    # Two real show folders are never merged (e.g. "The Office (US)" and "The Office (UK)").
    def single(it):
        return it["type"] == "series" and (os.path.isfile(it["path"]) or
                                          (it.get("eps", 0) <= 1 and EPISODE_RE.search(it["name"])))
    homes = {}
    for it in items:
        if it["type"] == "series" and not single(it):
            homes.setdefault(norm(it["title"]), it)
    merged, groups = [], {}
    for it in items:
        if not single(it):
            merged.append(it)
            continue
        key = norm(it["title"])
        home = homes.get(key) or groups.get(key)
        if home is None:
            home = dict(it, id=item_id(folder + "|show|" + key), play=None, eps=0, size=0, members=[])
            groups[key] = home
            merged.append(home)
        if home.get("members") is None:
            home["members"] = []
        if home["path"] != it["path"]:
            home["members"].append(it["path"])
        home["eps"] = (home.get("eps") or 0) + max(1, it.get("eps") or 1)
        home["size"] = (home.get("size") or 0) + (it.get("size") or 0)
        home["added"] = max(home.get("added") or 0, it.get("added") or 0)
        if not home.get("year") and it.get("year"):
            home["year"] = it["year"]
    for it in merged:
        if not it.get("members"):
            it.pop("members", None)
    return merged


# --------------------------------------------------------------------------- episodes

SXE_RE = re.compile(r"(?i)\bS(\d{1,2})[ ._-]?E(\d{1,3})(?:-?E(\d{1,3})|-(\d{2,3})(?![\dp]))?")
XE_RE = re.compile(r"(?i)(?<![\dx])(\d{1,2})x(\d{2,3})\b")
EPW_RE = re.compile(r"(?i)\b(?:ep|episode|e)[ ._-]?(\d{1,3})\b")
NUM3_RE = re.compile(r"(?:^|\s-\s|\s)(\d)(\d{2})(?=[\s.+_\-\[(]|$)")
DASHNUM_RE = re.compile(r"(?:^|[-_\s])-?\s?(\d{1,2})\s?(?=[-_.\s]|$)")
SEASON_PATH_RE = re.compile(r"(?i)\b(?:season|series|staffel|saison|s)[ ._-]?(\d{1,2})\b")


def _clean_ep_title(t, show_key):
    t = re.sub(r"[\[\{(][^\]\})]*[\]\})]", " ", t)
    t = t.replace("_", " ")
    t = re.sub(r"(?<=\w)\.(?=\w)", " ", t)
    m = JUNK_RE.search(t)
    if m:
        t = t[:m.start()]
    t = re.sub(r"\s+", " ", t).strip(" -+._,~")
    if show_key and tkey(t).startswith(show_key):
        words, sk = t.split(), show_key.split()
        t = " ".join(words[len(sk):]).strip(" -+._,~")
    return t or None


def episode_info(path, show_root, show_title):
    stem = os.path.splitext(os.path.basename(path))[0]
    rel = os.path.relpath(os.path.dirname(path), show_root) if show_root else ""
    dirs = [] if rel in (".", "") else re.split(r"[\\/]", rel)
    show_key = tkey(show_title)
    s_ = e_ = e2 = None
    rest = stem
    m = SXE_RE.search(stem) or XE_RE.search(stem)
    if m:
        s_, e_ = int(m.group(1)), int(m.group(2))
        e2 = int(m.group(3) or m.group(4)) if m.re is SXE_RE and (m.group(3) or m.group(4)) else None
        rest = stem[m.end():]
    else:
        for d in reversed(dirs):
            dm = SEASON_PATH_RE.search(d)
            if dm:
                s_ = int(dm.group(1))
                break
        clean = stem.replace("_", " ")
        sm = SEASON_PATH_RE.search(clean)
        if s_ is None and sm and not re.match(r"(?i)s\d", sm.group(0)):
            s_ = int(sm.group(1))
        m = EPW_RE.search(clean)
        if m:
            e_, rest = int(m.group(1)), clean[m.end():]
        else:
            m = NUM3_RE.search(clean)
            if m and not YEAR_RE.fullmatch(m.group(1) + m.group(2)):
                if s_ is None:
                    s_ = int(m.group(1))
                e_, rest = int(m.group(2)), clean[m.end():]
            else:
                tail = clean[sm.end():] if sm else clean
                m = DASHNUM_RE.search(tail)
                if m:
                    e_, rest = int(m.group(1)), tail[m.end():]
    title = _clean_ep_title(rest, show_key)
    if not title and not m:
        title = _clean_ep_title(stem, show_key)
    return {"season": s_, "episode": e_, "episode2": e2, "title": title}


# bonus material that ships with a show but isn't an episode
EXTRA_WORDS_RE = re.compile(r"(?i)(?<![a-z])(extras?|featurettes?|bonus(?: features?| material)?|special features|"
                            r"behind[ ._-]the[ ._-]scenes|making[ ._-]of|deleted[ ._-]scenes?|interviews?|"
                            r"bloopers?|gag[ ._-]?reels?|outtakes?|trailers?|teasers?|promos?|commentar(?:y|ies)|"
                            r"documentar(?:y|ies)|retrospective|webisodes?|minisodes?|"
                            r"(?:music|promotional) videos?|recaps?|ncop|nced|creditless)(?![a-z])")
SAMPLE_RE = re.compile(r"(?i)(?<![a-z])samples?(?![a-z])")


def is_extra_name(text, show_title=""):
    t = re.sub(r"[._]+", " ", text)
    if show_title:                    # "Trailer Park Boys" is a show, not a trailer
        words = [re.escape(w) for w in re.split(r"[^A-Za-z0-9]+", show_title) if w]
        if words:
            t = re.sub(r"(?i)" + r"[^A-Za-z0-9]*".join(words), " ", t)
    return bool(EXTRA_WORDS_RE.search(t))


def list_episodes(show_path, show_title):
    files = []
    extra_paths = set()
    if os.path.isfile(show_path):          # loose episode files sitting in a shared folder
        root = os.path.dirname(show_path)
        want = tkey(parse_name(os.path.basename(show_path), True)[0])
        for e in list_dir(root):
            if e.is_file() and is_video(e.name) and tkey(parse_name(e.name, True)[0]) == want:
                files.append(e)
    else:
        root = show_path
        stack = [(show_path, 0, False)]
        while stack:
            d, depth, in_extras = stack.pop()
            for e in list_dir(d):
                try:
                    if e.is_dir(follow_symlinks=False):
                        if depth < 3 and not SAMPLE_RE.search(e.name):
                            extra_dir = in_extras or e.name.lower() in EXTRA_DIRS or \
                                (is_extra_name(e.name, show_title) and not SEASON_PATH_RE.search(e.name))
                            stack.append((e.path, depth + 1, extra_dir))
                    elif os.path.splitext(e.name)[1].lower() in VIDEO_EXT and not SAMPLE_RE.search(e.name):
                        files.append(e)
                        if in_extras:
                            extra_paths.add(e.path)
                except OSError:
                    continue
    eps = []
    for e in files:
        info = episode_info(e.path, root, show_title)
        try:
            size = e.stat().st_size
        except OSError:
            size = 0
        if e.path in extra_paths or (info["episode"] is None or info["season"] is None) and \
                is_extra_name(os.path.splitext(e.name)[0], show_title) and not SXE_RE.search(e.name):
            # bonus material goes under "Extras", in name order
            info = dict(info, season=0, episode=None, title=info.get("title") or os.path.splitext(e.name)[0])
        eps.append(dict(info, path=e.path, name=e.name, size=size))
    known = [x for x in eps if x["season"] is not None]
    default_season = 1 if (not known or len(known) < len(eps) / 2) else None
    for x in eps:
        if x["season"] is None:
            x["season"] = default_season if default_season is not None else 0      # 0 = "Other"
    eps.sort(key=lambda x: (x["season"], x["episode"] if x["episode"] is not None else 9999,
                            collator_key(x["name"])))
    seasons = {}
    for x in eps:
        seasons.setdefault(x["season"], []).append(x)
    for lst in seasons.values():           # files without a number: number them in order
        if all(x["episode"] is None for x in lst):
            for i, x in enumerate(lst, 1):
                x["episode"] = i
    return [{"season": k, "episodes": v} for k, v in sorted(seasons.items(), key=lambda kv: (kv[0] == 0, kv[0]))]


def collator_key(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


# --------------------------------------------------------------------------- web lookups
# Free, keyless sources used to fill the gaps OMDb leaves:
#   * IMDb's search-suggestion feed  -> finds titles OMDb's strict search misses, plus posters/stars
#   * Wikidata                        -> the exact Rotten Tomatoes / Metacritic page for an IMDb id
#   * rottentomatoes.com / metacritic.com pages -> the scores themselves

BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Accept-Language": "en-US,en;q=0.9",
           "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"}
WIKI_UA = {"User-Agent": "MovieGuide/1.2 (personal media library viewer; https://www.wikidata.org/wiki/Wikidata:Data_access) python-urllib",
           "Accept": "application/sparql-results+json"}


IMDB_GATE = threading.BoundedSemaphore(8)     # IMDb requests in flight at once


def _gated(url):
    return "imdb.com" in url or "media-imdb.com" in url


def http_get(url, headers=None, timeout=15):
    req = urllib.request.Request(url, headers=headers or BROWSER)
    if _gated(url):
        with IMDB_GATE:
            return _http_read(req, timeout)
    return _http_read(req, timeout)


def _http_read(req, timeout):
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            import gzip
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")


def tkey(s):
    """Title key that ignores apostrophes/punctuation: "Ender's Game" == "Enders Game"."""
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()   # Amélie -> Amelie
    s = s.lower().replace("&", " and ")
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"\b([a-z]) (?=[a-z]\b)", r"\1", s)               # "l a confidential" -> "la confidential"
    s = re.sub(r"\b([a-z]+) s\b", r"\1s", s)                  # "bueller s" (lost apostrophe) -> "buellers"
    s = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", s)    # "alien3" -> "alien 3"
    romans = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}
    return " ".join(romans.get(w, w) if i else w for i, w in enumerate(s.split()))


def imdb_suggest(query, strict=False):
    """IMDb's search-as-you-type data. strict=True raises on network trouble instead of
    returning [] - so a dropped connection is never mistaken for "no such title"."""
    q = tkey(query) if not re.match(r"^tt\d+$", query) else query
    if not q:
        return []
    first = q[0] if q[0].isalnum() else "x"
    url = f"{SUGGEST_URL}{first}/{urllib.parse.quote(q)}.json"
    try:
        for attempt in range(4):
            try:
                d = json.loads(http_get(url, timeout=10))
                break
            except urllib.error.HTTPError as e:
                if e.code not in (429, 503) or attempt == 3:
                    raise
                time.sleep(3.0 * (attempt + 1) ** 2)      # IMDb says "slow down"
    except urllib.error.HTTPError as e:
        if strict and e.code not in (404,):
            raise ConnectionError(f"IMDb search: HTTP {e.code}")
        return []
    except Exception as e:
        if strict:
            raise ConnectionError(f"IMDb search: {e}")
        return []
    out = []
    for x in d.get("d", []) or []:
        if not str(x.get("id", "")).startswith("tt"):
            continue
        img = (x.get("i") or {}).get("imageUrl")
        if img:
            img = re.sub(r"\._V1_.*?\.jpg$", "._V1_SX300.jpg", img)
            if "._V1_" not in img:
                img = img.replace(".jpg", "._V1_SX300.jpg")
        out.append({"id": x["id"], "title": x.get("l") or "", "year": x.get("y"), "rank": x.get("rank"),
                    "kind": x.get("qid") or x.get("q") or "", "stars": x.get("s") or "", "image": img})
    return out


def title_variants(title):
    """Extra ways a messy file name might be written on IMDb."""
    v = [title]
    words = title.split()
    # "Alfred Hitchcocks Vertigo", "Guillermo del Toros Pinocchio" -> "Vertigo", "Pinocchio"
    for i in range(1, min(4, len(words) - 1)):
        if re.search(r"(?i)s$|'s$", words[i]) and words[0][:1].isupper():
            v.append(" ".join(words[i + 1:]))
    # "Alien 2 Aliens", "Final Destination 4 The Final Destination" -> part after the number
    m = re.match(r"^(.+?)\s+(\d{1,2}|I{1,3}|IV|V|VI{0,3})\s+(.{3,})$", title)
    if m:
        v.append(m.group(3))
        v.append(m.group(1) + " " + m.group(2))
    v.append(re.sub(r"(?i)\s+(US|UK|AU|NZ|CA)$", "", title))
    v.append(re.sub(r"(?i)\bpart (i|1)$", "", title).strip())
    v.append(re.sub(r"(?i)\s+(I|1)$", "", title).strip())          # "Halloween I" -> "Halloween"
    seen, out = set(), []
    for x in v:
        k = tkey(x)
        if k and k not in seen:
            seen.add(k)
            out.append(x)
    return out


BAD_KINDS = {"videogame", "podcastseries", "podcastepisode", "tvepisode", "musicvideo"}
WEAK_KINDS = {"video", "short", "tvspecial", "tvshort"}     # "making of", reviews, featurettes...


def title_sim(q, r):
    """How alike two titles are (0..1). Extra words ("150 ...", "... Movie Review") count against."""
    import difflib
    a = re.sub(r"^(the|a|an) ", "", tkey(q))
    b = re.sub(r"^(the|a|an) ", "", tkey(r))
    if not a or not b:
        return 0.0
    if a == b or a.replace(" ", "") == b.replace(" ", ""):     # "Stake Land" / "Stakeland"
        return 1.0
    at, bt = a.split(), b.split()
    extra = len(set(at) ^ set(bt))
    sim = difflib.SequenceMatcher(None, a, b).ratio()
    if b.startswith(a + " ") or a.startswith(b + " "):         # "Dune Part Two" / "Dune"
        short = min(len(at), len(bt))
        sim = max(sim, max(0.9 - 0.05 * abs(len(at) - len(bt)), 0.72 if short >= 2 else 0.5))
    elif (b.endswith(" " + a) and re.search(r"s$", b[:-len(a)].strip())) or \
            (a.endswith(" " + b) and re.search(r"s$", a[:-len(b)].strip())):
        sim = max(sim, 0.85)                                   # "National Lampoon's Christmas Vacation"
    elif len(at) >= 2 and len(bt) >= 2 and at[:2] == bt[:2]:  # "Die Hard 3" / "Die Hard with a Vengeance"
        sim = max(sim, 0.66)
    elif extra >= 2:
        sim = min(sim, 0.6)
    return sim


def year_bonus(year, other):
    m = re.match(r"\d{4}", str(other or ""))
    if not year or not m:
        return 0.0
    dy = abs(int(m.group(0)) - int(year))
    return 0.3 if dy == 0 else 0.12 if dy == 1 else -0.6


def plausible(title, year, found_title, found_year, found_type=None):
    if (found_type or "").lower() in ("episode", "game"):
        return False
    yb = year_bonus(year, found_year)
    for t in title_variants(title):
        sim = title_sim(t, found_title)
        if (sim >= 0.8 and yb > -0.1) or (sim >= 0.66 and yb >= 0.3):
            return True
    return False


def obscure(d):
    """An OMDb hit that's probably the wrong film: no poster, no rating, hardly any votes."""
    try:
        votes = int(str(d.get("imdbVotes") or "0").replace(",", "") or 0)
    except ValueError:
        votes = 0
    poster = d.get("Poster") or d.get("posterUrl")
    rating = d.get("imdbRating") or d.get("imdb")
    return votes < 1500 or not poster or poster == "N/A" or rating in (None, "N/A")


def best_suggestion(title, year, kind):
    best, best_score = None, 0.0
    want_tv = kind == "series"
    for q in title_variants(title):
        for r in imdb_suggest(q, strict=True):
            rk = r["kind"].lower()
            if rk in BAD_KINDS:
                continue
            sim = title_sim(q, r["title"])
            score = sim + year_bonus(year, r["year"])
            if rk in WEAK_KINDS and sim < 0.95:      # exact-title specials (stand-up etc.) are fine
                score -= 0.35
            is_tv = rk.startswith("tv") and rk not in ("tvmovie", "tvspecial", "tvshort")
            score += 0.08 if is_tv == want_tv else -0.15
            rank = r.get("rank") or 10 ** 7
            score += 0.08 if rank < 5000 else 0.04 if rank < 50000 else 0
            if score > best_score:
                best, best_score = r, score
        if best_score >= 1.3:
            break
    return best if best_score >= 0.9 else None


# --------------------------------------------------------------------------- IMDb (main source)
# The same GraphQL service imdb.com's own pages use: no key, no daily limit.  Every optional field
# sits in its own block; if IMDb ever renames one, that block is dropped and the rest still works.
GQL_BLOCKS = {
    "core": "id titleText { text } titleType { id text canHaveEpisodes } releaseYear { year endYear }",
    "rating": "ratingsSummary { aggregateRating voteCount }",
    "meta": "metacritic { metascore { score } }",
    "image": "primaryImage { url }",
    "plot": "plot { plotText { plainText } }",
    "genres": "genres { genres { text } }",
    "credits": "principalCredits { category { id text } credits { name { nameText { text } } } }",
    "runtime": "runtime { seconds }",
    "cert": "certificate { rating }",
    "released": "releaseDate { day month year }",
    "country": "countriesOfOrigin { countries { text } }",
    "lang": "spokenLanguages { spokenLanguages { text } }",
    "seasons": "episodes { seasons { number } }",
    "gross": "lifetimeGross(boxOfficeArea: DOMESTIC) { total { amount currency } }",
}
GQL_DEAD = set()
GQL_HEADERS = {"Content-Type": "application/json", "Accept": "application/json",
               "x-imdb-client-name": "imdb-web-next", "Origin": "https://www.imdb.com",
               "Referer": "https://www.imdb.com/", "User-Agent": BROWSER["User-Agent"],
               "Accept-Language": "en-US,en;q=0.9"}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def gql(query, variables, tries=4):
    body = json.dumps({"query": query, "variables": variables}).encode()
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(IMDB_GQL, data=body, headers=GQL_HEADERS, method="POST")
            with IMDB_GATE, urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 503):                            # IMDb says "slow down": wait, then retry
                last = e
                time.sleep(3.0 * (attempt + 1) ** 2)
                continue
            try:
                return json.loads(e.read().decode("utf-8"))     # GraphQL errors come back as 400s
            except Exception:
                last = e
        except Exception as e:
            last = e
        time.sleep(0.7 * (attempt + 1))
    raise ConnectionError(f"IMDb: {last}")


def gql_blocks(head, variables, key):
    """Run `head { <all live blocks> }`; if IMDb rejects a field, drop that block and retry."""
    for _ in range(len(GQL_BLOCKS)):
        live = [k for k in GQL_BLOCKS if k not in GQL_DEAD]
        q = head + " { " + " ".join(GQL_BLOCKS[k] for k in live) + " } }"
        d = gql(q, variables)
        if not isinstance(d, dict):
            raise ConnectionError("IMDb: unexpected reply")
        data = d.get("data") or {}
        if data.get(key) is not None:
            return data[key]
        errs = d.get("errors") or []
        if not errs:
            return None                                     # no such title
        msg = " ".join(str(e.get("message", "")) for e in errs)
        named = set(re.findall(r"['\"]([A-Za-z_]+)['\"]", msg))
        bad = [k for k in live if k != "core" and named & set(re.findall(r"[A-Za-z_]+", GQL_BLOCKS[k]))]
        if bad:
            GQL_DEAD.update(bad)            # IMDb renamed something: drop just that part and retry
            continue
        if key in data:                     # query was fine, the id just isn't there
            return None
        raise ConnectionError("IMDb: " + msg[:200])
    return None


def gql_title_raw(imdb_id):
    return gql_blocks("query T($id: ID!) { title(id: $id)", {"id": imdb_id}, "title")


def imdb_titles(ids):
    """Many titles in ONE request (used to refresh the whole library quickly)."""
    raw = gql_blocks("query B($ids: [ID!]!) { titles(ids: $ids)", {"ids": list(ids)}, "titles")
    if raw is None:
        raise ConnectionError("IMDb batch lookup returned nothing")
    return {t["id"]: parse_title(t) for t in raw if t and t.get("id")}


def imdb_title(imdb_id):
    """Full details for one title from IMDb, in the same shape the rest of the app uses."""
    t = gql_title_raw(imdb_id)
    return parse_title(t) if t else None


def parse_title(t):
    imdb_id = t.get("id")
    g = lambda *path: _dig(t, *path)
    is_tv = bool(g("titleType", "canHaveEpisodes"))
    y, ye = g("releaseYear", "year"), g("releaseYear", "endYear")
    year = None if not y else (f"{y}–{ye}" if ye and ye != y else (f"{y}–" if is_tv and not ye else str(y)))
    credits = {}
    for c in g("principalCredits") or []:
        cid = ((c.get("category") or {}).get("id") or "").lower()
        names = [_dig(x, "name", "nameText", "text") for x in c.get("credits") or []]
        credits.setdefault(cid, []).extend(n for n in names if n)
    join = lambda xs, n=None: ", ".join(xs[:n] if n else xs) or None
    rel = g("releaseDate")
    released = None
    if rel and rel.get("year"):
        released = " ".join(str(x) for x in [rel.get("day") and f"{rel['day']:02d}",
                                             rel.get("month") and MONTHS[rel["month"] - 1], rel["year"]] if x)
    secs = g("runtime", "seconds")
    votes = g("ratingsSummary", "voteCount")
    rating = g("ratingsSummary", "aggregateRating")
    img = g("primaryImage", "url")
    if img:
        img = re.sub(r"\._V1_.*?\.jpg$", "._V1_.jpg", img)
        img = re.sub(r"\._V1_\.jpg$", "._V1_SX300.jpg", img) if "._V1_" in img else img.replace(".jpg", "._V1_SX300.jpg")
    seasons = [x.get("number") for x in (g("episodes", "seasons") or []) if x.get("number") not in (None, 0)]
    gross = g("lifetimeGross", "total")
    return {
        "imdbID": imdb_id, "Title": g("titleText", "text"), "Year": year,
        "Rated": g("certificate", "rating"), "Released": released,
        "Runtime": f"{secs // 60} min" if secs else None,
        "Genre": join([x.get("text") for x in (g("genres", "genres") or []) if x.get("text")]),
        "Director": join(credits.get("director", []) or credits.get("creator", [])),
        "Writer": join(credits.get("writer", []) or credits.get("creator", [])),
        "Actors": join(credits.get("cast", []) or credits.get("actor", []) or credits.get("star", []), 6),
        "Plot": g("plot", "plotText", "plainText"),
        "Language": join([x.get("text") for x in (g("spokenLanguages", "spokenLanguages") or []) if x.get("text")]),
        "Country": join([x.get("text") for x in (g("countriesOfOrigin", "countries") or []) if x.get("text")]),
        "Type": "series" if is_tv else "movie",
        "totalSeasons": str(len(seasons)) if is_tv and seasons else None,
        "imdbVotes": f"{votes:,}" if votes else None,
        "BoxOffice": f"${gross['amount']:,}" if gross and gross.get("amount") and gross.get("currency") == "USD" else None,
        "imdb": round(float(rating), 1) if rating else None,
        "mc": g("metacritic", "metascore", "score"),
        "rt": None, "posterUrl": img, "fetched": int(time.time()), "src": "imdb",
    }


def imdb_season(imdb_id, season):
    q = ("query S($id: ID!, $s: String!) { title(id: $id) { episodes { episodes(first: 250, filter: "
         "{ includeSeasons: [$s] }) { edges { node { id titleText { text } releaseDate { day month year } "
         "ratingsSummary { aggregateRating } series { displayableEpisodeNumber { episodeNumber { text } } } } } } } } }")
    d = gql(q, {"id": imdb_id, "s": str(season)})
    edges = _dig(d, "data", "title", "episodes", "episodes", "edges")
    if edges is None:
        raise ConnectionError("IMDb season lookup failed")
    eps = []
    for e in edges:
        n = e.get("node") or {}
        try:
            num = int(_dig(n, "series", "displayableEpisodeNumber", "episodeNumber", "text"))
        except (TypeError, ValueError):
            continue
        rel = n.get("releaseDate") or {}
        released = None
        if rel.get("year"):
            released = " ".join(str(x) for x in [rel.get("day") and f"{rel['day']:02d}",
                                                 rel.get("month") and MONTHS[rel["month"] - 1], rel["year"]] if x)
        r = _dig(n, "ratingsSummary", "aggregateRating")
        eps.append({"episode": num, "title": _dig(n, "titleText", "text"), "released": released,
                    "imdb": round(float(r), 1) if r else None, "imdbID": n.get("id")})
    return eps


def _dig(d, *path):
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def wikidata_links(imdb_ids):
    """imdbID -> {'rt': 'm/the_matrix', 'mc': 'movie/the-matrix', 'rtScore': 83, 'mcScore': 73}."""
    if not imdb_ids:
        return {}
    vals = " ".join(f'"{i}"' for i in imdb_ids)
    q = ("SELECT ?imdb ?rt ?mc ?score ?byl WHERE { VALUES ?imdb { %s } ?item wdt:P345 ?imdb . "
         "OPTIONAL { ?item wdt:P1258 ?rt } OPTIONAL { ?item wdt:P1712 ?mc } "
         "OPTIONAL { ?item p:P444 ?st . ?st ps:P444 ?score ; pq:P447 ?by . "
         "?by rdfs:label ?byl . FILTER(LANG(?byl) = 'en') } }" % vals)
    out = {}
    d = None
    for attempt in range(3):
        try:
            req = urllib.request.Request("https://query.wikidata.org/sparql",
                                         data=urllib.parse.urlencode({"query": q, "format": "json"}).encode(),
                                         headers=dict(WIKI_UA, **{"Content-Type": "application/x-www-form-urlencoded"}))
            with urllib.request.urlopen(req, timeout=40) as r:
                d = json.loads(r.read().decode("utf-8"))
            break
        except Exception as e:
            web_log(f"Wikidata ({len(imdb_ids)} titles) try {attempt + 1}: {type(e).__name__}: {e}")
            time.sleep(3 * (attempt + 1))
    if d is None:
        if len(imdb_ids) > 10:                  # too big or too busy: ask in smaller pieces
            half = len(imdb_ids) // 2
            out = wikidata_links(imdb_ids[:half])
            out.update(wikidata_links(imdb_ids[half:]))
        return out
    for b in d.get("results", {}).get("bindings", []):
        i = b["imdb"]["value"]
        cur = out.setdefault(i, {})
        if "rt" in b and "rt" not in cur:
            cur["rt"] = b["rt"]["value"]
        if "mc" in b and "mc" not in cur:
            cur["mc"] = b["mc"]["value"]
        if "score" in b and "byl" in b:
            val, by = b["score"]["value"].strip(), b["byl"]["value"].lower()
            if "rotten" in by and val.endswith("%"):
                n = _pct(val)
                if n is not None:
                    cur["rtScore"] = n
            elif "metacritic" in by and val.endswith("/100"):
                n = _pct(val.split("/")[0])
                if n is not None:
                    cur["mcScore"] = n
    return out


def _ld_ratings(html):
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                ar = x.get("aggregateRating")
                if isinstance(ar, dict) and ar.get("ratingValue") not in (None, ""):
                    yield ar
                stack.extend(v for v in x.values() if isinstance(v, (dict, list)))


def _pct(v):
    try:
        n = int(round(float(str(v).strip().rstrip("%"))))
        return n if 0 <= n <= 100 else None
    except (TypeError, ValueError):
        return None


def _parse_rt_main(html):
    for ar in _ld_ratings(html):
        if "audience" not in str(ar.get("name", "")).lower():
            n = _pct(ar.get("ratingValue"))
            if n is not None:
                return n
    for pat in (r'slot="critics-?[Ss]core"[^>]*>\s*(\d{1,3})\s*%',
                r'"criticsScore"\s*:\s*\{[^{}]*?"score(?:Percent)?"\s*:\s*"?(\d{1,3})',
                r'"tomatometerScore"\s*:\s*\{[^{}]*?"(?:value|score)"\s*:\s*"?(\d{1,3})',
                r'tomatometer-?score="(\d{1,3})"',
                r'data-qa="tomatometer"[^>]*>\s*(\d{1,3})%'):
        m = re.search(pat, html)
        if m:
            return _pct(m.group(1))
    # visible text, e.g. "92% Tomatometer 295 Reviews" (first one on the page is the main scorecard)
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    m = re.search(r"(\d{1,3})\s*%\s*(?:Avg\.?\s*)?Tomatometer", text)
    if m:
        return _pct(m.group(1))
    return None


def rt_season_avg(html):
    """RT scores TV shows per season; the show page lists them. Average the seasons that have one."""
    vals = []
    for block in re.findall(r"<tile-season\b.*?</tile-season>", html, re.S):
        m = re.search(r'slot="critics-score"[^>]*>\s*(\d{1,3})\s*%', block)
        if m:
            vals.append(int(m.group(1)))
    return (round(sum(vals) / len(vals)), len(vals)) if vals else (None, 0)


def parse_rt(html):
    # a TV show's own scorecard is usually empty ("Avg. Tomatometer", 0 reviews): use its seasons instead
    m = re.search(r'"criticsScore"\s*:\s*(\{[^{}]*\})', html)
    show_empty = "<tile-season" in html and (not m or not re.search(r'"score(?:Percent)?"\s*:\s*"?\d', m.group(1)))
    if show_empty:
        avg = rt_season_avg(html)[0]
        if avg is not None:
            return avg
    return _parse_rt_main(html)


def mc_slug(title):
    t = re.sub(r"[’'.]", "", (title or "").lower())
    t = t.replace("&", "and")
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def parse_mc(html):
    """Only the page's own Metascore. Metacritic pages also list *other* titles' scores
    ("more like this"), so when the title has no Metascore yet ("tbd") the answer is None."""
    for ar in _ld_ratings(html):
        if "metascore" in str(ar.get("name", "")).lower() or not ar.get("name"):
            n = _pct(ar.get("ratingValue"))
            if n is not None:
                return n
    if re.search(r'application/ld\+json', html, re.I):
        return None                      # page described itself and gave no score: there isn't one
    m = re.search(r'"metascore"\s*:\s*\{[^{}]*?"score"\s*:\s*(\d{1,3})', html)
    return _pct(m.group(1)) if m else None


class Blocked(Exception):
    pass


class Pacer:
    """A few requests at a time per site, started a short gap apart. If the site pushes back
    (403/429/503), everyone waits and retries with growing pauses instead of hammering it."""

    def __init__(self, gap, at_once=4):
        self.gap, self.lock, self.last, self.until, self.backoff = gap, threading.Lock(), 0.0, 0.0, 30
        self.slots = threading.Semaphore(at_once)

    def _wait_turn(self):
        with self.lock:
            start = max(self.until, self.last + self.gap, time.time())
            self.last = start
        if start > time.time():
            time.sleep(start - time.time())

    def get(self, url):
        with self.slots:
            for attempt in range(6):
                self._wait_turn()
                try:
                    html = http_get(url)
                    self.backoff = 30
                    return html
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        return None
                    if e.code in (403, 429, 503, 520, 521, 522):
                        with self.lock:
                            self.until = time.time() + self.backoff
                            self.backoff = min(self.backoff * 2, 900)
                        continue
                    raise
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError,
                        http.client.HTTPException) as e:          # incl. half-finished downloads
                    web_log(f"retry {url}: {type(e).__name__}: {e}")
                    with self.lock:
                        self.until = max(self.until, time.time() + 2)
            raise Blocked(url)


RT = Pacer(0.12, 10)
MC = Pacer(0.12, 10)


_web_log_lock = threading.Lock()


def lookup_log(line):
    """Why IMDb lookups failed (AppData\\MovieGuide\\lookup_errors.log) - for diagnosing."""
    try:
        with _web_log_lock:
            f = DATA_DIR / "lookup_errors.log"
            if f.exists() and f.stat().st_size > 300_000:
                f.replace(DATA_DIR / "lookup_errors.old.log")
            with open(f, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except Exception:
        pass


def web_log(line):
    """Small rolling log of score-site trouble (AppData\\MovieGuide\\web_errors.log) for diagnosing."""
    try:
        with _web_log_lock:
            f = DATA_DIR / "web_errors.log"
            if f.exists() and f.stat().st_size > 300_000:
                f.replace(DATA_DIR / "web_errors.old.log")
            with open(f, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%H:%M:%S ") + line + "\n")
    except Exception:
        pass


def rt_really_none(html):
    """True when the page is a real RT title page that simply has no Tomatometer yet."""
    if "<tile-season" in html and rt_season_avg(html)[0] is not None:
        return False              # the seasons have scores even if the show page doesn't
    if re.search(r'"criticsScore"\s*:\s*\{[^{}]*"reviewCount"\s*:\s*0\b', html):
        return True
    m = re.search(r'"criticsScore"\s*:\s*(\{[^{}]*\})', html)
    if m and '"title"' in m.group(1) and not re.search(r'"score(?:Percent)?"\s*:', m.group(1)):
        return True               # too few reviews for a Tomatometer yet
    if re.search(r"(?i)tomatometer[^<]{0,40}(not yet available|no score yet)", html):
        return True
    return False


def rt_search(title, year, kind):
    """Fallback when Wikidata has no RT link: read RT's own search results."""
    try:
        html = RT.get("https://www.rottentomatoes.com/search?search=" + urllib.parse.quote(title)) or ""
    except Blocked:
        raise
    except Exception:
        return None, None
    want = tkey(title)
    exact, loose = None, None
    for block in re.findall(r"<search-page-media-row(.*?)</search-page-media-row>", html, re.S):
        href = re.search(r'href="(https://www\.rottentomatoes\.com/(?:m|tv)/[^"]+)"', block)
        name = re.search(r'data-qa="info-name"[^>]*>\s*([^<]+?)\s*<', block)
        score = re.search(r'tomatometer-?score="(\d{1,3})"', block)
        yr = re.search(r'(?:release-?year|start-?year)="(\d{4})"', block)
        if not (href and name):
            continue
        if ("/tv/" in href.group(1)) != (kind == "series"):
            continue
        # shows get revived and re-dated ("Liquid Television" 1991 vs 2013), so only movies check the year
        if kind != "series" and year and yr and abs(int(yr.group(1)) - int(year)) > 1:
            continue
        got = tkey(html_mod.unescape(name.group(1)))       # "It&#39;s" -> "It's"
        hit = (href.group(1), _pct(score.group(1)) if score else None)
        if got == want:
            exact = exact or hit
        elif len(want) >= 8 and (got.endswith(" " + want) or want.endswith(" " + got) and len(got) >= 8):
            loose = loose or hit                              # "Funny or Die's Billy on the Street"
    best = exact or loose
    return best if best else (None, None)


SYSTEM_DIRS = {"windows", "program files", "program files (x86)", "programdata", "users",
               "system volume information", "$recycle.bin", "recovery", "perflogs", "appdata",
               "msocache", "intel", "drivers", "boot", "config.msi", "@eadir", "#recycle", ".trash"}


# --------------------------------------------------------------------------- OMDb

class ApiError(Exception):
    pass


class LimitError(ApiError):
    pass


def slim(d):
    ratings = {r.get("Source"): r.get("Value") for r in d.get("Ratings", []) or []}

    def num(v, kind):
        if not v or v == "N/A":
            return None
        try:
            if kind == "imdb":
                return float(v.split("/")[0])
            return int(v.rstrip("%").split("/")[0])
        except ValueError:
            return None

    imdb = num(d.get("imdbRating"), "imdb") or num(ratings.get("Internet Movie Database"), "imdb")
    rt = num(ratings.get("Rotten Tomatoes"), "pct")
    mc = num(d.get("Metascore"), "pct") or num(ratings.get("Metacritic"), "pct")

    def clean(k):
        v = d.get(k)
        return None if v in (None, "N/A", "") else v

    poster = clean("Poster")
    return {
        "imdbID": d.get("imdbID"), "Title": clean("Title"), "Year": clean("Year"),
        "Rated": clean("Rated"), "Released": clean("Released"), "Runtime": clean("Runtime"),
        "Genre": clean("Genre"), "Director": clean("Director"), "Writer": clean("Writer"),
        "Actors": clean("Actors"), "Plot": clean("Plot"), "Language": clean("Language"),
        "Country": clean("Country"), "Awards": clean("Awards"), "Type": clean("Type"),
        "totalSeasons": clean("totalSeasons"), "imdbVotes": clean("imdbVotes"),
        "BoxOffice": clean("BoxOffice"),
        "imdb": imdb, "rt": rt, "mc": mc,
        "posterUrl": poster, "fetched": int(time.time()),
    }


def default_kind(name):
    if re.search(r"(?i)\b(downloads?|incoming|torrents?|complete[d]?|unsorted|misc)\b", name or ""):
        return "mixed"
    return "tv" if re.search(r"(?i)\b(tv|shows?|series|television)\b", name or "") else "auto"


class Store:
    def __init__(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        POSTER_DIR.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.config = load_json(CONFIG_FILE, {})
        self.config.setdefault("apiKey", "")
        self.config.setdefault("folders", [])
        self.config.setdefault("current", None)
        self.config.setdefault("overrides", {})
        if "libraries" not in self.config:
            libs = []
            for f in self.config.get("folders", []):
                lid = "L" + hashlib.sha1(f.encode("utf-8", "ignore")).hexdigest()[:8]
                libs.append({"id": lid, "name": os.path.basename(f.rstrip("\\/")) or f, "paths": [f]})
                if self.config.get("current") == f:
                    self.config["current"] = lid
            self.config["libraries"] = libs
            if self.config.get("current") not in [l["id"] for l in libs]:
                self.config["current"] = libs[0]["id"] if libs else None
        for l in self.config.get("libraries", []):
            l.setdefault("kind", default_kind(l.get("name", "")))
        if not self.config.get("kindFix1"):
            for l in self.config.get("libraries", []):
                if l.get("kind") == "auto" and default_kind(l.get("name", "")) == "mixed":
                    l["kind"] = "mixed"
            self.config["kindFix1"] = True
        self.cache = load_json(CACHE_FILE, {})
        self.cache.setdefault("titles", {})   # imdbID -> slim data
        self.cache.setdefault("lookup", {})   # "type|title|year" -> imdbID or ""
        self.cache.setdefault("scans", {})    # folder -> items (last scan)
        self.dirty = False
        # undo the RiffTrax / MST3K experiment: drop its folder entry, lookups and downloaded data
        riff_libs = [l for l in self.config.get("libraries", []) if l.get("kind") not in ("auto", "tv", "mixed")]
        riff_paths = {p for l in riff_libs for p in l.get("paths", [])}
        if riff_libs:
            self.config["libraries"] = [l for l in self.config["libraries"] if l not in riff_libs]
            if self.config.get("current") not in [l["id"] for l in self.config["libraries"]]:
                self.config["current"] = self.config["libraries"][0]["id"] if self.config["libraries"] else None
            save_json(CONFIG_FILE, self.config)
        lk = self.cache["lookup"]
        gone = [k for k, v in lk.items() if k.startswith(("riff", "film")) or str(v).startswith("rf")]
        old_titles = [k for k in self.cache["titles"] if k.startswith("rf")]
        if gone or old_titles or riff_paths & set(self.cache["scans"]):
            for k in gone:
                lk.pop(k, None)
            for k in old_titles:
                self.cache["titles"].pop(k, None)
            for p in riff_paths:
                self.cache["scans"].pop(p, None)
                (self.cache.get("skipped") or {}).pop(p, None)
            self.dirty = True
        for f in [DATA_DIR / "rifftrax_index.json"] + list(POSTER_DIR.glob("rf*.jpg")):
            try:
                f.unlink()
            except OSError:
                pass
        self._matches_mtime = 0
        self.limited_at = self.cache.get("limitedAt", 0)
        self.load_matches()
        if self.cache.get("v", 1) < 2:
            # v2 matches far more titles: give earlier misses another try
            self.cache["lookup"] = {k: v for k, v in self.cache["lookup"].items() if v}
            self.cache["v"] = 2
            self.dirty = True
        if self.cache.get("v", 1) < 3:
            for key, iid in list(self.cache["lookup"].items()):
                t = self.cache["titles"].get(iid)
                kind, ntitle, yr = (key.split("|") + ["", "", ""])[:3]
                if not t or not plausible(ntitle, int(yr) if yr.isdigit() else None,
                                          t.get("Title"), t.get("Year"), t.get("Type")):
                    del self.cache["lookup"][key]
            for t in self.cache["titles"].values():
                if t.get("rt") is None:
                    t["webChecked"] = 0
            self.cache["v"] = 3
            self.dirty = True
        self.cache.setdefault("recheck", [])
        if self.cache.get("v", 1) < 4:
            # matches that look doubtful get re-checked; they're only replaced if something clearly better turns up
            for key, iid in list(self.cache["lookup"].items()):
                t = self.cache["titles"].get(iid)
                kind, ntitle, yr = (key.split("|") + ["", "", ""])[:3]
                if not t or obscure(t) or not plausible(ntitle, int(yr) if yr.isdigit() else None,
                                                        t.get("Title"), t.get("Year"), t.get("Type")):
                    self.cache["recheck"].append(key)
            self.cache["v"] = 4
            self.dirty = True
        self.recheck = set(self.cache["recheck"])
        if self.cache.get("v", 1) < 5:
            # Rotten Tomatoes rate-limited earlier runs: everything without a score gets another go
            for t in self.cache["titles"].values():
                if t.get("rt") is None or t.get("mc") is None:
                    t["webChecked"] = 0
            self.cache["v"] = 5
            self.dirty = True
        if self.cache.get("v", 1) < 6:
            # a run that read RT pages without finding the score shouldn't wait 3 weeks to try again
            for t in self.cache["titles"].values():
                if t.get("rt") is None:
                    t["webChecked"] = 0
            self.cache["v"] = 6
            self.dirty = True
        if self.cache.get("v", 1) < 7:
            # downloads that broke half way were wrongly treated as "no score": check those again
            for t in self.cache["titles"].values():
                if t.get("rt") is None:
                    t["webChecked"] = 0
            self.cache["v"] = 7
            self.dirty = True
        if self.cache.get("v", 1) < 8:
            # RT changed its search page, so those lookups found the page but not the score: redo them
            for t in self.cache["titles"].values():
                if t.get("rt") is None:
                    t["webChecked"] = 0
                    t["webRetryAt"] = 0
                    t["webFails"] = 0
            self.cache["v"] = 8
            self.dirty = True
        if self.cache.get("v", 1) < 9:
            # new: TV shows get Rotten Tomatoes (average of seasons) and Metacritic scores
            for t in self.cache["titles"].values():
                if (t.get("Type") == "series" and (t.get("rt") is None or t.get("mc") is None)) or \
                        (t.get("rt") is None and not t.get("rtUrl")):     # RT search misread titles with apostrophes
                    t["webChecked"] = 0
                    t["webRetryAt"] = 0
            self.cache["v"] = 9
            self.dirty = True
        if self.cache.get("v", 1) < 10:
            # Metacritic pages show other titles' scores too; earlier reads sometimes took one of those
            for t in self.cache["titles"].values():
                if t.get("Type") == "series":
                    t["mc"] = None
                    t.pop("mcUrl", None)
                    t["webChecked"] = 0
                    t["webRetryAt"] = 0
                elif t.get("mcUrl"):
                    t["fetched"] = 0          # let IMDb's Metascore settle it
                if t.get("Type") == "series" and t.get("rt") is None:
                    t["webChecked"] = 0
            self.cache["v"] = 10
            self.dirty = True
        threading.Thread(target=self._saver, daemon=True).start()

    def load_matches(self):
        """matches.json next to the app: {"<file or folder path>": "tt1234567"} - hand-picked matches."""
        f = HERE / "matches.json"
        try:
            mt = f.stat().st_mtime
        except OSError:
            return
        if mt == self._matches_mtime:
            return
        self._matches_mtime = mt
        data = load_json(f, {})
        with self.lock:
            for path, iid in data.items():
                if isinstance(iid, str) and re.match(r"^tt\d+$", iid.strip()):
                    if self.config["overrides"].get(path) != iid.strip():
                        self.config["overrides"][path] = iid.strip()
                        self.dirty = True

    def _saver(self):
        while True:
            time.sleep(1.5)
            self.flush()

    def flush(self):
        with self.lock:
            if not self.dirty:
                return
            self.dirty = False
            cache = json.loads(json.dumps(self.cache))
            config = dict(self.config)
        try:
            save_json(CACHE_FILE, cache)
            save_json(CONFIG_FILE, config)
        except OSError:
            pass

    def touch(self):
        self.dirty = True

    # -- omdb
    def omdb(self, **params):
        key = self.config.get("apiKey")
        if not key:
            raise ApiError("Add your free OMDb API key in Settings to load posters and scores.")
        params = {k: v for k, v in params.items() if v not in (None, "")}
        params["apikey"] = key
        url = OMDB_URL + "?" + urllib.parse.urlencode(params)
        last = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=12) as r:
                    data = json.loads(r.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                try:
                    data = json.loads(e.read().decode("utf-8"))
                    break
                except Exception:
                    last = e
            except Exception as e:
                last = e
            time.sleep(0.6 * (attempt + 1))
        else:
            raise ConnectionError(str(last))
        if data.get("Response") == "False":
            err = data.get("Error", "")
            if re.search(r"(?i)limit", err):
                self.limited_at = time.time()
                self.cache["limitedAt"] = self.limited_at
                self.touch()
                raise LimitError("OMDb's free daily limit (1,000 lookups) is used up. Posters and titles are coming "
                                 "from IMDb meanwhile; full details, plots and scores fill in after it resets.")
            if re.search(r"(?i)api key", err):
                raise ApiError("OMDb says: " + err)
            return None
        return data

    def omdb_ok(self):
        return bool(self.config.get("apiKey")) and not self.limited()

    @staticmethod
    def stale(hit):
        """Worth asking IMDb again: a stop-gap entry, one that came from OMDb with holes in it,
        or ratings older than a month."""
        if not hit:
            return True
        if hit.get("partial"):
            return True
        if hit.get("src") != "imdb":
            return hit.get("imdb") is None or hit.get("mc") is None or not hit.get("posterUrl") \
                or not hit.get("fetchedImdbTry") or time.time() - hit["fetchedImdbTry"] > 7 * 86400
        return time.time() - (hit.get("fetched") or 0) > 30 * 86400

    def by_id(self, imdb_id, force=False):
        with self.lock:
            hit = self.cache["titles"].get(imdb_id)
        if hit and not force and not self.stale(hit):
            return hit
        s, err = None, None
        try:
            s = imdb_title(imdb_id)                     # main source: IMDb itself
        except Exception as e:
            err = e
        if s is None and self.omdb_ok():               # backup: OMDb, if you've added a key
            try:
                d = self.omdb(i=imdb_id, plot="full")
                s = slim(d) if d else None
            except (ApiError, ConnectionError):
                pass
        if s is None:
            if hit:
                with self.lock:
                    hit["fetchedImdbTry"] = int(time.time())   # don't hammer; try again in a week
                    self.touch()
                return hit
            if err:
                d = self.web_only_id(imdb_id)
                if d:
                    return d
                raise err
            return None
        return self.save_title(imdb_id, s)

    def save_title(self, imdb_id, s):
        with self.lock:
            old = self.cache["titles"].get(imdb_id) or {}
            for k, v in old.items():                   # keep what IMDb doesn't have (RT score, awards...)
                if s.get(k) is None and v is not None:
                    if k == "mc" and s.get("src") == "imdb" and s.get("Type") == "movie":
                        continue                       # IMDb lists every movie Metascore; none means none
                    s[k] = v
            s.pop("partial", None)
            s["fetchedImdbTry"] = int(time.time())
            if s.get("src") == "imdb":
                s["fetched"] = int(time.time())
            self.cache["titles"][imdb_id] = s
            self.touch()
        return s

    def refresh_many(self, ids):
        try:
            got = imdb_titles(ids)
        except Exception:
            if len(ids) <= 25:
                raise
            half = len(ids) // 2                 # IMDb wanted a smaller batch: split it and carry on
            out = self.refresh_many(ids[:half])
            out.update(self.refresh_many(ids[half:]))
            return out
        out = {}
        for i in ids:
            if got.get(i):
                out[i] = self.save_title(i, got[i])
            else:
                with self.lock:
                    hit = self.cache["titles"].get(i)
                    if hit:
                        hit["fetchedImdbTry"] = int(time.time())
                        self.touch()
                out[i] = hit
        return out

    def limited(self):
        return time.time() - self.limited_at < 2 * 3600       # retry OMDb every couple of hours

    def web_only_id(self, imdb_id):
        for sug in imdb_suggest(imdb_id):
            if sug["id"] == imdb_id:
                return self.from_suggestion(sug)
        return None

    def web_only_match(self, title, year, kind):
        """Match without OMDb (daily limit reached): IMDb's search only. Not cached as a miss."""
        key = f"{kind}|{norm(title)}|{year or ''}"
        iid = self.cache["lookup"].get(key)
        if iid:
            return self.cache["titles"].get(iid) or self.web_only_id(iid)
        sug = best_suggestion(title, year, kind)
        if not sug:
            return None
        d = self.from_suggestion(sug)
        with self.lock:
            self.cache["lookup"][key] = sug["id"]
            self.touch()
        return d

    def from_suggestion(self, sug):
        """Use IMDb's own search data when OMDb doesn't know a title."""
        s = {"imdbID": sug["id"], "Title": sug["title"], "Year": str(sug["year"] or "") or None,
             "Actors": sug["stars"] or None, "Type": "series" if sug["kind"].lower().startswith("tv")
             and sug["kind"].lower() != "tvmovie" else "movie",
             "imdb": None, "rt": None, "mc": None, "posterUrl": sug["image"], "fetched": int(time.time()),
             "partial": True}
        with self.lock:
            old = self.cache["titles"].get(sug["id"])
            if old and not old.get("partial"):
                return old
            self.cache["titles"][sug["id"]] = s
            self.touch()
        return s

    def match(self, title, year, kind):
        key = f"{kind}|{norm(title)}|{year or ''}"
        old = None
        with self.lock:
            if key in self.recheck:
                old = self.cache["titles"].get(self.cache["lookup"].get(key) or "")
            elif key in self.cache["lookup"]:
                iid = self.cache["lookup"][key]
                if not iid:
                    return None
                hit = self.cache["titles"].get(iid)
                if hit and not self.stale(hit):
                    return hit
                return self.by_id(iid)
        found = None

        def ok(d, name):
            return d and d.get("imdbID") and plausible(name, year, d.get("Title"), d.get("Year"), d.get("Type"))

        # 1) IMDb's own search (free, no quota, copes with missing apostrophes, prefixes, etc.)
        sug = best_suggestion(title, year, kind)
        alt = re.sub(r"(?i)\s+\(?(US|UK|AU|NZ|CA)\)?$", "", title)
        if not sug and alt != title:
            sug = best_suggestion(alt, year, kind)
        if sug:
            found = self.by_id(sug["id"]) or self.from_suggestion(sug)
        # 2) backup: OMDb's searches, only if you've added a key
        if not found and self.omdb_ok():
            try:
                other = "movie" if kind == "series" else "series"
                for how, y, t in [("t", year, kind), ("t", None, kind), ("s", year, kind), ("t", year, other)]:
                    if how == "t":
                        d = self.omdb(t=title, y=y, type=t, plot="full")
                        if ok(d, title):
                            found = self.by_id(d["imdbID"]) or slim(d)
                            break
                    else:
                        res = (self.omdb(s=title, y=y, type=t) or {}).get("Search") or []
                        res = [r for r in res if tkey(r.get("Title")) == tkey(title)]
                        if res:
                            found = self.by_id(res[0]["imdbID"])
                            if found:
                                break
            except (ApiError, ConnectionError):
                pass
        if old and (not found or (found["imdbID"] != old["imdbID"] and obscure(found) and not obscure(old))):
            found = old                              # nothing clearly better: keep the earlier match
        with self.lock:
            if key in self.recheck:
                self.recheck.discard(key)
                self.cache["recheck"] = list(self.recheck)
            self.cache["lookup"][key] = found["imdbID"] if found else ""
            if found:
                self.cache["titles"][found["imdbID"]] = found
            self.touch()
        return found

    def override(self, path):
        """The IMDb match picked by hand for this file/folder - here, or on another PC sharing with this one."""
        return self.config["overrides"].get(path) or (self.cache.get("sharedOv") or {}).get(_ov_name(path))

    def poster_path(self, imdb_id, big=False):
        size = "H" if big is True else (big or "")
        return POSTER_DIR / f"{imdb_id}{'_' + size if size else ''}.jpg"

    def custom_poster(self, imdb_id):
        """A picture dropped into C:\\MovieGuide\\custom posters named <imdbID>.jpg/.png always wins."""
        for ext in COVER_EXTS:
            p = CUSTOM_POSTER_DIR / f"{imdb_id}{ext}"
            if p.exists() and p.stat().st_size > 0:
                return p
        return None


# --------------------------------------------------------------------------- library worker

class Library:
    def __init__(self, store):
        self.s = store
        self.pool = ThreadPoolExecutor(max_workers=100)      # 100 lookups at once
        self.poster_pool = ThreadPoolExecutor(max_workers=32)
        self.m_queued = set()
        self.poster_fail = {}       # (imdbID, big) -> time of last failure
        self.gen = 0
        self.events = []        # (seq, gen, item)
        self.seq = 0
        self.pending = 0
        self.total = 0
        self.error = None
        self.lock = threading.Lock()
        self.poster_locks = {}
        # web score lookups (Rotten Tomatoes / Metacritic / missing posters)
        self.web_pool = ThreadPoolExecutor(max_workers=16)
        self.web_q, self.web_seen, self.web_pending = [], set(), 0
        self.web_cv = threading.Condition()
        self.cur_gen, self.cur_index = 0, {}      # imdbID -> [items] in the open folder
        threading.Thread(target=self._web_loop, daemon=True).start()

    # ---- web enrichment
    @staticmethod
    def needs_web(d):
        if not d or not str(d.get("imdbID", "")).startswith("tt"):
            return False
        now = time.time()
        if now - (d.get("webChecked") or 0) < 30 * 86400:      # answered recently: don't ask again
            return False
        if now < (d.get("webRetryAt") or 0):                   # failed recently: wait its turn
            return False
        # IMDb already says whether there's a Metascore, so only titles from elsewhere need Metacritic checked
        return d.get("rt") is None or (d.get("mc") is None and (d.get("src") != "imdb" or d.get("Type") == "series")) \
            or not d.get("posterUrl")

    def track(self, gen, it):
        d = it.get("data")
        if not d:
            return
        if gen == self.cur_gen:
            lst = self.cur_index.setdefault(d["imdbID"], [])
            if all(x["id"] != it["id"] for x in lst):
                lst.append({k: v for k, v in it.items() if k != "data"})
        if self.needs_web(d):
            with self.web_cv:
                if d["imdbID"] not in self.web_seen:
                    self.web_seen.add(d["imdbID"])
                    self.web_q.append(d["imdbID"])
                    self.web_pending += 1
                    self.web_cv.notify()

    def _web_loop(self):
        while True:
            with self.web_cv:
                while not self.web_q:
                    self.web_cv.wait()
            time.sleep(0.2)                       # let a batch build up
            with self.web_cv:
                batch, self.web_q = self.web_q[:100], self.web_q[100:]
            links = wikidata_links(batch)
            for i in batch:                       # don't wait for this batch: start the next one right away
                self.web_pool.submit(self._enrich, i, links.get(i, {}))

    def _enrich(self, imdb_id, links):
        try:
            d = dict(self.s.cache["titles"].get(imdb_id) or {})
            if not d:
                return
            kind = "series" if d.get("Type") == "series" else "movie"
            year = (re.match(r"\d{4}", d.get("Year") or "") or [None])[0]
            upd, blocked, unsure = {}, False, False
            # fastest: scores Wikidata already holds (one request covers 100 titles)
            if d.get("rt") is None and links.get("rtScore") is not None:
                d["rt"] = upd["rt"] = links["rtScore"]
                if links.get("rt"):
                    upd["rtUrl"] = "https://www.rottentomatoes.com/" + links["rt"].lstrip("/")
            if d.get("mc") is None and links.get("mcScore") is not None:
                d["mc"] = upd["mc"] = links["mcScore"]
                if links.get("mc"):
                    upd["mcUrl"] = "https://www.metacritic.com/" + links["mc"].strip("/") + "/"
            if d.get("rt") is None:
                url = score = None
                try:
                    if links.get("rt"):
                        url = "https://www.rottentomatoes.com/" + links["rt"].lstrip("/")
                        html = RT.get(url)
                        if html is None:
                            url = None                      # page moved: fall back to RT's search
                        else:
                            score = parse_rt(html)
                            if score is None and not rt_really_none(html):
                                unsure = True            # odd page (busy/blocked?): try again next time
                                web_log(f"RT {url}: page had no readable score ({len(html)} bytes)")
                                dbg = DATA_DIR / "debug_rt_page.html"
                                try:
                                    dbg.write_text(url + "\n" + html, encoding="utf-8")
                                except OSError:
                                    pass
                    if score is None and not url and d.get("Title"):
                        url, score = rt_search(d["Title"], year, kind)
                        if url and score is None:
                            html = RT.get(url)
                            if html:
                                score = parse_rt(html)
                                if score is None and not rt_really_none(html):
                                    unsure = True
                                    web_log(f"RT {url}: page had no readable score ({len(html)} bytes)")
                except Blocked:
                    blocked = True
                except Exception as e:
                    unsure = True                        # a dropped download is not "no score"
                    web_log(f"RT {url}: {type(e).__name__}: {e}")
                if score is None:
                    score = links.get("rtScore")
                if url:
                    upd["rtUrl"] = url
                if score is not None:
                    upd["rt"] = score
            is_tv = d.get("Type") == "series"
            mc_link = links.get("mc") or (f"tv/{mc_slug(d.get('Title'))}" if is_tv and d.get("Title") else None)
            # IMDb already carries Metacritic for movies; TV shows (and anything Wikidata links) get checked directly
            if d.get("mc") is None and (d.get("src") != "imdb" or is_tv or links.get("mc")) and \
                    (mc_link or links.get("mcScore") is not None):
                score = None
                if mc_link:
                    url = "https://www.metacritic.com/" + mc_link.strip("/") + "/"
                    upd["mcUrl"] = url
                    try:
                        html = MC.get(url)
                        score = parse_mc(html) if html else None
                        if html is None:
                            upd["mcUrl"] = None             # guessed address doesn't exist
                    except Blocked:
                        blocked = True
                    except Exception as e:
                        unsure = True
                        web_log(f"MC {url}: {type(e).__name__}: {e}")
                if score is None:
                    score = links.get("mcScore")
                if score is not None:
                    upd["mc"] = score
            if not blocked and not unsure:
                upd["webChecked"] = int(time.time())     # settled: found, or the site truly has none
                upd["webFails"] = 0
                upd["webRetryAt"] = 0
            else:                                        # a hiccup: retry later, waiting longer each time
                n = int(d.get("webFails") or 0)
                upd["webFails"] = n + 1
                upd["webRetryAt"] = int(time.time() + [1800, 6 * 3600, 86400, 3 * 86400, 7 * 86400][min(n, 4)])
            if not d.get("posterUrl") or not d.get("Actors"):
                for sug in imdb_suggest(imdb_id):
                    if sug["id"] == imdb_id:
                        if not d.get("posterUrl") and sug["image"]:
                            upd["posterUrl"] = sug["image"]
                        if not d.get("Actors") and sug["stars"]:
                            upd["Actors"] = sug["stars"]
                        break
            with self.s.lock:
                cur = self.s.cache["titles"].get(imdb_id)
                if cur is None:
                    return
                cur.update(upd)
                new = dict(cur)
                self.s.touch()
            if upd.get("posterUrl"):
                self.poster_pool.submit(self.ensure_poster, imdb_id, "M")
            gen = self.cur_gen
            for base in list(self.cur_index.get(imdb_id, [])):
                self.push(gen, dict(base, status="ok", data=new))
        finally:
            with self.web_cv:
                self.web_pending = max(0, self.web_pending - 1)
                self.web_seen.discard(imdb_id)

    def resolve(self, it):
        """Attach cached metadata to a scanned item (no network)."""
        ov = self.s.override(it["path"])
        data = None
        if ov:
            data = self.s.cache["titles"].get(ov)
        else:
            key = f"{it['type']}|{norm(it['title'])}|{it['year'] or ''}"
            if key in self.s.cache["lookup"]:
                iid = self.s.cache["lookup"][key]
                data = self.s.cache["titles"].get(iid) if iid else None
                if key in self.s.recheck:
                    return dict(it, status="pending", data=data, recheck=True)
                if not iid:
                    return dict(it, status="missing", data=None)
        if data and self.s.stale(data):
            return dict(it, status="ok", data=data, refresh=True)     # show it now, refresh quietly
        return dict(it, status="ok" if data else "pending", data=data)

    def with_custom(self, item):
        d = item.get("data") if isinstance(item, dict) else None
        # IMDb knows best: a folder that looked like a show but is really a movie goes to Movies
        # (a folder of several shorts, like a director's collection, stays a show)
        if d and d.get("Type") == "movie" and item.get("type") == "series" and \
                (item.get("lib") in ("auto", "mixed") or (item.get("eps") or 0) <= 3):
            item = dict(item, type="movie", play=item.get("main") or item.get("play"))
        if d and d.get("imdbID") and not d.get("posterUrl") and self.s.custom_poster(d["imdbID"]):
            item = dict(item, data=dict(d, posterUrl="custom"))
        return item

    def push(self, gen, item):
        if item.get("__replace__"):
            item = dict(item, items=[self.with_custom(x) for x in item["items"]])
        else:
            item = self.with_custom(item)
        with self.lock:
            self.seq += 1
            self.events.append((self.seq, gen, item))
            if len(self.events) > 5000:
                self.events = self.events[-2500:]

    def open_library(self, paths, kind="auto"):
        """Return cached items instantly, then rescan every path + fetch in the background."""
        with self.lock:
            self.gen += 1
            gen = self.gen
            self.error = None
            seq = self.seq          # capture before the worker can push anything
        pairs = [(p, kind) if isinstance(p, str) else (p[0], p[1]) for p in paths]
        paths = [p for p, _ in pairs]
        scans = [self.s.cache["scans"].get(p) for p in paths]
        items = None
        if any(sc is not None for sc in scans):
            items = [self.with_custom(self.resolve(i)) for sc in scans if sc for i in sc]
        threading.Thread(target=self._refresh, args=(pairs, gen, items is None), daemon=True).start()
        return {"gen": gen, "items": items, "seq": seq}

    def _scan_one(self, path, kind="auto"):
        if not os.path.isdir(path):
            return path, None                       # offline: keep last known list
        skipped = []
        scanned = scan_folder(path, kind, skipped)
        excl = set((self.s.config.get("excluded") or {}).get(path) or [])
        if excl:
            for it in scanned:
                if it["id"] in excl:
                    skipped.append({"name": it["name"] + ("\\" if it["type"] == "series" and not os.path.isfile(it["path"]) else ""),
                                    "reason": "left out by you (Settings - Review)"})
            scanned = [it for it in scanned if it["id"] not in excl]
        for it in scanned:
            it["lib"] = kind
        with self.s.lock:
            self.s.cache.setdefault("skipped", {})[path] = skipped
            changed = self.s.cache["scans"].get(path) != scanned
            self.s.cache["scans"][path] = scanned
            if changed:
                self.s.touch()
        return path, changed

    def _refresh(self, pairs, gen, first):
        paths = [p for p, _ in pairs]
        results = list(ThreadPoolExecutor(max_workers=max(1, len(pairs))).map(
            lambda pk: self._scan_one(pk[0], pk[1]), pairs))
        if gen != self.gen:
            return
        offline = [p for p, ch in results if ch is None]
        changed = any(ch for _, ch in results)
        resolved = [self.resolve(i) for p in paths for i in (self.s.cache["scans"].get(p) or [])]
        self.cur_gen, self.cur_index = gen, {}
        for i in resolved:
            self.track(gen, i)
        self.prefetch_posters(resolved)
        if changed or first or offline:
            self.push(gen, {"__replace__": True, "items": resolved, "offline": offline})
        todo = [i for i in resolved if i["status"] == "pending"]
        stale = {}
        for i in resolved:
            if i.get("refresh") and i.get("data"):
                stale.setdefault(i["data"]["imdbID"], []).append(i)
        with self.lock:
            self.pending = self.total = len(todo) + sum(len(v) for v in stale.values())
        ids = list(stale)
        for n in range(0, len(ids), 100):             # 100 titles per IMDb request
            chunk = ids[n:n + 100]
            self.pool.submit(self._refresh_batch, gen, {k: stale[k] for k in chunk})
        for it in todo:
            self.pool.submit(self._fetch, gen, it)

    def _refresh_batch(self, gen, group):
        if gen != self.gen:
            return
        new = None
        if not Library.batch_broken:
            try:
                new = self.s.refresh_many(list(group))
            except Exception:
                Library.batch_broken = True           # fall back to one title per request
        if new is None:
            for its in group.values():
                for it in its:
                    self.pool.submit(self._fetch, gen, dict(it, status="pending"))
            return
        for iid, its in group.items():
            d = new.get(iid)
            for it in its:
                try:
                    out = {k: v for k, v in it.items() if k != "refresh"}
                    out.update(status="ok" if d else "missing", data=d)
                    self.track(gen, out)
                    if d and d.get("posterUrl"):
                        self.poster_pool.submit(self.ensure_poster, iid, "M")
                    self.push(gen, out)
                finally:
                    with self.lock:
                        self.pending = max(0, self.pending - 1)

    batch_broken = False

    def _fetch(self, gen, it, force=False):
        try:
            if gen != self.gen:
                return
            ov = self.s.override(it["path"])
            try:
                if ov:
                    data = self.s.by_id(ov, force=force)
                else:
                    data = self.s.match(it["title"], it["year"], it["type"])
            except LimitError as e:
                self.error = str(e)
                data = self.s.web_only_id(ov) if ov else self.s.web_only_match(it["title"], it["year"], it["type"])
            out = dict(it, status="ok" if data else "missing", data=data)
            self.track(gen, out)
            if data and data.get("posterUrl"):
                self.poster_pool.submit(self.ensure_poster, data["imdbID"], "M")
            self.push(gen, out)
        except ApiError as e:
            self.error = str(e)
        except Exception as e:
            why = str(e) or type(e).__name__
            tries = it.get("tries", 0) + 1
            lookup_log(f"{'show' if it.get('type') == 'series' else 'movie'} '{it.get('title')}' ({it.get('year') or '?'}) "
                       f"try {tries}: {why}  [{it.get('path')}]")
            if tries <= 3 and gen == self.gen:             # IMDb busy / connection dropped: try again by itself
                with self.lock:
                    self.pending += 1
                retry = dict(it, tries=tries, status="pending")
                self.push(gen, dict(retry, data=None, why=f"IMDb didn't answer ({why}) - trying again…"))
                threading.Timer(20 * tries, lambda: self.pool.submit(self._fetch, gen, retry, force)).start()
            else:
                self.push(gen, dict(it, status="error", data=None, why=f"IMDb didn't answer: {why}"))
        finally:
            with self.lock:
                self.pending = max(0, self.pending - 1)

    def refetch(self, it):
        with self.lock:
            self.pending += 1
            self.total = max(self.total, self.pending)
        key = f"{it['type']}|{norm(it['title'])}|{it['year'] or ''}"
        with self.s.lock:
            iid = self.s.override(it["path"]) or self.s.cache["lookup"].get(key)
            if iid and iid in self.s.cache["titles"]:
                self.s.cache["titles"][iid]["webChecked"] = 0     # re-check RT / Metacritic too
                for k in ("rt", "mc"):
                    self.s.cache["titles"][iid].pop(k, None)
            self.s.cache["lookup"].pop(key, None)
        self.pool.submit(self._fetch, self.gen, it, True)

    def poll(self, gen, since):
        if self.pending == 0 and getattr(self, "reported", None) != gen and gen == self.gen and getattr(self, "app", None):
            self.reported = gen                       # everything looked up: refresh library_check.txt
            threading.Thread(target=self.app.library_check, daemon=True).start()
        with self.lock:
            ev = [e[2] for e in self.events if e[0] > since and e[1] == gen]
            return {"events": ev, "seq": self.seq, "pending": self.pending, "webPending": self.web_pending,
                    "total": self.total, "error": self.error, "gen": self.gen}

    def prefetch_posters(self, items):
        """Download every missing poster in the background so scrolling never waits."""
        for it in items:
            d = it.get("data")
            if d and d.get("imdbID") and not self.s.poster_path(d["imdbID"], "M").exists():
                self.poster_pool.submit(self.ensure_poster, d["imdbID"], "M")

    def _download(self, url, path):
        with urllib.request.urlopen(urllib.request.Request(url, headers=BROWSER), timeout=15) as r:
            blob = r.read()
        if len(blob) < 500 or blob[:3] != b"\xff\xd8\xff" and blob[:4] != b"\x89PNG":
            raise ValueError("not an image")
        tmp = path.with_suffix(".part")
        tmp.write_bytes(blob)
        os.replace(tmp, path)
        return path

    SIZES = {"M": "SX600", "H": "SX2000"}      # card size / full-screen (near-4K tall) size

    @staticmethod
    def sized(url, size):
        if not size or not url:
            return url
        return re.sub(r"\._V1_.*?\.jpg$", "._V1_" + Library.SIZES[size] + ".jpg", url)

    def ensure_poster(self, imdb_id, big=False, quick=False):
        big = "H" if big is True else (big or "")
        custom = self.s.custom_poster(imdb_id)
        if custom:
            return custom
        path = self.s.poster_path(imdb_id, big)
        if path.exists() and path.stat().st_size > 0:
            return path
        if quick and big == "M":
            # never make a card wait: show the poster we already have, fetch the sharper one meanwhile
            small = self.s.poster_path(imdb_id, "")
            if small.exists() and small.stat().st_size > 0:
                if imdb_id not in self.m_queued:
                    self.m_queued.add(imdb_id)
                    self.poster_pool.submit(self.ensure_poster, imdb_id, "M")
                return small
        if time.time() - self.poster_fail.get((imdb_id, big), 0) < 90:
            return self.ensure_poster(imdb_id, False) if big else None
        lock = self.poster_locks.setdefault((imdb_id, big), threading.Lock())
        with lock:
            if path.exists() and path.stat().st_size > 0:
                return path
            got = LibShare.fetch_poster(self.s, path)
            if got:
                return got
            data = self.s.cache["titles"].get(imdb_id) or {}
            urls = []
            if data.get("posterUrl"):
                u = data["posterUrl"]
                urls.append(self.sized(u, big))
            try:
                if big and urls:
                    return self._download(urls[0], path)
                for u in urls:
                    try:
                        return self._download(u, path)
                    except Exception:
                        pass
                # OMDb's link is dead or missing: ask IMDb for the poster instead
                for sug in imdb_suggest(imdb_id):
                    if sug["id"] == imdb_id and sug["image"] and self.sized(sug["image"], big) not in urls:
                        self._download(self.sized(sug["image"], big), path)
                        with self.s.lock:
                            if imdb_id in self.s.cache["titles"]:
                                self.s.cache["titles"][imdb_id]["posterUrl"] = sug["image"]
                                self.s.touch()
                        return path
                raise ValueError("no poster")
            except Exception:
                self.poster_fail[(imdb_id, big)] = time.time()
                if big:
                    return self.ensure_poster(imdb_id, False)
                return None


# --------------------------------------------------------------------------- app api

# the in-app browser: 60% of the screen wide, centred; the app draws a header bar (title, back/forward/reload, close)
# above it and a border around it, in the strip between WEB_HEAD and WEB_TOP
WEB_W, WEB_HEAD, WEB_TOP, WEB_BOT = .6, .065, .125, .935

# ad blocker: requests to these ad / tracking hosts (and any subdomain) are refused before they load
AD_HOSTS = set("""
doubleclick.net googlesyndication.com googleadservices.com googletagservices.com adservice.google.com pagead2.googlesyndication.com
imasdk.googleapis.com amazon-adsystem.com aax.amazon-adsystem.com adnxs.com adsrvr.org taboola.com outbrain.com criteo.com criteo.net
pubmatic.com rubiconproject.com openx.net casalemedia.com indexww.com moatads.com scorecardresearch.com quantserve.com quantcount.com
teads.tv media.net yieldmo.com sharethrough.com 3lift.com triplelift.com smartadserver.com adform.net bidswitch.net spotxchange.com
springserve.com tremorhub.com connatix.com primis.tech aniview.com ex.co zemanta.com permutive.com permutive.app confiant-integrations.net
getadmiral.com adsafeprotected.com doubleverify.com 33across.com sovrn.com lijit.com gumgum.com kargo.com undertone.com yahoo.net
advertising.com adtechus.com contextweb.com districtm.io emxdgt.com onetag-sys.com sonobi.com rhythmone.com synacor.com
adlightning.com ad-delivery.net adsymptotic.com bounceexchange.com cdn.bounceexchange.com krxd.net bluekai.com demdex.net
everesttech.net mathtag.com rlcdn.com agkn.com tapad.com crwdcntrl.net exelator.com eyeota.net lotame.com id5-sync.com
amplify.outbrain.com widgets.outbrain.com trc.taboola.com cdn.taboola.com vidazoo.com minutemedia-prebid.com prebid.org
adthrive.com mediavine.com ezoic.net ezojs.com googletagmanager.com google-analytics.com hotjar.com segment.io
nativo.com nativo.net powerinbox.com revcontent.com mgid.com adroll.com chartbeat.com chartbeat.net
""".split())

WEB_CLEAN_JS = r"""(function(){ if (window.__mgClean) return; window.__mgClean = 1;
  var css = '[id^="google_ads"],[id^="div-gpt-ad"],[class*="ad-slot"],[class*="adSlot"],[class*="ad-container"],[class*="AdContainer"],' +
    '[class*="ad-wrapper"],[class*="adWrapper"],[class*="ad-banner"],[class*="advert"],[data-ad],[data-ad-slot],[data-testid*="ad-slot"],' +
    '[id*="taboola"],[class*="taboola"],[id*="outbrain"],[class*="outbrain"],ins.adsbygoogle,iframe[src*="doubleclick"],iframe[src*="ads"],' +
    '[class*="sticky-ad"],[class*="StickyAd"],[class*="ad-unit"],[class*="AdUnit"],[aria-label="advertisement"],[aria-label="Advertisement"],' +
    'ad-unit,[class*="nativo"],[id*="nativo"],[class*="video-ad"],[class*="inline-ad"],[class*="InlineAd"],[class*="dfp"],[id*="dfp"]' +
    '{display:none!important;height:0!important;min-height:0!important}';
  var st = document.createElement('style'); st.textContent = css; (document.head || document.documentElement).appendChild(st);
  window.open = function(){ return null; };                          // no pop-ups
})();"""


def _web_ui(js):
    try:
        App.window.evaluate_js(js)
    except Exception:
        pass


def _web_frame(show):
    """Dim the app behind the in-app browser and draw its header bar, border and buttons (or take them away)."""
    _web_ui(f"window.webFrame && webFrame({'true' if show else 'false'}, {WEB_W}, {WEB_HEAD}, {WEB_TOP}, {WEB_BOT})")


def _web_adblock(w):
    """Refuse requests to ad / tracking hosts inside the in-app browser (WebView2 on Windows). Best effort: if the
    browser control can't be reached, the page clean-up script still hides the ads."""
    def setup():
        form = getattr(w, "native", None)
        br = getattr(form, "browser", None)
        ctl = getattr(br, "webview", None) or getattr(form, "webview", None)
        core = getattr(ctl, "CoreWebView2", None)
        if core is None:
            return False
        from Microsoft.Web.WebView2.Core import CoreWebView2WebResourceContext
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All)
        def on_req(sender, args):
            try:
                host = (urllib.parse.urlsplit(str(args.Request.Uri)).hostname or "").lower()
                parts = host.split(".")
                if any(".".join(parts[i:]) in AD_HOSTS for i in range(len(parts) - 1)):
                    args.Response = core.Environment.CreateWebResourceResponse(None, 403, "Blocked", "")
                    App.web_blocked += 1
            except Exception:
                pass
        core.WebResourceRequested += on_req
        core.NewWindowRequested += lambda s, e: setattr(e, "Handled", True)     # pages can't open pop-up windows
        return True
    def run():
        for _ in range(40):                       # the browser control is created a moment after the window
            try:
                form = w.native
                from System import Func
                ok = form.Invoke(Func[bool](setup)) if form is not None else False
                if ok:
                    return
            except Exception as e:
                last = e
            time.sleep(.25)
        print("ad blocker: browser control not reachable; page clean-up only")
    threading.Thread(target=run, daemon=True).start()


def _web_loaded(w):
    try:
        w.evaluate_js(WEB_CLEAN_JS)
    except Exception:
        pass
    try:
        url = w.get_current_url() or ""
        title = w.evaluate_js("document.title") or ""
    except Exception:
        url, title = "", ""
    _web_ui(f"window.webInfo && webInfo({json.dumps(url)}, {json.dumps(title)}, {App.web_blocked})")


def _open_side_browser(url):
    """Open a web page (IMDb, Rotten Tomatoes, Metacritic...) in a browser panel inside the app: centred over it,
    60% of the screen wide, under a header bar the app draws, with ads blocked. Another score reuses the panel."""
    import webview
    App.web_blocked = 0
    _web_ui(f"window.webInfo && webInfo({json.dumps(url)}, '', 0, true)")
    w = App.browser
    if w is not None:
        try:
            w.load_url(url)
            try:
                w.restore(); w.show()
            except Exception:
                pass
            _web_frame(True)
            return
        except Exception:
            App.browser = None
    sx, sy, sw, sh = 0, 0, 1920, 1080
    try:
        m = App.window
        if m.width and m.height:
            sx, sy, sw, sh = int(m.x), int(m.y), int(m.width), int(m.height)
    except Exception:
        try:
            sc = webview.screens[0]; sx, sy, sw, sh = sc.x, sc.y, sc.width, sc.height
        except Exception:
            pass
    pw, top, bot = int(sw * WEB_W), int(sh * WEB_TOP), int(sh * WEB_BOT)
    w = webview.create_window(f"{APP_NAME} - web", url, x=sx + (sw - pw) // 2, y=sy + top, width=pw, height=bot - top,
                              frameless=True, easy_drag=False, on_top=True, background_color="#0a0b10")
    def _gone():
        if App.browser is w:
            App.browser = None
            _web_frame(False)
    try:
        w.events.closed += _gone
        w.events.loaded += lambda *a: _web_loaded(w)
    except Exception:
        pass
    App.browser = w
    _web_adblock(w)
    _web_frame(True)


def _close_side_browser():
    w, App.browser = App.browser, None
    _web_frame(False)
    if w is not None:
        try:
            w.destroy()
        except Exception:
            pass


class App:
    window = None
    browser = None
    web_blocked = 0

    def __init__(self):
        self.store = Store()
        self.lib = Library(self.store)
        self.lib.app = self
        self._ep_cache = {}

    # libraries = tabs in the sidebar; each can hold several folders
    def libs(self):
        return self.store.config["libraries"]

    def find_lib(self, lid):
        return next((l for l in self.libs() if l["id"] == lid), None)

    def state(self, _=None):
        c = self.store.config
        scans = self.store.cache["scans"]
        libs = [dict(l, count=sum(len(scans.get(p) or []) for p in l["paths"])) for l in self.libs()]
        return {"libraries": libs, "current": c["current"], "hasKey": bool(c["apiKey"]),
                "keyHint": (c["apiKey"][:2] + "•••••") if c["apiKey"] else "",
                "testCopy": not FROZEN,
                "native": App.window is not None, "titles": c.get("titles", {}),
                "lastWatched": c.get("lastWatched", {}), **self._covers()}

    def _resolve_path(self, a):
        path = a.get("path")
        if a.get("browse") and App.window is not None:
            import webview
            kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
            res = App.window.create_file_dialog(kind)
            path = res[0] if res else None
        if not path:
            return None, None
        raw = path.strip().strip('"').strip()
        if raw.startswith("//"):
            raw = raw.replace("/", "\\")
        # Explorer labels look like "Movies A-M (\\glados)" or "... (Glados)" - try without the label too
        cands = [raw, re.sub(r"\s*\([^()]*\)\s*$", "", raw)]
        m = re.match(r"^(.*?)\s*\((\\\\[^()]+)\)(?:\s*\([A-Za-z]:\))?$", raw)
        if m:
            cands.append(m.group(2).rstrip("\\") + "\\" + m.group(1).strip())
        m = re.search(r"\(([A-Za-z]:)\)\s*$", raw)
        if m:
            cands.append(m.group(1) + "\\")
        found = next((os.path.normpath(c) for c in cands if c and os.path.isdir(os.path.normpath(c))), None)
        if not found:
            srv = re.match(r"^(\\\\[^\\]+)", raw)
            hint = (f" Type {srv.group(1)} into File Explorer's address bar to see the exact share names."
                    if srv else "")
            return None, f"Couldn't open {raw}. Check the drive/NAS is on and the name is right.{hint}"
        return found, None

    def check_folder(self, a):
        path, err = self._resolve_path(a or {})
        return {"error": err} if err else {"path": path} if path else {"cancelled": True}

    def add_folder(self, a):
        """Add a folder as a new tab, or into an existing tab (a['library'])."""
        a = a or {}
        path, err = self._resolve_path(a)
        if err:
            return dict(self.state(), error=err)
        if not path:
            return dict(self.state(), cancelled=True)
        with self.store.lock:
            lib = self.find_lib(a.get("library")) if a.get("library") else None
            if lib:
                if path not in lib["paths"]:
                    lib["paths"].append(path)
            else:
                name = (a.get("name") or "").strip() or os.path.basename(path.rstrip("\\/")) or path
                kind = a.get("kind") if a.get("kind") in ("auto", "tv", "mixed") else default_kind(name)
                if kind == "auto" and a.get("browse"):      # picked with Browse: guess from the folder's name
                    kind = default_kind(name)
                lib = {"id": "L" + hashlib.sha1((path + str(time.time())).encode()).hexdigest()[:8],
                       "name": name, "paths": [path], "kind": kind}
                self.libs().append(lib)
            if isinstance(a.get("exclude"), list):
                self.store.config.setdefault("excluded", {})[path] = sorted(set(a["exclude"]))
                rv = self.store.config.setdefault("reviewed", [])
                if path not in rv:
                    rv.append(path)
            self.store.config["current"] = lib["id"]
            self.store.touch()
        return dict(self.state(), added=lib["id"], path=path)

    def update_library(self, a):
        with self.store.lock:
            lib = self.find_lib(a["id"])
            if lib:
                if a.get("name") is not None and a["name"].strip():
                    lib["name"] = a["name"].strip()
                if a.get("paths") is not None:
                    lib["paths"] = [p for p in a["paths"] if p]
                if a.get("kind") in ("auto", "tv", "mixed"):
                    lib["kind"] = a["kind"]
                self.store.touch()
        return self.state()

    def remove_library(self, a):
        with self.store.lock:
            libs = self.libs()
            libs[:] = [l for l in libs if l["id"] != a["id"]]
            if self.store.config["current"] == a["id"]:
                self.store.config["current"] = libs[0]["id"] if libs else None
            self.store.touch()
        return self.state()

    def merge_library(self, a):
        """Drop one tab onto another: its folders join that tab."""
        with self.store.lock:
            src, dst = self.find_lib(a["from"]), self.find_lib(a["into"])
            if src and dst and src is not dst:
                dst["paths"] += [p for p in src["paths"] if p not in dst["paths"]]
                self.libs().remove(src)
                self.store.config["current"] = dst["id"]
                self.store.touch()
        return self.state()

    def reorder(self, a):
        with self.store.lock:
            order = {lid: i for i, lid in enumerate(a["ids"])}
            self.libs().sort(key=lambda l: order.get(l["id"], 999))
            self.store.touch()
        return self.state()

    def select(self, a):
        lib = self.find_lib(a["id"])
        if not lib:
            return {"error": "Library not found"}
        self.store.load_matches()
        with self.store.lock:
            self.store.config["current"] = lib["id"]
            self.store.touch()
        return self.lib.open_library(lib["paths"], lib.get("kind", "auto"))

    def open_all(self, a=None):
        """Every folder from every library at once - the UI splits them into Movies and Shows."""
        self.store.load_matches()
        pairs, seen = [], set()
        for l in self.libs():
            for p in l["paths"]:
                if p not in seen:
                    seen.add(p)
                    pairs.append((p, l.get("kind", "auto")))
        return dict(self.lib.open_library(pairs), folders=self.folders())

    def folders(self, a=None):
        rv = set(self.store.config.get("reviewed") or [])     # added / reviewed with the preview: you picked what's in
        return [{"path": p, "kind": l.get("kind", "auto"), "lib": l["id"], "reviewed": p in rv} for l in self.libs() for p in l["paths"]]

    def remove_folder(self, a):
        with self.store.lock:
            for l in list(self.libs()):
                if a["path"] in l["paths"]:
                    l["paths"].remove(a["path"])
                    if not l["paths"]:
                        self.libs().remove(l)
            self.store.touch()
        return {"folders": self.folders()}

    # ---------------------------------------------------------------- playlists & pinned cards
    def playlists(self, a=None):
        c = self.store.config
        return {"playlists": c.get("playlists") or [], "pinCards": c.get("pinCards") or []}

    def playlist_edit(self, a):
        """One endpoint for every playlist change: create, rename, delete, add, remove, move."""
        op = a.get("op")
        with self.store.lock:
            pls = self.store.config.setdefault("playlists", [])
            pl = next((p for p in pls if p["id"] == a.get("id")), None)
            if op == "create":
                pl = {"id": "P" + hashlib.sha1(f"{time.time()}{a.get('name')}".encode()).hexdigest()[:8],
                      "name": (a.get("name") or "New playlist").strip()[:80], "items": [], "created": int(time.time())}
                pls.append(pl)
                if a.get("item"):
                    pl["items"].append(dict(a["item"], added=int(time.time())))
            elif pl and op == "color":
                pl["hue"] = int(a.get("hue") or 0) % 360
            elif pl and op == "rename":
                pl["name"] = (a.get("name") or pl["name"]).strip()[:80]
            elif pl and op == "delete":
                pls.remove(pl)
            elif pl and op == "add" and a.get("item"):
                if not any(i["key"] == a["item"]["key"] for i in pl["items"]):
                    pl["items"].append(dict(a["item"], added=int(time.time())))
            elif pl and op == "remove":
                pl["items"] = [i for i in pl["items"] if i["key"] != a.get("key")]
            elif pl and op == "move":
                idx = next((n for n, i in enumerate(pl["items"]) if i["key"] == a.get("key")), None)
                if idx is not None:
                    to = max(0, min(len(pl["items"]) - 1, idx + int(a.get("by") or 0)))
                    pl["items"].insert(to, pl["items"].pop(idx))
            self.store.touch()
        return dict(self.playlists(), id=pl["id"] if pl and op != "delete" else None)

    def pin_card(self, a):
        with self.store.lock:
            pins = self.store.config.setdefault("pinCards", [])
            if a["key"] in pins:
                pins.remove(a["key"])
            else:
                pins.insert(0, a["key"])
            self.store.touch()
        return self.playlists()

    RATERS = ["Danny", "Adam", "Chris"]

    def ratings(self, a=None):
        c = self.store.config
        return {"ratings": c.get("myRatings") or {}, "raters": c.get("raters") or self.RATERS}

    def rate(self, a):
        """One person's rating for a title: 0.5-10 in half points (10 stars); 0/None clears it.
        Stored as myRatings[key] = {"by": {"Danny": 8, "Adam": 7}, imdbID, title, t}."""
        key, who = a.get("key"), (a.get("who") or "").strip()
        if not key or not who:
            return self.ratings()
        try:
            r = max(0.0, min(10.0, round(float(a.get("rating") or 0) * 2) / 2))   # half points: 7.5
            r = int(r) if r == int(r) else r
        except (TypeError, ValueError):
            r = 0
        with self.store.lock:
            rs = self.store.config.setdefault("myRatings", {})
            e = rs.get(key) or {}
            by = dict(e.get("by") or {})
            if r:
                by[who] = r
            else:
                by.pop(who, None)
            if by:
                e.update(by=by, imdbID=a.get("imdbID") or e.get("imdbID"), title=a.get("title") or e.get("title"), t=int(time.time()))
                e.pop("r", None)          # the old single "your rating" from before named raters
                rs[key] = e
            else:
                rs.pop(key, None)
            self.store.touch()
        return self.ratings()

    def pins(self, a=None):
        return {"pins": self.store.config.get("pins") or {}}

    def pin_toggle(self, a):
        """Pin / unpin an episode file to the top of its show."""
        with self.store.lock:
            pins = self.store.config.setdefault("pins", {})
            if a["path"] in pins:
                del pins[a["path"]]
            else:
                pins[a["path"]] = {"show": a.get("show"), "season": a.get("season"), "episode": a.get("episode"),
                                   "title": a.get("title"), "t": int(time.time())}
            self.store.touch()
        return {"pins": pins}

    def set_folder_kind(self, a):
        kind = a.get("kind")
        if kind not in ("auto", "tv", "mixed"):
            return {"folders": self.folders()}
        with self.store.lock:
            for l in list(self.libs()):
                if a["path"] in l["paths"]:
                    if len(l["paths"]) == 1:
                        l["kind"] = kind
                    else:                       # split it out so the other folders keep their type
                        l["paths"].remove(a["path"])
                        self.libs().append({"id": "L" + hashlib.sha1((a["path"] + str(time.time())).encode()).hexdigest()[:8],
                                            "name": os.path.basename(a["path"].rstrip("\\/")) or a["path"],
                                            "paths": [a["path"]], "kind": kind})
            self.store.touch()
        return {"folders": self.folders()}

    def poll(self, a):
        return self.lib.poll(a["gen"], a["since"])

    def library_check(self, a=None):
        """What's in each folder, what got left out and why, and what couldn't be identified."""
        out, lines = [], []
        c = self.store.cache
        for f in self.folders():
            items = c["scans"].get(f["path"]) or []
            skipped = (c.get("skipped") or {}).get(f["path"], [])
            unmatched = []
            for it in items:
                r = self.lib.resolve(it)
                if not r.get("data") and r.get("status") == "missing":
                    unmatched.append({"name": it["name"], "path": it["path"], "title": it["title"], "year": it["year"]})
            movies = sum(1 for it in items if it["type"] == "movie")
            out.append({"path": f["path"], "kind": f["kind"], "items": len(items), "movies": movies,
                        "shows": len(items) - movies, "skipped": skipped, "unmatched": unmatched,
                        "scanned": f["path"] in c["scans"]})
            lines.append(f"{f['path']}  ({f['kind']}): {len(items)} found ({movies} movies, {len(items) - movies} shows)")
            for sk in skipped:
                lines.append(f"   left out: {sk['name']}  -  {sk['reason']}")
            for u in unmatched:
                lines.append(f"   not identified: {u['name']}")
        try:
            (DATA_DIR / "library_check.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
        return {"folders": out}

    def set_key(self, a):
        key = (a.get("key") or "").strip()
        old = self.store.config["apiKey"]
        self.store.config["apiKey"] = key
        try:
            ok = self.store.omdb(i="tt0133093") is not None
        except ApiError as e:
            self.store.config["apiKey"] = old
            return {"ok": False, "error": str(e)}
        except Exception as e:
            self.store.config["apiKey"] = old
            return {"ok": False, "error": "Couldn't reach OMDb: " + str(e)}
        with self.store.lock:
            self.store.cache["lookup"] = {k: v for k, v in self.store.cache["lookup"].items() if v}
            self.store.touch()
        self.lib.error = None
        return {"ok": ok, "state": self.state()}

    def search(self, a):
        try:
            sug = imdb_suggest(a["q"], strict=True)
        except Exception as e:
            sug, err = [], e
        res = []
        for r in sug:
            k = (r["kind"] or "").lower()
            typ = "series" if k.startswith("tv") and k not in ("tvmovie", "tvspecial", "tvshort") else "movie"
            if a.get("type") and a["type"] != typ:
                continue
            res.append({"imdbID": r["id"], "Title": r["title"], "Year": str(r["year"] or ""),
                        "Type": typ, "poster": r["image"]})
        if res or not self.store.omdb_ok():
            return {"results": res} if res or sug else {"results": [], "error": None}
        try:
            d = self.store.omdb(s=a["q"], type=a.get("type") or None, y=a.get("year") or None)
        except LimitError:
            res = [{"imdbID": r["id"], "Title": r["title"], "Year": str(r["year"] or ""),
                    "Type": "series" if r["kind"].lower().startswith("tv") and r["kind"].lower() != "tvmovie"
                    else r["kind"] or "movie", "poster": r["image"]} for r in imdb_suggest(a["q"])]
            return {"results": res}
        except ApiError as e:
            return {"error": str(e), "results": []}
        except Exception as e:
            return {"error": str(e), "results": []}
        res = []
        for r in (d or {}).get("Search", [])[:20]:
            p = r.get("Poster")
            res.append({"imdbID": r.get("imdbID"), "Title": r.get("Title"), "Year": r.get("Year"),
                        "Type": r.get("Type"), "poster": p if p and p != "N/A" else None})
        return {"results": res}

    def set_match(self, a):
        it = a["item"]
        with self.store.lock:
            self.store.config["overrides"][it["path"]] = a["imdbID"]
            self.store.touch()
        try:
            data = self.store.by_id(a["imdbID"])
        except Exception as e:
            return {"error": str(e)}
        out = dict(it, status="ok" if data else "missing", data=data)
        if data:
            self.lib.poster_pool.submit(self.lib.ensure_poster, data["imdbID"], "M")
            self.lib.track(self.lib.cur_gen, out)
        return {"item": out}

    def refetch(self, a):
        self.lib.refetch(a["item"])
        return {"ok": True}

    def details(self, a):
        try:
            data = self.store.by_id(a["imdbID"])
        except Exception as e:
            return {"error": str(e)}
        return self.lib.with_custom({"data": data})

    def episodes(self, a):
        """Seasons and episode files for a show (scanned on demand, remembered for the session)."""
        path, title = a["path"], a.get("title") or ""
        # the same show in several folders (e.g. TV Shows and Downloads) is one show: all its seasons together
        roots = [path] + [p for p in (a.get("paths") or []) if p and p != path]
        key = "|".join(roots)
        hit = self._ep_cache.get(key)
        if hit and time.time() - hit[0] < 300 and not a.get("refresh"):
            return {"seasons": hit[1]}
        roots = [p for p in roots if os.path.exists(p)]
        if not roots:
            return {"seasons": [], "error": "Can't reach this show's folder right now."}
        # a show can be spread out: its folder plus loose episodes / single-episode folders elsewhere
        parts = []
        for r in roots:
            for p in [r] + [m for m in self._members_of(r) if os.path.exists(m)]:
                if p not in parts:
                    parts.append(p)
        if len(parts) == 1:
            seasons = list_episodes(parts[0], title)
        else:
            by_season, seen, slot = {}, set(), {}
            for p in parts:
                for sea in list_episodes(p, title):
                    for e in sea["episodes"]:
                        if e["path"] in seen:
                            continue
                        seen.add(e["path"])
                        if e.get("episode") is not None:          # the same episode in two folders: keep the bigger file
                            k = (sea["season"], e["episode"], e.get("episode2"))
                            had = slot.get(k)
                            if had:
                                if (e.get("size") or 0) > (had.get("size") or 0):
                                    lst = by_season[sea["season"]]
                                    lst[lst.index(had)] = e
                                    slot[k] = e
                                continue
                            slot[k] = e
                        by_season.setdefault(sea["season"], []).append(e)
            for lst in by_season.values():
                lst.sort(key=lambda x: (x["episode"] if x["episode"] is not None else 9999, collator_key(x["name"])))
            seasons = [{"season": k, "episodes": v} for k, v in sorted(by_season.items(), key=lambda kv: (kv[0] == 0, kv[0]))]
        self._ep_cache[key] = (time.time(), seasons)
        return {"seasons": seasons}

    def _members_of(self, path):
        """The other places a show's episodes live (see scan_folder)."""
        for items in self.store.cache["scans"].values():
            for it in items or []:
                if it["path"] == path:
                    return list(it.get("members") or [])
        return []

    def season(self, a):
        """Episode names and ratings for one season, from OMDb (cached)."""
        iid, sn = a["imdbID"], int(a["season"])
        ck = f"{iid}|{sn}"
        seasons = self.store.cache.setdefault("seasons", {})
        hit = seasons.get(ck)
        # only IMDb's own episode lists count as "known" (older OMDb ones were missing ratings)
        if hit and hit.get("src") == "imdb" and time.time() - hit.get("t", 0) < (14 * 86400 if hit.get("eps") else 6 * 3600):
            return {"episodes": hit["eps"]}
        eps = None
        try:
            eps = imdb_season(iid, sn)
        except Exception:
            eps = None
        if eps is not None:
            with self.store.lock:
                seasons[ck] = {"t": time.time(), "eps": eps, "src": "imdb"}
                self.store.touch()
            return {"episodes": eps}
        if not self.store.omdb_ok():
            return {"episodes": hit["eps"] if hit else []}
        try:
            d = self.store.omdb(i=iid, Season=sn)
        except Exception:
            return {"episodes": hit["eps"] if hit else []}
        eps = []
        for x in (d or {}).get("Episodes", []) or []:
            try:
                n = int(x.get("Episode"))
            except (TypeError, ValueError):
                continue
            r = x.get("imdbRating")
            eps.append({"episode": n, "title": x.get("Title"), "released": x.get("Released"),
                        "imdb": float(r) if r and r != "N/A" else None, "imdbID": x.get("imdbID")})
        with self.store.lock:
            seasons[ck] = {"t": time.time(), "eps": eps}
            self.store.touch()
        return {"episodes": eps}

    def play(self, a):
        target = a.get("play") or a.get("path")
        # English-language titles: open in VLC with English audio and subtitles off
        if target and self.store.config.get("englishVLC", True) and Path(target).suffix.lower() in VIDEO_EXT:
            try:
                if self._lang_of(target).lower() == "english":
                    vlc = _find_vlc()
                    if vlc:
                        subprocess.Popen([vlc, "--audio-language=en,eng", "--no-spu", target], close_fds=True,
                                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
                        return {"ok": True, "english": True}
            except Exception:
                pass                                   # anything odd: just open it the normal way
        return self._open(target)

    def _lang_of(self, path):
        """Main spoken language of the movie / show a file belongs to, from its IMDb data ("" if unknown)."""
        f = os.path.normcase(os.path.abspath(path))
        best = None
        for items in self.store.cache["scans"].values():
            for it in items or []:
                ip = os.path.normcase(os.path.abspath(it["path"]))
                if (f == ip or f.startswith(ip.rstrip("\\/") + os.sep)) and (not best or len(ip) > len(best[0])):
                    best = (ip, it)
        if not best:
            return ""
        d = (self.lib.resolve(best[1]) or {}).get("data") or {}
        return (d.get("Language") or "").split(",")[0].strip()

    def reveal(self, a):
        p = a["path"]
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            return {"ok": True}
        return self._open(p if os.path.isdir(p) else os.path.dirname(p))

    def close_web(self, a):
        _close_side_browser()
        return {"ok": True}

    def web_nav(self, a):
        """The in-app browser's header buttons: back, forward, reload, or open the page in the normal browser."""
        w, do = App.browser, a.get("do")
        if w is None:
            return {"ok": False}
        try:
            if do == "external":
                webbrowser.open(w.get_current_url() or a.get("url") or "")
                _close_side_browser()
            elif do in ("back", "forward", "reload"):
                w.evaluate_js({"back": "history.back()", "forward": "history.forward()", "reload": "location.reload()"}[do])
        except Exception:
            pass
        return {"ok": True}

    def open_url(self, a):
        url = a["url"]
        if a.get("external") or App.window is None:
            webbrowser.open(url)
            return {"ok": True}
        try:
            _open_side_browser(url)
        except Exception as e:                       # no in-app window possible: fall back to the normal browser
            print("in-app browser failed:", e)
            webbrowser.open(url)
        return {"ok": True}

    def _open(self, p):
        try:
            if sys.platform.startswith("win"):
                os.startfile(p)  # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", p])
            else:
                subprocess.Popen(["xdg-open", p])
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------- auto-update (GitHub Releases)
def _ver(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4]) or (0,)


class Updater:
    """Checks GitHub for a newer release and swaps the running exe for it."""
    API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    ASSET = "MovieGuide.exe"
    EVERY = 6 * 3600

    def __init__(self):
        self.info = {"current": VERSION, "available": False, "frozen": FROZEN}
        self.lock = threading.Lock()
        self.busy = False
        self._cleanup()

    def _cleanup(self):
        """Remove what earlier updates left behind. The old exe can stay locked for a few seconds after a
        restart, so keep trying in the background for a while instead of giving up at once."""
        if not FROZEN:
            return
        exe = Path(sys.executable)
        started = time.time()

        def sweep():
            for _ in range(12):
                left = False
                junk = list(exe.parent.glob(exe.stem + "*.old")) + [exe.with_suffix(".new")]
                junk += list((DATA_DIR / "update").glob("*")) if (DATA_DIR / "update").exists() else []
                for f in junk:
                    try:
                        if f.exists() and not self.busy and f.stat().st_mtime < started:   # never a fresh download
                            try:
                                os.chmod(f, 0o666)
                            except OSError:
                                pass
                            f.unlink()
                    except OSError:
                        left = True
                if not left:
                    return
                time.sleep(3)
        threading.Thread(target=sweep, daemon=True).start()

    def start(self):
        def loop():
            time.sleep(3)
            while True:
                self.check()
                time.sleep(self.EVERY)
        threading.Thread(target=loop, daemon=True).start()

    def check(self):
        try:
            hdr = {"User-Agent": f"MovieGuide/{VERSION}", "Accept": "application/vnd.github+json"}
            req = urllib.request.Request(self.API, headers=hdr)
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    rel = json.loads(r.read().decode("utf-8"))
            except Exception as e:
                if not _is_cert_error(e):
                    raise
                rel = json.loads(_win_download(self.API, headers=hdr, timeout=20).decode("utf-8"))
            tag = rel.get("tag_name", "")
            asset = next((a for a in rel.get("assets", []) if a.get("name") == self.ASSET), None)
            info = {"current": VERSION, "latest": tag.lstrip("vV"), "notes": (rel.get("body") or "")[:2000],
                    "page": rel.get("html_url", f"https://github.com/{GITHUB_REPO}/releases"),
                    "url": asset and asset.get("browser_download_url"),
                    "size": asset and asset.get("size"), "frozen": FROZEN,
                    "available": _ver(tag) > _ver(VERSION) and bool(asset)}
        except Exception as e:
            info = dict(self.info, error=f"{type(e).__name__}: {e}")
        with self.lock:
            self.info = info
        return info

    def install(self):
        """Download the new exe and swap it in for the running one, then restart.
        Normal case: rename the running exe aside (Windows allows that) and move the new one in.
        If the app's folder is protected (e.g. Program Files), Windows asks for permission and a
        tiny helper does the swap as soon as Movie Guide has closed."""
        info = self.info
        if not info.get("available"):
            return {"error": "No update available."}
        if not FROZEN:
            webbrowser.open(info["page"])
            return {"ok": True, "opened": True}
        if self.busy:
            return {"error": "Already updating."}
        self.busy = True
        import shutil
        exe = Path(sys.executable)
        upd = DATA_DIR / "update"
        dl = upd / "MovieGuide.exe.download"
        try:
            upd.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(info["url"], headers={"User-Agent": f"MovieGuide/{VERSION}"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r, open(dl, "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
            except Exception as e:
                if not _is_cert_error(e):
                    raise
                _win_download(info["url"], dest=dl, headers={"User-Agent": f"MovieGuide/{VERSION}"}, timeout=600)
            if info.get("size") and dl.stat().st_size != info["size"]:
                raise IOError("the download was incomplete")
            with open(dl, "rb") as f:
                if f.read(2) != b"MZ":
                    raise IOError("the download isn't a program file")
        except Exception as e:
            self.busy = False
            return {"error": f"Update failed while downloading: {e}"}

        mode = "direct"
        try:
            old = exe.with_suffix(".old")
            if old.exists():
                try:
                    os.chmod(old, 0o666)
                    old.unlink()
                except OSError:                      # still locked from last time: just use another name
                    old = exe.parent / f"{exe.stem}.{int(time.time())}.old"
            exe.rename(old)                          # a running exe can be renamed, just not overwritten
            try:
                shutil.move(str(dl), str(exe))
            except Exception:
                old.rename(exe)                      # put the working one back
                raise
        except OSError as e:
            if os.name != "nt":
                self.busy = False
                return {"error": f"Update failed: {e}"}
            r = self._elevated_swap(exe, dl, upd)
            if r is not True:
                self.busy = False
                return {"error": r}
            mode = "elevated"

        def relaunch():
            time.sleep(0.5)
            if mode == "direct":
                env = {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}
                env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
                subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, close_fds=True,
                                 creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            try:
                App.store_ref.dirty = True
                App.store_ref.flush()
            except Exception:
                pass
            os._exit(0)
        threading.Thread(target=relaunch, daemon=True).start()
        return {"ok": True, "restarting": True}

    def _elevated_swap(self, exe, dl, upd):
        """The app's folder needs admin rights: ask Windows (UAC), then swap the files once we've exited."""
        import ctypes
        pids = sorted({os.getpid(), os.getppid()})           # the exe runs as two processes (launcher + app)
        waits = "\r\n".join(f'tasklist /FI "PID eq {p}" 2>nul | find " {p} " >nul && (ping -n 2 127.0.0.1 >nul & goto wait)'
                             for p in pids)
        script = upd / "apply_update.cmd"
        with open(script, "w", encoding="utf-8", newline="") as fh:
            fh.write(
            "@echo off\r\nchcp 65001 >nul\r\nset /a N=0\r\n:wait\r\nset /a N+=1\r\nif %N% gtr 60 goto go\r\n" + waits + "\r\n"
            ":go\r\n"
            f'move /y "{dl}" "{exe}" >nul || (ping -n 3 127.0.0.1 >nul & move /y "{dl}" "{exe}" >nul)\r\n'
            f'explorer.exe "{exe}"\r\n')                    # start it as you again, not as admin
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/c ""{script}""', None, 0)
        if rc <= 32:
            return ("Update needs permission to change files in " + str(exe.parent) +
                    ". Click Yes on the Windows prompt, or move MovieGuide.exe to a normal folder (like Documents) and try again.")
        return True


UPDATER = Updater()


def _update_check(self, a=None):
    return UPDATER.check() if (a or {}).get("now") else UPDATER.info


def _update_install(self, a=None):
    return UPDATER.install()


App.update_check = _update_check
App.update_install = _update_install
App.store_ref = None


# ---------------------------------------------------------------- display size (same proportions on any screen)
def _get_zoom(self, a=None):
    return {"zoom": getattr(App, "_zoom", 1.0), "scale": self.store.config.get("uiScale", "auto"),
            "native": App.window is not None}


def _set_zoom(self, a):
    """Real browser zoom on the WebView2 control, so every part of the page scales together."""
    a = a or {}
    if "scale" in a:                                   # the user's choice: "auto" or a fixed factor
        sc = a["scale"]
        self.store.config["uiScale"] = sc if sc == "auto" else max(0.5, min(3.0, float(sc)))
        self.store.touch()
    if "zoom" not in a:
        return _get_zoom(self)
    z = max(0.5, min(3.0, float(a["zoom"])))
    form = getattr(App.window, "native", None) if App.window is not None else None
    view = getattr(form, "webview", None)
    if view is None:
        return {"ok": False, "zoom": getattr(App, "_zoom", 1.0)}
    try:
        from System import Action

        def apply():
            view.ZoomFactor = z
        if form.InvokeRequired:
            form.Invoke(Action(apply))
        else:
            apply()
        App._zoom = z
        return {"ok": True, "zoom": z}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "zoom": getattr(App, "_zoom", 1.0)}


App.get_zoom = _get_zoom
App.set_zoom = _set_zoom
App._zoom = 1.0


# ---------------------------------------------------------------- your own cover art
def _covers(self):
    """Which titles have a custom cover, plus a revision number per title so the app reloads the picture."""
    rev = self.store.config.setdefault("coverRev", {})
    have = {}
    try:
        for f in CUSTOM_POSTER_DIR.iterdir():
            if f.suffix.lower() in COVER_EXTS and re.match(r"^tt\d+$", f.stem):
                have[f.stem] = rev.get(f.stem) or int(f.stat().st_mtime)
    except OSError:
        pass
    return {"covers": have, "coverRev": rev}


def _image_kind(b):
    if b[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return ".webp"
    return None


def _set_cover(self, a):
    iid = (a.get("imdbID") or "").strip()
    if not re.match(r"^tt\d{5,}$", iid):
        return {"error": "This title isn't matched to IMDb yet. Use Fix match first."}
    data = None
    try:
        if a.get("browse"):
            if App.window is None:
                return {"error": "File picker only works in the app window."}
            import webview
            kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
            res = App.window.create_file_dialog(kind, file_types=("Image files (*.jpg;*.jpeg;*.png;*.webp)", "All files (*.*)"))
            if not res:
                return {"cancelled": True}
            data = Path(res[0] if isinstance(res, (list, tuple)) else res).read_bytes()
        elif a.get("data"):
            import base64
            data = base64.b64decode(a["data"].split(",", 1)[-1])
        elif a.get("url"):
            url = a["url"].strip()
            if not re.match(r"^https?://", url, re.I):
                return {"error": "That doesn't look like a web link (it should start with http)."}
            req = urllib.request.Request(url, headers=BROWSER)
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read(30 * 2 ** 20 + 1)
        else:
            return {"error": "No picture given."}
    except Exception as e:
        return {"error": f"Couldn't get that picture: {e}"}
    if not data or len(data) > 30 * 2 ** 20:
        return {"error": "That picture is empty or too big (30 MB max)."}
    ext = _image_kind(data)
    if not ext:
        return {"error": "That isn't a JPG, PNG or WebP picture. (For a web link, use the image's own address: right-click the picture, Copy image address.)"}
    try:
        CUSTOM_POSTER_DIR.mkdir(parents=True, exist_ok=True)
        for e in COVER_EXTS:
            old = CUSTOM_POSTER_DIR / f"{iid}{e}"
            if old.exists():
                old.unlink()
        (CUSTOM_POSTER_DIR / f"{iid}{ext}").write_bytes(data)
    except OSError as e:
        return {"error": f"Couldn't save it in {CUSTOM_POSTER_DIR}: {e}"}
    self.store.config.setdefault("coverRev", {})[iid] = int(time.time() * 1000)
    self.store.touch()
    return dict(ok=True, imdbID=iid, **_covers(self))


def _clear_cover(self, a):
    iid = (a.get("imdbID") or "").strip()
    if not re.match(r"^tt\d{5,}$", iid):
        return {"error": "Unknown title."}
    try:
        for e in COVER_EXTS:
            f = CUSTOM_POSTER_DIR / f"{iid}{e}"
            if f.exists():
                f.unlink()
    except OSError as e:
        return {"error": f"Couldn't remove it: {e}"}
    self.store.config.setdefault("coverRev", {})[iid] = int(time.time() * 1000)
    self.store.touch()
    return dict(ok=True, imdbID=iid, **_covers(self))


App._covers = _covers
App.set_cover = _set_cover
App.clear_cover = _clear_cover


# ---------------------------------------------------------------- your own titles
def _set_title(self, a):
    """Rename a title in the app only (files on disk are never touched). Empty name = back to the original."""
    key = (a.get("key") or "").strip()
    if not key:
        return {"error": "Unknown title."}
    name = re.sub(r"\s+", " ", (a.get("title") or "")).strip()[:200]
    titles = self.store.config.setdefault("titles", {})
    if name and name != (a.get("original") or "").strip():
        titles[key] = name
    else:
        titles.pop(key, None)
    self.store.touch()
    return {"ok": True, "titles": titles}


App.set_title = _set_title


# ---------------------------------------------------------------- full screen
def _is_fs():
    return bool(getattr(App, "_fs", False))


def _fullscreen(self, a=None):
    """{"toggle": true} switches full screen on/off now; {"startup": bool} sets whether the app opens in full screen."""
    a = a or {}
    if "startup" in a:
        self.store.config["fullscreen"] = bool(a["startup"])
        self.store.touch()
    if a.get("toggle") and App.window is not None:
        try:
            _fs_set(not _is_fs())
            time.sleep(0.15)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
    return {"on": _is_fs(), "startup": self.store.config.get("fullscreen", True), "native": App.window is not None}


App.fullscreen = _fullscreen


# ---------------------------------------------------------------- full screen that leaves the taskbar showing
# Full screen = no title bar or frame, filling the screen *except the taskbar*, so the taskbar stays visible and
# usable. (With an auto-hiding taskbar it's 1 px short of the bottom, which lets the taskbar still pop up.)
def _form():
    return getattr(App.window, "native", None) if App.window is not None else None


def _hwnd():
    f = _form()
    try:
        return int(f.Handle.ToInt64()) if f is not None else 0
    except Exception:
        return 0


def _on_ui(fn):
    """Run fn on the window's own (WinForms) thread."""
    f = _form()
    if f is None:
        return
    from System import Action
    f.Invoke(Action(fn))


_U32 = None


def _u32():
    global _U32
    if _U32 is None:
        import ctypes
        _U32 = ctypes.WinDLL("user32")             # our own copy: argument types set here don't touch pywebview's calls
    return _U32


def _wrect(hwnd):
    import ctypes
    from ctypes import wintypes
    r = wintypes.RECT()
    _u32().GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


def _cursor():
    import ctypes
    from ctypes import wintypes
    pt = wintypes.POINT()
    _u32().GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _workarea(hwnd, whole=False):
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    u = _u32()
    mon = u.MonitorFromWindow(wintypes.HWND(hwnd), 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    u.GetMonitorInfoW(wintypes.HANDLE(mon), ctypes.byref(mi))
    r = mi.rcMonitor if whole else mi.rcWork
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


def _setpos(hwnd, x, y, w, h):
    from ctypes import wintypes
    _u32().SetWindowPos(wintypes.HWND(hwnd), None, int(x), int(y), int(w), int(h), 0x0014)   # no z-order change, no activate


def _dwm(hwnd, attr, val):
    try:
        import ctypes
        v = ctypes.c_int(val)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
    except Exception:
        pass


def _fs_rect(hwnd):
    wa, full = _workarea(hwnd), _workarea(hwnd, whole=True)
    if wa == full:                                       # taskbar set to auto-hide: leave it a pixel to pop up on
        wa[3] -= 1
    return wa


def _fs_set(on):
    """Go into / out of full screen (taskbar kept)."""
    if App.window is None or os.name != "nt" or bool(on) == _is_fs():
        return
    import System.Windows.Forms as WinForms
    f, hwnd = _form(), _hwnd()
    if on:
        App._fs_prev = (f.WindowState == WinForms.FormWindowState.Maximized, _wrect(hwnd))

        def go():
            f.WindowState = WinForms.FormWindowState.Normal
            f.FormBorderStyle = getattr(WinForms.FormBorderStyle, "None")
        _on_ui(go)
        _dwm(hwnd, 33, 1)                                # square corners
        _dwm(hwnd, 34, -2)                               # no border line (DWMWA_COLOR_NONE)
        App._fs = True
        _setpos(hwnd, *_fs_rect(hwnd))
    else:
        was_max, rect = getattr(App, "_fs_prev", (True, None))

        def go():
            f.FormBorderStyle = WinForms.FormBorderStyle.Sizable
        _on_ui(go)
        _dwm(hwnd, 33, 0)
        _dwm(hwnd, 34, -1)                               # default border colour
        App._fs = False
        if rect:
            _setpos(hwnd, *rect)
        if was_max:
            _on_ui(lambda: setattr(f, "WindowState", WinForms.FormWindowState.Maximized))


def _fs_watch():
    """Keep full screen fitted to the screen if the taskbar or the display changes (moved, resized, other monitor)."""
    while App.window is not None:
        time.sleep(2)
        try:
            if _is_fs():
                hwnd = _hwnd()
                from ctypes import wintypes
                if _u32().IsIconic(wintypes.HWND(hwnd)):                     # minimized: leave it be until you bring it back
                    continue
                want = _fs_rect(hwnd)
                if _wrect(hwnd) != want:
                    _setpos(hwnd, *want)
        except Exception:
            pass


# ---------------------------------------------------------------- last watched episode per show
def _set_last(self, a):
    """Remember the episode you last played for a show, so it can be highlighted. {"show": folder, "path": file}"""
    show, path = a.get("show"), a.get("path")
    if not (isinstance(show, str) and show and isinstance(path, str) and path):
        return {"error": "No episode given."}
    lw = self.store.config.setdefault("lastWatched", {})
    lw[show] = {"path": path, "t": int(time.time())}
    self.store.touch()
    return {"ok": True, "lastWatched": lw}


App.set_last = _set_last


# ---------------------------------------------------------------- VLC for English-language titles
def _find_vlc():
    """Path to vlc.exe, or None."""
    import shutil
    if os.name != "nt":
        return shutil.which("vlc")
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for key in (r"SOFTWARE\VideoLAN\VLC", r"SOFTWARE\WOW6432Node\VideoLAN\VLC"):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        for name in (None, "InstallDir"):
                            try:
                                v = winreg.QueryValueEx(k, name)[0]
                            except OSError:
                                continue
                            p = Path(v) if str(v).lower().endswith(".exe") else Path(v) / "vlc.exe"
                            if p.exists():
                                return str(p)
                except OSError:
                    pass
    except ImportError:
        pass
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "VideoLAN" / "VLC" / "vlc.exe"
            if p.exists():
                return str(p)
    return shutil.which("vlc")


def _play_prefs(self, a=None):
    """{"englishVLC": bool} turns the English-in-VLC rule on/off."""
    a = a or {}
    if "englishVLC" in a:
        self.store.config["englishVLC"] = bool(a["englishVLC"])
        self.store.touch()
    return {"englishVLC": self.store.config.get("englishVLC", True), "vlc": _find_vlc()}


App.play_prefs = _play_prefs


# ---------------------------------------------------------------- close the app (the X shown in full screen)
def _quit(self, a=None):
    try:
        self.store.dirty = True
        self.store.flush()
    except Exception:
        pass

    def bye():
        time.sleep(0.15)
        try:
            if App.window is not None:
                App.window.destroy()
        except Exception:
            pass
        time.sleep(2)
        os._exit(0)                      # in case anything is still holding the process open
    threading.Thread(target=bye, daemon=True).start()
    return {"ok": True}


App.quit = _quit


def _minimize(self, a=None):
    """The - button next to the X (full screen has no title bar)."""
    try:
        h = _hwnd()
        if h:
            from ctypes import wintypes
            _u32().ShowWindow(wintypes.HWND(h), 6)            # SW_MINIMIZE
        elif App.window is not None:
            App.window.minimize()
    except Exception as e:
        return {"error": str(e)}
    return {"ok": True}


App.minimize = _minimize


# ---------------------------------------------------------------- delete movies / shows from disk
def _norm(p):
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/")


def _is_network(p):
    """Network shares (\\\\server\\share or a mapped drive) have no Recycle Bin: deleting there is permanent."""
    if p.startswith("\\\\") or p.startswith("//"):
        return True
    if os.name == "nt":
        try:
            import ctypes
            drive = os.path.splitdrive(os.path.abspath(p))[0] + "\\"
            return ctypes.windll.kernel32.GetDriveTypeW(drive) == 4          # DRIVE_REMOTE
        except Exception:
            return False
    return False


def _to_recycle_bin(p):
    """Move a file or folder to the Recycle Bin (Windows). Returns True if it went there."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(p) + "\0\0", None,
                         FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


def _size_of(p):
    total, n = 0, 0
    try:
        if os.path.isfile(p):
            return os.path.getsize(p), 1
        for root, _, files in os.walk(p):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f)); n += 1
                except OSError:
                    pass
    except OSError:
        pass
    return total, n


def _check_delete(self, paths):
    """Only things inside one of your library folders - never a library folder itself, and never a
    folder that also holds another title you're keeping."""
    roots = [_norm(f["path"]) for f in self.folders()]
    want = {_norm(p) for p in paths}
    every = [_norm(it["path"]) for items in self.store.cache["scans"].values() for it in items or []]
    out = []
    for p in paths:
        n = _norm(p)
        if not os.path.exists(p):
            return None, f"Not found: {p}"
        if n in roots or not any(n.startswith(r + os.sep) for r in roots) or n not in every:
            return None, f"Won't delete {p} - it isn't a title inside one of your library folders."
        if os.path.isdir(p) and any(o != n and o.startswith(n + os.sep) and o not in want for o in every):
            return None, f"Won't delete {p} - that folder also holds other movies or shows."
        out.append(p)
        for m in self._members_of(p):                   # a show's loose episodes elsewhere in the folder
            if os.path.exists(m) and any(_norm(m).startswith(r + os.sep) for r in roots) and m not in out:
                out.append(m)
    return out, None


def _delete_info(self, a):
    """What a delete would do, for the confirmation box."""
    paths, err = _check_delete(self, [p for p in (a.get("paths") or []) if isinstance(p, str)])
    if err:
        return {"error": err}
    items = []
    for p in paths:
        size, n = _size_of(p)
        items.append({"path": p, "folder": os.path.isdir(p), "size": size, "files": n, "permanent": _is_network(p) or os.name != "nt"})
    return {"items": items}


def _force_delete(p):
    """Delete a file or folder for good. Windows refuses to delete anything marked read-only
    ("Access is denied"), so that mark is cleared and the delete tried once more."""
    def again(func, path, exc):
        if isinstance(exc, FileNotFoundError):
            return                                        # already gone
        if not isinstance(exc, PermissionError) or func not in (os.unlink, os.remove, os.rmdir):
            raise exc
        try:
            os.chmod(path, 0o777 if func is os.rmdir else 0o666)
        except OSError:
            raise exc
        func(path)

    if os.path.isdir(p):
        if sys.version_info >= (3, 12):
            shutil.rmtree(p, onexc=again)
        else:
            shutil.rmtree(p, onerror=lambda func, path, info: again(func, path, info[1]))
    else:
        try:
            os.remove(p)
        except OSError as e:
            again(os.remove, p, e)


def _why_not_deleted(p, e):
    """A delete error in plain words, saying what to fix."""
    code = getattr(e, "winerror", None)
    if code in (32, 33):
        return "a file in it is open in another program (maybe playing somewhere). Close it and try again."
    if not isinstance(e, PermissionError):
        return str(e)
    where = p.replace("/", "\\").lstrip("\\").split("\\")[0] if p.startswith(("\\\\", "//")) else ""
    parent = os.path.dirname(p.rstrip("\\/"))
    probe = os.path.join(parent, f".movieguide-test-{secrets.token_hex(4)}")
    try:                                                  # can this PC change anything there at all?
        with open(probe, "x"):
            pass
    except OSError:
        if where:
            return (f"{where} only lets this PC read that shared folder, not change it. On {where}, give your account "
                    f"Change access in the folder's Sharing permissions and Modify in its Security tab.")
        return "your Windows account isn't allowed to change that folder."
    try:
        os.remove(probe)
    except OSError:
        return (f"{where or 'Windows'} lets this PC add files there but not delete them. Give your account Modify "
                f"in the folder's Security tab" + (f" on {where}." if where else "."))
    return (f"{where or 'Windows'} won't let your account delete {os.path.basename(e.filename or p)}. Give your account "
            f"Modify on that folder in its Security tab" + (f" on {where}." if where else "."))


def _delete_paths(self, a):
    paths, err = _check_delete(self, [p for p in (a.get("paths") or []) if isinstance(p, str)])
    if err:
        return {"error": err}
    done, binned, fails = [], [], []
    for p in paths:
        try:
            if not _is_network(p) and _to_recycle_bin(p):
                binned.append(p)
            else:
                _force_delete(p)
            if os.path.exists(p):
                raise OSError("it's still there (maybe open in another program)")
            done.append(p)
        except Exception as e:
            fails.append(f"{os.path.basename(p)}: {_why_not_deleted(p, e)}")
    gone = {_norm(p) for p in done}
    with self.lib.lock:
        for k, items in list(self.store.cache["scans"].items()):
            self.store.cache["scans"][k] = [it for it in items or []
                                            if not any(_norm(it["path"]) == g or _norm(it["path"]).startswith(g + os.sep) for g in gone)]
    self.store.touch()
    res = {"ok": not fails, "deleted": done, "recycled": binned}
    if fails:
        res["error"] = "Couldn't delete " + "; ".join(fails)
    return res


App.delete_info = _delete_info
App.delete_paths = _delete_paths


# ---------------------------------------------------------------- preview a folder before adding it
def _preview_folder(self, a):
    """Scan a folder without adding it: what would go in as movies / shows, and what would be left out."""
    a = a or {}
    path, err = self._resolve_path(a)
    if err:
        return {"error": err}
    if not path:
        return {"cancelled": True}
    known = {f["path"]: f for f in self.folders()}
    kind = a.get("kind") if a.get("kind") in ("auto", "tv", "mixed") else \
        (known[path]["kind"] if path in known else default_kind(os.path.basename(path.rstrip("\\/"))))
    skipped = []
    try:
        items = scan_folder(path, kind, skipped)
    except OSError as e:
        return {"error": f"Couldn't read {path}: {e}"}
    switched = False
    if kind == "auto" and not a.get("kind") and path not in known:
        # movies and shows side by side, or games in there: treat it as a mixed downloads folder
        types = {it["type"] for it in items}
        if len(types) > 1 or any("game" in s_.get("reason", "") for s_ in skipped):
            kind, skipped, switched = "mixed", [], True
            items = scan_folder(path, kind, skipped)
    out = [{"id": it["id"], "name": it["name"], "path": it["path"], "title": it["title"], "year": it.get("year"),
            "type": it["type"], "eps": it.get("eps") or 0, "size": it.get("size") or 0,
            "parts": 1 + len(it.get("members") or [])} for it in items]
    return {"path": path, "kind": kind, "items": out, "skipped": skipped, "existing": path in known, "switched": switched,
            "excluded": (self.store.config.get("excluded") or {}).get(path) or []}


def _preview_match(self, a):
    """Look titles up on IMDb for the preview (a few at a time). Results are cached, so adding is quicker."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [x for x in (a or {}).get("items") or [] if isinstance(x, dict) and x.get("id") and x.get("title")][:16]

    def one(x):
        try:
            d = self.store.match(x["title"], x.get("year"), "series" if x.get("type") == "series" else "movie")
        except Exception:
            d = None
        if not d:
            return x["id"], None
        return x["id"], {k: d.get(k) for k in ("imdbID", "Title", "Year", "Type", "totalSeasons", "posterUrl", "imdb", "Genre")}
    with ThreadPoolExecutor(max_workers=6) as ex:
        return {"matches": dict(ex.map(one, todo))}


def _set_excluded(self, a):
    """Change which titles of an already-added folder are left out (from the Review preview)."""
    path = (a or {}).get("path")
    if not path or path not in {f["path"] for f in self.folders()}:
        return {"error": "That folder isn't in your library."}
    self.store.config.setdefault("excluded", {})[path] = sorted(set(a.get("exclude") or []))
    rv = self.store.config.setdefault("reviewed", [])
    if path not in rv:
        rv.append(path)
    self.store.touch()
    return {"ok": True}


App.preview_folder = _preview_folder
App.preview_match = _preview_match
App.set_excluded = _set_excluded


# ---------------------------------------------------------------- look & feel preferences
def _ui_prefs(self, a=None):
    """{"motion": bool} turns the animations on / off; {"view": "posters" | "list"} posters or just names."""
    a = a or {}
    if "motion" in a:
        self.store.config["motion"] = bool(a["motion"])
        self.store.touch()
    if a.get("view") in ("posters", "list"):
        self.store.config["gridView"] = a["view"]
        self.store.touch()
    if "smoothScroll" in a:
        self.store.config["smoothScroll"] = bool(a["smoothScroll"])
        self.store.touch()
    if isinstance(a.get("listScale"), (int, float)):
        self.store.config["listScale"] = max(0.6, min(2.0, float(a["listScale"])))
        self.store.touch()
    return {"motion": self.store.config.get("motion", True), "view": self.store.config.get("gridView", "posters"),
            "listScale": self.store.config.get("listScale", 1.0),
            "smoothScroll": self.store.config.get("smoothScroll", False)}


App.ui_prefs = _ui_prefs


# ---------------------------------------------------------------- trailers (played inside the app)
TRAILERS = {}                                          # imdbID -> (time, answer); IMDb's video links expire, so ~2 h


def _pick_video(encodings):
    """Best playable file from IMDb's list: MP4 first (plays everywhere), highest quality."""
    best, best_rank = None, -1
    for e in encodings or []:
        url = e.get("url") or ""
        if not url.startswith("http"):
            continue
        mime = str(e.get("mimeType") or e.get("videoMimeType") or "").lower()
        label = ((e.get("displayName") or {}).get("value") if isinstance(e.get("displayName"), dict) else None) \
            or e.get("definition") or e.get("videoDefinition") or ""
        hls = "mpegurl" in mime or "m3u8" in mime or ".m3u8" in url.split("?")[0]
        mp4 = "mp4" in mime or url.split("?")[0].lower().endswith(".mp4")
        m = re.search(r"(\d{3,4})", str(label))
        q = int(m.group(1)) if m else (240 if "SD" in str(label).upper() else 0)
        rank = (2 if mp4 else 1 if hls else 0) * 10000 + q
        if rank > best_rank:
            best, best_rank = {"url": url, "hls": hls and not mp4,
                               "quality": re.sub(r"(?i)^def_", "", str(label)) or None}, rank
    return best


def _legacy_encodings(vid):
    """The endpoint IMDb's own video pages use (same as yt-dlp's IMDb support)."""
    import base64
    key = base64.b64encode(json.dumps({"type": "VIDEO_PLAYER", "subType": "FORCE_LEGACY", "id": vid}).encode()).decode()
    raw = http_get("https://www.imdb.com/ve/data/VIDEO_PLAYBACK_DATA?key=" + urllib.parse.quote(key), BROWSER)
    data = json.loads(raw) if raw else None
    return (data[0] or {}).get("videoLegacyEncodings") or [] if isinstance(data, list) and data else []


def _video_page_encodings(vid):
    """Last resort: the playback list embedded in the video's own page."""
    html = http_get(f"https://www.imdb.com/video/{vid}/", BROWSER) or ""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return []
    try:
        v = json.loads(m.group(1))["props"]["pageProps"]["videoPlaybackData"]["video"]
    except Exception:
        return []
    return v.get("playbackURLs") or []


def _find_trailer(iid):
    vid = name = thumb = None
    encodings = []
    full = ("query T($id: ID!) { title(id: $id) { latestTrailer { id name { value } thumbnail { url } "
            "playbackURLs { url mimeType displayName { value } } } } }")
    light = "query T($id: ID!) { title(id: $id) { latestTrailer { id name { value } thumbnail { url } } } }"
    reached = False
    for q in (full, light):                             # if IMDb renamed a playback field, still get the trailer's id
        try:
            r = gql(q, {"id": iid})
            reached = True
        except Exception:
            continue
        t = (((r or {}).get("data") or {}).get("title") or {}).get("latestTrailer")
        if t:
            vid = t.get("id")
            name = (t.get("name") or {}).get("value")
            thumb = (t.get("thumbnail") or {}).get("url")
            encodings = t.get("playbackURLs") or []
            break
        if r and r.get("data") and not r.get("errors"):
            break                                        # IMDb answered: this title has no trailer
    if not vid:
        if not reached:
            raise ConnectionError("no answer")
        return None
    pick = _pick_video(encodings)
    for more in (_legacy_encodings, _video_page_encodings):
        if pick and not pick["hls"]:
            break
        try:
            alt = _pick_video(more(vid))
        except Exception:
            alt = None
        if alt and (not pick or (pick["hls"] and not alt["hls"])):
            pick = alt
    if not pick:
        return None
    return dict(pick, id=vid, name=name, thumb=thumb)


def _trailer(self, a):
    iid = (a or {}).get("imdbID") or ""
    if not re.match(r"^tt\d{5,}$", iid):
        return {"error": "This title isn't matched to IMDb, so there's no trailer to find. Use Fix match first."}
    hit = TRAILERS.get(iid)
    if hit and time.time() - hit[0] < 7200 and not a.get("refresh"):
        return hit[1]
    try:
        t = _find_trailer(iid)
    except Exception as e:
        return {"error": f"Couldn't reach IMDb: {e}"}
    res = dict(ok=True, **t) if t else {"error": "IMDb doesn't have a trailer for this title."}
    TRAILERS[iid] = (time.time(), res)
    return res


App.trailer = _trailer


# ---------------------------------------------------------------- phone remote (Movie Guide Remote app for Android)
# The phone talks to a second, separate little web server that listens on your home Wi-Fi and only answers
# /remote/... requests (the main one stays on this PC only). A phone has to be paired first with a code shown
# on the TV; after that it sends its token with every request. Phones find the PC with a UDP "who's there?".
import secrets
import shutil
import socket
import base64

REMOTE_PORT, REMOTE_UDP, VLC_HTTP_PORT = 47800, 47801, 47802
REMOTE_SHELL_REV = 0                       # when the Android app itself last changed - set by the GitHub build
if not REMOTE_SHELL_REV and not FROZEN:      # run from the folder (Movie Guide.bat): ask git, like the build does
    try:
        REMOTE_SHELL_REV = int(subprocess.run(["git", "-C", str(HERE), "log", "-1", "--format=%ct", "--", "android/", ":(exclude)android/assets/connect.html"],
                                              capture_output=True, text=True, timeout=4,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip() or 0)
    except Exception:
        REMOTE_SHELL_REV = 0
REMOTE_UI_FILE = BUNDLE / "remote_ui.html"
# the phone app's connect screen: the phone saves this copy, so it updates without reinstalling the app
LOOKS_DIR = next((d for d in (BUNDLE / "looks", HERE / "looks") if d.is_dir()), None)   # artwork for the phone's looks
HOME_FILE = next((f for f in (BUNDLE / "connect.html", HERE / "android" / "assets" / "connect.html") if f.is_file()), None)
_UI_REV = [0, ""]
def _ui_rev():
    """A fingerprint of the phone's remote page: an open phone sees it change and loads the new page by itself."""
    try:
        m = REMOTE_UI_FILE.stat().st_mtime
        if m != _UI_REV[0]:
            _UI_REV[:] = [m, hashlib.md5(REMOTE_UI_FILE.read_bytes()).hexdigest()[:12]]
        return _UI_REV[1]
    except Exception:
        return ""
def _home_rev():
    try:
        return hashlib.md5(HOME_FILE.read_bytes()).hexdigest()[:12] if HOME_FILE else ""
    except Exception:
        return ""
APK_URL = f"https://github.com/{GITHUB_REPO}/releases/latest/download/MovieGuideRemote.apk"
VLC_PW = secrets.token_hex(8)              # password for VLC's own remote-control page (replaced by the saved one at start)


class Relay:
    """Hands phone commands to the TV screen and gets its answers back.
    In the app window they go straight into the page (evaluate_js) - instant, and never stuck in line behind
    the page's own poster downloads. In a plain browser (testing) the page long-polls /api/remote_events."""
    def __init__(self):
        self.cv = threading.Condition()
        self.q, self.seq, self.replies = [], 0, {}
        self.waiting, self.last_poll = 0, 0.0
        self.js_lock = threading.Lock()
        self.outbox = None

    @staticmethod
    def native():
        return App.window is not None

    def _js(self, script):
        with self.js_lock:
            return App.window.evaluate_js(script)

    def _sender(self):
        while True:
            ev = self.outbox.get()
            try:
                self._js("window.__mgRemote && window.__mgRemote(%s)" % json.dumps(ev))
            except Exception:
                pass

    def push(self, ev):
        if self.native():
            if self.outbox is None:
                import queue
                self.outbox = queue.Queue()
                threading.Thread(target=self._sender, daemon=True).start()
            self.outbox.put(ev)                       # one at a time, in order
            return
        with self.cv:
            self.seq += 1
            self.q.append((self.seq, ev))
            del self.q[:-100]
            self.cv.notify_all()

    def wait(self, since, timeout=20):
        if self.native():
            return {"native": True, "seq": 0, "events": []}      # the page stops polling
        with self.cv:
            self.last_poll = time.time()
            if since is None or since < 0 or since > self.seq:       # a fresh screen: start from now
                return {"seq": self.seq, "events": []}
            self.waiting += 1
            try:
                self.cv.wait_for(lambda: self.seq > since, timeout)
            finally:
                self.waiting -= 1
                self.last_poll = time.time()
            return {"seq": self.seq, "events": [e for s, e in self.q if s > since]}

    def tv_on(self):
        return self.native() or self.waiting > 0 or time.time() - self.last_poll < 25

    def ask(self, ev, timeout=8):
        if self.native() and ev.get("type") == "export":
            r = self._js("window.__mgExport ? JSON.stringify(window.__mgExport()) : null")
            return json.loads(r) if isinstance(r, str) else r
        rid = secrets.token_hex(6)
        self.push(dict(ev, rid=rid))
        with self.cv:
            self.cv.wait_for(lambda: rid in self.replies, timeout)
            return self.replies.pop(rid, None)

    def reply(self, rid, data):
        with self.cv:
            self.replies[rid] = data
            self.cv.notify_all()


RELAY = Relay()


def _local_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))                    # no packet is sent - just picks the Wi-Fi/LAN address
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.append(ip)
    except OSError:
        pass
    return ips


# ---- smaller video for mobile data: ffmpeg re-encodes on the fly (installed automatically if missing) -------------------
SMALL_Q = {   # height, video bitrate, buffer, audio bitrate
    "1080": (1080, "5M", "10M", "160k"),
    "720": (720, "2500k", "5M", "128k"),
    "480": (480, "1000k", "2M", "96k"),
}
FFMPEG_ZIP = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
FFMPEG_DIR = DATA_DIR / "ffmpeg"
_TRANSCODES = {}
_FFGET = {"state": "idle"}
_FF_LOCK = threading.Lock()
_PROBES = {}


def _ffmpeg():
    """ffmpeg.exe: the one Movie Guide downloaded, or one already on this PC."""
    if getattr(_ffmpeg, "hit", None) and os.path.isfile(_ffmpeg.hit):
        return _ffmpeg.hit
    names = ["ffmpeg.exe", "ffmpeg"]
    cands = [FFMPEG_DIR / n for n in names] + [Path(p) for p in (shutil.which("ffmpeg"),) if p]
    cands += [Path(r"C:\ffmpeg\bin\ffmpeg.exe"), Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ffmpeg" / "bin" / "ffmpeg.exe"]
    for c in cands:
        if c and c.is_file():
            _ffmpeg.hit = str(c)
            return _ffmpeg.hit
    return None


def _encoder(ff, hevc=False):
    """The graphics card's video encoder when there is one (fast, PC stays quiet), otherwise the CPU.
    HEVC (H.265) looks noticeably better than H.264 at the same data rate - used when the phone can play it."""
    cache = _encoder.__dict__.setdefault("picks", {})
    if hevc in cache:
        return cache[hevc]
    want = "hevc_nvenc" if hevc else "h264_nvenc"
    pick = None if hevc else "libx264"
    try:
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.2",
                            "-c:v", want, "-f", "null", "-"], capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0:
            pick = want
    except Exception:
        pass
    cache[hevc] = pick
    return pick


def _has_filter(ff, name):
    got = _has_filter.__dict__.setdefault("got", {})
    if name not in got:
        try:
            r = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            got[name] = bool(re.search(rf"\s{re.escape(name)}\s", r.stdout or ""))
        except Exception:
            got[name] = False
    return got[name]


def _probe(path):
    """How long the video is and which sound track to use (English first)."""
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return {}
    if key in _PROBES:
        return _PROBES[key]
    out = {"dur": 0, "audio": None, "acodec": "", "vcodec": "", "naudio": 0}
    ff = _ffmpeg()
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            txt = r.stderr.decode("utf-8", "replace")
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
            if m:
                out["dur"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 2)
            auds = re.findall(r"Stream #0:(\d+)(?:\[\w+\])?(?:\((\w+)\))?: Audio: (\w+)", txt)
            if auds:
                eng = [a for a in auds if (a[1] or "").lower() in ("eng", "en")]
                pick = (eng or auds)[0]
                out["audio"], out["acodec"], out["naudio"] = int(pick[0]), pick[2].lower(), len(auds)
                out["afirst"] = auds[0][0] == pick[0]
            # every sound track, with its language, format, channels and title (e.g. "Commentary")
            tracks, subs, cur = [], [], None
            for ln in txt.splitlines():
                m = re.match(r"\s*Stream #0:(\d+)(?:\[\w+\])?(?:\((\w+)\))?: (\w+): (\w+)(.*)", ln)
                if m:
                    cur = None
                    if m.group(3) == "Audio":
                        rest = m.group(5)
                        cur = {"i": int(m.group(1)), "lang": (m.group(2) or "").lower(), "codec": m.group(4).lower(),
                               "ch": (re.search(r"Hz, ([^,]+)", rest) or [None, ""])[1].split("(")[0].strip(),
                               "default": "(default)" in rest, "title": ""}
                        tracks.append(cur)
                    elif m.group(3) == "Subtitle":
                        rest = m.group(5)
                        cur = {"i": int(m.group(1)), "lang": (m.group(2) or "").lower(), "codec": m.group(4).lower(),
                               "default": "(default)" in rest, "forced": "(forced)" in rest, "title": "", "sub": True}
                        subs.append(cur)
                    continue
                t = re.match(r"\s+title\s*:\s*(.+)", ln)
                if t and cur is not None and not cur["title"]:
                    cur["title"] = t.group(1).strip()[:60]
            for s in subs:
                s.pop("sub", None)
            out["tracks"] = tracks
            out["subs"] = subs
            mv = re.search(r"Stream #0:\d+(?:\[\w+\])?(?:\(\w+\))?: Video: (\w+)(.*)", txt)
            out["vcodec"] = mv.group(1).lower() if mv else ""
            out["hdr"] = bool(mv and re.search(r"smpte2084|arib-std-b67", mv.group(2)))
        except Exception:
            pass
    _PROBES[key] = out
    return out


# ---- subtitles for the phone's player
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text", "microdvd", "subviewer", "jacosub", "sami", "realtext"}
PIC_SUBS = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "dvbsub", "xsub"}
SIDE_EXT = (".srt", ".vtt", ".ass", ".ssa")
_SUBLANG = {"english": "eng", "en": "eng", "eng": "eng", "spanish": "spa", "es": "spa", "spa": "spa", "french": "fre", "fr": "fre",
            "fre": "fre", "fra": "fre", "german": "ger", "de": "ger", "ger": "ger", "deu": "ger", "italian": "ita", "it": "ita",
            "ita": "ita", "japanese": "jpn", "ja": "jpn", "jpn": "jpn", "portuguese": "por", "pt": "por", "por": "por",
            "dutch": "dut", "nl": "dut", "russian": "rus", "ru": "rus", "chinese": "chi", "zh": "chi", "korean": "kor", "ko": "kor"}


def _sidecar_subs(path):
    """Subtitle files that go with a video: Movie.srt, Movie.en.srt, Movie.English.forced.srt, and the
    Subs\\ folder many releases come with (Subs\\Movie\\2_English.srt or Subs\\English.srt)."""
    p = Path(path)
    stem = p.stem.lower()
    found = []
    try:
        for f in p.parent.iterdir():
            if f.suffix.lower() in SIDE_EXT and f.is_file() and f.stem.lower().startswith(stem):
                found.append((f, f.stem[len(stem):]))
        for d in [p.parent / n for n in ("Subs", "subs", "Subtitles", "subtitles")]:
            if not d.is_dir():
                continue
            for base in (d / p.stem, d):
                if base.is_dir():
                    for f in base.iterdir():
                        if f.suffix.lower() in SIDE_EXT and f.is_file():
                            found.append((f, f.stem))
                    if base != d:
                        break                                   # Subs\Movie\ found: Subs\ itself is for other episodes
            break
    except OSError:
        pass
    out, seen = [], set()
    for f, tag in found:
        if str(f).lower() in seen:
            continue
        seen.add(str(f).lower())
        words = [w for w in re.split(r"[\s._\-()\[\]]+", tag.lower()) if w]
        lang = next((_SUBLANG[w] for w in words if w in _SUBLANG), "")
        out.append({"file": str(f), "lang": lang, "forced": "forced" in words, "sdh": "sdh" in words or "cc" in words,
                    "title": "" if lang else " ".join(w for w in re.split(r"[._]+", tag) if w).strip()[:60],
                    "codec": f.suffix.lower()[1:]})
    return sorted(out, key=lambda s: (s["lang"] != "eng", s["forced"], s["file"].lower()))[:20]


def _sub_list(path, pr):
    """Every subtitle the phone can show: files next to the video ("x0"...) and the ones inside it ("s3"...)."""
    ff = _ffmpeg()
    subs = []
    for n, s in enumerate(_sidecar_subs(path)):
        if s["codec"] in ("ass", "ssa") and not ff:
            continue
        subs.append({"id": f"x{n}", "lang": s["lang"], "title": s["title"], "forced": s["forced"], "sdh": s["sdh"],
                     "kind": "text", "codec": s["codec"], "file": True})
    for s in pr.get("subs") or []:
        kind = "text" if s["codec"] in TEXT_SUBS else "pic" if s["codec"] in PIC_SUBS else ""
        if kind and ff:
            subs.append({"id": f"s{s['i']}", "i": s["i"], "lang": s["lang"], "title": s["title"], "forced": s["forced"],
                         "sdh": bool(re.search(r"sdh|hearing|\bcc\b", s["title"], re.I)), "kind": kind, "codec": s["codec"],
                         "default": s["default"]})
    return subs


def _srt_to_vtt(txt):
    txt = txt.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    txt = re.sub(r"(\d{1,2}:\d{2}:\d{2}),(\d{1,3})", r"\1.\2", txt)
    return "WEBVTT\n\n" + txt


def _read_text(f):
    raw = Path(f).read_bytes()[:8 << 20]
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _sub_vtt(path, sid, ss=0.0, dur=0.0):
    """One subtitle as WebVTT. Files next to the video come whole; ones inside the video come a stretch at a time
    (ss .. ss+dur, real times kept), so the PC never has to read a whole 20 GB file before the first line shows."""
    ff = _ffmpeg()
    if sid.startswith("x"):
        side = _sidecar_subs(path)
        try:
            s = side[int(sid[1:])]
        except (ValueError, IndexError):
            return None
        if s["codec"] == "srt":
            return _srt_to_vtt(_read_text(s["file"]))
        if s["codec"] == "vtt":
            return _read_text(s["file"])
        if not ff:
            return None
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", s["file"], "-f", "webvtt", "pipe:1"]
    else:
        if not ff:
            return None
        try:
            idx = int(sid[1:])
        except ValueError:
            return None
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin"]
        if ss > 0:
            cmd += ["-ss", f"{ss:.3f}"]
        cmd += ["-copyts", "-i", path]
        if dur > 0:
            cmd += ["-to", f"{ss + dur:.3f}"]
        cmd += ["-map", f"0:{idx}", "-c:s", "webvtt", "-f", "webvtt", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.decode("utf-8", "replace") if r.stdout else ("WEBVTT\n\n" if r.returncode == 0 else None)
    except Exception:
        return None


def _keyframe_before(ff, path, t):
    """Where a copy started at t really starts: the keyframe at or before t (seconds)."""
    if t <= 0:
        return 0
    try:
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-map", "0:v:0", "-c", "copy",
                            "-copyts", "-frames:v", "1", "-f", "framemd5", "-"], capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        tb = re.search(r"#tb 0: (\d+)/(\d+)", r.stdout)
        row = [ln for ln in r.stdout.splitlines() if ln and not ln.startswith("#")]
        if tb and row:
            pts = int(row[0].split(",")[2])
            return round(pts * int(tb.group(1)) / int(tb.group(2)), 3)
    except Exception:
        pass
    return t


def _ffmpeg_get(*, automatic=False):
    """Share one background installation across startup, streaming and manual retries."""
    with _FF_LOCK:
        if _ffmpeg():
            return {"ok": True, "ready": True}
        if _FFGET["state"] == "busy":
            return dict(_FFGET)
        if automatic and _FFGET.get("retry_at", 0) > time.monotonic():
            return dict(_FFGET)
        _FFGET.update(state="busy", got=0, size=0, error="", retry_at=0)

    def work():
        # The launcher and desktop can overlap. Never expose an unfinished executable.
        tmp = FFMPEG_DIR / f"download-{os.getpid()}.zip.part"
        staged = FFMPEG_DIR / f"install-{os.getpid()}.exe"
        try:
            FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(FFMPEG_ZIP, headers={"User-Agent": f"MovieGuide/{VERSION}"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                    _FFGET["size"] = int(r.headers.get("Content-Length") or 0)
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        _FFGET["got"] += len(chunk)
            except Exception as e:
                if not _is_cert_error(e):
                    raise
                _win_download(FFMPEG_ZIP, dest=tmp, timeout=1800)
            import zipfile
            with zipfile.ZipFile(tmp) as z:
                exe = next(n for n in z.namelist() if n.lower().endswith("/bin/ffmpeg.exe"))
                with z.open(exe) as src, open(staged, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            check = subprocess.run([str(staged), "-hide_banner", "-encoders"], capture_output=True,
                                   timeout=30, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if not re.search(rb"(?m)^\s*A\S*\s+aac\s", check.stdout):
                raise ValueError("FFmpeg does not support AAC audio")
            if not _ffmpeg():
                staged.replace(FFMPEG_DIR / "ffmpeg.exe")
            result = {"state": "done"}
        except Exception as e:
            result = {"state": "error", "error": str(e), "retry_at": time.monotonic() + 60}
        finally:
            for part in (tmp, staged):
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
        _FFGET.update(result)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "state": "busy"}


FW_RULE = "Movie Guide - phone away from home (Tailscale)"


def _tailscale_exe():
    for c in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe",
              Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tailscale" / "tailscale.exe"):
        if c.is_file():
            return str(c)
    return shutil.which("tailscale")


def _tailscale_ip():
    """This PC's Tailscale address (100.x.y.z), if Tailscale is installed and signed in."""
    hit = getattr(_tailscale_ip, "hit", None)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    ip = next((x for x in _local_ips() if re.match(r"^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.", x)), None)
    exe = _tailscale_exe()
    if not ip and exe:
        try:
            r = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=6,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            m = re.search(r"\b100\.\d+\.\d+\.\d+\b", r.stdout or "")
            ip = m.group(0) if m else None
        except Exception:
            pass
    _tailscale_ip.hit = (time.time(), ip)
    return ip


def _fw_rule_ok():
    if os.name != "nt":
        return True
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FW_RULE}"], capture_output=True,
                           timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


def _fw_rule_add():
    """Windows treats the Tailscale connection as a public network, where it blocks Movie Guide - so let the phone
    in through Tailscale only (its 100.64.0.0/10 addresses), on Movie Guide's ports. Asks for permission (UAC)."""
    if os.name != "nt":
        return {"ok": True}
    args = (f'advfirewall firewall add rule name="{FW_RULE}" dir=in action=allow protocol=TCP '
            f'localport={REMOTE_PORT},47803 remoteip=100.64.0.0/10 profile=any')
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", args, None, 0)
        if rc <= 32:
            return {"error": "Windows didn't allow it (the permission prompt was declined)."}
    except Exception as e:
        return {"error": str(e)}
    for _ in range(20):
        time.sleep(0.5)
        if _fw_rule_ok():
            return {"ok": True}
    return {"error": "The firewall rule didn't appear - try again and choose Yes when Windows asks."}


def _phone_ips():
    """The addresses the phone can try, home network first, then VPNs like Tailscale (100.64.x.x - 100.127.x.x)."""
    def rank(ip):
        a, b = (int(x) for x in ip.split(".")[:2])
        if a == 192 and b == 168 or a == 10:
            return 0
        if a == 100 and 64 <= b <= 127:
            return 1
        if a == 172 and 16 <= b <= 31:
            return 3                                   # usually WSL / Hyper-V: rarely useful to a phone
        return 2
    ips = []
    for ip in _local_ips() + [x for x in (_tailscale_ip(),) if x]:
        if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip) and ip not in ips:
            ips.append(ip)
    return sorted(ips, key=rank)


# ---- VLC: started with its built-in web remote switched on (this PC only, random password), so the phone can drive it
def _vlc_load_pw(app):
    """Use the same VLC password every run, so a VLC left playing stays controllable after Movie Guide restarts."""
    global VLC_PW
    c = app.store.config
    if not c.get("vlcPw"):
        c["vlcPw"] = VLC_PW
        app.store.touch()
    VLC_PW = c["vlcPw"]


def _vlc_req(params, timeout=2.5, playlist=False):
    url = f"http://127.0.0.1:{VLC_HTTP_PORT}/requests/{'playlist' if playlist else 'status'}.json"
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + base64.b64encode(f":{VLC_PW}".encode()).decode()})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # never through a proxy
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def _vlc_args():
    return ["--extraintf=http", "--http-host=127.0.0.1", f"--http-port={VLC_HTTP_PORT}", f"--http-password={VLC_PW}", "--fullscreen"]


def _vlc_full():
    """Movies and episodes always start in full screen - also when VLC was already open in a window."""
    for _ in range(30):
        time.sleep(0.5)
        try:
            st = _vlc_req({})
        except Exception:
            continue
        if st.get("state") == "playing" and (st.get("length") or 0) > 0:
            if not st.get("fullscreen"):
                try:
                    _vlc_req({"command": "fullscreen"})
                except Exception:
                    pass
            return


def _vlc_full_soon():
    threading.Thread(target=_vlc_full, daemon=True).start()


def _vlc_status(st):
    """The bits of VLC's status the phone shows."""
    if not st:
        return {"vlc": False}
    info = (st.get("information") or {}).get("category") or {}
    meta = info.get("meta") or {}
    audio, subs = [], []
    for name, s in info.items():
        m = re.match(r"^Stream (\d+)$", name)
        if not m or not isinstance(s, dict):
            continue
        typ = (s.get("Type") or s.get("Typ") or "").lower()
        lab = s.get("Language") or s.get("Description") or ""
        lab = (lab + (" · " + s["Description"] if s.get("Description") and s.get("Language") else "")).strip() or f"Track {m.group(1)}"
        if typ in ("audio",):
            audio.append({"id": int(m.group(1)), "label": lab})
        elif typ in ("subtitle", "subtitles"):
            subs.append({"id": int(m.group(1)), "label": lab})
    return {"vlc": True, "state": st.get("state"), "time": st.get("time") or 0, "length": st.get("length") or 0,
            "position": st.get("position") or 0, "volume": st.get("volume") or 0, "fullscreen": bool(st.get("fullscreen")),
            "title": meta.get("title") or meta.get("filename") or "", "file": meta.get("filename") or "",
            "audio": sorted(audio, key=lambda x: x["id"]), "subs": sorted(subs, key=lambda x: x["id"]),
            "audioId": st.get("audiotrack") if isinstance(st.get("audiotrack"), int) else None,
            "subId": st.get("subtitletrack") if isinstance(st.get("subtitletrack"), int) else None}


def _vlc_play(vlc, target, english, start=0):
    """Play in VLC with remote control on. If our VLC is already open, hand it the file instead of opening another.
    start: seconds in (carrying on from the phone)."""
    opts = [":audio-language=en,eng", ":no-sub-autodetect-file", ":sub-track-id=-1"] if english else []
    if start:
        opts.append(f":start-time={int(start)}")
    try:
        _vlc_req({"command": "in_play", "input": target, **({"option": opts} if opts else {})})
        _vlc_full_soon()
        return True
    except Exception:
        pass
    args = [vlc, *_vlc_args(), "--no-one-instance"]
    if english:
        args += ["--audio-language=en,eng", "--no-spu"]
    if start:
        args += [f"--start-time={int(start)}", "--qt-continue=0"]     # our spot, not VLC's own "continue from…" one
    App._vlc_proc = subprocess.Popen(args + [target], close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    return True


def _vlc_pids():
    """The VLC that Movie Guide started (the one with our remote-control port open)."""
    pids = set()
    p = getattr(App, "_vlc_proc", None)
    if p is not None and p.poll() is None:
        pids.add(p.pid)
    if os.name == "nt":                               # also one started before Movie Guide was restarted
        try:
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=6,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            for line in out.splitlines():
                f = line.split()
                if len(f) >= 5 and f[1].endswith(f":{VLC_HTTP_PORT}") and f[4].isdigit() and f[4] != "0" \
                        and not f[2].endswith(f":{VLC_HTTP_PORT}"):
                    if f[2] in ("0.0.0.0:0", "[::]:0", "*:*") or "LISTEN" in f[3].upper():
                        pids.add(int(f[4]))
        except Exception:
            pass
    return pids


def _vlc_close():
    """Stop playback and close that VLC window: politely first (so VLC saves its settings), forced if it hangs on."""
    try:
        _vlc_req({"command": "pl_stop"}, timeout=1)
    except Exception:
        pass
    pids = _vlc_pids()
    nw = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if not pids and os.name == "nt":                  # not one we can identify: close every VLC window instead
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq vlc.exe", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=6, creationflags=nw).stdout
            for line in out.splitlines():
                f = [x.strip('"') for x in line.split('","')]
                if len(f) > 1 and f[0].lower().strip('"') == "vlc.exe" and f[1].isdigit():
                    pids.add(int(f[1]))
        except Exception:
            pass
    for pid in pids:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T"], capture_output=True, timeout=6, creationflags=nw)
            else:
                os.kill(pid, 15)
        except Exception:
            pass
    def alive(pid):
        if os.name != "nt":
            try:
                os.kill(pid, 0)
                return True
            except OSError:
                return False
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                                 timeout=5, creationflags=nw).stdout
            return str(pid) in out
        except Exception:
            return False
    deadline = time.time() + 3
    while pids and time.time() < deadline:
        time.sleep(0.3)
        p0 = getattr(App, "_vlc_proc", None)
        if p0 is not None:
            p0.poll()
        if not any(alive(pid) for pid in pids):
            break                                     # all closed
    else:
        for pid in pids:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=6, creationflags=nw)
                else:
                    os.kill(pid, 9)
            except Exception:
                pass
    p = getattr(App, "_vlc_proc", None)
    if p is not None:
        try:
            p.wait(timeout=2)
        except Exception:
            pass
    return bool(pids)


def _vlc_land(start):
    """Make sure VLC really ends up at `start` seconds once the file is playing (some files ignore start-time)."""
    for _ in range(40):
        time.sleep(0.5)
        try:
            st = _vlc_req({})
        except Exception:
            continue
        if st.get("state") in ("playing", "paused") and (st.get("length") or 0) > 0:
            if abs((st.get("time") or 0) - start) > 8:
                try:
                    _vlc_req({"command": "seek", "val": str(int(start))})
                except Exception:
                    pass
            return


# Playback shared by the local player, VLC and authenticated remote clients.
class Playback:
    def __init__(self):
        self.lock = threading.RLock()
        self.clients = {}
        self.commands = []
        self.local = {}
        self.seen = 0
        self.ticket = secrets.token_urlsafe(32)
        self.vlc_path = None

    def tick(self, data):
        with self.lock:
            self.seen = time.monotonic()
            self.local = data
            commands, self.commands = self.commands, []
            return {"commands": commands}

    def active(self):
        return time.monotonic() - self.seen < 5 and self.local.get("path")

    def command(self, cmd, val=None):
        with self.lock:
            self.commands = self.commands[-31:] + [[cmd, val]]

    def current(self, app):
        room = ROOM
        if room and not room.stop.is_set():
            with room.lock:
                if room.live:
                    return dict(room.sample, path=room.path, vlc=True)
        with self.lock:
            if self.active():
                s = self.local.copy()
                if s["state"] == "playing" and not s.get("waiting"):
                    s["time"] += (time.monotonic()-self.seen)*s.get("rate", 1)
                return s
        if not _find_vlc():
            return {}
        try:
            raw = _vlc_req({}, timeout=1)
            s = _vlc_status(raw)
            if s.get("state") not in ("playing", "paused"):
                return {}
            path = self.vlc_path
            if not path or Path(path).name.casefold() != s["file"].casefold():
                listing = _vlc_req({}, playlist=True)
                def playing(node):
                    if node.get("uri") and (node.get("current") or str(node.get("id")) == str(raw.get("currentplid"))):
                        return node["uri"]
                    for child in node.get("children", []):
                        found = playing(child)
                        if found:
                            return found
                uri = urllib.parse.urlsplit(playing(listing) or "")
                if uri.scheme != "file":
                    return {}
                path = urllib.request.url2pathname(("//"+uri.netloc if uri.netloc else "")+uri.path)
            if not _known_path(app, path) or Path(path).suffix.lower() not in VIDEO_EXT:
                return {}
            s.update(path=path, rate=raw.get("rate", 1))
            if s["position"] and s["length"]:
                s["time"] = s["position"] * s["length"]
            return s
        except (OSError, ValueError, TypeError):
            return {}

    def devices(self, app, a):
        state = self.current(app)
        now = time.monotonic()
        with self.lock:
            self.clients = {k:v for k,v in self.clients.items() if now-v["seen"]<12}
            if a.get("to"):
                dest = self.clients.get(a["to"])
                if not dest or not state or state["path"] != a.get("path"):
                    return {"error":"Playback or devices changed. Refresh and try again."}
                dest["offer"] = (state["path"], now+45)
                return {"ok":True}
            return {"path":state.get("path"), "devices":[{"id":k,"name":v["name"]} for k,v in self.clients.items()]}

    def receive(self, token, device):
        key = hashlib.sha256(token.encode()).hexdigest()[:24]
        with self.lock:
            dest = self.clients.setdefault(key, {})
            dest.update(name=str(device)[:60], seen=time.monotonic())
            offer = dest.pop("offer", None)
            return {"offer":offer[0] if offer and offer[1]>time.monotonic() else None}


from wifi_sync import DESKTOP, Group, sign, exchange, local as lan_address


def _sync_tokens(cfg):
    # Desktop sync links can receive invitations only, never phone controls or library access.
    return set(cfg.get("remoteTokens") or {}) | set(cfg.get("syncPeers") or {})


WAKE_FILE = DATA_DIR / "wake-devices.json"
WIFI = Group(load_json(WAKE_FILE, {}), lambda records: save_json(WAKE_FILE, records))
PLAYBACK = Playback()
App.devices = lambda self, a: PLAYBACK.devices(self, a)


import sync_vlc

ROOM = None
SYNC_START = threading.Lock()
SYNC_NOTICE = []


def _sync_list(key, saved):
    result = WIFI.scan(key, saved, _local_ips())
    previous = WIFI.records.get("selected-" + sign(key, "selection"), [])
    for pc in result["pcs"]:
        pc["preferred"] = pc["id"] in previous
    return result


def _stop_group(key, port):
    if ROOM and ROOM.owner == key:
        ROOM.stop.set()
    return WIFI.apply(key, [], port)


def _sync_clock(ticket, report):
    room = ROOM
    if room and ticket in room.peers:
        state = room.clock(ticket, report)
        if state.get("path"):
            return WIFI.track(ticket, state, report.get("playing"))
        return state
    return WIFI.track(ticket, {}, False)


def _sync_play(app, key, port, args):
    global ROOM
    ids = args.get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        return {"error":"Select at least one other PC."}
    exe = _find_vlc()
    if not exe:
        return {"error":"Install VLC on this PC to sync."}
    paths = args.get("paths") or [args.get("play") or args.get("path")]
    if not isinstance(paths, list) or len(paths) > 300 or any(
            not isinstance(p, str) or not p or Path(p).suffix.lower() not in VIDEO_EXT
            or not _known_path(app, p) or not os.path.isfile(p) for p in paths):
        return {"error":"Check that all videos are in your library. Select up to 300 files."}
    try:
        start_at = max(0, int(float(args.get("start") or 0)))
    except (ValueError, TypeError, OverflowError):
        start_at = 0
    if not SYNC_START.acquire(False):
        return {"error":"Another group is starting."}
    try:
        if PLAYBACK.active():
            return {"error":"Close the built-in player before syncing."}
        if ROOM and not ROOM.stop.is_set():
            if ROOM.owner != key:
                return {"error":"Stop the current sync group first."}
            ROOM.stop.set()
        with WIFI.lock:
            pending = [m for m in WIFI.members.values() if m["key"] == key and m.get("pending") == ids
                       and m["until"] > time.monotonic()]
            reuse = len(pending) == len(ids) == len(WIFI.status(key)["members"])
            if reuse:
                for m in pending:
                    m.pop("pending", None)
        if reuse:
            group = WIFI.status(key)
        else:
            WIFI.apply(key, [], port)
            group = WIFI.apply(key, ids, port, paths[0])
        if group.get("error") or group.get("errors") or not group.get("members"):
            return dict(group, ok=False, error=group.get("error") or " · ".join(group.get("errors", [])) or "No PCs connected.")
        with WIFI.lock:
            peers = {t:m["name"] for t,m in WIFI.members.items() if m["key"] == key}
        if len(peers) != len(set(ids)):
            WIFI.apply(key, [], port)
            return {"error":"Refresh the PC list and try again."}

        shows = args.get("shows") or []
        def started(i):
            show = room.shows[i]
            if show:
                app.set_last({"show":show, "path":paths[i]})
                RELAY.push({"type":"lastw", "lastWatched":app.store.config.get("lastWatched", {})})

        def finish(room):
            with WIFI.lock:
                for ticket in room.peers:
                    WIFI.leave(ticket)
            if room.error and room.started.is_set():
                SYNC_NOTICE.append(room.error)

        try:
            if _vlc_req({}, timeout=.35).get("state") == "playing":
                _vlc_req({"command":"pl_forcepause"})
        except (OSError, ValueError):
            pass
        room = sync_vlc.Room(exe, paths, peers, started, finish)
        room.owner = key
        room.local_port = getattr(App, "_local_port", None)
        room.shows = [shows[i] if isinstance(shows, list) and i < len(shows) else args.get("show") for i in range(len(paths))]
        room.start_at = start_at
        ROOM = room
        threading.Thread(target=room.run, daemon=True).start()
        if not room.started.wait(38) or room.stop.is_set():
            room.stop.set()
            return {"error":room.error or "Sync cancelled. Check VLC on each PC."}
        with WIFI.lock:
            WIFI.records["selected-" + sign(key, "selection")] = ids
            if WIFI.persist:
                try:
                    WIFI.persist(WIFI.records)
                except OSError:
                    pass
        return dict(group, ok=True, count=len(paths))
    finally:
        SYNC_START.release()



def _shared_clock(app, a):
    s = PLAYBACK.current(app)
    if not s:
        return {"error":"Start a movie or episode on the home PC first."}
    if a.get("pauseSource") and a.get("path") == s["path"] and s["state"] == "playing":
        app.vlc({"cmd":"hold"})
    return s



def _pending_group(app, args):
    server = getattr(App, "_remote_srv", None)
    if not server:
        return
    with WIFI.lock:
        for m in WIFI.members.values():
            if m.get("pending") and m["until"] > time.monotonic():
                selected = dict(args, ids=m["pending"])
                key = m["key"]
                break
        else:
            return
    result = _sync_play(app, key, server.server_address[1], selected)
    return dict(result, ok=bool(result.get("ok")))


def _play(self, a):
    group = _pending_group(self, a)
    if group is not None:
        return group
    if ROOM and not ROOM.stop.is_set():
        ROOM.stop.set()
    target = a.get("play") or a.get("path")
    try:
        start = max(0, int(float(a.get("start") or 0)))
    except (TypeError, ValueError):
        start = 0
    if target and Path(target).suffix.lower() in VIDEO_EXT:
        vlc = _find_vlc()
        if vlc:
            english = False
            try:
                english = self.store.config.get("englishVLC", True) and self._lang_of(target).lower() == "english"
            except Exception:
                pass
            try:
                _vlc_play(vlc, target, english, start)
                PLAYBACK.vlc_path = target
                threading.Thread(target=lambda: (time.sleep(0.8), _front_vlc(_vlc_pids())), daemon=True).start()
                if start:
                    threading.Thread(target=_vlc_land, args=(start,), daemon=True).start()
                return {"ok": True, "english": english, "start": start}
            except Exception:
                pass                                   # anything odd: just open it the normal way
        elif time.monotonic()-PLAYBACK.seen < 5 and _known_path(self,target) and os.path.isfile(target):
            PLAYBACK.command("open", {"path":target, "start":start})
            return {"ok":True}
    return self._open(target)


App.play = _play


# ---------------------------------------------------------------- episode queue ("up next")
# A list of episodes you line up; playing it hands VLC the whole list as its playlist, so they run one after
# another (and the phone's Next / Previous skip through them). Kept in the config so it survives a restart.
QUEUE_KEYS = ("path", "show", "label", "title", "showTitle")


def _queue(self, a=None):
    """op: get | add (items, next=True puts them first) | remove (paths) | move (path, by -1/+1, or to index) | clear"""
    a = a or {}
    op = a.get("op") or "get"
    with self.store.lock:
        q = self.store.config.setdefault("queue", [])
        if op == "add":
            items = [i for i in (a.get("items") or []) if isinstance(i, dict) and i.get("path") and _known_path(self, i["path"])]
            clean = [{k: (str(i[k])[:400] if i.get(k) is not None else None) for k in QUEUE_KEYS} for i in items[:300]]
            paths = {i["path"] for i in clean}
            q[:] = [x for x in q if x.get("path") not in paths]          # adding one that's already in moves it
            if a.get("next"):
                q[0:0] = clean
            else:
                q.extend(clean)
        elif op == "remove":
            gone = set(a.get("paths") or [a.get("path")])
            q[:] = [x for x in q if x.get("path") not in gone]
        elif op == "move":
            i = next((n for n, x in enumerate(q) if x.get("path") == a.get("path")), -1)
            if i >= 0:
                to = a.get("to") if isinstance(a.get("to"), int) else i + int(a.get("by") or 0)
                to = max(0, min(len(q) - 1, to))
                q.insert(to, q.pop(i))
        elif op == "clear":
            q.clear()
        if op != "get":
            self.store.touch()
        out = [dict(x) for x in q]
    if op != "get":
        RELAY.push({"type": "queue", "queue": out})
    return {"queue": out}


def _queue_play(self, a=None):
    """Hand the queue to VLC. mode "now": replace whatever VLC is playing and start the queue.
    mode "after": add the queue to the end of what VLC is already playing (starts it if VLC isn't open)."""
    a = a or {}
    with self.store.lock:
        items = [dict(x) for x in self.store.config.get("queue") or []]
    items = [i for i in items if i.get("path") and Path(i["path"]).suffix.lower() in VIDEO_EXT
             and _known_path(self, i["path"]) and os.path.exists(i["path"])]
    if not items:
        return {"ok": False, "error": "The queue is empty."}
    batch = dict(paths=[i["path"] for i in items], shows=[i.get("show") for i in items])
    group = _pending_group(self, batch)
    if group is not None:
        return dict(group, queue=items, started=group.get("ok"))
    if ROOM and not ROOM.stop.is_set():
        if a.get("mode") == "after":
            with ROOM.lock:
                ROOM.shows.extend(batch["shows"])
                ROOM.files.extend(batch["paths"])
            return dict(ok=True, count=len(items), queue=items, started=False)
        ROOM.stop.set()
    vlc = _find_vlc()
    if not vlc:
        return {"ok": False, "error": "Playing a queue needs VLC, and VLC isn't installed."}
    targets = [i["path"] for i in items]
    english = False
    try:
        english = self.store.config.get("englishVLC", True) and self._lang_of(targets[0]).lower() == "english"
    except Exception:
        pass
    opts = [":audio-language=en,eng", ":no-sub-autodetect-file", ":sub-track-id=-1"] if english else []
    extra = {"option": opts} if opts else {}
    mode = a.get("mode") or "now"
    try:
        st = _vlc_req({})
        running = True
    except Exception:
        st, running = None, False
    if running and mode == "after" and (st or {}).get("state") in ("playing", "paused"):
        for t in targets:
            _vlc_req({"command": "in_enqueue", "input": t, **extra})
        started = False
    elif running:
        _vlc_req({"command": "pl_empty"})
        _vlc_req({"command": "in_play", "input": targets[0], **extra})
        for t in targets[1:]:
            _vlc_req({"command": "in_enqueue", "input": t, **extra})
        started = True
        _vlc_full_soon()
    else:
        args = [vlc, *_vlc_args(), "--no-one-instance"]
        if english:
            args += ["--audio-language=en,eng", "--no-spu"]
        App._vlc_proc = subprocess.Popen(args + targets, close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        started = True
    if started:
        threading.Thread(target=lambda: (time.sleep(0.8), _front_vlc(_vlc_pids())), daemon=True).start()
        if items[0].get("show"):
            self.set_last({"show": items[0]["show"], "path": items[0]["path"]})
            RELAY.push({"type": "lastw", "lastWatched": self.store.config.get("lastWatched", {})})
    _queue_watch(self, items, fresh=started)
    with self.store.lock:
        done = set(targets)
        q = self.store.config.setdefault("queue", [])
        q[:] = [x for x in q if x.get("path") not in done]
        self.store.touch()
        left = [dict(x) for x in q]
    RELAY.push({"type": "queue", "queue": left})
    return {"ok": True, "count": len(targets), "started": started, "english": english, "queue": left}


def _queue_watch(app, items, fresh):
    """While VLC works through a queue, keep each show's "last watched" on the episode that's actually playing."""
    m = {} if fresh else dict(getattr(App, "_qmap", {}) or {})
    for i in items:
        if i.get("show"):
            m[os.path.basename(i["path"]).lower()] = (i["show"], i["path"])
    App._qmap = m
    if getattr(App, "_qwatch", None) and App._qwatch.is_alive():
        return

    def run():
        last, misses, end = None, 0, time.time() + 16 * 3600
        time.sleep(3)
        while time.time() < end and getattr(App, "_qmap", None):
            try:
                st = _vlc_req({}, timeout=2)
                misses = 0
                meta = ((st.get("information") or {}).get("category") or {}).get("meta") or {}
                hit = App._qmap.get((meta.get("filename") or "").lower())
                if hit and hit[1] != last:
                    last = hit[1]
                    app.set_last({"show": hit[0], "path": hit[1]})
                    RELAY.push({"type": "lastw", "lastWatched": app.store.config.get("lastWatched", {})})
            except Exception:
                misses += 1
                if misses >= 6:                     # VLC has been closed
                    App._qmap = {}
                    return
            time.sleep(5)

    App._qwatch = threading.Thread(target=run, daemon=True)
    App._qwatch.start()


App.queue = _queue
App.queue_play = _queue_play


def _vlc(self, a):
    """Phone playback buttons -> VLC. cmd: status | pause | play | stop | seek (val "+10"/"-10"/"42%") |
    volume (val "+20"/"-20"/0-320 for %) | fullscreen | audio (val id) | subs (val id, -1 = off) | next | prev"""
    a = a or {}
    cmd, val = a.get("cmd") or "status", a.get("val")
    room = ROOM
    request = _vlc_req
    if room and not room.stop.is_set():
        if cmd in ("stop", "close"):
            room.stop.set()
            return {"vlc":False, "closed":True}
        if cmd in ("prev", "next") and room.live:
            room.jump = 1 if cmd=="next" else -1
            return {"vlc":True}
        if not room.player or (not room.live and cmd != "status"):
            return {"vlc":True, "state":"paused"}
        request = room.player.request
    p = {}
    if PLAYBACK.active():
        if cmd != "status":
            PLAYBACK.command(cmd, val)
        if cmd in ("close","stop"):
            return {"vlc":False,"closed":True}
        return PLAYBACK.local
    if cmd in ("pause", "toggle", "hold"):
        try:
            state = request({}).get("state")
        except Exception:
            return {"vlc":False}
        p = {"command":"pl_forcepause" if cmd == "hold" or state == "playing" else "pl_forceresume"}
    elif cmd == "play":
        p = {"command": "pl_play"}
    elif cmd == "stop":
        p = {"command": "pl_stop"}
    elif cmd == "close":
        closed = _vlc_close()
        if getattr(App, "_title", None):
            threading.Thread(target=_force_front, args=(App._title, 4), daemon=True).start()
        return {"vlc": False, "closed": closed}
    elif cmd == "next":
        p = {"command": "pl_next"}
    elif cmd == "prev":
        p = {"command": "pl_previous"}
    elif cmd == "seek" and val is not None:
        p = {"command": "seek", "val": str(val)}
    elif cmd == "volume" and val is not None:
        v = str(val)
        if not v.startswith(("+", "-")):
            v = str(max(0, min(512, round(float(v) * 2.56))))       # percent -> VLC's 0-512
        p = {"command": "volume", "val": v}
    elif cmd == "fullscreen":
        p = {"command": "fullscreen"}
    elif cmd == "audio" and val is not None:
        p = {"command": "audio_track", "val": str(int(val))}
    elif cmd == "subs" and val is not None:
        p = {"command": "subtitle_track", "val": str(int(val))}
    try:
        st = request(p)
        if p:
            time.sleep(0.15)
            st = request({})
        return _vlc_status(st)
    except Exception:
        return {"vlc": False}


App.vlc = _vlc


# ---- the look: the PC dresses up the same way as the phone (the phone says which look it's on with every ping)
PC_LOOKS = ("new", "classic", "glass", "space", "win98", "sixties", "water", "cartoon", "axolotl", "electric", "ice")


_LOOK_PHONES = {}                                      # phone key -> [last ping time, look it last reported]
LOOK_AWAY = 90                                          # a phone silent this long and then back = you've picked it up again


def _apply_look(self, look):
    if look == self.store.config.get("look"):
        return
    with self.store.lock:
        self.store.config["look"] = look
        self.store.touch()
    RELAY.push({"type": "look", "look": look})


def _set_look(self, look, t=0, phone=""):
    """The phone reports its look with every ping. The PC takes it when you start using the phone (first ping, or
    back after a while away) or when you change the look on the phone - otherwise a look picked on the PC stays."""
    look = str(look or "")
    if look not in PC_LOOKS:
        return
    now, key = time.time(), str(phone or "?")
    seen = _LOOK_PHONES.get(key)
    _LOOK_PHONES[key] = [now, look]
    if seen is None or now - seen[0] > LOOK_AWAY or seen[1] != look:
        _apply_look(self, look)


def _look_set(self, a=None):
    """Picked in the PC's own Settings."""
    look = str((a or {}).get("look") or "")
    if look in PC_LOOKS:
        _apply_look(self, look)
    return _look_get(self)


def _look_get(self, a=None):
    return {"look": self.store.config.get("look") or ""}


App.look_set = _look_set
App.look_get = _look_get


# ---- pairing
def _tokens(self):
    return self.store.config.setdefault("remoteTokens", {})


def _remote_pair_start(self, device):
    code = f"{secrets.randbelow(10000):04d}"
    self._pair = {"code": code, "exp": time.time() + 180, "tries": 0, "device": device}
    RELAY.push({"type": "pair", "code": code, "device": device})
    return {"ok": True, "tv": RELAY.tv_on()}


def _remote_pair(self, code, device):
    p = getattr(self, "_pair", None)
    if not p or time.time() > p["exp"]:
        return {"error": "That code has expired - ask for a new one."}
    if str(code).strip() != p["code"]:
        p["tries"] += 1
        if p["tries"] >= 5:
            self._pair = None
            RELAY.push({"type": "pairdone", "ok": False})
            return {"error": "Too many wrong codes - ask for a new one."}
        return {"error": "Wrong code - check the TV and try again."}
    tok = secrets.token_urlsafe(24)
    with self.store.lock:
        (self.store.config.get("forgotPhones") or {}).pop(tok, None)
        _tokens(self)[tok] = {"device": (device or "Phone")[:60], "t": int(time.time())}
        self.store.touch()
    self._pair = None
    RELAY.push({"type": "pairdone", "ok": True, "device": device})
    return {"token": tok}


# ---- trusted phones: each phone has one permanent key; you allow it once (one click on the PC) and it's trusted
#      from then on - on every PC that shares its ratings with this one too
_TRUSTQ = {}


def _trust_request(self, key, device, desktop=False):
    key = str(key or "")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{24,80}", key):
        return {"error": "bad key"}
    if desktop:
        if key in (self.store.config.get("syncPeers") or {}):
            return {"state":"trusted"}
        key = "sync:" + key
    elif key in _tokens(self):
        return {"state": "trusted"}
    now = time.time()
    p = _TRUSTQ.get(key)
    if p and p["state"] == "denied" and now - p["t"] < 60:
        return {"state": "denied"}
    if not p or p["state"] != "pending" or now - p["t"] > 300:
        p = {"desktop":desktop, "device": (device or "Phone")[:60], "code": f"{secrets.randbelow(10000):04d}", "t": now, "state": "pending",
             "id": secrets.token_hex(6), "tries": 0}
        _TRUSTQ[key] = p
        if RELAY.tv_on():
            RELAY.push({"type": "trust", "desktop":desktop, "id": p["id"], "device": p["device"], "code": p["code"]})
        else:                                             # no Movie Guide window (background mode): ask with a Windows box
            threading.Thread(target=_trust_box, args=(self, p), daemon=True).start()
    return {"state": "pending", "tv": RELAY.tv_on()}


def _trust_box(self, p):
    if os.name != "nt":
        return
    try:
        import ctypes
        text = (f"Allow {p['device']} to start synchronized playback on this PC?" if p.get("desktop")
                else f"Allow {p['device']} to use Movie Guide on this PC?\n\nIt becomes a trusted phone.")
        r = ctypes.windll.user32.MessageBoxW(None, text, "Movie Guide - new device", 0x4 | 0x20 | 0x40000 | 0x10000 | 0x1000)
        _trust_answer(self, {"id": p["id"], "ok": r == 6})
    except Exception:
        pass


def _trust_answer(self, a):
    """The Allow / Don't allow buttons on the PC."""
    a = a or {}
    for key, p in list(_TRUSTQ.items()):
        if p["id"] == a.get("id") and p["state"] == "pending":
            if a.get("ok"):
                if p.get("desktop"):
                    with self.store.lock:
                        self.store.config.setdefault("syncPeers", {})[key[5:]] = {"device":p["device"], "t":int(time.time())}
                        self.store.touch()
                    RELAY.push({"type":"pairdone","ok":True,"desktop":True,"device":p["device"]})
                else:
                    _trust_key(self, key, p["device"])
                p["state"] = "trusted"
            else:
                p["state"], p["t"] = "denied", time.time()
                RELAY.push({"type": "pairdone", "ok": False})
            return {"ok": True}
    return {"ok": False}


def _trust_key(self, key, device):
    with self.store.lock:
        (self.store.config.get("forgotPhones") or {}).pop(key, None)
        _tokens(self)[key] = {"device": (device or "Phone")[:60], "t": int(time.time())}
        self.store.touch()
    if getattr(App, "sync", None):
        App.sync.kick.set()                                # tell the other PCs straight away
    RELAY.push({"type": "pairdone", "ok": True, "device": device})


def _trust_status(self, key):
    if key and key in _tokens(self):
        return {"state": "trusted"}
    p = _TRUSTQ.get(str(key or ""))
    return {"state": p["state"] if p else "none"}


def _trust_code(self, key, code, device):
    """The other way to say yes: type the code shown on the PC into the phone."""
    p = _TRUSTQ.get(str(key or ""))
    if not p or p.get("desktop") or p["state"] != "pending":
        return {"error": "Ask again - that request ran out."}
    if str(code).strip() != p["code"]:
        p["tries"] += 1
        if p["tries"] >= 5:
            p["state"], p["t"] = "denied", time.time()
            return {"error": "Too many wrong codes."}
        return {"error": "Wrong code - check the PC's screen."}
    _trust_key(self, key, p["device"])
    p["state"] = "trusted"
    return {"state": "trusted"}


App.trust_answer = _trust_answer


def _remote_info(self, a=None):
    """For Settings: is the phone remote on, where can phones reach it, which phones are paired."""
    srv = getattr(App, "_remote_srv", None)
    devs = [{"id": hashlib.sha1(t.encode()).hexdigest()[:10], "device": v.get("device"), "t": v.get("t")}
            for t, v in (self.store.config.get("remoteTokens") or {}).items()]
    devs.extend({"id":hashlib.sha1(t.encode()).hexdigest()[:10], "device":v["device"], "t":v["t"], "desktop":True}
                for t,v in (self.store.config.get("syncPeers") or {}).items())
    return {"on": bool(self.store.config.get("remote")), "running": bool(srv), "port": srv.server_address[1] if srv else REMOTE_PORT,
            "launcher": bool(self.store.config.get("launcher")), "launcherRunning": bool(_launcher_hello(0.4)),
            "ips": _local_ips(), "devices": devs, "apk": APK_URL, "error": getattr(App, "_remote_err", None),
            "away": {"tailscale": bool(_tailscale_exe()), "ip": _tailscale_ip(), "fw": _fw_rule_ok(), "ffmpeg": bool(_ffmpeg())}}


def _remote_set(self, a):
    a = a or {}
    if a.get("awayFix"):
        r = _fw_rule_add()
        return dict(self.remote_info(), awayError=r.get("error"))
    if a.get("ffmpegGet"):
        _ffmpeg_get()
    if "on" in a:
        self.store.config["remote"] = bool(a["on"])
        self.store.touch()
        _remote_start(self) if a["on"] else _remote_stop()
        if getattr(App, "_local_port", None):
            _write_running(App._local_port)
    if a.get("forget"):
        with self.store.lock:
            peers = self.store.config.get("syncPeers") or {}
            for t in [t for t in peers if hashlib.sha1(t.encode()).hexdigest()[:10] == a["forget"]]:
                peers.pop(t, None)
            toks = _tokens(self)
            for t in [t for t in toks if hashlib.sha1(t.encode()).hexdigest()[:10] == a["forget"]]:
                toks.pop(t, None)
                self.store.config.setdefault("forgotPhones", {})[t] = int(time.time())
            self.store.touch()
    return _remote_info(self)


def _remote_events(self, a):
    return RELAY.wait((a or {}).get("since"), 20)


def _remote_reply(self, a):
    RELAY.reply(a.get("rid"), a.get("data"))
    return {"ok": True}


App.remote_info = _remote_info
App.remote_set = _remote_set
App.remote_events = _remote_events
App.remote_reply = _remote_reply


def _udp_loop(sock):
    while True:
        try:
            data, addr = sock.recvfrom(512)
        except OSError:
            return                                         # closed (remote switched off)
        if data.startswith(b"MOVIEGUIDE?"):
            srv = getattr(App, "_remote_srv", None)
            if srv:
                msg = json.dumps({"app": "MovieGuide", "name": socket.gethostname(), "port": srv.server_address[1], "version": VERSION})
                try:
                    sock.sendto(b"MOVIEGUIDE " + msg.encode(), addr)
                except OSError:
                    pass


def _remote_start(app):
    if getattr(App, "_remote_srv", None):
        return
    App._remote_err = None
    srv = None
    for port in range(REMOTE_PORT, REMOTE_PORT + 10):
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), make_remote_handler(app))
            break
        except OSError:
            continue
    if not srv:
        App._remote_err = "Couldn't open a network port for the phone remote."
        return
    srv.daemon_threads = True
    App._remote_srv = srv
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        u.bind(("", REMOTE_UDP))
        App._remote_udp = u
        threading.Thread(target=_udp_loop, args=(u,), daemon=True).start()
    except OSError:
        App._remote_udp = None                             # phones can still find it by scanning the network


def _remote_stop():
    if ROOM:
        ROOM.stop.set()
    srv, u = getattr(App, "_remote_srv", None), getattr(App, "_remote_udp", None)
    App._remote_srv = App._remote_udp = None
    if u:
        try:
            u.close()
        except OSError:
            pass
    if srv:
        try:
            srv.socket.close()                   # refuse new connections right away
        except OSError:
            pass
        threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()


def make_remote_handler(app):
    class R(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype, cache="no-store"):
            if isinstance(body, (dict, list)):
                body, ctype = json.dumps(body).encode("utf-8"), "application/json"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            if self.path.startswith("/remote/hello"):          # the phone's "your PCs" list asks every PC from one page
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _mousews(self, q):
            """A WebSocket for the touchpad: the phone streams finger movement ~60 times a second without waiting for
            an answer each time (one HTTP request per move, one at a time, is what made the pointer lag and jump)."""
            if not self._authed(q) or "websocket" not in (self.headers.get("Upgrade") or "").lower():
                return self._send(403, b"", "text/plain")
            k = (self.headers.get("Sec-WebSocket-Key") or "").strip()
            acc = base64.b64encode(hashlib.sha1((k + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", acc)
            self.end_headers()
            self.wfile.flush()
            sock, srv = self.connection, self.server
            sock.settimeout(1.0)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            buf = b""

            def need(n):
                nonlocal buf
                while len(buf) < n:
                    if getattr(App, "_remote_srv", None) is not srv:
                        raise ConnectionError("remote switched off")
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        raise ConnectionError("closed")
                    buf += chunk
                out, buf = buf[:n], buf[n:]
                return out
            try:
                while True:
                    h = need(2)
                    op, ln = h[0] & 0x0F, h[1] & 0x7F
                    if ln == 126:
                        ln = struct.unpack(">H", need(2))[0]
                    elif ln == 127:
                        ln = struct.unpack(">Q", need(8))[0]
                    if ln > 65536:
                        break
                    mask = need(4) if h[1] & 0x80 else b"\0\0\0\0"
                    data = bytes(c ^ mask[i % 4] for i, c in enumerate(need(ln)))
                    if op == 8:                                         # close
                        break
                    if op == 9:                                         # ping -> pong
                        sock.sendall(bytes([0x8A, len(data)]) + data[:125])
                        continue
                    if op != 1:
                        continue
                    App._remote_seen = time.time()
                    for line in data.decode("utf-8", "replace").split("\n"):
                        if line.strip():
                            try:
                                _mouse(json.loads(line))
                            except (ValueError, TypeError):
                                pass
            except (ConnectionError, OSError):
                pass
            self.close_connection = True

        def _authed(self, q=None):
            tok = self.headers.get("X-MG-Token") or ((q or {}).get("t") or [""])[0]
            tokens = app.store.config.get("remoteTokens") or {}
            if tok and tok in tokens:
                return True
            # A group ticket only reads the title returned by its last clock poll.
            media = self.path.startswith(("/remote/stream/", "/remote/small/", "/remote/subs?"))
            return bool(media and q and WIFI.authorize(tok, self.client_address[0], tokens, (q.get("p") or [""])[0]))

        def do_GET(self):
            App._remote_seen = time.time()
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path == "/remote/hello":
                return self._send(200, {"app": "MovieGuide", "name": socket.gethostname(), "version": VERSION,
                                        "port": self.server.server_address[1], "ips": _phone_ips(),
                                        "ffmpeg": bool(_ffmpeg()), "ui": _ui_rev()}, "")
            if u.path.startswith("/remote/looks/"):              # artwork for the phone's looks (cached by the phone)
                name = u.path.rsplit("/", 1)[-1]
                f = LOOKS_DIR / name if LOOKS_DIR and re.fullmatch(r"[a-z0-9\-]+\.(webp|svg|png|mp4|webm)", name) else None
                if not f or not f.is_file():
                    return self._send(404, b"no such picture", "text/plain")
                ct = {"webp": "image/webp", "svg": "image/svg+xml", "png": "image/png", "mp4": "video/mp4", "webm": "video/webm"}[name.rsplit(".", 1)[-1]]
                data = f.read_bytes()
                rng = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
                if ct.startswith("video/") and rng:                    # videos are fetched in pieces
                    a = int(rng.group(1)) if rng.group(1) else max(0, len(data) - int(rng.group(2) or 0))
                    b = min(int(rng.group(2)), len(data) - 1) if rng.group(1) and rng.group(2) else len(data) - 1
                    if a >= len(data):
                        return self._send(416, b"", "text/plain")
                    part = data[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Type", ct)
                    self.send_header("Content-Length", str(len(part)))
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, len(data)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "public, max-age=604800")
                    self.end_headers()
                    self.wfile.write(part)
                    return
                return self._send(200, data, ct, "public, max-age=604800")
            if u.path == "/remote/home":                         # the phone app's connect screen (it keeps a copy)
                if not HOME_FILE:
                    return self._send(404, b"no connect screen here", "text/plain")
                return self._send(200, HOME_FILE.read_bytes(), "text/html; charset=utf-8")
            if u.path in ("/", "/remote", "/remote/", "/remote/ui"):
                try:
                    return self._send(200, REMOTE_UI_FILE.read_bytes(), "text/html; charset=utf-8")
                except OSError:
                    return self._send(500, b"remote_ui.html is missing", "text/plain")
            if u.path.startswith("/remote/stream/"):                       # watch on the phone
                return self._stream(q)
            if u.path.startswith("/remote/small/"):                        # ...made smaller for mobile data
                return self._small(q)
            if u.path == "/remote/subs":                                    # a subtitle track as WebVTT, for the phone's player
                target, sid = (q.get("p") or [""])[0], (q.get("s") or [""])[0]
                if not self._authed(q):
                    return self._send(403, b"", "text/plain")
                if (not target or Path(target).suffix.lower() not in VIDEO_EXT or not _known_path(app, target)
                        or not re.fullmatch(r"[sx]\d{1,3}", sid)):
                    return self._send(404, b"", "text/plain")
                try:
                    ss = max(0.0, float((q.get("ss") or ["0"])[0]))
                    dur = max(0.0, min(3600.0, float((q.get("d") or ["0"])[0])))
                except ValueError:
                    ss, dur = 0.0, 0.0
                vtt = _sub_vtt(target, sid, ss, dur)
                if vtt is None:
                    return self._send(404, b"", "text/plain")
                return self._send(200, vtt.encode("utf-8"), "text/vtt; charset=utf-8")
            if u.path == "/remote/speed":                                   # how fast is the line to the phone?
                if not self._authed(q):
                    return self._send(403, b"", "text/plain")
                try:
                    n = max(64 * 1024, min(8 << 20, int((q.get("n") or ["2000000"])[0])))
                except ValueError:
                    n = 2000000
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(n))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                blk = os.urandom(64 * 1024)
                try:
                    while n > 0:
                        self.wfile.write(blk[:min(n, len(blk))])
                        n -= len(blk)
                except OSError:
                    pass
                return
            if u.path == "/remote/mousews":                                 # the touchpad's live line to the mouse
                return self._mousews(q)
            m = re.match(r"^/remote/poster/(tt\d+|[\w-]+?)(?:_(M|H))?\.jpg$", u.path)
            if m:
                if not self._authed(q):
                    return self._send(403, b"", "text/plain")
                p = app.lib.ensure_poster(m.group(1), m.group(2) or "", quick=True)
                if p:
                    mime = {".png": "image/png", ".webp": "image/webp"}.get(p.suffix.lower(), "image/jpeg")
                    return self._send(200, p.read_bytes(), mime, "private, max-age=86400")
                return self._send(404, b"", "text/plain")
            self._send(404, b"not found", "text/plain")

        def do_HEAD(self):
            u = urllib.parse.urlparse(self.path)
            if u.path.startswith("/remote/stream/"):
                return self._stream(urllib.parse.parse_qs(u.query))
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _small(self, q):
            """The video re-encoded on the fly at a lower quality (ffmpeg), as a fragmented MP4 the phone's player
            can start right away. Seeking = asking again with ss=<seconds>."""
            target = (q.get("p") or [""])[0]
            if not self._authed(q):
                return self._send(403, b"", "text/plain")
            if (not target or Path(target).suffix.lower() not in VIDEO_EXT or not _known_path(app, target)
                    or not os.path.isfile(target)):
                return self._send(404, b"", "text/plain")
            ff = _ffmpeg()
            if not ff:
                return self._send(503, b"ffmpeg is not set up on the PC", "text/plain")
            try:
                ss = max(0.0, float((q.get("ss") or ["0"])[0]))
            except ValueError:
                ss = 0.0
            qname = (q.get("q") or ["720"])[0]
            qual = SMALL_Q.get(qname, SMALL_Q["720"])
            info = _probe(target)
            tok = self.headers.get("X-MG-Token") or (q.get("t") or [""])[0]
            old = _TRANSCODES.pop(tok, None)                    # one at a time per phone: a seek replaces the last one
            if old and old.poll() is None:
                try:
                    old.kill()
                except OSError:
                    pass
            cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-probesize", "5M", "-analyzeduration", "3M"]
            if qname != "orig":
                cmd += ["-hwaccel", "auto"]                       # decode on the graphics card too (4K HEVC is heavy)
            if ss:
                cmd += ["-ss", f"{ss:.3f}"]
            cmd += ["-i", target]
            # picture subtitles (Blu-ray PGS, DVD): the phone can't draw those, so they're painted into the picture
            try:
                burn = int((q.get("sb") or [""])[0])
            except ValueError:
                burn = None
            if burn is not None and not any(s["i"] == burn and s["codec"] in PIC_SUBS for s in info.get("subs") or []):
                burn = None
            # Stream copy seeks to an earlier keyframe while AAC starts at ss.
            # Decode both tracks on seeks so FFmpeg trims them on the same timeline.
            if (burn is not None or ss > 0.01) and qname == "orig":
                qname, qual = "1080", SMALL_Q["1080"]             # painting subtitles in means making a new picture
            if burn is None:
                cmd += ["-map", "0:v:0"]
            try:
                want_a = int((q.get("a") or [""])[0])
            except ValueError:
                want_a = None
            a_idx = want_a if want_a is not None and any(t["i"] == want_a for t in info.get("tracks") or []) else info.get("audio")
            if a_idx is not None:
                cmd += ["-map", f"0:{a_idx}"]
            if qname == "orig":
                cmd += ["-c:v", "copy"] + (["-tag:v", "hvc1"] if info.get("vcodec") == "hevc" else [])
                cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "192k", "-sn", "-dn"]
            else:
                hevc = (q.get("c") or [""])[0] == "hevc" and bool(_encoder(ff, True))
                enc = _encoder(ff, True) if hevc else _encoder(ff)
                # the data rate the phone asked for (fits its connection), or the quality's usual one
                try:
                    kb = int((q.get("b") or ["0"])[0])
                except ValueError:
                    kb = 0
                kb = max(400, min(20000, kb)) if kb else int(qual[1].rstrip("k").replace("M", "000"))
                # picture: sharp downscale; HDR (4K Blu-ray rips) mapped to normal colours instead of looking washed out
                vf = f"scale=-2:'min({qual[0]},ih)':flags=lanczos"
                if info.get("hdr") and _has_filter(ff, "zscale") and _has_filter(ff, "tonemap"):
                    vf += ",zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv"
                vf += ",format=yuv420p"
                if burn is not None:                            # subtitles on at full size first, then the picture is scaled
                    cmd += ["-filter_complex", f"[0:v:0][0:{burn}]overlay=eof_action=pass:format=auto,{vf}[vout]", "-map", "[vout]", "-c:v", enc]
                else:
                    cmd += ["-vf", vf, "-c:v", enc]
                if enc.endswith("_nvenc"):                      # the RTX card: its high-quality mode is still far faster than real time
                    cmd += ["-preset", "p5", "-tune", "hq", "-rc", "vbr", "-multipass", "qres", "-spatial-aq", "1", "-aq-strength", "8",
                            "-rc-lookahead", "0", "-bf", "0"]
                else:
                    cmd += ["-preset", "superfast", "-tune", "zerolatency", "-threads", "0"]
                cmd += ["-b:v", f"{kb}k", "-maxrate", f"{int(kb * 1.5)}k", "-bufsize", f"{kb * 2}k", "-g", "96"]
                cmd += ["-tag:v", "hvc1", "-profile:v", "main"] if hevc else ["-profile:v", "high"]
                cmd += ["-c:a", "aac", "-ac", "2", "-b:a", qual[3], "-sn", "-dn"]
            if qname != "orig" and a_idx is not None:
                cmd += ["-af", "aresample=async=1:first_pts=0"]
            cmd += ["-movflags", "frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "1000000", "-f", "mp4", "pipe:1"]
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as e:
                return self._send(500, str(e).encode(), "text/plain")
            _TRANSCODES[tok] = proc
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Duration", str(info.get("dur") or 0))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            App._streaming = getattr(App, "_streaming", 0) + 1
            try:
                while True:
                    chunk = proc.stdout.read(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    App._remote_seen = time.time()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                App._streaming = max(0, getattr(App, "_streaming", 1) - 1)
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                if _TRANSCODES.get(tok) is proc:
                    _TRANSCODES.pop(tok, None)

        def _stream(self, q):
            """A video file from the library, with seeking (HTTP ranges), for a player on the phone."""
            target = (q.get("p") or [""])[0]
            if not self._authed(q):
                return self._send(403, b"", "text/plain")
            if (not target or Path(target).suffix.lower() not in VIDEO_EXT or not _known_path(app, target)
                    or not os.path.isfile(target)):
                return self._send(404, b"", "text/plain")
            size = os.path.getsize(target)
            start, end, code = 0, size - 1, 200
            m = re.match(r"^bytes=(\d*)-(\d*)$", (self.headers.get("Range") or "").strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", STREAM_MIME.get(Path(target).suffix.lower(), "application/octet-stream"))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            App._streaming = getattr(App, "_streaming", 0) + 1
            try:
                with open(target, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(1 << 20, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass                                          # the player seeked elsewhere or was closed
            finally:
                App._streaming -= 1
                App._remote_seen = time.time()
            self.close_connection = True

        def do_POST(self):
            App._remote_seen = time.time()
            u = urllib.parse.urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            if n > (524288 if u.path == "/remote/wifi_play" else 65536):
                return self._send(413, {"error": "too big"}, "")
            try:
                a = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(a, dict):
                    a = {}
            except ValueError:
                a = {}
            name = u.path.rsplit("/", 1)[-1]
            dev = str(a.get("device") or "Phone")[:60]
            if name == "wifi_pair":
                if not lan_address(self.client_address[0]):
                    return self._send(403, {}, "")
                state = _trust_request(app, a.get("key"), dev, desktop=True)
                pending = _TRUSTQ.get("sync:"+str(a.get("key")))
                if pending:
                    state["request"] = pending["id"]
                return self._send(200, state, "")
            if name == "wifi_pair_status":
                request = a.get("request")
                pending = next((p for p in list(_TRUSTQ.values()) if p.get("desktop") and p["id"]==request), None)
                state = pending["state"] if pending and time.time()-pending["t"]<180 else "expired"
                return self._send(200, {"state":state}, "")
            if name in ("wifi_probe", "wifi_join"):
                background = getattr(App, "_background", False)
                busy = PLAYBACK.active() or (ROOM and not ROOM.stop.is_set())
                mode = "start" if background else "busy" if busy else "ready" if _find_vlc() else "missing"
                out = WIFI.handshake(name, a, self.client_address[0], _sync_tokens(app.store.config),
                                     mode, lambda: _spawn(_self_cmd("--from-phone", "--replace")),
                                     self.connection.getsockname()[0])
                return self._send(200, out, "")
            if name == "trust_request":
                return self._send(200, _trust_request(app, a.get("key"), dev), "")
            if name == "trust_status":
                return self._send(200, _trust_status(app, a.get("key")), "")
            if name == "trust_code":
                return self._send(200, _trust_code(app, a.get("key"), a.get("code"), dev), "")
            if name == "pair_start":
                return self._send(200, _remote_pair_start(app, dev), "")
            if name == "pair":
                return self._send(200, _remote_pair(app, a.get("code"), dev), "")
            if not self._authed():
                ticket = self.headers.get("X-MG-Token") or ""
                tokens = app.store.config.get("remoteTokens") or {}
                if name in ("clock", "stream_url") and WIFI.authorize(
                        ticket, self.client_address[0], tokens, a.get("path"), clock=name=="clock"):
                    if name == "clock":
                        if a.get("leave"):
                            return self._send(200, WIFI.leave(ticket), "")
                        return self._send(200, _sync_clock(ticket, a), "")
                    return self._send(200, self._cmd("stream_url", {"path":a["path"], "original":True}), "")
                return self._send(401, {"error": "not paired", "unpaired": True}, "")
            try:
                out = self._cmd(name, a)
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {e}"}
            self._send(200, out, "")

        def _cmd(self, name, a):
            tv = RELAY.tv_on()
            if name == "watch":
                end = time.time() + 25
                while time.time() < end and getattr(App, "_remote_srv", None) is not None:
                    time.sleep(0.5)
                return {"ok": getattr(App, "_remote_srv", None) is not None}
            if name == "ping":
                if a.get("look"):
                    _set_look(app, a.get("look"), a.get("lookT"), self.headers.get("X-MG-Token") or a.get("device"))
                return {"ok": True, "tv": tv, "background": bool(getattr(App, "_background", False)), "name": socket.gethostname(), "version": VERSION,
                        "shellRev": REMOTE_SHELL_REV, "apk": APK_URL, "homeRev": _home_rev()}
            if name == "key":
                keys = a.get("keys") if isinstance(a.get("keys"), list) else [a.get("k")]
                for k in keys[:30]:
                    if k:
                        RELAY.push({"type": "key", "k": str(k)[:200]})
                return {"ok": True, "tv": tv}
            if name in ("open", "trailer"):
                RELAY.push({"type": name, "id": a.get("id")})
                return {"ok": True, "tv": tv}
            if name == "library":
                if tv:
                    r = RELAY.ask({"type": "export"})
                    if r:
                        return r
                return _export_lib(app)                           # no TV window (background mode): build it here
            if name == "quit_app":                                # the phone's "Close Movie Guide on the PC"
                RELAY.push({"type": "toast", "text": "Closing - asked from the phone"})
                if getattr(App, "_background", False):
                    threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
                else:
                    threading.Thread(target=lambda: (time.sleep(0.6), app.quit()), daemon=True).start()
                return {"ok": True}
            if name == "open_tv":
                # running in the background for the phone: open the real Movie Guide window on the TV instead
                if getattr(App, "_background", False):
                    _spawn(_self_cmd("--from-phone", "--replace"))
                    return {"ok": True, "switching": True}
                return {"ok": True}
            if name == "episodes":
                more = [p for p in (a.get("paths") or [])[:20] if isinstance(p, str) and _known_path(app, p)]
                out = app.episodes({"path": a["path"], "paths": more, "title": a.get("title") or ""})
                out["lastWatched"] = (app.store.config.get("lastWatched") or {}).get(a["path"])
                return out
            if name == "season":
                return app.season({"imdbID": a["imdbID"], "season": a["season"]})
            if name == "play":
                target = a.get("play") or a.get("path")
                if not target or not _known_path(app, target):
                    return {"ok": False, "error": "That file isn't in your library."}
                r = app.play({"play": target, "path": a.get("path") or target, "start": a.get("start")})
                if a.get("show") and r.get("ok") is not False:
                    app.set_last({"show": a["show"], "path": target})
                    RELAY.push({"type": "lastw", "lastWatched": app.store.config.get("lastWatched", {})})
                return r
            if name == "rate":
                out = app.rate({k: a.get(k) for k in ("key", "who", "rating", "imdbID", "title")})
                RELAY.push({"type": "ratings", "data": out, "key": a.get("key"), "who": a.get("who"), "rating": a.get("rating"),
                            "title": a.get("title")})
                return out
            if name == "ratings":
                return app.ratings()
            if name in ("wifi_list", "wifi_apply", "wifi_status", "wifi_play"):
                key = self.headers["X-MG-Token"]
                WIFI.prune(app.store.config.get("remoteTokens") or {})
                if name == "wifi_list":
                    return _sync_list(key, a.get("saved") or [])
                port = self.server.server_address[1]
                if name == "wifi_play":
                    return _sync_play(app, key, port, a)
                if name == "wifi_apply":
                    if not a["ids"]:
                        return _stop_group(key, port)
                    current = PLAYBACK.current(app)
                    if current.get("path"):
                        selection = dict(a, path=current["path"], start=current.get("time"))
                        if ROOM and ROOM.owner == key and ROOM.live:
                            selection["paths"] = ROOM.files[ROOM.index:]
                            selection["shows"] = ROOM.shows[ROOM.index:]
                        return _sync_play(app, key, port, selection)
                    result = WIFI.apply(key, a["ids"], port)
                    if not result.get("errors") and not result.get("error"):
                        with WIFI.lock:
                            for m in WIFI.members.values():
                                if m["key"] == key:
                                    m["pending"] = a["ids"]
                    return result
                return WIFI.status(key)
            if name == "receiver":
                return PLAYBACK.receive(self.headers["X-MG-Token"], a.get("device","Device"))
            if name == "clock":
                return _shared_clock(app, a)
            if name == "vlc":
                return app.vlc(a)
            if name == "mouse":
                return _mouse(a)
            if name == "stream_url":
                target = a.get("path") or ""
                if not target or Path(target).suffix.lower() not in VIDEO_EXT or not _known_path(app, target):
                    return {"ok": False, "error": "That file can't be streamed."}
                if a.get("show"):
                    app.set_last({"show": a["show"], "path": target})
                    RELAY.push({"type": "lastw", "lastWatched": app.store.config.get("lastWatched", {})})
                tok = self.headers.get("X-MG-Token") or ""
                url = "/remote/stream/" + urllib.parse.quote(os.path.basename(target)) + "?" + urllib.parse.urlencode({"t": tok, "p": target})
                if a.get("original"):
                    return {"ok":True, "url":url}
                ff = _ffmpeg()
                if not ff and os.name == "nt":
                    _ffmpeg_get(automatic=True)
                    ff = _ffmpeg()
                small = ("/remote/small/" + urllib.parse.quote(Path(target).stem) + ".mp4?" + urllib.parse.urlencode({"t": tok, "p": target})) if ff else ""
                pr = _probe(target) if ff else {}
                # the phone can't play the file's own sound (AC3, DTS, TrueHD...) or would pick a non-English track
                fix = bool(ff) and (pr.get("acodec") not in ("", "aac", "mp3", "opus", "vorbis", "flac") or pr.get("afirst") is False)
                return {"ok": True, "url": url, "small": small, "dur": pr.get("dur") or 0, "fixAudio": fix,
                        "hevc": bool(ff) and bool(_encoder(ff, True)), "hdr": bool(pr.get("hdr")),
                        "tracks": pr.get("tracks") or [], "audio": pr.get("audio"), "subs": _sub_list(target, pr),
                        "ffmpeg": bool(ff), "installing": not ff and _FFGET["state"] in ("busy", "done"), "mime": STREAM_MIME.get(Path(target).suffix.lower(), "video/*"),
                        "size": os.path.getsize(target) if os.path.isfile(target) else 0}
            if name == "seekpoint":                               # "Original" (picture copied as-is) can only start on a keyframe
                target = a.get("path") or ""
                ff = _ffmpeg()
                if not ff or not target or not _known_path(app, target):
                    return {"t": a.get("t") or 0}
                return {"t": _keyframe_before(ff, target, float(a.get("t") or 0))}
            if name == "ffmpeg_get":                              # set up "data saver": download ffmpeg once
                return _ffmpeg_get()
            if name == "ffmpeg_state":
                return dict(_FFGET, ready=bool(_ffmpeg()))
            if name == "queue":
                return app.queue({k: a.get(k) for k in ("op", "items", "next", "path", "paths", "by", "to")})
            if name == "queue_play":
                return app.queue_play({"mode": a.get("mode")})
            return {"error": "unknown command"}

    return R


STREAM_MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mkv": "video/x-matroska", ".webm": "video/webm", ".avi": "video/x-msvideo",
               ".mov": "video/quicktime", ".wmv": "video/x-ms-wmv", ".mpg": "video/mpeg", ".mpeg": "video/mpeg", ".ts": "video/mp2t",
               ".m2ts": "video/mp2t", ".flv": "video/x-flv"}
MOUSE_BTN = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


def _mouse(a):
    """Phone touchpad -> the PC's mouse. dx/dy: move (pixels, Windows' pointer speed applies); sc / hs: scroll
    (120 = one notch; up / right positive); btn + act: "click" | "down" | "up" | "double"."""
    if os.name != "nt":
        return {"ok": False, "error": "The touchpad only works on Windows."}
    import ctypes
    u = ctypes.windll.user32
    clamp = lambda v, m: max(-m, min(m, int(v or 0)))
    dx, dy = clamp(a.get("dx"), 4000), clamp(a.get("dy"), 4000)
    if dx or dy:
        u.mouse_event(0x0001, dx, dy, 0, 0)
    sc, hs = clamp(a.get("sc"), 2400), clamp(a.get("hs"), 2400)
    if sc:
        u.mouse_event(0x0800, 0, 0, sc, 0)
    if hs:
        u.mouse_event(0x1000, 0, 0, hs, 0)
    b = MOUSE_BTN.get(a.get("btn"))
    if b:
        act = a.get("act") or "click"
        for _ in range(2 if act == "double" else 1):
            if act in ("down", "click", "double"):
                u.mouse_event(b[0], 0, 0, 0, 0)
            if act in ("up", "click", "double"):
                u.mouse_event(b[1], 0, 0, 0, 0)
    return {"ok": True}


def _quality(it):
    """Same tags as the TV's copy picker: 4K / 1080p / 720p / SD, DVD, Remux, HDR."""
    s = (it.get("path") or "") + " " + (it.get("name") or "")
    q = []
    if re.search(r"2160p|\b4k\b|\buhd\b", s, re.I): q.append("4K")
    elif re.search(r"1080[pi]", s, re.I): q.append("1080p")
    elif re.search(r"720p", s, re.I): q.append("720p")
    elif re.search(r"480p|576p|dvdrip|xvid|divx", s, re.I): q.append("SD")
    if re.search(r"VIDEO_TS|\.vob\b", s, re.I): q.append("DVD")
    if re.search(r"remux", s, re.I): q.append("Remux")
    if re.search(r"\bhdr|dolby.?vision|\bdv\b", s, re.I): q.append("HDR")
    return q


def _export_lib(app):
    """The library the way the TV shows it (copies of one title grouped, your own titles and covers), for the phone
    when Movie Guide's window isn't open."""
    cfg, lib = app.store.config, app.lib
    scans = app.store.cache["scans"]
    reviewed = set(cfg.get("reviewed") or [])
    mixed = [os.path.normcase(p).rstrip("\\/") for l in app.libs() if l.get("kind") == "mixed" for p in l["paths"] if p not in reviewed]
    items, seen = [], set()
    for l in app.libs():
        for p in l["paths"]:
            if p in seen:
                continue
            seen.add(p)
            for i in scans.get(p) or []:
                try:
                    items.append(lib.with_custom(lib.resolve(i)))
                except Exception:
                    pass
    groups = {}
    for it in items:
        d = it.get("data") or {}
        k = ("g:" + d["imdbID"]) if d.get("imdbID") else ("i:" + it["id"])
        groups.setdefault(k, []).append(it)
    qr = lambda it: (lambda q: 4 if "4K" in q else 3 if "1080p" in q else 2 if "720p" in q else 1 if ("SD" in q or "DVD" in q) else 0)(_quality(it))
    cov = _covers(app)
    titles = cfg.get("titles") or {}
    ok = lambda x: x if x and x != "N/A" else ""
    size = lambda b: "" if not b else (f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{round(b / 1e6)} MB")
    out = []
    for k, arr in groups.items():
        arr.sort(key=lambda a: (-qr(a), -(a.get("size") or 0), a.get("path") or ""))
        rep_, d = arr[0], arr[0].get("data") or {}
        in_mixed = all(any(os.path.normcase(a.get("path") or "").startswith(m) for m in mixed) for a in arr) if mixed else False
        if in_mixed and not d and rep_.get("status") in ("missing", "error"):
            continue                                       # unidentified junk from a downloads folder
        iid = d.get("imdbID")
        poster = None
        if iid and (d.get("posterUrl") or iid in cov["covers"]):
            r = cov["coverRev"].get(iid)
            poster = f"/poster/{iid}_M.jpg" + (f"?c={r}" if r else "")
        out.append({"id": k, "type": "series" if rep_.get("type") == "series" else "movie",
                    "title": titles.get(k) or d.get("Title") or rep_.get("title"), "year": d.get("Year") or rep_.get("year") or "",
                    "poster": poster, "imdbID": iid, "imdb": d.get("imdb"), "rt": d.get("rt"), "mc": d.get("mc"),
                    "genre": ok(d.get("Genre")), "plot": ok(d.get("Plot")), "rated": ok(d.get("Rated")), "runtime": ok(d.get("Runtime")),
                    "actors": ok(d.get("Actors")), "seasons": d.get("totalSeasons"), "added": max((a.get("added") or 0) for a in arr),
                    "path": rep_.get("path"),
                    "copies": [{"path": c.get("path"), "play": c.get("play"), "label": " · ".join([*_quality(c), size(c.get("size"))]).strip(" ·")} for c in arr]})
    r = app.ratings()
    pls = [{"id": p.get("id"), "name": p.get("name"), "hue": p.get("hue"), "items": [i.get("key") for i in p.get("items") or []]}
           for p in cfg.get("playlists") or []]
    return {"items": out, "raters": r["raters"], "ratings": r["ratings"], "tab": "movie", "playlists": pls,
            "background": bool(getattr(App, "_background", False))}


def _known_path(app, target):
    """Only play files that live inside one of your library folders."""
    t = os.path.normcase(os.path.abspath(target))
    roots = [os.path.normcase(os.path.abspath(p)) for lib in app.libs() for p in lib.get("paths", [])]
    return any(t == r or t.startswith(r.rstrip("\\/") + os.sep) for r in roots)



# ---------------------------------------------------------------- phone launcher: start Movie Guide from the phone
# A tiny background copy of this program ("MovieGuide.exe --launcher", started with Windows when switched on in
# Settings). While Movie Guide is closed it answers the phone and starts it on request; while Movie Guide is open
# it stays quiet and just points the phone at the real remote.
LAUNCHER_PORT = 47803
RUN_FILE = DATA_DIR / "running.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "MovieGuidePhoneLauncher"


def _self_cmd(*extra):
    """The command that starts this program (the exe, or Python + this script when run from source)."""
    if FROZEN:
        return [sys.executable, *extra]
    py = Path(sys.executable)
    if os.name == "nt" and py.with_name("pythonw.exe").exists():
        py = py.with_name("pythonw.exe")                        # no console window
    return [str(py), str(Path(__file__).resolve()), *extra]


def _spawn(cmd):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"                  # a fresh copy of the exe, not a child of this one
    return subprocess.Popen(cmd, cwd=str(HERE), env=env, close_fds=True,
                            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _build_id():
    """Changes whenever the program itself changes (a new exe, or edited source files)."""
    try:
        f = sys.executable if FROZEN else __file__
        return str(int(os.path.getmtime(f)))
    except OSError:
        return ""


def _write_running(local_port):
    """Tell the launcher that Movie Guide is open (and where its phone remote is)."""
    srv = getattr(App, "_remote_srv", None)
    try:
        save_json(RUN_FILE, {"pid": os.getpid(), "port": local_port, "remotePort": srv.server_address[1] if srv else None,
                             "background": bool(getattr(App, "_background", False))})
    except Exception:
        pass


# ---------------------------------------------------------------- share ratings & playlists between PCs
# Pick a folder every PC can reach (a NAS share like \\glados\...). Each PC keeps a "ledger": every shared thing
# (one person's rating of one title, one playlist, the pinned list, a renamed title, a pinned episode, a show's last
# watched episode) with the time it last changed. The shared file holds the newest version of each; every PC merges
# it in both directions, so a change made while the other PC was off arrives when it next starts. Newest change wins.
SYNC_FILE = "MovieGuide-shared.json"
SYNC_TOMB_DAYS = 120                                    # forget deletions after this long


def _sync_flat(cfg):
    """config -> {entry: value} plus {entry: time it says it changed}, for the shared parts only."""
    f, hint = {}, {}
    for rk, e in (cfg.get("myRatings") or {}).items():
        for who, r in (e.get("by") or {}).items():
            f[f"rate|{rk}|{who}"] = r
            hint[f"rate|{rk}|{who}"] = e.get("t") or 1
        f[f"rmeta|{rk}"] = {"imdbID": e.get("imdbID"), "title": e.get("title")}
    for pl in cfg.get("playlists") or []:
        f["pl|" + pl["id"]] = pl
        hint["pl|" + pl["id"]] = pl.get("created") or 1
    f["pinCards"] = list(cfg.get("pinCards") or [])
    if cfg.get("raters"):
        f["raters"] = list(cfg["raters"])
    for k, v in (cfg.get("titles") or {}).items():
        f["title|" + k] = v
    for k, v in (cfg.get("pins") or {}).items():
        f["epin|" + k] = v
        hint["epin|" + k] = (v or {}).get("t") or 1
    for k, v in (cfg.get("lastWatched") or {}).items():
        f["lastw|" + k] = v
        hint["lastw|" + k] = (v or {}).get("t") or 1
    for k, v in (cfg.get("remoteTokens") or {}).items():       # a phone paired with one PC works with all of them
        f["phone|" + k] = v
        hint["phone|" + k] = (v or {}).get("t") or 1
    return f, hint


def _sync_unflat(cfg, flat):
    """Write the shared entries back into config (only the shared keys are touched)."""
    rs, meta = {}, {}
    old_r = cfg.get("myRatings") or {}
    for k, v in flat.items():
        if k.startswith("rate|"):
            rk, who = k[5:].rsplit("|", 1)
            rs.setdefault(rk, {})[who] = v
        elif k.startswith("rmeta|"):
            meta[k[6:]] = v or {}
    my = {}
    for rk, by in rs.items():
        e = dict(old_r.get(rk) or {})
        e.update(by=by, imdbID=(meta.get(rk) or {}).get("imdbID") or e.get("imdbID"),
                 title=(meta.get(rk) or {}).get("title") or e.get("title"), t=e.get("t") or int(time.time()))
        e.pop("r", None)
        my[rk] = e
    cfg["myRatings"] = my
    pls = {k[3:]: v for k, v in flat.items() if k.startswith("pl|") and v}
    order = [pl["id"] for pl in cfg.get("playlists") or [] if pl.get("id") in pls]
    order += sorted((i for i in pls if i not in order), key=lambda i: pls[i].get("created") or 0)
    cfg["playlists"] = [pls[i] for i in order]
    cfg["pinCards"] = list(flat.get("pinCards") or [])
    if flat.get("raters"):
        cfg["raters"] = list(flat["raters"])
    cfg["titles"] = {k[6:]: v for k, v in flat.items() if k.startswith("title|")}
    cfg["pins"] = {k[5:]: v for k, v in flat.items() if k.startswith("epin|")}
    cfg["lastWatched"] = {k[6:]: v for k, v in flat.items() if k.startswith("lastw|")}
    # phones: sync only ever ADDS trusted phones. A phone leaves only when someone pressed Forget (a "forgotten"
    # marker), never because another PC (e.g. one still on an older version) simply didn't have it.
    toks = dict(cfg.get("remoteTokens") or {})
    for k, v in flat.items():
        if not k.startswith("phone|") or not v:
            continue
        if isinstance(v, dict) and v.get("forgotten"):
            toks.pop(k[6:], None)
        else:
            toks[k[6:]] = v
    cfg["remoteTokens"] = toks


class _SyncLock:
    """A lock file next to the shared file, so two PCs never write it at the same moment."""
    def __init__(self, folder, name=None):
        self.f = Path(folder) / ((name or SYNC_FILE) + ".lock")

    def __enter__(self):
        t0 = time.time()
        while True:
            try:
                fd = os.open(str(self.f), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, socket.gethostname().encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.f.stat().st_mtime > 15:      # left behind by a PC that went off mid-write
                        self.f.unlink()
                        continue
                except OSError:
                    pass
                if time.time() - t0 > 8:
                    raise TimeoutError("the shared folder is busy")
                time.sleep(0.15)

    def __exit__(self, *a):
        try:
            self.f.unlink()
        except OSError:
            pass


class Sync:
    def __init__(self, app):
        self.app = app
        self.status = {"on": False}
        self.mtime = None
        self.kick = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def folder(self):
        d = self.app.store.config.get("syncDir")
        return Path(d) if d else None

    def _loop(self):
        last_pull = 0
        while True:
            self.kick.wait(1.5)
            self.kick.clear()
            d = self.folder()
            if not d:
                self.status = {"on": False}
                continue
            try:
                changed = self._local_changes()
                f = d / SYNC_FILE
                mt = f.stat().st_mtime_ns if f.exists() else None
                if changed or mt != self.mtime or time.time() - last_pull > 60:
                    self._merge(d)
                    last_pull = time.time()
                self.status.update(on=True, ok=True, error="", folder=str(d))
            except Exception as e:
                self.status.update(on=True, ok=False, folder=str(d),
                                   error=f"Can't reach {d}: {e}" if not isinstance(e, TimeoutError) else str(e))

    def _local_changes(self):
        """Stamp anything that changed on this PC since last time with the time now."""
        st = self.app.store
        with st.lock:
            cfg = st.config
            # remoteTokens must be here too: without it every trusted phone looked "deleted on this PC" to the
            # ledger, so the next sync wiped it and the phone had to ask for a code again
            part = {k: cfg.get(k) for k in ("myRatings", "playlists", "pinCards", "raters", "titles", "pins", "lastWatched",
                                            "remoteTokens")}
            flat, hint = _sync_flat(json.loads(json.dumps(part)))   # copies: later edits mustn't change the ledger too
            led = cfg.setdefault("syncLedger", {})
            first = not cfg.get("syncInit")
            now, changed = time.time(), False
            for k, v in flat.items():
                cur = led.get(k)
                if cur is None or cur[0] != v:
                    led[k] = [v, (hint.get(k, 1) if first else now)]
                    changed = True
            forgot = cfg.get("forgotPhones") or {}
            for k, cur in list(led.items()):
                if k.startswith("phone|"):
                    if k not in flat and k[6:] in forgot and not (isinstance(cur[0], dict) and cur[0].get("forgotten")):
                        led[k] = [{"forgotten": int(now)}, now]   # Forget pressed on this PC
                        changed = True
                    continue                                   # otherwise never mark a phone deleted
                if k not in flat and cur[0] is not None:
                    led[k] = [None, now]                       # deleted here
                    changed = True
            if first:
                cfg["syncInit"] = True
                changed = True
            if changed:
                st.dirty = True
            return changed

    def _merge(self, d):
        """Newest of each entry, from this PC and the shared file, ends up in both."""
        st, host = self.app.store, socket.gethostname()
        with _SyncLock(d):
            f = d / SYNC_FILE
            remote = load_json(f, {}) if f.exists() else {}
            rled = remote.get("ledger") or {}
            with st.lock:
                led = st.config.setdefault("syncLedger", {})
                merged = dict(rled)
                for k, (v, t) in led.items():
                    r = merged.get(k)
                    if k.startswith("phone|") and r is not None and (v is None) != (r[0] is None):
                        if v is not None:
                            merged[k] = [v, max(t, r[1]) + 1]      # trusted beats an older PC's blank delete
                        continue
                    if r is None or t > r[1]:
                        merged[k] = [v, t]
                cut = time.time() - SYNC_TOMB_DAYS * 86400
                merged = {k: e for k, e in merged.items() if e[0] is not None or e[1] > cut}
                pcs = dict(remote.get("pcs") or {})
                if merged != rled or host not in pcs:
                    pcs[host] = {"t": int(time.time()), "version": VERSION}
                    tmp = d / f"{SYNC_FILE}.{host}.tmp"
                    tmp.write_text(json.dumps({"v": 1, "ledger": merged, "pcs": pcs}, ensure_ascii=False), encoding="utf-8")
                    os.replace(tmp, f)
                self.mtime = f.stat().st_mtime_ns
                self.status["pcs"] = pcs
                # bring this PC up to date
                mine = {k: v for k, (v, t) in led.items() if v is not None}
                theirs = {k: v for k, (v, t) in merged.items() if v is not None}
                st.config["syncLedger"] = merged
                if theirs != mine:
                    _sync_unflat(st.config, json.loads(json.dumps(theirs)))
                    st.dirty = True
                    got = True
                else:
                    got = False
                self.status["at"] = int(time.time())
        if got:
            RELAY.push({"type": "synced"})                      # the TV page reloads ratings, playlists, pins...
        return got


# ------------------------------------------------------------------ sharing the library itself between PCs
LIB_FILE = "MovieGuide-library.json"


def _ov_name(path):
    """A file/folder's name, which is the same on every PC even when the drive letter or share path isn't."""
    return re.split(r"[\\/]+", str(path or "").rstrip("\\/"))[-1].lower()


class LibShare:
    """Along with ratings and playlists, PCs that share a folder share what they've worked out about the library:
    which IMDb title each movie/show is (the lookups and your Fix match choices), the details downloaded for it,
    the posters and your own cover art. A new PC gets the lot from the others instead of looking everything up
    again, and anything it can't find itself, another PC may already have."""
    EVERY = 60

    def __init__(self, app):
        self.app = app
        self.kick = threading.Event()
        self.mtime = None
        self.status = {}
        threading.Thread(target=self._loop, daemon=True).start()

    @staticmethod
    def fetch_poster(store, path):
        d = store.config.get("syncDir")
        if not d:
            return None
        try:
            src = Path(d) / "posters" / path.name
            if src.exists() and src.stat().st_size > 500:
                tmp = path.with_suffix(".part")
                shutil.copyfile(src, tmp)
                os.replace(tmp, path)
                return path
        except OSError:
            pass
        return None

    def _loop(self):
        time.sleep(6)                                    # let the library open first
        while True:
            d = self.app.store.config.get("syncDir")
            if d:
                try:
                    self.run(Path(d))
                    self.status = {"ok": True, "at": int(time.time())}
                except Exception as e:
                    self.status = {"ok": False, "error": str(e)}
            self.kick.wait(self.EVERY)
            self.kick.clear()

    def run(self, d):
        st = self.app.store
        new_ids, changed = set(), False
        f = d / LIB_FILE
        with st.lock:
            sig = hashlib.sha1(json.dumps([st.cache["lookup"], {k: (v or {}).get("fetched") for k, v in st.cache["titles"].items()},
                                           st.config["overrides"]], sort_keys=True).encode()).hexdigest()
        try:
            mt = f.stat().st_mtime_ns
        except OSError:
            mt = None
        if mt is not None and mt == self.mtime and sig == getattr(self, "sig", None):
            got_p, got_c = self._posters(d), self._covers(d)
            if got_p or got_c:
                RELAY.push({"type": "libshared", "rescan": False, "posters": sorted(got_p)[:800], "covers": bool(got_c)})
            return
        with _SyncLock(d, LIB_FILE):
            shared = load_json(f, {}) if f.exists() else {}
            slk, sti, sov = shared.get("lookup") or {}, shared.get("titles") or {}, shared.get("ov") or {}
            now = time.time()
            with st.lock:
                lk, ti = st.cache["lookup"], st.cache["titles"]
                recheck = getattr(st, "recheck", set())
                # 1) theirs -> mine: a match this PC hasn't got (or couldn't find), and details it lacks
                for k, iid in slk.items():
                    if iid and not lk.get(k) and k not in recheck:
                        lk[k] = iid
                        changed = True
                        new_ids.add(iid)
                for iid, dt in sti.items():
                    mine = ti.get(iid)
                    if not isinstance(dt, dict):
                        continue
                    if mine is None or (dt.get("fetched") or 0) > (mine.get("fetched") or 0) or \
                            (dt.get("posterUrl") and not mine.get("posterUrl")):
                        ti[iid] = dict(mine or {}, **dt)
                        changed = True
                        new_ids.add(iid)
                # Fix match choices: newest wins, by file/folder name
                led = st.cache.setdefault("ovLedger", {})
                seen = st.cache.setdefault("ovSeen", {})
                cur = {_ov_name(p): iid for p, iid in st.config["overrides"].items() if iid}
                for n, iid in cur.items():
                    if (led.get(n) or [None])[0] != iid:
                        led[n] = [iid, now]
                for n in list(seen):
                    if n not in cur and (led.get(n) or [None])[0] is not None:
                        led[n] = [None, now]               # un-fixed here
                for n, e in sov.items():
                    if isinstance(e, list) and len(e) == 2 and (n not in led or e[1] > led[n][1]):
                        if (led.get(n) or [None])[0] != e[0]:
                            changed = True
                            if e[0]:
                                new_ids.add(e[0])
                        led[n] = e
                        if e[0] is None:                  # un-fixed on another PC: drop it here too
                            for p in [p for p in st.config["overrides"] if _ov_name(p) == n]:
                                st.config["overrides"].pop(p, None)
                st.cache["ovSeen"] = {n: 1 for n in cur if (led.get(n) or [None])[0]}
                st.cache["sharedOv"] = {n: e[0] for n, e in led.items() if e[0]}
                # 2) mine -> theirs
                out_lk = dict(slk)
                for k, iid in lk.items():
                    if k not in out_lk or (iid and not out_lk[k]):
                        out_lk[k] = iid
                out_ti = dict(sti)
                for iid, dt in ti.items():
                    o = out_ti.get(iid)
                    if o is None or (dt.get("fetched") or 0) > (o.get("fetched") or 0) or (dt.get("posterUrl") and not o.get("posterUrl")):
                        out_ti[iid] = dt
                out_ov = {n: e for n, e in led.items() if e[0] or e[1] > now - SYNC_TOMB_DAYS * 86400}
                if changed:
                    st.touch()
            if out_lk != slk or out_ti != sti or out_ov != sov:
                tmp = d / f"{LIB_FILE}.{socket.gethostname()}.tmp"
                tmp.write_text(json.dumps({"v": 1, "lookup": out_lk, "titles": out_ti, "ov": out_ov}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, f)
            self.mtime = f.stat().st_mtime_ns if f.exists() else None
        with st.lock:
            self.sig = hashlib.sha1(json.dumps([st.cache["lookup"], {k: (v or {}).get("fetched") for k, v in st.cache["titles"].items()},
                                                st.config["overrides"]], sort_keys=True).encode()).hexdigest()
        posters = self._posters(d)
        covers = self._covers(d)
        if changed or posters or covers:
            RELAY.push({"type": "libshared", "rescan": bool(changed), "posters": sorted(posters)[:800], "covers": bool(covers)})

    def _posters(self, d):
        """Both ways: every poster one PC has downloaded, the others get (the big full-screen ones stay put)."""
        sd = d / "posters"
        sd.mkdir(exist_ok=True)
        mine = {p.name for p in POSTER_DIR.glob("*.jpg") if not p.stem.endswith("_H")}
        theirs = {p.name for p in sd.glob("*.jpg")}
        got, budget = set(), 400                          # a few hundred a minute: a new PC catches up without a long stall
        for n in sorted(theirs - mine):
            if budget <= 0:
                break
            try:
                if (sd / n).stat().st_size > 500:
                    tmp = POSTER_DIR / (n + ".part")
                    shutil.copyfile(sd / n, tmp)
                    os.replace(tmp, POSTER_DIR / n)
                    got.add(n.split("_")[0].split(".")[0])
                    budget -= 1
            except OSError:
                pass
        for n in sorted(mine - theirs):
            if budget <= 0:
                break
            try:
                tmp = sd / (n + f".{socket.gethostname()}.part")
                shutil.copyfile(POSTER_DIR / n, tmp)
                os.replace(tmp, sd / n)
                budget -= 1
            except OSError:
                pass
        return got

    def _covers(self, d):
        """Your own cover art (C:\\MovieGuide\\custom posters): the newest picture for each title wins everywhere."""
        sd = d / "custom posters"
        sd.mkdir(exist_ok=True)
        CUSTOM_POSTER_DIR.mkdir(parents=True, exist_ok=True)
        def pics(folder):
            out = {}
            for p in folder.iterdir():
                if p.suffix.lower() in COVER_EXTS and re.match(r"^tt\d+$", p.stem):
                    out[p.stem] = p
            return out
        mine, theirs, got = pics(CUSTOM_POSTER_DIR), pics(sd), False
        rev = self.app.store.config.setdefault("coverRev", {})
        for iid in set(mine) | set(theirs):
            a, b = mine.get(iid), theirs.get(iid)
            try:
                if b and (not a or b.stat().st_mtime > a.stat().st_mtime + 2):
                    if a:
                        a.unlink()
                    dst = CUSTOM_POSTER_DIR / b.name
                    shutil.copyfile(b, dst)
                    os.utime(dst, (b.stat().st_mtime, b.stat().st_mtime))
                    rev[iid] = int(time.time())
                    got = True
                elif a and (not b or a.stat().st_mtime > b.stat().st_mtime + 2):
                    if b:
                        b.unlink()
                    dst = sd / a.name
                    shutil.copyfile(a, dst)
                    os.utime(dst, (a.stat().st_mtime, a.stat().st_mtime))
            except OSError:
                pass
        if got:
            self.app.store.touch()
        return got


def _sync_settings(self, a=None):
    """{"browse": true} / {"path": ...} share with other PCs through this folder; {"off": true} stop; {"now": true}."""
    a = a or {}
    if a.get("off"):
        with self.store.lock:
            self.store.config.pop("syncDir", None)
            self.store.touch()
    elif a.get("browse") or a.get("path"):
        typed = (a.get("path") or "").strip().strip('"').strip()
        if typed and not a.get("browse"):              # a new folder inside a share that exists: make it
            t = os.path.normpath(typed.replace("/", "\\") if typed.startswith("//") else typed)
            try:
                if not os.path.isdir(t) and os.path.isdir(os.path.dirname(t)):
                    os.makedirs(t, exist_ok=True)
            except OSError:
                pass
        path, err = self._resolve_path(a)
        if err:
            return dict(_sync_state(self), error=err)
        if not path:
            return _sync_state(self)
        try:                                              # can this PC write there?
            probe = Path(path) / f".movieguide-test-{socket.gethostname()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as e:
            return dict(_sync_state(self), error=f"Movie Guide can't save files in {path}: {e.strerror or e}")
        with self.store.lock:
            if self.store.config.get("syncDir") != path:
                self.store.config["syncDir"] = path
                self.store.config["syncInit"] = False         # joining: what's already shared wins where both have something
                self.store.config["syncLedger"] = {}
            self.store.touch()
    App.sync.kick.set()
    if getattr(App, "libshare", None):
        App.libshare.kick.set()
    if a.get("now") or a.get("browse") or a.get("path"):
        time.sleep(2)
    return _sync_state(self)


def _sync_state(self):
    st = dict(App.sync.status) if getattr(App, "sync", None) else {"on": False}
    st["folder"] = self.store.config.get("syncDir") or ""
    st["me"] = socket.gethostname()
    return st


App.sync_settings = _sync_settings


def _close_other_copy():
    """--replace (used by "Movie Guide.bat"): close a Movie Guide that's already open, so the copy being tested is
    the one you see (and the one the phone talks to)."""
    try:
        port = int(json.loads(RUN_FILE.read_text(encoding="utf-8"))["port"])
        socket.create_connection(("127.0.0.1", port), timeout=0.6).close()
    except Exception:
        return
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}", headers={"Content-Type": "application/json"})
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3).read()
    except Exception:
        pass
    for _ in range(50):                                   # wait until it's gone (and has let go of the phone port)
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            time.sleep(0.1)
        except OSError:
            break
    time.sleep(0.6)


def _main_status():
    try:
        d = json.loads(RUN_FILE.read_text(encoding="utf-8"))
        socket.create_connection(("127.0.0.1", int(d["port"])), timeout=0.6).close()
    except Exception:
        return {"running": False}
    return {"running": True, "remotePort": d.get("remotePort")}


def _launcher_hello(timeout=0.8):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{LAUNCHER_PORT}/remote/hello", timeout=timeout) as r:
            d = json.loads(r.read().decode())
            return d if d.get("launcher") else None
    except Exception:
        return None


def _launcher_quit():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        opener.open(urllib.request.Request(f"http://127.0.0.1:{LAUNCHER_PORT}/remote/quit_launcher", data=b"{}",
                                           method="POST"), timeout=2).read()
    except Exception:
        pass


def _launcher_autostart(on):
    """Start the launcher with Windows (or stop doing so)."""
    if os.name != "nt":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(_self_cmd("--launcher")))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


def _launcher_wanted(cfg):
    """The helper serves the phone (start Movie Guide from it) and Alexa; it runs if either is switched on."""
    return bool(cfg.get("launcher") or (cfg.get("alexa") or {}).get("on"))


def _launcher_ensure(app):
    """Called when Movie Guide starts: keep the launcher running, and replace one left over from an older version."""
    if not _launcher_wanted(app.store.config):
        return
    def go():
        h = _launcher_hello()
        if h and h.get("version") == VERSION and h.get("build") == _build_id():
            return
        if h:
            _launcher_quit()
            time.sleep(1.0)
        try:
            _launcher_autostart(True)                          # the exe may have moved/updated: keep the entry current
        except Exception:
            pass
        try:
            _spawn(_self_cmd("--launcher"))
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


def _launcher_apply(app):
    """Restart the helper with today's settings (it reads them when it starts), or stop it if nothing needs it."""
    app.store.touch()
    app.store.flush()
    on, err = _launcher_wanted(app.store.config), None
    try:
        _launcher_autostart(on)
    except Exception as e:
        err = f"Couldn't set it to start with Windows: {e}"
    if _launcher_hello():
        _launcher_quit()
        for _ in range(20):
            if not _launcher_hello(0.3):
                break
            time.sleep(0.15)
    if on:
        _spawn(_self_cmd("--launcher"))
    return err


def _launcher_set(self, a):
    a = a or {}
    if "on" in a:
        on = bool(a["on"])
        self.store.config["launcher"] = on
        self.store.touch()
        err = _launcher_apply(self)
        out = _remote_info(self)
        if err:
            out["launcherError"] = err
        return out
    return _remote_info(self)


App.launcher_set = _launcher_set


LAUNCH_PAGE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no"><title>Movie Guide</title>
<style>
:root{--bg:#07080c;--surf:rgba(255,255,255,.045);--surf2:rgba(255,255,255,.08);--line:rgba(255,255,255,.1);--text:#f3f4f8;--mute:#a7acba;--dim:#6f7587;--acc:#ff7a45}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,Roboto,sans-serif}
body{background:radial-gradient(110% 50% at 50% -8%,rgba(255,122,69,.2),transparent 62%),var(--bg)}
body{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:30px;text-align:center;user-select:none}
.logo{width:96px;height:96px;border-radius:28px;background:linear-gradient(135deg,#ff7a45,#ff4f7a);display:grid;place-items:center;box-shadow:0 24px 60px -16px #ff7a45;margin-bottom:22px}
body.go .logo{animation:pulse 1.4s ease-in-out infinite}
@keyframes pulse{50%{transform:scale(1.08);box-shadow:0 30px 70px -12px #ff7a45}}
h1{margin:0 0 6px;font-size:24px}
p{color:var(--mute);margin:0 0 28px;max-width:340px}
button{font:inherit;border:0;border-radius:18px;padding:17px 30px;font-size:17px;font-weight:800;background:var(--acc);color:#111;width:min(340px,100%);transition:transform .15s;box-shadow:0 14px 30px -12px #ff7a45}
button:active{transform:scale(.95)}button:disabled{opacity:.55}
.sub{margin-top:18px;color:var(--dim);font-size:13px;min-height:20px}
.alt{margin-top:26px;background:none;color:var(--mute);font-size:14px;font-weight:600;padding:8px;min-width:0}
.sec{margin-top:12px;background:var(--surf2);color:var(--text);border:1px solid var(--line);box-shadow:none}
.alt{box-shadow:none;width:auto}
.note2{margin-top:10px;color:var(--dim);font-size:12.5px;max-width:300px}
</style></head><body>
<div class="logo"><svg width="44" height="44" viewBox="0 0 24 24" fill="#fff"><path d="M8 5v14l11-7z"/></svg></div>
<h1 id="h">Movie Guide is closed</h1>
<p id="p">Your PC <b id="pc"></b> is on. Start Movie Guide on it from here, or just watch on this phone.</p>
<button id="go">Start Movie Guide on the TV</button>
<button id="phone" class="sec">Watch on this phone</button>
<div class="note2">Watch on this phone: nothing opens on the PC - browse your library and stream to the phone.</div>
<div class="sub" id="sub"></div>
<button class="alt" id="other">Pick another PC</button>
<script>
const $ = s => document.querySelector(s), MG = window.MG || null;
let name = "", token = "";
const get = k => { try { return (MG && MG.get(k)) || localStorage.getItem(k) || ""; } catch (_) { return ""; } };
async function post(n, body) { const r = await fetch("/remote/" + n, {method: "POST", headers: {"Content-Type": "application/json", "X-MG-Token": token}, body: JSON.stringify(body || {})}); return [r.status, await r.json().catch(() => ({}))]; }
function open(rp) { location.href = `http://${location.hostname}:${rp}/remote/ui`; }
async function check() { const [, s] = await post("status"); return s; }
$("#phone").onclick = () => start("phone");
$("#go").onclick = () => start("tv");
async function start(mode) {
  try { MG && MG.vibrate && MG.vibrate(25); } catch (_) {}
  $("#go").disabled = $("#phone").disabled = true; $("#sub").textContent = "";
  const [code, r] = await post("launch", {mode}).catch(() => [0, {}]);
  if (code === 401) { $("#go").disabled = $("#phone").disabled = false; $("#sub").textContent = "This phone isn't paired with this PC yet. Open Movie Guide on the PC once and connect, or turn on Share with other PCs on both PCs so pairing once works everywhere."; return; }
  if (!r.ok) { $("#go").disabled = $("#phone").disabled = false; $("#sub").textContent = r.error || "Couldn't reach the PC."; return; }
  document.body.classList.add("go");
  if (mode === "phone") { $("#h").textContent = "Getting your library…"; $("#p").textContent = "Nothing opens on the PC - this only takes a few seconds."; $("#phone").textContent = "Starting…"; }
  else { $("#h").textContent = "Starting Movie Guide…"; $("#p").textContent = "It'll open on the TV in a few seconds."; $("#go").textContent = "Starting…"; }
  const t0 = Date.now();
  const wait = async () => {
    const s = await check().catch(() => ({}));
    if (s.running && s.remotePort) return open(s.remotePort);
    if (s.running && !s.remotePort) { $("#sub").textContent = "Movie Guide is open, but its phone remote is switched off in Settings."; document.body.classList.remove("go"); return; }
    if (Date.now() - t0 > 90000) { $("#sub").textContent = "It's taking a while - check the PC."; $("#go").disabled = $("#phone").disabled = false; $("#go").textContent = "Try again"; document.body.classList.remove("go"); return; }
    setTimeout(wait, 700);
  };
  wait();
}
$("#other").onclick = () => { if (MG && MG.home) MG.home(); };
if (!MG) $("#other").style.display = "none";
(async () => {
  try { const h = await (await fetch("/remote/hello")).json(); name = h.name || ""; $("#pc").textContent = "(" + name + ")"; } catch (_) {}
  token = get("mgkey") || get("mgtoken:" + name);           // the phone's own key (trusted on every PC it was allowed on)
  if (token) { const [c0] = await post("paired").catch(() => [0]); if (c0 !== 200) token = get("mgtoken:" + name) || ""; }
  if (!token) {                       // paired with another PC that shares with this one? its key works here too
    let all = []; try { all = JSON.parse(get("mgtoks") || "[]") || []; } catch (_) {}
    for (const t of all) { token = t; const [code] = await post("paired").catch(() => [0]); if (code === 200) break; token = ""; }
  }
  const s = await check().catch(() => ({}));
  if (s.running && s.remotePort) open(s.remotePort);
  if (s.running && !s.remotePort) { $("#h").textContent = "Movie Guide is open"; $("#p").textContent = "But its phone remote is switched off: turn it on in Settings on the PC."; $("#go").style.display = "none"; }
})();
</script></body></html>"""


# ---------------------------------------------------------------- Alexa ("Alexa, ask Movie Guide to play ...")
# Amazon sends what was said to this PC's Tailscale Funnel address (https://<pc>.<tailnet>.ts.net/alexa), and Tailscale
# passes only that one path on to the helper, on ALEXA_PORT. The helper is always running, so it can open Movie Guide
# when it's closed. It throws away anything Amazon didn't sign for your own skill, then hands the rest to Movie Guide.
# The conversation itself is in mg_alexa.py.
ALEXA_PORT = 47804
ALEXA_PATH = "/alexa"
ALEXA_NOTE = DATA_DIR / "alexa.json"                       # the last request, for Settings
ALEXA_LOG = DATA_DIR / "alexa-tailscale.log"               # what Tailscale said when the address was switched on
SKILL_ID_RE = re.compile(r"amzn1\.ask\.skill\.[0-9a-fA-F-]{36}")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _alexa_note(ok, text):
    try:
        save_json(ALEXA_NOTE, {"t": int(time.time()), "ok": ok, "text": str(text)[:300]})
    except Exception:
        pass


def _local_api(name, arg, timeout):
    """Ask the open Movie Guide something. None if it isn't open."""
    try:
        port = int(json.loads(RUN_FILE.read_text(encoding="utf-8"))["port"])
        socket.create_connection(("127.0.0.1", port), timeout=0.6).close()
    except Exception:
        return None
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/{name}", data=json.dumps(arg).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


_ALEXA_START = {"t": 0.0, "lock": threading.Lock()}


def _alexa_open():
    """Open Movie Guide without its window (the movie goes straight to full screen)."""
    with _ALEXA_START["lock"]:
        if time.time() - _ALEXA_START["t"] > 45:
            _ALEXA_START["t"] = time.time()
            _spawn(_self_cmd("--background", "--alexa"))


def _alexa_forward(d):
    """Hand a checked request to Movie Guide, opening it first if need be. Alexa gives up after 8 seconds, so if it
    takes longer she says it's on its way and the work carries on."""
    t0, box, running = time.time(), {}, _main_status().get("running")
    if not running:
        _alexa_open()
        if (d.get("request") or {}).get("type") == "LaunchRequest":      # she can ask while it opens
            return mg_alexa.Voice(None).handle(d)

    def work():
        try:
            while True:
                r = _local_api("alexa_request", {"req": d, "late": time.time() - t0 > 1.5}, 60)
                if r is not None:
                    _ALEXA_START["t"] = 0.0
                    box["out"] = r if "version" in r else mg_alexa.say("Sorry, Movie Guide had a problem with that.")
                    if "version" not in r:
                        box["bad"] = r.get("error")
                    return
                if time.time() - t0 > 45:
                    box["bad"] = "Movie Guide didn't open"
                    box["out"] = mg_alexa.say("Sorry, Movie Guide didn't open.")
                    return
                time.sleep(0.25)
        except Exception as e:
            box["bad"] = f"{type(e).__name__}: {e}"
            box["out"] = mg_alexa.say("Sorry, Movie Guide had a problem with that.")
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(6.5)
    out = box.get("out")
    if out is None:
        out = mg_alexa.say("Okay, give it a moment." if running else "Movie Guide was closed, so I'm opening it. Give it a moment.")
    _alexa_note(not box.get("bad"), box.get("bad") or mg_alexa.speech_of(out) or "Ready")
    return out


def make_alexa_handler():
    class A(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 10

        def log_message(self, *a):
            pass

        def _send(self, code, body):
            body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json;charset=UTF-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def do_GET(self):                                   # Settings' "Test" checks the address leads here
            self._send(200, {"app": "MovieGuide", "alexa": True})

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if not 0 < n <= 131072:
                return self._send(400, {})
            body = self.rfile.read(n)
            skill = ((load_json(CONFIG_FILE, {}) or {}).get("alexa") or {}).get("skillId")
            try:
                d = mg_alexa.verify_request(self.headers, body, skill)
            except mg_alexa.Rejected as e:
                if self.headers.get("SignatureCertChainUrl"):
                    _alexa_note(False, f"Turned a request away: {e}")
                return self._send(400, {})
            except Exception as e:
                _alexa_note(False, f"{type(e).__name__}: {e}")
                return self._send(400, {})
            self._send(200, _alexa_forward(d))
    return A


class AlexaHost:
    """What Alexa can do in Movie Guide - see mg_alexa.Voice."""
    def __init__(self, app):
        self.app = app

    def items(self):
        return [i for i in _export_lib(self.app)["items"] if i.get("title")]

    @staticmethod
    def _paths(it):
        return [c["path"] for c in it.get("copies") or [] if c.get("path")] or [it.get("path")]

    def _start(self, target, path):
        App._qmap = {}                                      # this replaces any queue that was playing
        r = self.app.play({"play": target, "path": path})
        return None if r.get("ok") is not False else f"Sorry, that wouldn't play. {r.get('error') or ''}".strip()

    def play_movie(self, it):
        files = [c for c in it.get("copies") or [] if c.get("play")]
        c = next((c for c in files if os.path.exists(c["play"])), None)
        if not c:
            return f"I can't reach the file for {it['title']} right now. Is the drive it's on switched on?"
        return self._start(c["play"], c["path"])

    def episodes(self, it):
        paths = self._paths(it)
        r = self.app.episodes({"path": paths[0], "paths": paths[1:], "title": it["title"]})
        lw = self.app.store.config.get("lastWatched") or {}
        last = max((lw[p] for p in paths if p in lw), key=lambda x: x.get("t") or 0, default=None)
        err = f"I can't reach the folder for {it['title']} right now. Is the drive it's on switched on?" if r.get("error") else None
        return r.get("seasons") or [], (last or {}).get("path"), err

    def play_episode(self, it, ep):
        if not os.path.exists(ep["path"]):
            return f"I can't reach that episode of {it['title']} right now."
        err = self._start(ep["path"], ep["path"])
        if not err:
            paths, lw = self._paths(it), self.app.store.config.get("lastWatched") or {}
            show = max((p for p in paths if p in lw), key=lambda p: lw[p].get("t") or 0, default=paths[0])
            self.app.set_last({"show": show, "path": ep["path"]})
            RELAY.push({"type": "lastw", "lastWatched": self.app.store.config.get("lastWatched", {})})
        return err

    def current(self):
        """The show on now (or, with VLC closed, the one played last)."""
        lw = [(v.get("t") or 0, k, v.get("path")) for k, v in (self.app.store.config.get("lastWatched") or {}).items() if v.get("path")]
        st = self.app.vlc({"cmd": "status"})
        if st.get("vlc") and st.get("file"):
            lw = [x for x in lw if re.split(r"[\\/]", x[2])[-1].lower() == st["file"].lower()]
        if not lw:
            return None
        _, show, path = max(lw)
        it = next((i for i in self.items() if show in self._paths(i)), None)
        return (it, path) if it else None

    def queued(self, by):
        names = list(getattr(App, "_qmap", None) or {})
        f = (self.app.vlc({"cmd": "status"}).get("file") or "").lower()
        return f in names and 0 <= names.index(f) + by < len(names)

    def vlc(self, cmd, val=None):
        return self.app.vlc({"cmd": cmd, "val": val})


def _alexa_request(self, a):
    """From the helper, already checked. Answers within 5 seconds even if a sleepy network drive takes longer."""
    App._remote_seen = time.time()
    box = {}

    def work():
        try:
            box["out"] = mg_alexa.Voice(AlexaHost(self)).handle(a["req"], bool(a.get("late")))
        except Exception as e:
            box["out"] = {"error": f"{type(e).__name__}: {e}"}
        said = mg_alexa.speech_of(box["out"])
        if said:
            RELAY.push({"type": "toast", "text": "Alexa: " + said})
    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(4.5)
    return box.get("out") or mg_alexa.say("Okay, give it a moment.")


def _ts_json(*args):
    exe = _tailscale_exe()
    if not exe:
        return {}
    try:
        r = subprocess.run([exe, *args, "--json"], capture_output=True, timeout=6, creationflags=_NO_WINDOW)
        return json.loads(r.stdout or b"{}") or {}
    except Exception:
        return {}


def _alexa_address():
    """-> (this PC's Tailscale name or None, is the public Alexa address switched on and pointing at us?)"""
    st = _ts_json("status")
    host = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".") if st.get("BackendState") == "Running" else ""
    if not host:
        return None, False
    f = _ts_json("funnel", "status")
    key = host + ":443"
    h = (((f.get("Web") or {}).get(key) or {}).get("Handlers") or {}).get(ALEXA_PATH) or {}
    return host, bool((f.get("AllowFunnel") or {}).get(key)) and f":{ALEXA_PORT}" in (h.get("Proxy") or "")


def _alexa_funnel(on):
    """Switch the public address on or off. The first time, Tailscale wants a yes on its website: it prints a link and
    waits (that link is shown in Settings). Returns an error message or None."""
    exe = _tailscale_exe()
    if not exe:
        return "Tailscale isn't installed on this PC."
    args = ["funnel", "--bg", "--https=443", f"--set-path={ALEXA_PATH}"] + ([f"http://127.0.0.1:{ALEXA_PORT}"] if on else ["off"])

    def said():
        try:
            return ALEXA_LOG.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""
    try:
        old = getattr(App, "_funnel_proc", None)
        if old and old.poll() is None:
            old.kill()                                      # ours, still waiting from an earlier try
        with open(ALEXA_LOG, "wb") as log:
            p = App._funnel_proc = subprocess.Popen([exe, *args], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                                    creationflags=_NO_WINDOW)
        for _ in range(40):
            if p.poll() is not None or "https://login.tailscale.com/" in said():
                break
            time.sleep(0.25)
        if p.poll() in (None, 0):
            return None
        out = said()
        if os.name == "nt" and re.search(r"(?i)denied|administrator|elevated|permission", out):
            import ctypes
            cmd = f'/c ""{exe}" {" ".join(args)} > "{ALEXA_LOG}" 2>&1"'
            if ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", cmd, None, 0) <= 32:
                return "Windows didn't allow it (the permission prompt was declined)."
            for _ in range(40):
                time.sleep(0.25)
                if "https://login.tailscale.com/" in said() or _alexa_address()[1] == on:
                    return None
            return None if on else "Tailscale didn't switch the address off."
        if not on and re.search(r"(?i)not exist|no serve config|handler", out):
            return None                                     # it was off already
        return "Tailscale said: " + (out[-300:] or "nothing (it stopped with an error)")
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def _alexa_info(self, a=None):
    c = self.store.config.get("alexa") or {}
    out = {"on": bool(c.get("on")), "skillId": c.get("skillId") or "", "phrase": mg_alexa.INVOCATION, "ready": mg_alexa.crypto_ready(),
           "tailscale": bool(_tailscale_exe())}
    if not out["on"]:
        return out
    host, live = _alexa_address()
    out.update(host=host, live=live, url=f"https://{host}{ALEXA_PATH}" if host else "", last=load_json(ALEXA_NOTE, None))
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{ALEXA_PORT}/", timeout=1) as r:
            out["helper"] = bool(json.loads(r.read().decode()).get("alexa"))
    except Exception:
        out["helper"] = False
    if host and not live:
        try:
            m = re.search(r"https://login\.tailscale\.com/[^\s\"'<>]+", ALEXA_LOG.read_text(encoding="utf-8", errors="replace"))
            out["approve"] = m.group(0) if m else ""
        except OSError:
            pass
    return out


def _alexa_set(self, a):
    a = a or {}
    c, err = self.store.config.setdefault("alexa", {}), None
    if "skillId" in a:
        s = str(a["skillId"] or "").strip()
        m = SKILL_ID_RE.search(s)
        if s and not m:
            err = "That doesn't look like a skill ID. It starts with amzn1.ask.skill. and is on the skill's Endpoint page."
        else:
            c["skillId"] = m.group(0) if m else ""
            self.store.touch()
            self.store.flush()                              # the helper reads it from the file
    if "on" in a:
        on = bool(a["on"])
        if on and not mg_alexa.crypto_ready():
            return dict(_alexa_info(self), error="A part needed to check requests come from Amazon is missing. "
                                                 "Close Movie Guide and open it with \"Movie Guide.bat\", which installs it.")
        c["on"] = on
        err = _launcher_apply(self)
        if on and _alexa_address()[0]:
            err = err or _alexa_funnel(True)
        elif not on and _alexa_address()[1]:
            off = _alexa_funnel(False)
            err = err or (off and f"Alexa is off, but its web address is still up: {off}")
        for _ in range(20):                                 # give the helper a moment to start
            if not on or _alexa_info(self).get("helper"):
                break
            time.sleep(0.3)
    if a.get("connect"):
        err = _alexa_funnel(True)
    return dict(_alexa_info(self), error=err)


def _alexa_model(self, a=None):
    """What to paste into Amazon's JSON Editor: the phrases, and your own titles so Alexa hears them right."""
    m = mg_alexa.skill_model([i["title"] for i in AlexaHost(self).items()])
    return {"json": json.dumps(m, indent=1, ensure_ascii=False),
            "titles": len(m["interactionModel"]["languageModel"]["types"][0]["values"])}


def _alexa_test(self, a=None):
    """Does the public address lead here? (Amazon's own side is only proven by talking to Alexa.)"""
    i = _alexa_info(self)
    if not i.get("url"):
        return {"ok": False, "text": "Tailscale isn't connected on this PC."}
    if not i.get("helper"):
        return {"ok": False, "text": "The background helper isn't running. Switch Alexa off and on again."}
    if not i.get("live"):
        return {"ok": False, "text": "The web address isn't switched on yet."}
    try:
        with urllib.request.urlopen(i["url"], timeout=15) as r:
            if json.loads(r.read(4096).decode()).get("alexa"):
                return {"ok": True, "text": "The address works." + ("" if i["skillId"] else " Now add your skill ID.")}
    except Exception as e:
        return {"ok": False, "text": f"The address didn't answer ({e}). If you only just switched it on, give it 10 minutes and try again."}
    return {"ok": False, "text": "Something else answered at that address."}


App.alexa_request = _alexa_request
App.alexa_info = _alexa_info
App.alexa_set = _alexa_set
App.alexa_model = _alexa_model
App.alexa_test = _alexa_test


def make_launcher_handler(stop):
    class L(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json", extra=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == "/remote/hello":
                return self._send(200, {"app": "MovieGuide", "name": socket.gethostname(), "version": VERSION,
                                        "port": LAUNCHER_PORT, "launcher": True, "build": BUILD_ID},
                                  extra={"Access-Control-Allow-Origin": "*"})
            if u.path in ("/", "/remote", "/remote/", "/remote/ui"):
                st = _main_status()
                if st.get("running") and st.get("remotePort"):          # already open: go to the real remote
                    host = (self.headers.get("Host") or "").rsplit(":", 1)[0] or "127.0.0.1"
                    return self._send(302, b"", "text/plain", {"Location": f"http://{host}:{st['remotePort']}/remote/ui"})
                return self._send(200, LAUNCH_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            self._send(404, b"", "text/plain")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = {}
            if n:
                try:
                    body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                except ValueError:
                    body = {}
            name = urllib.parse.urlparse(self.path).path.rsplit("/", 1)[-1]
            if name in ("wifi_probe", "wifi_join"):
                cfg = load_json(CONFIG_FILE, {}) or {}
                if not cfg.get("launcher") or not cfg.get("remote"):
                    return self._send(403,{})
                def launch():
                    if not _main_status().get("running"):
                        _spawn(_self_cmd("--from-phone"))
                return self._send(200, WIFI.handshake(name, body, self.client_address[0],
                                                     _sync_tokens(cfg), "start", launch, self.connection.getsockname()[0]))
            if name == "quit_launcher":
                if self.client_address[0] != "127.0.0.1":
                    return self._send(403, {})
                self._send(200, {"ok": True})
                return stop()
            if name == "status":
                return self._send(200, _main_status())
            if name == "paired":                                  # does this phone's key work here?
                tok = self.headers.get("X-MG-Token") or ""
                ok = bool(tok) and tok in ((load_json(CONFIG_FILE, {}) or {}).get("remoteTokens") or {})
                return self._send(200 if ok else 401, {"ok": ok})
            if name == "launch":
                tok = self.headers.get("X-MG-Token") or ""
                toks = (load_json(CONFIG_FILE, {}) or {}).get("remoteTokens") or {}
                if not tok or tok not in toks:
                    return self._send(401, {"error": "not paired", "unpaired": True})
                if _main_status().get("running"):
                    return self._send(200, {"ok": True, "already": True})
                try:
                    # "phone": no window on the PC - just the library and streaming for the phone
                    _spawn(_self_cmd("--background") if (body or {}).get("mode") == "phone" else _self_cmd("--from-phone"))
                    return self._send(200, {"ok": True})
                except Exception as e:
                    return self._send(200, {"ok": False, "error": f"Couldn't start Movie Guide: {e}"})
            self._send(404, {})
    return L


BUILD_ID = _build_id()                     # what this running copy was started from


def run_launcher():
    """The background launcher (no window). Exits if another one is already running."""
    done = threading.Event()
    cfg = load_json(CONFIG_FILE, {}) or {}
    phone = bool(cfg.get("launcher"))                       # only here for Alexa? then the network can't see it at all
    try:
        srv = ThreadingHTTPServer(("0.0.0.0" if phone else "127.0.0.1", LAUNCHER_PORT), make_launcher_handler(lambda: threading.Thread(target=done.set).start()))
    except OSError:
        return                                                  # already running
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def udp():
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.bind(("", REMOTE_UDP))
        except OSError:
            return
        while not done.is_set():
            try:
                data, addr = u.recvfrom(512)
            except OSError:
                return
            # only while Movie Guide itself is closed (when it's open, it answers the phone itself)
            if data.startswith(b"MOVIEGUIDE?") and not _main_status().get("running"):
                msg = {"app": "MovieGuide", "name": socket.gethostname(), "port": LAUNCHER_PORT, "version": VERSION, "launcher": True}
                try:
                    u.sendto(b"MOVIEGUIDE " + json.dumps(msg).encode(), addr)
                except OSError:
                    pass
    if phone:
        threading.Thread(target=udp, daemon=True).start()
    if (cfg.get("alexa") or {}).get("on"):
        try:
            asrv = ThreadingHTTPServer(("127.0.0.1", ALEXA_PORT), make_alexa_handler())
            asrv.daemon_threads = True
            threading.Thread(target=asrv.serve_forever, daemon=True).start()
        except OSError as e:
            _alexa_note(False, f"Port {ALEXA_PORT} is in use by something else ({e})")
    done.wait()
    srv.shutdown()



def make_handler(app):
    from remote_pc import HomePC
    travel = "--remote-pc" in sys.argv or (FROZEN and Path(sys.executable).stem.lower().startswith("movieguide remote"))
    home = HomePC(DATA_DIR / "RemotePC", travel)
    # Independent, temporary streaming client. Never overwrite a saved home connection.
    wifi = HomePC(DATA_DIR / "RemotePC")
    wifi.trusted_by = None

    def desktop_call(op, args):
        """Only reached from the same-origin loopback UI. Pairing keys stay in Python."""
        srv = getattr(App, "_remote_srv", None)
        if not srv:
            return {"disabled": True, "error": "Enable nearby playback on this PC to sync."}
        cfg = app.store.config
        WIFI.prune(cfg.get("remoteTokens") or {})
        if op == "list":
            WIFI.links = dict(cfg.get("pcLinks") or {})
            saved = [{"ip": ip, "name": link["name"], "port": link["port"]}
                     for ip, link in WIFI.links.items()]
            address = str(args.get("address") or "").strip()
            own = _local_ips()
            if address:
                if not lan_address(address) or address in own:
                    return {"error":"Enter the other PC’s local IPv4 address, for example 192.168.1.24."}
                saved.insert(0, {"ip":address, "name":address, "port":REMOTE_PORT})
            result = _sync_list(DESKTOP, saved)
            result["addresses"] = [ip for ip in own if lan_address(ip)]
            result["source"] = socket.gethostname()
            return result
        if op in ("pair", "wait"):
            with WIFI.lock:
                expiry, rows = WIFI.choices.get(DESKTOP, (0, {}))
                row = rows.get(args.get("id"))
                if not row or not row.get("pairable") or expiry < time.monotonic():
                    return {"error":"Refresh and select the PC again."}
                ip, port = row["ip"], row["port"]
                if op == "pair":
                    row["request"] = secrets.token_urlsafe(32)
                key = row.get("request")
            if not key:
                return {"error":"Select Pair again."}
            if op == "pair":
                answer = exchange(ip, port, "wifi_pair", {"key":key, "device":socket.gethostname()})
                row["pairId"] = answer.get("request")
                return {"state":answer.get("state","unavailable")}
            state = exchange(ip, port, "wifi_pair_status", {"request":row.get("pairId")}).get("state")
            if state!="trusted":
                return {"state":state}
            reply = WIFI.probe(key, ip, port)
            if reply.get("error"):
                return {"error":"Pairing has changed. Please refresh and pair again."}
            with app.store.lock:
                cfg.setdefault("pcLinks", {})[ip] = {"key":key, "name":reply["name"], "port":port}
                app.store.touch()
            return {"state":"trusted"}
        if op == "stop":
            return _stop_group(DESKTOP, srv.server_address[1])
        if op == "play":
            return _sync_play(app, DESKTOP, srv.server_address[1], args)
        return {"error":"Unknown sync action."}

    def wifi_call(op, args):
        nonlocal wifi
        tokens = _sync_tokens(app.store.config)
        if not getattr(App, "_remote_srv", None) or wifi.trusted_by not in tokens:
            wifi.client = None
        if op == "poll":
            invitation = WIFI.take(tokens) if getattr(App, "_remote_srv", None) else None
            if invitation:
                address, ticket, trusted = invitation
                client = wifi = App._receiver = HomePC(DATA_DIR / "RemotePC")
                client.trusted_by = trusted
                client.client = (address, ticket)

                def valid():
                    return (client is wifi and client.client and getattr(App, "_remote_srv", None)
                            and trusted in _sync_tokens(app.store.config))

                threading.Thread(target=sync_vlc.receive, daemon=True,
                                 args=(_find_vlc(), client, App._local_port, valid)).start()
            return {"notice":SYNC_NOTICE.pop() if SYNC_NOTICE else None}
        return {"ended":True}

    remote = make_remote_handler(app)
    class H(BaseHTTPRequestHandler):
        def _authed(self, q):
            return q.get("t") == [PLAYBACK.ticket]

        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype, cache=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if cache:
                self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path.startswith("/sync-original/"):
                room = ROOM
                if not room or room.stop.is_set():
                    return self.send_error(404)
                with room.lock:
                    if not room.generation or u.path != "/sync-original/" + room.generation:
                        return self.send_error(404)
                    target = room.path
                self.close_connection = True
                return remote._stream(self, {"p":[target], "t":[PLAYBACK.ticket]})
            if u.path in ("/local-stream", "/local-small"):
                serve = remote._small if u.path == "/local-small" else remote._stream
                return serve(self, urllib.parse.parse_qs(u.query))
            if u.path.startswith("/download-media/"):
                return home.downloads.serve(self)
            if u.path.startswith(wifi.prefix):
                return wifi.serve(self)
            if u.path.startswith("/home-media/"):
                return home.serve(self)
            if u.path in ("/", "/index.html"):
                page = UI_FILE.read_bytes()
                look = app.store.config.get("look")
                if look in PC_LOOKS:                      # open already dressed in the phone's look (no flash of the old one)
                    page = page.replace(b'<html lang="en">', f'<html lang="en" class="lk-{look}">'.encode(), 1)
                return self._send(200, page, "text/html; charset=utf-8", "no-store")
            if u.path.startswith("/looks/"):              # the looks' artwork, for the PC's own page
                name = u.path.rsplit("/", 1)[-1]
                f = LOOKS_DIR / name if LOOKS_DIR and re.fullmatch(r"[a-z0-9\-]+\.(webp|png|svg|webm|mp4)", name) else None
                if not f or not f.is_file():
                    return self._send(404, b"", "text/plain")
                ct = {"webp": "image/webp", "png": "image/png", "svg": "image/svg+xml", "webm": "video/webm", "mp4": "video/mp4"}[name.rsplit(".", 1)[-1]]
                data = f.read_bytes()
                rng = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
                if ct.startswith("video/") and rng and rng.group(1):          # videos are fetched in pieces
                    a = int(rng.group(1))
                    b = min(int(rng.group(2)), len(data) - 1) if rng.group(2) else len(data) - 1
                    if a >= len(data):
                        return self._send(416, b"", "text/plain")
                    part = data[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Type", ct)
                    self.send_header("Content-Length", str(len(part)))
                    self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(part)
                    return
                return self._send(200, data, ct, "public, max-age=86400")
            m = re.match(r"^/poster/(tt\d+|[\w-]+?)(?:_(L|M|H))?\.jpg$", u.path)
            if m:
                size = {"L": "H"}.get(m.group(2), m.group(2) or "")
                p = app.lib.ensure_poster(m.group(1), size, quick=True)
                if p:
                    mime = {".png": "image/png", ".webp": "image/webp"}.get(p.suffix.lower(), "image/jpeg")
                    exact = p.stem == m.group(1) + ("_" + size if size else "")
                    keep = "public, max-age=31536000, immutable" if exact and p.parent != CUSTOM_POSTER_DIR \
                        else "no-cache"            # a stand-in: ask again next time
                    return self._send(200, p.read_bytes(), mime, keep)
                return self._send(404, b"", "text/plain")
            if u.path == "/tproxy":
                return self._video_proxy(urllib.parse.parse_qs(u.query).get("u", [""])[0])
            self._send(404, b"not found", "text/plain")

        def _video_proxy(self, url):
            host = (urllib.parse.urlparse(url).hostname or "").lower()
            if not url.startswith("https://") or not (host.endswith(".media-imdb.com") or host.endswith(".imdb.com")
                                                      or host.endswith(".cloudfront.net")):
                return self._send(403, b"not allowed", "text/plain")
            hdr = {"User-Agent": BROWSER["User-Agent"], "Referer": "https://www.imdb.com/"}
            if self.headers.get("Range"):
                hdr["Range"] = self.headers["Range"]
            try:
                r = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=20)
            except urllib.error.HTTPError as e:
                r = e
            except Exception:
                return self._send(502, b"", "text/plain")
            with r:
                self.send_response(getattr(r, "status", None) or r.getcode())
                for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    if r.headers.get(h):
                        self.send_header(h, r.headers[h])
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass                                 # the player jumped elsewhere / closed

        def do_POST(self):
            if self.path.startswith("/home/"):
                local = "127.0.0.1:" + str(self.server.server_port)
                if self.headers.get("Host") != local or self.headers.get("Origin") != "http://" + local:
                    return self.send_error(403)
                limit = 524288 if self.path == "/home/pc_play" else 65536
                body = self.rfile.read(min(limit, int(self.headers.get("Content-Length", 0))))
                args = json.loads(body)
                if self.path.startswith("/home/pc_"):
                    try:
                        out = desktop_call(self.path[9:], args)
                    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
                        out = {"error":"Couldn’t connect. Check Movie Guide on the other PC and refresh."}
                elif self.path.startswith("/home/wifi_"):
                    out = wifi_call(self.path[11:], args)
                elif self.path == "/home/tick":
                    out = PLAYBACK.tick(args)
                elif self.path == "/home/local":
                    target = args["path"]
                    if not _known_path(app,target) or Path(target).suffix.lower() not in VIDEO_EXT:
                        return self.send_error(403)
                    query = "?" + urllib.parse.urlencode({"p":target,"t":PLAYBACK.ticket})
                    info = _probe(target) if _ffmpeg() else {}
                    out = dict(url="/local-stream"+query, small="/local-small"+query if info else "",
                               duration=info.get("dur"), audio=info.get("audio"), tracks=info.get("tracks"),
                               compatible=info.get("acodec") not in ("aac","mp3","opus","vorbis"))
                else:
                    out = home.call(self.path[6:], args)
                return self._send(200, json.dumps(out).encode(), "application/json", "no-store")
            m = re.match(r"^/api/(\w+)$", self.path)
            fn = m and getattr(app, m.group(1), None)
            if not fn or m.group(1).startswith("_"):
                return self._send(404, b"{}", "application/json")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                arg = json.loads(self.rfile.read(n) or b"{}")
                out = fn(arg)
            except Exception as e:
                out = {"error": f"{type(e).__name__}: {e}"}
            self._send(200, json.dumps(out).encode("utf-8"), "application/json")

    return H


def _win_icon_setup():
    """Windows: give the process its own taskbar identity so it shows our icon, not Python's."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AAmbrose123.MovieGuide")
    except Exception:
        pass


def _win_icon_apply(title):
    """Windows: put MovieGuide.ico on the app window's title bar and taskbar button."""
    if os.name != "nt":
        return
    ico = next((p for p in (BUNDLE / "MovieGuide.ico", HERE / "MovieGuide.ico") if p.exists()), None)
    if not ico:
        return
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.FindWindowW.restype = wintypes.HWND
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SendMessageW.restype = ctypes.c_ssize_t
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        hwnd = None
        for _ in range(100):                       # wait up to ~10 s for the window to exist
            hwnd = u.FindWindowW(None, title)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            return
        IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x80
        big = u.LoadImageW(None, str(ico), IMAGE_ICON, u.GetSystemMetrics(11), u.GetSystemMetrics(12), LR_LOADFROMFILE)
        small = u.LoadImageW(None, str(ico), IMAGE_ICON, u.GetSystemMetrics(49), u.GetSystemMetrics(50), LR_LOADFROMFILE)
        if big:
            u.SendMessageW(hwnd, WM_SETICON, 1, big)
        if small:
            u.SendMessageW(hwnd, WM_SETICON, 0, small)
    except Exception:
        pass


def _win32():
    """user32 / kernel32 with the argument types set once."""
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    if not getattr(u, "_mg_ready", False):
        u.FindWindowW.restype = wintypes.HWND
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.BringWindowToTop.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
        u._mg_ready = True
    return ctypes, wintypes, u, k


def _activate(hwnd):
    """Make a window the active one, even when Movie Guide isn't (Windows normally refuses that to background
    programs - and only hides the taskbar for the ACTIVE full-screen window)."""
    ctypes, wintypes, u, k = _win32()
    fg = u.GetForegroundWindow()
    if fg == hwnd:
        return True
    me = k.GetCurrentThreadId()
    fgt = u.GetWindowThreadProcessId(fg, None) if fg else 0
    u.keybd_event(0x12, 0, 0, 0)                                 # a tap of Alt: Windows then lets us take the foreground
    u.keybd_event(0x12, 0, 2, 0)
    attached = bool(fgt and fgt != me and u.AttachThreadInput(fgt, me, True))
    flags = 0x0001 | 0x0002 | 0x0040                             # no size, no move, show
    u.ShowWindow(hwnd, 5)
    u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, flags)    # on top for a moment...
    u.SetWindowPos(hwnd, wintypes.HWND(-2), 0, 0, 0, 0, flags)    # ...then normal again
    u.BringWindowToTop(hwnd)
    u.SetForegroundWindow(hwnd)
    if attached:
        u.AttachThreadInput(fgt, me, False)
    return u.GetForegroundWindow() == hwnd


def _force_front(title, tries=12):
    """Bring the Movie Guide window to the front (when the phone started it, or after VLC closes)."""
    if os.name != "nt":
        return False
    try:
        ctypes, wintypes, u, k = _win32()
        for _ in range(tries):
            hwnd = u.FindWindowW(None, title)
            if hwnd and _activate(hwnd):
                return True
            time.sleep(0.5)
    except Exception:
        pass
    return False


def _front_vlc(pids, seconds=8):
    """After starting a video: make VLC's biggest window (its full-screen picture) the active one, so the taskbar
    hides. Keeps at it for a few seconds because VLC opens its window first and goes full screen a moment later."""
    if os.name != "nt" or not pids:
        return
    try:
        ctypes, wintypes, u, k = _win32()
        cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        end, done = time.time() + seconds, 0
        while time.time() < end and done < 3:
            wins = []

            def cb(h, _l):
                if u.IsWindowVisible(h):
                    pid = wintypes.DWORD()
                    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    if pid.value in pids:
                        r = wintypes.RECT()
                        u.GetWindowRect(h, ctypes.byref(r))
                        wins.append(((r.right - r.left) * (r.bottom - r.top), h))
                return True
            u.EnumWindows(cb_t(cb), 0)
            if wins:
                big = max(wins)[1]
                if u.GetForegroundWindow() == big:
                    done += 1                                   # stayed in front: settle after a couple of checks
                else:
                    _activate(big)
            time.sleep(0.6)
    except Exception:
        pass


def _on_window_start(title):
    _win_icon_apply(title)
    if App.store_ref.config.get("fullscreen", True) and os.name == "nt":
        try:
            App.window.events.shown.wait(8)
            time.sleep(0.15)
            _fs_set(True)
        except Exception:
            pass
    threading.Thread(target=_fs_watch, daemon=True).start()
    if "--from-phone" in sys.argv:
        time.sleep(0.8)                                         # let it finish going full screen first
        _force_front(title)


def main():
    if "--launcher" in sys.argv:                 # the background phone launcher: no window
        return run_launcher()
    App._background = "--background" in sys.argv
    if "--replace" in sys.argv:
        _close_other_copy()
    elif not App._background:
        try:                                              # Movie Guide opened normally: the phone-only copy steps aside
            if json.loads(RUN_FILE.read_text(encoding="utf-8")).get("background"):
                _close_other_copy()
        except Exception:
            pass
    app = App()
    App.store_ref = app.store
    App.sync = Sync(app)
    App.libshare = LibShare(app)
    if os.name == "nt":
        _ffmpeg_get(automatic=True)
    UPDATER.start()
    port = int(os.environ.get("MOVIEGUIDE_PORT", "0"))
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _vlc_load_pw(app)
    if app.store.config.get("remote") or os.environ.get("MOVIEGUIDE_REMOTE") or (App._background and "--alexa" not in sys.argv):
        _remote_start(app)
    App._local_port = server.server_address[1]
    _write_running(App._local_port)
    _launcher_ensure(app)

    if App._background:
        return _run_background(app)
    if os.environ.get("MOVIEGUIDE_HEADLESS"):
        print(url, flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        return

    try:
        import webview
    except ImportError:
        print("pywebview not installed - opening in your browser instead.\n"
              "For the app window run:  pip install pywebview")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        return

    _win_icon_setup()
    # crisp scrolling: never show the blurry low-resolution stand-in tiles while scrolling fast, and (unless
    # "Smooth scrolling" is on) let each wheel notch / arrow press move straight there, like File Explorer
    # (this setting replaces pywebview's own browser arguments, so its overscroll flag is repeated here)
    flags = ["--disable-features=ElasticOverscroll", "--disable-low-res-tiling"]
    if not app.store.config.get("smoothScroll", False):
        flags.append("--disable-smooth-scrolling")
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(
        [os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()] + flags).strip()
    title = f"{APP_NAME} {VERSION}" + ("" if FROZEN else " (test copy)")
    # full screen is switched on once the window is up (see _on_window_start): it keeps the taskbar showing
    App.window = webview.create_window(title, url, width=1440, height=920, maximized=True,
                                       min_size=(960, 620), background_color="#0a0b10")
    App._title = title
    webview.start(_on_window_start, (title,))
    _shutdown(app)


def _run_background(app):
    """Phone-only mode: no window. Serves the library and streams to the phone, keeps titles looked up, and closes
    itself after BACKGROUND_IDLE seconds without hearing from a phone (and with nothing streaming)."""
    App._remote_seen = time.time()
    try:
        app.open_all()                                   # rescan the folders and look up anything new
    except Exception:
        pass
    idle = int(os.environ.get("MOVIEGUIDE_BG_IDLE", BACKGROUND_IDLE))
    while True:
        time.sleep(min(30, max(1, idle // 4)))
        if getattr(App, "_streaming", 0) <= 0 and time.time() - getattr(App, "_remote_seen", 0) > idle:
            try:
                app.store.dirty = True
                app.store.flush()
            except Exception:
                pass
            try:
                _remote_stop()
            except Exception:
                pass
            os._exit(0)


BACKGROUND_IDLE = 30 * 60


def _shutdown(app):
    """The window is closed: stop answering phones right away, save, and end the program now - without waiting
    for queued poster downloads / score lookups (Python would otherwise finish every one of them first, and the
    phone kept seeing Movie Guide as open for minutes)."""
    if ROOM:
        ROOM.stop.set()
        player = ROOM.player
        if player:
            player.close()
    receiver = getattr(getattr(App, "_receiver", None), "sync_player", None)
    if receiver:
        receiver.close()
    App.window = None
    try:
        _remote_stop()
    except Exception:
        pass
    try:
        RUN_FILE.unlink()                        # Movie Guide is closed now (the phone launcher can offer to start it)
    except OSError:
        pass
    try:
        app.store.dirty = True
        app.store.flush()
    except Exception:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
