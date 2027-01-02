import AppKit
import ServiceManagement
import WebKit

// Decoding only the fields displayed by the menu keeps credentials and archive
// metadata out of the native status view.
struct MenuState: Decodable {
    struct Account: Decodable {}
    struct Source: Decodable {}
    struct Settings: Decodable {
        let enabled: Bool
        let folders, creators: [Source]
        var hasTargets: Bool { !folders.isEmpty || !creators.isEmpty }
    }
    struct Transfer: Decodable {
        let active: Bool
        let speed: Int
    }
    let user: Account?
    let cfg: Settings
    let busy, scanning, path_available: Bool
    let maintenance: String?
    let due: Double
    let transfer: Transfer?

    var status: String {
        if user == nil { return "未登录，请在主窗口扫码" }
        if maintenance != nil { return "正在维护缓存库" }
        if scanning { return cfg.enabled ? "正在扫描" : "正在扫描 · 自动监测已暂停" }
        if busy { return "正在更新归档" }
        if !cfg.hasTargets { return "未设置监测目标" }
        if !cfg.enabled { return "自动监测已暂停" }
        return path_available ? "监测中" : "主库不可写"
    }
    var next: String {
        guard user != nil, cfg.enabled, cfg.hasTargets else { return "未安排" }
        if !path_available { return "等待主库恢复" }
        if scanning { return "本轮结束后安排" }
        if due <= Date().timeIntervalSince1970 { return busy ? "等待当前任务结束" : "即将扫描" }
        let format = DateFormatter()
        format.dateFormat = "MM/dd HH:mm:ss"
        return format.string(from: Date(timeIntervalSince1970: due))
    }
    var speed: String {
        guard let t = transfer, t.active else { return "空闲" }
        let bytes = Double(t.speed)
        if bytes >= 1048576 { return String(format: "%.2f MB/s", bytes/1048576) }
        if bytes >= 1024 { return String(format: "%.1f KB/s", bytes/1024) }
        return "\(t.speed) B/s"
    }
}

final class MenuBar: NSObject, NSMenuDelegate {
    unowned let desktop: Desktop
    let menu = NSMenu()
    private var item: NSStatusItem?
    private let status = NSMenuItem(), speed = NSMenuItem(), next = NSMenuItem()
    private let scan = NSMenuItem(), pause = NSMenuItem(), catalog = NSMenuItem()
    private var timer: Timer?
    private var pending: URLSessionDataTask?
    private var generation = 0
    private var sending = false
    private var snapshot: MenuState?
    private let session = URLSession(configuration: .ephemeral)

