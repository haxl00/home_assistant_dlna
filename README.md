# Film di un vecchio NAS sulla TV LG con MiniDLNA e Home Assistant

*English summary below.*

Configurazione e strumenti per vedere sulla TV i film salvati su un **vecchio NAS** usando un **Raspberry Pi con Home Assistant OS** come ponte DLNA leggero. Home Assistant accende, ricollega e spegne tutto in automatico.

Apparati usati:

| Ruolo | Apparato |
|---|---|
| NAS (solo disco, SMB 1.0) | Freecom Dual Drive (firmware proprietario, DLNA Twonky integrato) |
| Ponte DLNA e orchestratore | Raspberry Pi 5 con Home Assistant OS 2026.2+ |
| TV | LG QNED80T6A (webOS) |

## Perché

Il server DLNA del vecchio NAS:
- non riproduceva molti MP4 moderni, quelli con l'indice (`moov`) in fondo al file: registrazioni OBS, HandBrake senza "Ottimizzato per il web", Pinnacle;
- non permetteva di avanzare né di riavvolgere.

La soluzione è la seguente:
- il NAS fa **solo da disco**, montato in Home Assistant in SMB 1.0;
- **MiniDLNA**, come app locale di Home Assistant, legge i film e li pubblica alla TV senza transcodificare;
- un package di **automazioni** gestisce il resto:
  - quando il NAS viene acceso, ricollega il montaggio e avvia MiniDLNA;
  - a scansione finita scrive "Film pronti!" sulla TV e la porta sul Lettore Multimediale;
  - dopo che un film è andato in riproduzione, spegne il NAS quando la TV è spenta da 10 minuti, oppure è su un'altra app da 5 minuti (se la TV non riproduce mai nulla, il NAS resta acceso).

In più, uno script Python **corregge senza ricodifica** i DivX 5 con intestazioni non standard, che la TV LG rifiuta via DLNA.

## Contenuto

```
docs/
  Guida MiniDLNA Home Assistant.pdf   guida completa, passo per passo (in italiano)
homeassistant/
  addons/minidlna/                    app locale MiniDLNA per Home Assistant OS
    config.yaml  Dockerfile  run.sh  DOCS.md
  packages/
    film_nas.yaml                     automazioni, script e sensori (package)
tools/
  correggi_divx.py                    corregge i DivX senza ricodificarli (Windows/Linux, Python 3.8+)
  analizza_mpeg4.py                   confronta le intestazioni MPEG-4 Part 2 di più file (richiede ffmpeg)
  dlna-protocolinfo.ps1               mostra cosa dichiarano i server DLNA per un file (PowerShell)
```

## Avvio rapido

1. **Montare il NAS** in Home Assistant: Impostazioni → Sistema → Archiviazione → Aggiungi archiviazione di rete.
   - Utilizzo: **Media**.
   - Tipo: **Samba/Windows (CIFS)**, versione **Legacy (1.0)**.
   - Il nome scelto diventa la cartella `/media/<nome>`.
