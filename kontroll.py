"""Driftstatus för Vid Sidlinjen."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path

MAPP = Path(__file__).resolve().parent
DATA = MAPP / "data"
UT = MAPP / "public" / "status.json"
MEDDELANDEN = MAPP / "meddelanden.json"
BAS = os.environ["STATUS_BAS"].rstrip("/")
LANGSAM_S = 3.0
DAGAR = 90
DELAR = [
    ("appen", "Appen", [("/", {200}, False), ("/api/health", {200}, True)]),
    ("inloggning", "Inloggning", [("/api/auth/jag", {200}, True)]),
    ("delade", "Delade pass", [("/api/delat/statuskontroll-finns-inte", {404}, True)]),
    # PO 6 dec: föräldrarnas sidor – påhittad länk ska ge «finns inte» (404) som JSON
    ("foraldrar", "Föräldravyn och helgvyn", [("/api/v/statuskontroll-finns-inte", {404}, True), ("/api/h/statuskontroll-finns-inte", {404}, True)]),
]

_ctx = ssl.create_default_context()
if os.environ.get("STATUS_OSAKER_TLS") == "1":
    _ctx.check_hostname = False
    _ctx.verify_mode = ssl.CERT_NONE


def _anrop(sokvag: str, koder: set[int], json_kravs: bool) -> tuple[bool, float]:
    start = time.monotonic()
    req = urllib.request.Request(BAS + sokvag, headers={"User-Agent": "vidsidlinjen-status/1", "Accept": "application/json, text/html"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=_ctx) as r:
            kod, kropp = r.status, r.read(4096)
    except urllib.error.HTTPError as e:
        kod, kropp = e.code, e.read(4096)
    except Exception:
        return False, time.monotonic() - start
    tid = time.monotonic() - start
    if kod not in koder:
        return False, tid
    if json_kravs:
        try:
            json.loads(kropp)
        except ValueError:
            return False, tid
    return True, tid


def mat() -> dict:
    """En mätning: per del ok/långsam/fel."""
    nu = dt.datetime.now(dt.timezone.utc)
    rad = {"tid": nu.isoformat(timespec="seconds"), "delar": {}}
    for did, _, kontroller in DELAR:
        resultat = [_anrop(*k) for k in kontroller]
        ok = all(r[0] for r in resultat)
        langsam = ok and max(r[1] for r in resultat) > LANGSAM_S
        rad["delar"][did] = "fel" if not ok else "langsam" if langsam else "ok"
    DATA.mkdir(exist_ok=True)
    with (DATA / "matningar.jsonl").open("a") as f:
        f.write(json.dumps(rad) + "\n")
    return rad


def _las_matningar() -> list[dict]:
    fil = DATA / "matningar.jsonl"
    if not fil.exists():
        return []
    gräns = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DAGAR)).isoformat()
    return [r for r in (json.loads(x) for x in fil.read_text().splitlines() if x.strip()) if r["tid"] >= gräns]


def bygg_status(senaste: dict) -> dict:
    """Det statussidan visar: läget nu, dagsstapel per del i 90 dagar och meddelanden. Inga siffror om användning."""
    matningar = _las_matningar()
    idag = dt.datetime.now(dt.timezone.utc).date()
    dagar = [(idag - dt.timedelta(days=i)).isoformat() for i in range(DAGAR - 1, -1, -1)]
    delar = []
    for did, namn, _ in DELAR:
        per_dag: dict[str, list[str]] = {}
        for r in matningar:
            if did in r["delar"]:
                per_dag.setdefault(r["tid"][:10], []).append(r["delar"][did])
        historik = []
        for d in dagar:
            v = per_dag.get(d)
            if not v:
                historik.append({"dag": d, "lage": "ingen"})
                continue
            fel = v.count("fel") / len(v)
            historik.append({"dag": d, "lage": "storning" if fel >= 0.05 else "delvis" if fel > 0 or v.count("langsam") / len(v) > 0.2 else "ok",
                             "tillganglig": round(100 * (1 - fel), 2)})
        matta = [h for h in historik if h["lage"] != "ingen"]
        delar.append({
            "id": did, "namn": namn, "nu": senaste["delar"][did], "historik": historik,
            "tillganglig_90": round(sum(h["tillganglig"] for h in matta) / len(matta), 2) if matta else None,
        })
    try:
        meddelanden = json.loads(MEDDELANDEN.read_text())
    except (OSError, ValueError):
        meddelanden = {"storningar": [], "underhall": []}
    return {"uppdaterad": senaste["tid"], "delar": delar, **meddelanden}


def kor_en_gang() -> None:
    senaste = mat()
    UT.parent.mkdir(exist_ok=True)
    tmp = UT.with_suffix(".tmp")
    tmp.write_text(json.dumps(bygg_status(senaste), ensure_ascii=False, indent=1))
    tmp.replace(UT)
    print(senaste["tid"], senaste["delar"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--loop", type=int, default=0, help="sekunder mellan kontrollerna (0 = en gång)")
    a = p.parse_args()
    while True:
        kor_en_gang()
        if not a.loop:
            break
        time.sleep(a.loop)
