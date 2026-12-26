#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
test_dir="$root/.docker-dev-start-test-$$-$RANDOM"
mkdir "$test_dir"
rm_cmd=$(command -v rm)
rmdir_cmd=$(command -v rmdir)
mv_cmd=$(command -v mv)
cleanup() {
    "$rm_cmd" -f -- "$test_dir/project/deploy/docker-dev-start.sh" "$test_dir/project/.env" \
        "$test_dir/bin/docker" "$test_dir/bin/docker.exe" "$test_dir/bin/bash" \
        "$test_dir/bin/podman" "$test_dir/bin/podman.exe" \
        "$test_dir/bin/dirname" "$test_dir/bin/cygpath" "$test_dir/bin/sh" "$test_dir/bin/ollama" \
        "$test_dir/local app data/Programs/Podman/podman.exe" \
        "$test_dir/output" "$test_dir/calls" "$test_dir/log" "$test_dir/setup" "$test_dir/models" \
        "$test_dir/list-state"
    "$rmdir_cmd" -- "$test_dir/local app data/Programs/Podman" \
        "$test_dir/local app data/Programs" "$test_dir/local app data" \
        "$test_dir/project/deploy" "$test_dir/project" "$test_dir/bin" "$test_dir"
}
trap cleanup EXIT
mkdir -p "$test_dir/project/deploy" "$test_dir/bin" "$test_dir/local app data/Programs/Podman"
cp "$root/deploy/docker-dev-start.sh" "$test_dir/project/deploy/"
for command in bash sh dirname; do
    ln -s "$(command -v "$command")" "$test_dir/bin/$command"
done

cat > "$test_dir/bin/docker" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$PWD" "$@" > "$TEST_OUTPUT"
printf 'CALL\n%s\n' "$PWD" >> "$TEST_CALLS"
printf '%s\n' "$@" >> "$TEST_CALLS"
if [[ "${1:-}" == machine ]]; then
    while IFS= read -r line; do
        printf '%s\n' "$line" >> "$TEST_SETUP"
    done
fi
if [[ "${1:-}" == info ]]; then
    printf '%s\n' "${TEST_DOCKER_SERVER_VERSION:-28.0.0}"
    exit "${TEST_INFO_EXIT:-0}"
fi
if [[ "${1:-}" == compose && " $* " == *" config --quiet "* ]]; then
    exit "${TEST_CONFIG_EXIT:-0}"
fi
if [[ "${1:-}" == compose && " $* " == *" --exit-code-from volume-init "* ]]; then
    exit "${TEST_INIT_EXIT:-0}"
fi
if [[ "${1:-}" == compose && " $* " == *" exec -T ollama sh -c "* ]]; then
    if [[ "${TEST_RUN_MODEL:-0}" == 1 ]]; then
        REPO_RAG_OLLAMA_MODELS="${OLLAMA_MODELS:-}" sh -c "${@: -1}"
        exit $?
    fi
    exit "${TEST_MODEL_EXEC_EXIT:-0}"
fi
if [[ "${1:-}" == run ]]; then
    exit "${TEST_RUN_EXIT:-0}"
fi
if [[ "${1:-}" == compose && " $* " == *" --profile mcp build mcp "* ]]; then
    exit "${TEST_BUILD_MCP_EXIT:-0}"
fi
if [[ "${1:-}" == compose && " $* " == *" up --build -d --no-deps avalonia-desktop "* ]]; then
    exit "${TEST_DESKTOP_EXIT:-0}"
fi
if [[ "${1:-}" == compose && " $* " == *" up --build -d --wait --wait-timeout 30 mermaidx-renderer "* ]]; then
    exit "${TEST_RENDERER_EXIT:-0}"
