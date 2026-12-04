#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. native/test-prerequisites.sh
require_example_commands GUI "${CC:-cc}" pkg-config Xvfb xvfb-run xdotool timeout
pkg-config --exists gtk+-3.0 cairo pangocairo libffi || skip_example_check GUI 'GTK, Cairo, PangoCairo or libffi development files are missing'

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cat > "$work/input.c" <<'C'
#include <gtk/gtk.h>

static void accepted(GtkEntry *entry, gpointer data)
{
    (void)data;
    g_print("%s\n", gtk_entry_get_text(entry));
    gtk_main_quit();
}

int main(int argc, char **argv)
{
    if (!gtk_init_check(&argc, &argv)) return 2;
    GtkWidget *window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_window_set_title(GTK_WINDOW(window), "Aila GUI input probe");
    gtk_window_set_default_size(GTK_WINDOW(window), 300, 100);
    GtkWidget *entry = gtk_entry_new();
    gtk_container_add(GTK_CONTAINER(window), entry);
    g_signal_connect(entry, "activate", G_CALLBACK(accepted), NULL);
    gtk_widget_show_all(window);
    gtk_widget_grab_focus(entry);
    gtk_main();
    return 0;
}
C
${CC:-cc} "$work/input.c" -o "$work/input" $(pkg-config --cflags --libs gtk+-3.0)
timeout 20s xvfb-run -a sh -c '
    set -eu
    GDK_BACKEND=x11 "$1/input" > "$1/actual" 2> "$1/error" &
    process=$!
    trap '\''kill "$process" 2>/dev/null || :; wait "$process" 2>/dev/null || :'\'' EXIT
    window=$(timeout 8s xdotool search --sync --onlyvisible --name "^Aila GUI input probe$" | head -1)
    xdotool windowfocus --sync "$window"
    xdotool type --clearmodifiers --delay 60 "Привет"
    xdotool key Return
    wait "$process"
    trap - EXIT
' sh "$work"
printf 'Привет\n' > "$work/expected"
cmp "$work/expected" "$work/actual"
[ ! -s "$work/error" ]
printf '%s\n' 'PASS GUI platform: GTK, Cairo, PangoCairo, libffi and Cyrillic keyboard input under Xvfb'
