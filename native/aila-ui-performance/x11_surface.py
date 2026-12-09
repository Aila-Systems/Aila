"""Capture the composited X11 output and send input to an isolated X server."""

import ctypes

from PIL import Image


class XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int), ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int), ("depth", ctypes.c_int), ("stride", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
    ]


class ClientMessage(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
    ]


class XEvent(ctypes.Union):
    _fields_ = [("client", ClientMessage), ("padding", ctypes.c_long * 24)]


class Display:
    def __init__(self, address):
        xlib = ctypes.CDLL("libX11.so.6")
        xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        xlib.XOpenDisplay.restype = ctypes.c_void_p
        xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        xlib.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
        xlib.XGetImage.restype = ctypes.POINTER(XImage)
        xlib.XDestroyImage.argtypes = [ctypes.POINTER(XImage)]
        xlib.XFlush.argtypes = [ctypes.c_void_p]
        xlib.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong)
        ]
        xlib.XGetGeometry.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)
        ]
        xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        xlib.XInternAtom.restype = ctypes.c_ulong
        xlib.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.POINTER(XEvent)]
        xlib.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                   ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                                   ctypes.POINTER(ctypes.c_uint)]
        xlib.XFree.argtypes = [ctypes.c_void_p]
        xtest = ctypes.CDLL("libXtst.so.6")
        xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                              ctypes.c_int, ctypes.c_ulong]
        xtest.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.xlib = xlib
        self.xtest = xtest
        self.display = xlib.XOpenDisplay(address.encode())
        assert self.display, address
        self.root = xlib.XDefaultRootWindow(self.display)

    def children(self):
        root, parent = ctypes.c_ulong(), ctypes.c_ulong()
        children = ctypes.POINTER(ctypes.c_ulong)()
        count = ctypes.c_uint()
        assert self.xlib.XQueryTree(self.display, self.root, ctypes.byref(root), ctypes.byref(parent),
                                   ctypes.byref(children), ctypes.byref(count))
        try:
            return list(children[:count.value])
        finally:
            self.xlib.XFree(children)

    def geometry(self, window):
        root = ctypes.c_ulong()
        child = ctypes.c_ulong()
        x = ctypes.c_int()
        y = ctypes.c_int()
        dims = [ctypes.c_uint() for _ in range(4)]
        assert self.xlib.XGetGeometry(self.display, window, ctypes.byref(root), ctypes.byref(x), ctypes.byref(y),
                                     *(ctypes.byref(value) for value in dims))
        assert self.xlib.XTranslateCoordinates(self.display, window, self.root, 0, 0, ctypes.byref(x),
                                               ctypes.byref(y), ctypes.byref(child))
        return x.value, y.value, dims[0].value, dims[1].value

    def image(self, x, y, width, height):
        grabbed = self.xlib.XGetImage(self.display, self.root, x, y, width, height, ctypes.c_ulong(-1).value, 2)
        assert grabbed, (x, y, width, height)
        try:
            data = grabbed.contents
            assert data.bits_per_pixel == 32 and data.byte_order == 0
            raw = ctypes.string_at(data.data, data.stride * height)
            return Image.frombytes("RGB", (width, height), raw, "raw", "BGRX", data.stride)
        finally:
            self.xlib.XDestroyImage(grabbed)

    def pointer(self, x, y):
        assert self.xtest.XTestFakeMotionEvent(self.display, 0, x, y, 0)
        self.xlib.XFlush(self.display)

    def button(self, button, pressed):
        assert self.xtest.XTestFakeButtonEvent(self.display, button, pressed, 0)
        self.xlib.XFlush(self.display)

    def click(self, button=1):
        self.button(button, True)
        self.button(button, False)

    def maximize(self, window, enabled=True):
        def atom(name):
            return self.xlib.XInternAtom(self.display, name, False)

        message = XEvent()
        message.client = ClientMessage(33, 0, 0, self.display, window, atom(b"_NET_WM_STATE"),
                                       32, (ctypes.c_long * 5)(int(enabled), atom(b"_NET_WM_STATE_MAXIMIZED_VERT"),
                                                              atom(b"_NET_WM_STATE_MAXIMIZED_HORZ"), 2, 0))
        assert self.xlib.XSendEvent(self.display, self.root, False, (1 << 19) | (1 << 20), ctypes.byref(message))
        self.xlib.XFlush(self.display)