fi
exit "${TEST_DOCKER_EXIT:-0}"
EOF
chmod +x "$test_dir/bin/docker"
cp "$test_dir/bin/docker" "$test_dir/bin/podman"
cp "$test_dir/bin/docker" "$test_dir/local app data/Programs/Podman/podman.exe"
cat > "$test_dir/bin/cygpath" <<'EOF'
#!/usr/bin/env bash
[[ "$1" == -u ]]
printf '%s\n' "$2"
EOF
chmod +x "$test_dir/bin/cygpath"
cat > "$test_dir/bin/ollama" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$TEST_MODELS"
case "$1" in
    list)
        if [[ "${TEST_LIST_FAILURE:-0}" == 1 ]]; then
            if [[ -e "$TEST_LIST_STATE" ]]; then
                echo 'Unable to list models' >&2
                exit 1
            fi
            : > "$TEST_LIST_STATE"
        fi
        printf '%s\n' 'NAME ID SIZE MODIFIED' 'phi4:latest id size date'
        ;;
    pull)
        echo "Download progress: $2"
        [[ "$2" != "${TEST_PULL_FAILURE:-}" ]]
        ;;
    *) exit 1 ;;
esac
EOF
chmod +x "$test_dir/bin/ollama"
export TEST_OUTPUT="$test_dir/output"
export TEST_CALLS="$test_dir/calls"
export TEST_SETUP="$test_dir/setup"
export TEST_MODELS="$test_dir/models"
export TEST_LIST_STATE="$test_dir/list-state"
export PATH="$test_dir/bin"
case "$OSTYPE" in
    msys*|cygwin*) export PATH="$PATH:/usr/bin" ;;
esac
unset LOCALAPPDATA

assert_model_setup() {
    calls=$(< "$TEST_CALLS")
    [[ $calls == *$'up\n-d\nollama\nCALL'* ]]
    [[ $calls == *$'exec\n-T\nollama\nsh\n-c\n'* ]]
    [[ $calls == *'installed=$(ollama list)'* ]]
    [[ $calls == *'ollama pull "$model"'* ]]
    [[ $calls == *$'up\n--build\n-d'* ]]
}

if bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
    echo 'Expected missing .env to fail.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'local .env is missing'* ]]
[[ ! -e "$TEST_OUTPUT" ]]

: > "$test_dir/project/.env"
: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh"
calls=$(< "$TEST_CALLS")
[[ $calls == *$'-f\ndeploy/docker/compose.avalonia.yaml\nup\n--build\n-d\nui-gateway\nCALL'* ]]
[[ $calls == *$'up\n--build\n-d\n--wait\n--wait-timeout\n30\nmermaidx-renderer\nCALL'* ]]
[[ $calls == *$'-f\ndeploy/docker/compose.avalonia.yaml\nup\n--build\n-d\n--no-deps\navalonia-desktop'* ]]

: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh" --streamlit-only
calls=$(< "$TEST_CALLS")
[[ $calls != *'compose.avalonia.yaml'* ]]
[[ $calls != *'avalonia-desktop'* ]]
[[ $calls == *$'up\n--build\n-d'* ]]

: > "$TEST_CALLS"
TEST_RENDERER_EXIT=48 bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1
calls=$(< "$TEST_CALLS")
[[ $calls == *$'up\n--build\n-d\nui-gateway\nCALL'* ]]
[[ $calls == *$'up\n--build\n-d\n--no-deps\navalonia-desktop'* ]]
[[ $(< "$test_dir/log") == *'Mermaid renderer unavailable'* ]]

: > "$TEST_CALLS"
if TEST_DESKTOP_EXIT=47 bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
    echo 'Expected desktop startup failure to be reported.' >&2
    exit 1
fi
calls=$(< "$TEST_CALLS")
[[ $calls == *$'up\n--build\n-d\nui-gateway\nCALL'* ]]
[[ $calls == *$'up\n--build\n-d\n--no-deps\navalonia-desktop'* ]]
[[ $(< "$test_dir/log") == *'gateway remains available'* ]]

