#!/usr/bin/env bash
# Installs the alert check's GitHub App key (plan 013, decision 12); called by setup.sh:
#
#   deploy/alert-key.sh <app-id> <downloaded-key> <installed-key>
#
# The downloaded key is needed only to install or replace the key: once installed it can be
# deleted, and later runs keep the installed one. No app: an empty key file, so the check's
# unit still starts and the check only logs. Prints what it changed, if anything.
set -euo pipefail

app_id="$1"
key="$2"
installed="$3"
fail() {
  echo "setup: $*" >&2
  exit 1
}

if [ -z "$app_id" ]; then
  [ -z "$key" ] || fail "ALERT_APP_KEY is set without ALERT_APP_ID (both empty for none)."
  if [ -s "$installed" ] || [ ! -e "$installed" ]; then
    install -m 600 /dev/null "$installed"
    echo "$installed (empty: no app)"
  fi
elif [ -n "$key" ] && [ -f "$key" ]; then
  grep -q -- "-----BEGIN .*PRIVATE KEY-----" "$key" || fail "ALERT_APP_KEY isn't a PEM private key: $key"
  if ! cmp -s "$key" "$installed"; then
    install -m 600 "$key" "$installed"
    echo "$installed"
  fi
elif [ ! -s "$installed" ]; then
  fail "no key for the alert app: put the path of its downloaded .pem in ALERT_APP_KEY."
fi
