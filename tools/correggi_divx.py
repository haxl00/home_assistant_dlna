#!/usr/bin/env python3
"""
correggi_divx.py - corregge SENZA RICODIFICA le intestazioni dei file AVI DivX 5
che la TV LG rifiuta via DLNA (MiniDLNA), rendendole uguali a quelle degli Xvid
che la TV riproduce.

Cosa cambia nel flusso video (fotogrammi e audio restano identici, bit per bit):
  1. aggiunge le intestazioni mancanti VOS (profilo Advanced Simple@L5) e VO
     davanti a ogni "video object" (000001 00) che ne è privo;
  2. riscrive il VOL (000001 2x) nella stessa forma degli Xvid che la TV legge:
     tipo oggetto 17 (Advanced Simple) invece di 0, versione (verid) 1 invece di 2,
     senza parametri VBV, con frequenza fotogrammi fissa (presa dal file AVI).
     Il VOL viene riscritto solo se non usa funzioni che cambierebbero la decodifica
     (QPel, GMC, newpred, matrici personalizzate...); altrimenti si corregge solo il tipo;
  3. sostituisce la firma "DivX..." nei dati utente (solo se il flusso non è "packed",
     cioè senza la "p" finale) con "XviD0050", come negli Xvid che la TV legge
     (predefinito, --firma xvid). Nota: i lettori basati su ffmpeg (VLC, ecc.) vedendo
     la firma Xvid usano l'IDCT di Xvid e sul PC l'immagine può differire di pochissimo.
     Con --firma lavc si usa invece una firma neutra e la decodifica su PC resta identica;
  4. imposta il codice del codec (FourCC) a XVID.
Poi ricostruisce l'indice dell'AVI (idx1) con le nuove posizioni.

Versione 2.4 (5 dicembre 2026): AVI senza indice idx1 rimuxati con ffmpeg (se presente)
  e poi corretti, invece di essere saltati.
Versione 2.3 (5 dicembre 2026): riconosce anche profilo/livello diverso da Advanced
  Simple@L5 (lo riscrive), "packed bitstream" (lo scompatta con ffmpeg, se presente:
  è una causa nota di file AVI che le LG non riproducono), codec non MPEG-4 Part 2
  (es. DivX 3, da ricodificare); mostra il codec audio; opzione --forza.
Versione 2.2 (5 dicembre 2026): senza argomenti elabora la cartella dello script.
Versione 2.1 (5 dicembre 2026): firma Xvid come predefinita.
Versione 2 (5 dicembre 2026). La versione 1 faceva solo i punti 1, 4 e la correzione
del tipo oggetto, e non è bastata. Si può rilanciare anche sui file già corretti con la v1.

Non tocca mai gli originali: scrive i file corretti in una sottocartella.

Uso:
  python correggi_divx.py                               -> tutti gli .avi della cartella
                                                           in cui si trova lo script
                                                           (anche con doppio clic)
  python correggi_divx.py "Film1.avi"            -> corretti\\Film1.avi
  python correggi_divx.py C:\\Film                        -> tutti gli .avi della cartella
  python correggi_divx.py C:\\Film --out D:\\FilmCorretti
  python correggi_divx.py C:\\Film --solo-analisi        -> dice cosa farebbe, senza scrivere
  python correggi_divx.py "Film1.avi" --firma lavc  -> firma neutra invece di quella Xvid

Requisiti: Python 3.8+. Nessuna libreria esterna.
"""
import argparse
import math
import os
import shutil
import struct
import subprocess
import sys

SIGNATURES = {"lavc": b"Lavc60.31.102", "xvid": b"XviD0050"}
SIGNATURE = SIGNATURES["xvid"]
PROFILE = 0xF5          # Advanced Simple@L5 (come negli Xvid che funzionano)
OBJECT_TYPE = 17        # Advanced Simple
VOS_VO = b"\x00\x00\x01\xB0" + bytes([PROFILE]) + b"\x00\x00\x01\xB5\x09"
# 0x09 = is_visual_object_identifier 0, visual_object_type 1 (video),
#        video_signal_type 0, poi bit di allineamento: identico a Xvid


