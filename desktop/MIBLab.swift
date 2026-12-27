import SwiftUI
import AppKit

@MainActor final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let session = Session()
    var window: NSWindow!
    func applicationDidFinishLaunching(_ notification: Notification) {
        window = NSWindow(contentRect: NSRect(x:0,y:0,width:1040,height:730),
                          styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView],
                          backing:.buffered,defer:false)
        window.title = "MIBLab"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named:.darkAqua)
        window.delegate = self
        window.contentView = NSHostingView(rootView: Dashboard(vm:session))
        window.setContentSize(NSSize(width:1040,height:730))
        window.contentMinSize = NSSize(width:920,height:620)
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool { NSApp.terminate(nil); return false }
    func applicationShouldTerminate(_ sender:NSApplication) -> NSApplication.TerminateReply {
        guard session.task != nil else { return .terminateNow }
        session.stop(.exit)
        return .terminateLater
    }
}

@main struct MIBLab: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var delegate
    var body: some Scene { Settings { EmptyView() }.commands {
        CommandGroup(replacing:.newItem) {}
        CommandGroup(replacing:.appSettings) {}
    } }
}

struct Display: NSViewRepresentable {
    @ObservedObject var vm: Session
    func makeNSView(context: Context) -> TouchView {
        let view = TouchView()
        view.imageScaling = .scaleProportionallyUpOrDown
        view.imageAlignment = .alignCenter
        view.setContentCompressionResistancePriority(.defaultLow, for:.horizontal)
        view.setContentCompressionResistancePriority(.defaultLow, for:.vertical)
        view.sendGesture = { [weak vm] code in vm?.queue(code) }
        return view
    }
    func updateNSView(_ view: TouchView, context: Context) {
        vm.screen = view
        view.guestSize = vm.image?.size
        view.image = vm.image
        view.isEnabled = vm.ready
    }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView:TouchView, context:Context) -> CGSize? {
        proposal.replacingUnspecifiedDimensions()
    }
}

