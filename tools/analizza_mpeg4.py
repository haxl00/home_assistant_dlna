#!/usr/bin/env python3
"""
analizza_mpeg4.py - confronta le intestazioni video di file AVI/MKV/MP4 in MPEG-4 Part 2
(DivX / Xvid) per capire perché alcuni partono sulla TV e altri no.

Non modifica niente: legge solo i primi fotogrammi di ogni file.

Requisiti: Python 3.8+ e ffmpeg/ffprobe nel PATH (o indicati con --ffmpeg / --ffprobe).

Uso:
    python analizza_mpeg4.py "Film2.avi" "Film3.avi" "Film1.avi"
    python analizza_mpeg4.py *.avi --out report.txt

Il report finale è testo semplice: incollalo nella chat.
"""
import argparse
import json
import math
import os
import subprocess
import sys

FRAMES = 300  # fotogrammi letti per file (bastano pochi secondi di video)

PROFILE_NAMES = {
    0x00: "riservato (0x00)", 0x01: "Simple@L1", 0x02: "Simple@L2", 0x03: "Simple@L3",
    0x04: "Simple@L4a", 0x05: "Simple@L5", 0x06: "Simple@L6", 0x08: "Simple@L0",
    0x09: "Simple@L0b", 0xF0: "Advanced Simple@L0", 0xF1: "Advanced Simple@L1",
    0xF2: "Advanced Simple@L2", 0xF3: "Advanced Simple@L3", 0xF4: "Advanced Simple@L4",
    0xF5: "Advanced Simple@L5", 0xF7: "Advanced Simple@L3b",
}
VOL_TYPES = {1: "Simple", 17: "Advanced Simple"}
VOP_TYPES = "IPBS"
ASPECT = {1: "1:1 (quadrati)", 2: "12:11", 3: "10:11", 4: "16:11", 5: "40:33", 15: "esteso"}


class Bits:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def read(self, n):
        v = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3] if (self.pos >> 3) < len(self.data) else 0
            v = (v << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return v


def run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def ffprobe_info(ffprobe, path):
    r = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_streams",
             "-show_format", "-of", "json", path])
    try:
        j = json.loads(r.stdout.decode("utf-8", "replace"))
    except Exception:
        return {}
    st = (j.get("streams") or [{}])[0]
    fm = j.get("format", {})
    return {
        "contenitore": fm.get("format_name"),
        "codec": st.get("codec_name"),
        "fourcc (tag)": st.get("codec_tag_string"),
        "profilo (ffprobe)": st.get("profile"),
        "level (ffprobe)": st.get("level"),
        "dimensioni": "%sx%s" % (st.get("width"), st.get("height")),
        "SAR / DAR": "%s / %s" % (st.get("sample_aspect_ratio"), st.get("display_aspect_ratio")),
        "fps (r_frame_rate)": st.get("r_frame_rate"),
        "has_b_frames": st.get("has_b_frames"),
        "pix_fmt": st.get("pix_fmt"),
    }


def extract_es(ffmpeg, path):
    r = run([ffmpeg, "-v", "error", "-i", path, "-map", "0:v:0", "-c", "copy",
             "-frames:v", str(FRAMES), "-f", "m4v", "-"])
    return r.stdout, r.stderr.decode("utf-8", "replace").strip()


def find_start_codes(data):
    i = 0
    n = len(data)
    while True:
        i = data.find(b"\x00\x00\x01", i)
        if i < 0 or i + 3 >= n:
            return
        yield i, data[i + 3]
        i += 3


def parse_vo(payload):
    b = Bits(payload)
    out = {}
    if b.read(1):
        out["VO verid"] = b.read(4)
        out["VO priority"] = b.read(3)
    vtype = b.read(4)
    out["visual_object_type"] = {1: "video"}.get(vtype, vtype)
    if vtype in (1, 2) and b.read(1):
        out["video_format"] = b.read(3)
        out["video_range"] = b.read(1)
        if b.read(1):
            out["colori (primaries/transfer/matrix)"] = "%d/%d/%d" % (b.read(8), b.read(8), b.read(8))
    return out


