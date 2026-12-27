import Foundation
import SwiftUI
let ice = Color.blue
@main struct Check {
    static func main() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:false)
        defer { try? FileManager.default.removeItem(at:folder) }
        var scan = Scanout()
        let frame = folder.appendingPathComponent("frame-00000.rgba")
        try Data([0]).write(to:frame)
        precondition(scan.next(in:folder) == nil)
        for (w,h) in [(800,480),(1024,480),(1280,640)] {
            try Data(repeating:255,count:w*h*4).write(to:frame,options:.atomic)
            precondition(scan.next(in:folder)?.size == NSSize(width:w,height:h))
            precondition(scan.next(in:folder) == nil)
        }
        for slot in [1,2] {
            let file = folder.appendingPathComponent(String(format:"frame-%05d.rgba",slot))
            try Data(repeating:255,count:slot == 1 ? 1536000 : 1966080).write(to:file,options:.atomic)
        }
        precondition(scan.next(in:folder)?.size.width == 1024)
        print("Scanout verified for all dimensions, partial files, skipped and reused slots")
        for unit in Unit.allCases {
            let editor = Editor()
            editor.labels = try Labels.load(unit)
            var count = 0
            for page in Editor.pages {
                editor.page = page
                let base = editor.raw
                let fields = editor.channels
                precondition(Set(fields.map(\.id)).count == fields.count)
                for item in fields {
                    let old = editor.value(item)
                    let value = old == 0 ? 1 : 0
                    editor.set(item,value)
                    precondition(editor.value(item) == value)
                    precondition(editor.valid && editor.arguments == ["--"+page,editor.raw])
                    precondition(editor.raw != base)
                    editor.set(item,old)
                    precondition(editor.arguments.isEmpty && editor.raw == base)
                    count += 1
                }
                editor.raw = "ZZ"
                precondition(!editor.valid)
                editor.raw = base
            }
            print(unit.name,count,"fields editable and reversible")
            if unit == .ts {
                let old = Editor()
                old.labels = try Labels.load(unit, legacyPQTuner: true)
                let current = Editor()
                current.labels = try Labels.load(unit)
                let bands = old.channels.filter { $0.byte == 9 }
                precondition(bands.count == 2)
                for band in bands {
                    precondition(old.value(band) == 1 && current.value(band) == 2)
                    old.set(band, 2)
                }
                precondition(old.raw == current.raw && old.arguments == ["--coding", current.raw])
                old.saved = ["coding": current.raw]
                old.raw = old.baseline
                precondition(old.arguments == ["--coding", "stock"])
            }
        }
    }
}
