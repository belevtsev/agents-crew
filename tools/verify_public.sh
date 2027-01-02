#!/bin/sh
# Exercise the exact public bootstrap in disposable homes. No account is needed.
set -eu
umask 077
[ "$#" = 6 ] || { echo "A candidate and a pinned predecessor are required." >&2; exit 2; }
local_assets=
if [ "$1" = --local ]; then
    local_assets=${2:?expected candidate directory}
    version=${3:?expected candidate version}
    real_python=$(command -v python3)
else
    version=${1:?expected version}
    expected_script=${2:?expected installer sha256}
    expected_archive=${3:?expected bundle sha256}
fi
previous=${4:?expected previous version}
base=https://github.com/belevtsev/agent-crew/releases
# Validate both stable tags and their order before constructing download URLs.
awk -v a="$version" -v b="$previous" 'BEGIN {
    if (a !~ /^v[0-9]+[.][0-9]+[.][0-9]+$/ || b !~ /^v[0-9]+[.][0-9]+[.][0-9]+$/) exit 1
    split(substr(a, 2), current, "[.]")
    split(substr(b, 2), prior, "[.]")
    for (i = 1; i <= 3; i++) {
        if (current[i] + 0 > prior[i] + 0) exit 0
        if (current[i] + 0 < prior[i] + 0) exit 1
    }
    exit 1
}'
# The installer records physical paths. Use the same spelling for the
# injected commit failure even when TMPDIR points through /tmp on macOS.
temp_root=$(CDPATH='' cd -P "${TMPDIR:-/tmp}" && pwd -P)
root=$(mktemp -d "${temp_root%/}/verify-agent-crew.XXXXXXXX")
trap 'rm -rf "$root"' EXIT
unset GH_TOKEN GITHUB_TOKEN GITHUB_PAT GEMINI_CLI_HOME
mkdir "$root/bin"

new_profile() {
    HOME="$root/$1"
    XDG_STATE_HOME="$HOME/.local/state"
    CODEX_HOME="$HOME/codex-profile"
    CLAUDE_CONFIG_DIR="$HOME/claude-profile"
    export HOME XDG_STATE_HOME CODEX_HOME CLAUDE_CONFIG_DIR
    mkdir "$HOME"
    heads="$XDG_STATE_HOME/agent-crew/heads.tsv"
}

digest() {
    if command -v sha256sum >/dev/null; then
        sha256sum "$1" > "$root/hash"
    else
        shasum -a 256 "$1" > "$root/hash"
    fi
    cut -d ' ' -f 1 "$root/hash"
}

fetch() {
    curl -q -fsSL --retry 4 --retry-all-errors --proto '=https' --proto-redir '=https' \
        --connect-timeout 15 --max-time 120 "$1" -o "$2"
}

