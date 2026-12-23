"""
Tab: Ceniki
Tok: Naloži Alemar cenik (PDF) → razčlenjevalnik prebere (brez AI) → naročila strank → dokumenta za Alemar; analiza cen → ponudbe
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
DOBAVNICE_FILE = str(_DATA_DIR / "dobavnice.json")
SIFRANTI_FILE  = str(_DATA_DIR / "minimax_sifranti.json")
PRENOVA_FILE   = str(_DATA_DIR / "prevodi_prenova_2026_12.json")
KOPIJA_PRIPONA = ".pred_prenovo_2026_12"

# ─── Konstante ────────────────────────────────────────────────────────────────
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
    return bool(t.get("dan")) and not t.get("ceniki_dob")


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


# Naziv na ceniku → (šifra, enota, karton). Za cenike in naročila, uvožena, preden je program bral šifre.
_ALEMAR_SIFRE = {
    'ACETO DI VINO BIANCO ALLE ERBE DI PROVENZA 200ML': ('4376', 'kos', 6),
    'ACQUA SALATA SPRAY "MARENTIA" 100 ML CT 12 PZ': ('7018', 'kos', 24),
    'ACQUA SALATA TANICA "MARENTIA" 3 LT': ('7054', 'kos', 0),
    'ACQUA SALATA TANICA "MARENTIA" 5 LT': ('4969', 'kos', 0),
    'ALACCIA CSX7KG BLOCCO CONGELATA': ('2122', 'kg', 7),
    'ALGA NORI X 1 KG': ('5328', 'kg', 0),
    'ALGA-ASPARAGO DI MARE 1KG': ('1334', 'kg', 0),
    'ALICE IMPANATA IQF (CT4X2KG) CONGELATA': ('5839', 'kg', 8),
    'ALICE ITALIA CONGELATA': ('2797', 'kg', 0),
    'ALICI SOTTO SALE (LATTA IN PLASTICA DA 850 GR)': ('5467', 'kos', 20),
    'ANELLI DI TOTANO CT5PZ (5X900GR) CONGELATI PROFAND': ('4740', 'kos', 5),
    'ANELLI DI TOTANO IQF CT5PZ (900G) CONGELATO MARFRIO': ('2653', 'kos', 5),
    'ANELLI E CIUFFI CALAMARO PATAGONIA IQF CT6PZ (6PZX900GR) CONGELATI LANZAL': ('4788', 'kos', 6),
    'ANELLI E CIUFFI U/10 PULITO IQF CONGELATO CT6PZ(900GR) THAILANDIA': ('3136', 'kos', 6),
    'ANELLO DI TOTANO GIGANTE DEL PACIFICO IN SALAMOIA DECONGELATO': ('1389', 'kg', 3),
    'ANGUILLA 600/800': ('5272', 'kg', 0),
    'ANGUILLA 800/1000': ('1566', 'kg', 0),
    'ANGUILLA SPINATA "APERTA A LIBRO"': ('4139', 'kg', 0),
    'ANGUILLA SPINATA APERTA A LIBRO CONGELATA SV CT5 KG': ('2660', 'kg', 0),
    'ARAGOSTA AUSTRALE CONGELATA': ('3133', 'kg', 0),
    'ARROSTO DI SALMONE E MERLUZZO': ('4378', 'kg', 3),
    'ASTICE AMERICA SCOTTATO TAGLIATO META CHELA SGUSCIATA CONGELATO': ('3156', 'kg', 8.5),
    'ASTICE AMERICANO CANADA 450/550 CONGELATO': ('2997', 'kg', 4),
    'ASTICE AMERICANO CANADA 450/600': ('1240', 'kg', 8),
    'ASTICE AMERICANO USA (450/600)': ('1525', 'kg', 8),
    'ASTICE EUROPEO 1000/1300 CONGELATO': ('5248', 'kg', 4.4),
    'ASTICE EUROPEO 1300/1700': ('4278', 'kg', 0),
    'ASTICE EUROPEO 1500/2000': ('1274', 'kg', 0),
    'ASTICE EUROPEO 400/600': ('1201', 'kg', 0),
    'ASTICE EUROPEO 400/600 CONGELATO': ('5251', 'kg', 4),
    'ASTICE EUROPEO 600/800': ('1680', 'kg', 0),
    'ASTICE EUROPEO 600/800 CONGELATO': ('5250', 'kg', 4.2),
    'ASTICE EUROPEO 800/1000 CONGELATO': ('5249', 'kg', 4.8),
    'ASTICE EUROPEO 800/1300': ('1532', 'kg', 0),
    'ASTICE EUROPEO 800/1300 CONGELATO': ('3238', 'kg', 4.8),
    "BACCALA' ALLA VICENTINA 1 KG": ('9213', 'kg', 2),
    "BACCALA' ALLA VICENTINA 1 KG SURGELATO": ('3104', 'kg', 2),
    "BACCALA' ALLA VICENTINA 200 G": ('5531', 'kos', 10),
    "BACCALA' ALLA VICENTINA 200 G SURGELATO": ('3087', 'kos', 10),
    "BACCALA' IN UMIDO 1 KG": ('9219', 'kg', 6),
    "BACCALA' IN UMIDO 1 KG SURGELATO": ('4709', 'kg', 2),
    "BACCALA' IN UMIDO 200 G": ('5532', 'kos', 10),
    "BACCALA' IN UMIDO 200 G SURGELATO": ('3099', 'kos', 10),
    "BACCALA' MANTECATO C/AGLIO 150 G": ('4633', 'kos', 10),
    "BACCALA' MANTECATO C/OLIVE 150 G": ('4094', 'kos', 10),
    "BACCALA' MANTECATO C/PEPE 150 G": ('4609', 'kos', 10),
    "BACCALA' MANTECATO CON CAPPERI UHT 90 G": ('5525', 'kos', 24),
    "BACCALA' MANTECATO CON OLIVE UHT 90 G": ('5523', 'kos', 24),
    "BACCALA' MANTECATO CON PEPE UHT 90 G": ('5524', 'kos', 24),
    "BACCALA' MANTECATO NATURALE 200 G": ('4635', 'kos', 8),
    "BACCALA' MANTECATO NATURALE 500 G": ('4603', 'kos', 4),
    "BACCALA' MANTECATO NATURALE UHT 90 G": ('5519', 'kos', 24),
    "BACCALA' MOLVA SALATO 1000/1500": ('4095', 'kg', 25),
    'BAFFA INTERA SALMONE SCOZIA 1.6/2.2 AFFUMICATO "BOTTEGA DEL MARE"': ('5046', 'kg', 4),
    'BISQUE DI SCAMPI 1 KG SURGELATA': ('9031', 'kg', 6),
    'BISQUE DI SCAMPI CT6 SCATOLE (SCATOLA 9 PZX25G) SURGELATO': ('3076', 'kos', 6),
    'BISQUE DI VONGOLE 1 KG SURGELATA': ('3176', 'kg', 6),
    'BISQUE DI VONGOLE CT6 SCATOLE (SCATOLA 9 PZX25G) SURGELATO': ('3082', 'kos', 6),
    'BOTTARGA DI MUGGINE 71/100 GR': ('1203', 'kg', 0),
    'BOTTARGA DI TONNO 70/100': ('4598', 'kg', 0),
    'BRANZINO CROAZIA 1000/1500': ('1097', 'kg', 0),
    'BRANZINO CROAZIA 1000/1500 CROMARIS': ('4040', 'kg', 0),
    'BRANZINO CROAZIA 1500/2000': ('4250', 'kg', 0),
    'BRANZINO CROAZIA 1500/2000 CROMARIS': ('6007', 'kg', 0),
    'BRANZINO CROAZIA 200/300': ('5223', 'kg', 0),
    'BRANZINO CROAZIA 2000/3000': ('4858', 'kg', 0),
    'BRANZINO CROAZIA 300/400': ('4037', 'kg', 0),
    'BRANZINO CROAZIA 300/400 CROMARIS': ('5903', 'kg', 0),
    'BRANZINO CROAZIA 3000+': ('4859', 'kg', 0),
    'BRANZINO CROAZIA 400/600': ('4038', 'kg', 0),
    'BRANZINO CROAZIA 400/600 CROMARIS': ('5905', 'kg', 0),
    'BRANZINO CROAZIA 600/800': ('5984', 'kg', 0),
    'BRANZINO CROAZIA 600/800 CROMARIS': ('1397', 'kg', 0),
    'BRANZINO CROAZIA 800/1000': ('1096', 'kg', 0),
    'BRANZINO CROAZIA 800/1000 CROMARIS': ('6024', 'kg', 0),
    'BRANZINO GRECIA 200/300': ('1086', 'kg', 0),
    'BRANZINO GRECIA 300/400': ('1087', 'kg', 0),
    'BRANZINO GRECIA 400/600': ('1088', 'kg', 0),
    'BRANZINO GRECIA 600/800': ('1089', 'kg', 0),
    'BRANZINO GRECIA 800/1000': ('1090', 'kg', 0),
    'BRANZINO SPAGNA 1400/1800': ('1943', 'kg', 0),
    'BRANZINO SPAGNA 1800/2600': ('1673', 'kg', 0),
    'BRODO DI PESCE 1 KG SURGELATO': ('5589', 'kg', 6),
    'BURGER DI BRANZINO 2X120G SURGELATO': ('9011', 'kos', 15),
    'BURGER DI OMBRINA 2X120 G SURGELATO': ('2302', 'kos', 30),
    'BURGER DI ORATA 2X120G SURGELATO': ('9013', 'kos', 15),
    'BURGER DI SALMONE 2X120G SURGELATO': ('2766', 'kos', 15),
    'CALAMARETTO SPILLO SICILIA (CT8X1KG) CONGELATO EUROPESCA': ('2819', 'kg', 8),
    'CALAMARETTO SPILLO SICILIA (CT8X1KG) CONGELATO GIACALONE': ('3139', 'kg', 8),
    'CALAMARO 0/100 ADRIATICO BLOCCO 4 KG CONGELATO': ('3085', 'kg', 4),
    'CALAMARO 100/300 ESTERO': ('4640', 'kg', 0),
    'CALAMARO 100/300 ESTERO CSX4KG CONGELATO': ('5739', 'kg', 3),
    'CALAMARO 100/300 ESTERO IQF SURGELATO': ('2322', 'kg', 0),
    'CALAMARO 3P MAROCCO IQF (CT18/20KG) P/V CONGELATO BORDO': ('2279', 'kg', 22),
    'CALAMARO 50/100 SCOZIA CTX6KG PP CONGELATO': ('2820', 'kg', 6),
    'CALAMARO 50/100 SICILIA CONGELATO': ('5434', 'kg', 8),
    'CALAMARO DEL PACIFICO 3/5 SENZA PINNA IQF CT6PZ (6X800GR) CONGELATO': ('2978', 'kos', 6),
    'CALAMARO DEL PACIFICO U/10 PULITO CTX12KG (6X2) CONGELATO TEPPITAK': ('2314', 'kg', 12),
    'CALAMARO DEL PACIFICO U/5 PULITO CTX12KG (6X2) CONGELATO TEPPITAK': ('2315', 'kg', 12),
    'CALAMARO FARCITO CON MACINATO DI MERLUZZO': ('4424', 'kg', 2),
    'CALAMARO FRANCIA 50/100 (CTX3KG) CONGELATO': ('2837', 'kg', 3),
    'CALAMARO INTERO C/B IRLANDA 100/300 (CT3X4KG) BLOCCO CONGELATI': ('2540', 'kg', 12),
    'CALAMARO PATAGONIA PULITO (CT12PZX800GR) CONGELATO COPEMAR': ('3236', 'kos', 12),
    'CALAMARO PATAGONIA PULITO (CT8PZX900GR) CONGELATO PEREIRA': ('2605', 'kos', 8),
    'CALAMARO PATAGONIA TUBI E CIUFFI CON PELLE IQF (CT6PZX900GR) CONGELATO WOFCO': ('2548', 'kos', 6),
    'CALAMARO PATAGONICO C4 8/10 CM (CTX5/6KG) V/PESO CONGELATO WOFCO': ('3094', 'kg', 5),
    'CALAMARO PATAGONICO C4L 10/12 CM 5KG V/PESO CONGELATO MAPEXEL': ('3255', 'kg', 5),
    'CALAMARO PATAGONICO C4LL 13/16 CM (CT4X2KG) V/PESO CONGELATO MAPEXEL': ('3235', 'kg', 8),
    'CANESTRELLO 1/2 GUSCIO (4X1KG) CONGELATO': ('2936', 'kg', 4),
    'CANESTRELLO BIANCO GROSSO INTERO (CT7KG) IQF CONGELATO': ('2018', 'kg', 0),
    'CANESTRELLO M/G ADRIATICO CTX3PZ (1CSX85 PZ) CONGELATO': ('4379', 'kos', 3),
    'CANESTRELLO M/GUSCIO IQF SCOZIA 45/65 CT8X1PZ (8X1KG) CONGELATO': ('2157', 'kos', 8),
    'CANESTRELLO M/GUSCIO ISOLA DI MAN 30/50 CT10X1PZ (10X800GR) CONGELATO': ('4744', 'kos', 10),
    'CANESTRELLO SGUSCIATO (4X1KG) CONGELATO': ('2179', 'kg', 4),
    'CANESTRELLO SGUSCIATO ADRIATICO': ('1287', 'kg', 0),
    'CANNOLICCHIO OCEANICO (CSX3KG)': ('1455', 'kg', 3),
    'CAPPALUNGA/CANNOLICCHIO (TABACCHINA) VASCH.X1KG DISSABBIATA CONGELATA': ('2250', 'kg', 4),
    'CAPPALUNGA/CANNOLICCHIO DISSABBIATA (CT4 X1KG) CONGELATA': ('5956', 'kg', 4),
    'CAPPASANTA ATL M/GUSCIO IQF (CT5KG) 9/11 SCOZIA CONGELATO COOMBE': ('3141', 'kg', 5),
    'CAPPASANTA ATL M/GUSCIO IQF (CTX5KG) 9/11 SCOZIA CONGELATO MCDUFF BOLLINO ROSSO': ('2297', 'kg', 5),
    'CAPPASANTA ATLANTICA INTERA': ('1530', 'kg', 6),
    'CAPPASANTA ATLANTICA INTERA IQF (CT6KG) FRANCIA CONGELATA': ('2600', 'kg', 6),
    'CAPPASANTA ATLANTICA M/GUSCIO (1X3)': ('1537', 'kg', 0),
    'CAPPASANTA DEL PACIFICO M/G 20/30 IQF PERU CT5PZ (800GR) CONGELATO': ('3254', 'kos', 5),
    'CAPPASANTA DEL PACIFICO SGUS.30/40 (CTX10X800GR) IQF PERU CONGELATA': ('2145', 'kos', 10),
    'CARPACCIO DI GAMBERO ROSA CT(12X10X60GR) CONGELATO EUROPESCA': ('5712', 'kos', 120),
    'CARPACCIO DI GAMBERO ROSA CT(6X10X50GR) CONGELATO GIACALONE': ('3240', 'kos', 60),
    'CARPACCIO DI GAMBERO ROSSO CT(12X10X60GR) CONGELATO EUROPESCA': ('4283', 'kos', 120),
    'CARPACCIO DI GAMBERO ROSSO CT(6X10X50GR) CONGELATO GIACALONE': ('3239', 'kos', 60),
    'CARPACCIO DI SCAMPI CT(6X10X50GR) CONGELATO GIACALONE': ('3241', 'kos', 60),
    'CARPACCIO DI SCAMPI CT12 (12X10X60GR) CONGELATO EUROPESCA': ('5747', 'kos', 120),
    'CAVIALE HAUTE CUISINE SEL. WHITE STURGEON 100GR GIAVERI': ('5108', 'kos', 0),
    'CHELE GRANCIPORRO ATLANTICO IQF CONGELATE PESO VARIABILE': ('2634', 'kg', 3),
    'CHELE SURIMI AL SAPORE DI GRANCHIO PANATE CT10X1KG CONGELATE': ('4806', 'kg', 10),
    'CIUFFI CALAMARO 50/100 BLOCCO (CT6X2KG) CONGELATO': ('5156', 'kg', 12),
    'CODA DI ROSPO 1000/2000': ('1590', 'kg', 0),
    'CODA DI ROSPO 500/1000': ('1589', 'kg', 0),
    'CODA DI SCAMPO C/G 100/150 CT9KG(3X3) IRLANDA CONGELATO': ('4578', 'kg', 9),
    'CODA GAMBERO ARGENTINA C1 C/B XL (CT6X2KG) CONGELATO CONARPESA': ('4655', 'kg', 12),
    'CODA GAMBERO ARGENTINA CM C/B (CT6X2KG) CONGELATO PESCANOVA': ('2040', 'kg', 12),
    'CODA GAMBERO ARGENTINO SGU.10/30 CTX10PZ IQF (900GR) CONGELATO FRIO ANTARTIC': ('5360', 'kos', 10),
    'CODA GAMBERO ARGENTINO SGU.10/30 CTX6PZ IQF (800GR) CONGELATO FRIO ANTARTIC': ('3257', 'kos', 6),
    'CODA GAMBERO ARGENTINO SGU.C/CODINO IQF 15/25 (CT6PZX800GR) CONGELATO WOFCO': ('3140', 'kos', 6),
    'CODA GAMBERO ROSA SGUSCIATO SICILIA CT16KG (20X800GR) CONGELATO EUROPESCA': ('2778', 'kg', 16),
    'CODA MAZZANCOLLA TROP. SGU. 21/25 IQF (CT10X1KG) CONGELATO MARE MONTI': ('3216', 'kg', 10),
    'CODA MAZZANCOLLA TROP. SGU. 26/30 IQF (CT10X1KG) CONGELATO MARE MONTI': ('3182', 'kg', 10),
    'CODA MAZZANCOLLA TROP. SGU. 31/35 IQF (CT10X1KG) CONGELATO MARE MONTI': ('3202', 'kg', 10),
    'CODA MAZZANCOLLA TROP. SGU. 36/40 IQF (CT10X1KG) CONGELATO PROEXPO': ('3226', 'kg', 10),
    'CODA MAZZANCOLLA TROP. SGU. 41/50 IQF (CT10X1KG) CONGELATO PROEXPO': ('3217', 'kg', 10),
    'CODA MAZZANCOLLA TROP. SGU. 61/70 IQF (CT10X1KG) CONGELATO SEA PREMIUM': ('3196', 'kg', 10),
    'CODA MAZZANCOLLA TROP. SGU. BROKEN 56/90 IQF (CT10X1KG) CONGELATO SEA PREMIUM': ('2365', 'kg', 10),
    'CODA MAZZANCOLLA TROP.26/30 BUTTERFLY PANATE CT12X1KG CONGELATE STYLE': ('5787', 'kg', 12),
    'CODA MAZZANCOLLA TROPICALE 26/30 CT12KG (6X2KG) CONGELATA MARE E MONTI': ('3040', 'kg', 12),
    'CODA MAZZANCOLLA TROPICALE 31/35 CT12KG (6X2KG) CONGELATA MARE E MONTI': ('3207', 'kg', 12),
    'CODA MAZZANCOLLA TROPICALE 36/40 CT12KG (6X2KG) CONGELATA PROEXPO': ('5727', 'kg', 12),
    'CODA RANA PESCAT. OCEANICA 1400+ IWP (CT18KG) CONGELATA SEA WORLD': ('2915', 'kg', 18),
    'CODA RANA PESCAT. OCEANICA 250/500 IWP (CT20KG) CONGELATA SEA WORLD': ('3160', 'kg', 20),
    'CODA RANA PESCAT. OCEANICA 900/1400 IWP (CT14KG) CONGELATA SEA WORLD': ('3158', 'kg', 14.4),
    'CODA RANA PESCATRICE 100/250 IWP C/B NAMIBIA (CT5KG) CONGELATO': ('3250', 'kg', 5),
    'CODA RANA PESCATRICE 250/500 IWP C/B NAMIBIA (CT5KG) CONGELATO': ('3251', 'kg', 5.1),
    'CODA RANA PESCATRICE 250/500 SUD AFRICA IWP (CTX10/12KG) C/B V/P CONGELATA': ('2043', 'kg', 20),
    'CODA RANA PESCATRICE 500/1000 IWP C/B NAMIBIA (CT5KG) CONGELATO': ('3252', 'kg', 5.25),
    'CODA RANA PESCATRICE 500/1000 NAMIBIA IWP (CT5/6KG) CONGELATE': ('2484', 'kg', 5.25),
    'CODA RANA PESCATRICE 500/1000 SUD AFRICA IQF (CTX10/12KG) C/B V/P CONGELATA': ('2621', 'kg', 10.5),
    'CODA SCAMPO 80/100 C/B IRLANDA (CT3X2KG) CONGELATO DUNDALK': ('2934', 'kg', 6),
    'CODA SCAMPO C/GUSCIO 20/30 IQF CT10PZ (10X700GR) MCDUFF CONGELATO': ('2408', 'kos', 10),
    'CODA SCAMPO C/GUSCIO 22/28 IQF CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA': ('3100', 'kos', 6),
    'CODA SCAMPO C/GUSCIO 29/34 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA': ('3128', 'kos', 6),
    'CODA SCAMPO C/GUSCIO 30/45 IQF CT10PZ (10X700GR) MCDUFF CONGELATO': ('2004', 'kos', 10),
    'CODA SCAMPO SGUSCIATO 30/45 IQF CT10PZ (10X600GR) MCDUFF CONGELATO': ('2406', 'kos', 10),
    'COLATURA DI ALICI 100 ML': ('1346', 'kos', 6),
    'COZZA CILE M/G 60/80 IQF CT10PZ (900GR-PZ) CONGELATA': ('3047', 'kos', 10),
    'COZZA INTERA CILE 60/80 CT5X1KG CONGELATA': ('3219', 'kos', 5),
    'COZZA SBISSATA SPAGNA': ('1501', 'kg', 0),
    'COZZA SGU.TA PRECOTTA 200/300 GALICIA CTX4.5KG CONGELATA': ('4397', 'kg', 4.5),
    'COZZA SGUSCIATA CILE 200/300 IQF CT9.2KG CONGELATA': ('4769', 'kg', 9.2),
    'COZZA SGUSCIATA CILE 200/300 IQF CT9KG CONGELATA': ('3048', 'kg', 9),
    'COZZA SPAGNA': ('1582', 'kg', 5),
    'COZZE BOUCHOT ST. MICHEL PULITE 5KG': ('4885', 'kg', 5),
    'CREMA CON SALMONE 1 KG': ('4774', 'kos', 2),
    'CREMA CON SALMONE 150 G': ('4792', 'kos', 14),
    'CREMA CON TONNO 1 KG': ('4764', 'kos', 2),
    'CREMA CON TONNO 150 G': ('4791', 'kos', 14),
    "CUORE BACCALA' 400/600 IWP CT3KG V/P SURGELATO MONTI": ('4332', 'kg', 3),
    "CUORE DI MERLUZZO D'ALASKA": ('5535', 'kg', 3),
    "CUORE DI MERLUZZO D'ALASKA 1X3KG POLISTIROLO CONGELATO": ('3223', 'kg', 3),
    'CUORE DI MERLUZZO NORDICO 1X3KG POLISTIROLO CONGELATO': ('5198', 'kg', 3),
    'CUORE DI MERLUZZO NORDICO 200/400': ('5441', 'kg', 3),
    'CUORE DI MERLUZZO NORDICO LEGG. SALATO 500+ (CT5KG) CONGELATO ARTICOD': ('4602', 'kg', 5),
    'DENTICE GIBBOSO 1000/2000 PESCATO': ('4360', 'kg', 0),
    'DENTICE GIBBOSO 2000/3000 PESCATO': ('4361', 'kg', 0),
    'DENTICE GIBBOSO 3000/5000 PESCATO': ('4362', 'kg', 0),
    'DENTICE GIBBOSO 5000/9000 PESCATO': ('4936', 'kg', 0),
    'DENTICE GIBBOSO 9000+ PESCATO': ('4938', 'kg', 0),
    'DENTICE MANTECATO DI EDO 1 KG': ('5177', 'kg', 2),
    'DENTICE MANTECATO DI EDO 150 G': ('5176', 'kos', 14),
    'FASOLARO': ('1586', 'kg', 3),
    'FASOLARO M/GUSCIO CT2 CONF. (1CONF.120PZ) CONGELATO': ('3093', 'kos', 2),
    'FASOLARO M/GUSCIO CT2X2KG (2KG-120PEZZI) CONGELATO PESCAORI': ('3068', 'kos', 2),
    'FEGATO RANA PESCATRICE 125 GR': ('5851', 'kos', 0),
    'FILETTI ALICI DEL CANTABRICO IN OLIO OLIVA DA 50 GR (CTX12PZ) AGROMAR': ('5481', 'kos', 12),
    'FILETTI ALICI DEL CANTABRICO IN OLIO OLIVA DA 550 GR (CTX6PZ) AGROMAR': ('5482', 'kos', 6),
    'FILETTI ALICI MARINATE (CT12X1KG)': ('4245', 'kos', 12),
    'FILETTI DI ALICI ADRIATICO IQF (CT3.6KG) CONGELATO': ('3108', 'kg', 3.6),
    'FILETTI DI ALICI ADRIATICO IQF CT3KG CONGELATO': ('3256', 'kg', 3),
    'FILETTI DI ALICI MARINATE CON PREZZEMOLO 1 KG': ('5822', 'kos', 6),
    'FILETTI DI ALICI MARINATE CON PREZZEMOLO 200 GR': ('1042', 'kos', 12),
    'FILETTI PANGASIO 220/400 CTX12KG (4X3KG) CONGELATO': ('2152', 'kg', 12),
    'FILETTO BRANZINO 120/160 IQF CT10PZ (CF700GR) CONGELATO OCEANFISH': ('6234', 'kos', 10),
    'FILETTO BRANZINO 160/200 IQF CT5 KG PP CONGELATO': ('3030', 'kg', 5),
    'FILETTO BRANZINO 80/120 IQF CT3.5 KG PP CONGELATO': ('4979', 'kg', 3.5),
    'FILETTO BRANZINO SQUAM. 1000/1500 (280-350) CT6KG V/P SURGELATO': ('4993', 'kg', 6),
    'FILETTO DI BRANZINO (180/200 GR) TRIM E DEEP SOTTOVUOTO CT 3 KG (6X0.5)SURGELATO': ('2892', 'kg', 3),
    'FILETTO DI HALIBUT DELLA GROELANDIA 400/700 (2X6.81KG) CONGELATO': ('2033', 'kg', 13.62),
    'FILETTO DI MERLUZZO EGLEFINO CONGELATO': ('2307', 'kg', 0),
    'FILETTO DI OMBRINA OCELLATA 800/1200 IWP (CT9/10KG) SURGELATO SEASALFISH': ('5707', 'kg', 8),
    'FILETTO DI ORATA 120/160 IQF CT5KG PP TURCHIA CONGELATO': ('3036', 'kg', 5),
    'FILETTO DI PERSICO AFRICANO 1X3KG CONGELATO': ('2068', 'kg', 3),
    'FILETTO DI PERSICO NILO 300/500 CT6KG IWP CONGELATO': ('5806', 'kg', 6),
    'FILETTO DI RICCIOLA 200/350 IQF CONGELATO KINGFISH': ('3080', 'kg', 5.4),
    'FILETTO DI RICCIOLA HIRAMASA 900/1250 SOTTOVUOTO (CT6/9KG) CONGELATA': ('5596', 'kg', 9.45),
    'FILETTO DI SALMONE 1500/2000 TRIM C S.COHO C/P CONGELATO CILE': ('2264', 'kg', 15),
    'FILETTO DI SALMONE NORVEGIA 4/5 1400/1800 (PESO INTERO)': ('4125', 'kg', 0),
    'FILETTO DI SALMONE NORVEGIA 5/6 1800/2200 (PESO INTERO)': ('4126', 'kg', 0),
    'FILETTO DI SARDINA': ('1292', 'kg', 2),
    'FILETTO DI STOCCAFISSO AMMOLLATO': ('1854', 'kg', 0),
    'FILETTO DI STORIONE CONGELATO': ('2060', 'kg', 6),
    'FILETTO HALIBUT SPAGNA DECONGELATO': ('1551', 'kg', 0),
    'FILETTO MERLUZZO ATL 60/120 CT7KG ARGENTINA SENZA PELLE CONGELATO': ('2709', 'kg', 7),
    'FILETTO MERLUZZO EGLEFINO 100/150': ('1324', 'kg', 0),
    'FILETTO MERLUZZO NORDICO 500/1000 IQF (CTX10KG) CONGELATO JEKA FISH': ('3037', 'kg', 10),
    'FILETTO MOLVA 300/800': ('5653', 'kg', 0),
    'FILETTO NASELLO': ('1443', 'kg', 0),
    'FILETTO OMBRINA OCELLATA SQ. 800/1000 CT 6KG SURGELATO': ('2666', 'kg', 12),
    'FILETTO OMBRINA SQUAM. 4000+ (1500-1800 PZ) SURGELATO': ('5146', 'kg', 15),
    'FILETTO ORATA 120/160 IQF CT10PZ (CF700GR) CONGELATO OCEANFISH': ('2931', 'kos', 10),
    'FILETTO PERSICO AFRICANO (3 KG)': ('1666', 'kg', 0),
    'FILETTO PESCE SAN PIETRO 150/200 IQF 1X3.75 C/PELLE SENZA SPINE CONGELATO': ('2103', 'kg', 3.75),
    'FILETTO PESCE SAN PIETRO 200 UP IQF CT3.75KG C/PELLE SENZA SPINE CONGELATO': ('2574', 'kg', 3.75),
    'FILETTO PLATESSA 00 S/P DEKKER': ('1856', 'kg', 0),
    'FILETTO PLATESSA 1 KG CONGELATO': ('2034', 'kg', 0),
    'FILETTO PLATESSA L S/P DEKKER': ('5225', 'kg', 0),
    'FILETTO SALMERINO 150/200': ('1430', 'kg', 0),
    'FILETTO SALMONE NORVEGIA 1800/2200 (TRIM D) CT12KG IVP SURGELATO': ('5884', 'kg', 12),
    'FILETTO SALMONE ROSSO ALASKA IWP 600/900 CONGELATO': ('3188', 'kg', 9.6),
    'FILETTO SALMONE SUP.NORVEGIA 4/5 1200/1500 PESO NETTO': ('4033', 'kg', 0),
    'FILETTO SALMONE SUP.NORVEGIA 5/6 1800/2200 PESO NETTO': ('4034', 'kg', 10),
    'FILETTO SARDINA (1X2KG) CONGELATO': ('2289', 'kg', 2),
    'FILETTO SCORFANO ATLANTICO IQF (CT10X1KG) 200/300 C/P CONGELATO': ('3186', 'kg', 10),
    'FILETTO TRIGLIA 20/40 IQF CT6X1KG SENEGAL CONGELATA': ('4275', 'kg', 6),
    'FILETTO TROTA NORMALE': ('1564', 'kg', 0),
    'FILETTO TROTA SALMONATA': ('1565', 'kg', 0),
    'FILONE DI TONNO OBESO SUPERFROZEN': ('5286', 'kg', 2.5),
    'FILONE DI TONNO PINNA GIALLA CT 9/11 KG V/P CONGELATO': ('2836', 'kg', 9),
    'FILONE DI TONNO PINNA GIALLA SUPERFROZEN': ('5590', 'kg', 0),
    'FILONE DI TONNO PINNE GIALLE CT 25 KG CONGELATO': ('2990', 'kg', 25),
    'FILONE PESCE SPADA CON PELLE E SENZA OSSO CONGELATO': ('2907', 'kg', 6),
    'FILONE TONNO A PINNE GIALLE (CON VASCHETTA) 3KG CIRCA': ('4090', 'kg', 3),
    'FILONE TONNO A PINNE GIALLE (FRIME NATURALE) 3 KG CIRCA': ('1248', 'kg', 3),
    'FILONE TONNO A PINNE GIALLE (FRIME READY TO EAT) 3 KG CIRCA': ('5469', 'kg', 3),
    'FILONE TONNO A PINNE GIALLE CARTHAGO (SENZA VASCHETTA) 3 KG CIRCA': ('4091', 'kg', 3),
    'FILONE TONNO A PINNE GIALLE II S/VUOTO 3KG CIRCA': ('1103', 'kg', 3),
    'FILONE TONNO ROSSO CONGELATO': ('2594', 'kg', 3),
    'FISH BURGER DI TROTA - VEDI ETICHETTA -': ('1396', 'kg', 0),
    'FRITTO MISTO CRUDO CTX9KG IQF CONGELATO^VEDI ETICHETTA': ('4358', 'kg', 9),
    'FRITTO MISTO EXTRA CRUDO CTX9KG IQF CONGELATO^VEDI ETICHETTA': ('6113', 'kg', 9),
    'FRITTO MISTO IQF CT9KG CONGELATO MESTRE041': ('4317', 'kg', 9),
    'FRITTO MISTO IQF CT9KG CONGELATO STAMPO': ('7052', 'kg', 9),
    'FRITTURA DI PARANZA IQF (CT1X4.5KG) CONGELATA': ('2813', 'kg', 4.5),
    'GAMBERETTO BOREALE VASO 450 GR CONF. 6 PZ': ('1546', 'kos', 0),
    'GAMBERETTO BOREALE VASO 900 GR CONF. 6 PZ': ('1618', 'kos', 6),
    'GAMBERETTO ROSA GAMBERESSA CTX15KG (10X1.5KG) CONGELATA GIACALONE': ('4778', 'kg', 15),
    'GAMBERI GOBBETTI IQF (CTX4.5KG) 160/200 IQF CONGELATI': ('2097', 'kg', 4.5),
    'GAMBERI IN SAOR 1 KG': ('5385', 'kg', 2),
    'GAMBERI IN SAOR 250 G': ('5533', 'kos', 8),
    'GAMBERO ARGENTINO L1 C/B (CT6X2KG) CONGELATO PESCANOVA': ('2760', 'kg', 12),
    'GAMBERO ARGENTINO L2 C/B (CT6X2KG) CONGELATO PESCANOVA': ('2761', 'kg', 12),
    'GAMBERO ROSA TESTA II ADRIATICO BLOCCO CONGELATO': ('4211', 'kg', 4),
    'GAMBERO ROSSO I TOP QUALLITY SICILIA 25/35 (CT12X1KG) CONGELATO GIACALONE': ('2037', 'kg', 12),
    'GAMBERO ROSSO II TOP QUALITY SICILIA 35/45 (CT12X1KG) CONGELATO GIACALONE': ('2921', 'kg', 12),
    'GAMBERO ROSSO III TOP QUALITY SICILIA 45/55 (CT12X1KG) CONGELATO GIACALONE': ('2922', 'kg', 12),
    'GAMBERO SGUSCIATO BOREALE COTTO CT4X2.25G CONGELATO POLAR': ('3229', 'kg', 9),
    'GAMBERO VIOLA I TOP QUALITY SICILIA 25/35 (CT12X1KG) CONGELATO GIACALONE': ('4864', 'kg', 12),
    'GAMBERO VIOLA II TOP QUALITY SICILIA 35/45 (CTX12X1KG) CONGELATO GIACALONE': ('4865', 'kg', 12),
    'GAMBERO VIOLA III TOP QUALITY SICILIA 45/55 (CTX12X1KG) CONGELATO GIACALONE': ('4944', 'kg', 12),
    'GANASCE DI ROSPO': ('1629', 'kg', 0),
    'GHIOZZO GO 1KG CONGELATO': ('2815', 'kg', 4),
    'GRANCEOLA ATLANTICA FEMMINA 500/900': ('1730', 'kg', 0),
    'GRANCEOLA ATLANTICA MASCHIO 1300+': ('5359', 'kg', 0),
    'GRANCEOLA ATLANTICA MASCHIO 800/1300': ('1728', 'kg', 0),
    'GRANCHIO NUOTATORE (GUSCIO TENERO) CONGELATO': ('3192', 'kg', 12),
    'GRANCIPORRO ATLANTICO 600/1200': ('1526', 'kg', 0),
    'INSALATA DI MARE 500 G': ('9094', 'kos', 8),
    'INSALATA DI MARE 500 G SURGELATA': ('6412', 'kos', 8),
    'LASAGNA AI FUNGHI MISTI 2,5 KG SURGELATA': ('5350', 'kg', 5),
    "LASAGNA AL BACCALA' 2,5 KG SURGELATA": ('3029', 'kg', 5),
    "LASAGNA AL RAGU' ALLA BOLOGNESE 2,5 KG SURGELATA": ('3060', 'kg', 5),
    "LASAGNA AL RAGU' DI MANZO 2,5 KG SURGELATA": ('3073', 'kg', 5),
    'LASAGNA ALLA PESCATORA 2,5 KG SURGELATA': ('2773', 'kg', 5),
    'LASAGNA ALLO STORIONE E SALMONE 2,5 KG SURGELATA': ('2771', 'kg', 5),
    'LASAGNA ASPARAGI E PROVOLA AFFUMICATA 2,5 KG SURGELATA': ('3150', 'kg', 5),
    'LASAGNA GAMBERI E ZUCCHINE 2,5 KG SURGELATA': ('2770', 'kg', 5),
    'LASAGNA RADICCHIO E SALSICCIA 2,5 KG SURGELATA': ('5354', 'kg', 5),
    'LASAGNA ZUCCA E PROVOLA AFFUMICATA 2,5 KG SURGELATA': ('5351', 'kg', 5),
    'LATTERINO': ('1543', 'kg', 0),
    'LATTERINO ADRIATICO (VASC X 1KG ) CONGELATO': ('2220', 'kg', 4),
    'LATTERINO TURCHIA IQF CT6KG (12X500GR) CONGELATO': ('2403', 'kg', 6),
    'MAZZANCOLLA III ADRIATICO (4X1KG) SURGELATO': ('5676', 'kg', 4),
    'MAZZANCOLLA IN SAOR 250 G': ('5476', 'kos', 6),
    'MAZZANCOLLA IV ADRIATICO (4X1KG) SURGELATO': ('5154', 'kg', 4),
    'MAZZANCOLLA M ADRIATICO 40/55 (4X1KG) CONGELATA': ('2386', 'kg', 4),
    'MAZZANCOLLA MG ADRIATICO 30/40 (4X1KG) CONGELATO': ('2916', 'kg', 4),
    'MAZZANCOLLA OCEANICA T2 TUNISIA CT12KG (12X1KG) CONGELATO': ('3120', 'kg', 12),
    'MAZZANCOLLA P ADRIATICO 55/70 (4X1KG) CONGELATA': ('5345', 'kg', 4),
    'MAZZANCOLLA PACIFICO CALEDONIA 20/30 (CT6X1KG) CONGELATA': ('4382', 'kg', 6),
    'MAZZANCOLLA TROPICALE 20/30 INTERA CT12KG (6X2KG) CONGELATO LA PEN': ('2596', 'kg', 12),
    'MAZZANCOLLA TROPICALE 30/40 INTERA CT12KG (6X2KG) CONGELATA LAN PEN': ('2138', 'kg', 12),
    'MELANZANE ALLA PARMIGIANA 2,5 KG SURGELATE': ('2776', 'kg', 5),
    'MERLUZZO NORDICO II': ('1919', 'kg', 0),
    'MOLO INTERO ESTERO': ('1117', 'kg', 0),
    'MOSCARDINO I ADRIATICO BLOCCO 5/6KG CONGELATO': ('2411', 'kg', 6),
    'MOSCARDINO II ADRIATICO BLOCCO 6KG CONGELATO': ('2412', 'kg', 6),
    'MOSCARDINO SPAGNA': ('1133', 'kg', 0),
    'MOSCARDINO TUNISIA 130/200G CT12KG(4X3KG) CONGELATO "G"': ('7025', 'kg', 12),
    'MOSCARDINO TUNISIA 200/300G CT12KG(4X3KG) CONGELATO "GG"': ('4368', 'kg', 12),
    'MOSCARDINO TUNISIA 30/60G CT12KG(4X3KG) CONGELATO "PP"': ('5999', 'kg', 12),
    'MOSCARDINO TUNISIA 60/90G CT12KG (4X3KG) CONGELATO "P"': ('2383', 'kg', 12),
    'MOSCARDINO TUNISIA 90/130G CT12KG(4X3KG) CONGELATO "M"': ('2526', 'kg', 12),
    'NERO DI SEPPIA BLISTER 2X4GR AST.8GR LA NEF': ('1068', 'kos', 25),
    'NERO DI SEPPIA VASO (500 GR) CT12 VASI LA NEF': ('5473', 'kos', 12),
    "NUGGETS DI MERLUZZO D'ALASKA IQF CTX4.5KG CONGELATI": ('2280', 'kg', 4.5),
    'OMBRINA BOCCADORO CROAZIA 3000/4000 CROMARIS': ('1012', 'kg', 0),
    'OMBRINA BOCCADORO CROAZIA 4000+ CROMARIS': ('1416', 'kg', 0),
    'OMBRINA OCELLATA 3000/5000': ('1445', 'kg', 0),
    'ORATA CROAZIA 1000/1500 CROMARIS': ('5965', 'kg', 0),
    'ORATA CROAZIA 200/300': ('5075', 'kg', 0),
    'ORATA CROAZIA 300/400': ('4348', 'kg', 0),
    'ORATA CROAZIA 300/400 CROMARIS': ('5875', 'kg', 0),
    'ORATA CROAZIA 400/600': ('4349', 'kg', 0),
    'ORATA CROAZIA 400/600 CROMARIS': ('5876', 'kg', 0),
    'ORATA CROAZIA 600/800 CROMARIS': ('5877', 'kg', 0),
    'ORATA CROAZIA 800/1000 CROMARIS': ('5878', 'kg', 0),
    'ORATA GRECIA 200/300': ('1400', 'kg', 0),
    'ORATA GRECIA 300/400': ('1401', 'kg', 0),
    'ORATA GRECIA 400/600': ('1402', 'kg', 0),
    'ORATA GRECIA 600/800': ('1403', 'kg', 0),
    'ORATA PESCATA 300/500': ('1870', 'kg', 0),
    'OSTRICA BELON PIATTA G LA NATURELLE 25 PZ (1.89 KG)': ('5543', 'kos', 0),
    'OSTRICA CONCAVA "LA MIGNON DI GORO" N.6 - 20 PZ (500GR)': ('5287', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE CUVEE PRESTIGE N. 2 - 24 PZ (2.50 KG)': ('1784', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE GEAY N. 3 - 12 PZ (1 KG)': ('5202', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE GILLARDEAU N. 2 - 24 PZ (2.750)': ('4082', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE GILLARDEAU N.3 - 24 PZ (1.75 KG) MOJEN': ('5280', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE KRYSTALE N.2 - 24 PZ (2.75 KG)': ('4461', 'kos', 0),
    "OSTRICA CONCAVA SPECIALE L'EMERAUDE N.3 - 24 PZ (2 KG)": ('4303', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE LAMBERT N.3 - 24 PZ ( 2.25 KG)': ('4473', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE LEGRIS N. 3 - 24 PZ (2.25 KG)': ('5148', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE TSARSKAYA N. 3 - 36 PZ (2.50 KG)': ('4883', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE UTAH BEACH N. 3 - 24 PZ (2 KG)': ('4884', 'kos', 0),
    'OSTRICA CONCAVA SPECIALE VENDEENNES N.3-12 PZ (1KG)': ('1200', 'kos', 0),
    'OSTRICA PERLINA DEL DELTA N. 6 - 21 PZ (0.80 KG)': ('5333', 'kos', 0),
    "OSTRICA ROSA TARBOURIECH DELTA DEL PO' N.3 - 24 PZ (2.25 KG)": ('5591', 'kos', 0),
    'PAELLA 2 KG SURGELATA': ('5740', 'kg', 4),
    'PAGRO INDOPACIFICO N.4 NUOVA ZELANDA (CTX10/12KG) CONGELATO RED SNAPPER': ('2070', 'kg', 10),
    'PAGRO INDOPACIFICO N.5 NUOVA ZELANDA (CTX10/12KG) CONGELATO RED SNAPPER': ('2462', 'kg', 12.5),
    'PAGRO MAGGIORE 1000+': ('1850', 'kg', 0),
    'PAGRO MAGGIORE 600/800': ('3554', 'kg', 0),
    'PAGRO MAGGIORE 800/1000': ('5324', 'kg', 0),
    'PATATE FRITTE MC CAIN 9/9 SURGELATE (CT 5X2.5KG)': ('2635', 'kg', 12.5),
    'PERLE AL LIMONE E PEPE VASO GR. 90 (CF12PZ)': ('5120', 'kos', 12),
    'PERLE AL SUCCO DI YUZU VASO GR. 90 (CF12X1)': ('4752', 'kos', 12),
    "PERLE ALL' ACETO BALSAMICO VASO GR. 90 (CF12PZ)": ('5174', 'kos', 12),
    "PERLE ALL' ACETO E SCALOGNO VASO GR. 90 (CF12PZ)": ('5173', 'kos', 12),
    'PESCE SAN PIETRO 1000/2000 MAROCCO': ('1939', 'kg', 0),
    'PESCE SAN PIETRO 2000/3000 MAROCCO': ('1718', 'kg', 0),
    'PESCE SPADA A FETTE IQF CTX7.2KG CONGELATO': ('2139', 'kg', 7.2),
    'PESCE SPADA AFFUMICATO FILONE CONGELATO': ('5890', 'kg', 0),
    'PESCE SPADA FILONE CONGELATO': ('2079', 'kg', 9),
    'PESCE SPADA FILONE EXTRA 3 KG CIRCA DECONGELATO': ('6054', 'kg', 3),
    'PESCE SPADA FRESCO SPAGNA': ('1141', 'kg', 0),
    'PLANCTON MARINO 15 GR- VEDI ETICHETTA -': ('1359', 'kos', 0),
    'POLIPETTI IN UMIDO 1 KG': ('5534', 'kg', 2),
    'POLIPETTI IN UMIDO 1 KG SURGELATI': ('3173', 'kg', 2),
    'POLIPETTI IN UMIDO 200 G': ('5671', 'kos', 10),
    'POLIPETTI IN UMIDO 200 G SURGELATI': ('3149', 'kos', 10),
    'POLIPETTI PULITI INDIA 40/60 IQF (10X800GR) CONGELATO': ('2661', 'kos', 10),
    'POLIPETTI PULITI INDIA 60UP IQF (10X800GR) CONGELATO': ('2611', 'kos', 10),
    'POLPA CAPPASANTA GIAPPONE IQF 10/20 NO/COR CT10KG(10X1KG) CONGELATO HOKKAIDO': ('4586', 'kg', 10),
    'POLPA CAPPASANTA NATURALE 30/40 8X500GR(CT4KG) CONGELATA SOFRIMAR': ('2895', 'kg', 4),
    'POLPA CAPPASANTA OCEANICA VASO (10X1KG) CONGELATO PREMIUM QUALITY': ('2502', 'kos', 10),
    'POLPA CAPPASANTA SCOZIA 8/12 C/CORALLO IQF CT10PZ (10X800GR) CONGELATA': ('2586', 'kos', 10),
    'POLPA CARNE NUOTATORE BLU CT6PZ (200GR AL PZ) ESTRATTA DAL CARAPACE': ('4642', 'kos', 6),
    'POLPA CARNE NUOTATORE GIALLA CT6PZ (200GR AL PZ) ESTRATTA DA ZAMPE E CHELE': ('4323', 'kos', 6),
    'POLPA DI ASTICE AMERICANO CRUDO DECORT. P/V (25PZ DA120/150GR) IVP CONGELATO': ('3129', 'kg', 3.5),
    'POLPA DI GRANCHIO (500 GR) CONGELATA': ('2838', 'kg', 5),
    'POLPA DI GRANCHIO PASTORIZZATA (500GR)': ('1142', 'kg', 5),
    'POLPA DI SALMONE (CT 6X1KG) CONGELATA': ('7044', 'kg', 0),
    'POLPA RICCIO DI MARE NATURALE CT45PZX100GR CONGELATO IN VASETTO': ('3234', 'kos', 45),
    'POLPA RICCIO DI MARE NATURALE CT60PZX100GR CONGELATO IN VASETTO': ('3209', 'kos', 60),
    'POLPA RICCIO VASO (55GR)': ('5037', 'kos', 24),
    'POLPA STOCCAFISSO AL VAPORE 1 KG SURGELATO': ('1313', 'kg', 4),
    'POLPO 1000/2000 BLOCCO 5KG CONGELATO': ('2024', 'kg', 5),
    'POLPO PP 40/80GR (CT6X3KG) CONGELATO GIACALONE': ('2023', 'kg', 18),
    'POLPO SCOGLIO': ('1878', 'kg', 0),
    'PREPARATO PER RISOTTO IQF 5KG CONGELATO ALEMAR': ('2616', 'kg', 5),
    'RANA PESCATRICE 1000/2000': ('1627', 'kg', 0),
    'RANA PESCATRICE 500/1000': ('5485', 'kg', 0),
    'RICCIOLA 4/6 ALLEVATA SPAGNA': ('5438', 'kg', 0),
    'RICCIOLA OCEANICA ALLEVATA 800/1500': ('4309', 'kg', 0),
    'RICCIOLA OCEANICA FRESCA 3/5000': ('4334', 'kg', 0),
    'RITAGLI DI SALMONE AFFUMICATO NORVEGIA 500 GR NEF': ('4206', 'kos', 6),
    'RITAGLI DI TONNO PINNA GIALLA CT 10X1KG CONGELATO AMACORE': ('2699', 'kg', 10),
    'ROMBO CHIODATO 1000/1500': ('1842', 'kg', 0),
    'ROMBO CHIODATO 1500/2000': ('1843', 'kg', 0),
    'ROMBO CHIODATO 2000/3000': ('4444', 'kg', 0),
    'ROMBO CHIODATO 3000/4000': ('4960', 'kg', 0),
    'ROMBO CHIODATO 4000/5000': ('1429', 'kg', 0),
    'ROMBO CHIODATO 800/1000': ('1839', 'kg', 0),
    'ROMBO CHIODATO OLANDA 500/1000': ('4523', 'kg', 0),
    'SAKU DI TONNO 250/350 S/SPINE S/PELLE IQF IVP (CT10KG) COGELATO': ('5558', 'kg', 10),
    'SALMONE AFFUMICATO NORVEGIA 90GR (CT10BUSTE) LA NEF': ('5055', 'kos', 10),
    'SALMONE AFFUMICATO NORVEGIA PREAFFETTATO 1 KG (CT5X1KG) LA NEF': ('1342', 'kos', 5),
    'SALMONE ROSSO SELVAGGIO IQF PZ DA 2/3KG (CTX25 KG) CONGELATO EVISCERATO SENZA TESTA ALASKA': ('2115', 'kg', 25),
    'SALMONE SCOZIA 4000/5000 LABEL ROUGE': ('1959', 'kg', 0),
    'SALMONE SCOZIA 5000/6000 LABEL ROUGE': ('1859', 'kg', 0),
    'SALMONE SUP.NORVEGIA 4/5': ('1721', 'kg', 20),
    'SALMONE SUP.NORVEGIA 5/6': ('1722', 'kg', 20),
    'SARDA IN SAOR 1 KG': ('6242', 'kg', 2),
    'SARDA IN SAOR 250 G': ('5527', 'kos', 8),
    'SARDINA CS7KG CONGELATA IN CS DA 7KG BLOCCO IN POLISTIROLO': ('2402', 'kg', 7),
    'SARDINA DECAPITATA IQF CT10KG CONGELATO': ('4643', 'kg', 10),
    'SARDINA SOTTO SALE IN LATTA X 5 KG': ('1761', 'kg', 5),
    'SARDINA SPAGNA CONGELATA': ('2123', 'kg', 0),
    'SCAMPO 02/04 CTX12PZ (12X800GR) CONGELATO LESO DANIMARCA': ('3032', 'kos', 12),
    'SCAMPO 04/07 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA': ('3033', 'kos', 6),
    'SCAMPO 10/15 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO': ('4573', 'kg', 9),
    'SCAMPO 10/15 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO': ('2876', 'kg', 9),
    'SCAMPO 13/16 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA': ('3034', 'kos', 6),
    'SCAMPO 13/16 SCOZIA CTX6PZ (6X750) CONGELATO MCDUFF': ('2498', 'kos', 6),
    'SCAMPO 16/20 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO': ('4574', 'kg', 9),
    'SCAMPO 16/20 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO': ('2877', 'kg', 9),
    'SCAMPO 17/20 SCOZIA (CT6PZX750GR) CONGELATO MCDUFF': ('2493', 'kos', 6),
    'SCAMPO 21/30 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO': ('4575', 'kg', 9),
    'SCAMPO 21/30 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO': ('4657', 'kg', 9),
    'SCAMPO 21/30 SCOZIA (CT6PZX750GR) CONGELATO MCDUFF': ('2534', 'kos', 6),
    'SCAMPO 31/40 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO': ('4634', 'kg', 9),
    'SCAMPO 31/40 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO': ('2879', 'kg', 9),
    'SCAMPO 4/7 DANIMARCA (CT6PZX700GR) CONGELATO MARIUS': ('3069', 'kos', 6),
    'SCAMPO 41/50 IRLANDA C/B C/CORALLO (CT3X3KG) LABADIE CONGELATO': ('3248', 'kg', 9),
    'SCAMPO 5/10 C/B PORCUPINE IRL CTX9KG (3X3) CONGELATO': ('2849', 'kg', 9),
    'SCAMPO 5/10 IRLANDA C/B (CT3X3KG) LABADIE CONGELATO': ('4572', 'kg', 9),
    'SCAMPO 8/10 SCOZIA EXTRA C/B (CT3KG) CONGELATO': ('4588', 'kg', 3),
    'SCAMPO 8/12 CTX6PZ (6X800GR) CONGELATO LESO DANIMARCA': ('2546', 'kos', 6),
    'SCAMPO 8/12 SCOZIA (CT6PZDA 700GR) CONGELATO OROMAR': ('2351', 'kos', 6),
    'SCAMPO SGUSCIATO III CONGELATO 10X500GR': ('2875', 'kg', 5),
    'SCHIE-GAMBERO GRIGIO SGUSCIATE DA 500 GR': ('4405', 'kg', 0),
    'SCORFANO 1000/2000 MAROCCO': ('1363', 'kg', 0),
    'SEPPIA BIANCA GROSSA (CSX7KG) CONGELATA': ('2363', 'kg', 7),
    'SEPPIA BIANCA MEDIA (CS DA 5KG) CONGELATA': ('2089', 'kg', 5),
    'SEPPIA GROSSA PULITA CS7KG DECONGELATA 500/1000': ('1541', 'kg', 7),
    'SEPPIA IN NERO 1 KG': ('9223', 'kg', 2),
    'SEPPIA IN NERO 1 KG SURGELATA': ('5065', 'kg', 2),
    'SEPPIA IN NERO 200 G': ('5526', 'kos', 10),
    'SEPPIA IN NERO 200 G SURGELATA': ('5478', 'kos', 10),
    'SEPPIA IN UMIDO 1 KG': ('9216', 'kg', 2),
    'SEPPIA IN UMIDO 1 KG SURGELATA': ('3175', 'kg', 2),
    'SEPPIA IN UMIDO 200 G SURGELATA': ('5522', 'kos', 10),
    'SEPPIA INDOPACIFICA 13/20 PULITA IQF CTX10PZ (10X800GR) CONGELATA': ('4875', 'kos', 10),
    'SEPPIA INDOPACIFICA 40/60 IQF INDIA (CT10X800GR) CONGELATA': ('3053', 'kos', 10),
    'SEPPIA INDOPACIFICA 60-UP IQF CT12PZ (12X800GR) CONGELATO': ('3194', 'kos', 12),
    'SEPPIA INDOPACIFICA 8/12 PULITA IQF CTX10PZ (10X800GR) CONGELATA': ('4877', 'kos', 10),
    'SEPPIA NERA 100/300 BLOCCO 4 KG FRANCIA CONGELATO': ('2000', 'kg', 4),
    'SEPPIA NERA 100/300 ESTERA': ('1935', 'kg', 0),
    'SEPPIA NERA 100/300 OLANDA 5 KG POLISTIROLO CONGELATA': ('3019', 'kg', 5),
    'SEPPIA NERA 300/500 FRANCIA': ('1176', 'kg', 0),
    'SEPPIA NERA 300/500 IQF SURGELATO': ('4644', 'kg', 0),
    'SEPPIA NERA 500/1000 ESTERA IQF SURGELATO': ('2644', 'kg', 0),
    'SEPPIA NERA 500/1000 FRANCIA POLISTIROLO CONGELATA': ('2899', 'kg', 5),
    'SEPPIA NERA BLOCCO 100/300 CT5KG CONGELATO': ('3204', 'kg', 5),
    'SEPPIA NERA BLOCCO 500/1000 CT20KG CONGELATO': ('3203', 'kg', 20),
    'SEPPIA NERA CHOCO 3P SENEGAL BLOCCO CTX13/15KG V/PESO CONGELATA': ('2271', 'kg', 25),
    'SEPPIA NERA EXTRA (CT28X500GR) CONGELATA GIACALONE': ('3143', 'kg', 14),
    'SEPPIA NERA I (150/300) STRASCICO CONGELATA': ('5759', 'kg', 6),
    'SEPPIA NERA I CONGELATA': ('2394', 'kg', 5),
    'SEPPIA NERA II (100/200) BLOCCO ADRIATICO CONGELATA': ('4232', 'kg', 5),
    'SEPPIA NERA II (80/150) STRASCICO BLOCCO 5 KG CONGELATA': ('2840', 'kg', 5),
    'SEPPIA PICCOLA PULITA CS5KG DECONGELATA 100/200': ('1540', 'kg', 5),
    'SEPPIA PULITA 1000/1500 IQF (CTX5KG) OLANDA CONGELATA': ('3237', 'kg', 5),
    'SEPPIA PULITA 1000/2000 IQF (CTX6KG) CONGELATA UK': ('3116', 'kg', 6),
    'SEPPIA PULITA 1500/2000 IQF (CTX10KG) MAROCCO CONGELATA ALTOMARE': ('2958', 'kg', 10),
    'SEPPIA PULITA 2000/3000 IQF (CTX10KG) MAROCCO CONGELATA ALTOMARE': ('2567', 'kg', 10),
    'SEPPIA PULITA 500/1000 IQF (CTX6KG) CONGELATA UK': ('3117', 'kg', 6),
    'SEPPIA PULITA T5 30/50 TUNISIA IQF (CT1X8KG) CONGELATA': ('2087', 'kg', 8),
    'SEPPIE IN UMIDO 200 G': ('5528', 'kos', 10),
    'SEPPIETTA VASCH.X1,5KG CONGELATA': ('3168', 'kg', 6),
    'SGOMBRO FRANCIA 3/5 PZ': ('1524', 'kg', 0),
    'SGOMBRO SPAGNA': ('1384', 'kg', 0),
    'SMERIGLIO A FETTE CON PELLE (CT8KG) PORTOGALLO CONGELATO': ('2041', 'kg', 8),
    'SOASO ESTERO 200/500': ('5028', 'kg', 0),
    'SOASO ESTERO 500/1000': ('1160', 'kg', 0),
    'SOGLIOLA 03 250/350 OLANDA IQF CT7KG CONGELATO DAYSEADAY': ('4327', 'kg', 7),
    'SOGLIOLA 03 ADRIATICO 200/250 IVP CT6KG V/P CONGELATO': ('2582', 'kg', 7),
    'SOGLIOLA 04 160/200 OLANDA IQF CT7KG CONGELATO DAYSEADAY': ('2380', 'kg', 7),
    'SOGLIOLA 04 ADRIATICO 150/200 IVP CT6KG V/P CONGELATO': ('2581', 'kg', 9),
    'SOGLIOLA 05 ADRIATICO 100/150 IVP CT6KG V/P CONGELATA': ('2059', 'kg', 9),
    'SOGLIOLA ALLEVATA 400/600': ('6225', 'kg', 0),
    'SPIEDINO GHIOTTO': ('4492', 'kg', 1.5),
    'STOCCAFISSO AMMOLLATO': ('1860', 'kg', 3),
    'STOCCAFISSO AMMOLLATO PULITO SURGELATO': ('5704', 'kg', 10),
    'STOCCAFISSO SECCO PRESSATO "IM" 600/700': ('1767', 'kg', 18),
    'STRISCE DI TOTANO GIGANTE DEL PACIFICO IN SALAMOIA DECONGELATO': ('1702', 'kg', 3),
    'SUGO ALLA BUSARA DI SCAMPI 1 KG': ('4621', 'kg', 2),
    'SUGO ALLA BUSARA DI SCAMPI 1 KG SURGELATO': ('5722', 'kg', 2),
    'SUGO ALLA BUSARA DI SCAMPI 200 G': ('9235', 'kos', 10),
    'SUGO ALLA BUSARA DI SCAMPI 200 G SURGELATO': ('4269', 'kos', 10),
    'SUGO ALLA SCOGLIERA 1 KG': ('9217', 'kg', 2),
    'SUGO ALLA SCOGLIERA 1 KG SURGELATO': ('9025', 'kg', 2),
    'SUGO ALLA SCOGLIERA 200 G': ('6435', 'kos', 10),
    'SUGO ALLA SCOGLIERA 200 G SURGELATO': ('5716', 'kos', 10),
    'SUGO CAPPESANTE E ZUCCHINE 1 KG SURGELATO': ('9051', 'kg', 2),
    'SUGO CAPPESANTE E ZUCCHINE 200 G SURGELATO': ('9047', 'kos', 10),
    'SUGO COZZE SGUSCIATE IN ROSSO 1 KG': ('5516', 'kg', 2),
    'SUGO COZZE SGUSCIATE IN ROSSO 1 KG SURGELATO': ('6166', 'kg', 2),
    'SUGO COZZE SGUSCIATE IN ROSSO 200 G': ('5517', 'kos', 10),
    'SUGO COZZE SGUSCIATE IN ROSSO 200 G SURGELATO': ('3172', 'kos', 10),
    'SUGO DI PESCE SPADA ALLA MEDITERRANEA 1 KG': ('9222', 'kg', 2),
    'SUGO DI PESCE SPADA ALLA MEDITERRANEA 1 KG SURGELATO': ('4639', 'kg', 2),
    'SUGO DI PESCE SPADA ALLA MEDITERRANEA 200 G': ('5744', 'kos', 10),
    'SUGO DI PESCE SPADA ALLA MEDITERRANEA 200 G SURGELATO': ('4826', 'kos', 10),
    'SUGO GAMBERI E ASPARAGI 1 KG': ('9242', 'kg', 2),
    'SUGO GAMBERI E ASPARAGI 1 KG SURGELATO': ('9045', 'kg', 2),
    'SUGO GAMBERI E ASPARAGI 200 G': ('6122', 'kos', 10),
    'SUGO GAMBERI E ASPARAGI 200 G SURGELATO': ('3171', 'kos', 10),
    'SUGO GAMBERI E ZUCCHINE 1 KG SURGELATO': ('4768', 'kg', 2),
    'SUGO GAMBERI E ZUCCHINE 200 G SURGELATO': ('6101', 'kos', 10),
    'SUGO VONGOLE SGUSCIATE IN BIANCO 1 KG': ('9221', 'kg', 2),
    'SUGO VONGOLE SGUSCIATE IN BIANCO 1 KG SURGELATO': ('3174', 'kg', 2),
    'SUGO VONGOLE SGUSCIATE IN BIANCO 200 G': ('5530', 'kos', 10),
    'SUGO VONGOLE SGUSCIATE IN BIANCO 200 G SURGELATO': ('3177', 'kos', 10),
    'SURIMI GUSTO GAMBERO (CT20PZX500GR) CONGELATO SEAPACK': ('4494', 'kos', 20),
    'SURIMI VASO 450 GR': ('1547', 'kos', 6),
    'SURIMI VASO 900 GR': ('1569', 'kos', 6),
    'T1 3000+ POLPO FIORE MAROCCO IQF (CT12/15KG) V/P CONGELATO SAITO': ('2566', 'kg', 14),
    'T3 2000/3000 POLPO FIORE MAROCCO IQF (CT12KG) CONGELATO SAITO': ('3224', 'kg', 12),
    'T3 POLPO VASCHETTA 2000/3000 CT14/16KG CONGELATO - MOYSEAFOOD': ('4065', 'kg', 15),
    'T4 1500/2000 POLPO FIORE IQF MAROCCO IQF (CT12KG) CONGELATO SAITO': ('2708', 'kg', 12),
    'T5 1200/1500 POLPO FIORE IQF MAROCCO (CT12KG) CONGELATO SAITO': ('2707', 'kg', 12),
    'T6 800/1200 POLPO FIORE IQF MAROCCO (CT12KG) CONGELATO SAITO': ('3225', 'kg', 12),
    'T6 POLPO 800/1200 MAROCCO BLOCCO CTX30KG CONGELATO': ('2881', 'kg', 30),
    'TARTARE DI GAMBERO ROSSO CT (12X10X80GR) CONGELATO EUROPESCA': ('2832', 'kos', 12),
    'TARTUFO': ('1583', 'kg', 0),
    'TENTACOLI (CIUFFI) DI TOTANO IN SALAMOIA DECONGELATO': ('4422', 'kg', 3),
    'TENTACOLI DI POLPO COTTO 100/150 (CT4X1.5KG) CONGELATO - MOYSAEFOOD': ('2532', 'kg', 6),
    'TENTACOLI DI TOTANO COTTI E TAGLIATI IQF CT5PZ (5PZX800GR) CONGELATO PERU': ('3195', 'kos', 5),
    'TENTACOLI TOTANO GIG.DEL PACIF. CIUFFO CRUDO 3/+ CONGELATO': ('3031', 'kg', 6),
    'TONNO AFFUMICATO A FILONE': ('1691', 'kg', 0),
    'TRACINA 100/200': ('1146', 'kg', 0),
    'TRIGLIA DI SCOGLIO 100/200 OLANDA': ('4352', 'kg', 3),
    'TRIGLIA DI SCOGLIO 200/400 OLANDA': ('4290', 'kg', 0),
    'TROTA NORMALE EVISCERATA': ('1466', 'kg', 0),
    'TROTA NORMALE INTERA': ('1560', 'kg', 0),
    'TROTA SALMONATA EVISCERATA': ('1563', 'kg', 0),
    'TROTA SALMONATA INTERA': ('1561', 'kg', 0),
    'TUBI TOTANO 200/400 BLOCCO CTX10KG GIGANTE DEL PACIFICO CONGELATO': ('3020', 'kg', 10),
    'UOVA DI ARINGA AFFUMICATA 120 G PESCAVIAR': ('4827', 'kos', 12),
    'UOVA DI LOMPO NERO 100 GR VASETTO (CTX12PZ) * VEDI ETICHETTA': ('4585', 'kos', 12),
    'UOVA DI LOMPO ROSSO 100 GR VASETTO (CTX12PZ) * VEDI ETICHETTA': ('4739', 'kos', 12),
    'UOVA DI SALMONE SELVAGGIO DA 50 GR PESCAVIAR': ('4841', 'kos', 6),
    'UOVA DI SALMONE SELVAGGIO KETA 50GR (CT12PZ) LA NEF': ('1210', 'kos', 12),
    'UOVA DI SEPPIA CS3KG DECONGELATO': ('1209', 'kg', 3),
    'UOVA DI SEPPIA CT10X1KG MAROCCO CONGELATE': ('2946', 'kg', 10),
    'UOVA DI SEPPIA IQF CT8KG MAROCCO CONGELATE': ('3134', 'kg', 8),
    'UOVA DI SEPPIA VASCH.X1KG IQF MAROCCO CONGELATO ECUASCHRIMP': ('6202', 'kg', 4),
    'VONGOLA DEL PACIFICO INTERA COTTA MARRONE CT4.8KG (12PZX400G) CONGELATA': ('5599', 'kg', 4.8),
    'VONGOLA LUPINI GELO IQF ADRIATICO GROSSA CT4KG CONGELATO': ('3027', 'kg', 4),
    'VONGOLA O LUPINO GROSSE *VEDERE ETICHETTA*': ('1424', 'kg', 0),
    'VONGOLA O LUPINO MEDIO *VEDI ETICHETTA*': ('1174', 'kg', 5),
    'VONGOLA O LUPINO TURBO *VEDERE ETICHETTA': ('5070', 'kg', 5),
    'VONGOLE POLPA 700/1000 CT10PZ (10X800GR) BUSTA IQF VIETNAM CONGELATE': ('2245', 'kos', 10),
    'VONGOLE VERACI GROSSE *VEDI ETICHETTA': ('1661', 'kg', 5),
    'VONGOLE VERACI SUPER *VEDI ETICHETTA': ('4202', 'kg', 0),
}


# Alemar šifra → naša šifra (Minimax). Popravki in novi artikli: »Alemar cenik« → »Naše šifre«.
_NASE_SIFRE = {
    '1012': 'KORSH3000', '1042': 'SDNRX0003', '1068': 'CRNRX0400', '1086': 'BRASG0200', '1087': 'BRASG0300',
    '1088': 'BRASG04600', '1089': 'BRASG0600', '1090': 'BRASG0800', '1096': 'BRASH0800', '1097': 'BRASH1000',
    '1103': 'TUNSS0100', '1117': 'MOLSF0000', '1133': 'MHOSX0000', '1146': 'MZMSH0000', '1160': 'ROGSD0500',
    '1174': 'VENSX0000', '1200': 'OSTSF0302', '1201': 'JASSE0003', '1203': 'BOTRX0000', '1210': 'KAVRX0000',
    '1240': 'JASSK0000', '1274': 'JASSE0004', '1287': 'KANSX0002', '1292': 'SARSH0002', '1313': 'POLZX1001',
    '1334': 'MSPRX0000', '1342': 'LOSDN0500', '1346': 'INCRX0003', '1363': 'SKRSH1000', '1384': 'SKUSS0000',
    '1396': 'POSRI0000', '1397': 'BRASH0600', '1400': 'ORASG0200', '1401': 'ORASG0300', '1402': 'ORASG0400',
    '1403': 'ORASG0600', '1416': 'KORSH4000', '1424': 'VENSX0000', '1443': 'OSLSF0002', '1445': 'KORST4000',
    '1455': 'KPLSN0000', '1501': 'PEDSS0000', '1524': 'SKUSF0000', '1526': 'MPASX0000', '1530': 'KAPSA0000',
    '1532': 'JASSE0002', '1537': 'KAPSA0100', '1540': 'SIPSX0000', '1541': 'SIPSX0000', '1543': 'GIRSH0000',
    '1546': 'KOZRX0000', '1547': 'SURRX0000', '1561': 'LPOSI0000', '1563': 'LPOSI0001', '1565': 'LPOSI0002',
    '1566': 'JEGSX0000', '1582': 'PEDSS0000', '1583': 'DONSH0000', '1586': 'FAZSX0000', '1590': 'MZASX1002',
    '1618': 'KOZRX0001', '1627': 'MZASH1000', '1629': 'MZARX0000', '1661': 'VONSH0000', '1666': 'NOSSX0002',
    '1673': 'BRASS1000', '1680': 'JASSE0000', '1691': 'TUNDX0000', '1718': 'KOVSM2000', '1721': 'LOSSX4000',
    '1722': 'LOSSX5000', '1728': 'RAKSA0000', '1730': 'RAKSH0000', '1767': 'POLRX0001', '1784': 'OSTSF0204',
    '1839': 'ROMSP0800', '1842': 'ROMSP1000', '1843': 'ROMSS1500', '1850': 'PAGSG1000', '1860': 'QPOLRX1001',
    '1870': 'ORASD1400', '1878': 'HOBSH0000', '1919': 'POLRX0000', '1935': 'SIPSX1000', '1939': 'KOVSI1000',
    '1943': 'BRASS1500', '2004': 'XSKAZM3001', '2024': 'XHOBZT1000', '2033': 'GPLZX0001', '2034': 'MPLZX0002',
    '2037': 'KOZZS0100', '2040': 'KOZZC1001', '2041': 'MPEZX0001', '2043': 'MZAZX0202', '2068': 'YNOSZX0002',
    '2079': 'MECZX0002', '2097': 'KOZZN0001', '2103': 'KOVZX0002', '2115': 'LOSZD0012', '2123': 'SARZX0002',
    '2139': 'MECZX0003', '2145': 'KAPZX3000', '2152': 'YPANZX0002', '2157': 'KANZX0100', '2179': 'KANZH0200',
    '2220': 'GIRZH0000', '2245': 'XVONZX0002', '2250': 'KPLZX0000', '2271': 'SIPZX0300', '2279': 'LIGZM0300',
    '2289': 'SARZH0002', '2297': 'KAPZP0100', '2314': 'LIGZO1001', '2315': 'LIGZC0501', '2322': 'LIGZA0000',
    '2383': 'MHOZT0000', '2394': 'YSIPZX0000', '2402': 'SARZX0002', '2403': 'GIRZT0000', '2406': 'XSKAZM3002',
    '2408': 'SKAZM2001', '2411': 'YMHOZX0001', '2412': 'YMHOZX0001', '2484': 'MZAZX0502', '2493': 'SKAZM1700',
    '2498': 'SKAZM1300', '2526': 'MHOZT0000', '2532': 'HOBRM0021', '2534': 'SKAZM2000', '2540': 'LIGZA0000',
    '2546': 'SKAZM0801', '2574': 'KOVZX0202', '2582': 'LISZX0300', '2586': 'KAPZM0801', '2594': 'YTUNZR0102',
    '2596': 'XKOZZT0031', '2600': 'KAPZA0000', '2605': 'XLIGZP1411', '2621': 'MZAZX0502', '2635': 'KRMZX0000',
    '2644': 'XSIPZX0500', '2653': 'TOTZX0001', '2666': 'KORZM3002', '2699': 'XTUNZX0001', '2707': 'HOBZT0500',
    '2708': 'HOBZT0400', '2709': 'OSLZX0002', '2760': 'KOZZL1000', '2761': 'KOZZL2000', '2770': 'LAZGABU',
    '2771': 'LAZJELO', '2778': 'KOZZH0001', '2813': 'MRIZX0000', '2836': 'TUNZX0000', '2838': 'RAKZX2000',
    '2849': 'SKAZB0600', '2875': 'SKAZM3002', '2876': 'SKAZB1000', '2877': 'SKAZB1600', '2879': 'SKAZB3000',
    '2881': 'XHOBZT0800', '2899': 'XSIPZX0500', '2907': 'MECZX0002', '2915': 'MZAZX1401', '2921': 'KOZZS0200',
    '2922': 'KOZZS0300', '2931': 'ORAZF0002', '2934': 'SKAZC0000', '2936': 'KANZX0101', '2958': 'SIPZX1001',
    '2990': 'TUNZX0000', '2997': 'XJASZK0001', '3027': 'VONZX0000', '3029': 'LAZBAK', '3030': 'BRAZF0012',
    '3034': 'XSKAZM1310', '3036': 'ORAZF0002', '3037': 'POLZX0000', '3047': 'PEDZX0001', '3048': 'PEDZX0002',
    '3080': 'GOFZP0302', '3094': 'LIGZP0400', '3108': 'SDNZX0002', '3116': 'SIPZX1001', '3117': 'SIPZX0500',
    '3141': 'KAPZP0100', '3158': 'MZAZX1002', '3160': 'MZAZX0202', '3188': 'LOSZD0002', '3194': 'SIPZX6100',
    '3203': 'XSIPZX0500', '3209': 'MJERH0000', '3217': 'KOZZK4000', '3219': 'PEDZX0000', '3224': 'HOBZT0300',
    '3225': 'HOBZT0600', '3229': 'KOZZN0002', '3234': 'MJERH0000', '3235': 'LIGZP2400', '3236': 'XLIGZP1401',
    '3237': 'SIPZX1001', '3238': 'YJASZE0000', '3251': 'MZAZX1202', '3252': 'MZAZX0502', '3254': 'KAPZP3000',
    '3255': 'LIGZP1400', '3256': 'SDNZX0002', '3257': 'KOZZA1000', '3554': 'PAGST1500', '4033': 'QLOSSX4002',
    '4034': 'LOSSX3002', '4037': 'BRASH0300', '4038': 'BRASH0400', '4040': 'BRASH1000', '4065': 'HOBZT0300',
    '4090': 'TUNSS0100', '4091': 'TUNSS0100', '4125': 'QLOSSX4002', '4126': 'LOSSX3002', '4139': 'JEGSX0002',
    '4202': 'VONSH0000', '4206': 'LOSDN0501', '4232': 'YSIPZX0000', '4245': 'SDNRX0001', '4250': 'BRASH1500',
    '4275': 'TRLZF0002', '4278': 'JASSE0003', '4290': 'TRLSA0000', '4309': 'GOFSN0800', '4317': 'MRIZX0001',
    '4327': 'LISZX0300', '4334': 'GOFSN3000', '4348': 'ORASH0300', '4349': 'ORASH0400', '4352': 'TRLSA0000',
    '4358': 'MRIZX0001', '4360': 'ZOBSM1000', '4361': 'ZOBSM2000', '4362': 'ZOBST3000', '4368': 'MHOZT0000',
    '4379': 'KANZX0100', '4382': 'KOZZM2000', '4397': 'PEDZX0002', '4444': 'ROMSS2000', '4461': 'OSTSF6000',
    '4523': 'ROGSD0500', '4572': 'SKAZB0600', '4573': 'SKAZB1012', '4574': 'SKAZB1602', '4575': 'SKAZB2101',
    '4578': 'SKAZC0000', '4585': 'KAVRX0011', '4586': 'KAPZX1000', '4598': 'BOTRX0001', '4634': 'SKAZB3000',
    '4640': 'LIGSS1000', '4643': 'SARZX0001', '4655': 'XKOZZC1000', '4657': 'SKAZB2100', '4739': 'KAVRX0011',
    '4740': 'TOTZX0001', '4744': 'KANZX0100', '4769': 'PEDZX0002', '4806': 'PNRZX0001', '4841': 'KAVRX0000',
    '4858': 'BRASH2000', '4859': 'BRASH2600', '4885': 'PEDSB0000', '4936': 'ZOBSM2000', '4938': 'ZOBSM2000',
    '4960': 'ROMSS3000', '4969': 'SLVX0000', '4979': 'BRAZF1002', '4993': 'YBRAZT1002', '5055': 'LOSDN0800',
    '5070': 'VENSX0000', '5075': 'ORASH0200', '5108': 'KAVRX0013', '5177': 'NAMZS0010', '5198': 'POLZP0002',
    '5202': 'OSTSF0302', '5223': 'BRASH0200', '5248': 'JASZE1000', '5249': 'YJASZE0000', '5250': 'YJASZE0600',
    '5251': 'YJASZE0000', '5272': 'JEGSX0000', '5280': 'OSTSF2401', '5286': 'YTUNZE0100', '5324': 'PAGSG0800',
    '5359': 'RAKSH0000', '5360': 'KOZZA1000', '5438': 'GOFSS0600', '5441': 'POLSX0005', '5473': 'CRNRX0500',
    '5482': 'INCRX0023', '5485': 'MZASH5000', '5527': 'SARRX0000', '5589': 'FNDZI0000', '5590': 'YTUNZE0100',
    '5707': 'KORZM3002', '5739': 'LIGZA0000', '5740': 'PAELLA', '5806': 'NOSZX0002', '5822': 'SDNRX0001',
    '5875': 'ORASH0300', '5876': 'ORASH0400', '5877': 'ORASH0600', '5878': 'ORASH0800', '5884': 'LOSZX4002',
    '5890': 'YMECDX0000', '5903': 'BRASH0300', '5905': 'BRASH0400', '5956': 'KPLZN0000', '5965': 'ORASH1000',
    '5984': 'BRASH0600', '6007': 'BRASH1500', '6024': 'BRASH0800', '6054': 'MECRX0003', '6113': 'MRIZX0001',
    '6225': 'LISSP0400', '6234': 'BRAZF0003', '6412': 'MSOZA0011', '7025': 'MHOZT0000', '7052': 'MRIZX0001',
    '9031': 'FNDZI1000',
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
                        enota = {"KG": "kg", "PZ": "kos", "NR": "kos", "CF": "kos"}.get((row[2] or "").strip().upper(), "kg")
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


# ─── Analiza cen ─────────────────────────────────────────────────────────────

# Sorodne vrste za alternativo, kadar iste vrste po ugodni ceni ni
_SORODNE = {
    "BRANCIN": ["ORADA", "GRBA"], "ORADA": ["BRANCIN", "PAGAR"], "GRBA": ["BRANCIN", "ORADA"],
    "PAGAR": ["ZOBATEC", "ORADA"], "ZOBATEC": ["PAGAR", "ORADA"], "ROMB": ["KOVAČ", "MORSKI LIST"],
    "KOVAČ": ["ROMB", "MORSKA SPAKA"], "MORSKI LIST": ["MORSKA PLOŠČA", "ROMB"], "MORSKA PLOŠČA": ["MORSKI LIST", "HALIBUT"],
    "HALIBUT": ["GRENLANDSKA PLOŠČA", "MORSKA PLOŠČA"], "GOF": ["TUN", "MEČARICA"], "TUN": ["MEČARICA", "GOF"],
    "MEČARICA": ["TUN", "GOF"], "LOSOS": ["LOSOSOVA POSTRV"], "LOSOSOVA POSTRV": ["LOSOS", "POSTRV"], "POSTRV": ["LOSOSOVA POSTRV"],
    "POLENOVKA": ["ALJAŠKI POLAK", "VAHNJA", "OSLIČ"], "OSLIČ": ["POLENOVKA", "VAHNJA"], "VAHNJA": ["POLENOVKA", "OSLIČ"],
    "ALJAŠKI POLAK": ["OSLIČ", "VAHNJA"], "LIGNJI": ["TOTANI", "SIPA"], "TOTANI": ["LIGNJI"], "SIPA": ["LIGNJI"],
    "HOBOTNICA": ["MUŠKATNA HOBOTNICA"], "MUŠKATNA HOBOTNICA": ["HOBOTNIČKE", "HOBOTNICA"], "KOČICE": ["VENERICE"], "VENERICE": ["KOČICE"],
    "JAKOBOVA POKROVAČA": ["MALA POKROVAČA"], "MALA POKROVAČA": ["JAKOBOVA POKROVAČA"], "ŠKAMPI": ["KOZICE"], "JASTOG": ["RAROG"], "RAROG": ["JASTOG"],
}
_OBLIKE = ["file", "filon", "meso", "repki", "repi", "lovke", "obročki", "trakovi", "trupi", "pollupina", "rezine", "klešče", "ikre",
           "odrezki", "lička", "jetra", "saku", "carpaccio", "tartar", "medaljoni", "namaz", "savor", "omaki", "črnilu", "panir",
           "marinir", "soljen", "dimljen", "kuhan", "polnjen", "kozarc", "kozarec", "štokfiš", "vicentinsko",
           # Čiščenost in primernost za surovo uživanje morata biti enaki
           "neočišč", "očišč", "uživanje", "super frozen"]


def _alemar_ceniki(tedni: list) -> list:
    """Vsi Alemar ceniki po datumu, najnovejši najprej; za isti datum obvelja zadnji uvoz."""
    po_datumu: dict = {}
    for t in tedni:
        for c in t.get("ceniki_dob", []):
            if DOBAVITELJ not in (c.get("dobavitelj", "") or "").upper():
                continue
            d = c.get("datum") or c.get("uvozeno", "")[:10]
            if d and (d not in po_datumu or c.get("uvozeno", "") >= po_datumu[d].get("uvozeno", "")):
                po_datumu[d] = c
    return [{**po_datumu[d], "datum": d} for d in sorted(po_datumu, reverse=True)]


def _primerjaj_cenika(zdaj: dict, prej: dict) -> list:
    """Sprememba cene za vsak artikel. Ujemanje po šifri, za starejše uvoze po nazivu."""
    po_sifri, po_nazivu = {}, {}
    for a in prej.get("artikli", []):
        if a.get("sifra"):
            po_sifri[a["sifra"]] = a
        po_nazivu.setdefault(_norm_naziv(a.get("naziv", "")), []).append(a)
    rezultat = []
    for a in zdaj.get("artikli", []):
        cena = float(a.get("cena") or 0)
        if cena <= 0:
            continue
        star = po_sifri.get(a.get("sifra") or "")
        if star is None:
            # Enak naziv z več cenami ni zanesljiv; star zapis z drugo šifro je drug artikel
            isti = [x for x in po_nazivu.get(_norm_naziv(a.get("naziv", "")), []) if not (x.get("sifra") and a.get("sifra"))]
            star = isti[0] if len(isti) == 1 else None
        cena_prej = float(star.get("cena") or 0) if star else 0
        rezultat.append({**a, "naziv_slo": a.get("naziv_slo") or a.get("naziv", ""), "cena": cena,
                         "cena_prej": cena_prej or None,
                         "sprememba": round((cena / cena_prej - 1) * 100, 1) if cena_prej else None})
    return rezultat


def _vrsta(a: dict) -> str:
    import re
    v = re.split(r"[,(»]| divji| po | Bradav", a["naziv_slo"])[0].strip()
    return v if v.isupper() else ""


def _oblika(a: dict) -> frozenset:
    n = a["naziv_slo"].lower()
    return frozenset(o for o in _OBLIKE if o in n)


def _stanje(a: dict) -> str:
    n = a["naziv_slo"].lower()
    return "zamrznjeno" if "zamrz" in n else "odtaljeno" if "odtaljen" in n else "sveže"


def _velikost(a: dict):
    import re
    m = re.search(_ALEMAR_VEL_RE, a.get("naziv", ""))
    return (int(m[1]) + int(m[2])) / 2 if m else None


def _teza_pakiranja(a: dict) -> str:
    import re
    m = re.search(r"\d+(?:,\d+)? ?(?:kg|g)\b", a["naziv_slo"])
    return m[0].replace(" ", "") if m else ""


def _alternative(a: dict, vsi: list, n: int = 6) -> list:
    """Cenejši artikli iste vrste in oblike, nato sorodne vrste; pri enaki velikosti najbližja cena. Podraženi artikli niso ponujeni."""
    import math
    vrsta, oblika = _vrsta(a), _oblika(a)
    if not vrsta:
        return []
    sorodne, vel, kandidati = _SORODNE.get(vrsta, []), _velikost(a), []
    for b in vsi:
        if _art_id(b) == _art_id(a) or b["cena"] >= a["cena"] or (b["sprememba"] or 0) > 0:
            continue
        vb = _vrsta(b)
        if vb != vrsta and vb not in sorodne:
            continue
        if _oblika(b) != oblika or b.get("enota", "kg") != a.get("enota", "kg"):
            continue
        if a.get("enota", "kg") != "kg" and _teza_pakiranja(a) != _teza_pakiranja(b):
            continue
        v2 = _velikost(b)
        razlika = abs(math.log(vel / v2)) if vel and v2 else (0 if vel == v2 else 0.7)
        if razlika > 1.1:
            continue
        kandidati.append((0 if vb == vrsta else 1 + sorodne.index(vb), _stanje(b) != _stanje(a), round(razlika, 2), -b["cena"], _art_id(b), b))
    return [k[-1] for k in sorted(kandidati, key=lambda k: k[:-1])[:n]]


def _eur(x) -> str:
    return f"{float(x):.2f}".replace(".", ",")


def _besedilo_ponudbe(datum: str, padci: list, zamenjave: list) -> str:
    vrste = [f"🐟 Ponudba {_fmt_datum(datum)}"]
    if padci:
        vrste += ["", "Ugodneje kot v prejšnjem ceniku:"]
        vrste += [f"• {a['naziv_slo']} — {_eur(a['cena'])} €/{a.get('enota','kg')} (prej {_eur(a['cena_prej'])} €)" for a in padci]
    if zamenjave:
        vrste += ["", "Podražitve in naš predlog:"]
        for a, b in zamenjave:
            vrste.append(f"• {a['naziv_slo']} — zdaj {_eur(a['cena'])} €/{a.get('enota','kg')} (prej {_eur(a['cena_prej'])} €)")
            if b:
                vrste.append(f"   → namesto tega: {b['naziv_slo']} — {_eur(b['cena'])} €/{b.get('enota','kg')}")
    vrste += ["", "Cene so brez DDV. Za naročilo nam odgovorite na to sporočilo.", "Oltre Con d.o.o."]
    return "\n".join(vrste)


def _wa_stevilka(tel: str) -> str:
    import re
    t = re.sub(r"[^\d+]", "", tel or "")
    if t.startswith("+"):    t = t[1:]
    elif t.startswith("00"): t = t[2:]
    elif t.startswith("0"):  t = "386" + t[1:]
    return t if t.isdigit() and 10 <= len(t) <= 15 else ""


def _render_analiza(teden: dict, tedni: list):
    import pandas as pd
    from datetime import timedelta
    from urllib.parse import quote
    zdaj = _veljavni_cenik(teden, tedni)
    if not zdaj:
        st.info("Najprej naloži Alemar cenik.")
        return
    datum   = zdaj.get("datum") or zdaj.get("uvozeno", "")[:10]
    starejsi = [c for c in _alemar_ceniki(tedni) if c["datum"] < datum]
    if not starejsi:
        st.info(f"Za primerjavo potrebuješ še en starejši cenik (zdaj imaš samo {_fmt_datum(datum)}). "
                "Starejšega dodaš prek »➕ Drug dan«.")
        return
    # Privzeto pretekli teden: najnovejši cenik, star vsaj 5 dni; sicer zadnji prejšnji
    try:
        meja = (datetime.strptime(datum, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d")
    except ValueError:
        meja = datum
    privzeti = next((i for i, c in enumerate(starejsi) if c["datum"] <= meja), 0)

    stranke, zg = _load_stranke(), _kaj_narocajo()
    VSE = "Vse stranke (splošna ponudba)"
    c1, c2, c3 = st.columns([3, 2, 1.2])
    komu = c1.selectbox("Ponudba za", [VSE] + sorted({s["naziv"] for s in stranke} | set(zg), key=str.lower), key="an_komu")
    i_prej = c2.selectbox("Primerjaj s cenikom", range(len(starejsi)), index=privzeti, key=f"an_prej_{datum}",
                          format_func=lambda i: _fmt_datum(starejsi[i]["datum"]))
    prag = c3.number_input("Od spremembe %", min_value=0.0, value=3.0, step=1.0, format="%g", key="an_prag")

    vsi     = _primerjaj_cenika(zdaj, starejsi[i_prej])
    znani   = [a for a in vsi if a["sprememba"] is not None]
    narocal = zg.get(komu, {}) if komu != VSE else {}
    vrste_kupca = {_vrsta(a) for a in vsi if _art_id(a) in narocal} - {""}
    padci   = sorted([a for a in znani if a["sprememba"] < 0 and a["sprememba"] <= -prag],
                     key=lambda a: (_art_id(a) not in narocal, _vrsta(a) not in vrste_kupca, a["sprememba"]))
    drazji  = sorted([a for a in znani if a["sprememba"] > 0 and a["sprememba"] >= prag], key=lambda a: -a["sprememba"])
    st.caption(f"Cenik {_fmt_datum(datum)} proti {_fmt_datum(starejsi[i_prej]['datum'])}: "
               f"cenejših {len(padci)}, dražjih {len(drazji)}, novih {len(vsi) - len(znani)}.")
    podpis = f"{komu}_{datum}_{i_prej}_{prag}"

    # ── Podražitve in alternative ─────────────────────────────────────────
    kupci: dict = {}
    for s, arts in zg.items():
        for aid in arts:
            kupci.setdefault(aid, []).append(s)
    zamenjave = []
    zadevni = [a for a in drazji if _art_id(a) in (narocal if komu != VSE else kupci)]
    st.markdown("#### 🔴 Podraženo, kar " + ("stranke naročajo" if komu == VSE else "stranka naroča"))
    if not zadevni:
        st.caption("Ni podražitev pri artiklih, kupljenih v zadnjih 180 dneh (naročila in uvožene dobavnice).")
    for a in zadevni:
        r = st.columns([0.4, 4, 4])
        r[1].markdown(f"**{a['naziv_slo']}**  \n{_eur(a['cena_prej'])} → {_eur(a['cena'])} €/{a.get('enota','kg')}"
                      f"  (+{str(a['sprememba']).replace('.', ',')} %)")
        if komu == VSE:
            r[1].caption("Naročajo: " + ", ".join(sorted(kupci[_art_id(a)])))
        alt = _alternative(a, vsi)
        izb = r[2].selectbox("Alternativa", range(-1, len(alt)), index=1 if alt else 0, key=f"an_alt_{_art_id(a)}_{podpis}",
                             label_visibility="collapsed",
                             format_func=lambda i, alt=alt: "brez alternative" if i < 0 else f"{alt[i]['naziv_slo']}  ·  {_eur(alt[i]['cena'])} €")
        if r[0].checkbox("V ponudbo", value=komu != VSE, key=f"an_z_{_art_id(a)}_{podpis}", label_visibility="collapsed"):
            zamenjave.append((a, alt[izb] if izb >= 0 else None))

    # ── Pocenitve ─────────────────────────────────────────────────────────
    st.markdown("#### 🟢 Cena je padla")
    izbrani = []
    if not padci:
        st.caption("Ni pocenitev nad izbranim pragom.")
    else:
        df = pd.DataFrame([{
            "V ponudbo": i < 10, "Artikel": a["naziv_slo"], "Prej €": a["cena_prej"], "Zdaj €": a["cena"],
            "EM": a.get("enota", "kg"), "%": a["sprememba"],
            "Kupuje": ("✓ kupuje" if _art_id(a) in narocal else "podobno" if _vrsta(a) in vrste_kupca else "") if komu != VSE else ", ".join(sorted(kupci.get(_art_id(a), []))),
        } for i, a in enumerate(padci)])
        ur = st.data_editor(df, hide_index=True, use_container_width=True, key=f"an_ed_{podpis}",
                            disabled=[c for c in df.columns if c != "V ponudbo"], column_config={
                                "V ponudbo": st.column_config.CheckboxColumn(width="small"),
                                "Artikel": st.column_config.TextColumn(width="large"),
                                "Prej €": st.column_config.NumberColumn(format="%.2f"),
                                "Zdaj €": st.column_config.NumberColumn(format="%.2f"),
                                "%": st.column_config.NumberColumn(format="%.1f")})
        izbrani = [a for a, v in zip(padci, ur["V ponudbo"]) if v]

    # ── Besedilo ──────────────────────────────────────────────────────────
    st.markdown("#### ✉️ Besedilo za pošiljanje")
    if not izbrani and not zamenjave:
        st.caption("Označi vsaj en artikel.")
    else:
        besedilo = _besedilo_ponudbe(datum, izbrani, zamenjave)
        st.code(besedilo, language=None)
        tel = _wa_stevilka(next((s.get("telefon", "") for s in stranke if s["naziv"] == komu), ""))
        if tel:
            st.link_button("Odpri v WhatsApp", f"https://wa.me/{tel}?text={quote(besedilo)}")

    with st.expander("Vse spremembe cen"):
        st.dataframe(pd.DataFrame([{
            "Šifra": _nasa_sifra(a), "Artikel": a["naziv_slo"], "Prej €": a["cena_prej"], "Zdaj €": a["cena"],
            "EM": a.get("enota", "kg"), "%": a["sprememba"]} for a in sorted(vsi, key=lambda a: (a["sprememba"] is None, a["sprememba"] or 0))]),
            hide_index=True, use_container_width=True)

# ─── Naročila strank ──────────────────────────────────────────────────────────
# Naročila so v svoji datoteki in se berejo/pišejo ob vsaki spremembi, zato jih
# lahko hkrati vnaša več ljudi, Alemar pa vidi stanje sproti.

_NAROCILA_ZAKLEP = threading.RLock()
_ENOTA_IT = {"kg": "kg", "kos": "pz", "zaboj": "cassa"}
_ENOTE    = list(_ENOTA_IT)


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


# Stranke z več poslovalnicami: v bazi so namesto matične stranke posamezne poslovalnice
_POSLOVALNICE = {
    "HIT d.d. Nova Gorica": ["HIT Perla", "HIT Park", "HIT Korona", "SABOTIN", "DRIVE IN", "MOND"],
}


def _maticna(naziv: str) -> str:
    """»HIT d.d. Nova Gorica (MOND)« → »HIT d.d. Nova Gorica«. Druge stranke vrne nespremenjene."""
    for m, vse in _POSLOVALNICE.items():
        if naziv.lower() in {f"{m} ({p})".lower() for p in vse}:
            return m
    return naziv


def _uredi_poslovalnice():
    """Matično stranko zamenja s poslovalnicami. Vsako doda enkrat; če jo pozneje izbrišeš, se ne vrne."""
    dodane = set(_load_sifranti().get("poslovalnice", []))
    stranke, nove = _load_stranke(), []
    for m, vse in _POSLOVALNICE.items():
        stara = next((x for x in stranke if x["naziv"].lower() == m.lower()), None)
        for p in vse:
            naziv = f"{m} ({p})"
            if naziv not in dodane or stara:
                nove.append({**(stara or {"kraj": "Nova Gorica"}), "naziv": naziv})
        if stara:
            stranke.remove(stara)
    if nove:
        _save_stranke(stranke + nove)
        _spremeni_sifrante(lambda d: d.update(poslovalnice=sorted(dodane | {x["naziv"] for x in nove})))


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
    return _dopolni_vrstice({"status": "odprto", "verzija": 0, "potrjeno_ob": "", "spremenjeno": "", "vrstice": [], **n})


def _spremeni_narocilo(kljuc: str, sprememba, belezi: bool = True) -> tuple:
    """Pod zaklepom prebere, spremeni in shrani naročilo dneva. sprememba(n) → (uspeh, sporočilo)."""
    with _NAROCILA_ZAKLEP:
        vsa = _beri_json(NAROCILA_FILE, {})
        n = {"status": "odprto", "verzija": 0, "potrjeno_ob": "", "spremenjeno": "", "vrstice": [], **vsa.get(kljuc, {})}
        _dopolni_vrstice(n)
        prej = json.loads(json.dumps(n["vrstice"]))
        ok, sporocilo = sprememba(n)
        if ok:
            if belezi and n["vrstice"] != prej:
                # Zadnjih 15 stanj za »Razveljavi«
                n["prej"] = (n.get("prej") or [])[-14:] + [{"id": str(uuid.uuid4())[:8], "opis": sporocilo, "vrstice": prej}]
            n["spremenjeno"] = _zdaj()
            vsa[kljuc] = n
            _pisi_json(NAROCILA_FILE, vsa)
        return ok, sporocilo


def _razveljavi(kljuc: str, id_spremembe: str) -> tuple:
    """Vrne stanje pred zadnjo spremembo. Če je kdo vmes naredil novo, ne naredi nič."""
    def sprememba(n):
        prej = n.get("prej") or []
        if n["status"] != "odprto":
            return False, "Dan je zaključen."
        if not prej or prej[-1]["id"] != id_spremembe:
            return False, "Naročilo se je vmes spremenilo. Preveri in poskusi znova."
        zadnja = prej.pop()
        n["vrstice"] = zadnja["vrstice"]
        return True, f"Razveljavljeno: {zadnja['opis']}"
    return _spremeni_narocilo(kljuc, sprememba, belezi=False)


def _id_artikla(i: str) -> str:
    """Stari zapisi imajo namesto šifre italijanski naziv; vrne šifro, če je znana."""
    znan = _ALEMAR_SIFRE.get(_norm_naziv(i))
    return znan[0] if znan else i


def _dopolni_sifro(a: dict):
    """Artiklu iz starega uvoza doda šifro, enoto in karton. Pakiranje se vodi kot kos."""
    if a.get("enota") == "pak.":
        a["enota"] = "kos"
    if not a.get("sifra"):
        znan = _ALEMAR_SIFRE.get(_norm_naziv(a.get("naziv", "")))
        if znan:
            a["sifra"], a["enota"], a["karton"] = znan


def _dopolni_vrstice(n: dict) -> dict:
    for v in n["vrstice"]:
        if not v.get("sifra"):
            v["sifra"] = (_ALEMAR_SIFRE.get(_norm_naziv(v.get("naziv", ""))) or ("",))[0]
        v["art_id"] = _id_artikla(v["art_id"])
        for p in ("enota", "enota_cenika"):
            if v.get(p) == "pak.":
                v[p] = "kos"
    return n


def _art_id(art: dict) -> str:
    return str(art.get("sifra") or _id_artikla(art.get("naziv", "")))


def _fmt_kol(k) -> str:
    return f"{float(k or 0):.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _polja_artikla(art: dict) -> dict:
    return {"art_id": _art_id(art), "sifra": art.get("sifra", ""), "naziv": art.get("naziv", ""),
            "naziv_slo": art.get("naziv_slo") or art.get("naziv", ""), "enota": art.get("enota") or "kg",
            "enota_cenika": art.get("enota") or "kg",
            "karton": float(art.get("karton") or 0), "cena": float(art.get("cena") or 0)}


def _nova_vrstica(stranka: str, art: dict, kolicina: float, opomba: str = "", enota: str = "") -> dict:
    polja = _polja_artikla(art)
    return {"id": str(uuid.uuid4())[:8], "stranka": stranka, **polja, "enota": enota or polja["enota"],
            "kolicina": round(float(kolicina), 3), "opomba": opomba or "", "cas": _zdaj()}


def _vnesi_vec(kljuc: str, stranka: str, postavke: list, nastavi: bool = False) -> tuple:
    """postavke = [(artikel, količina, enota)]. Privzeto prišteje; nastavi=True količino zamenja (0 = odstrani).
    Isti artikel v drugi enoti je svoja vrstica."""
    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je zaključen. Za spremembe ga najprej ponovno odpri."
        for art, kolicina, enota in postavke:
            kol, em = float(kolicina or 0), enota or art.get("enota") or "kg"
            v = next((x for x in n["vrstice"] if (x["stranka"], x["art_id"], x["enota"]) == (stranka, _art_id(art), em)), None)
            if v and nastavi and kol <= 0:
                n["vrstice"].remove(v)
            elif v:
                v["kolicina"] = round(kol if nastavi else float(v["kolicina"]) + kol, 3)
            elif kol > 0:
                n["vrstice"].append(_nova_vrstica(stranka, art, kol, "", em))
        a, k, em = postavke[-1]
        opis = (f"{a.get('naziv_slo') or a.get('naziv', '')} — {_kol_em(k, em or a.get('enota', 'kg'))}"
                if len({_art_id(p[0]) for p in postavke}) == 1 else f"vnesenih artiklov: {len(postavke)}")
        return True, f"{stranka}: {opis}"
    return _spremeni_narocilo(kljuc, sprememba) if postavke else (False, "Ni vrstic za vnos.")


def _dodaj_vrstico(kljuc: str, stranka: str, art: dict, kolicina: float, opomba: str = "", em: str = "") -> tuple:
    """Doda artikel stranki. Če ga stranka že ima, količino prišteje."""
    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je zaključen. Za spremembe ga najprej ponovno odpri."
        if not stranka or not art or not kolicina or float(kolicina) <= 0:
            return False, "Izberi stranko, artikel in vpiši količino."
        enota = em or art.get("enota") or "kg"
        for v in n["vrstice"]:
            if v["stranka"] == stranka and v["art_id"] == _art_id(art) and v["enota"] == enota:
                v["kolicina"] = round(float(v["kolicina"]) + float(kolicina), 3)
                if opomba:
                    v["opomba"] = "; ".join(x for x in (v.get("opomba", ""), opomba) if x)
                return True, f"{stranka}: {v['naziv_slo']} — skupaj zdaj {_kol_em(v['kolicina'], enota)}"
        n["vrstice"].append(_nova_vrstica(stranka, art, kolicina, opomba, enota))
        return True, f"{stranka}: {art.get('naziv_slo') or art.get('naziv','')} — {_kol_em(kolicina, enota)}"
    return _spremeni_narocilo(kljuc, sprememba)


def _popravi_vrstice(kljuc: str, spremembe: dict, opis: str = "") -> tuple:
    """spremembe = {id vrstice: {"kolicina":…, "stranka":…, "opomba":…, "art": artikel, "brisi": True}}"""
    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je zaključen."
        nove, opisi = [], []
        for v in n["vrstice"]:
            s = spremembe.get(v["id"], {})
            if s:
                opisi.append(("izbrisano: " if s.get("brisi") else "popravljeno: ") + f"{v['stranka']}, {v['naziv_slo']} {_kol_em(v['kolicina'], v['enota'])}")
            if s.get("brisi"):
                continue
            if "kolicina" in s:
                kol = float(s["kolicina"] or 0)
                if kol <= 0:
                    continue
                v["kolicina"] = round(kol, 3)
            if s.get("stranka"):
                v["stranka"] = s["stranka"]
            if s.get("art"):
                # Izbrana enota (zaboj, kos) ostane, če je bila drugačna od enote cenika
                rocna = v["enota"] if v["enota"] != v.get("enota_cenika", v["enota"]) else ""
                v.update(_polja_artikla(s["art"]))
                v["enota"] = rocna or v["enota"]
            if s.get("enota"):
                v.setdefault("enota_cenika", v["enota"])
                v["enota"] = s["enota"]
            if "opomba" in s:
                v["opomba"] = s["opomba"] or ""
            # Po zamenjavi stranke združi z njeno obstoječo vrstico
            ista = next((x for x in nove if (x["stranka"], x["art_id"], x["enota"]) == (v["stranka"], v["art_id"], v["enota"])), None)
            if ista:
                ista["kolicina"] = round(ista["kolicina"] + v["kolicina"], 3)
                ista["opomba"] = "; ".join(x for x in (ista.get("opomba", ""), v.get("opomba", "")) if x)
            else:
                nove.append(v)
        n["vrstice"] = nove
        if not opisi:
            return False, "Vrstice ni več, nekdo jo je vmes izbrisal ali združil."
        return True, opis or (opisi[0] if len(opisi) == 1
                              else f"{'izbrisanih' if all(x.get('brisi') for x in spremembe.values()) else 'spremenjenih'} vrstic: {len(opisi)}")
    return _spremeni_narocilo(kljuc, sprememba)


def _zakljuci_dan(kljuc: str) -> tuple:
    prvic = []

    def sprememba(n):
        if n["status"] != "odprto":
            return False, "Dan je že zaključen."
        if not n["vrstice"]:
            return False, "Ni naročil."
        prvic.append(n["verzija"] == 0)
        n.pop("prej", None)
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
    """Skupne količine po artiklih, s seznamom strank. Različne enote istega artikla ostanejo ločene."""
    skupaj: dict = {}
    for v in vrstice:
        a = skupaj.setdefault((v["art_id"], v["enota"]), {**v, "kolicina": 0.0, "stranke": []})
        a["kolicina"] = round(a["kolicina"] + float(v["kolicina"]), 3)
        a["stranke"].append((v["stranka"], v["kolicina"]))
    return sorted(skupaj.values(), key=lambda a: (a["naziv_slo"].lower(), a["enota"]))


def _po_strankah(vrstice: list) -> dict:
    stranke: dict = {}
    for v in sorted(vrstice, key=lambda v: (v["stranka"].lower(), v["naziv_slo"].lower())):
        stranke.setdefault(v["stranka"], []).append(v)
    return stranke


def _kol_em(k, em: str) -> str:
    """Količina z enoto v pravilnem sklonu: 1 zaboj, 2 zaboja, 3 zaboji, 5 zabojev."""
    k = float(k or 0)
    if em == "zaboj":
        em = "zaboja" if k % 1 else {1: "zaboj", 2: "zaboja", 3: "zaboji", 4: "zaboji"}.get(int(k) % 100, "zabojev")
    return f"{_fmt_kol(k)} {em}"


def _do_kartona(a: dict) -> float:
    """Koliko še manjka do polnega kartona (0 = poln ali velikost ni znana)."""
    k = float(a.get("karton") or 0)
    if k <= 0 or a["enota"] != a.get("enota_cenika", a["enota"]):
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
            vrstica(r + 1, ["Codice Alemar", "Descrizione", "Q.tà", "UM", "Note"], krepko, siva)
            r += 2
            for v in vrste:
                vrstica(r, [v["sifra"], v["naziv"], v["kolicina"], _ENOTA_IT.get(v["enota"], v["enota"]), v.get("opomba", "")])
                r += 1
            r += 1
        sirine = [15, 62, 10, 8, 30]
    else:
        vrstica(r, ["Codice Alemar", "Descrizione", "Q.tà totale", "UM", "N. clienti"], krepko, siva)
        for a in _po_artiklih(narocilo["vrstice"]):
            r += 1
            vrstica(r, [a["sifra"], a["naziv"], a["kolicina"], _ENOTA_IT.get(a["enota"], a["enota"]), len(a["stranke"])])
        ws.freeze_panes = "A5"
        sirine = [15, 62, 12, 8, 11]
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
            "Codice Alemar": a["sifra"], "Descrizione": a["naziv"], "Q.tà": _fmt_kol(a["kolicina"]),
            "UM": _ENOTA_IT.get(a["enota"], a["enota"]),
            "Clienti": "  ·  ".join(f"{s}: {_fmt_kol(k)}" for s, k in a["stranke"]),
        } for a in _po_artiklih(vrstice)])
    return pd.DataFrame([{
        "Šifra": _nasa_sifra(a), "Artikel": a["naziv_slo"], "Alemar": a["sifra"], "Skupaj": _fmt_kol(a["kolicina"]), "EM": a["enota"],
        "Karton": f"{_fmt_kol(a['karton'])} {a.get('enota_cenika', a['enota'])}" if a.get("karton") else "",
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
            try:
                starost = (datetime.strptime(kljuc, "%Y-%m-%d") - datetime.strptime(cenik.get("datum", ""), "%Y-%m-%d")).days
            except ValueError:
                starost = 0
            if starost > 7:
                st.warning(f"Zadnji naložen cenik je z dne {_fmt_datum(cenik['datum'])} (star {starost} dni). Novega naložiš v razdelku »Alemar cenik«.")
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
        prej = n.get("prej") or []
        if odprt and prej and st.button(f"↶ Razveljavi ({prej[-1]['opis']})", key="nar_undo_prazno"):
            st.session_state["nar_sporocilo"] = _razveljavi(kljuc, prej[-1]["id"])
            st.rerun()
        return

    st.markdown(f"**Stranke: {len(_po_strankah(vrstice))}  ·  Artikli: {len({v['art_id'] for v in vrstice})}  ·  Vrstice: {len(vrstice)}**")
    pogled = st.radio("Pogled", ["✏️ Po strankah (urejanje)", "Skupaj po artiklih"], horizontal=True,
                      key=f"nar_pogled_{kljuc}", label_visibility="collapsed")
    if pogled == "Skupaj po artiklih":
        st.dataframe(_tabela_artiklov(vrstice), hide_index=True, use_container_width=True, column_config={
            "Artikel": st.column_config.TextColumn(width="medium"),
            "Stranke": st.column_config.TextColumn(width="large"),
        })
    else:
        _render_vrstice(kljuc, vrstice, odprt, cenik)

    if odprt:
        st.divider()
        opozorila = _preveri_narocilo(kljuc, vrstice, cenik)
        if opozorila:
            st.warning("**Preveri pred zaključkom**\n\n" + "\n".join(f"- {o}" for o in opozorila))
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


def _artikli_cenika(cenik: dict) -> list:
    return sorted([a for a in (cenik or {}).get("artikli", []) if float(a.get("cena") or 0) > 0],
                  key=lambda a: (a.get("naziv_slo") or a.get("naziv", "")).lower())


_NASE_PREDPOMNILNIK = {"kljuc": None, "vse": {}, "mapping": []}


def _nase_stanje() -> dict:
    """Ročni popravki in mappingi prejema; znova se preberejo samo, ko se datoteka spremeni."""
    def cas(p):
        return os.path.getmtime(p) if os.path.exists(p) else 0
    pot = str(_DATA_DIR / "prejem_mappings.json")
    kljuc = (cas(SIFRANTI_FILE), cas(pot))
    if _NASE_PREDPOMNILNIK["kljuc"] != kljuc:
        mapping = []
        try:
            for dob, artikli in _beri_json(pot, {}).items():
                if "ALEMAR" in dob.upper():
                    mapping += [([b for b in k.upper().split() if len(b) > 2], str(x.get("item_code") or ""), x.get("item_name") or "")
                                for k, x in artikli.items() if x.get("item_code")]
        except Exception:
            mapping = []
        _NASE_PREDPOMNILNIK.update(kljuc=kljuc, mapping=sorted([m for m in mapping if m[0]], key=lambda m: -len(m[0])),
                                   vse={**_NASE_SIFRE, **_load_sifranti().get("rocno", {})})
    return _NASE_PREDPOMNILNIK


def _nasa_sifra(a: dict) -> str:
    """Naša (Minimax) šifra Alemarjevega artikla: ročni popravek → spisek → mapping iz modula Prejem."""
    s, i = _nase_stanje(), _art_id(a)
    if i in s["vse"]:
        return s["vse"][i]
    ita, sifra = (a.get("naziv") or "").upper(), ""
    for besede, koda, naziv in s["mapping"]:
        if all(b in ita for b in besede):
            v1, v2 = _velikost_naziva(naziv), _velikost_naziva(a.get("naziv_slo") or "")
            # Splošen ključ (»ORATA GRECIA«) ne sme dati šifre druge velikosti
            if not (v1 and v2) or abs(sum(v1) / sum(v2) - 1) < 0.1:
                sifra = koda
            break
    s["vse"][i] = sifra
    return sifra


def _oznaka_artikla(a: dict) -> str:
    """(naša šifra) slovenski naziv · italijanski naziv"""
    slo, ita, nasa = a.get("naziv_slo") or a.get("naziv", ""), a.get("naziv", ""), _nasa_sifra(a)
    # Enak naziv pri dveh artiklih loči Alemarjeva šifra
    dvojnik = f"  ·  #{a['sifra']}" if a.get("sifra") and _norm_naziv(ita) not in _ALEMAR_SIFRE else ""
    return (f"({nasa}) " if nasa else "") + slo + (f"  ·  {ita}" if ita and ita != slo else "") + dvojnik


def _render_nase_sifre(cenik: dict):
    """Pregled in popravek naših šifer pri Alemarjevih artiklih."""
    import pandas as pd
    # Vrstni red in tabela ostaneta ista, dokler si v razdelku, da lahko vpisuješ šifro za šifro
    ed_key = f"ns_ed_{cenik.get('id', '')}"
    if ed_key not in st.session_state or st.session_state.get("ns_osnova", {}).get("key") != ed_key:
        vrste = sorted(_artikli_cenika(cenik), key=lambda a: (bool(_nasa_sifra(a)), (a.get("naziv_slo") or "").lower()))
        st.session_state["ns_osnova"] = {"key": ed_key, "vrste": vrste, "sifre": [_nasa_sifra(a) for a in vrste]}
    osnova = st.session_state["ns_osnova"]
    vrste  = osnova["vrste"]

    def shrani():
        sp = {_art_id(vrste[int(i)]): (r["Naša šifra"] or "").strip().upper()
              for i, r in st.session_state[ed_key]["edited_rows"].items() if "Naša šifra" in r}
        _spremeni_sifrante(lambda d: d.setdefault("rocno", {}).update(sp))
    with st.expander("🔢 Naše šifre"):
        st.caption(f"Šifro ima {sum(1 for a in vrste if _nasa_sifra(a))} od {len(vrste)} artiklov; tisti brez nje so na vrhu. "
                   "Klikni v »Naša šifra« in jo vpiši, shrani se sproti in velja tudi za naslednje cenike.")
        st.data_editor(pd.DataFrame({"Naša šifra": osnova["sifre"], "Artikel": [a.get("naziv_slo", "") for a in vrste],
                                     "Italijanski naziv": [a.get("naziv", "") for a in vrste], "Alemar šifra": [a.get("sifra", "") for a in vrste]}),
                       key=ed_key, on_change=shrani, hide_index=True, use_container_width=True,
                       disabled=["Artikel", "Italijanski naziv", "Alemar šifra"], column_config={
                           "Artikel": st.column_config.TextColumn(width="large"), "Italijanski naziv": st.column_config.TextColumn(width="large")})


def _zadnje_narocilo(zg_stranke: dict, artikli: dict) -> tuple:
    """(datum, {(art_id, enota): količina}) zadnjega dne, ko je stranka kupovala. Samo artikli v ceniku."""
    dnevi = sorted({d for z in zg_stranke.values() for d in z["po_dnevih"]}, reverse=True)
    for dan in dnevi:
        kol = {(i, em): k for i, z in zg_stranke.items() if i in artikli
               for em, k in z["po_dnevih"].get(dan, {}).items() if k > 0}
        if kol:
            return dan, kol
    return "", {}


def _render_obicajno(kljuc: str, cenik: dict, stranke: list):
    """Vsi artikli, ki jih stranka kupuje, na enem mestu: vpišeš samo količine, shrani se sproti."""
    import pandas as pd
    stranka = st.selectbox("Stranka", stranke, index=None, placeholder="tipkaj …", key="hit_stranka")
    if not stranka:
        return
    po_id = {_art_id(a): a for a in _artikli_cenika(cenik)}
    zg    = _kaj_narocajo(izpusti=kljuc).get(stranka, {})
    danes = {(v["art_id"], v["enota"]): float(v["kolicina"]) for v in _narocilo_dneva(kljuc)["vrstice"]
             if v["stranka"] == stranka and v["art_id"] in po_id}
    # Vrstica = artikel in enota; enota je današnja, sicer tista z zadnjega nakupa
    pari = list(danes)
    for i in zg:
        if i in po_id and not any(p[0] == i for p in danes):
            pari += [(i, em) for em in zg[i]["po_dnevih"][zg[i]["zadnjic"]]]
    pari.sort(key=lambda p: (-zg[p[0]]["krat"] if p[0] in zg else 0, po_id[p[0]].get("naziv_slo", ""), p[1]))
    if not pari:
        st.info(f"Za {stranka} še ni znano, kaj kupuje. Uvozi dobavnice v razdelku »Stranke in dobavnice« ali vnesi prvo naročilo posamezno.")
        return
    dan_z, zadnje = _zadnje_narocilo(zg, po_id)

    # Tabela ostane ista, dokler naročila ne spremeni kdo drug, zato kazalec med tipkanjem ne skoči stran
    stanje = st.session_state.get("hit_stanje")
    if not stanje or stanje["za"] != (kljuc, stranka, cenik.get("id")) or stanje["pricakovano"] != danes:
        stanje = {"za": (kljuc, stranka, cenik.get("id")), "pari": pari, "osnova": dict(danes), "pricakovano": dict(danes),
                  "vrstice": {n: (danes.get(p, 0.0), p[1]) for n, p in enumerate(pari)},
                  "ver": st.session_state.get("hit_ver", 0) + 1}
        st.session_state["hit_ver"] = stanje["ver"]
        st.session_state["hit_stanje"] = stanje
    pari, ed_key = stanje["pari"], f"hit_ed_{stanje['ver']}"

    def shrani():
        s, postavke, nove = st.session_state["hit_stanje"], [], {}
        for n, r in st.session_state[ed_key].get("edited_rows", {}).items():
            n = int(n)
            i, em0 = s["pari"][n]
            k_prej, em_prej = s["vrstice"][n]
            k  = round(float(r.get("Danes") or 0), 3) if "Danes" in r else s["osnova"].get((i, em0), 0.0)
            em = r.get("EM") or em0
            if (k, em) == (k_prej, em_prej):
                continue
            if em != em_prej and k_prej > 0:
                postavke.append((po_id[i], 0, em_prej))
            if k > 0 or (k_prej > 0 and em == em_prej):
                postavke.append((po_id[i], k, em))
            nove[n] = (k, em)
        if postavke:
            ok, sporocilo = _vnesi_vec(kljuc, stranka, postavke, nastavi=True)
            if not ok:
                st.session_state["nar_sporocilo"] = (ok, sporocilo)
                return
            for a, k, em in postavke:
                if k > 0:
                    s["pricakovano"][(_art_id(a), em)] = k
                else:
                    s["pricakovano"].pop((_art_id(a), em), None)
        s["vrstice"].update(nove)

    manjka = {p: k for p, k in zadnje.items() if not any(d[0] == p[0] for d in danes)}
    if manjka and st.button(f"↺ Enako kot {_fmt_datum(dan_z)} ({len(manjka)} artiklov)", key="hit_kopiraj",
                            help="Doda artikle zadnjega naročila, ki jih danes še ni. Količine lahko nato popraviš."):
        st.session_state["nar_sporocilo"] = _vnesi_vec(kljuc, stranka, [(po_id[i], k, em) for (i, em), k in manjka.items()], nastavi=True)
        st.rerun()

    def nazadnje(i):
        return " + ".join(f"{_fmt_kol(k)} {em}" for (j, em), k in zadnje.items() if j == i)
    df = pd.DataFrame([{
        "Danes": stanje["osnova"].get((i, em)), "EM": em,
        "Artikel": _oznaka_artikla(po_id[i]), "Zadnjič": nazadnje(i),
        "Krat": zg[i]["krat"] if i in zg else 0,
        "Cena": f"{float(po_id[i]['cena']):.2f} €/{po_id[i].get('enota', 'kg')}".replace(".", ",", 1),
    } for i, em in pari])
    df["Danes"] = df["Danes"].astype("float64")
    st.caption("Vpiši količino in pritisni Enter, shrani se sproti. Prazno ali 0 artikel odstrani.")
    st.data_editor(df, key=ed_key, on_change=shrani, hide_index=True, use_container_width=True,
                   disabled=["Artikel", "Zadnjič", "Krat", "Cena"], column_config={
                       "Danes": st.column_config.NumberColumn(min_value=0.0, format="%g"),
                       "EM": st.column_config.SelectboxColumn(options=_ENOTE, required=True, width="small"),
                       "Artikel": st.column_config.TextColumn(width="large"),
                       "Zadnjič": st.column_config.TextColumn(width="small", help=f"Količina {_fmt_datum(dan_z)}" if dan_z else None),
                       "Krat": st.column_config.NumberColumn(width="small", help="Kolikokrat v zadnjih 180 dneh"),
                       "Cena": st.column_config.TextColumn(width="small")})


# Sporočila strank: "5 kg brancin 400/600", "orade 3kg", "2 zaboja lignjev" …

_KAR = str.maketrans("čšžćđ", "cszcd")
# Domača, hrvaška in italijanska imena → vrsta v ceniku. Sklon in šumniki niso pomembni.
_SPOR_SOPOMENKE = {
    "BRANCIN": "lubin, luben, smudut, branzino, branzin, spigola", "ORADA": "komarča, podlanica, lovrata, orata",
    "MORSKI LIST": "list, švoja, sfoja, sogliola", "MORSKA SPAKA": "spaka, grdobina, žaba, morska žaba, coda di rospo, rana pescatrice",
    "KOZICE": "gamberi, gambori, rakci, kozica, mazzancolle, shrimps", "ŠKAMPI": "scampi, škamp", "ROMB": "rombo, obliš",
    "LIGNJI": "ligenj, lignja, kalamari, calamari, kalamarčki, calamaro", "SIPA": "seppia, sepia", "TOTANI": "totano, totan",
    "HOBOTNICA": "polpo, hobotnca, piovra", "MUŠKATNA HOBOTNICA": "moscardini, muzgavci, muškatna", "TUN": "tuna, tunina, tonno, tunj",
    "LOSOS": "salmone, salmon", "SARDELE": "sardine, sardina, sardelice, srdela", "SARDONI": "alici, acciughe, sardon", "INČUNI": "inčun",
    "SKUŠA": "sgombro, lokarda, plavica", "POLENOVKA": "trska, bakala, bakalar, baccala, merluzzo", "OSLIČ": "nasello, mol oslič",
    "MEČARICA": "sabljarka, pesce spada, mečun", "GRBA": "korbel, hama, ombrina", "ZOBATEC": "dentice, zubatac",
    "KOVAČ": "san pietro, sveti peter, sampiero, šampjer", "JAKOBOVA POKROVAČA": "pokrovače, kapesante, capesante, kapisante, jakobove",
    "MALA POKROVAČA": "canestrelli, kanestreli", "KLAPAVICE": "dagnje, pedoči, cozze, mušule, školjke klapavice", "KOČICE": "vongole, vongola, veraci",
    "VENERICE": "lupini", "LADINKE": "telline, tartufi", "LEPOTKE": "fasolari", "BRITVICE": "cannolicchi, kapelonge, nožnice",
    "OSTRIGE": "ostriga, ostriche, kamenice", "JASTOG": "astice, hlap, lobster", "MORSKI PAJEK": "granceola, rakovica pajek",
    "RAKOVICA": "granchio, rak", "TRLJA": "trilje, barboni, bradač, triglia", "POSTRV": "šarenka, trota, pastrva",
    "LOSOSOVA POSTRV": "trota salmonata", "VITKI SOM": "panga, pangasius, som", "JEGULJA": "anguilla", "GIRICE": "gire, latterini",
    "MORSKI PES": "palombo", "PAGAR": "pagro", "GOF": "ricciola", "MORSKA PLOŠČA": "platesa", "MORSKI JEŽEK": "ricci, ježki",
    "KAVIAR": "caviale, ikre jesetra", "JESETER": "storione",
}
_SPOR_DRZAVE = {"hrvask": "hrvaška", "grsk": "grčija", "grcij": "grčija", "spansk": "španija", "italijansk": "italija", "norvesk": "norveška",
                "skotsk": "škotska", "islandsk": "islandija", "danska": "danska", "danskeg": "danska", "irsk": "irska", "turs": "turčija", "turc": "turčija",
                "francosk": "francija", "argentinsk": "argentina", "patagonsk": "patagonija", "maroska": "maroko", "marosk": "maroko",
                "cilsk": "čile", "indijsk": "indija", "ameris": "amerika", "kanadsk": "kanada", "nizozemsk": "nizozemska", "portugalsk": "portugalska"}


def _koren(beseda: str) -> str:
    """Grob koren besede: brez šumnikov in sklonskih končnic (brancina → brancin, lignjev → lignj)."""
    import re
    b = beseda.lower().translate(_KAR)
    k = re.sub(r"(ega|imi|ami)$", "", b)
    if k != b and len(k) >= 4:
        return k
    k = re.sub(r"(ov|ev|em|om|ih|a|e|i|o|u)$", "", b)
    return k if len(k) >= 3 else b


def _razdalja(a: str, b: str) -> int:
    """Število tipkarskih napak med besedama (manjkajoča, odvečna, napačna ali zamenjani črki)."""
    p2, p1 = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        t = [i]
        for j, y in enumerate(b, 1):
            c = min(p1[j] + 1, t[j - 1] + 1, p1[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                c = min(c, p2[j - 2] + 1)
            t.append(c)
        p2, p1 = p1, t
    return p1[-1]


def _podobna_beseda(a: str, b: str) -> int:
    """0 = enaka, 1–2 = tipkarska napaka ali okrajšava, 9 = druga beseda. a je iz sporočila."""
    if a == b:
        return 0
    if len(a) < 4 or len(b) < 4 or a[0] != b[0]:
        return 9
    if b.startswith(a):
        return 1      # okrajšava: "hobot", "branc"
    d = _razdalja(a, b)
    return d if d <= (1 if min(len(a), len(b)) <= 6 else 2) else 9


def _vrsta_sporocila(besedilo: str, vrste: set, priblizno: bool = True) -> tuple:
    """(vrsta, natančno, korena besed, ki jo povesta) – znana vrsta kjerkoli v sporočilu, v katerem koli sklonu, z domačim imenom ali tipkarsko napako."""
    import re
    besede  = re.findall(r"[a-zčšžćđ]+", besedilo.lower())
    koreni  = [_koren(b) for b in besede]
    imena   = [(v, [_koren(b) for b in v.split()], 0) for v in vrste]
    imena  += [(v, [_koren(b) for b in ime.split()], 1) for v, vsa in _SPOR_SOPOMENKE.items() if v in vrste for ime in vsa.split(", ")]
    naj = None
    for v, kv, sopomenka in imena:
        for i in range(len(koreni) - len(kv) + 1):
            if koreni[i:i + len(kv)] == kv:
                t = (len(kv), -sopomenka, -i, v, tuple(kv))
                naj = max(naj, t) if naj else t
    if naj:
        return naj[3], True, set(naj[4])
    if priblizno:
        kand = []
        for v, kv, sopomenka in imena:
            for i in range(len(koreni) - len(kv) + 1):
                d = sum(_podobna_beseda(a, b) for a, b in zip(koreni[i:], kv))
                if d <= 2 * len(kv):
                    kand.append((d / len(kv), sopomenka, -len(kv), v, tuple(koreni[i:i + len(kv)])))
        # Skupaj zapisano: "morskilist"
        kand += [(1, 0, -len(kv), v, (b,)) for v, kv, _ in imena if len(kv) > 1 for b in koreni if len(b) > 7 and _razdalja(b, _koren("".join(v.split()))) <= 1]
        if kand:
            m = min(kand)
            return m[3], False, set(m[4])
    return "", False, set()


def _razclani_sporocilo(besedilo: str) -> list:
    """Sporočilo → [{"besedilo", "opis", "kolicina", "enota"}]; enota "" = ni navedena."""
    import re
    em_ = r"(?:kg|kil\w*|kos\w*|kom\w*|pz|pezz\w*|pak\w*|zav\w*|kart\w*|zab\w*|kišt\w*|kist\w*|kas[aeo]\w*|gajb\w*|škatl\w*|skatl\w*)"
    deli = []
    for d in re.split(rf"\n|;|,\s+(?=\d+(?:[.,]\d+)?\s*(?:x|{em_})?\b)|\s\+\s|\s+in\s+(?=\d)", besedilo):
        d = re.sub(r"^\[?\d{1,2}[:.]\d{2}.*?\]\s*[^:]{0,40}:\s*", "", d.strip(" \t-•*·,"))   # glava WhatsApp kopije
        if not d:
            continue
        # "brancin 400-600, 5 kg" se je razdelil: sama količina spada k prejšnjemu delu
        if deli and re.fullmatch(rf"\d+(?:[.,]\d+)?\s*(?:x|{em_})?\.?", d, re.I) and not re.search(rf"\d\s*{em_}", deli[-1], re.I):
            deli[-1] += ", " + d
        else:
            deli.append(d)
    st_, r = r"(?<![\d.,/-])(\d+(?:[.,]\d+)?)", []
    for d in deli:
        t = re.sub(r"\bpol\s+(kg|kil\w*)", "0,5 kg", d, flags=re.I)
        t = re.sub(rf"\b(en|eno|ena|dva|dve|tri|štiri|pet)\s+(?={em_}\b)",
                   lambda m: {"en": "1", "eno": "1", "ena": "1", "dva": "2", "dve": "2", "tri": "3", "štiri": "4", "pet": "5"}[m[1].lower()] + " ", t, flags=re.I)
        # "romb 1,5 kg 2 kos": kg je velikost ribe, kosi so količina
        vse = list(re.finditer(st_ + rf"\s*({em_})\b(?!\s*\+)", t, re.I))
        m, enota = next((x for x in vse if not x[2].lower().startswith(("kg", "kil"))), vse[-1] if vse else None), ""
        if m:
            e = m[2].lower()
            enota = "kg" if e.startswith(("kg", "kil")) else "kos" if e.startswith(("ko", "pz", "pez", "pak", "zav")) else "zaboj"
        else:
            # Brez enote: število na začetku ali na koncu, ki ni velikost ribe
            m = re.match(r"\s*(\d{1,3}(?:[.,]\d+)?)\s*x?\s+(?=[^\W\d])", t) or re.search(r"(?<=[^\W\d])\s*[:x=]?\s+(\d{1,2}(?:[.,]\d+)?)\s*x?\s*$", t)
        kol  = float(m[1].replace(",", ".")) if m else None
        opis = (t[:m.start()] + " " + t[m.end():]) if m else t
        opis = " ".join(opis.strip(" ,.:-").split())
        r.append({"besedilo": d, "opis": opis, "kolicina": kol, "enota": enota})
    return r


_SPOR_NEPOMEMBNE = {_b for _b in ("prosim jutri danes lepo hvala dostava dobava svez cel riba ribe komad lahko bi rabim rabil rabimo zelim narocam narocilo "
                                  "se tudi za od do po in ali na z s kg kos kom pak zaboj gram glej etiketo lep dober dan pozdrav").split()}
# Beseda iz sporočila → beseda v nazivu
_SPOR_LASTNOSTI = (("ocisc", "očiščen"), ("filet", "file"), ("rezin", "rezine"), ("kuhan", "kuhan"), ("dimlj", "dimljen"), ("repk", "repki"), ("rep", "repi"),
                   ("zmrz", "zamrznjen"), ("zamrz", "zamrznjen"), ("divj", "divja"), ("mes", "meso"), ("trim", "trim"), ("panir", "paniran"))


def _ujemanje_sporocila(opis: str, artikli: list, kupuje: dict, enota: str = "", priblizno: bool = True):
    """(artikel, ocena, ali ga stranka že kupuje, natančna vrsta, [česar v ceniku ni]) ali None.
    Kar stranka napiše (država, velikost, trim, file …), ima prednost pred navado; navada odloča med enakovrednimi."""
    import re
    # Naša ali Alemarjeva šifra
    zetoni = {z.upper() for z in re.findall(r"[A-Za-z0-9]{4,}", opis)}
    for a in artikli:
        if zetoni & {_art_id(a), _nasa_sifra(a) or "-"}:
            return a, 100, _art_id(a) in kupuje, True, []
    vrsta, natancno, porabljene = _vrsta_sporocila(opis, {_vrsta(a) for a in artikli} - {""}, priblizno)
    if not vrsta:
        return _ujemanje_po_besedah(opis, artikli, kupuje) if priblizno else None
    o  = opis.lower()
    zl = o.translate(_KAR)
    kljucne = []        # [(napisano, koren v nazivu)]
    for beseda in re.findall(r"[^\W\d_]+", o):
        b = _koren(beseda)
        zb = beseda.translate(_KAR)
        if b in porabljene or len(b) < 3 or zb in _SPOR_NEPOMEMBNE or b in _SPOR_NEPOMEMBNE:
            continue
        lastnost = next((n for k, n in _SPOR_LASTNOSTI if zb.startswith(k)), None)
        drzava   = next((n for k, n in _SPOR_DRZAVE.items() if zb.startswith(k)), None)
        if lastnost or drzava:
            o += " " + (lastnost or drzava)
        kljucne.append((beseda, _koren(lastnost or drzava or beseda)))
    if vrsta in ("TUN", "MEČARICA"):
        o = re.sub(r"\bfile\w*", "filon", o)
        kljucne = [(n, "filon" if k == _koren("file") else k) for n, k in kljucne]
    if "trim" in zl:
        o += " file"
    # "4/6" je lahko 400-600 g, "1-2" 1-2 kg ali oznaka velikosti: velja razlaga, ki jo cenik pozna
    razlage, m = [o], re.search(r"(?<![\d,.])(\d{1,2})\s*[-/]\s*(\d{1,2})(?!\s*(?:kg|\d))", o)
    if m and int(m[2]) <= 12:
        razlage += [o[:m.start()] + f"{int(m[1]) * f}-{int(m[2]) * f}g" + o[m.end():] for f in (100, 1000)]

    nazivi = {}
    for a in artikli:
        if _vrsta(a) == vrsta:
            nazivi[id(a)] = {_koren(b) for b in re.findall(r"[^\W\d_]+", f"{a['naziv_slo']} {a.get('naziv', '')}".lower())}

    def ima(a, k):
        n = nazivi.get(id(a), set())
        return k in n or (len(k) >= 5 and any(_podobna_beseda(k, x) <= 1 for x in n))
    zadetki = {id(a): {k for _, k in kljucne if ima(a, k)} for a in artikli if id(a) in nazivi}
    znane   = set().union(*zadetki.values()) if zadetki else set()
    neznane = [n for n, k in kljucne if k not in znane]

    def tocke(x, velikost):
        t, a = x[0], x[1]
        if enota and enota == a.get("enota", "kg"):
            t += 8
        k = _znacilnosti(a["naziv_slo"])
        t += 30 * len(zadetki[id(a)])
        if "(srebrni" in a["naziv_slo"] or "divji" in a["naziv_slo"] and "divja" not in o:
            t -= 4
        ista_vel = not velikost or (k["velikost"] and abs(sum(velikost) / sum(k["velikost"]) - 1) < 0.15)
        if _art_id(a) in kupuje and ista_vel and zadetki[id(a)] == znane:
            t += 20 + min(kupuje[_art_id(a)]["krat"], 10)
        return t
    naj = None
    for r in razlage:
        for x in _ujemanja_artikla(f"{vrsta}, {r}", artikli, 500, prosto=True):
            t = tocke(x, _velikost_naziva(r))
            if naj is None or t > naj[0]:
                naj = (t, x)
    if not naj:
        return None
    ocena, art = naj[1]
    return art, ocena, _art_id(art) in kupuje, natancno, neznane


def _ujemanje_po_besedah(opis: str, artikli: list, kupuje: dict):
    """Vrsta ni prepoznana: išče besede iz sporočila v celotnih nazivih (slovenskih in Alemarjevih)."""
    import re
    besede = [k for k in (_koren(b) for b in re.findall(r"[^\W\d_]+", opis.lower())) if len(k) >= 4]
    if not besede:
        return None
    naj = None
    for a in artikli:
        naziv = {_koren(b) for b in re.findall(r"[^\W\d_]+", f"{a['naziv_slo']} {a.get('naziv', '')}".lower())}
        zadetki = sum(1.0 if b in naziv else 0.7 if any(_podobna_beseda(b, n) <= 1 for n in naziv) else 0 for b in besede)
        t = (zadetki / len(besede), _art_id(a) in kupuje, -len(naziv))
        if zadetki and (naj is None or t > naj[0]):
            naj = (t, a)
    return (naj[1], round(naj[0][0] * 60), naj[0][1], False, []) if naj and naj[0][0] >= 0.5 else None


def _render_sporocilo(kljuc: str, cenik: dict, stranke: list):
    """Prilepljeno sporočilo stranke → predlog vrstic → potrditev."""
    import hashlib
    import pandas as pd
    ver = st.session_state.get("spor_ver", 0)
    c1, c2 = st.columns([1, 2])
    stranka  = c1.selectbox("Stranka", stranke, index=None, placeholder="tipkaj …", key="spor_stranka")
    besedilo = c2.text_area("Sporočilo stranke (WhatsApp, SMS, e-pošta)", key=f"spor_txt_{ver}", height=130,
                            placeholder="5 kg brancin 400-600\norade 3 kg\n2 zaboja lignjev")
    if not stranka or not besedilo.strip():
        return
    artikli   = [{**a, "naziv_slo": a.get("naziv_slo") or a.get("naziv", ""), "cena": float(a["cena"])} for a in _artikli_cenika(cenik)]
    po_id     = {_art_id(a): a for a in artikli}
    iz_oznake = {_oznaka_artikla(a): a for a in artikli}
    kupuje    = _kaj_narocajo().get(stranka, {})
    nauceno   = _load_dobavnice().get("sporocila_popravki", {})
    znano, splosno = nauceno.get(stranka, {}), nauceno.get("*", {})
    vrstice, preskoceno = [], []
    for d in _razclani_sporocilo(besedilo):
        k = _norm_naziv(d["opis"])
        if znano.get(k) in po_id:
            art, ocena = po_id[znano[k]], "shranjeno"
        else:
            u = _ujemanje_sporocila(d["opis"], artikli, kupuje, d["enota"], priblizno=bool(d["kolicina"]))
            if splosno.get(k) in po_id and not (u and u[2]) and (not u or not u[3] or u[1] < 60):
                art, ocena = po_id[splosno[k]], "shranjeno"      # izraz, ki si ga že popravil pri drugi stranki
            elif u:
                art, ocena = u[0], ("kupuje" if u[2] else f"{u[1]} %") if u[3] else "≈ preveri"
                if u[4]:
                    ocena = "≈ ni: " + ", ".join(u[4])      # napisano, a pri tej vrsti v ceniku ne obstaja
            elif d["kolicina"] and d["opis"]:
                art, ocena = None, "?"
            else:
                preskoceno.append(d["besedilo"])     # pozdrav, podpis …
                continue
        if art and d["kolicina"] and not (ocena.startswith(("shranjeno", "kupuje", "≈"))) and not _velikost_naziva(d["opis"]) and _velikost_naziva(art["naziv_slo"]):
            ocena = "velikost?"
        vrstice.append({"Označi": False, "Sporočilo": d["besedilo"], "Alemar artikel": _oznaka_artikla(art) if art else None,
                        "Količina": d["kolicina"], "EM": d["enota"] or (art or {}).get("enota") or "kg",
                        "Ujemanje": ocena + ("" if d["enota"] or not d["kolicina"] else ", enota?"), "_k": k})
    if preskoceno:
        st.caption("Prezrto: " + "  ·  ".join(preskoceno[:8]))
    if not vrstice:
        st.info("V sporočilu ni prepoznanih artiklov.")
        return
    podpis = hashlib.sha256(f"{stranka}|{besedilo}|{cenik.get('id')}".encode()).hexdigest()[:10]
    # Po brisanju ostanejo ostale vrstice s popravki vred
    stanje = st.session_state.get("spor_stanje")
    if not stanje or stanje["podpis"] != podpis:
        stanje = {"podpis": podpis, "ver": 0, "vrstice": vrstice}
        st.session_state["spor_stanje"] = stanje
    vrstice = stanje["vrstice"]
    if not vrstice:
        st.info("Vse vrstice so izbrisane.")
        return
    df = pd.DataFrame(vrstice)
    df["Količina"] = df["Količina"].astype("float64")
    st.caption("Klikni celico in začni tipkati, da zamenjaš artikel (naziv ali šifra), količino ali EM.")
    ur = st.data_editor(df.drop(columns="_k"), key=f"spor_ed_{podpis}_{stanje['ver']}", hide_index=True, use_container_width=True,
                        column_order=["Označi", "Sporočilo", "Količina", "EM", "Alemar artikel", "Ujemanje"],
                        disabled=["Sporočilo", "Ujemanje"], column_config={
                            "Označi": st.column_config.CheckboxColumn(width="small", help="Označi vrstice in klikni »Izbriši označene«"),
                            "Sporočilo": st.column_config.TextColumn(width="medium"),
                            "Alemar artikel": st.column_config.SelectboxColumn(options=list(iz_oznake), width="large"),
                            "Količina": st.column_config.NumberColumn(min_value=0.0, format="%g"),
                            "EM": st.column_config.SelectboxColumn(options=_ENOTE, required=True, width="small"),
                            "Ujemanje": st.column_config.TextColumn(width="medium")})
    postavke, nepopolne, popravljeno = [], [], {}
    for v, r in zip(vrstice, ur.to_dict("records")):
        art, kol = iz_oznake.get(r["Alemar artikel"]), r["Količina"]
        if art and kol == kol and (kol or 0) > 0:
            postavke.append((art, float(kol), r["EM"]))
            if r["Alemar artikel"] != v.get("_predlog", v["Alemar artikel"]):
                popravljeno[v["_k"]] = _art_id(art)
        else:
            nepopolne.append(v["Sporočilo"])
    if nepopolne:
        st.warning("Brez artikla ali količine, ne bo dodano: " + "  ·  ".join(nepopolne))
    priblizne = [v["Sporočilo"] for v, r in zip(vrstice, ur.to_dict("records"))
                 if v["Ujemanje"].startswith("≈") and r["Alemar artikel"] == v["Alemar artikel"]]
    if priblizne:
        st.warning("Približno ujemanje, preveri artikel: " + "  ·  ".join(priblizne))
    oznacene = int(sum(bool(x) for x in ur["Označi"]))
    g1, g2, _ = st.columns([2, 1.5, 2.5])
    if g2.button(f"🗑 Izbriši označene ({oznacene})", key="spor_brisi", disabled=not oznacene, use_container_width=True):
        stanje["vrstice"] = [{**v, **r, "_predlog": v.get("_predlog", v["Alemar artikel"]), "Označi": False}
                             for v, r in zip(vrstice, ur.to_dict("records")) if not r["Označi"]]
        stanje["ver"] += 1
        st.rerun()
    if postavke and g1.button(f"Dodaj vrstice ({len(postavke)})", type="primary", key="spor_dodaj", use_container_width=True):
        ok, sporocilo = _vnesi_vec(kljuc, stranka, postavke)
        if ok:
            if popravljeno:
                # Zapomni si samo, kar si izrecno popravil
                def zapomni(d):
                    p = d.setdefault("sporocila_popravki", {})
                    p.setdefault(stranka, {}).update(popravljeno)
                    p.setdefault("*", {}).update(popravljeno)
                _spremeni_dobavnice(zapomni)
            st.session_state["spor_ver"] = ver + 1
        st.session_state["nar_sporocilo"] = (ok, sporocilo)
        st.rerun()


def _render_vnos(kljuc: str, cenik: dict):
    stranke = [s["naziv"] for s in _load_stranke()]
    g1, g2 = st.columns([5, 1.4], vertical_alignment="bottom")
    nacin = g1.radio("Način vnosa", ["Posamezno", "Običajno naročilo stranke", "Prilepi sporočilo"], horizontal=True,
                     key="nar_nacin", label_visibility="collapsed")
    with g2.popover("➕ Nova stranka", use_container_width=True):
        with st.form("nova_stranka", clear_on_submit=True):
            ns = st.text_input("Naziv stranke")
            nk = st.text_input("Kraj")
            nt = st.text_input("Telefon")
            if st.form_submit_button("Dodaj stranko") and ns.strip():
                _save_stranke(_load_stranke() + [{"naziv": ns, "kraj": nk, "telefon": nt}])
                st.rerun()
    if not stranke:
        st.info("Baza strank je prazna. Dodaj stranko tukaj ali jih uvozi v razdelku »Stranke in dobavnice«.")
    elif nacin == "Posamezno":
        _render_posamezno(kljuc, cenik, stranke)
    elif nacin == "Prilepi sporočilo":
        _render_sporocilo(kljuc, cenik, stranke)
    else:
        _render_obicajno(kljuc, cenik, stranke)


def _render_posamezno(kljuc: str, cenik: dict, stranke: list):
    artikli = _artikli_cenika(cenik)
    ostane = st.radio("Po dodajanju ostane izbrano", ["Stranka", "Artikel"], horizontal=True, key="nar_ostane",
                      help="Stranka: ena stranka naroča več artiklov. Artikel: več strank naroča isti artikel.")
    nS, nA, nK = (st.session_state.get(k, 0) for k in ("nar_nS", "nar_nA", "nar_nK"))

    def oznaka(i):
        a = artikli[i]
        return f"{_oznaka_artikla(a)}  ·  " + f"{float(a['cena']):.2f} €/{a.get('enota', 'kg')}".replace(".", ",", 1)

    with st.form(f"nar_vnos_{kljuc}", border=True):
        c = st.columns([2.2, 4.6, 1.1, 1.1, 1.7, 1.1], vertical_alignment="bottom")
        stranka  = c[0].selectbox("Stranka", stranke, index=None, placeholder="tipkaj …", key=f"nar_str_{nS}")
        i_art    = c[1].selectbox("Artikel", range(len(artikli)), index=None, format_func=oznaka,
                                  placeholder="tipkaj naziv ali šifro …", key=f"nar_art_{cenik.get('id','')}_{nA}")
        kolicina = c[2].number_input("Količina", min_value=0.0, value=None, step=1.0, format="%g", key=f"nar_kol_{nK}")
        em       = c[3].selectbox("EM", _ENOTE, index=None, placeholder="", key=f"nar_em_{nK}",
                                  help="Prazno = enota, v kateri se artikel prodaja (piše ob ceni)")
        opomba   = c[4].text_input("Opomba", key=f"nar_op_{nK}")
        if c[5].form_submit_button("Dodaj", type="primary", use_container_width=True):
            ok, sporocilo = _dodaj_vrstico(kljuc, stranka, artikli[i_art] if i_art is not None else None, kolicina, opomba, em or "")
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


def _render_vrstice(kljuc: str, vrstice: list, odprt: bool, cenik: dict):
    import pandas as pd
    if not odprt:
        st.dataframe(pd.DataFrame([{"Stranka": v["stranka"], "Artikel": v["naziv_slo"], "Količina": _fmt_kol(v["kolicina"]),
                                    "EM": v["enota"], "Opomba": v.get("opomba", "")}
                                   for vs in _po_strankah(vrstice).values() for v in vs]), hide_index=True, use_container_width=True)
        return
    VSE = "Vse stranke"
    narocniki = list(_po_strankah(vrstice))
    c = st.columns([2.4, 1.3, 1.5, 1.5, 1.7], vertical_alignment="bottom")
    if st.session_state.get("nar_filter") not in [VSE] + narocniki:
        st.session_state["nar_filter"] = VSE
    izbrana = c[0].selectbox("Pokaži", [VSE] + narocniki, key="nar_filter")
    if izbrana != VSE:
        njene = _po_strankah(vrstice)[izbrana]
        with c[1].popover("💬 Potrdilo", use_container_width=True):
            besedilo = (f"Pozdravljeni,\npotrjujemo naročilo za {_oznaka_kljuca(kljuc)}:\n"
                        + "\n".join(f"• {v['naziv_slo']} — {_kol_em(v['kolicina'], v['enota'])}"
                                    + (f" ({v['opomba']})" if v.get("opomba") else "") for v in njene) + "\n\nOltre Con")
            st.code(besedilo, language=None, wrap_lines=True)
            tel = _wa_stevilka(next((s.get("telefon", "") for s in _load_stranke() if s["naziv"] == izbrana), ""))
            if tel:
                from urllib.parse import quote
                st.link_button("Odpri v WhatsApp", f"https://wa.me/{tel}?text={quote(besedilo)}")
        if c[2].button("🗑 Celo naročilo", key="nar_brisi_str", use_container_width=True, help=f"Izbriše celotno naročilo: {izbrana}"):
            ok, _ = _popravi_vrstice(kljuc, {v["id"]: {"brisi": True} for v in njene}, f"izbrisano naročilo: {izbrana}")
            st.session_state["nar_sporocilo"] = (ok, f"Naročilo stranke {izbrana} je izbrisano. Povrneš ga z »Razveljavi«.")
            st.rerun()
    prej = _narocilo_dneva(kljuc).get("prej") or []
    gumb_brisi = c[4].empty()
    if prej and c[3].button("↶ Razveljavi", key="nar_undo", use_container_width=True, help=f"Zadnja sprememba: {prej[-1]['opis']}"):
        st.session_state["nar_sporocilo"] = _razveljavi(kljuc, prej[-1]["id"])
        st.rerun()

    urejene = [v for s, vs in _po_strankah(vrstice).items() for v in vs if izbrana in (VSE, s)]
    dejansko = {v["id"]: (float(v["kolicina"]), v.get("opomba", ""), v["enota"], v["stranka"], v["art_id"]) for v in urejene}
    # Popravek količine ali opombe ne sestavi tabele na novo, zato lahko popravljaš vrstico za vrstico brez miške
    stanje = st.session_state.get("ur_stanje")
    if not stanje or stanje["za"] != (kljuc, izbrana) or stanje["pricakovano"] != dejansko:
        stanje = {"za": (kljuc, izbrana), "vrstice": [dict(v) for v in urejene], "pricakovano": dict(dejansko), "narejeno": {},
                  "ver": st.session_state.get("ur_ver", 0) + 1}
        st.session_state["ur_ver"] = stanje["ver"]
        st.session_state["ur_stanje"] = stanje
    osnova, ed_key = stanje["vrstice"], f"nar_ur_{stanje['ver']}"

    iz_oznake = {_oznaka_artikla(a): a for a in _artikli_cenika(cenik)}
    oznaka_id = {_art_id(a): o for o, a in iz_oznake.items()}
    polja = {"Stranka": "stranka", "Količina": "kolicina", "EM": "enota", "Opomba": "opomba", "Artikel": "art"}

    oznacene = [osnova[int(i)]["id"] for i, r in (st.session_state.get(ed_key) or {}).get("edited_rows", {}).items() if r.get("Označi")]
    if gumb_brisi.button(f"🗑 Izbriši označene ({len(oznacene)})", key="nar_brisi_ozn", type="primary" if oznacene else "secondary",
                         disabled=not oznacene, use_container_width=True):
        ok, sporocilo = _popravi_vrstice(kljuc, {i: {"brisi": True} for i in oznacene})
        st.session_state["nar_sporocilo"] = (ok, sporocilo[:1].upper() + sporocilo[1:] + ". Povrneš z »Razveljavi«." if ok else sporocilo)
        st.rerun()

    def shrani():
        s, sp = st.session_state["ur_stanje"], {}
        for i, r in st.session_state[ed_key].get("edited_rows", {}).items():
            v = s["vrstice"][int(i)]
            for stolpec, vr in r.items():
                if stolpec in polja and s["narejeno"].get((v["id"], stolpec)) != (vr,):
                    if stolpec == "Artikel":
                        vr = iz_oznake.get(vr)
                        if not vr:
                            continue
                    sp.setdefault(v["id"], {})[polja[stolpec]] = vr
        if not sp:
            return
        ok, sporocilo = _popravi_vrstice(kljuc, sp)
        if not ok:
            st.session_state["nar_sporocilo"] = (ok, sporocilo)
            return
        for i, r in st.session_state[ed_key]["edited_rows"].items():
            for stolpec, vr in r.items():
                s["narejeno"][(s["vrstice"][int(i)]["id"], stolpec)] = (vr,)
        for id_, x in sp.items():
            if id_ in s["pricakovano"]:
                k, o, em, *ostalo = s["pricakovano"][id_]
                s["pricakovano"][id_] = (round(float(x["kolicina"] or 0), 3) if "kolicina" in x else k,
                                         (x["opomba"] or "") if "opomba" in x else o,
                                         x.get("enota") or em, *ostalo)

    df = pd.DataFrame([{
        "Označi": False, "Stranka": v["stranka"], "Artikel": oznaka_id.get(v["art_id"]) or _oznaka_artikla(v), "Količina": float(v["kolicina"]),
        "EM": v["enota"], "Opomba": v.get("opomba", ""),
    } for v in osnova])
    imena = sorted({s["naziv"] for s in _load_stranke()} | {v["stranka"] for v in osnova}, key=str.lower)
    st.caption("Klikni celico in začni tipkati: stranka, artikel (naziv ali šifra), količina, EM, opomba. Popravki se shranijo sproti. Za brisanje označi vrstice na začetku in klikni »Izbriši označene«.")
    st.data_editor(df, key=ed_key, on_change=shrani, hide_index=True, use_container_width=True,
                   column_order=["Označi", "Stranka", "Količina", "EM", "Artikel", "Opomba"], column_config={
        "Označi":   st.column_config.CheckboxColumn(width="small", help="Označi vrstice in klikni »Izbriši označene«"),
        "Stranka":  st.column_config.SelectboxColumn(options=imena, required=True, width="medium"),
        "Artikel":  st.column_config.SelectboxColumn(options=sorted(set(iz_oznake) | set(df["Artikel"])), required=True, width="large"),
        "Količina": st.column_config.NumberColumn(min_value=0.0, format="%g"),
        "EM":       st.column_config.SelectboxColumn(options=_ENOTE, required=True, width="small"),
    })


def _oznaka_kljuca(kljuc: str) -> str:
    return _fmt_datum(kljuc) if len(kljuc) == 10 else kljuc


def _preveri_narocilo(kljuc: str, vrstice: list, cenik: dict) -> list:
    """Opozorila pred zaključkom: nenavadne količine, artikli zunaj cenika, redne stranke brez naročila."""
    from datetime import timedelta
    zg, opozorila = _kaj_narocajo(izpusti=kljuc), []
    v_ceniku = {_art_id(a) for a in _artikli_cenika(cenik)}
    for v in vrstice:
        opis = f"{v['stranka']}: {v['naziv_slo']} — {_kol_em(v['kolicina'], v['enota'])}"
        if v_ceniku and v["art_id"] not in v_ceniku:
            opozorila.append(f"{opis}: artikla ni v veljavnem ceniku")
        prejsnje = [k[v["enota"]] for k in zg.get(v["stranka"], {}).get(v["art_id"], {}).get("po_dnevih", {}).values() if v["enota"] in k]
        if len(prejsnje) >= 2 and float(v["kolicina"]) >= 3 * max(prejsnje):
            opozorila.append(f"{opis}: do zdaj največ {_fmt_kol(max(prejsnje))} {v['enota']}")
    if len(kljuc) == 10:
        od = (datetime.strptime(kljuc, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
        danes = {v["stranka"] for v in vrstice}
        redne = [s for s, arts in zg.items() if s not in danes
                 and len({d for z in arts.values() for d in z["po_dnevih"] if od <= d < kljuc}) >= 3]
        if redne:
            opozorila.append("Redne stranke brez naročila: " + ", ".join(sorted(redne, key=str.lower)))
    return opozorila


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
    s_kraj, s_tel = najdi("kraj", "kraj pošte", "mesto"), najdi("telefon", "tel", "gsm", "mobitel")
    df = df.fillna("")
    stranke, videni = [], set()
    for _, r in df.iterrows():
        naziv = " ".join(str(r[s_naziv]).split())
        if not naziv or naziv.lower() in videni:
            continue
        videni.add(naziv.lower())
        kraj = " ".join(str(r[s_kraj]).split()) if s_kraj is not None else ""
        tel  = str(r[s_tel]).strip() if s_tel is not None else ""
        # Matična stranka pride v bazo kot poslovalnice
        matica = next((m for m in _POSLOVALNICE if m.lower() == naziv.lower()), None)
        for n in [f"{matica} ({p})" for p in _POSLOVALNICE[matica]] if matica else [naziv]:
            stranke.append({"naziv": n, "kraj": kraj, "telefon": tel})
    return stranke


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
        st.caption("Izvoz strank iz Minimaxa ali tabela s stolpcem »Naziv« (neobvezno »Kraj« in »Telefon«).")
        f = st.file_uploader("Datoteka", type=["xlsx", "csv"], key=f"str_up_{ver}", label_visibility="collapsed")
        if f is not None:
            try:
                uvoz = _stranke_iz_datoteke(f.getvalue(), f.name)
            except Exception as e:
                st.error(f"Datoteke ni mogoče prebrati: {e}")
                return
            obst  = {s["naziv"].lower() for s in stranke}
            novi  = [u for u in uvoz if u["naziv"].lower() not in obst]
            manjka = [s["naziv"] for s in stranke if s["naziv"].lower() not in {u["naziv"].lower() for u in uvoz}]
            if not uvoz:
                st.warning("V datoteki ni strank.")
                return
            st.write(f"V datoteki: {len(uvoz)}. Novih: {len(novi)}. V bazi, a ne v datoteki: {len(manjka)}.")
            g1, g2 = st.columns(2)
            if g1.button(f"Zamenjaj bazo s tem seznamom ({len(uvoz)})", type="primary", key="str_zamenjaj", use_container_width=True,
                         help="V bazi ostanejo samo stranke iz datoteke. Vpisani telefoni in opombe se ohranijo, naročila in dobavnice tudi."):
                _pisi_json(STRANKE_FILE + ".pred_zamenjavo", stranke)
                _save_stranke(_zdruzi_stranke(uvoz, stranke))
                st.session_state["str_ver"] = ver + 1
                st.rerun()
            if novi and g2.button(f"Samo dodaj nove ({len(novi)})", key="str_uvozi", use_container_width=True):
                _save_stranke(stranke + novi)
                st.session_state["str_ver"] = ver + 1
                st.rerun()
            if manjka:
                st.caption("Ob zamenjavi se odstranijo: " + ", ".join(manjka[:15]) + (" …" if len(manjka) > 15 else ""))


def _zdruzi_stranke(uvoz: list, stare: list) -> list:
    """Seznam iz datoteke; kjer v njej podatka ni, ostane že vpisani telefon, kraj ali opomba."""
    prej = {s["naziv"].lower(): s for s in stare}
    return [{p: u.get(p) or prej.get(u["naziv"].lower(), {}).get(p, "") for p in ("naziv", "kraj", "telefon", "opomba")} for u in uvoz]


def _load_sifranti() -> dict:
    return {"poslovalnice": [], **_beri_json(SIFRANTI_FILE, {})}


def _spremeni_sifrante(sprememba):
    with _NAROCILA_ZAKLEP:
        d = _load_sifranti()
        sprememba(d)
        _pisi_json(SIFRANTI_FILE, d)


# ─── Dobavnice strank ─────────────────────────────────────────────────────────
# Iz dobavnic program izve, kaj stranka kupuje. Vsak artikel se poveže z najbližjim
# artiklom iz Alemar cenika; potrjene povezave si zapomni za naslednje uvoze.

_NI_PRI_ALEMARJU = "— ni pri Alemarju —"
_VRSTE_SOPOMENKE = {"KORBEL": "GRBA", "RDEČI TUN": "TUN", "TUNA": "TUN", "LIGENJ": "LIGNJI", "TOTANO": "TOTANI",
                    "SARDELA": "SARDELE", "ŠKAMP": "ŠKAMPI", "MOL": "MOLI", "KLAPAVICA": "KLAPAVICE", "OSTRIGA": "OSTRIGE",
                    "PEDOČI": "KLAPAVICE", "LADINKA": "LADINKE", "TRSKA": "POLENOVKA", "BAKALA": "POLENOVKA"}
_ENOTE_DOB = {"kg": "kg", "kos": "kos", "kom": "kos", "pak": "kos", "pak.": "kos", "kpl": "kos", "zav": "kos"}
_DRZAVE_SLO = ["hrvaška", "grčija", "španija", "italija", "sicilija", "jadran", "norveška", "škotska", "irska", "danska", "nizozemska",
               "francija", "portugalska", "turčija", "maroko", "tunizija", "senegal", "argentina", "patagonija", "čile", "peru", "indija",
               "vietnam", "kanada", "amerika", "evropa", "aljaska", "pacifik", "slovenija", "sredozemlje", "oman", "ekvador", "albanija", "malta", "ciper", "mavretanija", "črna gora", "islandija", "švedska", "tanzanija",
               "nova zelandija", "južna afrika", "združeno kraljestvo", "nemčija", "madagaskar", "mehika", "tajska", "kitajska"]


def _load_dobavnice() -> dict:
    return {"dokumenti": [], "ujemanja": {}, **_beri_json(DOBAVNICE_FILE, {})}


def _spremeni_dobavnice(sprememba):
    with _NAROCILA_ZAKLEP:
        d = _load_dobavnice()
        sprememba(d)
        _pisi_json(DOBAVNICE_FILE, d)


def _velikost_naziva(naziv: str):
    """(od, do) prve velikosti v nazivu; kg pretvori v g. 400-600g, 1-2 kg, 10/15, 1000g+."""
    import re
    n = re.sub(r"karton.*|\d+(?:,\d+)? ?× ?[\d,]+.*", "", naziv.lower())
    n = re.sub(r"\d+\s*[-/]\s*\d+\s*cm", "", n)
    m = re.search(r"(?<![\d,.])(\d{1,5}(?:,\d)?)\s*[-/]\s*(\d{1,5}(?:,\d)?)\s*(kg)?", n)
    p = re.search(r"(?<![\d,.])(\d{3,5})\s*g?\s*\+", n)
    if p and (not m or p.start() < m.start()):
        return float(p[1]), float(p[1]) * 1.5
    if m:
        k = 1000 if m[3] else 1
        a, b = float(m[1].replace(",", ".")) * k, float(m[2].replace(",", ".")) * k
        return (min(a, b), max(a, b)) if b > 0 else None
    return None


def _vrsta_naziva(naziv: str, vrste: set) -> str:
    """Najdaljša znana vrsta na začetku naziva."""
    import re
    n = " ".join(re.sub(r"[^A-ZČŠŽĆĐ ]", " ", naziv.upper()).split()) + " "
    zadetki = [v for v in list(vrste) + list(_VRSTE_SOPOMENKE) if v and n.startswith(v + " ")]
    if not zadetki:
        return ""
    v = max(zadetki, key=len)
    return v if v in vrste else _VRSTE_SOPOMENKE.get(v, "")


def _znacilnosti(naziv: str) -> dict:
    import re
    n = naziv.lower().replace("fileji", "file").replace("predkuhan", "kuhan").replace("repi", "repki").replace("vrat", "")
    oblika = {o for o in _OBLIKE if o in n and o not in ("očišč", "neočišč", "kozarc", "repi")}
    if "narezek" in n: oblika.add("rezine")
    return {
        "oblika": oblika, "stanje": "zamrznjeno" if "zamrz" in n else "odtaljeno" if "odtal" in n else "sveže",
        "ociscen": "očišč" in n and "neočišč" not in n, "velikost": _velikost_naziva(naziv),
        "drzava": {d for d in _DRZAVE_SLO if d in n},
        "besede": {b for b in re.findall(r"[a-zčšžćđ0-9]{2,}", re.sub(r"karton.*", "", n)) if not b.isdigit()},
    }


def _ujemanja_artikla(naziv: str, artikli: list, n: int = 5, prosto: bool = False) -> list:
    """[(ocena 0–100, artikel)] — vrsta mora biti enaka, ostalo znižuje oceno.
    prosto=True (sporočilo stranke): kar ni napisano, ne znižuje ocene."""
    import math
    vrste = {_vrsta(a) for a in artikli} - {""}
    vrsta = _vrsta_naziva(naziv, vrste)
    if not vrsta:
        return []
    z, rezultat = _znacilnosti(naziv), []
    for a in artikli:
        if _vrsta(a) != vrsta:
            continue
        k, ocena = _znacilnosti(a["naziv_slo"]), 100.0
        manjka = z["oblika"] ^ k["oblika"]
        # File iz sveže ribe režete sami: cela riba iste velikosti je pravi izvor
        lasten_file = manjka == {"file"} and "file" in z["oblika"] and z["stanje"] == k["stanje"] == "sveže"
        ocena -= 6 if lasten_file else 25 * min(len(manjka), 2)
        # Pripravljena jed ali drobovina ni nadomestek za surovino
        ocena -= 40 if manjka & {"omaki", "črnilu", "savor", "namaz", "vicentinsko", "jetra", "ikre", "lička", "polnjen"} else 0
        if z["stanje"] != k["stanje"] and not (prosto and z["stanje"] == "sveže" and "svež" not in naziv.lower()):
            ocena -= 12 if {z["stanje"], k["stanje"]} == {"zamrznjeno", "odtaljeno"} else 25
        if vrsta in ("LIGNJI", "SIPA", "TOTANI") and z["ociscen"] != k["ociscen"]:
            ocena -= 20
        v1, v2 = z["velikost"], k["velikost"]
        if v1 and v2:
            ocena -= min(45, 30 * abs(math.log(max(v1[0] + v1[1], 1) / max(v2[0] + v2[1], 1))))
        elif v1 or v2:
            ocena -= 12
        if z["drzava"] and k["drzava"]:
            ocena -= 0 if z["drzava"] & k["drzava"] else 8
        elif z["drzava"] or k["drzava"]:
            ocena -= 3
        skupne = len(z["besede"] & k["besede"]) / max(len(z["besede"]), 1)
        ocena -= 10 * (1 - skupne)
        rezultat.append((max(0, round(ocena)), a))
    return sorted(rezultat, key=lambda r: (-r[0], r[1]["cena"], _art_id(r[1])))[:n]


def _stevilo(s) -> float:
    s = str(s).strip().replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _vrstica_dobavnice(vrstica: str):
    """Iz vrstice besedila izlušči (naziv, količina, enota) ali None."""
    import re
    en = r"(kg|kos|kom|pak\.?|kpl|zav)"
    st_dec, st_vse = r"(\d{1,3}(?:\.\d{3})*,\d{1,4}|\d+\.\d{2,4}|\d+,\d{1,4})", r"(\d+)"
    # Celo število pred enoto je količina, razen če je del oznake (FAO 41 kos 6,00)
    celo = rf"(?<![\d,./-])(?<!FAO )(?<!št\. ){st_vse}\s*{en}(?=\s+\d)"
    for vz, kol, e in ((rf"(?<![\d,./-]){st_dec}\s*{en}(?![\w])", 1, 2), (celo, 1, 2), (rf"(?<![\w.]){en}\s+{st_dec}(?![\d%])", 2, 1),
                       (rf"(?<![\d,./-]){st_vse}\s*{en}(?![\w])", 1, 2)):
        zadetki = list(re.finditer(vz, vrstica, re.I))
        # Količina stoji za nazivom; "pak. 1 kg" in "1-2 kg" sta del naziva
        zadetki = [m for m in zadetki if m.start() > 5 and not re.search(r"(pak\.?|vak\.?)\s*$", vrstica[:m.start()], re.I)]
        if zadetki:
            m = zadetki[-1]
            naziv = vrstica[:m.start()].strip()
            naziv = re.sub(r"^\d{1,3}[.)]?\s+", "", naziv)
            naziv = re.sub(r"^(?=\S*\d)[A-ZČŠŽ0-9-]{4,14}\s+(?=\S*[A-Za-zČŠŽčšž]{3})", "", naziv)
            return naziv.strip(" ,;|"), _stevilo(m[kol]), _ENOTE_DOB.get(m[e].lower(), "kg")
    return None


def _preberi_dobavnico(vsebina: bytes, ime: str) -> dict:
    """PDF, Excel ali CSV → {"datum", "vrstice": [{naziv, kolicina, enota, stranka?, datum?}], "besedilo"}"""
    import re, io
    r = {"datum": "", "vrstice": [], "besedilo": ""}
    vzorec_dat = r"(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d{2})"

    def v_iso(m):
        try:
            return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
        except ValueError:
            return ""

    if ime.lower().endswith(".pdf"):
        import pdfplumber
        with pdfplumber.open(io.BytesIO(vsebina)) as pdf:
            r["besedilo"] = "\n".join(p.extract_text() or "" for p in pdf.pages)
        m = re.search(r"datum[^\d\n]{0,40}" + vzorec_dat, r["besedilo"], re.I) or re.search(vzorec_dat, r["besedilo"])
        r["datum"] = v_iso(m) if m else ""
        for vrstica in r["besedilo"].split("\n"):
            v = _vrstica_dobavnice(vrstica)
            if v and v[1] > 0 and len(v[0]) > 2 and not re.match(r"(skupaj|neto|bruto|znesek|osnova|ddv|za plačilo)", v[0], re.I):
                r["vrstice"].append({"naziv": v[0], "kolicina": v[1], "enota": v[2]})
        return r

    import pandas as pd
    if ime.lower().endswith(".csv"):
        for enc in ("utf-8-sig", "cp1250"):
            try:
                surovo = pd.read_csv(io.BytesIO(vsebina), sep=None, engine="python", encoding=enc, dtype=str, header=None)
                break
            except UnicodeDecodeError:
                continue
        listi = [surovo]
    else:
        listi = list(pd.read_excel(io.BytesIO(vsebina), sheet_name=None, header=None).values())
    for df in listi:
        glava, st_ = None, {}
        for i in range(min(25, len(df))):
            celice = [str(c).strip().lower() for c in df.iloc[i]]

            def najdi(*zac):
                return next((j for z_ in zac for j, c in enumerate(celice) if c.startswith(z_)), None)
            nz, kl = najdi("naziv art", "artikel", "naziv", "opis"), najdi("količ", "kolic", "kol.")
            if nz is not None and kl is not None:
                glava = i
                st_ = {"naziv": nz, "kolicina": kl, "enota": najdi("me", "em", "enota"),
                       "stranka": najdi("stranka", "kupec", "naziv stranke", "prejemnik"), "datum": najdi("datum")}
                break
        if glava is None:
            continue
        for _, v in df.iloc[glava + 1:].iterrows():
            naziv, kol = str(v.iloc[st_["naziv"]]).strip(), v.iloc[st_["kolicina"]]
            kol = _stevilo(kol) if isinstance(kol, str) else (0.0 if kol is None or kol != kol else float(kol))
            if naziv.lower() in ("", "nan", "none") or kol <= 0 or naziv.lower().startswith("skupaj"):
                continue
            zapis = {"naziv": naziv, "kolicina": kol, "enota": "kg"}
            if st_["enota"] is not None:
                zapis["enota"] = _ENOTE_DOB.get(str(v.iloc[st_["enota"]]).strip().lower(), "kg")
            if st_["stranka"] is not None and str(v.iloc[st_["stranka"]]) != "nan":
                zapis["stranka"] = " ".join(str(v.iloc[st_["stranka"]]).split())
            if st_["datum"] is not None:
                d = v.iloc[st_["datum"]]
                m = re.search(vzorec_dat, str(d))
                zapis["datum"] = v_iso(m) if m else (d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else "")
            r["vrstice"].append(zapis)
    datumi = [v["datum"] for v in r["vrstice"] if v.get("datum")]
    r["datum"] = max(datumi) if datumi else ""
    return r


def _shrani_dobavnico(stranka: str, ime: str, odtis: str, datum: str, vrstice: list):
    """vrstice: [{naziv, art_id, kolicina, enota, datum}]. art_id "" = ni pri Alemarju. Povezave si zapomni."""
    def sprememba(d):
        if any(x["odtis"] == odtis and x["stranka"] == stranka for x in d["dokumenti"]):
            return
        d["dokumenti"].append({"id": str(uuid.uuid4())[:8], "odtis": odtis, "stranka": stranka, "ime": ime,
                               "datum": datum, "uvozeno": _zdaj(), "vrstice": vrstice})
        for v in vrstice:
            d["ujemanja"][_norm_naziv(v["naziv"])] = v["art_id"]
    _spremeni_dobavnice(sprememba)


def _kaj_narocajo(dni: int = 180, izpusti: str = "") -> dict:
    """{stranka: {art_id: {"krat", "zadnjic", "kolicine": {enota: vsota}, "po_dnevih": {dan: {enota: kol}}}}}
    iz naročil in uvoženih dobavnic. izpusti = dan naročila, ki se ne šteje."""
    from datetime import timedelta
    od = (datetime.strptime(_danes(), "%Y-%m-%d") - timedelta(days=dni)).strftime("%Y-%m-%d")
    zg: dict = {}

    def dodaj(stranka, dan, art_id, kolicina, enota):
        art_id, enota = _id_artikla(art_id), "kos" if enota == "pak." else enota
        if not art_id or dan < od:
            return
        z = zg.setdefault(stranka, {}).setdefault(art_id, {"po_dnevih": {}, "kolicine": {}})
        d = z["po_dnevih"].setdefault(dan, {})
        d[enota] = round(d.get(enota, 0) + float(kolicina or 0), 3)
        z["kolicine"][enota] = round(z["kolicine"].get(enota, 0) + float(kolicina or 0), 3)
    for dan, n in _beri_json(NAROCILA_FILE, {}).items():
        if len(dan) == 10 and dan != izpusti:
            for v in n.get("vrstice", []):
                dodaj(v["stranka"], dan, v["art_id"], v["kolicina"], v["enota"])
    for d in _load_dobavnice()["dokumenti"]:
        for v in d["vrstice"]:
            dodaj(d["stranka"], v.get("datum") or d["datum"], v["art_id"], v["kolicina"], v["enota"])
    for arts in zg.values():
        for z in arts.values():
            z.update(krat=len(z["po_dnevih"]), zadnjic=max(z["po_dnevih"]))
    return zg


def _render_dobavnice(teden: dict, tedni: list):
    import hashlib
    import pandas as pd
    cenik = _veljavni_cenik(teden, tedni)
    imena = [s["naziv"] for s in _load_stranke()]
    if not imena:
        st.info("Najprej dodaj stranke.")
        return
    if not cenik:
        st.info("Najprej naloži Alemar cenik, da se artikli z dobavnic lahko povežejo.")
        return
    artikli = [{**a, "naziv_slo": a.get("naziv_slo") or a.get("naziv", ""), "cena": float(a["cena"])}
               for a in cenik.get("artikli", []) if float(a.get("cena") or 0) > 0]
    po_id   = {_art_id(a): a for a in artikli}
    oznaka  = {i: _oznaka_artikla(a) for i, a in po_id.items()}
    iz_oznake = {o: i for i, o in oznaka.items()}

    sporocilo = st.session_state.pop("dob_sporocilo", None)
    if sporocilo:
        st.success(sporocilo)
    stranka = st.selectbox("Stranka", imena, index=None, placeholder="tipkaj …", key="dob_stranka")
    if not stranka:
        return

    ver = st.session_state.get("dob_ver", 0)
    datoteke = st.file_uploader(f"Dobavnice za {stranka} (PDF, Excel, CSV)", type=["pdf", "xlsx", "csv"],
                                accept_multiple_files=True, key=f"dob_up_{stranka}_{ver}")
    d = _load_dobavnice()
    znani = {x["odtis"] for x in d["dokumenti"] if x["stranka"] == stranka}
    za_pregled, nalozeno = [], {}
    for f in datoteke or []:
        vsebina = f.getvalue()
        odtis = hashlib.sha256(vsebina).hexdigest()[:20]
        if odtis in znani or odtis in nalozeno:
            st.caption(f"»{f.name}« je pri tej stranki že uvožena.")
            continue
        try:
            p = _preberi_dobavnico(vsebina, f.name)
        except Exception as e:
            st.error(f"»{f.name}« ni berljiva: {e}")
            continue
        vrste = p["vrstice"]
        if any(v.get("stranka") for v in vrste):
            # Zbirni izpis z več strankami: vzemi samo izbrano
            vrste = [v for v in vrste if v.get("stranka", "").lower() in (stranka.lower(), _maticna(stranka).lower())]
        if not vrste:
            st.warning(f"V »{f.name}« ni najdenih artiklov" + (" za to stranko." if p["vrstice"] else
                       ". Če je skenirana slika, besedila ni mogoče prebrati." if f.name.lower().endswith(".pdf") and len(p["besedilo"]) < 50 else "."))
            continue
        druge = [i for i in imena if i.lower() in p["besedilo"].lower()]
        if druge and stranka not in druge:
            st.warning(f"Na »{f.name}« piše {', '.join(druge)}, izbrana pa je {stranka}. Preveri.")
        if not p["datum"]:
            st.caption(f"»{f.name}«: datuma ni bilo mogoče prebrati, uporabljen je današnji.")
        nalozeno[odtis] = (f.name, p["datum"] or _danes())
        for v in vrste:
            za_pregled.append({**v, "odtis": odtis, "datum": v.get("datum") or p["datum"] or _danes()})

    if za_pregled:
        # Isti artikel se pregleda enkrat, tudi če je na več dobavnicah
        nazivi: dict = {}
        for v in za_pregled:
            k = _norm_naziv(v["naziv"])
            nazivi.setdefault(k, {"naziv": v["naziv"], "krat": 0})["krat"] += 1
        vrstice = []
        for k, v in nazivi.items():
            if k in d["ujemanja"] and (d["ujemanja"][k] == "" or d["ujemanja"][k] in po_id):
                izbran, ocena = d["ujemanja"][k], "shranjeno"
            else:
                u = _ujemanja_artikla(v["naziv"], artikli, 1)
                dobro = bool(u) and u[0][0] >= 60
                izbran, ocena = (_art_id(u[0][1]) if dobro else ""), (f"{u[0][0]} %" if dobro else "?")
            vrstice.append({"Na dobavnici": v["naziv"], "Alemar artikel": oznaka.get(izbran, _NI_PRI_ALEMARJU),
                            "Ujemanje": ocena, "Krat": v["krat"]})
        vrstice.sort(key=lambda x: (x["Ujemanje"] == "shranjeno", 0 if x["Ujemanje"] == "?" else 1,
                                    int(x["Ujemanje"].split()[0]) if x["Ujemanje"][0].isdigit() else 0))
        st.markdown(f"**Preveri povezave** ({len(nazivi)} artiklov, dobavnic: {len(nalozeno)}). Negotove so na vrhu.")
        podpis = hashlib.sha256("".join(sorted(nalozeno)).encode()).hexdigest()[:10]
        ur = st.data_editor(pd.DataFrame(vrstice), hide_index=True, use_container_width=True, key=f"dob_ed_{stranka}_{podpis}",
                            column_order=["Ujemanje", "Na dobavnici", "Alemar artikel", "Krat"],
                            disabled=["Na dobavnici", "Ujemanje", "Krat"], column_config={
                                "Na dobavnici": st.column_config.TextColumn(width="large"),
                                "Alemar artikel": st.column_config.SelectboxColumn(
                                    options=[_NI_PRI_ALEMARJU] + sorted(iz_oznake), required=True, width="large")})
        if st.button(f"💾 Shrani dobavnice za {stranka}", type="primary", key="dob_shrani"):
            izbire = {_norm_naziv(r_["Na dobavnici"]): iz_oznake.get(r_["Alemar artikel"], "") for r_ in ur.to_dict("records")}
            for odtis, (ime, datum) in nalozeno.items():
                _shrani_dobavnico(stranka, ime, odtis, datum, [
                    {"naziv": v["naziv"], "art_id": izbire.get(_norm_naziv(v["naziv"]), ""), "kolicina": v["kolicina"],
                     "enota": v["enota"], "datum": v["datum"]} for v in za_pregled if v["odtis"] == odtis])
            st.session_state["dob_ver"] = ver + 1
            st.session_state["dob_sporocilo"] = f"Shranjeno za {stranka}. Število dobavnic: {len(nalozeno)}."
            st.rerun()

    kupuje = _kaj_narocajo().get(stranka, {})
    st.markdown(f"**Kaj kupuje {stranka}** (zadnjih 180 dni, naročila in dobavnice)")
    if not kupuje:
        st.caption("Še ni podatkov.")
    else:
        st.dataframe(pd.DataFrame([{
            "Artikel": po_id[i]["naziv_slo"] if i in po_id else f"šifra {i} (ni v trenutnem ceniku)", "Krat": z["krat"],
            "Zadnjič": _fmt_datum(z["zadnjic"]), "Skupaj": " + ".join(f"{_fmt_kol(k)} {e}" for e, k in z["kolicine"].items())}
            for i, z in sorted(kupuje.items(), key=lambda x: (-x[1]["krat"], x[0]))]), hide_index=True, use_container_width=True)
    dokumenti = [x for x in d["dokumenti"] if x["stranka"] == stranka]
    if dokumenti:
        with st.expander(f"Uvožene dobavnice ({len(dokumenti)})"):
            for x in sorted(dokumenti, key=lambda x: x["datum"], reverse=True):
                o1, o2 = st.columns([11, 1])
                o1.caption(f"{_fmt_datum(x['datum'])}  ·  {x['ime']}  ·  {len(x['vrstice'])} vrstic")
                if o2.button("✕", key=f"dob_del_{x['id']}", help="Izbriši to dobavnico"):
                    _spremeni_dobavnice(lambda dd, i=x["id"]: dd.update(dokumenti=[y for y in dd["dokumenti"] if y["id"] != i]))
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


# ─── RENDER ──────────────────────────────────────────────────────────────────

def _render_izvoz_cenika(teden: dict):
    """Celoten cenik v slovenščini za stranke (HTML in Excel)."""
    import pandas as pd, io
    cenik   = _najnovejsi_ceniki(teden.get("ceniki_dob", []))
    artikli = [a for c in cenik for a in c.get("artikli", []) if float(a.get("cena") or 0) > 0]
    if not artikli:
        return
    uredi  = lambda a: (a.get("naziv_slo") or a.get("naziv", "")).lower()
    glava  = _glava_html("Cenik", f"{_oznaka_dneva(teden)} &nbsp;·&nbsp; Cene brez DDV", _logo_b64())
    html, vrste = glava, []
    for sklop in SKLOPI:
        for ps in PODSKOPI:
            arts = sorted([a for a in artikli if a.get("sklop") == sklop and a.get("podsklop") == ps], key=uredi)
            html += _sklop_html_izvoz(f"{sklop} — {'fileji' if ps == 'Fileji' else 'cele ribe'}", arts)
            vrste += [{"Naziv": a.get("naziv_slo") or a.get("naziv", ""), "Latinski naziv": a.get("latinski_naziv", ""),
                       "Cena €": float(a["cena"]), "Enota": a.get("enota") or "kg"} for a in arts]
    html = ('<!DOCTYPE html><html><head><meta charset="utf-8"><style>body{font-family:Arial,sans-serif;font-size:11px;'
            f'color:#222;margin:20px 40px;}}*{{box-sizing:border-box;}}</style></head><body>{html}</body></html>')
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(vrste).to_excel(writer, index=False, sheet_name="Cenik")
        for stolpec, sirina in zip("ABCD", [70, 24, 12, 8]):
            writer.sheets["Cenik"].column_dimensions[stolpec].width = sirina
    e1, e2 = st.columns(2)
    e1.download_button("⬇️ Cenik za stranke (HTML)", html.encode("utf-8"), mime="text/html", use_container_width=True,
                       file_name=f"cenik_{teden['datum_od']}.html", key=f"dl_html_{teden['id']}")
    e2.download_button("⬇️ Cenik za stranke (Excel)", buf.getvalue(), use_container_width=True,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       file_name=f"cenik_{teden['datum_od']}.xlsx", key=f"dl_xl_{teden['id']}")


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
        st.caption("Za naročila se uporabi najnovejši Alemar cenik.")
        _render_izvoz_cenika(teden)
        _veljaven = _veljavni_cenik(teden, tedni)
        if _veljaven:
            _render_nase_sifre(_veljaven)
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
            st.caption("Izbriše Alemar cenik tega dne. Naročila strank ostanejo.")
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
        for cenik in t.get("ceniki_dob", []):
            for art in cenik.get("artikli", []):
                art["podsklop"] = _dolocii_podsklop(art)
                _dopolni_sifro(art)
    _uredi_poslovalnice()

    veljavni = _veljavni_cenik(teden, tedni)
    opis = f"Alemar cenik {_fmt_datum(veljavni.get('datum','')) or '—'}, {len(veljavni.get('artikli',[]))} artiklov" if veljavni else "ni cenika"
    st.markdown(f"### {_oznaka_dneva(teden)}  ·  {opis}")

    # Izriše se samo izbrani razdelek (zavihki bi vsakič izrisali vse)
    razdelki = ["📋 Naročila", "📥 Alemar cenik", "👥 Stranke in dobavnice", "📊 Analiza cen"]
    razdelek = st.radio("Razdelek", razdelki, index=0 if veljavni else 1, horizontal=True,
                        key="ceniki_razdelek", label_visibility="collapsed")
    st.divider()

    if razdelek == razdelki[0]:
        _render_narocilo(teden, tedni)
    elif razdelek == razdelki[1]:
        _render_alemar_cenik(teden, tedni)
    elif razdelek == razdelki[2]:
        _render_dobavnice(teden, tedni)
        st.divider()
        st.markdown("#### Baza strank")
        _render_stranke()
    else:
        _render_analiza(teden, tedni)

    st.session_state["ceniki_tedni"] = tedni
    # Ceniki se na disk shranijo samo ob nalaganju in kliku "Shrani"; naročila in stranke sproti