: > "$TEST_CALLS"
(
    cd "$test_dir"
    bash "$test_dir/project/deploy/docker-dev-start.sh"
)
expected=$(printf '%s\n' "$test_dir/project" compose --env-file .env \
    -p repo-rag -f deploy/docker/compose.yaml -f deploy/docker/compose.avalonia.yaml \
    up --build -d --no-deps avalonia-desktop)
[[ $(< "$TEST_OUTPUT") == "$expected" ]]
assert_model_setup
[[ $(< "$TEST_CALLS") != *'compose.ollama-local.yaml'* ]]

: > "$TEST_CALLS"
if TEST_DOCKER_SERVER_VERSION=27.4.0 \
    bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
    echo 'Expected Docker Engine older than 28.0.0 to block app startup.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'requires Docker Engine 28.0.0 or newer'* ]]
[[ $(< "$TEST_CALLS") != *$'compose\n'* ]]

: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh" --host-ollama >"$test_dir/log" 2>&1
expected_host_ollama=$(printf '%s\n' "$test_dir/project" compose --env-file .env \
    -p repo-rag -f deploy/docker/compose.yaml \
    -f deploy/docker/compose.avalonia.yaml \
    -f deploy/docker/compose.ollama-local.yaml up --build -d --no-deps avalonia-desktop)
[[ $(< "$TEST_OUTPUT") == "$expected_host_ollama" ]]
calls=$(< "$TEST_CALLS")
[[ $calls == *$'info\n--format\n{{.ServerVersion}}'* ]]
[[ $calls == *$'compose\n--env-file\n.env\n-p\nrepo-rag\n-f\ndeploy/docker/compose.yaml\n-f\ndeploy/docker/compose.avalonia.yaml\n-f\ndeploy/docker/compose.ollama-local.yaml\nconfig\n--quiet'* ]]
[[ $calls == *$'-f\ndeploy/docker/compose.ollama-local.yaml\nup\n-d\nollama'* ]]
[[ $calls == *$'-f\ndeploy/docker/compose.ollama-local.yaml\nup\n--build\n-d'* ]]
[[ $(< "$test_dir/log") == *'Ollama will be published on 127.0.0.1:11434 only.'* ]]
assert_model_setup

: > "$TEST_CALLS"
if TEST_DOCKER_SERVER_VERSION=27.4.0 \
    bash "$test_dir/project/deploy/docker-dev-start.sh" --host-ollama >"$test_dir/log" 2>&1; then
    echo 'Expected Docker Engine older than 28.0.0 to block host publishing.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'requires Docker Engine 28.0.0 or newer'* ]]
[[ $(< "$TEST_CALLS") != *$'compose\n'* ]]

: > "$TEST_CALLS"
if TEST_CONFIG_EXIT=46 \
    bash "$test_dir/project/deploy/docker-dev-start.sh" --host-ollama >"$test_dir/log" 2>&1; then
    echo 'Expected invalid host-publishing Compose config to stop startup.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'configuration is invalid; startup stopped'* ]]
[[ $(< "$TEST_CALLS") != *$'up\n'* ]]

: > "$TEST_CALLS"
: > "$TEST_MODELS"
TEST_RUN_MODEL=1 OLLAMA_MODEL=phi4 OLLAMA_MODELS=qwen2.5-coder,llama3.2:3b \
    bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1
expected_models=$(printf '%s\n' 'list' 'list' 'list' \
    'pull qwen2.5-coder' 'list' 'pull llama3.2:3b')
[[ $(< "$TEST_MODELS") == "$expected_models" ]]
[[ $(< "$test_dir/log") == *'Download progress: qwen2.5-coder'* ]]
[[ $(< "$test_dir/log") == *'Download progress: llama3.2:3b'* ]]

for default_model in 'mimo-v2.6:9b-q4_K_M' 'phi4:latest'; do
    : > "$TEST_MODELS"
    TEST_RUN_MODEL=1 OLLAMA_MODEL="$default_model" OLLAMA_MODELS= \
        bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1
    if [[ "$default_model" == mimo-v2.6:9b-q4_K_M ]]; then
        [[ $(< "$TEST_MODELS") == $'list\nlist\npull mimo-v2.6:9b-q4_K_M' ]]
    else
        [[ $(< "$TEST_MODELS") == $'list\nlist' ]]
    fi
