"""GTK 主循环适配；桥接后台线程不能直接访问剪贴板。"""
import threading

from language_settings import translate as t


def _gtk():
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk, Gdk, GLib
    return Gtk, Gdk, GLib


def gtk_call(callback):
    _, _, glib = _gtk()
    if glib.MainContext.default().is_owner():
        return callback()
    done = threading.Event()
    result = []
    errors = []

    def dispatch():
        # 超时后不再执行迟到的写入。
        if done.is_set():
            return False
        try:
            result.append(callback())
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()
        return False

    source = glib.idle_add(dispatch)
    if not done.wait(5):
        done.set()
        glib.source_remove(source)
        raise ValueError(t('桌面剪贴板无响应，请确认 GTK 窗口已启动。', 'Desktop clipboard did not respond. Check the GTK window is running.'))
    if errors:
        raise errors[0]
    return result[0]


def clipboard_text(text=None):
    def access():
        gtk, gdk, _ = _gtk()
        clipboard = gtk.Clipboard.get(gdk.SELECTION_CLIPBOARD)
        if text is None:
            return clipboard.wait_for_text() or ''
        clipboard.set_text(text, -1)
        clipboard.store()
    return gtk_call(access)
