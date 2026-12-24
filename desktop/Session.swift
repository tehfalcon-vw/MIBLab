import UniformTypeIdentifiers
import SwiftUI
import AppKit

enum Unit: String, CaseIterable, Identifiable {
    case ts, delphi, vw, audi
    var id: String { rawValue }
    var standard: Bool { self == .ts || self == .delphi }
    var name: String {
        switch self {
        case .ts: return "VW Technisat-PQ"
        case .delphi: return "VW Delphi"
        case .vw: return "VW Harman"
        case .audi: return "Audi Harman"
        }
    }
    var train: String {
        switch self {
        case .ts: return "P0478T"
        case .delphi: return "P0867D"
        case .vw: return "MU1126"
        case .audi: return "K3345"
        }
    }

}

@MainActor final class Session: NSObject, ObservableObject {
    enum Phase: String { case idle = "Choose a system", starting = "Starting QNX", live = "Running", saving = "Saving profile", failed = "Session stopped" }
    enum Next { case home, reboot, reset, exit }
    @Published var unit = Unit.ts
    @Published var nav = false
    @Published var phase = Phase.idle
    weak var screen: NSImageView?
    var image: NSImage? { didSet { screen?.image = image } }
    @Published var media = [String:URL]()
    @Published var attached = Set<String>()
    @Published var writable = Set<String>()
    @Published var canEnabled = false
    @Published var dataset = ""
    @Published var canStatus = ""
    @Published var failure = ""
    @Published var busy = false
    @Published var showCoding = false
    @Published var showReset = false
    @Published var records = [String:String]()
    @Published var editPage = "coding"
    func edit(_ key:String) {
        editPage = key
        showCoding = true
    }
    @Published var stage: URL?
    var task: Process?
    var pending: Next?
    var options = [String]()
    var frames = Scanout()
    var displayTimer: Timer?
    var quitSent = false
    var log: URL?
    var timer: Timer?
    let fm = FileManager.default
    let root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".miblab-desktop")
    var system: String { unit.id + (unit.standard ? (nav ? "-nav" : "-plus") : "") }
    var ready: Bool { phase == .live && !busy }
    var changeable: Bool { phase == .live || phase == .failed || phase == .idle }
    var keys: [(String,Int)] {
        unit == .audi ?
        [("Menu",8),("Radio",1),("Media",2),("Sound",20),("Car",7),("Service",21),("GEM",22),("◀",13),("OK",9),("▶",14),("Back",15)] :
        [("Radio",1),("Media",2),("Phone",3),("Nav",5),("Car",7),("Menu",8),("Sound",20),("Setup",16),("Service",21),("Back",15)]
    }
    func run() {
        guard task == nil else { return }
        phase = .starting
        records = [:]; stage = nil; frames = Scanout(); image = nil; pending = nil; quitSent = false; failure = ""; busy = false
        do {
            let resources = Bundle.main.resourceURL!
            let backend = resources.appendingPathComponent("Backend")
            let directory = root.appendingPathComponent("logs")
            try fm.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let output = directory.appendingPathComponent(system + "-" + UUID().uuidString + ".log")
            log = output
            try Data().write(to: output, options: .withoutOverwriting)
            let handle = try FileHandle(forWritingTo: output)
            defer { try? handle.close() }
            let child = Process()
            child.executableURL = URL(fileURLWithPath: "/usr/bin/sandbox-exec")
            child.currentDirectoryURL = backend
            var args = ["-p","(version 1)(allow default)(deny network*)",resources.appendingPathComponent("Runtime/bin/python3").path,"-B","-E","-S","-u","desktop.py",system]
            args += options
            options = []
            for (slot,path) in media { args += ["--" + slot,path.path] }
            for slot in attached { args += ["--attach-media",slot] }
            for slot in writable { args += ["--writable",slot] }
            canStatus = ""; dataset = ""
            child.arguments = args
            var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("MIBLAB_") || $0.key == "MIBLAB_ANGLE" }
            env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
            env["MIBLAB_PREBUILT"] = resources.appendingPathComponent("Prebuilt").path
            env["MIBLAB_ANGLE"] = resources.appendingPathComponent("Angle").path
            env["MIBLAB_DESKTOP_WORK"] = root.appendingPathComponent("work").path
            child.environment = env
            child.standardOutput = handle; child.standardError = handle
            child.standardInput = FileHandle.nullDevice
            child.terminationHandler = { [weak self] proc in
                DispatchQueue.main.async { self?.finished(proc) }
            }
            try child.run()
            task = child
            let refresh = Timer(timeInterval: 1.0/60, target:self, selector:#selector(refreshFrame), userInfo:nil, repeats:true)
            displayTimer = refresh
            RunLoop.main.add(refresh, forMode:.common)
            timer = Timer.scheduledTimer(timeInterval: 0.05, target:self, selector:#selector(poll), userInfo:nil, repeats:true)
        } catch { phase = .failed; failure = error.localizedDescription }
    }
    func readLog() -> String {
        guard let log, let data = try? Data(contentsOf: log) else { return "" }
        return String(decoding: data, as: UTF8.self)
    }
    @objc func refreshFrame() {
        guard let stage, phase == .starting || phase == .live else { return }
        if let frame = frames.next(in:stage) { image = frame }
    }
    @objc func poll() {
        if stage == nil {
            for line in readLog().split(separator:"\n") {
                if line.hasPrefix("ODIS ") { dataset = String(line) }
                if line.hasPrefix("Record ") {
                    let parts = line.split(separator:" ")
                    if parts.count == 3 { records[String(parts[1])] = String(parts[2]) }
                }
                if line.hasPrefix("Evidence ") {
                    let url = URL(fileURLWithPath: String(line.dropFirst(9)))
                    stage = unit == .delphi ? url.appendingPathComponent("baseline") : url
                    break
                }
            }
        }
        guard let folder = stage else { return }
        let canFlag = folder.appendingPathComponent("can.enabled")
        if canEnabled && !fm.fileExists(atPath:canFlag.path) {
            try? Data().write(to:canFlag,options:.withoutOverwriting)
        } else if !canEnabled && fm.fileExists(atPath:canFlag.path) {
            try? fm.removeItem(at:canFlag)
            try? fm.removeItem(at:folder.appendingPathComponent("can.status"))
            canStatus = ""
        }
        if canEnabled, let status = try? String(contentsOf:folder.appendingPathComponent("can.status"),encoding:.utf8), status != canStatus { canStatus = status }
        let closing = folder.appendingPathComponent("closing")
        if pending != nil && !fm.fileExists(atPath:closing.path) {
            try? Data().write(to:closing, options:.withoutOverwriting)
        }
        let queued = fm.fileExists(atPath:folder.appendingPathComponent("key.txt").path)
        if busy != queued { busy = queued }
        if fm.fileExists(atPath:folder.appendingPathComponent("live.ready").path) {
            if pending != nil && !quitSent && !busy { quitSent = queue("quit") }
            else if phase == .starting && image != nil { phase = .live }
        }
    }
    @discardableResult func queue(_ code: String) -> Bool {
        guard let folder = stage, !busy, ready || code == "quit" else { return false }
        let tmp = folder.appendingPathComponent("." + UUID().uuidString)
        defer { try? fm.removeItem(at:tmp) }
        do {
            try Data((code + "\n").utf8).write(to:tmp, options:.withoutOverwriting)
            try fm.linkItem(at:tmp,to:folder.appendingPathComponent("key.txt"))
            busy = true
            return true
        } catch { return false }
    }
    func stop(_ next: Next, args: [String] = []) {
        if phase == .saving && next != .exit { return }
        pending = next; options = args
        if task == nil { transition(); return }
        phase = .saving; poll()
    }
    func finished(_ proc: Process) {
        guard task === proc else { return }
        displayTimer?.invalidate(); displayTimer = nil
        timer?.invalidate(); timer = nil; task = nil
        let text = readLog()
        if pending == .exit {
            if quitSent && !text.contains("Saved QNX4") {
                let alert = NSAlert()
                alert.messageText = "Disk save could not be confirmed"
                alert.informativeText = "Check the launch log before using this profile or removable disk again."
                alert.addButton(withTitle:"Open log")
                alert.addButton(withTitle:"Close")
                if alert.runModal() == .alertFirstButtonReturn, let log { NSWorkspace.shared.open(log) }
            }
            transition(); return
        }
        guard pending != nil, quitSent, text.contains("Saved QNX4") || pending == .reset else {
            failure = String(text.suffix(620))
            if pending != nil && quitSent { failure = "Disk save was not confirmed. Check the launch log before reusing the disks.\n" + failure }
            options = []; pending = nil; phase = .failed; return
        }
        transition()
    }
    func transition() {
        let next = pending; pending = nil
        if next == .exit { NSApp.reply(toApplicationShouldTerminate:true); return }
        if next == .home { stage = nil; phase = .idle; image = nil; media = [:]; attached = []; writable = []; canEnabled = false; dataset = ""; records = [:]; return }
        if next == .reset { media = [:]; attached = []; writable = []; canEnabled = false; dataset = ""; options = ["--reset"]; records = [:] }
        run()
    }
    func writeDataset() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.xml]
        panel.prompt = "Inspect dataset"
        panel.message = "Choose an ODIS XML for address 005F. Only this virtual unit will be changed."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let alert = NSAlert()
        do {
            let res = Bundle.main.resourceURL!
            let inspect = Process()
            inspect.executableURL = URL(fileURLWithPath:"/usr/bin/sandbox-exec")
            inspect.currentDirectoryURL = res.appendingPathComponent("Backend")
            inspect.arguments = ["-p","(version 1)(allow default)(deny network*)",res.appendingPathComponent("Runtime/bin/python3").path,"-B","-E","-S","-m","shims.odis",url.path]
            let result = Pipe()
            inspect.standardOutput = result
            inspect.standardError = FileHandle.nullDevice
            try inspect.run()
            let output = String(decoding:result.fileHandleForReading.readDataToEndOfFile(),as:UTF8.self)
            inspect.waitUntilExit()
            guard inspect.terminationStatus == 0 else {
                alert.messageText = "Could not read this dataset"
                alert.informativeText = output
                alert.runModal(); return
            }
            alert.messageText = "Write 5F parameters to " + unit.name + "?"
            alert.informativeText = output + "\nOnly matching addresses are replaced. The firmware may reject languages missing from this release. Stored blocks without a controller have no HMI effect."
            alert.addButton(withTitle:"Write and restart")
            alert.addButton(withTitle:"Cancel")
            if alert.runModal() == .alertFirstButtonReturn { stop(.reboot,args:["--odis",url.path]) }
        } catch {
            alert.messageText = error.localizedDescription
            alert.runModal()
        }
    }
    func clearDataset() {
        let alert = NSAlert()
        alert.messageText = "Remove all ODIS parameter overrides?"
        alert.informativeText = "The selected VM will restart. Coding, adaptations and installed apps will be preserved."
        alert.addButton(withTitle:"Remove and restart")
        alert.addButton(withTitle:"Cancel")
        if alert.runModal() == .alertFirstButtonReturn { stop(.reboot,args:["--clear-odis"]) }
    }
    func browse(_ slot:String, device:Bool = false, write:Bool = false) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = slot != "install"
        panel.prompt = slot == "install" ? "Install and restart" : (phase == .idle ? "Mount" : "Mount and restart")
        panel.message = slot == "install" ? "Select a trusted folder containing apps or startup.d. Guest startup scripts will run at boot." : "Select a mounted USB or SD package, archive or image. The guest receives a read-only package inventory at boot."
        if device {
            panel.message = "The guest can read the entire selected external partition or raw image. Select a dedicated USB or SD package volume or an .img or .raw file. Writes to the source are disabled."
        }
        if write {
            panel.canChooseFiles = false
            panel.prompt = "Use writable disk"
            panel.message = "Choose a folder on the USB drive or SD card. MIBLab creates or updates MIBLab-\(slot).qnx4 (16 MiB). Guest files are stored inside this disk. Wait for shutdown before disconnecting."
        }
        guard panel.runModal() == .OK, let path = panel.url else { return }
        if write { writable.insert(slot) } else { writable.remove(slot) }
        if slot == "install" { stop(.reboot,args:["--install",path.path]); return }
        if device { attached.insert(slot) } else { attached.remove(slot) }
        media[slot] = path
        if phase != .idle { stop(.reboot) }
    }
    func eject(_ slot:String) {
        attached.remove(slot)
        writable.remove(slot)
        media.removeValue(forKey:slot)
        if phase != .idle { stop(.reboot) }
    }
}

