#!/bin/bash -p
# Privileged Bash mode suppresses BASH_ENV and imported functions at startup.
# Keep credential assignments out of Bash tracing.
set +x
set +a
unset review_token
set -euo pipefail

review_token=${BOUNDVER_RELEASE_REVIEW_TOKEN-}
unset BOUNDVER_RELEASE_REVIEW_TOKEN

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

# CDPATH can redirect a relative cd or print a path into command substitution.
unset CDPATH
script_path=${BASH_SOURCE[0]}
case "$script_path" in
    */*) script_directory=${script_path%/*} ;;
    *) script_directory=. ;;
esac
repo_root=$(cd -P -- "$script_directory/.." && pwd -P)
python_script="$repo_root/scripts/publish_release.py"
[[ -f "$python_script" && ! -L "$python_script" ]] ||
    fail "The adjacent release launcher must be a regular file."

outside_repository() {
    [[ "$1" != "$repo_root" && "$1" != "$repo_root/"* ]] ||
        fail "Refusing a Python launcher inside the repository."
}

python_path=$(type -P python3) || fail "Python 3 is required for the release launcher."
[[ "$python_path" == /* ]] || fail "Python 3 must resolve through an absolute PATH entry."
outside_repository "$python_path"

# Inspect every symlink hop. Keep the original launcher name for virtualenvs.
candidate=$python_path
for ((hop = 0; hop < 40; hop++)); do
    directory=$(cd -P -- "${candidate%/*}/" && pwd -P)
    candidate="${directory%/}/${candidate##*/}"
    outside_repository "$candidate"
    if [[ ! -L "$candidate" ]]; then break; fi
    target=$(/usr/bin/readlink "$candidate")
    case "$target" in
        /*) candidate=$target ;;
        *) candidate="$directory/$target" ;;
    esac
done
[[ -f "$candidate" && -x "$candidate" && ! -L "$candidate" ]] ||
    fail "Python 3 did not resolve to an external executable."

needs_token=false
case "${1-}" in
    check|start) needs_token=true ;;
esac
for argument in "$@"; do
    case "$argument" in
        --) break ;;
        --help|-h) needs_token=false ;;
    esac
done

# An external Python shim can start another shell. Keep inherited startup
# settings out of that process even when this Bash ignored them.
shell_environment=(-u BASH_ENV -u ENV -u SHELLOPTS -u BASHOPTS)
while IFS='=' read -r name _; do
    case "$name" in
        BASH_FUNC_*) shell_environment+=(-u "$name") ;;
    esac
done < <(/usr/bin/env)

cd -P -- "$repo_root"
if "$needs_token"; then
    if [[ -z "$review_token" ]]; then
        if ! { exec 3<>/dev/tty; } 2>/dev/null; then
            fail "A release-review token requires an interactive terminal."
        fi
        printf 'Read-only release-review token: ' >&3
        if ! IFS= read -r -s review_token <&3; then
            printf '\n' >&3
            fail "Could not read the release-review token."
        fi
        printf '\n' >&3
        exec 3>&-
    fi
    [[ -n "$review_token" && "$review_token" != *[[:space:]]* ]] ||
        fail "The release-review token cannot be empty or contain whitespace."
    export BOUNDVER_RELEASE_REVIEW_TOKEN="$review_token"
fi

exec /usr/bin/env "${shell_environment[@]}" "$python_path" -I "$python_script" "$@"
