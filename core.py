"""Item-Text lesen, Preise abfragen. Keine Oberfläche, nur Standardbibliothek."""
import copy
import itertools
import json
import logging
import math
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
UA = "poe2-preischeck/1.0 (personal price check tool)"
TRADE = "https://www.pathofexile.com/api/trade2/"
NINJA = "https://poe.ninja/poe2/api/economy/"


class PriceError(Exception):
    """Fehler, dessen Text dem Nutzer direkt gezeigt wird."""


# ---------------------------------------------------------------- HTTP

class RateLimiter:
    """Hält die Limits ein, die der Trade-Server in seinen Headern nennt."""

    def __init__(self):
        self.lock = threading.Lock()
        self.rules = {"search": [(5, 10), (15, 60), (30, 300)],
                      "fetch": [(12, 4), (16, 12), (50, 300)],
                      "exchange": [(5, 15), (10, 90), (30, 300)]}
        self.hits = {k: deque(maxlen=1000) for k in self.rules}
        self.blocked = {k: 0.0 for k in self.rules}

    def wait_time(self, kind):
        now = time.time()
        wait = self.blocked[kind] - now
        hits = list(self.hits[kind])
        for limit, period in self.rules[kind]:
            limit = max(1, limit - 1)  # ein Aufruf Reserve, falls der Browser mitsucht
            if len(hits) >= limit:
                wait = max(wait, hits[-limit] + period + 0.3 - now)
        return max(0.0, wait)

    def acquire(self, kind, notify=None):
        while True:
            with self.lock:
                wait = self.wait_time(kind)
                if wait <= 0:
                    self.hits[kind].append(time.time())
                    return
            if wait > 20:
                raise PriceError(f"Trade-Limit erreicht, {wait_text(wait)} warten.")
            if notify:
                notify(f"Trade-Limit: warte {int(wait) + 1} s …")
            time.sleep(min(wait, 1))

    def update(self, kind, headers):
        found = []
        for name in (headers.get("X-Rate-Limit-Rules") or "").split(","):
            for rule in (headers.get(f"X-Rate-Limit-{name.strip()}") or "").split(","):
                parts = rule.split(":")
                if len(parts) == 3:
                    found.append((int(parts[0]), int(parts[1])))
            shorter = 0
            for state in (headers.get(f"X-Rate-Limit-{name.strip()}-State") or "").split(","):
                parts = state.split(":")
                if len(parts) != 3:
                    continue
                used, period, blocked = map(int, parts)
                now = time.time()
                if blocked > 0:
                    self.blocked[kind] = max(self.blocked[kind], now + blocked)
                # Zählt der Server mehr als wir (Browser, andere Overlays), Zähler angleichen
                with self.lock:
                    missing = used - sum(t > now - period for t in self.hits[kind])
                    if missing > 0:
                        self.hits[kind] = deque(sorted([*self.hits[kind], *[now - shorter] * missing]), maxlen=1000)
                # Fehlende im nächstlängeren Fenster liegen vor diesem Fenster, sonst zählten sie doppelt
                shorter = period
        if found:
            self.rules[kind] = found
        if headers.get("Retry-After"):
            self.blocked[kind] = max(self.blocked[kind], time.time() + int(headers["Retry-After"]))


LIMITER = RateLimiter()
RECENT = {}  # gleiche Trade-Anfragen 5 Minuten lang nicht noch einmal stellen


def wait_text(seconds):
    return f"noch {math.ceil(seconds / 60)} Min" if seconds > 90 else f"noch {int(seconds) + 1} s"


def http_json(url, body=None, kind=None, notify=None):
    data = json.dumps(body).encode() if body is not None else None
    if kind:
        now = time.time()
        for key in [k for k, (t, _) in list(RECENT.items()) if now - t > 300]:
            RECENT.pop(key, None)
        if (url, data) in RECENT:
            return RECENT[url, data][1]
        LIMITER.acquire(kind, notify)
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data:
        headers["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=15) as r:
            if kind:
                LIMITER.update(kind, r.headers)
            result = json.load(r)
            if kind:
                RECENT[url, data] = (time.time(), result)
            return result
    except urllib.error.HTTPError as e:
        if kind:
            LIMITER.update(kind, e.headers)
        if e.code == 429:
            # Die Sperre gilt für den ganzen Anschluss, also für alle Arten von Trade-Anfragen
            until = max(LIMITER.blocked.values())
            LIMITER.blocked.update(dict.fromkeys(LIMITER.blocked, until))
            sent = {k: sum(t > time.time() - 600 for t in v) for k, v in LIMITER.hits.items()}
            logging.warning("Trade-Sperre bei %s, eigene Anfragen in 10 Min: %s, Retry-After %s",
                            kind, sent, e.headers.get("Retry-After"))
            raise PriceError(f"Trade-Seite sperrt gerade Anfragen, {wait_text(until - time.time())}.") from e
        try:
            msg = json.loads(e.read())["error"]["message"]
        except Exception:
            msg = e.reason
        raise PriceError(f"Server-Fehler {e.code}: {msg}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise PriceError(f"Keine Verbindung: {getattr(e, 'reason', e)}") from e


def cached_json(name, url, max_age):
    CACHE.mkdir(exist_ok=True)
    path = CACHE / (re.sub(r"[^\w.-]", "_", name) + ".json")
    if path.exists() and time.time() - path.stat().st_mtime < max_age:
        try:
            return json.loads(path.read_text("utf8"))
        except ValueError:
            pass
    try:
        data = http_json(url)
    except PriceError:
        if path.exists():  # lieber alte Daten als gar keine
            return json.loads(path.read_text("utf8"))
        raise
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data), "utf8")
    tmp.replace(path)
    return data