# ---------------------------------------------------------------- bit reader/writer
class BitR:
    def __init__(self, data):
        self.d = data
        self.p = 0

    def r(self, n):
        v = 0
        for _ in range(n):
            byte = self.d[self.p >> 3] if (self.p >> 3) < len(self.d) else 0
            v = (v << 1) | ((byte >> (7 - (self.p & 7))) & 1)
            self.p += 1
        return v


class BitW:
    def __init__(self):
        self.bits = []

    def w(self, v, n):
        for i in range(n - 1, -1, -1):
            self.bits.append((v >> i) & 1)

    def stuffing(self):
        # next_start_code(): uno '0' e poi '1' fino al byte successivo
        self.bits.append(0)
        while len(self.bits) % 8:
            self.bits.append(1)

    def bytes(self):
        out = bytearray()
        for i in range(0, len(self.bits), 8):
            v = 0
            for b in self.bits[i:i + 8]:
                v = (v << 1) | b
            out.append(v)
        return bytes(out)


def time_bits(res):
    return max(1, math.ceil(math.log2(res))) if res > 1 else 1


def parse_vol(payload):
    """Legge i campi del VOL. Ritorna (campi, riscrivibile?, motivo)."""
    b = BitR(payload)
    f = {}
    f["random_access"] = b.r(1)
    f["type"] = b.r(8)
    verid = 1
    if b.r(1):
        verid = b.r(4)
        b.r(3)
    f["verid"] = verid
    ar = b.r(4)
    f["ar"] = ar
    if ar == 15:
        f["par"] = (b.r(8), b.r(8))
    f["vbv"] = False
    f["low_delay"] = 0
    if b.r(1):
        f["chroma"] = b.r(2)
        f["low_delay"] = b.r(1)
        if b.r(1):
            f["vbv"] = True
            for n in (15, 1, 15, 1, 15, 1, 3, 11, 1, 15, 1):
                b.r(n)
    else:
        f["chroma"] = 1
    if b.r(2) != 0:
        return f, False, "forma non rettangolare"
    if not b.r(1):
        return f, False, "marker mancante"
    f["res"] = b.r(16)
    b.r(1)
    f["fixed"] = b.r(1)
    if f["fixed"]:
        f["inc"] = b.r(time_bits(f["res"]))
    b.r(1); f["w"] = b.r(13); b.r(1); f["h"] = b.r(13); b.r(1)
    f["interlaced"] = b.r(1)
    f["obmc_disable"] = b.r(1)
    if b.r(1 if verid == 1 else 2):
        return f, False, "GMC/sprite"
    if b.r(1):
        return f, False, "not_8_bit"
    f["quant_type"] = b.r(1)
    if f["quant_type"]:
        if b.r(1):
            return f, False, "matrice intra personalizzata"
        if b.r(1):
            return f, False, "matrice non-intra personalizzata"
    if verid != 1 and b.r(1):
        return f, False, "QPel"
    if not b.r(1):
        return f, False, "complexity estimation"
    f["resync_disable"] = b.r(1)
    if b.r(1):
        return f, False, "data partitioning"
    if verid != 1:
        if b.r(1):
            return f, False, "newpred"
        if b.r(1):
            return f, False, "reduced resolution"
    if b.r(1):
        return f, False, "scalability"
    return f, True, ""


