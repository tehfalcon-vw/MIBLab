// Local app icon. Render at each native macOS icon size.
import AppKit
let dir = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at:dir,withIntermediateDirectories:true)
for size in [16,32,128,256,512] {
    for factor in [1,2] {
        let n = size*factor
        let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:n,pixelsHigh:n,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)
        let t = NSAffineTransform()
        t.scale(by:CGFloat(n)/1024)
        t.concat()
        let plate = NSBezierPath(roundedRect:NSRect(x:100,y:100,width:824,height:824),xRadius:188,yRadius:188)
        // A diving falcon, with a separate lower wing and a hooked beak.
        let red = NSColor(srgbRed:0.78,green:0.055,blue:0.19,alpha:1)
        let orange = NSColor(srgbRed:1,green:0.51,blue:0.12,alpha:1)
        let dark = NSColor(srgbRed:0.095,green:0.07,blue:0.14,alpha:1)
        NSGradient(starting:red,ending:orange)!.draw(in:plate,angle:68)
        func shape(_ points: [(Int,Int)], _ fill:NSColor) {
            let path = NSBezierPath()
            for (i,p) in points.enumerated() {
                let point = NSPoint(x:p.0,y:p.1)
                if i == 0 { path.move(to:point) } else { path.line(to:point) }
            }
            path.close()
            fill.setFill()
            path.fill()
        }
        shape([(198,596),(469,523),(609,497),(299,210),(400,424)],dark)
        shape([(193,757),(601,674),(720,634),(774,557),(842,525),
               (822,425),(769,466),(678,458),(576,388),(313,213),
               (567,515),(310,627)],.white)
        shape([(517,626),(717,584),(753,532),(667,533)],dark)
        shape([(644,581),(702,570),(716,552),(674,556)],orange)
        shape([(769,466),(822,425),(842,525)],dark)
        NSGraphicsContext.restoreGraphicsState()
        let label = "icon_\(size)x\(size)" + (factor==2 ? "@2x" : "") + ".png"
        try rep.representation(using:.png,properties:[:])!.write(to:dir.appendingPathComponent(label))
    }
}
