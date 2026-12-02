"""Data Dragon helper: latest version + champion list, cached in analysis/cache/."""
from __future__ import annotations

import json
import os
import urllib.request

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
CHAMPS_URL = "https://ddragon.leagueoflegends.com/cdn/{v}/data/en_US/champion.json"


def _fetch_json(url: str, timeout: float = 30.0):
    req = urllib.request.Request(url, headers={"User-Agent": "mastery-curve-analysis/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _cached(name: str, url: str, refresh: bool = False):
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, name)
    if os.path.exists(path) and not refresh:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    data = _fetch_json(url)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
    return data


def latest_version(refresh: bool = False) -> str:
    try:
        return _cached("versions.json", VERSIONS_URL, refresh)[0]
    except Exception:
        if refresh:  # network failed on refresh -> fall back to cache
            return _cached("versions.json", VERSIONS_URL, False)[0]
        raise


def champions(refresh: bool = False) -> tuple[str, list[dict]]:
    """Returns (ddragon_version, [ {id:int, key:str, name, title, tags}, ... ] sorted by name)."""
    v = latest_version(refresh)
    data = _cached(f"champion_{v}.json", CHAMPS_URL.format(v=v), False)
    out = []
    for c in data["data"].values():
        out.append({
            "id": int(c["key"]),
            "key": c["id"],
            "name": c["name"],
            "title": c["title"],
            "tags": list(c.get("tags", [])),
        })
    out.sort(key=lambda c: c["name"].lower())
    return v, out


if __name__ == "__main__":
    v, ch = champions()
    print(v, len(ch), ch[0], ch[-1])