def build_vol(f, fps):
    """VOL nella forma Xvid: verid 1, niente VBV, fps fisso se noto."""
    w = BitW()
    w.w(f["random_access"], 1)
    w.w(OBJECT_TYPE, 8)
    w.w(0, 1)                       # is_object_layer_identifier = 0 (verid 1)
    w.w(f["ar"], 4)
    if f["ar"] == 15:
        w.w(f["par"][0], 8)
        w.w(f["par"][1], 8)
    w.w(1, 1)                       # vol_control_parameters
    w.w(f["chroma"], 2)
    w.w(f["low_delay"], 1)
    w.w(0, 1)                       # vbv_parameters = 0
    w.w(0, 2)                       # forma rettangolare
    w.w(1, 1)                       # marker
    res = f["res"]
    w.w(res, 16)
    w.w(1, 1)                       # marker
    inc = None
    if fps:
        inc = int(round(res / fps))
        if inc <= 0 or inc >= (1 << time_bits(res)) or abs(res / inc - fps) > 0.01:
            inc = None
    if inc is None and f["fixed"]:
        inc = f["inc"]
    if inc:
        w.w(1, 1)
        w.w(inc, time_bits(res))
    else:
        w.w(0, 1)
    w.w(1, 1); w.w(f["w"], 13); w.w(1, 1); w.w(f["h"], 13); w.w(1, 1)
    w.w(f["interlaced"], 1)
    w.w(f["obmc_disable"], 1)
    w.w(0, 1)                       # sprite_enable (1 bit con verid 1)
    w.w(0, 1)                       # not_8_bit
    w.w(f["quant_type"], 1)
    if f["quant_type"]:
        w.w(0, 1)
        w.w(0, 1)                   # niente matrici personalizzate
    w.w(1, 1)                       # complexity_estimation_disable
    w.w(f["resync_disable"], 1)
    w.w(0, 1)                       # data_partitioned
    w.w(0, 1)                       # scalability
    w.stuffing()
    return w.bytes()


FPS = None   # frequenza fotogrammi del file AVI in lavorazione (da strh)
AUDIO = None # codec audio del file AVI in lavorazione (da strf)
AUDIO_NAMES = {0x0001: "PCM", 0x0050: "MP2", 0x0055: "MP3", 0x00FF: "AAC", 0x1610: "AAC",
               0x2000: "AC3", 0x2001: "DTS", 0x0161: "WMA", 0x0162: "WMA Pro", 0x706D: "AAC"}


# ---------------------------------------------------------------- flusso video
def scan_codes(data):
    i = 0
    n = len(data)
    while True:
        i = data.find(b"\x00\x00\x01", i)
        if i < 0 or i + 3 >= n:
            return
        yield i, data[i + 3]
        i += 3


def vol_object_type(data, pos):
    """pos = indice dello start code VOL (00 00 01 2x)"""
    if pos + 6 > len(data):
        return None
    b0, b1 = data[pos + 4], data[pos + 5]
    return ((b0 & 0x7F) << 1) | (b1 >> 7)


UNPACKED = False   # True mentre si corregge un file appena scompattato con ffmpeg


def is_divx_signature(ud):
    # la firma "DivX...p" indica packed bitstream: si tocca solo se il flusso è già stato scompattato
    return ud.startswith(b"DivX") and (UNPACKED or not ud.rstrip(b"\x00").endswith(b"p"))


def fix_video_payload(data, stats):
    """Restituisce (nuovi_byte, modificato?)."""
    if b"\x00\x00\x01" not in data:
        return data, False
    codes = list(scan_codes(data))
    has_vos = any(c == 0xB0 for _, c in codes)
    out = bytearray(data)
    changed = False
    # 2) VOL riscritto in forma Xvid  3) firma DivX nei dati utente
    #    (dal fondo verso l'inizio, così le posizioni precedenti restano valide)
    for k in range(len(codes) - 1, -1, -1):
        pos, c = codes[k]
        end = codes[k + 1][0] if k + 1 < len(codes) else len(out)
        if 0x20 <= c <= 0x2F:
            t = vol_object_type(out, pos)
            fields, ok, why = parse_vol(bytes(out[pos + 4:end]))
            if ok:
                newvol = build_vol(fields, FPS)
                if bytes(out[pos + 4:end]) != newvol:
                    out[pos + 4:end] = newvol
                    stats["vol_riscritti"] += 1
                    stats["tipo_originale"] = t
                    stats["verid_originale"] = fields["verid"]
                    stats["vbv_tolto"] = stats["vbv_tolto"] or fields["vbv"]
                    changed = True
            else:
                stats["vol_non_riscritti"] = why
                if t is not None and t not in (1, 17):
                    out[pos + 4] = (out[pos + 4] & 0x80) | (OBJECT_TYPE >> 1)
                    out[pos + 5] = (out[pos + 5] & 0x7F) | ((OBJECT_TYPE & 1) << 7)
                    stats["tipo_originale"] = t
                    changed = True
        elif c == 0xB0:
            if pos + 4 < len(out) and out[pos + 4] != PROFILE:
                stats["profilo_originale"] = out[pos + 4]
                out[pos + 4] = PROFILE
                stats["profili_riscritti"] += 1
                changed = True
        elif c == 0xB2:
            if is_divx_signature(bytes(out[pos + 4:end])):
                out[pos + 4:end] = SIGNATURE
                stats["firme_divx_sostituite"] += 1
                changed = True
    # 1) VOS + VO mancanti: inseriti davanti al video_object_start_code (00 00 01 00..1F)
    if not has_vos:
        codes = list(scan_codes(bytes(out)))
        inserts = [pos for pos, c in codes if c <= 0x1F]
        if inserts:
            for pos in reversed(inserts):
                out[pos:pos] = VOS_VO
                stats["vos_inseriti"] += 1
                changed = True
        else:
            # nessun VO start code: lo aggiungiamo insieme a VOS e VO davanti al VOL
            for pos in reversed([p for p, c in codes if 0x20 <= c <= 0x2F]):
                out[pos:pos] = VOS_VO + b"\x00\x00\x01\x00"
                stats["vos_inseriti"] += 1
                changed = True
    return bytes(out), changed