let ice = Color(red:0.32,green:0.78,blue:1)
struct Dashboard: View {
    @ObservedObject var vm: Session
    var body: some View {
        VStack(spacing:0) {
            HStack(spacing:8) {
                if vm.phase != .idle {
                    Button { vm.stop(.home) } label: { Image(systemName:"chevron.left") }
                        .help("Save and return to systems").disabled(vm.phase == .saving)
                }
                Text(vm.phase == .idle ? "MIBLab" : vm.unit.name).font(.headline)
                if vm.phase != .idle { Text(vm.unit.standard ? (vm.nav ? "Nav" : "Plus") : vm.unit.train).foregroundStyle(.secondary) }
                Spacer()
                HStack(spacing:6) {
                    ForEach(["sd1","sd2","usb"],id:\.self) { slot in
                        Menu {
                            if !vm.writable.contains(slot) && !vm.attached.contains(slot) {
                                Button(vm.media[slot] == nil ? "Inspect or mount…" : "Inspect or replace…") { vm.browse(slot) }
                            }
                            if vm.media[slot] == nil {
                                Button("Mount writable QNX4 disk…") { vm.browse(slot,write:true) }
                                Button("Attach entire device read-only…") { vm.browse(slot,device:true) }
                            }
                            if let url = vm.media[slot] {
                                Button("Eject " + url.lastPathComponent) { vm.eject(slot) }
                            }
                        } label: {
                            Label(slot.uppercased() + (vm.media[slot] == nil ? "" : " •"),systemImage:slot == "usb" ? "externaldrive" : "sdcard")
                        }.disabled(vm.inspectingMedia || !vm.mediaMessage.isEmpty || !vm.changeable).fixedSize().help(vm.media[slot]?.path ?? "Mount a read-only update package")
                    }
                    if vm.phase != .idle {
                        Divider().frame(height:20)
                        Menu {
                            if !vm.dataset.isEmpty { Text(vm.dataset) }
                            Button("Write ODIS XML…") { vm.writeDataset() }.disabled(!vm.ready)
                            Button("Remove dataset…") { vm.clearDataset() }.disabled(vm.dataset.isEmpty)
                        } label: { Text(vm.dataset.isEmpty ? "Load Dataset" : "Load Dataset •") }
                        .fixedSize()
                        Button("Long coding") { vm.edit("coding") }
                        Button("Adaptations") { vm.edit("adaptation") }
                        ViewThatFits(in:.horizontal) {
                            actions.fixedSize()
                            actions.labelStyle(.iconOnly).fixedSize()
                        }
                    }
                }.disabled(!vm.changeable)
                if vm.phase != .idle {
                    Menu {
                        Button("Install apps or startup scripts…") { vm.browse("install") }.disabled(!vm.ready)
                        Button("Show session files") { if let url = vm.stage { NSWorkspace.shared.open(url) } }.disabled(vm.stage == nil)
                        Button("Open launch log") { if let url = vm.log { NSWorkspace.shared.open(url) } }
                    } label:{ Image(systemName:"ellipsis.circle") }.fixedSize()
                }
            }.padding(.horizontal,22).frame(height:54)
            Divider()
            if vm.phase == .idle { selector } else { console }
            Divider()
            HStack {
                Circle().fill(vm.phase == .failed ? Color.orange : vm.phase == .live ? Color.mint : ice).frame(width:7,height:7)
                Text(vm.phase == .idle ? "Offline  ·  QEMU ARM" : vm.phase.rawValue)
                if vm.phase == .live { Text(vm.records.isEmpty ? "Default configuration" : "Custom configuration") }
                Toggle("Connect Can-Bus",isOn:$vm.canEnabled).toggleStyle(.switch).controlSize(.small)
                    .disabled(!vm.changeable).help("Listen for supported wheel controls using a CANable 2 USB adapter on an isolated bench.")
                if vm.canEnabled { Text(vm.canStatus.isEmpty ? (vm.phase == .idle ? "On boot" : "Connecting…") : vm.canStatus) }
                Spacer()
                ForEach(vm.media.keys.sorted(), id:\.self) { slot in
                    Text(slot.uppercased() + (vm.writable.contains(slot) ? " (RW)  " : vm.attached.contains(slot) ? " (device)  " : "  ") + (vm.media[slot]?.lastPathComponent ?? "")).lineLimit(1).truncationMode(.middle)
                }
                if !vm.mediaMessage.isEmpty { Text(vm.mediaMessage) } else if vm.inspectingMedia { Text("Inspecting package…") } else if vm.media.isEmpty { Text(vm.phase == .idle ? "No media mounted" : "Click to tap  ·  Drag to swipe") }
            }.font(.caption).foregroundStyle(.secondary).padding(.horizontal,22).frame(height:34)
            Text("developed by Teh Falcon")
                .font(.caption2).foregroundStyle(.secondary)
                .frame(maxWidth:.infinity).padding(.bottom,8)
        }.background(Color(red:0.073,green:0.087,blue:0.11).ignoresSafeArea())
        .alert("Reset " + vm.unit.name + "?",isPresented:$vm.showReset) {
            Button("Cancel",role:.cancel) {}
            Button("Reset and boot",role:.destructive) { vm.stop(.reset) }
        } message: { Text("Delete the " + vm.system + " app profile, including installed mods, startup scripts, coding and settings. Media will be ejected. Firmware and other profiles stay intact.") }
        .sheet(isPresented:$vm.showCoding) { CodingPanel(vm:vm) }
    }
    var selector: some View {
        VStack(alignment:.leading,spacing:24) {
            Spacer()
            Text("Choose a system").font(.system(size:34,weight:.semibold))
            HStack(alignment:.top, spacing:24) {
                ForEach([true,false],id:\.self) { standard in
                    VStack(alignment:.leading,spacing:12) {
                        Text(standard ? "MIB2 · STANDARD" : "MIB2 · HIGH").font(.caption.weight(.bold)).tracking(1.5).foregroundStyle(.secondary)
                        ForEach(Unit.allCases.filter{$0.standard == standard}) { u in
                            Button { vm.unit = u } label: {
                                HStack(spacing:14) {
                                    Image(systemName:u == .audi ? "dial.medium" : "car.side")
                                        .font(.system(size:24)).frame(width:42,height:42).foregroundStyle(vm.unit == u ? ice : Color.secondary)
                                    VStack(alignment:.leading,spacing:7) {
                                        Text(u.name).font(.system(size:18,weight:.semibold))
                                        Text(u.train + (u.standard ? "  ·  800 × 480" : u == .vw ? "  ·  1280 × 640" : "  ·  1024 × 480")).font(.system(.callout, design:.monospaced)).foregroundStyle(.secondary)
                                    }
                                    Spacer()
                                    Image(systemName:vm.unit == u ? "checkmark.circle.fill" : "circle").foregroundStyle(vm.unit == u ? ice : Color.secondary)
                                }.padding(16).frame(height:94)
                                .background(RoundedRectangle(cornerRadius:14).fill(vm.unit == u ? ice.opacity(0.12) : Color.white.opacity(0.055)))
                                .overlay(RoundedRectangle(cornerRadius:14).stroke(vm.unit == u ? ice : .white.opacity(0.1),lineWidth:1.5))
                                .contentShape(Rectangle())
                            }.buttonStyle(.plain)
                        }
                    }
                }
            }
            HStack {
                if vm.unit.standard {
                    Picker("Variant", selection:$vm.nav) { Text("Plus").tag(false); Text("Nav").tag(true) }.pickerStyle(.segmented).frame(width:225)
                } else { Text("MMX2  ·  " + (vm.unit == .audi ? "Audi MMI" : "Volkswagen")).foregroundStyle(.secondary) }
                Spacer()
                Button { vm.run() } label: { Label("Boot " + vm.unit.name,systemImage:"play.fill").frame(minWidth:175) }
                    .controlSize(.large).buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
            }
            Spacer()
        }.frame(maxWidth:860).padding(.horizontal,48).frame(maxWidth:.infinity)
    }
    var actions: some View {
        HStack(spacing:6) {
            Button { vm.stop(.reboot) } label: { Label("Restart",systemImage:"arrow.clockwise") }.help("Restart")
            Button { vm.showReset = true } label: { Label("Reset",systemImage:"trash") }.help("Reset")
        }
    }
    var console: some View {
        VStack(spacing:14) {
            ZStack {
                Color.black
                if vm.phase == .live { Display(vm:vm) }
                else if vm.phase == .failed {
                    VStack(spacing:14) {
                        Text("Couldn’t complete this session").font(.title2)
                        Text(vm.failure).font(.system(.caption,design:.monospaced)).textSelection(.enabled).frame(maxWidth:700)
                        Button("Return to systems") { vm.stop(.home) }
                    }
                } else {
                    VStack(spacing:18) {
                        ProgressView()
                        Text(vm.phase.rawValue).font(.title2)
                        if vm.phase == .saving {
                            Text(vm.savingRadio ? "Waiting for the radio to save your station" :
                                "Waiting for QNX to unmount the profile disk").foregroundStyle(.secondary)
                        } else {
                            Text(vm.unit.name + "  ·  " + vm.unit.train + "  ·  First boot can take several minutes").foregroundStyle(.secondary)
                        }
                    }
                }
            }.clipShape(RoundedRectangle(cornerRadius:12))
            HStack(spacing:7) {
                ForEach(vm.keys,id:\.1) { pair in
                    Button { vm.queue(String(pair.1)) } label:{ Text(pair.0).frame(maxWidth:.infinity) }.controlSize(.large)
                }
            }.disabled(!vm.ready)
        }.padding(16)
    }
}
