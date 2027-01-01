"""Close a drive the way Files does: GIO is asked to, with somebody there to
be told that it is in use. Files shows a window then, and GIO tries again every
two seconds behind it. Here nobody answers, and it has to work all the same
(checks/cloud-place-vm-test.py)."""
import sys
import time

from gi.repository import Gio, GLib

began, loop, wrong = time.monotonic(), GLib.MainLoop(), []
operation = Gio.MountOperation()


def in_use(op, *_):
    """Files opens its window here. Without one, GIO itself would answer
    that nobody is there, and give up."""
    print("in use, for a moment", flush=True)
    op.stop_emission_by_name("show-processes")


operation.connect("show-processes", in_use)
mount = Gio.File.new_for_path(sys.argv[1]).find_enclosing_mount(None)


def done(source, result):
    try:
        source.unmount_with_operation_finish(result)
    except GLib.Error as e:
        wrong.append(e.message)
    loop.quit()


mount.unmount_with_operation(Gio.MountUnmountFlags.NONE, operation, None, done)
loop.run()
print(f"{wrong[0] if wrong else 'closed'}, after {time.monotonic() - began:.1f} seconds")
sys.exit(bool(wrong))
