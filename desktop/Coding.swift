import SwiftUI

struct Channel: Decodable, Identifiable {
    let name: String
    let oem: String?
    let note: String?
    let byte, bit, width: Int
    let values: [String:String]?
    let max: Int?
    var id: String { "\(byte).\(bit).\(name)" }
    var mask: Int { (1 << width) - 1 }
    var limit: Int { min(max ?? mask,mask) }
    var location: String {
        let bits = width == 1 ? "Bit \(bit)" : "Bits \(bit)–\(bit+width-1)"
        return "Byte \(byte)  ·  " + bits
    }
    func describe(_ value: Int) -> String {
        if let label = values?[String(value)] { return label }
        if width == 1 { return value == 1 ? "On" : "Off" }
        return String(value)
    }
}

struct Labels: Decodable {
    var defaults: [String:String]
    let legacyCoding: String?
    let coding, adaptation, menu: [Channel]
    func channels(_ page:String) -> [Channel] {
        switch page { case "coding": return coding; case "menu": return menu; default: return adaptation }
    }
    static func load(_ unit: Unit, legacyPQTuner: Bool = false) throws -> Labels {
        let file = Bundle.main.resourceURL!.appendingPathComponent(unit.id+".json")
        var labels = try JSONDecoder().decode(Labels.self,from:Data(contentsOf:file))
        if legacyPQTuner, let legacy = labels.legacyCoding { labels.defaults["coding"] = legacy }
        for page in ["coding","adaptation","menu"] {
            guard let raw = labels.defaults[page], raw.count % 2 == 0,
                  raw.allSatisfy({$0.isASCII && $0.isHexDigit}),
                  labels.channels(page).allSatisfy({ $0.byte >= 0 && $0.byte < raw.count/2 && $0.bit >= 0 && $0.width > 0 && $0.bit+$0.width <= 8 })
            else { throw CocoaError(.fileReadCorruptFile) }
        }
        return labels
    }
}

final class Editor: ObservableObject {
    static let pages = ["coding","adaptation","menu"]
    @Published var page = "coding"
    @Published var query = ""
    @Published var selection = ""
    @Published var edits = [String:String]()
    @Published var onlyChanged = false
    @Published var error = ""
    var labels: Labels?
    var saved = [String:String]()
    var channels: [Channel] { labels?.channels(page) ?? [] }
    var filtered: [Channel] {
        let parts = query.lowercased().split(separator:" ")
        if parts.isEmpty && !onlyChanged { return channels }
        return channels.filter { item in
            if onlyChanged && value(item) == value(item, original:true) { return false }
            let key = [item.name,item.oem ?? "",item.note ?? "",item.location].joined(separator:" ").lowercased()
            return parts.allSatisfy { key.contains($0) }
        }
    }
    var selected: Channel? {
        let items = filtered
        return items.first(where:{$0.id == selection}) ?? items.first
    }
    var baseline: String { labels?.defaults[page]?.uppercased() ?? "" }
    var raw: String {
        get { edits[page] ?? saved[page] ?? baseline }
        set { edits[page] = newValue.filter{ !$0.isWhitespace }.uppercased() }
    }
    var valid: Bool {
        labels != nil && edits.allSatisfy { k,v in
            v.count == labels?.defaults[k]?.count && v.allSatisfy { $0.isASCII && $0.isHexDigit }
        }
    }
    var arguments: [String] {
        var args = [String]()
        for key in Self.pages {
            guard let hex = edits[key], let stock = labels?.defaults[key]?.uppercased() else { continue }
            if hex == stock && saved[key] != nil { args += ["--"+key,"stock"] }
            else if hex != (saved[key] ?? stock) { args += ["--"+key,hex] }
        }
        return args
    }
    func octet(_ i:Int, original:Bool=false) -> Int {
        let hex = original ? baseline : raw
        return Int(hex.dropFirst(i*2).prefix(2),radix:16) ?? 0
    }
    func value(_ field:Channel, original:Bool=false) -> Int {
        (octet(field.byte,original:original) >> field.bit) & field.mask
    }
    func set(_ field:Channel, _ number:Int) {
        guard valid, (0...field.mask).contains(number) else { return }
        let old = octet(field.byte)
        let result = (old & ~(field.mask << field.bit)) | (number << field.bit)
        let offset = field.byte*2
        raw = String(raw.prefix(offset)) + String(format:"%02X",result) + String(raw.dropFirst(offset+2))
    }
}

