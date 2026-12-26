#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"

engine=docker
git_mode=false
hybrid_mode=false
gpu_mode=false
setup_gpu=false
build_mcp=false
publish_ollama=false
streamlit_only=false
for option in "$@"; do
    case "$option" in
        --podman) engine=podman ;;
        --git) git_mode=true ;;
        --hybrid) git_mode=true; hybrid_mode=true ;;
        --gpu) gpu_mode=true ;;
        --setup-gpu) setup_gpu=true ;;
        --build-mcp) build_mcp=true ;;
        --host-ollama) publish_ollama=true ;;
        --streamlit-only) streamlit_only=true ;;
        --help)
            echo 'Usage: docker-dev-start.sh [--podman] [--git|--hybrid] [--gpu] [--build-mcp] [--host-ollama] [--streamlit-only]'
            echo '       docker-dev-start.sh --podman --setup-gpu'
            exit 0
            ;;
        *)
            echo "Unknown option: $option. Use --help for usage." >&2
            exit 1
            ;;
    esac
done

if $setup_gpu && { [[ "$engine" != podman ]] || $git_mode || $gpu_mode || $build_mcp || $publish_ollama || $streamlit_only; }; then
    echo '--setup-gpu requires --podman and cannot be combined with startup options; setup does not start the app.' >&2
    exit 1
fi

if command -v "$engine" >/dev/null 2>&1; then
    container_cmd=$engine
elif command -v "$engine.exe" >/dev/null 2>&1; then
    container_cmd=$engine.exe
elif [[ "$engine" == podman && -n "${LOCALAPPDATA:-}" ]] && command -v cygpath >/dev/null 2>&1; then
    podman_dir="$(cygpath -u "$LOCALAPPDATA")/Programs/Podman"
    if [[ ! -x "$podman_dir/podman.exe" ]]; then
        echo 'Podman was not found. Install Podman or add it to PATH.' >&2
        exit 1
    fi
    export PATH="$podman_dir:$PATH"
    container_cmd="$podman_dir/podman.exe"
else
    echo "$engine was not found. Install it or add it to PATH." >&2
    exit 1
fi

if $setup_gpu; then
    "$container_cmd" machine ssh 'sudo -n bash -s' <<'GPU_SETUP'
set -euo pipefail
if [[ ! -e /dev/dxg || ! -x /usr/lib/wsl/lib/nvidia-smi ]]; then
    echo 'This setup requires a Podman WSL2 machine with a working NVIDIA Windows driver.' >&2
    exit 1
fi
/usr/lib/wsl/lib/nvidia-smi
if ! command -v nvidia-ctk >/dev/null 2>&1; then
    if ! command -v dnf >/dev/null 2>&1; then
        echo 'Automatic toolkit installation requires a Fedora-based Podman machine with dnf.' >&2
        exit 1
    fi
    curl --fail --silent --show-error --location \
        https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
        --output /etc/yum.repos.d/nvidia-container-toolkit.repo
    dnf --setopt=nvidia-container-toolkit.gpgcheck=1 install -y \
        nvidia-container-toolkit-1.20.2-1 \
        nvidia-container-toolkit-base-1.20.2-1 \
        libnvidia-container-tools-1.20.2-1 \
        libnvidia-container1-1.20.2-1
fi
nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
nvidia-ctk cdi list
GPU_SETUP
    "$container_cmd" run --rm --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges --device nvidia.com/gpu=all \
        --entrypoint nvidia-smi docker.io/ollama/ollama:0.40.25
    echo 'Podman GPU access verified. Setup did not start or migrate the application.'
    exit 0
fi

if [[ ! -f .env ]]; then
    echo 'The local .env is missing. Copy .env.example to .env and configure the repository.' >&2
    exit 1
fi

