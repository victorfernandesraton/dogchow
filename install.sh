#!/usr/bin/env bash
# chow installer — curl -fsSL https://raw.githubusercontent.com/victorfernandesraton/dogchow/main/install.sh | bash
# Instala a CLI do repositório GitHub, isolada (pipx > uv tool > venv própria).
set -euo pipefail

REPO="victorfernandesraton/dogchow"
REPO_URL="https://github.com/${REPO}.git"
BIN_DIR="${HOME}/.local/bin"

log() { printf '\033[1;32mchow\033[0m %s\n' "$*"; }
err() { printf '\033[1;31mchow: erro:\033[0m %s\n' "$*" >&2; exit 1; }

# versão: env CHOW_VERSION, ou a tag mais recente do GitHub (fallback: main)
VERSION="${CHOW_VERSION:-}"
if [ -z "$VERSION" ]; then
  log "resolvendo a versão mais recente…"
  VERSION="$(
    curl -fsSL "https://api.github.com/repos/${REPO}/releases/latest" 2>/dev/null |
      grep -oE '"tag_name":\s*"[^"]+"' | head -1 |
      sed -E 's/.*"tag_name":\s*"([^"]+)".*/\1/'
  )" || true
  [ -n "$VERSION" ] || VERSION="main"
fi
log "instalando chow ${VERSION}…"

# python >= 3.12
PYTHON="python3"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  err "python3 não encontrado — instale Python 3.12+ primeiro"
fi
PYVER="$("$PYTHON" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
log "python ${PYVER} detectado"
"$PYTHON" - "$PYVER" <<'EOF'
import sys
major, minor = (int(p) for p in sys.argv[1].split("."))
sys.exit(0 if (major, minor) >= (3, 12) else 1)
EOF
[ $? -eq 0 ] || err "python ${PYVER} é antigo — chow precisa de 3.12+"

# destino: pipx > uv tool > venv própria (isolada de qualquer forma)
MODE="${CHOW_INSTALL:-auto}"
install_with_pipx() {
  command -v pipx >/dev/null 2>&1 || return 1
  log "instalando via pipx…"
  pipx install "git+${REPO_URL}@${VERSION}"
}
install_with_uv() {
  command -v uv >/dev/null 2>&1 || return 1
  log "instalando via uv tool…"
  uv tool install "git+${REPO_URL}@${VERSION}" --force
}
install_with_venv() {
  INSTALL_DIR="${CHOW_INSTALL_DIR:-${HOME}/.local/share/chow}"
  log "instalando em venv isolada (${INSTALL_DIR}/venv)…"
  "$PYTHON" -m venv "$INSTALL_DIR/venv"
  "$INSTALL_DIR/venv/bin/pip" install --quiet --upgrade pip
  "$INSTALL_DIR/venv/bin/pip" install --quiet "git+${REPO_URL}@${VERSION}"
  mkdir -p "$BIN_DIR"
  ln -sf "$INSTALL_DIR/venv/bin/chow" "$BIN_DIR/chow"
}

if [ "$MODE" = "auto" ] || [ "$MODE" = "pipx" ]; then
  install_with_pipx && MODE=pipx || { [ "$MODE" = "pipx" ] && err "pipx falhou"; }
fi
if [ "$MODE" = "auto" ] || [ "$MODE" = "uv" ]; then
  command -v chow >/dev/null 2>&1 || { install_with_uv && MODE=uv; }
fi
if [ "$MODE" = "auto" ] || [ "$MODE" = "venv" ]; then
  command -v chow >/dev/null 2>&1 || install_with_venv
fi

# verificação final: PATH ou o binário conhecido (~/.local/bin)
if ! command -v chow >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/chow" ]; then
  err "instalação não concluída — nenhuma estratégia funcionou"
fi
[ -x "$HOME/.local/bin/chow" ] &&
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;;
    *) log "adicione $HOME/.local/bin ao PATH para usar o comando chow" ;;
  esac
log "instalado! rode: chow --version"
