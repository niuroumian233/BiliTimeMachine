import AppKit
import WebKit

final class Desktop: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    let test = CommandLine.arguments.contains("--self-test")
    let silent = CommandLine.arguments.contains("--silent-start")
    var testLogin = false
    var testHideDock = true
    var menuBar: MenuBar!
    let service = Process()
    let lifetime = Pipe()
    let output = Pipe()
    var origin: URL?
    var quitting = false
    var window: NSWindow!
    var web: WKWebView!
    let loading = NSTextField(labelWithString: "正在启动 Bili时光机…")
    var downloads = [ObjectIdentifier: (URL, URL)]()

    func message(_ title: String, _ detail: String) {
        if test { print(title, detail); exit(1) }
        let box = NSAlert()
        box.messageText = title
        box.informativeText = detail
        box.runModal()
    }

    func menu() {
        let bar = NSMenu()
        func group(_ title: String) -> NSMenu {
            let item = bar.addItem(withTitle: title, action: nil, keyEquivalent: "")
            let m = NSMenu(title: title)
            item.submenu = m
            return m
        }
        let app = group("Bili时光机")
        app.addItem(withTitle: "关于 Bili时光机", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏 Bili时光机", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "退出 Bili时光机", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let edit = group("编辑")
        for (title, selector, key) in [("撤销","undo:","z"),("剪切","cut:","x"),("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
            edit.addItem(withTitle: title, action: Selector(selector), keyEquivalent: key)
        }
        let win = group("窗口")
        win.addItem(withTitle: "显示主窗口", action: #selector(show), keyEquivalent: "0").target = self
        win.addItem(withTitle: "后退", action: #selector(back), keyEquivalent: "[").target = self
        win.addItem(withTitle: "前进", action: #selector(forward), keyEquivalent: "]").target = self
        win.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.mainMenu = bar
    }

    @objc func show() {
        if !test && NSApp.activationPolicy() != .regular { NSApp.setActivationPolicy(.regular) }
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        if !test { NSApp.activate(ignoringOtherApps: true) }
    }
    @objc func back() { web.goBack() }
    @objc func forward() { web.goForward() }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        show()
        return true
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        menu()
        let cfg = WKWebViewConfiguration()
        cfg.preferences.isElementFullscreenEnabled = true
        cfg.mediaTypesRequiringUserActionForPlayback = []
        if test { cfg.websiteDataStore = .nonPersistent() }
        cfg.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "macSettings")
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1140, height: 780), configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true
        window = NSWindow(contentRect: web.bounds, styleMask: [.titled,.closable,.miniaturizable,.resizable],
                          backing: .buffered, defer: false)
        window.delegate = self
        window.title = "Bili时光机"
        menuBar = MenuBar(self)
        window.contentMinSize = NSSize(width: 540, height: 480)
        window.isReleasedWhenClosed = false
        window.contentView = web
        window.center()
        if !test { window.setFrameAutosaveName("BiliMain") }
        loading.sizeToFit()
        loading.setFrameOrigin(NSPoint(x: (web.bounds.width - loading.frame.width)/2, y: web.bounds.height/2))
        web.addSubview(loading)
        if test {
            window.alphaValue = 0
            window.orderBack(nil)
            DispatchQueue.main.asyncAfter(deadline: .now()+45) { print("Self-test timeout"); exit(1) }
        } else if !silent { show() }

        service.executableURL = Bundle.main.resourceURL!.appendingPathComponent("Service/BiliService")
        service.arguments = test ? ["--self-test"] : []
        service.standardInput = lifetime
        service.standardOutput = output
        service.terminationHandler = { _ in
            DispatchQueue.main.async {
                if self.quitting {
                    NSApp.reply(toApplicationShouldTerminate: true)
                    return
                }
                self.message("本地服务已停止", "请确认旧版 Bili时光机已退出，端口 17861 可用，并检查缓存磁盘与文件权限。")
                NSApp.terminate(nil)
            }
        }
        do { try service.run() }
        catch { message("无法启动服务", error.localizedDescription); NSApp.terminate(nil); return }
        DispatchQueue.global().async {
            // Wait for this child to bind. Never connect to a pre-existing listener.
            let bytes = self.output.fileHandleForReading.availableData
            guard let line = String(data: bytes, encoding: .utf8),
                  let address = line.split(separator: " ").last,
                  let url = URL(string: String(address).trimmingCharacters(in: .whitespacesAndNewlines)),
                  url.scheme == "http", url.host == "127.0.0.1", url.port != nil else { return }
            DispatchQueue.main.async {
                self.origin = url
                self.menuBar.refresh()
                self.web.load(URLRequest(url: url.appendingPathComponent("/")))
            }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard service.isRunning else { return .terminateNow }
        guard let origin = origin else {
            message("服务正在启动", "请先完成可能出现的钥匙串访问提示，稍后重试。")
            return .terminateCancel
        }
        if quitting { return .terminateLater }
        quitting = true
        var req = URLRequest(url: origin.appendingPathComponent("api/shutdown"), timeoutInterval: 6)
        req.httpMethod = "POST"
        req.httpBody = Data("{}".utf8)
        req.setValue(origin.absoluteString, forHTTPHeaderField: "Origin")
        req.setValue("1", forHTTPHeaderField: "X-Shicang")
        URLSession.shared.dataTask(with: req) { _, response, _ in
            guard (response as? HTTPURLResponse)?.statusCode != 200 else { return }
            DispatchQueue.main.async {
                if self.service.isRunning {
                    self.quitting = false
                    sender.reply(toApplicationShouldTerminate: false)
                    self.show()
                    self.message("暂时无法退出", "请等待当前任务完成或在控制台停止扫描，然后再退出。")
                }
            }
        }.resume()
        return .terminateLater
    }

    func local(_ url: URL) -> Bool {
        url.scheme == "http" && url.host == "127.0.0.1" && url.port == origin?.port
    }

    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if !local(url) {
            decisionHandler(.cancel)
            if action.navigationType == .linkActivated, ["https","http"].contains(url.scheme) {
                NSWorkspace.shared.open(url)
            }
        } else if action.shouldPerformDownload {
            decisionHandler(.download)
        } else if action.targetFrame == nil {
            decisionHandler(.cancel)
            view.load(action.request)
        } else { decisionHandler(.allow) }
    }

    func webView(_ view: WKWebView, runJavaScriptConfirmPanelWithMessage text: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let box = NSAlert()
        box.messageText = text
        box.addButton(withTitle: "确定")
        box.addButton(withTitle: "取消").keyEquivalent = "\u{1b}"
        completionHandler(box.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ view: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let url = panel.url else { completionHandler(nil); return }
            let tmp = url.deletingLastPathComponent().appendingPathComponent(".\(UUID().uuidString).part")
            self.downloads[ObjectIdentifier(download)] = (tmp, url)
            completionHandler(tmp)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let (tmp, target) = downloads.removeValue(forKey: ObjectIdentifier(download)) else { return }
        do {
            if FileManager.default.fileExists(atPath: target.path) {
                _ = try FileManager.default.replaceItemAt(target, withItemAt: tmp)
            } else {
                try FileManager.default.moveItem(at: tmp, to: target)
            }
        } catch {
            message("保存失败", error.localizedDescription + "\n" + tmp.path)
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let (tmp, _) = downloads.removeValue(forKey: ObjectIdentifier(download)) {
            try? FileManager.default.removeItem(at: tmp)
            message("导出失败", error.localizedDescription)
        }
    }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        loading.removeFromSuperview()
        if test { selfTest(view) }
    }

    func selfTest(_ view: WKWebView) {
        let video = view.url?.path == "/demo/index.html"
        let script = video ? """
          const v = document.querySelector('video');
          await v.play();
          await wait(() => v.currentTime > .3 && v.videoWidth === 1280 && text('summary').includes('XML'));
          document.querySelectorAll('[data-part]')[1].click();
          await wait(() => v.currentSrc.includes('P002') && v.currentTime > .1 && text('summary').includes('ASS'));
          return 'AVC + XML + ASS OK';
        """ : """
          await wait(() => text('version') === 'v' + version && !document.getElementById('manageStorage').disabled);
          const s = await (await fetch('/api/state')).json();
          if (s.user || s.count !== 0 || s.version !== version) throw Error('Unexpected data');
          if (document.querySelectorAll('#sortRatios option').length !== 4) throw Error('Metrics missing');
          await wait(() => !document.getElementById('macPanel').hidden);
          const box = document.getElementById('hideDock'), login = document.getElementById('macLogin');
          if (!box.checked || login.checked || !document.getElementById('desktopPanel').hidden) throw Error('Settings defaults');
          for (const item of [box,login]) {
            const start = item.checked;
            item.click();
            await wait(() => !item.disabled && item.checked !== start);
            const prefs = await window.webkit.messageHandlers.macSettings.postMessage({});
            if (prefs[item.id] === start) throw Error('Preference not saved');
            item.click();
            await wait(() => !item.disabled && item.checked === start);
          }
          const db = await (await fetch('/archive.sqlite3')).arrayBuffer();
          if (new TextDecoder().decode(db.slice(0,15)) !== 'SQLite format 3') throw Error('Export failed');
          return 'dashboard + macOS settings + local API + empty database + SQLite export OK';
        """
        let setup = """
          const text = id => document.getElementById(id).innerText;
          async function wait(fn) {
            for (let i=0; i<100; i++) {
              if (fn()) return;
              await new Promise(resolve=>setTimeout(resolve,100));
            }
            throw Error('Timed out on '+fn.toString());
          }
        """
        view.callAsyncJavaScript(setup + script, arguments: ["version":Bundle.main.infoDictionary!["CFBundleShortVersionString"]!],
                                 in: nil, in: .page) { result in
            switch result {
            case .failure(let error): print(error as NSError); exit(1)
            case .success(let value):
                print(value)
                if video { NSApp.terminate(nil) }
                else { view.load(URLRequest(url: self.origin!.appendingPathComponent("demo/index.html"))) }
            }
        }
    }
}

let app = NSApplication.shared
let desktop = Desktop()
app.setActivationPolicy(desktop.test ? .prohibited : (desktop.silent ? .accessory : .regular))
app.delegate = desktop
app.run()
