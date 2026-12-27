// Offscreen integration test for the desktop Session, Scanout and TouchView.
// Compile using test-pq-appkit.py. Mouse events are delivered to this view only.
import AppKit

@main @MainActor
struct PQAppKit {
    static func main() throws {
        let args = CommandLine.arguments
        guard args.count == 4, ["nav", "plus"].contains(args[1]) else { exit(64) }
        let home = URL(fileURLWithPath: args[2], isDirectory: true)
        let resources = URL(fileURLWithPath: args[3], isDirectory: true)
        let fm = FileManager.default
        let vm = Session()
        // Refuse to launch if Foundation ignored the isolated home. Even an
        // otherwise normal restart must never open the existing desktop disk.
        guard home.lastPathComponent.hasPrefix("pq-swift-"),
              !fm.fileExists(atPath: vm.root.path),
              home.path == fm.homeDirectoryForCurrentUser.path,
              vm.root.path == home.appendingPathComponent(".miblab-desktop").path,
              Bundle.main.resourceURL?.resolvingSymlinksInPath().path == resources.path,
              !ProcessInfo.processInfo.environment.keys.contains(where: { $0.hasPrefix("MIBLAB_") })
        else { exit(65) }

        NSApplication.shared.setActivationPolicy(.prohibited)
        let bounds = NSRect(x: 0, y: 0, width: 1060, height: 580)
        let window = NSWindow(contentRect: bounds, styleMask: .borderless, backing: .buffered, defer: true)
        let view = TouchView(frame: bounds)
        view.imageScaling = .scaleProportionallyUpOrDown
        view.imageAlignment = .alignCenter
        window.contentView = view
        vm.screen = view
        var tap = ""
        view.sendGesture = { tap = $0 }

        func click(_ x: Int, _ y: Int) -> String {
            precondition(view.image?.size == NSSize(width: 800, height: 480))
            view.guestSize = view.image?.size
            // Map the center of a guest pixel into a letterboxed window.
            // TouchView does the inverse in the app's normal mouse handlers.
            let factor = 580.0 / 480
            let point = NSPoint(x: 530 + (Double(x) + 0.5 - 400) * factor,
                                y: 290 - (Double(y) + 0.5 - 240) * factor)
            func event(_ kind: NSEvent.EventType, _ time: Double) -> NSEvent {
                NSEvent.mouseEvent(with: kind, location: point, modifierFlags: [], timestamp: time,
                                   windowNumber: window.windowNumber, context: nil, eventNumber: 1,
                                   clickCount: 1, pressure: 1)!
            }
            tap = ""
            let time = ProcessInfo.processInfo.systemUptime
            view.mouseDown(with: event(.leftMouseDown, time))
            view.mouseUp(with: event(.leftMouseUp, time + 0.09))
            precondition(tap == String(format: "T%04d%04d%04d%04d", x, y, x, y))
            return tap
        }

        // A single request is outstanding at a time. Acknowledge by removing
        // it only after the view has published a frame or accepted the input.
        let request = home.appendingPathComponent("request")
        let response = home.appendingPathComponent("response.rgba")
        vm.unit = .ts
        vm.nav = args[1] == "nav"
        vm.run()
        var launch: URL?
        var lastSaving = false
        // Keep a hard guard for a stranded controller. Five valid Nav
        // sessions can exceed 20 minutes together. A new guest log is
        // the only event that renews the budget.
        let clock = ProcessInfo.processInfo
        var limit = clock.systemUptime + 1200
        while clock.systemUptime < limit {
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            if lastSaving != vm.savingRadio {
                lastSaving = vm.savingRadio
                print("Radio save wait", lastSaving)
                fflush(stdout)
            }
            if vm.phase == .failed {
                print("Session failed", vm.failure.suffix(256))
                exit(2)
            }
            if let log = vm.log, log != launch {
                guard let task = vm.task, let env = task.environment,
                      env["MIBLAB_PQ_NATIVE_AUDIO"] == nil, env["MIBLAB_PQ_EDMA_IRQ"] == nil,
                      env["MIBLAB_DESKTOP_WORK"] == vm.root.appendingPathComponent("work").path,
                      task.arguments?.suffix(2) == ["desktop.py", vm.system]
                else { exit(66) }
                launch = log
                limit = clock.systemUptime + 1200
                print("Launch", log.path)
                fflush(stdout)
            }
            if vm.phase == .idle && vm.task == nil {
                print("Stopped", vm.system)
                return
            }
            guard vm.ready, let stage = vm.stage, fm.fileExists(atPath: request.path) else { continue }
            guard stage.path.hasPrefix(vm.root.path + "/work/") else { exit(67) }
            let cmd = try String(contentsOf: request, encoding: .utf8)
            let words = cmd.split(separator: " ")
            var next: Session.Next?
            switch words.first {
            case "capture":
                guard let image = view.image?.cgImage(forProposedRect: nil, context: nil, hints: nil),
                      image.width == 800, image.height == 480, image.bitsPerPixel == 32,
                      image.bytesPerRow == 3200, let bytes = image.dataProvider?.data
                else { exit(68) }
                try (bytes as Data).write(to: response, options: .atomic)
            case "tap":
                guard words.count == 3, let x = Int(words[1]), let y = Int(words[2]),
                      (0..<800).contains(x), (0..<480).contains(y) else { exit(69) }
                let code = click(x, y)
                guard vm.queue(code) else { continue }
                print("Mouse", code)
            case "menu", "radio":
                guard let id = vm.keys.first(where: { $0.0.lowercased() == cmd })?.1 else { exit(70) }
                guard vm.queue(String(id)) else { continue }
                print("Button", id)
            case "restart": next = .reboot
            case "stop": next = .home
            default: exit(71)
            }
            try fm.removeItem(at: request)
            fflush(stdout)
            if let next { vm.stop(next) }
        }
        print("Controller time limit reached", launch?.lastPathComponent ?? "before launch")
        fflush(stdout)
        vm.stop(.home)
        let end = Date().addingTimeInterval(195)
        while vm.task != nil && Date() < end {
            RunLoop.main.run(until: Date().addingTimeInterval(0.1))
        }
        exit(72)
    }
}