def parse_vol(payload):
    b = Bits(payload)
    o = {}
    o["random_accessible_vol"] = b.read(1)
    t = b.read(8)
    o["video_object_type"] = "%s (%d)" % (VOL_TYPES.get(t, "altro"), t)
    verid = 1
    if b.read(1):
        verid = b.read(4)
        o["VOL verid"] = verid
        o["VOL priority"] = b.read(3)
    else:
        o["VOL verid"] = "1 (non dichiarato)"
    ar = b.read(4)
    o["aspect_ratio_info"] = ASPECT.get(ar, ar)
    if ar == 15:
        o["par"] = "%d:%d" % (b.read(8), b.read(8))
    if b.read(1):
        o["vol_control_parameters"] = "sì"
        o["chroma_format"] = b.read(2)
        o["low_delay"] = b.read(1)
        if b.read(1):
            fh = b.read(15); b.read(1); lh = b.read(15); b.read(1)
            o["vbv bit_rate"] = "%d kb/s" % (((fh << 15) | lh) * 400 // 1000)
            fb = b.read(15); b.read(1); lb = b.read(3)
            o["vbv buffer_size"] = "%d kbit" % (((fb << 3) | lb) * 16)
            b.read(11); b.read(1); b.read(15); b.read(1)
        else:
            o["vbv_parameters"] = "no"
    else:
        o["vol_control_parameters"] = "no"
    shape = b.read(2)
    o["shape"] = {0: "rettangolare"}.get(shape, shape)
    if shape == 3 and verid != 1:
        b.read(4)
    b.read(1)
    res = b.read(16)
    o["vop_time_increment_resolution"] = res
    b.read(1)
    fixed = b.read(1)
    o["fixed_vop_rate"] = fixed
    if fixed:
        nbits = max(1, math.ceil(math.log2(res))) if res > 1 else 1
        inc = b.read(nbits)
        o["fixed_vop_time_increment"] = inc
        if inc:
            o["fps da VOL"] = "%.3f" % (res / inc)
    if shape != 2:
        if shape == 0:
            b.read(1); w = b.read(13); b.read(1); h = b.read(13); b.read(1)
            o["dimensioni VOL"] = "%dx%d" % (w, h)
        o["interlaced"] = b.read(1)
        o["obmc_disable"] = b.read(1)
        sprite = b.read(1 if verid == 1 else 2)
        o["sprite_enable (GMC)"] = sprite
        if sprite:
            o["(analisi fermata)"] = "sprite/GMC presente"
            return o
        if b.read(1):
            o["not_8_bit"] = "sì"
            return o
        qt = b.read(1)
        o["quant_type"] = "MPEG" if qt else "H.263"
        if qt:
            for name in ("intra", "non-intra"):
                if b.read(1):
                    o["matrice %s personalizzata" % name] = "sì"
                    prev = None
                    for _ in range(64):
                        v = b.read(8)
                        if v == 0:
                            break
                        prev = v
        if verid != 1:
            o["quarter_sample (QPel)"] = b.read(1)
        cxe = b.read(1)
        o["complexity_estimation_disable"] = cxe
        if not cxe:
            o["(analisi fermata)"] = "complexity estimation"
            return o
        o["resync_marker_disable"] = b.read(1)
        dp = b.read(1)
        o["data_partitioned"] = dp
        if dp:
            o["reversible_vlc"] = b.read(1)
        if verid != 1:
            np_ = b.read(1)
            o["newpred_enable"] = np_
            if np_:
                return o
            o["reduced_resolution_vop_enable"] = b.read(1)
        o["scalability"] = b.read(1)
    return o


def analyze(ffmpeg, ffprobe, path):
    rep = {"file": os.path.basename(path)}
    rep["ffprobe"] = ffprobe_info(ffprobe, path)
    data, err = extract_es(ffmpeg, path)
    rep["byte letti"] = len(data)
    if err:
        rep["errori ffmpeg"] = err[:300]
    codes = list(find_start_codes(data))
    vos = [c for c in codes if c[1] == 0xB0]
    vo = [c for c in codes if c[1] == 0xB5]
    vol = [c for c in codes if 0x20 <= c[1] <= 0x2F]
    gov = [c for c in codes if c[1] == 0xB3]
    ud = [c for c in codes if c[1] == 0xB2]
    vops = [c for c in codes if c[1] == 0xB6]
    rep["intestazioni"] = {
        "VOS (000001B0) presenti": len(vos),
        "VO (000001B5) presenti": len(vo),
        "VOL (00000120) presenti": len(vol),
        "GOV (000001B3) presenti": len(gov),
        "user data (000001B2)": len(ud),
        "VOP (fotogrammi) letti": len(vops),
    }
    if vos:
        p = data[vos[0][0] + 4]
        rep["intestazioni"]["profile_and_level (VOS)"] = "0x%02X = %s" % (p, PROFILE_NAMES.get(p, "?"))
    else:
        rep["intestazioni"]["profile_and_level (VOS)"] = "ASSENTE"
    if vo:
        rep["VO"] = parse_vo(data[vo[0][0] + 4: vo[0][0] + 40])
    if vol:
        rep["VOL"] = parse_vol(data[vol[0][0] + 4: vol[0][0] + 400])
    texts = []
    for pos, _ in ud:
        end = data.find(b"\x00\x00\x01", pos + 4)
        raw = data[pos + 4: end if end > 0 else pos + 100]
        t = raw.decode("latin-1", "replace").strip("\x00")
        if t not in texts:
            texts.append(t)
    rep["user data (testi)"] = texts or ["nessuno"]
    counts = {k: 0 for k in VOP_TYPES}
    seq = []
    for pos, _ in vops:
        if pos + 4 < len(data):
            t = VOP_TYPES[data[pos + 4] >> 6]
            counts[t] += 1
            if len(seq) < 40:
                seq.append(t)
    rep["tipi di fotogramma"] = counts
    rep["sequenza iniziale"] = "".join(seq)
    rep["primi start code"] = " ".join("%02X" % c[1] for c in codes[:12])
    return rep


def fmt(rep):
    lines = ["=" * 70, "FILE: %s" % rep["file"], "=" * 70]
    for section in ("ffprobe", "intestazioni", "VO", "VOL"):
        if section in rep:
            lines.append("[%s]" % section)
            for k, v in rep[section].items():
                lines.append("  %-34s %s" % (k, v))
    lines.append("[user data]")
    for t in rep["user data (testi)"]:
        lines.append("  " + t)
    lines.append("[fotogrammi]")
    lines.append("  conteggio:  %s" % rep["tipi di fotogramma"])
    lines.append("  sequenza:   %s" % rep["sequenza iniziale"])
    lines.append("  primi start code: %s" % rep["primi start code"])
    lines.append("  byte letti: %s" % rep["byte letti"])
    if "errori ffmpeg" in rep:
        lines.append("  errori ffmpeg: %s" % rep["errori ffmpeg"])
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Confronta le intestazioni MPEG-4 Part 2 (DivX/Xvid)")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--ffprobe", default="ffprobe")
    ap.add_argument("--out", help="salva il report anche in questo file di testo")
    a = ap.parse_args()
    out = []
    for f in a.files:
        if not os.path.isfile(f):
            out.append("File non trovato: %s" % f)
            continue
        try:
            out.append(fmt(analyze(a.ffmpeg, a.ffprobe, f)))
        except FileNotFoundError:
            sys.exit("ffmpeg/ffprobe non trovati: aggiungili al PATH o usa --ffmpeg / --ffprobe")
        except Exception as e:
            out.append("Errore su %s: %s" % (f, e))
    text = "\n\n".join(out)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("\nReport salvato in %s" % a.out)


if __name__ == "__main__":
    main()
