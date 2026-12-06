#!/bin/sh
# Avvia MiniDLNA sulla cartella del NAS montata da Home Assistant in /media
set -e
# (set -e vale per la preparazione; il processo MiniDLNA è gestito sotto)

OPTS=/data/options.json
NAME=$(jq -r '.friendly_name' "$OPTS")
DIR=$(jq -r '.media_dir' "$OPTS")
SCAN=$(jq -r '.scansione // "incrementale"' "$OPTS")

log() { echo "[minidlna] $*"; }

if [ ! -d "$DIR" ] || [ -z "$(ls -A "$DIR" 2>/dev/null)" ]; then
  log "ERRORE: cartella $DIR assente o vuota. Il NAS e' acceso e montato?"
  exit 1
fi

mkdir -p /data/db /data/log

cat > /etc/minidlna.conf <<CONF
port=8200
friendly_name=${NAME}
media_dir=V,${DIR}
db_dir=/data/db
log_dir=/data/log
log_level=general,artwork,database,inotify,scanner,metadata,http,ssdp,tivo=warn
inotify=no
strict_dlna=no
enable_tivo=no
notify_interval=60
CONF

ARGS="-S -f /etc/minidlna.conf -P /tmp/minidlna.pid"
# incrementale (-r): tiene il database e aggiunge/toglie solo i file cambiati
# completa (-R): cancella il database e rilegge tutto da capo (più lenta)
if [ "$SCAN" = "completa" ]; then
  log "Scansione COMPLETA della libreria in $DIR (database ricreato)..."
  ARGS="$ARGS -R"
else
  log "Scansione incrementale della libreria in $DIR (solo file nuovi o cambiati)..."
  ARGS="$ARGS -r"
fi

set +e
# MiniDLNA scrive il suo log in /data/log/minidlna.log: lo riportiamo
# nel log dell'app, così si vede in Home Assistant
: > /data/log/minidlna.log
tail -n +1 -F /data/log/minidlna.log 2>/dev/null &
TAIL_PID=$!

log "Avvio MiniDLNA come '$NAME'"
minidlnad $ARGS &
DLNA_PID=$!

# Allo stop dell'app chiude MiniDLNA in modo pulito
trap 'log "Arresto MiniDLNA"; kill $DLNA_PID 2>/dev/null; wait $DLNA_PID; kill $TAIL_PID 2>/dev/null; exit 0' TERM INT

wait $DLNA_PID
RC=$?
kill $TAIL_PID 2>/dev/null
log "MiniDLNA terminato (codice $RC)"
exit $RC
