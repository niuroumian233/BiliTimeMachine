// Run with MenuBar.swift and a disposable test service. Never accesses the real account.
import AppKit
import WebKit

final class Desktop: NSObject {
    let test = true
    var testHideDock = true
    var testLogin = false
    let origin: URL? = URL(string: CommandLine.arguments[1])
    let web = WKWebView()
    var windowOpened = false
    func show() { windowOpened = true }
    func local(_ url: URL) -> Bool { false }
    func message(_ title: String, _ text: String) { fatalError(title + text) }
}

func until(_ condition: () -> Bool) {
    let end = Date().addingTimeInterval(5)
    while !condition() && Date() < end { RunLoop.current.run(until: Date().addingTimeInterval(0.04)) }
    precondition(condition(), "Menu timed out")
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let desktop = Desktop()
let bar = MenuBar(desktop)
let menu = bar.menu
func has(_ text: String) -> Bool { menu.items.contains { $0.title.contains(text) } }
func enabled(_ name: String) -> Bool { menu.item(withTitle: name)?.isEnabled == true }
bar.menuWillOpen(menu)
until { has("监测中") && has("2.00 MB/s") }
precondition(enabled("暂停监测") && enabled("立即扫描") && has("下次扫描") && !has("未安排"))
bar.menuDidClose(menu)
bar.toggleMonitoring()
until { enabled("恢复监测") && has("未安排") }
bar.toggleMonitoring()
until { enabled("暂停监测") && has("监测中") }
bar.scanNow()
until { has("正在扫描") && !enabled("立即扫描") }
let missing = """
{"user":null,"cfg":{"enabled":true,"folders":[],"creators":[]},"busy":false,
"scanning":false,"path_available":true,"due":0,"transfer":null}
"""
bar.render(try JSONDecoder().decode(MenuState.self, from: Data(missing.utf8)))
precondition(has("未登录") && !enabled("暂停监测") && !enabled("立即扫描") && has("空闲"))
bar.openWindow()
precondition(desktop.windowOpened && enabled("打开缓存库") && enabled("退出 Bili时光机"))
print("Menu status, speed, scheduling, actions, busy and logged-out states OK")
