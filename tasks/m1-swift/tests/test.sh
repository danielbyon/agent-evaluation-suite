#!/bin/sh
set -eu
export LC_ALL=C
[ "$#" -eq 3 ] || exit 64
nonce=$1
case "$nonce" in *[!0-9a-f]*) exit 64 ;; esac
[ "${#nonce}" -eq 32 ] || exit 64
emit() {
    /usr/bin/printf 'AES-M1 %s %s\n' "$nonce" "$1"
    exit 0
}
[ "$(/usr/bin/uname -s)" = Darwin ] || emit identity_invalid
[ "$(/usr/bin/uname -m)" = arm64 ] || emit identity_invalid
[ "$(/usr/bin/id -u)" -gt 0 ] || emit identity_invalid
marker=/tmp/aes-m1-fresh-state
[ ! -e "$marker" ] && [ ! -L "$marker" ] || emit freshness_failed
umask 077
work=$(/usr/bin/mktemp -d /tmp/aes-m1-swift.XXXXXXXX) || emit setup_missing
/usr/bin/printf '%s' "$3" > "$work/Fixture.swift" || emit setup_missing
/usr/bin/xcode-select -p > /dev/null 2>&1 || emit setup_missing
/usr/bin/xcrun --sdk macosx --find swiftc > /dev/null 2>&1 || emit setup_missing
if /usr/bin/xcrun --sdk macosx swiftc "$work/Fixture.swift" -o "$work/control" \
        > "$work/compiler.log" 2>&1; then
    [ "$2" = success ] || emit fixture_failed
    result=$("$work/control") || emit fixture_failed
    [ "$result" = AES-M1-build-ok ] || emit fixture_failed
    outcome=compiled
else
    [ "$2" = type_error ] || emit fixture_failed
    /usr/bin/grep -Fq "cannot convert value of type 'String' to specified type 'Int'" \
        "$work/compiler.log" || emit fixture_failed
    outcome=compiler_rejected
fi
( set -C; : > "$marker" ) || emit freshness_failed
emit "$outcome"
