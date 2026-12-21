#!/bin/sh
# Alt+Tab Switcher: one-time installer for the touch-gesture and
# middle-button-hold udev rules.
# Launched from Desktop Mode via ~/Desktop/GestureMode.desktop (created by
# the plugin's "Create installer" button in Game Mode). Runs inside Konsole
# so the user sees the sudo prompt and the result. Safe to re-run (also
# after a SteamOS update drops the rule); the launcher is intentionally
# kept on the Desktop for exactly that case.
LANG_ARG=${1:-en}
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
RULE_SRC="$DIR/99-alttab-touch.rules"
RULE_DST="/etc/udev/rules.d/99-alttab-touch.rules"
MOUSE_RULE_SRC="$DIR/99-alttab-mouse.rules"
MOUSE_RULE_DST="/etc/udev/rules.d/99-alttab-mouse.rules"

if [ "$LANG_ARG" = "pt" ]; then
  MSG_TITLE="Gestos de toque do Alt+Tab Switcher"
  MSG_SUDO="Instalando as permissões da tela de toque e do mouse (digite sua senha sudo se pedida)..."
  MSG_OK="Pronto! As permissões foram instaladas."
  MSG_KEEP="Mantenha o ícone GestureMode.desktop: se uma atualização apagar as regras, execute-o de novo."
  MSG_BACK="Agora volte ao Modo de Jogo e teste os gestos de toque e segurar o botão do meio do mouse."
  MSG_FAIL="Falhou. Nada foi alterado."
  MSG_CLOSE="Pressione Enter para fechar."
else
  MSG_TITLE="Alt+Tab Switcher touch gestures"
  MSG_SUDO="Installing the touchscreen and mouse permissions (enter your sudo password if asked)..."
  MSG_OK="Done! The permissions are installed."
  MSG_KEEP="Keep GestureMode.desktop: if an update drops the rules, just run it again."
  MSG_BACK="Now return to Game Mode and try the touch gestures and holding the mouse middle button."
  MSG_FAIL="Failed. Nothing was changed."
  MSG_CLOSE="Press Enter to close."
fi

wait_close() {
  printf '\n%s ' "$MSG_CLOSE"
  read -r _
}

echo "== $MSG_TITLE =="
echo
if [ "$LANG_ARG" = "pt" ]; then
cat <<'EOF'
Os gestos de toque e o gesto de segurar o botão do meio do mouse
precisam de uma permissão única para ler a tela sensível ao toque e
o mouse. Como o plugin roda sem acesso de administrador, ele não
pode instalar essa permissão sozinho no Game Mode. É isso que este
instalador faz, com a sua senha sudo:

  1. Copia as regras de permissão (99-alttab-touch.rules e
     99-alttab-mouse.rules) para /etc/udev/rules.d/
  2. Recarrega as regras do udev
  3. Aplica as permissões na tela de toque e no mouse

Nenhum outro arquivo do sistema é alterado. O ícone
GestureMode.desktop é mantido: se uma atualização do SteamOS apagar
as regras, execute-o de novo.

Cancelar agora (Ctrl+C) não altera nada.
EOF
else
cat <<'EOF'
Touch gestures and the mouse middle-button hold gesture need a
one-time permission to read the touchscreen and the mouse. Because
the plugin runs without administrator access, it cannot install
that permission itself in Game Mode. This installer does it for you,
using your sudo password:

  1. Copies the permission rules (99-alttab-touch.rules and
     99-alttab-mouse.rules) to /etc/udev/rules.d/
  2. Reloads the udev rules
  3. Applies the permissions to the touchscreen and the mouse

No other system file is changed. The GestureMode.desktop icon is kept:
if a SteamOS update drops the rules, just run it again.

Cancelling now (Ctrl+C) changes nothing.
EOF
fi
echo
if [ ! -f "$RULE_SRC" ]; then
  echo "ERROR: $RULE_SRC not found"
  wait_close
  exit 1
fi
if [ ! -f "$MOUSE_RULE_SRC" ]; then
  echo "ERROR: $MOUSE_RULE_SRC not found"
  wait_close
  exit 1
fi

echo "$MSG_SUDO"
if sudo cp "$RULE_SRC" "$RULE_DST" \
  && sudo chmod 644 "$RULE_DST" \
  && sudo cp "$MOUSE_RULE_SRC" "$MOUSE_RULE_DST" \
  && sudo chmod 644 "$MOUSE_RULE_DST" \
  && sudo udevadm control --reload-rules \
  && sudo udevadm trigger --subsystem-match=input --action=change \
  && [ -f "$RULE_DST" ] && [ -f "$MOUSE_RULE_DST" ]; then
  echo
  echo "$MSG_OK"
  echo "$MSG_KEEP"
  echo "$MSG_BACK"
  wait_close
  exit 0
fi

echo
echo "$MSG_FAIL"
wait_close
exit 1