    init(_ desktop: Desktop) {
        self.desktop = desktop
        super.init()
        menu.autoenablesItems = false
        menu.delegate = self
        menu.minimumWidth = 266
        func add(_ row: NSMenuItem, _ name: String, _ symbol: String, _ action: Selector? = nil) {
            row.title = name
            row.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)
            row.target = self
            row.action = action
            row.isEnabled = action != nil
            menu.addItem(row)
        }
        add(status, "正在连接…", "antenna.radiowaves.left.and.right")
        add(speed, "下载速度　—", "arrow.down.circle")
        add(next, "下次扫描　—", "clock")
        menu.addItem(.separator())
        add(scan, "立即扫描", "arrow.clockwise", #selector(scanNow))
        add(pause, "暂停监测", "pause.circle", #selector(toggleMonitoring))
        menu.addItem(.separator())
        add(catalog, "打开缓存库", "square.stack", #selector(openCatalog))
        add(NSMenuItem(), "打开主窗口", "macwindow", #selector(openWindow))
        menu.addItem(.separator())
        add(NSMenuItem(), "退出 Bili时光机", "power", #selector(quit))
        render(nil)
        if !desktop.test {
            let icon = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
            icon.button?.image = NSImage(systemSymbolName: "archivebox.fill", accessibilityDescription: "Bili时光机")
            icon.button?.image?.isTemplate = true
            icon.button?.toolTip = "Bili时光机"
            icon.menu = menu   // AppKit presents the same menu for either mouse button.
            item = icon
        }
    }

    func menuWillOpen(_ menu: NSMenu) {
        // While closed the menu doesn't poll. Don't offer stale actions on reopen.
        render(nil)
        status.title = "正在读取监测状态…"
        refresh()
        let poll = Timer(timeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
        timer?.invalidate()
        timer = poll
        RunLoop.main.add(poll, forMode: .common)
    }

    func menuDidClose(_ menu: NSMenu) {
        timer?.invalidate()
        timer = nil
    }

    func render(_ s: MenuState?) {
        snapshot = s
        status.title = s?.status ?? (desktop.origin == nil ? "正在连接…" : "本地服务暂时不可用")
        speed.title = "下载速度　" + (s?.speed ?? "—")
        next.title = "下次扫描　" + (s?.next ?? "—")
        catalog.isEnabled = desktop.origin != nil
        let enabled = s?.cfg.enabled == true
        pause.title = enabled ? "暂停监测" : "恢复监测"
        pause.image = NSImage(systemSymbolName: enabled ? "pause.circle" : "play.circle", accessibilityDescription: nil)
        pause.toolTip = "只改变自动扫描，当前下载与定期更新不受影响。"
        let ready = !sending && s?.user != nil && s?.cfg.hasTargets == true
        pause.isEnabled = ready && s?.maintenance == nil
        scan.isEnabled = ready && s?.busy == false && s?.path_available == true
    }

    func refresh() {
        guard let origin = desktop.origin, !sending, pending == nil else { return }
        let ticket = generation
        let req = URLRequest(url: origin.appendingPathComponent("api/state"), timeoutInterval: 4)
        let task = session.dataTask(with: req) { [weak self] data, response, _ in
            let state = data.flatMap { try? JSONDecoder().decode(MenuState.self, from: $0) }
            DispatchQueue.main.async {
                guard let self, self.generation == ticket else { return }
                self.pending = nil
                self.render(state)
            }
        }
        pending = task
        task.resume()
    }

    private func send(_ name: String, _ body: [String: Bool]) {
        guard let origin = desktop.origin, !sending else { return }
        generation += 1
        pending?.cancel()
        pending = nil
        sending = true
        render(snapshot)
        var req = URLRequest(url: origin.appendingPathComponent("api/" + name), timeoutInterval: 8)
        req.httpMethod = "POST"
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue(origin.absoluteString, forHTTPHeaderField: "Origin")
        req.setValue("1", forHTTPHeaderField: "X-Shicang")
        session.dataTask(with: req) { [weak self] data, response, _ in
            DispatchQueue.main.async {
                guard let self else { return }
                self.sending = false
                self.refresh()
                if (response as? HTTPURLResponse)?.statusCode != 200 {
                    let result = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
                    self.desktop.message("无法完成操作", result?["error"] as? String ?? "请检查本地服务是否正常运行。")
                } else if self.desktop.web.url?.path == "/" {
                    self.desktop.web.evaluateJavaScript("refresh().catch(runtimeDisconnected)")
                }
            }
        }.resume()
    }

    @objc func scanNow() {
        guard scan.isEnabled, let s = snapshot else { return }
        var history = false
        if !s.cfg.folders.isEmpty {
            NSApp.activate(ignoringOtherApps: true)
            let prompt = NSAlert()
            prompt.messageText = "本次也下载以前的收藏吗？"
            prompt.informativeText = "使用已保存的 \(s.cfg.folders.count) 个收藏夹。本次选择不改变自动扫描范围。包含历史收藏可能占用较多磁盘空间。"
            prompt.addButton(withTitle: "仅下载新增")
            prompt.addButton(withTitle: "包含历史收藏")
            prompt.addButton(withTitle: "取消").keyEquivalent = "\u{1b}"
            let choice = prompt.runModal()
            guard choice == .alertFirstButtonReturn || choice == .alertSecondButtonReturn else { return }
            history = choice == .alertSecondButtonReturn
        }
        send("scan", ["history": history])
    }

    @objc func toggleMonitoring() {
        guard pause.isEnabled, let s = snapshot else { return }
        send("monitoring", ["enabled": !s.cfg.enabled])
    }

    @objc func openWindow() { desktop.show() }
    @objc func openCatalog() { desktop.openCatalog() }
    @objc func quit() { NSApp.terminate(nil) }
}

// Only the bundled dashboard's main frame can reach these two native settings.
// The localhost HTTP API and archived player pages cannot register login items.
extension Desktop: WKScriptMessageHandlerWithReply, NSWindowDelegate {
    var loginItem: SMAppService {
        SMAppService.loginItem(identifier: Bundle.main.bundleIdentifier! + ".LoginItem")
    }
    var hideDock: Bool {
        get { test ? testHideDock : UserDefaults.standard.object(forKey: "HideDockOnClose") as? Bool ?? true }
        set {
            if test { testHideDock = newValue }
            else { UserDefaults.standard.set(newValue, forKey: "HideDockOnClose") }
        }
    }

    func windowWillClose(_ notification: Notification) {
        web.pauseAllMediaPlayback()
        if hideDock && !test { NSApp.setActivationPolicy(.accessory) }
    }

    func openCatalog() {
        show()
        guard let origin else { return }
        if web.url?.path == "/" {
            web.evaluateJavaScript("document.querySelector('dialog[open]') ? false : (location.hash = 'catalog')") {
                [weak self] result, _ in
                if result as? Bool == false {
                    self?.message("请先完成当前操作", "关闭主窗口中的对话框后，再打开缓存库。")
                }
            }
        } else {
            web.load(URLRequest(url: URL(string: "/#catalog", relativeTo: origin)!.absoluteURL))
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.name == "macSettings", message.webView === web, message.frameInfo.isMainFrame,
              let page = message.frameInfo.request.url, local(page), page.path == "/",
              let request = message.body as? [String: Any] else {
            replyHandler(nil, "来源无效")
            return
        }
        var warning = ""
        if request["openApproval"] as? Bool == true && !test {
            SMAppService.openSystemSettingsLoginItems()
        } else if !request.isEmpty {
            guard let key = request["key"] as? String, let enabled = request["enabled"] as? Bool,
                  ["hideDock", "macLogin"].contains(key) else {
                replyHandler(nil, "选项无效")
                return
            }
            if key == "hideDock" {
                hideDock = enabled
            } else if test {
                testLogin = enabled
            } else {
                let service = loginItem
                do {
                    if enabled {
                        if Bundle.main.bundleURL.path.hasPrefix("/Volumes/") ||
                           Bundle.main.bundleURL.path.contains("/AppTranslocation/") {
                            warning = "请将应用复制到「应用程序」，再从那里打开并开启登录项。"
                        } else if service.status != .enabled && service.status != .requiresApproval {
                            try service.register()
                        }
                    } else if service.status == .enabled || service.status == .requiresApproval {
                        try service.unregister()
                    }
                } catch {
                    warning = "无法更改登录项，请检查系统设置。" + error.localizedDescription
                }
            }
        }
        let state: SMAppService.Status = test ? (testLogin ? .enabled : .notRegistered) : loginItem.status
        let needsApproval = state == .requiresApproval
        if needsApproval { warning = "登录项尚未获准。请在系统设置中允许 Bili时光机，然后返回此窗口。" }
        // A fresh installation can report .notFound until its first registration.
        let helper = Bundle.main.bundleURL.appendingPathComponent("Contents/Library/LoginItems/BiliLogin.app")
        if state == .notFound && warning.isEmpty && Bundle(url: helper)?.executableURL == nil {
            warning = "未找到登录助手，请检查应用安装是否完整。"
        }
        replyHandler(["macLogin": state == .enabled || needsApproval, "hideDock": hideDock,
                      "approval": needsApproval || !warning.isEmpty, "warning": warning], nil)
    }
}