done

: > "$TEST_MODELS"
(
    unset OLLAMA_MODEL
    TEST_RUN_MODEL=1 OLLAMA_MODELS= \
        bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1
)
[[ $(< "$TEST_MODELS") == $'list\nlist\npull mimo-v2.6:9b-q4_K_M' ]]

: > "$TEST_MODELS"
TEST_RUN_MODEL=1 OLLAMA_MODEL=NAME OLLAMA_MODELS= \
    bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1
[[ $(< "$TEST_MODELS") == *'pull NAME'* ]]

: > "$TEST_CALLS"
: > "$TEST_MODELS"
if TEST_RUN_MODEL=1 TEST_PULL_FAILURE=qwen2.5-coder OLLAMA_MODEL=phi4 \
    OLLAMA_MODELS=qwen2.5-coder,llama3.2:3b \
    bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
    echo 'Expected model pull failure to stop startup.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'Download progress: qwen2.5-coder'* ]]
[[ $(< "$test_dir/log") != *'Ollama model ready: qwen2.5-coder'* ]]
[[ $(< "$TEST_MODELS") != *'llama3.2:3b'* ]]
[[ $(< "$TEST_CALLS") != *$'up\n--build\n-d'* ]]

for invalid_model in '--help' 'bad model' 'phi4,other'; do
    : > "$TEST_CALLS"
    if TEST_RUN_MODEL=1 OLLAMA_MODEL="$invalid_model" \
        bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
        echo "Expected invalid default model to fail: $invalid_model" >&2
        exit 1
    fi
    [[ $(< "$test_dir/log") == *'Invalid Ollama model name:'* ]]
    [[ $(< "$TEST_CALLS") != *$'up\n--build\n-d'* ]]
done

: > "$TEST_CALLS"
: > "$TEST_MODELS"
if TEST_RUN_MODEL=1 TEST_LIST_FAILURE=1 OLLAMA_MODEL=phi4 \
    bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
    echo 'Expected model listing failure to stop startup.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'Failed to list Ollama models'* ]]
[[ $(< "$TEST_MODELS") != *'pull '* ]]
[[ $(< "$TEST_CALLS") != *$'up\n--build\n-d'* ]]

for invalid_models in ',qwen2.5-coder' 'qwen2.5-coder,' 'qwen2.5-coder,phi4 with spaces' '--help'; do
    : > "$TEST_CALLS"
    if TEST_RUN_MODEL=1 OLLAMA_MODEL=phi4 OLLAMA_MODELS="$invalid_models" \
        bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
        echo "Expected invalid model list to fail: $invalid_models" >&2
        exit 1
    fi
    [[ $(< "$test_dir/log") == *'Invalid Ollama model name:'* ]]
    [[ $(< "$TEST_CALLS") != *$'up\n--build\n-d'* ]]
done

"$mv_cmd" "$test_dir/bin/docker" "$test_dir/bin/docker.exe"
: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh"
[[ $(< "$TEST_OUTPUT") == "$expected" ]]
assert_model_setup

: > "$TEST_CALLS"
if TEST_DOCKER_EXIT=42 bash "$test_dir/project/deploy/docker-dev-start.sh"; then
    echo 'Expected Docker failure to be propagated.' >&2
    exit 1
else
    status=$?
    [[ $status -eq 42 ]]
fi

: > "$TEST_CALLS"
if TEST_INIT_EXIT=43 bash "$test_dir/project/deploy/docker-dev-start.sh"; then
    echo 'Expected initializer failure to be propagated before model startup.' >&2
    exit 1
else
    [[ $? -eq 43 ]]
fi
[[ $(< "$TEST_CALLS") != *$'up\n-d\nollama'* ]]

