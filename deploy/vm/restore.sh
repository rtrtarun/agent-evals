#!/bin/bash
# Restore a backup made by backup.sh (M2.7). Runs in the backup container:
#   docker compose --env-file vm.env exec backup bash /scripts/restore.sh check  [STAMP]
#   docker compose --env-file vm.env exec backup bash /scripts/restore.sh restore STAMP
# STAMP is the UTC time in the file names (default for check: the newest backup).
#   check    restores into a scratch database, compares row counts with the live one,
#            and drops it. The live database is not touched.
#   restore  replaces the live database. Stop the service first (see README.md).
set -euo pipefail
: "${BACKUP_PASSPHRASE:?set BACKUP_PASSPHRASE}"
export PGOPTIONS="-c client_min_messages=warning"   # no NOTICE for roles that exist
export GNUPGHOME=/tmp/gnupg
mkdir -p "$GNUPGHOME" && chmod 700 "$GNUPGHOME"
mode="${1:?usage: restore.sh check|restore [STAMP]}"
stamp="${2:-$(ls /backups/evals-*.dump.gpg | sort | tail -1 | sed 's/.*evals-\(.*\)\.dump\.gpg/\1/')}"
dump="/backups/evals-$stamp.dump.gpg"
roles="/backups/roles-$stamp.sql.gpg"

(cd /backups && sha256sum --check --quiet "$(basename "$dump").sha256" "$(basename "$roles").sha256")
open_() { gpg --batch --quiet --pinentry-mode loopback --decrypt --passphrase-fd 3 "$1" 3<<<"$BACKUP_PASSPHRASE"; }

# Roles first: on a new server they do not exist yet. Existing ones only give notices.
open_ "$roles" | psql --quiet --dbname postgres 2>&1 | grep -v 'already exists' || true

count() {   # count DB: rows of the tables that matter, as "table n" lines
	psql --dbname "$1" --tuples-only --no-align --field-separator ' ' --command \
		"SELECT 'evaluations', count(*) FROM evaluations UNION ALL
		 SELECT 'run_results', count(*) FROM run_results UNION ALL
		 SELECT 'reviews', count(*) FROM reviews UNION ALL
		 SELECT 'audit_events', count(*) FROM audit_events UNION ALL
		 SELECT 'memberships', count(*) FROM memberships"
}

case "$mode" in
check)
	scratch=evals_restore_check
	psql --quiet --dbname postgres --command "DROP DATABASE IF EXISTS $scratch"
	psql --quiet --dbname postgres --command "CREATE DATABASE $scratch"
	open_ "$dump" | pg_restore --exit-on-error --dbname "$scratch"
	restored="$(count "$scratch")"
	live="$(count "$PGDATABASE")"
	psql --quiet --dbname postgres --command "DROP DATABASE $scratch"
	echo "restored from $stamp:"; echo "$restored"
	if [ "$restored" = "$live" ]; then
		echo "restore check passed: row counts equal the live database"
	else
		echo "restore check: counts differ from the live database (normal if it changed since $stamp):"
		echo "$live"
	fi
	;;
restore)
	psql --quiet --dbname postgres --command "DROP DATABASE IF EXISTS $PGDATABASE WITH (FORCE)"
	psql --quiet --dbname postgres --command "CREATE DATABASE $PGDATABASE"
	open_ "$dump" | pg_restore --exit-on-error --dbname "$PGDATABASE"
	echo "restored $stamp into $PGDATABASE:"; count "$PGDATABASE"
	echo "next: docker compose --env-file vm.env up -d (migrate sets the service login again)"
	;;
*)
	echo "usage: restore.sh check|restore [STAMP]" >&2
	exit 2
	;;
esac
