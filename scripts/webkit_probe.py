"""Look at a page of the app in WebKit, the engine of its own window: some faults never show in Chrome.

    uv run python scripts/webkit_probe.py http://127.0.0.1:7941/#image OUT_DIR STEP...

A STEP is JavaScript (what it returns is printed; a second passes after it), "shot:<name>" (a PNG in OUT_DIR) or
"pinch:<x>,<y>,<scale>" (a real trackpad pinch at that point of the page). Script errors on the page come last.
Point it at a test server (--server with your own ATELIER_HOME), never at the owner's running app. A window opens."""

import sys
import threading
import time
from pathlib import Path

import AppKit
import Foundation
import objc
import Quartz
import webview
from PyObjCTools import AppHelper

objc.loadBundleFunctions(Foundation.NSBundle.bundleWithIdentifier_("com.apple.CoreGraphics"), globals(),
                         [("CGEventSetWindowLocation", b"v^{__CGEvent=}{CGPoint=dd}")])  # fmt: skip


def on_main(run, wait: bool = True) -> None:
    done = threading.Event()
    AppHelper.callAfter(lambda: (run(), done.set()))
    if wait:
        done.wait(10)


def shot(window, path: Path) -> None:
    done = threading.Event()

    def save(image, error):
        if image:
            rep = AppKit.NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
            rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(path), True)
        print(f"shot {path}" if image else f"no shot: {error}")
        done.set()

    on_main(lambda: window.native.contentView().takeSnapshotWithConfiguration_completionHandler_(None, save))
    done.wait(10)


def pinch(window, x: float, y: float, scale: float, steps: int = 6) -> None:
    view, number = window.native.contentView(), window.native.windowNumber()
    bar = window.native.frame().size.height - view.frame().size.height  # the title bar: window coordinates start above it
    for i in range(steps + 2):
        event = Quartz.CGEventCreate(None)
        Quartz.CGEventSetType(event, 29)  # a gesture; the fields have no public names
        Quartz.CGEventSetIntegerValueField(event, 110, 8)  # a magnification
        Quartz.CGEventSetDoubleValueField(event, 113, scale ** (1 / steps) - 1 if 0 < i <= steps else 0)
        Quartz.CGEventSetIntegerValueField(event, 132, 1 if i == 0 else 4 if i > steps else 2)  # began, ended, changed
        for field in (51, 91, 92):
            Quartz.CGEventSetIntegerValueField(event, field, number)
        CGEventSetWindowLocation(event, Quartz.CGPoint(x, y + bar))  # noqa: F821 (loaded above)
        ns = AppKit.NSEvent.eventWithCGEvent_(event)
        on_main(lambda ns=ns: view.magnifyWithEvent_(ns))
        time.sleep(0.05)


def main(url: str, out: str, *steps: str) -> None:
    window = webview.create_window("WebKit probe", url, width=1440, height=900)
    Path(out).mkdir(parents=True, exist_ok=True)

    def run():
        time.sleep(4)
        window.evaluate_js("window.__errors = []; addEventListener('error', (e) => __errors.push(e.message)); 1")
        for step in steps:
            if step.startswith("shot:"):
                shot(window, Path(out) / f"{step[5:]}.png")
            elif step.startswith("pinch:"):
                pinch(window, *map(float, step[6:].split(",")))
            else:
                print(window.evaluate_js("(() => { try { return String((() => { %s })()) } catch (e) { return 'error: ' + e } })()" % (step if "return" in step else f"return {step}")))
            time.sleep(1)
        print("page errors:", window.evaluate_js("JSON.stringify(__errors)"))
        window.destroy()

    webview.start(run)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
