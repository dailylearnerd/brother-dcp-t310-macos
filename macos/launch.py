"""Present the local console in a macOS window."""

import ctypes
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import AppKit as cocoa
import WebKit as web
import objc
from Foundation import NSObject, NSURL, NSURLRequest
from werkzeug.serving import make_server


RESOURCES = Path(__file__).resolve().parent
TITLE = "Pusat Cetak DCP-T310"
sys.path.insert(0, str(RESOURCES / "project"))
from console.app import create_app, tool


def completion_handlers():
    bridge = ctypes.CDLL(str(RESOURCES / "webkit-blocks.dylib"))
    signatures = {"policy": ctypes.c_ssize_t, "confirmation": ctypes.c_bool, "object": ctypes.c_void_p}
    handlers = {}
    for kind, value_type in signatures.items():
        callback = getattr(bridge, "br310_reply_" + kind)
        callback.argtypes = [ctypes.c_void_p, value_type]
        callback.restype = None
        handlers[kind] = callback
    return handlers


CALLBACKS = completion_handlers()


def complete(block, kind, value):
    if block.__block_signature__ is not None:
        block(value)
        return
    if kind == "object" and value is not None:
        value = objc.pyobjc_id(value)
    CALLBACKS[kind](objc.pyobjc_id(block), value)


def alert(message):
    panel = cocoa.NSAlert.alloc().init()
    panel.setMessageText_(message)
    return panel


class AppDelegate(NSObject, protocols=[objc.protocolNamed(name) for name in (
    "NSApplicationDelegate", "NSWindowDelegate", "WKNavigationDelegate", "WKUIDelegate", "WKDownloadDelegate",
)]):
    def applicationDidFinishLaunching_(self, _notification):
        self.downloads = {}
        self.window = cocoa.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            cocoa.NSMakeRect(0, 0, 1130, 790),
            cocoa.NSWindowStyleMaskTitled | cocoa.NSWindowStyleMaskClosable |
            cocoa.NSWindowStyleMaskMiniaturizable | cocoa.NSWindowStyleMaskResizable,
            cocoa.NSBackingStoreBuffered, False,
        )
        self.window.setTitle_(TITLE)
        self.window.setMinSize_(cocoa.NSMakeSize(620, 510))
        self.window.setDelegate_(self)
        configuration = web.WKWebViewConfiguration.alloc().init()
        configuration.setWebsiteDataStore_(web.WKWebsiteDataStore.nonPersistentDataStore())
        view = web.WKWebView.alloc().initWithFrame_configuration_(self.window.contentView().bounds(), configuration)
        view.setNavigationDelegate_(self)
        view.setUIDelegate_(self)
        self.window.setContentView_(view)
        view.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.address)))
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        cocoa.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    def windowWillClose_(self, _notification):
        cocoa.NSApplication.sharedApplication().terminate_(None)

    def applicationWillTerminate_(self, _notification):
        self.stop_scan()

    def webView_decidePolicyForNavigationAction_decisionHandler_(self, _view, action, resolve):
        url = action.request().URL()
        address = str(url.absoluteString()) if url else ""
        if action.shouldPerformDownload() and address.startswith("blob:" + self.address):
            complete(resolve, "policy", web.WKNavigationActionPolicyDownload)
        elif address.startswith(self.address):
            complete(resolve, "policy", web.WKNavigationActionPolicyAllow)
        else:
            if action.navigationType() == web.WKNavigationTypeLinkActivated:
                self.open_manual(url)
            complete(resolve, "policy", web.WKNavigationActionPolicyCancel)

    @objc.python_method
    def open_manual(self, url):
        if url and url.scheme() == "https" and url.host() == "support.brother.com":
            cocoa.NSWorkspace.sharedWorkspace().openURL_(url)

    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(
            self, _view, _configuration, action, _features):
        self.open_manual(action.request().URL())
        return None

    def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(
            self, _view, message, _frame, respond):
        confirmation = alert(message)
        confirmation.addButtonWithTitle_("Lanjutkan")
        confirmation.addButtonWithTitle_("Batal")
        complete(respond, "confirmation", confirmation.runModal() == cocoa.NSAlertFirstButtonReturn)

    def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(
            self, _view, _parameters, _frame, respond):
        panel = cocoa.NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(True)
        panel.setCanChooseDirectories_(False)
        panel.setAllowsMultipleSelection_(False)
        panel.setAllowedFileTypes_(["pdf"])
        complete(respond, "object", panel.URLs() if panel.runModal() == cocoa.NSModalResponseOK else None)

    def webView_navigationAction_didBecomeDownload_(self, _view, _action, download):
        download.setDelegate_(self)

    def download_decideDestinationUsingResponse_suggestedFilename_completionHandler_(
            self, download, _response, filename, respond):
        panel = cocoa.NSSavePanel.savePanel()
        panel.setCanCreateDirectories_(True)
        panel.setNameFieldStringValue_(Path(filename).name)
        if panel.runModal() != cocoa.NSModalResponseOK:
            complete(respond, "object", None)
            return
        target = Path(panel.URL().path())
        try:
            staging = tempfile.TemporaryDirectory(dir=target.parent, prefix=".br310-")
        except OSError as error:
            complete(respond, "object", None)
            alert(f"Folder tujuan tidak dapat dibuka. {error}").runModal()
            return
        incoming = Path(staging.name) / "download"
        self.downloads[download] = staging, incoming, target
        complete(respond, "object", NSURL.fileURLWithPath_(str(incoming)))

    def downloadDidFinish_(self, download):
        completed = self.downloads.pop(download, None)
        if completed:
            staging, incoming, target = completed
            try:
                os.replace(incoming, target)
            except OSError as error:
                alert(f"File tidak dapat disimpan. {error}").runModal()
            finally:
                staging.cleanup()

    def download_didFailWithError_resumeData_(self, download, error, _resume_data):
        failed = self.downloads.pop(download, None)
        if failed:
            failed[0].cleanup()
            alert(f"File tidak dapat disimpan. {error.localizedDescription()}").runModal()


