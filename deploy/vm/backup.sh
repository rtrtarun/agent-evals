#!/bin/bash
# Encrypted Postgres backups for deploy/vm (M2.7). Runs in the postgres image.
#   backup.sh          wait for BACKUP_HOUR (UTC) each day, then dump
#   backup.sh now      dump once and exit (the runbook's "back up now")
# Each run writes, into /backups:
#   evals-<UTC time>.dump.gpg    pg_dump --format=custom of the database
#   roles-<UTC time>.sql.gpg     the roles, without passwords (for a new server)
# both encrypted with gpg (AES256, with integrity check) under BACKUP_PASSPHRASE, plus a
# .sha256 of each. Files older than BACKUP_KEEP_DAYS are removed here; offsite keeps copies.
set -euo pipefail
umask 077   # the files are encrypted, but still readable by root only
: "${BACKUP_PASSPHRASE:?set BACKUP_PASSPHRASE}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR:-02}"
export GNUPGHOME=/tmp/gnupg
mkdir -p "$GNUPGHOME" && chmod 700 "$GNUPGHOME"

seal() {   # seal OUT: stdin -> OUT (encrypted), then OUT.sha256
	gpg --batch --yes --quiet --pinentry-mode loopback --symmetric --cipher-algo AES256 \
		--passphrase-fd 3 --output "$1.part" 3<<<"$BACKUP_PASSPHRASE"
	mv "$1.part" "$1"
	(cd /backups && sha256sum "$(basename "$1")" > "$(basename "$1").sha256")
}

dump() {
	stamp="$(date -u +%Y%m%dT%H%M%SZ)"
	pg_dump --format=custom | seal "/backups/evals-$stamp.dump.gpg"
	pg_dumpall --roles-only --no-role-passwords | seal "/backups/roles-$stamp.sql.gpg"
	find /backups -name '*.gpg*' -mtime "+$KEEP_DAYS" -delete
	echo "backup $stamp: $(du -h "/backups/evals-$stamp.dump.gpg" | cut -f1)"
}

if [ "${1:-}" = "now" ]; then
	dump
	exit 0
fi
last=""
while true; do
	if [ "$(date -u +%H)" = "$HOUR" ] && [ "$last" != "$(date -u +%F)" ]; then
		dump || echo "backup failed; will retry in 5 minutes"
		[ -n "$(find /backups -name "evals-$(date -u +%Y%m%d)T*.dump.gpg")" ] && last="$(date -u +%F)"
	fi
	sleep 300
done