2. **Installare l'app MiniDLNA**:
   1. Copia `homeassistant/addons/minidlna/` nella cartella `addons` di Home Assistant (per esempio tramite l'app Samba share).
   2. Vai in Impostazioni → App → Store delle app → ⋮ → Controlla aggiornamenti, poi installa "MiniDLNA" dalle app locali.
   3. Nella configurazione imposta `media_dir: /media/<nome>`.
3. **Installare il package**:
   1. Copia `homeassistant/packages/film_nas.yaml` in `/config/packages/`.
   2. Aggiungi a `configuration.yaml`:
      ```yaml
      homeassistant:
        packages: !include_dir_named packages
      ```
   3. **Sostituisci i segnaposto** elencati in testa al file: IP, entità della TV, `device_id` del montaggio, token del NAS.
   4. Riavvia Home Assistant.
4. Sulla TV apri il Lettore Multimediale e scegli il server **"Film NAS"**.

I dettagli, gli screenshot, la risoluzione dei problemi e la cronologia delle prove sono nella [guida PDF](docs/).

> Gli indirizzi IP nei file sono **di esempio** (`192.0.2.10` = NAS, `192.0.2.20` = Raspberry Pi), presi dal blocco riservato alla documentazione. Gli altri segnaposto sono `IL_TUO_DEVICE_ID`, `xxxxxxx` e `TOKEN`.

## L'app MiniDLNA

- **Base Debian 12 (bookworm).** Le versioni più recenti di SQLite (Alpine 3.22, Debian 13) rifiutano le stringhe tra virgolette doppie usate da MiniDLNA nelle ricerche. Con quelle basi la vista "tutti i video" della TV LG resta incompleta, e nel log compaiono `SQL logic error` e `UPnPError 708`.
- **Scansione incrementale** (`scansione: incrementale`, cioè `-r`) a ogni avvio. Per vedere i film appena copiati sul NAS basta riavviare l'app, oppure lanciare lo script `script.film_aggiorna_libreria`.
- **Log:** quello di MiniDLNA viene riportato nel log dell'app.
- **Pagina di stato:** `http://<IP-del-Raspberry>:8200`.

## Correggere i DivX senza ricodifica

Alcuni DivX 5 non partono via DLNA sulla TV LG, mentre gli Xvid sì. La causa sta nelle intestazioni del flusso video:
- intestazioni VOS/VO assenti;
- tipo di oggetto nel VOL `0` (non valido);
- VOL in versione 2 con parametri VBV;
- profilo troppo basso;
- *packed bitstream*.

Il contenitore e il FourCC non c'entrano.

```
python correggi_divx.py                 # tutti gli .avi della cartella dello script (anche con doppio clic)
python correggi_divx.py "D:\Film"       # tutti gli .avi di una cartella
python correggi_divx.py "D:\Film" --solo-analisi
```

Lo script:
- riscrive le intestazioni nella stessa forma degli Xvid: VOS Advanced Simple@L5, VOL verid 1 senza VBV, firma Xvid;
- ricostruisce l'indice dell'AVI;
- scompatta il *packed bitstream* con ffmpeg (`mpeg4_unpack_bframes`);
- rimuxa con ffmpeg gli AVI senza indice.

Fotogrammi e audio restano identici, e gli originali non vengono toccati: i risultati vanno in `corretti/`. I DivX 3 (`DIV3`) non si possono correggere e vanno ricodificati, per esempio con HandBrake in H.264 + AAC, MP4 "Ottimizzato per il web".

## Requisiti

- Home Assistant OS 2026.2 o successivo (gli add-on si chiamano "App").
- Integrazioni: Ping, LG webOS TV.
- Per gli strumenti: Python 3.8+. ffmpeg serve per `analizza_mpeg4.py` e, in `correggi_divx.py`, solo per i file packed o senza indice. Windows PowerShell serve per `dlna-protocolinfo.ps1`.

## Licenza

MIT: vedi [LICENSE](LICENSE).

---

## English summary

Watch movies stored on an **old NAS** (Freecom Dual Drive, SMB 1.0 only) on an **LG webOS TV** (QNED80T6A), using a **Raspberry Pi 5 running Home Assistant OS** as a lightweight DLNA bridge.

- **`homeassistant/addons/minidlna`:** a local Home Assistant app running MiniDLNA on Debian 12. Debian 12 is used because newer SQLite builds break MiniDLNA's search queries. The app uses incremental rescans.
- **`homeassistant/packages/film_nas.yaml`:**
  - powers the workflow: when the NAS is switched on, it remounts the share, starts MiniDLNA and waits for the scan to finish;
  - notifies the TV and switches it to the media player;
  - once a film has actually played, shuts the NAS down through its web API when the TV is off or on another app (if nothing ever plays, the NAS stays on).
- **`tools/correggi_divx.py`:** fixes, without re-encoding, DivX 5 AVI files that LG TVs reject over DLNA:
  - missing VOS/VO headers;
  - invalid VOL object type and verid 2 / VBV VOL;
  - low profile;
  - packed bitstream.
- **`tools/analizza_mpeg4.py`:** dumps and compares MPEG-4 Part 2 headers.
- **`tools/dlna-protocolinfo.ps1`:** shows what each DLNA server declares (`protocolInfo`) for a given file.

The full step-by-step guide (Italian) is in `docs/`. IP addresses are documentation examples (`192.0.2.x`); replace the placeholders with your own values.
