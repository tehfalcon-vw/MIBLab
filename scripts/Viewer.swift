// Offline AppKit viewer for the QEMU plugin's last complete pbuffer.
import AppKit

final class TouchView: NSImageView {
    // Raw desktop images carry guest dimensions in size. AppKit can
    // rasterize their representations at Retina scale during display.
    var guestSize: NSSize?
    var sendGesture: ((String) -> Void)?
    private var start: NSPoint?
    private var pressedAt = 0.0

    // NSEvent positions are in window points. Use the actual bitmap dimensions
    // and the centered aspect-fit rectangle, including the MMX letterbox.
    static func pixel(_ point: NSPoint, bounds: NSRect, width: Int, height: Int,
                      clamp: Bool = false) -> NSPoint? {
        guard width > 0, height > 0, bounds.width > 0, bounds.height > 0 else { return nil }
        let scale = min(bounds.width / CGFloat(width), bounds.height / CGFloat(height))
        let x = (point.x - bounds.midX) / scale + CGFloat(width) / 2
        let y = (bounds.midY - point.y) / scale + CGFloat(height) / 2
        guard clamp || (x >= 0 && y >= 0 && x < CGFloat(width) && y < CGFloat(height)) else { return nil }
        return NSPoint(x: max(0, min(floor(x), CGFloat(width - 1))),
                       y: max(0, min(floor(y), CGFloat(height - 1))))
    }
    func position(_ event: NSEvent, clamp: Bool = false) -> NSPoint? {
        guard let image else { return nil }
        let size = guestSize ?? image.size
        var p = convert(event.locationInWindow, from: nil)
        if isFlipped { p.y = bounds.minY + bounds.maxY - p.y }
        return Self.pixel(p, bounds: bounds, width: Int(size.width), height: Int(size.height), clamp: clamp)
    }
    override func mouseDown(with event: NSEvent) {
        pressedAt = event.timestamp
        start = isEnabled ? position(event) : nil
    }
    override func mouseUp(with event: NSEvent) {
        defer { start = nil }
        guard let a = start, var b = position(event, clamp: true) else { return }
        if hypot(a.x - b.x, a.y - b.y) < 8 { b = a }
        let kind = a == b && event.timestamp - pressedAt >= 0.5 ? "H" : "T"
        sendGesture?(String(format: kind + "%04d%04d%04d%04d", Int(a.x), Int(a.y), Int(b.x), Int(b.y)))
    }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class Viewer: NSObject, NSWindowDelegate {
    let folder: URL
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 832, height: 568),
                          styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
    let picture = TouchView()
    let status = NSTextField(labelWithString: "Waiting for QNX")
    let fm = FileManager.default
    var buttons: [NSButton] = []
    var last: Date?
    var ready = false

    init(folder: URL) {
        self.folder = folder
        super.init()
        window.delegate = self
        window.title = "MIBLab  /  " + CommandLine.arguments[2]
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = .black
        picture.frame = NSRect(x: 16, y: 72, width: 800, height: 480)
        picture.imageAlignment = .alignCenter
        picture.sendGesture = { [weak self] code in
            guard let self = self, self.ready else { return }
            self.queue(code)
            self.refresh()
        }
        picture.imageScaling = .scaleProportionallyUpOrDown
        window.contentView?.addSubview(picture)
        let row = NSStackView()
        row.orientation = .horizontal
        row.spacing = 6
        row.distribution = .fillEqually
        row.frame = NSRect(x: 16, y: 34, width: 800, height: 30)
        let controls = CommandLine.arguments[2].contains("Audi") ?
            [("Menu",8),("Radio",1),("Media",2),("Sound",20),("Car",7),("Service",21),("GEM",22),
             ("◀",13),("OK",9),("▶",14),("Back",15)] :
            [("Radio",1),("Media",2),("Phone",3),("Nav",5),
                              ("Car",7),("Menu",8),("Sound",20),("Setup",16),("Service",21),("Back",15)]
        for (title, code) in controls {
            let button = NSButton(title: title, target: self, action: #selector(press(_:)))
            button.font = .systemFont(ofSize: 12)
            button.tag = code
            button.bezelStyle = .rounded
            row.addArrangedSubview(button)
            buttons.append(button)
        }
        window.contentView?.addSubview(row)
        status.frame = NSRect(x: 20, y: 8, width: 790, height: 18)
        status.textColor = .secondaryLabelColor
        status.font = .systemFont(ofSize: 12)
        window.contentView?.addSubview(status)
        window.center()
        window.makeKeyAndOrderFront(nil)
        refresh()
        Timer.scheduledTimer(timeInterval: 0.15, target: self, selector: #selector(refresh),
                             userInfo: nil, repeats: true)
    }
    func file(_ name: String) -> URL { folder.appendingPathComponent(name) }
    func has(_ name: String) -> Bool { fm.fileExists(atPath: file(name).path) }

    func queue(_ code: String) {
        let temp = file(".button-" + UUID().uuidString)
        defer { try? fm.removeItem(at: temp) }
        do {
            try Data((code + "\n").utf8).write(to: temp, options: .withoutOverwriting)
            try fm.linkItem(at: temp, to: file("key.txt"))
        } catch {
            NSSound.beep()
        }
    }
    @objc func press(_ button: NSButton) {
        if ready { queue(String(button.tag)) }
        refresh()
    }
    @objc func refresh() {
        let path = file("live.png")
        if let date = try? path.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate,
           last != date, let data = try? Data(contentsOf: path), let img = NSImage(data: data) {
            picture.image = img
            last = date
        }
        let ended = has("summary.json")
        let busy = has("key.txt")
        ready = !ended && has("live.ready") && !busy && picture.image != nil
        picture.isEnabled = ready
        for button in buttons { button.isEnabled = ready }
        let instructions = CommandLine.arguments[2].contains("Audi") ?
            "Live  ·  Click a menu item or drag one step  ·  Use ◀ ▶ and OK for lists  ·  Close to quit" :
            "Live  ·  Click to tap or drag to swipe  ·  Close to end the session"
        status.stringValue = ended ? "Session ended" : busy ? "Input queued" : ready ? instructions : "Waiting for the guest key panel"
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if !has("summary.json") && has("key.txt") {
            status.stringValue = "Wait for the pending input, then close again"
            return false
        }
        return true
    }
    func windowWillClose(_ notification: Notification) {
        if !has("summary.json") { queue("quit") }
        NSApp.terminate(nil)
    }
}
#if !TOUCH_TEST
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let viewer = Viewer(folder: URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true))
app.activate(ignoringOtherApps: true)
app.run()
#endif
