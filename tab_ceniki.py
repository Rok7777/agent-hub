"""
Tab: Ceniki
Tok: Naloži Alemar cenik (PDF) → razčlenjevalnik prebere (brez AI) → HoReCa cenik → naročila strank → dokumenta za Alemar
"""

import streamlit as st
import json
import os
import uuid
import base64
import pathlib
import threading
from datetime import datetime, date

# ─── Poti ────────────────────────────────────────────────────────────────────
_DATA_DIR   = pathlib.Path(os.environ.get("DATA_DIR", str(pathlib.Path(__file__).parent)))
CENIKI_FILE    = str(_DATA_DIR / "ceniki.json")
PREVODI_FILE   = str(_DATA_DIR / "prevodi_slovar.json")
STAT_FILE      = str(_DATA_DIR / "narocila_statistika.json")
STRANKE_FILE   = str(_DATA_DIR / "stranke.json")
NAROCILA_FILE  = str(_DATA_DIR / "narocila.json")
PRENOVA_FILE   = str(_DATA_DIR / "prevodi_prenova_2026_12.json")
KOPIJA_PRIPONA = ".pred_prenovo_2026_12"

# ─── Konstante ────────────────────────────────────────────────────────────────
NASI_CENIKI = ["HoReCa"]
DOBAVITELJ  = "ALEMAR"
SKLOPI      = ["Gojeno", "Divjaki", "Lokalna riba"]
PODSKOPI    = ["Cele ribe", "Fileji"]
GOJENO_DRZAVE = {
    "HR": "Hrvaška", "IT": "Italija", "TR": "Turčija",
    "NO": "Norveška", "GR": "Grčija", "ES": "Španija", "FR": "Francija",
}
SKLOP_IKONA = {"Gojeno": "🐟", "Divjaki": "🌊", "Lokalna riba": "🏔️"}
PODSKLOP_IKONA = {"Cele ribe": "🐠", "Fileji": "🔪"}

# ─── Pomožne funkcije ─────────────────────────────────────────────────────────

def _secret(key, default=""):
    try:
        return st.secrets[key]
    except Exception:
        pass
    return os.environ.get(key, default)


def _prazen_nas_cenik() -> dict:
    return {
        sklop: {podsklop: [] for podsklop in PODSKOPI}
        for sklop in SKLOPI
    }


