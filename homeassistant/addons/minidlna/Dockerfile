FROM debian:bookworm-slim

# Debian 12 (bookworm): SQLite 3.40 accetta ancora le stringhe tra virgolette
# doppie che MiniDLNA usa nelle ricerche (vista "tutti i video" della TV LG).
# Le versioni più recenti di SQLite (Alpine 3.22, Debian 13) le rifiutano
# e la ricerca fallisce con "SQL logic error" / UPnPError 708.
RUN apt-get update \
 && apt-get install -y --no-install-recommends minidlna jq \
 && rm -rf /var/lib/apt/lists/*

COPY run.sh /
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