def app_menu(application):
    main_menu = cocoa.NSMenu.alloc().initWithTitle_(TITLE)
    application_item = cocoa.NSMenuItem.alloc().init()
    application_menu = cocoa.NSMenu.alloc().initWithTitle_(TITLE)
    application_menu.addItemWithTitle_action_keyEquivalent_("Keluar dari Pusat Cetak", "terminate:", "q")
    main_menu.addItem_(application_item)
    application_item.setSubmenu_(application_menu)

    edit_item = cocoa.NSMenuItem.alloc().init()
    edit_menu = cocoa.NSMenu.alloc().initWithTitle_("Edit")
    for title, action, key in (("Potong", "cut:", "x"), ("Salin", "copy:", "c"),
                               ("Tempel", "paste:", "v"), ("Pilih semua", "selectAll:", "a")):
        edit_menu.addItemWithTitle_action_keyEquivalent_(title, action, key)
    main_menu.addItem_(edit_item)
    edit_item.setSubmenu_(edit_menu)
    application.setMainMenu_(main_menu)


def main():
    status = RESOURCES / "br310-status"
    if "--self-test" in sys.argv:
        driver = tool("br310-usb-scan.py")
        driver["devices"]()
        subprocess.run([status, "--queues"], check=True, timeout=10, capture_output=True)
        print("Pusat Cetak loaded AppKit, WebKit, libusb and CUPS.")
        return

    server = make_server("127.0.0.1", 0, lambda _environ, _start_response: [], threaded=True)
    try:
        app = create_app(server.server_port, binary=status)
        server.app = app
    except Exception:
        server.server_close()
        raise
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def stop_scan():
        app.extensions["br310_scan_cancel"].set()
        lock = app.extensions["br310_scan_lock"]
        if lock.acquire(timeout=7):
            lock.release()

    try:
        with objc.autorelease_pool():
            application = cocoa.NSApplication.sharedApplication()
            application.setActivationPolicy_(cocoa.NSApplicationActivationPolicyRegular)
            application.setApplicationIconImage_(cocoa.NSImage.alloc().initWithContentsOfFile_(str(RESOURCES / "PusatCetak.icns")))
            delegate = AppDelegate.alloc().init()
            delegate.address = f"http://127.0.0.1:{server.server_port}/"
            delegate.stop_scan = stop_scan
            application.setDelegate_(delegate)
            app_menu(application)
            application.run()
    finally:
        stop_scan()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