: > "$TEST_CALLS"
if TEST_MODEL_EXEC_EXIT=44 bash "$test_dir/project/deploy/docker-dev-start.sh"; then
    echo 'Expected model check failure to be propagated.' >&2
    exit 1
else
    [[ $? -eq 44 ]]
fi
failed_calls=$(< "$TEST_CALLS")
[[ $failed_calls == *$'exec\n-T\nollama\nsh\n-c\n'* ]]
[[ $failed_calls != *$'up\n--build\n-d'* ]]

: > "$TEST_CALLS"
if bash "$test_dir/project/deploy/docker-dev-start.sh" --hybrid >"$test_dir/log" 2>&1; then
    echo 'Expected hybrid mode without repository configuration to fail.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'requires a non-empty REPOSITORY_PATH'* ]]
[[ ! -s "$TEST_CALLS" ]]

printf '%s\n' 'REPOSITORY_PATH=C:\repos\local' > "$test_dir/project/.env"
if bash "$test_dir/project/deploy/docker-dev-start.sh" --hybrid >"$test_dir/log" 2>&1; then
    echo 'Expected hybrid mode without a managed URL to fail.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'requires REPOSITORY_URL or REPOSITORY_URLS'* ]]
[[ ! -s "$TEST_CALLS" ]]

printf '%s\n' \
    'REPOSITORY_PATH=C:\repos\local' \
    'REPOSITORY_URL=https://github.com/example/project.git' \
    > "$test_dir/project/.env"
bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --hybrid --streamlit-only
expected_hybrid=$(printf '%s\n' "$test_dir/project" compose --env-file .env \
    -p repo-rag -f deploy/docker/compose.yaml -f deploy/docker/compose.git.yaml \
    -f deploy/docker/compose.hybrid.yaml -f deploy/podman/compose.podman-volumes.yaml \
    up --build -d --wait --wait-timeout 30 mermaidx-renderer)
[[ $(< "$TEST_OUTPUT") == "$expected_hybrid" ]]
assert_model_setup

: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh" --git --gpu
expected_gpu=$(printf '%s\n' "$test_dir/project" compose --env-file .env \
    -p repo-rag -f deploy/docker/compose.yaml -f deploy/docker/compose.git.yaml \
    -f deploy/docker/compose.avalonia.yaml -f deploy/docker/compose.gpu.yaml \
    up --build -d --no-deps avalonia-desktop)
[[ $(< "$TEST_OUTPUT") == "$expected_gpu" ]]
assert_model_setup

"$rm_cmd" -f -- "$test_dir/bin/docker.exe"
if bash "$test_dir/project/deploy/docker-dev-start.sh" >"$test_dir/log" 2>&1; then
    echo 'Expected missing Docker to fail.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'docker was not found'* ]]

: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh" --podman
expected_podman=$(printf '%s\n' "$test_dir/project" compose --env-file .env \
    -p repo-rag -f deploy/docker/compose.yaml \
    -f deploy/podman/compose.podman-volumes.yaml -f deploy/docker/compose.avalonia.yaml \
    up --build -d --no-deps avalonia-desktop)
[[ $(< "$TEST_OUTPUT") == "$expected_podman" ]]
assert_model_setup

"$mv_cmd" "$test_dir/bin/podman" "$test_dir/bin/podman.exe"
: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --gpu --git
expected_podman_gpu=$(printf '%s\n' "$test_dir/project" compose --env-file .env \
    -p repo-rag -f deploy/docker/compose.yaml -f deploy/docker/compose.git.yaml \
    -f deploy/podman/compose.podman-volumes.yaml \
    -f deploy/docker/compose.avalonia.yaml -f deploy/podman/compose.podman-gpu.yaml \
    up --build -d --no-deps avalonia-desktop)
[[ $(< "$TEST_OUTPUT") == "$expected_podman_gpu" ]]
assert_model_setup