def analyze_payload(data, info):
    codes = list(scan_codes(data))
    vops = sum(1 for _, c in codes if c == 0xB6)
    if vops or any(0x20 <= c <= 0x2F for _, c in codes):
        info["mpeg4"] = True
    if vops > 1:
        info["packed_chunks"] = info.get("packed_chunks", 0) + 1
    for k, (pos, c) in enumerate(codes):
        end = codes[k + 1][0] if k + 1 < len(codes) else len(data)
        if c == 0xB0:
            info["vos"] = True
            if pos + 4 < len(data):
                info["profilo"] = data[pos + 4]
        elif 0x20 <= c <= 0x2F and info.get("tipo") is None:
            info["tipo"] = vol_object_type(data, pos)
            fields, ok, why = parse_vol(data[pos + 4:end])
            info["verid"] = fields.get("verid")
            info["vbv"] = fields.get("vbv")
            info["vol_forma_xvid"] = (not ok) or (fields.get("verid") == 1 and not fields.get("vbv")
                                                  and fields.get("type") in (1, 17))
        elif c == 0xB2:
            ud = data[pos + 4:end]
            if is_divx_signature(ud):
                info["firma_divx"] = True
            if ud.startswith(b"DivX") and ud.rstrip(b"\x00").endswith(b"p"):
                info["firma_packed"] = True


# ---------------------------------------------------------------- AVI (RIFF)
class AviError(Exception):
    pass


def read_chunk_header(f):
    h = f.read(8)
    if len(h) < 8:
        return None, None
    return h[:4], struct.unpack("<I", h[4:])[0]