has_env_value() {
    local name=$1 line value found=false
    while IFS= read -r line || [[ -n "$line" ]]; do
        line=${line%$'\r'}
        [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?${name}[[:space:]]*= ]] || continue
        value=${line#*=}
        value="${value%% \#*}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        case "$value" in
            \"*\") value=${value:1:${#value}-2} ;;
            \'*\') value=${value:1:${#value}-2} ;;
        esac
        found=false
        [[ -n "${value//[[:space:]]/}" && "$value" != \#* ]] && found=true
    done < .env
    $found
}

if $hybrid_mode; then
    if ! has_env_value REPOSITORY_PATH; then
        echo '--hybrid requires a non-empty REPOSITORY_PATH in .env.' >&2
        exit 1
    fi
    single_url=false
    multiple_urls=false
    has_env_value REPOSITORY_URL && single_url=true
    has_env_value REPOSITORY_URLS && multiple_urls=true
    if $single_url && $multiple_urls; then
        echo '--hybrid requires only one of REPOSITORY_URL or REPOSITORY_URLS in .env.' >&2
        exit 1
    fi
    if ! $single_url && ! $multiple_urls; then
        echo '--hybrid requires REPOSITORY_URL or REPOSITORY_URLS in .env.' >&2
        exit 1
    fi
fi

compose=(compose --env-file .env -p repo-rag -f deploy/docker/compose.yaml)
if $git_mode; then
    compose+=(-f deploy/docker/compose.git.yaml)
fi
if $hybrid_mode; then
    compose+=(-f deploy/docker/compose.hybrid.yaml)
fi
if [[ "$engine" == podman ]]; then
    compose+=(-f deploy/podman/compose.podman-volumes.yaml)
fi
if ! $streamlit_only; then
    compose+=(-f deploy/docker/compose.avalonia.yaml)
fi
if [[ "$engine" == docker ]]; then
    if ! server_version=$("$container_cmd" info --format '{{.ServerVersion}}'); then
        echo 'Failed to read the Docker Engine server version; cannot safely publish the app UI.' >&2
        exit 1
    fi
    if [[ "$server_version" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+) ]]; then
        server_major=${BASH_REMATCH[1]}
    else
        echo "Could not parse Docker Engine server version: $server_version" >&2
        exit 1
    fi
    if (( server_major < 28 )); then
        echo "Publishing the app UI or Ollama requires Docker Engine 28.0.0 or newer; found $server_version." >&2
        exit 1
    fi
fi
if $gpu_mode; then
    if [[ "$engine" == podman ]]; then
        compose+=(-f deploy/podman/compose.podman-gpu.yaml)
    else
        compose+=(-f deploy/docker/compose.gpu.yaml)
    fi
fi
if $publish_ollama; then
    compose+=(-f deploy/docker/compose.ollama-local.yaml)
    if ! "$container_cmd" "${compose[@]}" config --quiet; then
        echo 'Ollama host-publishing Compose configuration is invalid; startup stopped.' >&2
        exit 1
    fi
    echo 'Ollama will be published on 127.0.0.1:11434 only.'
fi

if $build_mcp; then
    "$container_cmd" "${compose[@]}" --profile mcp build mcp
fi

"$container_cmd" "${compose[@]}" up --no-deps --abort-on-container-exit --exit-code-from volume-init volume-init
"$container_cmd" "${compose[@]}" up -d ollama
"$container_cmd" "${compose[@]}" exec -T ollama sh -c '
    set -eu
    attempt=0
    until ollama list >/dev/null 2>&1; do
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 30 ]; then
            echo "Ollama did not become ready after 30 seconds." >&2
            exit 1
        fi
        sleep 1
    done
    check_model() {
        model=$1
        case "$model" in
            ""|-*|*[!a-zA-Z0-9._:/-]*)
                echo "Invalid Ollama model name: $model" >&2
                exit 1
                ;;
        esac
        echo "Checking Ollama model: $model"
        if ! installed=$(ollama list); then
            echo "Failed to list Ollama models while checking: $model" >&2
            exit 1
        fi
        found=false
        header=true
        while read -r name rest; do
            if $header; then
                header=false
                continue
            fi
            if [ "${name%:latest}" = "${model%:latest}" ]; then
                found=true
                break
            fi
        done <<EOF
$installed
EOF
        if $found; then
            echo "Ollama model ready: $model"
        else
            echo "Pulling Ollama model: $model"
            ollama pull "$model"
            echo "Ollama model ready: $model"
        fi
    }

    check_model "${OLLAMA_MODEL:-mimo-v2.6:9b-q4_K_M}"
    remaining="${REPO_RAG_OLLAMA_MODELS:-}"
    if [ -n "$remaining" ]; then
        while :; do
            model="${remaining%%,*}"
            check_model "$model"
            case "$remaining" in
                *,*) remaining="${remaining#*,}" ;;
                *) break ;;
            esac
        done
    fi
'
"$container_cmd" "${compose[@]}" up --build -d ui-gateway
if ! "$container_cmd" "${compose[@]}" up --build -d --wait --wait-timeout 30 mermaidx-renderer; then
    echo 'Mermaid renderer unavailable; API/source retrieval and the gateway remain available.' >&2
fi
if ! $streamlit_only; then
    if "$container_cmd" "${compose[@]}" up --build -d --no-deps avalonia-desktop; then
        :
    else
        status=$?
        echo 'Avalonia desktop failed to start; the gateway remains available. Check the Compose output above.' >&2
        exit "$status"
    fi
fi
