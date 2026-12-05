#!/usr/bin/env python3
"""Read or provide the GTK clipboard from a separate process."""

import ctypes
import sys

gtk = ctypes.CDLL("libgtk-3.so.0")
gdk = ctypes.CDLL("libgdk-3.so.0")
glib = ctypes.CDLL("libglib-2.0.so.0")
gtk.gtk_init_check.restype = ctypes.c_int
assert gtk.gtk_init_check(None, None), "GTK display unavailable"
gdk.gdk_atom_intern_static_string.argtypes = [ctypes.c_char_p]
gdk.gdk_atom_intern_static_string.restype = ctypes.c_void_p
gtk.gtk_clipboard_get.argtypes = [ctypes.c_void_p]
gtk.gtk_clipboard_get.restype = ctypes.c_void_p
gtk.gtk_clipboard_wait_for_text.argtypes = [ctypes.c_void_p]
gtk.gtk_clipboard_wait_for_text.restype = ctypes.c_void_p
glib.g_free.argtypes = [ctypes.c_void_p]

selection = gdk.gdk_atom_intern_static_string(b"CLIPBOARD")
clipboard = gtk.gtk_clipboard_get(selection)
if len(sys.argv) == 3 and sys.argv[1] == "--own":
    value = sys.argv[2].encode("utf-8")
    gtk.gtk_clipboard_set_text.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    gtk.gtk_clipboard_set_text.restype = None
    gtk.gtk_clipboard_set_text(clipboard, value, len(value))
    print("READY", flush=True)
    gtk.gtk_main()
    sys.exit(0)
result = gtk.gtk_clipboard_wait_for_text(clipboard)
assert result, "clipboard is empty"
try:
    actual = ctypes.string_at(result).decode("utf-8")
finally:
    glib.g_free(result)
if sys.argv[1] == "--read":
    print(actual)
else:
    assert actual == sys.argv[1], (actual, sys.argv[1])
