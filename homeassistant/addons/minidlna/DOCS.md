# MiniDLNA (app locale)

Server DLNA leggero che pubblica alla TV i film di una cartella montata in `/media`
(per esempio un NAS aggiunto come "Archiviazione di rete" con utilizzo **Media**).
Non transcodifica: legge i file e li serve così come sono.

## Opzioni

| Opzione | Significato |
|---|---|
| `friendly_name` | Nome del server visto dalla TV (predefinito: `Film NAS`) |
| `media_dir` | Cartella dei film, sempre `/media/<nome dell'archiviazione di rete>` |
| `scansione` | `incrementale` (consigliata): all'avvio aggiunge/toglie solo i file cambiati. `completa`: ricrea il database da zero |

## Note

- Avvio **manuale**: di solito lo avviano e fermano le automazioni insieme al NAS.
- Sui montaggi di rete MiniDLNA non vede da solo i file nuovi: riavvia l'app
  (scansione incrementale, veloce) per aggiornare la libreria.
- Pagina di stato: `http://<IP-del-Raspberry>:8200` (numero di video, client collegati).
- Il log di MiniDLNA è riportato nel log dell'app.
- Base Debian 12: con SQLite più recente le ricerche della TV ("tutti i video")
  falliscono con `SQL logic error` / `UPnPError 708`.