# ---------------------------------------------------------------- Spieldaten

NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")
LOCAL_ARMOUR = {"# to maximum Energy Shield", "# to Evasion Rating", "# to Armour",
                "#% increased Armour", "#% increased Evasion Rating", "#% increased Block chance"}
LOCAL_WEAPON = {"# to Accuracy Rating", "#% increased Attack Speed"}


def norm(text):
    text = re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", text)
    return re.sub(r"\s+", " ", text.replace("+#", "#")).strip()


def stem(text):
    """Vergleichsform ohne Mehrzahl-s: 'Charm Slots' == 'Charm Slot'."""
    return re.sub(r"s\b", "", text.lower())


class GameData:
    """Stat-, Item- und Währungslisten der offiziellen Trade-Seite."""

    def __init__(self):
        day = 86400
        raw = {n: cached_json("trade_" + n, TRADE + "data/" + n, day)["result"]
               for n in ("stats", "items", "static")}
        self.mod_names = {}  # Anzeigetext -> Stat-ID, für die Direktsuche
        self.stats, self.local = {}, {}
        self.same_text = {}  # Stat-ID -> weitere IDs mit identischem Text
        for group in raw["stats"]:
            for e in group["entries"]:
                text = norm(e["text"])
                if group["id"] in ("pseudo", "explicit"):
                    self.mod_names.setdefault(text, e["id"])
                target = self.stats
                if text.endswith(" (Local)"):
                    text, target = text[:-8], self.local
                first = target.setdefault(group["id"], {}).setdefault(stem(text), e["id"])
                if first != e["id"]:
                    self.same_text.setdefault(first, []).append(e["id"])
        self.types, self.uniques = set(), {}
        for group in raw["items"]:
            for e in group["entries"]:
                if e.get("flags", {}).get("unique"):
                    self.uniques.setdefault(e["name"], set()).add(e["type"])
                else:
                    self.types.add(e["type"])
        self.types_by_len = sorted(self.types, key=len, reverse=True)
        self.static = {}
        for group in raw["static"]:
            for e in group["entries"]:
                if e["id"] != "sep":
                    self.static.setdefault(e["text"], (group["id"], e["id"]))
        self.index = self._build_index(raw["items"])

    def _build_index(self, item_groups):
        """[(Suchtext, Anzeigename, Art, Item)] für die Direktsuche nach Namen."""
        out = [(n, "Tausch-Item", Item(rarity="Currency", name=n, base=n)) for n in self.static]
        for cls, cat in CATEGORY.items():
            if cls != "Tablets":
                out.append((f"{cls} (alle)", "Item-Klasse", Item(rarity="Rare", cls=cls, name=f"{cls} (alle)", category=cat)))
        seen = set()
        for group in item_groups:
            gid = group["id"]
            for e in group["entries"]:
                base, name = e["type"], e.get("name")
                if (name, base) in seen or (not name and base in self.static):
                    continue
                seen.add((name, base))
                cat = {"map": "map", "sanctum": "sanctum.relic", "flask": "flask", "jewel": "jewel", "weapon": "weapon",
                       "armour": "armour", "accessory": "accessory"}.get(gid)
                if gid == "flask" and "Charm" in base:
                    cat = "flask.charm"
                if name:
                    if gid == "map":
                        cat = "map.tablet"
                    out.append((f"{name} · {base}", "Unique", Item(rarity="Unique", name=name, base=base, category=cat)))
                elif gid == "gem":
                    out.append((base, "Gem", Item(rarity="Gem", name=base, base=base)))
                else:
                    out.append((base, "Basis", Item(rarity="Rare", name=base, base=base, category=cat)))
        return [(label.lower(), label, kind, it) for label, kind, it in out]

    def find(self, query, with_mods=False, limit=40):
        """Treffer als (Anzeigename, Art, Item oder Filter). Eine Zahl wird bei Mods zum Mindestwert."""
        words = query.lower().split()
        if not words:
            return []

        def rank(text):
            return not text.startswith(words[0]), len(text)
        items = sorted((x for x in self.index if all(t in x[0] for t in words)), key=lambda x: rank(x[0]))
        out = [(label, kind, copy.deepcopy(it)) for _, label, kind, it in items[:limit]]
        if with_mods:
            nums = [t for t in words if re.fullmatch(r"\d+([.,]\d+)?", t)]
            rest = [t for t in words if t not in nums]
            value = float(nums[0].replace(",", ".")) if nums else None
            hits = [(t, sid) for t, sid in self.mod_names.items() if rest and all(x in t.lower() for x in rest)]
            hits.sort(key=lambda x: (not x[1].startswith("pseudo"), len(x[0])))
            mods = []
            for text, sid in hits[:limit]:
                v = value if "#" in text else None
                mods.append((text, "Mod", Filter(text, "stat", sid, v, v, True)))
            out = mods + out if nums else out[:limit // 2] + mods
        return out[:limit]

    def find_type(self, name):
        if name in self.types:
            return name
        for t in self.types_by_len:
            if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", name):
                return t
        return None

    def match_stat(self, text, group, slot=""):
        """Mod-Text -> (Stat-ID, Wert oder None). slot: 'weapon', 'armour' oder ''."""
        text = norm(text)
        variants = [(text, 1)]
        for a, b in (("reduced", "increased"), ("less", "more"), ("increased", "reduced"), ("more", "less")):
            if re.search(rf"\b{a}\b", text):
                variants.append((re.sub(rf"\b{a}\b", b, text, count=1), -1))
        if re.search(r"\ban? additional\b", text):
            variants.append((re.sub(r"\ban? additional", "1 additional", text), 1))
        elif re.search(r"\b\d+ additional\b", text):
            # Trade-Text steht in der Einzahl ohne Platzhalter, also nur ohne Wert suchbar
            variants.append((re.sub(r"\b\d+ additional", "an additional", text), 1))
        table = self.stats.get(group, {})
        local = self.local.get(group, {})
        for cand, sign in variants:
            nums = list(NUM.finditer(cand))
            # Erst alle Zahlen als Platzhalter, dann mit festen Zahlen im Stat-Text
            for r in range(min(len(nums), 4) + 1):
                for keep in itertools.combinations(range(len(nums)), r):
                    out, pos, vals = "", 0, []
                    for i, m in enumerate(nums):
                        out += cand[pos:m.start()]
                        if i in keep:
                            out += m.group()
                        else:
                            out += "#"
                            vals.append(float(m.group()))
                        pos = m.end()
                    out += cand[pos:]
                    is_local = (slot == "armour" and out in LOCAL_ARMOUR) or \
                               (slot == "weapon" and out in LOCAL_WEAPON)
                    key = stem(out)
                    sid = (local.get(key) if is_local else None) or table.get(key) or local.get(key)
                    if sid:
                        value = sign * sum(vals) / len(vals) if vals else None
                        return sid, value
        return None


# ---------------------------------------------------------------- Item lesen

CATEGORY = {
    "Claws": "weapon.claw", "Daggers": "weapon.dagger", "One Hand Swords": "weapon.onesword",
    "One Hand Axes": "weapon.oneaxe", "One Hand Maces": "weapon.onemace", "Spears": "weapon.spear",
    "Flails": "weapon.flail", "Two Hand Swords": "weapon.twosword", "Two Hand Axes": "weapon.twoaxe",
    "Two Hand Maces": "weapon.twomace", "Quarterstaves": "weapon.warstaff", "Talismans": "weapon.talisman",
    "Bows": "weapon.bow", "Crossbows": "weapon.crossbow", "Wands": "weapon.wand",
    "Sceptres": "weapon.sceptre", "Staves": "weapon.staff", "Traps": "weapon.trap",
    "Helmets": "armour.helmet", "Body Armours": "armour.chest", "Gloves": "armour.gloves",
    "Boots": "armour.boots", "Quivers": "armour.quiver", "Shields": "armour.shield",
    "Tower Shields": "armour.towershield", "Targes": "armour.targe", "Crest Shields": "armour.crestshield",
    "Bucklers": "armour.buckler", "Foci": "armour.focus",
    "Amulets": "accessory.amulet", "Belts": "accessory.belt", "Rings": "accessory.ring",
    "Jewels": "jewel", "Life Flasks": "flask.life", "Mana Flasks": "flask.mana", "Charms": "flask.charm",
    "Waystones": "map.waystone", "Tablet": "map.tablet", "Tablets": "map.tablet", "Relics": "sanctum.relic",
}
CASTER = {"weapon.wand", "weapon.sceptre", "weapon.staff"}
SPLIT = re.compile(r"^-{4,}\s*$", re.M)


ROLL = re.compile(r"([+-]?\d+(?:\.\d+)?)\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")
# Nachteile: hier ist ein hoher Roll schlecht
DRAWBACK = re.compile(r"(increased|more) (Damage taken|\w* ?Damage taken|Attribute Requirements|Mana Cost|Cost of|"
                      r".*(?:on|against) you\b)|"
                      r"(reduced|less) (?!.*(taken|on you|against you|Cost|Requirements|Charges used|per use))"
                      r".*(Life|Mana|Spirit|Speed|Damage|Armour|Evasion|Energy Shield|Rarity|Recovery|Resistance|"
                      r"Chance|Duration|Area|Radius|Range|Charges gained|Attributes|Strength|Dexterity|Intelligence)|"
                      r"^(You )?(Lose|Take) ", re.I)


@dataclass
class Mod:
    text: str
    group: str           # explicit / implicit / enchant / skill
    id: str | None = None
    value: float | None = None
    rolls: list = field(default_factory=list)  # (Wert, Minimum, Maximum) wie im Item-Text

    @property
    def upper(self):
        """'30% reduced X' sucht die Trade-Seite als höchstens -30; '-10% to X' bleibt ein Mindestwert."""
        return (self.value or 0) < 0 and not re.search(r"(?<![\w.])-\d", self.text)

    def near_max(self, share):
        """Mindestwert, falls der Roll im obersten Bereich liegt (share = 0.9: oberste 10 %), sonst None."""
        span = sum(hi - lo for _, lo, hi in self.rolls)
        if self.value is None or span <= 0 or DRAWBACK.search(self.text):
            return None
        quality = sum(v - lo for v, lo, _ in self.rolls) / span
        if quality < share - 1e-9:
            return None
        shown = -self.value if self.upper else self.value
        limit = shown - (quality - share) * span / max(1, len(NUM.findall(self.text)))
        limit = min(shown, math.floor(limit * 100 + 1e-6) / 100)
        return -limit if self.upper else limit


@dataclass
class Item:
    rarity: str = ""
    cls: str = ""
    name: str = ""
    base: str | None = None
    category: str | None = None
    props: dict = field(default_factory=dict)
    ilvl: int = 0
    stack: int = 1
    quality: int = 0
    level: int = 0
    corrupted: bool = False
    mirrored: bool = False
    identified: bool = True
    mods: list = field(default_factory=list)

    @property
    def slot(self):
        c = self.category or ""
        if c.startswith("weapon"):
            return "weapon"
        return "armour" if c.startswith("armour") and c != "armour.quiver" else ""


def _number(text):
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
    return float(m.group().replace(",", "")) if m else 0.0


def _avg_damage(text):
    return sum((float(a.replace(",", "")) + float(b.replace(",", ""))) / 2
               for a, b in re.findall(r"([\d,]+)-([\d,]+)", text))


def clean_mod(line):
    """'+143(124-151) to Evasion Rating (desecrated)' -> '+143 to Evasion Rating'"""
    line = re.sub(r"\s+—\s+Unscalable Value\s*$", "", line.strip())
    line = re.sub(r"\s*\((?:implicit|enchant|rune|fractured|crafted|desecrated|mutated)\)\s*$", "", line)
    line = re.sub(r"(?<=\d)\(-?[\d.]+(?:-+[\d.]+)?\)", "", line)
    return line.replace("(...)", "").strip()


def parse_item(text, data):
    text = text.replace("\r", "").strip()
    if not re.search(r"^Rarity: ", text, re.M):
        raise PriceError("Kein Item erkannt. Maus über ein Item halten (Spielsprache Englisch).")
    sections = [s.strip("\n") for s in SPLIT.split(text)]
    it = Item()
    names = []
    for line in sections[0].splitlines():
        if line.startswith("Item Class: "):
            it.cls = line[12:].strip()
        elif line.startswith("Rarity: "):
            it.rarity = line[8:].strip()
        elif line.strip() and not line.startswith("You cannot use"):
            names.append(re.sub(r"^Superior ", "", line.strip()))
    it.name = names[0] if names else "?"
    it.category = CATEGORY.get(it.cls)
    it.identified = not re.search(r"^Unidentified\b", text, re.M)
    it.corrupted = bool(re.search(r"^(Twice )?Corrupted$", text, re.M))
    it.mirrored = bool(re.search(r"^Mirrored$", text, re.M))
    it.base = names[1] if len(names) > 1 else data.find_type(it.name)
    if it.base and it.base not in data.types:
        it.base = data.find_type(it.base) or it.base

    has_headers = bool(re.search(r"^\{ ", text, re.M))
    for sec in sections[1:]:
        if re.search(r"^\{ ", sec, re.M):
            _parse_mod_section(sec, it, data)
            continue
        for line in sec.splitlines():
            line = line.strip()
            m = re.match(r"^([A-Z][A-Za-z ]+): (.+)$", line)
            if line.startswith("Grants Skill:"):
                _add_mod(it, data, [line], "skill")
            elif line.endswith("(enchant)"):
                _add_mod(it, data, [line], "enchant")
            elif line.endswith("(implicit)"):
                _add_mod(it, data, [line], "implicit")
            elif line.endswith("(rune)"):
                pass  # Runen sind austauschbar und stecken schon in den Item-Werten
            elif m:
                it.props.setdefault(m[1], m[2])
            elif not has_headers and it.ilvl:
                # Einfaches Kopieren ohne Mod-Überschriften
                if data.match_stat(clean_mod(line), "explicit", it.slot):
                    _add_mod(it, data, [line], "explicit")
        it.ilvl = it.ilvl or int(_number(it.props.get("Item Level", "0")))
    it.stack = int(_number(it.props.get("Stack Size", "1").split("/")[0])) or 1
    it.quality = int(_number(it.props.get("Quality", "0")))
    it.level = int(_number(it.props.get("Level", "0")))
    return it


def _parse_mod_section(sec, it, data):
    group, lines = None, []

    def flush():
        if group and lines:
            _add_mod(it, data, lines, group)

    for line in sec.splitlines():
        line = line.strip()
        if line.startswith("{ "):
            flush()
            head = line.split("Modifier")[0]
            group, lines = ("implicit" if "Implicit" in head else
                            "enchant" if "Enchant" in head else "explicit"), []
        elif line.startswith("Grants Skill:"):
            _add_mod(it, data, [line], "skill")
        elif line and not re.match(r"^\(.*\)$", line):  # Erklärtexte in Klammern überspringen
            lines.append(line)
    flush()


def _add_mod(it, data, lines, group):
    rolls = [[(float(v), min(float(a), float(b)), max(float(a), float(b))) for v, a, b in ROLL.findall(x)]
             for x in lines]
    lines = [clean_mod(x) for x in lines]
    # Manche Stats gehen über zwei Zeilen: erst den längsten Block versuchen
    i = 0
    while i < len(lines):
        for j in range(len(lines), i, -1):
            text = " ".join(lines[i:j])
            hit = data.match_stat(text, group, it.slot)
            if hit or j == i + 1:
                break
        sid, value = hit or (None, None)
        found = [r for part in rolls[i:j] for r in part]
        same = next((m for m in it.mods if sid and m.id == sid), None)
        if same and value is not None and same.value is not None:
            same.rolls += found
            same.value += value  # die Trade-Seite addiert gleiche Stats ebenfalls
            same.text = re.sub(NUM, lambda m: f"{same.value:+g}" if m.group()[0] in "+-" else f"{same.value:g}",
                               same.text, count=1) if " to #" not in NUM.sub("#", same.text) else same.text
        else:
            it.mods.append(Mod(text, group, sid, value, found))
        i = j


# ---------------------------------------------------------------- Filter

@dataclass
class Filter:
    label: str
    kind: str            # stat / equip / type / ilvl / corrupted / misc / map
    id: str = ""
    value: float | None = None
    limit: float | None = None   # Mindestwert, mit upper=True Höchstwert
    on: bool = False
    upper: bool = False          # limit ist ein Höchstwert


# Bringt kaum Wert: anzeigen, aber nicht automatisch mitsuchen
JUNK = re.compile(r"Light Radius|Stun Threshold|Attribute Requirements|Thorns|Life Regeneration per|"
                  r"per enemy killed|Bleeding on You|Poison on You|Ignite on You|Stun Buildup|"
                  r"Accuracy Rating|Freeze Threshold|Mana Regeneration Rate", re.I)
IN_DPS = re.compile(r"^(Adds [\d.]+ to [\d.]+ \w+ Damage|[\d.]+% increased (Physical Damage|Attack Speed)|"
                    r"\+?[\d.]+ to Accuracy Rating|\+?[\d.]+% to Critical Hit Chance)$", re.I)
IN_DEFENCE = re.compile(r"^(\+?[\d.]+ to (Armour|Evasion Rating|maximum Energy Shield|maximum Runic Ward)|"
                        r"[\d.]+% increased (Armour|Evasion|Energy Shield|Runic Ward|Block chance).*)$", re.I)
SINGLE_RES = re.compile(r"^([+-]?[\d.]+)% to (Fire|Cold|Lightning) Resistance$", re.I)
ALL_RES = re.compile(r"^([+-]?[\d.]+)% to all Elemental Resistances$", re.I)


def tidy(v):
    return round(v) if abs(v) >= 10 else round(v, 1)


def build_filters(it, tolerance=0.9, maxroll=0.9):
    out = []

    def lim(v):
        if 0 < v < 10 and v == int(v):  # kleine ganze Zahlen nicht abrunden: +3 Level bleibt +3
            return math.ceil(v * tolerance)
        return tidy(v * tolerance)

    unique = it.rarity == "Unique"
    p = it.props
    if it.category and it.category.startswith("weapon") and it.category not in CASTER:
        aps = _number(p.get("Attacks per Second", "0"))
        phys = _avg_damage(p.get("Physical Damage", "")) * aps
        ele = sum(_avg_damage(p.get(f"{e} Damage", "")) for e in ("Elemental", "Fire", "Cold", "Lightning")) * aps
        chaos = _avg_damage(p.get("Chaos Damage", "")) * aps
        total = phys + ele + chaos
        if total:
            mostly_phys = phys >= 0.7 * total
            out.append(Filter("DPS gesamt", "equip", "dps", total, lim(total), not unique and not mostly_phys))
            if phys:
                out.append(Filter("Physischer DPS", "equip", "pdps", phys, lim(phys), not unique and mostly_phys))
            if ele:
                out.append(Filter("Elementar-DPS", "equip", "edps", ele, lim(ele)))
    if it.slot == "armour" and not unique:
        vals = {fid: _number(p.get(n, "0")) for n, fid in
                (("Armour", "ar"), ("Evasion Rating", "ev"), ("Energy Shield", "es"))}
        for (fid, v), n in zip(vals.items(), ("Armour", "Evasion", "Energy Shield")):
            if v:
                out.append(Filter(n, "equip", fid, v, lim(v), it.rarity in ("Rare", "Magic")))
    if p.get("Spirit"):
        v = _number(p["Spirit"])
        out.append(Filter("Spirit", "equip", "spirit", v, lim(v), not unique))

    waystone = it.category == "map.waystone"
    if waystone:
        for n, fid in (("Pack Size", "map_packsize"), ("Item Rarity", "map_iir"),
                       ("Monster Rarity", "map_rare_monsters"), ("Waystone Drop Chance", "map_bonus")):
            if p.get(n):
                v = _number(p[n])
                out.append(Filter(n, "map", fid, v, lim(v), n in ("Item Rarity", "Waystone Drop Chance")))

    ele_res, res_count = 0.0, 0
    for m in it.mods:
        if (a := SINGLE_RES.match(m.text)):
            ele_res += float(a[1])
            res_count += 1
        elif (a := ALL_RES.match(m.text)):
            ele_res += 3 * float(a[1])
            res_count += 1
    if ele_res > 0 and not unique:
        out.append(Filter("Elementar-Resistenz gesamt", "stat", "pseudo.pseudo_total_elemental_resistance",
                          ele_res, lim(ele_res), True))
    for m in it.mods:
        if not m.id:
            out.append(Filter(m.text, "unknown"))
            continue
        on = (m.group == "explicit" and not unique and not waystone and not JUNK.search(m.text)
              and not (it.slot == "weapon" and it.category not in CASTER and IN_DPS.match(m.text))
              and not (it.slot == "armour" and IN_DEFENCE.match(m.text))
              and not SINGLE_RES.match(m.text) and not ALL_RES.match(m.text)
              and not (p.get("Spirit") and "increased Spirit" in m.text))
        limit = None
        if m.value is not None:
            limit = lim(m.value) if m.value >= 0 or m.upper else tidy(m.value * (2 - tolerance))
        if unique and m.group in ("explicit", "implicit"):
            top = m.near_max(maxroll)
            if top is not None:
                on, limit = True, top
        out.append(Filter(m.text, "stat", m.id, m.value, limit, on, m.upper))

    if it.base and not unique:
        need_base = it.rarity == "Normal" or not it.identified or waystone or \
            (it.category or "").startswith(("jewel", "flask", "map", "sanctum")) or not it.category
        out.append(Filter(f"Basis: {it.base}", "type", it.base, on=need_base))
    if it.ilvl and not unique and not waystone:
        out.append(Filter("Item-Level", "ilvl", "ilvl", it.ilvl, it.ilvl,
                          (it.rarity == "Normal" or not it.identified) and it.ilvl >= 75))
    if it.rarity == "Gem":
        if it.level:
            out.append(Filter("Gem-Level", "misc", "gem_level", it.level, it.level, True))
        if it.quality:
            out.append(Filter("Qualität", "type_num", "quality", it.quality, it.quality, it.quality >= 10))
    out.append(Filter("Korrumpiert" if it.corrupted else "Nicht korrumpiert", "corrupted",
                      "true" if it.corrupted else "false",
                      on=unique or it.rarity == "Gem" or (it.corrupted and it.rarity == "Normal")))
    return out


def search_filters(it, tolerance=0.9):
    """Filter für ein per Name gesuchtes Item, das keine eigenen Werte hat."""
    out = build_filters(it, tolerance)
    for f in out:
        if f.kind == "type":
            f.on = True
    if it.rarity == "Gem":
        out.append(Filter("Gem-Level", "misc", "gem_level", 20, 20))
    elif it.rarity == "Rare":
        out.append(Filter("Item-Level", "ilvl", "ilvl", 80, 80))
    return out


def build_query(it, filters, min_count=None, status="securable", same_text=None):
    type_f, misc_f, equip_f, map_f, stats = {}, {}, {}, {}, []
    query = {"status": {"option": status}}
    wanted = 0
    if it.rarity == "Unique":
        type_f["rarity"] = {"option": "unique"}
        if it.identified:
            query["name"] = it.name
        if it.base:
            query["type"] = it.base
    elif it.rarity == "Normal":
        type_f["rarity"] = {"option": "normal"}
    elif it.rarity in ("Magic", "Rare"):
        type_f["rarity"] = {"option": "nonunique" if it.identified else it.rarity.lower()}
    if it.category and it.rarity != "Unique":
        type_f["category"] = {"option": it.category}
    if not it.identified:
        misc_f["identified"] = {"option": "false"}
    for f in filters:
        if not f.on:
            continue
        rng = None
        if f.limit is not None:
            rng = {"max": f.limit} if f.upper else {"min": f.limit}
        if f.kind == "stat":
            wanted += 1
            for sid in [f.id, *(same_text or {}).get(f.id, [])]:
                stats.append({"id": sid, **({"value": rng} if rng else {})})
        elif f.kind == "equip":
            equip_f[f.id] = rng
        elif f.kind == "map":
            map_f[f.id] = rng
        elif f.kind == "type":
            query["type"] = f.id
        elif f.kind in ("ilvl", "type_num"):
            type_f[f.id] = rng
        elif f.kind == "misc":
            misc_f[f.id] = rng
        elif f.kind == "corrupted":
            misc_f["corrupted"] = {"option": f.id}
    # Ein Item hat je Text nur eine der gleichnamigen IDs, darum zählt jeder Mod genau einmal
    min_count = wanted if min_count is None else min_count
    if min_count >= len(stats):
        query["stats"] = [{"type": "and", "filters": stats}]
    else:
        query["stats"] = [{"type": "count", "value": {"min": min_count}, "filters": stats}]
    groups = {"type_filters": type_f, "misc_filters": misc_f, "equipment_filters": equip_f, "map_filters": map_f,
              "trade_filters": {"collapse": {"option": "true"}}}
    query["filters"] = {k: {"filters": v} for k, v in groups.items() if v}
    return {"query": query, "sort": {"price": "asc"}}


# ---------------------------------------------------------------- Preise

# Gruppe der Trade-Seite -> Kategorien bei poe.ninja, in Suchreihenfolge
NINJA_TYPES = {
    "Currency": ["Currency"], "Fragments": ["Fragments"], "Forgemarks": ["Forgemarks"],
    "Verisium": ["Verisium"], "Runes": ["Runes"], "Expedition": ["Expedition", "Ritual", "Runes", "Idols"],
    "Vaal": ["SoulCores", "Currency"], "Delirium": ["Delirium", "Fragments"], "Breach": ["Breach"],
    "Ritual": ["Ritual", "Idols", "Fragments", "SoulCores"], "Abyss": ["Abyss"], "Essences": ["Essences"],
    "UncutGems": ["UncutGems"],
}


@dataclass
class Listing:
    amount: float
    currency: str
    exalted: float | None
    age: str
    info: str = ""


@dataclass
class Result:
    listings: list = field(default_factory=list)
    total: int = 0
    url: str = ""
    note: str = ""

    @property
    def values(self):
        return [x.exalted for x in self.listings if x.exalted is not None]

    @property
    def cheapest(self):
        return min(self.values, default=None)

    @property
    def typical(self):
        return statistics.median(self.values) if self.values else None


class PriceService:
    def __init__(self, league="auto", tolerance=0.9, status="securable", maxroll=0.9):
        self.data = GameData()
        self.tolerance, self.status, self.maxroll = tolerance, status, maxroll
        if league == "auto":
            league = cached_json("trade_leagues", TRADE + "data/leagues", 6 * 3600)["result"][0]["id"]
        self.league = league
        self.path = "poe2/" + urllib.parse.quote(league)

    # --- poe.ninja
    def ninja(self, type_, unique=False):
        route = "stash/current/item/overview" if unique else "exchange/current/overview"
        query = urllib.parse.urlencode({"league": self.league, "type": type_})
        return cached_json(f"ninja_{self.league}_{type_}", f"{NINJA}{route}?{query}", 3600)

    def to_exalted(self, amount, currency):
        d = self.ninja("Currency")
        ex_per_primary = d["core"]["rates"].get("exalted", 1.0)
        if currency == d["core"]["primary"]:
            return amount * ex_per_primary
        if currency == "exalted":
            return amount
        for line in d["lines"]:
            if line["id"] == currency:
                return amount * line["primaryValue"] * ex_per_primary
        return None

    @property
    def divine_rate(self):
        try:
            return self.to_exalted(1, "divine")
        except PriceError:
            return None

    def best_unit(self, ex):
        """Größte Währung, in der mindestens 1 herauskommt: (Menge, Name)."""
        units = []
        for cur, name in (("divine", "Divine"), ("chaos", "Chaos")):
            try:
                rate = self.to_exalted(1, cur)
            except PriceError:
                rate = None
            if rate:
                units.append((rate, name))
        units.append((1.0, "Exalted"))
        units.sort(reverse=True)
        # 0,995: was gerundet als 1 erscheint, zählt auch als 1
        rate, name = next((u for u in units if ex >= 0.995 * u[0]), units[-1])
        return ex / rate, name

    @staticmethod
    def number(v):
        s = f"{v:,.0f}" if v >= 100 else f"{v:,.1f}" if v >= 10 else f"{v:,.2f}"
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
        return s.rstrip("0").rstrip(",") if "," in s else s

    def fmt(self, ex):
        if ex is None:
            return "?"
        amount, name = self.best_unit(ex)
        return f"{self.number(amount)} {name}"

    def divine_share(self, ex):
        """'0,78 Divine' für Preise knapp unter 1 Divine, sonst leer."""
        div = self.divine_rate
        return f"{self.number(ex / div)} Divine" if div and 0.1 <= ex / div < 0.995 else ""

    def ninja_price(self, it):
        """(Exalted-Wert min, max, 7-Tage-Trend) von poe.ninja oder None."""
        if it.rarity == "Unique":
            type_ = self._unique_type(it)
            if not type_ or not it.identified:
                return None
            d = self.ninja(type_, True)
            hits = [x for x in d["lines"] if x["name"] == it.name and (not it.base or x["baseType"] == it.base)]
            hits = [x for x in hits if bool(x.get("corrupted")) == it.corrupted] or hits
            spark = "sparkLine"
        else:
            hits, spark = [], "sparkline"
            if it.name in self.data.static:
                group, sid = self.data.static[it.name]
                types = NINJA_TYPES.get(group, [])
            elif it.rarity == "Gem" or "Support" in it.cls:
                types, sid = ["LineageSupportGems"], None
            else:
                return None
            for t in types:
                d = self.ninja(t)
                ids = {i["id"] for i in d.get("items", []) if i["name"] == it.name} | {sid}
                hits = [x for x in d["lines"] if x["id"] in ids]
                if hits:
                    break
        hits = [x for x in hits if x.get("primaryValue")]
        if not hits:
            return None
        vals = [self.to_exalted(x["primaryValue"], d["core"]["primary"]) for x in hits]
        trend = (hits[0].get(spark) or {}).get("totalChange") if len(hits) == 1 else None
        return min(vals), max(vals), trend

    @staticmethod
    def _unique_type(it):
        c = it.category or ""
        for prefix, t in (("weapon", "UniqueWeapons"), ("armour", "UniqueArmours"), ("accessory", "UniqueAccessories"),
                          ("jewel", "UniqueJewels"), ("flask.charm", "UniqueCharms"), ("flask", "UniqueFlasks"),
                          ("map.tablet", "UniqueTablets"), ("sanctum", "UniqueSanctumRelics")):
            if c.startswith(prefix):
                return t
        return None

    # --- offizielle Trade-Seite
    def is_bulk(self, it):
        return it.name in self.data.static and it.rarity not in ("Unique", "Magic", "Rare")

    def filters(self, it):
        return build_filters(it, self.tolerance, self.maxroll)

    def search(self, it, filters, strict=False, notify=None):
        """Sucht Angebote. Ohne strict wird die Suche gelockert, bis genug Treffer da sind."""
        if not it.base and not it.category:
            raise PriceError(f"Unbekanntes Item: {it.name}")
        n = sum(f.on and f.kind == "stat" for f in filters)
        steps = [n] if strict or n < 2 else sorted({n, max(1, n - 1), max(1, (n + 1) // 2)}, reverse=True)
        res, k = None, n
        for k in steps:
            body = build_query(it, filters, k, self.status, self.data.same_text)
            new = http_json(TRADE + "search/" + self.path, body, "search", notify)
            if res is None or new.get("total", 0) > res.get("total", 0):
                res, used = new, k
            # Bei Uniques mit Top-Rolls zählt schon ein echter Vergleich mehr als viele schwächere
            if res.get("total", 0) >= (1 if it.rarity == "Unique" else 5):
                break
        out = Result(total=res.get("total", 0),
                     url=f"https://www.pathofexile.com/trade2/search/{self.path}/{res['id']}")
        if n:
            out.note = f"{used} von {n} Werten müssen passen" if used < n else "alle gewählten Werte passen"
        ids = res.get("result", [])[:10]
        if ids:
            rows = http_json(f"{TRADE}fetch/{','.join(ids)}?query={res['id']}&realm=poe2", None, "fetch", notify)
            for row in rows["result"]:
                price = row and row["listing"].get("price")
                if price:
                    out.listings.append(Listing(
                        price["amount"], price["currency"], self.to_exalted(price["amount"], price["currency"]),
                        age(row["listing"].get("indexed")), f"ilvl {row['item'].get('ilvl') or '-'}"))
        return out

    def exchange(self, it, notify=None):
        """Tauschangebote für stapelbare Items, die poe.ninja nicht kennt."""
        _, sid = self.data.static[it.name]
        body = {"query": {"status": {"option": "online"}, "have": ["exalted", "divine", "chaos"], "want": [sid]},
                "sort": {"have": "asc"}, "engine": "new"}
        res = http_json(TRADE + "exchange/" + self.path, body, "exchange", notify)
        rows = res.get("result") or {}
        out = Result(total=res.get("total", len(rows)),
                     url=f"https://www.pathofexile.com/trade2/exchange/{self.path}/{res['id']}")
        for row in rows.values():
            for o in row["listing"]["offers"]:
                each = o["exchange"]["amount"] / o["item"]["amount"]
                cur = o["exchange"]["currency"]
                out.listings.append(Listing(round(each, 3), cur, self.to_exalted(each, cur),
                                            age(row["listing"].get("indexed")), f"Vorrat {o['item'].get('stock', '?')}"))
        out.listings.sort(key=lambda x: x.exalted if x.exalted is not None else 1e18)
        out.listings = out.listings[:10]
        return out


def age(stamp):
    if not stamp:
        return ""
    from datetime import datetime, timezone
    s = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds()
    if s < 3600:
        return f"{max(1, int(s // 60))} Min"
    return f"{int(s // 3600)} Std" if s < 86400 else f"{int(s // 86400)} Tg"
