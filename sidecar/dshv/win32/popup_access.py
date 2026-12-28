"""Read names and screen rectangles from a single popup via MSAA."""
import ctypes as c
from uuid import UUID

_ptr = c.c_void_p
_iid = c.create_string_buffer(UUID("618736e0-3c3d-11cf-810c-00aa00389b71").bytes_le)
_ole = c.windll.ole32
_acc = c.windll.oleacc
_auto = c.windll.oleaut32


class _Variant(c.Structure):
    # VARIANT header and union (largest member is a pair of pointers).
    _fields_ = [("vt", c.c_ushort), ("reserved", c.c_ushort * 3),
                ("value", _ptr), ("extra", _ptr)]


def _call(obj, slot, *args):
    # IUnknown / IAccessible vtable slots, with VARIANT arguments passed by value.
    table = c.cast(obj, c.POINTER(c.POINTER(_ptr))).contents
    signature = c.WINFUNCTYPE(c.c_long, _ptr, *(
        _Variant if isinstance(arg, _Variant) else _ptr for arg in args))
    return signature(table[slot])(obj, *args)


def _walk(obj, child, items, depth=0, *, buttons=False, budget=None):
    if budget is None:
        budget = [320 if buttons else 96]
    budget[0] -= 1
    if budget[0] < 0 or depth > (14 if buttons else 8):
        raise RuntimeError("complex_popup")
    name = _ptr()
    state = _Variant()
    coords = [c.c_long() for _ in range(4)]
    try:
        collect = True
        if buttons:
            role = _Variant()
            try:
                _call(obj, 13, child, c.byref(role))  # get_accRole
                collect = role.vt == 3 and role.value in (43, 56, 57, 58, 62)
            finally:
                _auto.VariantClear(c.byref(role))
        if collect:
            _call(obj, 10, child, c.byref(name))  # get_accName
        _call(obj, 14, child, c.byref(state))  # get_accState
        _call(obj, 22, *(c.byref(v) for v in coords), child)  # accLocation
        if state.vt == 3 and (state.value or 0) & 0x8000:  # invisible
            return
        text = c.wstring_at(name) if name else ""
        enabled = state.vt == 3 and not ((state.value or 0) & 1)
        if collect:
            items.append((text, *(v.value for v in coords), enabled))
    finally:
        _auto.SysFreeString(name)
        _auto.VariantClear(c.byref(state))
    if child.value:
        return
    count = c.c_long()
    if _call(obj, 8, c.byref(count)) != 0 or count.value <= 0:
        return
    if count.value > budget[0]:
        raise RuntimeError("complex_popup")
    children = (_Variant * count.value)()
    found = c.c_long()
    try:
        if _acc.AccessibleChildren(obj, 0, count, children, c.byref(found)) < 0:
            return
        for item in children[:found.value]:
            if item.vt == 3 and item.value:  # VT_I4, simple child
                _walk(obj, item, items, depth + 1, buttons=buttons, budget=budget)
            elif item.vt == 9 and item.value:  # VT_DISPATCH
                acc = _ptr()
                if _call(item.value, 0, _iid, c.byref(acc)) == 0:
                    try:
                        _walk(acc, _Variant(3), items, depth + 1, buttons=buttons, budget=budget)
                    finally:
                        _call(acc, 2)
    finally:
        for item in children:
            _auto.VariantClear(c.byref(item))


def read_buttons(hwnd):
    return read_popup(hwnd, buttons=True)


def read_popup(hwnd, *, buttons=False):
    initialized = _ole.CoInitializeEx(None, 0) >= 0
    acc = _ptr()
    items = []
    try:
        if _acc.AccessibleObjectFromWindow(_ptr(hwnd), -4, _iid, c.byref(acc)) == 0:
            _walk(acc, _Variant(3), items, buttons=buttons)
    finally:
        if acc:
            _call(acc, 2)
        if initialized:
            _ole.CoUninitialize()
    return items
