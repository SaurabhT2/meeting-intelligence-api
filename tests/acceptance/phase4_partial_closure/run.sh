#!/bin/bash
# usage: run.sh <db> <migrations_dir> [stop_before_prefix]
DB=$1; DIR=$2; STOP=$3
su postgres -c "dropdb --if-exists $DB; createdb $DB"
su postgres -c "psql -q -v ON_ERROR_STOP=1 -d $DB -f $(cd "$(dirname "$0")" && pwd)/shim.sql" >/dev/null || { echo SHIM FAILED; exit 1; }
for f in $(ls $DIR/*.sql | sort); do
  b=$(basename $f)
  if [ -n "$STOP" ] && [[ "$b" > "$STOP" || "$b" == "$STOP"* ]]; then break; fi
  out=$(su postgres -c "psql -q -v ON_ERROR_STOP=1 -d $DB -f $f" 2>&1 >/dev/null | grep -E "ERROR|FATAL" | head -2)
  if [ -n "$out" ]; then echo "FAIL $b :: $out"; else echo "ok   $b"; fi
done
