"""Desktop and browser helpers: loading-step iterators, the Downloads folder,
background work, links, and the browser's file storage, downloads and uploads.

The web build (build_web.py) runs the game with pygbag in a browser, where
sys.platform is "emscripten" (IS_WEB). There the game's files live in memory:
saves and settings are copied to the browser's IndexedDB (sync_persisted) and
back at start (restore_persisted). Every browser function below does nothing
on the desktop, or does the desktop's own work.
"""

from pathlib import Path

import asyncio
import json
import os
import sys
import threading
import webbrowser

import data.constants as c

IS_WEB = sys.platform == "emscripten"


class LoadingSteps:
    """Keep a loading iterator's work total with the iterator, including nested loads."""

    def __init__(self, steps, total):
        self.steps = iter(steps)
        self.total = total

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.steps)


def downloads_dir():
    """Where an exported file goes, and where an import dialog opens."""
    return str(Path.home() / "Downloads")


def run_background(fn, *args, **kwargs):
    """Run `fn` on a daemon thread so the render loop keeps drawing. A browser
    has no threads: there `fn` runs now, and the screen waits for it."""
    if IS_WEB:
        fn(*args, **kwargs)
        return
    threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True).start()


def open_link(url):
    """Open a web page: a new tab in the browser, the default browser on the desktop."""
    if IS_WEB:
        _window().open(url, "_blank")
    else:
        run_background(webbrowser.open, url)


def _window():
    # pygbag gives the stdlib platform module the browser's window object.
    import platform
    return platform.window


def _run_js(source):
    # Arguments go in as JSON: pygbag garbles non-ASCII text on its way to JavaScript.
    return _window().eval(source)


async def _wait_for_js(flag, seconds):
    """Wait until the JavaScript expression `flag` is true, at most `seconds`."""
    for _ in range(int(seconds * 10)):
        if _run_js(flag):
            return
        await asyncio.sleep(0.1)


# --- Browser storage ---------------------------------------------------------
# pygbag's file system is in memory only, and it has no IndexedDB file system
# built in. These functions copy whole files to an IndexedDB store, keyed by
# their absolute path, and back.

_STORAGE_JS = r"""
if (!window.__toe_db) {
    window.__toe_db = function() {
        return new Promise(function(resolve, reject) {
            if (window.__toe_open_db) { resolve(window.__toe_open_db); return; }
            var request = indexedDB.open('twilight_of_eurasia', 1);
            request.onupgradeneeded = function(e) { e.target.result.createObjectStore('files'); };
            request.onsuccess = function(e) { window.__toe_open_db = e.target.result; resolve(e.target.result); };
            request.onerror = function(e) { reject(e.target.error); };
        });
    };
    window.__toe_inside = function(path, root) { return path === root || path.indexOf(root + '/') === 0; };
    window.__toe_push = function(root) {
        window.__toe_db().then(function(db) {
            var store = db.transaction('files', 'readwrite').objectStore('files');
            store.openCursor().onsuccess = function(e) {
                var cursor = e.target.result;
                if (cursor) {
                    if (window.__toe_inside(cursor.key, root)) cursor.delete();
                    cursor.continue();
                    return;
                }
                (function walk(path) {
                    var stat;
                    try { stat = FS.stat(path); } catch (error) { return; }
                    if (!FS.isDir(stat.mode)) { store.put(FS.readFile(path), path); return; }
                    FS.readdir(path).forEach(function(name) {
                        if (name !== '.' && name !== '..') walk(path + '/' + name);
                    });
                })(root);
            };
        });
    };
    window.__toe_pull = function(roots) {
        window.__toe_pulled = false;
        var done = function() { window.__toe_pulled = true; };
        window.__toe_db().then(function(db) {
            var transaction = db.transaction('files', 'readonly');
            transaction.objectStore('files').openCursor().onsuccess = function(e) {
                var cursor = e.target.result;
                if (!cursor) return;
                if (roots.some(function(root) { return window.__toe_inside(cursor.key, root); })) {
                    try {
                        FS.mkdirTree(cursor.key.substring(0, cursor.key.lastIndexOf('/')));
                        FS.writeFile(cursor.key, new Uint8Array(cursor.value));
                    } catch (error) {}
                }
                cursor.continue();
            };
            transaction.oncomplete = done;
            transaction.onerror = done;
        }).catch(done);
    };
}
"""


def _persisted_roots():
    """The saves folder and the settings file, as absolute paths. The saves
    folder can change in the settings, so this is read each time."""
    return [os.path.abspath(c.SAVES_DIR), os.path.abspath(c.SETTINGS_CONFIG_PATH)]


async def restore_persisted():
    """Copy the saves and settings stored in the browser back into its files.
    Run once at start, before the game reads them."""
    if not IS_WEB:
        return
    _run_js(_STORAGE_JS)
    _run_js(f"window.__toe_pull({json.dumps(_persisted_roots())})")
    await _wait_for_js("window.__toe_pulled", 20)


def sync_persisted(path):
    """Store the saves folder or the settings file in the browser after it
    changed, so it is there after a reload. `path` is that folder or file."""
    if not IS_WEB:
        return
    root = os.path.abspath(path)
    if root in _persisted_roots():
        _run_js(_STORAGE_JS)
        _run_js(f"window.__toe_push({json.dumps(root)})")


# --- Downloads and uploads ---------------------------------------------------

_FILES_JS = r"""
if (!window.__toe_download) {
    window.__toe_download = function(path, name) {
        var link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([FS.readFile(path)]));
        link.download = name;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
    };
    window.__toe_upload = function(accept) {
        window.__toe_uploaded = false;
        window.__toe_upload_name = null;
        var input = document.createElement('input');
        input.type = 'file';
        input.accept = accept;
        var finish = function(name) { window.__toe_upload_name = name; window.__toe_uploaded = true; };
        input.addEventListener('change', function() {
            var file = input.files[0];
            if (!file) { finish(null); return; }
            var reader = new FileReader();
            reader.onload = function() {
                FS.writeFile('/tmp/toe_upload', new Uint8Array(reader.result));
                finish(file.name);
            };
            reader.readAsArrayBuffer(file);
        }, {once: true});
        input.addEventListener('cancel', function() { finish(null); }, {once: true});
        input.click();
    };
}
"""


def download_file(path, name):
    """Give the player the file at `path` as a browser download named `name`."""
    _run_js(_FILES_JS)
    _run_js(f"window.__toe_download({json.dumps(os.path.abspath(path))}, {json.dumps(name)})")


def pick_upload_file(extensions, on_result):
    """Let the player choose a file on their computer. on_result gets a path
    to a copy of it in the browser's files, named as the chosen file, or None."""
    _run_js(_FILES_JS)
    _run_js(f"window.__toe_upload({json.dumps(','.join(extensions))})")

    async def wait():
        # Some browsers do not report a closed picker: stop waiting after 2 minutes.
        await _wait_for_js("window.__toe_uploaded", 120)
        name = _run_js("window.__toe_upload_name")
        if not name:
            on_result(None)
            return
        path = os.path.join("/tmp", os.path.basename(str(name)))
        os.replace("/tmp/toe_upload", path)
        on_result(path)

    asyncio.ensure_future(wait())