struct CodingPanel: View {
    @ObservedObject var vm: Session
    @StateObject private var edit = Editor()
    @Environment(\.dismiss) var dismiss
    var body: some View {
        VStack(alignment:.leading,spacing:15) {
            HStack {
                Text("5F  /  " + vm.unit.name).font(.title2.bold())
                Spacer()
                Text(vm.unit.train).foregroundStyle(.secondary)
            }
            Picker("Record",selection:$edit.page) {
                Text("Long coding").tag("coding")
                Text("Adaptations").tag("adaptation")
                Text("Vehicle menus").tag("menu")
            }.labelsHidden().pickerStyle(.segmented)
                .onChange(of:edit.page) { edit.selection = ""; edit.query = ""; edit.onlyChanged = false }
                .disabled(!edit.valid)
            if !edit.error.isEmpty { Text(edit.error).foregroundStyle(.orange) }
            HStack(spacing:16) {
                VStack(alignment:.leading,spacing:9) {
                    TextField("Search names, OEM identifiers or bytes",text:$edit.query).textFieldStyle(.roundedBorder)
                    HStack {
                        Text("\(edit.filtered.count) fields").foregroundStyle(.secondary)
                        Spacer()
                        Toggle("Changed",isOn:$edit.onlyChanged)
                    }.font(.callout)
                    ScrollView {
                        LazyVStack(spacing:3) {
                            let fields = edit.filtered
                            let focus = edit.selected?.id
                            ForEach(fields) { field in row(field,focus) }
                        }
                    }.id(edit.page + edit.query)
                }.frame(width:365)
                Divider()
                VStack(alignment:.leading,spacing:12) {
                    if let field = edit.selected {
                        details(field)
                    } else { Text("No matching fields").foregroundStyle(.secondary) }
                    Spacer()
                    Button("Restore this record") { edit.raw = edit.baseline }
                        .help("Prepare the default record. Apply to restart.")
                }.frame(maxWidth:.infinity,alignment:.leading)
            }.frame(height:322)
            Divider()
            HStack {
                Text("Record  ·  \(edit.baseline.count / 2) bytes").font(.headline)
                Spacer()
                if !edit.valid { Text("Check the hex length and digits").foregroundStyle(.orange) }
                Button("Copy hex") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(edit.raw,forType:.string) }
            }
            TextField("Hexadecimal record",text:Binding(get:{edit.raw},set:{edit.raw=$0}))
                .font(.system(size:12,design:.monospaced)).textFieldStyle(.roundedBorder)
            Text("Only the selected VM changes. Firmware and missing vehicle services can limit the effect. Incompatible values can prevent startup.").font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("Restore all defaults") {
                    for page in Editor.pages { edit.edits[page] = edit.labels?.defaults[page]?.uppercased() }
                }
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Apply and restart") {
                    let args = edit.arguments
                    dismiss()
                    vm.stop(.reboot,args:args)
                }.disabled(!edit.valid || edit.arguments.isEmpty).keyboardShortcut(.defaultAction)
            }
        }.padding(22).frame(width:808).background(Color(nsColor:.windowBackgroundColor))
        .onAppear {
            do {
                edit.labels = try Labels.load(vm.unit, legacyPQTuner: vm.legacyPQTuner)
                edit.saved = vm.records
                edit.page = vm.editPage
            } catch { edit.error = error.localizedDescription }
        }
    }
    func row(_ field:Channel,_ focus:String?) -> some View {
        let n = edit.value(field)
        let changed = n != edit.value(field,original:true)
        return Button { edit.selection = field.id } label: {
            HStack {
                VStack(alignment:.leading,spacing:4) {
                    Text(field.name).font(.body.weight(.medium)).multilineTextAlignment(.leading).fixedSize(horizontal:false,vertical:true)
                    Text(field.location).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Text(field.describe(n)).foregroundStyle(changed ? ice : Color.secondary)
                    .lineLimit(1).frame(maxWidth:88,alignment:.trailing).help(field.describe(n))
            }.padding(8).background(RoundedRectangle(cornerRadius:7)
                .fill(focus == field.id ? ice.opacity(0.16) : .clear))
                .contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
    @ViewBuilder func details(_ field:Channel) -> some View {
        let n = edit.value(field)
        let original = edit.value(field,original:true)
        Text(field.name).font(.title3.bold()).fixedSize(horizontal:false,vertical:true)
        Text(field.location).foregroundStyle(ice)
        if let note = field.note { Text(note).font(.caption).foregroundStyle(.secondary) }
        if let alias = field.oem { Text(alias).font(.system(.caption,design:.monospaced)).textSelection(.enabled).lineLimit(2).help(alias) }
        HStack {
            if field.width == 1 {
                Toggle(field.describe(n),isOn:Binding(get:{n==1},set:{edit.set(field,$0 ? 1 : 0)})).toggleStyle(.switch)
            } else if let values = field.values, !values.isEmpty {
                Menu("\(n)  ·  " + field.describe(n)) {
                    ForEach(values.keys.compactMap{Int($0)}.sorted(),id:\.self) { k in
                        Button("\(k)  ·  " + field.describe(k)) { edit.set(field,k) }
                    }
                }
            } else {
                Stepper("Value  \(n)",value:Binding(get:{n},set:{edit.set(field,$0)}),in:0...field.limit)
                Text("0–\(field.limit)").foregroundStyle(.secondary)
            }
        }.disabled(!edit.valid)
        HStack(spacing:4) {
            ForEach((0..<8).reversed(),id:\.self) { bit in
                let inside = (field.bit..<(field.bit+field.width)).contains(bit)
                let on = edit.octet(field.byte) & (1 << bit) != 0
                Button {
                    let next = n ^ (1 << (bit-field.bit))
                    if next <= field.limit { edit.set(field,next) }
                } label: {
                    VStack {
                        Text("\(bit)").font(.caption2)
                        Text(on ? "1" : "0").font(.system(.body,design:.monospaced).bold())
                    }.frame(width:35,height:46)
                        .background(RoundedRectangle(cornerRadius:6).fill(inside ? ice.opacity(on ? 0.42 : 0.14) : .gray.opacity(0.09)))
                }.buttonStyle(.plain).disabled(!inside || !edit.valid)
            }
        }
        HStack {
            Text("Default  ·  " + field.describe(original)).foregroundStyle(.secondary)
            Spacer()
            Button("Revert field") { edit.set(field,original) }.disabled(n == original || !edit.valid)
        }
    }
}
