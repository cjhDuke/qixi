"""Close Tk-backed test objects and collect their variables on the main thread."""
import gc


def close_tk(test, *names):
    roots = []
    for name in names:
        value = getattr(test, name, None)
        root = getattr(value, "root", value)
        if root is not None and hasattr(root, "after_cancel") and root not in roots:
            roots.append(root)
    for root in roots:
        try:
            for after_id in root.tk.call("after", "info"):
                root.after_cancel(after_id)
        except Exception:
            pass
    closed = False
    for name in names:
        value = getattr(test, name, None)
        close = getattr(value, "close", None)
        if close is not None:
            close()
            closed = True
    if not closed:
        for name in names:
            value = getattr(test, name, None)
            destroy = getattr(value, "destroy", None)
            if destroy is not None:
                destroy()
    for name in names:
        setattr(test, name, None)
    gc.collect()
