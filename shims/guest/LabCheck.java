import java.io.FileInputStream;
import java.util.zip.Deflater;

public class LabCheck {
    public static void main(String[] args) {
        System.out.println(System.getProperty("java.vm.name"));
        System.exit(37);
    }
}

// J9 Foundation 1.1 guest probe. Send zlib-compressed BMP data over UART.
class TechnisatFrame {
    public static void main(String[] files) throws Exception {
        byte[] buf = new byte[4*1024*1024];
        byte[] packed = new byte[buf.length];
        String digits = "0123456789abcdef";
        for (int i=0; i<files.length; ++i) {
            int pos = 0;
            FileInputStream in = new FileInputStream(files[i]);
            while (pos < buf.length) {
                int got = in.read(buf,pos,buf.length-pos);
                if (got <= 0) break;
                pos += got;
            }
            in.close();
            if (pos < 54 || pos == buf.length || buf[0]!='B' || buf[1]!='M') {
                System.out.println("Invalid Screen bitmap");
                continue;
            }
            Deflater z = new Deflater(1);
            z.setInput(buf,0,pos);
            z.finish();
            int size = z.deflate(packed);
            boolean done = z.finished();
            z.end();
            if (!done) continue;
            // Emit the header together to reduce interleaving with HMI diagnostics.
            System.out.println("BMP-BEGIN ".concat(files[i]));
            for (int j=0; j<size;) {
                StringBuffer line = new StringBuffer("BMP ");
                int stop = Math.min(size,j+128);
                while (j<stop) {
                    int data = packed[j++] & 255;
                    line.append(digits.charAt(data>>4));
                    line.append(digits.charAt(data&15));
                }
                System.out.println(line.toString());
            }
            System.out.println("BMP-END");
        }
    }
}