: > "$TEST_CALLS"
bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --git --gpu --build-mcp
calls=$(< "$TEST_CALLS")
[[ $calls == *$'--profile\nmcp\nbuild\nmcp\nCALL'* ]]
[[ $calls == *$'-f\ndeploy/docker/compose.git.yaml\n-f\ndeploy/podman/compose.podman-volumes.yaml\n-f\ndeploy/docker/compose.avalonia.yaml\n-f\ndeploy/podman/compose.podman-gpu.yaml\n--profile\nmcp\nbuild\nmcp'* ]]
[[ $calls != *$'run\n'* ]]
assert_model_setup

: > "$TEST_CALLS"
if TEST_BUILD_MCP_EXIT=45 bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --build-mcp; then
    echo 'Expected MCP image build failure to stop startup.' >&2
    exit 1
else
    [[ $? -eq 45 ]]
fi
[[ $(< "$TEST_CALLS") != *$'up\n-d\nollama'* ]]

"$rm_cmd" -f -- "$test_dir/project/.env"
bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --setup-gpu
expected_probe=$(printf '%s\n' "$test_dir/project" run --rm --network none \
    --read-only --cap-drop ALL --security-opt no-new-privileges \
    --device nvidia.com/gpu=all --entrypoint nvidia-smi docker.io/ollama/ollama:0.40.25)
[[ $(< "$TEST_OUTPUT") == "$expected_probe" ]]
[[ -s "$TEST_SETUP" ]]

if TEST_DOCKER_EXIT=42 bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --setup-gpu >"$test_dir/log" 2>&1; then
    echo 'Expected machine setup failure to be propagated.' >&2
    exit 1
else
    [[ $? -eq 42 ]]
fi
[[ $(< "$test_dir/log") != *'GPU access verified'* ]]
if TEST_RUN_EXIT=43 bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --setup-gpu >"$test_dir/log" 2>&1; then
    echo 'Expected container GPU verification failure to be propagated.' >&2
    exit 1
else
    [[ $? -eq 43 ]]
fi
[[ $(< "$test_dir/log") != *'GPU access verified'* ]]

"$rm_cmd" -f -- "$TEST_OUTPUT"
for options in '--unknown' '--setup-gpu' '--podman --setup-gpu --gpu' '--podman --setup-gpu --git' '--podman --setup-gpu --build-mcp' '--podman --setup-gpu --host-ollama' '--podman --setup-gpu --streamlit-only'; do
    if bash "$test_dir/project/deploy/docker-dev-start.sh" $options >"$test_dir/log" 2>&1; then
        echo "Expected invalid options to fail: $options" >&2
        exit 1
    fi
    [[ ! -e "$TEST_OUTPUT" ]]
done

"$rm_cmd" -f -- "$test_dir/bin/podman.exe"
: > "$test_dir/project/.env"
LOCALAPPDATA="$test_dir/local app data" bash "$test_dir/project/deploy/docker-dev-start.sh" --podman --git --gpu
[[ $(< "$TEST_OUTPUT") == "$expected_podman_gpu" ]]

"$rm_cmd" -f -- "$test_dir/local app data/Programs/Podman/podman.exe"
if LOCALAPPDATA="$test_dir/local app data" bash "$test_dir/project/deploy/docker-dev-start.sh" --podman >"$test_dir/log" 2>&1; then
    echo 'Expected missing per-user Podman to fail.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'Podman was not found'* ]]

if bash "$test_dir/project/deploy/docker-dev-start.sh" --podman >"$test_dir/log" 2>&1; then
    echo 'Expected missing Podman to fail without falling back to Docker.' >&2
    exit 1
fi
[[ $(< "$test_dir/log") == *'podman was not found'* ]]
bash "$test_dir/project/deploy/docker-dev-start.sh" --help >"$test_dir/log"
[[ $(< "$test_dir/log") == *'Usage:'* ]]
[[ $(< "$test_dir/log") == *'--build-mcp'* ]]
[[ $(< "$test_dir/log") == *'--host-ollama'* ]]
[[ $(< "$test_dir/log") == *'--streamlit-only'* ]]
echo 'Docker startup script tests passed.'
