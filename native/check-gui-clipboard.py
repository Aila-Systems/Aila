#!/usr/bin/env python3
"""Read the Aila window clipboard through GTK from a separate process."""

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
result = gtk.gtk_clipboard_wait_for_text(clipboard)
assert result, "clipboard is empty"
try:
    actual = ctypes.string_at(result).decode("utf-8")
finally:
    glib.g_free(result)
assert actual == sys.argv[1], (actual, sys.argv[1])