def _load_ceniki() -> list:
    try:
        if os.path.exists(CENIKI_FILE):
            with open(CENIKI_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            data.sort(key=lambda t: t.get("datum_od", ""))
            return data
    except Exception:
        pass
    return []


def _prazen_dan(t: dict) -> bool:
    return bool(t.get("dan")) and not t.get("ceniki_dob") and _prestej_artiklov(t).get("HoReCa", 0) == 0


def _save_ceniki(tedni: list):
    try:
        with open(CENIKI_FILE, "w", encoding="utf-8") as f:
            json.dump([t for t in tedni if not _prazen_dan(t)], f, ensure_ascii=False, indent=2)
    except Exception as e:
        st.error(f"Napaka shranjevanja: {e}")


def _load_stat() -> dict:
    """Naloži statistiko naročil: {dobavitelj: {naziv: stevilo}}."""
    try:
        if os.path.exists(STAT_FILE):
            with open(STAT_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_stat(stat: dict):
    try:
        with open(STAT_FILE, "w", encoding="utf-8") as f:
            json.dump(stat, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _belezi_narocilo(artikli: list):
    """Ob potrditvi naročila zabeleži kateri artikli so bili naročeni."""
    stat = _load_stat()
    for art in artikli:
        dob   = art.get("dobavitelj","") or "—"
        naziv = (art.get("naziv","") or "").strip()
        if not naziv:
            continue
        if dob not in stat:
            stat[dob] = {}
        stat[dob][naziv] = stat[dob].get(naziv, 0) + 1
    _save_stat(stat)


def _zelena_oznaka(dobavitelj: str, naziv: str) -> str:
    """Vrne zeleno oznako glede na število preteklih naročil."""
    stat = _load_stat()
    n = stat.get(dobavitelj, {}).get(naziv, 0)
    if n >= 10:
        return "🟢🟢🟢"
    elif n >= 5:
        return "🟢🟢"
    elif n >= 1:
        return "🟢"
    return ""


def _load_prevodi() -> dict:
    """Naloži shranjene prevode iz diska."""
    try:
        if os.path.exists(PREVODI_FILE):
            with open(PREVODI_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_prevodi(prevodi: dict):
    """Shrani prevode na disk."""
    try:
        with open(PREVODI_FILE, "w", encoding="utf-8") as f:
            json.dump(prevodi, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _dodaj_prevode(artikli: list):
    """Iz artiklov izvleče naziv→naziv_slo pare in jih doda v slovar."""
    prevodi = _load_prevodi()
    spremenjen = False
    for art in artikli:
        naziv     = (art.get("naziv","") or "").strip()
        naziv_slo = (art.get("naziv_slo","") or "").strip()
        if naziv and naziv_slo and naziv_slo != naziv:
            if prevodi.get(naziv) != naziv_slo:
                prevodi[naziv] = naziv_slo
                spremenjen = True
    if spremenjen:
        _save_prevodi(prevodi)


def _uporabi_prevode(artikli: list) -> list:
    """Aplicira shranjene prevode na artikle — samo za tiste brez prevoda."""
    prevodi = _load_prevodi()
    if not prevodi:
        return artikli
    for art in artikli:
        naziv     = (art.get("naziv","") or "").strip()
        naziv_slo = (art.get("naziv_slo","") or "").strip()
        if naziv and (not naziv_slo or naziv_slo == naziv):
            if naziv in prevodi:
                art["naziv_slo"] = prevodi[naziv]
    return artikli


def _prenovi_stare_prevode(tedni: list) -> list:
    """Enkratno: stare shranjene Alemar prevode zamenja z novimi (ceniki, HIT, HoReCa, slovar).
    Pred spremembo naredi varnostno kopijo. Oznaka na disku prepreči ponovitev,
    zato poznejši ročni popravki ostanejo."""
    if os.path.exists(PRENOVA_FILE):
        return tedni
    import copy, shutil
    try:
        for pot in (CENIKI_FILE, PREVODI_FILE):
            if os.path.exists(pot) and not os.path.exists(pot + KOPIJA_PRIPONA):
                shutil.copy2(pot, pot + KOPIJA_PRIPONA)
        novi = copy.deepcopy(tedni)
        n = 0

        def _posodobi(art: dict, dobavitelj: str):
            nonlocal n
            je_alemar = "ALEMAR" in (dobavitelj or "").upper()
            naziv = (art.get("naziv", "") or "").split(" Linea: ")[0].strip()
            prevod = _prevedi_alemar(naziv, samo_tocno=not je_alemar)
            if not prevod:
                return
            art["naziv"] = naziv
            if art.get("naziv_slo") != prevod:
                art["naziv_slo"] = prevod
                n += 1
            if art.get("latinski_naziv"):
                art["latinski_naziv"] = _dolocii_latinski(naziv) or art["latinski_naziv"]

        for teden in novi:
            for cenik in teden.get("ceniki_dob", []):
                for art in cenik.get("artikli", []):
                    _posodobi(art, cenik.get("dobavitelj", ""))
            for nas in teden.get("nasi_ceniki", {}).values():
                for sklop_data in nas.values():
                    seznami = [sklop_data] if isinstance(sklop_data, list) else sklop_data.values()
                    for seznam in seznami:
                        for art in seznam:
                            _posodobi(art, art.get("dobavitelj", ""))

        prevodi = _load_prevodi()
        for naziv in list(prevodi):
            prevod = _prevedi_alemar(naziv.split(" Linea: ")[0], samo_tocno=True)
            if prevod:
                prevodi[naziv] = prevod

        for pot, podatki in ((CENIKI_FILE, novi), (PREVODI_FILE, prevodi)):
            if os.path.exists(pot):
                with open(pot + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(podatki, f, ensure_ascii=False, indent=2)
                os.replace(pot + ".tmp", pot)
        with open(PRENOVA_FILE, "w", encoding="utf-8") as f:
            json.dump({"datum": datetime.now().isoformat()[:16], "zamenjanih": n}, f)
        return novi
    except Exception as e:
        st.warning(f"Prenova starih prevodov ni uspela, podatki so nespremenjeni: {e}")
        return tedni


def _ima_prevod(art: dict) -> bool:
    """Vrne True če artikel ima veljaven prevod."""
    naziv     = (art.get("naziv","") or "").strip()
    naziv_slo = (art.get("naziv_slo","") or "").strip()
    return bool(naziv_slo and naziv_slo != naziv)


def _nov_teden(datum_od: str, datum_do: str) -> dict:
    return {
        "id":          str(uuid.uuid4())[:8],
        "datum_od":    datum_od,
        "datum_do":    datum_do,
        "ustvarjen":   datetime.now().isoformat()[:10],
        "ceniki_dob":  [],
        "nasi_ceniki": {ime: _prazen_nas_cenik() for ime in NASI_CENIKI},
    }


def _fmt_datum(d) -> str:
    if not d:
        return ""
    try:
        return datetime.strptime(str(d)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except Exception:
        return str(d)


def _oznaka_dneva(t: dict) -> str:
    od, do = _fmt_datum(t.get("datum_od", "")), _fmt_datum(t.get("datum_do", ""))
    return od if od == do else f"{od} – {do}"


def _parse_datum_input(d) -> str:
    if hasattr(d, "strftime"):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, str):
        for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(d.strip(), fmt).strftime("%Y-%m-%d")
            except Exception:
                continue
    return str(d)


def _sklop_label(sklop: str, poreklo: str) -> str:
    if sklop == "Gojeno":
        drzava = GOJENO_DRZAVE.get(poreklo.upper(), poreklo)
        return f"Gojeno — {drzava}" if drzava else "Gojeno"
    return sklop


def _prestej_artiklov(teden: dict) -> dict:
    n_dob = sum(len(c.get("artikli", [])) for c in teden.get("ceniki_dob", []))
    nasi  = {}
    for ime in NASI_CENIKI:
        nc = teden.get("nasi_ceniki", {}).get(ime, {})
        total = 0
        for sklop_data in nc.values():
            if isinstance(sklop_data, dict):
                for arts in sklop_data.values():
                    total += len(arts)
            elif isinstance(sklop_data, list):
                total += len(sklop_data)
        nasi[ime] = total
    return {"dobavitelji": n_dob, **nasi}


def _migracija_stari_format(nas_cenik: dict) -> dict:
    """Migrira star format {sklop: [artikli]} v nov {sklop: {podsklop: [artikli]}}."""
    for sklop in SKLOPI:
        if sklop in nas_cenik and isinstance(nas_cenik[sklop], list):
            stari = nas_cenik[sklop]
            nas_cenik[sklop] = {ps: [] for ps in PODSKOPI}
            for art in stari:
                ps = _dolocii_podsklop(art)
                nas_cenik[sklop][ps].append(art)
    return nas_cenik


def _prerazporedi_podskope(nas_cenik: dict) -> dict:
    """Prerazporedi VSE artikle v pravilne podskope glede na naziv — popravi napačne razvrstitve."""
    for sklop in SKLOPI:
        sklop_data = nas_cenik.get(sklop, {})
        if isinstance(sklop_data, list):
            continue
        # Zberi vse artikle tega sklopa
        vsi = []
        for ps in PODSKOPI:
            vsi.extend(sklop_data.get(ps, []))
        # Počisti in razporedi na novo
        for ps in PODSKOPI:
            sklop_data[ps] = []
        for art in vsi:
            ps = _dolocii_podsklop(art)
            art["podsklop"] = ps
            sklop_data[ps].append(art)
        nas_cenik[sklop] = sklop_data
    return nas_cenik
    return nas_cenik

# ─── HTML izvoz ───────────────────────────────────────────────────────────────

def _logo_b64() -> str:
    logo_path = _DATA_DIR / "logo.png"
    if logo_path.exists():
        with open(logo_path, "rb") as f:
            return base64.b64encode(f.read()).decode()
    return ""


def _glava_html(naslov: str, podnaslov: str, logo_b64: str = "") -> str:
    logo_tag = (f'<img src="data:image/png;base64,{logo_b64}" style="height:48px;width:auto;margin-right:12px;" alt="logo">'
                if logo_b64 else "")
    return (f'<div style="display:flex;align-items:flex-start;gap:0;margin-bottom:10px;'
            f'padding-bottom:8px;border-bottom:2px solid #e8742a;">'
            f'{logo_tag}'
            f'<div style="line-height:1.5;font-size:11px;color:#444;">'
            f'<strong style="font-size:13px;color:#222;display:block;">Oltre Con d.o.o.</strong>'
            f'Orehovlje 2/f, 5291 Miren<br>Davčna št.: SI19211210</div></div>'
            f'<div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:6px;">'
            f'<div style="font-size:14px;font-weight:500;color:#222;">{naslov}</div>'
            f'<div style="font-size:10px;color:#777;">{podnaslov}</div></div>')


def _sklop_html_izvoz(sklop_naziv: str, artikli: list) -> str:
    if not artikli:
        return ""
    sortirani = sorted(artikli, key=lambda a: (a.get("naziv_slo") or a.get("naziv","")).lower())
    vrstice = ""
    for art in sortirani:
        naziv_prikaz = art.get("naziv_slo") or art.get("naziv","")
        lat = art.get("latinski_naziv","")
        lat_txt = f' <span style="color:#777;font-size:9px;font-style:italic;">({lat})</span>' if lat else ""
        por = f' <span style="color:#999;font-size:9px;">{art.get("poreklo","")}</span>' if art.get("poreklo") else ""
        cena = float(art.get("cena_prodajna") or art.get("cena") or 0)
        cena_str = f"{cena:.2f} €/{art.get('enota') or 'kg'}".replace(".", ",", 1) if cena > 0 else "—"
        vrstice += (f'<tr style="border-bottom:0.5px solid #eee;">'
                    f'<td style="padding:2px 4px;color:#222;">{naziv_prikaz}{lat_txt}{por}</td>'
                    f'<td style="padding:2px 4px;text-align:right;color:#222;white-space:nowrap;">{cena_str}</td>'
                    f'</tr>')
    return (f'<div style="font-size:10px;font-weight:500;color:#e8742a;text-transform:uppercase;'
            f'letter-spacing:0.07em;padding:3px 0 2px;border-bottom:1px solid #f5c9a0;margin-bottom:2px;">{sklop_naziv}</div>'
            f'<table style="width:100%;border-collapse:collapse;margin-bottom:6px;"><tbody>{vrstice}</tbody></table>')

# ─── Parsanje dokumentov ──────────────────────────────────────────────────────


_FILEJI_KW = {
    "file", "filé", "filet", "filone", "trancio", "anello",
    "suprema", "lomo", "darnes", "steak", "trance",
    "fillet", "fille", "fillets"
}

def _dolocii_podsklop(art: dict) -> str:
    """Določi podsklop na podlagi naziva — preveri originalni in SLO naziv."""
    # Preveri vse možne nazive
    naziv_orig = art.get("naziv","").lower()
    naziv_slo  = art.get("naziv_slo","").lower()
    naziv_lat  = art.get("latinski_naziv","").lower()
    skupaj     = f"{naziv_orig} {naziv_slo}"

    # Preveri ključne besede za filelje
    for kw in _FILEJI_KW:
        if kw in skupaj:
            return "Fileji"

    # Preveri s presledki za krajše besede (prepreči false positive)
    for kw in ["file", "filé"]:
        if f" {kw} " in f" {skupaj} " or skupaj.startswith(kw) or skupaj.endswith(kw):
            return "Fileji"

    return "Cele ribe"


# ─── Slovar za prevajanje (IT → SLO) ─────────────────────────────────────────

# Alemar: točni prevodi po celotnem nazivu iz cenika (cenik 09.12.2026).
# Ključ = naziv z velikimi črkami in enojnimi presledki (glej _norm_naziv).
_ALEMAR_PREVODI = {
    "ANELLO DI TOTANO GIGANTE DEL PACIFICO IN SALAMOIA DECONGELATO": "TOTANI (orjaški pacifiški lignji), obročki, v slanici, odtaljeni",
    "SEPPIA GROSSA PULITA CS7KG DECONGELATA 500/1000": "SIPA, velika, očiščena, zaboj 7 kg, odtaljena, 500-1000g",
    "SEPPIA PICCOLA PULITA CS5KG DECONGELATA 100/200": "SIPA, mala, očiščena, zaboj 5 kg, odtaljena, 100-200g",
    "STRISCE DI TOTANO GIGANTE DEL PACIFICO IN SALAMOIA DECONGELATO": "TOTANI (orjaški pacifiški lignji), trakovi, v slanici, odtaljeni",
    "TENTACOLI (CIUFFI) DI TOTANO IN SALAMOIA DECONGELATO": "TOTANI, lovke, v slanici, odtaljene",
    "UOVA DI SEPPIA CS3KG DECONGELATO": "SIPA, ikre, zaboj 3 kg, odtaljene",
    "ANGUILLA 600/800": "JEGULJA, 600-800g",
    "ANGUILLA 800/1000": "JEGULJA, 800-1000g",
    "ANGUILLA SPINATA \"APERTA A LIBRO\"": "JEGULJA, brez kosti, odprta (metuljček)",
    "ARROSTO DI SALMONE E MERLUZZO": "PEČENKA (rolada) iz lososa in polenovke",
    "ASTICE AMERICANO CANADA 450/600": "JASTOG, Amerika, Kanada, 450-600g",
    "ASTICE AMERICANO USA (450/600)": "JASTOG, Amerika, ZDA, (450-600g)",
    "ASTICE EUROPEO 1300/1700": "JASTOG, Evropa, 1300-1700g",
    "ASTICE EUROPEO 1500/2000": "JASTOG, Evropa, 1500-2000g",
    "ASTICE EUROPEO 400/600": "JASTOG, Evropa, 400-600g",
    "ASTICE EUROPEO 600/800": "JASTOG, Evropa, 600-800g",
    "ASTICE EUROPEO 800/1300": "JASTOG, Evropa, 800-1300g",
    "BRANZINO CROAZIA 1000/1500": "BRANCIN, Hrvaška, 1000-1500g",
    "BRANZINO CROAZIA 1000/1500 CROMARIS": "BRANCIN, Hrvaška, 1000-1500g, Cromaris",
    "BRANZINO CROAZIA 1500/2000": "BRANCIN, Hrvaška, 1500-2000g",
    "BRANZINO CROAZIA 1500/2000 CROMARIS": "BRANCIN, Hrvaška, 1500-2000g, Cromaris",
    "BRANZINO CROAZIA 200/300": "BRANCIN, Hrvaška, 200-300g",
    "BRANZINO CROAZIA 2000/3000": "BRANCIN, Hrvaška, 2000-3000g",
    "BRANZINO CROAZIA 300/400": "BRANCIN, Hrvaška, 300-400g",
    "BRANZINO CROAZIA 300/400 CROMARIS": "BRANCIN, Hrvaška, 300-400g, Cromaris",
    "BRANZINO CROAZIA 3000+": "BRANCIN, Hrvaška, 3000g+",
    "BRANZINO CROAZIA 400/600": "BRANCIN, Hrvaška, 400-600g",
    "BRANZINO CROAZIA 400/600 CROMARIS": "BRANCIN, Hrvaška, 400-600g, Cromaris",
    "BRANZINO CROAZIA 600/800": "BRANCIN, Hrvaška, 600-800g",
    "BRANZINO CROAZIA 600/800 CROMARIS": "BRANCIN, Hrvaška, 600-800g, Cromaris",
    "BRANZINO CROAZIA 800/1000": "BRANCIN, Hrvaška, 800-1000g",
    "BRANZINO CROAZIA 800/1000 CROMARIS": "BRANCIN, Hrvaška, 800-1000g, Cromaris",
    "BRANZINO GRECIA 200/300": "BRANCIN, Grčija, 200-300g",
    "BRANZINO GRECIA 300/400": "BRANCIN, Grčija, 300-400g",
    "BRANZINO GRECIA 400/600": "BRANCIN, Grčija, 400-600g",
    "BRANZINO GRECIA 600/800": "BRANCIN, Grčija, 600-800g",
    "BRANZINO GRECIA 800/1000": "BRANCIN, Grčija, 800-1000g",
    "BRANZINO SPAGNA 1400/1800": "BRANCIN, Španija, 1400-1800g",
    "BRANZINO SPAGNA 1800/2600": "BRANCIN, Španija, 1800-2600g",
    "CALAMARO 100/300 ESTERO": "LIGNJI, 100-300g, tuji izvor",
    "CALAMARO 50/100 ESTERO": "LIGNJI, 50-100g, tuji izvor",
    "CALAMARO FARCITO CON MACINATO DI MERLUZZO": "LIGNJI, polnjeni z mleto polenovko",
    "CAPPASANTA ATLANTICA INTERA": "JAKOBOVA POKROVAČA (atlantska), cela",
    "CAPPASANTA ATLANTICA M/GUSCIO (1X3)": "JAKOBOVA POKROVAČA (atlantska), pollupina, 1 × 3",
    "CODA DI ROSPO 1000/2000": "MORSKA SPAKA (repi), 1000-2000g",
    "CODA DI ROSPO 500/1000": "MORSKA SPAKA (repi), 500-1000g",
    "CUORE DI MERLUZZO D'ALASKA": "ALJAŠKI POLAK, file (hrbet)",
    "CUORE DI MERLUZZO NORDICO 200/400": "POLENOVKA (Trska), file (hrbet), 200-400g",
    "DENTICE GIBBOSO 1000/2000 PESCATO": "ZOBATEC (debeloglavi), 1000-2000g, divji",
    "DENTICE GIBBOSO 2000/3000 PESCATO": "ZOBATEC (debeloglavi), 2000-3000g, divji",
    "DENTICE GIBBOSO 3000/5000 PESCATO": "ZOBATEC (debeloglavi), 3000-5000g, divji",
    "DENTICE GIBBOSO 5000/9000 PESCATO": "ZOBATEC (debeloglavi), 5000-9000g, divji",
    "DENTICE GIBBOSO 9000+ PESCATO": "ZOBATEC (debeloglavi), 9000g+, divji",
    "FILETTO DI SALMONE NORVEGIA 4/5 1400/1800 (PESO INTERO)": "LOSOS (Atlantski), file, Norveška, riba 4-5 kg, 1400-1800g (teža cele ribe)",
    "FILETTO DI SALMONE NORVEGIA 5/6 1800/2200 (PESO INTERO)": "LOSOS (Atlantski), file, Norveška, riba 5-6 kg, 1800-2200g (teža cele ribe)",
    "FILETTO DI SARDINA": "SARDELE, file",
    "FILETTO DI STOCCAFISSO AMMOLLATO": "POLENOVKA (Trska, štokfiš), namočena, file",
    "FILETTO HALIBUT SPAGNA DECONGELATO": "HALIBUT, file, Španija, odtaljen",
    "FILETTO MERLUZZO EGLEFINO 100/150": "VAHNJA, file, 100-150g",
    "FILETTO MOLVA 300/800": "LENG, file, 300-800g",
    "FILETTO NASELLO": "OSLIČ, file",
    "FILETTO PERSICO AFRICANO (3 KG)": "NILSKI OSTRIŽ, file, 3 kg",
    "FILETTO PLATESSA 00 S/P DEKKER": "MORSKA PLOŠČA (Platesa), file, 00, brez kože, Dekker",
    "FILETTO PLATESSA L S/P DEKKER": "MORSKA PLOŠČA (Platesa), file, L, brez kože, Dekker",
    "FILETTO SALMERINO 150/200": "ZLATOVČICA, file, 150-200g",
    "FILETTO SALMONE SUP.NORVEGIA 4/5 1200/1500 PESO NETTO": "LOSOS (Atlantski), superior, file, Norveška, riba 4-5 kg, 1200-1500g, neto teža",
    "FILETTO SALMONE SUP.NORVEGIA 5/6 1800/2200 PESO NETTO": "LOSOS (Atlantski), superior, file, Norveška, riba 5-6 kg, 1800-2200g, neto teža",
    "FILETTO TROTA NORMALE": "POSTRV, file",
    "FILETTO TROTA SALMONATA": "LOSOSOVA POSTRV, file",
    "FILONE DI TONNO OBESO SUPERFROZEN": "TUN (velikooki), filon, Super frozen",
    "FILONE DI TONNO PINNA GIALLA SUPERFROZEN": "TUN (rumenoplavuti), filon, Super frozen",
    "FILONE TONNO A PINNE GIALLE (CON VASCHETTA) 3KG CIRCA": "TUN (rumenoplavuti), filon (s pladnjem), pribl. 3 kg",
    "FILONE TONNO A PINNE GIALLE (FRIME NATURALE) 3 KG CIRCA": "TUN (rumenoplavuti), filon (Frime, naravni), pribl. 3 kg",
    "FILONE TONNO A PINNE GIALLE (FRIME READY TO EAT) 3 KG CIRCA": "TUN (rumenoplavuti), filon (Frime, pripravljen za uživanje), pribl. 3 kg",
    "FILONE TONNO A PINNE GIALLE CARTHAGO (SENZA VASCHETTA) 3 KG CIRCA": "TUN (rumenoplavuti), filon, Carthago, (brez pladnja), pribl. 3 kg",
    "FILONE TONNO A PINNE GIALLE II S/VUOTO 3KG CIRCA": "TUN (rumenoplavuti), filon, II., vak.pak., pribl. 3 kg",
    "FISH BURGER DI TROTA - VEDI ETICHETTA -": "MEDALJON POSTRVI (Fishburger), glej etiketo",
    "GANASCE DI ROSPO": "MORSKA SPAKA, lička",
    "GRANCEOLA ATLANTICA FEMMINA 500/900": "MORSKI PAJEK, samica, Atlantik, 500-900g",
    "GRANCEOLA ATLANTICA MASCHIO 1300+": "MORSKI PAJEK, samec, Atlantik, 1300g+",
    "GRANCEOLA ATLANTICA MASCHIO 800/1300": "MORSKI PAJEK, samec, Atlantik, 800-1300g",
    "GRANCIPORRO ATLANTICO 600/1200": "RAKOVICA (velika), Atlantik, 600-1200g",
    "LATTERINO": "GIRICE",
    "MERLUZZO NORDICO II": "POLENOVKA (Trska), II.",
    "MOLO INTERO ESTERO": "MOLI, celi, tuji izvor",
    "MOSCARDINO SPAGNA": "MUŠKATNA HOBOTNICA, Španija",
    "OMBRINA BOCCADORO CROAZIA 3000/4000 CROMARIS": "GRBA, Hrvaška, 3000-4000g, Cromaris",
    "OMBRINA BOCCADORO CROAZIA 4000+ CROMARIS": "GRBA, Hrvaška, 4000g+, Cromaris",
    "OMBRINA OCELLATA 3000/5000": "GRBA (rdeča), 3000-5000g",
    "ORATA CROAZIA 1000/1500 CROMARIS": "ORADA, Hrvaška, 1000-1500g, Cromaris",
    "ORATA CROAZIA 200/300": "ORADA, Hrvaška, 200-300g",
    "ORATA CROAZIA 300/400": "ORADA, Hrvaška, 300-400g",
    "ORATA CROAZIA 300/400 CROMARIS": "ORADA, Hrvaška, 300-400g, Cromaris",
    "ORATA CROAZIA 400/600": "ORADA, Hrvaška, 400-600g",
    "ORATA CROAZIA 400/600 CROMARIS": "ORADA, Hrvaška, 400-600g, Cromaris",
    "ORATA CROAZIA 600/800 CROMARIS": "ORADA, Hrvaška, 600-800g, Cromaris",
    "ORATA CROAZIA 800/1000 CROMARIS": "ORADA, Hrvaška, 800-1000g, Cromaris",
    "ORATA GRECIA 200/300": "ORADA, Grčija, 200-300g",
    "ORATA GRECIA 300/400": "ORADA, Grčija, 300-400g",
    "ORATA GRECIA 400/600": "ORADA, Grčija, 400-600g",
    "ORATA GRECIA 600/800": "ORADA, Grčija, 600-800g",
    "ORATA PESCATA 300/500": "ORADA, divja, 300-500g",
    "PAGRO MAGGIORE 1000+": "PAGAR (japonski), 1000g+",
    "PAGRO MAGGIORE 600/800": "PAGAR (japonski), 600-800g",
    "PAGRO MAGGIORE 800/1000": "PAGAR (japonski), 800-1000g",
    "PESCE SAN PIETRO 1000/2000 MAROCCO": "KOVAČ, 1000-2000g, Maroko",
    "PESCE SAN PIETRO 2000/3000 MAROCCO": "KOVAČ, 2000-3000g, Maroko",
    "PESCE SPADA FILONE EXTRA 3 KG CIRCA DECONGELATO": "MEČARICA, filon, extra, pribl. 3 kg, odtaljen",
    "PESCE SPADA FRESCO SPAGNA": "MEČARICA, sveža, Španija",
    "POLPA DI GRANCHIO PASTORIZZATA (500GR)": "RAKOVICA, meso, pasterizirano, 500 g",
    "POLPO SCOGLIO": "HOBOTNICA (skalna)",
    "RANA PESCATRICE 1000/2000": "MORSKA SPAKA, cela, 1000-2000g",
    "RANA PESCATRICE 500/1000": "MORSKA SPAKA, cela, 500-1000g",
    "RICCIOLA 4/6 ALLEVATA SPAGNA": "GOF, riba 4-6 kg, gojen, Španija",
    "RICCIOLA OCEANICA ALLEVATA 800/1500": "GOF (rumenorepi), gojen, 800-1500g",
    "RICCIOLA OCEANICA FRESCA 3/5000": "GOF (rumenorepi), 3-5 kg, svež",
    "ROMBO CHIODATO 1000/1500": "ROMB, 1000-1500g",
    "ROMBO CHIODATO 1500/2000": "ROMB, 1500-2000g",
    "ROMBO CHIODATO 2000/3000": "ROMB, 2000-3000g",
    "ROMBO CHIODATO 3000/4000": "ROMB, 3000-4000g",
    "ROMBO CHIODATO 4000/5000": "ROMB, 4000-5000g",
    "ROMBO CHIODATO 800/1000": "ROMB, 800-1000g",
    "ROMBO CHIODATO OLANDA 500/1000": "ROMB, Nizozemska, 500-1000g",
    "SALMONE SCOZIA 4000/5000 LABEL ROUGE": "LOSOS (Atlantski), Škotska, 4000-5000g, Label Rouge",
    "SALMONE SCOZIA 5000/6000 LABEL ROUGE": "LOSOS (Atlantski), Škotska, 5000-6000g, Label Rouge",
    "SALMONE SUP.NORVEGIA 4/5": "LOSOS (Atlantski), superior, Norveška, riba 4-5 kg",
    "SALMONE SUP.NORVEGIA 5/6": "LOSOS (Atlantski), superior, Norveška, riba 5-6 kg",
    "SCORFANO 1000/2000 MAROCCO": "ŠKARPENA, 1000-2000g, Maroko",
    "SEPPIA NERA 100/300 ESTERA": "SIPA, neočiščena, 100-300g, tuji izvor",
    "SEPPIA NERA 300/500 FRANCIA": "SIPA, neočiščena, 300-500g, Francija",
    "SGOMBRO FRANCIA 3/5 PZ": "SKUŠA, 3/5 kos/kg, Francija",
    "SGOMBRO SPAGNA": "SKUŠA, Španija",
    "SOASO ESTERO 200/500": "ROMB (GLADKI), tuji izvor, 200-500g",
    "SOASO ESTERO 500/1000": "ROMB (GLADKI), tuji izvor, 500-1000g",
    "SOGLIOLA ALLEVATA 400/600": "MORSKI LIST, gojen, 400-600g",
    "SPIEDINO GHIOTTO": "RIBJE NABODALO »ghiotto«",
    "STOCCAFISSO AMMOLLATO": "POLENOVKA (Trska, štokfiš), namočena",
    "TRACINA 100/200": "MORSKI ZMAJ (pauk), 100-200g",
    "TRIGLIA DI SCOGLIO 100/200 OLANDA": "TRLJA (Bradač, progasti), 100-200g, Nizozemska",
    "TRIGLIA DI SCOGLIO 200/400 OLANDA": "TRLJA (Bradač, progasti), 200-400g, Nizozemska",
    "TROTA NORMALE EVISCERATA": "POSTRV, očiščena (brez drobovja)",
    "TROTA NORMALE INTERA": "POSTRV, cela",
    "TROTA SALMONATA EVISCERATA": "LOSOSOVA POSTRV, očiščena (brez drobovja)",
    "TROTA SALMONATA INTERA": "LOSOSOVA POSTRV, cela",
    "ACETO DI VINO BIANCO ALLE ERBE DI PROVENZA 200ML": "BELI VINSKI KIS s provansalskimi zelišči, 200 ml",
    "ACQUA SALATA SPRAY \"MARENTIA\" 100 ML CT 12 PZ": "SLANA (MORSKA) VODA, razpršilo, »Marentia«, 100 ml, karton 12 kos",
    "ACQUA SALATA TANICA \"MARENTIA\" 3 LT": "SLANA (MORSKA) VODA, ročka, »Marentia«, 3 l",
    "ACQUA SALATA TANICA \"MARENTIA\" 5 LT": "SLANA (MORSKA) VODA, ročka, »Marentia«, 5 l",
    "ALGA NORI X 1 KG": "ALGA NORI, 1 kg",
    "ALICI SOTTO SALE (LATTA IN PLASTICA DA 850 GR)": "INČUNI, soljeni, plastična posoda 850 g",
    "BACCALA' MANTECATO C/AGLIO 150 G": "POLENOVKA (Bakala), namaz (mantecato) s česnom, 150 g",
    "BACCALA' MANTECATO C/OLIVE 150 G": "POLENOVKA (Bakala), namaz (mantecato) z olivami, 150 g",
    "BACCALA' MANTECATO C/PEPE 150 G": "POLENOVKA (Bakala), namaz (mantecato) s poprom, 150 g",
    "BACCALA' MANTECATO CON CAPPERI UHT 90 G": "POLENOVKA (Bakala), namaz (mantecato) s kaprami, UHT, 90 g",
    "BACCALA' MANTECATO CON OLIVE UHT 90 G": "POLENOVKA (Bakala), namaz (mantecato) z olivami, UHT, 90 g",
    "BACCALA' MANTECATO CON PEPE UHT 90 G": "POLENOVKA (Bakala), namaz (mantecato) s poprom, UHT, 90 g",
    "BACCALA' MANTECATO NATURALE 200 G": "POLENOVKA (Bakala), namaz (mantecato), naravni, 200 g",
    "BACCALA' MANTECATO NATURALE 500 G": "POLENOVKA (Bakala), namaz (mantecato), naravni, 500 g",
    "BACCALA' MANTECATO NATURALE UHT 90 G": "POLENOVKA (Bakala), namaz (mantecato), naravni, UHT, 90 g",
    "BACCALA' MOLVA SALATO 1000/1500": "POLENOVKA (Leng), soljena, 1000-1500g",
    "BAFFA INTERA SALMONE SCOZIA 1.6/2.2 AFFUMICATO \"BOTTEGA DEL MARE\"": "LOSOS, dimljen, cela stran (file) 1,6-2,2 kg, Škotska, »Bottega del Mare«",
    "BOTTARGA DI MUGGINE 71/100 GR": "BOTARGA CIPLJA (soljene ikre), 71-100 g",
    "BOTTARGA DI TONNO 70/100": "BOTARGA TUNA (soljene ikre), 70-100g",
    "COLATURA DI ALICI 100 ML": "IZVLEČEK INČUNOV (Colatura), 100 ml",
    "FEGATO RANA PESCATRICE 125 GR": "MORSKA SPAKA, jetra, 125 g",
    "FILETTI ALICI DEL CANTABRICO IN OLIO OLIVA DA 50 GR (CTX12PZ) AGROMAR": "INČUNI, »Cantabrico«, fileji v oljčnem olju, 50 g, karton 12 kos, Agromar",
    "FILETTI ALICI DEL CANTABRICO IN OLIO OLIVA DA 550 GR (CTX6PZ) AGROMAR": "INČUNI, »Cantabrico«, fileji v oljčnem olju, 550 g, karton 6 kos, Agromar",
    "FILETTI ALICI MARINATE (CT12X1KG)": "SARDONI, fileji marinirani, karton 12 × 1 kg",
    "FILETTI DI ALICI MARINATE CON PREZZEMOLO 1 KG": "SARDONI, fileji marinirani, s peteršiljem, 1 kg",
    "FILETTI DI ALICI MARINATE CON PREZZEMOLO 200 GR": "SARDONI, fileji marinirani, s peteršiljem, 200 g",
    "GAMBERETTO BOREALE VASO 450 GR CONF. 6 PZ": "KOZICE (severne), kozarec, 450 g, pakiranje 6 kos",
    "GAMBERETTO BOREALE VASO 900 GR CONF. 6 PZ": "KOZICE (severne), kozarec, 900 g, pakiranje 6 kos",
    "NERO DI SEPPIA BLISTER 2X4GR AST.8GR LA NEF": "SIPINO ČRNILO, zavoj 2 × 4 g (skupaj 8 g), La Nef",
    "NERO DI SEPPIA VASO (500 GR) CT12 VASI LA NEF": "SIPINO ČRNILO, kozarec, 500 g, karton 12 kozarcev, La Nef",
    "PERLE AL LIMONE E PEPE VASO GR. 90 (CF12PZ)": "BISERI z limono in poprom, kozarec 90 g, pakiranje 12 kos",
    "PERLE AL SUCCO DI YUZU VASO GR. 90 (CF12X1)": "BISERI s sokom yuzuja, kozarec 90 g, pakiranje 12 × 1",
    "PERLE ALL' ACETO BALSAMICO VASO GR. 90 (CF12PZ)": "BISERI z balzamičnim kisom, kozarec 90 g, pakiranje 12 kos",
    "PERLE ALL' ACETO E SCALOGNO VASO GR. 90 (CF12PZ)": "BISERI s kisom in šalotko, kozarec 90 g, pakiranje 12 kos",
    "PLANCTON MARINO 15 GR- VEDI ETICHETTA -": "MORSKI PLANKTON, 15 g, glej etiketo",
    "POLPA CARNE NUOTATORE BLU CT6PZ (200GR AL PZ) ESTRATTA DAL CARAPACE": "RAKOVICA (modra plavajoča), meso iz trupa, karton 6 kos (200 g/kos)",
    "POLPA CARNE NUOTATORE GIALLA CT6PZ (200GR AL PZ) ESTRATTA DA ZAMPE E CHELE": "RAKOVICA (plavajoča, »gialla«), meso iz nog in klešč, karton 6 kos (200 g/kos)",
    "POLPA RICCIO VASO (55GR)": "MORSKI JEŽEK, meso (ikre), kozarec, 55 g",
    "RITAGLI DI SALMONE AFFUMICATO NORVEGIA 500 GR NEF": "LOSOS, dimljen, odrezki, Norveška, 500 g, La Nef",
    "SALMONE AFFUMICATO NORVEGIA 90GR (CT10BUSTE) LA NEF": "LOSOS, dimljen, Norveška, 90 g, karton 10 vrečk, La Nef",
    "SALMONE AFFUMICATO NORVEGIA PREAFFETTATO 1 KG (CT5X1KG) LA NEF": "LOSOS, dimljen, Norveška, narezan, 1 kg, karton 5 × 1 kg, La Nef",
    "SARDINA SOTTO SALE IN LATTA X 5 KG": "SARDELE, soljene, v pločevinki, 5 kg",
    "SCHIE-GAMBERO GRIGIO SGUSCIATE DA 500 GR": "KOZICE (sive peščene, schie), meso, 500 g",
    "STOCCAFISSO SECCO PRESSATO \"IM\" 600/700": "POLENOVKA (Trska, štokfiš), suha, stisnjena, »IM«, 600-700g",
    "SURIMI VASO 450 GR": "SURIMI, kozarec, 450 g",
    "SURIMI VASO 900 GR": "SURIMI, kozarec, 900 g",
    "TONNO AFFUMICATO A FILONE": "TUN, dimljen, filon",
    "UOVA DI ARINGA AFFUMICATA 120 G PESCAVIAR": "KAVIAR (ikre), atlantski sled, dimljen, 120 g, Pescaviar",
    "UOVA DI LOMPO NERO 100 GR VASETTO (CTX12PZ) * VEDI ETICHETTA": "KAVIAR Bradavičarica, črn, 100 g, v kozarcu, karton 12 kos, glej etiketo",
    "UOVA DI LOMPO ROSSO 100 GR VASETTO (CTX12PZ) * VEDI ETICHETTA": "KAVIAR Bradavičarica, rdeč, 100 g, v kozarcu, karton 12 kos, glej etiketo",
    "UOVA DI SALMONE SELVAGGIO DA 50 GR PESCAVIAR": "KAVIAR (ikre), divji losos, 50 g, Pescaviar",
    "UOVA DI SALMONE SELVAGGIO KETA 50GR (CT12PZ) LA NEF": "KAVIAR (ikre), divji losos keta, 50 g, karton 12 kos, La Nef",
    "CAVIALE HAUTE CUISINE SEL. WHITE STURGEON 100GR GIAVERI": "KAVIAR, beli jeseter (White Sturgeon), »Haute Cuisine Sel.«, 100 g, Giaveri",
    "ALACCIA CSX7KG BLOCCO CONGELATA": "VELIKA SARDELA, zaboj 7 kg, v bloku, zamrznjena",
    "ALICE IMPANATA IQF (CT4X2KG) CONGELATA": "SARDONI, panirani, IQF, karton 4 × 2 kg, zamrznjeni",
    "ALICE ITALIA CONGELATA": "SARDONI, Italija, zamrznjeni",
    "ANELLI DI TOTANO CT5PZ (5X900GR) CONGELATI PROFAND": "TOTANI, obročki, karton 5 kos, 5 × 900 g, zamrznjeni, Profand",
    "ANELLI DI TOTANO IQF CT5PZ (900G) CONGELATO MARFRIO": "TOTANI, obročki, IQF, karton 5 kos, 900 g, zamrznjeni, Marfrio",
    "ANELLI E CIUFFI CALAMARO PATAGONIA IQF CT6PZ (6PZX900GR) CONGELATI LANZAL": "LIGNJI, Patagonija, obročki in lovke, IQF, karton 6 kos, 6 kos × 900 g, zamrznjeni, Lanzal",
    "ANELLI E CIUFFI U/10 PULITO IQF CONGELATO CT6PZ(900GR) THAILANDIA": "LIGNJI, U10, očiščeni, obročki in lovke, IQF, zamrznjeni, karton 6 kos, 900 g, Tajska",
    "ANGUILLA SPINATA APERTA A LIBRO CONGELATA SV CT5 KG": "JEGULJA, brez kosti, odprta (metuljček), zamrznjena, vak.pak., karton 5 kg",
    "ARAGOSTA AUSTRALE CONGELATA": "RAROG (južni), zamrznjen",
    "ARAGOSTA REALE 200/300 (CT8KG) CONGELATA": "RAROG (kraljevi), 200-300g, karton 8 kg, zamrznjen",
    "ASTICE AMERICA SCOTTATO TAGLIATO META CHELA SGUSCIATA CONGELATO": "JASTOG, Amerika, blanširan, prerezan na pol, klešče brez oklepa, zamrznjen",
    "ASTICE AMERICANO CANADA 450/550 CONGELATO": "JASTOG, Amerika, Kanada, 450-550g, zamrznjen",
    "ASTICE EUROPEO 1000/1300 CONGELATO": "JASTOG, Evropa, 1000-1300g, zamrznjen",
    "ASTICE EUROPEO 400/600 CONGELATO": "JASTOG, Evropa, 400-600g, zamrznjen",
    "ASTICE EUROPEO 600/800 CONGELATO": "JASTOG, Evropa, 600-800g, zamrznjen",
    "ASTICE EUROPEO 800/1000 CONGELATO": "JASTOG, Evropa, 800-1000g, zamrznjen",
    "ASTICE EUROPEO 800/1300 CONGELATO": "JASTOG, Evropa, 800-1300g, zamrznjen",
    "CALAMARETTO SPILLO SICILIA (CT8X1KG) CONGELATO EUROPESCA": "LIGNJI, mali (spillo), Sicilija, karton 8 × 1 kg, zamrznjeni, Europesca",
    "CALAMARETTO SPILLO SICILIA (CT8X1KG) CONGELATO GIACALONE": "LIGNJI, mali (spillo), Sicilija, karton 8 × 1 kg, zamrznjeni, Giacalone",
    "CALAMARO 0/100 ADRIATICO BLOCCO 4 KG CONGELATO": "LIGNJI, 0-100g, Jadran, v bloku, 4 kg, zamrznjeni",
    "CALAMARO 100/300 ESTERO CSX4KG CONGELATO": "LIGNJI, 100-300g, tuji izvor, zaboj 4 kg, zamrznjeni",
    "CALAMARO 100/300 ESTERO IQF SURGELATO": "LIGNJI, 100-300g, tuji izvor, IQF, globoko zamrznjeni",
    "CALAMARO 3P MAROCCO IQF (CT18/20KG) P/V CONGELATO BORDO": "LIGNJI, 3P, Maroko, IQF, karton 18-20 kg, spremenljiva teža, zamrznjeno na krovu",
    "CALAMARO 50/100 SCOZIA CTX6KG PP CONGELATO": "LIGNJI, 50-100g, Škotska, karton 6 kg, PP, zamrznjeni",
    "CALAMARO 50/100 SICILIA CONGELATO": "LIGNJI, 50-100g, Sicilija, zamrznjeni",
    "CALAMARO DEL PACIFICO 3/5 SENZA PINNA IQF CT6PZ (6X800GR) CONGELATO": "LIGNJI, Pacifik, 3/5, brez plavuti, IQF, karton 6 kos, 6 × 800 g, zamrznjeni",
    "CALAMARO DEL PACIFICO U/10 PULITO CTX12KG (6X2) CONGELATO TEPPITAK": "LIGNJI, Pacifik, U/10, očiščeni, karton 12 kg, 6 × 2, zamrznjeni, Teppitak",
    "CALAMARO DEL PACIFICO U/5 PULITO CTX12KG (6X2) CONGELATO TEPPITAK": "LIGNJI, Pacifik, U/5, očiščeni, karton 12 kg, 6 × 2, zamrznjeni, Teppitak",
    "CALAMARO FRANCIA 50/100 (CTX3KG) CONGELATO": "LIGNJI, Francija, 50-100g, karton 3 kg, zamrznjeni",
    "CALAMARO INTERO C/B IRLANDA 100/300 (CT3X4KG) BLOCCO CONGELATI": "LIGNJI, celi, zamrznjeno na krovu, Irska, 100-300g, karton 3 × 4 kg, v bloku",
    "CALAMARO PATAGONIA PULITO (CT12PZX800GR) CONGELATO COPEMAR": "LIGNJI, Patagonija, očiščeni, karton 12 kos × 800 g, zamrznjeni, Copemar",
    "CALAMARO PATAGONIA PULITO (CT8PZX900GR) CONGELATO PEREIRA": "LIGNJI, Patagonija, očiščeni, karton 8 kos × 900 g, zamrznjeni, Pereira",
    "CALAMARO PATAGONIA TUBI E CIUFFI CON PELLE IQF (CT6PZX900GR) CONGELATO WOFCO": "LIGNJI, Patagonija, trupi in lovke, s kožo, IQF, karton 6 kos × 900 g, zamrznjeni, Wofco",
    "CALAMARO PATAGONICO C4 8/10 CM (CTX5/6KG) V/PESO CONGELATO WOFCO": "LIGNJI, Patagonija, C4, 8-10 cm, karton 5-6 kg, spremenljiva teža, zamrznjeni, Wofco",
    "CALAMARO PATAGONICO C4L 10/12 CM 5KG V/PESO CONGELATO MAPEXEL": "LIGNJI, Patagonija, C4L, 10-12 cm, 5 kg, spremenljiva teža, zamrznjeni, Mapexel",
    "CALAMARO PATAGONICO C4LL 13/16 CM (CT4X2KG) V/PESO CONGELATO MAPEXEL": "LIGNJI, Patagonija, C4LL, 13-16 cm, karton 4 × 2 kg, spremenljiva teža, zamrznjeni, Mapexel",
    "CANESTRELLO 1/2 GUSCIO (4X1KG) CONGELATO": "MALA POKROVAČA, pollupina, 4 × 1 kg, zamrznjena",
    "CANESTRELLO M/G ADRIATICO CTX3PZ (1CSX85 PZ) CONGELATO": "MALA POKROVAČA, pollupina, Jadran, karton 3 kos (zaboj 85 kos), zamrznjena",
    "CANESTRELLO M/GUSCIO IQF SCOZIA 45/65 CT8X1PZ (8X1KG) CONGELATO": "MALA POKROVAČA, pollupina, IQF, Škotska, 45/65, karton 8 × 1 kos, 8 × 1 kg, zamrznjena",
    "CANESTRELLO M/GUSCIO ISOLA DI MAN 30/50 CT10X1PZ (10X800GR) CONGELATO": "MALA POKROVAČA, pollupina, otok Man, 30/50, karton 10 × 1 kos, 10 × 800 g, zamrznjena",
    "CANESTRELLO SGUSCIATO (4X1KG) CONGELATO": "MALA POKROVAČA, meso, 4 × 1 kg, zamrznjena",
    "CAPPALUNGA/CANNOLICCHIO (TABACCHINA) VASCH.X1KG DISSABBIATA CONGELATA": "BRITVICE (tabakini), posodica 1 kg, očiščene peska, zamrznjene",
    "CAPPALUNGA/CANNOLICCHIO DISSABBIATA (CT4 X1KG) CONGELATA": "BRITVICE, očiščene peska, karton 4 × 1 kg, zamrznjene",
    "CAPPASANTA ATL M/GUSCIO IQF (CT5KG) 9/11 SCOZIA CONGELATO COOMBE": "JAKOBOVA POKROVAČA (atlantska), pollupina, IQF, karton 5 kg, 9/11, Škotska, zamrznjena, Coombe",
    "CAPPASANTA ATL M/GUSCIO IQF (CTX5KG) 9/11 SCOZIA CONGELATO MCDUFF BOLLINO ROSSO": "JAKOBOVA POKROVAČA (atlantska), pollupina, IQF, karton 5 kg, 9/11, Škotska, rdeča oznaka (bollino rosso), zamrznjena, Macduff",
    "CAPPASANTA ATLANTICA INTERA IQF (CT6KG) FRANCIA CONGELATA": "JAKOBOVA POKROVAČA (atlantska), cela, IQF, karton 6 kg, Francija, zamrznjena",
    "CAPPASANTA DEL PACIFICO M/G 20/30 IQF PERU CT5PZ (800GR) CONGELATO": "JAKOBOVA POKROVAČA (pacifiška), pollupina, 20/30, IQF, Peru, karton 5 kos, 800 g, zamrznjena",
    "CAPPASANTA DEL PACIFICO SGUS.30/40 (CTX10X800GR) IQF PERU CONGELATA": "JAKOBOVA POKROVAČA (pacifiška), meso, 30/40, karton 10 × 800 g, IQF, Peru, zamrznjeno",
    "CHELE GRANCIPORRO ATLANTICO IQF CONGELATE PESO VARIABILE": "RAKOVICA (velika), klešče, Atlantik, IQF, zamrznjene, spremenljiva teža",
    "CHELE SURIMI AL SAPORE DI GRANCHIO PANATE CT10X1KG CONGELATE": "RAKOVICA, klešče surimi (imitacija), panirane, karton 10 × 1 kg, zamrznjene",
    "CIUFFI CALAMARO 50/100 BLOCCO (CT6X2KG) CONGELATO": "LIGNJI, lovke, 50-100g, v bloku, karton 6 × 2 kg, zamrznjene",
    "CODA DI SCAMPO C/G 100/150 CT9KG(3X3) IRLANDA CONGELATO": "ŠKAMPI, repki, v oklepu, 100/150, karton 9 kg, 3 × 3, Irska, zamrznjeni",
    "CODA GAMBERO ARGENTINA C1 C/B XL (CT6X2KG) CONGELATO CONARPESA": "KOZICE, Argentina, repki, C1, zamrznjeno na krovu, XL, karton 6 × 2 kg, Conarpesa",
    "CODA GAMBERO ARGENTINA CM C/B (CT6X2KG) CONGELATO PESCANOVA": "KOZICE, Argentina, repki, CM, zamrznjeno na krovu, karton 6 × 2 kg, Pescanova",
    "CODA GAMBERO ARGENTINO SGU.10/30 CTX10PZ IQF (900GR) CONGELATO FRIO ANTARTIC": "KOZICE, Argentina, meso, 10/30, karton 10 kos, IQF, 900 g, zamrznjeno, Frio Antartic",
    "CODA GAMBERO ARGENTINO SGU.10/30 CTX6PZ IQF (800GR) CONGELATO FRIO ANTARTIC": "KOZICE, Argentina, meso, 10/30, karton 6 kos, IQF, 800 g, zamrznjeno, Frio Antartic",
    "CODA GAMBERO ARGENTINO SGU.C/CODINO IQF 15/25 (CT6PZX800GR) CONGELATO WOFCO": "KOZICE, Argentina, meso z repkom, 15/25, IQF, karton 6 kos × 800 g, zamrznjeno, Wofco",
    "CODA GAMBERO ROSA SGUSCIATO SICILIA CT16KG (20X800GR) CONGELATO EUROPESCA": "KOZICE (rdeče-dolgoostne), meso, Sicilija, karton 16 kg, 20 × 800 g, zamrznjeno, Europesca",
    "CODA MAZZANCOLLA TROP. SGU. 21/25 IQF (CT10X1KG) CONGELATO MARE MONTI": "KOZICE (tropske), meso, 21/25, IQF, karton 10 × 1 kg, zamrznjeno, Mare Monti",
    "CODA MAZZANCOLLA TROP. SGU. 26/30 IQF (CT10X1KG) CONGELATO MARE MONTI": "KOZICE (tropske), meso, 26/30, IQF, karton 10 × 1 kg, zamrznjeno, Mare Monti",
    "CODA MAZZANCOLLA TROP. SGU. 31/35 IQF (CT10X1KG) CONGELATO MARE MONTI": "KOZICE (tropske), meso, 31/35, IQF, karton 10 × 1 kg, zamrznjeno, Mare Monti",
    "CODA MAZZANCOLLA TROP. SGU. 36/40 IQF (CT10X1KG) CONGELATO PROEXPO": "KOZICE (tropske), meso, 36/40, IQF, karton 10 × 1 kg, zamrznjeno, Proexpo",
    "CODA MAZZANCOLLA TROP. SGU. 41/50 IQF (CT10X1KG) CONGELATO PROEXPO": "KOZICE (tropske), meso, 41/50, IQF, karton 10 × 1 kg, zamrznjeno, Proexpo",
    "CODA MAZZANCOLLA TROP. SGU. 61/70 IQF (CT10X1KG) CONGELATO SEA PREMIUM": "KOZICE (tropske), meso, 61/70, IQF, karton 10 × 1 kg, zamrznjeno, Sea Premium",
    "CODA MAZZANCOLLA TROP. SGU. BROKEN 56/90 IQF (CT10X1KG) CONGELATO SEA PREMIUM": "KOZICE (tropske), meso, lomljeno, 56/90, IQF, karton 10 × 1 kg, zamrznjeno, Sea Premium",
    "CODA MAZZANCOLLA TROP.26/30 BUTTERFLY PANATE CT12X1KG CONGELATE STYLE": "KOZICE (tropske), repki, 26/30, metuljček (butterfly), panirani, karton 12 × 1 kg, zamrznjeni, Style",
    "CODA MAZZANCOLLA TROPICALE 26/30 CT12KG (6X2KG) CONGELATA MARE E MONTI": "KOZICE (tropske), repki, 26/30, karton 12 kg, 6 × 2 kg, zamrznjeni, Mare e Monti",
    "CODA MAZZANCOLLA TROPICALE 31/35 CT12KG (6X2KG) CONGELATA MARE E MONTI": "KOZICE (tropske), repki, 31/35, karton 12 kg, 6 × 2 kg, zamrznjeni, Mare e Monti",
    "CODA MAZZANCOLLA TROPICALE 36/40 CT12KG (6X2KG) CONGELATA PROEXPO": "KOZICE (tropske), repki, 36/40, karton 12 kg, 6 × 2 kg, zamrznjeni, Proexpo",
    "CODA RANA PESCAT. OCEANICA 1400+ IWP (CT18KG) CONGELATA SEA WORLD": "MORSKA SPAKA (repi), oceanska, 1400g+, IWP, karton 18 kg, zamrznjena, Sea World",
    "CODA RANA PESCAT. OCEANICA 250/500 IWP (CT20KG) CONGELATA SEA WORLD": "MORSKA SPAKA (repi), oceanska, 250-500g, IWP, karton 20 kg, zamrznjena, Sea World",
    "CODA RANA PESCAT. OCEANICA 900/1400 IWP (CT14KG) CONGELATA SEA WORLD": "MORSKA SPAKA (repi), oceanska, 900-1400g, IWP, karton 14 kg, zamrznjena, Sea World",
    "CODA RANA PESCATRICE 100/250 IWP C/B NAMIBIA (CT5KG) CONGELATO": "MORSKA SPAKA (repi), kapska, 100-250g, IWP, zamrznjeno na krovu, Namibija, karton 5 kg",
    "CODA RANA PESCATRICE 250/500 IWP C/B NAMIBIA (CT5KG) CONGELATO": "MORSKA SPAKA (repi), kapska, 250-500g, IWP, zamrznjeno na krovu, Namibija, karton 5 kg",
    "CODA RANA PESCATRICE 250/500 SUD AFRICA IWP (CTX10/12KG) C/B V/P CONGELATA": "MORSKA SPAKA (repi), kapska, 250-500g, Južna Afrika, IWP, karton 10-12 kg, zamrznjeno na krovu, spremenljiva teža",
    "CODA RANA PESCATRICE 500/1000 IWP C/B NAMIBIA (CT5KG) CONGELATO": "MORSKA SPAKA (repi), kapska, 500-1000g, IWP, zamrznjeno na krovu, Namibija, karton 5 kg",
    "CODA RANA PESCATRICE 500/1000 NAMIBIA IWP (CT5/6KG) CONGELATE": "MORSKA SPAKA (repi), kapska, 500-1000g, Namibija, IWP, karton 5-6 kg, zamrznjena",
    "CODA RANA PESCATRICE 500/1000 SUD AFRICA IQF (CTX10/12KG) C/B V/P CONGELATA": "MORSKA SPAKA (repi), kapska, 500-1000g, Južna Afrika, IQF, karton 10-12 kg, zamrznjeno na krovu, spremenljiva teža",
    "CODA SCAMPO 80/100 C/B IRLANDA (CT3X2KG) CONGELATO DUNDALK": "ŠKAMPI, repki, 80/100, zamrznjeno na krovu, Irska, karton 3 × 2 kg, Dundalk",
    "CODA SCAMPO C/GUSCIO 20/30 IQF CT10PZ (10X700GR) MCDUFF CONGELATO": "ŠKAMPI, repki, v oklepu, 20/30, IQF, karton 10 kos, 10 × 700 g, Macduff, zamrznjeni",
    "CODA SCAMPO C/GUSCIO 22/28 IQF CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA": "ŠKAMPI, repki, v oklepu, 22/28, IQF, karton 6 kos, 6 × 800 g, zamrznjeni, Laeso, Danska",
    "CODA SCAMPO C/GUSCIO 29/34 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA": "ŠKAMPI, repki, v oklepu, 29/34, karton 6 kos, 6 × 800 g, zamrznjeni, Laeso, Danska",
    "CODA SCAMPO C/GUSCIO 30/45 IQF CT10PZ (10X700GR) MCDUFF CONGELATO": "ŠKAMPI, repki, v oklepu, 30/45, IQF, karton 10 kos, 10 × 700 g, Macduff, zamrznjeni",
    "CODA SCAMPO SGUSCIATO 30/45 IQF CT10PZ (10X600GR) MCDUFF CONGELATO": "ŠKAMPI, meso, 30/45, IQF, karton 10 kos, 10 × 600 g, Macduff, zamrznjeno",
    "COZZA CILE M/G 60/80 IQF CT10PZ (900GR-PZ) CONGELATA": "KLAPAVICE, pollupina, Čile, 60/80, IQF, karton 10 kos (900 g/kos), zamrznjene",
    "COZZA INTERA CILE 60/80 CT5X1KG CONGELATA": "KLAPAVICE, cele, Čile, 60/80, karton 5 × 1 kg, zamrznjene",
    "COZZA SGU.TA PRECOTTA 200/300 GALICIA CTX4.5KG CONGELATA": "KLAPAVICE, meso, predkuhano, 200/300, Galicija, karton 4,5 kg, zamrznjeno",
    "COZZA SGUSCIATA CILE 200/300 IQF CT9.2KG CONGELATA": "KLAPAVICE, meso, Čile, 200/300, IQF, karton 9,2 kg, zamrznjeno",
    "COZZA SGUSCIATA CILE 200/300 IQF CT9KG CONGELATA": "KLAPAVICE, meso, Čile, 200/300, IQF, karton 9 kg, zamrznjeno",
    "CUORE BACCALA' 400/600 IWP CT3KG V/P SURGELATO MONTI": "POLENOVKA (Bakala), soljena, file (hrbet), 400-600g, IWP, karton 3 kg, spremenljiva teža, globoko zamrznjen, Monti",
    "CUORE DI MERLUZZO D'ALASKA 1X3KG POLISTIROLO CONGELATO": "ALJAŠKI POLAK, file (hrbet), 1 × 3 kg, v stiroporu, zamrznjen",
    "CUORE DI MERLUZZO NORDICO 1X3KG POLISTIROLO CONGELATO": "POLENOVKA (Trska), file (hrbet), 1 × 3 kg, v stiroporu, zamrznjen",
    "CUORE DI MERLUZZO NORDICO LEGG. SALATO 500+ (CT5KG) CONGELATO ARTICOD": "POLENOVKA (Trska), file (hrbet), rahlo soljen, 500g+, karton 5 kg, zamrznjen, Articod",
    "FILETTI DI ALICI ADRIATICO IQF (CT3.6KG) CONGELATO": "SARDONI, fileji, Jadran, IQF, karton 3,6 kg, zamrznjeni",
    "FILETTI DI ALICI ADRIATICO IQF CT3KG CONGELATO": "SARDONI, fileji, Jadran, IQF, karton 3 kg, zamrznjeni",
    "FILETTI PANGASIO 220/400 CTX12KG (4X3KG) CONGELATO": "VITKI SOM (Panga), fileji, 220-400g, karton 12 kg, 4 × 3 kg, zamrznjeni",
    "FILETTO BRANZINO 120/160 IQF CT10PZ (CF700GR) CONGELATO OCEANFISH": "BRANCIN, file, 120-160g, IQF, karton 10 kos, pakiranje 700 g, zamrznjen, Oceanfish",
    "FILETTO BRANZINO 160/200 IQF CT5 KG PP CONGELATO": "BRANCIN, file, 160-200g, IQF, karton 5 kg, PP, zamrznjen",
    "FILETTO BRANZINO 80/120 IQF CT3.5 KG PP CONGELATO": "BRANCIN, file, 80-120g, IQF, karton 3,5 kg, PP, zamrznjen",
    "FILETTO BRANZINO SQUAM. 1000/1500 (280-350) CT6KG V/P SURGELATO": "BRANCIN, file, brez lusk, 1000-1500g (280-350g), karton 6 kg, spremenljiva teža, globoko zamrznjen",
    "FILETTO DI BRANZINO (180/200 GR) TRIM E DEEP SOTTOVUOTO CT 3 KG (6X0.5)SURGELATO": "BRANCIN, file, 180-200 g, Trim E, globoko odstranjena koža (deep skin), vak.pak., karton 3 kg, 6 × 0,5, globoko zamrznjen",
    "FILETTO DI HALIBUT DELLA GROELANDIA 400/700 (2X6.81KG) CONGELATO": "GRENLANDSKA PLOŠČA (Halibut), file, 400-700g, 2 × 6,81 kg, zamrznjen",
    "FILETTO DI MERLUZZO EGLEFINO CONGELATO": "VAHNJA, file, zamrznjen",
    "FILETTO DI OMBRINA OCELLATA 800/1200 IWP (CT9/10KG) SURGELATO SEASALFISH": "GRBA (rdeča), file, 800-1200g, IWP, karton 9-10 kg, globoko zamrznjen, Seasalfish",
    "FILETTO DI ORATA 120/160 IQF CT5KG PP TURCHIA CONGELATO": "ORADA, file, 120-160g, IQF, karton 5 kg, PP, Turčija, zamrznjen",
    "FILETTO DI PERSICO AFRICANO 1X3KG CONGELATO": "NILSKI OSTRIŽ, file, 1 × 3 kg, zamrznjen",
    "FILETTO DI PERSICO NILO 300/500 CT6KG IWP CONGELATO": "NILSKI OSTRIŽ, file, 300-500g, karton 6 kg, IWP, zamrznjen",
    "FILETTO DI RICCIOLA 200/350 IQF CONGELATO KINGFISH": "GOF (rumenorepi, kingfish), file, 200-350g, IQF, zamrznjen",
    "FILETTO DI RICCIOLA HIRAMASA 900/1250 SOTTOVUOTO (CT6/9KG) CONGELATA": "GOF (rumenorepi, hiramasa), file, 900-1250g, vak.pak., karton 6-9 kg, zamrznjen",
    "FILETTO DI SALMONE 1500/2000 TRIM C S.COHO C/P CONGELATO CILE": "LOSOS (srebrni, coho), file, 1500-2000g, Trim C, s kožo, zamrznjen, Čile",
    "FILETTO DI STORIONE CONGELATO": "JESETER, file, zamrznjen",
    "FILETTO MERLUZZO ATL 60/120 CT7KG ARGENTINA SENZA PELLE CONGELATO": "OSLIČ (argentinski), file, 60-120g, karton 7 kg, Argentina, brez kože, zamrznjen",
    "FILETTO MERLUZZO NORDICO 500/1000 IQF (CTX10KG) CONGELATO JEKA FISH": "POLENOVKA (Trska), file, 500-1000g, IQF, karton 10 kg, zamrznjen, Jeka Fish",
    "FILETTO OMBRINA OCELLATA SQ. 800/1000 CT 6KG SURGELATO": "GRBA (rdeča), file, brez lusk, 800-1000g, karton 6 kg, globoko zamrznjen",
    "FILETTO OMBRINA SQUAM. 4000+ (1500-1800 PZ) SURGELATO": "GRBA, file, brez lusk, riba 4000g+ (file 1500-1800 g/kos), globoko zamrznjen",
    "FILETTO ORATA 120/160 IQF CT10PZ (CF700GR) CONGELATO OCEANFISH": "ORADA, file, 120-160g, IQF, karton 10 kos, pakiranje 700 g, zamrznjen, Oceanfish",
    "FILETTO PESCE SAN PIETRO 150/200 IQF 1X3.75 C/PELLE SENZA SPINE CONGELATO": "KOVAČ, file, 150-200g, IQF, 1 × 3,75 kg, s kožo, brez kosti, zamrznjen",
    "FILETTO PESCE SAN PIETRO 200 UP IQF CT3.75KG C/PELLE SENZA SPINE CONGELATO": "KOVAČ, file, 200g+, IQF, karton 3,75 kg, s kožo, brez kosti, zamrznjen",
    "FILETTO PLATESSA 1 KG CONGELATO": "MORSKA PLOŠČA (Platesa), file, 1 kg, zamrznjen",
    "FILETTO SALMONE NORVEGIA 1800/2200 (TRIM D) CT12KG IVP SURGELATO": "LOSOS (Atlantski), file, Norveška, 1800-2200g, Trim D, karton 12 kg, IVP, globoko zamrznjen",
    "FILETTO SALMONE ROSSO ALASKA IWP 600/900 CONGELATO": "LOSOS divji, rdeči (sockeye), file, Aljaska, IWP, 600-900g, zamrznjen",
    "FILETTO SARDINA (1X2KG) CONGELATO": "SARDELE, file, 1 × 2 kg, zamrznjen",
    "FILETTO SCORFANO ATLANTICO IQF (CT10X1KG) 200/300 C/P CONGELATO": "RDEČI OKUN, file, IQF, karton 10 × 1 kg, 200-300g, s kožo, zamrznjen",
    "FILETTO TRIGLIA 20/40 IQF CT6X1KG SENEGAL CONGELATA": "TRLJA (Bradač, zahodnoafriški), file, 20/40, IQF, karton 6 × 1 kg, Senegal, zamrznjen",
    "FILONE DI TONNO PINNA GIALLA CT 9/11 KG V/P CONGELATO": "TUN (rumenoplavuti), filon, karton 9-11 kg, spremenljiva teža, zamrznjen",
    "FILONE DI TONNO PINNE GIALLE CT 25 KG CONGELATO": "TUN (rumenoplavuti), filon, karton 25 kg, zamrznjen",
    "FILONE PESCE SPADA CON PELLE E SENZA OSSO CONGELATO": "MEČARICA, filon, s kožo, brez kosti, zamrznjen",
    "FILONE TONNO ROSSO CONGELATO": "TUN (modroplavuti), filon, zamrznjen",
    "FRITTO MISTO CRUDO CTX9KG IQF CONGELATO^VEDI ETICHETTA": "MEŠANA RIBA ZA CVRTJE (Fritto misto), surova, karton 9 kg, IQF, zamrznjena, glej etiketo",
    "FRITTO MISTO EXTRA CRUDO CTX9KG IQF CONGELATO^VEDI ETICHETTA": "MEŠANA RIBA ZA CVRTJE (Fritto misto), Extra, surova, karton 9 kg, IQF, zamrznjena, glej etiketo",
    "FRITTO MISTO IQF CT9KG CONGELATO MESTRE041": "MEŠANA RIBA ZA CVRTJE (Fritto misto), IQF, karton 9 kg, zamrznjena, »MESTRE041«",
    "FRITTO MISTO IQF CT9KG CONGELATO STAMPO": "MEŠANA RIBA ZA CVRTJE (Fritto misto), IQF, karton 9 kg, zamrznjena, »STAMPO«",
    "FRITTURA DI PARANZA IQF (CT1X4.5KG) CONGELATA": "MEŠANA RIBA ZA CVRTJE (Fritto Paranza), IQF, karton 1 × 4,5 kg, zamrznjena",
    "GAMBERETTO ROSA GAMBERESSA CTX15KG (10X1.5KG) CONGELATA GIACALONE": "KOZICE (rdeče-dolgoostne), »Gamberessa«, karton 15 kg, 10 × 1,5 kg, zamrznjene, Giacalone",
    "GAMBERI GOBBETTI IQF (CTX4.5KG) 160/200 IQF CONGELATI": "KOZICE, Severne (Gobetti), IQF, karton 4,5 kg, 160/200, zamrznjene",
    "GAMBERO ARGENTINO L1 C/B (CT6X2KG) CONGELATO PESCANOVA": "KOZICE, Argentina, cele, L1, zamrznjeno na krovu, karton 6 × 2 kg, Pescanova",
    "GAMBERO ARGENTINO L2 C/B (CT6X2KG) CONGELATO PESCANOVA": "KOZICE, Argentina, cele, L2, zamrznjeno na krovu, karton 6 × 2 kg, Pescanova",
    "GAMBERO ROSA TESTA II ADRIATICO BLOCCO CONGELATO": "KOZICE (rdeče-dolgoostne), II., z glavo, Jadran, v bloku, zamrznjene",
    "GAMBERO ROSSO I TOP QUALLITY SICILIA 25/35 (CT12X1KG) CONGELATO GIACALONE": "KOZICE, rdeče, I., top kakovost, Sicilija, 25/35, karton 12 × 1 kg, zamrznjene, Giacalone",
    "GAMBERO ROSSO II TOP QUALITY SICILIA 35/45 (CT12X1KG) CONGELATO GIACALONE": "KOZICE, rdeče, II., top kakovost, Sicilija, 35/45, karton 12 × 1 kg, zamrznjene, Giacalone",
    "GAMBERO ROSSO III TOP QUALITY SICILIA 45/55 (CT12X1KG) CONGELATO GIACALONE": "KOZICE, rdeče, III., top kakovost, Sicilija, 45/55, karton 12 × 1 kg, zamrznjene, Giacalone",
    "GAMBERO SGUSCIATO BOREALE COTTO CT4X2.25G CONGELATO POLAR": "KOZICE (severne), meso, kuhano, karton 4 × 2,25 kg, zamrznjeno, Polar",
    "GAMBERO VIOLA I TOP QUALITY SICILIA 25/35 (CT12X1KG) CONGELATO GIACALONE": "KOZICE, Vijolične, I., top kakovost, Sicilija, 25/35, karton 12 × 1 kg, zamrznjene, Giacalone",
    "GAMBERO VIOLA II TOP QUALITY SICILIA 35/45 (CTX12X1KG) CONGELATO GIACALONE": "KOZICE, Vijolične, II., top kakovost, Sicilija, 35/45, karton 12 × 1 kg, zamrznjene, Giacalone",
    "GAMBERO VIOLA III TOP QUALITY SICILIA 45/55 (CTX12X1KG) CONGELATO GIACALONE": "KOZICE, Vijolične, III., top kakovost, Sicilija, 45/55, karton 12 × 1 kg, zamrznjene, Giacalone",
    "GHIOZZO GO 1KG CONGELATO": "GLAVAČ (Gò), 1 kg, zamrznjen",
    "GRANCHIO NUOTATORE (GUSCIO TENERO) CONGELATO": "RAKOVICA (plavajoča), mehek oklep (soft shell), zamrznjena",
    "LATTERINO ADRIATICO (VASC X 1KG ) CONGELATO": "GIRICE, Jadran, posodica 1 kg, zamrznjene",
    "LATTERINO TURCHIA IQF CT6KG (12X500GR) CONGELATO": "GIRICE, Turčija, IQF, karton 6 kg, 12 × 500 g, zamrznjene",
    "MAZZANCOLLA III ADRIATICO (4X1KG) SURGELATO": "KOZICE (tigraste), III., Jadran, 4 × 1 kg, globoko zamrznjene",
    "MAZZANCOLLA IV ADRIATICO (4X1KG) SURGELATO": "KOZICE (tigraste), IV., Jadran, 4 × 1 kg, globoko zamrznjene",
    "MAZZANCOLLA M ADRIATICO 40/55 (4X1KG) CONGELATA": "KOZICE (tigraste), M, Jadran, 40/55, 4 × 1 kg, zamrznjene",
    "MAZZANCOLLA MG ADRIATICO 30/40 (4X1KG) CONGELATO": "KOZICE (tigraste), MG, Jadran, 30/40, 4 × 1 kg, zamrznjene",
    "MAZZANCOLLA OCEANICA T2 TUNISIA CT12KG (12X1KG) CONGELATO": "KOZICE (tigraste, oceanske), T2, Tunizija, karton 12 kg, 12 × 1 kg, zamrznjene",
    "MAZZANCOLLA P ADRIATICO 55/70 (4X1KG) CONGELATA": "KOZICE (tigraste), P, Jadran, 55/70, 4 × 1 kg, zamrznjene",
    "MAZZANCOLLA PACIFICO CALEDONIA 20/30 (CT6X1KG) CONGELATA": "KOZICE, Modre (pacifiške), Nova Kaledonija, 20/30, karton 6 × 1 kg, zamrznjene",
    "MAZZANCOLLA TROPICALE 20/30 INTERA CT12KG (6X2KG) CONGELATO LA PEN": "KOZICE (tropske), 20/30, cele, karton 12 kg, 6 × 2 kg, zamrznjene, La Pen",
    "MAZZANCOLLA TROPICALE 30/40 INTERA CT12KG (6X2KG) CONGELATA LAN PEN": "KOZICE (tropske), 30/40, cele, karton 12 kg, 6 × 2 kg, zamrznjene, Lan Pen",
    "MOSCARDINO I ADRIATICO BLOCCO 5/6KG CONGELATO": "MUŠKATNA HOBOTNICA, I., Jadran, v bloku, 5-6 kg, zamrznjena",
    "MOSCARDINO II ADRIATICO BLOCCO 6KG CONGELATO": "MUŠKATNA HOBOTNICA, II., Jadran, v bloku, 6 kg, zamrznjena",
    "MOSCARDINO TUNISIA 130/200G CT12KG(4X3KG) CONGELATO \"G\"": "MUŠKATNA HOBOTNICA, Tunizija, 130-200 g, karton 12 kg, 4 × 3 kg, zamrznjena, »G«",
    "MOSCARDINO TUNISIA 200/300G CT12KG(4X3KG) CONGELATO \"GG\"": "MUŠKATNA HOBOTNICA, Tunizija, 200-300 g, karton 12 kg, 4 × 3 kg, zamrznjena, »GG«",
    "MOSCARDINO TUNISIA 30/60G CT12KG(4X3KG) CONGELATO \"PP\"": "MUŠKATNA HOBOTNICA, Tunizija, 30-60 g, karton 12 kg, 4 × 3 kg, zamrznjena, »PP«",
    "MOSCARDINO TUNISIA 60/90G CT12KG (4X3KG) CONGELATO \"P\"": "MUŠKATNA HOBOTNICA, Tunizija, 60-90 g, karton 12 kg, 4 × 3 kg, zamrznjena, »P«",
    "MOSCARDINO TUNISIA 90/130G CT12KG(4X3KG) CONGELATO \"M\"": "MUŠKATNA HOBOTNICA, Tunizija, 90-130 g, karton 12 kg, 4 × 3 kg, zamrznjena, »M«",
    "NUGGETS DI MERLUZZO D'ALASKA IQF CTX4.5KG CONGELATI": "ALJAŠKI POLAK, medaljoni (nuggets), IQF, karton 4,5 kg, zamrznjeni",
    "PAGRO INDOPACIFICO N.4 NUOVA ZELANDA (CTX10/12KG) CONGELATO RED SNAPPER": "PAGAR (indopacifiški), št. 4, Nova Zelandija, karton 10-12 kg, zamrznjen, Red Snapper",
    "PAGRO INDOPACIFICO N.5 NUOVA ZELANDA (CTX10/12KG) CONGELATO RED SNAPPER": "PAGAR (indopacifiški), št. 5, Nova Zelandija, karton 10-12 kg, zamrznjen, Red Snapper",
    "PATATE FRITTE MC CAIN 9/9 SURGELATE (CT 5X2.5KG)": "KROMPIR Pomfrit, 9x9 mm, McCain, globoko zamrznjen, karton 5 × 2,5 kg",
    "PESCE SPADA A FETTE IQF CTX7.2KG CONGELATO": "MEČARICA, rezine, IQF, karton 7,2 kg, zamrznjene",
    "PESCE SPADA AFFUMICATO FILONE CONGELATO": "MEČARICA, dimljena, filon, zamrznjen",
    "PESCE SPADA FILONE CONGELATO": "MEČARICA, filon, zamrznjen",
    "POLIPETTI PULITI INDIA 40/60 IQF (10X800GR) CONGELATO": "HOBOTNIČKE, očiščene, Indija, 40/60, IQF, 10 × 800 g, zamrznjene",
    "POLIPETTI PULITI INDIA 60UP IQF (10X800GR) CONGELATO": "HOBOTNIČKE, očiščene, Indija, 60+, IQF, 10 × 800 g, zamrznjene",
    "POLPA CAPPASANTA GIAPPONE IQF 10/20 NO/COR CT10KG(10X1KG) CONGELATO HOKKAIDO": "JAKOBOVA POKROVAČA (japonska), meso, IQF, 10/20, brez korala, karton 10 kg, 10 × 1 kg, zamrznjeno, Hokkaido",
    "POLPA CAPPASANTA NATURALE 30/40 8X500GR(CT4KG) CONGELATA SOFRIMAR": "JAKOBOVA POKROVAČA (atlantska), meso, naravno, 30/40, 8 × 500 g, karton 4 kg, zamrznjeno, Sofrimar",
    "POLPA CAPPASANTA OCEANICA VASO (10X1KG) CONGELATO PREMIUM QUALITY": "JAKOBOVA POKROVAČA (oceanska), meso, v kozarcu, 10 × 1 kg, zamrznjeno, Premium Quality",
    "POLPA CAPPASANTA SCOZIA 8/12 C/CORALLO IQF CT10PZ (10X800GR) CONGELATA": "JAKOBOVA POKROVAČA (atlantska), meso, Škotska, 8/12, s koralom, IQF, karton 10 kos, 10 × 800 g, zamrznjeno",
    "POLPA DI ASTICE AMERICANO CRUDO DECORT. P/V (25PZ DA120/150GR) IVP CONGELATO": "JASTOG, Amerika, meso, surovo, brez oklepa, spremenljiva teža (25 kos po 120-150 g), IVP, zamrznjeno",
    "POLPA DI GRANCHIO (500 GR) CONGELATA": "RAKOVICA, meso, 500 g, zamrznjeno",
    "POLPA DI SALMONE (CT 6X1KG) CONGELATA": "LOSOS, meso (pulpa), karton 6 × 1 kg, zamrznjeno",
    "POLPA RICCIO DI MARE NATURALE CT45PZX100GR CONGELATO IN VASETTO": "MORSKI JEŽEK, meso (ikre), naravno, karton 45 kos × 100 g, zamrznjeno, v kozarcu",
    "POLPA RICCIO DI MARE NATURALE CT60PZX100GR CONGELATO IN VASETTO": "MORSKI JEŽEK, meso (ikre), naravno, karton 60 kos × 100 g, zamrznjeno, v kozarcu",
    "POLPO 1000/2000 BLOCCO 5KG CONGELATO": "HOBOTNICA, 1000-2000g, v bloku, 5 kg, zamrznjena",
    "POLPO PP 40/80GR (CT6X3KG) CONGELATO GIACALONE": "HOBOTNICA, PP, 40-80 g, karton 6 × 3 kg, zamrznjena, Giacalone",
    "PREPARATO PER RISOTTO IQF 5KG CONGELATO ALEMAR": "MEŠANICA MORSKIH SADEŽEV ZA RIŽOTO, IQF, 5 kg, zamrznjena, Alemar",
    "RITAGLI DI TONNO PINNA GIALLA CT 10X1KG CONGELATO AMACORE": "TUN (rumenoplavuti), odrezki, karton 10 × 1 kg, zamrznjeni, Amacore",
    "SAKU DI TONNO 250/350 S/SPINE S/PELLE IQF IVP (CT10KG) COGELATO": "TUN, saku (blok), 250-350g, brez kosti, brez kože, IQF, IVP, karton 10 kg, zamrznjen",
    "SALMONE ROSSO SELVAGGIO IQF PZ DA 2/3KG (CTX25 KG) CONGELATO EVISCERATO SENZA TESTA ALASKA": "LOSOS divji, rdeči (sockeye), očiščen, brez glave, IQF, kos 2-3 kg, karton 25 kg, zamrznjen, Aljaska",
    "SARDINA CS7KG CONGELATA IN CS DA 7KG BLOCCO IN POLISTIROLO": "SARDELE, zaboj 7 kg, v bloku, v stiroporu, zamrznjene",
    "SARDINA DECAPITATA IQF CT10KG CONGELATO": "SARDELE, brez glave, IQF, karton 10 kg, zamrznjene",
    "SARDINA SPAGNA CONGELATA": "SARDELE, Španija, zamrznjene",
    "SCAMPO 02/04 CTX12PZ (12X800GR) CONGELATO LESO DANIMARCA": "ŠKAMPI, 02/04, karton 12 kos, 12 × 800 g, zamrznjeni, Laeso, Danska",
    "SCAMPO 04/07 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA": "ŠKAMPI, 04/07, karton 6 kos, 6 × 800 g, zamrznjeni, Laeso, Danska",
    "SCAMPO 10/15 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO": "ŠKAMPI, 10/15, zamrznjeno na krovu, Porcupine, Irska, karton 9 kg, 3 × 3",
    "SCAMPO 10/15 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO": "ŠKAMPI, 10/15, Irska, zamrznjeno na krovu, karton 3 × 3 kg, Labadie",
    "SCAMPO 13/16 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA": "ŠKAMPI, 13/16, karton 6 kos, 6 × 800 g, zamrznjeni, Laeso, Danska",
    "SCAMPO 13/16 SCOZIA CTX6PZ (6X750) CONGELATO MCDUFF": "ŠKAMPI, 13/16, Škotska, karton 6 kos, 6 × 750, zamrznjeni, Macduff",
    "SCAMPO 16/20 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO": "ŠKAMPI, 16/20, zamrznjeno na krovu, Porcupine, Irska, karton 9 kg, 3 × 3",
    "SCAMPO 16/20 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO": "ŠKAMPI, 16/20, Irska, zamrznjeno na krovu, karton 3 × 3 kg, Labadie",
    "SCAMPO 17/20 SCOZIA (CT6PZX750GR) CONGELATO MCDUFF": "ŠKAMPI, 17/20, Škotska, karton 6 kos × 750 g, zamrznjeni, Macduff",
    "SCAMPO 21/30 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO": "ŠKAMPI, 21/30, zamrznjeno na krovu, Porcupine, Irska, karton 9 kg, 3 × 3",
    "SCAMPO 21/30 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO": "ŠKAMPI, 21/30, Irska, zamrznjeno na krovu, karton 3 × 3 kg, Labadie",
    "SCAMPO 21/30 SCOZIA (CT6PZX750GR) CONGELATO MCDUFF": "ŠKAMPI, 21/30, Škotska, karton 6 kos × 750 g, zamrznjeni, Macduff",
    "SCAMPO 31/40 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO": "ŠKAMPI, 31/40, zamrznjeno na krovu, Porcupine, Irska, karton 9 kg, 3 × 3",
    "SCAMPO 31/40 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO": "ŠKAMPI, 31/40, Irska, zamrznjeno na krovu, karton 3 × 3 kg, Labadie",
    "SCAMPO 4/7 DANIMARCA (CT6PZX700GR) CONGELATO MARIUS": "ŠKAMPI, 4/7, Danska, karton 6 kos × 700 g, zamrznjeni, Marius",
    "SCAMPO 41/50 IRLANDA C/B C/CORALLO (CT3X3KG) LABADIE CONGELATO": "ŠKAMPI, 41/50, Irska, zamrznjeno na krovu, s koralom, karton 3 × 3 kg, Labadie",
    "SCAMPO 5/10 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO": "ŠKAMPI, 5/10, zamrznjeno na krovu, Porcupine, Irska, karton 9 kg, 3 × 3",
    "SCAMPO 5/10 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO": "ŠKAMPI, 5/10, Irska, zamrznjeno na krovu, karton 3 × 3 kg, Labadie",
    "SCAMPO 8/10 SCOZIA EXTRA C/B (CT3KG) CONGELATO": "ŠKAMPI, 8/10, Škotska, extra, zamrznjeno na krovu, karton 3 kg",
    "SCAMPO 8/12 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA": "ŠKAMPI, 8/12, karton 6 kos, 6 × 800 g, zamrznjeni, Laeso, Danska",
    "SCAMPO 8/12 SCOZIA (CT6PZDA 700GR) CONGELATO OROMAR": "ŠKAMPI, 8/12, Škotska, karton 6 kos po 700 g, zamrznjeni, Oromar",
    "SCAMPO SGUSCIATO III CONGELATO 10X500GR": "ŠKAMPI, III., meso, zamrznjeno, 10 × 500 g",
    "SEPPIA BIANCA GROSSA (CSX7KG) CONGELATA": "SIPA (bela), velika, zaboj 7 kg, zamrznjena",
    "SEPPIA BIANCA MEDIA (CS DA 5KG) CONGELATA": "SIPA (bela), srednja, zaboj 5 kg, zamrznjena",
    "SEPPIA INDOPACIFICA 13/20 PULITA IQF CTX10PZ (10X800GR) CONGELATA": "SIPA (Indopacifiška), 13/20, očiščena, IQF, karton 10 kos, 10 × 800 g, zamrznjena",
    "SEPPIA INDOPACIFICA 40/60 IQF INDIA (CT10X800GR) CONGELATA": "SIPA (Indopacifiška), 40/60, IQF, Indija, karton 10 × 800 g, zamrznjena",
    "SEPPIA INDOPACIFICA 60-UP IQF CT12PZ (12X800GR) CONGELATO": "SIPA (Indopacifiška), 60+, IQF, karton 12 kos, 12 × 800 g, zamrznjena",
    "SEPPIA INDOPACIFICA 8/12 PULITA IQF CTX10PZ (10X800GR) CONGELATA": "SIPA (Indopacifiška), 8/12, očiščena, IQF, karton 10 kos, 10 × 800 g, zamrznjena",
    "SEPPIA NERA 100/300 BLOCCO 4 KG FRANCIA CONGELATO": "SIPA, neočiščena, 100-300g, v bloku, 4 kg, Francija, zamrznjena",
    "SEPPIA NERA 100/300 OLANDA 5 KG POLISTIROLO CONGELATA": "SIPA, neočiščena, 100-300g, Nizozemska, 5 kg, v stiroporu, zamrznjena",
    "SEPPIA NERA 300/500 IQF SURGELATO": "SIPA, neočiščena, 300-500g, IQF, globoko zamrznjena",
    "SEPPIA NERA 500/1000 ESTERA IQF SURGELATO": "SIPA, neočiščena, 500-1000g, tuji izvor, IQF, globoko zamrznjena",
    "SEPPIA NERA 500/1000 FRANCIA POLISTIROLO CONGELATA": "SIPA, neočiščena, 500-1000g, Francija, v stiroporu, zamrznjena",
    "SEPPIA NERA BLOCCO 100/300 CT5KG CONGELATO": "SIPA, neočiščena, v bloku, 100-300g, karton 5 kg, zamrznjena",
    "SEPPIA NERA BLOCCO 500/1000 CT20KG CONGELATO": "SIPA, neočiščena, v bloku, 500-1000g, karton 20 kg, zamrznjena",
    "SEPPIA NERA CHOCO 3P SENEGAL BLOCCO CTX13/15KG V/PESO CONGELATA": "SIPA, neočiščena, »choco«, 3P, Senegal, v bloku, karton 13-15 kg, spremenljiva teža, zamrznjena",
    "SEPPIA NERA EXTRA (CT28X500GR) CONGELATA GIACALONE": "SIPA, neočiščena, extra, karton 28 × 500 g, zamrznjena, Giacalone",
    "SEPPIA NERA I (150/300) STRASCICO CONGELATA": "SIPA, neočiščena, I., (150-300g), kočarski ulov, zamrznjena",
    "SEPPIA NERA I CONGELATA": "SIPA, neočiščena, I., zamrznjena",
    "SEPPIA NERA II (100/200) BLOCCO ADRIATICO CONGELATA": "SIPA, neočiščena, II., (100-200g), v bloku, Jadran, zamrznjena",
    "SEPPIA NERA II (80/150) STRASCICO BLOCCO 5 KG CONGELATA": "SIPA, neočiščena, II., (80-150g), kočarski ulov, v bloku, 5 kg, zamrznjena",
    "SEPPIA PULITA 1000/1500 IQF (CTX5KG) OLANDA CONGELATA": "SIPA, očiščena, 1000-1500g, IQF, karton 5 kg, Nizozemska, zamrznjena",
    "SEPPIA PULITA 1000/2000 IQF (CTX6KG) CONGELATA UK": "SIPA, očiščena, 1000-2000g, IQF, karton 6 kg, zamrznjena, Združeno kraljestvo",
    "SEPPIA PULITA 1500/2000 IQF (CTX10KG) MAROCCO CONGELATA ALTOMARE": "SIPA, očiščena, 1500-2000g, IQF, karton 10 kg, Maroko, zamrznjena, Altomare",
    "SEPPIA PULITA 2000/3000 IQF (CTX10KG) MAROCCO CONGELATA ALTOMARE": "SIPA, očiščena, 2000-3000g, IQF, karton 10 kg, Maroko, zamrznjena, Altomare",
    "SEPPIA PULITA 500/1000 IQF (CTX6KG) CONGELATA UK": "SIPA, očiščena, 500-1000g, IQF, karton 6 kg, zamrznjena, Združeno kraljestvo",
    "SEPPIA PULITA T5 30/50 TUNISIA IQF (CT1X8KG) CONGELATA": "SIPA, očiščena, T5, 30/50, Tunizija, IQF, karton 1 × 8 kg, zamrznjena",
    "SEPPIETTA VASCH.X1,5KG CONGELATA": "SIPICA, posodica 1,5 kg, zamrznjena",
    "SOGLIOLA 03 250/350 OLANDA IQF CT7KG CONGELATO DAYSEADAY": "MORSKI LIST, 03, 250-350g, Nizozemska, IQF, karton 7 kg, zamrznjen, Dayseaday",
    "SOGLIOLA 03 ADRIATICO 200/250 IVP CT6KG V/P CONGELATO": "MORSKI LIST, 03, Jadran, 200-250g, IVP, karton 6 kg, spremenljiva teža, zamrznjen",
    "SOGLIOLA 04 160/200 OLANDA IQF CT7KG CONGELATO DAYSEADAY": "MORSKI LIST, 04, 160-200g, Nizozemska, IQF, karton 7 kg, zamrznjen, Dayseaday",
    "SOGLIOLA 04 ADRIATICO 150/200 IVP CT6KG V/P CONGELATO": "MORSKI LIST, 04, Jadran, 150-200g, IVP, karton 6 kg, spremenljiva teža, zamrznjen",
    "SOGLIOLA 05 ADRIATICO 100/150 IVP CT6KG V/P CONGELATA": "MORSKI LIST, 05, Jadran, 100-150g, IVP, karton 6 kg, spremenljiva teža, zamrznjen",
    "STOCCAFISSO AMMOLLATO PULITO SURGELATO": "POLENOVKA (Trska, štokfiš), namočena, očiščena, globoko zamrznjena",
    "SURIMI GUSTO GAMBERO (CT20PZX500GR) CONGELATO SEAPACK": "SURIMI, okus kozice, karton 20 kos × 500 g, zamrznjen, Seapack",
    "T1 3000+ POLPO FIORE MAROCCO IQF (CT12/15KG) V/P CONGELATO SAITO": "HOBOTNICA (cvet), T1 (3000g+), Maroko, IQF, karton 12-15 kg, spremenljiva teža, zamrznjena, Saito",
    "T3 2000/3000 POLPO FIORE MAROCCO IQF (CT12KG) CONGELATO SAITO": "HOBOTNICA (cvet), T3 (2000-3000g), Maroko, IQF, karton 12 kg, zamrznjena, Saito",
    "T3 POLPO VASCHETTA 2000/3000 CT14/16KG CONGELATO - MOYSEAFOOD": "HOBOTNICA, T3, na pladnju, 2000-3000g, karton 14-16 kg, zamrznjena, Moy Seafood",
    "T4 1500/2000 POLPO FIORE IQF MAROCCO IQF (CT12KG) CONGELATO SAITO": "HOBOTNICA (cvet), T4 (1500-2000g), IQF, Maroko, karton 12 kg, zamrznjena, Saito",
    "T5 1200/1500 POLPO FIORE IQF MAROCCO (CT12KG) CONGELATO SAITO": "HOBOTNICA (cvet), T5 (1200-1500g), IQF, Maroko, karton 12 kg, zamrznjena, Saito",
    "T6 800/1200 POLPO FIORE IQF MAROCCO (CT12KG) CONGELATO SAITO": "HOBOTNICA (cvet), T6 (800-1200g), IQF, Maroko, karton 12 kg, zamrznjena, Saito",
    "T6 POLPO 800/1200 MAROCCO BLOCCO CTX30KG CONGELATO": "HOBOTNICA, T6, 800-1200g, Maroko, v bloku, karton 30 kg, zamrznjena",
    "TARTARE DI GAMBERO ROSSO CT (12X10X80GR) CONGELATO EUROPESCA": "KOZICE, rdeče (Sicilija), tartar, karton 12 × 10 × 80 g, zamrznjen, Europesca",
    "TENTACOLI DI POLPO COTTO 100/150 (CT4X1.5KG) CONGELATO - MOYSAEFOOD": "LOVKE HOBOTNICE, kuhane, 100-150g, karton 4 × 1,5 kg, zamrznjene, Moy Seafood",
    "TENTACOLI DI TOTANO COTTI E TAGLIATI IQF CT5PZ (5PZX800GR) CONGELATO PERU": "TOTANI, lovke, kuhane, rezane, IQF, karton 5 kos, 5 kos × 800 g, zamrznjene, Peru",
    "TENTACOLI TOTANO GIG.DEL PACIF. CIUFFO CRUDO 3/+ CONGELATO": "TOTANI (orjaški pacifiški lignji), lovke, surove, 3/+, zamrznjene",
    "TUBI TOTANO 200/400 BLOCCO CTX10KG GIGANTE DEL PACIFICO CONGELATO": "TOTANI (orjaški pacifiški lignji), trupi, 200-400g, v bloku, karton 10 kg, zamrznjeni",
    "UOVA DI SEPPIA CT10X1KG MAROCCO CONGELATE": "SIPA, ikre, karton 10 × 1 kg, Maroko, zamrznjene",
    "UOVA DI SEPPIA IQF CT8KG MAROCCO CONGELATE": "SIPA, ikre, IQF, karton 8 kg, Maroko, zamrznjene",
    "UOVA DI SEPPIA VASCH.X1KG IQF MAROCCO CONGELATO ECUASCHRIMP": "SIPA, ikre, posodica 1 kg, IQF, Maroko, zamrznjene, Ecuaschrimp",
    "VONGOLA DEL PACIFICO INTERA COTTA MARRONE CT4.8KG (12PZX400G) CONGELATA": "KOČICE (pacifiške, rjave), cele, kuhane, karton 4,8 kg, 12 kos × 400 g, zamrznjene",
    "VONGOLA LUPINI GELO IQF ADRIATICO GROSSA CT4KG CONGELATO": "VENERICE (navadne), velike, IQF, Jadran, karton 4 kg, zamrznjene",
    "VONGOLE POLPA 700/1000 CT10PZ (10X800GR) BUSTA IQF VIETNAM CONGELATE": "KOČICE, meso, 700/1000, karton 10 kos, 10 × 800 g, vrečka, IQF, Vietnam, zamrznjeno",
    "CANESTRELLO BIANCO GROSSO INTERO (CT7KG) IQF CONGELATO": "MALA POKROVAČA (bela), velika, cela, karton 7 kg, IQF, zamrznjena",
    "CARPACCIO DI GAMBERO ROSA CT(12X10X60GR) CONGELATO EUROPESCA": "KOZICE (rdeče-dolgoostne), carpaccio, karton 12 × 10 × 60 g, zamrznjen, Europesca",
    "CARPACCIO DI GAMBERO ROSA CT(6X10X50GR) CONGELATO GIACALONE": "KOZICE (rdeče-dolgoostne), carpaccio, karton 6 × 10 × 50 g, zamrznjen, Giacalone",
    "CARPACCIO DI GAMBERO ROSSO CT(12X10X60GR) CONGELATO EUROPESCA": "KOZICE, rdeče, carpaccio, karton 12 × 10 × 60 g, zamrznjen, Europesca",
    "CARPACCIO DI GAMBERO ROSSO CT(6X10X50GR) CONGELATO GIACALONE": "KOZICE, rdeče, carpaccio, karton 6 × 10 × 50 g, zamrznjen, Giacalone",
    "CARPACCIO DI SCAMPI CT(6X10X50GR) CONGELATO GIACALONE": "ŠKAMPI, carpaccio, karton 6 × 10 × 50 g, zamrznjen, Giacalone",
    "CARPACCIO DI SCAMPI CT12 (12X10X60GR) CONGELATO EUROPESCA": "ŠKAMPI, carpaccio, karton 12 × 10 × 60 g, zamrznjen, Europesca",
    "FASOLARO M/GUSCIO CT2 CONF. (1CONF.120PZ) CONGELATO": "LEPOTKE, pollupina, karton 2 pakiranji (1 pakiranje = 120 kos), zamrznjene",
    "FASOLARO M/GUSCIO CT2X2KG (2KG-120PEZZI) CONGELATO PESCAORI": "LEPOTKE, pollupina, karton 2 × 2 kg (2 kg = 120 kos), zamrznjene, Pescaori",
    "SMERIGLIO A FETTE CON PELLE (CT8KG) PORTOGALLO CONGELATO": "MORSKI PES (Atlantski), rezine, s kožo, karton 8 kg, Portugalska, zamrznjene",
    "ALGA-ASPARAGO DI MARE 1KG": "MORSKE ŠPARGLJE (osočnik), 1 kg",
    "CANESTRELLO SGUSCIATO ADRIATICO": "MALA POKROVAČA, meso, Jadran",
    "CANNOLICCHIO OCEANICO (CSX3KG)": "BRITVICE (oceanske), zaboj 3 kg",
    "COZZA SBISSATA SPAGNA": "KLAPAVICE, brez bisusnih niti (»brade«), Španija",
    "COZZA SPAGNA": "KLAPAVICE, Španija",
    "COZZE BOUCHOT ST. MICHEL PULITE 5KG": "KLAPAVICE, Bouchot St. Michel, očiščene, 5 kg",
    "FASOLARO": "LEPOTKE",
    "OSTRICA BELON PIATTA G LA NATURELLE 25 PZ (1.89 KG)": "OSTRIGE (ploščate), Belon, G, La Naturelle, 25 kos, 1,89 kg",
    "OSTRICA CONCAVA \"LA MIGNON DI GORO\" N.6 - 20 PZ (500GR)": "OSTRIGE, »La Mignon di Goro«, št. 6, 20 kos, 500 g",
    "OSTRICA CONCAVA SPECIALE CUVEE PRESTIGE N. 2 - 24 PZ (2.50 KG)": "OSTRIGE, spéciale, Cuvée Prestige, št. 2, 24 kos, 2,50 kg",
    "OSTRICA CONCAVA SPECIALE GEAY N. 3 - 12 PZ (1 KG)": "OSTRIGE, spéciale, Geay, št. 3, 12 kos, 1 kg",
    "OSTRICA CONCAVA SPECIALE GILLARDEAU N. 2 - 24 PZ (2.750)": "OSTRIGE, spéciale, Gillardeau, št. 2, 24 kos, 2,75 kg",
    "OSTRICA CONCAVA SPECIALE GILLARDEAU N.3 - 24 PZ (1.75 KG) MOJEN": "OSTRIGE, spéciale, Gillardeau, št. 3, 24 kos, 1,75 kg, Mojen",
    "OSTRICA CONCAVA SPECIALE KRYSTALE N.2 - 24 PZ (2.75 KG)": "OSTRIGE, spéciale, Krystale, št. 2, 24 kos, 2,75 kg",
    "OSTRICA CONCAVA SPECIALE LAMBERT N.3 - 24 PZ ( 2.25 KG)": "OSTRIGE, spéciale, Lambert, št. 3, 24 kos, 2,25 kg",
    "OSTRICA CONCAVA SPECIALE LEGRIS N. 3 - 24 PZ (2.25 KG)": "OSTRIGE, spéciale, Legris, št. 3, 24 kos, 2,25 kg",
    "OSTRICA CONCAVA SPECIALE L'EMERAUDE N.3 - 24 PZ (2 KG)": "OSTRIGE, spéciale, L'Emeraude, št. 3, 24 kos, 2 kg",
    "OSTRICA CONCAVA SPECIALE TSARSKAYA N. 3 - 36 PZ (2.50 KG)": "OSTRIGE, spéciale, Tsarskaya, št. 3, 36 kos, 2,50 kg",
    "OSTRICA CONCAVA SPECIALE UTAH BEACH N. 3 - 24 PZ (2 KG)": "OSTRIGE, spéciale, Utah Beach, št. 3, 24 kos, 2 kg",
    "OSTRICA CONCAVA SPECIALE VENDEENNES N.3-12 PZ (1KG)": "OSTRIGE, spéciale, Vendéennes, št. 3, 12 kos, 1 kg",
    "OSTRICA PERLINA DEL DELTA N. 6 - 21 PZ (0.80 KG)": "OSTRIGE, Perlina, delta Pada, št. 6, 21 kos, 0,80 kg",
    "OSTRICA ROSA TARBOURIECH DELTA DEL PO' N.3 - 24 PZ (2.25 KG)": "OSTRIGE, rožnate, Tarbouriech, delta Pada, št. 3, 24 kos, 2,25 kg",
    "TARTUFO": "LADINKE (Tartufo)",
    "VONGOLA O LUPINO GROSSE *VEDERE ETICHETTA*": "VENERICE (navadne), velike, glej etiketo",
    "VONGOLA O LUPINO MEDIO *VEDI ETICHETTA*": "VENERICE (navadne), srednje, glej etiketo",
    "VONGOLA O LUPINO TURBO *VEDERE ETICHETTA": "VENERICE (navadne), »turbo«, glej etiketo",
    "VONGOLE VERACI GROSSE *VEDI ETICHETTA": "KOČICE (prave, veraci), velike, glej etiketo",
    "VONGOLE VERACI SUPER *VEDI ETICHETTA": "KOČICE (prave, veraci), »super«, glej etiketo",
    "BACCALA' ALLA VICENTINA 1 KG": "POLENOVKA (Bakala) po vicentinsko, 1 kg",
    "BACCALA' ALLA VICENTINA 200 G": "POLENOVKA (Bakala) po vicentinsko, 200 g",
    "BACCALA' IN UMIDO 1 KG": "POLENOVKA (Bakala), dušena v omaki, 1 kg",
    "BACCALA' IN UMIDO 200 G": "POLENOVKA (Bakala), dušena v omaki, 200 g",
    "CREMA CON SALMONE 1 KG": "KREMA z lososom, 1 kg",
    "CREMA CON SALMONE 150 G": "KREMA z lososom, 150 g",
    "CREMA CON TONNO 1 KG": "KREMA s tunom, 1 kg",
    "CREMA CON TONNO 150 G": "KREMA s tunom, 150 g",
    "DENTICE MANTECATO DI EDO 1 KG": "NAMAZ (Zobatec), »di Edo«, 1 kg",
    "DENTICE MANTECATO DI EDO 150 G": "NAMAZ (Zobatec), »di Edo«, 150 g",
    "GAMBERI IN SAOR 1 KG": "KOZICE, savor, 1 kg",
    "GAMBERI IN SAOR 250 G": "KOZICE, savor, 250 g",
    "INSALATA DI MARE 500 G": "MORSKA SOLATA, 500 g",
    "MAZZANCOLLA IN SAOR 250 G": "KOZICE (tigraste), savor, 250 g",
    "POLIPETTI IN UMIDO 1 KG": "HOBOTNIČKE, dušene v omaki, 1 kg",
    "POLIPETTI IN UMIDO 200 G": "HOBOTNIČKE, dušene v omaki, 200 g",
    "SARDA IN SAOR 1 KG": "SARDELE, savor, 1 kg",
    "SARDA IN SAOR 250 G": "SARDELE, savor, 250 g",
    "SEPPIA IN NERO 1 KG": "SIPA v črnilu, 1 kg",
    "SEPPIA IN NERO 200 G": "SIPA v črnilu, 200 g",
    "SEPPIA IN UMIDO 1 KG": "SIPA, dušena v omaki, 1 kg",
    "SEPPIE IN UMIDO 200 G": "SIPA, dušena v omaki, 200 g",
    "SUGO ALLA BUSARA DI SCAMPI 1 KG": "OMAKA s škampi na buzaro, 1 kg",
    "SUGO ALLA BUSARA DI SCAMPI 200 G": "OMAKA s škampi na buzaro, 200 g",
    "SUGO ALLA SCOGLIERA 1 KG": "OMAKA z morskimi sadeži (scogliera), 1 kg",
    "SUGO ALLA SCOGLIERA 200 G": "OMAKA z morskimi sadeži (scogliera), 200 g",
    "SUGO COZZE SGUSCIATE IN ROSSO 1 KG": "OMAKA z mesom klapavic, rdeča (s paradižnikom), 1 kg",
    "SUGO COZZE SGUSCIATE IN ROSSO 200 G": "OMAKA z mesom klapavic, rdeča (s paradižnikom), 200 g",
    "SUGO DI PESCE SPADA ALLA MEDITERRANEA 1 KG": "OMAKA z mečarico po sredozemsko, 1 kg",
    "SUGO DI PESCE SPADA ALLA MEDITERRANEA 200 G": "OMAKA z mečarico po sredozemsko, 200 g",
    "SUGO GAMBERI E ASPARAGI 1 KG": "OMAKA s kozicami in šparglji, 1 kg",
    "SUGO GAMBERI E ASPARAGI 200 G": "OMAKA s kozicami in šparglji, 200 g",
    "SUGO VONGOLE SGUSCIATE IN BIANCO 1 KG": "OMAKA z mesom kočic (vongole), bela (brez paradižnika), 1 kg",
    "SUGO VONGOLE SGUSCIATE IN BIANCO 200 G": "OMAKA z mesom kočic (vongole), bela (brez paradižnika), 200 g",
    "BACCALA' ALLA VICENTINA 1 KG SURGELATO": "POLENOVKA (Bakala) po vicentinsko, 1 kg, globoko zamrznjena",
    "BACCALA' ALLA VICENTINA 200 G SURGELATO": "POLENOVKA (Bakala) po vicentinsko, 200 g, globoko zamrznjena",
    "BACCALA' IN UMIDO 1 KG SURGELATO": "POLENOVKA (Bakala), dušena v omaki, 1 kg, globoko zamrznjena",
    "BACCALA' IN UMIDO 200 G SURGELATO": "POLENOVKA (Bakala), dušena v omaki, 200 g, globoko zamrznjena",
    "BISQUE DI SCAMPI 1 KG SURGELATA": "BISQUE IZ ŠKAMPOV, 1 kg, globoko zamrznjen",
    "BISQUE DI SCAMPI CT6 SCATOLE (SCATOLA 9 PZX25G) SURGELATO": "BISQUE IZ ŠKAMPOV, karton 6 škatel (škatla 9 kos × 25 g), globoko zamrznjen",
    "BISQUE DI VONGOLE 1 KG SURGELATA": "BISQUE IZ KOČIC (vongole), 1 kg, globoko zamrznjen",
    "BISQUE DI VONGOLE CT6 SCATOLE (SCATOLA 9 PZX25G) SURGELATO": "BISQUE IZ KOČIC (vongole), karton 6 škatel (škatla 9 kos × 25 g), globoko zamrznjen",
    "BRODO DI PESCE 1 KG SURGELATO": "RIBJI FOND (jušna osnova), 1 kg, globoko zamrznjen",
    "BURGER DI BRANZINO 2X120G SURGELATO": "BURGER iz brancina, 2 × 120 g, globoko zamrznjen",
    "BURGER DI OMBRINA 2X120 G SURGELATO": "BURGER iz grbe, 2 × 120 g, globoko zamrznjen",
    "BURGER DI ORATA 2X120G SURGELATO": "BURGER iz orade, 2 × 120 g, globoko zamrznjen",
    "BURGER DI SALMONE 2X120G SURGELATO": "BURGER iz lososa, 2 × 120 g, globoko zamrznjen",
    "INSALATA DI MARE 500 G SURGELATA": "MORSKA SOLATA, 500 g, globoko zamrznjena",
    "LASAGNA AI FUNGHI MISTI 2,5 KG SURGELATA": "LAZANJA z mešanimi gobami, 2,5 kg, globoko zamrznjena",
    "LASAGNA AL BACCALA' 2,5 KG SURGELATA": "LAZANJA z bakalo, 2,5 kg, globoko zamrznjena",
    "LASAGNA AL RAGU' ALLA BOLOGNESE 2,5 KG SURGELATA": "LAZANJA z bolonjskim ragujem, 2,5 kg, globoko zamrznjena",
    "LASAGNA AL RAGU' DI MANZO 2,5 KG SURGELATA": "LAZANJA z govejim ragujem, 2,5 kg, globoko zamrznjena",
    "LASAGNA ALLA PESCATORA 2,5 KG SURGELATA": "LAZANJA po ribiško (z morskimi sadeži), 2,5 kg, globoko zamrznjena",
    "LASAGNA ALLO STORIONE E SALMONE 2,5 KG SURGELATA": "LAZANJA z jesetrom in lososom, 2,5 kg, globoko zamrznjena",
    "LASAGNA ASPARAGI E PROVOLA AFFUMICATA 2,5 KG SURGELATA": "LAZANJA s šparglji in dimljenim sirom provola, 2,5 kg, globoko zamrznjena",
    "LASAGNA GAMBERI E ZUCCHINE 2,5 KG SURGELATA": "LAZANJA s kozicami in bučkami, 2,5 kg, globoko zamrznjena",
    "LASAGNA RADICCHIO E SALSICCIA 2,5 KG SURGELATA": "LAZANJA z radičem in klobaso, 2,5 kg, globoko zamrznjena",
    "LASAGNA ZUCCA E PROVOLA AFFUMICATA 2,5 KG SURGELATA": "LAZANJA z bučo in dimljenim sirom provola, 2,5 kg, globoko zamrznjena",
    "MELANZANE ALLA PARMIGIANA 2,5 KG SURGELATE": "JAJČEVCI po parmsko (parmigiana), 2,5 kg, globoko zamrznjeni",
    "PAELLA 2 KG SURGELATA": "PAELLA, 2 kg, globoko zamrznjena",
    "POLIPETTI IN UMIDO 1 KG SURGELATI": "HOBOTNIČKE, dušene v omaki, 1 kg, globoko zamrznjene",
    "POLIPETTI IN UMIDO 200 G SURGELATI": "HOBOTNIČKE, dušene v omaki, 200 g, globoko zamrznjene",
    "POLPA STOCCAFISSO AL VAPORE 1 KG SURGELATO": "POLENOVKA (Trska, štokfiš), meso, kuhano v pari, 1 kg, globoko zamrznjeno",
    "SEPPIA IN NERO 1 KG SURGELATA": "SIPA v črnilu, 1 kg, globoko zamrznjena",
    "SEPPIA IN NERO 200 G SURGELATA": "SIPA v črnilu, 200 g, globoko zamrznjena",
    "SEPPIA IN UMIDO 1 KG SURGELATA": "SIPA, dušena v omaki, 1 kg, globoko zamrznjena",
    "SEPPIA IN UMIDO 200 G SURGELATA": "SIPA, dušena v omaki, 200 g, globoko zamrznjena",
    "SUGO ALLA BUSARA DI SCAMPI 1 KG SURGELATO": "OMAKA s škampi na buzaro, 1 kg, globoko zamrznjena",
    "SUGO ALLA BUSARA DI SCAMPI 200 G SURGELATO": "OMAKA s škampi na buzaro, 200 g, globoko zamrznjena",
    "SUGO ALLA SCOGLIERA 1 KG SURGELATO": "OMAKA z morskimi sadeži (scogliera), 1 kg, globoko zamrznjena",
    "SUGO ALLA SCOGLIERA 200 G SURGELATO": "OMAKA z morskimi sadeži (scogliera), 200 g, globoko zamrznjena",
    "SUGO CAPPESANTE E ZUCCHINE 1 KG SURGELATO": "OMAKA s pokrovačami in bučkami, 1 kg, globoko zamrznjena",
    "SUGO CAPPESANTE E ZUCCHINE 200 G SURGELATO": "OMAKA s pokrovačami in bučkami, 200 g, globoko zamrznjena",
    "SUGO COZZE SGUSCIATE IN ROSSO 1 KG SURGELATO": "OMAKA z mesom klapavic, rdeča (s paradižnikom), 1 kg, globoko zamrznjena",
    "SUGO COZZE SGUSCIATE IN ROSSO 200 G SURGELATO": "OMAKA z mesom klapavic, rdeča (s paradižnikom), 200 g, globoko zamrznjena",
    "SUGO DI PESCE SPADA ALLA MEDITERRANEA 1 KG SURGELATO": "OMAKA z mečarico po sredozemsko, 1 kg, globoko zamrznjena",
    "SUGO DI PESCE SPADA ALLA MEDITERRANEA 200 G SURGELATO": "OMAKA z mečarico po sredozemsko, 200 g, globoko zamrznjena",
    "SUGO GAMBERI E ASPARAGI 1 KG SURGELATO": "OMAKA s kozicami in šparglji, 1 kg, globoko zamrznjena",
    "SUGO GAMBERI E ASPARAGI 200 G SURGELATO": "OMAKA s kozicami in šparglji, 200 g, globoko zamrznjena",
    "SUGO GAMBERI E ZUCCHINE 1 KG SURGELATO": "OMAKA s kozicami in bučkami, 1 kg, globoko zamrznjena",
    "SUGO GAMBERI E ZUCCHINE 200 G SURGELATO": "OMAKA s kozicami in bučkami, 200 g, globoko zamrznjena",
    "SUGO VONGOLE SGUSCIATE IN BIANCO 1 KG SURGELATO": "OMAKA z mesom kočic (vongole), bela (brez paradižnika), 1 kg, globoko zamrznjena",
    "SUGO VONGOLE SGUSCIATE IN BIANCO 200 G SURGELATO": "OMAKA z mesom kočic (vongole), bela (brez paradižnika), 200 g, globoko zamrznjena",
}

# Alemar: osnovni nazivi za artikle, ki jih v _ALEMAR_PREVODI (še) ni.
_ALEMAR_OSNOVE = {
    "ANELLO DI TOTANO GIGANTE DEL PACIFICO": "TOTANI (orjaški pacifiški lignji), obročki",
    "SEPPIA GROSSA PULITA": "SIPA, velika, očiščena",
    "SEPPIA PICCOLA PULITA": "SIPA, mala, očiščena",
    "STRISCE DI TOTANO GIGANTE DEL PACIFICO": "TOTANI (orjaški pacifiški lignji), trakovi",
    "TENTACOLI (CIUFFI) DI TOTANO": "TOTANI, lovke",
    "UOVA DI SEPPIA": "SIPA, ikre",
    "ANGUILLA": "JEGULJA",
    "ANGUILLA SPINATA \"APERTA A LIBRO\"": "JEGULJA, brez kosti, odprta (metuljček)",
    "ARROSTO DI SALMONE E MERLUZZO": "PEČENKA (rolada) iz lososa in polenovke",
    "ASTICE AMERICANO": "JASTOG, Amerika",
    "ASTICE EUROPEO": "JASTOG, Evropa",
    "BRANZINO": "BRANCIN",
    "CALAMARO": "LIGNJI",
    "CALAMARO FARCITO CON MACINATO DI MERLUZZO": "LIGNJI, polnjeni z mleto polenovko",
    "CAPPASANTA ATLANTICA": "JAKOBOVA POKROVAČA (atlantska)",
    "CODA DI ROSPO": "MORSKA SPAKA (repi)",
    "CUORE DI MERLUZZO D'ALASKA": "ALJAŠKI POLAK, file (hrbet)",
    "CUORE DI MERLUZZO NORDICO": "POLENOVKA (Trska), file (hrbet)",
    "DENTICE GIBBOSO": "ZOBATEC (debeloglavi)",
    "FILETTO DI SALMONE": "LOSOS (Atlantski), file",
    "FILETTO DI SARDINA": "SARDELE, file",
    "FILETTO DI STOCCAFISSO AMMOLLATO": "POLENOVKA (Trska, štokfiš), namočena, file",
    "FILETTO HALIBUT": "HALIBUT, file",
    "FILETTO MERLUZZO EGLEFINO": "VAHNJA, file",
    "FILETTO MOLVA": "LENG, file",
    "FILETTO NASELLO": "OSLIČ, file",
    "FILETTO PERSICO AFRICANO": "NILSKI OSTRIŽ, file",
    "FILETTO PLATESSA": "MORSKA PLOŠČA (Platesa), file",
    "FILETTO SALMERINO": "ZLATOVČICA, file",
    "FILETTO SALMONE SUP.": "LOSOS (Atlantski), superior, file",
    "FILETTO TROTA NORMALE": "POSTRV, file",
    "FILETTO TROTA SALMONATA": "LOSOSOVA POSTRV, file",
    "FILONE DI TONNO OBESO": "TUN (velikooki), filon",
    "FILONE DI TONNO PINNA GIALLA": "TUN (rumenoplavuti), filon",
    "FILONE TONNO A PINNE GIALLE": "TUN (rumenoplavuti), filon",
    "FISH BURGER DI TROTA": "MEDALJON POSTRVI (Fishburger)",
    "GANASCE DI ROSPO": "MORSKA SPAKA, lička",
    "GRANCEOLA ATLANTICA FEMMINA": "MORSKI PAJEK, samica, Atlantik",
    "GRANCEOLA ATLANTICA MASCHIO": "MORSKI PAJEK, samec, Atlantik",
    "GRANCIPORRO ATLANTICO": "RAKOVICA (velika), Atlantik",
    "LATTERINO": "GIRICE",
    "MERLUZZO NORDICO II": "POLENOVKA (Trska), II.",
    "MOLO INTERO": "MOLI, celi",
    "MOSCARDINO": "MUŠKATNA HOBOTNICA",
    "OMBRINA BOCCADORO": "GRBA",
    "OMBRINA OCELLATA": "GRBA (rdeča)",
    "ORATA": "ORADA",
    "ORATA PESCATA": "ORADA, divja",
    "PAGRO MAGGIORE": "PAGAR (japonski)",
    "PESCE SAN PIETRO": "KOVAČ",
    "PESCE SPADA FILONE EXTRA": "MEČARICA, filon, extra",
    "PESCE SPADA FRESCO": "MEČARICA, sveža",
    "POLPA DI GRANCHIO PASTORIZZATA": "RAKOVICA, meso, pasterizirano",
    "POLPO SCOGLIO": "HOBOTNICA (skalna)",
    "RANA PESCATRICE": "MORSKA SPAKA, cela",
    "RICCIOLA": "GOF",
    "RICCIOLA OCEANICA": "GOF (rumenorepi)",
    "ROMBO CHIODATO": "ROMB",
    "SALMONE SCOZIA": "LOSOS (Atlantski), Škotska",
    "SALMONE SUP.": "LOSOS (Atlantski), superior",
    "SCORFANO": "ŠKARPENA",
    "SEPPIA NERA": "SIPA, neočiščena",
    "SGOMBRO": "SKUŠA",
    "SOASO": "ROMB (GLADKI)",
    "SOGLIOLA ALLEVATA": "MORSKI LIST, gojen",
    "SPIEDINO GHIOTTO": "RIBJE NABODALO »ghiotto«",
    "STOCCAFISSO AMMOLLATO": "POLENOVKA (Trska, štokfiš), namočena",
    "TRACINA": "MORSKI ZMAJ (pauk)",
    "TRIGLIA DI SCOGLIO": "TRLJA (Bradač, progasti)",
    "TROTA NORMALE": "POSTRV",
    "TROTA SALMONATA": "LOSOSOVA POSTRV",
    "ACETO DI VINO BIANCO ALLE ERBE DI PROVENZA": "BELI VINSKI KIS s provansalskimi zelišči",
    "ACQUA SALATA SPRAY": "SLANA (MORSKA) VODA, razpršilo",
    "ACQUA SALATA TANICA": "SLANA (MORSKA) VODA, ročka",
    "ALGA NORI": "ALGA NORI",
    "BACCALA' MANTECATO NATURALE": "POLENOVKA (Bakala), namaz (mantecato), naravni",
    "BACCALA' MOLVA SALATO": "POLENOVKA (Leng), soljena",
    "BAFFA INTERA SALMONE SCOZIA": "LOSOS",
    "BOTTARGA DI MUGGINE": "BOTARGA CIPLJA (soljene ikre)",
    "BOTTARGA DI TONNO": "BOTARGA TUNA (soljene ikre)",
    "COLATURA DI ALICI": "IZVLEČEK INČUNOV (Colatura)",
    "FEGATO RANA PESCATRICE": "MORSKA SPAKA, jetra",
    "FILETTI ALICI DEL CANTABRICO IN OLIO OLIVA": "INČUNI, »Cantabrico«, fileji v oljčnem olju",
    "FILETTI ALICI MARINATE": "SARDONI, fileji marinirani",
    "FILETTI DI ALICI MARINATE CON PREZZEMOLO": "SARDONI, fileji marinirani, s peteršiljem",
    "GAMBERETTO BOREALE VASO": "KOZICE (severne), kozarec",
    "NERO DI SEPPIA VASO": "SIPINO ČRNILO, kozarec",
    "PERLE AL LIMONE E PEPE": "BISERI z limono in poprom",
    "PERLE AL SUCCO DI YUZU": "BISERI s sokom yuzuja",
    "PERLE ALL' ACETO BALSAMICO": "BISERI z balzamičnim kisom",
    "PERLE ALL' ACETO E SCALOGNO": "BISERI s kisom in šalotko",
    "POLPA CARNE NUOTATORE BLU": "RAKOVICA, meso",
    "POLPA CARNE NUOTATORE GIALLA": "RAKOVICA, meso",
    "POLPA RICCIO VASO": "MORSKI JEŽEK, meso (ikre), kozarec",
    "RITAGLI DI SALMONE AFFUMICATO": "LOSOS, dimljen, odrezki",
    "SALMONE AFFUMICATO": "LOSOS, dimljen",
    "SARDINA SOTTO SALE IN LATTA X": "SARDELE, soljene, v pločevinki",
    "SCHIE-GAMBERO GRIGIO SGUSCIATE DA": "KOZICE (sive peščene, schie), meso",
    "STOCCAFISSO SECCO PRESSATO \"IM\"": "POLENOVKA (Trska, štokfiš), suha, stisnjena, »IM«",
    "SURIMI VASO": "SURIMI, kozarec",
    "TONNO AFFUMICATO A FILONE": "TUN, dimljen, filon",
    "UOVA DI ARINGA AFFUMICATA": "KAVIAR (ikre), atlantski sled, dimljen",
    "UOVA DI LOMPO NERO": "KAVIAR Bradavičarica, črn",
    "UOVA DI LOMPO ROSSO": "KAVIAR Bradavičarica, rdeč",
    "UOVA DI SALMONE SELVAGGIO DA": "KAVIAR (ikre), divji losos",
    "UOVA DI SALMONE SELVAGGIO KETA": "KAVIAR (ikre), divji losos keta",
    "CAVIALE HAUTE CUISINE SEL. WHITE STURGEON": "KAVIAR, beli jeseter (White Sturgeon), »Haute Cuisine Sel.«",
    "ALACCIA": "VELIKA SARDELA",
    "ALICE IMPANATA": "SARDONI, panirani",
    "ALICE": "SARDONI",
    "ANELLI DI TOTANO": "TOTANI, obročki",
    "ANELLI E CIUFFI CALAMARO PATAGONIA": "LIGNJI, Patagonija, obročki in lovke",
    "ANGUILLA SPINATA APERTA A LIBRO": "JEGULJA, brez kosti, odprta (metuljček)",
    "ARAGOSTA AUSTRALE": "RAROG (južni)",
    "ARAGOSTA REALE": "RAROG (kraljevi)",
    "ASTICE AMERICA SCOTTATO TAGLIATO META CHELA SGUSCIATA": "JASTOG, Amerika, blanširan, prerezan na pol, klešče brez oklepa",
    "CALAMARETTO SPILLO": "LIGNJI, mali (spillo)",
    "CALAMARO DEL PACIFICO": "LIGNJI, Pacifik",
    "CALAMARO PATAGONIA": "LIGNJI, Patagonija",
    "CALAMARO PATAGONIA TUBI E CIUFFI": "LIGNJI, Patagonija, trupi in lovke",
    "CALAMARO PATAGONICO": "LIGNJI, Patagonija",
    "CANESTRELLO": "MALA POKROVAČA",
    "CAPPALUNGA/CANNOLICCHIO (TABACCHINA)": "BRITVICE (tabakini)",
    "CAPPALUNGA/CANNOLICCHIO": "BRITVICE",
    "CAPPASANTA ATL": "JAKOBOVA POKROVAČA (atlantska)",
    "CAPPASANTA DEL PACIFICO": "JAKOBOVA POKROVAČA (pacifiška)",
    "CAPPASANTA DEL PACIFICO SGUS.": "JAKOBOVA POKROVAČA (pacifiška), meso",
    "CHELE GRANCIPORRO ATLANTICO": "RAKOVICA (velika), klešče, Atlantik",
    "CHELE SURIMI AL SAPORE DI GRANCHIO PANATE": "RAKOVICA, klešče surimi (imitacija), panirane",
    "CIUFFI CALAMARO": "LIGNJI, lovke",
    "CODA DI SCAMPO": "ŠKAMPI, repki",
    "CODA GAMBERO ARGENTINA": "KOZICE, Argentina, repki",
    "CODA GAMBERO ARGENTINO": "KOZICE, Argentina, repki",
    "CODA GAMBERO ROSA": "KOZICE (rdeče-dolgoostne), repki",
    "CODA MAZZANCOLLA TROP.": "KOZICE (tropske), repki",
    "CODA MAZZANCOLLA TROPICALE": "KOZICE (tropske), repki",
    "CODA RANA PESCAT. OCEANICA": "MORSKA SPAKA (repi), oceanska",
    "CODA RANA PESCATRICE": "MORSKA SPAKA (repi), kapska",
    "CODA SCAMPO": "ŠKAMPI, repki",
    "COZZA CILE": "KLAPAVICE, Čile",
    "COZZA INTERA CILE": "KLAPAVICE, cele, Čile",
    "COZZA SGU.TA PRECOTTA": "KLAPAVICE, meso, predkuhano",
    "COZZA SGUSCIATA CILE": "KLAPAVICE, meso, Čile",
    "CUORE BACCALA'": "POLENOVKA (Bakala), soljena, file (hrbet)",
    "FILETTI DI ALICI ADRIATICO": "SARDONI, fileji, Jadran",
    "FILETTI PANGASIO": "VITKI SOM (Panga), fileji",
    "FILETTO BRANZINO": "BRANCIN, file",
    "FILETTO DI BRANZINO": "BRANCIN, file",
    "FILETTO DI HALIBUT DELLA GROELANDIA": "GRENLANDSKA PLOŠČA (Halibut), file",
    "FILETTO DI MERLUZZO EGLEFINO": "VAHNJA, file",
    "FILETTO DI OMBRINA OCELLATA": "GRBA (rdeča), file",
    "FILETTO DI ORATA": "ORADA, file",
    "FILETTO DI PERSICO AFRICANO": "NILSKI OSTRIŽ, file",
    "FILETTO DI PERSICO NILO": "NILSKI OSTRIŽ, file",
    "FILETTO DI RICCIOLA": "GOF (rumenorepi, kingfish), file",
    "FILETTO DI RICCIOLA HIRAMASA": "GOF (rumenorepi, hiramasa), file",
    "FILETTO DI STORIONE": "JESETER, file",
    "FILETTO MERLUZZO NORDICO": "POLENOVKA (Trska), file",
    "FILETTO OMBRINA OCELLATA": "GRBA (rdeča), file",
    "FILETTO OMBRINA": "GRBA, file",
    "FILETTO ORATA": "ORADA, file",
    "FILETTO PESCE SAN PIETRO": "KOVAČ, file",
    "FILETTO SALMONE": "LOSOS (Atlantski), file",
    "FILETTO SALMONE ROSSO ALASKA": "LOSOS divji, rdeči (sockeye), file, Aljaska",
    "FILETTO SARDINA": "SARDELE, file",
    "FILETTO SCORFANO ATLANTICO": "RDEČI OKUN, file",
    "FILETTO TRIGLIA": "TRLJA (Bradač, zahodnoafriški), file",
    "FILONE DI TONNO PINNE GIALLE": "TUN (rumenoplavuti), filon",
    "FILONE PESCE SPADA": "MEČARICA, filon",
    "FILONE TONNO ROSSO": "TUN (modroplavuti), filon",
    "FRITTO MISTO CRUDO": "MEŠANA RIBA ZA CVRTJE (Fritto misto), surova",
    "FRITTO MISTO EXTRA CRUDO": "MEŠANA RIBA ZA CVRTJE (Fritto misto), Extra, surova",
    "FRITTO MISTO": "MEŠANA RIBA ZA CVRTJE (Fritto misto)",
    "FRITTURA DI PARANZA": "MEŠANA RIBA ZA CVRTJE (Fritto Paranza)",
    "GAMBERETTO ROSA GAMBERESSA": "KOZICE (rdeče-dolgoostne), »Gamberessa«",
    "GAMBERI GOBBETTI": "KOZICE, Severne (Gobetti)",
    "GAMBERO ARGENTINO": "KOZICE, Argentina, cele",
    "GAMBERO ROSA TESTA II ADRIATICO": "KOZICE (rdeče-dolgoostne), II., z glavo, Jadran",
    "GAMBERO ROSSO I TOP QUALLITY": "KOZICE, rdeče, I., top kakovost",
    "GAMBERO ROSSO II TOP QUALITY": "KOZICE, rdeče, II., top kakovost",
    "GAMBERO ROSSO III TOP QUALITY": "KOZICE, rdeče, III., top kakovost",
    "GAMBERO SGUSCIATO BOREALE COTTO": "KOZICE (severne), meso, kuhano",
    "GAMBERO VIOLA I TOP QUALITY": "KOZICE, Vijolične, I., top kakovost",
    "GAMBERO VIOLA II TOP QUALITY": "KOZICE, Vijolične, II., top kakovost",
    "GAMBERO VIOLA III TOP QUALITY": "KOZICE, Vijolične, III., top kakovost",
    "GHIOZZO GO": "GLAVAČ (Gò)",
    "GRANCHIO NUOTATORE (GUSCIO TENERO)": "RAKOVICA (plavajoča), mehek oklep (soft shell)",
    "MAZZANCOLLA": "KOZICE (tigraste)",
    "MAZZANCOLLA OCEANICA": "KOZICE (tigraste, oceanske)",
    "MAZZANCOLLA PACIFICO CALEDONIA": "KOZICE, Modre (pacifiške), Nova Kaledonija",
    "MAZZANCOLLA TROPICALE": "KOZICE (tropske)",
    "NUGGETS DI MERLUZZO D'ALASKA": "ALJAŠKI POLAK, medaljoni (nuggets)",
    "PAGRO INDOPACIFICO": "PAGAR (indopacifiški)",
    "PESCE SPADA A FETTE": "MEČARICA, rezine",
    "PESCE SPADA AFFUMICATO FILONE": "MEČARICA, dimljena, filon",
    "PESCE SPADA FILONE": "MEČARICA, filon",
    "POLIPETTI PULITI INDIA": "HOBOTNIČKE, očiščene, Indija",
    "POLPA CAPPASANTA GIAPPONE": "JAKOBOVA POKROVAČA (japonska), meso",
    "POLPA CAPPASANTA NATURALE": "JAKOBOVA POKROVAČA (atlantska), meso, naravno",
    "POLPA CAPPASANTA OCEANICA": "JAKOBOVA POKROVAČA (oceanska), meso",
    "POLPA CAPPASANTA": "JAKOBOVA POKROVAČA (atlantska), meso",
    "POLPA DI ASTICE AMERICANO CRUDO DECORT.": "JASTOG, Amerika, meso",
    "POLPA DI GRANCHIO": "RAKOVICA, meso",
    "POLPA DI SALMONE": "LOSOS, meso (pulpa)",
    "POLPA RICCIO DI MARE NATURALE": "MORSKI JEŽEK, meso (ikre), naravno",
    "POLPO": "HOBOTNICA",
    "PREPARATO PER RISOTTO": "MEŠANICA MORSKIH SADEŽEV ZA RIŽOTO",
    "RITAGLI DI TONNO PINNA GIALLA": "TUN (rumenoplavuti), odrezki",
    "SAKU DI TONNO": "TUN, saku (blok)",
    "SALMONE ROSSO SELVAGGIO": "LOSOS divji",
    "SARDINA": "SARDELE",
    "SARDINA DECAPITATA": "SARDELE, brez glave",
    "SCAMPO": "ŠKAMPI",
    "SCAMPO SGUSCIATO III": "ŠKAMPI, III., meso",
    "SEPPIA BIANCA GROSSA": "SIPA (bela), velika",
    "SEPPIA BIANCA MEDIA": "SIPA (bela), srednja",
    "SEPPIA INDOPACIFICA": "SIPA (Indopacifiška)",
    "SEPPIA NERA CHOCO": "SIPA, neočiščena, »choco«",
    "SEPPIA PULITA": "SIPA, očiščena",
    "SEPPIETTA": "SIPICA",
    "SOGLIOLA": "MORSKI LIST",
    "STOCCAFISSO AMMOLLATO PULITO": "POLENOVKA (Trska, štokfiš), namočena, očiščena",
    "SURIMI GUSTO GAMBERO": "SURIMI, okus kozice",
    "TARTARE DI GAMBERO ROSSO": "KOZICE, rdeče, tartar",
    "TENTACOLI DI POLPO COTTO": "LOVKE HOBOTNICE, kuhane",
    "TENTACOLI DI TOTANO COTTI E TAGLIATI": "TOTANI, lovke, kuhane, rezane",
    "TENTACOLI TOTANO GIG.DEL PACIF. CIUFFO CRUDO": "TOTANI (orjaški pacifiški lignji), lovke, surove",
    "VONGOLA DEL PACIFICO INTERA COTTA MARRONE": "KOČICE (pacifiške, rjave), cele, kuhane",
    "VONGOLA LUPINI GELO IQF ADRIATICO GROSSA": "VENERICE (navadne), velike, IQF, Jadran",
    "VONGOLE POLPA": "KOČICE, meso",
    "CANESTRELLO BIANCO GROSSO INTERO": "MALA POKROVAČA (bela), velika, cela",
    "CARPACCIO DI GAMBERO ROSA": "KOZICE (rdeče-dolgoostne), carpaccio",
    "CARPACCIO DI GAMBERO ROSSO": "KOZICE, rdeče, carpaccio",
    "CARPACCIO DI SCAMPI": "ŠKAMPI, carpaccio",
    "FASOLARO": "LEPOTKE",
    "SMERIGLIO A FETTE": "MORSKI PES (Atlantski), rezine",
    "ALGA-ASPARAGO DI MARE": "MORSKE ŠPARGLJE (osočnik)",
    "CANNOLICCHIO OCEANICO": "BRITVICE (oceanske)",
    "COZZA SBISSATA": "KLAPAVICE, brez bisusnih niti (»brade«)",
    "COZZA": "KLAPAVICE",
    "COZZE BOUCHOT ST. MICHEL PULITE": "KLAPAVICE, Bouchot St. Michel, očiščene",
    "OSTRICA BELON PIATTA G": "OSTRIGE (ploščate), Belon, G",
    "OSTRICA CONCAVA": "OSTRIGE",
    "OSTRICA CONCAVA SPECIALE": "OSTRIGE, spéciale",
    "OSTRICA PERLINA DEL DELTA": "OSTRIGE, Perlina, delta Pada",
    "OSTRICA ROSA TARBOURIECH DELTA DEL PO'": "OSTRIGE, rožnate, Tarbouriech, delta Pada",
    "TARTUFO": "LADINKE (Tartufo)",
    "VONGOLA O LUPINO GROSSE": "VENERICE (navadne), velike",
    "VONGOLA O LUPINO MEDIO": "VENERICE (navadne), srednje",
    "VONGOLA O LUPINO TURBO": "VENERICE (navadne), »turbo«",
    "VONGOLE VERACI GROSSE": "KOČICE (prave, veraci), velike",
    "VONGOLE VERACI SUPER": "KOČICE (prave, veraci), »super«",
    "BACCALA' ALLA VICENTINA": "POLENOVKA (Bakala) po vicentinsko",
    "BACCALA' IN UMIDO": "POLENOVKA (Bakala), dušena v omaki",
    "CREMA CON SALMONE": "KREMA z lososom",
    "CREMA CON TONNO": "KREMA s tunom",
    "DENTICE MANTECATO DI EDO": "NAMAZ (Zobatec), »di Edo«",
    "GAMBERI IN SAOR": "KOZICE, savor",
    "INSALATA DI MARE": "MORSKA SOLATA",
    "MAZZANCOLLA IN SAOR": "KOZICE (tigraste), savor",
    "POLIPETTI IN UMIDO": "HOBOTNIČKE, dušene v omaki",
    "SARDA IN SAOR": "SARDELE, savor",
    "SEPPIA IN NERO": "SIPA v črnilu",
    "SEPPIA IN UMIDO": "SIPA, dušena v omaki",
    "SEPPIE IN UMIDO": "SIPA, dušena v omaki",
    "SUGO ALLA BUSARA DI SCAMPI": "OMAKA s škampi na buzaro",
    "SUGO ALLA SCOGLIERA": "OMAKA z morskimi sadeži (scogliera)",
    "SUGO COZZE SGUSCIATE IN ROSSO": "OMAKA z mesom klapavic, rdeča (s paradižnikom)",
    "SUGO DI PESCE SPADA ALLA MEDITERRANEA": "OMAKA z mečarico po sredozemsko",
    "SUGO GAMBERI E ASPARAGI": "OMAKA s kozicami in šparglji",
    "SUGO VONGOLE SGUSCIATE IN BIANCO": "OMAKA z mesom kočic (vongole), bela (brez paradižnika)",
    "BISQUE DI SCAMPI": "BISQUE IZ ŠKAMPOV",
    "BISQUE DI VONGOLE": "BISQUE IZ KOČIC (vongole)",
    "BRODO DI PESCE": "RIBJI FOND (jušna osnova)",
    "BURGER DI BRANZINO": "BURGER iz brancina",
    "BURGER DI OMBRINA": "BURGER iz grbe",
    "BURGER DI ORATA": "BURGER iz orade",
    "BURGER DI SALMONE": "BURGER iz lososa",
    "LASAGNA AI FUNGHI MISTI": "LAZANJA z mešanimi gobami",
    "LASAGNA AL BACCALA'": "LAZANJA z bakalo",
    "LASAGNA AL RAGU' ALLA BOLOGNESE": "LAZANJA z bolonjskim ragujem",
    "LASAGNA AL RAGU' DI MANZO": "LAZANJA z govejim ragujem",
    "LASAGNA ALLA PESCATORA": "LAZANJA po ribiško (z morskimi sadeži)",
    "LASAGNA ALLO STORIONE E SALMONE": "LAZANJA z jesetrom in lososom",
    "LASAGNA ASPARAGI E PROVOLA AFFUMICATA": "LAZANJA s šparglji in dimljenim sirom provola",
    "LASAGNA GAMBERI E ZUCCHINE": "LAZANJA s kozicami in bučkami",
    "LASAGNA RADICCHIO E SALSICCIA": "LAZANJA z radičem in klobaso",
    "LASAGNA ZUCCA E PROVOLA AFFUMICATA": "LAZANJA z bučo in dimljenim sirom provola",
    "MELANZANE ALLA PARMIGIANA": "JAJČEVCI po parmsko (parmigiana)",
    "PAELLA": "PAELLA",
    "POLPA STOCCAFISSO AL VAPORE": "POLENOVKA (Trska, štokfiš), meso, kuhano v pari",
    "SUGO CAPPESANTE E ZUCCHINE": "OMAKA s pokrovačami in bučkami",
    "SUGO GAMBERI E ZUCCHINE": "OMAKA s kozicami in bučkami",
    "ANELLO DI TOTANO GIGANTE": "TOTANI (orjaški pacifiški lignji), obročki",
    "ANELLO DI TOTANO": "TOTANI, obročki",
    "ANGUILLA SPINATA": "JEGULJA, brez kosti",
    "ASTICE JUMBO": "JASTOG (Jumbo)",
    "CALAMARO FARCITO": "LIGNJI, polnjeni",
    "CAPPASANTA": "JAKOBOVA POKROVAČA",
    "CERNIA GIALLA": "KIRNIJA (rumena)",
    "CERNIA": "KIRNIJA",
    "DENTICE": "ZOBATEC",
    "FILETTO EGLEFINO": "VAHNJA, file",
    "FILONE DI TONNO ROSSO SENZA VENTRESCA": "TUN (modroplavuti), filon, brez trebuha",
    "FILONE DI TONNO ROSSO": "TUN (modroplavuti), filon",
    "FILONE TONNO": "TUN, filon",
    "FILONE DI TONNO": "TUN, filon",
    "GRANCEOLA FEMMINA": "MORSKI PAJEK, samica",
    "GRANCEOLA MASCHIO": "MORSKI PAJEK, samec",
    "GRANCEOLA": "MORSKI PAJEK",
    "MERLUZZO NORDICO": "POLENOVKA (Trska)",
    "MERLUZZO D'ALASKA": "ALJAŠKI POLAK",
    "MERLUZZO": "POLENOVKA (Trska)",
    "MOLO": "MOLI",
    "NASELLO": "OSLIČ",
    "OMBRINA": "GRBA",
    "PAGELLO FRAGOLINO": "RIBON",
    "PAGRO": "PAGAR",
    "PESCE SPADA": "MEČARICA",
    "POLPO COMUNE": "HOBOTNICA",
    "ROMBO": "ROMB",
    "SALMONE": "LOSOS",
    "SEPPIA": "SIPA",
    "STOCCAFISSO": "POLENOVKA (Trska, štokfiš)",
    "TENTACOLI DI TOTANO": "TOTANI, lovke",
    "TONNETTO O ALLETTERATO": "PEGASTI TUN",
    "TONNETTO": "PEGASTI TUN",
    "TOTANO GIGANTE DEL PACIFICO": "TOTANI (orjaški pacifiški lignji)",
    "TOTANO GIGANTE": "TOTANI (orjaški pacifiški lignji)",
    "TOTANO": "TOTANI",
    "TRIGLIA": "TRLJA (Bradač)",
    "TROTA": "POSTRV",
    "GAMBERO ROSSO": "KOZICE, rdeče",
    "GAMBERO VIOLA": "KOZICE, Vijolične",
    "GAMBERO ROSA": "KOZICE (rdeče-dolgoostne)",
    "GAMBERETTO BOREALE": "KOZICE (severne)",
    "VONGOLE VERACI": "KOČICE (prave, veraci)",
    "VONGOLA O LUPINO": "VENERICE (navadne)",
    "COZZE": "KLAPAVICE",
    "SARDA": "SARDELE",
}


_ALEMAR_VEL_RE = r'(?<![\d/])(\d{2,5})/(\d{2,5})(?![\d/])'

_ALEMAR_DRZAVE = {
    "CROAZIA": "Hrvaška", "GRECIA": "Grčija", "SPAGNA": "Španija", "NORVEGIA": "Norveška",
    "SCOZIA": "Škotska", "SICILIA": "Sicilija", "ITALIA": "Italija", "OLANDA": "Nizozemska",
    "CANADA": "Kanada", "FRANCIA": "Francija", "IRLANDA": "Irska", "DANIMARCA": "Danska",
    "MAROCCO": "Maroko", "TUNISIA": "Tunizija", "TURCHIA": "Turčija", "SENEGAL": "Senegal",
    "ARGENTINA": "Argentina", "CILE": "Čile", "PERU": "Peru", "INDIA": "Indija",
    "ADRIATICO": "Jadran", "ALASKA": "Aljaska", "USA": "ZDA", "ESTERO": "tuji izvor",
}


def _norm_naziv(naziv: str) -> str:
    """Enoten zapis naziva za iskanje v _ALEMAR_PREVODI."""
    return " ".join((naziv or "").upper().split())


def _alemar_predloge() -> dict:
    """Naziv brez velikosti → (stara velikost, prevod). Za nove velikosti znanih artiklov."""
    import re
    if not hasattr(_alemar_predloge, "_cache"):
        predloge: dict = {}
        for kljuc, prevod in _ALEMAR_PREVODI.items():
            vel = re.findall(_ALEMAR_VEL_RE, kljuc)
            if len(vel) != 1:
                continue
            a, b = vel[0]
            for zapis in (f"{a}-{b}g", f"{a}/{b}"):
                if prevod.count(zapis) == 1:
                    predloge.setdefault(re.sub(_ALEMAR_VEL_RE, "#", kljuc), (zapis, prevod))
                    break
        _alemar_predloge._cache = predloge
    return _alemar_predloge._cache


def _prevedi_alemar(naziv: str, samo_tocno: bool = False) -> str:
    """Prevod Alemar naziva: 1. točen, 2. isti artikel v drugi velikosti, 3. osnova + velikost + država.
    Vrne "" če prevoda ni."""
    import re
    kljuc = _norm_naziv(naziv)
    if kljuc in _ALEMAR_PREVODI:
        return _ALEMAR_PREVODI[kljuc]
    if samo_tocno:
        return ""
    vel = re.findall(_ALEMAR_VEL_RE, kljuc)
    if len(vel) == 1:
        zadetek = _alemar_predloge().get(re.sub(_ALEMAR_VEL_RE, "#", kljuc))
        if zadetek:
            zapis, prevod = zadetek
            a, b = vel[0]
            return prevod.replace(zapis, f"{a}-{b}g" if zapis.endswith("g") else f"{a}/{b}")
    osnova = ""
    for k in _ALEMAR_OSNOVE:
        if len(k) > len(osnova) and re.match(re.escape(k) + r"(?!\w)", kljuc):
            osnova = k
    if not osnova:
        return ""
    deli = [_ALEMAR_OSNOVE[osnova]]
    ostanek = kljuc[len(osnova):]
    deli += [f"{a}-{b}g" if int(b) >= 200 else f"{a}/{b}" for a, b in re.findall(_ALEMAR_VEL_RE, ostanek)]
    deli += [f"{v}g+" for v in re.findall(r"(?<![\d/])(\d{3,5})\+", ostanek)]
    if re.search(r"\bDECONGELAT", ostanek):
        deli.append("odtaljeno")
    elif re.search(r"\b(CONGELAT|SURGELAT)", ostanek):
        deli.append("zamrznjeno")
    for it, slo in _ALEMAR_DRZAVE.items():
        if re.search(rf"\b{it}\b", ostanek) and slo not in deli[0]:
            deli.append(slo)
            break
    return ", ".join(deli)


def _prevedi_naziv(naziv: str) -> str:
    """Zadnja možnost: osnovni naziv kjerkoli v opisu + številke. Brez zadetka vrne izvirnik."""
    import re
    naziv_up = _norm_naziv(naziv)
    osnova = ""
    for kljuc in _ALEMAR_OSNOVE:
        if len(kljuc) > len(osnova) and kljuc in naziv_up:
            osnova = kljuc
    if not osnova:
        return naziv
    stevke = re.findall(r'\d+[/+]?\d*', naziv)
    return f"{_ALEMAR_OSNOVE[osnova]} {'/'.join(stevke)}".strip()


def _dolocii_sklop_iz_naziva(naziv: str, latinski: str) -> str:
    """Določi sklop na podlagi latinskega/originalnega naziva."""
    lat = latinski.lower()
    naz = naziv.upper()

    # Gojene ribe po latinskem imenu
    gojeni_latinski = {
        "dicentrarchus labrax", "sparus aurata", "salmo salar",
        "oncorhynchus mykiss", "mytilus galloprovincialis",
        "sander lucioperca", "silurus glanis", "cyprinus carpio",
        "acipenser", "scophthalmus maximus",
    }
    if any(g in lat for g in gojeni_latinski):
        # Lokalna riba — Slovenija/Hrvaška postrv
        if ("HR" in naz or "SLOVENIJA" in naz) and "ONCORHYNCHUS" in lat:
            return "Lokalna riba"
        return "Gojeno"

    # Gojene ribe po nazivu (Alemar nima latinskega — prepoznaj po imenu)
    gojeni_nazivi = {
        "BRANZINO", "BRANCIN", "ORATA", "SALMONE", "LOSOS",
        "TROTA SALMONATA", "TROTA NORMALE", "LOSOSOVA POSTRV", "NAVADNA POSTRV",
        "OMBRINA BOCCADORO", "SENČAR ZLATA", "SOGLIOLA ALLEVATA", "GOJENA MORSKA",
        "ROMBO ALLEVATO", "BRANZINO CROAZIA", "BRANZINO GRECIA", "BRANZINO SPAGNA",
        "ORATA CROAZIA", "ORATA GRECIA", "SALMONE SCOZIA", "SALMONE NORVEGIA",
        "LOSOS 4", "LOSOS 5", "ŠKOTSKI LOSOS",
    }
    if any(g in naz for g in gojeni_nazivi):
        # Lokalna riba — Slovenija/Hrvaška postrv
        if ("HR" in naz or "SLOVENIJA" in naz) and any(w in naz for w in ["POSTRV","TROTA","PASTRVA"]):
            return "Lokalna riba"
        return "Gojeno"

    # Lokalna riba — slovensko poreklo
    if any(w in naz for w in ["SLOVENIJA", "RIBOGOJNICA", "LIBO"]):
        return "Lokalna riba"

    # Divjaki — vse ostalo
    return "Divjaki"


# Slovar IT naziv → latinski naziv za Alemar
_ALEMAR_LATINSKI = {
    "BRANZINO": "Dicentrarchus labrax",
    "ORATA": "Sparus aurata",
    "SALMONE": "Salmo salar",
    "TROTA": "Oncorhynchus mykiss",
    "ANGUILLA": "Anguilla anguilla",
    "DENTICE": "Dentex dentex",
    "DENTICE GIBBOSO": "Dentex gibbosus",
    "ROMBO CHIODATO": "Scophthalmus maximus",
    "SOGLIOLA": "Solea solea",
    "MERLUZZO": "Merluccius merluccius",
    "POLPO": "Octopus vulgaris",
    "SEPPIA": "Sepia officinalis",
    "TOTANO": "Illex illecebrosus",
    "CALAMARO": "Loligo vulgaris",
    "ASTICE EUROPEO": "Homarus gammarus",
    "ASTICE AMERICANO": "Homarus americanus",
    "RANA PESCATRICE": "Lophius piscatorius",
    "CODA DI ROSPO": "Lophius piscatorius",
    "RICCIOLA": "Seriola dumerili",
    "CERNIA": "Epinephelus marginatus",
    "CERNIA GIALLA": "Epinephelus costae",
    "PAGELLO": "Pagellus erythrinus",
    "PAGRO": "Pagrus pagrus",
    "PESCE SPADA": "Xiphias gladius",
    "SGOMBRO": "Scomber scombrus",
    "OMBRINA": "Argyrosomus regius",
    "CAPPASANTA": "Pecten maximus",
    "GRANCEOLA": "Maja squinado",
    "TONNO": "Thunnus albacares",
    "PESCE SAN PIETRO": "Zeus faber",
    "MOSCARDINO": "Eledone moschata",
    "GRANCIPORRO": "Cancer pagurus",
    "TRIGLIA": "Mullus surmuletus",
    # Natančnejši ključi — daljši ključ ima prednost pred splošnim
    "GIGANTE DEL PACIFICO": "Dosidicus gigas",
    "TOTANO GIG.DEL PACIF.": "Dosidicus gigas",
    "MERLUZZO D'ALASKA": "Gadus chalcogrammus",
    "MERLUZZO NORDICO": "Gadus morhua",
    "MERLUZZO EGLEFINO": "Melanogrammus aeglefinus",
    "MERLUZZO ATL 60/120 CT7KG ARGENTINA": "Merluccius hubbsi",
    "TONNO OBESO": "Thunnus obesus",
    "TONNO ROSSO": "Thunnus thynnus",
    "OMBRINA OCELLATA": "Sciaenops ocellatus",
    "PAGRO MAGGIORE": "Pagrus major",
    "PAGRO INDOPACIFICO": "Pagrus auratus",
    "RICCIOLA OCEANICA": "Seriola lalandi",
    "RICCIOLA HIRAMASA": "Seriola lalandi",
    "RICCIOLA 200/350 IQF CONGELATO KINGFISH": "Seriola lalandi",
    "CALAMARO PATAGONI": "Doryteuthis gahi",
    "CAPPASANTA DEL PACIFICO": "Argopecten purpuratus",
    "CAPPASANTA GIAPPONE": "Mizuhopecten yessoensis",
    "CAPPASANTA OCEANICA": "Placopecten magellanicus",
    "SALMONE ROSSO": "Oncorhynchus nerka",
    "SALMONE SELVAGGIO": "Oncorhynchus spp.",
    "SALMONE SELVAGGIO KETA": "Oncorhynchus keta",
    "SALMONE 1500/2000 TRIM C S.COHO": "Oncorhynchus kisutch",
    "TRIGLIA 20/40 IQF CT6X1KG SENEGAL": "Pseudupeneus prayensis",
}

def _dolocii_latinski(naziv: str) -> str:
    """Poišče latinski naziv iz Alemar slovarja."""
    naziv_up = naziv.upper()
    best_key, best_val = "", ""
    for kljuc, lat in _ALEMAR_LATINSKI.items():
        if kljuc in naziv_up and len(kljuc) > len(best_key):
            best_key, best_val = kljuc, lat
    return best_val


def _parse_alemar_pdf(pdf_bytes: bytes) -> tuple:
    """Prebere Alemar PDF cenik z pdfplumber — brez AI."""
    try:
        import pdfplumber, io
        artikli = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            dobavitelj = "ALEMAR"
            datum = ""
            for page in pdf.pages:
                if not datum:
                    tekst = page.extract_text() or ""
                    import re
                    m = re.search(r'(\d{2}/\d{2}/\d{4})', tekst)
                    if m:
                        try:
                            datum = datetime.strptime(m.group(1), "%d/%m/%Y").strftime("%Y-%m-%d")
                        except:
                            pass
                tables = page.extract_tables()
                for table in tables:
                    for row in table:
                        if not row or not row[0] or row[0] == 'Articolo':
                            continue
                        # Prvi artikel na strani je lahko zlepljen z glavo tabele
                        if row[0].startswith('Articolo\n'):
                            opis = (row[1] or "").split('\n')
                            if len(opis) > 1 and opis[1].startswith('Linea:'):
                                opis = opis[2:]
                            else:
                                opis = opis[1:]
                            row = [(c or "").split('\n')[-1] for c in row]
                            row[1] = "\n".join(opis)
                        naziv = (row[1] or "").replace('\n', ' ').strip()
                        # Naslov naslednje skupine, zlepljen na konec naziva
                        naziv = naziv.split(' Linea: ')[0].strip()
                        if not naziv:
                            continue
                        enota = {"KG": "kg", "PZ": "kos", "NR": "kos", "CF": "pak."}.get((row[2] or "").strip().upper(), "kg")
                        try:
                            conf, pezzi, neto = (float((row[i] or "0").replace(",", ".")) for i in (3, 4, 5))
                            karton = round(conf * (neto if enota == "kg" else pezzi), 3)
                        except ValueError:
                            karton = 0
                        prezzo       = (row[6] or "").strip()
                        prezzo_collo = (row[7] or "").strip() if len(row) > 7 else ""
                        peso         = (row[5] or "1").strip()
                        cena = 0.0
                        if prezzo:
                            try:
                                cena = float(prezzo.replace(',', '.'))
                            except:
                                pass
                        elif prezzo_collo and peso:
                            try:
                                cena = round(float(prezzo_collo.replace(',','.')) /
                                             float(peso.replace(',','.')), 2)
                            except:
                                pass
                        if cena <= 0:
                            continue
                        poreklo = ""
                        for p_kw, p_iso in [("CROAZIA","HR"),("GRECIA","GR"),("SPAGNA","ES"),
                                             ("NORVEGIA","NO"),("SCOZIA","GB"),("SICILIA","IT"),
                                             ("ITALIA","IT"),("OLANDA","NL"),("CANADA","CA")]:
                            if p_kw in naziv.upper():
                                poreklo = p_iso
                                break
                        latinski  = _dolocii_latinski(naziv)
                        sklop     = _dolocii_sklop_iz_naziva(naziv, latinski)
                        naziv_slo = _prevedi_alemar(naziv) or _prevedi_naziv(naziv)
                        artikli.append({
                            "sifra":          row[0].strip(),
                            "naziv":          naziv,
                            "naziv_slo":      naziv_slo,
                            "latinski_naziv": latinski,
                            "cena":           cena,
                            "enota":          enota,
                            "karton":         karton if karton > 1 else 0,
                            "poreklo":        poreklo,
                            "sklop":          sklop,
                            "podsklop":       _dolocii_podsklop({"naziv": naziv, "naziv_slo": naziv_slo}),
                        })
        return {
            "dobavitelj": dobavitelj,
            "datum":      datum,
            "valuta":     "EUR",
            "artikli":    artikli,
        }, None
    except Exception as e:
        return {}, f"PDF napaka: {str(e)}"


def _parse_cenik(file_bytes: bytes, fname: str, ftype: str) -> tuple:
    """Prebere cenik — podprt je samo Alemar PDF (prepoznan po vsebini, ne po imenu datoteke)."""
    ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
    if ext != "pdf" and "pdf" not in (ftype or "").lower():
        return {}, "Podprt je samo Alemar cenik v PDF."
    try:
        import pdfplumber, io
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            tekst = (pdf.pages[0].extract_text() or "").upper()
    except Exception as e:
        return {}, f"PDF napaka: {e}"
    if "ALEMAR" not in tekst:
        return {}, "To ni Alemar cenik."
    return _parse_alemar_pdf(file_bytes)

# ─── Kronološki filter ────────────────────────────────────────────────────────

def _najnovejsi_ceniki(ceniki_dob: list) -> list:
    """Vrne najnovejši Alemar cenik (seznam z enim elementom ali prazen)."""
    alemar = [c for c in ceniki_dob if DOBAVITELJ in (c.get("dobavitelj", "") or "").upper()]
    if not alemar:
        return []
    return [max(alemar, key=lambda c: (c.get("datum") or c.get("uvozeno", ""), c.get("uvozeno", "")))]


def _prejsnji(teden: dict, tedni: list) -> list:
    """Starejši zapisi, najnovejši najprej."""
    return sorted([t for t in tedni if t is not teden and t.get("datum_od", "") <= teden.get("datum_od", "")],
                  key=lambda t: t.get("datum_od", ""), reverse=True)


def _veljavni_cenik(teden: dict, tedni: list):
    """Najnovejši Alemar cenik dneva; če ga ta dan ni, zadnji prejšnji. None če ga ni."""
    for t in [teden] + _prejsnji(teden, tedni):
        c = _najnovejsi_ceniki(t.get("ceniki_dob", []))
        if c:
            return c[0]
    return None


def _marze(teden: dict, tedni: list) -> dict:
    """Marže po nazivu iz obstoječega HoReCa cenika tega dne, sicer iz zadnjega prejšnjega."""
    for t in [teden] + _prejsnji(teden, tedni):
        if _prestej_artiklov(t).get("HoReCa", 0) == 0:
            continue
        marze: dict = {}
        for sklop_data in t["nasi_ceniki"]["HoReCa"].values():
            for arts in (sklop_data.values() if isinstance(sklop_data, dict) else [sklop_data]):
                for a in arts:
                    if float(a.get("marza_pct") or 0) > 0:
                        marze[_norm_naziv(a.get("naziv", ""))] = float(a["marza_pct"])
        return marze
    return {}


def _sestavi_nas_cenik(teden: dict, tedni: list) -> dict:
    """Prevzame VSE artikle s ceno iz najnovejšega Alemar cenika — brez združevanja. Marže se prenesejo."""
    marze     = _marze(teden, tedni)
    nas_cenik = _prazen_nas_cenik()
    for cenik in _najnovejsi_ceniki(teden.get("ceniki_dob", [])):
        for art in cenik.get("artikli", []):
            cena  = float(art.get("cena", 0) or 0)
            naziv = (art.get("naziv", "") or "").strip()
            if cena <= 0 or not naziv:
                continue
            sklop    = art.get("sklop", "Divjaki")
            podsklop = _dolocii_podsklop(art)
            if sklop not in SKLOPI:
                sklop = "Divjaki"
            m = marze.get(_norm_naziv(naziv), 0.0)
            nas_cenik[sklop][podsklop].append({
                "sifra": art.get("sifra", ""),
                "naziv": naziv, "naziv_slo": (art.get("naziv_slo", "") or "").strip() or naziv,
                "latinski_naziv": art.get("latinski_naziv", ""),
                "cena": cena, "enota": art.get("enota", "kg"),
                "poreklo": art.get("poreklo", ""),
                "sklop": sklop, "podsklop": podsklop,
                "cena_prodajna": round(cena * (1 + m / 100), 2) if m else 0.0,
                "marza_pct": m, "dobavitelj": cenik.get("dobavitelj", ""),
            })
    return nas_cenik

# ─── Analiza cen ─────────────────────────────────────────────────────────────

def _zberi_zgodovino_cen(tedni: list, trenutni_idx: int, n_tednov: int = 4) -> dict:
    pretekli_idx  = list(range(max(0, trenutni_idx - n_tednov), trenutni_idx))
    pretekle_cene: dict = {}
    for t_idx in pretekli_idx:
        for cenik in tedni[t_idx].get("ceniki_dob", []):
            for art in cenik.get("artikli", []):
                lat  = (art.get("latinski_naziv") or art.get("naziv","")).lower().strip()
                cena = float(art.get("cena", 0) or 0)
                if not lat or cena <= 0:
                    continue
                if lat not in pretekle_cene:
                    pretekle_cene[lat] = {}
                if t_idx not in pretekle_cene[lat] or cena < pretekle_cene[lat][t_idx]:
                    pretekle_cene[lat][t_idx] = cena
    trenutne: dict = {}
    for cenik in tedni[trenutni_idx].get("ceniki_dob", []):
        for art in cenik.get("artikli", []):
            lat  = (art.get("latinski_naziv") or art.get("naziv","")).lower().strip()
            cena = float(art.get("cena", 0) or 0)
            if not lat or cena <= 0:
                continue
            if lat not in trenutne or cena < trenutne[lat]["cena"]:
                trenutne[lat] = {
                    "cena": cena, "naziv": art.get("naziv_slo") or art.get("naziv", lat.title()),
                    "dobavitelj": cenik.get("dobavitelj",""),
                    "sklop": art.get("sklop","Divjaki"),
                    "podsklop": art.get("podsklop","Cele ribe"),
                    "poreklo": art.get("poreklo",""),
                    "enota": art.get("enota") or "kg",
                }
    rezultat = {}
    for lat, curr in trenutne.items():
        hist = [pretekle_cene.get(lat,{}).get(t_idx, None) for t_idx in pretekli_idx]
        rezultat[lat] = {**curr, "hist": hist}
    return rezultat


def _izracunaj_trend(cena: float, hist: list) -> dict:
    cena_1t = next((c for c in reversed(hist) if c is not None), None)
    znane   = [c for c in hist if c is not None]
    avg_4t  = round(sum(znane)/len(znane), 4) if znane else None
    return {
        "trend_1t":  round((cena/cena_1t  - 1)*100, 1) if cena_1t  and cena_1t  > 0 else None,
        "trend_avg": round((cena/avg_4t   - 1)*100, 1) if avg_4t   and avg_4t   > 0 else None,
        "avg_4t": avg_4t, "cena_1t": cena_1t,
    }


def _trend_ikona(pct) -> str:
    if pct is None: return "—"
    if pct <= -10:  return f"🟢🟢 {pct:+.1f}%"
    if pct <    0:  return f"🟢 {pct:+.1f}%"
    if pct ==   0:  return f"⬜ {pct:+.1f}%"
    if pct <=   5:  return f"🔴 {pct:+.1f}%"
    return f"🔴🔴 {pct:+.1f}%"


def _render_analiza(tedni: list, trenutni_idx: int, teden_id: str):
    N = 4
    if len(tedni) < 2:
        st.info("Za analizo cen potrebuješ vsaj 2 cenika.")
        return
    zgodovina = _zberi_zgodovino_cen(tedni, trenutni_idx, N)
    if not zgodovina:
        st.info("V trenutnem tednu ni cenikov za analizo.")
        return
    pretekli_idx = list(range(max(0, trenutni_idx - N), trenutni_idx))
    hist_labeli  = ["—"] * (N - len(pretekli_idx)) + [_fmt_datum(tedni[i].get("datum_od","")) for i in pretekli_idx]

    col_f1, col_f2, col_f3 = st.columns([2, 2, 3])
    with col_f1:
        prag_push = st.number_input("Push lista prag %", value=-5.0, max_value=0.0, step=0.5,
                                     format="%.1f", key=f"prag_{teden_id}")
    with col_f2:
        filter_sklop = st.selectbox("Sklop", ["Vsi"] + SKLOPI, key=f"fsk_{teden_id}")
    with col_f3:
        pokazi_samo_spr = st.checkbox("Samo artikli s spremembo", value=False, key=f"samo_spr_{teden_id}")
    st.divider()

    def _sort_key(item):
        lat, d = item
        tr = _izracunaj_trend(d["cena"], d["hist"])
        return (SKLOPI.index(d["sklop"]) if d["sklop"] in SKLOPI else 99,
                tr["trend_avg"] if tr["trend_avg"] is not None else 999)

    sorted_items = sorted(zgodovina.items(), key=_sort_key)
    tab_hist, tab_push = st.tabs(["📈 Gibanje cen", "📣 Push lista"])

    with tab_hist:
        col_w = [2.5, 1.5, 1.2] + [1.0]*N + [1.2, 1.2, 1.2]
        cols_h = st.columns(col_w)
        for i, h in enumerate(["Artikel","Dobavitelj","Sklop"] + hist_labeli + ["Trenutna €","Trend (1t)","Trend (avg 4t)"]):
            cols_h[i].markdown(f"**{h}**")
        st.markdown("---")
        for lat, d in sorted_items:
            if filter_sklop != "Vsi" and d["sklop"] != filter_sklop:
                continue
            tr = _izracunaj_trend(d["cena"], d["hist"])
            if pokazi_samo_spr and tr["trend_1t"] is None and tr["trend_avg"] is None:
                continue
            cols_r = st.columns(col_w)
            cols_r[0].markdown(f"**{d['naziv']}**")
            cols_r[1].caption(d["dobavitelj"])
            cols_r[2].caption(f"{d['sklop']} / {d.get('podsklop','')}")
            hist_full = ([None]*(N - len(d["hist"]))) + d["hist"]
            for i, hc in enumerate(hist_full):
                cols_r[3+i].caption(f"{hc:.2f}" if hc is not None else "—")
            cols_r[3+N].markdown(f"**{d['cena']:.2f} €**")
            cols_r[3+N+1].caption(_trend_ikona(tr["trend_1t"]))
            cols_r[3+N+2].caption(_trend_ikona(tr["trend_avg"]))
        st.divider()
        st.caption("🟢🟢 padec >10%  ·  🟢 padec  ·  🔴 rast  ·  🔴🔴 rast >5%")

    with tab_push:
        teden_cur = next((t for t in tedni if t["id"] == teden_id), {})
        push_artikli = []
        for lat, d in sorted_items:
            if filter_sklop != "Vsi" and d["sklop"] != filter_sklop:
                continue
            tr = _izracunaj_trend(d["cena"], d["hist"])
            if tr["trend_avg"] is not None and tr["trend_avg"] <= prag_push:
                push_artikli.append((d, tr))
        if not push_artikli:
            st.info(f"Ni artiklov z avg trendom ≤ {prag_push:.0f}%.")
        else:
            ph = st.columns([3, 1.5, 1.2, 1.2, 1.5, 1.5])
            for col, h in zip(ph, ["Artikel","Dobavitelj","Trenutna €","Povp. 4t €","Trend (avg)","Trend (1t)"]):
                col.markdown(f"**{h}**")
            st.markdown("---")
            for d, tr in push_artikli:
                pc = st.columns([3, 1.5, 1.2, 1.2, 1.5, 1.5])
                pc[0].markdown(f"**{d['naziv']}**  \n*{d.get('sklop','')}*")
                pc[1].caption(d["dobavitelj"])
                pc[2].markdown(f"**{d['cena']:.2f} €**")
                pc[3].caption(f"{tr['avg_4t']:.2f} €" if tr["avg_4t"] else "—")
                pc[4].markdown(_trend_ikona(tr["trend_avg"]))
                pc[5].caption(_trend_ikona(tr["trend_1t"]))
            st.divider()
            lines = [
                f"🐟 TEDNA AKCIJA — POCENI RIBE ({_oznaka_dneva(teden_cur)})", "",
            ]
            for d, tr in push_artikli:
                lines.append(f"✅ {d['naziv']}  {d['cena']:.2f} €/{d.get('enota','kg')}  ({_trend_ikona(tr['trend_avg'])} vs povp. {tr['avg_4t']:.2f} €)  — {d['dobavitelj']}")
            lines += ["", "Zaloge omejene. Za naročila nas kontaktirajte."]
            st.text_area("Besedilo za WhatsApp / email", value="\n".join(lines), height=200, key=f"push_txt_{teden_id}")

# ─── Naročila strank ──────────────────────────────────────────────────────────
# Naročila so v svoji datoteki in se berejo/pišejo ob vsaki spremembi, zato jih
# lahko hkrati vnaša več ljudi, Alemar pa vidi stanje sproti.

_NAROCILA_ZAKLEP = threading.RLock()
_ENOTA_IT = {"kg": "kg", "kos": "pz", "pak.": "conf."}


def _danes() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Ljubljana")).strftime("%Y-%m-%d")
    except Exception:
        return date.today().strftime("%Y-%m-%d")


def _zdaj() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Ljubljana")).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M")


def _beri_json(pot: str, privzeto):
    """Manjkajoča datoteka = privzeto. Pokvarjena datoteka sproži napako, da je ne povozimo s prazno."""
    if not os.path.exists(pot):
        return privzeto
    with open(pot, "r", encoding="utf-8") as f:
        return json.load(f)


def _pisi_json(pot: str, podatki):
    with open(pot + ".tmp", "w", encoding="utf-8") as f:
        json.dump(podatki, f, ensure_ascii=False, indent=2)
    os.replace(pot + ".tmp", pot)


def _load_stranke() -> list:
    return sorted(_beri_json(STRANKE_FILE, []), key=lambda s: s["naziv"].lower())


def _save_stranke(stranke: list) -> list:
    """Shrani bazo strank brez praznih in podvojenih nazivov."""
    videni, cisti = set(), []
    for s in stranke:
        zapis = {}
        for p in ("naziv", "kraj", "telefon", "opomba"):
            v = s.get(p)
            zapis[p] = "" if v is None or v != v else " ".join(str(v).split())
        if zapis["naziv"] and zapis["naziv"].lower() not in videni:
            videni.add(zapis["naziv"].lower())
            cisti.append(zapis)
    with _NAROCILA_ZAKLEP:
        _pisi_json(STRANKE_FILE, cisti)
    return cisti


def _kljuc_dneva(teden: dict) -> str:
    """Dan = datum; stari tedenski zapisi obdržijo svoj ID."""
    return teden["datum_od"] if teden.get("datum_od") == teden.get("datum_do") else teden["id"]


def _narocilo_dneva(kljuc: str) -> dict:
    n = _beri_json(NAROCILA_FILE, {}).get(kljuc, {})
    return {"status": "odprto", "verzija": 0, "potrjeno_ob": "", "spremenjeno": "", "vrstice": [], **n}


def _spremeni_narocilo(kljuc: str, sprememba) -> tuple:
    """Pod zaklepom prebere, spremeni in shrani naročilo dneva. sprememba(n) → (uspeh, sporočilo)."""
    with _NAROCILA_ZAKLEP:
        vsa = _beri_json(NAROCILA_FILE, {})
        n = {"status": "odprto", "verzija": 0, "potrjeno_ob": "", "spremenjeno": "", "vrstice": [], **vsa.get(kljuc, {})}
        ok, sporocilo = sprememba(n)
        if ok:
            n["spremenjeno"] = _zdaj()
            vsa[kljuc] = n
            _pisi_json(NAROCILA_FILE, vsa)
        return ok, sporocilo


def _art_id(art: dict) -> str:
    return str(art.get("sifra") or art.get("naziv", ""))


def _fmt_kol(k) -> str:
    return f"{float(k or 0):.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _dodaj_vrstico(kljuc: str, stranka: str, art: dict, kolicina: float, opomba: str = "") -> tuple:
    """Doda artikel stranki. Če ga stranka že ima, količino prišteje."""
    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je zaključen. Za spremembe ga najprej ponovno odpri."
        if not stranka or not art or not kolicina or float(kolicina) <= 0:
            return False, "Izberi stranko, artikel in vpiši količino."
        enota = art.get("enota", "kg")
        for v in n["vrstice"]:
            if v["stranka"] == stranka and v["art_id"] == _art_id(art):
                v["kolicina"] = round(float(v["kolicina"]) + float(kolicina), 3)
                if opomba:
                    v["opomba"] = "; ".join(x for x in (v.get("opomba", ""), opomba) if x)
                return True, f"{stranka}: {v['naziv_slo']} — skupaj zdaj {_fmt_kol(v['kolicina'])} {enota}"
        n["vrstice"].append({
            "id": str(uuid.uuid4())[:8], "stranka": stranka, "art_id": _art_id(art),
            "sifra": art.get("sifra", ""), "naziv": art.get("naziv", ""),
            "naziv_slo": art.get("naziv_slo") or art.get("naziv", ""),
            "enota": enota, "karton": float(art.get("karton") or 0),
            "cena": float(art.get("cena") or 0),
            "kolicina": round(float(kolicina), 3), "opomba": opomba or "", "cas": _zdaj(),
        })
        return True, f"{stranka}: {art.get('naziv_slo') or art.get('naziv','')} — {_fmt_kol(kolicina)} {enota}"
    return _spremeni_narocilo(kljuc, sprememba)


def _popravi_vrstice(kljuc: str, spremembe: dict) -> tuple:
    """spremembe = {id vrstice: {"kolicina":…, "stranka":…, "opomba":…, "brisi": True}}"""
    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je zaključen."
        nove = []
        for v in n["vrstice"]:
            s = spremembe.get(v["id"], {})
            if s.get("brisi"):
                continue
            if "kolicina" in s:
                kol = float(s["kolicina"] or 0)
                if kol <= 0:
                    continue
                v["kolicina"] = round(kol, 3)
            if s.get("stranka"):
                v["stranka"] = s["stranka"]
            if "opomba" in s:
                v["opomba"] = s["opomba"] or ""
            # Po zamenjavi stranke združi z njeno obstoječo vrstico
            ista = next((x for x in nove if x["stranka"] == v["stranka"] and x["art_id"] == v["art_id"]), None)
            if ista:
                ista["kolicina"] = round(ista["kolicina"] + v["kolicina"], 3)
                ista["opomba"] = "; ".join(x for x in (ista.get("opomba", ""), v.get("opomba", "")) if x)
            else:
                nove.append(v)
        n["vrstice"] = nove
        return True, "Popravljeno."
    return _spremeni_narocilo(kljuc, sprememba)


def _zakljuci_dan(kljuc: str) -> tuple:
    prvic = []

    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je že zaključen."
        if not n["vrstice"]:
            return False, "Ni naročil."
        prvic.append(n["verzija"] == 0)
        n.update(status="potrjeno", verzija=n["verzija"] + 1, potrjeno_ob=_zdaj())
        return True, "Dan je zaključen, dokumenta za Alemar sta pripravljena."
    ok, sporocilo = _spremeni_narocilo(kljuc, sprememba)
    if ok and prvic[0]:
        _belezi_narocilo([{"dobavitelj": DOBAVITELJ, "naziv": a["naziv"]}
                          for a in _po_artiklih(_narocilo_dneva(kljuc)["vrstice"])])
    return ok, sporocilo


def _odpri_dan(kljuc: str) -> tuple:
    def sprememba(n):
        n["status"] = "odprto"
        return True, "Dan je ponovno odprt."
    return _spremeni_narocilo(kljuc, sprememba)


def _po_artiklih(vrstice: list) -> list:
    """Skupne količine po artiklih, s seznamom strank."""
    skupaj: dict = {}
    for v in vrstice:
        a = skupaj.setdefault(v["art_id"], {**v, "kolicina": 0.0, "stranke": []})
        a["kolicina"] = round(a["kolicina"] + float(v["kolicina"]), 3)
        a["stranke"].append((v["stranka"], v["kolicina"]))
    return sorted(skupaj.values(), key=lambda a: a["naziv_slo"].lower())


def _po_strankah(vrstice: list) -> dict:
    stranke: dict = {}
    for v in sorted(vrstice, key=lambda v: (v["stranka"].lower(), v["naziv_slo"].lower())):
        stranke.setdefault(v["stranka"], []).append(v)
    return stranke


def _do_kartona(a: dict) -> float:
    """Koliko še manjka do polnega kartona (0 = poln ali velikost ni znana)."""
    k = float(a.get("karton") or 0)
    if k <= 0:
        return 0.0
    ost = round(a["kolicina"] % k, 3)
    return 0.0 if ost in (0, k) else round(k - ost, 3)


def _xlsx_alemar(kljuc: str, narocilo: dict, po_strankah: bool) -> bytes:
    """Dokument za Alemar v italijanščini: po strankah ali skupno po artiklih."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    wb = Workbook()
    ws = wb.active
    ws.title = "Per cliente" if po_strankah else "Totale articoli"
    krepko, siva = Font(bold=True), PatternFill("solid", fgColor="EEEEEE")
    crta = Border(bottom=Side(style="thin", color="DDDDDD"))
    try:
        dan = datetime.strptime(kljuc, "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        dan = kljuc
    ws["A1"] = "OLTRE CON d.o.o. — " + ("Ordine per cliente" if po_strankah else "Ordine totale per articolo")
    ws["A1"].font = Font(bold=True, size=14)
    ob = narocilo.get("potrjeno_ob", "")
    try:
        ob = datetime.strptime(ob, "%Y-%m-%d %H:%M").strftime("%d/%m/%Y %H:%M")
    except ValueError:
        pass
    ws["A2"] = f"Data ordine: {dan}   ·   Confermato: {ob}   ·   Versione: {narocilo.get('verzija', 1)}"

    def besedilo(celica, v):
        # Vnos strank ne sme postati formula
        celica.value = v
        if isinstance(v, str):
            celica.data_type = "s"

    def vrstica(r, vrednosti, font=None, fill=None):
        for c, v in enumerate(vrednosti, 1):
            cell = ws.cell(r, c)
            besedilo(cell, v)
            cell.border = crta
            cell.alignment = Alignment(wrap_text=(c == 2 or c == 5), vertical="top")
            if font: cell.font = font
            if fill: cell.fill = fill
            if c == 3 and isinstance(v, (int, float)): cell.number_format = "0.##" if v % 1 else "0"
    r = 4
    if po_strankah:
        for stranka, vrste in _po_strankah(narocilo["vrstice"]).items():
            besedilo(ws.cell(r, 1), stranka)
            ws.cell(r, 1).font = Font(bold=True, size=12)
            vrstica(r + 1, ["Codice", "Descrizione", "Q.tà", "UM", "Note"], krepko, siva)
            r += 2
            for v in vrste:
                vrstica(r, [v["sifra"], v["naziv"], v["kolicina"], _ENOTA_IT.get(v["enota"], v["enota"]), v.get("opomba", "")])
                r += 1
            r += 1
        sirine = [10, 62, 10, 8, 30]
    else:
        vrstica(r, ["Codice", "Descrizione", "Q.tà totale", "UM", "N. clienti"], krepko, siva)
        for a in _po_artiklih(narocilo["vrstice"]):
            r += 1
            vrstica(r, [a["sifra"], a["naziv"], a["kolicina"], _ENOTA_IT.get(a["enota"], a["enota"]), len(a["stranke"])])
        ws.freeze_panes = "A5"
        sirine = [10, 62, 12, 8, 11]
    for s, w in zip("ABCDE", sirine):
        ws.column_dimensions[s].width = w
    ws.page_setup.orientation = "portrait"
    ws.page_setup.paperSize = 9
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _tabela_artiklov(vrstice: list, italijansko: bool = False):
    import pandas as pd
    if italijansko:
        return pd.DataFrame([{
            "Codice": a["sifra"], "Descrizione": a["naziv"], "Q.tà": _fmt_kol(a["kolicina"]),
            "UM": _ENOTA_IT.get(a["enota"], a["enota"]),
            "Clienti": "  ·  ".join(f"{s}: {_fmt_kol(k)}" for s, k in a["stranke"]),
        } for a in _po_artiklih(vrstice)])
    return pd.DataFrame([{
        "Šifra": a["sifra"], "Artikel": a["naziv_slo"], "Skupaj": _fmt_kol(a["kolicina"]), "EM": a["enota"],
        "Karton": f"{_fmt_kol(a['karton'])} {a['enota']}" if a.get("karton") else "",
        "Do kartona": _fmt_kol(_do_kartona(a)) if _do_kartona(a) else "",
        "Stranke": "  ·  ".join(f"{s}: {_fmt_kol(k)}" for s, k in a["stranke"]),
    } for a in _po_artiklih(vrstice)])


def _render_narocilo(teden: dict, tedni: list):
    kljuc = _kljuc_dneva(teden)
    n     = _narocilo_dneva(kljuc)
    odprt = n["status"] == "odprto"
    cenik = _veljavni_cenik(teden, tedni)

    sporocilo = st.session_state.pop("nar_sporocilo", None)
    if sporocilo:
        (st.success if sporocilo[0] else st.error)(sporocilo[1])

    if odprt:
        if not cenik:
            st.info("Najprej naloži Alemar cenik.")
        else:
            _render_vnos(kljuc, cenik)
    else:
        st.success(f"✅ Dan je zaključen ({n['potrjeno_ob']}, verzija {n['verzija']}).")
        ime = kljuc.replace("-", "")
        d1, d2, d3 = st.columns(3)
        xl = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        d1.download_button("⬇️ Alemar — po strankah", _xlsx_alemar(kljuc, n, True), mime=xl, use_container_width=True,
                           file_name=f"Ordine_{ime}_v{n['verzija']}_per_cliente.xlsx", key=f"dl_str_{kljuc}")
        d2.download_button("⬇️ Alemar — skupno po artiklih", _xlsx_alemar(kljuc, n, False), mime=xl, use_container_width=True,
                           file_name=f"Ordine_{ime}_v{n['verzija']}_totale.xlsx", key=f"dl_art_{kljuc}")
        if d3.button("🔓 Ponovno odpri dan", key=f"odpri_{kljuc}", use_container_width=True):
            st.session_state["nar_sporocilo"] = _odpri_dan(kljuc)
            st.rerun()

    vrstice = n["vrstice"]
    if not vrstice:
        if odprt and cenik:
            st.caption("Za ta dan še ni naročil.")
        return

    st.markdown(f"**Stranke: {len(_po_strankah(vrstice))}  ·  Artikli: {len(_po_artiklih(vrstice))}  ·  Vrstice: {len(vrstice)}**")
    pogled = st.radio("Pogled", ["Skupaj po artiklih", "Po strankah"], horizontal=True,
                      key=f"nar_pogled_{kljuc}", label_visibility="collapsed")
    if pogled == "Skupaj po artiklih":
        st.dataframe(_tabela_artiklov(vrstice), hide_index=True, use_container_width=True, column_config={
            "Artikel": st.column_config.TextColumn(width="medium"),
            "Stranke": st.column_config.TextColumn(width="large"),
        })
    else:
        _render_vrstice(kljuc, vrstice, odprt)

    if odprt:
        st.divider()
        if st.button("✅ Zaključi dan in pripravi dokumenta za Alemar", type="primary",
                     use_container_width=True, key=f"zakljuci_{kljuc}"):
            st.session_state["nar_sporocilo"] = _zakljuci_dan(kljuc)
            st.rerun()


def _fokus(polje: str, zaporedna: int):
    """Kazalec postavi v polje, Tab preskoči križce za brisanje. Če brskalnik tega ne dovoli, se ne zgodi nič."""
    try:
        import streamlit.components.v1 as components
        components.html(f"""<script>/* {zaporedna} */
        const d = window.parent.document; let n = 0;
        const t = setInterval(() => {{
            const f = d.querySelector('[data-testid="stForm"]');
            if (f) f.querySelectorAll('button[aria-label="Clear value"], [aria-label="Clear value"]').forEach(b => b.tabIndex = -1);
            if (n === 2) {{ const e = d.querySelector('[data-testid="stForm"] input[aria-label="{polje}"]'); if (e) e.focus(); }}
            if (++n > 600) clearInterval(t);
        }}, 100);</script>""", height=0)
    except Exception:
        pass


def _render_vnos(kljuc: str, cenik: dict):
    artikli = sorted([a for a in cenik.get("artikli", []) if float(a.get("cena") or 0) > 0],
                     key=lambda a: (a.get("naziv_slo") or a.get("naziv", "")).lower())
    stranke = [s["naziv"] for s in _load_stranke()]

    g1, g2 = st.columns([5, 1.4])
    ostane = g1.radio("Po dodajanju ostane izbrano", ["Stranka", "Artikel"], horizontal=True, key="nar_ostane",
                      help="Stranka: ena stranka naroča več artiklov. Artikel: več strank naroča isti artikel.")
    with g2.popover("➕ Nova stranka", use_container_width=True):
        with st.form("nova_stranka", clear_on_submit=True):
            ns = st.text_input("Naziv stranke")
            nk = st.text_input("Kraj")
            if st.form_submit_button("Dodaj stranko") and ns.strip():
                _save_stranke(_load_stranke() + [{"naziv": ns, "kraj": nk}])
                st.rerun()
    if not stranke:
        st.info("Baza strank je prazna. Dodaj stranko tukaj ali jih uvozi v razdelku »Stranke«.")
        return

    nS, nA, nK = (st.session_state.get(k, 0) for k in ("nar_nS", "nar_nA", "nar_nK"))

    def oznaka(i):
        a = artikli[i]
        return (f"{a.get('naziv_slo') or a.get('naziv','')}  ·  {float(a['cena']):.2f} €/{a.get('enota','kg')}".replace(".", ",")
                + (f"  ·  {a['sifra']}" if a.get("sifra") else ""))

    with st.form(f"nar_vnos_{kljuc}", border=True):
        c = st.columns([2.2, 5, 1.2, 1.8, 1.1], vertical_alignment="bottom")
        stranka  = c[0].selectbox("Stranka", stranke, index=None, placeholder="tipkaj …", key=f"nar_str_{nS}")
        i_art    = c[1].selectbox("Artikel", range(len(artikli)), index=None, format_func=oznaka,
                                  placeholder="tipkaj naziv ali šifro …", key=f"nar_art_{cenik.get('id','')}_{nA}")
        kolicina = c[2].number_input("Količina", min_value=0.0, value=None, step=1.0, format="%g", key=f"nar_kol_{nK}")
        opomba   = c[3].text_input("Opomba", key=f"nar_op_{nK}")
        if c[4].form_submit_button("Dodaj", type="primary", use_container_width=True):
            ok, sporocilo = _dodaj_vrstico(kljuc, stranka, artikli[i_art] if i_art is not None else None, kolicina, opomba)
            st.session_state["nar_sporocilo"] = (ok, sporocilo)
            st.session_state["nar_fokus"] = "Artikel" if ostane == "Stranka" else "Stranka"
            if ok:
                st.session_state["nar_nK"] = nK + 1
                if ostane == "Stranka":
                    st.session_state["nar_nA"] = nA + 1
                else:
                    st.session_state["nar_nS"] = nS + 1
            st.rerun()
    _fokus(st.session_state.get("nar_fokus", "Stranka"), nK)


def _spremembe_iz_urejevalnika(vrstice: list, stanje: dict) -> dict:
    """Pretvori edited_rows iz st.data_editor v spremembe po ID vrstice."""
    polja = {"Stranka": "stranka", "Količina": "kolicina", "Opomba": "opomba", "🗑": "brisi"}
    return {vrstice[int(i)]["id"]: {polja[k]: v for k, v in sp.items() if k in polja}
            for i, sp in (stanje or {}).get("edited_rows", {}).items() if int(i) < len(vrstice)}


def _render_vrstice(kljuc: str, vrstice: list, odprt: bool):
    import pandas as pd
    urejene = [v for vs in _po_strankah(vrstice).values() for v in vs]
    df = pd.DataFrame([{
        "Stranka": v["stranka"], "Artikel": v["naziv_slo"], "Količina": float(v["kolicina"]),
        "EM": v["enota"], "Opomba": v.get("opomba", ""), "🗑": False,
    } for v in urejene])
    if not odprt:
        st.dataframe(df.drop(columns="🗑"), hide_index=True, use_container_width=True)
        return
    ver = st.session_state.get("nar_ur_ver", 0)
    # Podpis vsebine v ključu: če kdo drug vmes spremeni naročilo, popravek ne zadene napačne vrstice
    podpis = abs(hash(tuple((v["id"], v["kolicina"], v["stranka"]) for v in urejene)))
    ed_key = f"nar_ur_{kljuc}_{ver}_{podpis}"

    def shrani():
        sp = _spremembe_iz_urejevalnika(urejene, st.session_state.get(ed_key))
        if sp:
            ok, sporocilo = _popravi_vrstice(kljuc, sp)
            if not ok:
                st.session_state["nar_sporocilo"] = (ok, sporocilo)
            st.session_state["nar_ur_ver"] = ver + 1

    imena = sorted({s["naziv"] for s in _load_stranke()} | {v["stranka"] for v in urejene}, key=str.lower)
    st.data_editor(df, key=ed_key, on_change=shrani, hide_index=True, use_container_width=True,
                   disabled=["Artikel", "EM"], column_config={
                       "Stranka":  st.column_config.SelectboxColumn(options=imena, required=True),
                       "Artikel":  st.column_config.TextColumn(width="large"),
                       "Količina": st.column_config.NumberColumn(min_value=0.0, format="%g"),
                       "🗑":       st.column_config.CheckboxColumn(width="small", help="Izbriši vrstico"),
                   })
    st.caption("Popravki se shranijo sproti. Količina 0 ali 🗑 izbriše vrstico.")


# ─── Stranke ──────────────────────────────────────────────────────────────────

def _stranke_iz_datoteke(vsebina: bytes, ime: str) -> list:
    """Prebere stranke iz Excela ali CSV. Išče stolpec z nazivom, sicer vzame prvi stolpec."""
    import pandas as pd, io
    if ime.lower().endswith(".csv"):
        df = None
        for enc in ("utf-8-sig", "cp1250"):
            try:
                df = pd.read_csv(io.BytesIO(vsebina), sep=None, engine="python", encoding=enc, dtype=str)
                break
            except UnicodeDecodeError:
                continue
    else:
        df = pd.read_excel(io.BytesIO(vsebina), dtype=str)
    if df is None or df.empty:
        return []
    stolpci = {str(c).strip().lower(): c for c in df.columns}

    def najdi(*imena):
        return next((stolpci[i] for i in imena if i in stolpci), None)
    s_naziv = najdi("naziv", "naziv stranke", "stranka", "kupec", "ime")
    if s_naziv is None:
        s_naziv = df.columns[0]
    s_kraj, s_tel = najdi("kraj", "mesto", "pošta"), najdi("telefon", "tel", "gsm", "mobitel")
    df = df.fillna("")
    return [{"naziv": r[s_naziv], "kraj": r[s_kraj] if s_kraj is not None else "",
             "telefon": r[s_tel] if s_tel is not None else ""} for _, r in df.iterrows()]


def _render_stranke():
    import pandas as pd
    stranke = _load_stranke()
    ver = st.session_state.get("str_ver", 0)
    st.caption(f"{len(stranke)} strank. Novo dodaš v zadnjo prazno vrstico, nato shrani.")
    df = pd.DataFrame(stranke, columns=["naziv", "kraj", "telefon", "opomba"]).astype(str)
    novo = st.data_editor(df, num_rows="dynamic", hide_index=True, use_container_width=True, key=f"str_ed_{ver}",
                          column_config={"naziv": "Naziv", "kraj": "Kraj", "telefon": "Telefon", "opomba": "Opomba"})
    if st.button("💾 Shrani stranke", type="primary", key="str_shrani"):
        _save_stranke(novo.to_dict("records"))
        st.session_state["str_ver"] = ver + 1
        st.rerun()
    with st.expander("📥 Uvozi stranke iz Excela ali CSV"):
        st.caption("Potreben je stolpec »Naziv«; »Kraj« in »Telefon« sta neobvezna. Obstoječe stranke ostanejo.")
        f = st.file_uploader("Datoteka", type=["xlsx", "csv"], key=f"str_up_{ver}", label_visibility="collapsed")
        if f is not None:
            try:
                uvoz = _stranke_iz_datoteke(f.read(), f.name)
            except Exception as e:
                st.error(f"Datoteke ni mogoče prebrati: {e}")
                return
            obst = {s["naziv"].lower() for s in stranke}
            novi = [u for u in uvoz if str(u["naziv"]).strip() and " ".join(str(u["naziv"]).split()).lower() not in obst]
            st.write(f"Najdenih {len(uvoz)}, novih {len(novi)}. Npr.: " + ", ".join(str(u["naziv"]) for u in novi[:5]))
            if novi and st.button(f"Dodaj {len(novi)} strank", key="str_uvozi"):
                _save_stranke(stranke + novi)
                st.session_state["str_ver"] = ver + 1
                st.rerun()


# ─── Pogled za Alemar (samo branje) ───────────────────────────────────────────

def _zeton_ok(zeton: str) -> bool:
    import hmac
    pravi = os.environ.get("ALEMAR_ZETON", "").strip()
    return len(pravi) >= 16 and hmac.compare_digest(pravi.encode(), (zeton or "").encode())


def render_alemar(zeton: str):
    """Stran za Alemar: tekoče količine, osvežuje se sama. Kliče jo app.py pred geslom."""
    if not _zeton_ok(zeton):
        st.error("Accesso non autorizzato.")
        return
    st.title("🐟 Oltre Con — ordini in corso")

    def vsebina():
        vsa  = _beri_json(NAROCILA_FILE, {})
        dnevi = sorted([k for k, n in vsa.items() if n.get("vrstice") and len(k) == 10], reverse=True)[:7]
        if not dnevi:
            st.info("Nessun ordine.")
            return
        dan = st.selectbox("Data ordine", dnevi, key="alemar_dan",
                           format_func=lambda k: datetime.strptime(k, "%Y-%m-%d").strftime("%d/%m/%Y"))
        n = _narocilo_dneva(dan)
        if n["status"] == "potrjeno":
            st.success(f"CONFERMATO — {n['potrjeno_ob']} (versione {n['verzija']})")
        else:
            st.warning("PROVVISORIO — le quantità possono ancora cambiare")
        st.caption(f"Ultima modifica: {n['spremenjeno']}  ·  aggiornamento automatico ogni 20 secondi")
        st.dataframe(_tabela_artiklov(n["vrstice"], italijansko=True), hide_index=True, use_container_width=True,
                     column_config={"Clienti": st.column_config.TextColumn(width="large")})

    if hasattr(st, "fragment"):
        st.fragment(vsebina, run_every=20)()
    else:
        vsebina()


def _auto_prevedi_cenik(nas_cenik: dict, tid: str, ime_cenika: str, tedni: list) -> bool:
    """Samodejno prevede vse artikle brez naziv_slo. Vrne True če je kaj prevedel."""
    # Zberi vse neprevedene
    neprevedeni_art = []
    lokacije = []  # (sklop, podsklop, idx)
    for sklop in SKLOPI:
        sklop_data = nas_cenik.get(sklop, {})
        if isinstance(sklop_data, list):
            continue
        for ps in PODSKOPI:
            for idx, art in enumerate(sklop_data.get(ps, [])):
                naziv_slo = (art.get("naziv_slo","") or "").strip()
                naziv_orig = (art.get("naziv","") or "").strip()
                # Prevedi če: prazno, ali enako kot original
                if not naziv_slo or naziv_slo == naziv_orig:
                    neprevedeni_art.append(art)
                    lokacije.append((sklop, ps, idx))

    if not neprevedeni_art:
        return False

    try:
        import anthropic
        api_key = _secret("ANTHROPIC_API_KEY","")
        if not api_key:
            return False
        client = anthropic.Anthropic(api_key=api_key)
        seznam = "\n".join([
            f"{i+1}. {a.get('naziv','')} (lat: {a.get('latinski_naziv','')})"
            for i, a in enumerate(neprevedeni_art)
        ])
        prompt = f"""Prevedi nazive rib in morskih sadežev v slovenščino. Kratek, jasen prevod.

Slovar: Šarun=Šur, Totano=Totani, Calamaro=Lignji, Anello=Obročki, Ricciola=Gof,
Ombrina=Grba, Pagello=Ribon, Pagro=Pagar, Dentice=Zobatec, Spigola/Branzino=Brancin,
Orata=Orada, Sgombro=Skuša, Acciuga/Alice=Sardon, Cefalo=Cipelj, Rombo chiodato=Romb,
Soaso=Romb (gladki), Sogliola=Morski list, Platessa=Morska plošča, Astice=Jastog, Aragosta=Rarog,
Coda di rospo=Morska spaka (repi), Rana pescatrice=Morska spaka, Anguilla=Jegulja,
Merluzzo nordico=Polenovka (Trska), Merluzzo d'Alaska=Aljaški polak, Nasello=Oslič, Eglefino=Vahnja,
Salmone=Losos, Trota=Postrv, Polpo=Hobotnica, Moscardino=Muškatna hobotnica, Seppia=Sipa,
Vongole veraci=Kočice, Lupino=Venerice, Fasolaro=Lepotke, Tartufo=Ladinke, Cozze=Klapavice,
Cappasanta=Jakobova pokrovača, Canestrello=Mala pokrovača, Gamberi=Kozice, Scampi=Škampi,
Filone=Filon, Trancio=Tranča, Arrosto=Pečenka, Pesce spada=Mečarica, Pesce San Pietro=Kovač,
Triglia=Trlja (Bradač), Scorfano=Škarpena, Tonno=Tun, Halibut=Halibut, SUP=superior

Vrni SAMO JSON, brez markdown:
[{{"idx": 1, "naziv_slo": "prevod"}}, ...]

Artikli:
{seznam}"""
        resp = client.messages.create(
            model="claude-opus-4-6", max_tokens=4096,
            messages=[{"role":"user","content":prompt}]
        )
        raw = resp.content[0].text.strip().replace("```json","").replace("```","").strip()
        prevodi = json.loads(raw)
        prevodi_map = {p["idx"]: p.get("naziv_slo","") for p in prevodi}
        for i, art in enumerate(neprevedeni_art):
            prevod = prevodi_map.get(i+1,"").strip()
            if prevod:
                art["naziv_slo"] = prevod
        return True
    except Exception:
        return False



def _render_nas_cenik(ime_cenika: str, teden: dict, tedni: list):
    nas_cenik = teden["nasi_ceniki"][ime_cenika]
    nas_cenik = _migracija_stari_format(nas_cenik)
    nas_cenik = _prerazporedi_podskope(nas_cenik)
    teden["nasi_ceniki"][ime_cenika] = nas_cenik
    logo_b64  = _logo_b64()
    tid       = teden["id"]

    # ── Apliciranje skupinske marže iz session_state ─────────────────────
    for sklop in SKLOPI:
        for podsklop in PODSKOPI:
            sm_key = f"skupna_marza_{tid}_{ime_cenika}_{sklop}_{podsklop}"
            m = st.session_state.get(sm_key, 0.0)
            if m and m > 0:
                artikli_sm = nas_cenik.get(sklop,{}).get(podsklop,[])
                arts_sm    = sorted(artikli_sm, key=lambda a: (a.get("naziv_slo") or a.get("naziv","")).lower())
                for a_idx, art in enumerate(arts_sm):
                    nc_v = float(art.get("cena",0))
                    if nc_v > 0:
                        pc   = round(nc_v*(1+m/100), 2)
                        art["marza_pct"]     = m
                        art["cena_prodajna"] = pc
                        # Posodobi session_state polj da se osvežijo v UI
                        uid = f"{tid}_{ime_cenika}_{sklop}_{podsklop}_{a_idx}"
                        st.session_state[f"marza_{uid}"] = float(m)
                        st.session_state[f"prod_{uid}"]  = float(pc)

    # ── Apliciranje posameznih marž iz session_state ─────────────────────
    for sklop in SKLOPI:
        sklop_data = nas_cenik.get(sklop,{})
        if isinstance(sklop_data, list):
            continue
        for podsklop in PODSKOPI:
            artikli = sklop_data.get(podsklop,[])
            arts_s  = sorted(artikli, key=lambda a: (a.get("naziv_slo") or a.get("naziv","")).lower())
            for a_idx, art in enumerate(arts_s):
                uid    = f"{tid}_{ime_cenika}_{sklop}_{podsklop}_{a_idx}"
                nc_key = f"cena_{uid}"
                m_key  = f"marza_{uid}"
                pc_key = f"prod_{uid}"
                # NC sprememba
                if nc_key in st.session_state:
                    new_nc = float(st.session_state[nc_key])
                    if new_nc != float(art.get("cena",0)):
                        art["cena"] = new_nc
                        m = float(art.get("marza_pct",0))
                        if new_nc > 0 and m > 0:
                            art["cena_prodajna"] = round(new_nc*(1+m/100), 2)
                # Marža sprememba
                if m_key in st.session_state:
                    new_m = float(st.session_state[m_key])
                    if new_m != float(art.get("marza_pct",0)):
                        art["marza_pct"] = new_m
                        nc_v = float(art.get("cena",0))
                        if nc_v > 0:
                            art["cena_prodajna"] = round(nc_v*(1+new_m/100), 2)
                # PC sprememba
                if pc_key in st.session_state:
                    new_pc = float(st.session_state[pc_key])
                    if new_pc != float(art.get("cena_prodajna",0)):
                        art["cena_prodajna"] = new_pc
                        nc_v = float(art.get("cena",0))
                        if nc_v > 0 and new_pc > 0:
                            art["marza_pct"] = round((new_pc/nc_v - 1)*100, 1)

    # Posodobi session_state (ne shranjuj na disk — samo ob eksplicitnem "Shrani")
    st.session_state["ceniki_tedni"] = tedni

    # ── Avtomatsko prevajanje ob prvem prikazu ───────────────────────────
    prevedi_key = f"prevedeno_{tid}_{ime_cenika}"
    if not st.session_state.get(prevedi_key, False):
        with st.spinner("🌐 Prevajam nazive..."):
            if _auto_prevedi_cenik(nas_cenik, tid, ime_cenika, tedni):
                st.session_state["ceniki_tedni"] = tedni
                _save_ceniki(tedni)
        st.session_state[prevedi_key] = True

    # ── Iskalnik + filter ────────────────────────────────────────────────
    sc1, sc2, sc3 = st.columns([3, 2, 2])
    with sc1:
        iskanje  = st.text_input("🔍 Išči artikel", key=f"isk_{tid}_{ime_cenika}", placeholder="npr. brancin...")
    with sc2:
        filter_s = st.selectbox("Sklop", ["Vsi"] + SKLOPI, key=f"fs_{tid}_{ime_cenika}")
    with sc3:
        filter_ps = st.selectbox("Tip", ["Vsi", "Cele ribe", "Fileji"], key=f"fps_{tid}_{ime_cenika}")

    st.markdown("---")

    st.caption("🤖 Samodejno sestavi: prevzame vse artikle iz najnovejšega Alemar cenika. Obstoječi HoReCa cenik tega dne zamenja, marže ohrani.")
    if st.button(f"🤖 Samodejno sestavi {ime_cenika}",
                 key=f"auto_{tid}_{ime_cenika}",
                 disabled=not _najnovejsi_ceniki(teden.get("ceniki_dob", []))):
        nas_cenik = _sestavi_nas_cenik(teden, tedni)
        teden["nasi_ceniki"][ime_cenika] = nas_cenik
        st.session_state.pop(f"prevedeno_{tid}_{ime_cenika}", None)
        st.session_state["ceniki_tedni"] = tedni
        _save_ceniki(tedni)
        st.rerun()

    # ── Ročno dodajanje ──────────────────────────────────────────────────
    with st.expander("➕ Ročno dodaj artikel", expanded=False):
        rc1, rc2, rc3 = st.columns(3)
        with rc1:
            r_naziv  = st.text_input("SLO naziv", key=f"rn_{tid}_{ime_cenika}")
            r_lat    = st.text_input("Latinski naziv", key=f"rl_{tid}_{ime_cenika}")
        with rc2:
            r_cena   = st.number_input("Nakupna €/kg", min_value=0.0, step=0.01, key=f"rc_{tid}_{ime_cenika}")
            r_prod   = st.number_input("Prodajna €/kg", min_value=0.0, step=0.01, key=f"rp_{tid}_{ime_cenika}")
        with rc3:
            r_sklop  = st.selectbox("Sklop", SKLOPI, key=f"rs_{tid}_{ime_cenika}")
            r_ps     = st.selectbox("Podsklop", PODSKOPI, key=f"rps_{tid}_{ime_cenika}")
            r_por    = st.text_input("Poreklo (ISO)", key=f"ro_{tid}_{ime_cenika}")
            r_dob    = st.text_input("Dobavitelj", key=f"rd_{tid}_{ime_cenika}")
        if st.button("Dodaj", key=f"radd_{tid}_{ime_cenika}") and r_naziv:
            nas_cenik[r_sklop][r_ps].append({
                "naziv_slo": r_naziv, "naziv": r_naziv,
                "latinski_naziv": r_lat, "cena": r_cena,
                "cena_prodajna": r_prod,
                "marza_pct": round((r_prod/r_cena - 1)*100, 1) if r_cena > 0 else 0,
                "enota": "kg", "poreklo": r_por, "sklop": r_sklop, "podsklop": r_ps,
                "dobavitelj": r_dob,
            })
            st.session_state["ceniki_tedni"] = tedni
            _save_ceniki(tedni)
            st.rerun()

    # ── Prikaz po sklopih / podsklopih ──────────────────────────────────
    total_art = sum(
        len(nas_cenik.get(s,{}).get(ps,[]))
        for s in SKLOPI for ps in PODSKOPI
    )
    if total_art == 0:
        st.info("Cenik je prazen. Uporabi 'Samodejno sestavi' ali dodaj ročno.")
        return

    vse_cene_cache: dict = {}
    for sklop in SKLOPI:
        if filter_s != "Vsi" and sklop != filter_s:
            continue
        sklop_data = nas_cenik.get(sklop, {})
        if isinstance(sklop_data, list):
            sklop_data = {"Cele ribe": sklop_data}

        for podsklop in PODSKOPI:
            if filter_ps != "Vsi" and podsklop != filter_ps:
                continue
            artikli_sklop = sklop_data.get(podsklop, [])
            artikli_sort  = sorted(
                artikli_sklop,
                key=lambda a: (a.get("naziv_slo") or a.get("naziv","")).lower()
            )
            if iskanje:
                artikli_sort = [
                    a for a in artikli_sort
                    if iskanje.lower() in (a.get("naziv_slo") or a.get("naziv","")).lower()
                    or iskanje.lower() in a.get("naziv","").lower()
                ]
            if not artikli_sort:
                continue

            # Header podsklopa
            if podsklop == "Fileji":
                ps_label = f"🔪 {sklop} — fileji"
            else:
                ps_label = f"{SKLOP_IKONA.get(sklop,'')} {sklop} — cele ribe"
            st.markdown(f"#### {ps_label}")

            # Skupinska marža + glava tabele z izvoz checkboxom
            sm_key = f"skupna_marza_{tid}_{ime_cenika}_{sklop}_{podsklop}"
            # Izberi vse za izvoz v tem podsklopu
            master_izvoz_key = f"izvoz_master_{tid}_{ime_cenika}_{sklop}_{podsklop}"
            prev_mik = f"izvoz_prev_{tid}_{ime_cenika}_{sklop}_{podsklop}"
            h0,h1,h2,h3,h4,h5,h6,h7,h8 = st.columns([0.5,2.5,2,1.5,1.2,1.2,1.2,1.5,0.5])
            with h0:
                master_izvoz = st.checkbox("☑", key=master_izvoz_key,
                                           help="Izberi vse za izvoz")
                prev_mi = st.session_state.get(prev_mik, None)
                if prev_mi is not None and master_izvoz != prev_mi:
                    for ai in range(len(artikli_sort)):
                        st.session_state[f"izvoz_sel_{tid}_{ime_cenika}_{sklop}_{podsklop}_{ai}"] = master_izvoz
                st.session_state[prev_mik] = master_izvoz
            h1.markdown("**SLO naziv**")
            h2.markdown("**Latinski naziv**")
            h3.markdown("**Poreklo**")
            h4.markdown("**Nakupna €**")
            with h5:
                st.number_input(
                    "Marža %", min_value=0.0, max_value=500.0,
                    value=0.0, step=0.5, format="%.1f",
                    key=sm_key,
                    help="Skupna marža za vse v tem sklopu — vpišeš in pritisni Enter"
                )
            h6.markdown("**Prod. €**")
            h7.markdown("**Dobavitelj ↙**")
            h8.markdown("")
            st.markdown("---")

            for a_idx, art in enumerate(artikli_sort):
                lat_key = (art.get("latinski_naziv") or art.get("naziv","")).lower().strip()
                if lat_key not in vse_cene_cache:
                    prim = []
                    for cenik in teden.get("ceniki_dob",[]):
                        for a2 in cenik.get("artikli",[]):
                            l2 = (a2.get("latinski_naziv") or a2.get("naziv","")).lower().strip()
                            if l2 == lat_key:
                                prim.append(f"{cenik['dobavitelj']}: {a2.get('cena',0):.2f} €")
                    vse_cene_cache[lat_key] = prim
                prim = vse_cene_cache[lat_key]
                uid  = f"{tid}_{ime_cenika}_{sklop}_{podsklop}_{a_idx}"
                naziv_orig = art.get("naziv","")
                dob_art    = art.get("dobavitelj","")
                zelena     = _zelena_oznaka(dob_art, naziv_orig)
                c0,c1,c2,c3,c4,c5,c6,c7,c8 = st.columns([0.5,2.5,2,1.5,1.2,1.2,1.2,1.5,0.5])
                with c0:
                    st.checkbox("", key=f"izvoz_sel_{tid}_{ime_cenika}_{sklop}_{podsklop}_{a_idx}",
                                help="Vključi v izvoz za stranke")
                with c1:
                    naziv_val = art.get("naziv_slo") or art.get("naziv","")
                    new_val = st.text_input(
                        "slo", value=naziv_val,
                        key=f"nslo_{uid}", label_visibility="collapsed")
                    art["naziv_slo"] = new_val
                    if zelena:
                        st.caption(zelena)
                with c2:
                    st.caption(art.get("latinski_naziv","—"))
                with c3:
                    st.caption(art.get("poreklo","—"))
                with c4:
                    st.number_input("nc", value=float(art.get("cena",0)), min_value=0.0,
                        format="%.2f", key=f"cena_{uid}", label_visibility="collapsed")
                with c5:
                    st.number_input("m", value=float(art.get("marza_pct",0)), min_value=0.0,
                        max_value=500.0, format="%.1f", key=f"marza_{uid}", label_visibility="collapsed")
                with c6:
                    st.number_input("pc", value=float(art.get("cena_prodajna",0)), min_value=0.0,
                        format="%.2f", key=f"prod_{uid}", label_visibility="collapsed")
                with c7:
                    dob = art.get("dobavitelj","")
                    if prim and len(prim) > 1:
                        st.caption(f"✅ {dob}", help="\n".join(prim))
                    else:
                        st.caption(dob)
                with c8:
                    if st.button("✕", key=f"rm_{uid}", help="Odstrani"):
                        art_id = id(art)
                        orig   = next((i for i,a in enumerate(artikli_sklop) if id(a)==art_id), None)
                        if orig is not None:
                            artikli_sklop.pop(orig)
                        st.session_state["ceniki_tedni"] = tedni
                        _save_ceniki(tedni)
                        st.rerun()

    if st.button(f"💾 Shrani {ime_cenika}", key=f"save_{tid}_{ime_cenika}",
                 type="primary", use_container_width=True):
        st.session_state["ceniki_tedni"] = tedni
        _save_ceniki(tedni)
        st.success("Shranjeno.")

    # ── Izvoz cenika za stranke ──────────────────────────────────────────
    st.divider()
    st.markdown("**Izvoz cenika za stranke**")
    st.caption("Artikle za izvoz označi z ☑ v tabeli zgoraj.")

    # Zberi izbrane artikle iz checkboxev v tabeli
    izbrani_izvoz = []
    for sklop in SKLOPI:
        sklop_data = nas_cenik.get(sklop, {})
        if isinstance(sklop_data, list):
            sklop_data = {"Cele ribe": sklop_data}
        for podsklop in PODSKOPI:
            arts = sorted(sklop_data.get(podsklop,[]),
                          key=lambda a: (a.get("naziv_slo") or a.get("naziv","")).lower())
            for a_idx, art in enumerate(arts):
                sel_key = f"izvoz_sel_{tid}_{ime_cenika}_{sklop}_{podsklop}_{a_idx}"
                if st.session_state.get(sel_key, False):
                    izbrani_izvoz.append((sklop, podsklop, art))

    n_izbranih = len(izbrani_izvoz)
    if n_izbranih == 0:
        st.caption("Ni izbranih artiklov za izvoz.")
        return
    else:
        st.caption(f"Izbrano za izvoz: {n_izbranih} artiklov")

    # HTML — samo SLO naziv, latinski naziv, PV
    html_vsebina = _glava_html(
        f"Cenik {ime_cenika}",
        f"{_oznaka_dneva(teden)} &nbsp;·&nbsp; Cene brez DDV",
        logo_b64
    )
    for sklop in SKLOPI:
        for podsklop in PODSKOPI:
            arts_s = sorted(
                [a for s,ps,a in izbrani_izvoz if s==sklop and ps==podsklop],
                key=lambda a: (a.get("naziv_slo") or a.get("naziv","")).lower()
            )
            if arts_s:
                naziv_sek = f"{sklop} — fileji" if podsklop == "Fileji" else f"{sklop} — cele ribe"
                html_vsebina += _sklop_html_izvoz(naziv_sek, arts_s)
    html_vsebina += ('<div style="border-top:0.5px solid #ddd;padding-top:5px;'
                     'display:flex;justify-content:space-between;margin-top:8px;">'
                     '<div style="font-size:9px;color:#aaa;">Oltre Con d.o.o. · Orehovlje 2/f, 5291 Miren · SI19211210</div>'
                     '<div style="font-size:9px;color:#aaa;">1/1</div></div>')
    html_full = (f'<!DOCTYPE html><html><head><meta charset="utf-8">'
                 f'<style>body{{font-family:Arial,sans-serif;font-size:11px;color:#222;margin:20px 40px;}}'
                 f'*{{box-sizing:border-box;}}</style></head><body>{html_vsebina}</body></html>')

    col_h, col_x = st.columns(2)
    with col_h:
        st.download_button("⬇️ Prenesi HTML cenik", data=html_full.encode("utf-8"),
            file_name=f"cenik_{ime_cenika}_{teden['datum_od']}.html", mime="text/html",
            key=f"dl_html_{tid}_{ime_cenika}")
    with col_x:
        try:
            import pandas as pd, io
            vrstice_xl = [{
                "Naziv":          a.get("naziv_slo") or a.get("naziv",""),
                "Latinski naziv": a.get("latinski_naziv",""),
                "Cena €":         float(a.get("cena_prodajna") or a.get("cena") or 0),
                "Enota":          a.get("enota") or "kg",
            } for s,ps,a in izbrani_izvoz]
            df_xl = pd.DataFrame(vrstice_xl)
            buf_xl = io.BytesIO()
            with pd.ExcelWriter(buf_xl, engine="openpyxl") as writer:
                df_xl.to_excel(writer, index=False, sheet_name=f"Cenik {ime_cenika}")
                ws = writer.sheets[f"Cenik {ime_cenika}"]
                for col_l, w in zip(["A","B","C","D"], [60, 24, 12, 8]):
                    ws.column_dimensions[col_l].width = w
            st.download_button("⬇️ Prenesi Excel cenik", data=buf_xl.getvalue(),
                file_name=f"cenik_{ime_cenika}_{teden['datum_od']}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"dl_xl_{tid}_{ime_cenika}")
        except ImportError:
            st.warning("Manjka pandas/openpyxl.")

# ─── RENDER ──────────────────────────────────────────────────────────────────

def _render_alemar_cenik(teden: dict, tedni: list):
    _tid = teden["id"]
    _up_n = st.session_state.get(f"up_reset_{_tid}", 0)
    nalozene = st.file_uploader(
        "Naloži Alemar cenik (PDF)",
        type=["pdf"],
        accept_multiple_files=True,
        key=f"up_{_tid}_{_up_n}",
        label_visibility="collapsed",
    )
    if nalozene:
        prog = st.progress(0)
        napake, uspesni = [], []
        for i, f in enumerate(nalozene):
            prog.progress((i+1)/len(nalozene), text=f"Berem {f.name} …")
            try:
                parsed, err = _parse_cenik(f.read(), f.name, f.type)
            except Exception as ex:
                err, parsed = str(ex), {}
            if err or not parsed:
                napake.append(f"❌ **{f.name}**: {err or 'ni podatkov'}")
                continue
            dob_ime   = parsed.get("dobavitelj", f.name)
            dob_datum = parsed.get("datum","")
            teden["ceniki_dob"].append({
                "id": str(uuid.uuid4())[:8], "dobavitelj": dob_ime,
                "datum": dob_datum, "valuta": parsed.get("valuta","EUR"),
                "fname": f.name, "artikli": parsed.get("artikli",[]),
                "uvozeno": datetime.now().isoformat()[:16],
            })
            uspesni.append(f"✅ **{dob_ime}** ({_fmt_datum(dob_datum) or 'brez datuma'}): {len(parsed.get('artikli',[]))} artiklov")
        prog.empty()
        for msg in uspesni: st.success(msg)
        for msg in napake:  st.error(msg)
        if uspesni:
            # Prazen HoReCa cenik se napolni sam; obstoječega (z maržami) ne povozi
            if _prestej_artiklov(teden).get("HoReCa", 0) == 0:
                teden["nasi_ceniki"]["HoReCa"] = _sestavi_nas_cenik(teden, tedni)
            st.session_state[f"up_reset_{_tid}"] = _up_n + 1
            st.session_state["ceniki_tedni"] = tedni
            _save_ceniki(tedni)
            st.rerun()
        elif napake:
            st.session_state[f"up_reset_{_tid}"] = _up_n + 1
            st.stop()

    if not teden.get("ceniki_dob"):
        st.caption("Naloži Alemar cenik (PDF) z gumbom zgoraj.")
    else:
        st.caption("Za HoReCa in naročilo se uporabi najnovejši Alemar cenik.")
        for cenik in teden["ceniki_dob"]:
            brez_prev = sum(1 for a in cenik.get("artikli",[]) if not _ima_prevod(a))
            rdeca = " 🔴" if brez_prev > 0 else ""
            c_label = (f"🏭 **{cenik['dobavitelj']}**  ·  "
                       f"{_fmt_datum(cenik.get('datum','')) or '—'}  ·  "
                       f"{len(cenik.get('artikli',[]))} artiklov"
                       f"{f'  ·  🔴 {brez_prev} brez prevoda' if brez_prev else ''}"
                       f"  ·  `{cenik.get('fname','')}`")

            col_exp, col_rm = st.columns([11.5, 0.5])
            with col_rm:
                if st.button("✕", key=f"rm_dob_{_tid}_{cenik['id']}"):
                    teden["ceniki_dob"] = [c for c in teden["ceniki_dob"] if c["id"] != cenik["id"]]
                    st.session_state["ceniki_tedni"] = tedni
                    _save_ceniki(tedni)
                    st.rerun()
            with col_exp:
                with st.expander(c_label, expanded=False):
                    artikli = cenik.get("artikli",[])
                    if not artikli:
                        st.caption("Ni artiklov.")
                    else:
                        # Aplicira shranjene prevode
                        _uporabi_prevode(artikli)
                        artikli_sort = sorted(artikli, key=lambda a: (
                            SKLOPI.index(a.get("sklop","Divjaki")) if a.get("sklop","Divjaki") in SKLOPI else 99,
                            PODSKOPI.index(a.get("podsklop","Cele ribe")) if a.get("podsklop","Cele ribe") in PODSKOPI else 99,
                            (a.get("naziv_slo") or a.get("naziv","")).lower()
                        ))
                        brez = sum(1 for a in artikli if not _ima_prevod(a))
                        if brez > 0:
                            st.warning(f"🔴 {brez} artiklov nima slovenskega prevoda — vpišite prevod in kliknite 'Shrani popravke'.")
                        hh = st.columns([2.5, 2, 2, 1.5, 1.2, 1, 1.2])
                        for col, h in zip(hh, ["Orig. naziv","SLO prevod","Latinski naziv","Poreklo","Cena €","Sklop","Podsklop"]):
                            col.markdown(f"**{h}**")
                        st.markdown("---")
                        cur_sklop, cur_ps = None, None
                        for a_idx, art in enumerate(artikli_sort):
                            sklop    = art.get("sklop","Divjaki")
                            podsklop = art.get("podsklop","Cele ribe")
                            if sklop != cur_sklop or podsklop != cur_ps:
                                if podsklop == "Fileji":
                                    sep_label = f"🔪 {sklop} — fileji"
                                else:
                                    sep_label = f"{SKLOP_IKONA.get(sklop,'')} {sklop} — cele ribe"
                                st.markdown(f"**{sep_label}**")
                                cur_sklop, cur_ps = sklop, podsklop
                            orig_idx = next((i for i,a in enumerate(artikli) if id(a)==id(art)), a_idx)
                            # Rdeče ozadje če nima prevoda
                            nima_prev = not _ima_prevod(art)
                            # Zelena oznaka pogostosti naročanja
                            zelena = _zelena_oznaka(cenik.get("dobavitelj",""), art.get("naziv",""))
                            if nima_prev:
                                st.markdown('<div style="background:#fff0f0;border-left:3px solid #e53935;padding:2px 6px;margin:1px 0;border-radius:4px;">', unsafe_allow_html=True)
                            ac = st.columns([2.5,2,2,1.5,1.2,1,1.2])
                            ac[0].text_input("Orig", value=f"{zelena} {art.get('naziv','')}" if zelena else art.get("naziv",""), key=f"an_{_tid}_{cenik['id']}_{orig_idx}", label_visibility="collapsed", disabled=True)
                            new_slo = ac[1].text_input("SLO", value=art.get("naziv_slo",""), key=f"aslo_{_tid}_{cenik['id']}_{orig_idx}", label_visibility="collapsed", placeholder="🔴 vpiši prevod..." if nima_prev else "")
                            art["naziv_slo"] = new_slo
                            ac[2].caption(art.get("latinski_naziv","—"))
                            ac[3].caption(art.get("poreklo","—"))
                            art["cena"] = ac[4].number_input("€", value=float(art.get("cena",0)), min_value=0.0, format="%.2f", key=f"ac_{_tid}_{cenik['id']}_{orig_idx}", label_visibility="collapsed")
                            cur_s   = art.get("sklop","Divjaki")
                            cur_ps2 = art.get("podsklop","Cele ribe")
                            art["sklop"]    = ac[5].selectbox("Sklop", SKLOPI, index=SKLOPI.index(cur_s) if cur_s in SKLOPI else 1, key=f"as_{_tid}_{cenik['id']}_{orig_idx}", label_visibility="collapsed")
                            art["podsklop"] = ac[6].selectbox("PS", PODSKOPI, index=PODSKOPI.index(cur_ps2) if cur_ps2 in PODSKOPI else 0, key=f"aps_{_tid}_{cenik['id']}_{orig_idx}", label_visibility="collapsed")
                            if nima_prev:
                                st.markdown('</div>', unsafe_allow_html=True)
                        if st.button("💾 Shrani popravke", key=f"save_dob_{_tid}_{cenik['id']}",
                                      type="primary", use_container_width=True):
                            _dodaj_prevode(artikli)
                            st.session_state["ceniki_tedni"] = tedni
                            _save_ceniki(tedni)
                            brez_po = sum(1 for a in artikli if not _ima_prevod(a))
                            if brez_po == 0:
                                st.success("✅ Shranjeno. Vsi prevodi so v spominu.")
                            else:
                                st.warning(f"Shranjeno. Še {brez_po} artiklov brez prevoda.")
                        st.caption("🟢 1-4x naročeno  ·  🟢🟢 5-9x  ·  🟢🟢🟢 10x+")


def _izberi_dan(tedni: list) -> dict:
    """Stranska vrstica: današnji dan je vedno na voljo, ostali iz arhiva. Vrne izbrani dan."""
    def zagotovi(datum):
        t = next((x for x in tedni if x["datum_od"] == x["datum_do"] == datum), None)
        if t is None:
            t = {**_nov_teden(datum, datum), "dan": True}
            tedni.append(t)
            tedni.sort(key=lambda x: x.get("datum_od", ""))
        return t

    danes = zagotovi(_danes())
    with st.sidebar:
        st.header("📅 Dan")
        zeljeni = st.session_state.pop("dan_novi", None)
        urejeni = sorted(tedni, key=lambda t: (t.get("datum_od", ""), t.get("datum_do", "")), reverse=True)
        po_id   = {t["id"]: t for t in urejeni}
        if zeljeni in po_id:
            st.session_state["dan_izbran"] = zeljeni
        elif st.session_state.get("dan_izbran") not in po_id:
            st.session_state["dan_izbran"] = danes["id"]
        izbran = st.selectbox("Dan", list(po_id), key="dan_izbran", label_visibility="collapsed",
                              format_func=lambda i: _oznaka_dneva(po_id[i]) + (" (danes)" if po_id[i] is danes else ""))
        with st.popover("➕ Drug dan", use_container_width=True):
            d = st.date_input("Datum", value=datetime.strptime(_danes(), "%Y-%m-%d").date(), key="dan_datum", format="DD.MM.YYYY")
            if st.button("Odpri", key="dan_odpri", use_container_width=True):
                st.session_state["dan_novi"] = zagotovi(_parse_datum_input(d))["id"]
                st.rerun()
        with st.popover("🗑 Izbriši cenik izbranega dne", use_container_width=True):
            st.caption("Izbriše Alemar in HoReCa cenik tega zapisa. Naročila strank ostanejo.")
            if st.button("Izbriši", key=f"sb_del_{izbran}", disabled=_prazen_dan(po_id[izbran])):
                tedni[:] = [x for x in tedni if x["id"] != izbran]
                _save_ceniki(tedni)
                st.rerun()
    return po_id[izbran]


def render():
    if "ceniki_tedni" not in st.session_state:
        st.session_state["ceniki_tedni"] = _prenovi_stare_prevode(_load_ceniki())
    tedni: list = st.session_state["ceniki_tedni"]
    teden = _izberi_dan(tedni)

    for t in tedni:
        # Zagotovi nov format + pravilen podsklop
        for ime in NASI_CENIKI:
            if ime not in t.get("nasi_ceniki", {}):
                t.setdefault("nasi_ceniki", {})[ime] = _prazen_nas_cenik()
            else:
                t["nasi_ceniki"][ime] = _migracija_stari_format(t["nasi_ceniki"][ime])
        for cenik in t.get("ceniki_dob", []):
            for art in cenik.get("artikli", []):
                art["podsklop"] = _dolocii_podsklop(art)

    # Izbor za izvoz naj preživi preklop razdelka
    for k in [k for k in st.session_state if str(k).startswith("izvoz_")]:
        st.session_state[k] = st.session_state[k]

    veljavni = _veljavni_cenik(teden, tedni)
    opis = f"Alemar cenik {_fmt_datum(veljavni.get('datum','')) or '—'}, {len(veljavni.get('artikli',[]))} artiklov" if veljavni else "ni cenika"
    st.markdown(f"### {_oznaka_dneva(teden)}  ·  {opis}")

    # Izriše se samo izbrani razdelek (zavihki bi vsakič izrisali vse)
    razdelki = ["📋 Naročila", "📥 Alemar cenik", "🍽️ HoReCa", "👥 Stranke", "📊 Analiza cen"]
    razdelek = st.radio("Razdelek", razdelki, index=0 if veljavni else 1, horizontal=True,
                        key="ceniki_razdelek", label_visibility="collapsed")
    st.divider()

    if razdelek == razdelki[0]:
        _render_narocilo(teden, tedni)
    elif razdelek == razdelki[1]:
        _render_alemar_cenik(teden, tedni)
    elif razdelek == razdelki[2]:
        vir = teden
        if not _najnovejsi_ceniki(teden.get("ceniki_dob", [])) and _prestej_artiklov(teden).get("HoReCa", 0) == 0:
            vir = next((t for t in _prejsnji(teden, tedni) if _prestej_artiklov(t).get("HoReCa", 0) > 0), teden)
            if vir is not teden:
                st.info(f"Za ta dan ni novega cenika. Prikazan je HoReCa cenik z dne {_oznaka_dneva(vir)}; spremembe se shranijo vanj.")
        _render_nas_cenik("HoReCa", vir, tedni)
    elif razdelek == razdelki[3]:
        _render_stranke()
    else:
        s_ceniki = [t for t in tedni if t.get("ceniki_dob")]
        if teden in s_ceniki:
            _render_analiza(s_ceniki, next(i for i, t in enumerate(s_ceniki) if t is teden), teden["id"])
        else:
            st.info("Za ta dan ni naloženega cenika.")

    st.session_state["ceniki_tedni"] = tedni
    # Ceniki se na disk shranijo samo ob nalaganju in kliku "Shrani"; naročila in stranke sproti