check_layout() {
    codex_skills="$HOME/.agents/skills"
    claude_skills="$CLAUDE_CONFIG_DIR/skills"
    test -s "$codex_skills/agent-crew/references/archify.md"
    cmp "$codex_skills/agent-crew/references/archify.md" "$claude_skills/agent-crew/references/archify.md"
    for skill_root in "$codex_skills" "$claude_skills"; do
        entry="$skill_root/agent-crew/SKILL.md"
        test -s "$entry"
        entries=$(find "$skill_root" -name SKILL.md -print)
        test "$entries" = "$entry"
        # Retirement may leave empty directories in these disposable profiles.
        leftovers=$(find "$skill_root" ! -type d ! -path "$skill_root/agent-crew/*" -print)
        test -z "$leftovers"
        test ! -e "$skill_root/agent-crew/archify"
        for guide in direct-git isolated-git skill-routing skill-routes batch clarify audit test-first; do
            test -s "$skill_root/agent-crew/references/$guide.md"
        done
        for script in find-guidelines.mjs route-skills.mjs candidate.sh push-scope.sh; do
            test -s "$skill_root/agent-crew/scripts/$script"
        done
    done
    test -s "$codex_skills/agent-crew/agents/openai.yaml"
    test ! -e "$claude_skills/agent-crew/agents/openai.yaml"
    set -- "$CODEX_HOME"/agents/*.toml
    [ "$#" = 14 ]
    set -- "$CLAUDE_CONFIG_DIR"/agents/*.md
    [ "$#" = 14 ]
    for role in architect coder coder_pro debugger reviewer risk_reviewer lookup context_explorer verifier jira jira_writer github docs_writer diagram_writer; do
        test -f "$CODEX_HOME/agents/$role.toml"
        claude_role=$(printf '%s' "$role" | tr '_' '-')
        test -f "$CLAUDE_CONFIG_DIR/agents/$claude_role.md"
    done
}

snapshot_inventory() {
    find "$HOME/.agents/skills" "$CLAUDE_CONFIG_DIR/skills" \
        "$CODEX_HOME/agents" "$CLAUDE_CONFIG_DIR/agents" ! -type d -print > "$root/paths"
    LC_ALL=C sort "$root/paths" > "$1"
}

save_predecessor() {
    cp "$heads" "$root/previous-heads"
    snapshot_inventory "$root/previous-inventory"
}

check_predecessor() {
    cmp "$root/previous-heads" "$heads"
    snapshot_inventory "$root/restored-inventory"
    cmp "$root/previous-inventory" "$root/restored-inventory"
    sh "$root/previous.sh" --target both --check --bundle "$root/previous.tar.gz"
}

check_classic() {
    test ! -e "$CODEX_HOME/config.toml"
    test ! -e "$CLAUDE_CONFIG_DIR/settings.json"
    test ! -e "$CLAUDE_CONFIG_DIR/rules/agent-crew.md"
}

check_balanced() {
    awk '
        /^[[:space:]]*\[/ {exit}
        /^model[[:space:]]*=[[:space:]]*"gpt-6\.1-terra"[[:space:]]*$/ {model++}
        /^model_reasoning_effort[[:space:]]*=[[:space:]]*"high"[[:space:]]*$/ {effort++}
        END {exit !(model == 1 && effort == 1)}
    ' "$CODEX_HOME/config.toml"
    jq -e '.model == "claude-sonnet-5-6" and
        .modelSettings["claude-sonnet-5-6"].effortLevel == "high"' "$CLAUDE_CONFIG_DIR/settings.json" >/dev/null
    test -s "$CLAUDE_CONFIG_DIR/rules/agent-crew.md"
}

check_all_clients() {
    sh -c "$installer" install.sh --target all --balanced --bundle "$root/agent-crew.tar.gz"
    sh -c "$installer" install.sh --target all --balanced --check --bundle "$root/agent-crew.tar.gz"
    check_layout
    check_balanced
    for profile in .gemini .cursor .gemini/config; do
        test -s "$HOME/$profile/skills/agent-crew/SKILL.md"
        set -- "$HOME/$profile"/agents/*.md
        [ "$#" = 14 ]
    done
    jq -e '.model.name | startswith("gemini-")' "$HOME/.gemini/settings.json" >/dev/null
    # Another client can read these copies, so they hold the same role names.
    for file in assignments.md roles.tsv; do
        for copy in "$codex_skills" "$claude_skills"; do
            cmp "$HOME/.gemini/skills/agent-crew/references/$file" "$copy/agent-crew/references/$file"
        done
    done
    sh "$root/latest.sh" --target all --rollback
    leftovers=$(find "$HOME" -path "$XDG_STATE_HOME" -prune -o ! -type d -print)
    test -z "$leftovers"
}

# Test client detection and ensure installation in disposable profiles uses no client or Python.
AGENTS_PUBLIC_FORBIDDEN_EXEC="$root/unexpected-execution"
export AGENTS_PUBLIC_FORBIDDEN_EXEC
for binary in codex claude gemini cursor agy python python3 python3.11 python3.12 python3.13 python3.14 python3.15; do
    cat > "$root/bin/$binary" <<'STUB'
#!/bin/sh
printf '%s\n' "$0" >> "$AGENTS_PUBLIC_FORBIDDEN_EXEC"
exit 91
STUB
    chmod 700 "$root/bin/$binary"
done
PATH="$root/bin:$PATH"
export PATH

candidate() {
    if [ -n "$local_assets" ]; then
        sh -c "$installer" install.sh --bundle "$root/agent-crew.tar.gz" "$@"
    else
        sh -c "$installer" install.sh "$@"
    fi
}

new_profile classic
if [ -n "$local_assets" ]; then
    cp "$local_assets/install.sh" "$root/latest.sh"
    cp "$local_assets/agent-crew.tar.gz" "$root/agent-crew.tar.gz"
else
    fetch "$base/latest/download/install.sh" "$root/latest.sh"
    fetch "$base/download/$version/install.sh" "$root/version.sh"
    fetch "$base/download/$version/agent-crew.tar.gz" "$root/agent-crew.tar.gz"
    cmp "$root/latest.sh" "$root/version.sh"
    [ "$(digest "$root/latest.sh")" = "$expected_script" ]
    [ "$(digest "$root/agent-crew.tar.gz")" = "$expected_archive" ]
fi
fetch "$base/download/$previous/install.sh" "$root/previous.sh"
fetch "$base/download/$previous/agent-crew.tar.gz" "$root/previous.tar.gz"
[ "$(digest "$root/previous.sh")" = "${5:?expected previous installer sha256}" ]
[ "$(digest "$root/previous.tar.gz")" = "${6:?expected previous bundle sha256}" ]
installer=$(cat "$root/latest.sh")
[ "$(sh -c "$installer" install.sh --version)" = "$version" ]
candidate --target both
check_layout
check_classic
cp "$heads" "$root/classic-heads"
candidate
cmp "$root/classic-heads" "$heads"
check_classic
sh -c "$installer" install.sh --target both --check --bundle "$root/agent-crew.tar.gz"
sh -c "$installer" install.sh --list-roles --bundle "$root/agent-crew.tar.gz" > "$root/roles"

new_profile balanced
candidate --target both --balanced
check_layout
check_balanced
cp "$heads" "$root/balanced-heads"
candidate --target both --balanced
cmp "$root/balanced-heads" "$heads"
check_balanced
sh -c "$installer" install.sh --target both --check --balanced --bundle "$root/agent-crew.tar.gz"

new_profile upgrade
[ "$(sh "$root/previous.sh" --version)" = "$previous" ]
sh "$root/previous.sh" --target both --bundle "$root/previous.tar.gz"
check_classic
save_predecessor
candidate --target both --balanced
check_layout
check_balanced
sh -c "$installer" install.sh --target both --check --balanced --bundle "$root/agent-crew.tar.gz"
sh "$root/latest.sh" --target both --rollback
check_predecessor
check_classic

new_profile all
check_all_clients
test ! -e "$AGENTS_PUBLIC_FORBIDDEN_EXEC"

# Rehearse recovery and custom settings only before inference. The separate
# public download check above must never invoke a client or Python.
check_restored() {
    check_predecessor
    cmp "$root/original.toml" "$CODEX_HOME/config.toml"
    cmp "$root/original.json" "$CLAUDE_CONFIG_DIR/settings.json"
    test ! -e "$CLAUDE_CONFIG_DIR/rules/agent-crew.md"
}

if [ -n "$local_assets" ]; then
    new_profile custom
    sh "$root/previous.sh" --target both --bundle "$root/previous.tar.gz"
    save_predecessor
    printf '%s\n' 'model = "custom"' 'approval_policy = "on-request"' > "$root/original.toml"
    printf '%s\n' '{"model":"custom","env":{"CUSTOM":"preserved"}}' > "$root/original.json"
    cp "$root/original.toml" "$CODEX_HOME/config.toml"
    cp "$root/original.json" "$CLAUDE_CONFIG_DIR/settings.json"

    candidate --target both
    check_layout
    cmp "$root/original.toml" "$CODEX_HOME/config.toml"
    cmp "$root/original.json" "$CLAUDE_CONFIG_DIR/settings.json"
    sh "$root/latest.sh" --target both --rollback
    check_restored

    # Simulate a missing Python prerequisite without changing the host PATH.
    for binary in "$root"/bin/python*; do
        printf '#!/bin/sh\nexit 127\n' > "$binary"
    done
    if candidate --target both --balanced > "$root/missing" 2>&1; then exit 1; fi
    grep -F 'requires Python 3.11+' "$root/missing" >/dev/null
    check_restored
    rm "$root/bin/python3"
    ln -s "$real_python" "$root/bin/python3"

    # Fail the final heads update once. Both profiles must roll back before retry.
    REAL_MOVE=$(command -v mv)
    FAIL_HEADS=$heads
    MOVE_MARKER="$root/failed-heads"
    export REAL_MOVE FAIL_HEADS MOVE_MARKER
    cat > "$root/bin/mv" <<'STUB'
#!/bin/sh
set -eu
for dest do :; done
if [ "$dest" = "$FAIL_HEADS" ] && [ ! -e "$MOVE_MARKER" ]; then
    : > "$MOVE_MARKER"
    exit 42
fi
exec "$REAL_MOVE" "$@"
STUB
    chmod 700 "$root/bin/mv"
    if candidate --target both --balanced > "$root/failure" 2>&1; then exit 1; fi
    test -f "$MOVE_MARKER"
    check_restored
    candidate --target both --balanced
    check_layout
    check_balanced
    grep -F 'approval_policy = "on-request"' "$CODEX_HOME/config.toml" >/dev/null
    jq -e '.env.CUSTOM == "preserved"' "$CLAUDE_CONFIG_DIR/settings.json" >/dev/null
    cp "$heads" "$root/retry-heads"
    candidate --target both --balanced
    cmp "$root/retry-heads" "$heads"
    sh "$root/latest.sh" --target both --rollback
    check_restored
fi

test ! -e "$AGENTS_PUBLIC_FORBIDDEN_EXEC"
printf 'Verified upgrade from %s to %s\n' "$previous" "$version"
printf 'Verified rollback to %s\n' "$previous"
printf 'Verified classic and balanced installs and repeat installs of %s on %s\n' "$version" "$(uname -s)"