def parse_avi(path):
    """Ritorna i blocchi principali dell'AVI o solleva AviError."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        riff, _ = read_chunk_header(f)
        form = f.read(4)
        if riff != b"RIFF" or form != b"AVI ":
            raise AviError("non è un file AVI")
        top = []
        pos = 12
        while pos + 8 <= size:
            f.seek(pos)
            fid, fsz = read_chunk_header(f)
            if fid is None:
                break
            ltype = f.read(4) if fid in (b"LIST", b"RIFF") else None
            top.append((fid, fsz, pos, ltype))
            pos += 8 + fsz + (fsz & 1)
            if fid == b"RIFF":
                raise AviError("file AVI OpenDML (oltre 1 GB, segmento AVIX): non gestito")
        return top


def find_video_stream(hdrl):
    """Ritorna (indice_stream, offset fccHandler, offset biCompression, strf (off,size), offset indx)."""
    global FPS, AUDIO
    AUDIO = None
    idx = -1
    i = 12  # dopo 'LIST' size 'hdrl'
    res = None
    while i + 8 <= len(hdrl):
        cid = hdrl[i:i + 4]
        csz = struct.unpack("<I", hdrl[i + 4:i + 8])[0]
        if cid == b"LIST" and hdrl[i + 8:i + 12] == b"strl":
            idx += 1
            j = i + 12
            end = i + 8 + csz
            strh_vids = False
            strh_auds = False
            handler_off = comp_off = None
            strf = None
            indx_off = None
            fps = None
            while j + 8 <= end:
                sid = hdrl[j:j + 4]
                ssz = struct.unpack("<I", hdrl[j + 4:j + 8])[0]
                if sid == b"strh" and hdrl[j + 8:j + 12] == b"vids":
                    strh_vids = True
                    handler_off = j + 12
                    scale, rate = struct.unpack("<II", hdrl[j + 28:j + 36])
                    fps = (rate / scale) if scale else None
                elif sid == b"strh" and hdrl[j + 8:j + 12] == b"auds":
                    strh_auds = True
                elif sid == b"strf" and strh_auds and AUDIO is None and ssz >= 2:
                    tag = struct.unpack("<H", hdrl[j + 8:j + 10])[0]
                    AUDIO = AUDIO_NAMES.get(tag, "0x%04X" % tag)
                elif sid == b"strf" and strh_vids:
                    comp_off = j + 8 + 16
                    strf = (j + 8, ssz)
                elif sid == b"indx" and strh_vids:
                    indx_off = j
                j += 8 + ssz + (ssz & 1)
            if strh_vids and res is None:
                res = (idx, handler_off, comp_off, strf, indx_off)
                FPS = fps
        i += 8 + csz + (csz & 1)
    if res is None:
        raise AviError("nessuna traccia video trovata")
    return res


def process(path, outpath, only_analyze=False, force=False, already_unpacked=False):
    top = parse_avi(path)
    hdrl_e = next((t for t in top if t[0] == b"LIST" and t[3] == b"hdrl"), None)
    movi_e = next((t for t in top if t[0] == b"LIST" and t[3] == b"movi"), None)
    idx1_e = next((t for t in top if t[0] == b"idx1"), None)
    if not hdrl_e or not movi_e:
        raise AviError("struttura AVI incompleta (manca hdrl o movi)")
    no_index = not idx1_e

    with open(path, "rb") as f:
        f.seek(hdrl_e[2])
        hdrl = bytearray(f.read(8 + hdrl_e[1]))
        vidx, handler_off, comp_off, strf, indx_off = find_video_stream(hdrl)
        vtag = b"%02d" % vidx
        fourcc = bytes(hdrl[comp_off:comp_off + 4]) if comp_off else b"????"

        # analisi rapida: primi chunk video
        info = {"vos": False, "profilo": None, "tipo": None}
        if strf and strf[1] > 40:
            analyze_payload(bytes(hdrl[strf[0] + 40: strf[0] + strf[1]]), info)
        movi_start = movi_e[2] + 12
        movi_end = movi_e[2] + 8 + movi_e[1]
        scanned = 0
        pos = movi_start
        while pos + 8 <= movi_end and scanned < 50:
            f.seek(pos)
            cid, csz = read_chunk_header(f)
            if cid is None:
                break
            if cid == b"LIST":
                pos += 12
                continue
            if cid[:2] == vtag and cid[2:] in (b"dc", b"db") and csz:
                analyze_payload(f.read(min(csz, 1 << 20)), info)
                scanned += 1
            pos += 8 + csz + (csz & 1)

        reasons = []
        packed = bool(info.get("packed_chunks") or info.get("firma_packed"))
        if not info.get("mpeg4"):
            raise AviError("codec %s: non è MPEG-4 Part 2 (DivX 3/MS-MPEG4 o altro), va ricodificato"
                           % fourcc.decode("latin-1"))
        if not info["vos"]:
            reasons.append("VOS assente")
        elif info["profilo"] != PROFILE:
            reasons.append("profilo 0x%02X" % info["profilo"])
        if info["tipo"] not in (1, 17):
            reasons.append("tipo VOL %s" % info["tipo"])
        if not info.get("vol_forma_xvid", True):
            reasons.append("VOL non in forma Xvid (verid/VBV)")
        if info.get("firma_divx"):
            reasons.append("firma DivX")
        if packed:
            reasons.append("packed bitstream")
        if no_index:
            reasons.append("indice idx1 assente")
        needs = bool(reasons) or force
        summary = {
            "fourcc": fourcc.decode("latin-1"),
            "VOS": "presente" if info["vos"] else "ASSENTE",
            "profilo": ("0x%02X" % info["profilo"]) if info["profilo"] is not None else "-",
            "tipo VOL": info["tipo"],
            "verid": info.get("verid"),
            "VBV": "sì" if info.get("vbv") else "no",
            "firma DivX": "sì" if info.get("firma_divx") else "no",
            "packed": "sì" if packed else "no",
            "audio": AUDIO or "-",
            "motivi": reasons,
            "da correggere": needs,
        }
        if only_analyze or not needs:
            return summary, None

    if (packed or no_index) and not already_unpacked:
        # packed bitstream o indice mancante: si rimuxa con ffmpeg (senza ricodifica,
        # scompattando se serve), poi si correggono le intestazioni
        ff = shutil.which("ffmpeg")
        if not ff:
            raise AviError("%s: serve ffmpeg nel PATH (senza ricodifica)"
                           % ("packed bitstream" if packed else "indice idx1 assente"))
        tmp_unpacked = outpath + ".unpacked.avi"
        cmd = [ff, "-v", "error", "-y", "-i", path, "-map", "0", "-c", "copy"]
        if packed:
            cmd += ["-bsf:v", "mpeg4_unpack_bframes"]
        cmd += ["-vtag", "XVID", tmp_unpacked]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0 or not os.path.isfile(tmp_unpacked):
            raise AviError("ffmpeg non è riuscito a scompattare: %s" % r.stderr.decode("utf-8", "replace")[:200])
        global UNPACKED
        UNPACKED = True
        try:
            _, stats = process(tmp_unpacked, outpath, False, True, True)
        finally:
            UNPACKED = False
            if os.path.isfile(tmp_unpacked):
                os.remove(tmp_unpacked)
        stats["scompattato"] = packed
        stats["rimuxato"] = True
        return summary, stats

    with open(path, "rb") as f:
        f.seek(hdrl_e[2])
        hdrl = bytearray(f.read(8 + hdrl_e[1]))
        vidx, handler_off, comp_off, strf, indx_off = find_video_stream(hdrl)
        vtag = b"%02d" % vidx

        stats = {"vol_riscritti": 0, "vos_inseriti": 0, "chunk_modificati": 0, "tipo_originale": None,
                 "verid_originale": None, "vbv_tolto": False, "firme_divx_sostituite": 0,
                 "vol_non_riscritti": "", "profili_riscritti": 0, "profilo_originale": None,
                 "scompattato": False}

        # --- intestazione AVI: FourCC -> XVID, indice OpenDML disattivato (le posizioni cambiano)
        if handler_off is not None:
            hdrl[handler_off:handler_off + 4] = b"XVID"
        if comp_off is not None:
            hdrl[comp_off:comp_off + 4] = b"XVID"
        if indx_off is not None:
            hdrl[indx_off:indx_off + 4] = b"JUNK"
        if strf and strf[1] > 40:
            ext = bytes(hdrl[strf[0] + 40: strf[0] + strf[1]])
            fixed, ch = fix_video_payload(ext, dict(stats))
            if ch and len(fixed) == len(ext):
                hdrl[strf[0] + 40: strf[0] + strf[1]] = fixed
            else:
                # intestazioni anche in strf (extradata): qui si cambia solo a parità di lunghezza
                ext = bytearray(ext)
                codes = list(scan_codes(bytes(ext)))
                for k, (cpos, c) in enumerate(codes):
                    cend = codes[k + 1][0] if k + 1 < len(codes) else len(ext)
                    if c == 0xB0 and cpos + 4 < len(ext):
                        ext[cpos + 4] = PROFILE
                    elif c == 0xB2 and is_divx_signature(bytes(ext[cpos + 4:cend])) and cend - cpos - 4 >= len(SIGNATURE):
                        ext[cpos + 4:cend] = SIGNATURE.ljust(cend - cpos - 4, b" ")
                hdrl[strf[0] + 40: strf[0] + strf[1]] = ext

        tmp = outpath + ".part"
        with open(tmp, "wb") as o:
            o.write(b"RIFF\x00\x00\x00\x00AVI ")   # dimensione corretta alla fine
            new_movi_pos = None
            offset_map = {}   # vecchio offset del chunk -> (nuovo offset, nuova dimensione)
            for fid, fsz, fpos, ltype in top:
                if fid == b"LIST" and ltype == b"hdrl":
                    o.write(hdrl)
                    if len(hdrl) & 1:
                        o.write(b"\x00")
                elif fid == b"LIST" and ltype == b"movi":
                    new_movi_pos = o.tell()
                    o.write(b"LIST\x00\x00\x00\x00movi")
                    copy_movi(f, o, fpos + 12, fpos + 8 + fsz, vtag, offset_map, stats)
                    end = o.tell()
                    o.seek(new_movi_pos + 4)
                    o.write(struct.pack("<I", end - new_movi_pos - 8))
                    o.seek(end)
                elif fid == b"idx1":
                    f.seek(fpos + 8)
                    idx = bytearray(f.read(fsz))
                    rebuild_idx1(idx, movi_e[2], new_movi_pos, offset_map)
                    o.write(b"idx1" + struct.pack("<I", len(idx)))
                    o.write(idx)
                else:
                    f.seek(fpos)
                    o.write(f.read(8 + fsz + (fsz & 1)))
            total = o.tell()
            o.seek(4)
            o.write(struct.pack("<I", total - 8))
        os.replace(tmp, outpath)
        return summary, stats


def copy_movi(f, o, start, end, vtag, offset_map, stats):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        cid, csz = read_chunk_header(f)
        if cid is None:
            break
        if cid == b"LIST":
            # LIST 'rec ' o simili: ricopiamo l'intestazione e scendiamo dentro
            ltype = f.read(4)
            lpos = o.tell()
            o.write(b"LIST\x00\x00\x00\x00" + ltype)
            offset_map[pos] = (lpos, None)
            copy_movi(f, o, pos + 12, pos + 8 + csz, vtag, offset_map, stats)
            lend = o.tell()
            o.seek(lpos + 4)
            o.write(struct.pack("<I", lend - lpos - 8))
            o.seek(lend)
            pos += 8 + csz + (csz & 1)
            continue
        data = f.read(csz)
        if cid[:2] == vtag and cid[2:] in (b"dc", b"db") and csz:
            new, ch = fix_video_payload(data, stats)
            if ch:
                stats["chunk_modificati"] += 1
                data = new
        npos = o.tell()
        o.write(cid + struct.pack("<I", len(data)) + data)
        if len(data) & 1:
            o.write(b"\x00")
        offset_map[pos] = (npos, len(data))
        pos += 8 + csz + (csz & 1)


def rebuild_idx1(idx, old_movi_pos, new_movi_pos, offset_map):
    n = len(idx) // 16
    if n == 0:
        return
    first_off = struct.unpack("<I", idx[8:12])[0]
    # gli offset di idx1 possono essere relativi a 'movi' (di solito) o assoluti
    relative = first_off < old_movi_pos
    old_base = old_movi_pos + 8 if relative else 0
    new_base = new_movi_pos + 8 if relative else 0
    for k in range(n):
        e = 16 * k
        off = struct.unpack("<I", idx[e + 8:e + 12])[0]
        m = offset_map.get(off + old_base)
        if m is None:
            continue
        nabs, nsize = m
        idx[e + 8:e + 12] = struct.pack("<I", nabs - new_base)
        if nsize is not None:
            idx[e + 12:e + 16] = struct.pack("<I", nsize)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Corregge senza ricodifica le intestazioni dei DivX 5")
    ap.add_argument("input", nargs="?",
                    help="file .avi oppure cartella (predefinita: la cartella in cui si trova lo script)")
    ap.add_argument("--out", help="cartella di destinazione (predefinita: sottocartella 'corretti')")
    ap.add_argument("--solo-analisi", action="store_true", help="mostra cosa farebbe, senza scrivere")
    ap.add_argument("--forza", action="store_true",
                    help="corregge anche i file che sembrano già a posto")
    ap.add_argument("--firma", choices=sorted(SIGNATURES), default="xvid",
                    help="firma che sostituisce quella DivX (predefinita: xvid)")
    a = ap.parse_args()
    global SIGNATURE
    SIGNATURE = SIGNATURES[a.firma]
    no_args = len(sys.argv) == 1          # avviato senza argomenti (es. doppio clic)
    if a.input is None:
        a.input = os.path.dirname(os.path.abspath(__file__))
        print("Cartella: %s" % a.input)

    if os.path.isdir(a.input):
        files = sorted(os.path.join(a.input, n) for n in os.listdir(a.input) if n.lower().endswith(".avi"))
        base = a.input
    elif os.path.isfile(a.input):
        files = [a.input]
        base = os.path.dirname(os.path.abspath(a.input))
    else:
        sys.exit("Non trovato: %s" % a.input)
    outdir = a.out or os.path.join(base, "corretti")
    if not a.solo_analisi:
        os.makedirs(outdir, exist_ok=True)

    corretti, ok, errori = [], [], []
    for p in files:
        name = os.path.basename(p)
        try:
            summary, stats = process(p, os.path.join(outdir, name), a.solo_analisi, a.forza)
            line = ("%s  [FourCC %s, VOS %s, profilo %s, tipo VOL %s, verid %s, VBV %s, firma DivX %s, "
                    "packed %s, audio %s]" % (
                        name, summary["fourcc"], summary["VOS"], summary["profilo"], summary["tipo VOL"],
                        summary["verid"], summary["VBV"], summary["firma DivX"], summary["packed"],
                        summary["audio"]))
            if summary["motivi"]:
                line += "\n      motivi: " + ", ".join(summary["motivi"])
            if not summary["da correggere"]:
                ok.append(line)
            elif a.solo_analisi:
                corretti.append(line + "  -> DA CORREGGERE")
            else:
                msg = ("\n      -> corretto: %s%d VOS/VO aggiunti, %d profili riscritti, %d VOL riscritti "
                       "(tipo %s->17, verid %s->1%s), %d firme DivX sostituite, %d fotogrammi chiave toccati, fps %s"
                       % (("scompattato (packed -> normale), " if stats.get("scompattato") else
                           ("rimuxato con ffmpeg (indice ricostruito), " if stats.get("rimuxato") else "")),
                          stats["vos_inseriti"], stats["profili_riscritti"], stats["vol_riscritti"],
                          stats["tipo_originale"], stats["verid_originale"],
                          ", VBV tolto" if stats["vbv_tolto"] else "",
                          stats["firme_divx_sostituite"], stats["chunk_modificati"],
                          ("%.3f" % FPS) if FPS else "?"))
                if stats["vol_non_riscritti"]:
                    msg += " [VOL non riscritto: %s]" % stats["vol_non_riscritti"]
                corretti.append(line + msg)
        except AviError as e:
            errori.append("%s  -> %s" % (name, e))
        except Exception as e:
            errori.append("%s  -> errore: %s" % (name, e))
        print(".", end="", flush=True)
    print()
    if corretti:
        print("\n%s (%d):" % ("Da correggere" if a.solo_analisi else "Corretti", len(corretti)))
        for line in corretti:
            print("  " + line)
        if not a.solo_analisi:
            print("  File corretti in: %s" % outdir)
    if ok:
        print("\nGià a posto, non toccati (%d):" % len(ok))
        for line in ok:
            print("  " + line)
    if errori:
        print("\nNon elaborati (%d):" % len(errori))
        for line in errori:
            print("  " + line)
    if not files:
        print("Nessun file .avi trovato in %s" % a.input)
    if no_args:
        try:
            input("\nPremi Invio per chiudere...")
        except EOFError:
            pass


if __name__ == "__main__":
    main()