// The host GL plugin atomically renames complete top-down RGBA buffers.
// Follow sequential slots, then detect replacements of the final rolling slot.
struct Scanout {
    private var slot = 0
    private var previous: (ino_t, Int, Int)?
    mutating func next(in folder: URL) -> NSImage? {
        func path(_ n: Int) -> String {
            folder.appendingPathComponent(String(format:"frame-%05d.rgba",n)).path
        }
        while FileManager.default.fileExists(atPath:path(slot+1)) { slot += 1 }
        let file = path(slot)
        var info = stat()
        guard stat(file,&info) == 0 else { return nil }
        let stamp = (info.st_ino, info.st_mtimespec.tv_sec, info.st_mtimespec.tv_nsec)
        if let previous, previous == stamp { return nil }
        let size: (Int,Int)
        switch info.st_size {
        case 1536000: size = (800,480)
        case 1966080: size = (1024,480)
        case 3276800: size = (1280,640)
        default: return nil
        }
        let (w,h) = size
        guard let data = try? Data(contentsOf:URL(fileURLWithPath:file),options:.mappedIfSafe),
              data.count == w*h*4, let provider = CGDataProvider(data:data as CFData),
              let cg = CGImage(width:w,height:h,bitsPerComponent:8,bitsPerPixel:32,
                  bytesPerRow:w*4,space:CGColorSpace(name:CGColorSpace.sRGB)!,
                  bitmapInfo:CGBitmapInfo(rawValue:CGImageAlphaInfo.last.rawValue),
                  provider:provider,decode:nil,shouldInterpolate:true,intent:.defaultIntent)
        else { return nil }
        previous = stamp
        return NSImage(cgImage:cg,size:NSSize(width:w,height:h))
    }
}
